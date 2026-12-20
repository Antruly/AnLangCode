#!/usr/bin/env python3
"""Verify std.time pure-AnLang ISO-8601 date formatting and parsing on interpreter and native."""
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
tmp = Path(tempfile.mkdtemp(prefix="anltimedate-"))
MAX_SECONDS = 253402300799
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


def ref_format_date(t):
    """Independent Python datetime reference; None when out of range."""
    if t < 0 or t > MAX_SECONDS:
        return None
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


def ref_parse_date(text):
    """Independent strict YYYY-MM-DD reference; None when invalid."""
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    for idx, ch in enumerate(text):
        if idx in (4, 7):
            continue
        if ch not in DIGITS:
            return None
    year = int(text[0:4])
    month = int(text[5:7])
    day = int(text[8:10])
    if year < 1970 or year > 9999:
        return None
    try:
        dt = datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        return None
    strict = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    if strict != dt or strict.strftime("%Y-%m-%d") != text:
        return None
    return int(dt.timestamp())


fixed_format_valid = [
    (0, "1970-01-01"),
    (1, "1970-01-01"),
    (86399, "1970-01-01"),
    (86400, "1970-01-02"),
    (951782400, "2000-02-29"),
    (1709164800, "2024-02-29"),
    (1797724800, "2026-12-20"),
    (253402214400, "9999-12-31"),
    (253402300799, "9999-12-31"),
]
for t, want in fixed_format_valid:
    got = ref_format_date(t)
    if got != want:
        raise SystemExit(f"bad format reference for {t}: {got} != {want}")

fixed_format_invalid = [-1, 253402300800, -86400]
for t in fixed_format_invalid:
    if ref_format_date(t) is not None:
        raise SystemExit(f"expected out of range format: {t}")

parse_valid = [
    ("1970-01-01", 0),
    ("1970-01-02", 86400),
    ("2000-02-29", 951782400),
    ("2024-02-29", 1709164800),
    ("2026-12-20", 1797724800),
    ("9999-12-31", 253402214400),
]
for text, want in parse_valid:
    if ref_parse_date(text) != want:
        raise SystemExit(f"bad parse reference for {text!r}")

parse_invalid = [
    "",
    "2023-02-29",
    "1900-02-29",
    "1969-12-31",
    "0000-01-01",
    "2020-13-01",
    "2020-00-10",
    "2020-01-32",
    "2020-01-00",
    "2020-1-01",
    "2020-01-01\n",
    " 2020-01-01",
    "2020-01-01T00:00:00Z",
]
for text in parse_invalid:
    if ref_parse_date(text) is not None:
        raise SystemExit(f"expected invalid parse input: {text!r}")

rng = random.Random(20261220)
random_valid = []
for _ in range(60):
    year = rng.randint(1970, 9999)
    start = datetime(year, 1, 1, tzinfo=timezone.utc)
    days_in_year = (datetime(year + 1, 1, 1, tzinfo=timezone.utc) - start).days if year < 9999 else 365
    dt = start + timedelta(days=rng.randrange(days_in_year))
    t = int(dt.timestamp())
    text = ref_format_date(t)
    if text is None or ref_parse_date(text) != t:
        raise SystemExit(f"bad random valid vector {t}: {text}")
    random_valid.append((t, t, text))

leap_years = [y for y in range(1972, 10000, 4) if (y % 100 != 0 or y % 400 == 0)]
for _ in range(8):
    year = rng.choice(leap_years)
    day_start = int(datetime(year, 2, 29, tzinfo=timezone.utc).timestamp())
    t = day_start + rng.randrange(86400)
    text = ref_format_date(t)
    if text != f"{year:04d}-02-29" or ref_parse_date(text) != day_start:
        raise SystemExit(f"bad leap-day vector {t}: {text}")
    random_valid.append((t, day_start, text))
if not any(text.endswith("-02-29") for _, _, text in random_valid):
    raise SystemExit("random valid vectors missing leap day")

base_dates = [text for _, _, text in random_valid]
random_invalid = []
while len(random_invalid) < 40:
    base = rng.choice(base_dates)
    kind = rng.randrange(8)
    if kind == 0:
        pos = rng.choice([i for i in range(10) if i not in (4, 7)])
        mutated = base[:pos] + rng.choice("aZ!/ x") + base[pos + 1:]
    elif kind == 1:
        pos = rng.randrange(10)
        mutated = base[:pos] + base[pos + 1:]
    elif kind == 2:
        pos = rng.randrange(11)
        mutated = base[:pos] + rng.choice("0- x\n") + base[pos:]
    elif kind == 3:
        mutated = base.replace("-", rng.choice([".", "_", "/"]), 1)
    elif kind == 4:
        mutated = base + rng.choice(["\n", " ", "T00:00:00Z", "x"])
    elif kind == 5:
        mutated = rng.choice([" ", "\t", "\n"]) + base
    elif kind == 6:
        mutated = rng.choice(["0000", "1969", "abcd", " 999"]) + base[4:]
    else:
        pos = rng.choice([5, 6, 8, 9])
        mutated = base[:pos] + rng.choice("a- 0") + base[pos + 1:]
    if ref_parse_date(mutated) is None and mutated not in random_invalid:
        random_invalid.append(mutated)
if len(random_invalid) != 40:
    raise SystemExit("failed to build 40 invalid vectors")

items = []

for t, want in fixed_format_valid:
    items.append((f'    (call println_string (call format_iso8601_date_or (const i64 {t}) "BAD"))', [want]))
    items.append((f'    (call println_string (call format_iso8601_date (const i64 {t})))', [want]))
    items.append((f'    (call println_i64 (call parse_iso8601_date_or {anl_str(want)} (const i64 -1)))', [str(ref_parse_date(want))]))
    items.append((f'    (call println_i64 (call parse_iso8601_date {anl_str(want)}))', [str(ref_parse_date(want))]))

for t in fixed_format_invalid:
    items.append((f'    (call println_string (call format_iso8601_date_or (const i64 {t}) "BAD"))', ["BAD"]))
    items.append((f'    (call println_string (call format_iso8601_date (const i64 {t})))', [""]))

for text, want in parse_valid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso8601_date_or {lit} (const i64 -1)))', [str(want)]))
    items.append((f'    (call println_i64 (call parse_iso8601_date {lit}))', [str(want)]))

for text in parse_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso8601_date_or {lit} (const i64 -1)))', ["-1"]))
    items.append((f'    (call println_i64 (call parse_iso8601_date {lit}))', ["0"]))

for t, day_start, text in random_valid:
    lit = anl_str(text)
    items.append((f'    (call println_string (call format_iso8601_date_or (const i64 {t}) "BAD"))', [text]))
    items.append((f'    (call println_string (call format_iso8601_date (const i64 {t})))', [text]))
    items.append((f'    (call println_i64 (call parse_iso8601_date_or {lit} (const i64 -1)))', [str(day_start)]))
    items.append((f'    (call println_i64 (call parse_iso8601_date {lit}))', [str(day_start)]))

for text in random_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_iso8601_date_or {lit} (const i64 -1)))', ["-1"]))
    items.append((f'    (call println_i64 (call parse_iso8601_date {lit}))', ["0"]))


def render_header():
    return f'''(anl 1 (module timedatetest)
  (import "{ROOT}/lib/std/time.anl" (only format_iso8601_date_or format_iso8601_date parse_iso8601_date_or parse_iso8601_date))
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
    csrc = tmp / f"time_date_chunk_{idx}.anl"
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

src = tmp / "time_date.anl"
src.write_text(render_parts(chunks))
exe = tmp / "time_date"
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
print("time date smoke ok")
