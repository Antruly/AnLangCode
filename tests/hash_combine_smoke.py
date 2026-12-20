#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

MASK32 = 0xFFFFFFFF


def u32(value):
    return value & MASK32


def adler_ref(data):
    return u32(zlib.adler32(data))


def crc_ref(data):
    return u32(zlib.crc32(data))


def crc32_combine_poly_ref(crc1, crc2, len2):
    # Independent GF(2) reference for lengths beyond practical data generation.
    if len2 == 0:
        return u32(crc1)
    poly = 0xEDB88320

    def step(v):
        if v & 1:
            return ((v >> 1) ^ poly) & MASK32
        return v >> 1

    def mul(a, b):
        res = 0
        cur = a
        mask = 0x80000000
        for _ in range(32):
            if b & mask:
                res ^= cur
            mask >>= 1
            cur = step(cur)
        return res & MASK32

    base = 0x80000000
    for _ in range(8):
        base = step(base)
    acc = 0x80000000
    e = len2
    while e:
        if e & 1:
            acc = mul(acc, base)
        e >>= 1
        if e:
            base = mul(base, base)
    return u32(mul(crc1, acc) ^ crc2)


cases = []


def add_adler(a1, a2, len2, expected):
    cases.append(("adler32_combine", (a1, a2, len2), expected))


def add_crc(crc1, crc2, len2, expected):
    cases.append(("crc32_combine", (crc1, crc2, len2), expected))


def add_adler_split(a, b):
    add_adler(adler_ref(a), adler_ref(b), len(b), adler_ref(a + b))


def add_crc_split(a, b):
    add_crc(crc_ref(a), crc_ref(b), len(b), crc_ref(a + b))


# Adler-32 fixed cases.
add_adler(1, 1, 0, 1)
add_adler_split(b"", b"abc")
add_adler_split(b"hello ", b"world")

# CRC-32 fixed cases, including len2 == 0 ignoring crc2.
crc_123 = crc_ref(b"123456789")
add_crc(crc_123, crc_ref(b""), 0, crc_123)
add_crc(crc_123, 0xDEADBEEF, 0, crc_123)
add_crc_split(b"", b"123456789")
add_crc_split(b"hello ", b"world")

# Adler-32 randomized segmentation cases.
rng = random.Random(20261221)
for _ in range(160):
    a = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 61)))
    b = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 61)))
    add_adler_split(a, b)

# Long second segment for Adler-32.
long_b = bytes(rng.randrange(256) for _ in range(4200))
add_adler_split(b"adler-prefix", long_b)

# CRC-32 randomized segmentation cases.
rng = random.Random(20261222)
for _ in range(160):
    a = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 81)))
    b = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 81)))
    add_crc_split(a, b)

# CRC-32 special second lengths: 0, 1, 65536, and 100000.
data_rng = random.Random(20261223)
add_crc_split(b"zero-length-prefix", b"")
add_crc_split(b"one-byte-prefix", b"Z")
big_b_65536 = bytes(data_rng.randrange(256) for _ in range(65536))
add_crc_split(b"65536-prefix", big_b_65536)
big_b_100000 = bytes(data_rng.randrange(256) for _ in range(100000))
add_crc_split(b"100000-prefix", big_b_100000)

# CRC-32 combine with u64 lengths above 2^32 (checked with the independent
# polynomial reference, which is cross-checked against zlib above).
for c1, c2, n in [
    (0x12345678, 0x9ABCDEF0, 0x100000007),
    (crc_ref(b"large-len-prefix"), crc_ref(b"large-len-suffix"), 0xFFFFFFFFFFFFFFFF),
]:
    add_crc(c1, c2, n, crc32_combine_poly_ref(c1, c2, n))

# The independent large-length reference must agree with zlib on real data.
probe_a = b"reference-probe-alpha"
probe_b = bytes(data_rng.randrange(256) for _ in range(257))
assert crc32_combine_poly_ref(crc_ref(probe_a), crc_ref(probe_b), len(probe_b)) == crc_ref(probe_a + probe_b)


def expr_for(case):
    fn, args, _ = case
    a1, a2, len2 = args
    return (
        f"    (call println_u32 (call {fn} "
        f"(const u32 {a1}) (const u32 {a2}) (const u64 {len2})))"
    )


def source_for(name, subset):
    body = "\n".join(expr_for(c) for c in subset)
    return f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only adler32_combine crc32_combine))
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
  (fn main (params) (ret u32) (effects io alloc)
{body}
    (return (const u32 0))))
'''


def expected_for(subset):
    return b"".join(f"{c[2]}\n".encode() for c in subset)


def first_diff(got, expected):
    limit = min(len(got), len(expected))
    for i in range(limit):
        if got[i] != expected[i]:
            return i
    if len(got) != len(expected):
        return limit
    return -1


tmp = Path(tempfile.mkdtemp(prefix="anlhashcombine-"))
chunk_size = 32

expected_out = expected_for(cases)
interp_out = bytearray()
for chunk_idx in range(0, len(cases), chunk_size):
    subset = cases[chunk_idx:chunk_idx + chunk_size]
    src = tmp / f"combine_{chunk_idx}.anl"
    src.write_text(source_for(f"hashcombine{chunk_idx}", subset))
    exp = expected_for(subset)
    t0 = time.monotonic()
    ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    elapsed = time.monotonic() - t0
    out = ri.stdout
    if out == exp + b"0\n":
        out = exp
    if ri.returncode or out != exp:
        print(f"interp chunk {chunk_idx} rc:", ri.returncode, "elapsed:", f"{elapsed:.3f}s")
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        pos = first_diff(out, exp)
        print("first diff at byte", pos)
        print("expected:", exp[max(0, pos - 40):pos + 80])
        print("got:", out[max(0, pos - 40):pos + 80])
        sys.exit(1)
    interp_out.extend(out)

if bytes(interp_out) != expected_out:
    pos = first_diff(bytes(interp_out), expected_out)
    print("interpreter combined output mismatch at byte", pos)
    print("expected:", expected_out[max(0, pos - 40):pos + 80])
    print("got:", bytes(interp_out)[max(0, pos - 40):pos + 80])
    sys.exit(1)

all_src = tmp / "combine_all.anl"
all_src.write_text(source_for("hashcombineall", cases))
exe = tmp / "combinebin"
rb = subprocess.run([str(CLI), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
if rb.returncode:
    print("build rc:", rb.returncode)
    print("build stderr:", rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
if rn.returncode or rn.stdout != expected_out:
    pos = first_diff(rn.stdout, expected_out)
    print("native rc:", rn.returncode, "stderr:", rn.stderr.decode(errors="replace"))
    print("first diff at byte", pos)
    print("expected:", expected_out[max(0, pos - 40):pos + 80])
    print("got:", rn.stdout[max(0, pos - 40):pos + 80])
    sys.exit(1)
if bytes(interp_out) != rn.stdout:
    pos = first_diff(bytes(interp_out), rn.stdout)
    print("interp/native mismatch at byte", pos)
    sys.exit(1)
print("hash combine smoke ok")
