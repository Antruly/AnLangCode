#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

M64 = 0xFFFFFFFFFFFFFFFF
P1 = 0x9E3779B185EBCA87
P2 = 0xC2B2AE3D27D4EB4F
P3 = 0x165667B19E3779F9
P4 = 0x85EBCA77C2B2AE63
P5 = 0x27D4EB2F165667C5


def rotl64(x, r):
    x &= M64
    return ((x << r) | (x >> (64 - r))) & M64


def round64(acc, lane):
    acc = (acc + lane * P2) & M64
    acc = rotl64(acc, 31)
    return (acc * P1) & M64


def merge_round64(acc, lane):
    acc ^= round64(0, lane)
    return (acc * P1 + P4) & M64


def ref_xxhash64(data, seed):
    seed &= M64
    n = len(data)
    i = 0
    if n >= 32:
        v1 = (seed + P1 + P2) & M64
        v2 = (seed + P2) & M64
        v3 = seed
        v4 = (seed - P1) & M64
        while i + 32 <= n:
            v1 = round64(v1, int.from_bytes(data[i:i + 8], "little"))
            v2 = round64(v2, int.from_bytes(data[i + 8:i + 16], "little"))
            v3 = round64(v3, int.from_bytes(data[i + 16:i + 24], "little"))
            v4 = round64(v4, int.from_bytes(data[i + 24:i + 32], "little"))
            i += 32
        h = (rotl64(v1, 1) + rotl64(v2, 7) + rotl64(v3, 12) + rotl64(v4, 18)) & M64
        h = merge_round64(h, v1)
        h = merge_round64(h, v2)
        h = merge_round64(h, v3)
        h = merge_round64(h, v4)
    else:
        h = (seed + P5) & M64
    h = (h + n) & M64
    while i + 8 <= n:
        k1 = round64(0, int.from_bytes(data[i:i + 8], "little"))
        h ^= k1
        h = (rotl64(h, 27) * P1 + P4) & M64
        i += 8
    if i + 4 <= n:
        h ^= (int.from_bytes(data[i:i + 4], "little") * P1) & M64
        h = (rotl64(h, 23) * P2 + P3) & M64
        i += 4
    while i < n:
        h ^= (data[i] * P5) & M64
        h = (rotl64(h, 11) * P1) & M64
        i += 1
    h ^= h >> 33
    h = (h * P2) & M64
    h ^= h >> 29
    h = (h * P3) & M64
    h ^= h >> 32
    return h & M64


# Cross-check the independent reference against known vectors.
assert ref_xxhash64(b"", 0) == 0xEF46DB3751D8E999
assert ref_xxhash64(b"a", 0) == 0xD24EC4F1A98C6E5B
assert ref_xxhash64(b"abc", 0) == 0x44BC2CF5AD770999
assert ref_xxhash64(b"hello", 0) == 0x26C7827D889F6DA3
assert ref_xxhash64(b"", 1) == 0xD5AFBA1336A3BE4B
assert ref_xxhash64(b"Nobody inspects the spammish repetition", 0) == 0xFBCEA83C8A378BF1

rng = random.Random(20261220)

cases = []
# Known vectors.
cases.extend([
    (b"", 0),
    (b"a", 0),
    (b"abc", 0),
    (b"hello", 0),
    (b"", 1),
    (b"Nobody inspects the spammish repetition", 0),
])

# Empty string and lengths 1..40 covering 32-byte step boundaries and
# 4-byte tail boundaries (4/8/12/28/36/37).
for n in range(0, 41):
    data = bytes(rng.randrange(256) for _ in range(n))
    cases.append((data, 0))
for n in (4, 8, 12, 28, 36, 37):
    data = bytes(((k * 37 + 11) & 0xFF) for k in range(n))
    cases.append((data, 0x0123456789ABCDEF))

# Fixed byte patterns across boundary lengths.
pattern_lengths = [0, 1, 4, 7, 8, 12, 28, 31, 32, 33, 36, 37, 64, 100]
for n in pattern_lengths:
    patterns = [
        b"\x00" * n,
        b"\xff" * n,
        bytes(k & 0xFF for k in range(n)),
    ]
    for pat in patterns:
        cases.append((pat, 0))
        cases.append((pat, 0xFFFFFFFFFFFFFFFF))

# At least 120 random cases from the fixed seed, mixing seed 0 and
# arbitrary 64-bit seeds.
for idx in range(140):
    length = rng.randrange(0, 257)
    data = bytes(rng.randrange(256) for _ in range(length))
    if idx % 3 == 0:
        seed = 0
    elif idx % 3 == 1:
        seed = rng.randrange(0, 1 << 64)
    else:
        seed = rng.choice([1, 0x9747B28C, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF])
    cases.append((data, seed))

tmp = Path(tempfile.mkdtemp(prefix="anlxxhash64-"))
paths = []
for idx, (data, _seed) in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(data)
    paths.append(path)


def expected_lines(indices):
    return b"".join(
        f"{ref_xxhash64(cases[idx][0], cases[idx][1]):016x}\n".encode()
        for idx in indices
    )


def make_source(name, indices):
    indices = list(indices)
    body = [f'    (let s (call read_file "{paths[indices[0]]}"))']
    for idx in indices:
        _data, seed = cases[idx]
        if idx != indices[0]:
            body.append(f'    (set s (call read_file "{paths[idx]}"))')
        body.append(
            f'    (call println_string (call hex_padded '
            f'(cast wrap u64 (call xxhash64 s (const u64 {seed}))) (const u64 16)))'
        )
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only xxhash64))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/fmt.anl" (only hex_padded))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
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
        make_source(f"xxhash64chunk{chunk_idx}", chunk),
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
    all_src = make_source(f"xxhash64native{chunk_idx}", chunk)
    exe = tmp / f"xxhash64bin{chunk_idx}"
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
print("xxhash64 smoke ok")
