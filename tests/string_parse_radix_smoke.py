#!/usr/bin/env python3
"""Verify std.string 2..36 radix u64 parsers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="parseradix-"))

DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
U64_MAX = (1 << 64) - 1
FALLBACK = 77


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
    acc = 0
    for ch in s:
        d = digit_value(ch)
        if d is None or d >= base:
            return None
        acc = acc * base + d
        if acc > U64_MAX:
            return None
    return acc


def ref_encode(x: int, base: int) -> str:
    if base < 2 or base > 36:
        raise ValueError(base)
    if x == 0:
        return "0"
    out = []
    while x > 0:
        out.append(DIGITS[x % base])
        x //= base
    return "".join(reversed(out))


lines = []
expected_lines = []


def add_or(s: str, base: int, fallback: int, expected=None):
    out = ref_parse(s, base)
    want = fallback if out is None else out
    if expected is not None:
        assert want == expected, (s, base, fallback, want, expected)
    lines.append(
        f'    (println (call parse_u64_radix_or "{s}" '
        f'(const u64 {base}) (const u64 {fallback})))'
    )
    expected_lines.append(str(want))


def add_plain(s: str, base: int, expected=None):
    out = ref_parse(s, base)
    want = 0 if out is None else out
    if expected is not None:
        assert want == expected, (s, base, want, expected)
    lines.append(
        f'    (println (call parse_u64_radix "{s}" (const u64 {base})))'
    )
    expected_lines.append(str(want))


# Fixed vectors from the task table.
FIXED_TABLE = [
    ("", 10, 77),
    ("0", 2, 0),
    ("0", 10, 0),
    ("000", 10, 0),
    ("1010", 2, 10),
    ("ff", 16, 255),
    ("FF", 16, 255),
    ("1000", 10, 1000),
    ("21i3v9", 36, 123456789),
    ("21I3V9", 36, 123456789),
    ("3w5e11264sgsf", 36, U64_MAX),
    ("ffffffffffffffff", 16, U64_MAX),
    ("1" * 64, 2, U64_MAX),
    ("18446744073709551616", 10, 77),
    ("3w5e11264sgsg", 36, 77),
    ("1" * 65, 2, 77),
    ("-1", 10, 77),
    ("+1", 10, 77),
    (" 1", 10, 77),
    ("1 ", 10, 77),
    ("0x10", 16, 77),
    ("1_0", 10, 77),
    ("2", 2, 77),
    ("z", 35, 77),
]
for s, base, expected in FIXED_TABLE:
    add_or(s, base, FALLBACK, expected)

INVALID_BASES = [0, 1, 37, 64, 255, U64_MAX]
for base in INVALID_BASES:
    for s in ["123", "", "0"]:
        add_or(s, base, FALLBACK, FALLBACK)
        add_plain(s, base, 0)

# Convenience wrapper checks on valid and invalid inputs.
for s, base, expected in [
    ("ff", 16, 255),
    ("21i3v9", 36, 123456789),
    ("18446744073709551616", 10, 0),
    ("-1", 10, 0),
    ("", 10, 0),
    ("z", 35, 0),
]:
    add_plain(s, base, expected)

# Custom fallback values to confirm the fallback argument is returned.
for s, base, fallback, expected in [
    ("", 10, 12345, 12345),
    ("nope", 10, 999, 999),
    ("ff", 16, 999, 255),
    ("18446744073709551616", 10, 42, 42),
]:
    add_or(s, base, fallback, expected)

# Fixed-seed 64-bit round trips across every base 2..36.
rng = random.Random(20261220)
random_values = [rng.getrandbits(64) for _ in range(120)]
for x in random_values:
    for base in range(2, 37):
        add_or(ref_encode(x, base), base, FALLBACK, x)

# Case-flipped forms of 20 random values must still parse to the original.
for x in random_values[:20]:
    for base in range(2, 37):
        enc = ref_encode(x, base)
        flipped = enc.swapcase()
        add_or(flipped, base, FALLBACK, x)

# Random alphanumeric strings (mixed case) agree with the reference.
alphabet = DIGITS + DIGITS.upper()
for _ in range(300):
    length = rng.randrange(0, 24)
    s = "".join(rng.choice(alphabet) for _ in range(length))
    base = rng.randrange(0, 40)
    add_or(s, base, FALLBACK)

assert len(lines) >= 4200


def make_source(body_lines):
    blocks = [body_lines[i:i + 25] for i in range(0, len(body_lines), 25)]
    parts = [
        f'(anl 1 (module parseradix)\n'
        f'  (import "{ROOT}/lib/std/string.anl" '
        f'(only parse_u64_radix_or parse_u64_radix))'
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
    chunk_src = tmp / f"parseradix_{start}.anl"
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

    exe = tmp / f"parseradix_{start}"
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
print("string parse radix smoke ok")
