#!/usr/bin/env python3
"""Property-style randomized tests for string/hash helpers, interpreter vs native."""
import os, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
rng = random.Random(20261219)
alphabet = "abcXYZ019 _-"
strings = [''.join(rng.choice(alphabet) for _ in range(rng.randrange(0, 15))) for _ in range(24)]

def fnv1a64(s: str) -> int:
    h = 14695981039346656037
    for b in s.encode():
        h = ((h ^ b) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h

tmp = Path(tempfile.mkdtemp(prefix="anlprop-"))
src = tmp / "prop.anl"
lines = [f'''(anl 1 (module proptest)
  (import "{ROOT}/lib/std/string.anl" (only to_upper println_string))
  (import "{ROOT}/lib/std/hash.anl" (only fnv1a_u64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (fn main (params) (ret u32) (effects io)
''']
expected = []
for s in strings:
    lit = s.replace('\\', '\\\\').replace('"', '\\"')
    lines.append(f'    (call println_u64 (str.len "{lit}"))\n')
    expected.append(str(len(s)))
    lines.append(f'    (call println_string (call to_upper "{lit}"))\n')
    expected.append(s.upper())
    lines.append(f'    (call println_u64 (call fnv1a_u64 "{lit}"))\n')
    expected.append(str(fnv1a64(s)))
lines.append('    (return (const u32 0))))\n')
src.write_text(''.join(lines))
expected_out = ('\n'.join(expected) + '\n').encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected_out + b"0\n": out = expected_out
exe = tmp / "prop"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected_out or rn.stdout != expected_out:
    print("interp mismatch" if out != expected_out else "native mismatch"); sys.exit(1)
print(f"property smoke ok: {len(strings)} random strings")
