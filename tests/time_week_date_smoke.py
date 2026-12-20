#!/usr/bin/env python3
"""Verify std.time pure-AnLang ISO 8601 week date formatting and parsing on interpreter and native."""
import random
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimeweekdate-"))
MAX_SECONDS = 253402300799
EPOCH = date(1970, 1, 1)
MAX_DATE = date(9999, 12, 31)
DIGITS = "0123456789"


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


def date_seconds(d):
    return (d - EPOCH).days * 86400


def ref_format_week_date(t):
    """Independent Python date.isocalendar reference; None when out of range."""
    if t < 0 or t > MAX_SECONDS:
        return None
    d = EPOCH + timedelta(days=t // 86400)
    iso = d.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}-{iso.weekday}"


def ref_parse_week_date(text):
    """Independent strict YYYY-Www-D reference using date.fromisocalendar; None when invalid."""
    if len(text) != 10:
        return None
    if text[4] != "-" or text[5] != "W" or text[8] != "-":
        return None
    for idx, ch in enumerate(text):
        if idx in (4, 5, 8):
            continue
        if ch not in DIGITS:
            return None
    year = int(text[0:4])
    week = int(text[6:8])
    day = int(text[9])
    if year < 1970 or year > 9999:
        return None
    if week < 1 or week > 53:
        return None
    if day < 1 or day > 7:
        return None
    try:
        d = date.fromisocalendar(year, week, day)
    except ValueError:
        return None
    if d < EPOCH or d > MAX_DATE:
        return None
    t = date_seconds(d)
    if t < 0 or t > MAX_SECONDS:
        return None
    return t


fixed_format = [
    ("1970-01-01", 0, "1970-W01-4"),
    ("1970-01-04", date_seconds(date(1970, 1, 4)), "1970-W01-7"),
    ("1970-01-05", date_seconds(date(1970, 1, 5)), "1970-W02-1"),
    ("2015-12-31", date_seconds(date(2015, 12, 31)), "2015-W53-4"),
    ("2016-01-01", date_seconds(date(2016, 1, 1)), "2015-W53-5"),
    ("2016-01-04", date_seconds(date(2016, 1, 4)), "2016-W01-1"),
    ("2019-12-30", date_seconds(date(2019, 12, 30)), "2020-W01-1"),
    ("2020-12-31", date_seconds(date(2020, 12, 31)), "2020-W53-4"),
    ("2021-01-03", date_seconds(date(2021, 1, 3)), "2020-W53-7"),
    ("2021-01-04", date_seconds(date(2021, 1, 4)), "2021-W01-1"),
    ("2026-12-20", date_seconds(date(2026, 12, 20)), "2026-W51-7"),
    ("9999-12-31", date_seconds(date(9999, 12, 31)), "9999-W52-5"),
    ("9999-12-31T23:59:59Z", MAX_SECONDS, "9999-W52-5"),
]
for label, t, want in fixed_format:
    got = ref_format_week_date(t)
    if got != want:
        raise SystemExit(f"bad format reference for {label}: {got} != {want}")
    d = EPOCH + timedelta(days=t // 86400)
    iso = d.isocalendar()
    if f"{iso.year:04d}-W{iso.week:02d}-{iso.weekday}" != want:
        raise SystemExit(f"bad isocalendar reference for {label}")

fixed_format_invalid = [-1, 253402300800, -86400]
for t in fixed_format_invalid:
    if ref_format_week_date(t) is not None:
        raise SystemExit(f"expected out of range format: {t}")

fixed_parse_valid = [
    ("1970-W01-4", 0, date(1970, 1, 1)),
    ("2026-W51-7", date_seconds(date(2026, 12, 20)), date(2026, 12, 20)),
    ("2020-W53-1", date_seconds(date(2020, 12, 28)), date(2020, 12, 28)),
    ("2020-W53-7", date_seconds(date(2021, 1, 3)), date(2021, 1, 3)),
    ("2015-W53-5", date_seconds(date(2016, 1, 1)), date(2016, 1, 1)),
]
for text, want, want_date in fixed_parse_valid:
    if ref_parse_week_date(text) != want:
        raise SystemExit(f"bad parse reference for {text!r}: {ref_parse_week_date(text)} != {want}")
    if date.fromisocalendar(int(text[0:4]), int(text[6:8]), int(text[9])) != want_date:
        raise SystemExit(f"bad fromisocalendar reference for {text!r}")

fixed_parse_invalid = [
    "1970-W01-1",
    "9999-W52-7",
    "2021-W53-1",
    "2020-W00-1",
    "2020-W54-1",
    "2020-W01-0",
    "2020-W01-8",
    "2020-w01-1",
    "2020-W1-1",
    "2020-W01-1 ",
    " 2020-W01-1",
    "2020W011",
    "2020-W01-1\n",
    "",
]
for text in fixed_parse_invalid:
    if ref_parse_week_date(text) is not None:
        raise SystemExit(f"expected invalid parse input: {text!r}")

rng = random.Random(20261221)
random_valid = []


def add_valid_t(t):
    t = max(0, min(MAX_SECONDS, t))
    d = EPOCH + timedelta(days=t // 86400)
    day_start = (t // 86400) * 86400
    text = ref_format_week_date(t)
    d_iso = d.isocalendar()
    expect = f"{d_iso.year:04d}-W{d_iso.week:02d}-{d_iso.weekday}"
    if text != expect or ref_parse_week_date(text) != day_start:
        raise SystemExit(f"bad random valid vector {t}: {text} != {expect}")
    random_valid.append((t, day_start, text))


for _ in range(140):
    year = rng.randint(1970, 9999)
    start = date(year, 1, 1)
    days_in_year = (date(year + 1, 1, 1) - start).days if year < 9999 else (MAX_DATE - start).days + 1
    d = start + timedelta(days=rng.randrange(days_in_year))
    t = date_seconds(d) + rng.randrange(86400)
    add_valid_t(t)

boundary_years = [1970, 1971, 1999, 2000, 2015, 2016, 2019, 2020, 2021, 9998, 9999]
for idx in range(16):
    year = boundary_years[idx % len(boundary_years)] if idx < 8 else rng.randint(1970, 9999)
    anchors = [date_seconds(date(year, 1, 1)), date_seconds(date(year, 12, 31))]
    candidates = []
    for anchor in anchors:
        for delta in range(-10, 11):
            cand = anchor + delta * 86400
            if 0 <= cand <= MAX_SECONDS:
                candidates.append(cand)
    t = rng.choice(candidates) + rng.randrange(86400)
    add_valid_t(t)

if len(random_valid) < 150:
    raise SystemExit("not enough random valid vectors")

base_texts = [text for _, _, text in random_valid] + [text for _, _, text in fixed_format]
random_invalid = []
attempts = 0
while len(random_invalid) < 44 and attempts < 5000:
    attempts += 1
    base = rng.choice(base_texts)
    kind = rng.randrange(9)
    if kind == 0:
        pos = rng.choice([i for i in range(10) if i not in (4, 5, 8)])
        mutated = base[:pos] + rng.choice("aZ!/ x") + base[pos + 1:]
    elif kind == 1:
        pos = rng.randrange(10)
        mutated = base[:pos] + base[pos + 1:]
    elif kind == 2:
        pos = rng.randrange(11)
        mutated = base[:pos] + rng.choice("0- x\n") + base[pos:]
    elif kind == 3:
        mutated = base[:5] + "w" + base[6:]
    elif kind == 4:
        mutated = base + rng.choice(["\n", " ", "T00:00:00Z", "x"])
    elif kind == 5:
        mutated = rng.choice([" ", "\t", "\n"]) + base
    elif kind == 6:
        mutated = rng.choice(["0000", "1969", "abcd", " 999"]) + base[4:]
    elif kind == 7:
        pos = rng.choice([6, 7])
        mutated = base[:pos] + rng.choice("05a ") + base[pos + 1:]
    else:
        mutated = base[:9] + rng.choice("08- a") + base[10:]
    if ref_parse_week_date(mutated) is None and mutated not in random_invalid:
        random_invalid.append(mutated)
if len(random_invalid) < 40:
    raise SystemExit(f"failed to build 40 invalid vectors: {len(random_invalid)}")

items = []

for _label, t, want in fixed_format:
    items.append((f'    (call println_string (call format_iso_week_date_or (const i64 {t}) "INVALID"))', [want]))
    items.append((f'    (call println_string (call format_iso_week_date (const i64 {t})))', [want]))
    items.append((f'    (call println_i64 (call parse_iso_week_date_or {anl_str(want)} (const i64 -7)))', [str(ref_parse_week_date(want))]))
    items.append((f'    (call println_i64 (call parse_iso_week_date {anl_str(want)}))', [str(ref_parse_week_date(want))]))

for t in fixed_format_invalid:
    items.append((f'    (call println_string (call format_iso_week_date_or (const i64 {t}) "INVALID"))', ["INVALID"]))
    items.append((f'    (call println_string (call format_iso_week_date (const i64 {t})))', [""]))

for text, want, _want_date in fixed_parse_valid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso_week_date_or {lit} (const i64 -7)))', [str(want)]))
    items.append((f'    (call println_i64 (call parse_iso_week_date {lit}))', [str(want)]))

for text in fixed_parse_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso_week_date_or {lit} (const i64 -7)))', ["-7"]))
    items.append((f'    (call println_i64 (call parse_iso_week_date {lit}))', ["0"]))

for t, day_start, text in random_valid:
    lit = anl_str(text)
    items.append((f'    (call println_string (call format_iso_week_date_or (const i64 {t}) "INVALID"))', [text]))
    items.append((f'    (call println_string (call format_iso_week_date (const i64 {t})))', [text]))
    items.append((f'    (call println_i64 (call parse_iso_week_date_or {lit} (const i64 -7)))', [str(day_start)]))
    items.append((f'    (call println_i64 (call parse_iso_week_date {lit}))', [str(day_start)]))
    items.append((f'    (call println_i64 (call parse_iso_week_date_or (call format_iso_week_date_or (const i64 {t}) "INVALID") (const i64 -1)))', [str(day_start)]))

for text in random_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso_week_date_or {lit} (const i64 -7)))', ["-7"]))
    items.append((f'    (call println_i64 (call parse_iso_week_date {lit}))', ["0"]))


def render_header():
    return f'''(anl 1 (module timeweekdatetest)
  (import "{ROOT}/lib/std/time.anl" (only format_iso_week_date_or format_iso_week_date parse_iso_week_date_or parse_iso_week_date))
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
    csrc = tmp / f"time_week_date_chunk_{idx}.anl"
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

src = tmp / "time_week_date.anl"
src.write_text(render_parts(chunks))
exe = tmp / "time_week_date"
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
print("time week date smoke ok")
