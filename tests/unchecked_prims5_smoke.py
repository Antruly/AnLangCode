#!/usr/bin/env python3
"""Verify unchecked str/vec/bytes hot-path primitives on interpreter and
native backends (baseline/native), with type/effect diagnostics and objdump
evidence for branch-free loads/stores."""
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
TMP = Path(tempfile.mkdtemp(prefix="anluncheckedprims5-"))
U32_MAX = (1 << 32) - 1
U64_MAX = (1 << 64) - 1


def anl_lit(data):
    out = ['"']
    for b in data:
        if b == 34:
            out.append('\\"')
        elif b == 92:
            out.append("\\\\")
        elif b == 10:
            out.append("\\n")
        elif b == 13:
            out.append("\\r")
        elif b == 9:
            out.append("\\t")
        elif b < 0x20 or b == 0x7F:
            out.append("\\u{%x}" % b)
        else:
            out.append(chr(b))
    out.append('"')
    return "".join(out)


def fail(msg, extra=b""):
    print(msg)
    if extra:
        sys.stdout.buffer.write(extra)
        if not extra.endswith(b"\n"):
            print()
    sys.exit(1)


def run_interp(path):
    ri = subprocess.run([str(ANLANG), "run", str(path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        fail(f"{path.name}: interpreter failed rc={ri.returncode}",
             ri.stderr + ri.stdout)
    out = ri.stdout
    if out.endswith(b"0\n"):
        out = out[:-2]
    return out


def build_and_run(path, name, cpu):
    exe = TMP / f"{name}_{cpu}.bin"
    rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                         "--cpu", cpu],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rb.returncode != 0:
        fail(f"{name}: {cpu} build failed rc={rb.returncode}",
             rb.stderr + rb.stdout)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        fail(f"{name}: {cpu} run failed rc={rn.returncode}", rn.stderr)
    return rn.stdout, exe


def run_all(name, source, expected):
    path = TMP / (name + ".anl")
    path.write_bytes(source.encode("latin-1"))
    interp = run_interp(path)
    if interp != expected:
        fail(f"{name}: interpreter output mismatch",
             b"got:\n" + interp[:4000] + b"\nexpected:\n" + expected[:4000])
    for cpu in ("baseline", "native"):
        out, _ = build_and_run(path, name, cpu)
        if out != expected:
            fail(f"{name}: {cpu} output mismatch",
                 b"got:\n" + out[:4000] + b"\nexpected:\n" + expected[:4000])
        if out != interp:
            fail(f"{name}: interpreter/{cpu} outputs differ")


def add_str_load(cases, exp, data, off, kind):
    lit = anl_lit(data)
    widths = {"u64": 8, "u32": 4, "u16": 2, "byte": 1}
    ops = {
        "u64": "str.load_u64_le_unchecked",
        "u32": "str.load_u32_le_unchecked",
        "u16": "str.load_u16_le_unchecked",
        "byte": "str.byte_at_unchecked",
    }
    w = widths[kind]
    if off + w > len(data):
        raise AssertionError("invalid str load case")
    val = int.from_bytes(data[off:off + w], "little")
    printer = "println_u64" if kind == "u64" else "println_u32"
    lines = [f'    (call {printer} ({ops[kind]} {lit} (const u64 {off})))']
    exp.append(str(val).encode() + b"\n")
    cases.append(lines)


def add_str_slice(cases, exp, data, start, end):
    lit = anl_lit(data)
    lines = [
        f'    (call println_string (str.slice_unchecked {lit} '
        f'(const u64 {start}) (const u64 {end})))'
    ]
    exp.append(bytes(data[start:end]) + b"\n")
    cases.append(lines)


def add_vec_case(cases, exp, idx, cap0, seed, extra, ops, set_idx, set_val):
    v = f"v{idx}"
    lines = [f'    (let {v} (vec.new_u32 (const u64 {cap0})))']
    seed_lets = []
    model = list(seed)
    for j, val in enumerate(seed):
        name = f"p{idx}_{j}"
        seed_lets.append(name)
        lines.append(f'    (let {name} (vec.push_u32 {v} (const u32 {val})))')
    total_append = 0
    for op in ops:
        if op[0] == "a":
            total_append += 1
        elif op[0] == "a4":
            total_append += 4
        elif op[0] == "a5":
            total_append += 5
    lines.append(
        f'    (call println_bool (vec.reserve_u32 {v} '
        f'(add (vec.len_u32 {v}) (const u64 {total_append + extra}))))')
    exp.append(b"true\n")
    for op in ops:
        kind = op[0]
        vals = list(op[1:])
        if kind == "a":
            lines.append(
                f'    (call println_bool (vec.append_u32_unchecked {v} '
                f'(const u32 {vals[0]})))')
            model.append(vals[0] & U32_MAX)
        elif kind == "a4":
            lines.append(
                f'    (call println_bool (vec.append_u32_4_unchecked {v} '
                f'(const u32 {vals[0]}) (const u32 {vals[1]}) '
                f'(const u32 {vals[2]}) (const u32 {vals[3]})))')
            model.extend(x & U32_MAX for x in vals)
        elif kind == "a5":
            lines.append(
                f'    (call println_bool (vec.append_u32_5_unchecked {v} '
                f'(const u32 {vals[0]}) (const u32 {vals[1]}) '
                f'(const u32 {vals[2]}) (const u32 {vals[3]}) '
                f'(const u32 {vals[4]})))')
            model.extend(x & U32_MAX for x in vals)
        else:
            raise AssertionError(kind)
        exp.append(b"true\n")
    if set_idx is not None:
        if not (0 <= set_idx < len(model)):
            raise AssertionError("invalid vec set index")
        model[set_idx] = set_val & U32_MAX
        lines.append(
            f'    (call println_bool (vec.set_u32_unchecked {v} '
            f'(const u64 {set_idx}) (const u32 {set_val})))')
        exp.append(b"true\n")
    for i, val in enumerate(model):
        lines.append(
            f'    (call println_u32 (vec.get_u32_unchecked {v} (const u64 {i})))')
        exp.append(str(val).encode() + b"\n")
    lines.append(f'    (call println_u64 (vec.len_u32 {v}))')
    exp.append(str(len(model)).encode() + b"\n")
    lines.append(f'    (vec.free_u32 {v})')
    for name in seed_lets:
        lines.append(f'    (drop {name})')
    cases.append(lines)


def add_bytes_case(cases, exp, idx, cap0, data, ops):
    h = f"h{idx}"
    a = f"a{idx}"
    model = bytearray(data)
    lines = [
        f'    (let {h} (bytes.new (const u64 {cap0})))',
        f'    (let {a} (bytes.append_str {h} {anl_lit(bytes(data))}))',
    ]
    for op in ops:
        kind = op[0]
        if kind == "load":
            off = op[1]
            if off + 8 > len(model):
                raise AssertionError("invalid bytes load case")
            val = int.from_bytes(model[off:off + 8], "little")
            lines.append(
                f'    (call println_u64 (bytes.load_u64_le_unchecked {h} '
                f'(const u64 {off})))')
            exp.append(str(val).encode() + b"\n")
        elif kind == "store":
            off, val, show = op[1], op[2], op[3]
            if off + 8 > len(model):
                raise AssertionError("invalid bytes store case")
            model[off:off + 8] = (val & U64_MAX).to_bytes(8, "little")
            lines.append(
                f'    (call println_bool (bytes.store_u64_le_unchecked {h} '
                f'(const u64 {off}) (const u64 {val & U64_MAX})))')
            exp.append(b"true\n")
            if show:
                lines.append(
                    f'    (call println_u64 (bytes.load_u64_le_unchecked {h} '
                    f'(const u64 {off})))')
                exp.append(str(val & U64_MAX).encode() + b"\n")
        elif kind == "copy_within":
            dst, src, n, show = op[1], op[2], op[3], op[4]
            if dst + n > len(model) or src + n > len(model):
                raise AssertionError("invalid copy_within case")
            model[dst:dst + n] = bytes(model[src:src + n])
            lines.append(
                f'    (call println_bool (bytes.copy_within_unchecked {h} '
                f'(const u64 {dst}) (const u64 {src}) (const u64 {n})))')
            exp.append(b"true\n")
            if show:
                lines.append(f'    (call println_string (bytes.to_string {h}))')
                exp.append(bytes(model) + b"\n")
        elif kind == "copy_from_str":
            dst, start, n, sdata, show = op[1], op[2], op[3], op[4], op[5]
            if dst + n > len(model) or start + n > len(sdata):
                raise AssertionError("invalid copy_from_str case")
            model[dst:dst + n] = bytes(sdata[start:start + n])
            lines.append(
                f'    (call println_bool (bytes.copy_from_str_unchecked {h} '
                f'(const u64 {dst}) {anl_lit(bytes(sdata))} '
                f'(const u64 {start}) (const u64 {n})))')
            exp.append(b"true\n")
            if show:
                lines.append(f'    (call println_string (bytes.to_string {h}))')
                exp.append(bytes(model) + b"\n")
        elif kind == "slice":
            off, n = op[1], op[2]
            if off + n > len(model):
                raise AssertionError("invalid bytes slice case")
            lines.append(
                f'    (call println_string (bytes.slice_to_string_unchecked {h} '
                f'(const u64 {off}) (const u64 {n})))')
            exp.append(bytes(model[off:off + n]) + b"\n")
        elif kind == "dump":
            lines.append(f'    (call println_string (bytes.to_string {h}))')
            exp.append(bytes(model) + b"\n")
        else:
            raise AssertionError(kind)
    lines.append(f'    (bytes.free {h})')
    lines.append(f'    (drop {a})')
    cases.append(lines)


def build_source():
    rng = random.Random(0x5A17C0DE)
    cases = []
    exp = []

    # --- str.* unchecked loads, byte reads and zero-copy slices ---
    str_data = [
        b"",
        b"A",
        b"AB",
        b"ABCD",
        b"ABCDEFGH",
        b"0123456789ABCDEF",
        b"abcdefghijklmnopq",
        bytes(range(32, 64)),
        b'Quote"Slash\\NL\nTab\t' + bytes(range(35, 75)),
    ]
    for data in str_data:
        n = len(data)
        if n >= 8:
            offs = sorted({0, n - 8, 1 if n >= 9 else 0, rng.randrange(0, n - 7)})
            for off in offs:
                add_str_load(cases, exp, data, off, "u64")
        if n >= 4:
            offs = sorted({0, n - 4, 1 if n >= 5 else 0, rng.randrange(0, n - 3)})
            for off in offs:
                add_str_load(cases, exp, data, off, "u32")
        if n >= 2:
            offs = sorted({0, n - 2, 1 if n >= 3 else 0, rng.randrange(0, n - 1)})
            for off in offs:
                add_str_load(cases, exp, data, off, "u16")
        if n >= 1:
            offs = sorted({0, n - 1, rng.randrange(0, n)})
            for off in offs:
                add_str_load(cases, exp, data, off, "byte")
        starts_ends = [(0, 0), (0, n), (n, n)]
        if n >= 1:
            starts_ends.extend([(1, n), (0, n - 1), (n - 1, n)])
        if n >= 2:
            s0 = rng.randrange(0, n + 1)
            e0 = rng.randrange(s0, n + 1)
            starts_ends.append((s0, e0))
        for start, end in starts_ends:
            add_str_slice(cases, exp, data, start, end)

    # --- vec.* unchecked reads/writes/appends after reserve ---
    add_vec_case(cases, exp, 0, 1, [], 2,
                 [("a4", 1, 2, 3, 4), ("a5", 5, 6, 7, 8, 9), ("a", 10)],
                 3, 99)
    add_vec_case(cases, exp, 1, 2, [7], 1,
                 [("a4", 0xFFFFFFFF, 0x80000000, 0, 0x01020304),
                  ("a", 0xA5A5A5A5), ("a5", 1, 2, 3, 4, 5)],
                 0, 0x12345678)
    add_vec_case(cases, exp, 2, 1, [11, 22, 33], 0,
                 [("a4", 0x01020304, 0x05060708, 0x090A0B0C, 0x0D0E0F10)],
                 4, 0xDEADBEEF)
    add_vec_case(cases, exp, 3, 4, [1, 2], 3,
                 [("a5", 0x11111111, 0x22222222, 0x33333333, 0x44444444, 0x55555555),
                  ("a", 0)],
                 2, U32_MAX)
    interesting = [0, 1, 2, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFE, 0xFFFFFFFF]
    for t in range(10):
        seed_len = rng.randrange(0, 5)
        seed = [rng.choice(interesting) if rng.randrange(2) else rng.getrandbits(32)
                for _ in range(seed_len)]
        ops = []
        for _ in range(rng.randrange(1, 5)):
            k = rng.choice(["a", "a4", "a5"])
            if k == "a":
                ops.append(("a", rng.choice(interesting) if rng.randrange(2)
                            else rng.getrandbits(32)))
            elif k == "a4":
                ops.append(("a4",) + tuple(
                    rng.choice(interesting) if rng.randrange(2)
                    else rng.getrandbits(32) for _ in range(4)))
            else:
                ops.append(("a5",) + tuple(
                    rng.choice(interesting) if rng.randrange(2)
                    else rng.getrandbits(32) for _ in range(5)))
        final_len = len(seed) + sum(1 if op[0] == "a" else (4 if op[0] == "a4" else 5)
                                    for op in ops)
        set_idx = rng.randrange(0, final_len) if final_len else None
        set_val = rng.getrandbits(32) if set_idx is not None else 0
        add_vec_case(cases, exp, 4 + t, rng.randrange(1, 5), seed,
                     rng.randrange(0, 4), ops, set_idx, set_val)

    # --- bytes.* unchecked copies, loads and stores ---
    byte_lens = [0, 1, 2, 3, 4, 7, 8, 9, 15, 16, 17, 31, 32, 33, 64]
    interesting64 = [0, 1, 0x0102030405060708, 0x7FFFFFFFFFFFFFFF,
                     0x8000000000000000, U64_MAX]
    for li, n in enumerate(byte_lens):
        data = bytes(rng.randrange(0, 256) for _ in range(n))
        ops = []
        if n >= 8:
            offs = sorted({0, n - 8, 1 if n >= 9 else 0})
            for off in offs:
                ops.append(("load", off))
            st_off = rng.choice([0, n - 8, 1 if n >= 9 else 0])
            ops.append(("store", st_off,
                        interesting64[(li + 1) % len(interesting64)], True))
            ops.append(("load", st_off))
        if n >= 1:
            ops.append(("slice", 0, min(n, 3)))
            ops.append(("slice", n - 1, 1))
        if n >= 2:
            ops.append(("slice", 1, n - 1))
        ops.append(("dump",))
        add_bytes_case(cases, exp, len(cases), rng.randrange(1, 5), data, ops)

    # Overlapping / non-overlapping copy_within_unchecked sequences.
    base = b"0123456789abcdef"
    copy_ops = [
        [("copy_within", 1, 0, 15, True), ("copy_within", 0, 1, 15, True)],
        [("copy_within", 5, 5, 11, True), ("copy_within", 0, 0, 16, True)],
        [("copy_within", 16, 0, 0, True), ("copy_within", 0, 16, 0, True)],
        [("copy_within", 3, 8, 8, True), ("copy_within", 8, 3, 8, True)],
        [("copy_within", 0, 4, 12, True), ("copy_within", 4, 0, 12, True)],
    ]
    for ops in copy_ops:
        add_bytes_case(cases, exp, len(cases), 1, base, ops)

    # copy_from_str_unchecked: full, middle, tail, zero-length and overlap-free.
    str_src = b"XYZW"
    cfs_ops = [
        [("copy_from_str", 3, 1, 2, str_src, True), ("dump",)],
        [("copy_from_str", 0, 0, 4, str_src, True), ("dump",)],
        [("copy_from_str", 6, 0, 4, str_src, True), ("dump",)],
        [("copy_from_str", 10, 0, 0, str_src, True), ("dump",)],
        [("copy_from_str", 0, 4, 0, str_src, True), ("dump",)],
    ]
    for ops in cfs_ops:
        add_bytes_case(cases, exp, len(cases), 2, b"abcdefghij", ops)

    # Random mixed bytes sequences on valid ranges.
    for t in range(20):
        n = rng.choice([1, 2, 4, 7, 8, 9, 15, 16, 17, 31, 32, 33])
        data = bytes(rng.randrange(0, 256) for _ in range(n))
        model = bytearray(data)
        ops = []
        for _ in range(rng.randrange(2, 5)):
            choices = ["copy_within", "dump", "slice"]
            if len(model) >= 8:
                choices.extend(["load", "store"])
            kind = rng.choice(choices)
            if kind == "copy_within":
                dst = rng.randrange(0, n + 1)
                src = rng.randrange(0, n + 1)
                limit = min(n - dst, n - src)
                cnt = rng.randrange(0, limit + 1)
                ops.append(("copy_within", dst, src, cnt, rng.randrange(4) == 0))
            elif kind == "load":
                off = rng.randrange(0, len(model) - 7)
                ops.append(("load", off))
            elif kind == "store":
                off = rng.randrange(0, len(model) - 7)
                ops.append(("store", off, rng.getrandbits(64), rng.randrange(2) == 0))
            elif kind == "slice":
                off = rng.randrange(0, n + 1)
                cnt = rng.randrange(0, n - off + 1)
                ops.append(("slice", off, cnt))
            else:
                ops.append(("dump",))
        if rng.randrange(2):
            slen = rng.randrange(1, 8)
            sdata = bytes(rng.randrange(0, 256) for _ in range(slen))
            cnt = rng.randrange(0, min(slen, n) + 1)
            dst = rng.randrange(0, n - cnt + 1)
            start = rng.randrange(0, slen - cnt + 1)
            ops.append(("copy_from_str", dst, start, cnt, sdata,
                        rng.randrange(2) == 0))
        add_bytes_case(cases, exp, len(cases), rng.randrange(1, 5), data, ops)

    chunks = []
    cur = []
    lets = 0
    ncases = 0
    lines_count = 0
    for case in cases:
        nlet = sum(1 for ln in case if ln.startswith('    (let '))
        if cur and (lets + nlet > 10 or ncases >= 6 or
                    lines_count + len(case) > 36):
            chunks.append(cur)
            cur = []
            lets = 0
            ncases = 0
            lines_count = 0
        cur.extend(case)
        lets += nlet
        ncases += 1
        lines_count += len(case)
    if cur:
        chunks.append(cur)

    lines = [
        '(anl 1 (module uncheckedprims5)',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    for k, chunk in enumerate(chunks):
        lines.append(f'  (fn case{k} (params) (ret unit) (effects io alloc)')
        lines.extend(chunk)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for k in range(len(chunks)):
        lines.append(f'    (call case{k})')
    lines.append('    (return (const u32 0))))')
    return "\n".join(lines) + "\n", b"".join(exp)


def check_negative():
    cases = [
        ("neg_str_load_u64_type", '''(anl 1 (module negs5a)
  (fn main (params) (ret u32) (effects alloc)
    (let r (str.load_u64_le_unchecked "abcd" (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_str_load_u16_return_type", '''(anl 1 (module negs5b)
  (fn main (params) (ret u32) (effects alloc)
    (let r (str.load_u16_le_unchecked "abcd" (const u64 0)))
    (let q (add r (const u64 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_str_slice_bound_type", '''(anl 1 (module negs5c)
  (fn main (params) (ret u32) (effects alloc)
    (let s (str.slice_unchecked "abcd" (const u32 0) (const u64 2)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_vec_get_type", '''(anl 1 (module negv5a)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 1)))
    (let r (vec.get_u32_unchecked h (const u32 0)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_vec_set_value_type", '''(anl 1 (module negv5b)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 1)))
    (let r (vec.set_u32_unchecked h (const u64 0) (const u64 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_vec_append4_value_type", '''(anl 1 (module negv5c)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 8)))
    (let r (vec.append_u32_4_unchecked h (const u64 1) (const u32 2) (const u32 3) (const u32 4)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_copy_from_str_len_type", '''(anl 1 (module negb5a)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let r (bytes.copy_from_str_unchecked h (const u64 0) "ab" (const u64 0) (const u32 2)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_store64_value_type", '''(anl 1 (module negb5b)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 8)))
    (let r (bytes.store_u64_le_unchecked h (const u64 0) (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_bytes_slice_len_type", '''(anl 1 (module negb5c)
  (fn main (params) (ret u32) (effects alloc)
    (let h (bytes.new (const u64 4)))
    (let s (bytes.slice_to_string_unchecked h (const u64 0) (const u32 1)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_str_effect", '''(anl 1 (module nege5a)
  (fn main (params) (ret u32) (effects)
    (let r (str.load_u64_le_unchecked "abcd" (const u64 0)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_vec_effect", '''(anl 1 (module nege5b)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (vec.get_u32_unchecked h (const u64 0)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_bytes_effect", '''(anl 1 (module nege5c)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (bytes.load_u64_le_unchecked h (const u64 0)))
    (return (const u32 0))))
''', b"effect"),
        ("neg_if_branch_effect", '''(anl 1 (module nege5d)
  (fn main (params) (ret u32) (effects)
    (let h (const i64 0))
    (let r (if (eq (const u32 1) (const u32 1))
               (vec.get_u32_unchecked h (const u64 0))
               (vec.get_u32_unchecked h (const u64 0))))
    (return (const u32 0))))
''', b"effect"),
    ]
    for name, source, needle in cases:
        path = TMP / (name + ".anl")
        path.write_bytes(source.encode("latin-1"))
        r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        diag = r.stdout + r.stderr
        if r.returncode == 0 or needle.lower() not in diag.lower():
            fail(f"{name}: expected check failure containing {needle!r}", diag)


IF_STR_DATA = b"0123456789abcdefghijklmnopqrstuvwxyzABCD"


def if_lowering_source():
    s = anl_lit(IF_STR_DATA)
    return f'''(anl 1 (module uncheckediflower)
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn if_str_loads (params (s string) (i u64) (j u64) (sel bool)) (ret u64) (effects alloc)
    (let a (if sel
             (str.load_u64_le_unchecked s i)
             (str.load_u64_le_unchecked s j)))
    (let b (if sel
             (cast wrap u64 (str.load_u32_le_unchecked s (add i (const u64 2))))
             (cast wrap u64 (str.load_u32_le_unchecked s (add j (const u64 2))))))
    (let c (if sel
             (cast wrap u64 (str.load_u16_le_unchecked s (add i (const u64 1))))
             (cast wrap u64 (str.load_u16_le_unchecked s (add j (const u64 1))))))
    (let d (if sel
             (cast wrap u64 (str.byte_at_unchecked s i))
             (cast wrap u64 (str.byte_at_unchecked s j))))
    (return (add (add (add a b) c) d)))

  (fn if_str_slice (params (s string) (i u64) (j u64) (sel bool)) (ret string) (effects alloc)
    (return (if sel
              (str.slice_unchecked s (const u64 0) i)
              (str.slice_unchecked s (const u64 1) j))))

  (fn if_vec_get (params (h i64) (a u64) (b u64) (sel bool)) (ret u32) (effects alloc)
    (return (if sel
              (vec.get_u32_unchecked h a)
              (vec.get_u32_unchecked h b))))

  (fn if_nested (params (h i64) (sel1 bool) (sel2 bool)) (ret u32) (effects alloc)
    (return (if sel1
              (if sel2
                (vec.get_u32_unchecked h (const u64 0))
                (vec.get_u32_unchecked h (const u64 1)))
              (if sel2
                (vec.get_u32_unchecked h (const u64 2))
                (vec.get_u32_unchecked h (const u64 3))))))

  (fn if_vec_set (params (h i64) (idx u64) (val u32) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (vec.set_u32_unchecked h idx val)
              (vec.set_u32_unchecked h idx (add val (const u32 1))))))

  (fn if_vec_append (params (h i64) (a u32) (b u32) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (vec.append_u32_unchecked h a)
              (vec.append_u32_unchecked h b))))

  (fn if_vec_append4 (params (h i64) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (vec.append_u32_4_unchecked h (const u32 101) (const u32 102) (const u32 103) (const u32 104))
              (vec.append_u32_4_unchecked h (const u32 201) (const u32 202) (const u32 203) (const u32 204)))))

  (fn if_vec_append5 (params (h i64) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (vec.append_u32_5_unchecked h (const u32 1) (const u32 2) (const u32 3) (const u32 4) (const u32 5))
              (vec.append_u32_5_unchecked h (const u32 6) (const u32 7) (const u32 8) (const u32 9) (const u32 10)))))

  (fn if_stmt_vec (params (h i64) (sel bool)) (ret u32) (effects alloc)
    (let ok (const bool false))
    (if sel
      (do (set ok (vec.append_u32_unchecked h (const u32 777))))
      (do (set ok (vec.set_u32_unchecked h (const u64 0) (const u32 888)))))
    (return (if ok
              (vec.get_u32_unchecked h (sub (vec.len_u32 h) (const u64 1)))
              (const u32 0))))

  (fn if_return_vec (params (h i64) (sel bool)) (ret u32) (effects alloc)
    (if sel (do (return (vec.get_u32_unchecked h (const u64 1)))) (do))
    (return (vec.get_u32_unchecked h (const u64 2))))

  (fn loop_vec (params (h i64) (n u64)) (ret u64) (effects alloc)
    (let i (const u64 0))
    (let acc (const u64 0))
    (while (lt i n) (do
      (let v (if (eq i (const u64 1))
                (vec.get_u32_unchecked h i)
                (vec.get_u32_unchecked h (if (eq i (const u64 0)) i (sub i (const u64 1))))))
      (let ok (if (eq i (const u64 2))
                (vec.set_u32_unchecked h i (add v (const u32 100)))
                (vec.set_u32_unchecked h i v)))
      (let addv (if ok
                  (cast wrap u64 (vec.get_u32_unchecked h i))
                  (const u64 0)))
      (set acc (add acc addv))
      (set i (add i (const u64 1)))))
    (return acc))

  (fn if_bytes_load (params (h i64) (i u64) (j u64) (sel bool)) (ret u64) (effects alloc)
    (return (if sel
              (bytes.load_u64_le_unchecked h i)
              (bytes.load_u64_le_unchecked h j))))

  (fn if_bytes_store (params (h i64) (off u64) (v u64) (w u64) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (bytes.store_u64_le_unchecked h off v)
              (bytes.store_u64_le_unchecked h off w))))

  (fn if_bytes_copy_within (params (h i64) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (bytes.copy_within_unchecked h (const u64 1) (const u64 0) (const u64 7))
              (bytes.copy_within_unchecked h (const u64 0) (const u64 1) (const u64 7)))))

  (fn if_bytes_copy_from_str (params (h i64) (s string) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (bytes.copy_from_str_unchecked h (const u64 2) s (const u64 0) (const u64 4))
              (bytes.copy_from_str_unchecked h (const u64 4) s (const u64 1) (const u64 3)))))

  (fn if_bytes_slice (params (h i64) (i u64) (j u64) (sel bool)) (ret string) (effects alloc)
    (return (if sel
              (bytes.slice_to_string_unchecked h (const u64 0) i)
              (bytes.slice_to_string_unchecked h (const u64 2) j))))

  (fn if_bytes_xor (params (h i64) (sel bool)) (ret bool) (effects alloc)
    (return (if sel
              (bytes.xor_pattern_unchecked h (const u64 0) (const u64 8) "ABCD")
              (bytes.xor_pattern_unchecked h (const u64 4) (const u64 8) "XY"))))

  (fn if_simd16 (params (s string) (i u64) (j u64) (sel bool)) (ret u32) (effects alloc)
    (let v (if sel
              (simd.load_str16_unchecked s i)
              (simd.load_str16_unchecked s j)))
    (return (cast wrap u32 (simd.extract v (const u64 0)))))

  (fn if_simd32 (params (s string) (i u64) (j u64) (sel bool)) (ret u32) (effects alloc)
    (let v (if sel
              (simd.load_str32_unchecked s i)
              (simd.load_str32_unchecked s j)))
    (return (cast wrap u32 (simd.extract v (const u64 31)))))

  (fn main (params) (ret u32) (effects io alloc)
    (call println_u64 (call if_str_loads {s} (const u64 0) (const u64 8) (const bool true)))
    (call println_u64 (call if_str_loads {s} (const u64 0) (const u64 8) (const bool false)))
    (call println_string (call if_str_slice {s} (const u64 4) (const u64 9) (const bool true)))
    (call println_string (call if_str_slice {s} (const u64 4) (const u64 9) (const bool false)))

    (let v (vec.new_u32 (const u64 64)))
    (let p0 (vec.push_u32 v (const u32 10)))
    (let p1 (vec.push_u32 v (const u32 20)))
    (let p2 (vec.push_u32 v (const u32 30)))
    (let p3 (vec.push_u32 v (const u32 40)))
    (let p4 (vec.push_u32 v (const u32 50)))
    (call println_u32 (call if_vec_get v (const u64 1) (const u64 3) (const bool true)))
    (call println_u32 (call if_vec_get v (const u64 1) (const u64 3) (const bool false)))
    (call println_u32 (call if_nested v (const bool true) (const bool true)))
    (call println_u32 (call if_nested v (const bool true) (const bool false)))
    (call println_u32 (call if_nested v (const bool false) (const bool true)))
    (call println_u32 (call if_nested v (const bool false) (const bool false)))
    (call println_bool (call if_vec_set v (const u64 0) (const u32 999) (const bool false)))
    (call println_u32 (vec.get_u32_unchecked v (const u64 0)))
    (call println_bool (call if_vec_append v (const u32 60) (const u32 70) (const bool true)))
    (call println_bool (call if_vec_append4 v (const bool false)))
    (call println_bool (call if_vec_append5 v (const bool true)))
    (call println_u64 (vec.len_u32 v))
    (let vi (const u64 0))
    (while (lt vi (vec.len_u32 v)) (do
      (call println_u32 (vec.get_u32_unchecked v vi))
      (set vi (add vi (const u64 1)))))
    (vec.free_u32 v)

    (let vs (vec.new_u32 (const u64 8)))
    (let s0 (vec.push_u32 vs (const u32 5)))
    (let s1 (vec.push_u32 vs (const u32 6)))
    (call println_u32 (call if_stmt_vec vs (const bool true)))
    (call println_u32 (call if_stmt_vec vs (const bool false)))
    (call println_u32 (vec.get_u32_unchecked vs (const u64 0)))
    (call println_u32 (call if_return_vec vs (const bool true)))
    (call println_u32 (call if_return_vec vs (const bool false)))
    (vec.free_u32 vs)

    (let lv (vec.new_u32 (const u64 16)))
    (let l0 (vec.push_u32 lv (const u32 1)))
    (let l1 (vec.push_u32 lv (const u32 2)))
    (let l2 (vec.push_u32 lv (const u32 3)))
    (let l3 (vec.push_u32 lv (const u32 4)))
    (let l4 (vec.push_u32 lv (const u32 5)))
    (call println_u64 (call loop_vec lv (const u64 4)))
    (call println_u32 (vec.get_u32_unchecked lv (const u64 3)))
    (let condv (if (eq (vec.get_u32_unchecked lv (const u64 2)) (const u32 102))
                (vec.get_u32_unchecked lv (const u64 1))
                (vec.get_u32_unchecked lv (const u64 0))))
    (call println_u32 condv)
    (vec.free_u32 lv)

    (let b1 (bytes.new (const u64 32)))
    (let ba1 (bytes.append_str b1 "0123456789abcdef"))
    (call println_u64 (call if_bytes_load b1 (const u64 0) (const u64 8) (const bool true)))
    (call println_u64 (call if_bytes_load b1 (const u64 0) (const u64 8) (const bool false)))
    (bytes.free b1)
    (drop ba1)

    (let b2 (bytes.new (const u64 32)))
    (let ba2 (bytes.append_str b2 "0123456789abcdef"))
    (call println_bool (call if_bytes_store b2 (const u64 0) (const u64 111) (const u64 7) (const bool false)))
    (call println_u64 (bytes.load_u64_le_unchecked b2 (const u64 0)))
    (bytes.free b2)
    (drop ba2)

    (let b3 (bytes.new (const u64 32)))
    (let ba3 (bytes.append_str b3 "0123456789abcdef"))
    (call println_bool (call if_bytes_copy_within b3 (const bool true)))
    (call println_string (bytes.to_string b3))
    (bytes.free b3)
    (drop ba3)

    (let b4 (bytes.new (const u64 32)))
    (let ba4 (bytes.append_str b4 "0123456789abcdef"))
    (call println_bool (call if_bytes_copy_from_str b4 "WXYZ" (const bool true)))
    (call println_bool (call if_bytes_copy_from_str b4 "WXYZ" (const bool false)))
    (call println_string (bytes.to_string b4))
    (bytes.free b4)
    (drop ba4)

    (let b5 (bytes.new (const u64 32)))
    (let ba5 (bytes.append_str b5 "0123456789abcdef"))
    (call println_string (call if_bytes_slice b5 (const u64 4) (const u64 3) (const bool true)))
    (call println_string (call if_bytes_slice b5 (const u64 4) (const u64 3) (const bool false)))
    (bytes.free b5)
    (drop ba5)

    (let b6 (bytes.new (const u64 32)))
    (let ba6 (bytes.append_str b6 "0123456789abcdef"))
    (call println_bool (call if_bytes_xor b6 (const bool false)))
    (call println_string (bytes.to_string b6))
    (bytes.free b6)
    (drop ba6)

    (call println_u32 (call if_simd16 {s} (const u64 0) (const u64 5) (const bool true)))
    (call println_u32 (call if_simd16 {s} (const u64 0) (const u64 5) (const bool false)))
    (call println_u32 (call if_simd32 {s} (const u64 0) (const u64 4) (const bool true)))
    (call println_u32 (call if_simd32 {s} (const u64 0) (const u64 4) (const bool false)))
    (drop p0) (drop p1) (drop p2) (drop p3) (drop p4)
    (drop s0) (drop s1) (drop l0) (drop l1) (drop l2) (drop l3) (drop l4)
    (return (const u32 0))))
'''


def if_lowering_expected():
    s = IF_STR_DATA
    out = []

    def emit(value):
        if isinstance(value, bytes):
            out.append(value + b"\n")
        elif isinstance(value, bool):
            out.append(b"true\n" if value else b"false\n")
        else:
            out.append(str(value).encode() + b"\n")

    i, j = 0, 8
    emit(int.from_bytes(s[i:i + 8], "little") +
         int.from_bytes(s[i + 2:i + 6], "little") +
         int.from_bytes(s[i + 1:i + 3], "little") + s[i])
    emit(int.from_bytes(s[j:j + 8], "little") +
         int.from_bytes(s[j + 2:j + 6], "little") +
         int.from_bytes(s[j + 1:j + 3], "little") + s[j])
    emit(s[0:4])
    emit(s[1:9])

    emit(20)
    emit(40)
    emit(10)
    emit(20)
    emit(30)
    emit(40)
    vec = [10, 20, 30, 40, 50]
    emit(True)
    vec[0] = 1000
    emit(vec[0])
    vec.append(60)
    emit(True)
    vec.extend([201, 202, 203, 204])
    emit(True)
    vec.extend([1, 2, 3, 4, 5])
    emit(True)
    emit(len(vec))
    for value in vec:
        emit(value)

    emit(777)
    emit(777)
    emit(888)
    emit(6)
    emit(777)

    emit(207)
    emit(102)
    emit(2)

    emit(int.from_bytes(b"01234567", "little"))
    emit(int.from_bytes(b"89abcdef", "little"))

    emit(True)
    emit(7)

    b3 = bytearray(b"0123456789abcdef")
    b3[1:8] = b3[0:7]
    emit(True)
    emit(bytes(b3))

    b4 = bytearray(b"0123456789abcdef")
    b4[2:6] = b"WXYZ"
    emit(True)
    b4[4:7] = b"XYZ"
    emit(True)
    emit(bytes(b4))

    emit(b"0123")
    emit(b"234")

    b6 = bytearray(b"0123456789abcdef")
    pat = b"XY"
    for k in range(8):
        b6[4 + k] ^= pat[k % 2]
    emit(True)
    emit(bytes(b6))

    emit(s[0])
    emit(s[5])
    emit(s[31])
    emit(s[35])
    return b"".join(out)


def check_if_lowering():
    src = if_lowering_source()
    exp = if_lowering_expected()
    run_all("uncheckediflower", src, exp)
    path = TMP / "uncheckediflower.anl"
    for cpu in ("baseline", "native"):
        exe = TMP / f"uncheckediflower_dbg_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                             "--debug", "--cpu", cpu],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"if-lowering: {cpu} debug build failed rc={rb.returncode}",
                 rb.stderr + rb.stdout)
        if (b"PLEASE submit a bug report" in rb.stderr or
                b"Segmentation fault" in rb.stderr):
            fail(f"if-lowering: {cpu} clang crashed on debug build", rb.stderr)
        rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rn.returncode != 0 or rn.stdout != exp:
            fail(f"if-lowering: {cpu} debug output mismatch", rn.stdout)


def evidence_source():
    return f'''(anl 1 (module uncheckedprims5evidence)
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_u32 println_bool))
  (import "{ROOT}/lib/std/args.anl" (only (get aget)))
  (fn k_str_u64 (params (s string) (off u64)) (ret u64) (effects alloc)
    (return (str.load_u64_le_unchecked s off)))
  (fn k_str_u64_safe (params (s string) (off u64)) (ret u64) (effects alloc)
    (return (str.load_u64_le s off)))
  (fn k_str_u32 (params (s string) (off u64)) (ret u32) (effects alloc)
    (return (str.load_u32_le_unchecked s off)))
  (fn k_str_u16 (params (s string) (off u64)) (ret u32) (effects alloc)
    (return (str.load_u16_le_unchecked s off)))
  (fn k_str_byte (params (s string) (off u64)) (ret u32) (effects alloc)
    (return (str.byte_at_unchecked s off)))
  (fn k_bytes_load (params (h i64) (off u64)) (ret u64) (effects alloc)
    (return (bytes.load_u64_le_unchecked h off)))
  (fn k_bytes_store (params (h i64) (off u64) (v u64)) (ret bool) (effects alloc)
    (return (bytes.store_u64_le_unchecked h off v)))
  (fn k_bytes_load_safe (params (h i64) (off u64) (d u64)) (ret u64) (effects alloc)
    (return (bytes.load_u64_le h off d)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call aget (const u64 0)))
    (let off (const u64 0))
    (let b (bytes.new (const u64 16)))
    (let a (bytes.append_str b "0123456789abcdef"))
    (call println_u64 (call k_str_u64 s off))
    (call println_u64 (call k_str_u64_safe s off))
    (call println_u32 (call k_str_u32 s off))
    (call println_u32 (call k_str_u16 s off))
    (call println_u32 (call k_str_byte s off))
    (call println_u64 (call k_bytes_load b off))
    (call println_bool (call k_bytes_store b off (const u64 123)))
    (call println_u64 (call k_bytes_load_safe b off (const u64 0)))
    (bytes.free b)
    (drop a)
    (return (const u32 0))))
'''


def ir_function(ir, name):
    m = re.search(rf'define [^\n]*@{re.escape(name)}\([^\n]*\).*?\n\}}\n', ir, re.S)
    if not m:
        fail(f"evidence: missing IR body for {name}")
    return m.group(0)


def extract_dis_body(dis, name):
    m = re.search(rf'^[0-9a-f]+ <{re.escape(name)}>:\n(.*?)(?=^[0-9a-f]+ <|\Z)',
                  dis, re.M | re.S)
    if not m:
        fail(f"evidence: missing disassembly body for {name}")
    return m.group(1)


def dis_insns(body):
    out = []
    for ln in body.splitlines():
        parts = ln.split('\t')
        if len(parts) < 3:
            continue
        txt = parts[-1].strip()
        if not txt or txt.startswith(('data', 'cs', 'nop')):
            continue
        mnem = txt.split()[0]
        out.append((mnem, txt))
        if mnem == 'ret':
            break
    return out


def check_evidence():
    src = evidence_source()
    path = TMP / "evidence.anl"
    path.write_bytes(src.encode("latin-1"))
    ll = TMP / "evidence.ll"
    r = subprocess.run([str(ANLANG), "emit-llvm", str(path), str(ll)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not ll.exists():
        fail("evidence: emit-llvm failed", r.stderr + r.stdout)
    ir = ll.read_text()

    b_str = ir_function(ir, "k_str_u64")
    b_str_safe = ir_function(ir, "k_str_u64_safe")
    b_bload = ir_function(ir, "k_bytes_load")
    b_bstore = ir_function(ir, "k_bytes_store")
    b_bload_safe = ir_function(ir, "k_bytes_load_safe")
    for name, body in (("k_str_u64", b_str), ("k_bytes_load", b_bload)):
        if "call " in body:
            fail(f"evidence: {name} IR calls a helper", body.encode())
        if "icmp" in body or "br i1" in body:
            fail(f"evidence: {name} IR contains a check/branch", body.encode())
        if "load i64" not in body:
            fail(f"evidence: {name} IR missing load i64", body.encode())
    if "store i64" not in b_bstore:
        fail("evidence: k_bytes_store IR missing store i64", b_bstore.encode())
    for name, body in (("k_bytes_store", b_bstore),):
        if "call " in body:
            fail(f"evidence: {name} IR calls a helper", body.encode())
        if "icmp" in body or "br i1" in body:
            fail(f"evidence: {name} IR contains a check/branch", body.encode())
    for name, body in (("k_str_u32", ir_function(ir, "k_str_u32")),
                       ("k_str_u16", ir_function(ir, "k_str_u16")),
                       ("k_str_byte", ir_function(ir, "k_str_byte"))):
        if "call " in body or "br i1" in body:
            fail(f"evidence: {name} IR contains a call/branch", body.encode())
    for name, body, needle in (
            ("k_str_u64_safe", b_str_safe, "anl_str_load_u64_le"),
            ("k_bytes_load_safe", b_bload_safe, "anl_bytes_load_u64_le")):
        if needle not in body:
            fail(f"evidence: {name} IR missing safe helper call {needle}",
                 body.encode())

    exes = {}
    for cpu in ("baseline", "native"):
        exe = TMP / f"evidence_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                             "--cpu", cpu, "--debug"],
                            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"evidence: {cpu} build failed", rb.stderr + rb.stdout)
        rn = subprocess.run([str(exe), "0123456789abcdef"], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if rn.returncode != 0:
            fail(f"evidence: {cpu} run failed", rn.stderr)
        exes[cpu] = exe
        sample = b"0123456789abcdef"
        u64v = int.from_bytes(sample[0:8], "little")
        u32v = int.from_bytes(sample[0:4], "little")
        u16v = int.from_bytes(sample[0:2], "little")
        expected_out = (f"{u64v}\n{u64v}\n{u32v}\n{u16v}\n{sample[0]}\n"
                        f"{u64v}\ntrue\n123\n").encode()
        if rn.stdout != expected_out:
            fail(f"evidence: {cpu} output mismatch", rn.stdout)

    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        for cpu in ("baseline", "native"):
            p = subprocess.run(["objdump", "-d", str(exes[cpu])],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"evidence: objdump failed for {cpu}")
            dis = p.stdout.decode("latin-1")
            for fname in ("k_str_u64", "k_bytes_load", "k_bytes_store",
                          "k_str_u32", "k_str_u16", "k_str_byte"):
                ins = dis_insns(extract_dis_body(dis, fname))
                mnems = [m for m, _ in ins]
                for bad in mnems:
                    if (bad.startswith("j") and bad != "jmp") or bad in (
                            "call", "cmp", "test") or bad.startswith("set"):
                        fail(f"evidence: {cpu} {fname} has check/branch {bad}",
                             "\n".join(t for _, t in ins).encode())
                if not any(m in ("mov", "movq", "movl", "movw", "movz")
                           for m in mnems):
                    fail(f"evidence: {cpu} {fname} missing mov", "\n".join(
                        t for _, t in ins).encode())
                if fname in ("k_str_u64", "k_bytes_load", "k_bytes_store"):
                    if not any(("mov" in t and "(" in t and "(%rsp)" not in t)
                               for _, t in ins):
                        fail(f"evidence: {cpu} {fname} missing direct memory mov",
                             "\n".join(t for _, t in ins).encode())
            safe_str = [m for m, _ in dis_insns(extract_dis_body(dis, "k_str_u64_safe"))]
            safe_bytes = [m for m, _ in dis_insns(
                extract_dis_body(dis, "k_bytes_load_safe"))]
            if "cmp" not in safe_str or not any(
                    m.startswith("j") and m != "jmp" for m in safe_str):
                fail(f"evidence: {cpu} safe str load missing bounds branch",
                     str(safe_str).encode())
            if "cmp" in safe_bytes:
                safe_bytes_checked = safe_bytes
            elif "call" in safe_bytes:
                helper = [m for m, _ in dis_insns(
                    extract_dis_body(dis, "anl_bytes_load_u64_le"))]
                safe_bytes_checked = helper
            else:
                safe_bytes_checked = safe_bytes
            if "cmp" not in safe_bytes_checked or not any(
                    m.startswith("j") and m != "jmp" for m in safe_bytes_checked):
                fail(f"evidence: {cpu} safe bytes load missing bounds branch",
                     str(safe_bytes_checked).encode())
        print("evidence ok: unchecked str/bytes loads emit direct mov with no "
              "cmp/jcc/helper; safe versions emit bounds branches")
    else:
        print("evidence skipped objdump checks (non-x86 host or missing objdump)")


def main():
    src, exp = build_source()
    run_all("uncheckedprims5", src, exp)
    check_if_lowering()
    check_negative()
    check_evidence()
    print("unchecked prims5 smoke ok")


if __name__ == "__main__":
    main()
