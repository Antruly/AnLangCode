#!/usr/bin/env python3
import socket, subprocess, sys, tempfile, threading
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlnet-"))

def echo_server():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(4)
    port = srv.getsockname()[1]
    def worker():
        try:
            conn, _ = srv.accept()
            data = conn.recv(128)
            conn.sendall(data)
            conn.close()
        finally:
            srv.close()
    t = threading.Thread(target=worker, daemon=True); t.start()
    return port, t

def client_source(port):
    return f'''(anl 1 (module netclient)
  (import "{ROOT}/lib/std/net.anl" (only tcp_connect local_port send recv_or wait_read close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call tcp_connect "127.0.0.1" (const u32 {port}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (call println_bool (gt (call local_port h) (const i64 0)))
    (call println_i64 (call send h "hello net" (const i64 1000)))
    (call println_bool (call wait_read h (const i64 1000)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call close h)
    (let bad (call tcp_connect "127.0.0.1" (const u32 1) (const i64 100)))
    (call println_bool (eq bad (const i64 0)))
    (call println_string (call recv_or bad (const u64 16) (const i64 100) "fb"))
    (return (const u32 0))))
'''

def check_output(run):
    out = run.stdout
    expected = b"true\ntrue\n9\ntrue\nhello net\ntrue\nfb\n"
    if out == expected + b"0\n": out = expected
    if run.returncode or out != expected:
        print("FAILED:", out, run.stderr.decode()); sys.exit(1)

port, th = echo_server()
src = tmp / "client.anl"; src.write_text(client_source(port))
check_output(subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE))
th.join(timeout=2)

port2, th2 = echo_server()
src2 = tmp / "client2.anl"; src2.write_text(client_source(port2))
exe = tmp / "clientbin"
rb = subprocess.run([str(ANLANG), "build", str(src2), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
check_output(subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE))
th2.join(timeout=2)
print("net smoke ok")
