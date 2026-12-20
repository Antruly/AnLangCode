#!/usr/bin/env python3
"""Verify std.fmt binary/octal radix formatters against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="fmtradix-"))

WIDTHS = [0, 1, 8, 16, 65]


def ref_binary(x: int) -> str:
    return format(x, "b")


def ref_octal(x: int) -> str:
    return format(x, "o")


def ref_binary_padded(x: int, width: int) -> str:
    s = ref_binary(x)
    if len(s) >= width:
        return s
    return "0" * (width - len(s)) + s


cases = [
    0, 1, 5, 8, 63, 255, 1024, (1 << 64) - 1,
    2, 7, 64, 256, (1 << 32) - 1, 1 << 32,
    (1 << 63) - 1, 1 << 63,
]
rng = random.Random(20261220)
for _ in range(120):
    cases.append(rng.getrandbits(64))

# Sanity-check the reference against the task table.
assert ref_binary(0) == "0" and ref_octal(0) == "0"
assert ref_binary(255) == "11111111" and ref_octal(255) == "377"
assert ref_binary((1 << 64) - 1) == "1" * 64
assert ref_octal((1 << 64) - 1) == "1777777777777777777777"
assert ref_binary_padded(0, 8) == "00000000"
assert ref_binary_padded(1024, 8) == "10000000000"

lines = []
expected_lines = []
for x in cases:
    lines.append(f'    (println (call binary_u64 (const u64 {x})))')
    expected_lines.append(ref_binary(x))
    lines.append(f'    (println (call octal_u64 (const u64 {x})))')
    expected_lines.append(ref_octal(x))
    for w in WIDTHS:
        lines.append(
            f'    (println (call binary_u64_padded (const u64 {x}) (const u64 {w})))'
        )
        expected_lines.append(ref_binary_padded(x, w))

HEADER = f'''(anl 1 (module fmtradix)
  (import "{ROOT}/lib/std/fmt.anl" (only binary_u64 octal_u64 binary_u64_padded))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + "\n".join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run and the native backend
# limits each function to 2048 temporaries, so run both over chunks and
# concatenate stdout. Normalize the interpreter's trailing return value.
CHUNK = 20
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_cases = lines[start:start + CHUNK]
    chunk_src = tmp / f"fmtradix_{start}.anl"
    chunk_src.write_text(make_source(chunk_cases), encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)
    exe = tmp / f"fmtradix_{start}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        print("native:", rn.stdout); print("expected:", chunk_expected)
        print(rn.stderr.decode()); sys.exit(1)
    native_out.extend(rn.stdout)

if bytes(interp_out) != expected or bytes(native_out) != expected:
    print("interp:", bytes(interp_out)); print("native:", bytes(native_out))
    print("expected:", expected)
    sys.exit(1)
print("fmt radix smoke ok")
