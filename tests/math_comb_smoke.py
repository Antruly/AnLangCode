#!/usr/bin/env python3
"""Cross-check std.math binomial/permutation helpers against an independent
Python reference (math.comb / math.perm).

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values.
"""
import math
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

U64_MAX = (1 << 64) - 1
FALLBACK = 7


def ref_binomial(n: int, k: int, fallback: int) -> int:
    if k > n:
        return fallback
    m = min(k, n - k)
    # C(n, m) > u64 max whenever m >= 34 (smallest is C(68, 34)).
    if m >= 34:
        return fallback
    v = math.comb(n, m)
    return fallback if v > U64_MAX else v


def ref_permutation(n: int, k: int, fallback: int) -> int:
    if k > n:
        return fallback
    # P(n, k) >= 21! > u64 max whenever k >= 21.
    if k >= 21:
        return fallback
    v = math.perm(n, k)
    return fallback if v > U64_MAX else v


cases = []


def add_case(call: str, expected: int):
    cases.append((f"    (call println_u64 {call})", str(expected)))


# Fixed vectors for binomial_u64_or.
binomial_or_fixed = [
    (0, 0, 1),
    (5, 2, 10),
    (5, 0, 1),
    (5, 5, 1),
    (52, 5, 2598960),
    (67, 33, 14226520737620288370),
    (67, 34, 14226520737620288370),
    (68, 34, FALLBACK),
    (6, 72, FALLBACK),
    (1000, 2, 499500),
    (18446744073709551615, 1, 18446744073709551615),
    (18446744073709551615, 2, FALLBACK),
    (18446744073709551615, 1000000000000, FALLBACK),
    (18446744073709551615, 18446744073709551613, FALLBACK),
]
for n, k, expected in binomial_or_fixed:
    add_case(f"(call binomial_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             expected)

# Fixed vectors for binomial_u64.
for n, k, expected in [(5, 2, 10), (68, 34, 0), (6, 72, 0)]:
    add_case(f"(call binomial_u64 (const u64 {n}) (const u64 {k}))", expected)

# Fixed vectors for permutation_u64_or.
permutation_or_fixed = [
    (0, 0, 1),
    (10, 3, 720),
    (10, 0, 1),
    (20, 20, 2432902008176640000),
    (21, 21, FALLBACK),
    (21, 20, FALLBACK),
    (5, 6, FALLBACK),
    (18446744073709551615, 1, 18446744073709551615),
    (18446744073709551615, 2, FALLBACK),
    (18446744073709551615, 1000000000, FALLBACK),
]
for n, k, expected in permutation_or_fixed:
    add_case(f"(call permutation_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             expected)

# Fixed vectors for permutation_u64.
for n, k, expected in [(10, 3, 720), (21, 21, 0), (5, 6, 0)]:
    add_case(f"(call permutation_u64 (const u64 {n}) (const u64 {k}))", expected)

rng = random.Random(20261224)

# Small random cases: n in 0..80, k in 0..n+2 (including k > n).
for _ in range(140):
    n = rng.randrange(0, 81)
    k = rng.randrange(0, n + 3)
    add_case(f"(call binomial_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             ref_binomial(n, k, FALLBACK))
    add_case(f"(call permutation_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             ref_permutation(n, k, FALLBACK))

# Large random cases: full 64-bit n and special or random k values.
for _ in range(40):
    n = rng.randrange(1 << 63, 1 << 64)
    k = rng.choice([0, 1, 2, 3, n - 1, n, rng.randrange(0, 1 << 64)])
    add_case(f"(call binomial_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             ref_binomial(n, k, FALLBACK))
    add_case(f"(call permutation_u64_or (const u64 {n}) (const u64 {k}) (const u64 {FALLBACK}))",
             ref_permutation(n, k, FALLBACK))

expected_all = ("\n".join(expected for _, expected in cases) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-comb-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathcombtest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only binomial_u64 binomial_u64_or permutation_u64 permutation_u64_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
    ]
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for call_line, _ in group:
            lines.append(call_line)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gi in range(0, len(case_slice), 10):
        lines.append(f"    (call t{gi // 10})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(expected for _, expected in case_slice) + "\n").encode()


def fail_diff(label, got: bytes, expected: bytes):
    print(label)
    gl = got.splitlines()
    el = expected.splitlines()
    for idx, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("line", idx, "got:", a, "expected:", b)
            return
    print("line count got", len(gl), "expected", len(el))


chunk_size = 16
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]
interp_out_parts = []
chunk_counter = 0


def run_interp_chunk(chunk, tag):
    csrc = tmp / f"math_comb_chunk_{tag}.anl"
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
        fail_diff("interpreter chunk diff:", out, chunk_expected)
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
        sys.exit(1)
    mid = len(chunk) // 2
    process_chunk(chunk[:mid])
    process_chunk(chunk[mid:])


started = time.time()
for ch in chunks:
    process_chunk(ch)

interp_combined = b"".join(interp_out_parts)
if interp_combined != expected_all:
    fail_diff("interpreter combined output mismatch:", interp_combined, expected_all)
    sys.exit(1)

all_src = tmp / "math_comb_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_comb_bin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=120)
if rn.returncode != 0 or rn.stdout != expected_all:
    print("native mismatch rc:", rn.returncode)
    print("native stderr:", rn.stderr.decode(errors="replace"))
    fail_diff("native diff:", rn.stdout, expected_all)
    sys.exit(1)
if rn.stdout != interp_combined:
    fail_diff("interpreter/native byte mismatch:", interp_combined, rn.stdout)
    sys.exit(1)

elapsed = time.time() - started
if elapsed >= 60:
    print(f"math comb smoke took {elapsed:.2f}s (must be < 60s)")
    sys.exit(1)

print(f"math comb smoke ok ({len(cases)} cases, {elapsed:.2f}s)")
