#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"


def rotl32(x, r):
    return ((x << r) | (x >> (32 - r))) & 0xFFFFFFFF


def ref_murmur3_32(data, seed):
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    h = seed & 0xFFFFFFFF
    n = len(data)
    nblocks = n // 4
    for i in range(nblocks):
        k = int.from_bytes(data[i * 4:i * 4 + 4], "little")
        k = (k * c1) & 0xFFFFFFFF
        k = rotl32(k, 15)
        k = (k * c2) & 0xFFFFFFFF
        h ^= k
        h = rotl32(h, 13)
        h = (h * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[nblocks * 4:]
    if tail:
        k = 0
        for idx, byte in enumerate(tail):
            k |= byte << (8 * idx)
        k = (k * c1) & 0xFFFFFFFF
        k = rotl32(k, 15)
        k = (k * c2) & 0xFFFFFFFF
        h ^= k
    h ^= n & 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & 0xFFFFFFFF
    h ^= h >> 16
    return h & 0xFFFFFFFF


# Cross-check the independent reference against known vectors.
assert ref_murmur3_32(b"", 0) == 0x00000000
assert ref_murmur3_32(b"a", 0) == 0x3C2569B2
assert ref_murmur3_32(b"abc", 0) == 0xB3DD93FA
assert ref_murmur3_32(b"hello", 0) == 0x248BFA47
assert ref_murmur3_32(b"hello", 1) == 0xBB4ABCAD
assert ref_murmur3_32(b"hello", 0xFFFFFFFF) == 0x237B85CB
assert ref_murmur3_32(b"The quick brown fox jumps over the lazy dog", 0) == 0x2E4FF723
assert ref_murmur3_32(b"The quick brown fox jumps over the lazy dog", 0x9747B28C) == 0x2FA826CD
assert ref_murmur3_32(b"\xff\xfe\xfd", 0) == 0xD2BEF2DC

SEEDS = [0, 1, 0x9747B28C, 0xFFFFFFFF]
rng = random.Random(20261220)

cases = []
fixed = [
    b"",
    b"a",
    b"abc",
    b"hello",
    b"The quick brown fox jumps over the lazy dog",
    b"\xff\xfe\xfd",
    b"\x00\xff\xfe\xfd",
    b"\x00" * 64,
    b"\xff" * 64,
]
for data in fixed:
    for seed in SEEDS:
        cases.append((data, seed))

for n in range(0, 301):
    data = bytes(rng.randrange(256) for _ in range(n))
    seed = SEEDS[n % len(SEEDS)]
    cases.append((data, seed))

for n in range(30):
    length = rng.randrange(0, 401)
    data = bytes(rng.randrange(256) for _ in range(length))
    seed = rng.randrange(0, 1 << 32)
    cases.append((data, seed))

tmp = Path(tempfile.mkdtemp(prefix="anlmurmur3-"))
paths = []
for idx, (data, _seed) in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(data)
    paths.append(path)


def expected_lines(indices):
    return b"".join(
        f"{ref_murmur3_32(cases[idx][0], cases[idx][1])}\n".encode()
        for idx in indices
    )


def make_source(name, indices):
    indices = list(indices)
    body = [f'    (let s (call read_file "{paths[indices[0]]}"))']
    for idx in indices:
        _data, seed = cases[idx]
        if idx != indices[0]:
            body.append(f'    (set s (call read_file "{paths[idx]}"))')
        body.append(f'    (call println_u64 (cast wrap u64 (call murmur3_32 s (const u32 {seed}))))')
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only murmur3_32))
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
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    elapsed = time.monotonic() - t0
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    if elapsed >= 10.0:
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
    if cur and (len(cur) >= 30 or cur_bytes + size > 3000):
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
        make_source(f"murmur3chunk{chunk_idx}", chunk),
        expected_lines(chunk),
        f"chunk{chunk_idx}",
    )
expected = expected_lines(range(len(cases)))
if interp_out != expected:
    print("interpreter combined output mismatch")
    sys.exit(1)

native_out = b""
native_chunk_size = 60
for chunk_idx in range(0, len(cases), native_chunk_size):
    chunk = list(range(chunk_idx, min(chunk_idx + native_chunk_size, len(cases))))
    all_src = make_source(f"murmur3native{chunk_idx}", chunk)
    exe = tmp / f"murmur3bin{chunk_idx}"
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
print("murmur3 smoke ok")
