#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlfslist-"))
data = tmp / "data"; data.mkdir()
(data / "b.txt").write_text("b")
(data / "a.txt").write_text("a")
(data / "sub").mkdir()
src = tmp / "list.anl"
rp = str(data.resolve())
src.write_text(f'''(anl 1 (module fslisttest)
  (import "{ROOT}/lib/std/fs.anl" (only list_dir_or list_dir realpath_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call list_dir_or "{data}" "fb"))
    (call println_string (call list_dir_or "{data}/a.txt" "fb"))
    (call println_string (call realpath_or "{data}/sub/.." "fb"))
    (call println_bool (call equals (call list_dir "{data}") "a.txt\\nb.txt\\nsub"))
    (call println_string (call realpath_or "/no/such/anlang/path" "fb2"))
    (return (const u32 0))))
''')
expected = b"a.txt\nb.txt\nsub\nfb\n" + rp.encode() + b"\ntrue\nfb2\n"
# list_dir returns raw string without trailing newline; println_string prints value -> no? println_string prints value then newline; compare value has newlines not trailing; good expected line is a.txt\nb.txt\nsub\n
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "listbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, "expected:", expected, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("fs list smoke ok")
