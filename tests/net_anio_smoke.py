#!/usr/bin/env python3
"""Dual-backend smoke for the std.net anio TCP transport bridge.

Covers:
- provider selection: ANLANG_ASYNC_BACKEND=anio, ANLANG_NET_BACKEND=anio,
  config-file selection, env precedence, explicit failure for unknown
  (errno=EINVAL) and reserved (errno=ENOSYS) providers;
- epoll/io_uring/posix fallback parity for TCP connect/accept/send/recv;
- std.net TCP operations delegated to std.anio_tcp/std.anio_op_tcp under the
  anio provider: loopback connect/accept, send/recv, wait_read/wait_write,
  local_port/fd, timeout deadlines (err_timeout()==110), nonblocking accept
  cancellation, EOF/closed/forged handle error mapping, invalid args and
  connection refusal;
- large-payload partial-write echo against a Python peer;
- interpreter/native parity with ASan/LSan on native runs.

Prints `net anio smoke ok` on success.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

PROVIDER_ENV_KEYS = (
    "ANLANG_ASYNC_BACKEND",
    "ANLANG_NET_BACKEND",
    "ANLANG_BACKENDS_FILE",
)


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, env=None, timeout=180):
    try:
        return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        fail("command timed out", repr(cmd), repr(exc.stdout),
             repr(exc.stderr))


def base_env():
    env = dict(os.environ)
    for key in PROVIDER_ENV_KEYS:
        env.pop(key, None)
    env.pop("LD_PRELOAD", None)
    env.pop("ASAN_OPTIONS", None)
    env.pop("LSAN_OPTIONS", None)
    env.pop("UBSAN_OPTIONS", None)
    inc = str(ROOT / "lib")
    old = env.get("ANLANG_INCLUDE_PATH", "")
    env["ANLANG_INCLUDE_PATH"] = f"{inc}:{old}" if old else inc
    return env


def clean_env(extra=None):
    env = base_env()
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


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def normalize(stdout, expected):
    if stdout == expected + b"0\n":
        return expected
    return stdout


def build_native(label, src, out):
    rb = run([str(ANLANG), "build", str(src), "-o", str(out)], env=clean_env())
    if rb.returncode != 0 or rb.stderr.strip():
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    return out


def run_pair(label, src, expected_lines, tmp, env_extra=None, exe=None,
             src_name=None):
    expected = ("\n".join(expected_lines) + "\n").encode()
    if exe is None:
        exe = tmp / ((src_name or label.replace(" ", "_")) + "_bin")
        build_native(label, src, exe)
    ri = run([str(ANLANG), "run", str(src)], env=clean_env(env_extra))
    outi = normalize(ri.stdout, expected)
    if ri.returncode != 0 or outi != expected or ri.stderr.strip():
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"stderr={ri.stderr!r}", f"expected={expected!r}")
    rn = run([str(exe)], env=asan_env(env_extra))
    check_sanitizer(label, rn.stderr)
    outn = normalize(rn.stdout, expected)
    if rn.returncode != 0 or outn != expected:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
             f"stderr={rn.stderr!r}", f"expected={expected!r}")


PROVIDER_SOURCE = f'''(anl 1 (module net_anio_provider)
  (import "{ROOT}/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept send recv_or wait_read local_port
          (close net_close)))
  (import "{ROOT}/lib/std/backend.anl" (only selected))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "net"))
    (call println_string (call selected "async"))
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call println_bool (gt ls (const i64 0)))
    (if (gt ls (const i64 0))
      (do
        (let port (call local_port ls))
        (let cl (call tcp_connect "127.0.0.1" (cast wrap u32 port) (const i64 1000)))
        (let sv (call tcp_accept ls (const i64 1000)))
        (call println_bool (and (gt cl (const i64 0)) (gt sv (const i64 0))))
        (call println_i64 (call send cl "ok" (const i64 1000)))
        (call println_bool (call wait_read sv (const i64 1000)))
        (call println_string (call recv_or sv (const u64 16) (const i64 1000) "fb"))
        (call net_close cl)
        (call net_close sv)
        (call net_close ls))
      (do
        (call println_i64 (call errno))))
    (return (const u32 0))))
'''


def provider_expected(net_sel, async_sel, ok, errno=None):
    lines = [net_sel, async_sel, "true" if ok else "false"]
    if ok:
        lines += ["true", "2", "true", "ok"]
    else:
        lines.append(str(errno))
    return lines


FUNCTIONAL_SOURCE = f'''(anl 1 (module net_anio_main)
  (import "{ROOT}/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept local_port send recv_or
          wait_read wait_write fd (close net_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl"
    (only ebadf einval etimedout econnrefused eagain))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ms))
  (fn main (params) (ret u32) (effects io alloc)
    ;; listener + local_port/fd capabilities
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 8)))
    (call println_bool (gt ls (const i64 0)))
    (let port (call local_port ls))
    (call println_bool (gt port (const i64 0)))
    (call println_bool (gt (call fd ls) (const i64 0)))

    ;; connect/accept roundtrip, wait_write/wait_read, send/recv
    (let cl (call tcp_connect "127.0.0.1" (cast wrap u32 port) (const i64 1000)))
    (call println_bool (gt cl (const i64 0)))
    (let sv (call tcp_accept ls (const i64 1000)))
    (call println_bool (gt sv (const i64 0)))
    (call println_bool (call wait_write cl (const i64 1000)))
    (call println_bool (call wait_read cl (const i64 0)))
    (call println_i64 (call send cl "hello anio" (const i64 1000)))
    (call println_bool (call wait_read sv (const i64 1000)))
    (call println_string (call recv_or sv (const u64 64) (const i64 1000) "fb"))

    ;; recv deadline expiry maps anio err_timeout()==110 to ETIMEDOUT
    (let t0 (call monotonic_ms))
    (call println_string (call recv_or sv (const u64 64) (const i64 60) "timeout"))
    (call println_bool (eq (call errno) (call etimedout)))
    (let t1 (call monotonic_ms))
    (call println_bool (and (ge (sub t1 t0) (const u64 20))
                            (lt (sub t1 t0) (const u64 5000))))

    ;; wait_read timeout
    (call println_bool (call wait_read sv (const i64 40)))

    ;; recv cap 1 MiB and max_len 0 preserve buffered data
    (call println_i64 (call send cl "abc" (const i64 1000)))
    (call println_bool (call wait_read sv (const i64 1000)))
    (call println_string (call recv_or sv (const u64 1048577) (const i64 100) "bigfb"))
    (call println_string (call recv_or sv (const u64 0) (const i64 100) "zerofb"))
    (call println_string (call recv_or sv (const u64 64) (const i64 100) "fb"))

    ;; blocking accept deadline and nonblocking accept cancellation
    (let a0 (call monotonic_ms))
    (call println_bool (eq (call tcp_accept ls (const i64 60)) (const i64 0)))
    (call println_bool (eq (call errno) (call etimedout)))
    (let a1 (call monotonic_ms))
    (call println_bool (and (ge (sub a1 a0) (const u64 20))
                            (lt (sub a1 a0) (const u64 5000))))
    (call println_bool (eq (call tcp_accept ls (const i64 0)) (const i64 0)))
    (call println_bool (eq (call errno) (call eagain)))

    ;; cancelled/nonblocking accept leaves the listener usable
    (let cl2 (call tcp_connect "127.0.0.1" (cast wrap u32 port) (const i64 1000)))
    (call println_bool (gt cl2 (const i64 0)))
    (let sv2 (call tcp_accept ls (const i64 0)))
    (call println_bool (gt sv2 (const i64 0)))
    (call net_close cl2)
    (call net_close sv2)

    ;; wildcard listen + hostname resolution
    (let lw (call tcp_listen "" (const u32 0) (const u32 4)))
    (call println_bool (gt lw (const i64 0)))
    (let wport (call local_port lw))
    (call println_bool (gt wport (const i64 0)))
    (let cw (call tcp_connect "localhost" (cast wrap u32 wport) (const i64 1000)))
    (call println_bool (gt cw (const i64 0)))
    (let sw (call tcp_accept lw (const i64 1000)))
    (call println_bool (gt sw (const i64 0)))
    (call net_close cw)
    (call net_close sw)
    (call net_close lw)

    ;; EOF after peer close, then closed-handle error mapping
    (call net_close cl)
    (call println_bool (call wait_read sv (const i64 1000)))
    (call println_string (call recv_or sv (const u64 64) (const i64 1000) "fb"))
    (call println_i64 (call send cl "x" (const i64 10)))
    (call println_bool (eq (call errno) (call ebadf)))
    (call println_string (call recv_or cl (const u64 16) (const i64 10) "closed"))
    (call println_bool (eq (call errno) (call ebadf)))
    (call println_bool (call wait_read cl (const i64 0)))
    (call println_i64 (call local_port cl))
    (call println_bool (eq (call errno) (call ebadf)))
    (call println_bool (eq (call tcp_accept cl (const i64 0)) (const i64 0)))
    (call net_close cl)
    (call net_close sv)

    ;; negative arguments
    (call println_bool (eq (call tcp_connect "" (const u32 80) (const i64 100))
                           (const i64 0)))
    (call println_bool (eq (call errno) (call einval)))
    (call println_bool (eq (call tcp_connect "127.0.0.1" (const u32 70000)
                           (const i64 100)) (const i64 0)))
    (call println_bool (eq (call errno) (call einval)))
    (call println_bool (eq (call tcp_listen "127.0.0.1" (const u32 70000)
                           (const u32 4)) (const i64 0)))
    (call println_bool (eq (call errno) (call einval)))

    ;; refused connect after listener close
    (call net_close ls)
    (call println_bool (eq (call tcp_connect "127.0.0.1" (cast wrap u32 port)
                           (const i64 500)) (const i64 0)))
    (call println_bool (eq (call errno) (call econnrefused)))

    ;; forged/stale handles never dereference
    (call println_i64 (call send (const i64 12345) "x" (const i64 10)))
    (call println_bool (eq (call errno) (call ebadf)))
    (call println_bool (eq (call tcp_accept (const i64 12345) (const i64 0))
                           (const i64 0)))
    (call println_bool (eq (call errno) (call ebadf)))
    (call println_bool (call wait_read (const i64 12345) (const i64 0)))
    (call println_i64 (call local_port (const i64 12345)))
    (call println_i64 (call fd (const i64 12345)))
    (call println_bool (eq (call errno) (call ebadf)))
    (call net_close (const i64 12345))
    (return (const u32 0))))
'''

FUNCTIONAL_EXPECTED = [
    "true", "true", "true",
    "true", "true", "true", "false", "10", "true", "hello anio",
    "timeout", "true", "true",
    "false",
    "3", "true", "bigfb", "", "abc",
    "true", "true", "true", "true", "true",
    "true", "true", "true", "true", "true",
    "true", "true", "", "-1", "true", "closed", "true", "false", "-1", "true",
    "true",
    "true", "true", "true", "true", "true", "true",
    "true", "true", "-1", "true", "true", "true", "false", "-1", "-1", "true",
]


def echo_large_server(payload_len):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    srv.settimeout(15.0)
    port = srv.getsockname()[1]
    errors = []

    def worker():
        conn = None
        try:
            for _ in range(2):
                conn, _ = srv.accept()
                conn.settimeout(15.0)
                total = 0
                while total < payload_len:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                conn.sendall(f"acked:{total}".encode())
                conn.close()
                conn = None
        except Exception as exc:  # pragma: no cover
            errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            try:
                srv.close()
            except OSError:
                pass

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    return port, th, errors


def large_echo_source(port, payload_len):
    repeat_count = payload_len // 2
    return f'''(anl 1 (module net_anio_large)
  (import "{ROOT}/lib/std/net.anl"
    (only tcp_connect send recv_or wait_read (close net_close)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string repeat))
  (fn main (params) (ret u32) (effects io alloc)
    (let payload (call repeat "ab" (const u64 {repeat_count})))
    (let cl (call tcp_connect "127.0.0.1" (const u32 {port}) (const i64 5000)))
    (call println_bool (gt cl (const i64 0)))
    (call println_i64 (call send cl payload (const i64 5000)))
    (call println_bool (call wait_read cl (const i64 5000)))
    (call println_string (call recv_or cl (const u64 64) (const i64 5000) "fb"))
    (call net_close cl)
    (return (const u32 0))))
'''


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anlnetanio-"))
    try:
        # 1. Provider selection and explicit failure matrix (one build,
        #    interpreter + native ASan per env).
        provider_src = tmp / "provider.anl"
        provider_src.write_text(PROVIDER_SOURCE)
        provider_exe = tmp / "provider_bin"
        build_native("provider", provider_src, provider_exe)

        cfg_async_anio = tmp / "async_anio.conf"
        cfg_async_anio.write_text("async=anio\n")
        cfg_net_anio = tmp / "net_anio.conf"
        cfg_net_anio.write_text("net=anio\n")

        cases = [
            ("default posix/epoll fallback", None, "posix", "epoll", True, None),
            ("async anio env", {"ANLANG_ASYNC_BACKEND": "anio"}, "posix", "anio", True, None),
            ("net anio env", {"ANLANG_NET_BACKEND": "anio"}, "anio", "epoll", True, None),
            ("explicit epoll fallback", {"ANLANG_ASYNC_BACKEND": "epoll", "ANLANG_NET_BACKEND": "posix"},
             "posix", "epoll", True, None),
            ("explicit io_uring fallback", {"ANLANG_ASYNC_BACKEND": "io_uring"}, "posix", "io_uring", True, None),
            ("config async anio", {"ANLANG_BACKENDS_FILE": str(cfg_async_anio)}, "posix", "anio", True, None),
            ("config net anio", {"ANLANG_BACKENDS_FILE": str(cfg_net_anio)}, "anio", "epoll", True, None),
            ("env overrides config", {"ANLANG_BACKENDS_FILE": str(cfg_async_anio),
                                      "ANLANG_ASYNC_BACKEND": "epoll"}, "posix", "epoll", True, None),
            ("unknown net provider", {"ANLANG_NET_BACKEND": "bogus"}, "bogus", "epoll", False, 22),
            ("unknown async provider", {"ANLANG_ASYNC_BACKEND": "bogus"}, "posix", "bogus", False, 22),
            ("reserved async kqueue", {"ANLANG_ASYNC_BACKEND": "kqueue"}, "posix", "kqueue", False, 38),
            ("reserved async iocp", {"ANLANG_ASYNC_BACKEND": "iocp"}, "posix", "iocp", False, 38),
            ("net anio async unknown", {"ANLANG_NET_BACKEND": "anio",
                                        "ANLANG_ASYNC_BACKEND": "bogus"},
             "anio", "bogus", False, 22),
            ("net anio async kqueue", {"ANLANG_NET_BACKEND": "anio",
                                       "ANLANG_ASYNC_BACKEND": "kqueue"},
             "anio", "kqueue", False, 38),
            ("net anio async iocp", {"ANLANG_NET_BACKEND": "anio",
                                     "ANLANG_ASYNC_BACKEND": "iocp"},
             "anio", "iocp", False, 38),
            ("unknown net async anio", {"ANLANG_NET_BACKEND": "bogus",
                                        "ANLANG_ASYNC_BACKEND": "anio"},
             "bogus", "anio", False, 22),
        ]
        for label, env_extra, nsel, asel, ok, errno in cases:
            run_pair(label, provider_src,
                     provider_expected(nsel, asel, ok, errno), tmp,
                     env_extra=env_extra, exe=provider_exe,
                     src_name="provider")
        print("net anio provider selection ok")

        # 2. Functional surface under anio: roundtrip, deadlines, cancel,
        #    EOF/error mapping and negative arguments on both backends.
        functional_src = tmp / "functional.anl"
        functional_src.write_text(FUNCTIONAL_SOURCE)
        run_pair("functional anio", functional_src, FUNCTIONAL_EXPECTED, tmp,
                 env_extra={"ANLANG_ASYNC_BACKEND": "anio"},
                 src_name="functional_anio")
        print("net anio tcp operations ok (anio)")

        # 3. Large payload partial-write/recv echo against a Python peer,
        #    also checking epoll fallback parity.
        payload_len = 131072
        port, th, errors = echo_large_server(payload_len)
        large_src = tmp / "large.anl"
        large_src.write_text(large_echo_source(port, payload_len))
        expected = ["true", str(payload_len), "true", f"acked:{payload_len}"]
        run_pair("large echo anio", large_src, expected, tmp,
                 env_extra={"ANLANG_ASYNC_BACKEND": "anio"},
                 src_name="large_anio")
        th.join(timeout=20)
        if errors:
            fail("large echo anio: server errors", *errors)

        port2, th2, errors2 = echo_large_server(payload_len)
        large_src2 = tmp / "large_epoll.anl"
        large_src2.write_text(large_echo_source(port2, payload_len))
        run_pair("large echo epoll fallback", large_src2, expected, tmp,
                 env_extra={"ANLANG_ASYNC_BACKEND": "epoll"},
                 src_name="large_epoll")
        th2.join(timeout=20)
        if errors2:
            fail("large echo epoll fallback: server errors", *errors2)
        print("net anio large transfer ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("net anio smoke ok")


if __name__ == "__main__":
    main()
