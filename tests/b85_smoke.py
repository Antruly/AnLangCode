#!/usr/bin/env python3
"""Cross-check std.codec RFC 1924 Base85 helpers against Python base64.b85*."""
import base64, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

def esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

# Fixed encoding vectors (Python base64.b85encode reference).
fixed = [
    (b"", ""),
    (b"\x00", "00"),
    (b"\xff", "{{"),
    (b"\x00\x01", "009"),
    (b"\xff\xff", "|Nj"),
    (b"\x00\x01\x02", "009C"),
    (b"\xff\xff\xff", "|Ns9"),
    (b"\x00\x01\x02\x03", "009C6"),
    (b"\xff\xff\xff\xff", "|NsC0"),
    (b"Hello", "NM&qnZv"),
    (b"Hello, World!", "NM&qnZ!92JZ*pv8Ap"),
]
for data, encoded in fixed:
    assert base64.b85encode(data).decode() == encoded
assert base64.b85encode(b"\x00\x01\x02\x03\x04") == b"009C61O"

# All lengths 0..40 plus 12 fixed seeds.
cases = []
for length in range(0, 41):
    rng = random.Random(0x4000 + length)
    cases.append(bytes(rng.randrange(256) for _ in range(length)))
for seed in [0, 1, 7, 42, 99, 123, 0x5A17, 0xB85, 2024, 2025, 314159, 271828]:
    rng = random.Random(seed)
    length = 1 + (seed % 61)
    cases.append(bytes(rng.randrange(256) for _ in range(length)))

bad_inputs = [
    "0", "000000", "NM&qnZ",
    " ", "00 00", "abcde\n", "00:x0", 'a"bcd',
    "|NsC1", "~", "~~~~~",
    # Length 6 (mod 5 == 1): strict rule rejects it even though Python
    # base64.b85decode ignores the trailing single character.
    "009C6v",
]
for bad in ["|NsC1", "~", "~~~~~"]:
    try:
        base64.b85decode(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(("expected overflow", bad))

# Non-canonical tails accepted by Python base64.b85decode.
noncanonical = [
    ("Z0", b"l"),
    ("NM&qnZ!", b"Hello"),
    ("009C6", b"\x00\x01\x02\x03"),
    ("0040", b"\x00\x00q"),
    # Length 8 (mod 5 == 3), no overflow: valid non-canonical tail per rules.
    # (Listed as length%5==1 in the task notes, but its length is 8.)
    ("NM&qnZv0", bytes.fromhex("48656c6c6efc")),
]
for text, data in noncanonical:
    assert base64.b85decode(text) == data

lines = [f'''(anl 1 (module b85test)
  (import "{ROOT}/lib/std/codec.anl" (only b85_encode b85_decode_or hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
''']
expected = []
var_id = 0

def add_data(data: bytes) -> str:
    global var_id
    var_id += 1
    name = f"d{var_id}"
    return name

def check_roundtrip(data: bytes, out: list):
    global var_id
    name = add_data(data)
    var_id += 1
    enc_name = f"e{var_id}"
    ref = base64.b85encode(data).decode()
    out.append(f'    (let {name} (call hex_decode_or "{data.hex()}" "BAD"))\n')
    out.append(f'    (let {enc_name} (call b85_encode {name}))\n')
    out.append(f'    (call println_string {enc_name})\n')
    expected.append(ref)
    out.append(f'    (call println_string (call hex_encode (call b85_decode_or {enc_name} "<FAIL>")))\n')
    expected.append(data.hex())

all_vectors = [b"", b"\x00", b"\xff", b"\x00\x01", b"\xff\xff",
               b"\x00\x01\x02", b"\xff\xff\xff", b"\x00\x01\x02\x03",
               b"\xff\xff\xff\xff", b"Hello", b"Hello, World!",
               b"\x00\x01\x02\x03\x04"] + cases

# Keep each generated function well under ANL_MAX_VARS.
groups = []
for start in range(0, len(all_vectors), 12):
    body = []
    for data in all_vectors[start:start + 12]:
        check_roundtrip(data, body)
    groups.append(body)

bad_body = []
for bad in bad_inputs:
    bad_body.append(f'    (call println_string (call b85_decode_or "{esc(bad)}" "FALLBACK"))\n')
    expected.append("FALLBACK")
for text, data in noncanonical:
    bad_body.append(f'    (call println_string (call hex_encode (call b85_decode_or "{esc(text)}" "FALLBACK")))\n')
    expected.append(data.hex())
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

tmp = Path(tempfile.mkdtemp(prefix="anlangc-b85-"))
src = tmp / "b85.anl"
src.write_text("".join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n":
    out = exp
exe = tmp / "b85"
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
print("b85 smoke ok")
