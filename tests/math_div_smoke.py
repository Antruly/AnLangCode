#!/usr/bin/env python3
"""Cross-check std.math signed floor/ceil division and floor remainder.

The reference uses Python's // and % semantics with explicit handling of
b == 0 and INT64_MIN / -1. The interpreter runs generated cases in chunks to
stay below its step limit; the native binary runs every case in one process.
Expected values, interpreter output, and native output are compared byte for
byte, with the first diff reported on failure.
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

I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1


def ref_div_mod(a: int, b: int):
    if b == 0:
        return (0, 0, 0)
    if a == I64_MIN and b == -1:
        return (I64_MIN, I64_MIN, 0)
    return (a // b, -((-a) // b), a % b)


fixed = [
    (7, 2),
    (-7, 2),
    (7, -2),
    (-7, -2),
    (6, 3),
    (-6, 3),
    (6, -3),
    (-6, -3),
    (0, 5),
    (0, -5),
    (5, 0),
    (-5, 0),
    (1, 1),
    (-1, 1),
    (I64_MAX, 1),
    (I64_MAX, -1),
    (-I64_MAX, 1),
    (-I64_MAX, 2),
    (I64_MIN, -1),
    (I64_MIN, 3),
]

cases = list(fixed)

rng = random.Random(20261220)
for _ in range(200):
    a = rng.getrandbits(64) - (1 << 63)
    b = rng.randint(-1000, 1000)
    cases.append((a, b))

assert all(I64_MIN <= a <= I64_MAX for a, _ in cases)
assert all(-1000 <= b <= 1000 for _, b in cases)

expected_values = [ref_div_mod(a, b) for a, b in cases]


def i64_expr(v: int) -> str:
    if v == I64_MIN:
        return "(sub (sub (const i64 0) (const i64 9223372036854775807)) (const i64 1))"
    assert I64_MIN < v <= I64_MAX
    return f"(const i64 {v})"


case_expected_lines = []
for (q, c, m) in expected_values:
    case_expected_lines.extend([str(q), str(c), str(m)])

expected_all = ("\n".join(case_expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlangc-math-div-"))


def render(case_slice):
    lines = [
        "(anl 1 (module mathdivtest)",
        f'  (import "{ROOT}/lib/std/math.anl" (only div_floor_i64 div_ceil_i64 mod_floor_i64))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_i64))',
    ]
    flat_calls = []
    for a, b in case_slice:
        ae = i64_expr(a)
        be = i64_expr(b)
        flat_calls.append(f"    (call println_i64 (call div_floor_i64 {ae} {be}))")
        flat_calls.append(f"    (call println_i64 (call div_ceil_i64 {ae} {be}))")
        flat_calls.append(f"    (call println_i64 (call mod_floor_i64 {ae} {be}))")
    group_names = []
    for gi in range(0, len(flat_calls), 12):
        group = flat_calls[gi:gi + 12]
        gname = f"t{gi // 12}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for call_line in group:
            lines.append(call_line)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def check_output(out: bytes, expected: bytes, label: str):
    if out != expected:
        got_lines = out.splitlines()
        exp_lines = expected.splitlines()
        shown = False
        for line_idx, (a, b) in enumerate(zip(got_lines, exp_lines)):
            if a != b:
                print(f"{label} first diff line {line_idx}: got {a!r} expected {b!r}")
                shown = True
                break
        if not shown:
            print(f"{label} line count got {len(got_lines)} expected {len(exp_lines)}")
        sys.exit(1)


def run_interp_chunk(case_slice, tag):
    csrc = tmp / f"math_div_chunk_{tag}.anl"
    csrc.write_text(render(case_slice))
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if ri.returncode != 0 and b"execution step limit exceeded" in ri.stderr:
        return None
    expected = (
        "\n".join(str(v) for qcm in (ref_div_mod(a, b) for a, b in case_slice)
                  for v in qcm) + "\n"
    ).encode()
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if ri.returncode != 0:
        print("interpreter chunk failed at", tag)
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        sys.exit(1)
    check_output(out, expected, f"interpreter chunk {tag}")
    return out


chunk_size = 10
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]
interp_out_parts = []
chunk_counter = 0


def process_chunk(case_slice):
    global chunk_counter
    tag = str(chunk_counter)
    chunk_counter += 1
    out = run_interp_chunk(case_slice, tag)
    if out is not None:
        interp_out_parts.append(out)
        return
    if len(case_slice) == 1:
        print("interpreter step limit exceeded on a single case:", case_slice[0])
        sys.exit(1)
    mid = len(case_slice) // 2
    process_chunk(case_slice[:mid])
    process_chunk(case_slice[mid:])


for ch in chunks:
    process_chunk(ch)

interp_combined = b"".join(interp_out_parts)
check_output(interp_combined, expected_all, "interpreter combined")

all_src = tmp / "math_div_all.anl"
all_src.write_text(render(cases))
exe = tmp / "math_div_bin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rn.returncode != 0:
    print("native rc:", rn.returncode)
    print("native stderr:", rn.stderr.decode(errors="replace"))
    sys.exit(1)
check_output(rn.stdout, expected_all, "native")
if interp_combined != rn.stdout:
    print("interpreter/native stdout byte mismatch")
    sys.exit(1)

# Also execute the interpreter case subset natively and require identical bytes.
subset_src = tmp / "math_div_subset.anl"
subset_cases = [c for ch in chunks for c in ch]
subset_src.write_text(render(subset_cases))
subset_exe = tmp / "math_div_subset_bin"
rb2 = subprocess.run([str(ANLANG), "build", str(subset_src), "-o", str(subset_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb2.returncode != 0:
    print("subset build rc:", rb2.returncode)
    print(rb2.stderr.decode(errors="replace"))
    sys.exit(1)
rn2 = subprocess.run([str(subset_exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rn2.returncode != 0:
    print("subset native rc:", rn2.returncode)
    print("subset native stderr:", rn2.stderr.decode(errors="replace"))
    sys.exit(1)
if rn2.stdout != interp_combined:
    check_output(rn2.stdout, interp_combined, "interpreter/native subset")

print("math div smoke ok")
