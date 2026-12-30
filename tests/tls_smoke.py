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
    r = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    out = r.stdout
    if out == expected + b"0\n": out = expected
    if r.returncode != 0 or out != expected:
        print("FAILED native=", use_native, "out:", out, "err:", r.stderr.decode()); sys.exit(1)
    th.join(timeout=2)

def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p

# Unsupported TLS providers must fail closed with a stable diagnostic
# (last_error 2 runtime_unavailable; errno ENOSYS for reserved mbedtls,
# EINVAL for unknown names) instead of silently loading OpenSSL.
neg_src = tmp / "tls_backend_neg.anl"
neg_port = free_port()
neg_src.write_text(f'''(anl 1 (module tlsbackendneg)
  (import "{ROOT}/lib/std/backend.anl" (only selected))
  (import "{ROOT}/lib/std/tls.anl"
    (only connect listen listen_alpn client_new server_ctx_new
          cert_parse_pem cert_verify_pem last_error))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "tls"))
    (let h (call connect "localhost" (const u32 {neg_port}) (const i64 100)))
    (call println_bool (gt h (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let l (call listen "127.0.0.1" (const u32 {neg_port}) (const u32 4) "{cert}" "{key}"))
    (call println_bool (gt l (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let la (call listen_alpn "127.0.0.1" (const u32 {neg_port}) (const u32 4) "{cert}" "{key}" "h2"))
    (call println_bool (gt la (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let c (call client_new "localhost" "" (const bool true) ""))
    (call println_bool (gt c (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let sc (call server_ctx_new "{cert}" "{key}" ""))
    (call println_bool (gt sc (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let x (call cert_parse_pem "x"))
    (call println_bool (gt x (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let v (call cert_verify_pem "x" "y" "localhost" (const i64 0)))
    (call println_i64 v)
    (call println_i64 (call errno))
    (return (const u32 0))))
''')
neg_bin = tmp / "tls_neg_bin"
rb = subprocess.run([str(ANLANG), "build", str(neg_src), "-o", str(neg_bin)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode:
    print(rb.stderr.decode()); sys.exit(1)
for backend, errno_val in (("mbedtls", 38), ("foo", 22)):
    expected = "\n".join([
        backend,
        "false", "2", str(errno_val),
        "false", "2", str(errno_val),
        "false", "2", str(errno_val),
        "false", "2", str(errno_val),
        "false", "2", str(errno_val),
        "false", "2", str(errno_val),
        "8", str(errno_val),
    ]) + "\n"
    expected_b = expected.encode()
    env = dict(os.environ)
    env.pop("ANLANG_BACKENDS_FILE", None)
    env["ANLANG_TLS_BACKEND"] = backend
    for label, cmd in (("interp", [str(ANLANG), "run", str(neg_src)]),
                       ("native", [str(neg_bin)])):
        r = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=30)
        out = r.stdout
        if out == expected_b + b"0\n":
            out = expected_b
        if r.returncode != 0 or out != expected_b:
            print("FAILED tls backend", backend, label, "out:", out,
                  "err:", r.stderr.decode()); sys.exit(1)
print("tls smoke ok")
