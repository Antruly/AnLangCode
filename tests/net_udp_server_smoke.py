#!/usr/bin/env python3
import socket, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anludps-"))
def free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def run_case(use_native):
    port = free_udp_port()
    src = tmp / ("srv_n.anl" if use_native else "srv_i.anl")
    src.write_text(f'''(anl 1 (module udpserv)
  (import "{ROOT}/lib/std/net.anl" (only udp_bind udp_recvfrom_or udp_send_last close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call udp_bind "127.0.0.1" (const u32 {port})))
    (call println_bool (gt h (const i64 0)))
    (let msg (call udp_recvfrom_or h (const u64 64) (const i64 15000) "fb"))
    (call println_string msg)
    (call println_i64 (call udp_send_last h "pong" (const i64 5000)))
    (call close h)
    (return (const u32 0))))
''')
    if use_native:
        exe = tmp / "udpsrvbin"
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
        cmd = [str(exe)]
    else:
        cmd = [str(ANLANG), "run", str(src)]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cli.settimeout(0.2)
    deadline = time.time() + 30.0
    data = b""
    while time.time() < deadline and data != b"pong":
        try:
            cli.sendto(b"hello", ("127.0.0.1", port))
        except OSError:
            pass
        try:
            data, _ = cli.recvfrom(64)
            break
        except (socket.timeout, ConnectionRefusedError, OSError):
            continue
    cli.close()
    out, err = proc.communicate(timeout=30)
    expected = b"true\nhello\n4\n"
    if out == expected + b"0\n": out = expected
    if proc.returncode != 0 or data != b"pong" or out != expected:
        print("FAIL", use_native, "data", data, "out", out, "err", err.decode()); sys.exit(1)
run_case(False)
run_case(True)
print("net udp server smoke ok")
