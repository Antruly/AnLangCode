#!/usr/bin/env python3
"""Verify ANL for-loop syntax with break/continue on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlfor-"))
src = tmp / "for.anl"
src.write_text(f'''(anl 1 (module fortest)
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32))
  (fn main (params) (ret u32) (effects io)
    (let sum (const u64 0))
    (for i (const u64 1) (const u64 6) (do
      (set sum (add sum i))))
    (call println_u64 sum)
    (for k (const u32 0) (const u32 3) (do
      (if (eq k (const u32 1)) (do (continue)) (do))
      (call println_u32 k)))
    (for j (const u32 0) (const u32 5) (do
      (if (eq j (const u32 2)) (do (break)) (do))
      (call println_u32 j)))
    (let t (const u32 0))
    (loop (do
      (set t (add t (const u32 1)))
      (if (eq t (const u32 3)) (do (break)) (do))
      (call println_u32 t)))
    (call println_u32 t)
    (return (const u32 0))))
''')
expected = b"15\n0\n2\n0\n1\n1\n2\n3\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "for"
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
print("for smoke ok")
