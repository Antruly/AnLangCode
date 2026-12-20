#!/usr/bin/env python3
import socket, ssl, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anltlss-"))
cert = tmp / "cert.pem"; key = tmp / "key.pem"
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(key), "-out", str(cert), "-days", "1",
                "-subj", "/CN=localhost",
                "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def source(port):
    return f'''(anl 1 (module tlsserv)
  (import "{ROOT}/lib/std/tls.anl" (only listen accept send recv_or close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let l (call listen "127.0.0.1" (const u32 {port}) (const u32 4) "{cert}" "{key}"))
    (call println_bool (gt l (const i64 0)))
    (let c (call accept l (const i64 3000)))
    (call println_bool (gt c (const i64 0)))
    (let msg (call recv_or c (const u64 128) (const i64 2000) "fb"))
    (call println_string msg)
    (call println_i64 (call send c "tls pong" (const i64 1000)))
    (call close c)
    (call close l)
    (return (const u32 0))))
'''
expected = b"true\ntrue\nhello tls\n8\n"
for use_native in [False, True]:
    port = free_port()
    src = tmp / ("srv_n.anl" if use_native else "srv_i.anl"); src.write_text(source(port))
    if use_native:
        exe = tmp / "tlssrvbin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ctx = ssl.create_default_context(cafile=str(cert))
    data = b""
    last = None
    for _ in range(40):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.0) as raw:
                with ctx.wrap_socket(raw, server_hostname="127.0.0.1") as s:
                    s.sendall(b"hello tls")
                    data = s.recv(128)
            break
        except Exception as ex:
            last = ex
            time.sleep(0.05)
    out, err = proc.communicate(timeout=5)
    if out == expected + b"0\n": out = expected
    if proc.returncode != 0 or data != b"tls pong" or out != expected:
        print("FAIL", use_native, "data", data, "out", out, "err", err.decode(), "last", last); sys.exit(1)
print("tls server smoke ok")
