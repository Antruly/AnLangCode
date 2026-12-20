#!/usr/bin/env python3
"""Verify std.set to_vec, difference_new and is_empty on interpreter and native backends."""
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
    (set(), set()),
    ({1}, {2}),
    ({1, 2, 3}, {2, 3, 4}),
    ({0, 4294967295, 4294967295 // 2}, {4294967295, 12345}),
    (set(), {1, 2, 3}),
    ({1, 2, 3}, set()),
]

LARGE_A = set([0, 1, 4294967295, 4294967295 // 2] +
              [((i * 2654435761 + 17) & 0xFFFFFFFF) for i in range(140)])
LARGE_B = set(sorted(LARGE_A)[:10]) | {123, 456, 789, 424242}
FIXED_CASES.append((LARGE_A, LARGE_B))
assert len(LARGE_A) >= 100

rng = random.Random(20261226)
RANDOM_CASES = []
for i in range(200):
    mode = i % 7
    if mode == 0:
        sa = set(rng.sample(range(256), rng.randint(0, 12)))
        sb = set(rng.sample(range(256), rng.randint(0, 12)))
    elif mode == 1:
        sa = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 12))}
        sb = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 12))}
    elif mode == 2:
        sa = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(1, 12))}
        common = set(rng.sample(sorted(sa), rng.randint(0, len(sa))))
        sb = set(common)
        for _ in range(rng.randint(0, 8)):
            sb.add(rng.randrange(0, 1 << 32))
    elif mode == 3:
        pool = [0, 1, 2, 255, 256, 65535, 65536, 2147483647,
                2147483648, 4294967294, 4294967295]
        sa = set(rng.sample(pool, rng.randint(0, min(len(pool), 9))))
        sb = set(rng.sample(pool, rng.randint(0, min(len(pool), 9))))
    elif mode == 4:
        sa = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 12))}
        sb = set(sa)
    elif mode == 5:
        if i % 2 == 0:
            sa = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 12))}
            sb = set()
        else:
            sa = set()
            sb = set(rng.sample(range(128), rng.randint(0, 12)))
    else:
        sa = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 14))}
        sb = {rng.randrange(0, 1 << 32) for _ in range(rng.randint(0, 14))}
        if rng.random() < 0.5:
            sb |= set(rng.sample(sorted(sa), rng.randint(0, len(sa))))
    RANDOM_CASES.append((sa, sb))

CASES = FIXED_CASES + RANDOM_CASES


class Emitter:
    def __init__(self):
        self.src = []
        self.exp = []

    def add(self, lines):
        self.src.extend(lines)

    def line(self, code, expected):
        self.src.append(code)
        self.exp.append(str(expected))

    def build_set(self, var, elems, cap):
        elems = sorted(elems)
        self.add([f"(let {var} (call new (const u64 {cap})))",
                  f"(let {var}r (const bool false))"])
        for x in elems:
            self.add([f"(set {var}r (call add {var} (const u32 {x})))"])
        self.add([f"(drop {var}r)"])

    def check_contains_all(self, setvar, tag, elems, negate=False):
        elems = sorted(elems)
        if not elems:
            return
        acc = f"ok{tag}"
        self.add([f"(let {acc} (const bool true))"])
        for x in elems:
            expr = f"(call contains {setvar} (const u32 {x}))"
            if negate:
                expr = f"(not {expr})"
            self.add([f"(set {acc} (and {acc} {expr}))"])
        self.line(f"(call println_bool {acc})", "true")

    def dump_sorted_vec(self, vecvar, tag, elems):
        elems = sorted(elems)
        self.add([f"(call vsort {vecvar})"])
        self.line(f"(call println_u64 (call vlen {vecvar}))", len(elems))
        self.add([f"(let k{tag} (const u64 0))",
                  f"(while (lt k{tag} (call vlen {vecvar})) (do",
                  f"(call println_u32 (call vget {vecvar} k{tag} (const u32 0)))",
                  f"(set k{tag} (add k{tag} (const u64 1)))))"])
        for x in elems:
            self.exp.append(str(x))

    def to_vec_check(self, setvar, tag, elems):
        elems = sorted(elems)
        empty = "true" if len(elems) == 0 else "false"
        self.line(f"(call println_bool (call is_empty {setvar}))", empty)
        self.add([f"(let v{tag} (call to_vec {setvar}))"])
        self.dump_sorted_vec(f"v{tag}", tag, elems)
        self.line(f"(call println_bool (call is_empty {setvar}))", empty)
        self.line(f"(call println_u64 (call len {setvar}))", len(elems))
        self.check_contains_all(setvar, f"tv{tag}", elems)
        self.add([f"(call vfree v{tag})"])

    def diff_check(self, avar, bvar, tag, expected_elems, absent_elems,
                   check_absent=True):
        expected_elems = sorted(expected_elems)
        absent_elems = sorted(set(absent_elems) - set(expected_elems))
        self.add([f"(let d{tag} (call difference_new {avar} {bvar}))"])
        self.line(f"(call println_u64 (call len d{tag}))", len(expected_elems))
        self.line(f"(call println_bool (call is_empty d{tag}))",
                  "true" if len(expected_elems) == 0 else "false")
        if expected_elems:
            self.check_contains_all(f"d{tag}", f"dp{tag}", expected_elems)
            if check_absent and absent_elems:
                self.check_contains_all(f"d{tag}", f"dn{tag}", absent_elems,
                                        negate=True)
        self.add([f"(call free d{tag})"])

    def set_state(self, setvar, tag, elems):
        elems = sorted(elems)
        self.line(f"(call println_u64 (call len {setvar}))", len(elems))
        self.line(f"(call println_bool (call is_empty {setvar}))",
                  "true" if len(elems) == 0 else "false")
        self.check_contains_all(setvar, f"st{tag}", elems)

    def emit_case(self, idx, sa, sb):
        a, b, e = f"a{idx}", f"b{idx}", f"e{idx}"
        self.build_set(a, sa, max(4, len(sa)))
        self.build_set(b, sb, max(4, len(sb)))
        self.build_set(e, set(), 4)

        # to_vec / is_empty on a, b and the empty set
        self.to_vec_check(a, f"a{idx}", sa)
        self.to_vec_check(b, f"b{idx}", sb)
        self.to_vec_check(e, f"e{idx}", set())

        # difference_new: a \ b, a \ a, a \ empty, a \ copy(a), empty \ b
        self.diff_check(a, b, f"ab{idx}", sa - sb, sb)
        self.diff_check(a, a, f"aa{idx}", set(), sa, check_absent=False)
        self.add([f"(let cp{idx} (call difference_new {a} {e}))"])
        self.line(f"(call println_u64 (call len cp{idx}))", len(sa))
        self.line(f"(call println_bool (call is_empty cp{idx}))",
                  "true" if len(sa) == 0 else "false")
        if sa:
            self.check_contains_all(f"cp{idx}", f"cp{idx}t", sa)
        self.diff_check(a, f"cp{idx}", f"ac{idx}", set(), sa,
                        check_absent=False)
        self.add([f"(call free cp{idx})"])
        self.diff_check(e, b, f"eb{idx}", set(), sb, check_absent=False)

        # a and b unchanged by every difference_new call above
        self.set_state(a, f"a{idx}", sa)
        self.set_state(b, f"b{idx}", sb)

        self.add([f"(call free {a})", f"(call free {b})", f"(call free {e})"])


def fn_lines(name, params, body_em, ret="unit"):
    if params:
        sig = f"  (fn {name} (params {params}) (ret {ret}) (effects io alloc)"
    else:
        sig = f"  (fn {name} (params) (ret {ret}) (effects io alloc)"
    lines = [sig]
    lines.extend("    " + line for line in body_em.src)
    if ret == "unit":
        lines.append("    (return (const unit)))")
    return lines


def emit_large_fns(idx, sa, sb):
    """Split a large-table case across helper functions to stay under compiler limits."""
    a, b, e = f"a{idx}", f"b{idx}", f"e{idx}"
    err = set()

    e1 = Emitter()
    e1.to_vec_check(a, f"a{idx}", sa)
    e1.to_vec_check(b, f"b{idx}", sb)
    e1.to_vec_check(e, f"e{idx}", err)

    e2 = Emitter()
    e2.diff_check(a, b, f"ab{idx}", sa - sb, sb)

    e3 = Emitter()
    e3.diff_check(a, a, f"aa{idx}", err, sa, check_absent=False)
    e3.add([f"(let cp{idx} (call difference_new {a} {e}))"])
    e3.line(f"(call println_u64 (call len cp{idx}))", len(sa))
    e3.line(f"(call println_bool (call is_empty cp{idx}))",
            "true" if len(sa) == 0 else "false")
    if sa:
        e3.check_contains_all(f"cp{idx}", f"cp{idx}t", sa)
    e3.diff_check(a, f"cp{idx}", f"ac{idx}", err, sa, check_absent=False)
    e3.add([f"(call free cp{idx})"])
    e3.diff_check(e, b, f"eb{idx}", err, sb, check_absent=False)

    e4 = Emitter()
    e4.set_state(a, f"a{idx}", sa)
    e4.set_state(b, f"b{idx}", sb)

    defs = []
    defs.extend(fn_lines(f"lt{idx}", f"({a} i64) ({b} i64) ({e} i64)", e1))
    defs.extend(fn_lines(f"ld{idx}", f"({a} i64) ({b} i64)", e2))
    defs.extend(fn_lines(f"le{idx}", f"({a} i64) ({b} i64) ({e} i64)", e3))
    defs.extend(fn_lines(f"ls{idx}", f"({a} i64) ({b} i64)", e4))

    wrapper = Emitter()
    wrapper.build_set(a, sa, max(4, len(sa)))
    wrapper.build_set(b, sb, max(4, len(sb)))
    wrapper.build_set(e, err, 4)
    wrapper.add([f"(call lt{idx} {a} {b} {e})",
                 f"(call ld{idx} {a} {b})",
                 f"(call le{idx} {a} {b} {e})",
                 f"(call ls{idx} {a} {b})",
                 f"(call free {a})", f"(call free {b})", f"(call free {e})"])
    defs.extend(fn_lines(f"lg{idx}", "", wrapper))
    exp = e1.exp + e2.exp + e3.exp + e4.exp
    return defs, exp, f"lg{idx}"


def make_program(cases, offset=0):
    header = [
        "(anl 1 (module sethelperstest)",
        f'  (import "{ROOT}/lib/std/set.anl" (only new add contains len free '
        "to_vec difference_new is_empty))",
        f'  (import "{ROOT}/lib/std/vec.anl" (only (len vlen) (get_or vget) '
        "(sort vsort) (free vfree)))",
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))',
    ]
    fns = []
    expected = []
    main_calls = []
    group_no = 0
    pending = []

    def flush_pending():
        nonlocal group_no
        if not pending:
            return
        em = Emitter()
        for cidx, csa, csb in pending:
            em.emit_case(cidx, csa, csb)
        name = f"g{offset + group_no}"
        group_no += 1
        fns.extend(fn_lines(name, "", em))
        expected.extend(em.exp)
        main_calls.append(name)
        pending.clear()

    for j, (sa, sb) in enumerate(cases):
        idx = offset + j
        if len(sa) >= 100 or len(sb) >= 100:
            flush_pending()
            defs, exp, name = emit_large_fns(idx, sa, sb)
            fns.extend(defs)
            expected.extend(exp)
            main_calls.append(name)
        else:
            pending.append((idx, sa, sb))
            if len(pending) == 2:
                flush_pending()
    flush_pending()

    footer = ["  (fn main (params) (ret u32) (effects io alloc)"]
    for name in main_calls:
        footer.append(f"    (call {name})")
    footer.append("    (return (const u32 0))))")
    src = "\n".join(header + fns + footer) + "\n"
    exp_bytes = ("\n".join(expected) + "\n").encode() if expected else b""
    return src, exp_bytes


tmp = Path(tempfile.mkdtemp(prefix="anlsethelpers-"))
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"


def first_diff(a, b):
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            lo = max(0, i - 80)
            return (f"offset {i}: got {a[lo:i + 120]!r}\n"
                    f"           expected {b[lo:i + 120]!r}")
    return f"length differs: got {len(a)}, expected {len(b)}"


CHUNK = 16
interp_all = b""
for chunk_idx, start in enumerate(range(0, len(CASES), CHUNK)):
    chunk = CASES[start:start + CHUNK]
    src_text, exp = make_program(chunk, offset=start)
    src = tmp / f"chunk{chunk_idx}.anl"
    src.write_text(src_text)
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
        print(f"interpreter mismatch on chunk {chunk_idx} "
              f"(cases {start}..{start + len(chunk) - 1}):")
        print(first_diff(out, exp))
        sys.exit(1)
    interp_all += out

full_src_text, exp_all = make_program(CASES)
full_src = tmp / "full.anl"
full_src.write_text(full_src_text)
exe = tmp / "sethelpers"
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
    print("combined interpreter output mismatch:")
    print(first_diff(interp_all, exp_all))
    sys.exit(1)
if rn.stdout != exp_all:
    print("native output mismatch:")
    print(first_diff(rn.stdout, exp_all))
    print(rn.stderr.decode())
    sys.exit(1)
print("set helpers smoke ok")
