#!/usr/bin/env python3
"""Verify std.time pure-AnLang HTTP-date (IMF-fixdate) formatting/parsing."""
import calendar
import random
import subprocess
import sys
import tempfile
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="httptimeformat-"))
src = tmp / "http_date.anl"
MAX_SECONDS = 253402300799
PARSE_FAIL = -7


def anl_string(text):
    out = ['"']
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def ref_format(t):
    """Independent IMF-fixdate reference using Python email.utils."""
    return formatdate(t, usegmt=True)


calls = []
expected_lines = []

# Fixed valid vectors plus boundary/civil-calendar edge instants.
fixed_valid = [
    0,
    1,
    86399,
    86400,
    951782400,
    784111777,
    1700000000,
    2147483648,
    4107542400,
    253402300799,
]
boundary_parts = [
    (1970, 1, 1, 0, 0, 0),
    (1970, 12, 31, 23, 59, 59),
    (2000, 2, 29, 23, 59, 59),
    (2100, 2, 28, 23, 59, 59),
    (2100, 3, 1, 0, 0, 0),
    (9999, 12, 31, 23, 59, 59),
]
valid_vectors = list(fixed_valid)
for parts in boundary_parts:
    valid_vectors.append(calendar.timegm(parts))

rng = random.Random(20261220)
for _ in range(24):
    valid_vectors.append(rng.randrange(0, MAX_SECONDS + 1))

seen = set()
unique_valid = []
for t in valid_vectors:
    if t not in seen:
        seen.add(t)
        unique_valid.append(t)

for t in unique_valid:
    if not (0 <= t <= MAX_SECONDS):
        raise SystemExit(f"test vector out of range: {t}")
    http_date = ref_format(t)
    if len(http_date) != 29:
        raise SystemExit(f"bad reference length for {t}: {http_date!r}")
    dt = parsedate_to_datetime(http_date)
    if int(dt.timestamp()) != t:
        raise SystemExit(f"bad parse reference for {t}: {http_date!r}")
    if dt.strftime("%a") != http_date[:3]:
        raise SystemExit(f"weekday mismatch in reference for {t}: {http_date!r}")
    calls.append(f'    (call println_string (call format_http_date_or (const i64 {t}) "X"))')
    expected_lines.append(http_date)
    calls.append(f'    (call println_string (call format_http_date (const i64 {t})))')
    expected_lines.append(http_date)
    calls.append(
        f'    (call println_i64 (call parse_http_date_or '
        f'(call format_http_date_or (const i64 {t}) "X") (const i64 {PARSE_FAIL})))'
    )
    expected_lines.append(str(t))
    calls.append(f'    (call println_i64 (call parse_http_date_or {anl_string(http_date)} (const i64 {PARSE_FAIL})))')
    expected_lines.append(str(t))
    calls.append(f'    (call println_i64 (call parse_http_date {anl_string(http_date)}))')
    expected_lines.append(str(t))

# Out-of-range values return fallback / empty string.
for t in (-1, 253402300800):
    calls.append(f'    (call println_string (call format_http_date_or (const i64 {t}) "OUT_OF_RANGE"))')
    expected_lines.append("OUT_OF_RANGE")
    calls.append(f'    (call println_string (call format_http_date (const i64 {t})))')
    expected_lines.append("")

# Invalid inputs must be rejected by the strict parser.
invalid_inputs = [
    "Thu, 01 Jan 1970 00:00:00 GMT ",       # trailing space
    "Thu, 01 Jan 1970 00:00:00 ",           # missing GMT (25 chars)
    "Thu, 01 Jan 1970 00:00:00 gmt",        # lowercase timezone
    "Thu, 01 Jan 1970 00:00:00 UTC",        # UTC instead of GMT
    "Mon, 01 Jan 1970 00:00:00 GMT",        # weekday mismatch
    "Thu, 31 Feb 2000 00:00:00 GMT",        # invalid February date
    # Non-leap year date; weekday name need not match since date is invalid.
    "Sun, 29 Feb 2100 00:00:00 GMT",
    "Thu, 01 Jan 1970 24:00:00 GMT",        # hour out of range
    "Thu, 01 Jan 1970 00:60:00 GMT",        # minute out of range
    "Thu, 01 Jan 1970 00:00:60 GMT",        # second out of range
    "Thu, 01 Jan 1970 0:00:00 GMT",         # missing leading zero
    "Thu, 01 Jan 1970 00:0a:00 GMT",        # non-digit
    "Sunday, 06-Nov-94 08:49:37 GMT",       # RFC 850
    "Sun Nov  6 08:49:37 1994",             # asctime
    "Wed, 31 Dec 1969 23:59:59 GMT",        # before Unix epoch
]
for text in invalid_inputs:
    calls.append(f'    (call println_i64 (call parse_http_date_or {anl_string(text)} (const i64 {PARSE_FAIL})))')
    expected_lines.append(str(PARSE_FAIL))
    calls.append(f'    (call println_i64 (call parse_http_date {anl_string(text)}))')
    expected_lines.append("0")

src.write_text(f'''(anl 1 (module httpdatetest)
  (import "{ROOT}/lib/std/time.anl" (only format_http_date_or format_http_date parse_http_date_or parse_http_date))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(calls)}
    (return (const u32 0))))
''')
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "http_date"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode())
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", out)
    print("native:", rn.stdout)
    print(rn.stderr.decode())
    sys.exit(1)
print("http date smoke ok")
