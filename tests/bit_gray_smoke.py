#!/usr/bin/env python3
"""Verify std.bit gray_encode_u64 and gray_decode_u64.

Expected values are computed independently with Python integers:
gray_encode(x) = x ^ (x >> 1) and gray_decode(g) is the bitwise prefix XOR
from the most significant bit down to bit 0. The interpreter runs generated
cases in chunks to stay below its step limit; the native binary runs every
case in one process. Both outputs are compared byte for byte against the
expected values.
"""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

cases = []


def ref_gray_encode(x: int) -> int:
    assert 0 <= x < (1 << 64)
    return x ^ (x >> 1)


def ref_gray_decode(g: int) -> int:
    assert 0 <= g < (1 << 64)
    x = 0
    v = g
    for _ in range(64):
        x ^= v
        v >>= 1
    return x


def add_line(line: str, expected: int):
    cases.append((line, str(expected)))


def add_encode(x: int, expected: int):
    add_line(
        f"    (call println_u64 (call gray_encode_u64 (const u64 {x})))",
        expected,
    )


def add_decode(g: int, expected: int):
    add_line(
        f"    (call println_u64 (call gray_decode_u64 (const u64 {g})))",
        expected,
    )


FIXED_VECTORS = [
    (0, 0),
    (1, 1),
    (2, 3),
    (3, 2),
    (4, 6),
    (5, 7),
    (6, 5),
    (7, 4),
    (0x8000000000000000, 0xC000000000000000),
    (0xFFFFFFFFFFFFFFFF, 0x8000000000000000),
    (0x0123456789ABCDEF, 0x01B2E7D44D7E2B18),
    (0xDEADBEEFCAFEBABE, 0xB1FB61982F81E7E1),
]

for x, expected_g in FIXED_VECTORS:
    assert ref_gray_encode(x) == expected_g
    assert ref_gray_decode(expected_g) == x
    add_encode(x, expected_g)
    add_decode(expected_g, x)
    add_line(
        f"    (call println_u64 (call gray_decode_u64 (call gray_encode_u64 (const u64 {x}))))",
        x,
    )
    add_line(
        f"    (call println_u64 (call gray_encode_u64 (call gray_decode_u64 (const u64 {expected_g}))))",
        expected_g,
    )

# Fixed-seed random cases: mix small values, values with the top bit set and
# arbitrary 64-bit values.
rng = random.Random(20261227)
random_values = []
for i in range(200):
    mode = i % 5
    if mode == 0:
        x = rng.randrange(0, 256)
    elif mode == 1:
        x = rng.getrandbits(63) | (1 << 63)
    else:
        x = rng.getrandbits(64)
    random_values.append(x)

for x in random_values:
    g = ref_gray_encode(x)
    assert ref_gray_decode(g) == x
    add_encode(x, g)
    add_decode(g, x)
    add_line(
        f"    (call println_u64 (call gray_decode_u64 (call gray_encode_u64 (const u64 {x}))))",
        x,
    )
    add_line(
        f"    (call println_u64 (call gray_encode_u64 (call gray_decode_u64 (const u64 {g}))))",
        g,
    )

tmp = Path(tempfile.mkdtemp(prefix="anlangc-bit-gray-"))

HEADER = f'''(anl 1 (module bitgraytest)
  (import "{ROOT}/lib/std/bit.anl" (only gray_encode_u64 gray_decode_u64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (fn main (params) (ret u32) (effects io alloc)
'''


def render(case_slice):
    body = "\n".join(line for line, _ in case_slice)
    return HEADER + body + "\n    (return (const u32 0)))\n)\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(expected for _, expected in case_slice) + "\n").encode()


expected_all = case_expected(cases)

CHUNK = 20
interp_out = bytearray()
for idx in range(0, len(cases), CHUNK):
    chunk = cases[idx:idx + CHUNK]
    csrc = tmp / f"bit_gray_chunk_{idx}.anl"
    csrc.write_text(render(chunk))
    chunk_expected = case_expected(chunk)
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx)
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        gl = out.splitlines()
        el = chunk_expected.splitlines()
        for line_idx, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", line_idx, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)
    interp_out.extend(out)

if bytes(interp_out) != expected_all:
    print("interpreter combined output mismatch")
    sys.exit(1)

native_out = bytearray()
for idx in range(0, len(cases), CHUNK):
    chunk = cases[idx:idx + CHUNK]
    chunk_src = tmp / f"bit_gray_native_{idx}.anl"
    chunk_src.write_text(render(chunk))
    chunk_expected = case_expected(chunk)
    cexe = tmp / f"bit_gray_native_bin_{idx}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(cexe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    if rb.returncode != 0:
        print("build rc:", rb.returncode)
        print(rb.stderr.decode(errors="replace"))
        sys.exit(1)
    rn = subprocess.run([str(cexe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        print("native mismatch at", idx, "rc:", rn.returncode)
        print("native stderr:", rn.stderr.decode(errors="replace"))
        gl = rn.stdout.splitlines()
        el = chunk_expected.splitlines()
        for line_idx, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("native line", line_idx, "got:", a, "expected:", b)
                break
        else:
            print("native line count got", len(gl), "expected", len(el))
        sys.exit(1)
    native_out.extend(rn.stdout)

if bytes(native_out) != expected_all:
    print("native combined output mismatch")
    sys.exit(1)

if bytes(interp_out) != bytes(native_out):
    print("interp/native stdout mismatch")
    sys.exit(1)

print("bit gray smoke ok")
