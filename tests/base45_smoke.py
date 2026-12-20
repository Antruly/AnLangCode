#!/usr/bin/env python3
"""Cross-check std.codec RFC 9285 Base45 helpers against Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
assert len(ALPHABET) == 45


def ref_encode(data: bytes) -> str:
    out = []
    i = 0
    n = len(data)
    while i + 1 < n:
        v = data[i] * 256 + data[i + 1]
        out.append(ALPHABET[v % 45])
        out.append(ALPHABET[(v // 45) % 45])
        out.append(ALPHABET[v // 2025])
        i += 2
    if i < n:
        b = data[i]
        out.append(ALPHABET[b % 45])
        out.append(ALPHABET[b // 45])
    return "".join(out)


class InvalidBase45(ValueError):
    pass


def ref_decode(text: str) -> bytes:
    if text == "":
        return b""
    if len(text) % 3 == 1:
        raise InvalidBase45("length")
    vals = []
    for ch in text:
        idx = ALPHABET.find(ch)
        if idx < 0:
            raise InvalidBase45("char")
        vals.append(idx)
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        take = min(3, n - i)
        if take == 3:
            v = vals[i] + vals[i + 1] * 45 + vals[i + 2] * 2025
            if v > 65535:
                raise InvalidBase45("triple range")
            out.append(v >> 8)
            out.append(v & 255)
        else:
            v = vals[i] + vals[i + 1] * 45
            if v > 255:
                raise InvalidBase45("pair range")
            out.append(v)
        i += take
    return bytes(out)


# RFC 9285 known vectors, independently checked against the reference.
known_encode = {
    b"A": "K1",
    b"AB": "BB8",
    b"Hi": ".69",
    b"Hello!": "%69 VD92E",
    b"Hello!!": "%69 VD92EX0",
    b"ietf!": "QED8WEX0",
    b"base-45": "UJCLQE7W581",
    b"Lorem ipsum": "$T9ZKE ZD$ED$QEJ2",
    bytes([0x00]): "00",
    bytes([0xFF]): "U5",
    bytes([0x00, 0xFF]): "U50",
    bytes([0x01, 0x02, 0x03, 0x04, 0x05]): "X507H050",
    bytes([0xFF, 0xFF]): "FGW",
    bytes([0x00, 0x00]): "000",
}
for raw, enc in known_encode.items():
    assert ref_encode(raw) == enc, (raw, ref_encode(raw), enc)
    assert ref_decode(enc) == raw

fe_ff_enc = ref_encode(bytes([0xFE, 0xFF]))
assert ref_decode(fe_ff_enc) == bytes([0xFE, 0xFF])

cases = []
for s in [
    "", "A", "AB", "Hi", "Hello!", "Hello!!", "ietf!", "base-45",
    "Lorem ipsum", ": $%*+-./", "$%*+-./:", "THE QUICK BROWN FOX",
]:
    cases.append((f"s{len(cases)}", s.encode("ascii"), True))
for name, raw in [
    ("nul", bytes([0x00])),
    ("ff", bytes([0xFF])),
    ("nulf", bytes([0x00, 0xFF])),
    ("seq5", bytes([0x01, 0x02, 0x03, 0x04, 0x05])),
    ("ffff", bytes([0xFF, 0xFF])),
    ("zeros", bytes([0x00, 0x00])),
    ("feff", bytes([0xFE, 0xFF])),
    ("specials", ": $%*+-./".encode("ascii")),
]:
    cases.append((name, raw, False))
rng = random.Random(20261224)
for k in range(16):
    ln = rng.randrange(0, 41)
    cases.append((f"r{k}", bytes(rng.randrange(0, 256) for _ in range(ln)), False))

bad_inputs = [
    "A",
    "A12B",
    "K1=",
    "k1",
    ":::",
    "FGX",
    "U6",
    "::",
    "!",
    "K1\n",
    "ab",
    "K1 ",
    "  ",
]
for bad in bad_inputs:
    try:
        ref_decode(bad)
        raise AssertionError(f"unexpected valid bad input: {bad!r}")
    except InvalidBase45:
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


def escape_anl(text):
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


for name, data, ascii_str in cases:
    enc = ref_encode(data)
    assert ref_decode(enc) == data
    if ascii_str:
        s = data.decode("ascii")
        esc = escape_anl(s)
        enc_esc = escape_anl(enc)
        main_lines.append(f'    (call println_string (call base45_encode "{esc}"))\n')
        expected.append(enc)
        main_lines.append(
            f'    (call println_string (call hex_encode (call base45_decode_or "{enc_esc}" "BAD")))\n'
        )
        expected.append(data.hex())
        main_lines.append(
            f'    (call println_string (call hex_encode (call base45_decode_or (call base45_encode "{esc}") "BAD")))\n'
        )
        expected.append(data.hex())
    else:
        emit_bin_def(name, data)
        main_lines.append(f"    (let b_{name} (call make_{name}))\n")
        main_lines.append(f"    (call println_string (call base45_encode b_{name}))\n")
        expected.append(enc)
        main_lines.append(
            f'    (call println_string (call hex_encode (call base45_decode_or (call base45_encode b_{name}) "BAD")))\n'
        )
        expected.append(data.hex())
        main_lines.append(
            f'    (call println_string (call hex_encode (call base45_decode_or "{escape_anl(enc)}" "BAD")))\n'
        )
        expected.append(data.hex())

for bad in bad_inputs:
    esc = escape_anl(bad)
    main_lines.append(f'    (call println_string (call base45_decode_or "{esc}" "BAD"))\n')
    expected.append("BAD")

header = f'''(anl 1 (module base45test)
  (import "{ROOT}/lib/std/codec.anl" (only base45_encode base45_decode_or hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/strbuf.anl" (only new append_byte finish free))

'''
footer = (
    "  (fn main (params) (ret u32) (effects io alloc)\n"
    + "".join(main_lines)
    + "    (return (const u32 0)))\n)\n"
)
src_text = header + "".join(defs) + footer
exp = ("\n".join(expected) + "\n").encode()
tmp = Path(tempfile.mkdtemp(prefix="anlangc-b45-"))
src = tmp / "base45.anl"
src.write_text(src_text)
ri = subprocess.run(
    [str(ANLANG), "run", str(src)],
    cwd=str(ROOT),
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
out = ri.stdout
if out == exp + b"0\n":
    out = exp
exe = tmp / "base45"
rb = subprocess.run(
    [str(ANLANG), "build", str(src), "-o", str(exe)],
    cwd=str(ROOT),
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run(
    [str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE
)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch")
    print("interp:", out)
    print("native:", rn.stdout)
    print("expected:", exp)
    sys.exit(1)
print("codec base45 smoke ok")
