#!/usr/bin/env python3
"""Cross-check std.codec Base32hex helpers against Python reference."""
import base64, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

# (name, bytes, is_ascii_string)
cases = []
for s in ["", "f", "fo", "foo", "foob", "fooba", "foobar", "hello world"]:
    cases.append((f"s{len(cases)}", s.encode(), True))
cases.append(("nul", bytes([0x00]), False))
cases.append(("ff", bytes([0xFF]), False))
cases.append(("zeros", bytes([0x00, 0x00, 0x00, 0x00]), False))
cases.append(("bin", bytes([0x00, 0xFF]), False))
cases.append(("bin11", bytes([0x00, 0xFF, 0x01, 0x80, 0xFE, 0x00, 0x3F, 0xFF, 0x41, 0x00, 0x7F]), False))
rng = random.Random(20261222)
for k in range(12):
    ln = rng.randrange(0, 21)
    cases.append((f"r{k}", bytes(rng.randrange(0, 256) for _ in range(ln)), False))

bad_inputs = [
    "CO=====",
    "CO=======",
    "co======",
    "CO=====A",
    "========",
    "C0W=====",
    "CPNMUA==",
    "CPN=====",
    "C=======",
    "MZXW6",
    "C",
    "ZZZZZZZZ",
    "CO-=====",
    "CO_=====",
    "CO ======",
    "CPNMU==A",
    "W0======",
]
# sanity: known valid encodings must not be in bad_inputs
valid_literal = {"CPNMUOJ1", "CPNMU===", "CO======", "CPNG===="}
assert not (set(bad_inputs) & valid_literal)
for bad in bad_inputs:
    try:
        base64.b32hexdecode(bad)
        raise AssertionError(f"unexpected valid bad input: {bad!r}")
    except Exception:
        pass

defs = []
main_lines = []
expected = []


def emit_bin_def(name, data):
    body = ["    (let ok (const bool true))\n"]
    for b in data:
        body.append(f"    (set ok (call append_byte h (const u32 {b})))\n")
    defs.append(
        f"  (fn make_{name} (params) (ret string) (effects alloc)\n"
        f"    (let h (call new (const u64 {max(16, len(data) + 8)})))\n"
        + "".join(body)
        + "    (let out (call finish h))\n"
        "    (call free h)\n"
        "    (return out))\n\n"
    )


def emit_case(name, data, ascii_str):
    b32 = base64.b32hexencode(data).decode()
    assert base64.b32hexdecode(b32) == data
    if ascii_str:
        s = data.decode("ascii")
        esc = s.replace("\\", "\\\\").replace('"', '\\"')
        main_lines.append(f'    (call println_string (call base32hex_encode "{esc}"))\n')
        expected.append(b32)
        main_lines.append(f'    (call println_string (call base32hex_decode_or "{b32}" "BAD"))\n')
        expected.append(s)
        main_lines.append(f'    (call println_string (call hex_encode (call base32hex_decode_or (call base32hex_encode "{esc}") "BAD")))\n')
        expected.append(data.hex())
    else:
        emit_bin_def(name, data)
        main_lines.append(f'    (let b_{name} (call make_{name}))\n')
        main_lines.append(f'    (call println_string (call base32hex_encode b_{name}))\n')
        expected.append(b32)
        main_lines.append(f'    (call println_string (call hex_encode (call base32hex_decode_or (call base32hex_encode b_{name}) "BAD")))\n')
        expected.append(data.hex())
        main_lines.append(f'    (call println_string (call hex_encode (call base32hex_decode_or "{b32}" "BAD")))\n')
        expected.append(data.hex())


for name, data, ascii_str in cases:
    emit_case(name, data, ascii_str)

# known decode vectors from spec, independent of encode
for enc, dec in [("CPNMUOJ1", b"fooba"), ("CPNMU===", b"foo"), ("CO======", b"f"), ("CPNMUOG=", b"foob"),
                 ("CPNMU===", b"foo"), ("CPNMUOJ1E8======", b"foobar"), ("D1IMOR3F41RMUSJCCG======", b"hello world"),
                 ("03VG====", bytes([0x00, 0xFF])), ("03VG307U00VVUG80FS======", bytes.fromhex("00ff0180fe003fff41007f"))]:
    assert base64.b32hexdecode(enc) == dec
    main_lines.append(f'    (call println_string (call hex_encode (call base32hex_decode_or "{enc}" "BAD")))\n')
    expected.append(dec.hex())

for bad in bad_inputs:
    esc = bad.replace("\\", "\\\\").replace('"', '\\"')
    main_lines.append(f'    (call println_string (call base32hex_decode_or "{esc}" "BAD"))\n')
    expected.append("BAD")

header = f'''(anl 1 (module base32hextest)
  (import "{ROOT}/lib/std/codec.anl" (only base32hex_encode base32hex_decode_or hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/strbuf.anl" (only new append_byte finish free))

'''
footer = "  (fn main (params) (ret u32) (effects io alloc)\n" + "".join(main_lines) + '    (return (const u32 0)))\n)\n'
src_text = header + "".join(defs) + footer
exp = ("\n".join(expected) + "\n").encode()
tmp = Path(tempfile.mkdtemp(prefix="anlangc-b32hex-"))
src = tmp / "base32hex.anl"
src.write_text(src_text)
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n":
    out = exp
exe = tmp / "base32hex"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch"); print("interp:", out); print("native:", rn.stdout); print("expected:", exp); sys.exit(1)
print("base32hex smoke ok")
