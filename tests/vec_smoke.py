#!/usr/bin/env python3
"""Verify std.vec dynamic u32 vector on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="uvvec-"))
src = tmp / "vec.anl"
src.write_text(f'''(anl 1 (module vectest)
  (import "{ROOT}/lib/std/vec.anl" (only new push len get_or set pop reserve clear free sum contains reverse sort insert remove_at fill resize append_str slice_to_string append6 append2 pop2 set3))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool println_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call new (const u64 1)))
    (call println_bool (call push v (const u32 10)))
    (call println_bool (call push v (const u32 20)))
    (call println_bool (call push v (const u32 30)))
    (call println_u64 (call len v))
    (call println_u32 (call get_or v (const u64 1) (const u32 99)))
    (call println_u32 (call get_or v (const u64 5) (const u32 99)))
    (call println_bool (call set v (const u64 1) (const u32 77)))
    (call println_u32 (call get_or v (const u64 1) (const u32 0)))
    (call println_u32 (call pop v))
    (call println_u64 (call len v))
    (call println_bool (call reserve v (const u64 10)))
    (call clear v)
    (call println_u64 (call len v))
    (call free v)
    (let w (call new (const u64 2)))
    (let p1 (call push w (const u32 3)))
    (let p2 (call push w (const u32 1)))
    (let p3 (call push w (const u32 2)))
    (call println_u64 (call sum w))
    (call println_bool (call contains w (const u32 2)))
    (call println_bool (call contains w (const u32 9)))
    (call reverse w)
    (call println_u32 (call get_or w (const u64 0) (const u32 0)))
    (call sort w)
    (call println_u32 (call get_or w (const u64 0) (const u32 0)))
    (call println_u32 (call get_or w (const u64 2) (const u32 0)))
    (drop p1)
    (drop p2)
    (drop p3)
    (call println_bool (call insert w (const u64 1) (const u32 99)))
    (call println_u32 (call get_or w (const u64 1) (const u32 0)))
    (call println_u32 (call remove_at w (const u64 1) (const u32 0)))
    (call println_u32 (call get_or w (const u64 1) (const u32 0)))
    (call println_u32 (call remove_at w (const u64 99) (const u32 7)))
    (call println_u64 (call len w))
    (call fill w (const u32 5))
    (call println_u64 (call sum w))
    (call println_bool (call resize w (const u64 5) (const u32 2)))
    (call println_u64 (call sum w))
    (call println_bool (call resize w (const u64 2) (const u32 0)))
    (call println_u64 (call len w))
    (call free w)
    (let z (call new (const u64 1)))
    (call println_bool (call append_str z "abc"))
    (call println_u64 (call len z))
    (call println_string (call slice_to_string z (const u64 1) (const u64 2)))
    (call println_bool (call append6 z (const u32 1) (const u32 2) (const u32 3) (const u32 4) (const u32 5) (const u32 6)))
    (call println_bool (call append2 z (const u32 7) (const u32 8)))
    (call println_u64 (call len z))
    (call println_u32 (call get_or z (const u64 10) (const u32 0)))
    (call println_bool (call set3 z (const u64 0) (const u32 1) (const u32 2) (const u32 3)))
    (call println_u32 (call get_or z (const u64 2) (const u32 0)))
    (let zp (call pop2 z))
    (call println_u64 (cast wrap u64 zp))
    (call println_u64 (call len z))
    (call free z)
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\n3\n20\n99\ntrue\n77\n30\n2\ntrue\n0\n6\ntrue\nfalse\n2\n1\n3\ntrue\n99\n99\n3\n7\n3\n15\ntrue\n19\ntrue\n2\ntrue\n3\nbc\ntrue\ntrue\n11\n8\ntrue\n3\n34359738375\n9\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "vec"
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
print("vec smoke ok")
