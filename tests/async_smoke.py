#!/usr/bin/env python3
import os, socket, subprocess, sys, tempfile, threading
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
_inc = str(ROOT / "lib")
_old = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old}" if _old else _inc
tmp = Path(tempfile.mkdtemp(prefix="anlasync-"))
def echo_server():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0)); srv.listen(4)
    port = srv.getsockname()[1]
    def worker():
        try:
            conn, _ = srv.accept(); data = conn.recv(128); conn.sendall(data); conn.close()
        finally: srv.close()
    t = threading.Thread(target=worker, daemon=True); t.start()
    return port, t
def source(port):
    return f'''(anl 1 (module asynctest)
  (import "{ROOT}/lib/std/net.anl" (only tcp_connect send recv_or (close net_close)))
  (import "{ROOT}/lib/std/async.anl" (only new add remove wait ready_handle ready_events read_event (close async_close)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call tcp_connect "127.0.0.1" (const u32 {port}) (const i64 1000)))
    (call println_i64 (call send h "ping" (const i64 1000)))
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    (let ev (call read_event))
    (call println_bool (call add lp h ev))
    (call println_bool (not (call add lp h ev)))
    (call println_i64 (call errno))
    (call println_i64 (call wait lp (const i64 2000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) h))
    (call println_bool (ne (band (call ready_events lp (const i64 0)) (const u32 1)) (const u32 0)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call println_bool (call remove lp h))
    (call println_i64 (call wait lp (const i64 50)))
    (call async_close lp)
    (call net_close h)
    (return (const u32 0))))
'''
expected = b"4\ntrue\ntrue\ntrue\n17\n1\ntrue\ntrue\nping\ntrue\n0\n"
for use_native in [False, True]:
    port, th = echo_server()
    src = tmp / ("async_n.anl" if use_native else "async_i.anl"); src.write_text(source(port))
    if use_native:
        exe = tmp / "asyncbin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
        r = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    else:
        r = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = r.stdout
    if out == expected + b"0\n": out = expected
    if r.returncode or out != expected:
        print("interp/native", use_native, out, r.stderr.decode()); sys.exit(1)
    th.join(timeout=2)
print("async smoke ok")
