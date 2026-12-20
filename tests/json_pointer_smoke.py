#!/usr/bin/env python3
"""Verify std.json RFC 6901 JSON Pointer helpers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anljsonp-"))
src = tmp / "jsonpointer.anl"
FB = b"FB"


def ref_escape(token: bytes) -> bytes:
    return token.replace(b"~", b"~0").replace(b"/", b"~1")


def ref_unescape(token: bytes):
    if b"\x00" in token:
        return None
    out = bytearray()
    i = 0
    while i < len(token):
        c = token[i]
        if c == 0x7E:
            if i + 1 >= len(token):
                return None
            n = token[i + 1]
            if n == 0x30:
                out.append(0x7E)
            elif n == 0x31:
                out.append(0x2F)
            else:
                return None
            i += 2
        else:
            out.append(c)
            i += 1
    return bytes(out)


def ref_pointer_valid(pointer: bytes) -> bool:
    if b"\x00" in pointer:
        return False
    if pointer == b"":
        return True
    if pointer[0] != 0x2F:
        return False
    i = 0
    while i < len(pointer):
        if pointer[i] == 0x7E:
            if i + 1 >= len(pointer) or pointer[i + 1] not in (0x30, 0x31):
                return False
            i += 2
        else:
            i += 1
    return True


def ref_join(pointer: bytes, token: bytes) -> bytes:
    if not ref_pointer_valid(pointer) or b"\x00" in token:
        return FB
    return pointer + b"/" + ref_escape(token)


lines = []
expected_lines = []


def add(call_expr, expected):
    lines.append(f"    (call println_string {call_expr})")
    expected_lines.append(expected.hex())


def add_escape(name, token: bytes, expected=None):
    want = ref_escape(token) if expected is None else expected
    add(f'(call esc_case "{token.hex()}")', want)


def add_unescape(name, token: bytes, expected=None):
    if expected is None:
        ref = ref_unescape(token)
        want = FB if ref is None else ref
    else:
        want = expected
    add(f'(call unesc_case "{token.hex()}")', want)


def add_join(name, pointer: bytes, token: bytes, expected=None):
    want = ref_join(pointer, token) if expected is None else expected
    add(f'(call join_case "{pointer.hex()}" "{token.hex()}")', want)


# pointer_escape examples
for name, s in [
    ("empty", ""),
    ("slash", "a/b"),
    ("tilde", "m~n"),
    ("tilde1", "~1"),
    ("tilde0_slash", "~0/"),
    ("slash_tilde", "/~"),
    ("plain", "abc"),
    ("utf8_space", "a b 中文 é 😀"),
]:
    tok = s.encode("utf-8")
    add_escape(name, tok)

# pointer_unescape_or examples
for name, s, expected in [
    ("a~1b", "a~1b", b"a/b"),
    ("m~0n", "m~0n", b"m~n"),
    ("~01", "~01", b"~1"),
    ("~00~1", "~00~1", b"~0/"),
    ("empty", "", b""),
    ("~1~0", "~1~0", b"/~"),
    ("dangling", "~", None),
    ("bad_~2", "~2", None),
    ("trailing", "a~", None),
    ("bad_~9", "x~9y", None),
]:
    tok = s.encode("utf-8")
    add_unescape(name, tok, FB if expected is None else expected)

# NUL cases constructed through json.unescape_or on a backslash-u0000 literal.
add('(call nul_esc)', ref_escape(b"\x00"))
add('(call nul_unesc)', FB)
add('(call nul_mid_esc)', ref_escape(b"a\x00b"))
add('(call nul_mid_unesc)', FB)
add('(call nul_join_token)', FB)
add('(call nul_join_pointer)', FB)
add_escape("raw_nul", b"a\x00b")
add_unescape("raw_nul", b"a\x00b", FB)
add_join("nul_pointer", b"\x00", b"b", FB)
add_join("nul_token", b"/a", b"\x00", FB)

# pointer_join_or examples
for name, pointer, token, expected in [
    ("empty_a/b", "", "a/b", b"/a~1b"),
    ("a/b_c~d/e", "/a/b", "c~d/e", b"/a/b/c~0d~1e"),
    ("empty_empty", "", "", b"/"),
    ("slash_empty", "/", "", b"//"),
    ("slash_a", "/", "a", b"//a"),
    ("slashslash_empty", "//", "", b"///"),
    ("foo_0_1", "/foo/0", "1", b"/foo/0/1"),
    ("no_leading_slash", "a", "b", FB),
    ("inner_slash", "a/b", "b", FB),
    ("dangling_tilde", "/ok/~", "b", FB),
    ("bad_~2", "/x~2", "b", FB),
]:
    add_join(name, pointer.encode("utf-8"), token.encode("utf-8"), expected)

# RFC 6901 section 5 example pointer and per-token unescape.
rfc_pointer = b'/a~1b/m~0n/c%d/e^f/g|h/i\\j/k"l/'
rfc_tokens = rfc_pointer.split(b"/")[1:]
rfc_values = [b"a/b", b"m~n", b"c%d", b"e^f", b"g|h", b"i\\j", b'k"l', b""]
assert len(rfc_tokens) == len(rfc_values)
for i, (rtok, rval) in enumerate(zip(rfc_tokens, rfc_values)):
    add_unescape(f"rfc_tok_{i}", rtok, rval)
for seg, val in [
    (b"a~1b", b"a/b"),
    (b"m~0n", b"m~n"),
    (b" ", b" "),
    (b"c%d", b"c%d"),
    (b"e^f", b"e^f"),
    (b"g|h", b"g|h"),
    (b"i\\j", b"i\\j"),
    (b'k"l', b'k"l'),
    (b"", b""),
]:
    add_unescape("rfc_seg", seg, val)
# The empty pointer "" has no tokens (not split into one empty token).
add_join("rfc_build", b"", b"a/b")
for partial, tok in zip([b"", b"/a~1b", b"/a~1b/m~0n"], [b"a/b", b"m~n", b"c%d"]):
    add_join("rfc_build", partial, tok, ref_join(partial, tok))

# UTF-8 non-ASCII and consecutive tildes.
for tok in [
    "中文/é~😀".encode("utf-8"),
    b"~~",
    b"~0~1",
    b"~10",
    b"~01",
    b"/~/~",
]:
    add_escape("utf8_consecutive", tok)
    add_unescape("escaped_valid", ref_escape(tok), tok)
add_unescape("consecutive_~~", b"~~", FB)
add_unescape("consecutive_~0~1", b"~0~1", b"~/")
add_unescape("consecutive_~10", b"~10", b"/0")
add_escape("utf8_only", "日本語éü".encode("utf-8"))
add_unescape("utf8_only", ref_escape("日本語éü".encode("utf-8")), "日本語éü".encode("utf-8"))

# Fixed-seed randomized tokens: 150 tokens over ~ / aZ09 . space and non-ASCII.
rng = random.Random(20261220)
chars = ["~", "/", "a", "Z", "0", "9", ".", " ", "é", "中", "😀", "ü"]
pointers = [b"", b"/", b"/a~1b", b"/foo/0", b"/x~0y/z", b"/m~0n", b"/ "]
for idx in range(150):
    length = rng.randrange(0, 14)
    tok = "".join(rng.choice(chars) for _ in range(length)).encode("utf-8")
    add_escape(f"rand_esc_{idx}", tok)
    add_unescape(f"rand_unesc_{idx}", ref_escape(tok), tok)
    pointer = rng.choice(pointers)
    add_join(f"rand_join_{idx}", pointer, tok, ref_join(pointer, tok))

HEADER = f'''(anl 1 (module jsonpointer)
  (import "{ROOT}/lib/std/json.anl" (only pointer_escape pointer_unescape_or pointer_join_or unescape_or))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn nul_token (params) (ret string) (effects alloc)
    (return (call unescape_or (call hex_decode_or "5c7530303030" "<FAIL>") "<FAIL>")))
  (fn nul_mid_token (params) (ret string) (effects alloc)
    (return (call unescape_or (call hex_decode_or "615c753030303062" "<FAIL>") "<FAIL>")))
  (fn esc_case (params (t string)) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_escape (call hex_decode_or t "<FAIL>")))))
  (fn unesc_case (params (t string)) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_unescape_or (call hex_decode_or t "<FAIL>") "FB"))))
  (fn join_case (params (p string) (t string)) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_join_or (call hex_decode_or p "<FAIL>") (call hex_decode_or t "<FAIL>") "FB"))))
  (fn nul_esc (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_escape (call nul_token)))))
  (fn nul_unesc (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_unescape_or (call nul_token) "FB"))))
  (fn nul_mid_esc (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_escape (call nul_mid_token)))))
  (fn nul_mid_unesc (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_unescape_or (call nul_mid_token) "FB"))))
  (fn nul_join_token (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_join_or "/a" (call nul_token) "FB"))))
  (fn nul_join_pointer (params) (ret string) (effects alloc)
    (return (call hex_encode (call pointer_join_or (call nul_token) "b" "FB"))))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + chr(10).join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run, so run it over
# chunks of 80 cases and concatenate stdout; the native binary runs all.
CHUNK = 80
interp_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_src = tmp / f"jsonpointer_{start}.anl"
    chunk_src.write_text(make_source(lines[start:start + CHUNK]), encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)

exe = tmp / "jsonpointer"
src.write_text(make_source(lines), encoding="utf-8")
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or bytes(interp_out) != expected or rn.stdout != expected:
    print("interp:", bytes(interp_out)); print("native:", rn.stdout); print("expected:", expected)
    print(rn.stderr.decode()); sys.exit(1)
print("json pointer smoke ok")
