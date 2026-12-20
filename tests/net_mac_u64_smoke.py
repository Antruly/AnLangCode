#!/usr/bin/env python3
"""Cross-check std.net MAC-48 <-> u64 helpers against a Python reference.

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against expected values computed with an independent Python
reference implementation (cross-checked with the `re` module and integer
formatting).
"""
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

HEX_DIGITS = "0123456789abcdefABCDEF"
FAIL = 0xDEADBEEFCAFE

MAC_RE = re.compile(r"[0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}(?:\1[0-9A-Fa-f]{2}){4}")


def ref_is_valid(s: str) -> bool:
    """Strict MAC-48 text: 17 ASCII bytes, 6 x 2 hex digits, uniform ':' or '-'."""
    raw = s.encode("utf-8")
    if len(raw) != 17:
        return False
    if any(b >= 128 for b in raw):
        return False
    seps = {raw[2], raw[5], raw[8], raw[11], raw[14]}
    if seps != {ord(":")} and seps != {ord("-")}:
        return False
    for i in range(17):
        if i in (2, 5, 8, 11, 14):
            continue
        if chr(raw[i]) not in HEX_DIGITS:
            return False
    return True


def ref_to_u64(s: str, fallback: int) -> int:
    if not ref_is_valid(s):
        return fallback
    return int(s.replace(":", "").replace("-", ""), 16)


def ref_from_u64(v: int) -> str:
    low = v & 0xFFFFFFFFFFFF
    return ":".join(f"{b:02x}" for b in low.to_bytes(6, "big"))


def ref_canonical(s: str) -> str:
    return ":".join(s[i:i + 2].lower() for i in range(0, 17, 3))


def str_lit(s: str) -> str:
    parts = []
    for ch in s:
        code = ord(ch)
        if ch == '"':
            parts.append('\\"')
        elif ch == "\\":
            parts.append("\\\\")
        elif ch == "\n":
            parts.append("\\n")
        elif ch == "\r":
            parts.append("\\r")
        elif ch == "\t":
            parts.append("\\t")
        elif 32 <= code < 127:
            parts.append(ch)
        else:
            parts.append(f"\\u{{{code:x}}}")
    return '"' + "".join(parts) + '"'


valid_vectors = [
    ("00:1A:2B:3C:4D:5E", 0x001A2B3C4D5E),
    ("00-1a-2b-3c-4d-5e", 0x001A2B3C4D5E),
    ("aa:bb:cc:dd:ee:ff", 0xAABBCCDDEEFF),
    ("FF-FF-FF-FF-FF-FF", 0xFFFFFFFFFFFF),
    ("00:00:00:00:00:01", 1),
    ("80:00:00:00:00:00", 0x800000000000),
]

invalid_vectors = [
    "",
    "00:1A:2B:3C:4D",
    "00:1A-2B:3C:4D:5E",
    "0g:1a:2b:3c:4d:5e",
    "00:1a:2b:3c:4d:5e ",
    "001a.2b3c.4d5e",
    "00:1a:2b:3c:4d:5\x00",
    "éééééééab:",
]

assert ref_to_u64("00:1A:2B:3C:4D:5E", FAIL) == 112394521950
assert ref_to_u64("00:1A:2B:3C:4D:5E", FAIL) == 0x001A2B3C4D5E
for s, expected in valid_vectors:
    assert ref_is_valid(s), s
    assert ref_to_u64(s, FAIL) == expected, (s, ref_to_u64(s, FAIL))
    assert MAC_RE.fullmatch(s) is not None, s
for s in invalid_vectors:
    assert not ref_is_valid(s), repr(s)
    assert MAC_RE.fullmatch(s) is None, repr(s)
    assert ref_to_u64(s, FAIL) == FAIL

from_vectors = [
    0,
    1,
    0x001A2B3C4D5E,
    0xFFFFFFFFFFFF,
    0x800000000000,
    0x0123456789AB,
    0xFFFFFFFFFFFFFFFF,
    0x1230000000000000,
    0xDEADBEEFCAFEBABE,
    0x0123456789ABCDEF,
]
for v in from_vectors:
    assert 0 <= v < (1 << 64)
assert ref_from_u64(0xFFFFFFFFFFFFFFFF) == "ff:ff:ff:ff:ff:ff"
assert ref_from_u64(0x1230000000000000) == "00:00:00:00:00:00"
assert ref_from_u64(0xDEADBEEFCAFEBABE) == "be:ef:ca:fe:ba:be"
assert ref_from_u64(0x0123456789ABCDEF) == "45:67:89:ab:cd:ef"

rng = random.Random(20261223)
random_values = [rng.getrandbits(48) for _ in range(120)]
random_macs = []
for _ in range(120):
    raw = rng.getrandbits(48).to_bytes(6, "big")
    sep = rng.choice([":", "-"])
    groups = []
    for byte in raw:
        text = f"{byte:02x}"
        chars = [c.upper() if rng.random() < 0.5 else c for c in text]
        groups.append("".join(chars))
    random_macs.append(sep.join(groups))

for v in random_values:
    assert ref_to_u64(ref_from_u64(v), FAIL) == v
    assert ref_from_u64(v) == ":".join(f"{b:02x}" for b in v.to_bytes(6, "big"))
for s in random_macs:
    assert ref_is_valid(s), s
    assert ref_from_u64(ref_to_u64(s, FAIL)) == ref_canonical(s), s

cases = []

# mac_to_u64_or: fixed valid and invalid vectors, printed as raw hex.
for s, expected in valid_vectors:
    cases.append((
        [f"    (call println_string (str.from_u64_hex (call mac_to_u64_or {str_lit(s)} (const u64 {FAIL}))))"],
        [f"{expected:x}"],
    ))
for s in invalid_vectors:
    cases.append((
        [f"    (call println_string (str.from_u64_hex (call mac_to_u64_or {str_lit(s)} (const u64 {FAIL}))))"],
        [f"{FAIL:x}"],
    ))

# mac_from_u64: fixed vectors including high-bit truncation.
for v in from_vectors:
    cases.append((
        [f"    (call println_string (call mac_from_u64 (const u64 {v})))"],
        [ref_from_u64(v)],
    ))

# Round trips over random 48-bit values.
for v in random_values:
    cases.append((
        [
            f"    (call println_string (str.from_u64_hex (call mac_to_u64_or (call mac_from_u64 (const u64 {v})) (const u64 {FAIL}))))",
            f"    (call println_string (call mac_from_u64 (const u64 {v})))",
        ],
        [f"{v:x}", ref_from_u64(v)],
    ))

# Random valid MAC texts (mixed case, uniform separator).
for s in random_macs:
    value = ref_to_u64(s, FAIL)
    canon = ref_canonical(s)
    cases.append((
        [
            f"    (call println_string (str.from_u64_hex (call mac_to_u64_or {str_lit(s)} (const u64 {FAIL}))))",
            f"    (call println_string (call mac_from_u64 (call mac_to_u64_or {str_lit(s)} (const u64 {FAIL}))))",
        ],
        [f"{value:x}", canon],
    ))

assert len(cases) >= 120 + 120 + len(valid_vectors) + len(invalid_vectors) + len(from_vectors)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-net-mac-u64-"))


def render(case_slice):
    lines = [
        "(anl 1 (module macu64nettest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only mac_to_u64_or mac_from_u64))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for calls, _ in group:
            lines.extend(calls)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(line for _, expected in case_slice for line in expected) + "\n").encode()


expected_all = case_expected(cases)

chunk_size = 25
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"mac_u64_chunk_{idx}.anl"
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

all_src = tmp / "mac_u64_all.anl"
all_src.write_text(render(cases))
exe = tmp / "macu64bin"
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

print("net mac u64 smoke ok")
