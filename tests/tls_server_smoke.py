#!/usr/bin/env python3
"""TLS client/server loopback smoke test (interpreter and native backends).

The client retries until the server is listening (bounded 20s deadline for
slow CI interpreters) and both sides use bounded timeouts; a failed or hung
server is terminated and reported instead of leaking a process.
"""
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

tmp = Path(tempfile.mkdtemp(prefix="anltlss-"))
try:
    cert = tmp / "cert.pem"
    key = tmp / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(key), "-out", str(cert), "-days", "1",
         "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def free_port():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    def source(port):
        return f'''(anl 1 (module tlsserv)
  (import "{ROOT}/lib/std/tls.anl" (only listen accept send recv_or close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let l (call listen "127.0.0.1" (const u32 {port}) (const u32 4) "{cert}" "{key}"))
    (call println_bool (gt l (const i64 0)))
    (let c (call accept l (const i64 10000)))
    (call println_bool (gt c (const i64 0)))
    (let msg (call recv_or c (const u64 128) (const i64 10000) "fb"))
    (call println_string msg)
    (call println_i64 (call send c "tls pong" (const i64 10000)))
    (call close c)
    (call close l)
    (return (const u32 0))))
'''

    expected = b"true\ntrue\nhello tls\n8\n"
    for use_native in [False, True]:
        port = free_port()
        src = tmp / ("srv_n.anl" if use_native else "srv_i.anl")
        src.write_text(source(port))
        if use_native:
            exe = tmp / "tlssrvbin"
            rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                                cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=120)
            if rb.returncode:
                print(rb.stderr.decode())
                sys.exit(1)
            cmd = [str(exe)]
        else:
            cmd = [str(ANLANG), "run", str(src)]
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        ctx = ssl.create_default_context(cafile=str(cert))
        data = b""
        last = None
        connected = False
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=2.0) as raw:
                    raw.settimeout(5.0)
                    with ctx.wrap_socket(raw, server_hostname="127.0.0.1") as s:
                        s.settimeout(5.0)
                        s.sendall(b"hello tls")
                        data = s.recv(128)
                connected = True
                break
            except Exception as ex:
                last = ex
                time.sleep(0.05)
        if connected:
            try:
                out, err = proc.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                print("FAIL", use_native, "server did not exit after client",
                      "data", data, "out", out, "err", err.decode(),
                      "last", last)
                sys.exit(1)
        else:
            if proc.poll() is None:
                proc.kill()
            out, err = proc.communicate()
        if out == expected + b"0\n":
            out = expected
        if not connected or proc.returncode != 0 or data != b"tls pong" \
                or out != expected:
            print("FAIL", use_native, "data", data, "out", out,
                  "err", err.decode(), "last", last)
            sys.exit(1)
    print("tls server smoke ok")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
