#!/usr/bin/env python3
"""Verify std.string ASCII case-insensitive substring helpers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlstringci-"))
src = tmp / "stringci.anl"

U64_MAX = 18446744073709551615


def ref_fold(b: bytes) -> bytes:
    return bytes((x + 0x20 if 0x41 <= x <= 0x5A else x) for x in b)


def ref_index_from(s: bytes, needle: bytes, start: int) -> int:
    sl = len(s)
    ml = len(needle)
    if ml == 0:
        return start if start <= sl else U64_MAX
    if start >= sl or ml > sl:
        return U64_MAX
    folded = ref_fold(needle)
    for i in range(start, sl - ml + 1):
        if ref_fold(s[i:i + ml]) == folded:
            return i
    return U64_MAX


def ref_index(s: bytes, needle: bytes) -> int:
    return ref_index_from(s, needle, 0)


def ref_contains(s: bytes, needle: bytes) -> bool:
    return ref_index(s, needle) != U64_MAX


def ref_replace(s: bytes, frm: bytes, to: bytes) -> bytes:
    if len(frm) == 0:
        return s
    out = bytearray()
    i = 0
    while i < len(s):
        if i + len(frm) <= len(s) and ref_fold(s[i:i + len(frm)]) == ref_fold(frm):
            out.extend(to)
            i += len(frm)
        else:
            out.append(s[i])
            i += 1
    return bytes(out)


lines = []
expected_lines = []


def hex_expr(b: bytes) -> str:
    return f'(call mk "{b.hex()}")'


def buf_expr(b: bytes) -> str:
    assert len(b) <= 6
    bs = list(b) + [0] * (6 - len(b))
    return (
        "(call mk_buf "
        + " ".join(f"(const u32 {x})" for x in bs)
        + f" (const u64 {len(b)}))"
    )


def add_contains(s: bytes, needle: bytes, expected=None, buf=False):
    want = ref_contains(s, needle) if expected is None else expected
    assert want == ref_contains(s, needle)
    enc = buf_expr if buf else hex_expr
    lines.append(f'    (call println_string (call p_contains {enc(s)} {enc(needle)}))')
    expected_lines.append("1" if want else "0")


def add_index(s: bytes, needle: bytes, expected=None):
    want = ref_index(s, needle) if expected is None else expected
    assert want == ref_index(s, needle)
    lines.append(
        f'    (call println_string (call p_index {hex_expr(s)} {hex_expr(needle)}))'
    )
    expected_lines.append(str(want))


def add_from(s: bytes, needle: bytes, start: int, expected=None, buf=False):
    want = ref_index_from(s, needle, start) if expected is None else expected
    assert want == ref_index_from(s, needle, start)
    enc = buf_expr if buf else hex_expr
    lines.append(
        f'    (call println_string (call p_from {enc(s)} {enc(needle)} (const u64 {start})))'
    )
    expected_lines.append(str(want))


def add_replace(s: bytes, frm: bytes, to: bytes, expected=None, buf=False):
    want = ref_replace(s, frm, to)
    if expected is not None:
        assert want == expected
    enc = buf_expr if buf else hex_expr
    lines.append(
        f'    (call println_string (call p_replace {enc(s)} {enc(frm)} {enc(to)}))'
    )
    expected_lines.append(want.hex())


# contains_ignore_case fixed cases.
for s, needle, expected in [
    ("Hello World", "world", True),
    ("Hello World", "WORLD", True),
    ("Hello", "xyz", False),
    ("abc", "", True),
    ("", "", True),
    ("", "a", False),
]:
    add_contains(s.encode(), needle.encode(), expected)

# index_of_ignore_case fixed cases.
for s, needle, expected in [
    ("aBcAbC", "abc", 0),
    ("xxABCyyabc", "abc", 2),
    ("abc", "z", U64_MAX),
    ("ab", "", 0),
    ("", "a", U64_MAX),
]:
    add_index(s.encode(), needle.encode(), expected)

# index_of_ignore_case_from fixed cases.
for s, needle, start, expected in [
    ("abcABCabc", "abc", 1, 3),
    ("abcABCabc", "abc", 6, 6),
    ("abc", "abc", 3, U64_MAX),
    ("abc", "", 2, 2),
    ("abc", "", 3, 3),
    ("abc", "", 4, U64_MAX),
]:
    add_from(s.encode(), needle.encode(), start, expected)

# replace_all_ignore_case fixed cases.
for s, frm, to, expected in [
    ("FooBarFOO", "foo", "x", b"xBarx"),
    ("aaa", "A", "b", b"bbb"),
    ("abc", "", "X", b"abc"),
    ("aaaa", "aa", "b", b"bb"),
    ("Hello", "l", "LL", b"HeLLLLo"),
    ("abc", "z", "Q", b"abc"),
    ("", "a", "b", b""),
    ("abc", "abc", "", b""),
]:
    add_replace(s.encode(), frm.encode(), to.encode(), expected)

# Non-ASCII bytes compare exactly; only A-Z fold. Inputs are built with strbuf
# in the generated AnLang program (mk_buf uses std.strbuf.append_byte).
E_ACUTE_UTF8 = b"\xc3\xa9"
E_UPPER_UTF8 = b"\xc3\x89"
RAW_E9 = b"\xe9"
add_contains(E_ACUTE_UTF8, E_ACUTE_UTF8, buf=True)
add_contains(E_ACUTE_UTF8, E_UPPER_UTF8, buf=True)
add_contains(E_ACUTE_UTF8, RAW_E9, buf=True)
add_contains(E_ACUTE_UTF8 + RAW_E9, RAW_E9, buf=True)
add_index(E_ACUTE_UTF8, E_UPPER_UTF8)
add_from(RAW_E9 + b"A" + RAW_E9 + b"b", RAW_E9 + b"a", 0, buf=True)
add_from(RAW_E9 + b"A" + RAW_E9 + b"b", RAW_E9 + b"a", 1, buf=True)
add_replace(b"a" + E_ACUTE_UTF8 + b"E" + RAW_E9, E_ACUTE_UTF8, b"Z", b"aZE" + RAW_E9, buf=True)
add_replace(RAW_E9 + b"A" + RAW_E9 + b"b", RAW_E9 + b"a", b"X", b"X" + RAW_E9 + b"b", buf=True)
add_replace(E_ACUTE_UTF8 + E_UPPER_UTF8, E_UPPER_UTF8, b"Q", E_ACUTE_UTF8 + b"Q", buf=True)

# Fixed-seed randomized cases; all four helpers compared against the reference.
rng = random.Random(20261220)
ascii_letters = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
mixed_alphabet = ascii_letters + b"0123456789-_ " + b"\xc3\xa9\xe9"


def toggle_ascii(b: bytes) -> bytes:
    out = bytearray()
    for x in b:
        if 0x41 <= x <= 0x5A:
            out.append(x + 0x20)
        elif 0x61 <= x <= 0x7A:
            out.append(x - 0x20)
        else:
            out.append(x)
    return bytes(out)


for idx in range(80):
    alphabet = ascii_letters if idx % 2 == 0 else mixed_alphabet
    slen = rng.randrange(0, 81)
    s = bytes(rng.choice(alphabet) for _ in range(slen))
    if rng.random() < 0.5 and len(s) > 0:
        nlen = rng.randrange(0, min(8, len(s)) + 1)
        pos = rng.randrange(0, len(s) - nlen + 1)
        needle = toggle_ascii(s[pos:pos + nlen])
    else:
        needle = bytes(rng.choice(alphabet) for _ in range(rng.randrange(0, 9)))
    if rng.random() < 0.5 and len(s) > 0:
        flen = rng.randrange(1, min(6, len(s)) + 1)
        pos = rng.randrange(0, len(s) - flen + 1)
        frm = toggle_ascii(s[pos:pos + flen])
    else:
        frm = bytes(rng.choice(alphabet) for _ in range(rng.randrange(0, 7)))
    to = bytes(rng.choice(alphabet) for _ in range(rng.randrange(0, 7)))
    start = rng.randrange(0, len(s) + 3)
    add_contains(s, needle)
    add_index(s, needle)
    add_from(s, needle, start)
    add_replace(s, frm, to)

HEADER = f'''(anl 1 (module stringci)
  (import "{ROOT}/lib/std/string.anl" (only contains_ignore_case index_of_ignore_case index_of_ignore_case_from replace_all_ignore_case println_string format_u64))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or hex_encode))
  (import "{ROOT}/lib/std/strbuf.anl" (only new append_byte finish free))
  (fn mk (params (h string)) (ret string) (effects alloc)
    (return (call hex_decode_or h "<FAIL>")))
  (fn sb_new (params (cap u64)) (ret i64) (effects alloc)
    (return (call new cap)))
  (fn sb_append_byte (params (h i64) (b u32)) (ret bool) (effects alloc)
    (return (call append_byte h b)))
  (fn sb_finish (params (h i64)) (ret string) (effects alloc)
    (return (call finish h)))
  (fn sb_free (params (h i64)) (ret unit) (effects alloc)
    (call free h)
    (return (const unit)))
  (fn mk_buf
    (params (b0 u32) (b1 u32) (b2 u32) (b3 u32) (b4 u32) (b5 u32) (n u64))
    (ret string) (effects alloc)
    (let h (call sb_new (add n (const u64 4))))
    (let ok (const bool true))
    (if (gt n (const u64 0)) (do (set ok (call sb_append_byte h b0))) (do))
    (if (gt n (const u64 1)) (do (set ok (call sb_append_byte h b1))) (do))
    (if (gt n (const u64 2)) (do (set ok (call sb_append_byte h b2))) (do))
    (if (gt n (const u64 3)) (do (set ok (call sb_append_byte h b3))) (do))
    (if (gt n (const u64 4)) (do (set ok (call sb_append_byte h b4))) (do))
    (if (gt n (const u64 5)) (do (set ok (call sb_append_byte h b5))) (do))
    (let out (call sb_finish h))
    (call sb_free h)
    (return out))
  (fn p_contains (params (a string) (b string)) (ret string) (effects)
    (if (call contains_ignore_case a b) (do (return "1")) (do))
    (return "0"))
  (fn p_index (params (a string) (b string)) (ret string) (effects)
    (return (call format_u64 (call index_of_ignore_case a b))))
  (fn p_from (params (a string) (b string) (start u64)) (ret string) (effects)
    (return (call format_u64 (call index_of_ignore_case_from a b start))))
  (fn p_replace (params (a string) (b string) (c string)) (ret string) (effects alloc)
    (return (call hex_encode (call replace_all_ignore_case a b c))))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + chr(10).join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run and the native backend
# limits each function to 2048 temporaries, so run both over chunks of 30
# cases and concatenate stdout.
CHUNK = 30
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_text = make_source(lines[start:start + CHUNK])
    chunk_src = tmp / f"stringci_{start}.anl"
    chunk_src.write_text(chunk_text, encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)
    exe = tmp / f"stringci_{start}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        print("native:", rn.stdout); print("expected:", chunk_expected)
        print(rn.stderr.decode()); sys.exit(1)
    native_out.extend(rn.stdout)

if bytes(interp_out) != expected or bytes(native_out) != expected:
    print("interp:", bytes(interp_out)); print("native:", bytes(native_out)); print("expected:", expected)
    sys.exit(1)
print("string ignore-case smoke ok")
