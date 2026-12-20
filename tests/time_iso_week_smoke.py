#!/usr/bin/env python3
"""Verify std.time ISO 8601 week-date helpers on interpreter and native."""
import datetime
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)
MAX_SECONDS = 253402300799  # 9999-12-31T23:59:59Z


def to_ts(year, month, day, hour=0, minute=0, second=0):
    dt = datetime.datetime(year, month, day, hour, minute, second, tzinfo=UTC)
    delta = dt - EPOCH
    return delta.days * 86400 + delta.seconds


def ref_iso(ts):
    """Independent reference via Python datetime date.isocalendar()."""
    if ts < 0 or ts > MAX_SECONDS:
        return (0, 0, 0)
    date = (EPOCH + datetime.timedelta(seconds=ts)).date()
    iso = date.isocalendar()
    return (iso.year, iso.week, iso.weekday)


items = []
seen_week53_years = set()


def add_ts(ts):
    iso = ref_iso(ts)
    if iso[1] == 53:
        seen_week53_years.add(iso[0])
    lines = [str(iso[0]), str(iso[1]), str(iso[2])]
    items.append((f"    (call show (const i64 {ts}))", lines))


def add_out_of_range(ts):
    iso = ref_iso(ts)
    if iso != (0, 0, 0):
        raise SystemExit(f"bad out-of-range reference for {ts}: {iso}")
    items.append((f"    (call show (const i64 {ts}))", ["0", "0", "0"]))


# Fixed vectors: literal ISO calendar tuples are cross-checked against Python.
fixed_dates = [
    ((1970, 1, 1), (1970, 1, 4)),
    ((2015, 12, 31), (2015, 53, 4)),
    ((2016, 1, 1), (2015, 53, 5)),
    ((2019, 12, 30), (2020, 1, 1)),
    ((2020, 12, 31), (2020, 53, 4)),
    ((2021, 1, 1), (2020, 53, 5)),
    ((2021, 1, 4), (2021, 1, 1)),
    ((2024, 2, 29), (2024, 9, 4)),
    ((2024, 12, 30), (2025, 1, 1)),
    ((2026, 1, 1), (2026, 1, 4)),
    ((2026, 12, 31), (2026, 53, 4)),
]
for (year, month, day), literal in fixed_dates:
    base = to_ts(year, month, day)
    for offset in (0, 86399):
        ts = base + offset
        if ref_iso(ts) != literal:
            raise SystemExit(f"fixed reference mismatch {year}-{month}-{day}+{offset}: {ref_iso(ts)} != {literal}")
        add_ts(ts)

# Boundary scan: every year 1970..2100, Jan 1..4 and Dec 29..31 at both day edges.
boundary_seen = set()
for year in range(1970, 2101):
    dates = [(year, 1, d) for d in (1, 2, 3, 4)] + [(year, 12, d) for d in (29, 30, 31)]
    for (y, m, d) in dates:
        base = to_ts(y, m, d)
        for offset in (0, 86399):
            ts = base + offset
            if ts not in boundary_seen:
                boundary_seen.add(ts)
                add_ts(ts)

# Fixed-seed random timestamps across 1970..9999 plus 2400/4000/9999 boundaries.
rng = random.Random(20261220)
random_ts = [rng.randrange(0, MAX_SECONDS + 1) for _ in range(64)]
if len(random_ts) < 50:
    raise SystemExit("need at least 50 random timestamps")
for (y, m, d) in [
    (2400, 1, 1), (2400, 2, 29), (2400, 12, 31),
    (4000, 1, 1), (4000, 2, 29), (4000, 12, 31),
    (9999, 1, 1), (9999, 12, 31),
]:
    base = to_ts(y, m, d)
    random_ts.extend([base, base + 86399])
for ts in random_ts:
    add_ts(ts)

# Out-of-range inputs must return 0 for all three functions.
for ts in [-1, -86400, -253402300799, MAX_SECONDS + 1, MAX_SECONDS + 86400]:
    add_out_of_range(ts)

missing_week53 = {2015, 2020, 2026} - seen_week53_years
if missing_week53:
    raise SystemExit(f"expected 53-week years not observed: {sorted(missing_week53)}")

tmp = Path(tempfile.mkdtemp(prefix="timeisoweek-"))


def render(call_lines):
    return f'''(anl 1 (module timeisoweektest)
  (import "{ROOT}/lib/std/time.anl" (only iso_weekday iso_week_year iso_week_number))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (fn show (params (t i64)) (ret unit) (effects io)
    (call println_i64 (call iso_week_year t))
    (call println_i64 (call iso_week_number t))
    (call println_i64 (call iso_weekday t))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(call_lines)}
    (return (const u32 0))))
'''


expected_lines = [line for _, lines in items for line in lines]
expected = ("\n".join(expected_lines) + "\n").encode()

# Interpreter runs in chunks to stay below its step limit.
interp_out = bytearray()
chunk_size = 200
for idx in range(0, len(items), chunk_size):
    chunk = items[idx:idx + chunk_size]
    csrc = tmp / f"time_iso_week_chunk_{idx // chunk_size}.anl"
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

src = tmp / "time_iso_week.anl"
src.write_text(render([call for call, _ in items]))
exe = tmp / "time_iso_week"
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
print("time iso week smoke ok")
