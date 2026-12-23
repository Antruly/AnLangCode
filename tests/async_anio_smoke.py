#!/usr/bin/env python3
"""Dual-backend smoke for the std.async anio provider and std.sched integration.

Covers:
- provider selection for ANLANG_ASYNC_BACKEND=anio / backends.conf and explicit
  failure of unknown/reserved providers (no silent fallback);
- std.async anio loop over the vendored AnLang epoll loop (std.anio):
  register/remove/wait/ready_* net handles through std.net.fd, timerfd
  readiness through std.async.timer_fd, level-ready semantics, error codes;
- std.async fallback providers (default epoll) still pass the same program;
- std.sched on the anio provider: core scheduler state/deadline/cancellation
  suite (anio op tokens + completion queue err_timeout()==110), concurrent
  socket/timer waits, and the single-threaded coroutine echo server;
- std.sched epoll fallback echo smoke.

Prints `async anio smoke ok` on success.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLS = ROOT / "anlang" / "lib" / "std"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

_inc = str(ROOT / "lib")
_old_inc = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old_inc}" if _old_inc else _inc

sys.path.insert(0, str(Path(__file__).resolve().parent))
import coro_sched_smoke as CS  # noqa: E402


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, env=None, timeout=60):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, timeout=timeout)


def asan_env(extra=None):
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    if extra:
        env.update(extra)
    return env


def clean_env(extra=None):
    env = dict(os.environ)
    env.pop("ANLANG_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    env.pop("LD_PRELOAD", None)
    env.pop("ASAN_OPTIONS", None)
    if extra:
        env.update(extra)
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


def build_native(label, src, tmp, out):
    rb = run([str(ANLANG), "build", str(src), "-o", str(out)])
    if rb.returncode != 0 or rb.stderr.strip():
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    return out


def run_program_pair(label, src_text, expected_lines, tmp, provider,
                     src_name=None):
    env_extra = {"ANLANG_ASYNC_BACKEND": provider} if provider else {}
    name = src_name or label
    src = tmp / f"{name}.anl"
    src.write_text(src_text)
    exe = tmp / f"{name}_bin"
    build_native(label, src, tmp, exe)
    expected = ("\n".join(expected_lines) + "\n").encode()

    ri = run([str(ANLANG), "run", str(src)], env=clean_env(env_extra))
    outi = normalize(ri.stdout, expected)
    if ri.returncode != 0 or outi != expected:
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
    return outi, outn


PROVIDER_SOURCE = f'''(anl 1 (module async_anio_provider)
  (import "{ROOT}/lib/std/async.anl" (only new (close async_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/backend.anl" (only selected))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (let e (call errno))
    (call println_string (call selected "async"))
    (call println_bool (gt lp (const i64 0)))
    (call println_i64 e)
    (if (gt lp (const i64 0)) (do (call async_close lp)) (do))
    (return (const u32 0))))
'''


def parse_provider_output(label, raw):
    lines = raw.decode("utf-8", "replace").splitlines()
    if len(lines) == 4 and lines[3] == "0":
        lines = lines[:3]
    if len(lines) != 3:
        fail(f"{label}: malformed provider output", raw)
    return lines[0], lines[1] == "true", int(lines[2])


def check_provider(name, src, exe, tmp, env_extra, expected_sel, expect_ok,
                   expected_errno=None):
    env = clean_env(env_extra)
    ri = run([str(ANLANG), "run", str(src)], env=env)
    if ri.returncode != 0:
        fail(f"{name}: interpreter failed", ri.stdout, ri.stderr)
    isel, iok, ierr = parse_provider_output(name + " interp", ri.stdout)
    rn = run([str(exe)], env=asan_env(env_extra))
    check_sanitizer(name, rn.stderr)
    if rn.returncode != 0:
        fail(f"{name}: native failed", rn.stdout, rn.stderr)
    nsel, nok, nerr = parse_provider_output(name + " native", rn.stdout)
    for label, sel, ok, err in (("interp", isel, iok, ierr),
                                ("native", nsel, nok, nerr)):
        if sel != expected_sel or ok != expect_ok:
            fail(f"{name}: {label} provider mismatch",
                 f"sel={sel!r} ok={ok!r} errno={err}")
        if expected_errno is not None and err != expected_errno:
            fail(f"{name}: {label} errno mismatch",
                 f"expected={expected_errno} got={err}")


def echo_server(count):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def worker():
        try:
            for _ in range(count):
                conn, _ = srv.accept()
                data = conn.recv(128)
                conn.sendall(data)
                conn.close()
        finally:
            srv.close()

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    return port, th


ASYNC_SOURCE = f'''(anl 1 (module async_anio_loop)
  (import "{ROOT}/lib/std/net.anl"
    (only tcp_connect send recv_or fd (close net_close)))
  (import "{ROOT}/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events timer_new timer_read
          timer_close timer_fd read_event write_event (close async_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    ;; forged/invalid loop handles fail safely with EBADF
    (call println_bool (not (call add (const i64 12345) (const i64 12345) (call read_event))))
    (call println_i64 (call errno))
    (call println_i64 (call wait (const i64 12345) (const i64 0)))
    (call println_i64 (call errno))
    (call println_bool (not (call remove (const i64 12345) (const i64 12345))))
    (call println_i64 (call errno))
    ;; std.net.fd capability
    (let h (call tcp_connect "127.0.0.1" (const u32 {{port}}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (let hfd (call fd h))
    (call println_bool (gt hfd (const i64 0)))
    (call println_bool (eq (call fd (const i64 12345)) (const i64 -1)))
    (call println_i64 (call errno))
    ;; invalid event masks
    (call println_bool (not (call add lp h (const u32 0))))
    (call println_i64 (call errno))
    (call println_bool (not (call add lp h (const u32 4))))
    (call println_i64 (call errno))
    (call println_bool (not (call add lp h (const u32 7))))
    (call println_i64 (call errno))
    ;; socket readiness through anio add_fd/ready_token/ready_events
    (call println_i64 (call send h "ping" (const i64 1000)))
    (call println_bool (call add lp h (call read_event)))
    (call println_bool (not (call add lp h (call write_event))))
    (call println_i64 (call errno))
    (call println_bool (not (call add lp h (call read_event))))
    (call println_i64 (call errno))
    (call println_i64 (call wait lp (const i64 2000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) h))
    (call println_bool (ne (band (call ready_events lp (const i64 0)) (const u32 1)) (const u32 0)))
    (call println_i64 (call ready_handle lp (const i64 100)))
    (call println_bool (eq (call ready_events lp (const i64 100)) (const u32 0)))
    (call println_i64 (call wait lp (const i64 0)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call println_bool (call remove lp h))
    (call println_i64 (call wait lp (const i64 50)))
    ;; timerfd handle mapped through std.async.timer_fd
    (let tm (call timer_new (const i64 20) (const i64 0)))
    (call println_bool (gt tm (const i64 0)))
    (call println_bool (gt (call timer_fd tm) (const i64 0)))
    (call println_bool (not (call add lp tm (const u32 4))))
    (call println_i64 (call errno))
    (call println_bool (call add lp tm (call read_event)))
    (call println_i64 (call wait lp (const i64 1000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) tm))
    (call println_bool (gt (call timer_read tm) (const i64 0)))
    (call println_bool (call remove lp tm))
    (call println_i64 (call wait lp (const i64 20)))
    (call timer_close tm)
    ;; closed handles and invalid timer handles are rejected with EBADF
    (call net_close h)
    (call println_bool (not (call add lp h (call read_event))))
    (call println_i64 (call errno))
    (call println_bool (eq (call fd h) (const i64 -1)))
    (call println_i64 (call errno))
    (call println_bool (eq (call timer_fd (const i64 12345)) (const i64 -1)))
    (call println_i64 (call errno))
    (call async_close lp)
    (call println_i64 (call wait lp (const i64 0)))
    (call println_i64 (call errno))
    (call async_close lp)
    (return (const u32 0))))
'''


def async_probe(tmp, provider):
    port, th = echo_server(2)
    src = ASYNC_SOURCE.format(port=port)
    expected = [
        "true", "true", "9", "-1", "9", "true", "9", "true",
        "true", "true", "9", "true", "22", "true", "22", "true",
        "22", "4", "true", "true", "17", "true", "17", "1", "true",
        "true", "0", "true", "1", "ping", "true", "0", "true",
        "true", "true", "22", "true", "1", "true", "true", "true",
        "0", "true", "9", "true", "9", "true", "9", "-1", "9",
    ]
    run_program_pair(f"async anio probe ({provider})", src, expected, tmp,
                     provider, src_name=f"async_probe_{provider}")
    th.join(timeout=3)
    print(f"async provider operations ok ({provider})")


SCHED_CANCEL_IO_SOURCE = f'''(anl 1 (module sched_anio_io)
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro cancel
          release run_once run_until_idle active_count ready_count wait_read
          (state_waiting_io s_wait_io) (state_cancelled s_cancelled)))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (state c_state) (set_state c_set_state)
          (slot_get c_slot_get) (slot_set c_slot_set) (done c_done)
          (set_done c_set_done)))
  (import "{ANLS}/net.anl"
    (only tcp_connect send recv_or (close net_close)))
  (import "{ANLS}/io.anl" (only println_bool println_i64))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let st (call c_state c))
    (if (eq st (const i64 0))
      (do
        (call c_set_state c (const i64 1))
        (let h (cast wrap i64 (call c_slot_get c (const u32 2))))
        (let ok (call wait_read s task h))
        (if ok
          (do (call c_slot_set c (const u32 1) (const i64 1)))
          (do
            (let cf (call cancel s task))
            (call println_bool cf))))
      (do
        (let h2 (cast wrap i64 (call c_slot_get c (const u32 2))))
        (let got (call recv_or h2 (const u64 64) (const i64 100) "fb"))
        (let glen (str.len got))
        (call println_i64 (cast wrap i64 glen))
        (call net_close h2)
        (let okd (call cancel s task))
        (call println_bool okd)))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (call println_bool (gt s (const i64 0)))
    (let h (call tcp_connect "127.0.0.1" (const u32 {{port}}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (let sent (call send h "x" (const i64 1000)))
    (call println_bool (gt sent (const i64 0)))
    (let c (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set c (const u32 2) h)
    (let t (call add s c))
    (let n (call run_until_idle s (fnref step)))
    (call println_i64 n)
    (call println_bool (eq (call task_state s t) (call s_wait_io)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_bool (call cancel s t))
    (call println_bool (not (call cancel s t)))
    (call println_bool (eq (call task_state s t) (call s_cancelled)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call net_close h)
    ;; registration on a closed handle fails safely on the anio/epoll loop
    (let c2 (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set c2 (const u32 2) h)
    (let t2 (call add s c2))
    (let r2 (call run_once s (const i64 0) (fnref step)))
    (call println_i64 r2)
    (call println_bool (eq (call c_slot_get c2 (const u32 1)) (const i64 0)))
    (call println_bool (call release s t))
    (call println_bool (call release s t2))
    (call println_bool (call sch_free s))
    (call println_bool (not (call sch_free s)))
    (return (const u32 0))))
'''

SCHED_CANCEL_IO_EXPECTED = [
    "true", "true", "true", "1", "true", "1",
    "true", "true", "true", "0", "0", "0",
    "true", "1", "true",
    "true", "true", "true", "true",
]


def cancel_io_case(tmp, provider):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    stop = threading.Event()
    errs = []

    def worker():
        # Keep the listener open for both interpreter and native runs and do
        # not time out while the client compiles/starts; accept connections
        # until the test explicitly stops the peer.
        try:
            srv.settimeout(0.2)
            while not stop.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError as exc:
                    if not stop.is_set():
                        errs.append(str(exc))
                    break
                try:
                    conn.settimeout(0.2)
                    try:
                        conn.recv(16)
                    except OSError:
                        pass
                    time.sleep(0.4)
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            try:
                srv.close()
            except OSError:
                pass

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    src = SCHED_CANCEL_IO_SOURCE.format(port=port)
    run_program_pair(f"sched cancel io ({provider})", src,
                     SCHED_CANCEL_IO_EXPECTED, tmp, provider,
                     src_name=f"sched_cancel_io_{provider}")
    stop.set()
    th.join(timeout=5)
    if errs:
        fail(f"sched cancel io ({provider}): server errors", *errs)
    print(f"sched io cancellation ok ({provider})")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anlasyncanio-"))
    try:
        # 1. Provider selection: anio via env and config, explicit failures.
        provider_src = tmp / "provider.anl"
        provider_src.write_text(PROVIDER_SOURCE)
        provider_exe = tmp / "provider_bin"
        build_native("provider", provider_src, tmp, provider_exe)
        check_provider("provider anio env", provider_src, provider_exe, tmp,
                       {"ANLANG_ASYNC_BACKEND": "anio"}, "anio", True)
        cfg_anio = tmp / "anio.conf"
        cfg_anio.write_text("async=anio\n")
        check_provider("provider anio config", provider_src, provider_exe, tmp,
                       {"ANLANG_BACKENDS_FILE": str(cfg_anio)}, "anio", True)
        check_provider("provider env over config", provider_src, provider_exe,
                       tmp, {"ANLANG_BACKENDS_FILE": str(cfg_anio),
                             "ANLANG_ASYNC_BACKEND": "epoll"}, "epoll", True)
        cfg_epoll = tmp / "epoll.conf"
        cfg_epoll.write_text("async=epoll\n")
        check_provider("provider epoll config", provider_src, provider_exe, tmp,
                       {"ANLANG_BACKENDS_FILE": str(cfg_epoll)}, "epoll", True)
        check_provider("provider anio env over epoll config", provider_src,
                       provider_exe, tmp, {"ANLANG_BACKENDS_FILE": str(cfg_epoll),
                                           "ANLANG_ASYNC_BACKEND": "anio"},
                       "anio", True)
        check_provider("provider unknown", provider_src, provider_exe, tmp,
                       {"ANLANG_ASYNC_BACKEND": "foo"}, "foo", False, 22)
        check_provider("provider kqueue", provider_src, provider_exe, tmp,
                       {"ANLANG_ASYNC_BACKEND": "kqueue"}, "kqueue", False, 38)
        check_provider("provider iocp", provider_src, provider_exe, tmp,
                       {"ANLANG_ASYNC_BACKEND": "iocp"}, "iocp", False, 38)
        print("anio provider selection ok")

        # 2. std.async anio program with net/timer/ready/fd/error coverage.
        #    Same program must also pass on the epoll fallback provider.
        async_probe(tmp, "anio")
        async_probe(tmp, "epoll")

        # 3. std.sched on the anio provider: full core state/deadline/cancel
        #    suite (op tokens + completion queue timeout 110), concurrent
        #    socket/timer waits, IO cancellation, echo server.
        CS.run_pair("core_anio", CS.CORE_SOURCE.format(mod="core_anio"),
                    CS.CORE_EXPECTED, tmp, provider="anio")
        print("core scheduler ok (anio)")
        cancel_io_case(tmp, "anio")
        CS.multi_case(tmp, "anio", "interp")
        CS.multi_case(tmp, "anio", "native")
        CS.echo_case(tmp, "anio", "interp", [b"alpha", b"beta"])
        CS.echo_case(tmp, "anio", "native", [b"alpha", b"beta"])

        # 4. std.sched epoll fallback echo still works.
        CS.echo_case(tmp, "epoll", "native", [b"gamma", b"delta"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("async anio smoke ok")


if __name__ == "__main__":
    main()
