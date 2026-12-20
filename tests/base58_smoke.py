#!/usr/bin/env python3
"""Cross-check std.codec Bitcoin Base58 helpers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

def b58encode(data: bytes) -> str:
    if not data:
        return ""
    zeros = 0
    for b in data:
        if b == 0:
            zeros += 1
        else:
            break
    n = int.from_bytes(data, "big")
    out = []
    while n > 0:
        n, r = divmod(n, 58)
        out.append(ALPHABET[r])
    return "1" * zeros + "".join(reversed(out))

fixed = [
    (b"", ""),
    (b"\x00", "1"),
    (b"\x00\x00", "11"),
    (b"\x00\x01", "12"),
    (b"abc", "ZiCa"),
    (b"\x00abc", "1ZiCa"),
    (b"hello world", "StV1DL6CwTryKyV"),
]
for data, encoded in fixed:
    assert b58encode(data) == encoded, (data, b58encode(data), encoded)

rng = random.Random(0x5A17)
lengths = list(range(1, 17)) + [20, 24, 32, 64]
assert len(lengths) == 20
random_cases = []
for idx, length in enumerate(lengths):
    data = bytearray(rng.randrange(256) for _ in range(length))
    if idx % 3 == 0 and length >= 2:
        data[0] = 0x00
    if idx % 2 == 0:
        data[-1] = 0xFF
    random_cases.append(bytes(data))
assert len(set(lengths)) == 20
assert any(c.startswith(b"\x00") for c in random_cases)
assert any(0x00 in c and 0xFF in c for c in random_cases)

large_300 = bytes(rng.randrange(256) for _ in range(300))
if large_300[0] == 0:
    large_300 = b"\x01" + large_300[1:]

bad_inputs = ["0", "O", "I", "l", "abc 0", "abc\n", "中"]
boundary = [
    ("1", b"\x00"),
    ("11", b"\x00\x00"),
    ("", b""),
    ("12", b"\x00\x01"),
    ("ZiCa", b"abc"),
]

lines = [f'''(anl 1 (module base58test)
  (import "{ROOT}/lib/std/codec.anl" (only base58_encode base58_decode_or hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc)
''']
expected = []
var_id = 0

def add_let(hexstr):
    global var_id
    var_id += 1
    name = f"c{var_id}"
    lines.append(f'    (let {name} (call hex_decode_or "{hexstr}" "BAD"))\n')
    return name

def check_encode_decode(data):
    global var_id
    hexstr = data.hex()
    ref = b58encode(data)
    name = add_let(hexstr)
    var_id += 1
    enc_name = f"e{var_id}"
    lines.append(f'    (let {enc_name} (call base58_encode {name}))\n')
    lines.append(f'    (call println_string {enc_name})\n')
    expected.append(ref)
    lines.append(f'    (call println_string (call hex_encode (call base58_decode_or {enc_name} "BAD")))\n')
    expected.append(hexstr)

for data, _ in fixed:
    check_encode_decode(data)
for data in random_cases:
    check_encode_decode(data)
check_encode_decode(large_300)

for bad in bad_inputs:
    esc = bad.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    lines.append(f'    (call println_string (call base58_decode_or "{esc}" "ERR"))\n')
    expected.append("ERR")

for encoded, data in boundary:
    esc = encoded.replace("\\", "\\\\").replace('"', '\\"')
    lines.append(f'    (call println_string (call hex_encode (call base58_decode_or "{esc}" "ERR")))\n')
    expected.append(data.hex())

lines.append('    (return (const u32 0)))\n)\n')
exp = ("\n".join(expected) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlangc-b58-"))
src = tmp / "base58.anl"
src.write_text("".join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n":
    out = exp
exe = tmp / "base58"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch")
    print("interp:", out)
    print("native:", rn.stdout)
    print("expected:", exp)
    sys.exit(1)
print("base58 smoke ok")
