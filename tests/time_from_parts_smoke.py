#!/usr/bin/env python3
"""Verify std.time UTC civil time to Unix seconds conversion on interpreter and native."""
import calendar, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimefromparts-"))
src = tmp / "time_from_parts.anl"
FALLBACK = 424242

calls = []
expected_lines = []

# Fixed vectors with literal expected values.
fixed_cases = [
    (1970, 1, 1, 0, 0, 0, 0),
    (2000, 2, 29, 0, 0, 0, 951782400),
    (2023, 11, 14, 22, 13, 20, 1700000000),
    (2024, 2, 29, 12, 0, 0, 1709208000),
    (9999, 12, 31, 23, 59, 59, 253402300799),
    (1970, 1, 1, 0, 0, 1, 1),
    (2000, 1, 1, 0, 0, 0, 946684800),
    (2038, 1, 19, 3, 14, 8, 2147483648),
    (2023, 12, 31, 23, 59, 59, 1704067199),
    (2024, 1, 1, 0, 0, 0, 1704067200),
    (2100, 3, 1, 0, 0, 0, 4107542400),
]
for year, month, day, hour, minute, second, value in fixed_cases:
    ref = calendar.timegm((year, month, day, hour, minute, second))
    if ref != value:
        raise SystemExit(f"bad fixed vector {year}-{month}-{day}: {ref} != {value}")
    calls.append(
        f'    (call println_i64 (call utc_from_parts_or (const i64 {year}) (const i64 {month}) '
        f'(const i64 {day}) (const i64 {hour}) (const i64 {minute}) (const i64 {second}) '
        f'(const i64 {FALLBACK})))'
    )
    expected_lines.append(str(value))

# Round-trip cases: every month first/last day of 2023 plus leap/century/boundary dates.
roundtrip_parts = []
for month in range(1, 13):
    first = (2023, month, 1, 0, 0, 0)
    last_day = calendar.monthrange(2023, month)[1]
    last = (2023, month, last_day, 23, 59, 59)
    roundtrip_parts.extend([first, last])
roundtrip_parts.extend([
    (1970, 1, 1, 0, 0, 0),
    (1970, 1, 1, 0, 0, 1),
    (1970, 12, 31, 23, 59, 59),
    (1971, 1, 1, 0, 0, 0),
    (1972, 2, 29, 12, 34, 56),
    (1979, 12, 31, 23, 59, 59),
    (2000, 1, 1, 0, 0, 0),
    (2000, 2, 29, 23, 59, 59),
    (2000, 12, 31, 23, 59, 59),
    (2001, 2, 28, 23, 59, 59),
    (2001, 3, 1, 0, 0, 0),
    (2023, 12, 31, 23, 59, 59),
    (2024, 1, 1, 0, 0, 0),
    (2024, 2, 29, 0, 0, 0),
    (2024, 12, 31, 23, 59, 59),
    (2100, 2, 28, 23, 59, 59),
    (2100, 3, 1, 0, 0, 0),
    (2100, 12, 31, 23, 59, 59),
    (2400, 2, 29, 12, 0, 0),
    (9999, 1, 1, 0, 0, 0),
    (9999, 12, 31, 23, 59, 59),
])
if len(roundtrip_parts) < 30:
    raise SystemExit("need at least 30 round-trip cases")
for idx, (year, month, day, hour, minute, second) in enumerate(roundtrip_parts):
    ref = calendar.timegm((year, month, day, hour, minute, second))
    calls.append(
        f"    (let t{idx} (call utc_from_parts_or (const i64 {year}) (const i64 {month}) (const i64 {day}) (const i64 {hour}) (const i64 {minute}) (const i64 {second}) (const i64 {FALLBACK})))"
    )
    calls.append(f"    (let p{idx} (call parse_iso8601_utc_or (call iso8601_utc t{idx}) (const i64 {FALLBACK})))")
    calls.append(f"    (call println_i64 t{idx})")
    calls.append(f"    (call println_i64 p{idx})")
    expected_lines.extend([str(ref), str(ref)])

# Invalid civil date-times must return the requested fallback.
invalid_cases = [
    (2023, 0, 1, 0, 0, 0),
    (2023, 13, 1, 0, 0, 0),
    (2023, 1, 0, 0, 0, 0),
    (2023, 1, 32, 0, 0, 0),
    (2023, 2, 29, 0, 0, 0),
    (1900, 2, 29, 0, 0, 0),
    (2100, 2, 29, 0, 0, 0),
    (2023, 4, 31, 0, 0, 0),
    (2024, 4, 31, 0, 0, 0),
    (2023, 11, 14, 24, 0, 0),
    (2023, 11, 14, -1, 0, 0),
    (2023, 11, 14, 22, 60, 0),
    (2023, 11, 14, 22, 13, 60),
    (1969, 12, 31, 23, 59, 59),
    (10000, 1, 1, 0, 0, 0),
    (-1, 1, 1, 0, 0, 0),
]
for year, month, day, hour, minute, second in invalid_cases:
    calls.append(
        f'    (call println_i64 (call utc_from_parts_or (const i64 {year}) (const i64 {month}) '
        f'(const i64 {day}) (const i64 {hour}) (const i64 {minute}) (const i64 {second}) '
        f'(const i64 {FALLBACK})))'
    )
    expected_lines.append(str(FALLBACK))
# Convenience wrapper returns 0 on invalid input.
for year, month, day, hour, minute, second in [(2023, 2, 29, 0, 0, 0), (2023, 11, 14, 0, 0, 0)]:
    calls.append(
        f'    (call println_i64 (call utc_from_parts (const i64 {year}) (const i64 {month}) '
        f'(const i64 {day}) (const i64 {hour}) (const i64 {minute}) (const i64 {second})))'
    )
    expected_lines.append("0" if (year, month, day, hour, minute, second) == (2023, 2, 29, 0, 0, 0) else "1699920000")

src.write_text(f'''(anl 1 (module timefrompartstest)
  (import "{ROOT}/lib/std/time.anl" (only utc_from_parts_or utc_from_parts parse_iso8601_utc_or iso8601_utc))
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
exe = tmp / "time_from_parts"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", out)
    print("native:", rn.stdout)
    print(rn.stderr.decode())
    sys.exit(1)
print("time from parts smoke ok")
