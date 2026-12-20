#!/usr/bin/env python3
"""Verify std.string edit_distance / hamming_distance_or against Python references."""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

tmp = Path(tempfile.mkdtemp(prefix="stringdist-"))


def ref_edit_distance(a: str, b: str) -> int:
    x = a.encode("utf-8")
    y = b.encode("utf-8")
    if len(x) < len(y):
        x, y = y, x
    prev = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        curr = [i] + [0] * len(y)
        for j, cy in enumerate(y, 1):
            cost = 0 if cx == cy else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def ref_hamming_or(a: str, b: str, fallback: int) -> int:
    x = a.encode("utf-8")
    y = b.encode("utf-8")
    if len(x) != len(y):
        return fallback
    return sum(1 for u, v in zip(x, y) if u != v)


def anl_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


lines = []
expected_lines = []


def add_edit(a: str, b: str, expected=None):
    want = ref_edit_distance(a, b)
    if expected is not None:
        assert want == expected, (a, b, want, expected)
    lines.append(
        f'    (println (call edit_distance "{anl_escape(a)}" '
        f'"{anl_escape(b)}"))'
    )
    expected_lines.append(str(want))


def add_hamming(a: str, b: str, fallback: int, expected=None):
    want = ref_hamming_or(a, b, fallback)
    if expected is not None:
        assert want == expected, (a, b, fallback, want, expected)
    lines.append(
        f'    (println (call hamming_distance_or "{anl_escape(a)}" '
        f'"{anl_escape(b)}" (const u64 {fallback})))'
    )
    expected_lines.append(str(want))


EDIT_FIXED = [
    ("", "", 0),
    ("", "abc", 3),
    ("abc", "", 3),
    ("abc", "abc", 0),
    ("a", "b", 1),
    ("ab", "ba", 2),
    ("kitten", "sitting", 3),
    ("flaw", "lawn", 2),
    ("123456789", "12345678", 1),
    ("héllo", "hello", 2),
    ("hello", "héllo", 2),
    ("🚀a", "a", 4),
    ("", "🚀", 4),
]

HAMMING_FIXED = [
    ("abc", "axc", 999, 1),
    ("abc", "abc", 999, 0),
    ("", "", 999, 0),
    ("abc", "ab", 999, 999),
    ("héllo", "hallo", 999, 999),
    ("é", "e", 999, 999),
    ("abcd", "abxd", 7, 1),
    ("abcd", "abxd", 0, 1),
]

for a, b, want in EDIT_FIXED:
    add_edit(a, b, want)
# Explicit symmetry check on fixed vectors.
for a, b, _ in EDIT_FIXED:
    add_edit(b, a)

for a, b, fallback, want in HAMMING_FIXED:
    add_hamming(a, b, fallback, want)

# Additional fixed multibyte cases (UTF-8 bytewise semantics).
MULTIBYTE_FIXED_EDIT = [
    ("中", "中国"),
    ("😀", "😁"),
    ("aé", "a中"),
    ("é中", "中é"),
    ("🚀é中", "aé中"),
    ("😀😀", "😀"),
]
for a, b in MULTIBYTE_FIXED_EDIT:
    add_edit(a, b)
    add_edit(b, a)

MULTIBYTE_FIXED_HAMMING = [
    ("é", "中", 7),
    ("😀", "🚀", 7),
    ("中", "中", 7),
    ("中", "国", 7),
    ("😀a", "😁a", 7),
]
for a, b, fallback in MULTIBYTE_FIXED_HAMMING:
    add_hamming(a, b, fallback)

# Fixed-seed random printable ASCII pairs, covering equal and unequal lengths.
rng = random.Random(20261221)
RANDOM_PAIRS = 96
equal_count = 0
unequal_count = 0
for idx in range(RANDOM_PAIRS):
    la = rng.randint(0, 40)
    if idx % 2 == 0:
        lb = la
        equal_count += 1
    else:
        lb = rng.randint(0, 40)
        if lb == la:
            lb = (lb + 1) % 41
        unequal_count += 1
    a = "".join(chr(rng.randint(32, 126)) for _ in range(la))
    b = "".join(chr(rng.randint(32, 126)) for _ in range(lb))
    if a.encode("utf-8") == b.encode("utf-8"):
        # Keep a self-pair occasionally while ensuring most pairs differ.
        pass
    add_edit(a, b)
    add_edit(b, a)
    fallback = rng.choice([0, 7, 42, 999, 123456789])
    add_hamming(a, b, fallback)
    add_hamming(b, a, fallback)

assert equal_count >= 10 and unequal_count >= 10


def make_source(body_lines):
    blocks = [body_lines[i:i + 25] for i in range(0, len(body_lines), 25)]
    parts = [
        f'(anl 1 (module stringdist)\n'
        f'  (import "{ROOT}/lib/std/string.anl" '
        f'(only edit_distance hamming_distance_or))'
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
    print(f"{label} mismatch at byte {pos}: got={got[pos:pos + 40]!r} "
          f"expected={expected[pos:pos + 40]!r}")
    got_lines = got.split(b"\n")
    exp_lines = expected.split(b"\n")
    for i in range(max(len(got_lines), len(exp_lines))):
        g = got_lines[i] if i < len(got_lines) else b"<missing>"
        e = exp_lines[i] if i < len(exp_lines) else b"<missing>"
        if g != e:
            print(f"  first diff line {i + 1}: got={g!r} expected={e!r}")
            break


CHUNK = 8
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_lines = lines[start:start + CHUNK]
    chunk_expected = (
        "\n".join(expected_lines[start:start + CHUNK]) + "\n"
    ).encode("utf-8")
    chunk_src = tmp / f"stringdist_{start}.anl"
    chunk_src.write_text(make_source(chunk_lines), encoding="utf-8")

    ri = subprocess.run(
        [str(ANLANG), "run", str(chunk_src)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if ri.returncode != 0:
        print(f"interp chunk {start} failed:")
        print(ri.stderr.decode(errors="replace"))
        sys.exit(1)
    interp_expected = chunk_expected + b"0\n"
    if ri.stdout != interp_expected:
        first_diff(ri.stdout, interp_expected, f"interp chunk {start}")
        print(ri.stderr.decode(errors="replace"))
        sys.exit(1)
    interp_out.extend(chunk_expected)

    exe = tmp / f"stringdist_{start}"
    rb = subprocess.run(
        [str(ANLANG), "build", str(chunk_src), "-o", str(exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if rb.returncode != 0:
        print(f"native build chunk {start} failed:")
        print(rb.stderr.decode(errors="replace"))
        sys.exit(1)
    rn = subprocess.run(
        [str(exe)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if rn.returncode != 0:
        print(f"native chunk {start} failed:")
        print(rn.stderr.decode(errors="replace"))
        sys.exit(1)
    if rn.stdout != chunk_expected:
        first_diff(rn.stdout, chunk_expected, f"native chunk {start}")
        print(rn.stderr.decode(errors="replace"))
        sys.exit(1)
    native_out.extend(rn.stdout)

expected = ("\n".join(expected_lines) + "\n").encode("utf-8")
if bytes(interp_out) != expected:
    first_diff(bytes(interp_out), expected, "interp total")
    sys.exit(1)
if bytes(native_out) != expected:
    first_diff(bytes(native_out), expected, "native total")
    sys.exit(1)
if bytes(interp_out) != bytes(native_out):
    first_diff(bytes(interp_out), bytes(native_out), "interp vs native")
    sys.exit(1)
print("string distance smoke ok")
