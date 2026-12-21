#!/usr/bin/env python3
"""Verify std.os zero-copy bytes-handle I/O primitives on interpreter and native."""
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


tmp = Path(tempfile.mkdtemp(prefix="anloszcopy-"))
try:
    read_path = tmp / "read_input.bin"
    read_path.write_bytes(b"0123456789")
    write_path = tmp / "write_output.bin"
    validate_path = tmp / "validate_scratch.bin"
    missing_path = tmp / "missing.bin"

    src = tmp / "os_zero_copy.anl"
    src.write_text(f'''(anl 1 (module oszerocopy)
  (import "{ROOT}/lib/std/os.anl" (only file_open_read file_open_write file_open_append fd_close read_into write_from recv_into send_from read errno socket_stream bind_v4 listen accept connect_v4 local_port socket_error shutdown epoll_create epoll_add epoll_wait read_event write_event af_inet shut_write))
  (import "{ROOT}/lib/std/errno.anl" (only einval ebadf enoent eagain einprogress))
  (import "{ROOT}/lib/std/testing.anl" (only assert_true assert_eq_i64 assert_eq_u64 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_u64))
  (fn wait_fd
    (params (fd i64) (events u32) (timeout_ms i64))
    (ret bool)
    (effects io abort)
    (let ep (call epoll_create))
    (call assert_true (gt ep (const i64 0)))
    (let added (call epoll_add ep fd events (const u64 1)))
    (call assert_true added)
    (let n (call epoll_wait ep timeout_ms))
    (let closed (call fd_close ep))
    (call assert_true closed)
    (return (gt n (const i64 0))))
  (fn recv_n
    (params (fd i64) (h i64) (off u64) (need u64))
    (ret u64)
    (effects io alloc abort)
    (let got (const u64 0))
    (while (lt got need)
      (do
        (call assert_true (call wait_fd fd (call read_event) (const i64 2000)))
        (let r (call recv_into fd h (add off got) (sub need got)))
        (call assert_true (gt r (const i64 0)))
        (let n (cast wrap u64 r))
        (call assert_true (not (gt n (sub need got))))
        (set got (add got n))))
    (return got))
  (fn test_read_into
    (params)
    (ret unit)
    (effects io alloc abort)
    (let h (bytes.new (const u64 16)))
    (let ap (bytes.append_str h "AAAAAAAAAAAAAAAA"))
    (let fd (call file_open_read "{read_path}"))
    (call assert_true (gt fd (const i64 0)))
    (let n1 (call read_into fd h (const u64 4) (const u64 4)))
    (call assert_eq_i64 n1 (const i64 4))
    (call assert_eq_u64 (bytes.len h) (const u64 16))
    (call assert_eq_string (bytes.slice_to_string h (const u64 0) (const u64 4)) "AAAA")
    (call assert_eq_string (bytes.slice_to_string h (const u64 4) (const u64 4)) "0123")
    (call assert_eq_string (bytes.slice_to_string h (const u64 8) (const u64 4)) "AAAA")
    (call assert_eq_string (bytes.slice_to_string h (const u64 12) (const u64 4)) "AAAA")
    (let n2 (call read_into fd h (const u64 8) (const u64 4)))
    (call assert_eq_i64 n2 (const i64 4))
    (call assert_eq_string (bytes.to_string h) "AAAA01234567AAAA")
    (call assert_eq_u64 (bytes.len h) (const u64 16))
    (let n3 (call read_into fd h (const u64 12) (const u64 4)))
    (call assert_eq_i64 n3 (const i64 2))
    (call assert_eq_string (bytes.slice_to_string h (const u64 12) (const u64 4)) "89AA")
    (let n4 (call read_into fd h (const u64 0) (const u64 4)))
    (call assert_eq_i64 n4 (const i64 0))
    (call assert_eq_u64 (bytes.len h) (const u64 16))
    (let closed (call fd_close fd))
    (call assert_true closed)
    (call println_string "read_into=ok")
    (call println_i64 n1)
    (call println_i64 n2)
    (call println_i64 n3)
    (call println_i64 n4)
    (bytes.free h)
    (return (const unit)))
  (fn test_write_from
    (params)
    (ret unit)
    (effects io alloc abort)
    (let h (bytes.new (const u64 16)))
    (let ap (bytes.append_str h "HEADERDATA"))
    (let fd (call file_open_write "{write_path}"))
    (call assert_true (gt fd (const i64 0)))
    (let n1 (call write_from fd h (const u64 6) (const u64 4)))
    (call assert_eq_i64 n1 (const i64 4))
    (let n2 (call write_from fd h (const u64 0) (const u64 4)))
    (call assert_eq_i64 n2 (const i64 4))
    (let c1 (call fd_close fd))
    (call assert_true c1)
    (let r (call file_open_read "{write_path}"))
    (call assert_true (gt r (const i64 0)))
    (call assert_eq_string (call read r (const u64 64)) "DATAHEAD")
    (let c2 (call fd_close r))
    (call assert_true c2)
    (let fa (call file_open_append "{write_path}"))
    (call assert_true (gt fa (const i64 0)))
    (let n3 (call write_from fa h (const u64 6) (const u64 4)))
    (call assert_eq_i64 n3 (const i64 4))
    (let n4 (call write_from fa h (const u64 8) (const u64 2)))
    (call assert_eq_i64 n4 (const i64 2))
    (let c3 (call fd_close fa))
    (call assert_true c3)
    (let r2 (call file_open_read "{write_path}"))
    (call assert_true (gt r2 (const i64 0)))
    (call assert_eq_string (call read r2 (const u64 64)) "DATAHEADDATATA")
    (let c4 (call fd_close r2))
    (call assert_true c4)
    (call println_string "write_from=ok")
    (call println_i64 n1)
    (call println_i64 n2)
    (call println_i64 n4)
    (bytes.free h)
    (return (const unit)))
  (fn test_socket
    (params)
    (ret unit)
    (effects io alloc abort)
    (let listener (call socket_stream (call af_inet)))
    (call assert_true (gt listener (const i64 0)))
    (let bound (call bind_v4 listener "127.0.0.1" (const u32 0)))
    (call assert_true bound)
    (let port (call local_port listener))
    (call assert_true (gt port (const i64 0)))
    (let port_u32 (cast wrap u32 port))
    (let listening (call listen listener (const u32 8)))
    (call assert_true listening)
    (let client (call socket_stream (call af_inet)))
    (call assert_true (gt client (const i64 0)))
    (let cr (call connect_v4 client "127.0.0.1" port_u32))
    (let cerr (call errno))
    (call assert_true (or (eq cr (const i64 0))
                          (and (eq cr (const i64 -1)) (eq cerr (call einprogress)))))
    (call assert_true (call wait_fd client (call write_event) (const i64 2000)))
    (call assert_eq_i64 (call socket_error client) (const i64 0))
    (call assert_true (call wait_fd listener (call read_event) (const i64 2000)))
    (let server (call accept listener))
    (call assert_true (gt server (const i64 0)))
    (let hp (bytes.new (const u64 16)))
    (let hpap (bytes.append_str hp "ABCDEFGHIJKLMNOP"))
    (let s1 (call send_from client hp (const u64 0) (const u64 8)))
    (call assert_eq_i64 s1 (const i64 8))
    (let s2 (call send_from client hp (const u64 8) (const u64 8)))
    (call assert_eq_i64 s2 (const i64 8))
    (let hs (bytes.new (const u64 16)))
    (let hsap (bytes.append_str hs "0000000000000000"))
    (let g1 (call recv_n server hs (const u64 0) (const u64 5)))
    (call assert_eq_u64 g1 (const u64 5))
    (let g2 (call recv_n server hs (const u64 5) (const u64 5)))
    (call assert_eq_u64 g2 (const u64 5))
    (let g3 (call recv_n server hs (const u64 10) (const u64 6)))
    (call assert_eq_u64 g3 (const u64 6))
    (call assert_eq_string (bytes.to_string hs) "ABCDEFGHIJKLMNOP")
    (let eg_r (call recv_into server hs (const u64 0) (const u64 4)))
    (let eg_e (call errno))
    (call assert_eq_i64 eg_r (const i64 -1))
    (call assert_eq_i64 eg_e (call eagain))
    (let sh (call shutdown client (call shut_write)))
    (call assert_true sh)
    (call assert_true (call wait_fd server (call read_event) (const i64 2000)))
    (let eof_r (call recv_into server hs (const u64 0) (const u64 4)))
    (call assert_eq_i64 eof_r (const i64 0))
    (call assert_eq_u64 (bytes.len hs) (const u64 16))
    (call println_string "socket=ok")
    (call println_u64 g1)
    (call println_u64 g2)
    (call println_u64 g3)
    (let c1 (call fd_close server))
    (call assert_true c1)
    (let c2 (call fd_close client))
    (call assert_true c2)
    (let c3 (call fd_close listener))
    (call assert_true c3)
    (bytes.free hp)
    (bytes.free hs)
    (return (const unit)))
  (fn test_validation
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call file_open_write "{validate_path}"))
    (call assert_true (gt fd (const i64 0)))
    (let h (bytes.new (const u64 8)))
    (let hap (bytes.append_str h "ABCDEFGH"))
    (let m (call file_open_read "{missing_path}"))
    (let me (call errno))
    (call assert_eq_i64 m (const i64 -1))
    (call assert_eq_i64 me (call enoent))
    (let r0 (call read_into fd (const i64 0) (const u64 0) (const u64 1)))
    (let e0 (call errno))
    (call assert_eq_i64 r0 (const i64 -1))
    (call assert_eq_i64 e0 (call einval))
    (let rf (call write_from fd (const i64 12345) (const u64 0) (const u64 1)))
    (let ef (call errno))
    (call assert_eq_i64 rf (const i64 -1))
    (call assert_eq_i64 ef (call einval))
    (let rn (call recv_into fd (const i64 -1) (const u64 0) (const u64 1)))
    (let en (call errno))
    (call assert_eq_i64 rn (const i64 -1))
    (call assert_eq_i64 en (call einval))
    (let hf (bytes.new (const u64 4)))
    (let hfa (bytes.append_str hf "abcd"))
    (bytes.free hf)
    (let rs (call send_from fd hf (const u64 0) (const u64 1)))
    (let es (call errno))
    (call assert_eq_i64 rs (const i64 -1))
    (call assert_eq_i64 es (call einval))
    (let pri (call read_into (const i64 -1) (const i64 0) (const u64 0) (const u64 1)))
    (let prie (call errno))
    (call assert_eq_i64 pri (const i64 -1))
    (call assert_eq_i64 prie (call einval))
    (let ro (call write_from fd h (const u64 9) (const u64 0)))
    (let roe (call errno))
    (call assert_eq_i64 ro (const i64 -1))
    (call assert_eq_i64 roe (call einval))
    (let rr (call recv_into fd h (const u64 8) (const u64 1)))
    (let rre (call errno))
    (call assert_eq_i64 rr (const i64 -1))
    (call assert_eq_i64 rre (call einval))
    (let of (call send_from fd h (const u64 18446744073709551615) (const u64 1)))
    (let ofe (call errno))
    (call assert_eq_i64 of (const i64 -1))
    (call assert_eq_i64 ofe (call einval))
    (let of2 (call read_into fd h (const u64 18446744073709551615) (const u64 18446744073709551615)))
    (let of2e (call errno))
    (call assert_eq_i64 of2 (const i64 -1))
    (call assert_eq_i64 of2e (call einval))
    (let m2 (call file_open_read "{missing_path}"))
    (let m2e (call errno))
    (call assert_eq_i64 m2 (const i64 -1))
    (call assert_eq_i64 m2e (call enoent))
    (let z1 (call write_from fd h (const u64 8) (const u64 0)))
    (let z1e (call errno))
    (call assert_eq_i64 z1 (const i64 0))
    (call assert_eq_i64 z1e (call enoent))
    (let z2 (call read_into (const i64 -1) h (const u64 0) (const u64 0)))
    (let z2e (call errno))
    (call assert_eq_i64 z2 (const i64 0))
    (call assert_eq_i64 z2e (call enoent))
    (let z3 (call recv_into fd h (const u64 8) (const u64 0)))
    (let z3e (call errno))
    (call assert_eq_i64 z3 (const i64 0))
    (call assert_eq_i64 z3e (call enoent))
    (let z4 (call send_from fd h (const u64 4) (const u64 0)))
    (let z4e (call errno))
    (call assert_eq_i64 z4 (const i64 0))
    (call assert_eq_i64 z4e (call enoent))
    (let n1 (call read_into (const i64 -1) h (const u64 0) (const u64 1)))
    (let n1e (call errno))
    (call assert_eq_i64 n1 (const i64 -1))
    (call assert_eq_i64 n1e (call ebadf))
    (let n2 (call write_from (const i64 -1) h (const u64 0) (const u64 1)))
    (let n2e (call errno))
    (call assert_eq_i64 n2 (const i64 -1))
    (call assert_eq_i64 n2e (call ebadf))
    (let n3 (call recv_into (const i64 -1) h (const u64 0) (const u64 1)))
    (let n3e (call errno))
    (call assert_eq_i64 n3 (const i64 -1))
    (call assert_eq_i64 n3e (call ebadf))
    (let n4 (call send_from (const i64 -1) h (const u64 0) (const u64 1)))
    (let n4e (call errno))
    (call assert_eq_i64 n4 (const i64 -1))
    (call assert_eq_i64 n4e (call ebadf))
    (call assert_eq_u64 (bytes.len h) (const u64 8))
    (call assert_eq_string (bytes.to_string h) "ABCDEFGH")
    (let closed (call fd_close fd))
    (call assert_true closed)
    (bytes.free h)
    (call println_string "validation=ok")
    (return (const unit)))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call test_read_into)
    (call test_write_from)
    (call test_socket)
    (call test_validation)
    (call println_string "os zero-copy smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"read_into=ok",
        b"4",
        b"4",
        b"2",
        b"0",
        b"write_from=ok",
        b"4",
        b"4",
        b"2",
        b"socket=ok",
        b"5",
        b"5",
        b"6",
        b"validation=ok",
        b"os zero-copy smoke ok",
    ]) + b"\n"
    check_backends("os_zero_copy", src, expected)

    # Safe surface: new std.os wrappers must not require unsafe/ptr.* escaping.
    os_src = (ROOT / "lib" / "std" / "os.anl").read_text()
    if "ptr." in os_src or "(unsafe" in os_src:
        fail("std.os contains escaping primitive (unsafe/ptr.)")
    for fname in ("read_into", "write_from", "recv_into", "send_from"):
        m = re.search(rf"\(fn {fname}\b.*?\n\n", os_src, re.S)
        if m is None:
            fail(f"std.os wrapper missing: {fname}")
        if "unsafe" in m.group(0) or "ptr." in m.group(0):
            fail(f"std.os wrapper {fname} uses unsafe/ptr.*")

    # Effect negative: missing io effect must fail with E_EFFECT_MISMATCH.
    bad_effect = tmp / "os_zero_copy_bad_effect.anl"
    bad_effect.write_text('''(anl 1 (module oszerocopybadeffect)
  (fn bad (params (h i64)) (ret i64) (effects)
    (return (os.read_into (const i64 0) h (const u64 0) (const u64 1)))))
''')
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(bad_effect)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or "E_EFFECT_MISMATCH" not in combined:
            fail(f"missing io effect not rejected by {cmd} with E_EFFECT_MISMATCH",
                 f"rc={r.returncode}", combined)

    # Type negative: u32 off must fail with E_TYPE_MISMATCH.
    bad_type = tmp / "os_zero_copy_bad_type.anl"
    bad_type.write_text('''(anl 1 (module oszerocopybadtype)
  (fn bad (params (h i64)) (ret i64) (effects io)
    (return (os.read_into (const i64 0) h (const u32 0) (const u64 1)))))
''')
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(bad_type)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or "E_TYPE_MISMATCH" not in combined:
            fail(f"u32 off not rejected by {cmd} with E_TYPE_MISMATCH",
                 f"rc={r.returncode}", combined)

    if write_path.read_bytes() != b"DATAHEADDATA" + b"TA":
        fail("write_from file content mismatch", write_path.read_bytes())
    print("os zero-copy smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
