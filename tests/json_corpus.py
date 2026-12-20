#!/usr/bin/env python3
"""Cross-language JSON validation corpus: anlang std.json.valid vs Python json.loads."""
import json, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
rng = random.Random(777)
alpha = "abcXYZ0123 _-"

def gen(depth=0):
    if depth > 2 or rng.random() < 0.35:
        k = rng.randrange(5)
        if k == 0: return rng.randrange(-10000, 10000)
        if k == 1: return round(rng.uniform(-100.0, 100.0), 3)
        if k == 2: return rng.choice([True, False])
        if k == 3: return None
        return ''.join(rng.choice(alpha) for _ in range(rng.randrange(0, 10)))
    if rng.random() < 0.5:
        return [gen(depth + 1) for _ in range(rng.randrange(0, 5))]
    d = {}
    for _ in range(rng.randrange(0, 5)):
        d[''.join(rng.choice("abcxyz") for _ in range(rng.randrange(1, 6)))] = gen(depth + 1)
    return d

def anl_escape(s: str) -> str:
    return s.replace('\\', '\\\\').replace('"', '\\"')

cases = []
for _ in range(30):
    doc = gen()
    text = json.dumps(doc, separators=(',', ':'), ensure_ascii=True)
    cases.append((text, True))
invalid = ["", "{", "[1,", "{\"a\":1,}", "[1,]", "01", "1.", "1e", "tru", "\"x", "[1 2]", "{\"a\" 1}", "{\"a\":}"]
for text in invalid:
    try:
        json.loads(text)
        ok = True
    except Exception:
        ok = False
    cases.append((text, ok))

lines = [f'(anl 1 (module jsoncorpus)\n  (import "{ROOT}/lib/std/json.anl" (only valid))\n  (import "{ROOT}/lib/std/io.anl" (only println_bool))\n  (fn main (params) (ret u32) (effects io alloc)\n']
expected = []
for text, ok in cases:
    lines.append(f'    (call println_bool (call valid "{anl_escape(text)}"))\n')
    expected.append('true' if ok else 'false')
lines.append('    (return (const u32 0))))\n')
exp = ('\n'.join(expected) + '\n').encode()
tmp = Path(tempfile.mkdtemp(prefix="anljsoncorp-"))
src = tmp / "corpus.anl"
src.write_text(''.join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n": out = exp
exe = tmp / "corpus"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("json corpus mismatch"); print("interp:", out); print("native:", rn.stdout); print("expected:", exp); sys.exit(1)
print(f"json corpus ok: {len(cases)} cases")
