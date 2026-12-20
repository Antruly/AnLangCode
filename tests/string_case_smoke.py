#!/usr/bin/env python3
"""Verify std.string ASCII case-insensitive helpers against a Python reference."""
import random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlstrcase-"))
src = tmp / "stringcase.anl"


def ref_fold(b: bytes) -> bytes:
    return bytes((x + 0x20 if 0x41 <= x <= 0x5A else x) for x in b)


def ref_equals(a: bytes, b: bytes) -> bool:
    return len(a) == len(b) and ref_fold(a) == ref_fold(b)


def ref_starts(s: bytes, prefix: bytes) -> bool:
    return len(prefix) <= len(s) and ref_fold(s[:len(prefix)]) == ref_fold(prefix)


def ref_ends(s: bytes, suffix: bytes) -> bool:
    return len(suffix) <= len(s) and ref_fold(s[len(s) - len(suffix):]) == ref_fold(suffix)


lines = []
expected_lines = []


def add(fn, a: bytes, b: bytes, expected: bool):
    lines.append(f'    (call println_string (call {fn} (call mk "{a.hex()}") (call mk "{b.hex()}")))')
    expected_lines.append("1" if expected else "0")


def add_equals(a: bytes, b: bytes, expected=None):
    want = ref_equals(a, b) if expected is None else expected
    add("p_equals", a, b, want)


def add_starts(s: bytes, prefix: bytes, expected=None):
    want = ref_starts(s, prefix) if expected is None else expected
    add("p_starts", s, prefix, want)


def add_ends(s: bytes, suffix: bytes, expected=None):
    want = ref_ends(s, suffix) if expected is None else expected
    add("p_ends", s, suffix, want)


# equals_ignore_case fixed cases.
for a, b, expected in [
    ("", "", True),
    ("abc", "ABC", True),
    ("aBcD", "AbCd", True),
    ("abc", "ab", False),
    ("abc", "abd", False),
    ("a1", "A1", True),
    ("É", "é", False),
    ("a\x00b", "A\x00B", True),
    ("a\x00b", "a\x00c", False),
    ("中文AbC", "中文aBc", True),
]:
    add_equals(a.encode("utf-8"), b.encode("utf-8"), expected)

# starts_with_ignore_case fixed cases.
for s, prefix, expected in [
    ("HelloWorld", "hello", True),
    ("Hello", "helloWorld", False),
    ("abc", "", True),
    ("", "", True),
    ("", "a", False),
    ("Éclair", "é", False),
    ("a\x00b", "A\x00", True),
]:
    add_starts(s.encode("utf-8"), prefix.encode("utf-8"), expected)

# ends_with_ignore_case fixed cases.
for s, suffix, expected in [
    ("HelloWORLD", "world", True),
    ("ab", "abc", False),
    ("abc", "", True),
    ("", "", True),
    ("", "a", False),
    ("Éclair", "CLAIR", True),
    ("Éclair", "éclair", False),
    ("x\x00Y", "Z\x00y", False),
    ("x\x00Y", "y", True),
]:
    add_ends(s.encode("utf-8"), suffix.encode("utf-8"), expected)

# Fixed-seed randomized pairs; all three helpers compared against the reference.
rng = random.Random(20261221)
chars = list("aAzZ09~ ") + ["é", "É", "中", "😀", "\x00"]
for idx in range(120):
    a = "".join(rng.choice(chars) for _ in range(rng.randrange(0, 14))).encode("utf-8")
    b = "".join(rng.choice(chars) for _ in range(rng.randrange(0, 14))).encode("utf-8")
    add_equals(a, b)
    add_starts(a, b)
    add_ends(a, b)

HEADER = f'''(anl 1 (module stringcase)
  (import "{ROOT}/lib/std/string.anl" (only equals_ignore_case starts_with_ignore_case ends_with_ignore_case println_string))
  (import "{ROOT}/lib/std/codec.anl" (only hex_decode_or))
  (fn mk (params (h string)) (ret string) (effects alloc)
    (return (call hex_decode_or h "<FAIL>")))
  (fn p_equals (params (a string) (b string)) (ret string) (effects)
    (if (call equals_ignore_case a b) (do (return "1")) (do))
    (return "0"))
  (fn p_starts (params (a string) (b string)) (ret string) (effects)
    (if (call starts_with_ignore_case a b) (do (return "1")) (do))
    (return "0"))
  (fn p_ends (params (a string) (b string)) (ret string) (effects)
    (if (call ends_with_ignore_case a b) (do (return "1")) (do))
    (return "0"))
  (fn main (params) (ret u32) (effects io alloc)
'''


def make_source(body_lines):
    return HEADER + chr(10).join(body_lines) + "\n    (return (const u32 0))))\n"


expected = ("\n".join(expected_lines) + "\n").encode("utf-8")

# The interpreter has a 1,000,000-step budget per run, so run it over
# chunks of 50 cases and concatenate stdout; the native binary runs all.
CHUNK = 50
interp_out = bytearray()
for start in range(0, len(lines), CHUNK):
    chunk_src = tmp / f"stringcase_{start}.anl"
    chunk_src.write_text(make_source(lines[start:start + CHUNK]), encoding="utf-8")
    chunk_expected = ("\n".join(expected_lines[start:start + CHUNK]) + "\n").encode("utf-8")
    ri = subprocess.run([str(ANLANG), "run", str(chunk_src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0:
        print(ri.stderr.decode()); sys.exit(1)
    if ri.stdout != chunk_expected + b"0\n":
        print("interp:", ri.stdout); print("expected:", chunk_expected + b"0\n")
        print(ri.stderr.decode()); sys.exit(1)
    interp_out.extend(chunk_expected)

exe = tmp / "stringcase"
src.write_text(make_source(lines), encoding="utf-8")
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or bytes(interp_out) != expected or rn.stdout != expected:
    print("interp:", bytes(interp_out)); print("native:", rn.stdout); print("expected:", expected)
    print(rn.stderr.decode()); sys.exit(1)
print("string case smoke ok")
