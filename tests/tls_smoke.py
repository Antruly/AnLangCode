#!/usr/bin/env python3
import os, socket, ssl, subprocess, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anltls-"))
cert = tmp / "cert.pem"; key = tmp / "key.pem"
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(key), "-out", str(cert), "-days", "1",
                "-subj", "/CN=localhost",
                "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def tls_server():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert), str(key))
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(4)
    port = srv.getsockname()[1]
    def worker():
        try:
            for _ in range(2):
                conn, _ = srv.accept()
                with ctx.wrap_socket(conn, server_side=True) as s:
                    data = s.recv(256)
                    s.sendall(data)
        except Exception:
            pass
        finally:
            srv.close()
    t = threading.Thread(target=worker, daemon=True); t.start()
    return port, t
def source(port):
    return f'''(anl 1 (module tlstest)
  (import "{ROOT}/lib/std/tls.anl" (only connect_insecure connect_with_ca send recv_or close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call connect_insecure "localhost" (const u32 {port}) (const i64 2000)))
    (call println_bool (gt h1 (const i64 0)))
    (call println_i64 (call send h1 "hello tls" (const i64 1000)))
    (call println_string (call recv_or h1 (const u64 128) (const i64 1000) "fb"))
    (call close h1)
    (let h2 (call connect_with_ca "localhost" (const u32 {port}) (const i64 2000) "{cert}"))
    (call println_bool (gt h2 (const i64 0)))
    (let s2 (call send h2 "ca ok" (const i64 1000)))
    (call println_string (call recv_or h2 (const u64 128) (const i64 1000) "fb"))
    (call close h2)
    (return (const u32 0))))
'''
expected = b"true\n9\nhello tls\ntrue\nca ok\n"
for use_native in [False, True]:
    port, th = tls_server()
    src = tmp / ("tls_n.anl" if use_native else "tls_i.anl"); src.write_text(source(port))
    if use_native:
        exe = tmp / "tlsbin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    out = r.stdout
    if out == expected + b"0\n": out = expected
    if r.returncode != 0 or out != expected:
        print("FAILED native=", use_native, "out:", out, "err:", r.stderr.decode()); sys.exit(1)
    th.join(timeout=2)
print("tls smoke ok")
