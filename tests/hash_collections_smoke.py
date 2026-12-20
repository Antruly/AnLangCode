#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlhash-"))
src = tmp / "hash.anl"
src.write_text(f'''(anl 1 (module hashcol)
  (import "{ROOT}/lib/std/map.anl" (only (new map_new) (set map_set) (get_or map_get) (remove map_remove) (len map_len) (contains map_contains) (free map_free)))
  (import "{ROOT}/lib/std/set.anl" (only (new set_new) (add set_add) (contains set_contains) (remove set_remove) (len set_len) (free set_free)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64 println_u32))
  (fn main (params) (ret u32) (effects io alloc)
    (let m (call map_new (const u64 2)))
    (let s (call set_new (const u64 2)))
    (let i (const u64 0))
    (let ok (const bool true))
    (let sum (const u64 0))
    (let tmpv (const u64 0))
    (while (lt i (const u64 200)) (do
      (if (not (call map_set m (cast wrap u32 i) (cast wrap u32 (mul i (const u64 3)))))
        (do (set ok (const bool false))) (do))
      (if (not (call set_add s (cast wrap u32 (mul i (const u64 7)))))
        (do (set ok (const bool false))) (do))
      (set i (add i (const u64 1)))))
    (set i (const u64 0))
    (while (lt i (const u64 200)) (do
      (set tmpv (cast wrap u64 (call map_get m (cast wrap u32 i) (const u32 0))))
      (set sum (add sum tmpv))
      (set i (add i (const u64 1)))))
    (call println_bool ok)
    (call println_u64 (call map_len m))
    (call println_u64 (call set_len s))
    (call println_u64 sum)
    (call println_bool (call map_contains m (const u32 199)))
    (call println_bool (call set_contains s (const u32 1393)))
    (set i (const u64 0))
    (while (lt i (const u64 200)) (do
      (if (eq (band i (const u64 1)) (const u64 0)) (do
        (let r1 (call map_remove m (cast wrap u32 i)))
        (let r2 (call set_remove s (cast wrap u32 (add (mul i (const u64 7)) (const u64 0)))))
        (drop r1) (drop r2))
        (do))
      (set i (add i (const u64 1)))))
    (call println_u64 (call map_len m))
    (call println_u64 (call set_len s))
    (call println_u32 (call map_get m (const u32 10) (const u32 7)))
    (call println_u32 (call map_get m (const u32 11) (const u32 7)))
    (call println_bool (call set_contains s (const u32 0)))
    (call println_bool (call set_contains s (const u32 7)))
    (set sum (const u64 0))
    (set i (const u64 0))
    (while (lt i (const u64 200)) (do
      (if (ne (band i (const u64 1)) (const u64 0)) (do
        (set tmpv (cast wrap u64 (call map_get m (cast wrap u32 i) (const u32 0))))
        (set sum (add sum tmpv)))
        (do))
      (set i (add i (const u64 1)))))
    (call println_u64 sum)
    (call map_free m)
    (call set_free s)
    (return (const u32 0))))
''')
expected = b"true\n200\n200\n59700\ntrue\ntrue\n100\n100\n7\n33\nfalse\ntrue\n30000\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "hashbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("hash collections smoke ok")
