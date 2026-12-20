#!/usr/bin/env python3
"""Verify std.utf8 UTF-32BE encode/decode against Python UTF-32BE reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

vectors = [
    "",
    "A",
    "hello",
    "é",
    "€",
    "😀",
    "héllo😀€",
    "﻿",
    "line1\nline2",
    'quote " and backslash \\ end',
    "tab\tcr\r",
]
boundary = [
    "\x00",
    "\x7f",
    "\u0080",
    "߿",
    "ࠀ",
    "￿",
    "\U00010000",
    "\U0010ffff",
]
bad_hex = [
    "41",
    "410000",
    "41000000ff",
    "00d80000",
    "00dc0000",
    "00dfffff",
    "00110000",
    "ffffffff",
]

rng = random.Random(20261223)
random_strings = []
for i in range(16):
    if i % 4 == 0:
        cp = rng.randrange(0, 0xD800)
    elif i % 4 == 2:
        cp = rng.randrange(0xE000, 0x10000)
    else:
        cp = rng.randrange(0x10000, 0x110000)
    random_strings.append(chr(cp))
for _ in range(6):
    cps = []
    for _ in range(3):
        cp = rng.randrange(0, 0x110000)
        while 0xD800 <= cp <= 0xDFFF:
            cp = rng.randrange(0, 0x110000)
        cps.append(chr(cp))
    random_strings.append("".join(cps))


def anl_literal(s):
    out = []
    for ch in s:
        c = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 0x20 <= c <= 0x7E:
            out.append(ch)
        else:
            out.append("\\u{%x}" % c)
    return "".join(out)


all_strings = vectors + boundary + random_strings
src_lines = [f'''(anl 1 (module utf32betest)
  (import "{ROOT}/lib/std/utf8.anl" (only utf32be_encode utf32be_decode_or))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)''']

expected_lines = []

# Encode: compare against Python s.encode("utf-32-be").
for s in all_strings:
    esc = anl_literal(s)
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_encode "{esc}")))')
    expected_lines.append(s.encode("utf-32-be").hex())

# Encode then decode round trip.
for s in all_strings:
    esc = anl_literal(s)
    src_lines.append(
        f'    (call println_bool (str.eq (call utf32be_decode_or (call utf32be_encode "{esc}") "BAD") "{esc}"))'
    )
    expected_lines.append("true")

# Decode directly from Python reference bytes.
for s in all_strings:
    h = s.encode("utf-32-be").hex()
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_decode_or (call hex_decode_or "{h}" "BAD") "BAD")))')
    expected_lines.append(s.encode("utf-8").hex())

# Explicit codepoint boundary vectors.
for cp, want_hex in [
    (0x0000, "00000000"),
    (0x007F, "0000007f"),
    (0x0080, "00000080"),
    (0x07FF, "000007ff"),
    (0x0800, "00000800"),
    (0xFFFF, "0000ffff"),
    (0x10000, "00010000"),
    (0x10FFFF, "0010ffff"),
]:
    h = chr(cp).encode("utf-32-be").hex()
    assert h == want_hex
    src_lines.append(f'    (let v{cp:x} (call hex_decode_or "{h}" "BAD"))')
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_decode_or v{cp:x} "BAD")))')
    expected_lines.append(chr(cp).encode("utf-8").hex())
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_encode (call utf32be_decode_or v{cp:x} "BAD"))))')
    expected_lines.append(want_hex)

# U+0000 and U+FEFF decode as ordinary characters.
src_lines.append('    (let z (call hex_decode_or "00000000" "BAD"))')
src_lines.append('    (call println_string (call hex_encode (call utf32be_decode_or z "BAD")))')
expected_lines.append("00")
src_lines.append('    (call println_string (call hex_encode (call utf32be_encode (call utf32be_decode_or z "BAD"))))')
expected_lines.append("00000000")
src_lines.append('    (let bom (call hex_decode_or "0000feff" "BAD"))')
src_lines.append('    (call println_string (call hex_encode (call utf32be_decode_or bom "BAD")))')
expected_lines.append("efbbbf")
src_lines.append('    (call println_string (call hex_encode (call utf32be_encode (call utf32be_decode_or bom "BAD"))))')
expected_lines.append("0000feff")

# Invalid UTF-32BE inputs must return fallback.
for b in bad_hex:
    src_lines.append(f'    (call println_string (call utf32be_decode_or (call hex_decode_or "{b}" "BAD") "BAD"))')
    expected_lines.append("BAD")

# Invalid UTF-8 input encodes as U+FFFD (matches utf16le_encode semantics).
for b in ["ff", "c3"]:
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_encode (call hex_decode_or "{b}" "BAD"))))')
    expected_lines.append("0000fffd")

# Random vectors from Python reference independently.
for s in random_strings:
    h = s.encode("utf-32-be").hex()
    src_lines.append(f'    (call println_string (call hex_encode (call utf32be_decode_or (call hex_decode_or "{h}" "BAD") "BAD")))')
    expected_lines.append(s.encode("utf-8").hex())

src_lines.append('    (return (const u32 0))))')
tmp = Path(tempfile.mkdtemp(prefix="anlutf32be-"))
src = tmp / "utf32be.anl"
src.write_text("\n".join(src_lines) + "\n")
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "utf32be"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", out)
    print("native:", rn.stdout)
    sys.exit(1)
print("utf8 utf32be smoke ok")
