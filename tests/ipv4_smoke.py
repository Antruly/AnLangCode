#!/usr/bin/env python3
"""Cross-check std.net IPv4/CIDR helpers against Python stdlib ipaddress.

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

valid_ipv4 = [
    "0.0.0.0",
    "255.255.255.255",
    "192.168.1.5",
    "10.0.0.1",
    "127.0.0.1",
    "1.2.3.4",
    "172.16.0.1",
    "192.0.2.255",
]
for s in valid_ipv4:
    assert str(ipaddress.IPv4Address(s)) == s

invalid_ipv4 = [
    "",
    "1.2.3",
    "1.2.3.4.5",
    "256.0.0.1",
    "01.2.3.4",
    "1.02.3.4",
    "1.2.3.00",
    "1.2.3.256",
    "1.2.3.-1",
    "1..2.3",
    ".1.2.3",
    "1.2.3.",
    " 1.2.3.4",
    "1.2.3.4 ",
    "+1.2.3.4",
    "a.b.c.d",
    "1.2.3.4/24",
    "001.2.3.4",
    "1.2.3.4.5",
    "1.2.3.004",
]
for s in invalid_ipv4:
    try:
        ipaddress.IPv4Address(s)
    except ipaddress.AddressValueError:
        pass
    else:
        raise AssertionError(f"Python accepted invalid IPv4 {s!r}")

valid_cidr = [
    "192.168.1.77/24",
    "172.16.5.9/12",
    "10.1.2.3/0",
    "10.1.2.3/32",
    "0.0.0.0/0",
    "255.255.255.255/32",
    "192.168.1.0/8",
    "172.16.0.1/1",
]
for c in valid_cidr:
    net = ipaddress.IPv4Network(c, strict=False)
    assert str(net) == f"{net.network_address}/{net.prefixlen}"

invalid_cidr = [
    "",
    "192.168.1.0",
    "192.168.1.0/",
    "192.168.1.0/33",
    "192.168.1.0/-1",
    "192.168.1.0/24/8",
    "192.168.1.0/08",
    "192.168.1.0/00",
    "192.168.1.0/100",
    "192.168.1.0 /24",
    "192.168.1.0/24 ",
    "192.168.1.0/+8",
    "192.168.1.0/032",
    "01.2.3.4/24",
    "192.168.1.0/24x",
]

rng = random.Random(20261220)
random_addrs = [rng.randrange(0, 1 << 32) for _ in range(200)]
random_cidrs = [
    (rng.randrange(0, 1 << 32), rng.randrange(0, 33), rng.randrange(0, 1 << 32))
    for _ in range(100)
]

cases = []
uid = 0


def new_id() -> int:
    global uid
    uid += 1
    return uid


def add_case(lines, expected):
    cases.append((lines, expected))


def str_lit(s: str) -> str:
    assert '"' not in s and "\\" not in s
    return f'"{s}"'


# IPv4 validity vectors.
for s in valid_ipv4:
    cid = new_id()
    add_case(
        [f"    (call println_bool (call ipv4_is_valid {str_lit(s)}))"],
        ["true"],
    )
for s in invalid_ipv4:
    cid = new_id()
    add_case(
        [f"    (call println_bool (call ipv4_is_valid {str_lit(s)}))"],
        ["false"],
    )

# ipv4_parse_or known vectors + invalid fallback.
for s in valid_ipv4:
    expected = int(ipaddress.IPv4Address(s))
    add_case(
        [
            f'    (call println_u64 (cast wrap u64 (call ipv4_parse_or {str_lit(s)} (const u32 7))))'
        ],
        [str(expected)],
    )
for s in invalid_ipv4:
    add_case(
        [
            f'    (call println_u64 (cast wrap u64 (call ipv4_parse_or {str_lit(s)} (const u32 7))))'
        ],
        ["7"],
    )

# ipv4_format known vectors.
for s in valid_ipv4:
    addr = int(ipaddress.IPv4Address(s))
    add_case(
        [f"    (call println_string (call ipv4_format (const u32 {addr})))"],
        [str(ipaddress.IPv4Address(addr))],
    )

# CIDR network vectors.
for c in valid_cidr:
    net = ipaddress.IPv4Network(c, strict=False)
    add_case(
        [f'    (call println_string (call cidr_v4_network_or {str_lit(c)} "INVALID"))'],
        [str(net)],
    )
for c in invalid_cidr:
    add_case(
        [f'    (call println_string (call cidr_v4_network_or {str_lit(c)} "INVALID"))'],
        ["INVALID"],
    )

# CIDR containment known vectors.
contains_known = [
    ("192.168.1.0/24", "192.168.1.255", True),
    ("192.168.1.0/24", "192.168.1.0", True),
    ("192.168.1.0/24", "192.168.2.1", False),
    ("0.0.0.0/0", "255.255.255.255", True),
    ("10.1.2.3/32", "10.1.2.3", True),
    ("10.1.2.3/32", "10.1.2.4", False),
    ("172.16.0.0/12", "172.31.255.255", True),
    ("172.16.0.0/12", "172.32.0.0", False),
]
for cidr, ip, expected in contains_known:
    py = ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(cidr, strict=False)
    assert py == expected, (cidr, ip)
    add_case(
        [
            f'    (call println_bool (call cidr_v4_contains_or {str_lit(cidr)} {str_lit(ip)} (const bool false)))'
        ],
        [str(expected).lower()],
    )

# Invalid CIDR or invalid IP must return the fallback (test both fallback values).
for c in invalid_cidr:
    add_case(
        [
            f'    (call println_bool (call cidr_v4_contains_or {str_lit(c)} "10.0.0.1" (const bool true)))'
        ],
        ["true"],
    )
for s in invalid_ipv4:
    add_case(
        [
            f'    (call println_bool (call cidr_v4_contains_or "0.0.0.0/0" {str_lit(s)} (const bool false)))'
        ],
        ["false"],
    )

# Random u32 formatting/parsing round trips.
for addr in random_addrs:
    expected = str(ipaddress.IPv4Address(addr))
    add_case(
        [
            f"    (call println_string (call ipv4_format (const u32 {addr})))",
            f'    (call println_u64 (cast wrap u64 (call ipv4_parse_or "{expected}" (const u32 7))))',
            f'    (call println_bool (call ipv4_is_valid "{expected}"))',
        ],
        [expected, str(addr), "true"],
    )

# Random CIDR network and containment checks.
for addr, prefix, ip_int in random_cidrs:
    ip_str = str(ipaddress.IPv4Address(addr))
    cidr = f"{ip_str}/{prefix}"
    net = ipaddress.IPv4Network(cidr, strict=False)
    probe = str(ipaddress.IPv4Address(ip_int))
    inside = ipaddress.IPv4Address(probe) in net
    add_case(
        [
            f'    (call println_string (call cidr_v4_network_or "{cidr}" "INVALID"))',
            f'    (call println_bool (call cidr_v4_contains_or "{cidr}" "{probe}" (const bool false)))',
        ],
        [str(net), str(inside).lower()],
    )

tmp = Path(tempfile.mkdtemp(prefix="anlangc-ipv4-"))


def render(case_slice):
    lines = [
        "(anl 1 (module ipv4test)",
        f'  (import "{ROOT}/lib/std/net.anl" (only ipv4_is_valid ipv4_parse_or ipv4_format cidr_v4_network_or cidr_v4_contains_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64))',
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
    csrc = tmp / f"ipv4_chunk_{idx}.anl"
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

all_src = tmp / "ipv4_all.anl"
all_src.write_text(render(cases))
exe = tmp / "ipv4bin"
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

print("ipv4 smoke ok")
