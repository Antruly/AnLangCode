#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlparsef-"))
src = tmp / "parse.anl"
src.write_text(f'''(anl 1 (module parsef)
  (import "{ROOT}/lib/std/string.anl" (only parse_f64 parse_f64_or))
  (import "{ROOT}/lib/std/math.anl" (only abs_f64))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn approx (params (a f64) (b f64)) (ret bool) (effects)
    (return (lt (call abs_f64 (fsub a b)) (const f64 0.000001))))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call approx (call parse_f64 "3.14") (const f64 3.14)))
    (call println_bool (call approx (call parse_f64 "-0.5") (const f64 -0.5)))
    (call println_bool (call approx (call parse_f64 "1e3") (const f64 1000.0)))
    (call println_bool (call approx (call parse_f64 " 2.5 ") (const f64 2.5)))
    (call println_bool (call approx (call parse_f64 "abc") (const f64 0.0)))
    (call println_bool (call approx (call parse_f64_or "abc" (const f64 1.5)) (const f64 1.5)))
    (call println_bool (call approx (call parse_f64_or "" (const f64 1.25)) (const f64 1.25)))
    (call println_bool (call approx (call parse_f64_or "inf" (const f64 2.5)) (const f64 2.5)))
    (call println_bool (gt (call parse_f64 "5e-324") (const f64 0.0)))
    (call println_bool (lt (call parse_f64 "-5e-324") (const f64 0.0)))
    (call println_bool (call approx (call parse_f64 "1e-999") (const f64 0.0)))
    (call println_bool (call approx (call parse_f64_or "1e999" (const f64 1.5)) (const f64 1.5)))
    (call println_bool (call approx (call parse_f64_or "1e-400" (const f64 1.5)) (const f64 0.0)))
    (call println_bool (gt (call parse_f64 "2.2250738585072014e-308") (const f64 0.0)))
    (return (const u32 0))))
''')
expected = b"true\n"*14
ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "parsebin"
rb = subprocess.run([str(CLI), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("parse f64 smoke ok")
