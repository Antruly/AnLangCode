#!/usr/bin/env python3
"""Cross-check std.net IPv4 CIDR broadcast/size helpers against Python ipaddress.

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
    "192.168.1.5/24",
    "10.0.0.0/8",
    "172.16.33.7/16",
    "0.0.0.0/0",
    "255.255.255.255/32",
    "192.0.2.7/32",
    "192.0.2.4/31",
    "192.0.2.4/30",
    "10.1.2.3/1",
    "203.0.113.9/23",
]

invalid_cidr = [
    "",
    "1.2.3.4",
    "1.2.3.4/",
    "1.2.3.4/33",
    "1.2.3.4/024",
    "1.2.3.4/-1",
    "01.2.3.4/8",
    "1.2.3.4/1/2",
    "1.2.3.256/8",
    " 1.2.3.4/8",
    "1.2.3.4/00",
    "1.2.3.4/24 ",
    "1.2.3.4/+8",
    "1.2.3.4/24x",
]

rng = random.Random(20261220)
random_cidrs = [
    (f"{ipaddress.IPv4Address(rng.randrange(0, 1 << 32))}/{rng.randrange(0, 33)}")
    for _ in range(120)
]

cases = []


def add_case(lines, expected):
    cases.append((lines, expected))


def str_lit(s: str) -> str:
    assert '"' not in s and "\\" not in s
    return f'"{s}"'


def add_valid_cidr(cidr: str):
    net = ipaddress.IPv4Network(cidr, strict=False)
    add_case(
        [
            f'    (call println_string (call cidr_v4_broadcast_or {str_lit(cidr)} "INVALID"))',
            f'    (call println_u64 (call cidr_v4_size_or {str_lit(cidr)} (const u64 777)))',
        ],
        [str(net.broadcast_address), str(net.num_addresses)],
    )


for c in known_cidrs:
    add_valid_cidr(c)

for c in invalid_cidr:
    add_case(
        [
            f'    (call println_string (call cidr_v4_broadcast_or {str_lit(c)} "BAD"))',
            f'    (call println_u64 (call cidr_v4_size_or {str_lit(c)} (const u64 12345)))',
        ],
        ["BAD", "12345"],
    )

for c in random_cidrs:
    add_valid_cidr(c)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-cidr-range-"))


def render(case_slice):
    lines = [
        "(anl 1 (module cidrrangetest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only cidr_v4_broadcast_or cidr_v4_size_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_u64))',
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
    csrc = tmp / f"cidr_range_chunk_{idx}.anl"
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

all_src = tmp / "cidr_range_all.anl"
all_src.write_text(render(cases))
exe = tmp / "cidr_range_bin"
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

print("cidr v4 range smoke ok")
