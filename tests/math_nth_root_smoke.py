#!/usr/bin/env python3
"""Cross-check std.math nth_root_u64 against an exact Python reference.

The reference performs integer-only binary search with Python big integers.
The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values, and the interpreter case subset is
also compared byte for byte with its native execution.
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

U64_MAX = (1 << 64) - 1


def nth_root_py(x: int, n: int) -> int:
    if n == 0:
        return 0
    if n == 1:
        return x
    if x == 0:
        return 0
    lo = 1
    hi = 1 << ((x.bit_length() + n - 1) // n)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if mid ** n <= x:
            lo = mid
        else:
            hi = mid - 1
    return lo


fixed = [
    (0, 2),
    (1, 2),
    (15, 2),
    (16, 2),
    (17, 2),
    (4294967295, 2),
    (4294967296, 2),
    (4294967297, 2),
    (18446744073709551615, 2),
    (9223372036854775808, 2),
    (27, 3),
    (26, 3),
    (28, 3),
    (18446744073709551615, 3),
    (1000000000000, 4),
    (999999999999, 4),
    (18446744073709551615, 5),
    (12345678901234567890, 7),
    (18446744073709551615, 63),
    (18446744073709551615, 64),
    (2, 63),
    (2, 64),
    (18446744073709551615, 1000),
    (1, 1000),
    (0, 0),
    (5, 0),
    (5, 1),
    (18446744073709551615, 1),
]

cases = list(fixed)

rng = random.Random(20261220)
xs_pool = [0, 1, 2, 3, 4, 15, 16, 17, 255, 256, 257, 65535, 65536, 65537,
           (1 << 32) - 1, 1 << 32, (1 << 32) + 1, (1 << 63) - 1, 1 << 63,
           (1 << 63) + 1, U64_MAX - 1, U64_MAX]
for k in range(0, 64):
    p = 1 << k
    xs_pool.append(p)
    if p > 0:
        xs_pool.append(p - 1)
    if p < U64_MAX:
        xs_pool.append(p + 1)
xs_pool = [v for v in xs_pool if 0 <= v <= U64_MAX]

ns_pool = [0, 1, 2, 3, 4] + list(range(5, 65)) + [65, 100, 1000]

for i in range(200):
    mode = i % 5
    if mode == 0:
        x = rng.choice(xs_pool)
    elif mode == 1:
        x = rng.randrange(0, 1 << 16)
    elif mode == 2:
        x = rng.randrange(0, 1 << 64)
    elif mode == 3:
        r = rng.randrange(0, 1 << 22)
        n = rng.choice([2, 3, 4, 5, 7])
        base = r ** n
        x = min(base + rng.choice([-1, 0, 1]), U64_MAX)
        cases.append((x, n))
        continue
    else:
        x = rng.randrange((1 << 64) - 10**9, 1 << 64)
    n = rng.choice(ns_pool)
    cases.append((x, n))

# Explicit boundary coverage: every n class on representative x values.
for x in (0, 1, 2, 15, 16, 17, 1 << 32, 1 << 63, U64_MAX):
    for n in (0, 1, 2, 3, 4, 5, 7, 16, 32, 63, 64, 65, 100, 1000):
        cases.append((x, n))

# Monotonicity spot checks grouped by x for k >= 1.
mono_xs = [1, 2, 3, 16, 255, 65536, 1 << 32, (1 << 63) - 1, 1 << 63,
           1000000000000, 12345678901234567890, U64_MAX]
mono_ks = [1, 2, 3, 4, 5, 7, 8, 16, 31, 32, 33, 62, 63, 64, 65, 100, 1000]
mono_index = {}
for x in mono_xs:
    mono_index[x] = []
    for k in mono_ks:
        mono_index[x].append(len(cases))
        cases.append((x, k))

for x, n in cases:
    assert 0 <= x <= U64_MAX
    assert 0 <= n <= 0xFFFFFFFF

expected_values = [nth_root_py(x, n) for x, n in cases]
for x, idxs in mono_index.items():
    vals = [expected_values[i] for i in idxs]
    assert all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1))

case_lines = [
    (f"    (call println_u64 (call nth_root_u64 (const u64 {x}) (const u32 {n})))", str(v))
    for (x, n), v in zip(cases, expected_values)
]

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-nth-root-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathnthroottest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only nth_root_u64))',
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


expected_all = case_expected(case_lines)

# Chunk the interpreter run to stay below the interpreter step limit.
chunk_size = 6
chunks = [case_lines[i:i + chunk_size] for i in range(0, len(case_lines), chunk_size)]

interp_out_parts = []
chunk_counter = 0


def run_interp_chunk(chunk, tag):
    csrc = tmp / f"math_nth_root_chunk_{tag}.anl"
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

interp_lines = interp_combined.decode().splitlines()
for x, idxs in mono_index.items():
    vals = [int(interp_lines[i]) for i in idxs]
    if not all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1)):
        print("monotonicity failed for x =", x, vals)
        sys.exit(1)

all_src = tmp / "math_nth_root_all.anl"
all_src.write_text(render(case_lines))
exe = tmp / "math_nth_root_bin"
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
sub_src = tmp / "math_nth_root_subset.anl"
sub_src.write_text(render(case_lines))
sub_exe = tmp / "math_nth_root_subset_bin"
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

print("math nth root smoke ok")
