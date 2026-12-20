#!/usr/bin/env python3
"""Verify std.fmt signed arbitrary-base formatters against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="fmtradixi64-"))

LOWER = "0123456789abcdefghijklmnopqrstuvwxyz"
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1
I64_MIN_EXPR = "(sub (sub (const i64 0) (const i64 9223372036854775807)) (const i64 1))"


def ref_radix_i64(x: int, base: int) -> str:
    if base < 2 or base > 36:
        return ""
    if x == 0:
        return "0"
    neg = x < 0
    n = -x if neg else x
    out = []
    while n > 0:
        out.append(LOWER[n % base])
        n //= base
    s = "".join(reversed(out))
    return "-" + s if neg else s


def i64_expr(v: int) -> str:
    if v == I64_MIN:
        return I64_MIN_EXPR
    return f"(const i64 {v})"


FIXED_RADIX = [
    (0, 10, "0"),
    (0, 2, "0"),
    (42, 8, "52"),
    (-42, 8, "-52"),
    (255, 16, "ff"),
    (-255, 16, "-ff"),
    (-1, 2, "-1"),
    (-1, 10, "-1"),
    (-10, 36, "-a"),
    (255, 36, "73"),
    (255, 37, ""),
    (-5, 1, ""),
    (-5, 0, ""),
    (I64_MAX, 16, "7fffffffffffffff"),
    (I64_MIN, 10, "-9223372036854775808"),
    (I64_MIN, 16, "-8000000000000000"),
    (I64_MIN, 2, "-1" + "0" * 63),
    (I64_MIN, 36, "-1y2p0ij32e8e8"),
]

FIXED_OR = [
    (-255, 16, "BAD", "-ff"),
    (42, 8, "BAD", "52"),
    (123, 2, "BAD", "1111011"),
    (-123, 2, "BAD", "-1111011"),
    (12, 37, "BAD", "BAD"),
    (12, 0, "bad", "bad"),
    (12, 1, "", ""),
]

# Sanity-check the independent Python reference against the task table.
for x, base, want in FIXED_RADIX:
    assert ref_radix_i64(x, base) == want, (x, base, want)
for x, base, fallback, want in FIXED_OR:
    expected = ref_radix_i64(x, base) if 2 <= base <= 36 else fallback
    assert expected == want, (x, base, fallback, want)

lines = []
expected_lines = []


def add_radix(x: int, base: int):
    lines.append(
        f'    (println (call radix_i64 {i64_expr(x)} (const u64 {base})))'
    )
    expected_lines.append(ref_radix_i64(x, base))


def add_or(x: int, base: int, fallback: str):
    esc = fallback.replace("\\", "\\\\").replace('"', '\\"')
    lines.append(
        f'    (println (call radix_i64_or {i64_expr(x)} (const u64 {base}) "{esc}"))'
    )
    expected_lines.append(
        ref_radix_i64(x, base) if 2 <= base <= 36 else fallback
    )


for x, base, _ in FIXED_RADIX:
    add_radix(x, base)
for x, base, fallback, _ in FIXED_OR:
    add_or(x, base, fallback)

rng = random.Random(20261221)
RANDOM_BOUNDARIES = [
    0, 1, -1, 2, -2, I64_MAX, I64_MAX - 1, I64_MIN, I64_MIN + 1,
]
for _ in range(140):
    kind = rng.randrange(6)
    if kind == 0:
        x = rng.choice(RANDOM_BOUNDARIES)
    elif kind == 1:
        # Near the i64 bounds.
        x = I64_MAX - rng.randrange(1 << 20)
        if rng.randrange(2):
            x = I64_MIN + rng.randrange(1 << 20)
    elif kind == 2:
        x = -rng.randrange(1 << 40)
    else:
        x = rng.randrange(I64_MIN, I64_MAX + 1)
    base = rng.randrange(2, 37)
    add_radix(x, base)

# Invalid-base radix_i64_or cases with varied fallbacks.
for base in [0, 1, 37, 64, 255, (1 << 64) - 1]:
    for x in [0, 12, -12, I64_MIN, I64_MAX]:
        fallback = ["BAD", "bad", "", "fall-back 42"][(base + abs(x)) % 4]
        add_or(x, base, fallback)

# Invalid-base radix_i64 cases.
for base in [0, 1, 37, 64]:
    for x in [0, -5, I64_MIN, I64_MAX]:
        add_radix(x, base)


def make_source(body_lines):
    blocks = [body_lines[i:i + 25] for i in range(0, len(body_lines), 25)]
    parts = [
        f'(anl 1 (module fmtradixi64)\n'
        f'  (import "{ROOT}/lib/std/fmt.anl" (only radix_i64 radix_i64_or))'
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
    chunk_src = tmp / f"fmtradixi64_{start}.anl"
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

    exe = tmp / f"fmtradixi64_{start}"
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
print("fmt radix i64 smoke ok")
