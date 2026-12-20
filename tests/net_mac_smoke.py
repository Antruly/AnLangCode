#!/usr/bin/env python3
"""Cross-check std.net MAC-48 validation/canonicalization against a Python reference.

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values computed with an independent Python
reference implementation (independently cross-checked with `re`).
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


def ref_is_valid(s: str) -> bool:
    """Strict MAC-48 text: 17 ASCII bytes, 6 x 2 hex digits, uniform ':' or '-'."""
    if not s.isascii() or len(s) != 17:
        return False
    seps = {s[2], s[5], s[8], s[11], s[14]}
    if seps != {":"} and seps != {"-"}:
        return False
    for i in range(17):
        if i in (2, 5, 8, 11, 14):
            continue
        if s[i] not in HEX_DIGITS:
            return False
    return True


def ref_canonical(s: str) -> str:
    """Lowercase colon-separated canonical MAC-48 for valid input (caller checks validity)."""
    return ":".join(s[i:i + 2].lower() for i in range(0, 17, 3))


MAC_RE = re.compile(r"[0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}(?:\1[0-9A-Fa-f]{2}){4}")

valid_vectors = [
    "00:1A:2B:3C:4D:5E",
    "00-1a-2b-3c-4d-5e",
    "aa:bb:cc:dd:ee:ff",
    "FF-FF-FF-FF-FF-FF",
]
valid_expected = {
    "00:1A:2B:3C:4D:5E": "00:1a:2b:3c:4d:5e",
    "00-1a-2b-3c-4d-5e": "00:1a:2b:3c:4d:5e",
    "aa:bb:cc:dd:ee:ff": "aa:bb:cc:dd:ee:ff",
    "FF-FF-FF-FF-FF-FF": "ff:ff:ff:ff:ff:ff",
}

invalid_vectors = [
    "",
    "00:1a:2b:3c:4d",
    "00:1a:2b:3c:4d:5e:6f",
    "00:1a-2b:3c:4d:5e",
    "00:1a:2b:3c:4d:5e ",
    " 00:1a:2b:3c:4d:5e",
    "00:1a:2b:3c:4d:5e\n",
    "0:1a:2b:3c:4d:5e",
    "000:1a:2b:3c:4d:5e",
    "00:1a:2b:3c:4d:gg",
    "00.1a.2b.3c.4d.5e",
    "001a.2b3c.4d5e",
    "001a2b3c4d5e",
    "00:1a:2b:3c:4d:5e:",
]

fixed = valid_vectors + invalid_vectors
for s in valid_vectors:
    assert ref_is_valid(s), s
    assert ref_canonical(s) == valid_expected[s], (s, ref_canonical(s))
    assert MAC_RE.fullmatch(s) is not None, s
for s in invalid_vectors:
    assert not ref_is_valid(s), s
    assert MAC_RE.fullmatch(s) is None, s

rng = random.Random(20261221)
random_inputs = []


def random_valid(r: random.Random, sep: str) -> str:
    groups = []
    for _ in range(6):
        a = r.choice(HEX_DIGITS)
        b = r.choice(HEX_DIGITS)
        groups.append(a + b)
    return sep.join(groups)


junk = ['g', 'Z', '.', ' ', '/', '_', '~', '"', '\\', ':', '-', '\n']
for i in range(120):
    kind = i % 5
    if kind == 0:
        sep = rng.choice([":", "-"])
        s = random_valid(rng, sep)
    elif kind == 1:
        s = random_valid(rng, rng.choice([":", "-"]))
        # Randomly mix the separators.
        chars = list(s)
        for pos in (2, 5, 8, 11, 14):
            if rng.random() < 0.5:
                chars[pos] = rng.choice([":", "-"])
        s = "".join(chars)
    elif kind == 2:
        s = random_valid(rng, rng.choice([":", "-"]))
        chars = list(s)
        for _ in range(rng.randint(1, 3)):
            pos = rng.randrange(len(chars))
            chars[pos] = rng.choice(junk + list(HEX_DIGITS))
        s = "".join(chars)
    elif kind == 3:
        alphabet = HEX_DIGITS + ":-.gZ /_~" + '\n'
        s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
    else:
        sep = rng.choice([":", "-"])
        s = random_valid(rng, sep)
        mode = rng.randrange(3)
        if mode == 0:
            pos = rng.randrange(len(s))
            s = s[:pos] + s[pos + 1:]
        elif mode == 1:
            pos = rng.randrange(len(s) + 1)
            s = s[:pos] + rng.choice(junk) + s[pos:]
        else:
            pos = rng.randrange(len(s))
            s = s[:pos] + rng.choice(junk) + s[pos + 1:]
    random_inputs.append(s)

assert len(random_inputs) >= 80
assert any(ref_is_valid(s) for s in random_inputs)
assert any(not ref_is_valid(s) for s in random_inputs)


def str_lit(s: str) -> str:
    parts = []
    for ch in s:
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
        else:
            assert 32 <= ord(ch) < 127, repr(ch)
            parts.append(ch)
    return '"' + "".join(parts) + '"'


cases = []
for s in fixed + random_inputs:
    valid = ref_is_valid(s)
    if valid:
        canon = ref_canonical(s)
        expected = ["true", canon]
    else:
        expected = ["false", "BAD"]
    cases.append((
        [
            f"    (call println_bool (call mac_is_valid {str_lit(s)}))",
            f'    (call println_string (call mac_canonical_or {str_lit(s)} "BAD"))',
        ],
        expected,
    ))

# Independent regex review of fixed vectors through the same table.
for s in valid_vectors:
    assert bool(MAC_RE.fullmatch(s)) == ref_is_valid(s) == True
for s in invalid_vectors:
    assert bool(MAC_RE.fullmatch(s)) == ref_is_valid(s) == False

tmp = Path(tempfile.mkdtemp(prefix="anlangc-net-mac-"))


def render(case_slice):
    lines = [
        "(anl 1 (module macnettest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only mac_is_valid mac_canonical_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool))',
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
    csrc = tmp / f"mac_chunk_{idx}.anl"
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

all_src = tmp / "mac_all.anl"
all_src.write_text(render(cases))
exe = tmp / "macbin"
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

print("net mac smoke ok")
