#!/usr/bin/env python3
"""Verify std.os IPv4 multicast socket-option primitives on both backends.

Covers IPPROTO_IP constants, real local multicast group join/leave with
sendto/recvfrom round-trips, IP_MULTICAST_TTL/IP_MULTICAST_LOOP set and
getsockopt readback, duplicate-join/drop-not-member kernel errno, invalid
dotted-quad/option/value negatives, fd < 0 and closed-fd EBADF, static
effect/type/arity diagnostics, Linux-only ENOSYS stubs for non-Linux builds,
and interpreter plus native/ASan line-by-line parity with an /proc/self/fd
leak check.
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

    exe = tmpdir / "os_udp_multicast_leak"
    built = run([str(ANLANG), "build", str(leak_src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("fd leak: native build failed", built.stdout, built.stderr)
    sample_run([str(ANLANG), "run", str(leak_src)], "fd leak interpreter")
    sample_run([str(exe)], "fd leak native", env=asan_env())


tmp = Path(tempfile.mkdtemp(prefix="anlosudpmulticast-"))
try:
    src = tmp / "os_udp_multicast.anl"
    src.write_text(f'''(anl 1 (module osudpmulticasttest)
  (import "{ROOT}/lib/std/os.anl"
    (only af_inet socket_dgram bind_v4 local_port sendto_v4 recvfrom_v4
          recvfrom_v4_peer_port setsockopt_ip_mreq setsockopt_ip_u8
          getsockopt_ip_u8 ipproto_ip ip_add_membership ip_drop_membership
          ip_multicast_ttl ip_multicast_loop fd_close errno))
  (import "{ROOT}/lib/std/errno.anl"
    (only eagain ebadf einval eaddrinuse eaddrnotavail))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u32 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))

  (fn test_constants
    (params)
    (ret unit)
    (effects io alloc abort)
    (call assert_eq_u32 (call ipproto_ip) (const u32 0))
    (call assert_eq_u32 (call ip_add_membership) (const u32 35))
    (call assert_eq_u32 (call ip_drop_membership) (const u32 36))
    (call assert_eq_u32 (call ip_multicast_ttl) (const u32 33))
    (call assert_eq_u32 (call ip_multicast_loop) (const u32 34))
    (call println_string "constants=ok")
    (return (const unit)))

  (fn test_ttl_loop
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call socket_dgram (call af_inet)))
    (call assert_true (gt fd (const i64 0)))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 64))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_ttl)) (const i64 64))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 0))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_ttl)) (const i64 0))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 255))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_ttl)) (const i64 255))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_loop) (const u32 0))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_loop)) (const i64 0))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_loop) (const u32 1))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_loop)) (const i64 1))
    (call assert_eq_i64
      (call setsockopt_ip_u8 fd (call ip_multicast_loop) (const u32 255))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 fd (call ip_multicast_loop)) (const i64 1))
    (call assert_true (call fd_close fd))
    (call println_string "ttl-loop=ok")
    (return (const unit)))

  (fn test_join_leave
    (params)
    (ret unit)
    (effects io alloc abort)
    (let rx (call socket_dgram (call af_inet)))
    (let tx (call socket_dgram (call af_inet)))
    (call assert_true (gt rx (const i64 0)))
    (call assert_true (gt tx (const i64 0)))
    (call assert_true (call bind_v4 rx "0.0.0.0" (const u32 0)))
    (call assert_true (call bind_v4 tx "0.0.0.0" (const u32 0)))
    (let port (call local_port rx))
    (let txport (call local_port tx))
    (call assert_true (gt port (const i64 0)))
    (call assert_true (gt txport (const i64 0)))
    (call assert_eq_i64
      (call setsockopt_ip_u8 tx (call ip_multicast_ttl) (const u32 1))
      (const i64 0))
    (call assert_eq_i64
      (call setsockopt_ip_u8 tx (call ip_multicast_loop) (const u32 1))
      (const i64 0))
    (call assert_eq_i64
      (call getsockopt_ip_u8 tx (call ip_multicast_ttl)) (const i64 1))
    (call assert_eq_i64
      (call getsockopt_ip_u8 tx (call ip_multicast_loop)) (const i64 1))
    (call assert_eq_i64
      (call setsockopt_ip_mreq rx (call ip_add_membership)
            "239.255.42.99" "0.0.0.0")
      (const i64 0))
    (let dup (call setsockopt_ip_mreq rx (call ip_add_membership)
                  "239.255.42.99" "0.0.0.0"))
    (let dup_err (call errno))
    (call assert_eq_i64 dup (const i64 -1))
    (call assert_eq_i64 dup_err (call eaddrinuse))
    (call assert_eq_i64
      (call sendto_v4 tx "mcast-hello" "239.255.42.99"
            (cast wrap u32 port))
      (const i64 11))
    (let got (call recvfrom_v4 rx (const u64 64)))
    (let tries (const u32 0))
    (while (and (str.eq got "") (lt tries (const u32 400)))
      (do
        (call sleep_ms (const u64 5))
        (set got (call recvfrom_v4 rx (const u64 64)))
        (set tries (add tries (const u32 1)))))
    (call assert_eq_string got "mcast-hello")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) txport)
    (call assert_eq_i64
      (call setsockopt_ip_mreq rx (call ip_drop_membership)
            "239.255.42.99" "0.0.0.0")
      (const i64 0))
    (let drop2 (call setsockopt_ip_mreq rx (call ip_drop_membership)
                    "239.255.42.99" "0.0.0.0"))
    (let drop2_err (call errno))
    (call assert_eq_i64 drop2 (const i64 -1))
    (call assert_eq_i64 drop2_err (call eaddrnotavail))
    (call assert_eq_i64
      (call setsockopt_ip_mreq rx (call ip_add_membership)
            "239.255.42.99" "0.0.0.0")
      (const i64 0))
    (call assert_eq_i64
      (call sendto_v4 tx "mcast-again" "239.255.42.99"
            (cast wrap u32 port))
      (const i64 11))
    (let got2 (call recvfrom_v4 rx (const u64 64)))
    (let tries2 (const u32 0))
    (while (and (str.eq got2 "") (lt tries2 (const u32 400)))
      (do
        (call sleep_ms (const u64 5))
        (set got2 (call recvfrom_v4 rx (const u64 64)))
        (set tries2 (add tries2 (const u32 1)))))
    (call assert_eq_string got2 "mcast-again")
    (call assert_eq_i64 (call recvfrom_v4_peer_port) txport)
    (call assert_eq_i64
      (call setsockopt_ip_mreq rx (call ip_drop_membership)
            "239.255.42.99" "0.0.0.0")
      (const i64 0))
    (let lofd (call socket_dgram (call af_inet)))
    (call assert_true (gt lofd (const i64 0)))
    (call assert_eq_i64
      (call setsockopt_ip_mreq lofd (call ip_add_membership)
            "239.255.42.99" "127.0.0.1")
      (const i64 0))
    (call assert_eq_i64
      (call setsockopt_ip_mreq lofd (call ip_drop_membership)
            "239.255.42.99" "127.0.0.1")
      (const i64 0))
    (call assert_true (call fd_close lofd))
    (call assert_true (call fd_close rx))
    (call assert_true (call fd_close tx))
    (call println_string "join-leave=ok")
    (return (const unit)))

  (fn test_invalid
    (params)
    (ret unit)
    (effects io alloc abort)
    (let fd (call socket_dgram (call af_inet)))
    (call assert_true (gt fd (const i64 0)))
    (let b1 (call setsockopt_ip_mreq fd (call ip_add_membership) "" "0.0.0.0"))
    (let e1 (call errno))
    (call assert_eq_i64 b1 (const i64 -1))
    (call assert_eq_i64 e1 (call einval))
    (let b2 (call setsockopt_ip_mreq fd (call ip_add_membership) "239.255.42" "0.0.0.0"))
    (let e2 (call errno))
    (call assert_eq_i64 b2 (const i64 -1))
    (call assert_eq_i64 e2 (call einval))
    (let b3 (call setsockopt_ip_mreq fd (call ip_add_membership) "256.0.0.1" "0.0.0.0"))
    (let e3 (call errno))
    (call assert_eq_i64 b3 (const i64 -1))
    (call assert_eq_i64 e3 (call einval))
    (let b4 (call setsockopt_ip_mreq fd (call ip_add_membership) "localhost" "0.0.0.0"))
    (let e4 (call errno))
    (call assert_eq_i64 b4 (const i64 -1))
    (call assert_eq_i64 e4 (call einval))
    (let b5 (call setsockopt_ip_mreq fd (call ip_add_membership) "239.255.42.99" ""))
    (let e5 (call errno))
    (call assert_eq_i64 b5 (const i64 -1))
    (call assert_eq_i64 e5 (call einval))
    (let b6 (call setsockopt_ip_mreq fd (call ip_add_membership) "239.255.42.99" "127.0.0"))
    (let e6 (call errno))
    (call assert_eq_i64 b6 (const i64 -1))
    (call assert_eq_i64 e6 (call einval))
    (let b7 (call setsockopt_ip_mreq fd (call ip_add_membership) "239.255.42.99" "999.0.0.1"))
    (let e7 (call errno))
    (call assert_eq_i64 b7 (const i64 -1))
    (call assert_eq_i64 e7 (call einval))
    (let b8 (call setsockopt_ip_mreq fd (call ip_add_membership) "127.0.0.1" "0.0.0.0"))
    (let e8 (call errno))
    (call assert_eq_i64 b8 (const i64 -1))
    (call assert_eq_i64 e8 (call einval))
    (let o1 (call setsockopt_ip_mreq fd (const u32 0) "239.255.42.99" "0.0.0.0"))
    (let eo1 (call errno))
    (call assert_eq_i64 o1 (const i64 -1))
    (call assert_eq_i64 eo1 (call einval))
    (let o2 (call setsockopt_ip_mreq fd (call ip_multicast_ttl) "239.255.42.99" "0.0.0.0"))
    (let eo2 (call errno))
    (call assert_eq_i64 o2 (const i64 -1))
    (call assert_eq_i64 eo2 (call einval))
    (let o3 (call setsockopt_ip_mreq fd (const u32 999) "239.255.42.99" "0.0.0.0"))
    (let eo3 (call errno))
    (call assert_eq_i64 o3 (const i64 -1))
    (call assert_eq_i64 eo3 (call einval))
    (let u1 (call setsockopt_ip_u8 fd (const u32 0) (const u32 1)))
    (let eu1 (call errno))
    (call assert_eq_i64 u1 (const i64 -1))
    (call assert_eq_i64 eu1 (call einval))
    (let u2 (call setsockopt_ip_u8 fd (call ip_add_membership) (const u32 1)))
    (let eu2 (call errno))
    (call assert_eq_i64 u2 (const i64 -1))
    (call assert_eq_i64 eu2 (call einval))
    (let u3 (call setsockopt_ip_u8 fd (const u32 999) (const u32 1)))
    (let eu3 (call errno))
    (call assert_eq_i64 u3 (const i64 -1))
    (call assert_eq_i64 eu3 (call einval))
    (let v1 (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 256)))
    (let ev1 (call errno))
    (call assert_eq_i64 v1 (const i64 -1))
    (call assert_eq_i64 ev1 (call einval))
    (let v2 (call setsockopt_ip_u8 fd (call ip_multicast_loop) (const u32 256)))
    (let ev2 (call errno))
    (call assert_eq_i64 v2 (const i64 -1))
    (call assert_eq_i64 ev2 (call einval))
    (let v3 (call setsockopt_ip_u8 fd (call ip_multicast_ttl) (const u32 4294967295)))
    (let ev3 (call errno))
    (call assert_eq_i64 v3 (const i64 -1))
    (call assert_eq_i64 ev3 (call einval))
    (let g1 (call getsockopt_ip_u8 fd (const u32 0)))
    (let eg1 (call errno))
    (call assert_eq_i64 g1 (const i64 -1))
    (call assert_eq_i64 eg1 (call einval))
    (let g2 (call getsockopt_ip_u8 fd (call ip_drop_membership)))
    (let eg2 (call errno))
    (call assert_eq_i64 g2 (const i64 -1))
    (call assert_eq_i64 eg2 (call einval))
    (let g3 (call getsockopt_ip_u8 fd (const u32 999)))
    (let eg3 (call errno))
    (call assert_eq_i64 g3 (const i64 -1))
    (call assert_eq_i64 eg3 (call einval))
    (let n1 (call setsockopt_ip_mreq (const i64 -1) (call ip_add_membership) "239.255.42.99" "0.0.0.0"))
    (let en1 (call errno))
    (call assert_eq_i64 n1 (const i64 -1))
    (call assert_eq_i64 en1 (call ebadf))
    (let n2 (call setsockopt_ip_u8 (const i64 -1) (call ip_multicast_ttl) (const u32 1)))
    (let en2 (call errno))
    (call assert_eq_i64 n2 (const i64 -1))
    (call assert_eq_i64 en2 (call ebadf))
    (let n3 (call getsockopt_ip_u8 (const i64 -1) (call ip_multicast_ttl)))
    (let en3 (call errno))
    (call assert_eq_i64 n3 (const i64 -1))
    (call assert_eq_i64 en3 (call ebadf))
    (call assert_true (call fd_close fd))
    (let closed (call socket_dgram (call af_inet)))
    (call assert_true (gt closed (const i64 0)))
    (call assert_true (call fd_close closed))
    (let c1 (call setsockopt_ip_mreq closed (call ip_add_membership) "239.255.42.99" "0.0.0.0"))
    (let ec1 (call errno))
    (call assert_eq_i64 c1 (const i64 -1))
    (call assert_eq_i64 ec1 (call ebadf))
    (let c2 (call setsockopt_ip_u8 closed (call ip_multicast_ttl) (const u32 1)))
    (let ec2 (call errno))
    (call assert_eq_i64 c2 (const i64 -1))
    (call assert_eq_i64 ec2 (call ebadf))
    (let c3 (call getsockopt_ip_u8 closed (call ip_multicast_ttl)))
    (let ec3 (call errno))
    (call assert_eq_i64 c3 (const i64 -1))
    (call assert_eq_i64 ec3 (call ebadf))
    (call println_string "invalid=ok")
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call test_constants)
    (call test_ttl_loop)
    (call test_join_leave)
    (call test_invalid)
    (call println_string "os udp multicast smoke ok")
    (return (const u32 0))))
''')
    expected = b"\n".join([
        b"constants=ok",
        b"ttl-loop=ok",
        b"join-leave=ok",
        b"invalid=ok",
        b"os udp multicast smoke ok",
    ]) + b"\n"
    check_backends("os_udp_multicast", src, expected)

    # Thin std.os wrappers must remain safe (no unsafe/ptr.* escape).
    os_src = (ROOT / "lib" / "std" / "os.anl").read_text()
    if "ptr." in os_src or "(unsafe" in os_src:
        fail("std.os contains escaping primitive (unsafe/ptr.)")
    for fname in ("setsockopt_ip_mreq", "setsockopt_ip_u8",
                  "getsockopt_ip_u8", "ipproto_ip", "ip_add_membership",
                  "ip_drop_membership", "ip_multicast_ttl",
                  "ip_multicast_loop"):
        m = re.search(rf"\(fn {fname}\b.*?\n\n", os_src, re.S)
        if m is None:
            fail(f"std.os wrapper missing: {fname}")
        if "unsafe" in m.group(0) or "ptr." in m.group(0):
            fail(f"std.os wrapper {fname} uses unsafe/ptr.*")

    # Non-Linux builds must compile the ENOSYS stubs in runtime/anl_os_runtime.c.
    rt_src = (ROOT / "runtime" / "anl_os_runtime.c").read_text()
    for fname in ("anl_os_setsockopt_ip_mreq", "anl_os_setsockopt_ip_u8",
                  "anl_os_getsockopt_ip_u8"):
        m = re.search(rf"int64_t {fname}\([^)]*\) \{{(.*?)\n\}}", rt_src, re.S)
        if m is None:
            fail(f"runtime function missing: {fname}")
        body = m.group(1)
        if "__linux__" not in body or "OS_ENOSYS" not in body:
            fail(f"{fname}: missing Linux guard/ENOSYS non-Linux stub")

    # Diagnostics: missing io effect, wrong type and wrong arity.
    expect_reject(
        "mreq_bad_effect",
        '''(anl 1 (module mreqbadeffect)
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (os.setsockopt_ip_mreq fd (os.ip_add_membership) "239.255.42.99" "0.0.0.0"))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")
    expect_reject(
        "u8_bad_effect",
        '''(anl 1 (module u8badeffect)
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (os.setsockopt_ip_u8 fd (os.ip_multicast_ttl) (const u32 1)))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")
    expect_reject(
        "get_bad_effect",
        '''(anl 1 (module getbadeffect)
  (fn bad (params (fd i64)) (ret i64) (effects)
    (return (os.getsockopt_ip_u8 fd (os.ip_multicast_ttl)))))
''',
        "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")
    expect_reject(
        "mreq_bad_type",
        '''(anl 1 (module mreqbadtype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt_ip_mreq fd (const i64 35) "239.255.42.99" "0.0.0.0"))))
''',
        "E_TYPE_MISMATCH",
        "os.setsockopt_ip_mreq requires i64 fd, u32 option, string group_ip, string iface_ip")
    expect_reject(
        "mreq_bad_group_type",
        '''(anl 1 (module mreqbadgrouptype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt_ip_mreq fd (os.ip_add_membership) (const u64 1) "0.0.0.0"))))
''',
        "E_TYPE_MISMATCH",
        "os.setsockopt_ip_mreq requires i64 fd, u32 option, string group_ip, string iface_ip")
    expect_reject(
        "mreq_bad_arity",
        '''(anl 1 (module mreqbadarity)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt_ip_mreq fd (os.ip_add_membership) "239.255.42.99"))))
''',
        "E_TYPE_INVALID",
        "os.setsockopt_ip_mreq takes fd, option, group_ip, iface_ip")
    expect_reject(
        "u8_bad_type",
        '''(anl 1 (module u8badtype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt_ip_u8 fd (os.ip_multicast_ttl) (const u64 1)))))
''',
        "E_TYPE_MISMATCH",
        "os.setsockopt_ip_u8 requires i64 fd, u32 option, u32 value")
    expect_reject(
        "u8_bad_arity",
        '''(anl 1 (module u8badarity)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.setsockopt_ip_u8 fd (os.ip_multicast_ttl)))))
''',
        "E_TYPE_INVALID", "os.setsockopt_ip_u8 takes fd, option, value")
    expect_reject(
        "get_bad_type",
        '''(anl 1 (module getbadtype)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.getsockopt_ip_u8 fd (const u64 33)))))
''',
        "E_TYPE_MISMATCH",
        "os.getsockopt_ip_u8 requires i64 fd and u32 option")
    expect_reject(
        "get_bad_arity",
        '''(anl 1 (module getbadarity)
  (fn bad (params (fd i64)) (ret i64) (effects io)
    (return (os.getsockopt_ip_u8 fd))))
''',
        "E_TYPE_INVALID", "os.getsockopt_ip_u8 takes fd and option")
    expect_reject(
        "const_bad_arity",
        '''(anl 1 (module constbadarity)
  (fn bad (params) (ret u32) (effects)
    (return (os.ipproto_ip (const u32 1)))))
''',
        "E_TYPE_INVALID", "os socket constant op takes no operands")

    # Interpreter and native/ASan fd-leak check across repeated multicast ops.
    leak_src = tmp / "os_udp_multicast_leak.anl"
    leak_src.write_text(f'''(anl 1 (module osudpmulticastleak)
  (import "{ROOT}/lib/std/os.anl"
    (only af_inet socket_dgram bind_v4 local_port sendto_v4 recvfrom_v4
          setsockopt_ip_mreq setsockopt_ip_u8 getsockopt_ip_u8
          ip_add_membership ip_drop_membership ip_multicast_ttl
          ip_multicast_loop fd_close))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))
  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call sleep_ms (const u64 800))
    (let i (const u32 0))
    (while (lt i (const u32 20))
      (do
        (let rx (call socket_dgram (call af_inet)))
        (let tx (call socket_dgram (call af_inet)))
        (call assert_true (gt rx (const i64 0)))
        (call assert_true (gt tx (const i64 0)))
        (call assert_true (call bind_v4 rx "0.0.0.0" (const u32 0)))
        (call assert_true (call bind_v4 tx "0.0.0.0" (const u32 0)))
        (let port (call local_port rx))
        (call assert_eq_i64
          (call setsockopt_ip_u8 tx (call ip_multicast_ttl) (const u32 1))
          (const i64 0))
        (call assert_eq_i64
          (call getsockopt_ip_u8 tx (call ip_multicast_ttl)) (const i64 1))
        (call assert_eq_i64
          (call setsockopt_ip_u8 tx (call ip_multicast_loop) (const u32 1))
          (const i64 0))
        (call assert_eq_i64
          (call getsockopt_ip_u8 tx (call ip_multicast_loop)) (const i64 1))
        (call assert_eq_i64
          (call setsockopt_ip_mreq rx (call ip_add_membership)
                "239.255.42.99" "0.0.0.0")
          (const i64 0))
        (call assert_eq_i64
          (call sendto_v4 tx "leak" "239.255.42.99" (cast wrap u32 port))
          (const i64 4))
        (let got (call recvfrom_v4 rx (const u64 16)))
        (let tries (const u32 0))
        (while (and (str.eq got "") (lt tries (const u32 200)))
          (do
            (call sleep_ms (const u64 2))
            (set got (call recvfrom_v4 rx (const u64 16)))
            (set tries (add tries (const u32 1)))))
        (call assert_eq_string got "leak")
        (call assert_eq_i64
          (call setsockopt_ip_mreq rx (call ip_drop_membership)
                "239.255.42.99" "0.0.0.0")
          (const i64 0))
        (call assert_true (call fd_close rx))
        (call assert_true (call fd_close tx))
        (set i (add i (const u32 1)))))
    (call sleep_ms (const u64 1200))
    (return (const u32 0))))
''')
    if Path("/proc").is_dir():
        fd_leak_check(tmp, leak_src)

    print("os udp multicast smoke ok")
    print("OS_UDP_MULTICAST_OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
