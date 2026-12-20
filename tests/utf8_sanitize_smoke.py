#!/usr/bin/env python3
"""Verify std.utf8.sanitize against an independent Python reference."""
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

REPLACEMENT = b"\xef\xbf\xbd"


def ref_sanitize(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b < 0x80:
            out.append(b)
            i += 1
            continue
        ok = False
        width = 0
        if 0xC2 <= b <= 0xDF:
            if i + 1 < n and 0x80 <= data[i + 1] <= 0xBF:
                width = 2
        elif b == 0xE0:
            if (i + 2 < n and 0xA0 <= data[i + 1] <= 0xBF
                    and 0x80 <= data[i + 2] <= 0xBF):
                width = 3
        elif (0xE1 <= b <= 0xEC) or (0xEE <= b <= 0xEF):
            if (i + 2 < n and 0x80 <= data[i + 1] <= 0xBF
                    and 0x80 <= data[i + 2] <= 0xBF):
                width = 3
        elif b == 0xED:
            if (i + 2 < n and 0x80 <= data[i + 1] <= 0x9F
                    and 0x80 <= data[i + 2] <= 0xBF):
                width = 3
        elif b == 0xF0:
            if (i + 3 < n and 0x90 <= data[i + 1] <= 0xBF
                    and 0x80 <= data[i + 2] <= 0xBF
                    and 0x80 <= data[i + 3] <= 0xBF):
                width = 4
        elif 0xF1 <= b <= 0xF3:
            if (i + 3 < n and 0x80 <= data[i + 1] <= 0xBF
                    and 0x80 <= data[i + 2] <= 0xBF
                    and 0x80 <= data[i + 3] <= 0xBF):
                width = 4
        elif b == 0xF4:
            if (i + 3 < n and 0x80 <= data[i + 1] <= 0x8F
                    and 0x80 <= data[i + 2] <= 0xBF
                    and 0x80 <= data[i + 3] <= 0xBF):
                width = 4
        if width:
            out.extend(data[i:i + width])
            i += width
        else:
            out.extend(REPLACEMENT)
            i += 1
    return bytes(out)


# Explicit expected outputs for the required invalid inputs.
assert ref_sanitize(b"\xff") == b"\xef\xbf\xbd"
assert ref_sanitize(b"a\x80b") == b"a\xef\xbf\xbd" + b"b"
assert ref_sanitize(b"\xc0\xaf") == b"\xef\xbf\xbd" * 2
assert ref_sanitize(b"\xe0\x80\x80") == b"\xef\xbf\xbd" * 3
assert ref_sanitize(b"\xe2\x82") == b"\xef\xbf\xbd" * 2
assert ref_sanitize(b"\xe2\x82A") == b"\xef\xbf\xbd" * 2 + b"A"
assert ref_sanitize(b"\xed\xa0\x80") == b"\xef\xbf\xbd" * 3
assert ref_sanitize(b"\xf4\x90\x80\x80") == b"\xef\xbf\xbd" * 4
assert ref_sanitize(b"\xf1\x80\x80") == b"\xef\xbf\xbd" * 3
assert ref_sanitize(b"\xf5\x80\x80\x80") == b"\xef\xbf\xbd" * 4
assert ref_sanitize("é".encode() + b"\x80") == b"\xc3\xa9" + b"\xef\xbf\xbd"

legal_inputs = [
    b"",
    b"abc",
    "héllo".encode("utf-8"),
    "😀".encode("utf-8"),
    "日本語".encode("utf-8"),
    b"a\x00b",
    "\u0080".encode("utf-8"),
    "߿".encode("utf-8"),
    "ࠀ".encode("utf-8"),
    "퟿".encode("utf-8"),
    "".encode("utf-8"),
    "\U00010000".encode("utf-8"),
    "\U0010ffff".encode("utf-8"),
]

invalid_inputs = [
    b"\xff",
    b"a\x80b",
    b"\xc0\xaf",
    b"\xe0\x80\x80",
    b"\xe2\x82",
    b"\xe2\x82A",
    b"\xed\xa0\x80",
    b"\xf4\x90\x80\x80",
    b"\xf1\x80\x80",
    b"\xf5\x80\x80\x80",
    "é".encode("utf-8") + b"\x80",
]

rng = random.Random(20261222)
random_inputs = []
for _ in range(200):
    length = rng.randrange(0, 25)
    raw = bytearray()
    for _ in range(length):
        pick = rng.randrange(100)
        if pick < 30:
            raw.append(rng.randrange(0x00, 0x80))
        elif pick < 60:
            raw.append(rng.randrange(0x80, 0x100))
        elif pick < 85:
            raw.append(rng.randrange(0xC0, 0xF6))
        else:
            raw.append(rng.randrange(0x00, 0x100))
    random_inputs.append(bytes(raw))

all_inputs = legal_inputs + invalid_inputs + random_inputs
for data in all_inputs:
    out = ref_sanitize(data)
    out.decode("utf-8")  # must be strictly valid UTF-8
    assert ref_sanitize(out) == out, data
    if data in legal_inputs:
        assert out == data, data
        data.decode("utf-8")

cases = []
uid = 0
for data in all_inputs:
    uid += 1
    expected = ref_sanitize(data)
    cases.append((
        [
            f'    (let v{uid} (call hex_decode_or "{data.hex()}" "BAD_INPUT"))',
            f'    (call println_string (call hex_encode (call sanitize v{uid})))',
            f'    (call println_string (call hex_encode (call sanitize (call sanitize v{uid}))))',
        ],
        [expected.hex(), expected.hex()],
    ))

tmp = Path(tempfile.mkdtemp(prefix="utf8-sanitize-"))


def render(case_slice):
    lines = [
        '(anl 1 (module utf8sanitizetest)',
        f'  (import "{ROOT}/lib/std/utf8.anl" (only sanitize))',
        f'  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 8):
        group = case_slice[gi:gi + 8]
        gname = f"t{gi // 8}"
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
    csrc = tmp / f"sanitize_chunk_{idx // chunk_size}.anl"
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
src = tmp / "sanitize.anl"
src.write_text(render(cases))
exe = tmp / "sanitize"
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
print("utf8 sanitize smoke ok")
