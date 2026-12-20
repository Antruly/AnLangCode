#!/usr/bin/env python3
"""Verify std.strbuf string builder on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlsb-"))
src = tmp / "sb.anl"
src.write_text(f'''(anl 1 (module sbtest)
  (import "{ROOT}/lib/std/strbuf.anl" (only new append append_byte append_u64 append_i64 append_line finish len clear free))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let b (call new (const u64 4)))
    (call println_bool (call append b "hello"))
    (call println_bool (call append_byte b (const u32 32)))
    (call println_bool (call append b "world"))
    (call println_u64 (call len b))
    (let s (call finish b))
    (call println_string s)
    (drop s)
    (call clear b)
    (call println_u64 (call len b))
    (call free b)
    (let b2 (call new (const u64 4)))
    (let q1 (call append_u64 b2 (const u64 123)))
    (let q2 (call append_byte b2 (const u32 32)))
    (let q3 (call append_line b2 "ok"))
    (let q4 (call append_i64 b2 (const i64 -7)))
    (let s2 (call finish b2))
    (call println_string s2)
    (drop s2)
    (drop q1)
    (drop q2)
    (drop q3)
    (drop q4)
    (call free b2)
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\n11\nhello world\n0\n123 ok\n-7\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "sb"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); print(rn.stderr.decode()); sys.exit(1)
print("strbuf smoke ok")
