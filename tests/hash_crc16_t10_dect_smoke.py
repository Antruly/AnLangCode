#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"


def ref_crc16_msb(data, poly, init, xorout):
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return (crc ^ xorout) & 0xFFFF


def ref_crc16_t10dif(data):
    return ref_crc16_msb(data, 0x8BB7, 0x0000, 0x0000)


def ref_crc16_dect_r(data):
    return ref_crc16_msb(data, 0x0589, 0x0000, 0x0001)


def ref_crc16_dect_x(data):
    return ref_crc16_msb(data, 0x0589, 0x0000, 0x0000)


assert ref_crc16_t10dif(b"") == 0x0000
assert ref_crc16_t10dif(b"a") == 0xFAAE
assert ref_crc16_t10dif(b"abc") == 0x443B
assert ref_crc16_t10dif(b"123456789") == 0xD0DB
assert ref_crc16_t10dif(b"hello") == 0xE982
assert ref_crc16_t10dif(b"AnLang") == 0xF8EE
assert ref_crc16_t10dif(b"The quick brown fox jumps over the lazy dog") == 0x5B27
assert ref_crc16_t10dif(bytes(range(256))) == 0x563B
assert ref_crc16_t10dif(bytes([0xFF] * 32)) == 0xA293
assert ref_crc16_t10dif(bytes(range(32))) == 0x0224

assert ref_crc16_dect_r(b"") == 0x0001
assert ref_crc16_dect_r(b"a") == 0xD361
assert ref_crc16_dect_r(b"abc") == 0x1A21
assert ref_crc16_dect_r(b"123456789") == 0x007E
assert ref_crc16_dect_r(b"hello") == 0x7877
assert ref_crc16_dect_r(b"AnLang") == 0x5681
assert ref_crc16_dect_r(b"The quick brown fox jumps over the lazy dog") == 0x44B4
assert ref_crc16_dect_r(bytes(range(256))) == 0x9A1C

assert ref_crc16_dect_x(b"") == 0x0000
assert ref_crc16_dect_x(b"a") == 0xD360
assert ref_crc16_dect_x(b"abc") == 0x1A20
assert ref_crc16_dect_x(b"123456789") == 0x007F
assert ref_crc16_dect_x(b"hello") == 0x7876
assert ref_crc16_dect_x(b"AnLang") == 0x5680
assert ref_crc16_dect_x(b"The quick brown fox jumps over the lazy dog") == 0x44B5
assert ref_crc16_dect_x(bytes(range(256))) == 0x9A1D

cases = [
    b"",
    b"a",
    b"abc",
    b"123456789",
    b"hello",
    b"AnLang",
    b"The quick brown fox jumps over the lazy dog",
    bytes(range(256)),
    bytes([0xFF] * 32),
    bytes(range(32)),
]

rng = random.Random(20261224)
lengths = [0, 1, 2, 3, 4, 5, 7, 8, 15, 16, 31, 32, 63, 64,
           100, 127, 128, 199, 255, 256, 299, 300]
for n in lengths:
    data = bytes(rng.randrange(256) for _ in range(n))
    if n >= 1:
        data = b"\x00" + data[1:]
    if n >= 2:
        data = data[:1] + b"\xff" + data[2:]
    cases.append(data)

for _ in range(60):
    n = rng.randrange(0, 301)
    cases.append(bytes(rng.randrange(256) for _ in range(n)))

big = bytes(rng.randrange(256) for _ in range(12345))
big = b"\x00\xff" + big[2:]
cases.append(big)

FUNCS = ["crc16_t10dif", "crc16_dect_r", "crc16_dect_x"]
REF = {
    "crc16_t10dif": ref_crc16_t10dif,
    "crc16_dect_r": ref_crc16_dect_r,
    "crc16_dect_x": ref_crc16_dect_x,
}


def expected_lines(indices, funcs):
    return b"".join(
        f"{REF[fn](cases[idx])}\n".encode()
        for idx in indices
        for fn in funcs
    )


tmp = Path(tempfile.mkdtemp(prefix="anlcrc16t10dect-"))
paths = []
for idx, c in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(c)
    paths.append(path)


def make_source(name, indices, funcs):
    names = " ".join(funcs)
    body = []
    for idx in indices:
        body.append(f'    (let s{idx} (call read_file "{paths[idx]}"))')
        for fn in funcs:
            body.append(f'    (call println_u32 (call {fn} s{idx}))')
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only {names}))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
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
small_all = list(range(len(cases) - 1))
big_index = len(cases) - 1
# Keep the interpreter run inside the CI time budget; the native run below
# still verifies every case and every function against the Python reference.
INTERP_BYTE_BUDGET = 800
small_indices = []
spent = 0
for idx in small_all:
    cost = len(cases[idx]) * len(FUNCS)
    if small_indices and spent + cost > INTERP_BYTE_BUDGET:
        continue
    small_indices.append(idx)
    spent += cost
assert small_indices and big_index not in small_indices

# Interpreter runs are split so each process stays below the step limit while
# every case is verified.
interp_out = b""
for chunk_no, start in enumerate(range(0, len(small_indices), 20)):
    chunk = small_indices[start:start + 20]
    interp_out += run_interp(
        make_source(f"crc16t10dectsmall{chunk_no}", chunk, FUNCS),
        expected_lines(chunk, FUNCS),
        f"small_{chunk_no}",
    )
# The multi-kilobyte stress vector is verified in native mode below and by the
# Python reference; keep interpreter runs within the CI step budget.
if interp_out != expected_lines(small_indices, FUNCS):
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = make_source("crc16t10dectall", range(len(cases)), FUNCS)
exe = tmp / "crc16t10dectbin"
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
print("crc16 t10 dect smoke ok")
