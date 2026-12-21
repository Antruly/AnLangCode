#!/usr/bin/env python3
"""Verify std.utf8 Unicode case mapping/property helpers against Python unicodedata."""
import random
import subprocess
import sys
import tempfile
import time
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

CATEGORIES = [
    "Cn", "Lu", "Ll", "Lt", "Lm", "Lo", "Mn", "Mc", "Me",
    "Nd", "Nl", "No", "Pc", "Pd", "Ps", "Pe", "Pi",
    "Pf", "Po", "Sm", "Sc", "Sk", "So", "Zs", "Zl",
    "Zp", "Cc", "Cf", "Cs", "Co",
]
CATEGORY_CODE = {name: index for index, name in enumerate(CATEGORIES)}


def ref_props(cp: int):
    if cp > 0x10FFFF:
        return (0, False, False, False, False, False, False, False)
    valid = not (0xD800 <= cp <= 0xDFFF)
    ch = chr(cp)
    cat = CATEGORY_CODE[unicodedata.category(ch)]
    alpha = ch.isalpha()
    numeric = ch.isnumeric()
    upper = ch.isupper()
    lower = ch.islower()
    ws = cp in WHITESPACE
    control = unicodedata.category(ch) == "Cc"
    return (cat, valid, ws, control, alpha, numeric, upper, lower)


# Fixed vectors: ASCII, Latin-1, Latin extended, Greek, Cyrillic, Arabic,
# Hebrew, Devanagari, CJK, Hangul, combining marks, symbols, emoji,
# supplementary letters, format/private-use/surrogates/unassigned/invalid.
FIXED_CPS = [
    0x00, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x1C, 0x1F, 0x20, 0x21, 0x24,
    0x28, 0x29, 0x2B, 0x30, 0x41, 0x5E, 0x5F, 0x61, 0x7F, 0x85,
    0xA0, 0xA1, 0xAA, 0xB2, 0xB5, 0xBA, 0xBC, 0xBF, 0xC0, 0xD7, 0xDF,
    0xE9, 0xF7, 0xFF, 0x100, 0x101, 0x130, 0x152, 0x1C4, 0x1C5, 0x1C6,
    0x1E9E, 0x2B0, 0x2B9,
    0x345, 0x391, 0x3A3, 0x3B1, 0x3C2, 0x3C3, 0x400, 0x401, 0x410,
    0x430, 0x451, 0x483,
    0x5B0, 0x5D0, 0x627, 0x644, 0x64B, 0x660, 0x661,
    0x903, 0x915, 0x93C, 0x966,
    0x1680, 0x1FBF,
    0x2000, 0x2007, 0x200A, 0x200B, 0x200D, 0x2014, 0x2018, 0x201D,
    0x2026, 0x2028, 0x2029, 0x202F, 0x205F, 0x20AC, 0x20DD, 0x2192,
    0x2160, 0x2170, 0x24B6, 0x24D0, 0x2603, 0x3000, 0x3005, 0x3042,
    0x30A2, 0x4E00, 0x4E8C, 0xAC00,
    0xD800, 0xDFFF, 0xE000, 0xF8FF, 0xFE00, 0xFEFF,
    0xFFFD, 0xFFFF,
    0x10400, 0x10428, 0x1D400, 0x1D41A, 0x1F1E6, 0x1F600,
    0x10FFFE, 0x10FFFF, 0x110000, 0xFFFFFFFF,
] + sorted(WHITESPACE)
# Deduplicate while preserving order.
_seen = set()
FIXED_CPS = [cp for cp in FIXED_CPS if not (cp in _seen or _seen.add(cp))]

# Every general category code is represented by the fixed vectors.
_covered = {ref_props(cp)[0] for cp in FIXED_CPS if cp <= 0x10FFFF}
assert len(_covered) == 30, sorted(set(range(30)) - _covered)
# White_Space set is complete.
assert all(ref_props(cp)[2] for cp in WHITESPACE)
assert not ref_props(0x1C)[2] and not ref_props(0x200B)[2]

rng = random.Random(20261221)
RANDOM_CPS = []
for idx in range(120):
    if idx % 5 == 0:
        RANDOM_CPS.append(rng.randrange(0x110000, 0x100000000))
    else:
        cp = rng.randrange(0, 0x110000)
        RANDOM_CPS.append(cp)
CP_CASES = [(cp, ref_props(cp)) for cp in FIXED_CPS + RANDOM_CPS]


def decode_strict(data: bytes, i: int):
    n = len(data)
    b = data[i]
    if b < 0x80:
        return b, 1
    if 0xC2 <= b <= 0xDF:
        if i + 1 < n and 0x80 <= data[i + 1] <= 0xBF:
            return ((b & 0x1F) << 6) | (data[i + 1] & 0x3F), 2
        return None
    if 0xE0 <= b <= 0xEF:
        if i + 2 >= n:
            return None
        b1 = data[i + 1]
        b2 = data[i + 2]
        if not (0x80 <= b2 <= 0xBF):
            return None
        if b == 0xE0:
            ok1 = 0xA0 <= b1 <= 0xBF
        elif b == 0xED:
            ok1 = 0x80 <= b1 <= 0x9F
        else:
            ok1 = 0x80 <= b1 <= 0xBF
        if not ok1:
            return None
        cp = ((b & 0x0F) << 12) | ((b1 & 0x3F) << 6) | (b2 & 0x3F)
        if cp < 0x800:
            return None
        return cp, 3
    if 0xF0 <= b <= 0xF4:
        if i + 3 >= n:
            return None
        b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
        if not (0x80 <= b2 <= 0xBF and 0x80 <= b3 <= 0xBF):
            return None
        if b == 0xF0:
            ok1 = 0x90 <= b1 <= 0xBF
        elif b == 0xF4:
            ok1 = 0x80 <= b1 <= 0x8F
        else:
            ok1 = 0x80 <= b1 <= 0xBF
        if not ok1:
            return None
        cp = ((b & 0x07) << 18) | ((b1 & 0x3F) << 12) | ((b2 & 0x3F) << 6) | (b3 & 0x3F)
        if cp < 0x10000 or cp > 0x10FFFF:
            return None
        return cp, 4
    return None


def ref_simple_cp(ch: str, which: str) -> int:
    mapped = ch.upper() if which == "upper" else ch.lower() if which == "lower" else ch.casefold()
    return ord(mapped) if len(mapped) == 1 else ord(ch)


def ref_case(data: bytes, which: str) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        dec = decode_strict(data, i)
        if dec is None:
            out.append(data[i])
            i += 1
            continue
        cp, width = dec
        mapped = ref_simple_cp(chr(cp), which)
        out.extend(chr(mapped).encode("utf-8"))
        i += width
    return bytes(out)


def ref_trim(data: bytes) -> bytes:
    n = len(data)
    i = 0
    start = n
    end = 0
    while i < n:
        dec = decode_strict(data, i)
        if dec is None:
            width = 1
            ws = False
        else:
            cp, width = dec
            ws = cp in WHITESPACE
        if not ws:
            if start == n:
                start = i
            end = i + width
        i += width
    if start == n:
        return b""
    return data[start:end]


# Explicit vector sanity checks against known Unicode simple mappings.
assert ref_case("Straße".encode(), "upper") == "STRAßE".encode()
assert ref_case("ß".encode(), "upper") == "ß".encode()
assert ref_case("İ".encode(), "lower") == "İ".encode()
assert ref_case("ẞ".encode(), "lower") == "ß".encode()
assert ref_case("ς".encode(), "fold") == "σ".encode()
assert ref_case("㐀".encode(), "upper") == "㐀".encode()
assert ref_case("\U00010428".encode(), "upper") == "\U00010400".encode()
assert ref_trim(b" \xff hi \xc3 ") == b"\xff hi \xc3"
assert ref_trim("  　hi  ".encode()) == b"hi"
assert ref_trim(b" \t\n") == b""

TRANSFORM_CASES = [
    b"",
    b"Hello, World! 123",
    "éÉßµÿŸœŒæÆ".encode(),
    "αβγδεζηθικλμνξοπρστυφχψω ΑΒΓΔ Σσς ΆΈΉ".encode(),
    "Привет мир Ёё".encode(),
    "日本語 中文 한국어".encode(),
    "مرحبا بالعالم ١٢٣".encode(),
    "á é́ ́ ̈".encode(),
    "ǅǄǆ ǈǇǉ".encode(),
    "ß ẞ İ ı ſ".encode(),
    "Ⅰⅰ Ⓐⓐ".encode(),
    "\U00010400\U00010428 \U0001D400\U0001D41A".encode(),
    "Straße—Ольга—Ελλάδα—日本語—مرحبا—😀".encode(),
    b"a\x00b",
    # Malformed UTF-8: invalid bytes are copied unchanged, valid runs still map.
    b"a\xffb",
    b"\xc3\x28",
    b"\xe2\x82",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\x80ABC",
    b"ABCDEF\xc3\xa9\xffXYZ",
    b"\xc2\x80\xc2\xa9",
    b"\xf0\x9f\x98\x80\xc3\xa9",
]

TRIM_CASES = [
    b"",
    b"   ",
    b"  hello \t\n",
    "  　hi   ".encode(),
    "　a　b　".encode(),
    "".join(chr(cp) for cp in sorted(WHITESPACE)).encode(),
    "     　x ".encode(),
    b"\xffabc\xff",
    b" \xff hi \xc3 ",
    b"   \xff   ",
    b"\x80",
    b"\x00 hi \x00",
]


def hex_expr(data: bytes) -> str:
    return f'(call hex_decode_or "{data.hex()}" "")'


def addl_call(fn: str, arg_expr: str, out: str) -> str:
    return f"    (call {out} (call {fn} {arg_expr}))"


def render_program(cp_cases, transform_cases, trim_cases, mod_name):
    lines = [
        f'(anl 1 (module {mod_name})',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only category is_valid_codepoint is_whitespace is_control is_alphabetic is_numeric is_upper is_lower to_upper to_lower fold_case trim_whitespace))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u32))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
    ]
    group_names = []
    for gi in range(0, len(cp_cases), 10):
        group = cp_cases[gi:gi + 10]
        gname = f"p{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for cp, _ in group:
            u32 = f"(const u32 {cp})"
            lines.append(f'    (call println_u32 (call category {u32}))')
            for fn in ("is_valid_codepoint", "is_whitespace", "is_control",
                       "is_alphabetic", "is_numeric", "is_upper", "is_lower"):
                lines.append(f'    (call println_bool (call {fn} {u32}))')
        lines.append('    (return (const unit)))')
    all_calls = []
    for data in transform_cases:
        expr = hex_expr(data)
        for which, fn in (("upper", "to_upper"), ("lower", "to_lower"), ("fold", "fold_case")):
            all_calls.append(
                f'    (call println_string (call hex_encode (call {fn} {expr})))'
            )
    for data in trim_cases:
        all_calls.append(
            f'    (call println_string (call hex_encode (call trim_whitespace {hex_expr(data)})))'
        )
    for gi in range(0, len(all_calls), 24):
        gname = f"t{gi // 24}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        lines.extend(all_calls[gi:gi + 24])
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for gname in group_names:
        lines.append(f'    (call {gname})')
    lines.append('    (return (const u32 0)))')
    lines.append(')')
    return "\n".join(lines) + "\n"


def render_expected(cp_cases, transform_cases, trim_cases):
    lines = []
    for cp, (cat, valid, ws, control, alpha, numeric, upper, lower) in cp_cases:
        lines.append(str(cat))
        for flag in (valid, ws, control, alpha, numeric, upper, lower):
            lines.append("true" if flag else "false")
    for data in transform_cases:
        for which in ("upper", "lower", "fold"):
            lines.append(ref_case(data, which).hex())
    for data in trim_cases:
        lines.append(ref_trim(data).hex())
    return ("\n".join(lines) + "\n").encode()


def run_cmd(cmd, timeout=180):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


tmp = Path(tempfile.mkdtemp(prefix="unicode-case-"))

# Interpreter runs a representative vector subset (chunked to stay below the
# interpreter step limit and avoid interpreter temp-scan overhead); native runs
# the full fixed + random vector set.
INTERP_CPS = [
    0x09, 0x1C, 0x20, 0x30, 0x41, 0x61, 0x5F, 0x21, 0x7F, 0xA0,
    0xB2, 0xDF, 0xE9, 0x130, 0x1C5, 0x2B0, 0x345, 0x391, 0x3C2, 0x430,
    0x483, 0x627, 0x660, 0x903, 0x20DD, 0x4E00, 0x2160, 0x24B6, 0x2603,
    0x200B, 0x2028, 0x2029, 0xD800, 0xE000, 0x10428, 0x1F600, 0x10FFFF,
    0x110000,
]
INTERP_CP_CASES = [(cp, ref_props(cp)) for cp in INTERP_CPS]
INTERP_TRANSFORM_CASES = [
    b"Hello, World! 123",
    "éÉßαΣςПривет".encode(),
    "ǅǄǆ Ⅰⅰ Ⓐⓐ".encode(),
    "a\u0301 مرحبا 日本".encode(),
    "\U00010428\U00010400".encode(),
    b"a\xffb\xc3(",
]
INTERP_TRIM_CASES = [
    b"  hello \t\n",
    "\u00a0\u2003hi\u3000".encode(),
    b" \xff hi \xc3 ",
    "".join(chr(cp) for cp in sorted(WHITESPACE)).encode(),
]

interp_chunks = []
for i in range(0, len(INTERP_CP_CASES), 20):
    interp_chunks.append((INTERP_CP_CASES[i:i + 20], [], []))
for i in range(0, len(INTERP_TRANSFORM_CASES), 3):
    interp_chunks.append(([], INTERP_TRANSFORM_CASES[i:i + 3], []))
for i in range(0, len(INTERP_TRIM_CASES), 4):
    interp_chunks.append(([], [], INTERP_TRIM_CASES[i:i + 4]))

for idx, (cp_chunk, tr_chunk, tm_chunk) in enumerate(interp_chunks):
    chunk_src = tmp / f"case_interp_{idx}.anl"
    chunk_src.write_text(render_program(cp_chunk, tr_chunk, tm_chunk, f"unicodecasetest{idx}"))
    chunk_expected = render_expected(cp_chunk, tr_chunk, tm_chunk)
    ri = run_cmd([str(ANLANG), "run", str(chunk_src)])
    if ri.returncode != 0:
        print(f"interpreter chunk {idx} failed")
        print(ri.stderr.decode())
        sys.exit(1)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if out != chunk_expected:
        print(f"interpreter chunk {idx} mismatch")
        gl = out.splitlines()
        el = chunk_expected.splitlines()
        for i, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", i, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)

# Native: full fixed + random vector set in one binary.
src = tmp / "case.anl"
src.write_text(render_program(CP_CASES, TRANSFORM_CASES, TRIM_CASES, "unicodecasetest"))
expected = render_expected(CP_CASES, TRANSFORM_CASES, TRIM_CASES)
exe = tmp / "case"
rb = run_cmd([str(ANLANG), "build", str(src), "-o", str(exe)])
if rb.returncode != 0:
    print("native build failed")
    print(rb.stderr.decode())
    sys.exit(1)
rn = run_cmd([str(exe)])
if rn.returncode != 0 or rn.stdout != expected:
    print("native mismatch")
    print("stderr:", rn.stderr.decode())
    gl = rn.stdout.splitlines()
    el = expected.splitlines()
    for i, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("line", i, "got:", a, "expected:", b)
            break
    else:
        print("line count got", len(gl), "expected", len(el))
    sys.exit(1)

# Performance sanity (native): binary search is O(log table) per code point and
# case mapping is linear in input length.  A per-character linear table scan
# would make 144k non-ASCII code points take seconds.
PERF_BASE = "Straße—Ольга—Ελλάδα—日本語—مرحبا—😀ÁÉÍÓÚ"
perf_src = tmp / "perf.anl"
perf_src.write_text(
    f'''(anl 1 (module unicodecaseperf)
  (import "{ROOT}/lib/std/utf8.anl" (only fold_case char_count is_alphabetic))
  (import "{ROOT}/lib/std/string.anl" (only repeat))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (fn timed_fold
    (params (s string) (iters u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let acc (const u64 0))
    (let k (const u64 0))
    (while (lt k iters) (do
      (let out (call fold_case s))
      (set acc (add acc (call char_count out)))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return acc))
  (fn timed_prop
    (params (count u64)) (ret u64) (effects io alloc)
    (let t0 (call monotonic_ns))
    (let k (const u64 0))
    (let hits (const u64 0))
    (while (lt k count) (do
      (let cp (cast wrap u32 (band (mul k (const u64 37)) (const u64 65535))))
      (if (call is_alphabetic cp) (do (set hits (add hits (const u64 1)))) (do))
      (set k (add k (const u64 1)))))
    (let t1 (call monotonic_ns))
    (call println_u64 (sub t1 t0))
    (return hits))
  (fn main (params) (ret u32) (effects io alloc)
    (let base (call hex_decode_or "{PERF_BASE.encode().hex()}" ""))
    (let small (call repeat base (const u64 400)))
    (let large (call repeat base (const u64 1600)))
    (let big (call repeat base (const u64 4000)))
    (call println_u64 (call char_count small))
    (call println_u64 (call char_count large))
    (call println_u64 (call char_count big))
    (call println_u64 (call timed_fold small (const u64 3)))
    (call println_u64 (call timed_fold large (const u64 3)))
    (call println_u64 (call timed_fold big (const u64 1)))
    (call println_u64 (call timed_prop (const u64 20000)))
    (return (const u32 0)))
)
'''
)
perf_exe = tmp / "perf"
rb = run_cmd([str(ANLANG), "build", str(perf_src), "-o", str(perf_exe)])
if rb.returncode != 0:
    print("perf build failed")
    print(rb.stderr.decode())
    sys.exit(1)
t_wall = time.monotonic()
rp = run_cmd([str(perf_exe)])
if rp.returncode != 0:
    print("perf run failed")
    print(rp.stderr.decode())
    sys.exit(1)
wall = time.monotonic() - t_wall
# Output ordering: 3 char counts, then (ns, acc) for small/large/big folds,
# then prop ns, prop hits.
nums = [int(x) for x in rp.stdout.decode().splitlines()]
if len(nums) != 11:
    print("unexpected perf output:", rp.stdout.decode())
    sys.exit(1)
small_chars, large_chars, big_chars = nums[0], nums[1], nums[2]
small_ns, small_acc = nums[3], nums[4]
large_ns, large_acc = nums[5], nums[6]
big_ns, big_acc = nums[7], nums[8]
prop_ns, prop_hits = nums[9], nums[10]
assert large_chars == small_chars * 4
assert big_chars == small_chars * 10
assert small_acc == small_chars * 3
assert large_acc == large_chars * 3
assert big_acc == big_chars
assert prop_hits > 0
if big_ns >= 1_500_000_000:
    print(f"case-fold too slow: {big_ns} ns for {big_chars} code points")
    sys.exit(1)
if large_ns > small_ns * 12 + 5_000_000:
    print(f"case-fold not linear: small={small_ns} ns large={large_ns} ns")
    sys.exit(1)
if prop_ns >= 1_000_000_000:
    print(f"property lookup too slow: {prop_ns} ns for 20000 lookups")
    sys.exit(1)
print(
    f"performance sanity ok: fold {big_chars} cps in {big_ns} ns, "
    f"linearity {small_ns}->{large_ns} ns, props {prop_ns} ns, wall {wall:.3f} s"
)
print("unicode case smoke ok")
