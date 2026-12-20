#!/usr/bin/env python3
"""Verify std.set dynamic u32 set on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlset-"))
src = tmp / "set.anl"
src.write_text(f'''(anl 1 (module settest)
  (import "{ROOT}/lib/std/set.anl" (only new add contains remove len clear free is_subset equals union_into intersection_into union_new intersection_new difference_into))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call new (const u64 2)))
    (call println_bool (call add s (const u32 10)))
    (call println_bool (call add s (const u32 20)))
    (call println_bool (call add s (const u32 10)))
    (call println_u64 (call len s))
    (call println_bool (call contains s (const u32 20)))
    (call println_bool (call remove s (const u32 10)))
    (call println_bool (call contains s (const u32 10)))
    (call println_bool (call contains s (const u32 20)))
    (call println_u64 (call len s))
    (call clear s)
    (call println_u64 (call len s))
    (let t (call new (const u64 2)))
    (let r1 (call add t (const u32 20)))
    (call println_bool (call is_subset s t))
    (let r2 (call add s (const u32 30)))
    (call println_bool (call equals s s))
    (let r3 (call union_into s t))
    (call println_u64 (call len s))
    (let r4 (call intersection_into s t))
    (call println_u64 (call len s))
    (call println_bool (call contains s (const u32 20)))
    (let u (call union_new s t))
    (call println_u64 (call len u))
    (call println_bool (call contains u (const u32 20)))
    (let inter (call intersection_new s t))
    (call println_u64 (call len inter))
    (call println_bool (call difference_into s t))
    (call println_u64 (call len s))
    (call println_bool (call contains s (const u32 20)))
    (call free u)
    (call free inter)
    (drop r1)
    (drop r2)
    (drop r3)
    (drop r4)
    (call free t)
    (call free s)
    (return (const u32 0))))
''')
expected = b"true\ntrue\nfalse\n2\ntrue\ntrue\nfalse\ntrue\n1\n0\ntrue\ntrue\n2\n1\ntrue\n1\ntrue\n1\ntrue\n0\nfalse\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "set"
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
print("set smoke ok")
