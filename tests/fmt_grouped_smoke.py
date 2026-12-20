#!/usr/bin/env python3
"""Verify std.fmt grouped decimal formatters against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="fmtgrouped-"))

U64_FIXED = [
    0, 5, 999, 1000, 1234567, (1 << 64) - 1,
]
I64_FIXED = [
    0, -1, -999, -1000, -1234567,
    (1 << 63) - 1, -(1 << 63),
]
I64_BOUNDARY = [
    -(1 << 63), -(1 << 63) + 1, -1000, -999, -1, 0, 1, 999, 1000, (1 << 63) - 1,
]

u64_cases = list(U64_FIXED)
rng = random.Random(20261220)
for _ in range(120):
    u64_cases.append(rng.getrandbits(64))

i64_cases = list(I64_FIXED)
for _ in range(120):
    i64_cases.append(rng.getrandbits(64) - (1 << 63))
for x in I64_BOUNDARY:
    if x not in i64_cases:
        i64_cases.append(x)

# Sanity-check the reference against the task table.
assert f"{0:,}" == "0"
assert f"{999:,}" == "999"
assert f"{1000:,}" == "1,000"
assert f"{1234567:,}" == "1,234,567"
assert f"{(1 << 64) - 1:,}" == "18,446,744,073,709,551,615"
assert f"{-1000:,}" == "-1,000"
assert f"{-(1 << 63):,}" == "-9,223,372,036,854,775,808"
assert f"{(1 << 63) - 1:,}" == "9,223,372,036,854,775,807"

lines = []
expected_lines = []
for x in u64_cases:
    lines.append(f'    (println (call grouped_u64 (const u64 {x})))')
    expected_lines.append(f"{x:,}")
for x in i64_cases:
    lines.append(f'    (println (call grouped_i64 (const i64 {x})))')
    expected_lines.append(f"{x:,}")

HEADER = f'''(anl 1 (module fmtgrouped)
  (import "{ROOT}/lib/std/fmt.anl" (only grouped_u64 grouped_i64))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + "\n".join(body_lines) + "\n    (return (const u32 0))))\n"


CHUNK = 20
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_cases = lines[start:start + CHUNK]
    chunk_src = tmp / f"fmtgrouped_{start}.anl"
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
    exe = tmp / f"fmtgrouped_{start}"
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

expected = ("\n".join(expected_lines) + "\n").encode("utf-8")
if bytes(interp_out) != expected:
    print("interp mismatch:"); print("got:", bytes(interp_out)); print("expected:", expected)
    sys.exit(1)
if bytes(native_out) != expected:
    print("native mismatch:"); print("got:", bytes(native_out)); print("expected:", expected)
    sys.exit(1)
print("fmt grouped smoke ok")
