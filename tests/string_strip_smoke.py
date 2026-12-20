#!/usr/bin/env python3
"""Verify std.string prefix/suffix strip helpers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="stripstring-"))


def ref_strip_prefix(s: bytes, prefix: bytes, fallback: bytes) -> bytes:
    if prefix == b"":
        return s
    if s.startswith(prefix):
        return s[len(prefix):]
    return fallback


def ref_strip_suffix(s: bytes, suffix: bytes, fallback: bytes) -> bytes:
    if suffix == b"":
        return s
    if s.endswith(suffix):
        return s[:-len(suffix)]
    return fallback


lines = []
expected_lines = []


def add_prefix(s: bytes, prefix: bytes, fallback: bytes, expected=None):
    out = ref_strip_prefix(s, prefix, fallback)
    if expected is not None:
        assert out == expected, (s, prefix, fallback, out, expected)
    lines.append(
        '    (call println_string (call hex_encode '
        f'(call strip_prefix_or (call mk "{s.hex()}") (call mk "{prefix.hex()}") '
        f'(call mk "{fallback.hex()}"))))'
    )
    expected_lines.append(out.hex())


def add_suffix(s: bytes, suffix: bytes, fallback: bytes, expected=None):
    out = ref_strip_suffix(s, suffix, fallback)
    if expected is not None:
        assert out == expected, (s, suffix, fallback, out, expected)
    lines.append(
        '    (call println_string (call hex_encode '
        f'(call strip_suffix_or (call mk "{s.hex()}") (call mk "{suffix.hex()}") '
        f'(call mk "{fallback.hex()}"))))'
    )
    expected_lines.append(out.hex())


# Fixed prefix vectors from the task table.
for s, prefix, fallback, expected in [
    ("HelloWorld", "Hello", "X", "World"),
    ("HelloWorld", "hello", "X", "X"),
    ("HelloWorld", "", "X", "HelloWorld"),
    ("abc", "abc", "X", ""),
    ("abc", "abcd", "X", "X"),
    ("", "", "X", ""),
    ("", "a", "X", "X"),
    ("héllo", "h", "X", "éllo"),
]:
    add_prefix(
        s.encode("utf-8"), prefix.encode("utf-8"), fallback.encode("utf-8"),
        expected.encode("utf-8"),
    )

# Fixed suffix vectors from the task table.
for s, suffix, fallback, expected in [
    ("HelloWorld.txt", ".txt", "X", "HelloWorld"),
    ("HelloWorld.txt", ".md", "X", "X"),
    ("abc", "", "X", "abc"),
    ("abc", "abc", "X", ""),
    ("abc", "bc", "X", "a"),
    ("", "", "X", ""),
    ("", "a", "X", "X"),
    ("héllo", "o", "X", "héll"),
]:
    add_suffix(
        s.encode("utf-8"), suffix.encode("utf-8"), fallback.encode("utf-8"),
        expected.encode("utf-8"),
    )

# Fixed-seed randomized cases.
rng = random.Random(20261228)
chars = list("aAzZ09._- ") + ["é", "É", "中", "😀", "\x00", "\n"]
for _ in range(120):
    s = "".join(rng.choice(chars) for _ in range(rng.randrange(0, 18))).encode("utf-8")
    fallback = "".join(rng.choice(chars) for _ in range(rng.randrange(0, 5))).encode("utf-8")
    slen = len(s)
    cut = rng.randrange(0, slen + 1)
    pcut = rng.randrange(0, slen + 1)
    prefix_choices = [
        b"",
        s,
        s + b"x",
        s[:cut],
        b"z" + s,
        "中".encode("utf-8"),
    ]
    prefix = prefix_choices[rng.randrange(len(prefix_choices))]
    suffix_choices = [
        b"",
        s,
        b"x" + s,
        s[pcut:],
        s + b"z",
        "😀".encode("utf-8"),
    ]
    suffix = suffix_choices[rng.randrange(len(suffix_choices))]
    add_prefix(s, prefix, fallback)
    add_suffix(s, suffix, fallback)

HEADER = f'''(anl 1 (module stringstrip)
  (import "{ROOT}/lib/std/string.anl" (only strip_prefix_or strip_suffix_or println_string))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or hex_encode))
  (fn mk (params (h string)) (ret string) (effects alloc)
    (return (call hex_decode_or h "<FAIL>")))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + "\n".join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run and the native backend
# limits each function to 2048 temporaries, so run both over chunks and
# concatenate stdout.
CHUNK = 30
interp_out = bytearray()
native_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_cases = lines[start:start + CHUNK]
    chunk_src = tmp / f"stringstrip_{start}.anl"
    chunk_src.write_text(make_source(chunk_cases), encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)
    exe = tmp / f"stringstrip_{start}"
    rb = subprocess.run([str(ANLANG), "build", str(chunk_src), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0:
        print(rb.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rn.returncode != 0 or rn.stdout != chunk_expected:
        print("native:", rn.stdout); print("expected:", chunk_expected)
        print(rn.stderr.decode()); sys.exit(1)
    native_out.extend(rn.stdout)

if bytes(interp_out) != expected or bytes(native_out) != expected:
    print("interp:", bytes(interp_out)); print("native:", bytes(native_out))
    print("expected:", expected)
    sys.exit(1)
print("string strip smoke ok")
