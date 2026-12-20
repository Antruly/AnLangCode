#!/usr/bin/env python3
"""Verify std.bit bit_length_u32, bit_length_u64 and bit_reverse_u64.

Expected values are computed independently with Python int.bit_length() and by
reversing a 64-bit binary string. The interpreter runs generated cases in
chunks to stay below its step limit; the native binary runs every case in one
process. Both outputs are compared byte for byte against the expected values.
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


def ref_bit_length(x: int) -> int:
    return x.bit_length()


def ref_reverse_u64(x: int) -> int:
    return int(f"{x:064b}"[::-1], 2)


def add_line(line: str, expected: int):
    cases.append((line, str(expected)))


def add_bit_length_u32(x: int):
    add_line(
        f"    (call println_u64 (cast wrap u64 (call bit_length_u32 (const u32 {x}))))",
        ref_bit_length(x),
    )


def add_bit_length_u64(x: int):
    add_line(
        f"    (call println_u64 (call bit_length_u64 (const u64 {x})))",
        ref_bit_length(x),
    )


def add_bit_reverse_u64(x: int):
    expected = ref_reverse_u64(x)
    assert ref_reverse_u64(expected) == x
    add_line(
        f"    (call println_u64 (call bit_reverse_u64 (const u64 {x})))",
        expected,
    )
    add_line(
        f"    (call println_u64 (call bit_reverse_u64 (call bit_reverse_u64 (const u64 {x}))))",
        x,
    )


# Fixed bit_length_u32 cases.
for x in [
    0, 1, 2, 3, 4, 7, 8, 255, 256, 65535, 65536,
    2147483647, 2147483648, 4294967295,
]:
    assert ref_bit_length(x) == (0 if x == 0 else len(f"{x:b}"))
    add_bit_length_u32(x)

# Fixed bit_length_u64 cases.
for x in [
    0, 1, 2, 255, 256, 4294967295, 4294967296,
    9223372036854775807, 9223372036854775808, 18446744073709551615,
]:
    assert ref_bit_length(x) == (0 if x == 0 else len(f"{x:b}"))
    add_bit_length_u64(x)

# Fixed bit_reverse_u64 cases (each also checks that reversing twice restores x).
for x in [
    0,
    1,
    2,
    9223372036854775808,
    18446744073709551615,
    81985529216486895,
    3133965575612453551,
    1311768467463790320,
]:
    add_bit_reverse_u64(x)

# Fixed-seed random cases.
rng = random.Random(20261220)
for _ in range(40):
    add_bit_length_u32(rng.getrandbits(32))
for _ in range(40):
    x = rng.getrandbits(64)
    add_bit_length_u64(x)
    add_bit_reverse_u64(x)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-bit-ext-"))

HEADER = f'''(anl 1 (module bitexttest)
  (import "{ROOT}/lib/std/bit.anl" (only bit_length_u32 bit_length_u64 bit_reverse_u64))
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
    csrc = tmp / f"bit_ext_chunk_{idx}.anl"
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

all_src = tmp / "bit_ext_all.anl"
all_src.write_text(render(cases))
exe = tmp / "bit_ext_bin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rn.returncode != 0 or rn.stdout != expected_all:
    print("native mismatch rc:", rn.returncode)
    print("native stderr:", rn.stderr.decode(errors="replace"))
    gl = rn.stdout.splitlines()
    el = expected_all.splitlines()
    for line_idx, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("native line", line_idx, "got:", a, "expected:", b)
            break
    else:
        print("native line count got", len(gl), "expected", len(el))
    sys.exit(1)

if bytes(interp_out) != rn.stdout:
    print("interp/native stdout mismatch")
    sys.exit(1)

print("bit ext smoke ok")
