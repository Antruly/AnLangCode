#!/usr/bin/env python3
"""Verify SplitMix64 deterministic random helpers on both backends."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlrand-"))
src = tmp / "rand.anl"
src.write_text(f'''(anl 1 (module randtest)
  (import "{ROOT}/lib/std/random.anl" (only mix64 next_u32 range_u64 range_u32 unit_f64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
  (fn main (params) (ret u32) (effects io)
    (call println_u64 (call mix64 (const u64 0)))
    (call println_u64 (call mix64 (const u64 42)))
    (call println_u32 (call next_u32 (const u64 0)))
    (call println_u64 (call range_u64 (const u64 42) (const u64 100)))
    (call println_u32 (call range_u32 (const u64 42) (const u32 100)))
    (call println_bool (lt (call unit_f64 (const u64 42)) (const f64 1.0)))
    (return (const u32 0))))
''')
expected = b"16294208416658607535\n13679457532755275413\n2065550767\n13\n13\ntrue\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "rand"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("mismatch:", out, rn.stdout); sys.exit(1)
print("random smoke ok")
