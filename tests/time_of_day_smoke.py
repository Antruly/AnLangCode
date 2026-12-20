#!/usr/bin/env python3
"""Verify std.time pure-AnLang HH:MM:SS time-of-day formatting and parsing on interpreter and native."""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anltimeofday-"))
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


def ref_format(h, m, s):
    """Independent HH:MM:SS reference; None when out of range."""
    if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59):
        return None
    return f"{h:02d}:{m:02d}:{s:02d}"


def ref_parse(text):
    """Independent strict HH:MM:SS reference; None when invalid."""
    if len(text) != 8:
        return None
    if text[2] != ":" or text[5] != ":":
        return None
    for idx in (0, 1, 3, 4, 6, 7):
        if text[idx] not in DIGITS:
            return None
    hour = int(text[0:2])
    minute = int(text[3:5])
    second = int(text[6:8])
    if hour > 23 or minute > 59 or second > 59:
        return None
    return hour * 3600 + minute * 60 + second


fixed_format_valid = [
    (0, 0, 0, "00:00:00"),
    (9, 5, 3, "09:05:03"),
    (23, 59, 59, "23:59:59"),
]
for h, m, s, want in fixed_format_valid:
    if ref_format(h, m, s) != want:
        raise SystemExit(f"bad format reference for {(h, m, s)}")

fixed_format_invalid = [
    (24, 0, 0),
    (0, 60, 0),
    (0, 0, 60),
    (4294967295, 0, 0),
    (0, 4294967295, 0),
    (0, 0, 4294967295),
    (23, 59, 60),
    (24, 59, 59),
]
for h, m, s in fixed_format_invalid:
    if ref_format(h, m, s) is not None:
        raise SystemExit(f"expected out of range format: {(h, m, s)}")

parse_valid = [
    ("00:00:00", 0),
    ("09:05:03", 32703),
    ("23:59:59", 86399),
    ("00:59:59", 3599),
    ("12:34:56", 45296),
]
for text, want in parse_valid:
    if ref_parse(text) != want:
        raise SystemExit(f"bad parse reference for {text!r}")

parse_invalid_fixed = [
    "9:05:03",
    "09:5:03",
    "09:05:3",
    "090503",
    "09-05-03",
    "24:00:00",
    "00:60:00",
    "00:00:60",
    "09:05:03 ",
    " 09:05:03",
    "09:05:03\n",
    "aa:05:03",
    "",
    "00:00:0a",
    "ab:cd:ef",
    "12:34:56\n",
    "\t12:34:56",
]
for text in parse_invalid_fixed:
    if ref_parse(text) is not None:
        raise SystemExit(f"expected invalid parse input: {text!r}")

rng = random.Random(20261224)
random_valid = []
for _ in range(120):
    h = rng.randrange(24)
    m = rng.randrange(60)
    s = rng.randrange(60)
    text = ref_format(h, m, s)
    secs = ref_parse(text)
    if text != f"{h:02d}:{m:02d}:{s:02d}" or secs != h * 3600 + m * 60 + s:
        raise SystemExit(f"bad random valid vector {(h, m, s)}: {text}")
    random_valid.append((h, m, s, text, secs))

base_times = [text for _, _, _, text, _ in random_valid]
random_invalid = []
while len(random_invalid) < 40:
    base = rng.choice(base_times)
    kind = rng.randrange(8)
    if kind == 0:
        pos = rng.choice([0, 1, 3, 4, 6, 7])
        mutated = base[:pos] + rng.choice("aZ!/ x") + base[pos + 1:]
    elif kind == 1:
        pos = rng.choice([2, 5])
        mutated = base[:pos] + rng.choice([".", "-", "_", " "]) + base[pos + 1:]
    elif kind == 2:
        pos = rng.randrange(8)
        mutated = base[:pos] + base[pos + 1:]
    elif kind == 3:
        mutated = base + rng.choice(["0", " ", "\n", "x"])
    elif kind == 4:
        mutated = rng.choice([" ", "\t", "\n", "+"]) + base
    elif kind == 5:
        mutated = base[:2] + rng.choice(["24", "60", "99", "2a"]) + base[2:]
    elif kind == 6:
        pos = rng.randrange(8)
        mutated = base[:pos] + rng.choice(":-0x\n") + base[pos:]
    else:
        mutated = rng.choice(["090503", "aa:bb:cc", "00:00:0", "99:00:00", "00:00:00 "])
    if ref_parse(mutated) is None and mutated not in parse_invalid_fixed and mutated not in random_invalid:
        random_invalid.append(mutated)
if len(random_invalid) != 40:
    raise SystemExit("failed to build 40 invalid vectors")

items = []

for h, m, s, want in fixed_format_valid:
    lit = anl_str(want)
    items.append((f'    (call println_string (call format_time_of_day_or (const u32 {h}) (const u32 {m}) (const u32 {s}) "ERR"))', [want]))
    items.append((f'    (call println_string (call format_time_of_day (const u32 {h}) (const u32 {m}) (const u32 {s})))', [want]))
    items.append((f'    (call println_i64 (call parse_time_of_day_or {lit} (const i64 -1)))', [str(ref_parse(want))]))
    items.append((f'    (call println_i64 (call parse_time_of_day {lit}))', [str(ref_parse(want))]))

for h, m, s in fixed_format_invalid:
    if h > 4294967295 or m > 4294967295 or s > 4294967295:
        raise SystemExit("invalid vector exceeds u32")
    hx = f'(cast wrap u32 (const i64 {h}))' if h > 2147483647 else f'(const u32 {h})'
    mx = f'(cast wrap u32 (const i64 {m}))' if m > 2147483647 else f'(const u32 {m})'
    sx = f'(cast wrap u32 (const i64 {s}))' if s > 2147483647 else f'(const u32 {s})'
    items.append((f'    (call println_string (call format_time_of_day_or {hx} {mx} {sx} "ERR"))', ["ERR"]))
    items.append((f'    (call println_string (call format_time_of_day {hx} {mx} {sx}))', [""]))

for text, want in parse_valid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_time_of_day_or {lit} (const i64 -1)))', [str(want)]))
    items.append((f'    (call println_i64 (call parse_time_of_day {lit}))', [str(want)]))

for text in parse_invalid_fixed + random_invalid:
    lit = anl_str(text)
    items.append((f'    (call println_i64 (call parse_time_of_day_or {lit} (const i64 -1)))', ["-1"]))
    items.append((f'    (call println_i64 (call parse_time_of_day {lit}))', ["0"]))

for h, m, s, text, secs in random_valid:
    lit = anl_str(text)
    items.append((f'    (call println_string (call format_time_of_day_or (const u32 {h}) (const u32 {m}) (const u32 {s}) "ERR"))', [text]))
    items.append((f'    (call println_string (call format_time_of_day (const u32 {h}) (const u32 {m}) (const u32 {s})))', [text]))
    items.append((f'    (call println_i64 (call parse_time_of_day_or {lit} (const i64 -1)))', [str(secs)]))
    items.append((f'    (call println_i64 (call parse_time_of_day {lit}))', [str(secs)]))
    items.append((f'    (call println_string (call roundtrip_format {lit}))', [text]))


def render_header():
    return f'''(anl 1 (module timeofdaytest)
  (import "{ROOT}/lib/std/time.anl" (only format_time_of_day_or format_time_of_day parse_time_of_day_or parse_time_of_day))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn roundtrip_format
    (params (s string)) (ret string) (effects alloc)
    (let t (call parse_time_of_day s))
    (let h (match (div t (const i64 3600)) (ok v) v (err) (const i64 0)))
    (let rem_s (match (rem t (const i64 3600)) (ok v) v (err) (const i64 0)))
    (let m (match (div rem_s (const i64 60)) (ok v) v (err) (const i64 0)))
    (let sec (match (rem rem_s (const i64 60)) (ok v) v (err) (const i64 0)))
    (return (call format_time_of_day (cast wrap u32 h) (cast wrap u32 m) (cast wrap u32 sec))))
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
chunk_size = 100
chunks = [items[idx:idx + chunk_size] for idx in range(0, len(items), chunk_size)]
interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"time_of_day_chunk_{idx}.anl"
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

src = tmp / "time_of_day.anl"
src.write_text(render_parts(chunks))
exe = tmp / "time_of_day"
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
print("time of day smoke ok")
