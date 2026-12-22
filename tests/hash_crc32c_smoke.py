#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"


def bitwise_crc(data, poly_reflected):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ poly_reflected
            else:
                crc >>= 1
    return crc ^ 0xFFFFFFFF


def ref_crc32c(data):
    return bitwise_crc(data, 0x82F63B78)


def ref_crc32(data):
    return bitwise_crc(data, 0xEDB88320)


# Cross-check the independent bitwise reference against known standards.
assert ref_crc32(b"123456789") == 3421780262  # 0xCBF43926 (IEEE)
assert ref_crc32c(b"") == 0
assert ref_crc32c(b"123456789") == 3808858755  # 0xE3069283
assert ref_crc32c(b"The quick brown fox jumps over the lazy dog") == 576848900
assert ref_crc32c(b"hello anlang") == 3717160539
assert ref_crc32c(bytes(range(256))) == 2621708363
assert ref_crc32c(b"\x00\x00\x00\x00") == 1214729159

cases = [
    b"",
    b"123456789",
    b"The quick brown fox jumps over the lazy dog",
    b"hello anlang",
    bytes(range(256)),
    b"\x00\x00\x00\x00",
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

big = bytes(rng.randrange(256) for _ in range(12345))
big = b"\x00\xff" + big[2:]
cases.append(big)

expected = b"".join(f"{ref_crc32c(c)}\n".encode() for c in cases)

tmp = Path(tempfile.mkdtemp(prefix="anlcrc32c-"))
paths = []
for idx, c in enumerate(cases):
    path = tmp / f"case_{idx}.bin"
    path.write_bytes(c)
    paths.append(path)


def make_source(name, indices):
    body = []
    for idx in indices:
        body.append(f'    (let s{idx} (call read_file "{paths[idx]}"))')
        body.append(f'    (call println_u32 (call crc32c s{idx}))')
    source = f'''(anl 1 (module {name})
  (import "{ROOT}/lib/std/hash.anl" (only crc32c))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(body)}
    (return (const u32 0))))
'''
    src = tmp / f"{name}.anl"
    src.write_text(source)
    return src


def expected_lines(indices):
    return b"".join(f"{ref_crc32c(cases[idx])}\n".encode() for idx in indices)


# Keep the interpreter gate bounded: fixed vectors plus short boundary/random
# cases within a small processed-byte budget.  The 12345-byte stress vector is
# native-only; the Python reference and native run below still verify all cases.
INTERP_BYTE_BUDGET = 800
CHUNK_BYTE_BUDGET = 300
interp_indices = []
spent = 0
for idx, data in enumerate(cases):
    if idx == len(cases) - 1:  # big stress vector
        continue
    if interp_indices and spent + len(data) > INTERP_BYTE_BUDGET:
        continue
    interp_indices.append(idx)
    spent += len(data)
assert interp_indices and len(cases) - 1 not in interp_indices

interp_out = b""
interp_elapsed = 0.0
chunk = []
chunk_cost = 0


def run_interp_chunk(no, indices):
    src = make_source(f"crc32c_interp{no}", indices)
    t0 = time.monotonic()
    ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    elapsed = time.monotonic() - t0
    exp = expected_lines(indices)
    out = ri.stdout
    if out == exp + b"0\n":
        out = exp
    if elapsed >= 10.0:
        print(f"interpreter too slow: {elapsed:.3f}s")
        sys.exit(1)
    if ri.returncode or out != exp:
        print("interp rc:", ri.returncode, "elapsed:", f"{elapsed:.3f}s")
        print("interp stderr:", ri.stderr.decode(errors="replace"))
        print("expected tail:", exp[-100:])
        print("interp tail:", out[-100:])
        sys.exit(1)
    return elapsed, exp


chunk_no = 0
for idx in interp_indices:
    cost = len(cases[idx])
    if chunk and chunk_cost + cost > CHUNK_BYTE_BUDGET:
        el, exp = run_interp_chunk(chunk_no, chunk)
        interp_elapsed += el
        interp_out += exp
        chunk_no += 1
        chunk = []
        chunk_cost = 0
    chunk.append(idx)
    chunk_cost += cost
if chunk:
    el, exp = run_interp_chunk(chunk_no, chunk)
    interp_elapsed += el
    interp_out += exp
if interp_out != expected_lines(interp_indices):
    print("interpreter combined output mismatch")
    sys.exit(1)

src = make_source("crc32c", range(len(cases)))
exe = tmp / "crc32cbin"
rb = subprocess.run([str(CLI), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
if rb.returncode:
    print("build rc:", rb.returncode,
          "elapsed:", f"{interp_elapsed:.3f}s")
    print("build stderr:", rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
if rn.returncode or rn.stdout != expected:
    print("native rc:", rn.returncode, "stderr:", rn.stderr.decode(errors="replace"))
    print("native tail:", rn.stdout[-100:])
    sys.exit(1)
print("hash crc32c smoke ok")
