#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlregex-"))
src = tmp / "regex.anl"
src.write_text(f'''(anl 1 (module regextest)
  (import "{ROOT}/lib/std/regex.anl" (only compile match matches free))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call compile "^[a-z]+[0-9]+$"))
    (call println_bool (call match h "abc123"))
    (call println_bool (call match h "ABC123"))
    (call free h)
    (call println_bool (call matches "[0-9]+" "x42y"))
    (call println_bool (eq (call compile "[") (const i64 0)))
    (return (const u32 0))))
''')
expected = b"true\nfalse\ntrue\ntrue\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "regexbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if out != expected or rn.stdout != expected:
    print(out, rn.stdout, rn.stderr.decode()); sys.exit(1)
print("regex smoke ok")
