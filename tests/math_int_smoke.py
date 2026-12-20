#!/usr/bin/env python3
"""Cross-check std.math u64 lcm and modular exponentiation against Python.

Expected values are computed independently with math.lcm (reduced modulo 2**64
for wrapping semantics) and pow(a, e, m). The interpreter runs generated cases
in chunks to stay below its step limit; the native binary runs every case in
one process. Both outputs are compared byte for byte against the expected
values.
"""
import math
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

MASK64 = (1 << 64) - 1
U64_MAX = MASK64

cases = []


def add_case(lines, expected):
    cases.append((lines, expected))


def add_lcm(a: int, b: int):
    expected = 0 if a == 0 or b == 0 else math.lcm(a, b) % (1 << 64)
    add_case(
        [
            f"    (call println_u64 (call lcm_u64 (const u64 {a}) (const u64 {b})))",
        ],
        [str(expected)],
    )


def add_mod_pow(base: int, exp: int, mod: int):
    expected = 0 if mod == 0 else pow(base, exp, mod)
    add_case(
        [
            f"    (call println_u64 (call mod_pow_u64 (const u64 {base}) (const u64 {exp}) (const u64 {mod})))",
        ],
        [str(expected)],
    )


# Verified lcm_u64 truth values.
for a, b in [
    (0, 0),
    (0, 7),
    (7, 0),
    (4, 6),
    (21, 6),
    (17, 13),
    (1, U64_MAX),
    (U64_MAX, 2),
]:
    add_lcm(a, b)

# Verified mod_pow_u64 truth values; mod == 0 returns 0 by specification.
for base, exp, mod in [
    (2, 10, 1000),
    (3, 200, 50),
    (5, 0, 7),
    (5, 0, 1),
    (U64_MAX, 2, U64_MAX),
    (2, 64, U64_MAX),
    (123456789, 12345, 1000000007),
    (5, 3, 0),
]:
    add_mod_pow(base, exp, mod)

# Boundary and illegal-input cases.
for base, exp, mod in [
    (0, 0, 0),
    (123, 456, 0),
    (U64_MAX, U64_MAX, 0),
    (0, 0, 1),
    (7, 9, 1),
    (0, 0, 42),
    (U64_MAX, 0, U64_MAX),
    (1, 1, 2),
]:
    add_mod_pow(base, exp, mod)

for a, b in [
    (0, 1),
    (1, 0),
    (0, U64_MAX),
    (U64_MAX, 0),
]:
    add_lcm(a, b)

# Fixed-seed random u64 cases, including values >= 2**63.
rng = random.Random(20261220)
for i in range(120):
    a = rng.getrandbits(64)
    b = rng.getrandbits(64)
    if i % 4 == 0:
        a |= 1 << 63
    if i % 4 == 1:
        b |= 1 << 63
    add_lcm(a, b)

for i in range(120):
    base = rng.getrandbits(64)
    exp = rng.getrandbits(64)
    mod = rng.getrandbits(64)
    if i % 4 == 0:
        base |= 1 << 63
    if i % 4 == 1:
        mod |= 1 << 63
    if i % 4 == 2:
        exp |= 1 << 63
    if i % 4 == 3:
        base |= 1 << 63
        exp |= 1 << 63
        mod |= 1 << 63
    add_mod_pow(base, exp, mod)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-int-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathinttest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only lcm_u64 mod_pow_u64))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for calls, _ in group:
            lines.extend(calls)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(line for _, expected in case_slice for line in expected) + "\n").encode()


expected_all = case_expected(cases)

chunk_size = 4
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"math_int_chunk_{idx}.anl"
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

all_src = tmp / "math_int_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_int_bin"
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

print("math int smoke ok")
