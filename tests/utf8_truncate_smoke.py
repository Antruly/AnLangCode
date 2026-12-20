#!/usr/bin/env python3
"""Verify std.utf8.truncate_bytes / truncate_chars against an independent Python reference."""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def ref_truncate_bytes(data: bytes, max_bytes: int) -> bytes:
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        width = 1
        if b < 0x80:
            width = 1
        elif 0xC2 <= b <= 0xDF:
            if i + 1 < n and 0x80 <= data[i + 1] <= 0xBF:
                width = 2
        elif 0xE0 <= b <= 0xEF:
            if i + 2 < n:
                b1 = data[i + 1]
                b2 = data[i + 2]
                if b == 0xE0:
                    ok1 = 0xA0 <= b1 <= 0xBF
                elif b == 0xED:
                    ok1 = 0x80 <= b1 <= 0x9F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1 and 0x80 <= b2 <= 0xBF:
                    width = 3
        elif 0xF0 <= b <= 0xF4:
            if i + 3 < n:
                b1 = data[i + 1]
                b2 = data[i + 2]
                b3 = data[i + 3]
                if b == 0xF0:
                    ok1 = 0x90 <= b1 <= 0xBF
                elif b == 0xF4:
                    ok1 = 0x80 <= b1 <= 0x8F
                else:
                    ok1 = 0x80 <= b1 <= 0xBF
                if ok1 and 0x80 <= b2 <= 0xBF and 0x80 <= b3 <= 0xBF:
                    width = 4
        if i + width > max_bytes:
            break
        i += width
    return data[:i]


def ref_truncate_chars(data: bytes, max_chars: int) -> bytes:
    return data.decode("utf-8")[:max_chars].encode("utf-8")


# Cross-check the reference against the explicit required vectors.
S = "aé€😀".encode("utf-8")
assert S == bytes.fromhex("61c3a9e282acf09f9880")
assert [ref_truncate_bytes(S, m) for m in range(12)] == [
    b"", b"a", b"a", "aé".encode(), "aé".encode(), "aé".encode(),
    "aé€".encode(), "aé€".encode(), "aé€".encode(), "aé€".encode(), S, S,
]
T = bytes.fromhex("61ff62c3")
assert [ref_truncate_bytes(T, m) for m in range(6)] == [
    b"", b"\x61", b"\x61\xff", b"\x61\xff\x62",
    b"\x61\xff\x62\xc3", b"\x61\xff\x62\xc3",
]
U = bytes.fromhex("616263e4b8")
assert [ref_truncate_bytes(U, m) for m in range(6)] == [
    b"", b"\x61", b"\x61\x62", b"\x61\x62\x63",
    b"\x61\x62\x63\xe4", b"\x61\x62\x63\xe4\xb8",
]

fixed_legal = [
    b"",
    b"a",
    S,
    "héllo".encode("utf-8"),
    "日本語".encode("utf-8"),
    "\U00010000".encode("utf-8"),
    "\U0010ffff".encode("utf-8"),
    b"a\x00b",
    "\u0080߿ࠀ퟿￿".encode("utf-8"),
]

fixed_raw = [
    T,
    U,
    b"",
    b"\x00" * 120,
    b"\xff" * 120,
    b"\xe2\x82",
    b"\xf0\x9f\x98",
    b"\xe0\x80\x80",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xc0\xc1",
    b"\xf5\xff",
]

rng = random.Random(20261230)


def rand_legal(rng):
    parts = bytearray()
    pool = [0x00, 0x7f, 0x80, 0x7ff, 0x800, 0xd7ff, 0xe000, 0xffff,
            0x10000, 0x10ffff]
    while len(parts) < 120 and rng.randrange(48) != 0:
        if rng.randrange(10) == 0:
            cp = rng.choice(pool)
        else:
            cp = rng.randrange(0, 0x110000)
            while 0xd800 <= cp <= 0xdfff:
                cp = rng.randrange(0, 0x110000)
        enc = chr(cp).encode("utf-8")
        if len(parts) + len(enc) > 120:
            break
        parts.extend(enc)
    return bytes(parts)


def rand_raw(rng):
    length = rng.randrange(0, 121)
    raw = bytearray()
    for _ in range(length):
        pick = rng.randrange(100)
        if pick < 25:
            raw.append(rng.randrange(0x00, 0x80))
        elif pick < 50:
            raw.append(rng.randrange(0x80, 0xC0))
        elif pick < 75:
            raw.append(rng.randrange(0xC0, 0xF6))
        else:
            raw.append(rng.randrange(0x00, 0x100))
    return bytes(raw)


legal_random = [rand_legal(rng) for _ in range(80)]
raw_random = [rand_raw(rng) for _ in range(80)]

# Validate the generators themselves.
for data in fixed_legal + legal_random:
    data.decode("utf-8")

uint = lambda v: f"(const u64 {v})"

cases = []
uid = 0


def add_bytes_input(data: bytes, maxima):
    global uid
    h = data.hex()
    for m in maxima:
        uid += 1
        vname = f"v{uid}"
        cases.append((
            [
                f'    (let {vname} (call hex_decode_or "{h}" "BAD_INPUT"))',
                f'    (call println_string (call hex_encode (call truncate_bytes {vname} {uint(m)})))',
            ],
            [ref_truncate_bytes(data, m).hex()],
        ))


def add_chars_input(data: bytes):
    global uid
    h = data.hex()
    count = len(data.decode("utf-8"))
    for m in range(0, count + 2):
        uid += 1
        vname = f"v{uid}"
        cases.append((
            [
                f'    (let {vname} (call hex_decode_or "{h}" "BAD_INPUT"))',
                f'    (call println_string (call hex_encode (call truncate_chars {vname} {uint(m)})))',
            ],
            [ref_truncate_chars(data, m).hex()],
        ))


# Fixed truncate_bytes vectors.
for m in range(0, 12):
    add_bytes_input(S, [m])
for m in range(0, 6):
    add_bytes_input(T, [m])
for m in range(0, 6):
    add_bytes_input(U, [m])

# Fixed legal truncate_chars vectors (max_chars 0..char_count+1).
for data in fixed_legal:
    add_chars_input(data)

# Random inputs: truncate_bytes on legal and raw byte strings.
for idx, data in enumerate(fixed_legal + legal_random + fixed_raw + raw_random):
    n = len(data)
    maxima = [n, max(n - 1, 0), 0]
    for _ in range(3):
        maxima.append(rng.randrange(0, n + 4))
    seen = []
    for m in maxima:
        if m not in seen:
            seen.append(m)
    add_bytes_input(data, seen)

# Random legal inputs: truncate_chars max_chars 0..char_count+1.
for data in legal_random:
    add_chars_input(data)

tmp = Path(tempfile.mkdtemp(prefix="utf8-truncate-"))


def render(case_slice):
    lines = [
        '(anl 1 (module utf8truncatetest)',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only truncate_bytes truncate_chars))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 64):
        group = case_slice[gi:gi + 64]
        gname = f"t{gi // 64}"
        group_names.append(gname)
        lines.append(f'  (fn {gname} (params) (ret unit) (effects io alloc)')
        for calls, _ in group:
            lines.extend(calls)
        lines.append('    (return (const unit)))')
    lines.append('  (fn main (params) (ret u32) (effects io alloc)')
    for gname in group_names:
        lines.append(f'    (call {gname})')
    lines.append('    (return (const u32 0)))')
    lines.append(')')
    return "\n".join(lines) + "\n"


interp_out = bytearray()
chunk_size = 50
for idx in range(0, len(cases), chunk_size):
    chunk = cases[idx:idx + chunk_size]
    csrc = tmp / f"truncate_chunk_{idx // chunk_size}.anl"
    csrc.write_text(render(chunk))
    chunk_expected = ("\n".join(line for _, lines in chunk for line in lines) + "\n").encode()
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx)
        print("stderr:", ri.stderr.decode())
        gl = out.splitlines()
        el = chunk_expected.splitlines()
        for line_idx, (a, b) in enumerate(zip(gl, el)):
            if a != b:
                print("line", line_idx, "got:", a, "expected:", b)
                break
        else:
            print("line count got", len(gl), "expected", len(el))
        sys.exit(1)
    interp_out.extend(out)

expected = ("\n".join(line for _, lines in cases for line in lines) + "\n").encode()
src = tmp / "truncate.anl"
src.write_text(render(cases))
exe = tmp / "truncate"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stderr.decode())
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or bytes(interp_out) != expected or rn.stdout != expected:
    print("mismatch")
    print("stderr:", rn.stderr.decode())
    for label, got in [("interp", bytes(interp_out)), ("native", rn.stdout)]:
        if got != expected:
            gl = got.splitlines()
            el = expected.splitlines()
            for line_idx, (a, b) in enumerate(zip(gl, el)):
                if a != b:
                    print(label, "line", line_idx, "got:", a, "expected:", b)
                    break
            else:
                print(label, "line count got", len(gl), "expected", len(el))
    sys.exit(1)
print("utf8 truncate smoke ok")
