#!/usr/bin/env python3
"""Verify std.time pure-AnLang UTC ISO-8601 formatting on interpreter and native."""
import calendar
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimeformat-"))
src = tmp / "time_format.anl"
MAX_SECONDS = 253402300799


def ref_format(t):
    """Independent UTC ISO-8601 reference using Python datetime."""
    dt = datetime.fromtimestamp(t, timezone.utc)
    return (
        f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
        f"T{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}Z"
    )


def ref_parse(text):
    """Independent round-trip reference using Python datetime."""
    dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


calls = []
expected_lines = []

# Fixed valid vectors plus boundary/civil-calendar edge instants.
fixed_valid = [
    0,
    1,
    951782400,
    1700000000,
    1704067199,
    1704067200,
    1709208000,
    2147483648,
    4107542400,
    253402300799,
    86399,
    86400,
    946684800,
    951782399,
    951868800,
    1709164799,
    1709251199,
]
boundary_parts = [
    (1970, 1, 1, 0, 0, 0),
    (1970, 12, 31, 23, 59, 59),
    (1971, 1, 1, 0, 0, 0),
    (2000, 2, 29, 12, 0, 0),
    (2000, 3, 1, 0, 0, 0),
    (2038, 1, 19, 3, 14, 7),
    (2100, 2, 28, 23, 59, 59),
    (2100, 3, 1, 0, 0, 0),
    (2024, 2, 29, 23, 59, 59),
    (9999, 12, 31, 23, 59, 59),
]
valid_vectors = list(fixed_valid)
for parts in boundary_parts:
    valid_vectors.append(calendar.timegm(parts))

rng = random.Random(20261220)
for _ in range(24):
    valid_vectors.append(rng.randrange(0, MAX_SECONDS + 1))

# Deduplicate while preserving order.
seen = set()
unique_valid = []
for t in valid_vectors:
    if t not in seen:
        seen.add(t)
        unique_valid.append(t)
if len(unique_valid) < 20:
    raise SystemExit("need at least 20 valid vectors")

for t in unique_valid:
    if not (0 <= t <= MAX_SECONDS):
        raise SystemExit(f"test vector out of range: {t}")
    iso = ref_format(t)
    if len(iso) != 20 or ref_parse(iso) != t:
        raise SystemExit(f"bad reference for {t}: {iso}")
    calls.append(f'    (call println_string (call format_iso8601_utc_or (const i64 {t}) "X"))')
    expected_lines.append(iso)
    calls.append(f'    (call println_string (call format_iso8601_utc (const i64 {t})))')
    expected_lines.append(iso)
    calls.append(
        f'    (call println_i64 (call parse_iso8601_utc_or '
        f'(call format_iso8601_utc_or (const i64 {t}) "X") (const i64 -1)))'
    )
    expected_lines.append(str(t))

# Out-of-range values return fallback / empty string.
for t in (-1, 253402300800):
    calls.append(f'    (call println_string (call format_iso8601_utc_or (const i64 {t}) "OUT_OF_RANGE"))')
    expected_lines.append("OUT_OF_RANGE")
    calls.append(f'    (call println_string (call format_iso8601_utc (const i64 {t})))')
    expected_lines.append("")

src.write_text(f'''(anl 1 (module timeformattest)
  (import "{ROOT}/lib/std/time.anl" (only format_iso8601_utc_or format_iso8601_utc parse_iso8601_utc_or))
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
exe = tmp / "time_format"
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
print("time format smoke ok")
