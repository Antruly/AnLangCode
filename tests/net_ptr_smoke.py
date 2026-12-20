#!/usr/bin/env python3
"""Cross-check std.net IPv4/IPv6 reverse-DNS PTR name helpers against a Python reference.

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against expected values computed with an independent Python
reference implementation (cross-checked with the `ipaddress` module).
"""
import ipaddress
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

FALLBACK = "NOPE"
HEX_DIGITS = set("0123456789abcdefABCDEF")
DEC_DIGITS = set("0123456789")


def ref_ipv4_valid(s: str) -> bool:
    """Strict dotted-decimal IPv4: exactly 4 decimal octets 0..255, no leading zeros."""
    if not s.isascii():
        return False
    parts = s.split(".")
    if len(parts) != 4:
        return False
    for part in parts:
        if not part or any(ch not in DEC_DIGITS for ch in part):
            return False
        if len(part) > 1 and part[0] == "0":
            return False
        if int(part) > 255:
            return False
    return True


def ref_ipv4_ptr(s: str, fallback: str) -> str:
    if not ref_ipv4_valid(s):
        return fallback
    return ".".join(reversed(s.split("."))) + ".in-addr.arpa"


def ref_ipv6_valid(s: str) -> bool:
    """Strict hexadecimal-group IPv6: no embedded IPv4, zone id, brackets or whitespace."""
    if not s.isascii():
        return False
    if any(ch not in HEX_DIGITS and ch != ":" for ch in s):
        return False

    def valid_group(g: str) -> bool:
        return 1 <= len(g) <= 4 and all(ch in HEX_DIGITS for ch in g)

    if "::" in s:
        if s.count("::") != 1:
            return False
        left, right = s.split("::")
        left_groups = [] if left == "" else left.split(":")
        right_groups = [] if right == "" else right.split(":")
        if not all(valid_group(g) for g in left_groups):
            return False
        if not all(valid_group(g) for g in right_groups):
            return False
        return len(left_groups) + len(right_groups) <= 7
    groups = s.split(":")
    if len(groups) != 8:
        return False
    return all(valid_group(g) for g in groups)


def ref_ipv6_ptr(s: str, fallback: str) -> str:
    if not ref_ipv6_valid(s):
        return fallback
    hex32 = ipaddress.IPv6Address(s).exploded.replace(":", "")
    assert len(hex32) == 32 and hex32 == hex32.lower()
    return ".".join(reversed(hex32)) + ".ip6.arpa"


def str_lit(s: str) -> str:
    parts = []
    for ch in s:
        code = ord(ch)
        if ch == '"':
            parts.append('\\"')
        elif ch == "\\":
            parts.append("\\\\")
        elif ch == "\n":
            parts.append("\\n")
        elif ch == "\r":
            parts.append("\\r")
        elif ch == "\t":
            parts.append("\\t")
        elif 32 <= code < 127:
            parts.append(ch)
        else:
            parts.append(f"\\u{{{code:x}}}")
    return '"' + "".join(parts) + '"'


valid_ipv4 = [
    "192.0.2.1",
    "127.0.0.1",
    "0.0.0.0",
    "255.255.255.255",
    "10.11.12.13",
    "8.8.8.8",
    "1.2.3.4",
]

invalid_ipv4 = [
    "",
    "192.000.2.1",
    "256.1.1.1",
    "1.2.3",
    "1.2.3.4.5",
    "1.2.3.4 ",
    "1.2.3.-1",
    "a.b.c.d",
    "1..2.3",
]

valid_ipv6 = [
    "2001:db8::1",
    "::",
    "::1",
    "2001:DB8:0:0:0:0:0:1",
    "fe80::1:2:3:4",
    "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
    "1:2:3:4:5:6:7:8",
    "2001:db8:85a3::8a2e:370:7334",
]

invalid_ipv6 = [
    "",
    "2001:db8:::1",
    "::ffff:192.0.2.1",
    "fe80::1%eth0",
    "[2001:db8::1]",
    "[::1]",
    "2001:db8::1 ",
    "2001:db8::g",
    "12345::1",
    "1:2:3:4:5:6:7:8:9",
    "2001:db8::1::2",
]

assert ref_ipv4_ptr("192.0.2.1", FALLBACK) == "1.2.0.192.in-addr.arpa"
assert ref_ipv4_ptr("0.0.0.0", FALLBACK) == "0.0.0.0.in-addr.arpa"
assert ref_ipv4_ptr("255.255.255.255", FALLBACK) == "255.255.255.255.in-addr.arpa"
for s in valid_ipv4:
    assert ref_ipv4_valid(s), s
for s in invalid_ipv4:
    assert not ref_ipv4_valid(s), repr(s)
    assert ref_ipv4_ptr(s, FALLBACK) == FALLBACK

assert ref_ipv6_ptr("2001:db8::1", FALLBACK) == (
    "1.0.0.0.0.0.0.0.0.0.0.0.0.0.0.0."
    "0.0.0.0.0.0.0.0.8.b.d.0.1.0.0.2.ip6.arpa"
)
assert ref_ipv6_ptr("::", FALLBACK) == ".".join(["0"] * 32) + ".ip6.arpa"
assert ref_ipv6_ptr("2001:DB8:0:0:0:0:0:1", FALLBACK) == ref_ipv6_ptr("2001:db8::1", FALLBACK)
for s in valid_ipv6:
    assert ref_ipv6_valid(s), s
    assert ipaddress.IPv6Address(s) is not None
for s in invalid_ipv6:
    assert not ref_ipv6_valid(s), repr(s)
    assert ref_ipv6_ptr(s, FALLBACK) == FALLBACK

rng = random.Random(20261220)
random_ipv4 = [
    ".".join(str(rng.randrange(256)) for _ in range(4))
    for _ in range(50)
]
random_ipv6 = []
for _ in range(50):
    groups = [rng.randrange(1 << 16) for _ in range(8)]
    if rng.random() < 0.5:
        style = rng.randrange(3)
        if style == 0:
            lo = rng.randrange(8)
            hi = rng.randrange(lo + 1, 9)
            groups[lo:hi] = [0] * (hi - lo)
            left = ":".join(f"{g:x}" for g in groups[:lo])
            right = ":".join(f"{g:x}" for g in groups[hi:])
            random_ipv6.append(left + "::" + right)
        elif style == 1:
            random_ipv6.append(":".join(f"{g:X}" for g in groups))
        else:
            pieces = [f"{g:x}" for g in groups]
            random_ipv6.append(":".join(
                p.upper() if rng.random() < 0.5 else p for p in pieces
            ))
    else:
        pieces = []
        for g in groups:
            text = f"{g:x}"
            if rng.random() < 0.5:
                text = text.upper()
            pieces.append(text)
        random_ipv6.append(":".join(pieces))

for s in random_ipv4:
    assert ref_ipv4_valid(s), s
for s in random_ipv6:
    assert ref_ipv6_valid(s), s
    ipaddress.IPv6Address(s)

cases = []

for s in valid_ipv4:
    expected = ref_ipv4_ptr(s, FALLBACK)
    cases.append((
        [f"    (call println_string (call ipv4_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [expected],
    ))
for s in invalid_ipv4:
    cases.append((
        [f"    (call println_string (call ipv4_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [FALLBACK],
    ))
for s in valid_ipv6:
    expected = ref_ipv6_ptr(s, FALLBACK)
    cases.append((
        [f"    (call println_string (call ipv6_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [expected],
    ))
for s in invalid_ipv6:
    cases.append((
        [f"    (call println_string (call ipv6_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [FALLBACK],
    ))
for s in random_ipv4:
    cases.append((
        [f"    (call println_string (call ipv4_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [ref_ipv4_ptr(s, FALLBACK)],
    ))
for s in random_ipv6:
    cases.append((
        [f"    (call println_string (call ipv6_ptr_name_or {str_lit(s)} {str_lit(FALLBACK)}))"],
        [ref_ipv6_ptr(s, FALLBACK)],
    ))

assert len(random_ipv4) >= 40 and len(random_ipv6) >= 40
assert len(cases) == (
    len(valid_ipv4) + len(invalid_ipv4) + len(valid_ipv6) + len(invalid_ipv6)
    + len(random_ipv4) + len(random_ipv6)
)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-net-ptr-"))


def render(case_slice):
    lines = [
        "(anl 1 (module ptrnettest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only ipv4_ptr_name_or ipv6_ptr_name_or))',
        f'  (import "{ROOT}/lib/std/string.anl" (only println_string))',
    ]
    group_names = []
    for gi in range(0, len(case_slice), 10):
        group = case_slice[gi:gi + 10]
        gname = f"t{gi // 10}"
        group_names.append(gname)
        lines.append(f"  (fn {gname} (params) (ret unit) (effects io alloc)")
        for calls, _ in group:
            lines.extend(calls)
        lines.append("    (return (const unit)))")
    lines.append("  (fn main (params) (ret u32) (effects io alloc)")
    for gname in group_names:
        lines.append(f"    (call {gname})")
    lines.append("    (return (const u32 0)))")
    lines.append(")")
    return "\n".join(lines) + "\n"


def case_expected(case_slice) -> bytes:
    return ("\n".join(line for _, expected in case_slice for line in expected) + "\n").encode()


expected_all = case_expected(cases)

chunk_size = 25
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"ptr_chunk_{idx}.anl"
    csrc.write_text(render(chunk))
    chunk_expected = case_expected(chunk)
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    out = ri.stdout
    if out == chunk_expected + b"0\n":
        out = chunk_expected
    if ri.returncode != 0 or out != chunk_expected:
        print("interpreter chunk mismatch at", idx)
        print("interp stderr:", ri.stderr.decode(errors="replace"))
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

if bytes(interp_out) != expected_all:
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = tmp / "ptr_all.anl"
all_src.write_text(render(cases))
exe = tmp / "ptrbin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
if rn.returncode != 0 or rn.stdout != expected_all:
    print("native mismatch rc:", rn.returncode)
    print("native stderr:", rn.stderr.decode(errors="replace"))
    gl = rn.stdout.splitlines()
    el = expected_all.splitlines()
    for line_idx, (a, b) in enumerate(zip(gl, el)):
        if a != b:
            print("native line", line_idx, "got:", a, "expected:", b)
            break
    else:
        print("native line count got", len(gl), "expected", len(el))
    sys.exit(1)

print("net ptr smoke ok")
