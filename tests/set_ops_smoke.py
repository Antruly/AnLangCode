#!/usr/bin/env python3
"""Verify std.set symmetric difference and disjoint helpers on interpreter and native backends."""
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

FIXED_CASES = [
    ({1, 2, 3}, {2, 3, 4}),
    ({1, 2, 3}, {1, 2, 3}),
    (set(), {7}),
    (set(), set()),
    ({7}, set()),
    ({0, 4294967295}, {4294967295, 256}),
]

rng = random.Random(20261220)
RANDOM_CASES = []
for i in range(160):
    mode = i % 12
    if mode == 0:
        sa = set(rng.sample(range(256), rng.randint(0, 20)))
        sb = set(sa)
    elif mode == 1:
        sa = set()
        sb = set(rng.sample(range(256), rng.randint(0, 20)))
    elif mode == 2:
        sa = set(rng.sample(range(256), rng.randint(0, 20)))
        sb = set()
    elif mode == 3:
        sa, sb = set(), set()
    else:
        na = rng.randint(0, 20)
        nb = rng.randint(0, 20)
        sa = set(rng.sample(range(256), na))
        if i % 5 == 0 and sa and nb > 0:
            k = rng.randint(1, min(len(sa), nb))
            common = rng.sample(sorted(sa), k)
            rest = [x for x in range(256) if x not in sa]
            sb = set(common) | set(rng.sample(rest, nb - k))
        elif i % 5 == 1:
            pool = [x for x in range(256) if x not in sa]
            sb = set(rng.sample(pool, nb))
        else:
            sb = set(rng.sample(range(256), nb))
    RANDOM_CASES.append((sa, sb))

CASES = FIXED_CASES + RANDOM_CASES


def add_lines(var, elems):
    lines = []
    for x in elems:
        lines.append(f"    (set {var}r (call add {var} (const u32 {x})))")
    return lines


def build_set(var, elems, cap=64):
    lines = [f"    (let {var} (call new (const u64 {cap})))",
             f"    (let {var}r (const bool false))"]
    lines.extend(add_lines(var, elems))
    lines.append(f"    (drop {var}r)")
    return lines


def emit_bits(out_var, loop_var, set_var):
    return [
        f"    (let {loop_var} (const u64 0))",
        f"    (while (lt {loop_var} (const u64 256)) (do",
        f"      (call println_bool (call contains {set_var} (cast wrap u32 {loop_var})))",
        f"      (set {loop_var} (add {loop_var} (const u64 1)))))",
    ]


def emit_case(idx, sa, sb):
    a = f"a{idx}"
    b = f"b{idx}"
    o = f"o{idx}"
    d = f"d{idx}"
    x = f"x{idx}"
    lines = []
    lines.extend(build_set(a, sorted(sa)))
    lines.extend(build_set(b, sorted(sb)))
    lines.extend(build_set(d, sorted(sa)))
    lines.extend(build_set(x, sorted(sa)))
    # symmetric_difference_new
    lines.append(f"    (let {o} (call symmetric_difference_new {a} {b}))")
    lines.append(f"    (call println_u64 (call len {o}))")
    lines.extend(emit_bits(o, f"v{idx}n", o))
    # symmetric_difference_into (dst copied from a, other is b)
    lines.append(f"    (let it{idx} (call symmetric_difference_into {d} {b}))")
    lines.append(f"    (call println_bool it{idx})")
    lines.append(f"    (call println_u64 (call len {d}))")
    lines.extend(emit_bits(d, f"v{idx}d", d))
    # is_disjoint
    lines.append(f"    (call println_bool (call is_disjoint {a} {b}))")
    # originals unchanged
    lines.append(f"    (call println_u64 (call len {a}))")
    lines.extend(emit_bits(a, f"v{idx}a", a))
    lines.append(f"    (call println_u64 (call len {b}))")
    lines.extend(emit_bits(b, f"v{idx}b", b))
    # alias: dst == other must clear to empty
    lines.append(f"    (let al{idx} (call symmetric_difference_into {x} {x}))")
    lines.append(f"    (call println_bool al{idx})")
    lines.append(f"    (call println_u64 (call len {x}))")
    lines.extend(emit_bits(x, f"v{idx}x", x))
    lines.append(f"    (drop it{idx})")
    lines.append(f"    (drop al{idx})")
    lines.append(f"    (call free {o})")
    lines.append(f"    (call free {d})")
    lines.append(f"    (call free {x})")
    lines.append(f"    (call free {a})")
    lines.append(f"    (call free {b})")
    return lines


def make_program(cases, offset=0):
    lines = [
        "(anl 1 (module setopstest)",
        f'  (import "{ROOT}/lib/std/set.anl" (only new add contains len free '
        "symmetric_difference_new symmetric_difference_into is_disjoint))",
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))',
    ]
    group_size = 4
    groups = list(range(0, len(cases), group_size))
    for gi, gstart in enumerate(groups):
        lines.append(f"  (fn g{offset + gi} (params) (ret unit) (effects io alloc)")
        for j in range(gstart, min(gstart + group_size, len(cases))):
            sa, sb = cases[j]
            lines.extend(emit_case(offset + j, sa, sb))
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gi in range(len(groups)):
        lines.append(f"    (call g{offset + gi})")
    lines.append("    (return (const u32 0))))")
    return "\n".join(lines) + "\n"


def expected_for(cases):
    out = []

    def emit_set(s):
        out.append(str(len(s)))
        for v in range(256):
            out.append("true" if v in s else "false")

    for sa, sb in cases:
        sym = sa ^ sb
        emit_set(sym)
        out.append("true")
        emit_set(sym)
        out.append("true" if sa.isdisjoint(sb) else "false")
        emit_set(sa)
        emit_set(sb)
        out.append("true")
        emit_set(set())
    return ("\n".join(out) + "\n").encode()


tmp = Path(tempfile.mkdtemp(prefix="anlsetops-"))
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"

CHUNK = 2
interp_all = b""
for chunk_idx, start in enumerate(range(0, len(CASES), CHUNK)):
    chunk = CASES[start:start + CHUNK]
    src = tmp / f"chunk{chunk_idx}.anl"
    src.write_text(make_program(chunk, offset=start))
    exp = expected_for(chunk)
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(f"interpreter failed on chunk {chunk_idx}:")
        print(ri.stderr.decode())
        sys.exit(1)
    out = ri.stdout
    if out == exp + b"0\n":
        out = exp
    if out != exp:
        print(f"interpreter mismatch on chunk {chunk_idx} (cases {start}..{start + len(chunk) - 1}):")
        print("interp:", out[:2000])
        print("expected:", exp[:2000])
        sys.exit(1)
    interp_all += out

exp_all = expected_for(CASES)
full_src = tmp / "full.anl"
full_src.write_text(make_program(CASES))
exe = tmp / "setops"
rb = subprocess.run([str(ANLANG), "build", str(full_src), "-o", str(exe)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print("native build failed:")
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=env)
if rn.returncode != 0:
    print("native run failed:")
    print(rn.stderr.decode())
    sys.exit(1)
if interp_all != exp_all:
    print("combined interpreter output mismatch")
    sys.exit(1)
if rn.stdout != exp_all:
    print("native output mismatch:")
    print(rn.stdout[:2000])
    print("expected:", exp_all[:2000])
    print(rn.stderr.decode())
    sys.exit(1)
print("set ops smoke ok")
