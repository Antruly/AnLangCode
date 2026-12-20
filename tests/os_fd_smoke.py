#!/usr/bin/env python3
"""Verify std.os pipe/dup/dup2/fcntl primitives on interpreter and native."""
import os, shutil, subprocess, sys, tempfile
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


def check_backends(name, src, expected):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    out = interp.stdout
    if out == expected + b"0\n":
        out = expected
    if interp.returncode != 0 or out != expected or interp.stderr.strip():
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={out!r}",
             f"stderr={interp.stderr!r}")
    exe = tmp / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    if native.returncode != 0 or native.stdout != expected or native.stderr.strip():
        fail(f"{name}: native mismatch",
             f"rc={native.returncode}",
             f"stdout={native.stdout!r}",
             f"stderr={native.stderr!r}")


tmp = Path(tempfile.mkdtemp(prefix="anlfdsmoke-"))
try:
    fresh = tmp / "os_fd_fresh.anl"
    fresh.write_text(f'''(anl 1 (module osfdfresh)
  (import "{ROOT}/lib/std/os.anl" (only pipe_write))
  (import "{ROOT}/lib/std/testing.anl" (only assert_eq_i64))
  (fn main (params) (ret u32) (effects io abort)
    (call assert_eq_i64 (call pipe_write) (const i64 -1))
    (return (const u32 0))))
''')
    check_backends("os_fd_fresh", fresh, b"")

    main_src = tmp / "os_fd.anl"
    main_src.write_text(f'''(anl 1 (module osfdtest)
  (import "{ROOT}/lib/std/os.anl" (only pipe pipe_write dup dup2 fcntl fd_set_cloexec fd_get_cloexec fd_set_nonblock fd_close read write errno f_getfd f_setfd f_getfl f_setfl fd_cloexec f_dupfd_cloexec))
  (import "{ROOT}/lib/std/testing.anl" (only assert_true assert_false assert_eq_i64 assert_eq_u32 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn test_constants
    (params)
    (ret unit)
    (effects abort)
    (call assert_eq_u32 (call f_getfd) (const u32 1))
    (call assert_eq_u32 (call f_setfd) (const u32 2))
    (call assert_eq_u32 (call f_getfl) (const u32 3))
    (call assert_eq_u32 (call f_setfl) (const u32 4))
    (call assert_eq_u32 (call fd_cloexec) (const u32 1))
    (call assert_eq_u32 (call f_dupfd_cloexec) (const u32 1030))
    (return (const unit)))
  (fn test_pipe
    (params)
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (call assert_true (ge rfd (const i64 0)))
    (let wfd (call pipe_write))
    (call assert_true (ge wfd (const i64 0)))
    (call assert_true (ne rfd wfd))
    (call assert_eq_i64 (call write wfd "ping") (const i64 4))
    (call assert_eq_string (call read rfd (const u64 16)) "ping")
    (let rfd2 (call pipe))
    (call assert_true (ge rfd2 (const i64 0)))
    (let wfd2 (call pipe_write))
    (call assert_true (ge wfd2 (const i64 0)))
    (call assert_true (ne rfd2 wfd2))
    (call assert_true (ne wfd2 wfd))
    (call assert_eq_i64 (call write wfd2 "pong") (const i64 4))
    (call assert_eq_string (call read rfd2 (const u64 16)) "pong")
    (call assert_true (call fd_close wfd2))
    (call assert_true (call fd_close rfd2))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (call println_string "os-fd-pipe-end")
    (return (const unit)))
  (fn test_dup
    (params)
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (ge rfd (const i64 0)))
    (call assert_true (ge wfd (const i64 0)))
    (let dfd (call dup wfd))
    (call assert_true (ge dfd (const i64 0)))
    (call assert_true (ne dfd wfd))
    (call assert_eq_i64 (call write dfd "dup") (const i64 3))
    (call assert_eq_string (call read rfd (const u64 16)) "dup")
    (call assert_true (call fd_close dfd))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (return (const unit)))
  (fn test_dup2
    (params)
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (ge rfd (const i64 0)))
    (call assert_eq_i64 (call dup2 wfd (const i64 20)) (const i64 20))
    (call assert_eq_i64 (call write (const i64 20) "d2") (const i64 2))
    (call assert_eq_string (call read rfd (const u64 16)) "d2")
    (call assert_true (call fd_close (const i64 20)))
    (call assert_eq_i64 (call dup2 (const i64 3) (const i64 3)) (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (return (const unit)))
  (fn test_fcntl
    (params)
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (let flags0 (call fcntl wfd (call f_getfl) (const i64 0)))
    (call assert_true (ge flags0 (const i64 0)))
    (call assert_eq_i64 (call fcntl wfd (call f_getfl) (const i64 0)) flags0)
    (call assert_true (call fd_set_nonblock wfd))
    (let flags1 (call fcntl wfd (call f_getfl) (const i64 0)))
    (call assert_eq_i64 (band flags1 (const i64 2048)) (const i64 2048))
    (call assert_true (call fd_set_cloexec wfd))
    (let fdflags (call fd_get_cloexec wfd))
    (call assert_true (ge fdflags (const i64 0)))
    (call assert_eq_i64 (band fdflags (const i64 1)) (const i64 1))
    (call assert_eq_i64 (call fcntl wfd (call f_getfd) (const i64 0)) fdflags)
    (call assert_false (call fd_set_cloexec (const i64 -1)))
    (call assert_true (gt (call errno) (const i64 0)))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (return (const unit)))
  (fn test_invalid
    (params)
    (ret unit)
    (effects io abort)
    (call assert_eq_i64 (call dup (const i64 -1)) (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))
    (call assert_eq_i64 (call dup2 (const i64 -1) (const i64 25)) (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))
    (call assert_eq_i64 (call fcntl (const i64 -1) (call f_getfd) (const i64 0)) (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))
    (return (const unit)))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call println_string "os-fd-sentinel-start")
    (call assert_eq_i64 (call pipe_write) (const i64 -1))
    (call test_constants)
    (call test_pipe)
    (call test_dup)
    (call test_dup2)
    (call test_fcntl)
    (call test_invalid)
    (call println_string "os-fd-sentinel-end")
    (call println_string "os fd smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"os-fd-sentinel-start",
        b"os-fd-pipe-end",
        b"os-fd-sentinel-end",
        b"os fd smoke ok",
    ]) + b"\n"
    check_backends("os_fd", main_src, expected)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("os fd smoke ok")
