#!/usr/bin/env python3
"""Dual-backend smoke for std.async provider selection and io_uring loop."""
import os, shutil, socket, subprocess, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
_inc = str(ROOT / "lib")
_old = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old}" if _old else _inc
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


def clean_env(extra):
    env = dict(os.environ)
    env.pop("ANLANG_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    env.update(extra)
    return env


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


def build_native(name, src, tmp):
    exe = tmp / name
    rb = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if rb.returncode != 0 or rb.stderr.strip():
        fail(f"{name}: native build failed", rb.stdout, rb.stderr)
    return exe


def run_pair(name, src, exe, env_extra, expected, asan=False):
    env = clean_env(env_extra)
    ri = run([str(ANLANG), "run", str(src)], env=env)
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if ri.returncode != 0 or out != expected:
        fail(f"{name}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={out!r}",
             f"stderr={ri.stderr!r}")
    nenv = asan_env() if asan else dict(os.environ)
    nenv.pop("ANLANG_ASYNC_BACKEND", None)
    nenv.pop("ANLANG_BACKENDS_FILE", None)
    nenv.update(env_extra)
    rn = run([str(exe)], env=nenv)
    if asan:
        check_asan_stderr(name, rn.stderr)
    nout = rn.stdout
    if nout == expected + b"0\n":
        nout = expected
    if rn.returncode != 0 or nout != expected:
        fail(f"{name}: native mismatch",
             f"rc={rn.returncode}", f"stdout={nout!r}",
             f"stderr={rn.stderr!r}")
    return ri.stdout, rn.stdout


PROVIDER_FIXTURE = f'''(anl 1 (module asyncprovsmoke)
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
    try:
        err = int(lines[2])
    except ValueError:
        fail(f"{label}: malformed errno line", raw)
    if lines[1] not in ("true", "false"):
        fail(f"{label}: malformed bool line", raw)
    return lines[0], lines[1] == "true", err


def check_provider_pair(name, src, exe, env_extra, expected_sel, expect_ok,
                        expected_errno=None):
    env = clean_env(env_extra)
    ri = run([str(ANLANG), "run", str(src)], env=env)
    if ri.returncode != 0:
        fail(f"{name}: interpreter failed", ri.stdout, ri.stderr)
    isel, iok, ierr = parse_provider_output(name + " interp", ri.stdout)
    nenv = asan_env()
    nenv.pop("ANLANG_ASYNC_BACKEND", None)
    nenv.pop("ANLANG_BACKENDS_FILE", None)
    nenv.update(env_extra)
    rn = run([str(exe)], env=nenv)
    check_asan_stderr(name, rn.stderr)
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
    return isel, iok, ierr


def epoll_source(port):
    return f'''(anl 1 (module asyncprovloop)
  (import "{ROOT}/lib/std/net.anl" (only tcp_connect send recv_or (close net_close)))
  (import "{ROOT}/lib/std/async.anl" (only new add remove wait ready_handle ready_events timer_new timer_read timer_close read_event (close async_close)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call tcp_connect "127.0.0.1" (const u32 {port}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (call println_i64 (call send h "ping" (const i64 1000)))
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    (call println_bool (call add lp h (call read_event)))
    (call println_i64 (call wait lp (const i64 2000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) h))
    (call println_bool (ne (band (call ready_events lp (const i64 0)) (const u32 1)) (const u32 0)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call println_bool (call remove lp h))
    (call println_i64 (call wait lp (const i64 30)))
    (call net_close h)
    (let tm (call timer_new (const i64 20) (const i64 0)))
    (call println_bool (gt tm (const i64 0)))
    (call println_bool (call add lp tm (call read_event)))
    (call println_i64 (call wait lp (const i64 1000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) tm))
    (call println_bool (gt (call timer_read tm) (const i64 0)))
    (call println_bool (call remove lp tm))
    (call println_i64 (call wait lp (const i64 20)))
    (call timer_close tm)
    (call async_close lp)
    (return (const u32 0))))
'''


def uring_source(port):
    return f'''(anl 1 (module asyncprovuring)
  (import "{ROOT}/lib/std/net.anl" (only tcp_connect send recv_or (close net_close)))
  (import "{ROOT}/lib/std/async.anl" (only new add remove wait ready_handle ready_events timer_new timer_read timer_close read_event (close async_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only enosys eperm))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string concat format_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (let ne (call errno))
    (if (le lp (const i64 0))
      (do
        (if (or (eq ne (call enosys)) (eq ne (call eperm)))
          (do
            (call println_string (call concat "SKIP io_uring async unavailable errno=" (call format_i64 ne)))
            (return (const u32 0)))
          (do
            (call println_string (call concat "io_uring async new failed errno=" (call format_i64 ne)))
            (return (const u32 2)))))
      (do))
    (call println_string "REAL io_uring async loop")
    (let h (call tcp_connect "127.0.0.1" (const u32 {port}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (call println_i64 (call send h "ping" (const i64 1000)))
    (call println_bool (call add lp h (call read_event)))
    (call println_i64 (call wait lp (const i64 2000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) h))
    (call println_bool (ne (band (call ready_events lp (const i64 0)) (const u32 1)) (const u32 0)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call println_bool (call remove lp h))
    (call println_i64 (call wait lp (const i64 30)))
    (call net_close h)
    (let tm (call timer_new (const i64 20) (const i64 0)))
    (call println_bool (gt tm (const i64 0)))
    (call println_bool (call add lp tm (call read_event)))
    (call println_i64 (call wait lp (const i64 1000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) tm))
    (call println_bool (gt (call timer_read tm) (const i64 0)))
    (call println_bool (call remove lp tm))
    (call println_i64 (call wait lp (const i64 20)))
    (call timer_close tm)
    (call async_close lp)
    (return (const u32 0))))
'''


LEAK_FIXTURE = f'''(anl 1 (module asyncprovleak)
  (import "{ROOT}/lib/std/async.anl" (only new (close async_close)))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))
  (fn main (params) (ret u32) (effects io alloc)
    (call sleep_ms (const u64 1500))
    (let i (const u32 0))
    (while (lt i (const u32 20))
      (do
        (let lp (call new))
        (if (le lp (const i64 0)) (do (return (const u32 3))) (do))
        (call async_close lp)
        (set i (add i (const u32 1)))))
    (call sleep_ms (const u64 1500))
    (return (const u32 0))))
'''


def count_fds(pid):
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None


def fd_leak_check(tmp):
    src = tmp / "async_provider_leak.anl"
    src.write_text(LEAK_FIXTURE)
    exe = build_native("async_provider_leak", src, tmp)
    env = asan_env()
    env["ANLANG_ASYNC_BACKEND"] = "io_uring"
    proc = subprocess.Popen([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env)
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
    check_asan_stderr("async_provider leak", err)
    if proc.returncode != 0 or out or err.strip():
        fail("async_provider leak: program failed",
             f"rc={proc.returncode}", f"stdout={out!r}", f"stderr={err!r}")
    if not before_samples or not after_samples:
        fail("async_provider leak: could not sample /proc/self/fd before/after loop")
    before = before_samples[-1]
    after = after_samples[-1]
    if before != after:
        fail(f"async_provider leak: fd count changed before={before} after={after}")
    print(f"fd count before={before} after={after}")


tmp = Path(tempfile.mkdtemp(prefix="anlasyncprov-"))
try:
    provider_src = tmp / "async_provider_provider.anl"
    provider_src.write_text(PROVIDER_FIXTURE)
    provider_exe = build_native("async_provider_provider", provider_src, tmp)

    # Unknown and reserved providers fail explicitly with the documented errno.
    check_provider_pair("provider foo", provider_src, provider_exe,
                        {"ANLANG_ASYNC_BACKEND": "foo"}, "foo", False, 22)
    check_provider_pair("provider kqueue", provider_src, provider_exe,
                        {"ANLANG_ASYNC_BACKEND": "kqueue"}, "kqueue", False, 38)
    check_provider_pair("provider iocp", provider_src, provider_exe,
                        {"ANLANG_ASYNC_BACKEND": "iocp"}, "iocp", False, 38)

    # Config file vs environment precedence.
    cfg_epoll = tmp / "async_epoll.conf"
    cfg_epoll.write_text("async=epoll\n")
    check_provider_pair("cfg epoll + env foo", provider_src, provider_exe,
                        {"ANLANG_BACKENDS_FILE": str(cfg_epoll),
                         "ANLANG_ASYNC_BACKEND": "foo"}, "foo", False, 22)
    cfg_foo = tmp / "async_foo.conf"
    cfg_foo.write_text("async=foo\n")
    check_provider_pair("cfg foo + env epoll", provider_src, provider_exe,
                        {"ANLANG_BACKENDS_FILE": str(cfg_foo),
                         "ANLANG_ASYNC_BACKEND": "epoll"}, "epoll", True)

    # Default epoll loop over a loopback net handle plus timer join.
    port, th = echo_server(2)
    epoll_src = tmp / "async_provider_epoll.anl"
    epoll_src.write_text(epoll_source(port))
    epoll_exe = build_native("async_provider_epoll", epoll_src, tmp)
    epoll_expected = b"\n".join([
        b"true", b"4", b"true", b"true", b"1", b"true", b"true",
        b"ping", b"true", b"0", b"true", b"true", b"1", b"true",
        b"true", b"true", b"0",
    ]) + b"\n"
    run_pair("epoll loop", epoll_src, epoll_exe, {}, epoll_expected, asan=True)
    th.join(timeout=2)
    check_provider_pair("provider default", provider_src, provider_exe,
                        {}, "epoll", True)

    # io_uring provider (env passed to both interpreter and native binary).
    port_u, th_u = echo_server(2)
    uring_src = tmp / "async_provider_uring.anl"
    uring_src.write_text(uring_source(port_u))
    uring_exe = build_native("async_provider_uring", uring_src, tmp)
    env_u = {"ANLANG_ASYNC_BACKEND": "io_uring"}
    ri = run([str(ANLANG), "run", str(uring_src)], env=clean_env(env_u))
    if ri.returncode != 0:
        fail("io_uring interp failed", ri.stdout, ri.stderr)
    nenv = asan_env()
    nenv.pop("ANLANG_ASYNC_BACKEND", None)
    nenv.pop("ANLANG_BACKENDS_FILE", None)
    nenv.update(env_u)
    rn = run([str(uring_exe)], env=nenv)
    check_asan_stderr("io_uring native", rn.stderr)
    if rn.returncode != 0:
        fail("io_uring native failed", rn.stdout, rn.stderr)
    uring_expected = b"\n".join([
        b"REAL io_uring async loop",
        b"true", b"4", b"true", b"1", b"true", b"true",
        b"ping", b"true", b"0",
        b"true", b"true", b"1", b"true", b"true", b"true", b"0",
    ]) + b"\n"
    skipped_kinds = set()
    skip_lines = []
    for label, raw in (("interp", ri.stdout), ("native", rn.stdout)):
        out = raw
        if out == uring_expected + b"0\n":
            out = uring_expected
        if out == uring_expected:
            continue
        if out.startswith(b"SKIP io_uring async unavailable errno="):
            skipped_kinds.add(label)
            skip_lines.append(out.decode("utf-8", "replace").strip())
            continue
        fail(f"io_uring {label} mismatch",
             f"rc={ri.returncode if label == 'interp' else rn.returncode}",
             f"stdout={out!r}", f"stderr={(ri.stderr if label == 'interp' else rn.stderr)!r}")
    skipped = bool(skipped_kinds)
    if skipped:
        if len(skipped_kinds) != 2:
            fail("io_uring skip mismatch between interpreter and native", *skip_lines)
        print(skip_lines[0])
    else:
        print("REAL io_uring async loop")
        fd_leak_check(tmp)
    th_u.join(timeout=2)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("async provider smoke ok")
