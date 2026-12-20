#!/usr/bin/env python3
"""Cross-check std.codec RFC 3492 Punycode helpers against Python stdlib.

All expected values come from Python's built-in ``punycode`` codec. The
interpreter runs the cases in chunks to stay below its step limit; the native
binary runs every case in one process. Both outputs are compared byte for byte.
"""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def py_encode(s: str) -> bytes:
    return s.encode("punycode")


def py_decode(data: bytes):
    try:
        return data.decode("punycode")
    except UnicodeDecodeError:
        return None


# Known encoding vectors (cross-checked against Python's standard library).
encode_known = {
    "bücher": "bcher-kva",
    "münchen": "mnchen-3ya",
    "日本語": "wgv71a119e",
    "mañana": "maana-pta",
    "☃-⌘": "--dqo34k",
    "hello": "hello-",
    "αβγ": "mxacd",
    "😀": "e28h",
    "пример": "e1afmkfd",
    "پایتخت": "mgbgap11b9o",
    "": "",
    "\u0080": "a",
    "￿": "1n7c",
    "héllo": "hllo-bpa",
    "\U0010FFFF": "dn32g",
}
for text, expected in encode_known.items():
    assert py_encode(text).decode("ascii") == expected, text
    assert py_decode(expected.encode("ascii")) == text, text

# Decode-only known vectors, including uppercase digits and trailing separators.
decode_known = {
    b"BCHER-KVA": "BüCHER",
    b"bcher-kva-": "bcher-kva",
    b"hello-": "hello",
    b"--": "-",
    b"-a": "\u0080",
    b"-": "",
    b"": "",
}
for raw, expected in decode_known.items():
    assert py_decode(raw) == expected, raw

# Invalid punycode inputs must return the fallback.
invalid_decode = [
    b"abc_",
    b"a-b-c",
    b"zn",
    b"01",
    b"9999999999",
    b"zzzzzzzzzzzz",
    b"a-1",
    b"\x80-",
    b"abc-\xff",
]
for raw in invalid_decode:
    assert py_decode(raw) is None, raw

# Invalid UTF-8 inputs must make punycode_encode return the empty string.
invalid_utf8 = [
    b"\x80",
    b"\xff",
    b"\xc0\xaf",
    b"\xe0\x80\xaf",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xe2\x82",
    b"ok\xc3",
]
for raw in invalid_utf8:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        raise AssertionError(raw)


def rand_codepoint(rng: random.Random, kind: int) -> int:
    if kind == 0:
        return rng.randrange(0x20, 0x7F)
    if kind == 1:
        return rng.randrange(0xA0, 0x800)
    if kind == 2:
        v = rng.randrange(0x800, 0x10000)
        while 0xD800 <= v <= 0xDFFF:
            v = rng.randrange(0x800, 0x10000)
        return v
    return rng.randrange(0x10000, 0x110000)


def gen_random_string(rng: random.Random, length: int) -> str:
    return "".join(chr(rand_codepoint(rng, rng.randrange(4))) for _ in range(length))


rng = random.Random(20261220)
random_strings = [gen_random_string(rng, n) for n in (0, 1, 2, 3, 4, 5, 7, 8, 11, 13, 16, 21, 29, 37)]

# One long mixed string (>= 1000 codepoints) with 2-, 3-, and 4-byte codepoints.
long_rng = random.Random(20261221)
long_cps = [long_rng.randrange(0x20, 0x7F) for _ in range(1100)]
long_pools = [
    [0xE9, 0x3B1],              # 2-byte
    [0x65E5, 0x2603],           # 3-byte
    [0x1F600, 0x10FFFF],        # 4-byte
]
long_positions = long_rng.sample(range(1100), 12)
for idx, pos in enumerate(long_positions):
    long_cps[pos] = long_rng.choice(long_pools[idx % 3])
long_string = "".join(chr(c) for c in long_cps)
assert len(long_string) == 1100
assert any(0x80 <= ord(c) < 0x800 for c in long_string)
assert any(0x800 <= ord(c) < 0x10000 for c in long_string)
assert any(ord(c) >= 0x10000 for c in long_string)

cases = []
uid = 0


def new_id() -> int:
    global uid
    uid += 1
    return uid


def add_roundtrip(text: str):
    enc = py_encode(text)
    assert py_decode(enc) == text
    cid = new_id()
    in_hex = text.encode("utf-8").hex()
    cases.append((
        [
            f'    (let v{cid} (call hex_decode_or "{in_hex}" "BAD_INPUT"))',
            f'    (let e{cid} (call punycode_encode v{cid}))',
            f'    (call println_string (call hex_encode e{cid}))',
            f'    (call println_string (call hex_encode (call punycode_decode_or e{cid} "BAD_DECODE")))',
        ],
        [enc.hex(), text.encode("utf-8").hex()],
        False,
    ))


def add_encode_only(text: str, solo: bool = False):
    enc = py_encode(text)
    cid = new_id()
    in_hex = text.encode("utf-8").hex()
    cases.append((
        [
            f'    (let v{cid} (call hex_decode_or "{in_hex}" "BAD_INPUT"))',
            f'    (call println_string (call hex_encode (call punycode_encode v{cid})))',
        ],
        [enc.hex()],
        solo,
    ))


def add_decode_only(raw: bytes, solo: bool = False):
    dec = py_decode(raw)
    assert dec is not None, raw
    cid = new_id()
    in_hex = raw.hex()
    cases.append((
        [
            f'    (let v{cid} (call hex_decode_or "{in_hex}" "BAD_INPUT"))',
            f'    (call println_string (call hex_encode (call punycode_decode_or v{cid} "BAD_DECODE")))',
        ],
        [dec.encode("utf-8").hex()],
        solo,
    ))


for text in encode_known:
    add_roundtrip(text)
for raw in decode_known:
    add_decode_only(raw)
for raw in invalid_decode:
    cid = new_id()
    cases.append((
        [
            f'    (let v{cid} (call hex_decode_or "{raw.hex()}" "BAD_INPUT"))',
            f'    (call println_string (call hex_encode (call punycode_decode_or v{cid} "FALLBACK")))',
        ],
        [b"FALLBACK".hex()],
        False,
    ))
for raw in invalid_utf8:
    cid = new_id()
    cases.append((
        [
            f'    (let v{cid} (call hex_decode_or "{raw.hex()}" "BAD_INPUT"))',
            f'    (call println_string (call hex_encode (call punycode_encode v{cid})))',
        ],
        [""],
        False,
    ))
for text in random_strings:
    add_roundtrip(text)

# Run the long case as two interpreter chunks (encode and decode separately)
# while the native binary executes both in one process.
long_enc = py_encode(long_string)
assert py_decode(long_enc) == long_string
add_encode_only(long_string, solo=True)
cid = new_id()
cases.append((
    [
        f'    (let v{cid} (call hex_decode_or "{long_enc.hex()}" "BAD_INPUT"))',
        f'    (call println_string (call hex_encode (call punycode_decode_or v{cid} "BAD_DECODE")))',
    ],
    [long_string.encode("utf-8").hex()],
    True,
))

tmp = Path(tempfile.mkdtemp(prefix="anlangc-puny-"))


def render(case_slice):
    lines = [
        "(anl 1 (module punytest)",
        f'  (import "{ROOT}/lib/std/codec.anl" (only punycode_encode punycode_decode_or hex_encode hex_decode_or))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 6):
        group = case_slice[gi:gi + 6]
        gname = f"t{gi // 6}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for calls, _, _ in group:
            lines.extend(calls)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(line for _, expected, _ in case_slice for line in expected) + "\n").encode()


expected_all = case_expected(cases)

chunks = []
current = []
for case in cases:
    if case[2]:
        if current:
            chunks.append(current)
            current = []
        chunks.append([case])
    else:
        current.append(case)
        if len(current) >= 6:
            chunks.append(current)
            current = []
if current:
    chunks.append(current)

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"puny_chunk_{idx}.anl"
    csrc.write_text(render(chunk))
    chunk_expected = case_expected(chunk)
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx)
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        gl = out.splitlines()
        el = chunk_expected.splitlines()
        for line_idx, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", line_idx, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)
    interp_out.extend(out)

if bytes(interp_out) != expected_all:
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = tmp / "puny_all.anl"
all_src.write_text(render(cases))
exe = tmp / "punybin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
if rn.returncode != 0 or rn.stdout != expected_all:
    print("native mismatch rc:", rn.returncode)
    print("native stderr:", rn.stderr.decode(errors="replace"))
    gl = rn.stdout.splitlines()
    el = expected_all.splitlines()
    for line_idx, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("native line", line_idx, "got:", a, "expected:", b)
            break
    else:
        print("native line count got", len(gl), "expected", len(el))
    sys.exit(1)

print("punycode smoke ok")
