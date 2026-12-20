#!/usr/bin/env python3
"""Verify std.utf8 codepoint predicates against an independent Python reference."""
import random
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

WHITESPACE = frozenset(
    {0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x20, 0x85, 0xA0, 0x1680}
    | set(range(0x2000, 0x200B))
    | {0x2028, 0x2029, 0x202F, 0x205F, 0x3000}
)
assert len(WHITESPACE) == 25


def ref_valid_codepoint(cp: int) -> bool:
    return cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF)


def ref_whitespace(cp: int) -> bool:
    return cp in WHITESPACE


def ref_control(cp: int) -> bool:
    if not (0 <= cp <= 0x10FFFF) or 0xD800 <= cp <= 0xDFFF:
        return False
    return unicodedata.category(chr(cp)) == "Cc"


def ref_triple(cp: int):
    return (
        ref_valid_codepoint(cp),
        ref_whitespace(cp),
        ref_control(cp),
    )


# Required fixed vectors: (cp, is_valid_codepoint, is_whitespace, is_control).
FIXED_TABLE = [
    (0, True, False, True),
    (9, True, True, True),
    (10, True, True, True),
    (13, True, True, True),
    (28, True, False, True),
    (31, True, False, True),
    (32, True, True, False),
    (127, True, False, True),
    (128, True, False, True),
    (133, True, True, True),
    (159, True, False, True),
    (160, True, True, False),
    (5760, True, True, False),
    (6158, True, False, False),
    (8192, True, True, False),
    (8201, True, True, False),
    (8202, True, True, False),
    (8203, True, False, False),
    (8232, True, True, False),
    (8233, True, True, False),
    (8239, True, True, False),
    (8287, True, True, False),
    (12288, True, True, False),
    (12289, True, False, False),
    (55295, True, False, False),
    (55296, False, False, False),
    (57343, False, False, False),
    (57344, True, False, False),
    (65279, True, False, False),
    (1114111, True, False, False),
    (1114112, False, False, False),
    (4294967295, False, False, False),
]
for cp, v, w, c in FIXED_TABLE:
    assert ref_triple(cp) == (v, w, c), (cp, ref_triple(cp), (v, w, c))

fixed_cases = [(cp, ref_triple(cp)) for cp, *_ in FIXED_TABLE]

rng = random.Random(20261220)
random_cps = []
for idx in range(200):
    if idx % 2 == 0:
        random_cps.append(rng.randrange(0, 0x110000))
    else:
        random_cps.append(rng.randrange(0x110000, 0x100000000))
random_cases = [(cp, ref_triple(cp)) for cp in random_cps]

all_cases = fixed_cases + random_cases
subset_cases = fixed_cases + random_cases[::10]


def uint32(value: int) -> str:
    return f"(const u32 {value})"


def emit_predicate_call(fn: str, cp: int) -> str:
    return (
        f'    (if (call {fn} {uint32(cp)}) '
        f'(do (call println_string "1")) (do (call println_string "0")))'
    )


def expected_output(case_list) -> bytes:
    lines = []
    for _, (v, w, c) in case_list:
        for flag in (v, w, c):
            lines.append("1" if flag else "0")
    return ("\n".join(lines) + "\n").encode()


def render_cases(case_list) -> str:
    lines = [
        '(anl 1 (module utf8propstest)',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only is_valid_codepoint is_whitespace is_control))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_list), 10):
        group = case_list[gi:gi + 10]
        gname = f"g{gi // 10}"
        group_names.append(gname)
        lines.append(
            f'  (fn {gname} (params) (ret unit) (effects io alloc)'
        )
        for cp, _ in group:
            lines.append(emit_predicate_call("is_valid_codepoint", cp))
            lines.append(emit_predicate_call("is_whitespace", cp))
            lines.append(emit_predicate_call("is_control", cp))
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for gname in group_names:
        lines.append(f'    (call {gname})')
    lines.append('    (return (const u32 0)))')
    lines.append(')')
    return "\n".join(lines) + "\n"


tmp = Path(tempfile.mkdtemp(prefix="utf8-props-"))

# Interpreter subset and native subset must match byte-for-byte.
subset_src = tmp / "subset.anl"
subset_src.write_text(render_cases(subset_cases))
subset_expected = expected_output(subset_cases)

ri = subprocess.run(
    [str(ANLANG), "run", str(subset_src)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if ri.returncode != 0:
    print("interpreter subset failed")
    print(ri.stderr.decode())
    sys.exit(1)
interp_out = ri.stdout
if interp_out == subset_expected + b"0\n":
    interp_out = subset_expected
if interp_out != subset_expected:
    print("interpreter subset mismatch")
    gl = interp_out.splitlines()
    el = subset_expected.splitlines()
    for i, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("line", i, "got:", a, "expected:", b)
            break
    else:
        print("line count got", len(gl), "expected", len(el))
    sys.exit(1)

subset_exe = tmp / "subset"
rb = subprocess.run(
    [str(ANLANG), "build", str(subset_src), "-o", str(subset_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rb.returncode != 0:
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run(
    [str(subset_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rn.returncode != 0 or rn.stdout != interp_out or rn.stdout != subset_expected:
    print("native subset mismatch")
    print("stderr:", rn.stderr.decode())
    print("interp==native subset:", interp_out == rn.stdout)
    print("native==expected:", rn.stdout == subset_expected)
    sys.exit(1)

# Native full fixed + 200 random vectors.
full_src = tmp / "full.anl"
full_src.write_text(render_cases(all_cases))
full_expected = expected_output(all_cases)
full_exe = tmp / "full"
rb = subprocess.run(
    [str(ANLANG), "build", str(full_src), "-o", str(full_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rb.returncode != 0:
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run(
    [str(full_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rn.returncode != 0 or rn.stdout != full_expected:
    print("native full mismatch")
    print("stderr:", rn.stderr.decode())
    gl = rn.stdout.splitlines()
    el = full_expected.splitlines()
    for i, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("line", i, "got:", a, "expected:", b)
            break
    else:
        print("line count got", len(gl), "expected", len(el))
    sys.exit(1)

# Independent Python exhaustive totals over 0..0x10FFFF.
def summarize(pred):
    count = 0
    total = 0
    for cp in range(0x110000):
        if pred(cp):
            count += 1
            total += cp
    return count, total


v_ref = summarize(ref_valid_codepoint)
w_ref = summarize(ref_whitespace)
c_ref = summarize(ref_control)

# Native exhaustive loop 0..0x10FFFF.
exh_src = tmp / "exhaustive.anl"
exh_src.write_text(
    "\n".join(
        [
            '(anl 1 (module utf8propexhaustive)',
            f'  (import "{ROOT}/lib/std/utf8.anl" (only is_valid_codepoint is_whitespace is_control))',
            f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
            '  (fn main (params) (ret u32) (effects io alloc)',
            '    (let cp (const u32 0))',
            '    (let cv (const u64 0))',
            '    (let vc (const u64 0))',
            '    (let vs (const u64 0))',
            '    (let wc (const u64 0))',
            '    (let ws (const u64 0))',
            '    (let cc (const u64 0))',
            '    (let cs (const u64 0))',
            '    (while (le cp (const u32 1114111)) (do',
            '      (set cv (cast wrap u64 cp))',
            '      (if (call is_valid_codepoint cp)',
            '        (do (set vc (add vc (const u64 1))) (set vs (add vs cv)))',
            '        (do))',
            '      (if (call is_whitespace cp)',
            '        (do (set wc (add wc (const u64 1))) (set ws (add ws cv)))',
            '        (do))',
            '      (if (call is_control cp)',
            '        (do (set cc (add cc (const u64 1))) (set cs (add cs cv)))',
            '        (do))',
            '      (set cp (add cp (const u32 1)))))',
            '    (call println_u64 vc)',
            '    (call println_u64 vs)',
            '    (call println_u64 wc)',
            '    (call println_u64 ws)',
            '    (call println_u64 cc)',
            '    (call println_u64 cs)',
            '    (return (const u32 0)))',
            ')',
        ]
    )
    + "\n"
)
exh_exe = tmp / "exhaustive"
rb = subprocess.run(
    [str(ANLANG), "build", str(exh_src), "-o", str(exh_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rb.returncode != 0:
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run(
    [str(exh_exe)],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
)
if rn.returncode != 0:
    print("exhaustive binary failed")
    print(rn.stderr.decode())
    sys.exit(1)
native_lines = rn.stdout.decode().splitlines()
expected_nums = [
    str(v_ref[0]), str(v_ref[1]),
    str(w_ref[0]), str(w_ref[1]),
    str(c_ref[0]), str(c_ref[1]),
]
if native_lines != expected_nums:
    print("native exhaustive mismatch")
    print("got:", native_lines)
    print("expected:", expected_nums)
    sys.exit(1)
print(
    f"native exhaustive: v={v_ref[0]},{v_ref[1]} "
    f"w={w_ref[0]},{w_ref[1]} c={c_ref[0]},{c_ref[1]} ok"
)

print("utf8 props smoke ok")
