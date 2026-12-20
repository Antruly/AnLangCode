#!/usr/bin/env python3
"""Randomized std.vec operation sequence checked on interpreter and native."""
import random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
rng = random.Random(424242)
model = []
ops = []
expected = []
for n in range(40):
    kind = rng.randrange(5)
    if kind == 0 or not model:
        val = rng.randrange(0, 1000)
        ops.append(f'    (call println_bool (call push v (const u32 {val})))')
        model.append(val)
        expected.append("true")
    elif kind == 1:
        i = rng.randrange(0, len(model) + 2)
        val = rng.randrange(0, 1000)
        ops.append(f'    (let ok{n} (call set v (const u64 {i}) (const u32 {val})))')
        ops.append(f'    (call println_bool ok{n})')
        if i < len(model):
            model[i] = val
            expected.append("true")
        else:
            expected.append("false")
    elif kind == 2:
        ops.append('    (call println_u32 (call pop v))')
        expected.append(str(model.pop() if model else 0))
    elif kind == 3:
        ops.append('    (call println_u64 (call len v))')
        expected.append(str(len(model)))
    else:
        i = rng.randrange(0, len(model) + 1)
        fb = rng.randrange(0, 100)
        ops.append(f'    (call println_u32 (call get_or v (const u64 {i}) (const u32 {fb})))')
        expected.append(str(model[i] if i < len(model) else fb))
ops.append('    (call println_u64 (call sum v))')
expected.append(str(sum(model)))
tmp = Path(tempfile.mkdtemp(prefix="anlpropvec-"))
src = tmp / "pvec.anl"
src.write_text(f'''(anl 1 (module propvec)
  (import "{ROOT}/lib/std/vec.anl" (only new push set pop len get_or sum free))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u32 println_u64))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call new (const u64 1)))
{''.join(ops)}
    (call free v)
    (return (const u32 0))))
''')
exp = ('\n'.join(expected) + '\n').encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n": out = exp
exe = tmp / "pvec"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("property collections mismatch"); print("interp:", out); print("native:", rn.stdout); print("expected:", exp); sys.exit(1)
print("property collections ok: 40 vector ops")
