#!/usr/bin/env python3
"""Cross-check std.math next_prime_u64 against Python.

Expected values are computed independently with a Python Miller-Rabin test
using the deterministic base set for 64-bit integers and an odd-step scan.
The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values.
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

MR_BASES = (2, 325, 9375, 28178, 450775, 9780504, 1795265022)
SMALL_PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
U64_MAX = (1 << 64) - 1
MAX_U64_PRIME = 18446744073709551557


def is_prime_py(n: int) -> bool:
    if n < 2:
        return False
    for p in SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d = n - 1
    s = 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for a in MR_BASES:
        if a % n == 0:
            continue
        y = pow(a, d, n)
        if y == 1 or y == n - 1:
            continue
        for _ in range(s - 1):
            y = pow(y, 2, n)
            if y == n - 1:
                break
        else:
            return False
    return True


def next_prime_py(x: int) -> int:
    if x <= 2:
        return 2
    if x > MAX_U64_PRIME:
        return 0
    n = x if x % 2 == 1 else x + 1
    while n <= U64_MAX:
        if is_prime_py(n):
            return n
        n += 2
    return 0


values = []

# Verified truth values.
values.extend([
    0, 1, 2, 3, 4, 5, 14, 17, 18, 100, 1000000000000,
    2305843009213693951, 2305843009213693952, 9223372036854775808,
    18446744073709551556, 18446744073709551557, 18446744073709551558,
    18446744073709551615,
])

# Fixed-seed random u64 cases: some forced >= 2**63, some small for the
# interpreter, and the remainder across the full range up to the max prime.
rng = random.Random(20261220)
for i in range(36):
    if i % 3 == 0:
        v = rng.getrandbits(64) | (1 << 63)
    elif i % 3 == 1:
        v = rng.randrange(0, 10**6)
    else:
        v = rng.randrange(MAX_U64_PRIME + 1, 1 << 64) if i % 2 else rng.randrange(0, MAX_U64_PRIME + 1)
    values.append(v)

cases = []
for v in values:
    expected = str(next_prime_py(v))
    cases.append(
        (
            f"    (call println_u64 (call next_prime_u64 (const u64 {v})))",
            expected,
        )
    )

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-next-prime-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathnextprimetest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only next_prime_u64))',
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

chunk_size = 4
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out_parts = []
interp_expected_parts = []
chunk_counter = 0


def run_interp_chunk(chunk, tag):
    csrc = tmp / f"math_next_prime_chunk_{tag}.anl"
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
        interp_expected_parts.append(case_expected(chunk))
        return
    if len(chunk) == 1:
        # A single large search exceeds the interpreter's step limit; the
        # native binary still covers it.
        print("interpreter step limit skipped:", chunk[0][0].strip())
        return
    mid = len(chunk) // 2
    process_chunk(chunk[:mid])
    process_chunk(chunk[mid:])


for ch in chunks:
    process_chunk(ch)

if b"".join(interp_out_parts) != b"".join(interp_expected_parts):
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = tmp / "math_next_prime_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_next_prime_bin"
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

print("next prime smoke ok")
