#!/usr/bin/env python3
"""Verify high-level std.os io_uring ring lifecycle on interpreter and native."""
import os, shutil, subprocess, sys, tempfile, time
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


def asan_env():
    env = dict(os.environ)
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


def check_backends(name, src, expected, tmpdir):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    iout = interp.stdout
    if iout == expected + b"0\n":
        iout = expected
    if interp.returncode != 0 or interp.stderr.strip():
        fail(f"{name}: interpreter failed",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    skipped = b"SKIP io_uring unavailable" in iout
    if not skipped and iout != expected:
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    exe = tmpdir / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    nout = native.stdout
    if native.returncode != 0 or native.stderr.strip():
        fail(f"{name}: native failed",
             f"rc={native.returncode}",
             f"stdout={nout!r}",
             f"stderr={native.stderr!r}")
    if not skipped and nout != iout:
        fail(f"{name}: interpreter/native stdout mismatch",
             f"interpreter={iout!r}",
             f"native={nout!r}")
    if not skipped and nout != expected:
        fail(f"{name}: native mismatch", f"stdout={nout!r}")
    if skipped:
        if not nout.startswith(b"SKIP io_uring unavailable"):
            fail(f"{name}: native did not report the same skip", nout)
        print(f"{name}: {iout.decode('utf-8', 'replace').strip()}")
    return iout, nout, skipped


FIXTURE = f'''(anl 1 (module io_uring_ring)
  (import "{ROOT}/lib/std/os.anl" (only io_uring_init io_uring_prep_nop io_uring_prep_timeout io_uring_submit io_uring_peek io_uring_result io_uring_user_data io_uring_destroy errno))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string concat format_i64))
  (import "{ROOT}/lib/std/errno.anl" (only enosys eperm einval ebadf etime))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let h (call io_uring_init (const u32 8)))
    (if (lt h (const i64 0))
      (do
        (let e (call errno))
        (if (or (eq e (call enosys)) (eq e (call eperm)))
          (do
            (call println_string (call concat "SKIP io_uring unavailable errno=" (call format_i64 e)))
            (return (const u32 0)))
          (do
            (call println_string (call concat "io_uring init failed errno=" (call format_i64 e)))
            (return (const u32 2)))))
      (do))
    (call println_string "REAL io_uring ring available")

    ;; Invalid entries bounds.
    (let b0 (call io_uring_init (const u32 0)))
    (if (ne b0 (const i64 -1))
      (do (call println_string "init zero entries unexpected") (return (const u32 3))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "init zero entries errno mismatch") (return (const u32 4))) (do))
    (let b8192 (call io_uring_init (const u32 8192)))
    (if (ne b8192 (const i64 -1))
      (do (call println_string "init oversized entries unexpected") (return (const u32 5))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "init oversized entries errno mismatch") (return (const u32 6))) (do))
    (call println_string "init invalid ok")

    ;; NOP lifecycle.
    (let ud (call io_uring_prep_nop h))
    (if (eq ud (const u64 0))
      (do (call println_string "prep_nop failed") (return (const u32 7))) (do))
    (let sub (call io_uring_submit h (const i64 0) (const i64 0)))
    (if (lt sub (const i64 0))
      (do (call println_string "submit nop failed") (return (const u32 8))) (do))
    (let n (call io_uring_peek h (const u32 8)))
    (let tries (const u32 0))
    (while (and (lt n (const i64 1)) (lt tries (const u32 50)))
      (do
        (let s (call io_uring_submit h (const i64 0) (const i64 0)))
        (call sleep_ms (const u64 1))
        (set n (call io_uring_peek h (const u32 8)))
        (set tries (add tries (const u32 1)))))
    (if (lt n (const i64 1))
      (do (call println_string "peek nop timed out") (return (const u32 9))) (do))
    (let nres (call io_uring_result h (const u64 0)))
    (let nud (call io_uring_user_data h (const u64 0)))
    (if (ne nres (const i64 0))
      (do (call println_string "nop res mismatch") (return (const u32 10))) (do))
    (if (ne nud ud)
      (do (call println_string "nop user_data mismatch") (return (const u32 11))) (do))
    (call println_string (call concat "NOP res=" (call format_i64 nres)))
    (call println_string (call concat "NOP user_data=" (call format_i64 (cast wrap i64 nud))))

    ;; Out-of-range accessors.
    (let oob_res (call io_uring_result h (const u64 1000)))
    (if (ne oob_res (const i64 -1))
      (do (call println_string "result out of range unexpected") (return (const u32 12))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "result out of range errno mismatch") (return (const u32 13))) (do))
    (let oob_ud (call io_uring_user_data h (const u64 1000)))
    (if (ne oob_ud (const u64 0))
      (do (call println_string "user_data out of range unexpected") (return (const u32 14))) (do))
    (call println_string "out-of-range ok")

    ;; Destroy and stale handle behavior.
    (if (not (call io_uring_destroy h))
      (do (call println_string "destroy failed") (return (const u32 15))) (do))
    (if (call io_uring_destroy h)
      (do (call println_string "double destroy unexpected") (return (const u32 16))) (do))
    (if (ne (call errno) (call ebadf))
      (do (call println_string "double destroy errno mismatch") (return (const u32 17))) (do))
    (let stale (call io_uring_prep_nop h))
    (if (ne stale (const u64 0))
      (do (call println_string "stale prep_nop unexpected") (return (const u32 18))) (do))
    (if (ne (call errno) (call ebadf))
      (do (call println_string "stale prep_nop errno mismatch") (return (const u32 19))) (do))
    (call println_string "destroy ok")

    ;; Timeout completion (-ETIME).
    (let h2 (call io_uring_init (const u32 8)))
    (if (le h2 (const i64 0))
      (do (call println_string "timeout ring init failed") (return (const u32 20))) (do))
    (let bad_t (call io_uring_prep_timeout h2 (const u64 0)))
    (if (ne bad_t (const u64 0))
      (do (call println_string "prep_timeout zero unexpected") (return (const u32 21))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "prep_timeout zero errno mismatch") (return (const u32 22))) (do))
    (let udt (call io_uring_prep_timeout h2 (const u64 20)))
    (if (eq udt (const u64 0))
      (do (call println_string "prep_timeout failed") (return (const u32 23))) (do))
    (let s2 (call io_uring_submit h2 (const i64 1) (const i64 -1)))
    (if (lt s2 (const i64 0))
      (do (call println_string "submit timeout failed") (return (const u32 24))) (do))
    (let n2 (call io_uring_peek h2 (const u32 8)))
    (let tries2 (const u32 0))
    (while (and (lt n2 (const i64 1)) (lt tries2 (const u32 50)))
      (do
        (call sleep_ms (const u64 1))
        (set n2 (call io_uring_peek h2 (const u32 8)))
        (set tries2 (add tries2 (const u32 1)))))
    (if (lt n2 (const i64 1))
      (do (call println_string "peek timeout timed out") (return (const u32 25))) (do))
    (let cnt (cast wrap u64 n2))
    (let idx (const u64 0))
    (let found (const bool false))
    (let tres (const i64 0))
    (while (lt idx cnt)
      (do
        (if (eq (call io_uring_user_data h2 idx) udt)
          (do
            (set found (const bool true))
            (set tres (call io_uring_result h2 idx)))
          (do))
        (set idx (add idx (const u64 1)))))
    (if (not found)
      (do (call println_string "timeout cqe not found") (return (const u32 26))) (do))
    (if (ne tres (sub (const i64 0) (call etime)))
      (do (call println_string "timeout res mismatch") (return (const u32 27))) (do))
    (call println_string (call concat "TIMEOUT res=" (call format_i64 tres)))
    (call println_string (call concat "TIMEOUT user_data=" (call format_i64 (cast wrap i64 udt))))
    (if (not (call io_uring_destroy h2))
      (do (call println_string "timeout destroy failed") (return (const u32 28))) (do))

    (call println_string "io uring ring smoke ok")
    (return (const u32 0))))
'''

LEAK_FIXTURE = f'''(anl 1 (module io_uring_ring_leak)
  (import "{ROOT}/lib/std/os.anl" (only io_uring_init io_uring_prep_nop io_uring_submit io_uring_peek io_uring_destroy))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call sleep_ms (const u64 1500))
    (let i (const u32 0))
    (while (lt i (const u32 20))
      (do
        (let h (call io_uring_init (const u32 8)))
        (if (le h (const i64 0)) (do (return (const u32 3))) (do))
        (let ud (call io_uring_prep_nop h))
        (if (eq ud (const u64 0)) (do (return (const u32 4))) (do))
        (let s (call io_uring_submit h (const i64 1) (const i64 -1)))
        (if (lt s (const i64 0)) (do (return (const u32 5))) (do))
        (let n (call io_uring_peek h (const u32 8)))
        (if (lt n (const i64 1)) (do (return (const u32 6))) (do))
        (if (not (call io_uring_destroy h)) (do (return (const u32 7))) (do))
        (set i (add i (const u32 1)))))
    (call sleep_ms (const u64 1500))
    (return (const u32 0))))
'''


def count_fds(pid):
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None


def fd_leak_check(tmpdir):
    src = tmpdir / "io_uring_ring_leak.anl"
    src.write_text(LEAK_FIXTURE)
    exe = tmpdir / "io_uring_ring_leak"
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("fd leak: native build failed", built.stdout, built.stderr)
    proc = subprocess.Popen([str(exe)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    start = time.monotonic()
    before_samples = []
    after_samples = []
    while proc.poll() is None:
        elapsed = time.monotonic() - start
        cnt = count_fds(proc.pid)
        if cnt is not None:
            if 0.15 <= elapsed <= 1.1:
                before_samples.append(cnt)
            elif elapsed >= 2.0:
                after_samples.append(cnt)
        time.sleep(0.05)
    out, err = proc.communicate()
    check_asan_stderr("fd leak", err)
    if proc.returncode != 0 or out or err.strip():
        fail("fd leak: program failed",
             f"rc={proc.returncode}", f"stdout={out!r}", f"stderr={err!r}")
    if not before_samples or not after_samples:
        fail("fd leak: could not sample /proc/self/fd before/after loop")
    before = before_samples[-1]
    after = after_samples[-1]
    if before != after:
        fail(f"fd leak: fd count changed before={before} after={after}")
    print(f"fd count before={before} after={after}")


tmp = Path(tempfile.mkdtemp(prefix="anliouringring-"))
try:
    src = tmp / "io_uring_ring.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"REAL io_uring ring available",
        b"init invalid ok",
        b"NOP res=0",
        b"NOP user_data=1",
        b"out-of-range ok",
        b"destroy ok",
        b"TIMEOUT res=-62",
        b"TIMEOUT user_data=1",
        b"io uring ring smoke ok",
    ]) + b"\n"
    iout, nout, skipped = check_backends("io_uring_ring", src, expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
        fd_leak_check(tmp)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("io uring ring smoke ok")
