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


def ref_crc16_cdma2000(data):
    return ref_crc16_msb(data, 0xC867, 0xFFFF, 0x0000)


def ref_crc16_gsm(data):
    return ref_crc16_msb(data, 0x1021, 0x0000, 0xFFFF)


assert ref_crc16_cdma2000(b"123456789") == 0x4C06
assert ref_crc16_gsm(b"123456789") == 0xCE3C

assert ref_crc16_cdma2000(b"") == 0xFFFF
assert ref_crc16_cdma2000(b"a") == 0x7F83
assert ref_crc16_cdma2000(b"abc") == 0xF9C7
assert ref_crc16_cdma2000(b"123456789") == 0x4C06
assert ref_crc16_cdma2000(b"hello") == 0x2D92
assert ref_crc16_cdma2000(b"AnLang") == 0x35C2
assert ref_crc16_cdma2000(b"The quick brown fox jumps over the lazy dog") == 0x27A2
assert ref_crc16_cdma2000(bytes(range(256))) == 0xF8E6
assert ref_crc16_cdma2000(bytes([0xFF] * 32)) == 0x7446
assert ref_crc16_cdma2000(bytes(range(32))) == 0xAA48

assert ref_crc16_gsm(b"") == 0xFFFF
assert ref_crc16_gsm(b"a") == 0x8378
assert ref_crc16_gsm(b"abc") == 0x6229
assert ref_crc16_gsm(b"123456789") == 0xCE3C
assert ref_crc16_gsm(b"hello") == 0x3C9D
assert ref_crc16_gsm(b"AnLang") == 0xBFAA
assert ref_crc16_gsm(b"The quick brown fox jumps over the lazy dog") == 0x0F37
assert ref_crc16_gsm(bytes(range(256))) == 0x81AA
assert ref_crc16_gsm(bytes([0xFF] * 32)) == 0x7B4B
assert ref_crc16_gsm(bytes(range(32))) == 0x2D00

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

rng = random.Random(20261226)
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

FUNCS = ["crc16_cdma2000", "crc16_gsm"]
REF = {
    "crc16_cdma2000": ref_crc16_cdma2000,
    "crc16_gsm": ref_crc16_gsm,
}


def expected_lines(indices, funcs):
    return b"".join(
        f"{REF[fn](cases[idx])}\n".encode()
        for idx in indices
        for fn in funcs
    )


tmp = Path(tempfile.mkdtemp(prefix="anlcrc16cdmagsm-"))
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
big_index = len(cases) - 1

# The interpreter gate stays bounded: it verifies the fixed vectors plus as
# many short/boundary/random cases as fit a small processed-byte budget.  The
# 12345-byte stress vector (and any remaining large cases) are native-only;
# the Python reference above and the native run below still verify every case.
INTERP_BYTE_BUDGET = 1000  # bytes fed to the CRC functions (cases * funcs)
CHUNK_BYTE_BUDGET = 400
interp_indices = []
spent = 0
for idx, data in enumerate(cases):
    if idx == big_index:
        continue
    cost = len(data) * len(FUNCS)
    if interp_indices and spent + cost > INTERP_BYTE_BUDGET:
        continue
    interp_indices.append(idx)
    spent += cost
assert big_index not in interp_indices and interp_indices

interp_out = b""
chunk = []
chunk_cost = 0


def flush_chunk(no):
    global interp_out
    if not chunk:
        return
    interp_out += run_interp(
        make_source(f"crc16cdmagsmsmall{no}", chunk, FUNCS),
        expected_lines(chunk, FUNCS),
        f"small_{no}",
    )


chunk_no = 0
for idx in interp_indices:
    cost = len(cases[idx]) * len(FUNCS)
    if chunk and chunk_cost + cost > CHUNK_BYTE_BUDGET:
        flush_chunk(chunk_no)
        chunk_no += 1
        chunk = []
        chunk_cost = 0
    chunk.append(idx)
    chunk_cost += cost
flush_chunk(chunk_no)
if interp_out != expected_lines(interp_indices, FUNCS):
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = make_source("crc16cdmagsmallall", range(len(cases)), FUNCS)
exe = tmp / "crc16cdmagsmbin"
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
print("crc16 cdma gsm smoke ok")
