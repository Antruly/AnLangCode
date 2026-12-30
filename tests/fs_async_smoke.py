#!/usr/bin/env python3
"""Verify pure-AnLang async std.fs worker-pool API on interpreter and native backends."""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def clean_env(extra=None):
    env = dict(os.environ)
    env.pop("ANLANG_FS_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    if extra:
        env.update(extra)
    return env


def asan_env(extra=None):
    env = clean_env(extra)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_asan_stderr(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


tmp = Path(tempfile.mkdtemp(prefix="anlfsasync-"))
fx = tmp / "fx"
outdir = fx / "out"
small = fx / "small.txt"
empty_file = fx / "empty.bin"
bin_file = fx / "bin.dat"
large_file = fx / "large.bin"
dir_path = fx / "somedir"
missing = fx / "missing.txt"
locked_file = fx / "locked.txt"
nul_file = fx / "nul.bin"
outdir2 = fx / "out2"
perm_test = os.geteuid() != 0
proc_fd_test = Path("/proc/self/fd").is_dir()

LARGE_SIZE = 1024 * 1024 + 110000
large_data = bytes(((i * 37) + ((i >> 8) * 11) + (i & 0xFF)) & 0xFF
                   for i in range(LARGE_SIZE))
large_sha = hashlib.sha256(large_data).hexdigest()
bin_data = b"bin\x00ary\xff\x01data"
small_text = "hello async file io"

concurrent_files = []
for i in range(6):
    p = fx / f"c{i}.txt"
    concurrent_files.append((p, f"concurrent-{i}-" + "z" * (i * 137)))


def reset_fixtures():
    if locked_file.exists():
        try:
            os.chmod(locked_file, 0o644)
        except OSError:
            pass
    shutil.rmtree(fx, ignore_errors=True)
    fx.mkdir(parents=True)
    outdir.mkdir()
    outdir2.mkdir()
    small.write_text(small_text)
    empty_file.write_bytes(b"")
    bin_file.write_bytes(bin_data)
    large_file.write_bytes(large_data)
    dir_path.mkdir()
    (dir_path / "child.txt").write_text("child")
    locked_file.write_text("secret")
    if perm_test:
        os.chmod(locked_file, 0)
    nul_file.write_bytes(b"bad\x00path")
    for p, text in concurrent_files:
        p.write_text(text)


reset_fixtures()


def verify_outputs(label):
    copy_of_large = outdir / "large-copy.bin"
    if not copy_of_large.exists():
        fail(f"{label}: async write did not create large copy")
    if copy_of_large.read_bytes() != large_data:
        fail(f"{label}: large copy bytes differ from source")
    if (outdir / "cancel.txt").exists():
        fail(f"{label}: cancelled write still created its file")
    for idx, _ in enumerate(concurrent_files[:4]):
        wp = outdir2 / f"w{idx}.txt"
        want = f"write-{idx}-" + "y" * (idx * 211)
        if not wp.exists() or wp.read_text() != want:
            fail(f"{label}: concurrent write output mismatch for {wp.name}")
    if (outdir / "hello.txt").read_text() != "written async":
        fail(f"{label}: basic async write content mismatch")


expected = bytearray()
labels = []
curr_label = ""
sections = []
current = []


def start_section(name):
    global current
    current = []
    sections.append((name, current))


def out(s):
    current.append(s)


def expect(data):
    global curr_label
    if isinstance(data, bytes):
        expected.extend(data)
        cnt = data.count(b"\n") + 1
    else:
        expected.extend(str(data).encode("utf-8"))
        cnt = str(data).count("\n") + 1
    expected.extend(b"\n")
    for _ in range(cnt):
        labels.append(curr_label)


def emit_string(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_string {expr})")
    expect(want)


def emit_bool(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_bool {expr})")
    expect("true" if want else "false")


def emit_i64(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_i64 {expr})")
    expect(str(want))


def emit_u64(expr, want):
    global curr_label
    curr_label = expr
    out(f"    (call println_u64 {expr})")
    expect(str(want))


header = f'''(anl 1 (module fsasynctest)
  (import "{ROOT}/anlang/lib/std/fs.anl"
    (only async_backend async_max_bytes
          async_pool_new async_pool_shutdown async_pool_free async_pool_poll
          async_pool_active_workers async_pool_live_jobs
          async_read_file async_write_file async_job_poll async_job_wait
          async_job_cancel async_job_state async_job_error async_job_result
          async_job_free
          async_state_invalid async_state_queued async_state_running
          async_state_done async_state_failed async_state_cancelled
          read_file exists error_name))
  (import "{ROOT}/anlang/lib/std/crypto.anl" (only sha256_hex))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string repeat))
  (import "{ROOT}/anlang/lib/std/io.anl"
    (only println_bool println_i64 println_u64))
  (fn wait_err
    (params (p i64) (j i64)) (ret i64) (effects io alloc task)
    (if (not (call async_job_wait p j))
      (do (return (const i64 -999)))
      (do))
    (return (call async_job_error p j)))
  (fn wait_state
    (params (p i64) (j i64)) (ret i64) (effects io alloc task)
    (if (not (call async_job_wait p j))
      (do (return (const i64 -999)))
      (do))
    (return (call async_job_state p j)))
  (fn poll_wait
    (params (p i64) (j i64)) (ret bool) (effects io alloc task)
    (let done (const bool false))
    (let spins (const u64 0))
    (while (and (not done) (lt spins (const u64 100000))) (do
      (set done (call async_job_poll p j))
      (if (not done) (do (time.sleep_ms (const u64 1))) (do))
      (set spins (add spins (const u64 1)))))
    (return done))
'''

# --- basic temp-dir file reads/writes, error paths, poll/wait ---
start_section("t_basic")
emit_string("(call async_backend)", "threadpool")
emit_u64("(call async_max_bytes)", 16777216)
emit_i64("(call async_state_invalid)", 0)
emit_i64("(call async_state_queued)", 1)
emit_i64("(call async_state_running)", 2)
emit_i64("(call async_state_done)", 3)
emit_i64("(call async_state_failed)", 4)
emit_i64("(call async_state_cancelled)", 5)
out("    (let p (call async_pool_new (const u32 2) (const u32 8)))")
emit_bool("(gt p (const i64 0))", True)
out(f'    (let w (call async_write_file p "{outdir}/hello.txt" "written async"))')
emit_bool("(gt w (const i64 0))", True)
emit_i64("(call wait_err p w)", 0)
emit_i64("(call async_job_state p w)", 3)
emit_string("(call async_job_result p w)", "")
emit_bool("(call async_job_free p w)", True)

out(f'    (let r (call async_read_file p "{small}"))')
emit_bool("(gt r (const i64 0))", True)
emit_bool("(call poll_wait p r)", True)
emit_bool("(call async_job_poll p r)", True)
emit_i64("(call async_job_error p r)", 0)
emit_i64("(call async_job_state p r)", 3)
emit_string("(call async_job_result p r)", small_text)
emit_bool("(call async_job_free p r)", True)

out(f'    (let e (call async_read_file p "{empty_file}"))')
emit_i64("(call wait_err p e)", 0)
emit_u64("(str.len (call async_job_result p e))", 0)
emit_bool("(call async_job_free p e)", True)

out(f'    (let b (call async_read_file p "{bin_file}"))')
emit_i64("(call wait_err p b)", 0)
emit_u64("(str.len (call async_job_result p b))", len(bin_data))
emit_bool(f'(str.eq (call async_job_result p b) (call read_file "{bin_file}"))', True)
emit_bool("(call async_job_free p b)", True)

# error paths
for label, path, want in [
    ("missing", missing, "ENOENT"),
    ("dir_read", dir_path, "EISDIR"),
]:
    out(f'    (let q_{label} (call async_read_file p "{path}"))')
    emit_bool(f"(gt q_{label} (const i64 0))", True)
    emit_string(f"(call error_name (call wait_err p q_{label}))", want)
    emit_i64(f"(call async_job_state p q_{label})", 4)
    emit_string(f"(call async_job_result p q_{label})", "")
    emit_bool(f"(call async_job_free p q_{label})", True)

out(f'    (let d (call async_write_file p "{dir_path}" "x"))')
emit_bool("(gt d (const i64 0))", True)
emit_string("(call error_name (call wait_err p d))", "EISDIR")
emit_bool("(call async_job_free p d)", True)
out(f'    (let md (call async_write_file p "{fx}/no-such-dir/x.txt" "x"))')
emit_bool("(gt md (const i64 0))", True)
emit_string("(call error_name (call wait_err p md))", "ENOENT")
emit_bool("(call async_job_free p md)", True)

out('    (let inv (call async_read_file p ""))')
emit_bool("(gt inv (const i64 0))", True)
emit_string("(call error_name (call wait_err p inv))", "EINVAL")
emit_bool("(call async_job_free p inv)", True)

out(f'    (let nul (call read_file "{nul_file}"))')
out('    (let invn (call async_read_file p nul))')
emit_bool("(gt invn (const i64 0))", True)
emit_string("(call error_name (call wait_err p invn))", "EINVAL")
emit_bool("(call async_job_free p invn)", True)

out('    (let long (call repeat "a" (const u64 4097)))')
out('    (let invl (call async_read_file p long))')
emit_bool("(gt invl (const i64 0))", True)
emit_string("(call error_name (call wait_err p invl))", "ENAMETOOLONG")
emit_bool("(call async_job_free p invl)", True)

if perm_test:
    out(f'    (let lr (call async_read_file p "{locked_file}"))')
    emit_bool("(gt lr (const i64 0))", True)
    emit_string("(call error_name (call wait_err p lr))", "EACCES")
    emit_bool("(call async_job_free p lr)", True)
    out(f'    (let lw (call async_write_file p "{locked_file}" "x"))')
    emit_bool("(gt lw (const i64 0))", True)
    emit_string("(call error_name (call wait_err p lw))", "EACCES")
    emit_bool("(call async_job_free p lw)", True)

emit_u64("(call async_pool_live_jobs p)", 0)
emit_bool("(call async_pool_shutdown p)", True)
emit_u64("(call async_pool_active_workers p)", 0)
emit_bool("(call async_pool_free p)", True)

# --- concurrent jobs, concurrent writes, cancellation before start ---
start_section("t_concurrent")
out("    (let p (call async_pool_new (const u32 3) (const u32 16)))")
emit_bool("(gt p (const i64 0))", True)
job_vars = []
for idx, (path, _) in enumerate(concurrent_files):
    out(f'    (let j{idx} (call async_read_file p "{path}"))')
    job_vars.append(f"j{idx}")
for idx, (_path, text) in enumerate(concurrent_files):
    emit_bool(f"(gt j{idx} (const i64 0))", True)
for idx, (_path, text) in enumerate(concurrent_files):
    emit_i64(f"(call wait_err p j{idx})", 0)
    emit_string(f"(call async_job_result p j{idx})", text)
    emit_bool(f"(call async_job_free p j{idx})", True)

for idx, _ in enumerate(concurrent_files[:4]):
    wp = outdir2 / f"w{idx}.txt"
    data = f"write-{idx}-" + "y" * (idx * 211)
    out(f'    (let w{idx} (call async_write_file p "{wp}" "{data}"))')
    emit_bool(f"(gt w{idx} (const i64 0))", True)
for idx in range(4):
    emit_i64(f"(call wait_err p w{idx})", 0)
    emit_bool(f"(call async_job_free p w{idx})", True)
emit_u64("(call async_pool_live_jobs p)", 0)
emit_bool("(call async_pool_shutdown p)", True)
emit_bool("(call async_pool_free p)", True)

# cancellation before start on a dedicated pool
out("    (let pc (call async_pool_new (const u32 1) (const u32 4)))")
emit_bool("(gt pc (const i64 0))", True)
out(f'    (let cw (call async_write_file pc "{outdir}/cancel.txt" "should not exist"))')
emit_i64("(call async_job_state pc cw)", 1)
emit_bool("(call async_job_cancel pc cw)", True)
emit_i64("(call async_job_state pc cw)", 5)
emit_string("(call error_name (call async_job_error pc cw))", "ECANCELED")
emit_bool("(call async_job_wait pc cw)", True)
emit_i64("(call async_job_error pc cw)", 125)
emit_bool("(call async_job_cancel pc cw)", False)
emit_string("(call async_job_result pc cw)", "")
emit_bool("(call async_job_free pc cw)", True)
emit_bool(f'(call exists "{outdir}/cancel.txt")', False)

out(f'    (let ca (call async_read_file pc "{small}"))')
out(f'    (let cb (call async_read_file pc "{bin_file}"))')
out(f'    (let cc (call async_read_file pc "{empty_file}"))')
emit_bool("(call async_job_cancel pc cb)", True)
emit_i64("(call async_job_state pc cb)", 5)
emit_i64("(call wait_err pc ca)", 0)
emit_string("(call async_job_result pc ca)", small_text)
emit_i64("(call wait_err pc cc)", 0)
emit_u64("(str.len (call async_job_result pc cc))", 0)
emit_bool("(call async_job_free pc ca)", True)
emit_bool("(call async_job_free pc cb)", True)
emit_bool("(call async_job_free pc cc)", True)
emit_bool("(call async_pool_shutdown pc)", True)
emit_bool("(call async_pool_free pc)", True)

start_section("t_bounds_handles")
# bounded queue + cancel frees queue slot
out("    (let pq (call async_pool_new (const u32 1) (const u32 2)))")
emit_bool("(gt pq (const i64 0))", True)
out(f'    (let bq1 (call async_read_file pq "{small}"))')
out(f'    (let bq2 (call async_read_file pq "{bin_file}"))')
emit_bool("(gt bq1 (const i64 0))", True)
emit_bool("(gt bq2 (const i64 0))", True)
emit_i64(f'(call async_read_file pq "{empty_file}")', -11)
emit_bool("(call async_job_cancel pq bq1)", True)
out(f'    (let bq3 (call async_read_file pq "{empty_file}"))')
emit_bool("(gt bq3 (const i64 0))", True)
emit_i64("(call wait_err pq bq2)", 0)
emit_i64("(call wait_err pq bq3)", 0)
emit_bool("(call async_job_free pq bq1)", True)
emit_bool("(call async_job_free pq bq2)", True)
emit_bool("(call async_job_free pq bq3)", True)
emit_bool("(call async_pool_shutdown pq)", True)
emit_bool("(call async_pool_free pq)", True)

# live job cap with immediate-failed jobs (do not consume queue slots)
out("    (let pl (call async_pool_new (const u32 1) (const u32 1)))")
emit_bool("(gt pl (const i64 0))", True)
out('    (let l1 (call async_read_file pl ""))')
out('    (let l2 (call async_read_file pl ""))')
emit_bool("(gt l1 (const i64 0))", True)
emit_bool("(gt l2 (const i64 0))", True)
emit_i64('(call async_read_file pl "")', -11)
emit_string("(call error_name (call wait_err pl l1))", "EINVAL")
emit_string("(call error_name (call wait_err pl l2))", "EINVAL")
emit_bool("(call async_job_free pl l1)", True)
emit_bool("(call async_job_free pl l2)", True)
emit_u64("(call async_pool_live_jobs pl)", 0)
emit_bool("(call async_pool_shutdown pl)", True)
emit_bool("(call async_pool_free pl)", True)

# forged / stale / cross-pool handles
out("    (let pf (call async_pool_new (const u32 1) (const u32 4)))")
out("    (let pf2 (call async_pool_new (const u32 1) (const u32 4)))")
emit_bool("(gt pf (const i64 0))", True)
emit_bool("(gt pf2 (const i64 0))", True)
emit_i64(f'(call async_read_file (const i64 0) "{small}")', -22)
emit_i64(f'(call async_read_file (const i64 -1) "{small}")', -22)
emit_i64(f'(call async_read_file (const i64 999999) "{small}")', -22)
emit_i64(f'(call async_read_file (add pf (const i64 65536)) "{small}")', -22)
emit_bool("(call async_pool_shutdown (const i64 999999))", False)
emit_bool("(call async_pool_free (const i64 999999))", False)
emit_bool("(call async_pool_poll (const i64 999999))", False)
emit_u64("(call async_pool_active_workers (const i64 999999))", 0)
emit_u64("(call async_pool_live_jobs (const i64 999999))", 0)

out(f'    (let fj (call async_read_file pf "{small}"))')
emit_bool("(gt fj (const i64 0))", True)
out("    (let forged_j (add fj (const i64 65536)))")
emit_bool("(call async_job_poll pf forged_j)", False)
emit_bool("(call async_job_wait pf forged_j)", False)
emit_bool("(call async_job_cancel pf forged_j)", False)
emit_i64("(call async_job_state pf forged_j)", 0)
emit_i64("(call async_job_error pf forged_j)", -1)
emit_string("(call async_job_result pf forged_j)", "")
emit_bool("(call async_job_free pf forged_j)", False)
emit_i64("(call async_job_state pf (const i64 999999))", 0)
emit_bool("(call async_job_wait pf (const i64 999999))", False)
emit_bool("(call async_job_wait pf2 fj)", False)
emit_i64("(call async_job_state pf2 fj)", 0)
emit_i64("(call async_job_error pf2 fj)", -1)
emit_i64("(call wait_err pf fj)", 0)
emit_string("(call async_job_result pf fj)", small_text)
emit_bool("(call async_job_cancel pf fj)", False)
emit_bool("(call async_job_free pf fj)", True)
emit_i64("(call async_job_state pf fj)", 0)
emit_i64("(call async_job_error pf fj)", -1)
emit_bool("(call async_job_free pf fj)", False)
emit_bool("(call async_job_wait pf fj)", False)
emit_bool("(call async_job_cancel pf fj)", False)
emit_string("(call async_job_result pf fj)", "")

# pool_free refuses with live job; shutdown cancels queued; stale pool rejected
out(f'    (let livej (call async_read_file pf "{small}"))')
emit_bool("(gt livej (const i64 0))", True)
emit_bool("(call async_pool_free pf)", False)
emit_bool("(call async_pool_shutdown pf)", True)
emit_i64("(call async_job_error pf livej)", 125)
emit_bool("(call async_job_free pf livej)", True)
emit_i64(f'(call async_read_file pf "{small}")', -22)
emit_bool("(call async_pool_free pf)", True)
emit_bool("(call async_pool_free pf)", False)
emit_bool("(call async_pool_shutdown pf)", False)
emit_i64(f'(call async_read_file pf "{small}")', -22)
emit_bool("(call async_pool_shutdown pf2)", True)
emit_bool("(call async_pool_free pf2)", True)

# --- large >1 MiB binary checksum roundtrip ---
start_section("t_large")
out("    (let p (call async_pool_new (const u32 2) (const u32 4)))")
emit_bool("(gt p (const i64 0))", True)
out(f'    (let lr (call async_read_file p "{large_file}"))')
emit_bool("(call async_job_wait p lr)", True)
emit_i64("(call async_job_error p lr)", 0)
out("    (let big (call async_job_result p lr))")
emit_u64("(str.len big)", LARGE_SIZE)
emit_string("(call sha256_hex big)", large_sha)
out(f'    (let lw (call async_write_file p "{outdir}/large-copy.bin" big))')
emit_i64("(call wait_err p lw)", 0)
emit_bool("(call async_job_free p lw)", True)
out(f'    (let lr2 (call async_read_file p "{outdir}/large-copy.bin"))')
emit_i64("(call wait_err p lr2)", 0)
emit_bool("(str.eq (call async_job_result p lr2) big)", True)
emit_string("(call sha256_hex (call async_job_result p lr2))", large_sha)
emit_bool("(call async_job_free p lr)", True)
emit_bool("(call async_job_free p lr2)", True)
# write payload cap -> job fails with EFBIG without queueing
out('    (let huge (call repeat "a" (const u64 16777217)))')
out(f'    (let hw (call async_write_file p "{outdir}/huge.bin" huge))')
emit_bool("(gt hw (const i64 0))", True)
emit_string("(call error_name (call wait_err p hw))", "EFBIG")
emit_bool("(call async_job_free p hw)", True)
emit_u64("(call async_pool_live_jobs p)", 0)
emit_bool("(call async_pool_shutdown p)", True)
emit_u64("(call async_pool_active_workers p)", 0)
emit_bool("(call async_pool_free p)", True)

start_section("t_repeat")
if proc_fd_test:
    out('    (let fd0 (file.list_dir_or "/proc/self/fd" ""))')
out("    (let pr (call async_pool_new (const u32 2) (const u32 4)))")
emit_bool("(gt pr (const i64 0))", True)
out("    (let ok (const bool true))")
out("    (for i (const u32 0) (const u32 12) (do")
out(f'      (let jr (call async_read_file pr "{small}"))')
out('      (if (not (call async_job_wait pr jr)) (do (set ok (const bool false))) (do))')
out('      (if (ne (call async_job_error pr jr) (const i64 0)) (do (set ok (const bool false))) (do))')
out(f'      (if (not (str.eq (call async_job_result pr jr) "{small_text}")) (do (set ok (const bool false))) (do))')
out('      (if (not (call async_job_free pr jr)) (do (set ok (const bool false))) (do))')
out(f'      (let jm (call async_read_file pr "{missing}"))')
out('      (if (not (call async_job_wait pr jm)) (do (set ok (const bool false))) (do))')
out('      (if (ne (call async_job_error pr jm) (const i64 2)) (do (set ok (const bool false))) (do))')
out('      (if (not (call async_job_free pr jm)) (do (set ok (const bool false))) (do))))')
emit_bool("ok", True)
emit_u64("(call async_pool_live_jobs pr)", 0)
emit_bool("(call async_pool_shutdown pr)", True)
emit_u64("(call async_pool_active_workers pr)", 0)
emit_bool("(call async_pool_free pr)", True)
if proc_fd_test:
    out('    (let fd1 (file.list_dir_or "/proc/self/fd" ""))')
    emit_bool("(str.eq fd0 fd1)", True)

expected = bytes(expected)
program = [header]
for name, body in sections:
    program.append(f"  (fn {name}\n    (params) (ret unit) (effects io alloc task)")
    program.extend(body)
    program.append("    (return (const unit)))")
program.append("  (fn main (params) (ret u32) (effects io alloc task)")
for name, _ in sections:
    program.append(f"    (call {name})")
program.append("    (return (const u32 0)))\n)")
source = "\n".join(program) + "\n"
src = tmp / "fs_async.anl"
src.write_text(source)

checked = run([str(ANLANG), "check", str(src)], env=clean_env())
if checked.returncode != 0 or checked.stderr:
    fail("fixture check failed", checked.stdout, checked.stderr)

ri = run([str(ANLANG), "run", str(src)], env=clean_env())
iout = ri.stdout
if iout == expected + b"0\n":
    iout = expected
if ri.returncode != 0 or iout != expected:
    fail("interpreter mismatch",
         f"rc={ri.returncode}",
         f"stderr={ri.stderr!r}",
         f"expected lines={len(expected.splitlines())} got={len(iout.splitlines())}")
verify_outputs("interp")

reset_fixtures()
exe = tmp / "fs_async"
rb = run([str(ANLANG), "build", str(src), "-o", str(exe)], env=clean_env())
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stdout, rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
check_asan_stderr("native", rn.stderr)
nout = rn.stdout
if nout == expected + b"0\n":
    nout = expected
if rn.returncode != 0 or nout != expected:
    el = expected.splitlines()
    il = iout.splitlines()
    nl = nout.splitlines()
    for idx in range(max(len(el), len(il), len(nl))):
        e = el[idx] if idx < len(el) else b"<missing>"
        n = nl[idx] if idx < len(nl) else b"<missing>"
        if e != n:
            print("first diff line", idx + 1)
            print(" label   :", labels[idx] if idx < len(labels) else "?")
            print(" expected:", e)
            print(" native  :", n)
            break
    fail("native mismatch", f"rc={rn.returncode}", f"stderr={rn.stderr!r}")
verify_outputs("native")

# provider selection: threadpool is the only implemented provider; others fail
# explicitly without silently falling back.
provider_src = tmp / "fs_async_provider.anl"
provider_src.write_text(f'''(anl 1 (module fsasyncprov)
  (import "{ROOT}/anlang/lib/std/fs.anl" (only async_backend async_pool_new async_pool_shutdown async_pool_free))
  (import "{ROOT}/anlang/lib/std/os.anl" (only errno set_errno))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc task)
    (call println_string (call async_backend))
    (let old (call set_errno (const i64 0)))
    (drop old)
    (let p (call async_pool_new (const u32 1) (const u32 1)))
    (call println_bool (gt p (const i64 0)))
    (if (gt p (const i64 0))
      (do
        (call println_bool (call async_pool_shutdown p))
        (call println_bool (call async_pool_free p)))
      (do (call println_i64 (call errno))))
    (return (const u32 0))))
''')
provider_exe = tmp / "fs_async_provider"
rp = run([str(ANLANG), "build", str(provider_src), "-o", str(provider_exe)],
         env=clean_env())
if rp.returncode != 0 or rp.stderr:
    fail("provider fixture native build failed", rp.stdout, rp.stderr)
for env_extra, want_sel, want_ok, want_errno in [
        ({}, "threadpool", True, None),
        ({"ANLANG_FS_ASYNC_BACKEND": "threadpool"}, "threadpool", True, None),
        ({"ANLANG_FS_ASYNC_BACKEND": "io_uring"}, "io_uring", False, 38),
        ({"ANLANG_FS_ASYNC_BACKEND": "bogus"}, "bogus", False, 22)]:
    want = f"{want_sel}\n{'true' if want_ok else 'false'}\n"
    if want_ok:
        want += "true\ntrue\n"
    else:
        want += f"{want_errno}\n"
    e = clean_env(env_extra)
    i = run([str(ANLANG), "run", str(provider_src)], env=e)
    iout_s = i.stdout.decode("utf-8", "replace")
    if iout_s == want + "0\n":
        iout_s = want
    if i.returncode != 0 or iout_s != want:
        fail(f"provider interp {env_extra}", f"rc={i.returncode}",
             f"got={iout_s!r}", f"want={want!r}", i.stderr)
    n = subprocess.run([str(provider_exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, env=asan_env(env_extra))
    check_asan_stderr(f"provider native {env_extra}", n.stderr)
    nout_s = n.stdout.decode("utf-8", "replace")
    if nout_s == want + "0\n":
        nout_s = want
    if n.returncode != 0 or nout_s != want:
        fail(f"provider native {env_extra}", f"rc={n.returncode}",
             f"got={nout_s!r}", f"want={want!r}", n.stderr)

shutil.rmtree(tmp, ignore_errors=True)
print("fs async smoke ok")
