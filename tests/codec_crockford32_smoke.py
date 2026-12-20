#!/usr/bin/env python3
"""Cross-check std.codec Crockford Base32 helpers against an independent Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
VALUE = {ch: i for i, ch in enumerate(ALPHABET)}


def ref_encode(data: bytes) -> str:
    acc = 0
    bits = 0
    out = []
    for b in data:
        acc = (acc << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            out.append(ALPHABET[(acc >> bits) & 31])
            acc &= (1 << bits) - 1 if bits else 0
    if bits:
        out.append(ALPHABET[(acc << (5 - bits)) & 31])
    return "".join(out)


def ref_decode(s: str):
    acc = 0
    bits = 0
    out = bytearray()
    for ch in s:
        if ch == "-":
            continue
        up = ch.upper()
        if up in ("I", "L"):
            v = 1
        elif up == "O":
            v = 0
        elif up == "U":
            return None
        else:
            v = VALUE.get(up)
            if v is None:
                return None
        acc = (acc << 5) | v
        bits += 5
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 255)
            acc &= (1 << bits) - 1 if bits else 0
    if bits >= 5:
        return None
    if bits > 0 and acc != 0:
        return None
    return bytes(out)


VECTORS = [
    (b"", ""),
    (b"f", "CR"),
    (b"fo", "CSQG"),
    (b"foob", "CSQPYRG"),
    (b"foobar", "CSQPYRK1E8"),
    (b"Hello", "91JPRV3F"),
    (b"1234567890", "64S36D1N6RVKGE9G"),
]

for data, enc in VECTORS:
    assert ref_encode(data) == enc, (data, enc, ref_encode(data))
    assert ref_decode(enc) == data
assert ref_decode("CSQPYRKLE8") == b"foobar"
assert ref_decode("csqpy-rk1e8") == b"foobar"
assert ref_decode("OO") == b"\x00"
assert ref_decode("") == b""
assert ref_decode("-") == b""
for bad in [
    "U", "u", "CSQPYRK1E ", "CSQPYRKI E8", "CSQ^", "8", "C", "CSQ", "CSQPYR",
    "CSQPYRK1E9", "CSQPYRK1E8=", "CSQPYRK1E8U", "-U", "CSQ_PYRK1E8",
]:
    assert ref_decode(bad) is None, bad

FALLBACK = "FALLBACK"
FALLBACK_BYTES = FALLBACK.encode()

workloads = []


def add_encode(hex_input: str, enc: str) -> None:
    workloads.append({
        "line": f'    (call println_string (call crockford32_encode (call hex_decode_or "{hex_input}" "")))\n',
        "expected": enc,
    })


def add_decode(inp: str, expected: bytes) -> None:
    esc = inp.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "line": f'    (call println_string (call hex_encode (call crockford32_decode_or "{esc}" "{FALLBACK}")))\n',
        "expected": expected.hex(),
    })


for data, enc in VECTORS:
    add_encode(data.hex(), enc)
    add_decode(enc, data)
    add_decode(enc.lower(), data)
    add_decode("-" + "-".join(enc), data)

for inp, dec in [
    ("csqpy-rk1e8", b"foobar"),
    ("CSQPYRKLE8", b"foobar"),
    ("OO", b"\x00"),
    ("O-o", b"\x00"),
    ("", b""),
    ("-", b""),
    ("---", b""),
]:
    assert ref_decode(inp) == dec, inp
    add_decode(inp, dec)

INVALID_FIXED = [
    "U", "u", "CSQPYRK1E ", "CSQPYRKI E8", "CSQ^", "8", "C", "CSQ",
    "CSQPYR", "CSQPYRK1E9", "CSQPYRK1E8=", "CSQPYRK1E8U", "-U",
    "CSQ_PYRK1E8",
]
for bad in INVALID_FIXED:
    assert ref_decode(bad) is None, bad
    add_decode(bad, FALLBACK_BYTES)

rng = random.Random(20261220)

random_cases = []
for _ in range(80):
    ln = rng.randint(0, 64)
    random_cases.append(bytes(rng.randrange(256) for _ in range(ln)))

for data in random_cases:
    enc = ref_encode(data)
    assert ref_decode(enc) == data
    add_encode(data.hex(), enc)
    add_decode(enc, data)

tampered_count = 0
for _ in range(60):
    data = random_cases[rng.randrange(len(random_cases))]
    enc = ref_encode(data)
    chars = []
    for ch in enc:
        if ch == "1":
            chars.append(rng.choice("1IiLl"))
        elif ch == "0":
            chars.append(rng.choice("0Oo"))
        else:
            chars.append(ch.lower() if rng.random() < 0.5 else ch)
    for _ in range(rng.randint(0, 3)):
        chars.insert(rng.randint(0, len(chars)), "-")
    s = "".join(chars)
    assert ref_decode(s) == data, (s, data)
    add_decode(s, data)
    tampered_count += 1
assert tampered_count >= 60

invalid_random = []
while len(invalid_random) < 40:
    kind = rng.randrange(3)
    if kind == 0:
        base = "".join(rng.choice(ALPHABET + ALPHABET.lower()) for _ in range(rng.randint(0, 12)))
        pos = rng.randint(0, len(base))
        bad = rng.choice("Uu =#*^_")
        s = base[:pos] + bad + base[pos:]
    elif kind == 1:
        k = rng.choice([1, 3, 6]) + 8 * rng.randint(0, 2)
        s = "".join(rng.choice(ALPHABET + ALPHABET.lower()) for _ in range(k))
    else:
        data = bytes(rng.randrange(256) for _ in range(rng.randint(1, 12)))
        if (8 * len(data)) % 5 == 0:
            continue
        enc = ref_encode(data)
        v = VALUE[enc[-1]]
        s = enc[:-1] + ALPHABET[v | 1]
    if ref_decode(s) is None:
        invalid_random.append(s)

for s in invalid_random:
    add_decode(s, FALLBACK_BYTES)

assert len(random_cases) >= 80
assert len(workloads) >= 80 * 2 + 60 + 40

header_fmt = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only crockford32_encode crockford32_decode_or hex_encode hex_decode_or))
  (import "{root}/lib/std/string.anl" (only println_string))

'''

footer_fmt = "  (fn main (params) (ret u32) (effects io alloc)\n{stmts}    (return (const u32 0)))\n)\n"


def source_for(mod, ws):
    return (
        header_fmt.format(mod=mod, root=ROOT)
        + footer_fmt.format(stmts="".join(w["line"] for w in ws))
    )


tmp = Path(tempfile.mkdtemp(prefix="anlangc-crockford32-"))

chunk_size = 20
interp_out = b""
for ci in range(0, len(workloads), chunk_size):
    chunk = workloads[ci:ci + chunk_size]
    n = ci // chunk_size
    src = tmp / f"chunk{n}.anl"
    src.write_text(source_for(f"crockford32c{n}", chunk))
    ri = subprocess.run(
        [str(ANLANG), "run", str(src)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    exp_chunk = ("\n".join(w["expected"] for w in chunk) + "\n").encode()
    out = ri.stdout
    if out == exp_chunk + b"0\n":
        out = exp_chunk
    if ri.returncode != 0 or out != exp_chunk:
        print(f"interp mismatch: chunk {n}")
        print(ri.stderr.decode(errors="replace"))
        print("got:", out[:400])
        print("expected:", exp_chunk[:400])
        sys.exit(1)
    interp_out += out

all_src = tmp / "crockford32_all.anl"
all_src.write_text(source_for("crockford32all", workloads))
exe = tmp / "crockford32_all"
rb = subprocess.run(
    [str(ANLANG), "build", str(all_src), "-o", str(exe)],
    cwd=str(ROOT),
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
)
if rb.returncode != 0:
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run(
    [str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE
)
expected = ("\n".join(w["expected"] for w in workloads) + "\n").encode()
if rn.returncode != 0 or interp_out != expected or rn.stdout != expected:
    print("mismatch")
    print("interp:", interp_out[:400])
    print("native:", rn.stdout[:400])
    print("expected:", expected[:400])
    print(rn.stderr.decode(errors="replace"))
    sys.exit(1)
print("crockford32 smoke ok")
