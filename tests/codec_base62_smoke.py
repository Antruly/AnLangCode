#!/usr/bin/env python3
"""Cross-check std.codec Base62 helpers against an independent Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
DIGIT = {ch: i for i, ch in enumerate(ALPHABET)}


def ref_encode(data: bytes) -> bytes:
    if len(data) == 0:
        return b""
    zeros = 0
    while zeros < len(data) and data[zeros] == 0:
        zeros += 1
    n = int.from_bytes(data, "big")
    digits = []
    while n > 0:
        n, r = divmod(n, 62)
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
        n = n * 62 + v
    body = bytearray()
    while n > 0:
        n, r = divmod(n, 256)
        body.append(r)
    body.reverse()
    return b"\x00" * zeros + bytes(body)


# Reference sanity checks against the documented vectors.
fixed_encode = [
    (b"", b""),
    (b"\x00", b"0"),
    (b"\x00\x00", b"00"),
    (bytes.fromhex("48656c6c6f"), b"5TP3P3v"),
    (bytes.fromhex("48656c6c6f2c20576f726c6421"), b"1wJfrzvdbtXUOlUjUf"),
    (bytes.fromhex("000102"), b"04A"),
    (bytes.fromhex("ffffff"), b"18OWF"),
    (bytes.fromhex("000102030405060708090a0b0c0d0e0f"), b"0SYW7RiJxkEgOGusQGwp"),
    (bytes.fromhex("0048656c6c6f00"), b"0MbPS3UBM"),
    (bytes.fromhex("0000000001"), b"00001"),
]
for raw, enc in fixed_encode:
    assert ref_encode(raw) == enc, (raw.hex(), ref_encode(raw), enc)
    assert ref_decode(enc.decode("ascii")) == raw

fixed_decode = [
    ("", b""),
    ("0", bytes.fromhex("00")),
    ("00", bytes.fromhex("0000")),
    ("62", bytes.fromhex("0176")),
    ("5TP3P3v", bytes.fromhex("48656c6c6f")),
    ("1wJfrzvdbtXUOlUjUf", bytes.fromhex("48656c6c6f2c20576f726c6421")),
    ("04A", bytes.fromhex("000102")),
    ("18OWF", bytes.fromhex("ffffff")),
    ("0SYW7RiJxkEgOGusQGwp", bytes.fromhex("000102030405060708090a0b0c0d0e0f")),
    ("0MbPS3UBM", bytes.fromhex("0048656c6c6f00")),
    ("00001", bytes.fromhex("0000000001")),
    ("a", bytes.fromhex("24")),
    ("A", bytes.fromhex("0a")),
    ("10", bytes.fromhex("3e")),
    ("Zz", bytes.fromhex("08b7")),
]
for s, dec in fixed_decode:
    assert ref_decode(s) == dec, (s, ref_decode(s), dec)

bad_decode = ["0!", "a b", "+", "=", "00!", "!", "A=", "z+"]
for s in bad_decode:
    assert ref_decode(s) is None, s

fixed_cases = [raw for raw, _ in fixed_encode]

rng = random.Random(20261220)
random_cases = []
for k in range(100):
    if k == 0:
        ln = 0
    else:
        ln = rng.randint(1, 40)
    raw = bytearray(rng.randrange(256) for _ in range(ln))
    if k % 3 == 0 and ln > 0:
        z = rng.randint(1, min(4, ln))
        raw[:z] = b"\x00" * z
    elif k % 7 == 0:
        raw = bytearray(b"\x00" * rng.randint(1, 5))
    random_cases.append(bytes(raw))

cases = []
for idx, data in enumerate(fixed_cases):
    cases.append({"name": f"c{idx}", "data": data})
for idx, data in enumerate(random_cases):
    cases.append({"name": f"r{idx}", "data": data})

workloads = [
    {
        "case": None,
        "needs_b": False,
        "line": "    (call println_string (call probe_chars))\n",
        "expected": ALPHABET,
        "weight": 10,
    },
    {
        "case": None,
        "needs_b": False,
        "line": "    (call println_string (call probe_values))\n",
        "expected": "ok",
        "weight": 10,
    },
]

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
        "line": f"    (call println_string (call base62_encode b_{name}))\n",
        "expected": enc,
        "weight": max(1, len(data)) + 4,
    })
    esc = enc.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": case,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base62_decode_or "{esc}" "BAD")))\n',
        "expected": data.hex(),
        "weight": max(1, len(enc)) + 4,
    })

for s, dec in fixed_decode:
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": None,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base62_decode_or "{esc}" "BAD")))\n',
        "expected": dec.hex(),
        "weight": max(1, len(s)) + 4,
    })
for s in bad_decode:
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    workloads.append({
        "case": None,
        "needs_b": False,
        "line": f'    (call println_string (call hex_encode (call base62_decode_or "{esc}" "BAD")))\n',
        "expected": b"BAD".hex(),
        "weight": max(1, len(s)) + 4,
    })

probe_defs = '''  (fn probe_chars (params) (ret string) (effects alloc)
    (let h (call new (const u64 80)))
    (let ok (const bool true))
    (let v (const u32 0))
    (while (and ok (lt v (const u32 62))) (do
      (set ok (call append_byte h (call base62_char v)))
      (set v (add v (const u32 1)))))
    (let out (call finish h))
    (call free h)
    (if ok (do (return out)) (do))
    (return "ERR"))

  (fn probe_values (params) (ret string) (effects alloc)
    (let alpha "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
    (let ok (const bool true))
    (let i (const u64 0))
    (while (and ok (lt i (str.len alpha))) (do
      (if (ne (call base62_value (str.byte_at alpha i)) (cast wrap i64 i))
        (do (set ok (const bool false))) (do))
      (set i (add i (const u64 1)))))
    (let bad " !+=")
    (set i (const u64 0))
    (while (and ok (lt i (str.len bad))) (do
      (if (ne (call base62_value (str.byte_at bad i)) (const i64 -1))
        (do (set ok (const bool false))) (do))
      (set i (add i (const u64 1)))))
    (if ok (do (return "ok")) (do))
    (return "bad"))

'''

header_fmt = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only base62_encode base62_decode_or base62_char base62_value hex_encode))
  (import "{root}/lib/std/strbuf.anl" (only new append_byte finish free))
  (import "{root}/lib/std/string.anl" (only println_string))

'''

footer_fmt = "  (fn main (params) (ret u32) (effects io alloc)\n{stmts}    (return (const u32 0)))\n)\n"


def make_chunk_source(mod, chunk_workloads):
    defs = [probe_defs]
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


tmp = Path(tempfile.mkdtemp(prefix="anlangc-base62-"))

# Group operations so each interpreter run stays below its 1M step limit.
chunks = []
cur = []
cur_cost = 0
for w in workloads:
    cost = w["weight"] * w["weight"]
    if cur and (cur_cost + cost > 20000 or len(cur) >= 6):
        chunks.append(cur)
        cur = []
        cur_cost = 0
    cur.append(w)
    cur_cost += cost
if cur:
    chunks.append(cur)

interp_out = b""
for ci, chunk_workloads in enumerate(chunks):
    src_text = make_chunk_source(f"base62c{ci}", chunk_workloads)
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
all_defs = [probe_defs]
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
all_src = tmp / "base62_all.anl"
all_src.write_text(
    header_fmt.format(mod="base62all", root=ROOT)
    + "".join(all_defs)
    + footer_fmt.format(stmts="".join(all_lines))
)
exe = tmp / "base62_all"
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
print("base62 smoke ok")
