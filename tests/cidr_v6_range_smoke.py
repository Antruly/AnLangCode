#!/usr/bin/env python3
"""Cross-check std.net IPv6 CIDR helpers against Python ipaddress.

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

known_cidrs = [
    "2001:db8::/32",
    "2001:db8:abcd:0012::1/64",
    "fd00::1/8",
    "::1/128",
    "::/0",
    "fe80::1/10",
    "2001:db8:ffff:ffff:ffff:ffff:ffff:ffff/127",
]

known_contains = [
    ("2001:db8::/32", "2001:db8:1::1"),
    ("2001:db8::/32", "2001:db9::1"),
    ("fd00::1/8", "fd12:3456::1"),
    ("fd00::1/8", "fe00::1"),
    ("2001:db8::/32", "2001:db8::1"),
]

invalid_cidr = [
    "",
    "2001:db8::",
    "2001:db8::/",
    "/64",
    "2001:db8::/129",
    "2001:db8::/064",
    "2001:db8::/00",
    "2001:db8::/+64",
    "2001:db8::/64 ",
    "2001:db8::/1/2",
    "1.2.3.4/24",
    "::ffff:1.2.3.4/96",
    "fe80::1%eth0/64",
    "[2001:db8::1]/64",
    "2001:db8::/-1",
]

invalid_ip = [
    "",
    "2001:db8::1/64",
    "1.2.3.4",
    "::ffff:1.2.3.4",
    "fe80::1%eth0",
    "[2001:db8::1]",
    " 2001:db8::1",
    "2001:db8::1 ",
    "2001:db8::g",
    "1:2:3:4:5:6:7",
    "1:2:3:4:5:6:7:8:9",
    "1::2::3",
    "::1.2.3.4",
    ":",
]


def fmt_addr(x: int) -> str:
    return ":".join(f"{(x >> (16 * (7 - i))) & 0xFFFF:x}" for i in range(8))


rng = random.Random(20261220)


def random_nonmapped_addr() -> str:
    while True:
        x = rng.getrandbits(128)
        if (x >> 32) != 0xFFFF:
            return fmt_addr(x)


boundary_prefixes = [0, 1, 4, 8, 16, 32, 63, 64, 65, 96, 127, 128]
random_cidrs = []
for p in boundary_prefixes:
    random_cidrs.append(f"{random_nonmapped_addr()}/{p}")
while len(random_cidrs) < 112:
    random_cidrs.append(f"{random_nonmapped_addr()}/{rng.randrange(0, 129)}")

cases = []


def str_lit(s: str) -> str:
    assert '"' not in s and "\\" not in s
    return f'"{s}"'


def add_case(lines, expected):
    cases.append((lines, expected))


def add_valid_cidr(cidr: str):
    net = ipaddress.IPv6Network(cidr, strict=False)
    net_str = f"{net.network_address.compressed}/{net.prefixlen}"
    bcast_str = net.broadcast_address.compressed
    assert "." not in net_str and "." not in bcast_str, cidr
    probe = random_nonmapped_addr()
    contained = ipaddress.IPv6Address(probe) in net
    add_case(
        [
            f'    (call println_string (call cidr_v6_network_or {str_lit(cidr)} "BAD"))',
            f'    (call println_string (call cidr_v6_broadcast_or {str_lit(cidr)} "BAD"))',
            f'    (call println_bool (call cidr_v6_contains_or {str_lit(cidr)} {str_lit(probe)} (const bool false)))',
        ],
        [net_str, bcast_str, "true" if contained else "false"],
    )


for c in known_cidrs:
    add_valid_cidr(c)

for c, ip in known_contains:
    net = ipaddress.IPv6Network(c, strict=False)
    contained = ipaddress.IPv6Address(ip) in net
    add_case(
        [
            f'    (call println_bool (call cidr_v6_contains_or {str_lit(c)} {str_lit(ip)} (const bool false)))',
            f'    (call println_bool (call cidr_v6_contains_or {str_lit(c)} {str_lit(ip)} (const bool true)))',
        ],
        ["true" if contained else "false", "true" if contained else "false"],
    )

for c in invalid_cidr:
    add_case(
        [
            f'    (call println_string (call cidr_v6_network_or {str_lit(c)} "BAD"))',
            f'    (call println_string (call cidr_v6_broadcast_or {str_lit(c)} "BAD"))',
            f'    (call println_bool (call cidr_v6_contains_or {str_lit(c)} "2001:db8::1" (const bool true)))',
            f'    (call println_bool (call cidr_v6_contains_or {str_lit(c)} "2001:db8::1" (const bool false)))',
        ],
        ["BAD", "BAD", "true", "false"],
    )

for ip in invalid_ip:
    add_case(
        [
            f'    (call println_bool (call cidr_v6_contains_or "2001:db8::/32" {str_lit(ip)} (const bool true)))',
            f'    (call println_bool (call cidr_v6_contains_or "2001:db8::/32" {str_lit(ip)} (const bool false)))',
        ],
        ["true", "false"],
    )

for c in random_cidrs:
    add_valid_cidr(c)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-cidr-v6-range-"))


def render(case_slice):
    lines = [
        "(anl 1 (module cidrv6rangetest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only cidr_v6_network_or cidr_v6_contains_or cidr_v6_broadcast_or))',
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

chunk_size = 10
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"cidr_v6_range_chunk_{idx}.anl"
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

all_src = tmp / "cidr_v6_range_all.anl"
all_src.write_text(render(cases))
exe = tmp / "cidr_v6_range_bin"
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

print("cidr v6 range smoke ok")
