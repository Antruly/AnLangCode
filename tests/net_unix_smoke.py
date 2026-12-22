#!/usr/bin/env python3
"""Dual-backend smoke test for std.net Unix-domain stream/dgram sockets.

Exercises AnLang client/server streams against Python AF_UNIX endpoints,
two-way datagram send_to/recvfrom/send_last and connected dgram, path length
boundaries, existing-path/permission/missing-parent errors, forged/closed
handle rejection, blocking timeout semantics and socket-path cleanup.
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
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

PERM_TEST = os.geteuid() != 0


def anl_str(s: str) -> str:
    parts = []
    for ch in s:
        code = ord(ch)
        if ch == '"':
            parts.append('\\"')
        elif ch == "\\":
            parts.append("\\\\")
        elif ch == "\n":
            parts.append("\\n")
        elif ch == "\r":
            parts.append("\\r")
        elif ch == "\t":
            parts.append("\\t")
        elif 32 <= code < 127:
            parts.append(ch)
        else:
            parts.append(f"\\u{{{code:x}}}")
    return '"' + "".join(parts) + '"'


def exact_len_path(base: Path, n: int, ch: str) -> Path:
    """Build a path of exactly n bytes under base."""
    name_len = n - len(str(base)) - 1
    if not (1 <= name_len <= 255):
        raise RuntimeError(f"temp base too long for {n}-byte path: {base}")
    p = base / (ch * name_len)
    assert len(str(p)) == n, (len(str(p)), n)
    return p


def run_backend(use_native: bool) -> None:
    tmp_root = "/tmp" if Path("/tmp").is_dir() else None
    base = Path(tempfile.mkdtemp(prefix="unl-", dir=tmp_root))

    echo_path = base / "echo.sock"
    listen_path = base / "listen.sock"
    dgram_py_path = base / "dgram_py.sock"
    dgram_anl_path = base / "dgram_anl.sock"
    dgram_conn_path = base / "dgram_conn.sock"
    client_path = base / "client.sock"
    py_client_path = base / "pyclient.sock"
    existing_path = base / "existing"
    dup_path = base / "dup.sock"
    perm_dir = base / "locked"
    perm_sock_path = base / "perm.sock"
    missing_path = base / "missing" / "s.sock"
    p107 = exact_len_path(base, 107, "a")
    p108 = exact_len_path(base, 108, "b")
    bound_long_path = base / "boundlong.sock"
    gate_path = base / "gate"

    existing_path.write_text("keep")
    perm_dir.mkdir()
    os.chmod(perm_dir, 0o500)

    sockets = []
    threads = []
    errors = []
    outcomes = {
        "stream_replies": [],
        "dgram_py_got": [],
        "dgram_anl_reply": None,
        "dgram_conn_got": [],
    }

    def fail_thread(name, exc):
        errors.append(f"{name}: {type(exc).__name__}: {exc}")

    # Python AF_UNIX stream echo peer for AnLang unix_connect.
    echo_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    echo_srv.bind(str(echo_path))
    echo_srv.listen(4)
    echo_srv.settimeout(30.0)
    sockets.append(echo_srv)

    def echo_worker():
        try:
            conn, _ = echo_srv.accept()
            sockets.append(conn)
            conn.settimeout(30.0)
            data = conn.recv(128)
            conn.sendall(data)
            time.sleep(0.25)
            conn.sendall(b"later")
            time.sleep(0.10)
            conn.close()
        except Exception as exc:  # pragma: no cover - surfaced via errors
            fail_thread("echo", exc)

    threads.append(threading.Thread(target=echo_worker, daemon=True))

    # Python AF_UNIX stream client pair for AnLang unix_listen/unix_accept.
    def stream_client_worker():
        try:
            deadline = time.monotonic() + 30.0
            while not gate_path.exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("gate file not created")
                time.sleep(0.01)
            for msg, want in ((b"first", b"reply1"), (b"second", b"reply2")):
                c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sockets.append(c)
                c.settimeout(30.0)
                c.connect(str(listen_path))
                c.sendall(msg)
                got = c.recv(64)
                outcomes["stream_replies"].append(got)
                if got != want:
                    raise AssertionError(f"stream reply {got!r} != {want!r}")
                c.close()
        except Exception as exc:  # pragma: no cover
            fail_thread("stream_client", exc)

    threads.append(threading.Thread(target=stream_client_worker, daemon=True))

    # Python AF_UNIX dgram peer for AnLang bound-client send_to/recv.
    dgram_py_srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    dgram_py_srv.bind(str(dgram_py_path))
    dgram_py_srv.settimeout(30.0)
    sockets.append(dgram_py_srv)

    def dgram_py_worker():
        try:
            data, addr = dgram_py_srv.recvfrom(128)
            outcomes["dgram_py_got"].append(data)
            dgram_py_srv.sendto(b"pong dgram", addr)
        except Exception as exc:  # pragma: no cover
            fail_thread("dgram_py", exc)

    threads.append(threading.Thread(target=dgram_py_worker, daemon=True))

    # Python bound AF_UNIX dgram client for AnLang dgram server.
    py_client = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    py_client.bind(str(py_client_path))
    py_client.settimeout(30.0)
    sockets.append(py_client)

    def dgram_anl_client_worker():
        try:
            deadline = time.monotonic() + 30.0
            while not dgram_anl_path.exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("AnLang dgram server path not created")
                time.sleep(0.01)
            py_client.sendto(b"hello dgram", str(dgram_anl_path))
            data, _ = py_client.recvfrom(128)
            outcomes["dgram_anl_reply"] = data
        except Exception as exc:  # pragma: no cover
            fail_thread("dgram_anl_client", exc)

    threads.append(threading.Thread(target=dgram_anl_client_worker, daemon=True))

    # Python AF_UNIX dgram receiver for AnLang unix_dgram_connect + unix_send.
    dgram_conn_srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    dgram_conn_srv.bind(str(dgram_conn_path))
    dgram_conn_srv.settimeout(30.0)
    sockets.append(dgram_conn_srv)

    def dgram_conn_worker():
        try:
            data, _ = dgram_conn_srv.recvfrom(128)
            outcomes["dgram_conn_got"].append(data)
        except Exception as exc:  # pragma: no cover
            fail_thread("dgram_conn", exc)

    threads.append(threading.Thread(target=dgram_conn_worker, daemon=True))

    # Permission-denied peer socket: connect to a mode-000 AF_UNIX listener.
    perm_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    perm_srv.bind(str(perm_sock_path))
    perm_srv.listen(1)
    perm_srv.settimeout(30.0)
    os.chmod(perm_sock_path, 0)
    sockets.append(perm_srv)

    stmts = []
    expected = []
    temp_id = [0]

    def emit(line: str) -> None:
        stmts.append("    " + line)

    def new_temp() -> str:
        temp_id[0] += 1
        return f"v{temp_id[0]}"

    def want_bool(expr: str, want: bool) -> None:
        emit(f"(call println_bool {expr})")
        expected.append(b"true" if want else b"false")

    def want_i64(expr: str, want: int) -> None:
        emit(f"(call println_i64 {expr})")
        expected.append(str(want).encode())

    def want_str(expr: str, want: str) -> None:
        emit(f"(call println_string {expr})")
        expected.append(want.encode())

    def fail_i64_handle(expr: str, errno_fn: str | None = None) -> None:
        """Expect an expression returning i64 handle/result 0 or -1."""
        v = new_temp()
        emit(f"(let {v} {expr})")
        if errno_fn is not None:
            e = new_temp()
            emit(f"(let {e} (call errno))")
            want_bool(f"(eq {v} (const i64 0))", True)
            want_bool(f"(eq {e} (call {errno_fn}))", True)
        else:
            want_bool(f"(eq {v} (const i64 -1))", True)

    def fail_handle(expr: str, errno_fn: str | None = None, ret: int = 0) -> None:
        v = new_temp()
        emit(f"(let {v} {expr})")
        if errno_fn is not None:
            e = new_temp()
            emit(f"(let {e} (call errno))")
            want_bool(f"(eq {v} (const i64 {ret}))", True)
            want_bool(f"(eq {e} (call {errno_fn}))", True)
        else:
            want_bool(f"(eq {v} (const i64 {ret}))", True)

    # ---- 1. Stream client: connect/send/recv/timeouts/close/forged ----
    h = new_temp()
    emit(f"(let {h} (call unix_connect {anl_str(str(echo_path))} (const i64 1000)))")
    want_bool(f"(gt {h} (const i64 0))", True)
    fdh = new_temp()
    emit(f"(let {fdh} (call fd {h}))")
    want_bool(f"(gt {fdh} (const i64 0))", True)
    want_bool(f"(call wait_write {h} (const i64 1000))", True)
    want_bool(f"(call wait_read {h} (const i64 0))", False)
    want_i64(f"(call unix_send {h} \"hello unix\" (const i64 1000))", 10)
    want_bool(f"(call wait_read {h} (const i64 1000))", True)
    want_str(f'(call unix_recv_or {h} (const u64 128) (const i64 1000) "fb")', "hello unix")
    t0 = new_temp()
    emit(f"(let {t0} (call monotonic_ms))")
    want_str(f'(call unix_recv_or {h} (const u64 64) (const i64 100) "timeout")', "timeout")
    t1 = new_temp()
    emit(f"(let {t1} (call monotonic_ms))")
    want_bool(f"(ge (sub {t1} {t0}) (const u64 50))", True)
    want_bool(f"(call wait_read {h} (const i64 1000))", True)
    want_str(f'(call unix_recv_or {h} (const u64 64) (const i64 1000) "fb")', "later")
    want_str(f'(call unix_recv {h} (const u64 64) (const i64 1000))', "")
    want_str(f'(call unix_recv_or {h} (const u64 1048577) (const i64 10) "too-big")', "too-big")
    emit(f"(call unix_close {h})")
    emit(f"(call unix_close {h})")
    fail_i64_handle(f'(call unix_send {h} "x" (const i64 10))')
    want_str(f'(call unix_recv_or {h} (const u64 16) (const i64 10) "post-close")', "post-close")
    want_bool(f"(call wait_read {h} (const i64 10))", False)
    fail_handle(f"(call fd {h})", "ebadf", ret=-1)

    # ---- 2. Stream server: listen/nonblocking+blocking accept/echo/cleanup ----
    listener = new_temp()
    emit(f"(let {listener} (call unix_listen {anl_str(str(listen_path))} (const u32 8)))")
    want_bool(f"(gt {listener} (const i64 0))", True)
    want_bool(f"(gt (call kind {anl_str(str(listen_path))}) (const i64 0))", True)
    fail_handle(f"(call unix_accept {listener} (const i64 0))", None, ret=0)
    ta0 = new_temp()
    emit(f"(let {ta0} (call monotonic_ms))")
    fail_handle(f"(call unix_accept {listener} (const i64 100))", None, ret=0)
    ta1 = new_temp()
    emit(f"(let {ta1} (call monotonic_ms))")
    want_bool(f"(ge (sub {ta1} {ta0}) (const u64 50))", True)
    want_bool(f"(call write_file {anl_str(str(gate_path))} \"go\")", True)
    c1 = new_temp()
    emit(f"(let {c1} (call unix_accept {listener} (const i64 3000)))")
    want_bool(f"(gt {c1} (const i64 0))", True)
    want_bool(f"(call wait_read {c1} (const i64 1000))", True)
    want_str(f'(call unix_recv_or {c1} (const u64 64) (const i64 1000) "fb")', "first")
    want_i64(f'(call unix_send {c1} "reply1" (const i64 1000))', 6)
    emit(f"(call unix_close {c1})")
    want_bool(f"(gt (call kind {anl_str(str(listen_path))}) (const i64 0))", True)
    c2 = new_temp()
    emit(f"(let {c2} (call unix_accept {listener} (const i64 3000)))")
    want_bool(f"(gt {c2} (const i64 0))", True)
    want_bool(f"(call wait_read {c2} (const i64 1000))", True)
    want_str(f'(call unix_recv_or {c2} (const u64 64) (const i64 1000) "fb")', "second")
    want_i64(f'(call unix_send {c2} "reply2" (const i64 1000))', 6)
    emit(f"(call unix_close {c2})")
    emit(f"(call unix_close {listener})")
    want_bool(f"(eq (call kind {anl_str(str(listen_path))}) (const i64 0))", True)
    emit(f"(call unix_close {listener})")
    fail_handle(f"(call unix_connect {anl_str(str(listen_path))} (const i64 100))", "enoent", ret=0)

    # ---- 3. Dgram bound client: send_to/recv/cleanup/rebind/post-close ----
    dph = new_temp()
    emit(f"(let {dph} (call unix_dgram_bind {anl_str(str(client_path))}))")
    want_bool(f"(gt {dph} (const i64 0))", True)
    want_bool(f"(gt (call kind {anl_str(str(client_path))}) (const i64 0))", True)
    want_i64(
        f"(call unix_dgram_send_to {dph} {anl_str(str(dgram_py_path))} \"ping dgram\" (const i64 1000))",
        10,
    )
    want_bool(f"(call wait_read {dph} (const i64 1000))", True)
    want_str(f'(call unix_recv_or {dph} (const u64 128) (const i64 1000) "fb")', "pong dgram")
    emit(f"(call unix_close {dph})")
    want_bool(f"(eq (call kind {anl_str(str(client_path))}) (const i64 0))", True)
    fail_i64_handle(
        f'(call unix_dgram_send_to {dph} {anl_str(str(dgram_py_path))} "x" (const i64 10))'
    )
    dph2 = new_temp()
    emit(f"(let {dph2} (call unix_dgram_bind {anl_str(str(client_path))}))")
    want_bool(f"(gt {dph2} (const i64 0))", True)
    emit(f"(call unix_close {dph2})")
    want_bool(f"(eq (call kind {anl_str(str(client_path))}) (const i64 0))", True)

    # ---- 4. Dgram AnLang server: recvfrom/send_last/cleanup ----
    ash = new_temp()
    emit(f"(let {ash} (call unix_dgram_bind {anl_str(str(dgram_anl_path))}))")
    want_bool(f"(gt {ash} (const i64 0))", True)
    want_str(
        f'(call unix_dgram_recvfrom_or {ash} (const u64 128) (const i64 3000) "fb")',
        "hello dgram",
    )
    want_i64(f'(call unix_dgram_send_last {ash} "dgram reply" (const i64 1000))', 11)
    emit(f"(call unix_close {ash})")
    want_bool(f"(eq (call kind {anl_str(str(dgram_anl_path))}) (const i64 0))", True)

    # ---- 5. Connected dgram: connect/send + missing path error ----
    cdh = new_temp()
    emit(f"(let {cdh} (call unix_dgram_connect {anl_str(str(dgram_conn_path))}))")
    want_bool(f"(gt {cdh} (const i64 0))", True)
    want_i64(f'(call unix_send {cdh} "connected dgram" (const i64 1000))', 15)
    emit(f"(call unix_close {cdh})")
    fail_handle(
        f"(call unix_dgram_connect {anl_str(str(base / 'no-such-dgram.sock'))})",
        "enoent",
        ret=0,
    )

    # ---- 6. Path length, empty, existing, duplicate, missing parent, permission ----
    for expr in (
        f'(call unix_listen "" (const u32 4))',
        f'(call unix_connect "" (const i64 100))',
        f'(call unix_dgram_bind "")',
        f'(call unix_dgram_connect "")',
    ):
        fail_handle(expr, "einval", ret=0)

    for expr in (
        f"(call unix_listen {anl_str(str(p108))} (const u32 4))",
        f"(call unix_connect {anl_str(str(p108))} (const i64 100))",
        f"(call unix_dgram_bind {anl_str(str(p108))})",
        f"(call unix_dgram_connect {anl_str(str(p108))})",
    ):
        fail_handle(expr, "enametoolong", ret=0)

    lh = new_temp()
    emit(f"(let {lh} (call unix_dgram_bind {anl_str(str(bound_long_path))}))")
    want_bool(f"(gt {lh} (const i64 0))", True)
    fail_handle(
        f"(call unix_dgram_send_to {lh} {anl_str(str(p108))} \"x\" (const i64 10))",
        "enametoolong",
        ret=-1,
    )
    emit(f"(call unix_close {lh})")
    want_bool(f"(eq (call kind {anl_str(str(bound_long_path))}) (const i64 0))", True)

    # Exact boundary: a 107-byte path fits Linux sun_path (108 incl NUL).
    b107 = new_temp()
    emit(f"(let {b107} (call unix_listen {anl_str(str(p107))} (const u32 4)))")
    want_bool(f"(gt {b107} (const i64 0))", True)
    bc107 = new_temp()
    emit(f"(let {bc107} (call unix_connect {anl_str(str(p107))} (const i64 1000)))")
    want_bool(f"(gt {bc107} (const i64 0))", True)
    ba107 = new_temp()
    emit(f"(let {ba107} (call unix_accept {b107} (const i64 1000)))")
    want_bool(f"(gt {ba107} (const i64 0))", True)
    want_i64(f'(call unix_send {bc107} "L" (const i64 1000))', 1)
    want_str(f'(call unix_recv_or {ba107} (const u64 8) (const i64 1000) "fb")', "L")
    emit(f"(call unix_close {bc107})")
    emit(f"(call unix_close {ba107})")
    emit(f"(call unix_close {b107})")
    want_bool(f"(eq (call kind {anl_str(str(p107))}) (const i64 0))", True)

    # Existing regular file: bind must fail EADDRINUSE and leave the file intact.
    fail_handle(
        f"(call unix_listen {anl_str(str(existing_path))} (const u32 4))",
        "eaddrinuse",
        ret=0,
    )
    fail_handle(
        f"(call unix_dgram_bind {anl_str(str(existing_path))})",
        "eaddrinuse",
        ret=0,
    )
    want_bool(f"(eq (call kind {anl_str(str(existing_path))}) (const i64 1))", True)

    # Duplicate bind on a live listener fails; close frees path for dgram bind.
    du1 = new_temp()
    emit(f"(let {du1} (call unix_listen {anl_str(str(dup_path))} (const u32 4)))")
    want_bool(f"(gt {du1} (const i64 0))", True)
    fail_handle(f"(call unix_listen {anl_str(str(dup_path))} (const u32 4))", "eaddrinuse", ret=0)
    fail_handle(f"(call unix_dgram_bind {anl_str(str(dup_path))})", "eaddrinuse", ret=0)
    emit(f"(call unix_close {du1})")
    want_bool(f"(eq (call kind {anl_str(str(dup_path))}) (const i64 0))", True)
    du2 = new_temp()
    emit(f"(let {du2} (call unix_dgram_bind {anl_str(str(dup_path))}))")
    want_bool(f"(gt {du2} (const i64 0))", True)
    emit(f"(call unix_close {du2})")
    want_bool(f"(eq (call kind {anl_str(str(dup_path))}) (const i64 0))", True)

    # Missing parent directory.
    fail_handle(
        f"(call unix_listen {anl_str(str(missing_path))} (const u32 4))",
        "enoent",
        ret=0,
    )
    fail_handle(
        f"(call unix_connect {anl_str(str(missing_path))} (const i64 100))",
        "enoent",
        ret=0,
    )
    fail_handle(
        f"(call unix_dgram_bind {anl_str(str(missing_path))})",
        "enoent",
        ret=0,
    )
    fail_handle(
        f"(call unix_dgram_connect {anl_str(str(missing_path))})",
        "enoent",
        ret=0,
    )

    # Permission errors (skipped when running as root, where mode checks bypass).
    if PERM_TEST:
        fail_handle(
            f"(call unix_listen {anl_str(str(perm_dir / 'p.sock'))} (const u32 4))",
            "eacces",
            ret=0,
        )
        fail_handle(
            f"(call unix_dgram_bind {anl_str(str(perm_dir / 'd.sock'))})",
            "eacces",
            ret=0,
        )
        fail_handle(
            f"(call unix_connect {anl_str(str(perm_sock_path))} (const i64 100))",
            "eacces",
            ret=0,
        )
    else:
        want_str('"perm-skip"', "perm-skip")

    # ---- 7. Forged / stale handle validation ----
    fail_handle("(call unix_accept (const i64 12345) (const i64 0))", "ebadf", ret=0)
    fail_i64_handle('(call unix_send (const i64 12345) "x" (const i64 10))')
    want_str(
        '(call unix_recv_or (const i64 12345) (const u64 16) (const i64 10) "bad")',
        "bad",
    )
    want_bool("(call wait_read (const i64 12345) (const i64 0))", False)
    emit("(call unix_close (const i64 12345))")
    emit("(call unix_close (const i64 0))")
    fail_handle(
        f'(call unix_dgram_send_to (const i64 12345) {anl_str(str(dgram_py_path))} "x" (const i64 10))',
        "ebadf",
        ret=-1,
    )
    fail_i64_handle('(call unix_dgram_send_last (const i64 12345) "x" (const i64 10))')
    want_str(
        '(call unix_dgram_recvfrom_or (const i64 12345) (const u64 16) (const i64 10) "bad")',
        "bad",
    )
    fail_handle("(call fd (const i64 12345))", "ebadf", ret=-1)
    want_bool("(const bool true)", True)

    source = f'''(anl 1 (module netunixtest)
  (import "{ROOT}/lib/std/net.anl" (only unix_listen unix_connect unix_accept unix_send unix_recv_or unix_recv unix_close unix_dgram_bind unix_dgram_connect unix_dgram_send_to unix_dgram_recvfrom_or unix_dgram_send_last wait_read wait_write fd))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only enoent eacces eaddrinuse enametoolong einval ebadf))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ms))
  (import "{ROOT}/lib/std/fs.anl" (only write_file kind))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(stmts)}
    (return (const u32 0))))
'''

    src_path = base / ("unix_native.anl" if use_native else "unix_interp.anl")
    src_path.write_text(source)
    expected_bytes = b"\n".join(expected) + b"\n"

    try:
        # Sanity-check the generated source before executing.
        chk = subprocess.run(
            [str(ANLANG), "check", str(src_path)],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        if chk.returncode != 0:
            raise AssertionError(
                f"check failed ({'native' if use_native else 'interp'}):\n"
                + chk.stdout.decode(errors="replace")
                + chk.stderr.decode(errors="replace")
            )
        if use_native:
            exe = base / "netunixbin"
            rb = subprocess.run(
                [str(ANLANG), "build", str(src_path), "-o", str(exe)],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
            )
            if rb.returncode != 0:
                raise AssertionError(
                    "native build failed:\n"
                    + rb.stdout.decode(errors="replace")
                    + rb.stderr.decode(errors="replace")
                )
            # Start peer threads after the check/build so slower native
            # builds (larger stdlib import graphs) do not consume the
            # 5-second socket accept window before the program runs.
            for th in threads:
                th.start()
            run = subprocess.run(
                [str(exe)],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
            )
        else:
            for th in threads:
                th.start()
            run = subprocess.run(
                [str(ANLANG), "run", str(src_path)],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
            )
        out = run.stdout
        if out == expected_bytes + b"0\n":
            out = expected_bytes
        if run.returncode != 0 or out != expected_bytes:
            got_lines = out.splitlines()
            want_lines = expected_bytes.splitlines()
            detail = []
            for i in range(max(len(got_lines), len(want_lines))):
                a = got_lines[i] if i < len(got_lines) else b"<missing>"
                b = want_lines[i] if i < len(want_lines) else b"<missing>"
                if a != b:
                    detail.append(f"line {i}: got {a!r}, want {b!r}")
                    if len(detail) >= 8:
                        break
            raise AssertionError(
                f"{'native' if use_native else 'interp'} mismatch (rc={run.returncode}):\n"
                + "\n".join(detail)
                + "\nstderr:\n"
                + run.stderr.decode(errors="replace")
            )
    finally:
        for th in threads:
            th.join(timeout=30.0)
        if errors:
            raise AssertionError("peer thread failure: " + "; ".join(errors))
        # Check Python-side peer observations.
        if outcomes["stream_replies"] != [b"reply1", b"reply2"]:
            raise AssertionError(f"stream replies: {outcomes['stream_replies']!r}")
        if outcomes["dgram_py_got"] != [b"ping dgram"]:
            raise AssertionError(f"dgram_py_got: {outcomes['dgram_py_got']!r}")
        if outcomes["dgram_anl_reply"] != b"dgram reply":
            raise AssertionError(f"dgram_anl_reply: {outcomes['dgram_anl_reply']!r}")
        if outcomes["dgram_conn_got"] != [b"connected dgram"]:
            raise AssertionError(f"dgram_conn_got: {outcomes['dgram_conn_got']!r}")
        # Verify cleanup of AnLang-owned paths and untouched existing file.
        leftovers = [
            p
            for p in (
                listen_path,
                client_path,
                dgram_anl_path,
                dup_path,
                p107,
                bound_long_path,
            )
            if p.exists()
        ]
        if leftovers:
            raise AssertionError(f"socket paths not cleaned up: {leftovers}")
        if existing_path.read_text() != "keep":
            raise AssertionError("existing regular file was modified/removed")
        # Cleanup all sockets and directory.
        for s in sockets:
            try:
                s.close()
            except OSError:
                pass
        try:
            os.chmod(perm_dir, 0o700)
            if perm_sock_path.exists():
                os.chmod(perm_sock_path, 0o600)
        except OSError:
            pass
        for p in (
            echo_path,
            listen_path,
            dgram_py_path,
            dgram_anl_path,
            dgram_conn_path,
            client_path,
            py_client_path,
            existing_path,
            dup_path,
            perm_sock_path,
            p107,
            p108,
            bound_long_path,
            gate_path,
        ):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        shutil.rmtree(base, ignore_errors=True)


def main() -> None:
    run_backend(False)
    run_backend(True)
    print("net unix smoke ok")


if __name__ == "__main__":
    main()
