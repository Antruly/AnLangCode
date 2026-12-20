#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlmath-"))
src = tmp / "math.anl"
src.write_text(f'''(anl 1 (module mathtest)
  (import "{ROOT}/lib/std/math.anl" (only sin_f64 cos_f64 tan_f64 exp_f64 log_f64 log10_f64 atan2_f64 pow_f64f abs_f64))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn approx (params (a f64) (b f64)) (ret bool) (effects)
    (return (lt (call abs_f64 (fsub a b)) (const f64 0.000001))))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call approx (call sin_f64 (const f64 0.0)) (const f64 0.0)))
    (call println_bool (call approx (call cos_f64 (const f64 0.0)) (const f64 1.0)))
    (call println_bool (call approx (call sin_f64 (const f64 1.5707963267948966)) (const f64 1.0)))
    (call println_bool (call approx (call exp_f64 (const f64 1.0)) (const f64 2.718281828459045)))
    (call println_bool (call approx (call log_f64 (const f64 1.0)) (const f64 0.0)))
    (call println_bool (call approx (call log10_f64 (const f64 1000.0)) (const f64 3.0)))
    (call println_bool (call approx (call atan2_f64 (const f64 1.0) (const f64 1.0)) (const f64 0.7853981633974483)))
    (call println_bool (call approx (call pow_f64f (const f64 2.0) (const f64 10.0)) (const f64 1024.0)))
    (call println_bool (call approx (call tan_f64 (const f64 0.0)) (const f64 0.0)))
    (return (const u32 0))))
''')
expected = b"true\n"*9
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "mathbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("math f64 smoke ok")
