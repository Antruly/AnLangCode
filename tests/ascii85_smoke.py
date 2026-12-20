#!/usr/bin/env python3
"""Cross-check std.codec ASCII85 helpers against Python base64.a85*.

Encoding reference: Python base64.a85encode defaults (adobe=False,
foldspaces=False, wrapcol=0, pad=False), which includes z compression for
zero 4-byte groups.

Decoding is intentionally stricter than Python base64.a85decode: this task's
decoder rejects whitespace, <~ ~> delimiters, a 1-character tail, and 'z'
inside a group, and reports all of those as FALLBACK. Those expectations are
hand-written below per the task contract rather than derived from Python.
"""
import base64, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

fixed = [
    (b"", ""),
    (b"M", "9`"),
    (b"Ma", "9jn"),
    (b"Man", "9jqo"),
    (b"Man ", "9jqo^"),
    (b"hello world", "BOu!rD]j7BEbo7"),
    (b"\x00\x00\x00\x00", "z"),
    (b"\x00\x00\x00\x00Man ", "z9jqo^"),
    (b"\xff\xff\xff\xff", "s8W-!"),
    (b"\x00" * 8, "zz"),
]
for data, encoded in fixed:
    assert base64.a85encode(data).decode() == encoded, (data, encoded)
    assert base64.a85decode(encoded) == data

cases = []
for length in range(0, 41):
    rng = random.Random(0xA850 + length)
    cases.append(bytes(rng.randrange(256) for _ in range(length)))
for seed in [0, 1, 7, 42, 99, 123, 0x5A17, 0xA85, 2024, 2025, 314159, 271828]:
    rng = random.Random(seed)
    length = 1 + (seed % 61)
    cases.append(bytes(rng.randrange(256) for _ in range(length)))
# Zero 8-byte group embedded inside data (z compression in the middle).
cases.append(b"hello\x00\x00\x00\x00world")

# Strict decoding rules: all of these must yield fallback.
bad_inputs = [
    "9",             # 1-char tail
    "9z",            # z inside a group
    "~>",
    "<~9jqo^~>",     # delimiters / '~' rejected
    "9jqo^ ",
    "9jqo^\n",       # whitespace rejected
    "v",
    "{",
    "~",
    "uuuuu",         # 4437053124 > 4294967295
]

lines = [f'''(anl 1 (module ascii85test)
  (import "{ROOT}/lib/std/codec.anl" (only ascii85_encode ascii85_decode_or hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
''']
expected = []
var_id = 0

def check_roundtrip(data: bytes, out: list):
    global var_id
    var_id += 1
    name = f"d{var_id}"
    var_id += 1
    enc_name = f"e{var_id}"
    ref = base64.a85encode(data).decode()
    out.append(f'    (let {name} (call hex_decode_or "{data.hex()}" "BAD"))\n')
    out.append(f'    (let {enc_name} (call ascii85_encode {name}))\n')
    out.append(f'    (call println_string {enc_name})\n')
    expected.append(ref)
    out.append(f'    (call println_string (call hex_encode (call ascii85_decode_or {enc_name} "<FAIL>")))\n')
    expected.append(data.hex())

all_vectors = [data for data, _ in fixed] + cases

groups = []
for start in range(0, len(all_vectors), 12):
    body = []
    for data in all_vectors[start:start + 12]:
        check_roundtrip(data, body)
    groups.append(body)

bad_body = []
for bad in bad_inputs:
    bad_body.append(f'    (call println_string (call ascii85_decode_or "{esc(bad)}" "FALLBACK"))\n')
    expected.append("FALLBACK")
# Empty string decodes to empty string (explicit check beyond roundtrip).
bad_body.append('    (call println_string (call ascii85_decode_or "" "FALLBACK"))\n')
expected.append("")
groups.append(bad_body)

group_names = []
for gi, body in enumerate(groups):
    gname = f"t{gi}"
    group_names.append(gname)
    lines.append(f'  (fn {gname} (params) (ret unit) (effects io alloc)\n')
    lines.extend(body)
    lines.append('    (return (const unit)))\n')
lines.append('  (fn main (params) (ret u32) (effects io alloc)\n')
for gname in group_names:
    lines.append(f'    (call {gname})\n')
lines.append('    (return (const u32 0)))\n)\n')
exp = ("\n".join(expected) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlangc-ascii85-"))
src = tmp / "ascii85.anl"
src.write_text("".join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n":
    out = exp
exe = tmp / "ascii85"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch")
    for label, got in [("interp", out), ("native", rn.stdout)]:
        if got != exp:
            gl = got.splitlines()
            el = exp.splitlines()
            for idx, (a, b) in enumerate(zip(gl, el)):
                if a != b:
                    print(label, "line", idx, "got:", a, "expected:", b)
                    break
            else:
                print(label, "line count got", len(gl), "expected", len(el))
    sys.exit(1)
print("ascii85 smoke ok")
