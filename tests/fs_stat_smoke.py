#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlfsstat-"))
data = tmp / "data"; data.mkdir()
f = data / "file.txt"; f.write_text("hello")
d = data / "dir"; d.mkdir()
link = data / "link"; os.symlink(f, link)
missing = data / "missing"
src = tmp / "stat.anl"
src.write_text(f'''(anl 1 (module fsstattest)
  (import "{ROOT}/lib/std/fs.anl" (only kind is_file is_dir is_symlink mtime mode))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_i64 (call kind "{f}"))
    (call println_i64 (call kind "{d}"))
    (call println_i64 (call kind "{link}"))
    (call println_i64 (call kind "{missing}"))
    (call println_bool (call is_file "{f}"))
    (call println_bool (call is_dir "{d}"))
    (call println_bool (call is_symlink "{link}"))
    (call println_bool (gt (call mtime "{f}") (const i64 0)))
    (call println_bool (ne (band (call mode "{f}") (const i64 511)) (const i64 0)))
    (return (const u32 0))))
''')
expected = b"1\n2\n3\n0\ntrue\ntrue\ntrue\ntrue\ntrue\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "statbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("fs stat smoke ok")
