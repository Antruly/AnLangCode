#!/usr/bin/env python3
"""Cross-check std.codec RFC 6188 z-base-32 helpers against an independent Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "ybndrfg8ejkmcpqxot1uwisza345h769"
VALUE = {ch: i for i, ch in enumerate(ALPHABET)}
assert len(ALPHABET) == 32 and len(VALUE) == 32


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
        v = VALUE.get(ch)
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


FIXED_VECTORS = [
    (b"", ""),
    (b"\x00", "yy"),
    (b"\xff", "9h"),
    (b"f", "ca"),
    (b"fo", "c3zo"),
    (b"foo", "c3zs6"),
    (b"foob", "c3zs6ao"),
    (b"fooba", "c3zs6aub"),
    (b"foobar", "c3zs6aubqe"),
    (b"\x80", "oy"),
    (b"\x01", "yr"),
]

for data, enc in FIXED_VECTORS:
    assert ref_encode(data) == enc, (data, enc, ref_encode(data))
    assert ref_decode(enc) == data
    assert len(enc) == (8 * len(data) + 4) // 5

for n in range(1, 11):
    data = bytes(range(n))
    assert ref_decode(ref_encode(data)) == data

assert ref_decode("") == b""

FALLBACK = "ERR"
FALLBACK_HEX = FALLBACK.encode().hex()

workloads = []


def add_encode(data: bytes, enc: str = None) -> None:
    hex_input = data.hex()
    if enc is None:
        enc = ref_encode(data)
    workloads.append({
        "line": f'    (call println_string (call zbase32_encode (call hex_decode_or "{hex_input}" "")))\n',
        "expected": enc,
    })


def add_decode(inp: str, expected: bytes) -> None:
    inp_hex = inp.encode("utf-8").hex()
    workloads.append({
        "line": f'    (call println_string (call hex_encode (call zbase32_decode_or (call hex_decode_or "{inp_hex}" "") "{FALLBACK}")))\n',
        "expected": expected.hex(),
    })


for data, enc in FIXED_VECTORS:
    add_encode(data, enc)
    add_decode(enc, data)

for n in range(1, 11):
    data = bytes(range(n))
    enc = ref_encode(data)
    add_encode(data, enc)
    add_decode(enc, data)

bad_tail_cases = [
    ("cb", b"f"),
    ("c3zs6aubqb", b"foobar"),
]
for inp, orig in bad_tail_cases:
    assert ref_encode(orig)[:-1] == inp[:-1]
    assert ref_decode(inp) is None, inp

INVALID_FIXED = [
    "C3ZS6", "CA", "YY", "c3zs6=", "=", "0", "l", "v", "2", "-",
    "c3zs6 ", " c3zs6", "c3 zs6", "c3zs6\n", "\nc3zs6", "c3zs6\t",
    "y", "yyy", "yyyyyy", "yyyyyyyyy", "yyyyyyyyyyy", "yyyyyyyyyyyyyy",
    "cb", "c3zs6aubqb",
]
for bad in INVALID_FIXED:
    assert ref_decode(bad) is None, bad
    add_decode(bad, FALLBACK.encode())

rng = random.Random(20261222)

random_cases = []
for _ in range(100):
    ln = rng.randint(0, 64)
    random_cases.append(bytes(rng.randrange(256) for _ in range(ln)))
for _ in range(8):
    ln = rng.randint(0, 64)
    random_cases.append(b"\x00" * ln)
    random_cases.append(b"\xff" * ln)
assert len(random_cases) >= 100

for data in random_cases:
    enc = ref_encode(data)
    assert len(enc) == (8 * len(data) + 4) // 5
    assert ref_decode(enc) == data
    add_encode(data, enc)
    add_decode(enc, data)

invalid_random = []
attempts = 0
while len(invalid_random) < 40 and attempts < 5000:
    attempts += 1
    kind = rng.randrange(3)
    if kind == 0:
        base = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 12)))
        pos = rng.randint(0, len(base))
        bad = rng.choice("C3ZS6Y0LlVv2- =\n\t!")
        s = base[:pos] + bad + base[pos:]
    elif kind == 1:
        k = rng.choice([1, 3, 6]) + 8 * rng.randint(0, 2)
        s = "".join(rng.choice(ALPHABET) for _ in range(k))
    else:
        data = bytes(rng.randrange(256) for _ in range(rng.randint(1, 12)))
        if (8 * len(data)) % 5 == 0:
            continue
        enc = ref_encode(data)
        v = VALUE[enc[-1]]
        assert v % 2 == 0
        s = enc[:-1] + ALPHABET[v | 1]
    if ref_decode(s) is None:
        invalid_random.append(s)
assert len(invalid_random) >= 40

for s in invalid_random:
    add_decode(s, FALLBACK.encode())

assert len(workloads) >= 100 * 2 + 40

header_fmt = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only zbase32_encode zbase32_decode_or hex_encode hex_decode_or))
  (import "{root}/lib/std/string.anl" (only println_string))

'''

footer_fmt = "  (fn main (params) (ret u32) (effects io alloc)\n{stmts}    (return (const u32 0)))\n)\n"


def source_for(mod, ws):
    return (
        header_fmt.format(mod=mod, root=ROOT)
        + footer_fmt.format(stmts="".join(w["line"] for w in ws))
    )


tmp = Path(tempfile.mkdtemp(prefix="anlangc-zbase32-"))

chunk_size = 20
interp_out = b""
for ci in range(0, len(workloads), chunk_size):
    chunk = workloads[ci:ci + chunk_size]
    n = ci // chunk_size
    src = tmp / f"chunk{n}.anl"
    src.write_text(source_for(f"zbase32c{n}", chunk))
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

all_src = tmp / "zbase32_all.anl"
all_src.write_text(source_for("zbase32all", workloads))
exe = tmp / "zbase32_all"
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
print("zbase32 smoke ok")
