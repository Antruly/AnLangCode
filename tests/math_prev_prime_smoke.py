#!/usr/bin/env python3
"""Cross-check std.math prev_prime_u64 against Python.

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


def prev_prime_py(x: int) -> int:
    if x < 2:
        return 0
    if x == 2:
        return 2
    n = x if x % 2 == 1 else x - 1
    while n >= 3:
        if is_prime_py(n):
            return n
        n -= 2
    return 2


values = []

# Verified truth values.
values.extend([
    0, 1, 2, 3, 4, 5, 10, 25, 97, 100, 1000, 1000000000000000000,
    18446744073709551615, 18446744073709551614, 18446744073709551557,
    18446744073709551555, 18446744073709551554,
])

# Fixed-seed random u64 cases across small, middle, and top-of-u64 ranges.
rng = random.Random(20261223)
for _ in range(40):
    values.append(rng.randrange(0, 5001))
for _ in range(40):
    values.append(rng.randrange(10**6, 10**12 + 1))
for _ in range(40):
    values.append(rng.randrange((1 << 64) - 10**6, 1 << 64))

cases = []
for v in values:
    expected = str(prev_prime_py(v))
    cases.append(
        (
            f"    (call println_u64 (call prev_prime_u64 (const u64 {v})))",
            expected,
            v,
        )
    )
    if v >= 2:
        p = prev_prime_py(v)
        assert is_prime_py(p)
        assert prev_prime_py(p) == p
        cases.append(
            (
                f"    (call println_bool (call is_prime_u64 (call prev_prime_u64 (const u64 {v}))))",
                "true",
                v,
            )
        )
        cases.append(
            (
                f"    (call println_u64 (call prev_prime_u64 (const u64 {p})))",
                str(p),
                v,
            )
        )

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-prev-prime-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathprevprimetest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only prev_prime_u64 is_prime_u64))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for call_line, _, _ in group:
            lines.append(call_line)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(expected for _, expected, _ in case_slice) + "\n").encode()


expected_all = case_expected(cases)

# Run the interpreter on the small-value cases; large u64 searches exceed the
# interpreter step limit. The native binary covers every case in one process.
interp_cases = [c for c in cases if c[2] <= 5000]
interp_expected = case_expected(interp_cases)
chunk_size = 8
chunks = [interp_cases[i:i + chunk_size]
          for i in range(0, len(interp_cases), chunk_size)]

interp_out_parts = []
chunk_counter = 0


def run_interp_chunk(chunk, tag):
    csrc = tmp / f"math_prev_prime_chunk_{tag}.anl"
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
if interp_combined != interp_expected:
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = tmp / "math_prev_prime_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_prev_prime_bin"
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
sub_src = tmp / "math_prev_prime_subset.anl"
sub_src.write_text(render(interp_cases))
sub_exe = tmp / "math_prev_prime_subset_bin"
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

print("math prev prime smoke ok")
