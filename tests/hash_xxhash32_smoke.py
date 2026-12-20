#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

M32 = 0xFFFFFFFF
P1 = 0x9E3779B1
P2 = 0x85EBCA77
P3 = 0xC2B2AE3D
P4 = 0x27D4EB2F
P5 = 0x165667B1


def rotl32(x, r):
    x &= M32
    return ((x << r) | (x >> (32 - r))) & M32


def ref_xxhash32(data, seed):
    seed &= M32
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + P1 + P2) & M32
        v2 = (seed + P2) & M32
        v3 = seed
        v4 = (seed - P1) & M32
        while i + 16 <= n:
            lane = int.from_bytes(data[i:i + 4], "little")
            v1 = (rotl32((v1 + lane * P2) & M32, 13) * P1) & M32
            lane = int.from_bytes(data[i + 4:i + 8], "little")
            v2 = (rotl32((v2 + lane * P2) & M32, 13) * P1) & M32
            lane = int.from_bytes(data[i + 8:i + 12], "little")
            v3 = (rotl32((v3 + lane * P2) & M32, 13) * P1) & M32
            lane = int.from_bytes(data[i + 12:i + 16], "little")
            v4 = (rotl32((v4 + lane * P2) & M32, 13) * P1) & M32
            i += 16
        h = (rotl32(v1, 1) + rotl32(v2, 7) + rotl32(v3, 12) + rotl32(v4, 18)) & M32
    else:
        h = (seed + P5) & M32
    h = (h + n) & M32
    while i + 4 <= n:
        lane = int.from_bytes(data[i:i + 4], "little")
        h = (h + lane * P3) & M32
        h = rotl32(h, 17)
        h = (h * P4) & M32
        i += 4
    while i < n:
        h = (h + data[i] * P5) & M32
        h = rotl32(h, 11)
        h = (h * P1) & M32
        i += 1
    h ^= h >> 15
    h = (h * P2) & M32
    h ^= h >> 13
    h = (h * P3) & M32
    h ^= h >> 16
    return h & M32


# Cross-check the independent reference against known vectors.
assert ref_xxhash32(b"", 0) == 0x02CC5D05
assert ref_xxhash32(b"", 1) == 0x0B2CB792
assert ref_xxhash32(b"a", 0) == 0x550D7456
assert ref_xxhash32(b"abc", 0) == 0x32D153FF
assert ref_xxhash32(b"hello", 0) == 0xFB0077F9
assert ref_xxhash32(b"hello", 1) == 0xFCFFFBA9
assert ref_xxhash32(b"The quick brown fox jumps over the lazy dog", 0) == 0xE85EA4DE
assert ref_xxhash32(b"\x00\xff\xfe\xfd", 0) == 0x055A0D77
assert ref_xxhash32(bytes(range(16)), 0) == 0xB72837F4
assert ref_xxhash32(b"0123456789abcdef", 0) == 0xC2C45B69
assert ref_xxhash32(b"0123456789abcdefX", 0) == 0x658E4F53
assert ref_xxhash32(b"0123456789abcdefghij", 0x9747B28C) == 0xDEF8D25F
assert ref_xxhash32(b"\xff" * 64, 0xFFFFFFFF) == 0x084B2F39
assert ref_xxhash32(b"\x00" * 64, 0) == 0x56328790

SEEDS = [0, 1, 0x9747B28C, 0xFFFFFFFF]
rng = random.Random(20261221)

cases = []
fixed = [
    b"",
    b"a",
    b"abc",
    b"hello",
    b"The quick brown fox jumps over the lazy dog",
    b"\x00\xff\xfe\xfd",
    bytes(range(16)),
    b"0123456789abcdef",
    b"0123456789abcdefX",
    b"0123456789abcdefghij",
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

for _ in range(40):
    length = rng.randrange(0, 401)
    data = bytes(rng.randrange(256) for _ in range(length))
    seed = rng.randrange(0, 1 << 32)
    cases.append((data, seed))

tmp = Path(tempfile.mkdtemp(prefix="anlxxhash32-"))
paths = []
for idx, (data, _seed) in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(data)
    paths.append(path)


def expected_lines(indices):
    return b"".join(
        f"{ref_xxhash32(cases[idx][0], cases[idx][1])}\n".encode()
        for idx in indices
    )


def make_source(name, indices):
    indices = list(indices)
    body = [f'    (let s (call read_file "{paths[indices[0]]}"))']
    for idx in indices:
        _data, seed = cases[idx]
        if idx != indices[0]:
            body.append(f'    (set s (call read_file "{paths[idx]}"))')
        body.append(f'    (call println_u64 (cast wrap u64 (call xxhash32 s (const u32 {seed}))))')
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only xxhash32))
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
        make_source(f"xxhash32chunk{chunk_idx}", chunk),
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
    all_src = make_source(f"xxhash32native{chunk_idx}", chunk)
    exe = tmp / f"xxhash32bin{chunk_idx}"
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
print("xxhash32 smoke ok")
