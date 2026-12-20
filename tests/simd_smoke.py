#!/usr/bin/env python3
"""Verify u8x16 simd builtins and std.simd scan helpers on interpreter and native."""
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
TMP = Path(tempfile.mkdtemp(prefix="anlsimd-"))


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


def run_both(name, source, expected):
    path = TMP / (name + ".anl")
    path.write_bytes(source.encode("latin-1"))
    ri = subprocess.run([str(ANLANG), "run", str(path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        fail(f"{name}: interpreter failed rc={ri.returncode}",
             ri.stderr + ri.stdout)
    interp_out = ri.stdout
    if interp_out == expected + b"0\n":
        interp_out = expected
    exe = TMP / (name + ".bin")
    rb = subprocess.run([str(ANLANG), "build", str(path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rb.returncode != 0:
        fail(f"{name}: native build failed rc={rb.returncode}",
             rb.stderr + rb.stdout)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE)
    if rn.returncode != 0:
        fail(f"{name}: native run failed rc={rn.returncode}", rn.stderr)
    if interp_out != expected:
        fail(f"{name}: interpreter output mismatch", interp_out)
    if rn.stdout != expected:
        fail(f"{name}: native output mismatch", rn.stdout)
    if interp_out != rn.stdout:
        fail(f"{name}: interpreter/native outputs differ")


def build_direct():
    defs = []
    calls = []
    exp = []

    defs.append('''  (fn show_load
    (params (s string) (off u64)) (ret unit) (effects io)
    (let v (simd.load_str16 s off))
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (return (const unit)))''')

    defs.append('''  (fn test_splat
    (params) (ret unit) (effects io)
    (let v (simd.splat_u8 (const u32 65)))
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract v i))
      (set i (add i (const u64 1)))))
    (println (simd.movemask (simd.splat_u8 (const u32 0))))
    (println (simd.movemask (simd.splat_u8 (const u32 255))))
    (println (simd.movemask (simd.splat_u8 (const u32 128))))
    (println (simd.movemask (simd.splat_u8 (const u32 127))))
    (println (simd.extract (simd.splat_u8 (const u32 511)) (const u64 15)))
    (return (const unit)))''')
    calls.append('    (call test_splat)')
    exp.extend([65] * 16)
    exp.extend([0, 0xFFFF, 0xFFFF, 0, 255])

    bounds = [0, 1, 127, 128, 254, 255]
    lines = ['  (fn test_compare_uniform', '    (params) (ret unit) (effects io)']
    for a in bounds:
        for b in bounds:
            for op, val in (("eq", a == b), ("lt", a < b), ("gt", a > b)):
                lines.append(
                    f'    (println (simd.movemask (simd.{op} '
                    f'(simd.splat_u8 (const u32 {a})) '
                    f'(simd.splat_u8 (const u32 {b})))))')
                exp.append(0xFFFF if val else 0)
    lines.append('    (return (const unit)))')
    defs.append("\n".join(lines))
    calls.append('    (call test_compare_uniform)')

    va = bytes(bounds[(i * 2 + 1) % 6] for i in range(16))
    vb = bytes(bounds[(i * 5 + 2) % 6] for i in range(16))
    defs.append(f'''  (fn test_compare_mixed
    (params) (ret unit) (effects io)
    (let va (simd.load_str16 {anl_lit(va)} (const u64 0)))
    (let vb (simd.load_str16 {anl_lit(vb)} (const u64 0)))
    (println (simd.movemask (simd.eq va vb)))
    (println (simd.movemask (simd.lt va vb)))
    (println (simd.movemask (simd.gt va vb)))
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract (simd.eq va vb) i))
      (println (simd.extract (simd.lt va vb) i))
      (println (simd.extract (simd.gt va vb) i))
      (set i (add i (const u64 1)))))
    (return (const unit)))''')
    calls.append('    (call test_compare_mixed)')

    def mask_for(pred):
        m = 0
        for i in range(16):
            if pred(i):
                m |= 1 << i
        return m
    exp.append(mask_for(lambda i: va[i] == vb[i]))
    exp.append(mask_for(lambda i: va[i] < vb[i]))
    exp.append(mask_for(lambda i: va[i] > vb[i]))
    for i in range(16):
        exp.append(0xFF if va[i] == vb[i] else 0)
        exp.append(0xFF if va[i] < vb[i] else 0)
        exp.append(0xFF if va[i] > vb[i] else 0)

    vl = bytes((i * 37 + 19) & 0xFF for i in range(16))
    vr = bytes((i * 91 + 7) & 0xFF for i in range(16))
    defs.append(f'''  (fn test_bitops
    (params) (ret unit) (effects io)
    (let va (simd.load_str16 {anl_lit(vl)} (const u64 0)))
    (let vb (simd.load_str16 {anl_lit(vr)} (const u64 0)))
    (let i (const u64 0))
    (while (lt i (const u64 16)) (do
      (println (simd.extract (simd.and va vb) i))
      (println (simd.extract (simd.or va vb) i))
      (println (simd.extract (simd.xor va vb) i))
      (println (simd.extract (simd.not va) i))
      (set i (add i (const u64 1)))))
    (println (simd.movemask (simd.not va)))
    (return (const unit)))''')
    calls.append('    (call test_bitops)')
    for i in range(16):
        exp.append(vl[i] & vr[i])
        exp.append(vl[i] | vr[i])
        exp.append(vl[i] ^ vr[i])
        exp.append((~vl[i]) & 0xFF)
    exp.append(mask_for(lambda i: (vl[i] ^ 0xFF) & 0x80 != 0))

    mm_lines = ['  (fn test_movemask', '    (params) (ret unit) (effects io)']
    mm_expected = []
    mm_patterns = [
        bytes([0x80, 0x00, 0x80, 0x7F, 0x81, 0xFF, 0x00, 0x80,
               0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80]),
        bytes([0x80 if i in {0, 1, 3, 7, 8, 14, 15} else 0x01 for i in range(16)]),
    ]
    for i in range(16):
        pat = bytearray([0x01] * 16)
        pat[i] = 0x80
        mm_patterns.append(bytes(pat))
    for pat in mm_patterns:
        mm_lines.append(
            f'    (println (simd.movemask (simd.load_str16 {anl_lit(pat)} (const u64 0))))')
        m = 0
        for i, b in enumerate(pat):
            if b & 0x80:
                m |= 1 << i
        mm_expected.append(m)
    mm_lines.append('    (return (const unit)))')
    defs.append("\n".join(mm_lines))
    calls.append('    (call test_movemask)')
    exp.extend(mm_expected)

    defs.append('''  (fn test_extract_oob
    (params) (ret unit) (effects io)
    (let v (simd.splat_u8 (const u32 65)))
    (println (simd.extract v (const u64 0)))
    (println (simd.extract v (const u64 15)))
    (println (simd.extract v (const u64 16)))
    (println (simd.extract v (const u64 17)))
    (println (simd.extract v (const u64 1000)))
    (println (simd.extract v (const u64 18446744073709551615)))
    (return (const unit)))''')
    calls.append('    (call test_extract_oob)')
    exp.extend([65, 65, 0, 0, 0, 0])

    lengths = [0, 5, 16, 17, 31]
    offsets = [0, 1, 7, 15, 16]
    for length in lengths:
        pat = bytes((i * 53 + 17) & 0xFF for i in range(length))
        lit = anl_lit(pat)
        combos = list(offsets)
        if length == 17:
            combos.append(U64_MAX)
        for off in combos:
            calls.append(f'    (call show_load {lit} (const u64 {off}))')
            for k in range(16):
                if off < length and k < length - off:
                    exp.append(pat[off + k])
                else:
                    exp.append(0)

    src = "\n".join([
        "(anl 1 (module simddirect)",
        *defs,
        "  (fn main (params) (ret u32) (effects io)",
        *calls,
        "    (return (const u32 0))))",
    ]) + "\n"
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return src, expected


def expected_find_any(s, setb, from_):
    if len(setb) == 0 or from_ >= len(s):
        return U64_MAX
    for i in range(from_, len(s)):
        if s[i] in setb:
            return i
    return U64_MAX


def expected_find_byte(s, b, from_):
    b &= 0xFF
    if from_ >= len(s):
        return U64_MAX
    for i in range(from_, len(s)):
        if s[i] == b:
            return i
    return U64_MAX


def expected_count_byte(s, b):
    b &= 0xFF
    return sum(1 for x in s if x == b)


def random_cases():
    rng = random.Random(20261220)
    ascii_bytes = bytes(range(32, 127))
    utf8_chunks = ["é", "中", "😀", "α", "ß", "Ж", "한", "λ"].copy()
    utf8_chunks = [x.encode("utf-8") for x in utf8_chunks]

    def rand_text(maxlen):
        target = rng.randint(0, maxlen)
        data = bytearray()
        while len(data) < target:
            kind = rng.random()
            if kind < 0.55:
                data.extend(rng.choice(ascii_bytes) for _ in range(min(rng.randint(1, 6), target - len(data))))
            elif kind < 0.85:
                data.extend(rng.choice(utf8_chunks))
            else:
                data.append(rng.randrange(0, 256))
        return bytes(data[:target])

    cases = [
        (b"", b"a", 0, 97),
        (b"abc", b"", 0, 97),
        (b"abc", b"abc", 0, 122),
        (b"abc", b"a", 3, 97),
        (b"abc", b"a", 10, 97),
        (b"", b"", U64_MAX, 0),
        (("x" * 15 + "a").encode(), b"a", 0, 97),
        (("x" * 16 + "a").encode(), b"a", 0, 97),
        (("x" * 17 + "a").encode(), b"a", 0, 97),
        (("a" + "x" * 30 + "b").encode(), b"ba", 0, 98),
        ("héllo😀world".encode(), "é😀".encode(), 0, 0xF0),
        (b"0123456789abcdefXYZ", b"Z", 0, 0x141),
        (bytes(range(256)), bytes(range(0, 256, 17)), 3, 0x80),
        (b"a,b;c:d", b",;:", 0, 59),
        (b"a,b;c:d", b",;:!@#$%^&*", 0, 59),
        (b"missing target", b"\x00\x01\x02", 0, 0),
    ]
    while len(cases) < 336:
        s = rand_text(rng.choice([0, 8, 24, 48, 64]))
        set_len = rng.choice([0, 1, 1, 2, 3, 5, 8, 9, 12])
        if set_len == 0:
            setb = b""
        elif rng.random() < 0.5:
            setb = bytes(rng.sample(range(0, 256), set_len))
        else:
            pool = ascii_bytes + b"".join(utf8_chunks)
            setb = bytes(rng.choice(pool) for _ in range(set_len))
        max_from = len(s) + 3
        from_ = rng.choice([0, 0, 1, max(0, len(s) // 2), len(s), len(s) + 1,
                            rng.randint(0, max_from)])
        if rng.random() < 0.5 and setb:
            b = setb[0]
        elif rng.random() < 0.5:
            b = rng.randrange(0, 256)
        else:
            b = rng.randrange(0, 512)
        cases.append((s, setb, from_, b))
    return cases


def build_random_batch(index, cases):
    lines = [
        f"(anl 1 (module simdrand{index})",
        f'  (import "{ROOT}/lib/std/simd.anl" (only find_any find_byte count_byte scalar_find_any))',
        "  (fn main (params) (ret u32) (effects io alloc)",
    ]
    exp = []
    for s, setb, from_, b in cases:
        e_any = expected_find_any(s, setb, from_)
        e_scalar = e_any
        e_byte = expected_find_byte(s, b, from_)
        e_count = expected_count_byte(s, b)
        lines.append(
            f"    (println (call find_any {anl_lit(s)} {anl_lit(setb)} (const u64 {from_})))")
        lines.append(
            f"    (println (call scalar_find_any {anl_lit(s)} {anl_lit(setb)} (const u64 {from_})))")
        lines.append(
            f"    (println (call find_byte {anl_lit(s)} (const u32 {b}) (const u64 {from_})))")
        lines.append(
            f"    (println (call count_byte {anl_lit(s)} (const u32 {b})))")
        exp.extend([e_any, e_scalar, e_byte, e_count])
    lines.append("    (return (const u32 0))))")
    expected = b"".join(str(v).encode() + b"\n" for v in exp)
    return "\n".join(lines) + "\n", expected


def check_negative(name, source, needle):
    path = TMP / (name + ".anl")
    path.write_bytes(source.encode("latin-1"))
    r = subprocess.run([str(ANLANG), "check", str(path)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    diag = r.stdout + r.stderr
    if r.returncode == 0 or needle not in diag:
        fail(f"{name}: expected check failure containing {needle!r}", diag)


def main():
    src, expected = build_direct()
    run_both("direct", src, expected)

    cases = random_cases()
    batch_size = 42
    for bi in range(0, len(cases), batch_size):
        batch = cases[bi:bi + batch_size]
        src, expected = build_random_batch(bi // batch_size, batch)
        run_both(f"rand{bi // batch_size}", src, expected)

    check_negative("neg_eq_types", '''(anl 1 (module negeq)
  (fn main (params) (ret u32) (effects)
    (let a (simd.eq (const u32 1) (const u32 2)))
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_arith", '''(anl 1 (module negarith)
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8 (const u32 1)))
    (let b (add a a))
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_cmp", '''(anl 1 (module negcmp)
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8 (const u32 1)))
    (let c (eq a a))
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_print", '''(anl 1 (module negprint)
  (fn main (params) (ret u32) (effects io)
    (let a (simd.splat_u8 (const u32 1)))
    (println a)
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_const", '''(anl 1 (module negconst)
  (fn main (params) (ret u32) (effects)
    (let a (const u8x16 1))
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_field_type", '''(anl 1 (module negfield)
  (type struct bad (field v u8x16))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
''', b"TYPE")

    check_negative("neg_field_store", '''(anl 1 (module negstore)
  (type struct rec (field x u32))
  (fn main (params) (ret u32) (effects)
    (let a (simd.splat_u8 (const u32 1)))
    (let r (make rec (field x a)))
    (return (const u32 0))))
''', b"TYPE")

    print(f"simd smoke ok ({len(cases)} random cases)")


if __name__ == "__main__":
    main()
