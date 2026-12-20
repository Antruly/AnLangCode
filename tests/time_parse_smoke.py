#!/usr/bin/env python3
"""Verify std.time ISO-8601 parsing and calendar helpers on interpreter and native."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimeparse-"))
src = tmp / "time_parse.anl"
valid_cases = [
    ("1970-01-01T00:00:00Z", 0),
    ("2023-11-14T22:13:20Z", 1700000000),
    ("2024-02-29T12:00:00Z", 1709208000),
    ("9999-12-31T23:59:59Z", 253402300799),
    ("2000-02-29T00:00:00Z", 951782400),
]
invalid_cases = [
    "2023-13-01T00:00:00Z",
    "2023-00-01T00:00:00Z",
    "2023-02-29T00:00:00Z",
    "2023-04-31T00:00:00Z",
    "2023-11-14T24:00:00Z",
    "2023-11-14T22:60:00Z",
    "2023-11-14T22:13:60Z",
    "1900-02-29T00:00:00Z",
    "1969-12-31T23:59:59Z",
    "2023-11-14T22:13:20",
    "2023-11-14T22:13:20Zx",
    "2023-11-14T22:13:2",
    "2023-11-14T22:13:20z",
    "2023/11/14T22:13:20Z",
    "2023-11-14 22:13:20Z",
    "2023-11-14T22:13:2aZ",
    "abcd-11-14T22:13:20Z",
]
FALLBACK = 424242
calls = []
expected_lines = []
for text, value in valid_cases:
    calls.append(f'    (call println_i64 (call parse_iso8601_utc_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(value))
for text in invalid_cases:
    calls.append(f'    (call println_i64 (call parse_iso8601_utc_or "{text}" (const i64 {FALLBACK})))')
    expected_lines.append(str(FALLBACK))
src.write_text(f'''(anl 1 (module timeparsetest)
  (import "{ROOT}/lib/std/time.anl" (only is_leap_year days_in_month parse_iso8601_utc_or parse_iso8601_utc))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call is_leap_year (const i64 2000)))
    (call println_bool (call is_leap_year (const i64 1900)))
    (call println_bool (call is_leap_year (const i64 2024)))
    (call println_bool (call is_leap_year (const i64 2023)))
    (call println_i64 (call days_in_month (const i64 2024) (const i64 2)))
    (call println_i64 (call days_in_month (const i64 2023) (const i64 2)))
    (call println_i64 (call days_in_month (const i64 2023) (const i64 4)))
    (call println_i64 (call days_in_month (const i64 2023) (const i64 12)))
{chr(10).join(calls)}
    (call println_i64 (call parse_iso8601_utc "2023-11-14T22:13:20Z"))
    (call println_i64 (call parse_iso8601_utc "2023-02-29T00:00:00Z"))
    (return (const u32 0))))
''')
expected_lines = [
    "true", "false", "true", "false",
    "29", "28", "30", "31",
] + expected_lines + ["1700000000", "0"]
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "time_parse"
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
print("time parse smoke ok")
