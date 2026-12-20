#!/usr/bin/env python3
"""Verify u8x32 SIMD builtins, simd.shuffle_u8, vec bulk copy/fill and --cpu on
interpreter and native (baseline/native) backends."""
import os
import platform
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
U64_MAX = (1 << 64) - 1
U32_MAX = (1 << 32) - 1
TMP = Path(tempfile.mkdtemp(prefix="anlsimd32-"))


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
        elif b < 0x20 or b == 0x7f:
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


def show_load32_def():
    return '''  (fn show_load32
    (params (s string) (off u64)) (ret unit) (effects io)
    (let v (simd.load_str32 s off))
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (return (const unit)))'''


def show_shuffle_defs():
    return '''  (fn show_shuffle32
    (params (v u8x32) (m u8x32)) (ret unit) (effects io)
    (let r (simd.shuffle_u8 v m))
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract r i))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn show_shuffle16
    (params (v u8x16) (m u8x16)) (ret unit) (effects io)
    (let r (simd.shuffle_u8 v m))
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract r i))
      (set i (add i (const u64 1)))))
    (return (const unit)))'''


def ref_shuffle(data, mask, width):
    out = []
    for i in range(width):
        m = mask[i]
        if m & 0x80:
            out.append(0)
        else:
            lane = (i // 16) * 16 if width == 32 else 0
            out.append(data[lane + (m & 15)])
    return bytes(out)


def build_simd_direct():
    rng = random.Random(0x5EED32)
    defs = [show_load32_def(), show_shuffle_defs()]
    calls = []
    exp = []

    # 1. load_str32 zero padding at boundaries
    bounds = [0, 1, 15, 16, 17, 31, 32, 33, 40, 64]
    for length in bounds:
        pat = bytes(rng.randrange(0, 256) for _ in range(length))
        lit = anl_lit(pat)
        offs = []
        for off in [0, 1, 7, 15, 16, 31, 32, length - 1, length, length + 5]:
            if off < 0:
                continue
            if off not in offs:
                offs.append(off)
        if length in (1, 32):
            offs.append(U64_MAX)
        for off in offs:
            calls.append(f'    (call show_load32 {lit} (const u64 {off}))')
            for k in range(32):
                if off < length and k < length - off:
                    exp.append(pat[off + k])
                else:
                    exp.append(0)

    # 2. splat_u8_32 and extract out of range
    defs.append('''  (fn test_splat32
    (params) (ret unit) (effects io)
    (let v (simd.splat_u8_32 (const u32 65)))
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (println (simd.movemask (simd.splat_u8_32 (const u32 0))))
    (println (simd.movemask (simd.splat_u8_32 (const u32 255))))
    (println (simd.movemask (simd.splat_u8_32 (const u32 128))))
    (println (simd.movemask (simd.splat_u8_32 (const u32 127))))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 0)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 15)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 16)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 31)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 32)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 1000)))
    (println (simd.extract (simd.splat_u8_32 (const u32 511)) (const u64 18446744073709551615)))
    (return (const unit)))''')
    calls.append('    (call test_splat32)')
    exp.extend([65] * 32)
    exp.extend([0, U32_MAX, U32_MAX, 0, 255, 255, 255, 255, 0, 0, 0])

    # 3. uniform comparisons and bit operations on u8x32
    vals = [0, 1, 127, 128, 254, 255]
    lines = ['  (fn test_compare_uniform32', '    (params) (ret unit) (effects io)']
    for a in vals:
        for b in vals:
            for op, val in (("eq", a == b), ("lt", a < b), ("gt", a > b)):
                lines.append(
                    f'    (println (simd.movemask (simd.{op} '
                    f'(simd.splat_u8_32 (const u32 {a})) '
                    f'(simd.splat_u8_32 (const u32 {b})))))')
                exp.append(U32_MAX if val else 0)
    lines.append('    (return (const unit)))')
    defs.append("\n".join(lines))
    calls.append('    (call test_compare_uniform32)')

    va = bytes(vals[(i * 2 + 1) % 6] for i in range(32))
    vb = bytes(vals[(i * 5 + 2) % 6] for i in range(32))
    defs.append(f'''  (fn test_compare_mixed32
    (params) (ret unit) (effects io)
    (let va (simd.load_str32 {anl_lit(va)} (const u64 0)))
    (let vb (simd.load_str32 {anl_lit(vb)} (const u64 0)))
    (println (simd.movemask (simd.eq va vb)))
    (println (simd.movemask (simd.lt va vb)))
    (println (simd.movemask (simd.gt va vb)))
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract (simd.eq va vb) i))
      (println (simd.extract (simd.lt va vb) i))
      (println (simd.extract (simd.gt va vb) i))
      (set i (add i (const u64 1)))))
    (return (const unit)))''')
    calls.append('    (call test_compare_mixed32)')

    def mask32(pred):
        m = 0
        for i in range(32):
            if pred(i):
                m |= 1 << i
        return m
    exp.append(mask32(lambda i: va[i] == vb[i]))
    exp.append(mask32(lambda i: va[i] < vb[i]))
    exp.append(mask32(lambda i: va[i] > vb[i]))
    for i in range(32):
        exp.append(0xFF if va[i] == vb[i] else 0)
        exp.append(0xFF if va[i] < vb[i] else 0)
        exp.append(0xFF if va[i] > vb[i] else 0)

    # 4. and/or/xor/not + movemask edge patterns (all zero/all one/single bits)
    vl = bytes((i * 37 + 19) & 0xFF for i in range(32))
    vr = bytes((i * 91 + 7) & 0xFF for i in range(32))
    defs.append(f'''  (fn test_bitops32
    (params) (ret unit) (effects io)
    (let va (simd.load_str32 {anl_lit(vl)} (const u64 0)))
    (let vb (simd.load_str32 {anl_lit(vr)} (const u64 0)))
    (let i (const u64 0))
    (while (lt i (const u64 32)) (do
      (println (simd.extract (simd.and va vb) i))
      (println (simd.extract (simd.or va vb) i))
      (println (simd.extract (simd.xor va vb) i))
      (println (simd.extract (simd.not va) i))
      (set i (add i (const u64 1)))))
    (println (simd.movemask (simd.not va)))
    (println (simd.movemask (simd.and va (simd.not va))))
    (println (simd.movemask (simd.or va (simd.not va))))
    (return (const unit)))''')
    calls.append('    (call test_bitops32)')
    for i in range(32):
        exp.append(vl[i] & vr[i])
        exp.append(vl[i] | vr[i])
        exp.append(vl[i] ^ vr[i])
        exp.append((~vl[i]) & 0xFF)
    exp.append(mask32(lambda i: (vl[i] ^ 0xFF) & 0x80 != 0))
    exp.append(0)
    exp.append(U32_MAX)

    mm_lines = ['  (fn test_movemask32', '    (params) (ret unit) (effects io)']
    mm_expected = []
    patterns = [
        bytes([0x80, 0x00, 0x80, 0x7F, 0x81, 0xFF, 0x00, 0x80] * 4),
        bytes([0x80 if i in {0, 1, 3, 7, 8, 15, 16, 23, 30, 31} else 0x01
               for i in range(32)]),
        bytes([0x00] * 32),
        bytes([0x80] * 32),
        bytes([0xFF] * 32),
    ]
    for i in range(32):
        pat = bytearray([0x01] * 32)
        pat[i] = 0x80
        patterns.append(bytes(pat))
    for pat in patterns:
        mm_lines.append(
            f'    (println (simd.movemask (simd.load_str32 {anl_lit(pat)} (const u64 0))))')
        m = 0
        for i, b in enumerate(pat):
            if b & 0x80:
                m |= 1 << i
        mm_expected.append(m)
    mm_lines.append('    (return (const unit)))')
    defs.append("\n".join(mm_lines))
    calls.append('    (call test_movemask32)')
    exp.extend(mm_expected)

    # 5. shuffle_u8 on 16- and 32-byte operands
    shuffle_cases32 = []
    # explicit lane test: second lane indices wrap within 0..15
    d_lane = bytes(range(0x40, 0x60))
    m_lane = bytes(list(range(16)) + list(range(15, -1, -1)))
    shuffle_cases32.append((d_lane, m_lane))
    # high-bit mask clearing
    d_hi = bytes((0x80 + i * 7) & 0xFF for i in range(32))
    m_hi = bytes((i * 9) & 0xFF for i in range(32))
    shuffle_cases32.append((d_hi, m_hi))
    shuffle_cases32.append((bytes([0xA5] * 32), bytes([0x80] * 32)))
    shuffle_cases32.append((bytes(range(32)), bytes([0xFF] * 32)))
    for _ in range(5):
        shuffle_cases32.append(
            (bytes(rng.randrange(0, 256) for _ in range(32)),
             bytes(rng.randrange(0, 256) for _ in range(32))))
    shuffle_cases16 = [
        (bytes(range(16)), bytes(list(range(15, -1, -1)))),
        (bytes((0x80 + i) & 0xFF for i in range(16)),
         bytes([0x80, 0, 1, 15, 0x90, 0x9F, 7, 6, 5, 4, 3, 2, 1, 0, 14, 0x80])),
        (bytes([0x33] * 16), bytes([0x80] * 16)),
    ]
    for _ in range(4):
        shuffle_cases16.append(
            (bytes(rng.randrange(0, 256) for _ in range(16)),
             bytes(rng.randrange(0, 256) for _ in range(16))))
    for data, mask in shuffle_cases32:
        calls.append(
            f'    (call show_shuffle32 (simd.load_str32 {anl_lit(data)} (const u64 0)) '
            f'(simd.load_str32 {anl_lit(mask)} (const u64 0)))')
        exp.extend(ref_shuffle(data, mask, 32))
    for data, mask in shuffle_cases16:
        calls.append(
            f'    (call show_shuffle16 (simd.load_str16 {anl_lit(data)} (const u64 0)) '
            f'(simd.load_str16 {anl_lit(mask)} (const u64 0)))')
        exp.extend(ref_shuffle(data, mask, 16))

    # 6. extract out of range on u8x32
    defs.append('''  (fn test_extract_oob32
    (params) (ret unit) (effects io)
    (let v (simd.load_str32 "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345" (const u64 0)))
    (println (simd.extract v (const u64 0)))
    (println (simd.extract v (const u64 15)))
    (println (simd.extract v (const u64 16)))
    (println (simd.extract v (const u64 31)))
    (println (simd.extract v (const u64 32)))
    (println (simd.extract v (const u64 33)))
    (println (simd.extract v (const u64 1000)))
    (println (simd.extract v (const u64 18446744073709551615)))
    (return (const unit)))''')
    calls.append('    (call test_extract_oob32)')
    sample = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
    exp.extend([sample[0], sample[15], sample[16], sample[31], 0, 0, 0, 0])

    src = "\n".join([
        "(anl 1 (module simd32direct)",
        *defs,
        "  (fn main (params) (ret u32) (effects io)",
        *calls,
        "    (return (const u32 0))))",
    ]) + "\n"
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return src, expected


def build_std_simd_source():
    rng = random.Random(0x51D32)
    strings = [b"", b"abc", b"A" * 31 + b"B", b"A" * 32 + b"B",
               bytes(rng.randrange(0, 256) for _ in range(75)),
               bytes(range(256))]
    sets = [b"", b"a", b",;:", b"AB", bytes(rng.sample(range(256), 5)),
            bytes(rng.sample(range(256), 9))]
    lines = [
        "(anl 1 (module stdsimd32)",
        f'  (import "{ROOT}/lib/std/simd.anl" (only splat_u8_32 load_str32 shuffle_u8_16 shuffle_u8_32 find_byte32 count_byte32 find_any32))',
        "  (fn main (params) (ret u32) (effects io alloc)",
    ]
    exp = []
    # wrappers returning vectors
    lines.append('    (let sv (call splat_u8_32 (const u32 65)))')
    lines.append('    (println (simd.movemask (simd.eq sv sv)))')
    exp.append(U32_MAX)
    lines.append('    (let lv (call load_str32 "Z0123456789abcdefghijklmnopqrstuv" (const u64 0)))')
    lines.append('    (println (simd.extract lv (const u64 0)))')
    lines.append('    (println (simd.extract lv (const u64 31)))')
    lines.append('    (println (simd.extract (call load_str32 "xyz" (const u64 2)) (const u64 0)))')
    lines.append('    (println (simd.extract (call load_str32 "xyz" (const u64 2)) (const u64 1)))')
    exp.extend([ord('Z'), ord('u'), ord('z'), 0])
    d32 = bytes((0x80 + i * 5) & 0xFF for i in range(32))
    m32 = bytes([0, 15, 16, 31, 0x80, 1, 2, 3] + list(range(15, 23)) + [0x80] * 8 + list(range(0, 8)))
    d16 = bytes((i * 11) & 0xFF for i in range(16))
    m16 = bytes([0, 15, 0x80, 7, 8, 9, 10, 11, 12, 13, 14, 1, 2, 3, 4, 0x90])
    lines.append(f'    (let q32 (call shuffle_u8_32 (simd.load_str32 {anl_lit(d32)} (const u64 0)) '
                 f'(simd.load_str32 {anl_lit(m32)} (const u64 0))))')
    for k in range(32):
        lines.append(f'    (println (simd.extract q32 (const u64 {k})))')
    exp.extend(ref_shuffle(d32, m32, 32))
    lines.append(f'    (let q16 (call shuffle_u8_16 (simd.load_str16 {anl_lit(d16)} (const u64 0)) '
                 f'(simd.load_str16 {anl_lit(m16)} (const u64 0))))')
    for k in range(16):
        lines.append(f'    (println (simd.extract q16 (const u64 {k})))')
    exp.extend(ref_shuffle(d16, m16, 16))
    # scan helpers
    for s in strings:
        for setb in sets:
            for from_ in (0, min(3, len(s)), len(s), len(s) + 1):
                got = U64_MAX
                for i in range(from_, len(s)):
                    if s[i] in setb:
                        got = i
                        break
                lines.append(
                    f'    (println (call find_any32 {anl_lit(s)} {anl_lit(setb)} (const u64 {from_})))')
                exp.append(got)
        for from_ in (0, min(5, len(s)), len(s)):
            b = rng.choice([0, 65, 255, rng.randrange(0, 256)])
            got = U64_MAX
            for i in range(from_, len(s)):
                if s[i] == b:
                    got = i
                    break
            lines.append(
                f'    (println (call find_byte32 {anl_lit(s)} (const u32 {b}) (const u64 {from_})))')
            exp.append(got)
        b = rng.choice([0, 65, 255, rng.randrange(0, 256)])
        lines.append(f'    (println (call count_byte32 {anl_lit(s)} (const u32 {b})))')
        exp.append(sum(1 for x in s if x == b))
    lines.append("    (return (const u32 0))))")
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return "\n".join(lines) + "\n", expected


def model_vec(init, ops):
    arr = list(init)
    out = []
    for op in ops:
        if op[0] == "copy":
            _, dst, src, n = op
            ln = len(arr)
            ok = (dst <= ln and src <= ln and n <= ln - src and n <= ln - dst)
            if ok and n > 0:
                chunk = arr[src:src + n]
                arr[dst:dst + n] = chunk
        else:
            _, dst, val, n = op
            ln = len(arr)
            ok = (dst <= ln and n <= ln - dst)
            if ok:
                for i in range(n):
                    arr[dst + i] = val & 0xFFFFFFFF
        out.append((1 if ok else 0, list(arr)))
    return out


def rng_ops(rng, length, count=12, include_huge=True):
    ops = []
    # guaranteed edge cases first
    ops.append(("copy", 0, 0, 0))
    ops.append(("copy", length, length, 0))
    ops.append(("copy", length, 0, 0))
    if length > 0:
        ops.append(("copy", 0, 1, length - 1))       # dst < src overlap
        ops.append(("copy", 1, 0, length - 1))       # dst > src overlap
        ops.append(("copy", 0, 0, length))           # equal
        ops.append(("copy", 0, 0, length + 1))       # oob
        ops.append(("copy", length, 0, 1))           # dst oob
        ops.append(("copy", 0, length, 1))           # src oob
        ops.append(("fill", 0, 0xA5A5A5A5, length))
        ops.append(("fill", length, 7, 1))           # oob
        ops.append(("fill", length, 7, 0))           # n=0 at end ok
    if length > 2:
        ops.append(("fill", 1, 0xFFFFFFFF, length - 1))
        ops.append(("copy", 2, 1, length - 3))
    # random operations, mostly valid but some invalid
    while len(ops) < count:
        kind = rng.choice(["copy", "fill"])
        if kind == "copy":
            if rng.random() < 0.7 and length > 0:
                n = rng.randint(0, length)
                src = rng.randint(0, length - n)
                dst = rng.randint(0, length - n)
            else:
                n = rng.choice([0, 1, length, length + 1, rng.randint(0, length + 3)])
                src = rng.choice([0, length, length + 1, rng.randint(0, length + 2)])
                dst = rng.choice([0, length, length + 1, rng.randint(0, length + 2)])
            ops.append(("copy", dst, src, n))
        else:
            if rng.random() < 0.7:
                n = rng.randint(0, length)
                dst = rng.randint(0, length - n)
            else:
                n = rng.choice([0, 1, length + 1, rng.randint(0, length + 3)])
                dst = rng.choice([0, length, length + 1, rng.randint(0, length + 2)])
            val = rng.choice([0, 1, 0xFFFFFFFF, rng.randrange(0, 1 << 32)])
            ops.append(("fill", dst, val, n))
    if include_huge:
        ops.append(("copy", U64_MAX, 0, 1))
        ops.append(("copy", 0, U64_MAX, 1))
        ops.append(("copy", 0, 0, U64_MAX))
        ops.append(("fill", U64_MAX, 5, 1))
        ops.append(("fill", 0, 5, U64_MAX))
    return ops


def build_vec_bulk_source(use_wrappers=False):
    rng = random.Random(0x7EC32)
    lengths = [0, 1, 4, 5, 17, 33]
    defs = [
        "(anl 1 (module vecbulk32)",
    ]
    if use_wrappers:
        defs.append(
            f'  (import "{ROOT}/lib/std/vec.anl" (only push len get_or free copy_within fill_range))')
    defs.extend([
        "  (fn push_val (params (h i64) (v u32)) (ret unit) (effects alloc)",
        "    (let ok (vec.push_u32 h v))",
        "    (drop ok)",
        "    (return (const unit)))",
        "  (fn show_vec (params (h i64) (n u64)) (ret unit) (effects io alloc)",
        "    (let j (const u64 0))",
        "    (while (lt j n) (do",
        "      (println (vec.get_u32 h j (const u32 0)))",
        "      (set j (add j (const u64 1)))))",
        "    (return (const unit)))",
    ])
    calls = []
    exp = []
    for case_idx, length in enumerate(lengths):
        init = [rng.randrange(0, 1 << 32) for _ in range(length)]
        ops = rng_ops(rng, length)
        results = model_vec(init, ops)
        defs.append(f"  (fn case{case_idx} (params) (ret unit) (effects io alloc)")
        defs.append("    (let h (vec.new_u32 (const u64 4)))")
        for vi in init:
            defs.append(f"    (call push_val h (const u32 {vi}))")
        for op in ops:
            if op[0] == "copy":
                _, dst, src, n = op
                if use_wrappers:
                    call = f"(call copy_within h (const u64 {dst}) (const u64 {src}) (const u64 {n}))"
                else:
                    call = f"(vec.copy_within_u32 h (const u64 {dst}) (const u64 {src}) (const u64 {n}))"
            else:
                _, dst, val, n = op
                if use_wrappers:
                    call = f"(call fill_range h (const u64 {dst}) (const u32 {val}) (const u64 {n}))"
                else:
                    call = f"(vec.fill_u32 h (const u64 {dst}) (const u32 {val}) (const u64 {n}))"
            defs.append(f"    (println {call})")
            defs.append(f"    (call show_vec h (const u64 {length}))")
        defs.append("    (vec.free_u32 h)")
        defs.append("    (return (const unit)))")
        calls.append(f"    (call case{case_idx})")
        for ok, arr in results:
            exp.append("true" if ok else "false")
            exp.extend(arr)
    defs.append("  (fn main (params) (ret u32) (effects io alloc)")
    defs.extend(calls)
    defs.append("    (return (const u32 0))))")
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return "\n".join(defs) + "\n", expected


def build_avx_probe_source():
    return '''(anl 1 (module simd32probe)
  (fn main (params) (ret u32) (effects io alloc)
    (let s (args.get (const u64 0)))
    (let mask (args.get (const u64 1)))
    (let n (str.len s))
    (let i (const u64 0))
    (let acc (const u32 0))
    (while (lt i n) (do
      (let v (simd.load_str32 s i))
      (let m (simd.load_str32 mask (const u64 0)))
      (let sh (simd.shuffle_u8 v m))
      (let eq (simd.eq sh (simd.splat_u8_32 (const u32 65))))
      (set acc (add acc (simd.movemask eq)))
      (let ltv (simd.lt sh (simd.splat_u8_32 (const u32 90))))
      (set acc (bxor acc (simd.movemask ltv)))
      (let v16 (simd.load_str16 s i))
      (let m16 (simd.load_str16 mask i))
      (let sh16 (simd.shuffle_u8 v16 m16))
      (let eq16 (simd.eq sh16 (simd.splat_u8 (const u32 65))))
      (set acc (add acc (cast wrap u32 (simd.movemask eq16))))
      (set i (add i (const u64 16)))))
    (println acc)
    (return (const u32 0))))
'''


def probe_expected(data, mask):
    acc = 0
    i = 0
    while i < len(data):
        block = bytearray(32)
        for k in range(32):
            if i + k < len(data):
                block[k] = data[i + k]
        m = bytearray(32)
        for k in range(32):
            if k < len(mask):
                m[k] = mask[k]
        sh = ref_shuffle(bytes(block), bytes(m), 32)
        eq_mask = 0
        for j, b in enumerate(sh):
            if b == 65:
                eq_mask |= 1 << j
        acc = (acc + eq_mask) & 0xFFFFFFFF
        lt_mask = 0
        for j, b in enumerate(sh):
            if b < 90:
                lt_mask |= 1 << j
        acc = (acc ^ lt_mask) & 0xFFFFFFFF
        b16 = bytearray(16)
        for k in range(16):
            if i + k < len(data):
                b16[k] = data[i + k]
        m16 = bytearray(16)
        for k in range(16):
            if i + k < len(mask):
                m16[k] = mask[i + k] if i + k < len(mask) else 0
        sh16 = ref_shuffle(bytes(b16), bytes(m16), 16)
        eq16 = 0
        for j, b in enumerate(sh16):
            if b == 65:
                eq16 |= 1 << j
        acc = (acc + eq16) & 0xFFFFFFFF
        i += 16
    return acc


def check_avx_and_cache():
    data = (b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!@"
            * 3)
    mask = bytes(0x30 + ((i * 7) % 16) for i in range(32))
    src = build_avx_probe_source()
    path = TMP / "probe.anl"
    path.write_bytes(src.encode("latin-1"))
    exp = str(probe_expected(data, mask)).encode() + b"\n"

    # interpreter with --cpu accepted (no effect) and -- args
    ri = subprocess.run([str(ANLANG), "run", "--cpu", "native", str(path),
                         "--", data.decode("latin-1"), mask.decode("latin-1")],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        fail("probe: interpreter failed", ri.stderr + ri.stdout)
    interp = ri.stdout
    if interp.endswith(b"0\n"):
        interp = interp[:-2]
    if interp != exp:
        fail("probe: interpreter mismatch", interp + b"\n" + exp)

    # check command accepts --cpu
    rc = subprocess.run([str(ANLANG), "check", "--cpu", "x86-64-v3", str(path)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rc.returncode != 0:
        fail("probe: check --cpu failed", rc.stderr + rc.stdout)
    rbad = subprocess.run([str(ANLANG), "check", "--cpu", "bogus", str(path)],
                          cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rbad.returncode == 0:
        fail("probe: invalid --cpu accepted")

    exes = {}
    for cpu in ("baseline", "native"):
        exe = TMP / f"probe_{cpu}.bin"
        rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe),
                             "--cpu", cpu],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rb.returncode != 0:
            fail(f"probe: {cpu} build failed", rb.stderr + rb.stdout)
        rn = subprocess.run([str(exe), data.decode("latin-1"), mask.decode("latin-1")],
                            cwd=str(ROOT), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
        if rn.returncode != 0:
            fail(f"probe: {cpu} run failed rc={rn.returncode}", rn.stderr)
        if rn.stdout != exp:
            fail(f"probe: {cpu} output mismatch", rn.stdout + b"\n" + exp)
        exes[cpu] = exe

    # cache key includes --cpu: same output path must rebuild when cpu changes
    cache_exe = TMP / "cache_probe.bin"
    def build_cpu(cpu):
        return subprocess.run([str(ANLANG), "build", str(path), "-o", str(cache_exe),
                               "--cpu", cpu],
                              cwd=str(ROOT), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
    r1 = build_cpu("baseline")
    r2 = build_cpu("baseline")
    r3 = build_cpu("native")
    r4 = build_cpu("native")
    if r1.returncode != 0 or r2.returncode != 0 or r3.returncode != 0 or r4.returncode != 0:
        fail("cache probe: build failed")
    if b"up to date" not in r2.stderr:
        fail("cache probe: same --cpu did not hit cache", r2.stderr)
    if b"up to date" in r3.stderr:
        fail("cache probe: changing --cpu reused stale cache", r3.stderr)
    if b"up to date" not in r4.stderr:
        fail("cache probe: repeated native --cpu did not hit cache", r4.stderr)

    # objdump evidence on x86_64
    if platform.machine().lower() in ("x86_64", "amd64") and shutil.which("objdump"):
        dis_nat = subprocess.run(["objdump", "-d", str(exes["native"])],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode("latin-1")
        dis_base = subprocess.run(["objdump", "-d", str(exes["baseline"])],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode("latin-1")
        for ins in ("vpshufb", "vpcmpeqb"):
            if ins not in dis_nat:
                fail(f"objdump: native binary missing {ins}")
        # On AVX-512 hosts clang lowers the i1-vector movemask to kmovd/kmovq
        # instead of vpmovmskb; either is valid mask-extraction evidence.
        if "vpmovmskb" not in dis_nat and "kmov" not in dis_nat:
            fail("objdump: native binary missing vpmovmskb/kmov (movemask)")
        if "%ymm" not in dis_nat:
            fail("objdump: native binary missing ymm registers")
        if "%ymm" in dis_base or "vpshufb" in dis_base:
            fail("objdump: baseline binary unexpectedly contains AVX/ymm")
        print("objdump AVX2 evidence: native has %ymm, vpshufb, vpcmpeqb, movemask (vpmovmskb/kmov); baseline has no ymm")


def check_negative():
    cases = [
        ("neg_eq_width", '''(anl 1 (module negeqw)
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8 (const u32 1)))
    (let b (simd.splat_u8_32 (const u32 1)))
    (let c (simd.eq a b))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_shuffle_width", '''(anl 1 (module negshw)
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8 (const u32 1)))
    (let b (simd.splat_u8_32 (const u32 1)))
    (let c (simd.shuffle_u8 a b))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_const", '''(anl 1 (module negconst32)
  (fn main (params) (ret u32) (effects)
    (let a (const u8x32 1))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_arith", '''(anl 1 (module negarith32)
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8_32 (const u32 1)))
    (let b (add a a))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_print", '''(anl 1 (module negprint32)
  (fn main (params) (ret u32) (effects io)
    (let a (simd.splat_u8_32 (const u32 1)))
    (println a)
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_field", '''(anl 1 (module negfield32)
  (type struct bad (field v u8x32))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_vec_types", '''(anl 1 (module negvectypes)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 4)))
    (let r (vec.copy_within_u32 h (const u32 0) (const u64 1) (const u64 2)))
    (return (const u32 0))))
''', b"TYPE"),
        ("neg_fill_types", '''(anl 1 (module negfilltypes)
  (fn main (params) (ret u32) (effects alloc)
    (let h (vec.new_u32 (const u64 4)))
    (let r (vec.fill_u32 h (const u64 0) (const u64 1) (const u64 2)))
    (return (const u32 0))))
''', b"TYPE"),
    ]
    for name, source, needle in cases:
        path = TMP / (name + ".anl")
        path.write_bytes(source.encode("latin-1"))
        r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        diag = r.stdout + r.stderr
        if r.returncode == 0 or needle not in diag:
            fail(f"{name}: expected check failure containing {needle!r}", diag)


def main():
    src, exp = build_simd_direct()
    run_all("direct", src, exp)

    src, exp = build_std_simd_source()
    run_all("stdsimd", src, exp)

    src, exp = build_vec_bulk_source(False)
    run_all("vecbulk", src, exp)
    src, exp = build_vec_bulk_source(True)
    run_all("vecwrap", src, exp)

    check_avx_and_cache()
    check_negative()
    print("simd32 smoke ok")


if __name__ == "__main__":
    main()
