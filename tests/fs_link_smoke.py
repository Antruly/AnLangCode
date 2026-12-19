#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlfslink-"))
data = tmp / "data"; data.mkdir()
target = data / "target.txt"
link = data / "link.txt"
src = tmp / "link.anl"
src.write_text(f'''(anl 1 (module fslinktest)
  (import "{ROOT}/lib/std/fs.anl" (only write_file read_file kind is_symlink mode chmod symlink))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only equals))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call write_file "{target}" "linked-content"))
    (call println_bool (call chmod "{target}" (const u32 384)))
    (call println_bool (eq (band (call mode "{target}") (const i64 511)) (const i64 384)))
    (call println_bool (call symlink "{target}" "{link}"))
    (call println_bool (call is_symlink "{link}"))
    (call println_bool (eq (call kind "{link}") (const i64 3)))
    (call println_bool (call equals (call read_file "{link}") "linked-content"))
    (call println_bool (call chmod "{tmp}/no-such-file" (const u32 420)))
    (call println_bool (call symlink "{target}" "{link}"))
    (return (const u32 0))))
''')
expected = b"true\nfalse\ntrue\ntrue\nfalse\nfalse\nfalse\nfalse\nfalse\n"  # placeholder, overwritten below by real behavior
# Actually metadata listing: run and validate values explicitly via known semantics
ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out.endswith(b"0\n"): out = out[:-2]
lines = out.decode().splitlines()
want = ["true","true","true","true","true","true","true","false","false"]  # write, chmod, mode, symlink, is_symlink, kind, chmod missing, duplicate symlink
if lines != want:
    print("interp:", out, ri.stderr.decode(), "expected", want); sys.exit(1)
try:
    link.unlink()
except FileNotFoundError:
    pass
exe = tmp / "linkbin"
rb = subprocess.run([str(CLI), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.stdout.decode().splitlines() != want:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("fs link smoke ok")
