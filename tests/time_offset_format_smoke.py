#!/usr/bin/env python3
"""Verify std.time pure-AnLang ISO-8601 offset formatting on interpreter and native."""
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
tmp = Path(tempfile.mkdtemp(prefix="anltimeoffsetfmt-"))
MAX_SECONDS = 253402300799


def ref_format_offset(t, off):
    """Independent Python datetime reference; None when out of range."""
    local = t + off * 60
    if (t < 0 or t > MAX_SECONDS or off < -1439 or off > 1439
            or local < 0 or local > MAX_SECONDS):
        return None
    base = datetime.fromtimestamp(local, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sign = "+" if off >= 0 else "-"
    a = abs(off)
    suffix = sign + f"{a // 60:02d}:{a % 60:02d}"
    return base[:-1] + suffix


def ref_parse_roundtrip(text):
    """Independent inverse check through Python datetime."""
    dt = datetime.fromisoformat(text).astimezone(timezone.utc)
    return int(dt.timestamp())


fixed_valid = [
    (0, 0, "1970-01-01T00:00:00+00:00"),
    (0, 480, "1970-01-01T08:00:00+08:00"),
    (1700000000, 0, "2023-11-14T22:13:20+00:00"),
    (1700000000, 480, "2023-11-15T06:13:20+08:00"),
    (1700000000, -300, "2023-11-14T17:13:20-05:00"),
    (1700000000, -1439, "2023-11-13T22:14:20-23:59"),
    (1700000000, 1439, "2023-11-15T22:12:20+23:59"),
    (951782400, 330, "2000-02-29T05:30:00+05:30"),
    (253402300799, 0, "9999-12-31T23:59:59+00:00"),
]
for t, off, want in fixed_valid:
    if ref_format_offset(t, off) != want:
        raise SystemExit(f"bad reference for {(t, off)}: {ref_format_offset(t, off)} != {want}")
    if ref_parse_roundtrip(want) != t:
        raise SystemExit(f"bad roundtrip reference for {(t, off)}: {want}")

fixed_invalid = [
    (253402300799, 1),
    (0, -1),
    (-1, 0),
    (253402300800, 0),
    (0, 1440),
    (0, -1440),
    (1700000000, 1440),
    (1700000000, -1440),
    (0, -300),
]
for t, off in fixed_invalid:
    if ref_format_offset(t, off) is not None:
        raise SystemExit(f"expected out of range: {(t, off)}")

rng = random.Random(20261220)
random_valid = []
while len(random_valid) < 120:
    off = rng.randint(-1439, 1439)
    lo = max(0, -off * 60)
    hi = min(MAX_SECONDS, MAX_SECONDS - off * 60)
    if lo > hi:
        continue
    t = rng.randint(lo, hi)
    got = ref_format_offset(t, off)
    if got is None:
        raise SystemExit(f"bad random vector {(t, off)}")
    if len(got) != 25 or ref_parse_roundtrip(got) != t:
        raise SystemExit(f"bad reference for {(t, off)}: {got}")
    random_valid.append((t, off))

items = []

for t, off in [(t, off) for t, off, _ in fixed_valid] + random_valid:
    iso = ref_format_offset(t, off)
    items.append((f'    (call println_string (call format_iso8601_offset_or (const i64 {t}) (const i64 {off}) "BAD"))', [iso]))
    items.append((f'    (call println_string (call format_iso8601_offset (const i64 {t}) (const i64 {off})))', [iso]))
    items.append((
        f'    (call println_i64 (call parse_iso8601_offset_or '
        f'(call format_iso8601_offset_or (const i64 {t}) (const i64 {off}) "BAD") (const i64 -1)))',
        [str(t)],
    ))

for t, off in fixed_invalid:
    items.append((f'    (call println_string (call format_iso8601_offset_or (const i64 {t}) (const i64 {off}) "BAD"))', ["BAD"]))
    items.append((f'    (call println_string (call format_iso8601_offset (const i64 {t}) (const i64 {off})))', [""]))


def render(calls):
    body = "\n".join(calls)
    return f'''(anl 1 (module timeoffsetformattest)
  (import "{ROOT}/lib/std/time.anl" (only format_iso8601_offset_or format_iso8601_offset parse_iso8601_offset_or))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
{body}
    (return (const u32 0))))
'''


expected_lines = [line for _, lines in items for line in lines]
expected = ("\n".join(expected_lines) + "\n").encode()

# Interpreter runs in chunks to stay below its step limit.
interp_out = bytearray()
chunk_size = 100
for idx in range(0, len(items), chunk_size):
    chunk = items[idx:idx + chunk_size]
    csrc = tmp / f"time_offset_format_chunk_{idx // chunk_size}.anl"
    csrc.write_text(render([call for call, _ in chunk]))
    chunk_expected = ("\n".join(line for _, lines in chunk for line in lines) + "\n").encode()
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx)
        print("expected:", chunk_expected)
        print("interp:", out)
        print(ri.stderr.decode())
        sys.exit(1)
    interp_out.extend(out)

src = tmp / "time_offset_format.anl"
src.write_text(render([call for call, _ in items]))
exe = tmp / "time_offset_format"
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
print("time offset format smoke ok")
