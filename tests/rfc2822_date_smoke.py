#!/usr/bin/env python3
"""Verify std.time pure-AnLang RFC 2822 date formatting and parsing on interpreter and native."""
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlrfc2822date-"))
MAX_SECONDS = 253402300799


def anl_str(s):
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def ref_format_rfc2822(t, off):
    """Independent Python datetime/email reference; None when out of range."""
    if t < 0 or t > MAX_SECONDS or off < -1439 or off > 1439:
        return None
    local = t + off * 60
    if local < 0 or local > MAX_SECONDS:
        return None
    wall = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=local)
    dt = wall.replace(tzinfo=timezone(timedelta(minutes=off)))
    return format_datetime(dt)


def ref_parse_rfc2822(text):
    """Independent Python email reference for syntactically valid fixed-format input."""
    dt = parsedate_to_datetime(text)
    if dt is None:
        raise SystemExit(f"bad parse reference for {text!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


fixed_valid = [
    (0, 0, "Thu, 01 Jan 1970 00:00:00 +0000"),
    (0, 480, "Thu, 01 Jan 1970 08:00:00 +0800"),
    (1700000000, -300, "Tue, 14 Nov 2023 17:13:20 -0500"),
    (1700000000, -1439, "Mon, 13 Nov 2023 22:14:20 -2359"),
    (1700000000, 1439, "Wed, 15 Nov 2023 22:12:20 +2359"),
    (951782400, 330, "Tue, 29 Feb 2000 05:30:00 +0530"),
    (253402300799, 0, "Fri, 31 Dec 9999 23:59:59 +0000"),
    (253402300799, -1, "Fri, 31 Dec 9999 23:58:59 -0001"),
]
for t, off, want in fixed_valid:
    got = ref_format_rfc2822(t, off)
    if got != want:
        raise SystemExit(f"bad reference for {(t, off)}: {got} != {want}")
    if len(want) != 31 or ref_parse_rfc2822(want) != t:
        raise SystemExit(f"bad roundtrip reference for {(t, off)}: {want}")

fixed_invalid_format = [
    (253402300799, 1),
    (0, -1),
    (-1, 0),
    (253402300800, 0),
    (0, 1440),
    (0, -1440),
    (1700000000, 1440),
    (1700000000, -1440),
    (0, -300),
    (59, -1),
    (253402300740, 1),
]
for t, off in fixed_invalid_format:
    if ref_format_rfc2822(t, off) is not None:
        raise SystemExit(f"expected out of range format: {(t, off)}")

parse_valid = [
    ("Thu, 01 Jan 1970 00:00:00 +0000", 0),
    ("Thu, 01 Jan 1970 00:00:00 -0000", 0),
    ("Thu, 01 Jan 1970 08:00:00 +0800", 0),
    ("Tue, 14 Nov 2023 17:13:20 -0500", 1700000000),
    ("Mon, 13 Nov 2023 22:14:20 -2359", 1700000000),
    ("Wed, 15 Nov 2023 22:12:20 +2359", 1700000000),
    ("Tue, 29 Feb 2000 05:30:00 +0530", 951782400),
    ("Fri, 31 Dec 9999 23:59:59 +0000", 253402300799),
    ("Fri, 31 Dec 9999 23:58:59 -0001", 253402300799),
    ("Fri, 31 Dec 9999 23:59:59 -0000", 253402300799),
]
for text, want in parse_valid:
    if ref_parse_rfc2822(text) != want:
        raise SystemExit(f"bad parse reference for {text!r}")

parse_invalid = [
    "",
    "Thu, 01 Jan 1970 00:00:00 +000",
    "Thu, 01 Jan 1970 00:00:00 +00000",
    "Thu, 01 Jan 1970 00:00:00 +0000\n",
    "Thu, 01 Jan 1970 00:00:00 +0000 (UTC)",
    "Thu, 01 Jan 1970 00:00:00.5 +0000",
    "thu, 01 Jan 1970 00:00:00 +0000",
    "Thu, 01 jan 1970 00:00:00 +0000",
    "Thu, 01 JAN 1970 00:00:00 +0000",
    "Thu, 1 Jan 1970 00:00:00 +0000",
    "Thu, 01 Jan 1970 0:00:00 +0000",
    "Thu, 01 Jan 70 00:00:00 +0000",
    "Thu, 01 Jan 1970 00:00:00 +000",
    "Fri, 01 Jan 1970 00:00:00 +0000",
    "Thu, 29 Feb 2023 00:00:00 +0000",
    "Thu, 01 Foo 1970 00:00:00 +0000",
    "Thu, 00 Jan 1970 00:00:00 +0000",
    "Thu, 01 Jan 1970 24:00:00 +0000",
    "Thu, 01 Jan 1970 00:60:00 +0000",
    "Thu, 01 Jan 1970 00:00:60 +0000",
    "Thu, 01 Jan 1970 00:00:00 +2400",
    "Thu, 01 Jan 1970 00:00:00 +0060",
    "Thu, 01 Jan 1970 00:00:00 +0000 ",
    "Thu,  01 Jan 1970 00:00:00 +0000",
    "Thu, 0a Jan 1970 00:00:00 +0000",
    "Thu 01 Jan 1970 00:00:00 +0000 ",
    "Thu, 01 Jan 1970 00:59:59 +0100",
    "Fri, 31 Dec 9999 23:59:00 -0001",
    "Wed, 31 Dec 1969 23:59:59 +0000",
    "Thu, 01 Jan 1970 08:00:00+0800",
]

rng = random.Random(20261221)
explicit_valid = [
    (0, 0),
    (0, 480),
    (0, 1439),
    (MAX_SECONDS, 0),
    (MAX_SECONDS, -1),
    (MAX_SECONDS, -1439),
    (MAX_SECONDS // 2, 0),
    (1234567890, -330),
]
random_valid = []
for t, off in explicit_valid:
    if ref_format_rfc2822(t, off) is None:
        raise SystemExit(f"bad explicit vector {(t, off)}")
    random_valid.append((t, off))
while len(random_valid) < 120:
    off = rng.randint(-1439, 1439)
    lo = max(0, -off * 60)
    hi = min(MAX_SECONDS, MAX_SECONDS - off * 60)
    t = rng.randint(lo, hi)
    got = ref_format_rfc2822(t, off)
    if got is None or len(got) != 31 or ref_parse_rfc2822(got) != t:
        raise SystemExit(f"bad random vector {(t, off)}: {got}")
    random_valid.append((t, off))
if not any(off < 0 for _, off in random_valid):
    raise SystemExit("random vectors missing negative offset")

items = []

for t, off in [(t, off) for t, off, _ in fixed_valid] + random_valid:
    rfc = ref_format_rfc2822(t, off)
    items.append((f'    (call println_string (call format_rfc2822_or (const i64 {t}) (const i64 {off}) "BAD"))', [rfc]))
    items.append((f'    (call println_string (call format_rfc2822 (const i64 {t}) (const i64 {off})))', [rfc]))
    items.append((
        f'    (call println_i64 (call parse_rfc2822_or '
        f'(call format_rfc2822_or (const i64 {t}) (const i64 {off}) "BAD") (const i64 -1)))',
        [str(t)],
    ))
    items.append((
        f'    (call println_i64 (call parse_rfc2822 '
        f'(call format_rfc2822 (const i64 {t}) (const i64 {off}))))',
        [str(t)],
    ))

for t, off in fixed_invalid_format:
    items.append((f'    (call println_string (call format_rfc2822_or (const i64 {t}) (const i64 {off}) "BAD"))', ["BAD"]))
    items.append((f'    (call println_string (call format_rfc2822 (const i64 {t}) (const i64 {off})))', [""]))

for text, want in parse_valid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_rfc2822_or {lit} (const i64 -1)))', [str(want)]))
    items.append((f'    (call println_i64 (call parse_rfc2822 {lit}))', [str(want)]))

for text in parse_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_rfc2822_or {lit} (const i64 -1)))', ["-1"]))
    items.append((f'    (call println_i64 (call parse_rfc2822 {lit}))', ["0"]))


def render_header():
    return f'''(anl 1 (module rfc2822datetest)
  (import "{ROOT}/lib/std/time.anl" (only format_rfc2822_or format_rfc2822 parse_rfc2822_or parse_rfc2822))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
'''


def render(calls):
    body = "\n".join(calls)
    return render_header() + f'''  (fn main (params) (ret u32) (effects io alloc)
{body}
    (return (const u32 0))))
'''


def render_parts(chunks):
    parts = []
    for idx, chunk in enumerate(chunks):
        body = "\n".join(call for call, _ in chunk)
        parts.append(f'''  (fn part_{idx} (params) (ret unit) (effects io alloc)
{body}
    (return (const unit)))''')
    calls = "\n".join(f"    (call part_{idx})" for idx in range(len(chunks)))
    return render_header() + "\n".join(parts) + f'''
  (fn main (params) (ret u32) (effects io alloc)
{calls}
    (return (const u32 0))))
'''


expected_lines = [line for _, lines in items for line in lines]
expected = ("\n".join(expected_lines) + "\n").encode()

# Interpreter runs in chunks to stay below its step limit.
chunk_size = 80
chunks = [items[idx:idx + chunk_size] for idx in range(0, len(items), chunk_size)]
interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"rfc2822_date_chunk_{idx}.anl"
    csrc.write_text(render([call for call, _ in chunk]))
    chunk_expected = ("\n".join(line for _, lines in chunk for line in lines) + "\n").encode()
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx * chunk_size)
        print("expected:", chunk_expected)
        print("interp:", out)
        print(ri.stderr.decode())
        sys.exit(1)
    interp_out.extend(out)

src = tmp / "rfc2822_date.anl"
src.write_text(render_parts(chunks))
exe = tmp / "rfc2822_date"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or bytes(interp_out) != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", bytes(interp_out))
    print("native:", rn.stdout)
    print(rn.stderr.decode())
    sys.exit(1)
print("rfc2822 date smoke ok")
