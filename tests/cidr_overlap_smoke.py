#!/usr/bin/env python3
"""Cross-check std.net CIDR overlap helpers against Python ipaddress.

Fixed vectors, invalid-input vectors, and seeded-random pairs are evaluated by
the independent Python reference below (Python's ipaddress for block overlap,
plus explicit strict text validation matching the documented input grammar).
The interpreter runs generated cases in chunks to stay below its step limit;
the native binary runs every case in one process. Both outputs are compared
byte for byte against the expected values.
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

DIGITS = "0123456789"
HEX_DIGITS = "0123456789abcdefABCDEF"


def strict_prefix(p: str, max_bits: int) -> bool:
    if not p or any(ch not in DIGITS for ch in p):
        return False
    if len(p) > 1 and p[0] == "0":
        return False
    return int(p) <= max_bits


def strict_v4_host(h: str) -> bool:
    parts = h.split(".")
    if len(parts) != 4:
        return False
    for p in parts:
        if not p or any(ch not in DIGITS for ch in p):
            return False
        if len(p) > 1 and p[0] == "0":
            return False
        if int(p) > 255:
            return False
    return True


def strict_v4_cidr(s: str) -> bool:
    if s.count("/") != 1:
        return False
    host, prefix = s.split("/")
    return strict_v4_host(host) and strict_prefix(prefix, 32)


def strict_v6_host(h: str) -> bool:
    if not (2 <= len(h) <= 39):
        return False
    if any(ch not in HEX_DIGITS + ":" for ch in h):
        return False
    if ":::" in h:
        return False
    idx = h.find("::")
    if idx == -1:
        parts = h.split(":")
        if len(parts) != 8:
            return False
        return all(1 <= len(g) <= 4 for g in parts)
    rest = h[idx + 2:]
    if "::" in rest:
        return False
    left = h[:idx]
    right = rest
    groups = 0
    if left:
        lp = left.split(":")
        if any(not (1 <= len(g) <= 4) for g in lp):
            return False
        groups += len(lp)
    if right:
        rp = right.split(":")
        if any(not (1 <= len(g) <= 4) for g in rp):
            return False
        groups += len(rp)
    return groups <= 7


def strict_v6_cidr(s: str) -> bool:
    if s.count("/") != 1:
        return False
    host, prefix = s.split("/")
    return strict_v6_host(host) and strict_prefix(prefix, 128)


def ref_overlap(a: str, b: str, version: int):
    """Return True/False for overlap, or None when either input is invalid."""
    if version == 4:
        valid = strict_v4_cidr(a) and strict_v4_cidr(b)
    else:
        valid = strict_v6_cidr(a) and strict_v6_cidr(b)
    if not valid:
        return None
    na = ipaddress.ip_network(a, strict=False)
    nb = ipaddress.ip_network(b, strict=False)
    assert na.version == version and nb.version == version
    return na.overlaps(nb)


v4_valid_pairs = [
    ("0.0.0.0/0", "255.255.255.255/32"),
    ("0.0.0.0/0", "10.20.30.40/32"),
    ("10.0.0.5/32", "10.0.0.6/32"),
    ("10.0.0.5/32", "10.0.0.5/32"),
    ("10.0.0.0/25", "10.0.0.128/25"),
    ("10.0.0.0/24", "10.0.0.128/25"),
    ("10.0.0.99/24", "10.0.0.5/30"),
    ("10.0.0.128/25", "10.0.0.127/25"),
    ("192.168.1.5/24", "192.168.1.7/32"),
    ("192.168.1.5/24", "192.168.2.7/32"),
    ("172.16.33.7/16", "172.17.0.1/8"),
    ("172.16.33.7/16", "172.31.255.255/17"),
    ("10.0.0.0/24", "10.0.1.0/24"),
    ("192.0.2.4/31", "192.0.2.5/32"),
    ("192.0.2.4/31", "192.0.2.6/32"),
    ("10.1.2.3/1", "127.255.255.255/8"),
    ("10.1.2.3/1", "128.0.0.0/1"),
    ("203.0.113.9/23", "203.0.112.255/23"),
    ("203.0.113.9/23", "203.0.114.0/23"),
    ("1.2.3.4/0", "1.2.3.4/32"),
]

v4_invalid_inputs = [
    "",
    "1.2.3.4",
    "1.2.3.4/",
    "1.2.3.4/33",
    "1.2.3.4/08",
    "1.2.3.4/00",
    "1.2.3.4/-1",
    "1.2.3.4/+8",
    "01.2.3.4/8",
    "1.2.3.256/8",
    "1.2.3/8",
    "1.2.3.4.5/8",
    " 1.2.3.4/8",
    "1.2.3.4/8 ",
    "1.2.3.4/8\n",
    "1.2.3.4/8\t",
    "1.2.3.4/8x",
    "1.2.3.4/24x",
    "1.2.3.4/1/2",
    "1.2.3.4/024",
    "::1/128",
]

v6_valid_pairs = [
    ("::/0", "2001:db8::/32"),
    ("::/0", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff/128"),
    ("2001:db8::1/128", "2001:db8::1/128"),
    ("2001:db8::1/128", "2001:db8::2/128"),
    ("2001:db8::/32", "2001:db8:1::/48"),
    ("2001:db8::/33", "2001:db8:8000::/33"),
    ("2001:0db8:0000:0000:0000:0000:0000:0001/64",
     "2001:db8::1/64"),
    ("2001:DB8::1/128", "2001:db8::1/128"),
    ("2001:db8::ffff/48", "2001:db8:0:1234::1/64"),
    ("fe80::1/128", "fe80::1/64"),
    ("fe80::1/128", "fe80::2/64"),
    ("2001:db8:0:1::/64", "2001:db8:0:2::/64"),
    ("2001:db8::/32", "2001:db9::/32"),
    ("1:2:3:4:5:6:7:8/128", "1:2:3:4:5:6:7:8/64"),
    ("1:2:3:4:5:6:7:8/127", "1:2:3:4:5:6:7:9/127"),
    ("::1/127", "::/127"),
    ("2001:db8:8000::/33", "2001:db8::1/33"),
    ("::/0", "::/0"),
    ("2001:db8::/128", "2001:db8::/128"),
]

v6_invalid_inputs = [
    "",
    "2001:db8::",
    "2001:db8::/",
    "/0",
    "2001:db8::/129",
    "2001:db8::/0128",
    "2001:db8::/08",
    "2001:db8::/-1",
    "2001:db8::/0x20",
    "2001:db8::/33x",
    "2001:db8::/64z",
    " ::/0",
    "::/0 ",
    "::/0\n",
    "::/0\t",
    "2001:db8::1::/128",
    "2001:db8:::1/128",
    ":::",
    ":",
    "12345::/64",
    "1:2:3:4:5:6:7:8:9/128",
    "1:2:3:4:5:6:7::8/128",
    "::ffff:192.168.0.1/128",
    "fe80::1%eth0/64",
    "[2001:db8::]/32",
    "2001:db8::g/128",
    "2001:db8::/1/2",
    "10.0.0.0/24",
]

for a, b in v4_valid_pairs:
    assert strict_v4_cidr(a) and strict_v4_cidr(b), (a, b)
for a, b in v6_valid_pairs:
    assert strict_v6_cidr(a) and strict_v6_cidr(b), (a, b)
for s in v4_invalid_inputs:
    assert not strict_v4_cidr(s), s
for s in v6_invalid_inputs:
    assert not strict_v6_cidr(s), s


def gen_v4(r: random.Random) -> str:
    addr = r.randrange(0, 1 << 32)
    prefix = r.randrange(0, 33)
    return f"{ipaddress.IPv4Address(addr)}/{prefix}"


def gen_v6_groups(r: random.Random):
    groups = []
    for _ in range(8):
        g = r.randrange(0, 1 << 16)
        upper = r.random() < 0.3
        pad = r.random() < 0.5
        s = format(g, "04x") if pad else format(g, "x")
        groups.append(s.upper() if upper else s)
    return groups


def gen_v6(r: random.Random) -> str:
    groups = gen_v6_groups(r)
    if r.random() < 0.5:
        start = r.randrange(0, 8)
        length = r.randrange(1, min(7, 8 - start) + 1)
        # Keep at most 7 explicit groups.
        if 8 - length > 7:
            length = 1
        raw = [r.randrange(0, 1 << 16) for _ in range(8)]
        strs = []
        for idx, g in enumerate(raw):
            if start <= idx < start + length:
                strs.append("0")
            else:
                upper = r.random() < 0.3
                pad = r.random() < 0.5
                s = format(g, "04x") if pad else format(g, "x")
                strs.append(s.upper() if upper else s)
        left = ":".join(strs[:start])
        right = ":".join(strs[start + length:])
        host = left + "::" + right
    else:
        host = ":".join(groups)
    prefix = r.randrange(0, 129)
    return f"{host}/{prefix}"


def mutate(r: random.Random, s: str, version: int) -> str:
    mode = r.randrange(7)
    if mode == 0:
        return s + r.choice([" ", "\n", "\t", "x", "z"])
    if mode == 1:
        return r.choice([" ", "\n", "\t", "x"]) + s
    if mode == 2:
        return s.replace("/", "", 1)
    if mode == 3:
        return s + r.choice(["/1", "/24"])
    if mode == 4:
        host = s.split("/")[0]
        bits = "33" if version == 4 else "129"
        return host + "/" + bits
    if mode == 5:
        host = s.split("/")[0]
        return host + "/08"
    host = s.split("/")[0]
    if version == 4:
        return "0" + host + "/24"
    return "::" + host + "/64"


rng = random.Random(20261221)
random_v4_pairs = []
random_v6_pairs = []

for i in range(80):
    if i % 4 == 0:
        # Overlapping pair: b's address is inside a's block.
        p1 = rng.randrange(0, 33)
        a_addr = rng.randrange(0, 1 << 32)
        mask = ((1 << 32) - 1) ^ ((1 << (32 - p1)) - 1) if p1 else 0
        base = a_addr & mask
        span = 1 << (32 - p1)
        b_addr = base + rng.randrange(0, span)
        p2 = rng.randrange(0, 33)
        a = f"{ipaddress.IPv4Address(a_addr)}/{p1}"
        b = f"{ipaddress.IPv4Address(b_addr)}/{p2}"
    elif i % 4 == 1:
        # Adjacent equal-prefix blocks: disjoint except /32 self.
        p = rng.randrange(0, 32)
        a_addr = rng.randrange(0, 1 << 32)
        mask = ((1 << 32) - 1) ^ ((1 << (32 - p)) - 1) if p else 0
        base = a_addr & mask
        other = base ^ (1 << (31 - p))
        a = f"{ipaddress.IPv4Address(a_addr)}/{p}"
        b = f"{ipaddress.IPv4Address(other)}/{p}"
    elif i % 4 == 2:
        a = gen_v4(rng)
        b = gen_v4(rng)
    else:
        a = gen_v4(rng)
        b = gen_v4(rng)
        if i % 8 == 3:
            a = mutate(rng, a, 4)
        else:
            b = mutate(rng, b, 4)
    random_v4_pairs.append((a, b))

for i in range(80):
    if i % 4 == 0:
        p1 = rng.randrange(0, 129)
        a_addr = rng.randrange(0, 1 << 128)
        mask = ((1 << 128) - 1) ^ ((1 << (128 - p1)) - 1) if p1 else 0
        base = a_addr & mask
        span = 1 << (128 - p1)
        b_addr = base + rng.randrange(0, span)
        p2 = rng.randrange(0, 129)
        a = f"{ipaddress.IPv6Address(a_addr)}/{p1}"
        b = f"{ipaddress.IPv6Address(b_addr)}/{p2}"
    elif i % 4 == 1:
        p = rng.randrange(0, 128)
        a_addr = rng.randrange(0, 1 << 128)
        mask = ((1 << 128) - 1) ^ ((1 << (128 - p)) - 1) if p else 0
        base = a_addr & mask
        other = base ^ (1 << (127 - p))
        a = f"{ipaddress.IPv6Address(a_addr)}/{p}"
        b = f"{ipaddress.IPv6Address(other)}/{p}"
    elif i % 4 == 2:
        a = gen_v6(rng)
        b = gen_v6(rng)
    else:
        a = gen_v6(rng)
        b = gen_v6(rng)
        if i % 8 == 3:
            a = mutate(rng, a, 6)
        else:
            b = mutate(rng, b, 6)
    random_v6_pairs.append((a, b))

assert any(ref_overlap(a, b, 4) is True for a, b in random_v4_pairs)
assert any(ref_overlap(a, b, 4) is False for a, b in random_v4_pairs)
assert any(ref_overlap(a, b, 4) is None for a, b in random_v4_pairs)
assert any(ref_overlap(a, b, 6) is True for a, b in random_v6_pairs)
assert any(ref_overlap(a, b, 6) is False for a, b in random_v6_pairs)
assert any(ref_overlap(a, b, 6) is None for a, b in random_v6_pairs)


def str_lit(s: str) -> str:
    parts = []
    for ch in s:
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
        else:
            assert 32 <= ord(ch) < 127, repr(ch)
            parts.append(ch)
    return '"' + "".join(parts) + '"'


cases = []


def add_pair(version: int, a: str, b: str):
    func = "cidr_v4_overlap_or" if version == 4 else "cidr_v6_overlap_or"
    overlap = ref_overlap(a, b, version)
    lit_a = str_lit(a)
    lit_b = str_lit(b)
    calls = [
        f"    (call println_bool (call {func} {lit_a} {lit_b} (const bool true)))",
        f"    (call println_bool (call {func} {lit_a} {lit_b} (const bool false)))",
    ]
    if overlap is None:
        expected = ["true", "false"]
    else:
        val = "true" if overlap else "false"
        expected = [val, val]
    cases.append((calls, expected))


for a, b in v4_valid_pairs:
    add_pair(4, a, b)
v4_partner = "10.0.0.0/24"
for s in v4_invalid_inputs:
    add_pair(4, s, v4_partner)
    add_pair(4, v4_partner, s)
for s1 in v4_invalid_inputs[:6]:
    for s2 in v4_invalid_inputs[6:9]:
        add_pair(4, s1, s2)

for a, b in v6_valid_pairs:
    add_pair(6, a, b)
v6_partner = "2001:db8::/32"
for s in v6_invalid_inputs:
    add_pair(6, s, v6_partner)
    add_pair(6, v6_partner, s)
for s1 in v6_invalid_inputs[:6]:
    for s2 in v6_invalid_inputs[6:10]:
        add_pair(6, s1, s2)

for a, b in random_v4_pairs:
    add_pair(4, a, b)
for a, b in random_v6_pairs:
    add_pair(6, a, b)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-cidr-overlap-"))


def render(case_slice):
    lines = [
        "(anl 1 (module cidroverlaptest)",
        f'  (import "{ROOT}/lib/std/net.anl" (only cidr_v4_overlap_or cidr_v6_overlap_or))',
        f'  (import "{ROOT}/lib/std/io.anl" (only println_bool))',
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

chunk_size = 20
chunks = [cases[i:i + chunk_size] for i in range(0, len(cases), chunk_size)]

interp_out = bytearray()
for idx, chunk in enumerate(chunks):
    csrc = tmp / f"cidr_overlap_chunk_{idx}.anl"
    csrc.write_text(render(chunk))
    chunk_expected = case_expected(chunk)
    ri = subprocess.run([str(ANLANG), "run", str(csrc)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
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

all_src = tmp / "cidr_overlap_all.anl"
all_src.write_text(render(cases))
exe = tmp / "cidr_overlap_bin"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
if rb.returncode != 0:
    print("build rc:", rb.returncode)
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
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

print("cidr overlap smoke ok")
