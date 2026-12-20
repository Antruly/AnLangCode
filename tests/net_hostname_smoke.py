#!/usr/bin/env python3
"""Cross-check std.net hostname validation/canonicalization against a Python reference.

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values computed with an independent Python
reference implementation.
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

LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
DIGITS = "0123456789"
ALNUM = LETTERS + DIGITS


def ref_is_valid(s: str) -> bool:
    """RFC 1035/1123 ASCII hostname validation per the task contract."""
    if not s.isascii():
        return False
    if s == "":
        return False
    if s.endswith("."):
        s = s[:-1]
    if not (1 <= len(s) <= 253):
        return False
    for label in s.split("."):
        if not (1 <= len(label) <= 63):
            return False
        if label[0] == "-" or label[-1] == "-":
            return False
        for ch in label:
            if ch in ALNUM:
                continue
            if ch == "-":
                continue
            return False
    return True


def ref_canonical(s: str) -> str:
    """Lowercase ASCII hostname without the optional single trailing dot."""
    if not ref_is_valid(s):
        raise ValueError(s)
    if s.endswith("."):
        s = s[:-1]
    return "".join(chr(ord(ch) + 32) if "A" <= ch <= "Z" else ch for ch in s)


max_name = "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "." + "d" * 61
too_long = "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "." + "d" * 62

valid_vectors = [
    "localhost",
    "Example.COM",
    "Example.COM.",
    "a",
    "a.",
    "a" * 63,
    max_name,
    max_name + ".",
    "1.2.3.4",
    "xn--bcher-kva.example",
    "a-b.c-d",
]

invalid_vectors = [
    "",
    ".",
    "-a.com",
    "a-.com",
    "a..b",
    ".a",
    "a" * 64,
    too_long,
    "a_b.com",
    "a b.com",
    "a/b",
    "café.example",
    "a..",
]

for s in valid_vectors:
    assert ref_is_valid(s), s
    assert ref_canonical(s) == ref_canonical(s).lower(), s
assert ref_canonical("Example.COM.") == "example.com"
assert ref_canonical("a.") == "a"
assert ref_canonical("xn--bcher-kva.example") == "xn--bcher-kva.example"
assert len(max_name) == 253 and len(too_long) == 254
for s in invalid_vectors:
    assert not ref_is_valid(s), s

rng = random.Random(20261220)
JUNK = " _/!@#$%^&*()+=\t~,;:'\"<>?[]{}|\\é中"


def exact_label(r: random.Random, length: int) -> str:
    if length == 1:
        return r.choice(ALNUM)
    middle = "".join(r.choice(ALNUM + "--") for _ in range(length - 2))
    return r.choice(ALNUM) + middle + r.choice(ALNUM)


def random_valid_hostname(r: random.Random) -> str:
    while True:
        labels = []
        total = 0
        target = r.randint(1, 6)
        for _ in range(target):
            sep = 1 if labels else 0
            room = 253 - total - sep
            if room < 1:
                break
            length = r.randint(1, min(63, room))
            labels.append(exact_label(r, length))
            total += sep + length
        host = ".".join(labels)
        if r.random() < 0.35:
            host += "."
        if ref_is_valid(host):
            return host


random_valid = [random_valid_hostname(rng) for _ in range(80)]
assert len(random_valid) >= 60
assert all(ref_is_valid(s) for s in random_valid)

random_invalid = []
for i in range(60):
    kind = i % 5
    base = random_valid_hostname(rng).rstrip(".")
    while True:
        if kind == 0:
            # Overlong label (>63 bytes).
            lab = "".join(rng.choice(ALNUM) for _ in range(rng.randint(64, 80)))
            s = lab if rng.random() < 0.5 else lab + ".example"
        elif kind == 1:
            # Illegal character or non-ASCII byte.
            ch = rng.choice(JUNK)
            pos = rng.randrange(len(base) + 1)
            s = base[:pos] + ch + base[pos:]
        elif kind == 2:
            # Leading or trailing hyphen on a label.
            lab = "".join(rng.choice(ALNUM) for _ in range(rng.randint(1, 10)))
            bad = ("-" + lab) if rng.random() < 0.5 else (lab + "-")
            if rng.random() < 0.5:
                s = bad
            else:
                s = bad + "." + "".join(rng.choice(ALNUM) for _ in range(3))
        elif kind == 3:
            # Empty label: leading dot, or internal/adjacent dots.
            if rng.random() < 0.4:
                s = "." + base
            else:
                pos = rng.randrange(len(base) + 1)
                s = base[:pos] + ".." + base[pos:]
        else:
            # Double trailing dot.
            s = base + ".."
        if not ref_is_valid(s):
            random_invalid.append(s)
            break
assert len(random_invalid) >= 60
assert all(not ref_is_valid(s) for s in random_invalid)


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


cases = []
for s in valid_vectors + invalid_vectors + random_valid + random_invalid:
    valid = ref_is_valid(s)
    if valid:
        expected = ["true", ref_canonical(s)]
    else:
        expected = ["false", "INVALID"]
    cases.append((
        [
            f"    (call println_bool (call hostname_is_valid {str_lit(s)}))",
            f'    (call println_string (call hostname_canonical_or {str_lit(s)} "INVALID"))',
        ],
        expected,
    ))

tmp = Path(tempfile.mkdtemp(prefix="anlangc-net-hostname-"))


def render(case_slice):
    lines = [
        "(anl 1 (module hostnametest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only hostname_is_valid hostname_canonical_or))',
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
    csrc = tmp / f"hostname_chunk_{idx}.anl"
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

all_src = tmp / "hostname_all.anl"
all_src.write_text(render(cases))
exe = tmp / "hostnamebin"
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

print("net hostname smoke ok")
