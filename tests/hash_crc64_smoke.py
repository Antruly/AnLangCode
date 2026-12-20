#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

MASK64 = 0xFFFFFFFFFFFFFFFF
XZ_POLY_REFLECTED = 0xC96C5795D7870F42
ECMA_POLY = 0x42F0E1EBA9EA3693


def ref_crc64_xz(data):
    crc = MASK64
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ XZ_POLY_REFLECTED
            else:
                crc >>= 1
    return crc ^ MASK64


def ref_crc64_ecma(data):
    crc = 0
    for byte in data:
        crc ^= byte << 56
        for _ in range(8):
            if crc & (1 << 63):
                crc = ((crc << 1) & MASK64) ^ ECMA_POLY
            else:
                crc = (crc << 1) & MASK64
    return crc


# Cross-check the independent bitwise reference against known standards.
assert ref_crc64_xz(b"") == 0
assert ref_crc64_xz(b"123456789") == 0x995DC9BBDF1939FA
assert ref_crc64_ecma(b"") == 0
assert ref_crc64_ecma(b"123456789") == 0x6C40DF5F0B497347

cases = [
    b"",
    b"a",
    b"abc",
    b"123456789",
    b"The quick brown fox jumps over the lazy dog",
    b"\x00" * 64,
    b"\xff" * 64,
]

rng = random.Random(20261220)
lengths = [0, 1, 2, 3, 4, 5, 7, 8, 15, 16, 31, 32, 63, 64,
           100, 127, 128, 199, 255, 256, 299, 300]
for n in lengths:
    data = bytes(rng.randrange(256) for _ in range(n))
    if n >= 1:
        data = b"\x00" + data[1:]
    if n >= 2:
        data = data[:1] + b"\xff" + data[2:]
    cases.append(data)

big = bytes(rng.randrange(256) for _ in range(10240))
big = b"\x00\xff" + big[2:]
cases.append(big)

FUNCS = [("crc64_xz", ref_crc64_xz), ("crc64_ecma", ref_crc64_ecma)]


def expected_lines(indices, funcs):
    return b"".join(
        f"{ref(cases[idx])}\n".encode()
        for idx in indices
        for _, ref in funcs
    )


tmp = Path(tempfile.mkdtemp(prefix="anlcrc64-"))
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
            body.append(f'    (call println_u64 (call {fn} s{idx}))')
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
small_indices = list(range(len(cases) - 1))
big_index = len(cases) - 1

# Interpreter runs are split so each process stays below the step limit while
# every case and both functions are verified.
interp_out = run_interp(
    make_source("crc64small", small_indices, FUNCS),
    expected_lines(small_indices, FUNCS),
    "small",
)
for fn, ref in FUNCS:
    exp_line = f"{ref(cases[big_index])}\n".encode()
    interp_out += run_interp(
        make_source(f"crc64big_{fn}", [big_index], [(fn, ref)]),
        exp_line,
        f"big_{fn}",
    )
if interp_out != expected:
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = make_source("crc64all", range(len(cases)), FUNCS)
exe = tmp / "crc64bin"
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
print("hash crc64 smoke ok")
