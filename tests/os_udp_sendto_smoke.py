#!/usr/bin/env python3
"""Verify std.os unconnected IPv4 UDP sendto_v4/recvfrom_v4 primitives.

Covers non-blocking two-socket unconnected round-trips with source IP/port
readback, zero-length datagrams, max_len truncation, the 16 MiB length clamp,
empty-queue EAGAIN with errno preserved (recvfrom_v4 and recvfrom_v4_into),
invalid dotted-quad addresses, port out-of-range and fd < 0/closed negatives,
zero-copy recvfrom_v4_into handle/range validation, static effect/type/arity
diagnostics, Linux-only ENOSYS stubs for non-Linux builds, and interpreter
plus native/ASan line-by-line parity with an /proc/self/fd leak check.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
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
    return exe


def expect_reject(label, source, code, message):
    src = tmp / f"{label}.anl"
    src.write_text(source)
    for cmd in ("check", "run"):
        r = run([str(ANLANG), cmd, str(src)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or code not in combined or message not in combined:
            fail(f"{label}: {cmd} expected {code} + {message!r}",
                 f"rc={r.returncode}", combined)


def count_fds(pid):
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None


def fd_leak_check(tmpdir, leak_src):
    def sample_run(cmd, label, env=None):
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env)
        start = time.monotonic()
        before_samples = []
        after_samples = []
        while proc.poll() is None:
            elapsed = time.monotonic() - start
            cnt = count_fds(proc.pid)
            if cnt is not None:
                if 0.2 <= elapsed <= 0.6:
                    before_samples.append(cnt)
                elif elapsed >= 1.0:
                    after_samples.append(cnt)
            time.sleep(0.03)
        out, err = proc.communicate()
        check_asan_stderr(label, err)
        if proc.returncode != 0 or out not in (b"", b"0\n") or err.strip():
            fail(f"{label}: fixture failed",
                 f"rc={proc.returncode}", f"stdout={out!r}", f"stderr={err!r}")
        if not before_samples or not after_samples:
            fail(f"{label}: could not sample /proc/self/fd before/after loop")
        before = before_samples[-1]
        after = after_samples[-1]
        if before != after:
            fail(f"{label}: fd leak: fd count changed before={before} after={after}")
        print(f"{label}: fd count before={before} after={after}")

    exe = tmpdir / "os_udp_leak"
    built = run([str(ANLANG), "build", str(leak_src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("fd leak: native build failed", built.stdout, built.stderr)
    sample_run([str(ANLANG), "run", str(leak_src)], "fd leak interpreter")
    sample_run([str(exe)], "fd leak native", env=asan_env())


tmp = Path(tempfile.mkdtemp(prefix="anlosudpsendto-"))
try:
    src = tmp / "os_udp_sendto.anl"
    src.write_text(f'''(anl 1 (module osudpsendtotest)
  (import "{ROOT}/lib/std/os.anl"
    (only af_inet socket_dgram bind_v4 local_port sendto_v4 recvfrom_v4
          recvfrom_v4_into recvfrom_v4_peer_ip recvfrom_v4_peer_port
          fd_close errno))
  (import "{ROOT}/lib/std/errno.anl" (only eagain ebadf einval))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u64 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ms))

  (fn test_initial_peer
    (params)
    (ret unit)
    (effects io alloc abort)
    (call assert_eq_string (call recvfrom_v4_peer_ip) "")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) (const i64 -1))
    (call println_string "initial-peer=ok")
    (return (const unit)))

  (fn test_roundtrip
    (params)
    (ret unit)
    (effects io alloc abort)
    (let a (call socket_dgram (call af_inet)))
    (let b (call socket_dgram (call af_inet)))
    (call assert_true (gt a (const i64 -1)))
    (call assert_true (gt b (const i64 -1)))
    (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
    (call assert_true (call bind_v4 b "127.0.0.1" (const u32 0)))
    (let pa (call local_port a))
    (let pb (call local_port b))
    (call assert_true (gt pa (const i64 0)))
    (call assert_true (gt pb (const i64 0)))
    (call assert_true (ne pa pb))
    (let pau (cast wrap u32 pa))
    (let pbu (cast wrap u32 pb))
    (let n1 (call sendto_v4 b "ping-udp" "127.0.0.1" pau))
    (call assert_eq_i64 n1 (const i64 8))
    (let got (call recvfrom_v4 a (const u64 64)))
    (call assert_eq_string got "ping-udp")
    (call assert_eq_string (call recvfrom_v4_peer_ip) "127.0.0.1")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (let n2 (call sendto_v4 a "pong" "127.0.0.1" pbu))
    (call assert_eq_i64 n2 (const i64 4))
    (let reply (call recvfrom_v4 b (const u64 64)))
    (call assert_eq_string reply "pong")
    (call assert_eq_string (call recvfrom_v4_peer_ip) "127.0.0.1")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pa)
    (call assert_true (call fd_close a))
    (call assert_true (call fd_close b))
    (call println_string "roundtrip=ok")
    (return (const unit)))

  (fn test_zero_length
    (params)
    (ret unit)
    (effects io alloc abort)
    (let a (call socket_dgram (call af_inet)))
    (let b (call socket_dgram (call af_inet)))
    (call assert_true (gt a (const i64 -1)))
    (call assert_true (gt b (const i64 -1)))
    (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
    (call assert_true (call bind_v4 b "127.0.0.1" (const u32 0)))
    (let pau (cast wrap u32 (call local_port a)))
    (let pb (call local_port b))
    (let z1 (call sendto_v4 b "" "127.0.0.1" pau))
    (call assert_eq_i64 z1 (const i64 0))
    (let got (call recvfrom_v4 a (const u64 64)))
    (call assert_eq_string got "")
    (call assert_eq_string (call recvfrom_v4_peer_ip) "127.0.0.1")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (let h (bytes.new (const u64 8)))
    (let hap (bytes.append_str h "ABCDEFGH"))
    (let z2 (call sendto_v4 b "" "127.0.0.1" pau))
    (call assert_eq_i64 z2 (const i64 0))
    (let zin (call recvfrom_v4_into a h (const u64 0) (const u64 8)))
    (call assert_eq_i64 zin (const i64 0))
    (call assert_eq_string (bytes.to_string h) "ABCDEFGH")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (call assert_true (call fd_close a))
    (call assert_true (call fd_close b))
    (bytes.free h)
    (call println_string "zero-length=ok")
    (return (const unit)))

  (fn test_truncation
    (params)
    (ret unit)
    (effects io alloc abort)
    (let a (call socket_dgram (call af_inet)))
    (let b (call socket_dgram (call af_inet)))
    (call assert_true (gt a (const i64 -1)))
    (call assert_true (gt b (const i64 -1)))
    (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
    (call assert_true (call bind_v4 b "127.0.0.1" (const u32 0)))
    (let pau (cast wrap u32 (call local_port a)))
    (let pb (call local_port b))
    (let s1 (call sendto_v4 b "0123456789" "127.0.0.1" pau))
    (call assert_eq_i64 s1 (const i64 10))
    (let got (call recvfrom_v4 a (const u64 4)))
    (call assert_eq_string got "0123")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (let empty (call recvfrom_v4 a (const u64 64)))
    (let empty_err (call errno))
    (call assert_eq_string empty "")
    (call assert_eq_i64 empty_err (call eagain))
    (let s2 (call sendto_v4 b "abcdef" "127.0.0.1" pau))
    (call assert_eq_i64 s2 (const i64 6))
    (let zero_max (call recvfrom_v4 a (const u64 0)))
    (call assert_eq_string zero_max "")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (let empty2 (call recvfrom_v4 a (const u64 64)))
    (let empty2_err (call errno))
    (call assert_eq_string empty2 "")
    (call assert_eq_i64 empty2_err (call eagain))
    (let s3 (call sendto_v4 b "xy" "127.0.0.1" pau))
    (call assert_eq_i64 s3 (const i64 2))
    (let huge (call recvfrom_v4 a (const u64 18446744073709551615)))
    (call assert_eq_string huge "xy")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (call assert_true (call fd_close a))
    (call assert_true (call fd_close b))
    (call println_string "truncate=ok")
    (return (const unit)))

  (fn test_into
    (params)
    (ret unit)
    (effects io alloc abort)
    (let a (call socket_dgram (call af_inet)))
    (let b (call socket_dgram (call af_inet)))
    (call assert_true (gt a (const i64 -1)))
    (call assert_true (gt b (const i64 -1)))
    (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
    (call assert_true (call bind_v4 b "127.0.0.1" (const u32 0)))
    (let pau (cast wrap u32 (call local_port a)))
    (let pb (call local_port b))
    (let h (bytes.new (const u64 8)))
    (let hap (bytes.append_str h "ABCDEFGH"))
    (call assert_eq_i64 (call sendto_v4 b "HELLO" "127.0.0.1" pau) (const i64 5))
    (let r1 (call recvfrom_v4_into a h (const u64 2) (const u64 3)))
    (call assert_eq_i64 r1 (const i64 3))
    (call assert_eq_string (bytes.to_string h) "ABHELFGH")
    (call assert_eq_u64 (bytes.len h) (const u64 8))
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (call assert_eq_i64 (call sendto_v4 b "ZZ" "127.0.0.1" pau) (const i64 2))
    (let r2 (call recvfrom_v4_into a h (const u64 0) (const u64 8)))
    (call assert_eq_i64 r2 (const i64 2))
    (call assert_eq_string (bytes.to_string h) "ZZHELFGH")
    (call assert_eq_u64 (bytes.len h) (const u64 8))
    (let eg (call recvfrom_v4_into a h (const u64 0) (const u64 1)))
    (let eg_err (call errno))
    (call assert_eq_i64 eg (const i64 -1))
    (call assert_eq_i64 eg_err (call eagain))
    (let zlen (call recvfrom_v4_into a h (const u64 0) (const u64 0)))
    (call assert_eq_i64 zlen (const i64 0))
    (let badh (call recvfrom_v4_into a (const i64 -1) (const u64 0) (const u64 1)))
    (let badh_err (call errno))
    (call assert_eq_i64 badh (const i64 -1))
    (call assert_eq_i64 badh_err (call einval))
    (let badoff (call recvfrom_v4_into a h (const u64 9) (const u64 0)))
    (let badoff_err (call errno))
    (call assert_eq_i64 badoff (const i64 -1))
    (call assert_eq_i64 badoff_err (call einval))
    (let badlen (call recvfrom_v4_into a h (const u64 7) (const u64 2)))
    (let badlen_err (call errno))
    (call assert_eq_i64 badlen (const i64 -1))
    (call assert_eq_i64 badlen_err (call einval))
    (let huge_len (call recvfrom_v4_into a h (const u64 0) (const u64 18446744073709551615)))
    (let huge_len_err (call errno))
    (call assert_eq_i64 huge_len (const i64 -1))
    (call assert_eq_i64 huge_len_err (call einval))
    (let badfd (call recvfrom_v4_into (const i64 -1) h (const u64 0) (const u64 1)))
    (let badfd_err (call errno))
    (call assert_eq_i64 badfd (const i64 -1))
    (call assert_eq_i64 badfd_err (call ebadf))
    (let hf (bytes.new (const u64 4)))
    (let hfap (bytes.append_str hf "abcd"))
    (bytes.free hf)
    (let freed (call recvfrom_v4_into a hf (const u64 0) (const u64 1)))
    (let freed_err (call errno))
    (call assert_eq_i64 freed (const i64 -1))
    (call assert_eq_i64 freed_err (call einval))
    (call assert_eq_i64 (call sendto_v4 b "" "127.0.0.1" pau) (const i64 0))
    (let zr (call recvfrom_v4_into a h (const u64 0) (const u64 8)))
    (call assert_eq_i64 zr (const i64 0))
    (call assert_eq_string (bytes.to_string h) "ZZHELFGH")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
    (call assert_true (call fd_close a))
    (call assert_true (call fd_close b))
    (bytes.free h)
    (call println_string "into=ok")
    (return (const unit)))

  (fn test_eagain
    (params)
    (ret unit)
    (effects io alloc abort)
    (let a (call socket_dgram (call af_inet)))
    (call assert_true (gt a (const i64 -1)))
    (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
    (let h (bytes.new (const u64 4)))
    (let hap (bytes.append_str h "WXYZ"))
    (let r1 (call recvfrom_v4 a (const u64 64)))
    (let e1 (call errno))
    (call assert_eq_string r1 "")
    (call assert_eq_i64 e1 (call eagain))
    (let r2 (call recvfrom_v4_into a h (const u64 0) (const u64 4)))
    (let e2 (call errno))
    (call assert_eq_i64 r2 (const i64 -1))
    (call assert_eq_i64 e2 (call eagain))
    (call assert_eq_string (bytes.to_string h) "WXYZ")
    (let t0 (call monotonic_ms))
    (let i (const u32 0))
    (while (lt i (const u32 128))
      (do
        (let s (call recvfrom_v4 a (const u64 64)))
        (call assert_eq_string s "")
        (call assert_eq_i64 (call errno) (call eagain))
        (set i (add i (const u32 1)))))
    (let t1 (call monotonic_ms))
    (call assert_true (lt (sub t1 t0) (const u64 1000)))
    (call assert_true (call fd_close a))
    (bytes.free h)
    (call println_string "eagain=ok")
    (return (const unit)))

  (fn test_invalid
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call socket_dgram (call af_inet)))
    (call assert_true (gt fd (const i64 -1)))
    (let h (bytes.new (const u64 4)))
    (let hap (bytes.append_str h "abcd"))
    (let b1 (call sendto_v4 fd "x" "" (const u32 1234)))
    (let e1 (call errno))
    (call assert_eq_i64 b1 (const i64 -1))
    (call assert_eq_i64 e1 (call einval))
    (let b2 (call sendto_v4 fd "x" "127.0.0" (const u32 1234)))
    (let e2 (call errno))
    (call assert_eq_i64 b2 (const i64 -1))
    (call assert_eq_i64 e2 (call einval))
    (let b3 (call sendto_v4 fd "x" "127.0.0.1.1" (const u32 1234)))
    (let e3 (call errno))
    (call assert_eq_i64 b3 (const i64 -1))
    (call assert_eq_i64 e3 (call einval))
    (let b4 (call sendto_v4 fd "x" "256.0.0.1" (const u32 1234)))
    (let e4 (call errno))
    (call assert_eq_i64 b4 (const i64 -1))
    (call assert_eq_i64 e4 (call einval))
    (let b5 (call sendto_v4 fd "x" "999.999.999.999" (const u32 1234)))
    (let e5 (call errno))
    (call assert_eq_i64 b5 (const i64 -1))
    (call assert_eq_i64 e5 (call einval))
    (let b6 (call sendto_v4 fd "x" "localhost" (const u32 1234)))
    (let e6 (call errno))
    (call assert_eq_i64 b6 (const i64 -1))
    (call assert_eq_i64 e6 (call einval))
    (let b7 (call sendto_v4 fd "x" "127.0.0.1" (const u32 65536)))
    (let e7 (call errno))
    (call assert_eq_i64 b7 (const i64 -1))
    (call assert_eq_i64 e7 (call einval))
    (let b8 (call sendto_v4 fd "x" "127.0.0.1" (const u32 4294967295)))
    (let e8 (call errno))
    (call assert_eq_i64 b8 (const i64 -1))
    (call assert_eq_i64 e8 (call einval))
    (let b9 (call sendto_v4 (const i64 -1) "x" "127.0.0.1" (const u32 1234)))
    (let e9 (call errno))
    (call assert_eq_i64 b9 (const i64 -1))
    (call assert_eq_i64 e9 (call ebadf))
    (let r1 (call recvfrom_v4 (const i64 -1) (const u64 64)))
    (let er1 (call errno))
    (call assert_eq_string r1 "")
    (call assert_eq_i64 er1 (call ebadf))
    (let ri1 (call recvfrom_v4_into (const i64 -1) h (const u64 0) (const u64 1)))
    (let eri1 (call errno))
    (call assert_eq_i64 ri1 (const i64 -1))
    (call assert_eq_i64 eri1 (call ebadf))
    (call assert_true (call fd_close fd))
    (let closed (call socket_dgram (call af_inet)))
    (call assert_true (gt closed (const i64 -1)))
    (call assert_true (call fd_close closed))
    (let b10 (call sendto_v4 closed "x" "127.0.0.1" (const u32 1234)))
    (let e10 (call errno))
    (call assert_eq_i64 b10 (const i64 -1))
    (call assert_eq_i64 e10 (call ebadf))
    (let r2 (call recvfrom_v4 closed (const u64 64)))
    (let er2 (call errno))
    (call assert_eq_string r2 "")
    (call assert_eq_i64 er2 (call ebadf))
    (let ri2 (call recvfrom_v4_into closed h (const u64 0) (const u64 1)))
    (let eri2 (call errno))
    (call assert_eq_i64 ri2 (const i64 -1))
    (call assert_eq_i64 eri2 (call ebadf))
    (bytes.free h)
    (call println_string "invalid=ok")
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call test_initial_peer)
    (call test_roundtrip)
    (call test_zero_length)
    (call test_truncation)
    (call test_into)
    (call test_eagain)
    (call test_invalid)
    (call println_string "os udp sendto smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"initial-peer=ok",
        b"roundtrip=ok",
        b"zero-length=ok",
        b"truncate=ok",
        b"into=ok",
        b"eagain=ok",
        b"invalid=ok",
        b"os udp sendto smoke ok",
    ]) + b"\n"
    check_backends("os_udp_sendto", src, expected)

    # Thin std.os wrappers must remain safe (no unsafe/ptr.* escape).
    os_src = (ROOT / "lib" / "std" / "os.anl").read_text()
    if "ptr." in os_src or "(unsafe" in os_src:
        fail("std.os contains escaping primitive (unsafe/ptr.)")
    for fname in ("sendto_v4", "recvfrom_v4", "recvfrom_v4_into",
                  "recvfrom_v4_peer_ip", "recvfrom_v4_peer_port"):
        m = re.search(rf"\(fn {fname}\b.*?\n\n", os_src, re.S)
        if m is None:
            fail(f"std.os wrapper missing: {fname}")
        if "unsafe" in m.group(0) or "ptr." in m.group(0):
            fail(f"std.os wrapper {fname} uses unsafe/ptr.*")

    # Non-Linux builds must compile the ENOSYS stubs in runtime/anl_os_runtime.c.
    rt_src = (ROOT / "runtime" / "anl_os_runtime.c").read_text()
    for fname in ("anl_os_sendto_v4", "anl_os_recvfrom_v4",
                  "anl_os_recvfrom_v4_peer_ip", "anl_os_recvfrom_v4_peer_port"):
        m = re.search(rf"int64_t {fname}\([^)]*\) \{{(.*?)\n\}}", rt_src, re.S)
        if m is None:
            fail(f"runtime function missing: {fname}")
        body = m.group(1)
        if "__linux__" not in body or "OS_ENOSYS" not in body:
            fail(f"{fname}: missing Linux guard/ENOSYS non-Linux stub")

    # Diagnostics: missing io effect, wrong type and wrong arity.
    expect_reject(
        "sendto_bad_effect",
        '''(anl 1 (module sendtobadeffect)
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (os.sendto_v4 fd "x" "127.0.0.1" (const u32 1)))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")
    expect_reject(
        "sendto_bad_type",
        '''(anl 1 (module sendtobadtype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.sendto_v4 fd "x" "127.0.0.1" (const u64 1)))))
''',
        "E_TYPE_MISMATCH",
        "os.sendto_v4 requires i64 fd, string data, string ip, u32 port")
    expect_reject(
        "recvfrom_bad_arity",
        '''(anl 1 (module recvfrombadarity)
  (fn bad (params (fd i64)) (ret string) (effects io)
    (return (os.recvfrom_v4 fd))))
''',
        "E_TYPE_INVALID", "os.recvfrom_v4 takes fd and max_len")
    expect_reject(
        "peer_const_bad_arity",
        '''(anl 1 (module peerconstbadarity)
  (fn bad (params) (ret string) (effects io)
    (return (os.recvfrom_v4_peer_ip (const u32 1)))))
''',
        "E_TYPE_INVALID", "os.recvfrom_v4_peer_ip takes no operands")
    expect_reject(
        "peer_port_bad_effect",
        '''(anl 1 (module peerportbadeffect)
  (fn bad (params) (ret i64) (effects)
    (return (os.recvfrom_v4_peer_port))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")

    # Interpreter and native/ASan fd-leak check across repeated socket pairs.
    leak_src = tmp / "os_udp_leak.anl"
    leak_src.write_text(f'''(anl 1 (module osudpleak)
  (import "{ROOT}/lib/std/os.anl"
    (only af_inet socket_dgram bind_v4 local_port sendto_v4 recvfrom_v4
          recvfrom_v4_peer_ip recvfrom_v4_peer_port fd_close))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_string))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call sleep_ms (const u64 800))
    (let i (const u32 0))
    (while (lt i (const u32 50))
      (do
        (let a (call socket_dgram (call af_inet)))
        (let b (call socket_dgram (call af_inet)))
        (call assert_true (gt a (const i64 -1)))
        (call assert_true (gt b (const i64 -1)))
        (call assert_true (call bind_v4 a "127.0.0.1" (const u32 0)))
        (call assert_true (call bind_v4 b "127.0.0.1" (const u32 0)))
        (let pb (call local_port b))
        (let pau (cast wrap u32 (call local_port a)))
        (call assert_eq_i64 (call sendto_v4 b "leak" "127.0.0.1" pau) (const i64 4))
        (call assert_eq_string (call recvfrom_v4 a (const u64 16)) "leak")
        (call assert_eq_string (call recvfrom_v4_peer_ip) "127.0.0.1")
        (call assert_eq_i64 (call recvfrom_v4_peer_port) pb)
        (call assert_true (call fd_close a))
        (call assert_true (call fd_close b))
        (set i (add i (const u32 1)))))
    (call sleep_ms (const u64 1200))
    (return (const u32 0))))
''')
    if Path("/proc").is_dir():
        fd_leak_check(tmp, leak_src)

    print("os udp sendto smoke ok")
    print("OS_UDP_SENDTO_OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
