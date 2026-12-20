#!/usr/bin/env python3
"""Verify std.string 2..36 radix i64 parsers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="parsei64radix-"))

DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1
FB = -5


def digit_value(ch: str):
    if "0" <= ch <= "9":
        return ord(ch) - 48
    if "a" <= ch <= "z":
        return ord(ch) - 97 + 10
    if "A" <= ch <= "Z":
        return ord(ch) - 65 + 10
    return None


def ref_parse(s: str, base: int):
    if base < 2 or base > 36:
        return None
    if len(s) == 0:
        return None
    neg = False
    body = s
    if s[0] == "-":
        neg = True
        body = s[1:]
    if len(body) == 0:
        return None
    acc = 0
    limit = (1 << 63) if neg else I64_MAX
    for ch in body:
        d = digit_value(ch)
        if d is None or d >= base:
            return None
        acc = acc * base + d
        if acc > limit:
            return None
    return -acc if neg else acc


lines = []
expected_lines = []


def add_or(s: str, base: int, fallback: int, expected=None):
    out = ref_parse(s, base)
    want = fallback if out is None else out
    if expected is not None:
        assert want == expected, (s, base, fallback, want, expected)
    lines.append(
        f'    (println (call parse_i64_radix_or "{s}" '
        f'(const u64 {base}) (const i64 {fallback})))'
    )
    expected_lines.append(str(want))


def add_plain(s: str, base: int, expected=None):
    out = ref_parse(s, base)
    want = 0 if out is None else out
    if expected is not None:
        assert want == expected, (s, base, want, expected)
    lines.append(
        f'    (println (call parse_i64_radix "{s}" (const u64 {base})))'
    )
    expected_lines.append(str(want))


def add_both(s: str, base: int, expected=None):
    """Compare both parse_i64_radix_or and parse_i64_radix against the reference."""
    add_or(s, base, FB, expected)
    ref = ref_parse(s, base)
    add_plain(s, base, None if expected is None else (
        0 if ref is None else ref
    ))


# Fixed vectors from the task table.
FIXED_TABLE = [
    ("0", 10, 0),
    ("-0", 10, 0),
    ("-1", 10, -1),
    ("42", 10, 42),
    ("9223372036854775807", 10, 9223372036854775807),
    ("9223372036854775808", 10, FB),
    ("-9223372036854775808", 10, -9223372036854775808),
    ("-9223372036854775809", 10, FB),
    ("+5", 10, FB),
    ("--1", 10, FB),
    ("-", 10, FB),
    ("", 10, FB),
    (" 1", 10, FB),
    ("1 ", 10, FB),
    ("ff", 16, 255),
    ("-FF", 16, -255),
    ("-7fffffffffffffff", 16, -9223372036854775807),
    ("-8000000000000000", 16, -9223372036854775808),
    ("8000000000000000", 16, FB),
    ("-8000000000000001", 16, FB),
    ("1010", 2, 10),
    ("-1010", 2, -10),
    ("z", 36, 35),
    ("-Z", 36, -35),
    ("z", 16, FB),
    ("10", 1, FB),
    ("10", 37, FB),
    ("10", 0, FB),
    ("00000000000000000000000000000000001", 10, 1),
    ("-0000000000000000000000009223372036854775808", 10,
     -9223372036854775808),
]
for s, base, expected in FIXED_TABLE:
    add_both(s, base, expected)

# Custom fallbacks confirm the argument is returned on failure.
for s, base, fallback, expected in [
    ("", 10, 12345, 12345),
    ("nope", 10, -999, -999),
    ("-ff", 16, 999, -255),
    ("-9223372036854775809", 10, 42, 42),
    ("10", 37, -7, -7),
]:
    add_or(s, base, fallback, expected)

# Fixed-seed random cases covering every base 0..37.
rng = random.Random(20261223)
alphabet = "0123456789abcdefghijklmnopqrstuvwxyz" \
           "ABCDEFGHIJKLMNOPQRSTUVWXYZ+-  "

for base in range(0, 38):
    length = rng.randrange(0, 23)
    s = "".join(rng.choice(alphabet) for _ in range(length))
    add_both(s, base)

for _ in range(220):
    length = rng.randrange(0, 23)
    s = "".join(rng.choice(alphabet) for _ in range(length))
    base = rng.randrange(0, 38)
    add_both(s, base)

# Random values near the i64 boundaries in decimal/hex/binary, plus invalid
# rewrites of each representation.
boundary_groups = 0
for delta in range(-2, 3):
    mag = (1 << 63) + delta
    for sign in (1, -1):
        value = sign * mag
        if I64_MIN <= value <= I64_MAX:
            expected = value
        else:
            expected = FB
        for base, rep in (
            (10, str(mag)),
            (16, format(mag, "x")),
            (2, format(mag, "b")),
        ):
            s = ("-" if sign < 0 else "") + rep
            add_both(s, base, expected)
            boundary_groups += 1
            for bad in (" " + s, s + " ", "+" + s,
                        "--" + (s[1:] if s.startswith("-") else s),
                        s + "!", "!" + s):
                add_both(bad, base, FB)

assert boundary_groups >= 30
assert len(lines) >= 500

# Convenience wrapper consistency on valid/invalid inputs.
for s, base, expected in [
    ("-42", 10, -42),
    ("0", 10, 0),
    ("-0", 10, 0),
    ("9223372036854775808", 10, 0),
    ("-9223372036854775809", 10, 0),
    ("-ff", 16, -255),
    ("+5", 10, 0),
    ("", 10, 0),
]:
    add_plain(s, base, expected)


def make_source(body_lines):
    blocks = [body_lines[i:i + 25] for i in range(0, len(body_lines), 25)]
    parts = [
        f'(anl 1 (module parsei64radix)\n'
        f'  (import "{ROOT}/lib/std/string.anl" '
        f'(only parse_i64_radix_or parse_i64_radix))'
    ]
    for bi, block in enumerate(blocks):
        parts.append(
            f'  (fn block_{bi} (params) (ret unit) (effects io alloc)\n'
            + "\n".join(block)
            + '\n    (return (const unit)))'
        )
    calls = "\n".join(f'    (call block_{bi})' for bi in range(len(blocks)))
    parts.append(
        '  (fn main (params) (ret u32) (effects io alloc)\n'
        + calls
        + '\n    (return (const u32 0))))\n'
    )
    return "\n".join(parts)


def first_diff(got: bytes, expected: bytes, label: str):
    n = min(len(got), len(expected))
    pos = n
    for i in range(n):
        if got[i] != expected[i]:
            pos = i
            break
    print(f"{label} mismatch at byte {pos}: got={got[pos:pos+40]!r} "
          f"expected={expected[pos:pos+40]!r}")
    got_lines = got.split(b"\n")
    exp_lines = expected.split(b"\n")
    for i in range(max(len(got_lines), len(exp_lines))):
        g = got_lines[i] if i < len(got_lines) else b"<missing>"
        e = exp_lines[i] if i < len(exp_lines) else b"<missing>"
        if g != e:
            print(f"  first diff line {i + 1}: got={g!r} expected={e!r}")
            break


CHUNK = 200
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_lines = lines[start:start + CHUNK]
    chunk_expected = (
        "\n".join(expected_lines[start:start + CHUNK]) + "\n"
    ).encode("utf-8")
    chunk_src = tmp / f"parsei64radix_{start}.anl"
    chunk_src.write_text(make_source(chunk_lines), encoding="utf-8")

    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(f"interp chunk {start} failed:")
        print(ri.stderr.decode())
        sys.exit(1)
    interp_expected = chunk_expected + b"0\n"
    if ri.stdout != interp_expected:
        first_diff(ri.stdout, interp_expected, f"interp chunk {start}")
        print(ri.stderr.decode())
        sys.exit(1)
    interp_out.extend(chunk_expected)

    exe = tmp / f"parsei64radix_{start}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(f"native build chunk {start} failed:")
        print(rb.stderr.decode())
        sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        first_diff(rn.stdout, chunk_expected, f"native chunk {start}")
        print(rn.stderr.decode())
        sys.exit(1)
    native_out.extend(rn.stdout)

expected = ("\n".join(expected_lines) + "\n").encode("utf-8")
if bytes(interp_out) != expected:
    first_diff(bytes(interp_out), expected, "interp total")
    sys.exit(1)
if bytes(native_out) != expected:
    first_diff(bytes(native_out), expected, "native total")
    sys.exit(1)
print("string parse i64 radix smoke ok")
