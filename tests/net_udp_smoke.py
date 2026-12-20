#!/usr/bin/env python3
import socket, subprocess, sys, tempfile, threading
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anludp-"))
def udp_echo():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    def worker():
        try:
            while True:
                data, addr = s.recvfrom(256)
                s.sendto(data, addr)
        except OSError:
            pass
        finally:
            s.close()
    t = threading.Thread(target=worker, daemon=True); t.start()
    return port, t
port, th = udp_echo()
src = tmp / "udp.anl"
src.write_text(f'''(anl 1 (module udptest)
  (import "{ROOT}/lib/std/net.anl" (only udp_connect send recv_or wait_read close local_port))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call udp_connect "127.0.0.1" (const u32 {port})))
    (call println_bool (gt h (const i64 0)))
    (call println_bool (gt (call local_port h) (const i64 0)))
    (call println_i64 (call send h "udp ping" (const i64 1000)))
    (call println_bool (call wait_read h (const i64 1000)))
    (call println_string (call recv_or h (const u64 128) (const i64 1000) "fb"))
    (call close h)
    (let bad (call udp_connect "" (const u32 1)))
    (call println_bool (eq bad (const i64 0)))
    (call println_string (call recv_or bad (const u64 16) (const i64 100) "fb"))
    (return (const u32 0))))
''')
expected = b"true\ntrue\n8\ntrue\nudp ping\ntrue\nfb\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "udpbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
th.join(timeout=2)
print("net udp smoke ok")
