#!/usr/bin/env python3
"""Verify std.fmt arbitrary-base (2..36) formatters against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="fmtbase-"))

LOWER = "0123456789abcdefghijklmnopqrstuvwxyz"
UPPER = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def ref_radix(x: int, base: int, upper: bool) -> str:
    if base < 2 or base > 36:
        return ""
    if x == 0:
        return "0"
    digits = UPPER if upper else LOWER
    out = []
    while x > 0:
        out.append(digits[x % base])
        x //= base
    return "".join(reversed(out))


FIXED_TABLE = [
    (0, 2, "0", "0"),
    (0, 36, "0", "0"),
    (1, 2, "1", "1"),
    (255, 16, "ff", "FF"),
    (255, 36, "73", "73"),
    (1000, 10, "1000", "1000"),
    (123456789, 36, "21i3v9", "21I3V9"),
    (123456789, 2, "111010110111100110100010101", "111010110111100110100010101"),
    (18446744073709551615, 36, "3w5e11264sgsf", "3W5E11264SGSF"),
    (18446744073709551615, 16, "ffffffffffffffff", "FFFFFFFFFFFFFFFF"),
    (18446744073709551615, 2, "1" * 64, "1" * 64),
]
INVALID_BASES = [0, 1, 37, 64, 255, 18446744073709551615]
INVALID_XS = [123, 0, 18446744073709551615]

# Sanity-check the independent Python reference against the task table.
for x, base, lower, upper in FIXED_TABLE:
    assert ref_radix(x, base, False) == lower, (x, base)
    assert ref_radix(x, base, True) == upper, (x, base)
for base in INVALID_BASES:
    for x in INVALID_XS:
        assert ref_radix(x, base, False) == ""
        assert ref_radix(x, base, True) == ""

cases = [(x, base) for x, base, _, _ in FIXED_TABLE]
for x in INVALID_XS:
    for base in INVALID_BASES:
        cases.append((x, base))
rng = random.Random(20261220)
for _ in range(100):
    x = rng.getrandbits(64)
    for base in range(2, 37):
        cases.append((x, base))

# Fixed expected lines for every case, both variants (table + invalid + 7000 random).
lines = []
expected_lines = []
for x, base in cases:
    lines.append(
        f'    (println (call radix_u64 (const u64 {x}) (const u64 {base})))'
    )
    expected_lines.append(ref_radix(x, base, False))
    lines.append(
        f'    (println (call radix_u64_upper (const u64 {x}) (const u64 {base})))'
    )
    expected_lines.append(ref_radix(x, base, True))

assert len(cases) * 2 >= 7000


def make_source(body_lines):
    # Split into helper functions so each stays under the backend's temporary
    # limit while a chunk is still cheap to compile natively.
    blocks = [body_lines[i:i + 25] for i in range(0, len(body_lines), 25)]
    parts = [
        f'(anl 1 (module fmtbase)\n'
        f'  (import "{ROOT}/lib/std/fmt.anl" (only radix_u64 radix_u64_upper))'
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
    chunk_src = tmp / f"fmtbase_{start}.anl"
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

    exe = tmp / f"fmtbase_{start}"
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
print("fmt base smoke ok")
