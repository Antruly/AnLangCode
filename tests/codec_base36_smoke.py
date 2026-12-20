#!/usr/bin/env python3
"""Cross-check std.codec Base36 helpers against an independent Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGIT = {ch: i for i, ch in enumerate(ALPHABET)}
for i, ch in enumerate("abcdefghijklmnopqrstuvwxyz"):
    DIGIT[ch] = 10 + i


def ref_encode(data: bytes) -> bytes:
    if len(data) == 0:
        return b""
    zeros = 0
    while zeros < len(data) and data[zeros] == 0:
        zeros += 1
    n = int.from_bytes(data, "big")
    digits = []
    while n > 0:
        n, r = divmod(n, 36)
        digits.append(ALPHABET[r])
    return ("0" * zeros + "".join(reversed(digits))).encode("ascii")


def ref_decode(s: str):
    if s == "":
        return b""
    zeros = 0
    while zeros < len(s) and s[zeros] == "0":
        zeros += 1
    n = 0
    for ch in s[zeros:]:
        v = DIGIT.get(ch)
        if v is None:
            return None
        n = n * 36 + v
    body = bytearray()
    while n > 0:
        n, r = divmod(n, 256)
        body.append(r)
    body.reverse()
    return b"\x00" * zeros + bytes(body)


# Reference sanity checks against the documented vectors.
assert ref_encode(b"") == b""
assert ref_encode(b"\x00") == b"0"
assert ref_encode(b"\x00\x00") == b"00"
assert ref_encode(b"\x01") == b"1"
assert ref_encode(b"\x00\x01") == b"01"
assert ref_encode(b"hello") == b"5PZCSZU7"
assert ref_encode(b"\xff\xff\xff\xff") == b"1Z141Z3"
assert ref_encode(b"\xde\xad\xbe\xef") == b"1PS9WXB"
assert ref_encode(bytes(range(16))) == b"0AVH9HE7DY896M08S18UDXR"
assert ref_decode("5PZCSZU7") == b"hello"
assert ref_decode("5pzcszu7") == b"hello"
assert ref_decode("abc") == bytes.fromhex("3438")
assert ref_decode("0") == b"\x00"
assert ref_decode("00") == b"\x00\x00"
assert ref_decode("") == b""

fixed_cases = [
    b"",
    b"\x00",
    b"\x00\x00",
    b"\x01",
    b"\x00\x01",
    b"hello",
    b"\xff\xff\xff\xff",
    b"\xde\xad\xbe\xef",
    bytes(range(16)),
    bytes(range(256)),
    b"The quick brown fox jumps over the lazy dog",
]

rng = random.Random(20261220)
random_cases = []
for k in range(40):
    ln = rng.randint(0, 200)
    if k % 2 == 0 and ln == 0:
        ln = 1
    raw = bytearray(rng.randrange(256) for _ in range(ln))
    if k % 2 == 0:
        z = rng.randint(1, min(3, ln))
        raw[:z] = b"\x00" * z
    random_cases.append(bytes(raw))

# Decode-only vectors (includes lowercase equivalence and leading-zero rules).
# Note: "0x10" is a valid Base36 string because 'x' is an accepted lowercase
# digit under the case-insensitive 0-9A-Za-z alphabet.
valid_decode = [
    ("5PZCSZU7", b"hello"),
    ("5pzcszu7", b"hello"),
    ("abc", bytes.fromhex("3438")),
    ("0", b"\x00"),
    ("00", b"\x00\x00"),
    ("", b""),
    ("0x10", ref_decode("0x10")),
]
bad_decode = [
    "5PZC-SZU7",
    "5PZ_SZU7",
    " 123",
    "123 ",
    "12=3",
    "hello world",
]

cases = []
for idx, data in enumerate(fixed_cases):
    cases.append({"name": f"c{idx}", "data": data})
for idx, data in enumerate(random_cases):
    cases.append({"name": f"r{idx}", "data": data})

workloads = []
for case in cases:
    data = case["data"]
    name = case["name"]
    enc = ref_encode(data).decode("ascii")
    assert ref_decode(enc) == data
    def_lines = [
        f"  (fn make_{name} (params) (ret string) (effects alloc)\n",
        f"    (let h (call new (const u64 {max(16, len(data) + 8)})))\n",
        "    (let ok (const bool true))\n",
    ]
    for b in data:
        def_lines.append(f"    (set ok (call append_byte h (const u32 {b})))\n")
    def_lines.append(
        "    (let out (call finish h))\n"
        "    (call free h)\n"
        "    (return out))\n\n"
    )
    case["defs"] = "".join(def_lines)
    workloads.append({
        "case": case,
        "needs_b": True,
        "line": f"    (call println_string (call base36_encode b_{name}))\n",
        "expected": enc,
        "weight": max(1, len(data)) + 4,
    })
    esc = enc.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": case,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base36_decode_or "{esc}" "BAD")))\n',
        "expected": data.hex(),
        "weight": max(1, len(enc)) + 4,
    })

for s, dec in valid_decode:
    if dec is None:
        raise AssertionError(f"reference rejected valid input {s!r}")
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": None,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base36_decode_or "{esc}" "BAD")))\n',
        "expected": dec.hex(),
        "weight": max(1, len(s)) + 4,
    })
for s in bad_decode:
    assert ref_decode(s) is None
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": None,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base36_decode_or "{esc}" "BAD")))\n',
        "expected": b"BAD".hex(),
        "weight": max(1, len(s)) + 4,
    })

header_fmt = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only base36_encode base36_decode_or hex_encode))
  (import "{root}/lib/std/strbuf.anl" (only new append_byte finish free))
  (import "{root}/lib/std/string.anl" (only println_string))

'''

footer_fmt = "  (fn main (params) (ret u32) (effects io alloc)\n{stmts}    (return (const u32 0)))\n)\n"


def make_chunk_source(mod, chunk_workloads):
    defs = []
    seen_defs = set()
    for w in chunk_workloads:
        case = w["case"]
        if w["needs_b"] and case["name"] not in seen_defs:
            defs.append(case["defs"])
            seen_defs.add(case["name"])
    lines = []
    emitted_lets = set()
    for w in chunk_workloads:
        if w["needs_b"]:
            name = w["case"]["name"]
            if name not in emitted_lets:
                lines.append(f"    (let b_{name} (call make_{name}))\n")
                emitted_lets.add(name)
        lines.append(w["line"])
    return (
        header_fmt.format(mod=mod, root=ROOT)
        + "".join(defs)
        + footer_fmt.format(stmts="".join(lines))
    )


tmp = Path(tempfile.mkdtemp(prefix="anlangc-base36-"))

# Group operations so each interpreter run stays below its 1M step limit.
# Cost grows quadratically with input length, so pack by sum of squared weights.
chunks = []
cur = []
cur_cost = 0
for w in workloads:
    cost = w["weight"] * w["weight"]
    if cur and (cur_cost + cost > 40000 or len(cur) >= 8):
        chunks.append(cur)
        cur = []
        cur_cost = 0
    cur.append(w)
    cur_cost += cost
if cur:
    chunks.append(cur)

interp_out = b""
for ci, chunk_workloads in enumerate(chunks):
    src_text = make_chunk_source(f"base36c{ci}", chunk_workloads)
    src = tmp / f"chunk{ci}.anl"
    src.write_text(src_text)
    ri = subprocess.run(
        [str(ANLANG), "run", str(src)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    exp_lines = [w["expected"] for w in chunk_workloads]
    exp_chunk = ("\n".join(exp_lines) + "\n").encode()
    out = ri.stdout
    if out == exp_chunk + b"0\n":
        out = exp_chunk
    if ri.returncode != 0 or out != exp_chunk:
        print(f"interp mismatch: chunk {ci}")
        print(ri.stderr.decode(errors="replace"))
        print("got:", out[:400])
        print("expected:", exp_chunk[:400])
        sys.exit(1)
    interp_out += out

all_lines = []
emitted_lets = set()
seen_defs = set()
all_defs = []
for w in workloads:
    case = w["case"]
    if w["needs_b"]:
        name = case["name"]
        if name not in seen_defs:
            all_defs.append(case["defs"])
            seen_defs.add(name)
        if name not in emitted_lets:
            all_lines.append(f"    (let b_{name} (call make_{name}))\n")
            emitted_lets.add(name)
    all_lines.append(w["line"])
all_src = tmp / "base36_all.anl"
all_src.write_text(
    header_fmt.format(mod="base36all", root=ROOT)
    + "".join(all_defs)
    + footer_fmt.format(stmts="".join(all_lines))
)
exe = tmp / "base36_all"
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
print("base36 smoke ok")
