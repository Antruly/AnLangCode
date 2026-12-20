#!/usr/bin/env python3
"""Cross-check std.math div_ceil_u64 and ceil_sqrt_u64 against Python.

Expected values are computed independently with Python integer divmod and
math.isqrt. The interpreter runs generated cases in chunks to stay below its
step limit; the native binary runs every case in one process. Both outputs are
compared byte for byte against the expected values, and the interpreter case
subset is also compared byte for byte with its native execution.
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

U64_MAX = (1 << 64) - 1


def div_ceil_py(a: int, b: int) -> int:
    if b == 0:
        return 0
    q, r = divmod(a, b)
    return q + 1 if r != 0 else q


def ceil_sqrt_py(x: int) -> int:
    r = math.isqrt(x)
    return r if r * r == x else r + 1


div_cases = []

fixed_div = [
    (0, 5),
    (1, 1),
    (5, 2),
    (4, 2),
    (10, 3),
    (10, 5),
    (7, 7),
    (8, 7),
    (12345678901234567890, 1000),
    (U64_MAX, 1),
    (U64_MAX, 2),
    (U64_MAX, U64_MAX),
    (42, 0),
]
for a, b in fixed_div:
    div_cases.append((a, b, div_ceil_py(a, b)))

rng = random.Random(20261229)
for _ in range(220):
    mode = rng.randrange(4)
    if mode == 0:
        a = rng.randrange(0, 1000)
        b = rng.randrange(0, 1000)
    elif mode == 1:
        a = rng.randrange(0, 1 << 64)
        b = rng.randrange(0, 1 << 64)
    elif mode == 2:
        a = rng.randrange(0, 1 << 64)
        b = rng.randrange(1, 1 << 32)
    else:
        a = rng.randrange((1 << 64) - 10**9, 1 << 64)
        b = rng.randrange(1, 100000)
    div_cases.append((a, b, div_ceil_py(a, b)))

sqrt_values = [
    0, 1, 2, 3, 4, 5, 8, 9, 10, 15, 16, 17,
    18446744065119617025,
    18446744065119617026,
    U64_MAX,
    1 << 62,
    (1 << 62) + 1,
]
for _ in range(240):
    mode = rng.randrange(5)
    if mode == 0:
        x = rng.randrange(0, 100000)
    elif mode == 1:
        x = rng.randrange(0, 1 << 64)
    elif mode == 2:
        r = rng.randrange(0, 1 << 32)
        x = r * r
    elif mode == 3:
        r = rng.randrange(1, 1 << 32)
        base = r * r
        offset = rng.choice([-1, 1])
        x = min(max(base + offset, 0), U64_MAX)
    else:
        x = rng.randrange((1 << 64) - 10**9, 1 << 64)
    sqrt_values.append(x)

# Guarantee boundary cases around squares and u64 max are present.
for r in (0, 1, 2, 65535, 65536, 2147483647, 2147483648, 4294967294, 4294967295):
    sq = r * r
    for delta in (-1, 0, 1):
        v = sq + delta
        if 0 <= v <= U64_MAX:
            sqrt_values.append(v)
for x in range(U64_MAX - 4, U64_MAX + 1):
    sqrt_values.append(x)

sqrt_cases = [(x, ceil_sqrt_py(x)) for x in sqrt_values]

cases = []
for a, b, exp in div_cases:
    cases.append((
        f"    (call println_u64 (call div_ceil_u64 (const u64 {a}) (const u64 {b})))",
        str(exp),
    ))
for x, exp in sqrt_cases:
    cases.append((
        f"    (call println_u64 (call ceil_sqrt_u64 (const u64 {x})))",
        str(exp),
    ))

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-ceil-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathceiltest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only div_ceil_u64 ceil_sqrt_u64))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for call_line, _ in group:
            lines.append(call_line)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(expected for _, expected in case_slice) + "\n").encode()


expected_all = case_expected(cases)

# Chunk the interpreter run to stay below the interpreter step limit.
chunk_size = 10
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out_parts = []
chunk_counter = 0


def run_interp_chunk(chunk, tag):
    csrc = tmp / f"math_ceil_chunk_{tag}.anl"
    csrc.write_text(render(chunk))
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if ri.returncode != 0 and b"execution step limit exceeded" in ri.stderr:
        return None
    chunk_expected = case_expected(chunk)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", tag)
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
    return out


def process_chunk(chunk):
    global chunk_counter
    tag = str(chunk_counter)
    chunk_counter += 1
    out = run_interp_chunk(chunk, tag)
    if out is not None:
        interp_out_parts.append(out)
        return
    if len(chunk) == 1:
        print("interpreter step limit skipped:", chunk[0][0].strip())
        return
    mid = len(chunk) // 2
    process_chunk(chunk[:mid])
    process_chunk(chunk[mid:])


for ch in chunks:
    process_chunk(ch)

interp_combined = b"".join(interp_out_parts)
if interp_combined != expected_all:
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = tmp / "math_ceil_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_ceil_bin"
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

# Also execute the interpreter case set natively and require identical bytes.
sub_src = tmp / "math_ceil_subset.anl"
sub_src.write_text(render(cases))
sub_exe = tmp / "math_ceil_subset_bin"
rb2 = subprocess.run([str(ANLANG), "build", str(sub_src), "-o", str(sub_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb2.returncode != 0:
    print("subset build rc:", rb2.returncode)
    print(rb2.stderr.decode(errors="replace"))
    sys.exit(1)
rn2 = subprocess.run([str(sub_exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rn2.returncode != 0 or rn2.stdout != interp_combined:
    print("interpreter/native byte mismatch rc:", rn2.returncode)
    print("native stderr:", rn2.stderr.decode(errors="replace"))
    sys.exit(1)

print("math ceil smoke ok")
