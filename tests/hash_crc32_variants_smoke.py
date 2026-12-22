#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

MASK32 = 0xFFFFFFFF
POLY_POSIX = 0x04C11DB7
POLY_XFER = 0x000000AF
POLY_JAMCRC_REFLECTED = 0xEDB88320


def ref_crc32_msb(data, poly, init, xorout):
    crc = init
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            if crc & 0x80000000:
                crc = ((crc << 1) & MASK32) ^ poly
            else:
                crc = (crc << 1) & MASK32
    return crc ^ xorout


def ref_crc32_lsb(data, poly, init, xorout):
    crc = init
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ poly
            else:
                crc >>= 1
    return (crc ^ xorout) & MASK32


def ref_crc32_jamcrc(data):
    return ref_crc32_lsb(data, POLY_JAMCRC_REFLECTED, MASK32, 0)


def ref_crc32_posix(data):
    return ref_crc32_msb(data, POLY_POSIX, 0, MASK32)


def ref_crc32_xfer(data):
    return ref_crc32_msb(data, POLY_XFER, 0, 0)


# Cross-check the independent bitwise reference against known standards.
assert ref_crc32_jamcrc(b"") == 0xFFFFFFFF
assert ref_crc32_jamcrc(b"123456789") == 0x340BC6D9
assert ref_crc32_jamcrc(b"a") == 0x174841BC
assert ref_crc32_jamcrc(b"abc") == 0xCADBBE3D
assert ref_crc32_jamcrc(b"hello") == 0xC9EF5979
assert ref_crc32_jamcrc(b"\x00\xff\x80") == 0x7E2258BF
assert ref_crc32_posix(b"") == 0xFFFFFFFF
assert ref_crc32_posix(b"123456789") == 0x765E7680
assert ref_crc32_posix(b"a") == 0x579B24DF
assert ref_crc32_posix(b"abc") == 0xD3E8C673
assert ref_crc32_posix(b"hello") == 0x5E21DEA1
assert ref_crc32_posix(b"\x00\xff\x80") == 0xD84C3BD8
assert ref_crc32_xfer(b"") == 0
assert ref_crc32_xfer(b"123456789") == 0xBD0BE338
assert ref_crc32_xfer(b"a") == 0x3E8F
assert ref_crc32_xfer(b"abc") == 0x3EB041D1
assert ref_crc32_xfer(b"hello") == 0x0AC67989
assert ref_crc32_xfer(b"\x00\xff\x80") == 0x00653280

cases = [
    b"",
    b"123456789",
    b"a",
    b"abc",
    b"hello",
    b"\x00\xff\x80",
    bytes(range(256)),
    bytes(range(255, -1, -1)),
]

rng = random.Random(20261220)
random_count = 48
for _ in range(random_count):
    n = rng.randrange(0, 65)
    cases.append(bytes(rng.randrange(256) for _ in range(n)))

FUNCS = [
    ("crc32_jamcrc", ref_crc32_jamcrc),
    ("crc32_posix", ref_crc32_posix),
    ("crc32_xfer", ref_crc32_xfer),
]


def expected_lines(indices, funcs):
    return b"".join(
        f"{ref(cases[idx])}\n".encode()
        for idx in indices
        for _, ref in funcs
    )


tmp = Path(tempfile.mkdtemp(prefix="anlcrc32-"))
paths = []
for idx, c in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(c)
    paths.append(path)


def make_source(name, indices, funcs):
    names = " ".join(fn for fn, _ in funcs)
    body = []
    for idx in indices:
        body.append(f'    (let s{idx} (call read_file "{paths[idx]}"))')
        for fn, _ in funcs:
            body.append(f'    (call println_u64 (cast wrap u64 (call {fn} s{idx})))')
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only {names}))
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
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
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


expected = expected_lines(range(len(cases)), FUNCS)
all_indices = list(range(len(cases)))
# Bound interpreter work on slow CI runners: keep a representative subset
# within a processed-byte budget; the native run below still verifies every
# case and every function against the Python reference.
INTERP_BYTE_BUDGET = 900
interp_indices = []
spent = 0
for idx, data in enumerate(cases):
    cost = len(data) * len(FUNCS)
    if interp_indices and spent + cost > INTERP_BYTE_BUDGET:
        continue
    interp_indices.append(idx)
    spent += cost
assert interp_indices
interp_expected = expected_lines(interp_indices, FUNCS)

interp_out = run_interp(
    make_source("crc32variants", interp_indices, FUNCS),
    interp_expected,
    "subset",
)

all_src = make_source("crc32variantsall", all_indices, FUNCS)
exe = tmp / "crc32cornersbin"
rb = subprocess.run([str(CLI), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
if rb.returncode:
    print("build rc:", rb.returncode)
    print("build stderr:", rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
if rn.returncode or rn.stdout != expected:
    print("native rc:", rn.returncode, "stderr:", rn.stderr.decode(errors="replace"))
    print("native tail:", rn.stdout[-100:])
    sys.exit(1)
if interp_out != interp_expected:
    print("interpreter combined output mismatch")
    sys.exit(1)
print("hash crc32 variants smoke ok")
