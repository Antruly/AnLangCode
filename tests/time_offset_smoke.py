#!/usr/bin/env python3
"""Verify std.time ISO-8601 offset parsing on interpreter and native."""
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimeoffset-"))
src = tmp / "time_offset.anl"
FALLBACK = 424242
MAX_SECONDS = 253402300799


def ref_seconds(text):
    """Independent UTC reference using Python datetime."""
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt = datetime.fromisoformat(iso)
    return int(dt.timestamp())


calls = []
expected_lines = []

# Fixed valid vectors, all verified against Python datetime.
fixed_valid = [
    ("1970-01-01T00:00:00Z", 0),
    ("1970-01-01T00:00:00+00:00", 0),
    ("1970-01-01T00:00:00-00:00", 0),
    ("2023-11-14T22:13:20Z", 1700000000),
    ("2023-11-15T06:13:20+08:00", 1700000000),
    ("2023-11-14T17:13:20-05:00", 1700000000),
    ("2024-03-01T05:30:00+05:30", 1709251200),
    ("2000-02-29T00:00:00-03:45", 951795900),
    ("2024-02-29T23:30:00-02:00", 1709256600),
    ("9999-12-31T23:59:59Z", 253402300799),
    ("9999-12-31T23:59:59+00:00", 253402300799),
    ("1970-01-01T01:00:00+01:00", 0),
    ("9999-12-31T22:59:59-01:00", 253402300799),
    ("2024-02-29T12:00:00+00:00", 1709208000),
    ("2023-11-14T22:13:20+00:00", 1700000000),
]
for text, value in fixed_valid:
    if ref_seconds(text) != value:
        raise SystemExit(f"bad fixed vector {text}: {ref_seconds(text)} != {value}")
    calls.append(f'    (call println_i64 (call parse_iso8601_offset_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(value))

# Format-valid inputs whose converted UTC instant falls outside the supported range.
out_of_range = [
    "1970-01-01T00:00:00+01:00",
    "1970-01-01T00:00:00+00:01",
    "9999-12-31T23:59:59-01:00",
    "9999-12-31T23:59:59-00:01",
]
for text in out_of_range:
    raw = ref_seconds(text)
    if 0 <= raw <= MAX_SECONDS:
        raise SystemExit(f"expected out-of-range UTC for {text}, got {raw}")
    calls.append(f'    (call println_i64 (call parse_iso8601_offset_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(FALLBACK))

# Malformed strings and invalid field values must return the fallback.
invalid_cases = [
    "",
    "2023-11-14T22:13:20",
    "2023-11-14T22:13:20z",
    "2023-11-14 22:13:20Z",
    "2023-11-14t22:13:20+00:00",
    "2023-11-14T22:13:20+0800",
    "2023-11-14T22:13:20+24:00",
    "2023-11-14T22:13:20+00:60",
    "2023-11-14T22:13:20-24:00",
    "2023-11-14T22:13:20-00:60",
    "2023-11-14T22:13:20*00:00",
    "2023-11-14T22:13:20+8:00",
    "2023-11-14T22:13:20+08-00",
    "2023-11-14T22:13:20+08",
    "2023-11-14T22:13:20+08:00x",
    "2023-11-14T22:13:20+08:00 ",
    " 2023-11-14T22:13:20Z",
    "2023-11-14T22:13:20+0a:00",
    "2023-11-14T22:13:20+a8:00",
    "2023-11-14T22:13:20+08:0a",
    "2023-11-14T22:13:20+05:30:00",
    "2023-02-29T00:00:00+00:00",
    "2023-11-14T22:13:60+00:00",
    "2023-11-14T24:00:00+00:00",
    "2023-13-01T00:00:00+00:00",
    "2023-00-01T00:00:00+00:00",
    "2023-11-31T00:00:00+00:00",
    "1900-02-29T00:00:00+00:00",
    "9999-12-31T23:59:59Zx",
]
for text in invalid_cases:
    calls.append(f'    (call println_i64 (call parse_iso8601_offset_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(FALLBACK))

# Convenience wrapper: same parsing with 0 as fallback.
wrapper_cases = [
    ("2023-11-15T06:13:20+08:00", 1700000000),
    ("1970-01-01T00:00:00Z", 0),
    ("2023-02-29T00:00:00+00:00", 0),
    ("not-a-timestamp", 0),
    ("9999-12-31T23:59:59-01:00", 0),
]
for text, value in wrapper_cases:
    expected_wrapper = 0
    try:
        raw = ref_seconds(text)
        if 0 <= raw <= MAX_SECONDS:
            expected_wrapper = raw
    except ValueError:
        pass
    if expected_wrapper != value:
        raise SystemExit(f"bad wrapper vector {text}: {expected_wrapper} != {value}")
    calls.append(f'    (call println_i64 (call parse_iso8601_offset "{text}"))')
    expected_lines.append(str(value))

# Random vectors seeded for reproducibility: random valid UTC instant and offset.
rng = random.Random(20261220)
random_count = 0
while random_count < 24:
    utc_secs = rng.randrange(0, MAX_SECONDS + 1)
    sign = rng.choice(["+", "-"])
    off_hour = rng.randrange(0, 24)
    off_min = rng.randrange(0, 60)
    signed_offset = (off_hour * 3600 + off_min * 60) * (1 if sign == "+" else -1)
    local_secs = utc_secs + signed_offset
    if not (0 <= local_secs <= MAX_SECONDS):
        continue
    local_naive = datetime.fromtimestamp(local_secs, timezone.utc)
    text = local_naive.strftime("%Y-%m-%dT%H:%M:%S") + f"{sign}{off_hour:02d}:{off_min:02d}"
    if len(text) != 25:
        raise SystemExit(f"unexpected local string length: {text}")
    expected_utc = ref_seconds(text)
    if expected_utc != utc_secs or not (0 <= expected_utc <= MAX_SECONDS):
        raise SystemExit(f"random reference mismatch for {text}: {expected_utc} != {utc_secs}")
    back = datetime.fromtimestamp(expected_utc, timezone.utc)
    if not (datetime(1970, 1, 1, tzinfo=timezone.utc) <= back <= datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)):
        raise SystemExit(f"random UTC back-conversion out of range for {text}")
    calls.append(f'    (call println_i64 (call parse_iso8601_offset_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(expected_utc))
    random_count += 1

if random_count < 20:
    raise SystemExit("need at least 20 random vectors")

src.write_text(f'''(anl 1 (module timeoffsettest)
  (import "{ROOT}/lib/std/time.anl" (only parse_iso8601_offset_or parse_iso8601_offset))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(calls)}
    (return (const u32 0))))
''')
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "time_offset"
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
print("time offset smoke ok")
