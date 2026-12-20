#!/usr/bin/env python3
"""Verify block-scoped let bindings inside loops on both backends and that conditional init still fails."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anllooplet-"))
src = tmp / "loop_let.anl"
src.write_text(f'''(anl 1 (module looplet)
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
  (fn main (params) (ret u32) (effects io)
    (let acc (const u32 0))
    (let running (const bool true))
    (while running
      (do
        (let v (add acc (const u32 1)))
        (set acc v)
        (if (eq v (const u32 4))
          (do (set running (const bool false)))
          (do))
        (let doubled (add v v))
        (if running
          (do (let nested_a (add doubled (const u32 1))) (call println_u32 nested_a))
          (do (let nested_b (add doubled (const u32 2))) (call println_u32 nested_b)))))
    (for k (const u32 0) (const u32 3)
      (do
        (let item (add k (const u32 10)))
        (call println_u32 item)))
    (let n (const u32 0))
    (loop (do
      (set n (add n (const u32 1)))
      (let copy (add n (const u32 0)))
      (if (eq copy (const u32 2)) (do (continue)) (do))
      (if (gt copy (const u32 3)) (do (break)) (do))
      (call println_u32 copy)))
    (return (const u32 0))))
''')
expected = b"3\n5\n7\n10\n10\n11\n12\n1\n3\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "loop_let"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0 or out != expected:
    print("interp rc:", ri.returncode, "build rc:", rb.returncode)
    print("interp:", out, "expected:", expected)
    print(ri.stderr.decode("utf-8", "replace")); print(rb.stderr.decode("utf-8", "replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or rn.stdout != expected:
    print("native:", rn.stdout, "expected:", expected); print(rn.stderr.decode("utf-8", "replace")); sys.exit(1)

neg = tmp / "conditional_let.anl"
neg.write_text('''(anl 1 (module loopletneg)
  (fn main (params) (ret u32) (effects)
    (let c (const bool true))
    (if c
      (do (let x (const u32 7)))
      (do))
    (return x)))
''')
rneg = subprocess.run([str(ANLANG), "check", str(neg)], cwd=str(ROOT),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
diag = rneg.stdout + rneg.stderr
if rneg.returncode == 0 or b"E_INIT_READ" not in diag:
    print("negative rc:", rneg.returncode, diag.decode("utf-8", "replace")); sys.exit(1)
print("loop let smoke ok")
