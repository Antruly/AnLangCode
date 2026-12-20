#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

M64 = 0xFFFFFFFFFFFFFFFF


def rotl64(x, r):
    x &= M64
    return ((x << r) | (x >> (64 - r))) & M64


def sipround(v0, v1, v2, v3):
    v0 = (v0 + v1) & M64
    v1 = rotl64(v1, 13)
    v1 ^= v0
    v0 = rotl64(v0, 32)
    v2 = (v2 + v3) & M64
    v3 = rotl64(v3, 16)
    v3 ^= v2
    v0 = (v0 + v3) & M64
    v3 = rotl64(v3, 21)
    v3 ^= v0
    v2 = (v2 + v1) & M64
    v1 = rotl64(v1, 17)
    v1 ^= v2
    v2 = rotl64(v2, 32)
    return v0, v1, v2, v3


def ref_siphash24(data, k0, k1):
    k0 &= M64
    k1 &= M64
    v0 = (k0 ^ 0x736F6D6570736575) & M64
    v1 = (k1 ^ 0x646F72616E646F6D) & M64
    v2 = (k0 ^ 0x6C7967656E657261) & M64
    v3 = (k1 ^ 0x7465646279746573) & M64
    n = len(data)
    i = 0
    while i + 8 <= n:
        m = int.from_bytes(data[i:i + 8], "little")
        v3 ^= m
        for _ in range(2):
            v0, v1, v2, v3 = sipround(v0, v1, v2, v3)
        v0 ^= m
        i += 8
    b = (n & 0xFF) << 56
    for j, byte in enumerate(data[i:]):
        b |= byte << (8 * j)
    v3 ^= b
    for _ in range(2):
        v0, v1, v2, v3 = sipround(v0, v1, v2, v3)
    v0 ^= b
    v2 ^= 255
    for _ in range(4):
        v0, v1, v2, v3 = sipround(v0, v1, v2, v3)
    return (v0 ^ v1 ^ v2 ^ v3) & M64


# Self-check the independent reference against known SipHash-2-4 vectors.
VEC_K0 = 0x0706050403020100
VEC_K1 = 0x0F0E0D0C0B0A0908
assert ref_siphash24(bytes(range(0)), VEC_K0, VEC_K1) == 0x726FDB47DD0E0E31
assert ref_siphash24(bytes(range(1)), VEC_K0, VEC_K1) == 0x74F839C593DC67FD
assert ref_siphash24(bytes(range(2)), VEC_K0, VEC_K1) == 0x0D6C8009D9A94F5A
assert ref_siphash24(bytes(range(15)), VEC_K0, VEC_K1) == 0xA129CA6149BE45E5
assert ref_siphash24(bytes(range(16)), VEC_K0, VEC_K1) == 0x3F2ACC7F57C29BDB
assert ref_siphash24(bytes(range(31)), VEC_K0, VEC_K1) == 0x32D892FAD841C342
assert ref_siphash24(bytes(range(63)), VEC_K0, VEC_K1) == 0x958A324CEB064572
assert ref_siphash24(b"", 0, 0) == 0x1E924B9D737700D7
assert ref_siphash24(b"hello", 0, 0) == 0x8CC15D5DB2F752B9
assert ref_siphash24(b"hello", 1, 2) == 0x290A1607EB437896
assert ref_siphash24(
    b"0123456789abcdef", 0x1122334455667788, 0x99AABBCCDDEEFF00
) == 0x86587F8F3688117A

rng = random.Random(20261222)
cases = []

# Official reference key, lengths 0..63 with bytes(range(n)).
for n in range(0, 64):
    cases.append((bytes(range(n)), VEC_K0, VEC_K1))

# Fixed messages and keys.
for data in [b"", b"hello", b"\x00" * 8, b"\xff" * 8, bytes(range(16)),
             b"a", b"abc", b"0123456789abcdef"]:
    cases.append((data, 0, 0))
    cases.append((data, 1, 2))
    cases.append((data, VEC_K0, VEC_K1))
    cases.append((data, 0x1122334455667788, 0x99AABBCCDDEEFF00))

for length in [64, 72, 128, 300]:
    data = bytes((i * 37 + 11) & 0xFF for i in range(length))
    cases.append((data, VEC_K0, VEC_K1))
    cases.append((data, 0, 0))

# Seeded random cases: varying lengths and keys.
for _ in range(32):
    length = rng.randrange(0, 201)
    data = bytes(rng.randrange(256) for _ in range(length))
    k0 = rng.randrange(0, 1 << 64)
    k1 = rng.randrange(0, 1 << 64)
    cases.append((data, k0, k1))

tmp = Path(tempfile.mkdtemp(prefix="anlsiphash24-"))
paths = []
for idx, (data, _k0, _k1) in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(data)
    paths.append(path)


def expected_lines(indices):
    return b"".join(
        f"{ref_siphash24(cases[idx][0], cases[idx][1], cases[idx][2])}\n".encode()
        for idx in indices
    )


def make_source(name, indices):
    indices = list(indices)
    body = [f'    (let s (call read_file "{paths[indices[0]]}"))']
    for idx in indices:
        _data, k0, k1 = cases[idx]
        if idx != indices[0]:
            body.append(f'    (set s (call read_file "{paths[idx]}"))')
        body.append(
            "    (call println_u64 (cast wrap u64 "
            f"(call siphash24 s (const u64 {k0}) (const u64 {k1}))))"
        )
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only siphash24))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(body)}
    (return (const u32 0))))
'''
    src = tmp / f"{name}.anl"
    src.write_text(source)
    return src


def run_interp(src, expected, label):
    t0 = time.monotonic()
    ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    elapsed = time.monotonic() - t0
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if elapsed >= 20.0:
        print(f"interpreter too slow ({label}): {elapsed:.3f}s")
        sys.exit(1)
    if ri.returncode or out != expected:
        print("interp", label, "rc:", ri.returncode, "elapsed:", f"{elapsed:.3f}s")
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        print("expected tail:", expected[-100:])
        print("interp tail:", out[-100:])
        sys.exit(1)
    return out


# Interpreter runs are split so each process stays below the step limit.
chunks = []
cur = []
cur_bytes = 0
for idx in range(len(cases)):
    size = len(cases[idx][0])
    if cur and (len(cur) >= 12 or cur_bytes + size > 600):
        chunks.append(cur)
        cur = []
        cur_bytes = 0
    cur.append(idx)
    cur_bytes += size
if cur:
    chunks.append(cur)

interp_out = b""
for chunk_idx, chunk in enumerate(chunks):
    interp_out += run_interp(
        make_source(f"siphash24chunk{chunk_idx}", chunk),
        expected_lines(chunk),
        f"chunk{chunk_idx}",
    )
expected = expected_lines(range(len(cases)))
if interp_out != expected:
    print("interpreter combined output mismatch")
    sys.exit(1)

native_out = b""
native_chunk_size = 50
for chunk_idx in range(0, len(cases), native_chunk_size):
    chunk = list(range(chunk_idx, min(chunk_idx + native_chunk_size, len(cases))))
    all_src = make_source(f"siphash24native{chunk_idx}", chunk)
    exe = tmp / f"siphash24bin{chunk_idx}"
    rb = subprocess.run([str(CLI), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if rb.returncode:
        print("build rc:", rb.returncode, "chunk:", chunk_idx)
        print("build stderr:", rb.stderr.decode(errors="replace"))
        sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    chunk_expected = expected_lines(chunk)
    if rn.returncode or rn.stdout != chunk_expected:
        print("native rc:", rn.returncode, "chunk:", chunk_idx, "stderr:", rn.stderr.decode(errors="replace"))
        print("native tail:", rn.stdout[-100:])
        sys.exit(1)
    native_out += rn.stdout
if native_out != expected:
    print("native combined output mismatch")
    sys.exit(1)
print("siphash24 smoke ok")
