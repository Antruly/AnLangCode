#!/usr/bin/env python3
"""Verify std.time monotonic/sleep/unix builtins on interpreter and native."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltime-"))
src = tmp / "time.anl"
src.write_text(f'''(anl 1 (module timetest)
  (import "{ROOT}/lib/std/time.anl" (only unix_seconds monotonic_ns monotonic_ms sleep_ms iso8601_utc iso8601_utc_or utc_year utc_month utc_day utc_hour utc_minute utc_second utc_weekday utc_day_of_year))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let u (call unix_seconds))
    (call println_bool (gt u (const i64 1000000000)))
    (let a (call monotonic_ns))
    (call sleep_ms (const u64 2))
    (let b (call monotonic_ns))
    (call println_bool (ge b a))
    (let c (call monotonic_ms))
    (call println_bool (ge c (const u64 0)))
    (call println_string (call iso8601_utc (const i64 0)))
    (call println_string (call iso8601_utc (const i64 1700000000)))
    (call println_string (call iso8601_utc (const i64 -1)))
    (call println_string (call iso8601_utc_or (const i64 0) "fb"))
    (call println_i64 (call utc_year (const i64 1700000000)))
    (call println_i64 (call utc_month (const i64 1700000000)))
    (call println_i64 (call utc_day (const i64 1700000000)))
    (call println_i64 (call utc_hour (const i64 1700000000)))
    (call println_i64 (call utc_minute (const i64 1700000000)))
    (call println_i64 (call utc_second (const i64 1700000000)))
    (call println_i64 (call utc_weekday (const i64 1700000000)))
    (call println_i64 (call utc_day_of_year (const i64 1700000000)))
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\n1970-01-01T00:00:00Z\n2023-11-14T22:13:20Z\n1969-12-31T23:59:59Z\n1970-01-01T00:00:00Z\n2023\n11\n14\n22\n13\n20\n2\n318\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "time"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); sys.exit(1)
print("time smoke ok")
