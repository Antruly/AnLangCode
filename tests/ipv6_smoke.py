#!/usr/bin/env python3
"""Cross-check std.net IPv6 validation/canonicalization against Python ipaddress.

The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values computed with ipaddress.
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

valid_ipv6 = [
    "::",
    "::1",
    "1::",
    "2001:db8::1",
    "2001:0db8:0000:0000:0000:0000:0000:0001",
    "FE80:0:0:0:0:0:0:0",
    "0:0:0:0:0:0:0:0",
    "1:2:3:4:5:6:7:8",
    "0:0:0:1:0:0:0:1",
    "2001:db8:0:1:1:1:1:1",
    "2001:db8:0:0:1:0:0:1",
    "2001:db8:0:0:0:1:0:0",
]

known_canonical = {
    "::": "::",
    "::1": "::1",
    "2001:0db8:0000:0000:0000:0000:0000:0001": "2001:db8::1",
    "2001:db8:0:1:1:1:1:1": "2001:db8:0:1:1:1:1:1",
    "2001:db8:0:0:1:0:0:1": "2001:db8::1:0:0:1",
    "2001:db8:0:0:0:1:0:0": "2001:db8::1:0:0",
    "FE80:0:0:0:0:0:0:0": "fe80::",
    "0:0:0:0:0:0:0:0": "::",
    "0:0:0:1:0:0:0:1": "::1:0:0:0:1",
}
for s, expected in known_canonical.items():
    got = str(ipaddress.IPv6Address(s))
    assert got == expected, (s, got, expected)

mapped_ipv6 = [
    ("::ffff:c000:0280", "::ffff:c000:280"),
]

invalid_ipv6 = [
    "",
    ":",
    ":::",
    "1:2:3:4:5:6:7",
    "1:2:3:4:5:6:7:8:9",
    "1::2::3",
    "12345::",
    "g::1",
    " 1::1",
    "1::1 ",
    "fe80::1%eth0",
    "[::1]",
    "::ffff:192.0.2.128",
    "1:2:3:4:5:6:7:",
    "::1:2:3:4:5:6:7:8",
    "1:2:3:4:5:6:7:8::",
    ":1::",
]

rng = random.Random(20261220)
random_addrs = []
while len(random_addrs) < 200:
    x = rng.getrandbits(128)
    if (x >> 32) == 0xFFFF:
        continue
    random_addrs.append(x)

cases = []


def str_lit(s: str) -> str:
    assert '"' not in s and "\\" not in s
    return f'"{s}"'


def add_valid_case(s: str, canon: str):
    cases.append((
        [
            f"    (call println_bool (call ipv6_is_valid {str_lit(s)}))",
            f'    (call println_string (call ipv6_canonical_or {str_lit(s)} "BAD"))',
            f"    (call println_bool (call ipv6_is_valid {str_lit(canon)}))",
            f'    (call println_string (call ipv6_canonical_or {str_lit(canon)} "BAD"))',
        ],
        ["true", canon, "true", canon],
    ))


for s in valid_ipv6:
    add_valid_case(s, str(ipaddress.IPv6Address(s)))

for s, canon in mapped_ipv6:
    add_valid_case(s, canon)

for s in invalid_ipv6:
    cases.append((
        [
            f"    (call println_bool (call ipv6_is_valid {str_lit(s)}))",
            f'    (call println_string (call ipv6_canonical_or {str_lit(s)} "BAD"))',
        ],
        ["false", "BAD"],
    ))

for x in random_addrs:
    groups = [(x >> (16 * (7 - i))) & 0xFFFF for i in range(8)]
    s = ":".join(f"{g:x}" for g in groups)
    canon = str(ipaddress.IPv6Address(s))
    assert str(ipaddress.IPv6Address(s)) != "" and (x >> 32) != 0xFFFF
    add_valid_case(s, canon)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-ipv6-"))


def render(case_slice):
    lines = [
        "(anl 1 (module ipv6test)",
        f'  (import "{ROOT}/lib/std/net.anl" (only ipv6_is_valid ipv6_canonical_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool))',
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
    csrc = tmp / f"ipv6_chunk_{idx}.anl"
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

all_src = tmp / "ipv6_all.anl"
all_src.write_text(render(cases))
exe = tmp / "ipv6bin"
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

print("ipv6 smoke ok")
