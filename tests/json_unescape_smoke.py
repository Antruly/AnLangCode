#!/usr/bin/env python3
"""Verify std.json unescape_or on interpreter and native against Python json.loads."""
import json, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anljsonu-"))
src = tmp / "jsonunescape.anl"
FALLBACK_HEX = b"<FAIL>".hex()


def reference(inp):
    try:
        s = json.loads(b'"' + inp + b'"')
        return s.encode("utf-8").hex()
    except (json.JSONDecodeError, UnicodeEncodeError):
        return None


def b(s):
    return s.encode("utf-8")


# (name, input bytes, expected output bytes or None for fallback)
cases = [
    ("empty", b"", b""),
    ("plain", b"hello", b"hello"),
    ("newline_escape", b"a\\nb", b"a\nb"),
    ("quote_escape", b'\\"q\\"', b'"q"'),
    ("backslash_escape", b"a\\\\b", b"a\\b"),
    ("slash_escape", b"\\/slash", b"/slash"),
    ("simple_escapes", b"\\b\\f\\n\\r\\t", b"\x08\x0c\n\r\t"),
    ("u_A", b"\\u0041", b"A"),
    ("u_e9", b"\\u00e9", "é".encode("utf-8")),
    ("u_4e2d", b"\\u4e2d", "中".encode("utf-8")),
    ("surrogate_pair", b"\\ud83d\\ude00", "😀".encode("utf-8")),
    ("raw_utf8", "中😀".encode("utf-8"), "中😀".encode("utf-8")),
    ("u_nul_control", b"x\\u0000y", b"x\x00y"),
    ("mixed", b'a\\"b\\\\c\\/d\\ne\\u0041\\ud83d\\ude00',
     b'a"b\\c/d\neA' + "😀".encode("utf-8")),
    ("u_007f", b"\\u007f", b"\x7f"),
    ("u_07ff", b"\\u07ff", b"\xdf\xbf"),
    ("u_0800", b"\\u0800", b"\xe0\xa0\x80"),
    ("u_ffff", b"\\uffff", b"\xef\xbf\xbf"),
    ("u_00ff", b"\\u00ff", b"\xc3\xbf"),
    ("u_mixed_case", b"\\uAbCd", "ꯍ".encode("utf-8")),
    # invalid / fallback cases
    ("truncated_escape", b"\\", None),
    ("bad_escape_x", b"\\x", None),
    ("short_u", b"\\u12", None),
    ("non_hex_u", b"\\uZZZZ", None),
    ("lone_high", b"\\ud800", None),
    ("lone_low", b"\\udc00", None),
    ("high_then_nonlow", b"\\ud800\\u0041", None),
    ("high_then_high", b"\\ud800\\ud800", None),
    ("raw_newline", b"a\nb", None),
    ("raw_tab", b"a\tb", None),
    ("raw_nul", b"a\x00b", None),
]

# Python json.loads reference comparison for all cases it can decide.
for name, inp, expected in cases:
    ref = reference(inp)
    want = FALLBACK_HEX if expected is None else expected.hex()
    if ref is None:
        if expected is not None:
            raise SystemExit(f"{name}: expected valid but Python reference rejects")
    else:
        if expected is None or ref != want:
            raise SystemExit(f"{name}: expected {want} but Python gave {ref}")

# Raw non-UTF-8 byte passthrough.
cases.append(("raw_bytes_ff80", b"\xff\x80", b"\xff\x80"))

body = []
expected_lines = []
for name, inp, out in cases:
    want = b"<FAIL>" if out is None else out
    body.append(f'    (call println_string (call run_case "{inp.hex()}"))')
    expected_lines.append(want.hex())

# Roundtrip: unescape_or(escape(data)) == data for lengths 0..40 and 12 seeds.
rt_inputs = []
for length in range(0, 41):
    rng = random.Random(1000 + length)
    rt_inputs.append(bytes(rng.randrange(256) for _ in range(length)))
for seed in range(12):
    rng = random.Random(9000 + seed)
    length = rng.randrange(0, 96)
    rt_inputs.append(bytes(rng.randrange(256) for _ in range(length)))

for idx, data in enumerate(rt_inputs):
    body.append(f'    (call println_string (call roundtrip "{data.hex()}"))')
    expected_lines.append(data.hex())

src_text = f'''(anl 1 (module jsonunescape)
  (import "{ROOT}/lib/std/json.anl" (only unescape_or escape))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn run_case (params (h string)) (ret string) (effects alloc)
    (return (call hex_encode (call unescape_or (call hex_decode_or h "<FAIL>") "<FAIL>"))))
  (fn roundtrip (params (h string)) (ret string) (effects alloc)
    (return (call hex_encode (call unescape_or (call escape (call hex_decode_or h "<FAIL>")) "<FAIL>"))))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(body)}
    (return (const u32 0))))
'''
src.write_text(src_text, encoding="utf-8")
expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "jsonunescape"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); print("expected:", expected)
    print(rn.stderr.decode()); sys.exit(1)
print("json unescape smoke ok")
