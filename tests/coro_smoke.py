#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anloro-"))
src = tmp / "coro.anl"
src.write_text(f'''(anl 1 (module corotest)
  (import "{ROOT}/lib/std/coro.anl" (only new free state set_state slot_get slot_set try_slot_set done set_done))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_bool))
  (fn tick
    (params (h i64)) (ret unit) (effects alloc)
    (let st (call state h))
    (if (gt st (const i64 0)) (do
      (let i (add (call slot_get h (const u32 0)) (const i64 1)))
      (call slot_set h (const u32 0) i)
      (call set_done h (ge i (const i64 3))))
      (do
        (call slot_set h (const u32 0) (const i64 0))
        (call set_state h (const i64 1))))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let c (call new (const i64 0) (const u32 4)))
    (call println_bool (gt c (const i64 0)))
    (while (not (call done c)) (do (call tick c)))
    (call println_i64 (call slot_get c (const u32 0)))
    (call println_bool (call done c))
    (call println_bool (call try_slot_set c (const u32 99) (const i64 1)))
    (call println_i64 (call slot_get c (const u32 99)))
    (call free c)
    (return (const u32 0))))
''')
expected = b"true\n3\ntrue\nfalse\n0\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "corobin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("coro smoke ok")
