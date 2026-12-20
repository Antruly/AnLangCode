#!/usr/bin/env python3
"""Verify std.utf8 UTF-16BE encode/decode against Python UTF-16BE reference."""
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
boundary = ["\U00010000", "\U0010ffff", "￿"]
bad_hex = ["41", "d83d", "d83d0041", "d83dd83d", "de00", "dc00d800"]

rng = random.Random(20261220)
random_strings = []
for i in range(24):
    if i % 2 == 0:
        cp = rng.randrange(0, 0xD800)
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
src_lines = [f'''(anl 1 (module utf16betest)
  (import "{ROOT}/lib/std/utf8.anl" (only utf16be_encode utf16be_decode_or))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)''']

expected_lines = []

for s in all_strings:
    esc = anl_literal(s)
    src_lines.append(f'    (call println_string (call hex_encode (call utf16be_encode "{esc}")))')
    expected_lines.append(s.encode("utf-16-be").hex())

for s in all_strings:
    esc = anl_literal(s)
    src_lines.append(
        f'    (call println_bool (str.eq (call utf16be_decode_or (call utf16be_encode "{esc}") "BAD") "{esc}"))'
    )
    expected_lines.append("true")

# Decode directly from Python reference hex string.
for s in all_strings:
    esc = anl_literal(s)
    h = s.encode("utf-16-be").hex()
    src_lines.append(f'    (call println_string (call hex_encode (call utf16be_decode_or (call hex_decode_or "{h}" "BAD") "BAD")))')
    expected_lines.append(s.encode("utf-8").hex())

# U+0000 and U+FEFF decode as ordinary characters.
src_lines.append('    (let z (call hex_decode_or "0000" "BAD"))')
src_lines.append('    (call println_string (call hex_encode (call utf16be_decode_or z "BAD")))')
expected_lines.append("00")
src_lines.append('    (call println_string (call hex_encode (call utf16be_encode (call utf16be_decode_or z "BAD"))))')
expected_lines.append("0000")
src_lines.append('    (let bom (call hex_decode_or "feff" "BAD"))')
src_lines.append('    (call println_string (call hex_encode (call utf16be_decode_or bom "BAD")))')
expected_lines.append("efbbbf")
src_lines.append('    (call println_string (call hex_encode (call utf16be_encode (call utf16be_decode_or bom "BAD"))))')
expected_lines.append("feff")

# Invalid UTF-16BE inputs must return fallback.
for b in bad_hex:
    src_lines.append(f'    (call println_string (call utf16be_decode_or (call hex_decode_or "{b}" "BAD") "BAD"))')
    expected_lines.append("BAD")

# Invalid UTF-8 input encodes as U+FFFD (matches utf16le_encode semantics).
for b in ["ff", "c3"]:
    src_lines.append(f'    (call println_string (call hex_encode (call utf16be_encode (call hex_decode_or "{b}" "BAD"))))')
    expected_lines.append("fffd")

src_lines.append('    (return (const u32 0))))')
tmp = Path(tempfile.mkdtemp(prefix="anlutf16be-"))
src = tmp / "utf16be.anl"
src.write_text("\n".join(src_lines) + "\n")
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "utf16be"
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
print("utf8 utf16be smoke ok")
