#!/usr/bin/env python3
"""Verify std.map dynamic u32->u32 map on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlmap-"))
src = tmp / "map.anl"
src.write_text(f'''(anl 1 (module maptest)
  (import "{ROOT}/lib/std/map.anl" (only new set get_or contains remove len clear free keys values merge_into))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
  (import "{ROOT}/lib/std/vec.anl" (only (len vlen) (get_or vget) (free vfree)))
  (fn main (params) (ret u32) (effects io alloc)
    (let m (call new (const u64 2)))
    (call println_bool (call set m (const u32 1) (const u32 100)))
    (call println_bool (call set m (const u32 2) (const u32 200)))
    (call println_u32 (call get_or m (const u32 1) (const u32 0)))
    (call println_u32 (call get_or m (const u32 9) (const u32 7)))
    (call println_bool (call set m (const u32 1) (const u32 111)))
    (call println_u32 (call get_or m (const u32 1) (const u32 0)))
    (call println_u64 (call len m))
    (call println_bool (call remove m (const u32 1)))
    (call println_bool (call contains m (const u32 1)))
    (call println_u32 (call get_or m (const u32 2) (const u32 0)))
    (call println_u64 (call len m))
    (let ks (call keys m))
    (call println_u64 (call vlen ks))
    (call println_u32 (call vget ks (const u64 0) (const u32 0)))
    (let vs (call values m))
    (call println_u64 (call vlen vs))
    (call println_u32 (call vget vs (const u64 0) (const u32 0)))
    (let m2 (call new (const u64 2)))
    (call println_bool (call merge_into m2 m))
    (call println_u32 (call get_or m2 (const u32 2) (const u32 0)))
    (call vfree ks)
    (call vfree vs)
    (call free m2)
    (call clear m)
    (call println_u64 (call len m))
    (call free m)
    (return (const u32 0))))
''')
expected = b"true\ntrue\n100\n7\ntrue\n111\n2\ntrue\nfalse\n200\n1\n1\n2\n1\n200\ntrue\n200\n0\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "map"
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
print("map smoke ok")
