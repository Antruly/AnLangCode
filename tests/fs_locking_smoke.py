#!/usr/bin/env python3
"""Verify std.os/std.fs random access, durability, permissions, locking and atomic replace."""
import fcntl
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


tmp = Path(tempfile.mkdtemp(prefix="anlfslock-"))
fx = tmp / "fx"
uid = os.getuid()
gid = os.getgid()
perm_test = os.geteuid() != 0

data_path = fx / "data.bin"
sparse_path = fx / "sparse.bin"
excl_path = fx / "excl.bin"
trunc_path = fx / "trunc.txt"
append_path = fx / "append.txt"
perm_path = fx / "perm.txt"
lock_path = fx / "lock.dat"
other_lock = fx / "other.lock"
atom_path = fx / "atomic.txt"
atomdir_path = fx / "atomic_dir"
ro_dir = fx / "ro_dir"
ro_target = ro_dir / "target.txt"
missing_path = fx / "missing"
nul_file = fx / "nul.bin"
atomic_conc = fx / "atomic_conc.txt"
pwrite_conc = fx / "pwrite_conc.bin"
append_conc = fx / "append_conc.txt"
realdir = fx / "realdir"
realinside = realdir / "inside.txt"
linkdir = fx / "linkdir"
ro_dir_mode_restore = 0o555


def reset_fixtures():
    if ro_dir.exists():
        try:
            os.chmod(ro_dir, 0o755)
        except OSError:
            pass
    shutil.rmtree(fx, ignore_errors=True)
    fx.mkdir(parents=True)
    nul_file.write_bytes(b"bad\x00path")
    realdir.mkdir()
    realinside.write_text("inside")
    os.symlink(realdir, linkdir)
    atomdir_path.mkdir()
    (atomdir_path / "keep.txt").write_text("keep")
    perm_path.write_text("perm")
    ro_dir.mkdir()
    ro_target.write_text("old")
    if perm_test:
        os.chmod(ro_dir, ro_dir_mode_restore)


reset_fixtures()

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


header = f'''(anl 1 (module fslockingtest)
  (import "{ROOT}/lib/std/fs.anl"
    (only open_rw open_exclusive open_dir open_append_raw close_fd read_fd write_fd
          append_fd pread pwrite open_rw_result open_dir_result open_exclusive_result
          pread_result pwrite_result truncate truncate_result ftruncate ftruncate_result
          fsync fsync_result fdatasync fdatasync_result sync_dir sync_dir_result
          chown chown_result fchown fchown_result fchmod fchmod_result chmod chmod_result
          flock flock_result flock_shared flock_exclusive flock_unlock fcntl_lock
          fcntl_lock_result lock_shared lock_exclusive lock_unlock lock_query
          atomic_write atomic_write_result
          read_file write_file append_file append_file_result exists is_dir is_file
          mode list_dir kind realpath_result canonical_result error_name last_error
          remove))
  (import "{ROOT}/lib/std/os.anl"
    (only (seek os_seek) flock_sh flock_ex flock_nb flock_un
          f_getlk f_setlk f_setlkw f_rdlck f_wrclk f_unlck))
  (import "{ROOT}/lib/std/thread.anl" (only spawn_io_alloc join))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string repeat))

  (fn atomic_writer
    (params (arg u64)) (ret u64) (effects io alloc task)
    (let content "AAAAAAAA")
    (if (eq arg (const u64 1)) (do (set content "BBBBBBBB")) (do))
    (if (eq arg (const u64 2)) (do (set content "CCCCCCCC")) (do))
    (if (eq arg (const u64 3)) (do (set content "DDDDDDDD")) (do))
    (let i (const u64 0))
    (while (lt i (const u64 10)) (do
      (let ok (call atomic_write "{atomic_conc}" content))
      (drop ok)
      (set i (add i (const u64 1)))))
    (return (const u64 0)))

  (fn pwrite_writer
    (params (arg u64)) (ret u64) (effects io alloc task)
    (let data "AAAAAAAA")
    (if (eq arg (const u64 1)) (do (set data "BBBBBBBB")) (do))
    (if (eq arg (const u64 2)) (do (set data "CCCCCCCC")) (do))
    (if (eq arg (const u64 3)) (do (set data "DDDDDDDD")) (do))
    (let fd (call open_rw "{pwrite_conc}"))
    (let off (cast wrap i64 (mul arg (const u64 8))))
    (let w (call pwrite fd off data))
    (drop w)
    (let cl (call close_fd fd))
    (drop cl)
    (return (const u64 0)))

  (fn append_writer
    (params (arg u64)) (ret u64) (effects io alloc task)
    (let ch "A")
    (if (eq arg (const u64 1)) (do (set ch "B")) (do))
    (if (eq arg (const u64 2)) (do (set ch "C")) (do))
    (if (eq arg (const u64 3)) (do (set ch "D")) (do))
    (let fd (call open_append_raw "{append_conc}"))
    (let i (const u64 0))
    (while (lt i (const u64 10)) (do
      (let w (call append_fd fd ch))
      (drop w)
      (set i (add i (const u64 1)))))
    (let cl (call close_fd fd))
    (drop cl)
    (return (const u64 0)))
'''

# --- constants + positional I/O + boundary/errors ---
start_section("t_pread_pwrite")
for expr, want in [
    ("(call flock_sh)", 1), ("(call flock_ex)", 2),
    ("(call flock_nb)", 4), ("(call flock_un)", 8),
    ("(call f_getlk)", 5), ("(call f_setlk)", 6), ("(call f_setlkw)", 7),
    ("(call f_rdlck)", 0), ("(call f_wrclk)", 1), ("(call f_unlck)", 2),
]:
    emit_i64(f"(cast wrap i64 {expr})", want)

out(f'    (let fd (call open_rw "{data_path}"))')
emit_bool("(gt fd (const i64 0))", True)
emit_i64('(call pwrite fd (const i64 0) "abcdef")', 6)
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 0)
emit_i64('(call pwrite fd (const i64 2) "XY")', 2)
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 0)
emit_string("(call pread fd (const i64 0) (const u64 10))", "abXYef")
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 0)
emit_string("(call pread fd (const i64 2) (const u64 2))", "XY")
emit_string("(call pread fd (const i64 10) (const u64 4))", "")
emit_string("(call pread fd (const i64 0) (const u64 0))", "")
emit_i64('(call write_fd fd "ab")', 2)
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 2)
emit_string("(call pread fd (const i64 0) (const u64 6))", "abXYef")
emit_string("(call read_fd fd (const u64 16))", "XYef")
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 6)
emit_i64('(call pwrite fd (const i64 0) "")', 0)
emit_i64("(call os_seek fd (const i64 0) (const u32 1))", 6)

# sparse hole via pwrite past EOF
out(f'    (let sfd (call open_rw "{sparse_path}"))')
emit_i64('(call pwrite sfd (const i64 3) "Z")', 1)
emit_bool("(call close_fd sfd)", True)
out(f'    (let sdata (call read_file "{sparse_path}"))')
emit_i64("(cast wrap i64 (str.len sdata))", 4)
emit_bool("(and (eq (str.byte_at sdata (const u64 0)) (const u8 0)) (eq (str.byte_at sdata (const u64 1)) (const u8 0)))", True)
emit_bool("(and (eq (str.byte_at sdata (const u64 2)) (const u8 0)) (eq (str.byte_at sdata (const u64 3)) (const u8 90)))", True)

# pread/pwrite error paths and result wrappers
emit_string(f'(match (call pread_result fd (const i64 -1) (const u64 4)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call pwrite_result fd (const i64 -1) "x") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call pread_result (const i64 -1) (const i64 0) (const u64 4)) (ok v) "OK" (err e) (call error_name e))', "EBADF")
emit_string(f'(match (call pwrite_result (const i64 -1) (const i64 0) "x") (ok v) "OK" (err e) (call error_name e))', "EBADF")
emit_string(f'(match (call pread_result fd (const i64 0) (const u64 0)) (ok v) (if (str.eq v "") "ok-empty" "bad") (err e) (call error_name e))', "ok-empty")
emit_string(f'(match (call pread_result fd (const i64 100) (const u64 4)) (ok v) (if (str.eq v "") "ok-empty" "bad") (err e) (call error_name e))', "ok-empty")
emit_string(f'(match (call pwrite_result fd (const i64 0) "ab") (ok v) (if (eq v (const i64 2)) "ok" "bad") (err e) (call error_name e))', "ok")
emit_i64('(call pwrite fd (const i64 -1) "x")', -1)
emit_string("(call error_name (call last_error))", "EINVAL")
emit_i64("(call pwrite (const i64 -1) (const i64 0) \"x\")", -1)
emit_string("(call error_name (call last_error))", "EBADF")
emit_bool("(call close_fd fd)", True)

# open_exclusive / open_rw_result / open_dir_result boundary errors
out(f'    (let efd (call open_exclusive "{excl_path}" (const u32 384)))')
emit_bool("(gt efd (const i64 0))", True)
emit_bool("(call close_fd efd)", True)
emit_bool(f'(lt (call open_exclusive "{excl_path}" (const u32 384)) (const i64 0))', True)
emit_string("(call error_name (call last_error))", "EEXIST")
emit_string(f'(match (call open_exclusive_result "{excl_path}" (const u32 384)) (ok v) "OK" (err e) (call error_name e))', "EEXIST")
emit_bool(f'(match (call open_rw_result "{data_path}") (ok v) (call close_fd v) (err e) (const bool false))', True)
emit_string(f'(match (call open_rw_result "") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call open_rw_result "{fx}/nodir/x") (ok v) "OK" (err e) (call error_name e))', "ENOENT")
out('    (let long (call repeat "a" (const u64 4097)))')
emit_string('(match (call open_rw_result long) (ok v) "OK" (err e) (call error_name e))', "ENAMETOOLONG")
out(f'    (let nul (call read_file "{nul_file}"))')
emit_string('(match (call open_rw_result nul) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call open_dir_result "{data_path}") (ok v) "OK" (err e) (call error_name e))', "ENOTDIR")
emit_string(f'(match (call open_dir_result "{missing_path}") (ok v) "OK" (err e) (call error_name e))', "ENOENT")

# --- truncate / sync / directory sync ---
start_section("t_truncate_sync")
out(f'    (let nul (call read_file "{nul_file}"))')
out('    (let long (call repeat "a" (const u64 4097)))')
out(f'    (let tfd (call open_rw "{trunc_path}"))')
emit_bool("(call ftruncate tfd (const i64 0))", True)
emit_i64('(call pwrite tfd (const i64 0) "0123456789")', 10)
emit_bool("(call ftruncate tfd (const i64 4))", True)
emit_string("(call pread tfd (const i64 0) (const u64 20))", "0123")
emit_bool("(call ftruncate tfd (const i64 6))", True)
out('    (let ext (call pread tfd (const i64 0) (const u64 20)))')
emit_i64("(cast wrap i64 (str.len ext))", 6)
emit_bool('(str.eq (str.slice ext (const u64 0) (const u64 4)) "0123")', True)
emit_bool("(and (eq (str.byte_at ext (const u64 4)) (const u8 0)) (eq (str.byte_at ext (const u64 5)) (const u8 0)))", True)
emit_string('(match (call ftruncate_result tfd (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_bool("(call fsync tfd)", True)
emit_bool("(call fdatasync tfd)", True)
emit_string('(match (call fsync_result tfd) (ok v) (if v "ok" "no") (err e) (call error_name e))', "ok")
emit_string('(match (call fdatasync_result tfd) (ok v) (if v "ok" "no") (err e) (call error_name e))', "ok")
emit_bool("(call close_fd tfd)", True)
emit_bool(f'(call truncate "{trunc_path}" (const i64 2))', True)
emit_string(f'(call read_file "{trunc_path}")', "01")
emit_bool(f'(call truncate "{trunc_path}" (const i64 0))', True)
emit_string(f'(call read_file "{trunc_path}")', "")
emit_string(f'(match (call truncate_result "{trunc_path}" (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call truncate_result "{missing_path}" (const i64 1)) (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_string('(match (call truncate_result "" (const i64 1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string('(match (call truncate_result nul (const i64 1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string('(match (call truncate_result long (const i64 1)) (ok v) "OK" (err e) (call error_name e))', "ENAMETOOLONG")
emit_bool(f'(call truncate "{missing_path}" (const i64 1))', False)
emit_string("(call error_name (call last_error))", "ENOENT")
emit_bool("(call fsync (const i64 -1))", False)
emit_string("(call error_name (call last_error))", "EBADF")
emit_string('(match (call fsync_result (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EBADF")
emit_string('(match (call fdatasync_result (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EBADF")
emit_bool("(call ftruncate (const i64 -1) (const i64 0))", False)
emit_string("(call error_name (call last_error))", "EBADF")
emit_bool(f'(call sync_dir "{fx}")', True)
emit_string(f'(match (call sync_dir_result "{fx}") (ok v) (if v "ok" "no") (err e) (call error_name e))', "ok")
emit_bool(f'(call sync_dir "{trunc_path}")', False)
emit_string(f'(match (call sync_dir_result "{trunc_path}") (ok v) "OK" (err e) (call error_name e))', "ENOTDIR")
emit_string(f'(match (call sync_dir_result "{missing_path}") (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_string('(match (call sync_dir_result "") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_bool(f'(match (call open_dir_result "{fx}") (ok v) (call close_fd v) (err e) (const bool false))', True)
out(f'    (let dfd (call open_dir "{fx}"))')
emit_bool("(gt dfd (const i64 0))", True)
emit_bool("(call close_fd dfd)", True)
emit_bool(f'(lt (call open_dir "{trunc_path}") (const i64 0))', True)
emit_string("(call error_name (call last_error))", "ENOTDIR")

# --- append + permissions ---
start_section("t_append_perm")
out(f'    (let afd (call open_append_raw "{append_path}"))')
emit_i64('(call append_fd afd "one")', 3)
emit_i64('(call write_fd afd "two")', 3)
emit_bool("(call close_fd afd)", True)
emit_string(f'(call read_file "{append_path}")', "onetwo")
emit_bool(f'(call append_file "{append_path}" "!")', True)
emit_string(f'(call read_file "{append_path}")', "onetwo!")
emit_bool(f'(match (call append_file_result "{append_path}" "?") (ok v) v (err e) (const bool false))', True)
emit_string(f'(call read_file "{append_path}")', "onetwo!?")

emit_bool(f'(call chmod "{perm_path}" (const u32 384))', True)
emit_i64(f'(band (call mode "{perm_path}") (const i64 511))', 384)
out(f'    (let pfd (call open_rw "{perm_path}"))')
emit_bool("(call fchmod pfd (const u32 416))", True)
emit_i64(f'(band (call mode "{perm_path}") (const i64 511))', 416)
emit_bool("(call fchmod pfd (const u32 384))", True)
emit_bool("(match (call fchmod_result pfd (const u32 384)) (ok v) v (err e) (const bool false))", True)
emit_string("(match (call fchmod_result (const i64 -1) (const u32 384)) (ok v) \"OK\" (err e) (call error_name e))", "EBADF")
emit_bool("(call fchmod (const i64 -1) (const u32 420))", False)
emit_string("(call error_name (call last_error))", "EBADF")
emit_string(f'(match (call chmod_result "{missing_path}" (const u32 384)) (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_bool("(call close_fd pfd)", True)

emit_bool(f'(call chown "{perm_path}" (const i64 {uid}) (const i64 {gid}))', True)
emit_bool(f'(match (call chown_result "{perm_path}" (const i64 -1) (const i64 -1)) (ok v) v (err e) (const bool false))', True)
out(f'    (let cfd (call open_rw "{perm_path}"))')
emit_bool("(call fchown cfd (const i64 -1) (const i64 -1))", True)
emit_bool("(match (call fchown_result cfd (const i64 -1) (const i64 -1)) (ok v) v (err e) (const bool false))", True)
emit_string(f'(match (call chown_result "{missing_path}" (const i64 -1) (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_string('(match (call chown_result "" (const i64 -1) (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string(f'(match (call chown_result "{perm_path}" (const i64 -2) (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string("(match (call fchown_result (const i64 -1) (const i64 -1) (const i64 -1)) (ok v) \"OK\" (err e) (call error_name e))", "EBADF")
if perm_test:
    emit_string(f'(match (call chown_result "{perm_path}" (const i64 0) (const i64 -1)) (ok v) "OK" (err e) (call error_name e))', "EPERM")
    emit_string("(match (call fchown_result cfd (const i64 0) (const i64 -1)) (ok v) \"OK\" (err e) (call error_name e))", "EPERM")
emit_bool("(call close_fd cfd)", True)

# --- advisory locks (in-process) ---
start_section("t_locks")
emit_bool(f'(call write_file "{lock_path}" "lock")', True)
emit_bool(f'(call write_file "{other_lock}" "other")', True)
out(f'    (let l1 (call open_rw "{lock_path}"))')
out(f'    (let l2 (call open_rw "{lock_path}"))')
out(f'    (let l3 (call open_rw "{other_lock}"))')
emit_bool("(call flock_exclusive l1 (const bool true))", True)
emit_bool("(call flock_exclusive l2 (const bool true))", False)
emit_string("(call error_name (call last_error))", "EAGAIN")
emit_bool("(call flock_shared l2 (const bool true))", False)
emit_string("(call error_name (call last_error))", "EAGAIN")
emit_bool("(call flock_unlock l1)", True)
emit_bool("(call flock_shared l1 (const bool true))", True)
emit_bool("(call flock_shared l2 (const bool true))", True)
emit_bool("(call flock_unlock l2)", True)
emit_bool("(call flock_exclusive l1 (const bool true))", True)
emit_bool("(call flock_exclusive l2 (const bool true))", False)
emit_bool("(call flock_unlock l1)", True)
emit_bool("(call flock_exclusive l2 (const bool true))", True)
emit_bool("(call flock_unlock l2)", True)
emit_bool("(call flock l1 (const u32 16))", False)
emit_string("(call error_name (call last_error))", "EINVAL")
emit_string("(match (call flock_result l1 (call flock_sh)) (ok v) (if v \"ok\" \"no\") (err e) (call error_name e))", "ok")
emit_bool("(call flock_unlock l1)", True)
emit_bool("(call flock (const i64 -1) (call flock_ex))", False)
emit_string("(call error_name (call last_error))", "EBADF")
emit_string("(match (call flock_result (const i64 -1) (call flock_ex)) (ok v) \"OK\" (err e) (call error_name e))", "EBADF")
emit_bool("(call flock_exclusive l2 (const bool true))", True)
emit_bool("(call flock_exclusive l3 (const bool true))", True)
emit_bool("(call flock_unlock l3)", True)
emit_bool("(call close_fd l3)", True)
emit_bool("(call flock_unlock l2)", True)
emit_bool("(call close_fd l2)", True)
emit_bool("(call close_fd l1)", True)

out(f'    (let f1 (call open_rw "{lock_path}"))')
emit_bool("(call lock_exclusive f1 (const i64 0) (const i64 0) (const bool true))", True)
emit_i64("(call lock_query f1 (call f_wrclk) (const i64 0) (const i64 0))", 0)
emit_i64("(call fcntl_lock f1 (call f_setlk) (call f_wrclk) (const i64 0) (const i64 0))", 0)
emit_i64("(call lock_query f1 (call f_rdlck) (const i64 0) (const i64 0))", 0)
emit_bool("(call lock_shared f1 (const i64 0) (const i64 0) (const bool true))", True)
emit_bool("(call lock_unlock f1 (const i64 0) (const i64 0))", True)
emit_string("(match (call fcntl_lock_result f1 (call f_setlk) (call f_wrclk) (const i64 0) (const i64 0)) (ok v) (if (eq v (const i64 0)) \"ok\" \"bad\") (err e) (call error_name e))", "ok")
emit_string("(match (call fcntl_lock_result (const i64 -1) (call f_setlk) (call f_wrclk) (const i64 0) (const i64 0)) (ok v) \"OK\" (err e) (call error_name e))", "EBADF")
emit_string("(match (call fcntl_lock_result f1 (call f_setlk) (const u32 9) (const i64 0) (const i64 0)) (ok v) \"OK\" (err e) (call error_name e))", "EINVAL")
emit_string("(match (call fcntl_lock_result f1 (const u32 99) (call f_wrclk) (const i64 0) (const i64 0)) (ok v) \"OK\" (err e) (call error_name e))", "EINVAL")
emit_bool("(call close_fd f1)", True)

# --- realpath + atomic replace ---
start_section("t_atomic_realpath")
out(f'    (let nul (call read_file "{nul_file}"))')
out('    (let long (call repeat "a" (const u64 4097)))')
resolved = os.path.realpath(realinside)
emit_string(f'(match (call realpath_result "{linkdir}/inside.txt") (ok v) v (err e) (call error_name e))', resolved)
emit_string(f'(match (call canonical_result "{linkdir}/./inside.txt") (ok v) v (err e) (call error_name e))', resolved)
emit_string(f'(match (call realpath_result "{missing_path}") (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_string('(match (call realpath_result "") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string('(match (call realpath_result nul) (ok v) "OK" (err e) (call error_name e))', "EINVAL")

emit_bool(f'(call atomic_write "{atom_path}" "version1")', True)
emit_string(f'(call read_file "{atom_path}")', "version1")
emit_bool(f'(call chmod "{atom_path}" (const u32 384))', True)
emit_bool(f'(call atomic_write "{atom_path}" "version2")', True)
emit_string(f'(call read_file "{atom_path}")', "version2")
emit_i64(f'(band (call mode "{atom_path}") (const i64 511))', 384)
emit_string(f'(match (call atomic_write_result "{atom_path}" "") (ok v) (if v "ok" "no") (err e) (call error_name e))', "ok")
emit_string(f'(call read_file "{atom_path}")', "")
emit_string(f'(match (call atomic_write_result "{atom_path}" "v3") (ok v) (if v "ok" "no") (err e) (call error_name e))', "ok")
emit_string(f'(call read_file "{atom_path}")', "v3")
emit_string('(match (call atomic_write_result "" "x") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string('(match (call atomic_write_result nul "x") (ok v) "OK" (err e) (call error_name e))', "EINVAL")
emit_string('(match (call atomic_write_result long "x") (ok v) "OK" (err e) (call error_name e))', "ENAMETOOLONG")
emit_string(f'(match (call atomic_write_result "{fx}/nodir/x" "x") (ok v) "OK" (err e) (call error_name e))', "ENOENT")
emit_bool(f'(call atomic_write "{fx}/nodir/x" "x")', False)
emit_string(f'(match (call atomic_write_result "{atomdir_path}" "x") (ok v) "OK" (err e) (call error_name e))', "EISDIR")
emit_bool(f'(call is_dir "{atomdir_path}")', True)
emit_string(f'(call read_file "{atomdir_path}/keep.txt")', "keep")
if perm_test:
    emit_string(f'(match (call atomic_write_result "{ro_target}" "new") (ok v) "OK" (err e) (call error_name e))', "EACCES")
    emit_string(f'(call read_file "{ro_target}")', "old")

# concurrent atomic replace, pwrite and append
emit_bool(f'(call write_file "{pwrite_conc}" "")', True)
emit_bool(f'(call write_file "{append_conc}" "")', True)
emit_bool(f'(call write_file "{atomic_conc}" "init")', True)
for idx in range(4):
    out(f'    (let ah{idx} (call spawn_io_alloc (fnref atomic_writer) (const u64 {idx})))')
for idx in range(4):
    out(f'    (let ar{idx} (call join ah{idx}))')
    out(f'    (drop ar{idx})')
out(f'    (let afinal (call read_file "{atomic_conc}"))')
emit_bool('(or (str.eq afinal "AAAAAAAA") (or (str.eq afinal "BBBBBBBB") (or (str.eq afinal "CCCCCCCC") (str.eq afinal "DDDDDDDD"))))', True)
for idx in range(4):
    out(f'    (let ph{idx} (call spawn_io_alloc (fnref pwrite_writer) (const u64 {idx})))')
for idx in range(4):
    out(f'    (let pr{idx} (call join ph{idx}))')
    out(f'    (drop pr{idx})')
emit_string(f'(call read_file "{pwrite_conc}")', "AAAAAAAABBBBBBBBCCCCCCCCDDDDDDDD")
for idx in range(4):
    out(f'    (let ph2{idx} (call spawn_io_alloc (fnref append_writer) (const u64 {idx})))')
for idx in range(4):
    out(f'    (let pr2{idx} (call join ph2{idx}))')
    out(f'    (drop pr2{idx})')
out(f'    (let adata (call read_file "{append_conc}"))')
emit_i64("(cast wrap i64 (str.len adata))", 40)
out("    (let ai (const u64 0))")
out("    (let abad (const bool false))")
out("    (while (lt ai (const u64 40)) (do")
out("      (let b (str.byte_at adata ai))")
out("      (if (or (eq b (const u8 65)) (or (eq b (const u8 66)) (or (eq b (const u8 67)) (eq b (const u8 68))))) (do) (do (set abad (const bool true))))")
out("      (set ai (add ai (const u64 1)))))")
emit_bool("abad", False)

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
src = tmp / "fslocking.anl"
src.write_text(source)


def verify_artifacts(label):
    for p in fx.iterdir():
        if p.name.startswith(".anl-tmp-"):
            fail(f"{label}: leftover temp file {p.name}")
    if not atomdir_path.is_dir() or (atomdir_path / "keep.txt").read_text() != "keep":
        fail(f"{label}: atomic target directory was disturbed")
    if perm_test and ro_target.read_text() != "old":
        fail(f"{label}: read-only atomic target was modified")
    final = (atomic_conc).read_text()
    if final not in ("AAAAAAAA", "BBBBBBBB", "CCCCCCCC", "DDDDDDDD"):
        fail(f"{label}: concurrent atomic final content {final!r}")
    if (pwrite_conc).read_text() != "AAAAAAAABBBBBBBBCCCCCCCCDDDDDDDD":
        fail(f"{label}: concurrent pwrite result mismatch")
    adata = (append_conc).read_text()
    if len(adata) != 40 or any(c not in "ABCD" for c in adata):
        fail(f"{label}: concurrent append result mismatch {adata!r}")


def check_backends(name, source_path, expected_bytes, artifacts=False):
    checked = run([str(ANLANG), "check", str(source_path)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    reset_fixtures()
    interp = run([str(ANLANG), "run", str(source_path)])
    out = interp.stdout
    if out == expected_bytes + b"0\n":
        out = expected_bytes
    if interp.returncode != 0 or out != expected_bytes or interp.stderr.strip():
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={out!r}",
             f"stderr={interp.stderr!r}")
    if artifacts:
        verify_artifacts(f"{name}:interp")
    reset_fixtures()
    exe = tmp / name
    built = run([str(ANLANG), "build", str(source_path), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    if native.returncode != 0 or native.stdout != expected_bytes or native.stderr.strip():
        fail(f"{name}: native mismatch",
             f"rc={native.returncode}",
             f"stdout={native.stdout!r}",
             f"stderr={native.stderr!r}")
    if artifacts:
        verify_artifacts(f"{name}:native")


ok = False
try:
    check_backends("fslocking", src, expected, artifacts=True)

    # --- cross-process lock conflicts (POSIX flock + fcntl record locks) ---
    probe_file = tmp / "probe.lock"
    probe_file.write_text("probe")
    probe_src = tmp / "probe.anl"

    def run_probe_both(name, source_path):
        checked = run([str(ANLANG), "check", str(source_path)])
        if checked.returncode != 0 or checked.stderr.strip():
            fail(f"{name}: check failed", checked.stdout, checked.stderr)
        exe = tmp / f"{name}_bin"
        built = run([str(ANLANG), "build", str(source_path), "-o", str(exe)])
        if built.returncode != 0:
            fail(f"{name}: build failed", built.stdout, built.stderr)
        ri = run([str(ANLANG), "run", str(source_path)])
        if ri.returncode != 0 or ri.stderr.strip():
            fail(f"{name}: interp failed", ri.stdout, ri.stderr)
        rn = run([str(exe)], env=asan_env())
        check_asan_stderr(name, rn.stderr)
        if rn.returncode != 0 or rn.stderr.strip():
            fail(f"{name}: native failed", rn.stdout, rn.stderr)
        return ri.stdout, rn.stdout

    def probe_lines(data, expected_len, is_interp):
        lines = data.decode("utf-8", "replace").splitlines()
        if is_interp and len(lines) == expected_len + 1 and lines[-1] == "0":
            lines = lines[:-1]
        return lines

    flock_probe_src = tmp / "probe_flock.anl"
    flock_probe_src.write_text(f'''(anl 1 (module probe_flock)
  (import "{ROOT}/lib/std/fs.anl" (only open_rw close_fd flock_exclusive flock_unlock last_error))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let fd (call open_rw "{probe_file}"))
    (if (lt fd (const i64 0))
      (do (call println_bool (const bool false)) (call println_i64 (const i64 -1)))
      (do
        (let ok (call flock_exclusive fd (const bool true)))
        (call println_bool ok)
        (if ok
          (do (call println_i64 (const i64 0)))
          (do (call println_i64 (call last_error))))
        (if ok
          (do
            (let u (call flock_unlock fd))
            (drop u))
          (do))
        (let cl (call close_fd fd))
        (drop cl)))
    (return (const u32 0))))
''')

    fcntl_probe_src = tmp / "probe_fcntl.anl"
    fcntl_probe_src.write_text(f'''(anl 1 (module probe_fcntl)
  (import "{ROOT}/lib/std/fs.anl" (only open_rw close_fd lock_exclusive lock_unlock lock_query last_error))
  (import "{ROOT}/lib/std/os.anl" (only f_wrclk))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let fd (call open_rw "{probe_file}"))
    (if (lt fd (const i64 0))
      (do
        (call println_bool (const bool false))
        (call println_i64 (const i64 -1))
        (call println_i64 (const i64 -1)))
      (do
        (let ok (call lock_exclusive fd (const i64 0) (const i64 0) (const bool true)))
        (call println_bool ok)
        (if ok
          (do (call println_i64 (const i64 0)))
          (do (call println_i64 (call last_error))))
        (call println_i64 (call lock_query fd (call f_wrclk) (const i64 0) (const i64 0)))
        (if ok
          (do
            (let u (call lock_unlock fd (const i64 0) (const i64 0)))
            (drop u))
          (do))
        (let cl (call close_fd fd))
        (drop cl)))
    (return (const u32 0))))
''')

    # flock conflict
    hfd = os.open(probe_file, os.O_RDWR)
    fcntl.flock(hfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        io_txt, nat_txt = run_probe_both("probe_flock", flock_probe_src)
    finally:
        os.close(hfd)
    ilines = probe_lines(io_txt, 2, True)
    nlines = probe_lines(nat_txt, 2, False)
    if (ilines != nlines or len(ilines) != 2 or ilines[0] != "false"
            or not ilines[1].isdigit() or int(ilines[1]) not in (11, 13)):
        fail("probe_flock: held-lock mismatch", io_txt, nat_txt)
    io_txt, nat_txt = run_probe_both("probe_flock_free", flock_probe_src)
    ilines = probe_lines(io_txt, 2, True)
    nlines = probe_lines(nat_txt, 2, False)
    if ilines != nlines or ilines != ["true", "0"]:
        fail("probe_flock: released-lock mismatch", io_txt, nat_txt)

    # fcntl POSIX record-lock conflict
    hfd = os.open(probe_file, os.O_RDWR)
    os.lseek(hfd, 0, os.SEEK_SET)
    fcntl.lockf(hfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        io_txt, nat_txt = run_probe_both("probe_fcntl", fcntl_probe_src)
    finally:
        os.close(hfd)
    ilines = probe_lines(io_txt, 3, True)
    nlines = probe_lines(nat_txt, 3, False)
    if (ilines != nlines or len(ilines) != 3 or ilines[0] != "false"
            or not ilines[1].isdigit() or int(ilines[1]) not in (11, 13)
            or ilines[2] != "2"):
        fail("probe_fcntl: held-lock mismatch", io_txt, nat_txt)
    io_txt, nat_txt = run_probe_both("probe_fcntl_free", fcntl_probe_src)
    ilines = probe_lines(io_txt, 3, True)
    nlines = probe_lines(nat_txt, 3, False)
    if ilines != nlines or ilines != ["true", "0", "0"]:
        fail("probe_fcntl: released-lock mismatch", io_txt, nat_txt)

    print("fs locking smoke ok")
    ok = True
finally:
    if ro_dir.exists():
        try:
            os.chmod(ro_dir, 0o755)
        except OSError:
            pass
    shutil.rmtree(tmp, ignore_errors=True)
if not ok:
    sys.exit(1)
