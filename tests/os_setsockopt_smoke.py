#!/usr/bin/env python3
"""Verify std.os setsockopt and SOL_SOCKET/optname constants on both backends.

Positives: loopback TCP with two SO_REUSEPORT listeners bound to the same
port where both listeners accept connections, SO_REUSEADDR/SO_KEEPALIVE
setsockopt success, and option value 0 disabling a boolean option.
Negatives/boundaries: fd < 0 and closed fd map to EBADF, unsupported
level/optname/optval map to EINVAL, and missing io effect/type/arity
diagnostics are rejected. Native binaries run under ASan/LSan preload.
"""
import os
import re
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


def check_backends(name, src, expected):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    interp_out = interp.stdout
    if interp_out == expected + b"0\n":
        interp_out = expected
    if interp.returncode != 0 or interp_out != expected or interp.stderr.strip():
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={interp_out!r}",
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
    if native.stdout.splitlines() != interp_out.splitlines():
        fail(f"{name}: backend stdout differs line-by-line",
             interp_out, native.stdout)


def expect_reject(label, source, code, message):
    src = tmp / f"{label}.anl"
    src.write_text(source)
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(src)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or code not in combined or message not in combined:
            fail(f"{label}: {cmd} expected {code} + {message!r}",
                 f"rc={r.returncode}", combined)


tmp = Path(tempfile.mkdtemp(prefix="anlsetsockopt-"))
try:
    src = tmp / "os_setsockopt.anl"
    src.write_text(f'''(anl 1 (module ossetsockopttest)
  (import "{ROOT}/lib/std/os.anl"
    (only socket_stream setsockopt bind_v4 listen accept connect_v4
          local_port fd_close epoll_create epoll_add epoll_wait read_event
          af_inet sol_socket so_reuseaddr so_reuseport so_keepalive errno))
  (import "{ROOT}/lib/std/errno.anl" (only ebadf einval eagain einprogress))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn test_constants
    (params)
    (ret unit)
    (effects abort)
    (call assert_eq_u32 (call sol_socket) (const u32 1))
    (call assert_eq_u32 (call so_reuseaddr) (const u32 2))
    (call assert_eq_u32 (call so_reuseport) (const u32 15))
    (call assert_eq_u32 (call so_keepalive) (const u32 9))
    (return (const unit)))

  (fn test_reuseaddr
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call socket_stream (call af_inet)))
    (call assert_true (gt fd (const i64 0)))
    (call assert_eq_i64
      (call setsockopt fd (call sol_socket) (call so_reuseaddr) (const u32 1))
      (const i64 0))
    (call assert_eq_i64
      (call setsockopt fd (call sol_socket) (call so_reuseaddr) (const u32 0))
      (const i64 0))
    (call assert_eq_i64
      (call setsockopt fd (call sol_socket) (call so_keepalive) (const u32 1))
      (const i64 0))
    (call assert_true (call bind_v4 fd "127.0.0.1" (const u32 0)))
    (call assert_true (call listen fd (const u32 8)))
    (call assert_true (call fd_close fd))
    (call println_string "reuseaddr=ok")
    (return (const unit)))

  (fn test_reuseport
    (params)
    (ret unit)
    (effects io alloc abort)
    (let l1 (call socket_stream (call af_inet)))
    (call assert_true (gt l1 (const i64 0)))
    (call assert_eq_i64
      (call setsockopt l1 (call sol_socket) (call so_reuseport) (const u32 1))
      (const i64 0))
    (call assert_true (call bind_v4 l1 "127.0.0.1" (const u32 0)))
    (let port (call local_port l1))
    (call assert_true (gt port (const i64 0)))
    (call assert_true (call listen l1 (const u32 8)))
    (let l2 (call socket_stream (call af_inet)))
    (call assert_true (gt l2 (const i64 0)))
    (call assert_eq_i64
      (call setsockopt l2 (call sol_socket) (call so_reuseport) (const u32 1))
      (const i64 0))
    (call assert_true (call bind_v4 l2 "127.0.0.1" (cast wrap u32 port)))
    (call assert_eq_i64 (call local_port l2) port)
    (call assert_true (call listen l2 (const u32 8)))
    (let ep (call epoll_create))
    (call assert_true (gt ep (const i64 0)))
    (call assert_true (call epoll_add ep l1 (call read_event) (const u64 1)))
    (call assert_true (call epoll_add ep l2 (call read_event) (const u64 2)))
    (let got1 (const i64 0))
    (let got2 (const i64 0))
    (let tries (const i64 0))
    (while (and (lt tries (const i64 128))
                (or (eq got1 (const i64 0)) (eq got2 (const i64 0))))
      (do
        (let c (call socket_stream (call af_inet)))
        (call assert_true (gt c (const i64 0)))
        (let cr (call connect_v4 c "127.0.0.1" (cast wrap u32 port)))
        (if (lt cr (const i64 0))
          (do
            (let ce (call errno))
            (call assert_true
              (or (eq ce (call einprogress)) (eq ce (call eagain)))))
          (do))
        (let waits (const i64 0))
        (let got_this (const bool false))
        (while (and (not got_this) (lt waits (const i64 4)))
          (do
            (let n (call epoll_wait ep (const i64 2000)))
            (let a1 (call accept l1))
            (let a2 (call accept l2))
            (if (gt a1 (const i64 0))
              (do
                (call assert_true (call fd_close a1))
                (set got1 (add got1 (const i64 1)))
                (set got_this (const bool true)))
              (do))
            (if (gt a2 (const i64 0))
              (do
                (call assert_true (call fd_close a2))
                (set got2 (add got2 (const i64 1)))
                (set got_this (const bool true)))
              (do))
            (set waits (add waits (const i64 1)))))
        (call assert_true (call fd_close c))
        (set tries (add tries (const i64 1)))))
    (call assert_true (gt got1 (const i64 0)))
    (call assert_true (gt got2 (const i64 0)))
    (call assert_true (call fd_close l1))
    (call assert_true (call fd_close l2))
    (call assert_true (call fd_close ep))
    (call println_string "reuseport=ok")
    (return (const unit)))

  (fn test_invalid
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call socket_stream (call af_inet)))
    (call assert_true (gt fd (const i64 0)))
    (let r1 (call setsockopt (const i64 -1) (call sol_socket)
                             (call so_reuseaddr) (const u32 1)))
    (let e1 (call errno))
    (call assert_eq_i64 r1 (const i64 -1))
    (call assert_eq_i64 e1 (call ebadf))
    (let closed (call socket_stream (call af_inet)))
    (call assert_true (gt closed (const i64 0)))
    (call assert_true (call fd_close closed))
    (let r2 (call setsockopt closed (call sol_socket)
                             (call so_reuseaddr) (const u32 1)))
    (let e2 (call errno))
    (call assert_eq_i64 r2 (const i64 -1))
    (call assert_eq_i64 e2 (call ebadf))
    (let r3 (call setsockopt fd (const u32 0)
                             (call so_reuseaddr) (const u32 1)))
    (let e3 (call errno))
    (call assert_eq_i64 r3 (const i64 -1))
    (call assert_eq_i64 e3 (call einval))
    (let r4 (call setsockopt fd (const u32 999)
                             (call so_reuseaddr) (const u32 1)))
    (let e4 (call errno))
    (call assert_eq_i64 r4 (const i64 -1))
    (call assert_eq_i64 e4 (call einval))
    (let r5 (call setsockopt fd (call sol_socket)
                             (const u32 0) (const u32 1)))
    (let e5 (call errno))
    (call assert_eq_i64 r5 (const i64 -1))
    (call assert_eq_i64 e5 (call einval))
    (let r6 (call setsockopt fd (call sol_socket)
                             (const u32 999) (const u32 1)))
    (let e6 (call errno))
    (call assert_eq_i64 r6 (const i64 -1))
    (call assert_eq_i64 e6 (call einval))
    (let r7 (call setsockopt fd (call sol_socket)
                             (call so_reuseaddr) (const u32 2)))
    (let e7 (call errno))
    (call assert_eq_i64 r7 (const i64 -1))
    (call assert_eq_i64 e7 (call einval))
    (let r8 (call setsockopt fd (call sol_socket)
                             (call so_reuseport) (const u32 4294967295)))
    (let e8 (call errno))
    (call assert_eq_i64 r8 (const i64 -1))
    (call assert_eq_i64 e8 (call einval))
    (call assert_true (call fd_close fd))
    (call println_string "invalid=ok")
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call test_constants)
    (call test_reuseaddr)
    (call test_reuseport)
    (call test_invalid)
    (call println_string "os setsockopt smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"reuseaddr=ok",
        b"reuseport=ok",
        b"invalid=ok",
        b"os setsockopt smoke ok",
    ]) + b"\n"
    check_backends("os_setsockopt", src, expected)

    # Thin std.os wrappers must remain safe (no unsafe/ptr.* escape).
    os_src = (ROOT / "lib" / "std" / "os.anl").read_text()
    if "ptr." in os_src or "(unsafe" in os_src:
        fail("std.os contains escaping primitive (unsafe/ptr.)")
    for fname in ("setsockopt", "sol_socket", "so_reuseaddr",
                  "so_reuseport", "so_keepalive"):
        m = re.search(rf"\(fn {fname}\b.*?\n\n", os_src, re.S)
        if m is None:
            fail(f"std.os wrapper missing: {fname}")
        if "unsafe" in m.group(0) or "ptr." in m.group(0):
            fail(f"std.os wrapper {fname} uses unsafe/ptr.*")

    # Missing io effect on the core op must fail with E_EFFECT_MISMATCH.
    expect_reject(
        "setsockopt_bad_effect",
        '''(anl 1 (module setsockoptbadeffect)
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (os.setsockopt fd (os.sol_socket) (os.so_reuseaddr) (const u32 1)))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")

    # Wrong operand types must fail with E_TYPE_MISMATCH.
    expect_reject(
        "setsockopt_bad_type",
        '''(anl 1 (module setsockoptbadtype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt fd (const i64 1) (os.so_reuseaddr) (const u32 1)))))
''',
        "E_TYPE_MISMATCH",
        "os.setsockopt requires i64 fd, u32 level, u32 optname, u32 optval")

    # Wrong arity must fail with E_TYPE_INVALID.
    expect_reject(
        "setsockopt_bad_arity",
        '''(anl 1 (module setsockoptbadarity)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt fd (os.sol_socket) (os.so_reuseaddr)))))
''',
        "E_TYPE_INVALID", "os.setsockopt takes fd, level, optname, optval")

    expect_reject(
        "socket_const_bad_arity",
        '''(anl 1 (module socketconstbadarity)
  (fn bad (params) (ret u32) (effects)
    (return (os.so_reuseport (const u32 1)))))
''',
        "E_TYPE_INVALID", "os socket constant op takes no operands")

    print("os setsockopt smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
