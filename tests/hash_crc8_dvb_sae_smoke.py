#!/usr/bin/env python3
import random, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"


def make_ref(poly, init, xorout):
    def ref(data):
        crc = init
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 0x80:
                    crc = ((crc << 1) & 0xFF) ^ poly
                else:
                    crc = (crc << 1) & 0xFF
        return (crc ^ xorout) & 0xFF
    return ref


ref_crc8_dvb_s2 = make_ref(0xD5, 0x00, 0x00)
ref_crc8_sae_j1850 = make_ref(0x1D, 0xFF, 0xFF)

fixed_vectors = [
    (b"", 0x00, 0x00),
    (b"123456789", 0xBC, 0x4B),
    (b"a", 0xEC, 0xB2),
    (b"abc", 0x5A, 0x9A),
    (b"\x00", 0x00, 0x3B),
    (b"\x00\x00", 0x00, 0xBE),
    (b"\xff\xff\xff", 0xC3, 0x7A),
    (b"Hello, world!", 0xA8, 0x96),
    (bytes(range(16)), 0x77, 0xFB),
]

# Cross-check the independent bitwise references against the fixed vectors.
for data, exp_dvb, exp_sae in fixed_vectors:
    assert ref_crc8_dvb_s2(data) == exp_dvb, (data, "dvb", hex(ref_crc8_dvb_s2(data)))
    assert ref_crc8_sae_j1850(data) == exp_sae, (data, "sae", hex(ref_crc8_sae_j1850(data)))

cases = [data for data, _, _ in fixed_vectors]
# Include all-zero and all-FF bodies of several lengths.
for n in (1, 2, 16, 64, 300):
    cases.append(b"\x00" * n)
    cases.append(b"\xff" * n)

rng = random.Random(20261229)
for idx in range(80):
    n = rng.randrange(0, 301)
    data = bytes(rng.randrange(256) for _ in range(n))
    if idx % 16 == 0:
        data = b"\x00" * n
    elif idx % 16 == 1:
        data = b"\xff" * n
    cases.append(data)

big = bytes(rng.randrange(256) for _ in range(10240))
big = b"\x00\xff" + big[2:]
cases.append(big)

FUNCS = [
    ("crc8_dvb_s2", ref_crc8_dvb_s2),
    ("crc8_sae_j1850", ref_crc8_sae_j1850),
]


def expected_lines(indices, funcs):
    return b"".join(
        f"{ref(cases[idx])}\n".encode()
        for idx in indices
        for _, ref in funcs
    )


tmp = Path(tempfile.mkdtemp(prefix="anlcrc8dvb-"))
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
big_index = len(cases) - 1

# Keep the interpreter gate bounded: fixed vectors plus short boundary/random
# cases within a small processed-byte budget.  The 10240-byte stress vector and
# remaining large cases are native-only; the Python references and the native
# run below still verify every case.
INTERP_BYTE_BUDGET = 800
CHUNK_BYTE_BUDGET = 300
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
chunk_no = 0


def flush_chunk():
    global interp_out, chunk_no
    if not chunk:
        return
    interp_out += run_interp(
        make_source(f"crc8dvb_small_{chunk_no}", chunk, FUNCS),
        expected_lines(chunk, FUNCS),
        f"small_{chunk_no}",
    )
    chunk_no += 1


for idx in interp_indices:
    cost = len(cases[idx]) * len(FUNCS)
    if chunk and chunk_cost + cost > CHUNK_BYTE_BUDGET:
        flush_chunk()
        chunk = []
        chunk_cost = 0
    chunk.append(idx)
    chunk_cost += cost
flush_chunk()
if interp_out != expected_lines(interp_indices, FUNCS):
    print("interpreter combined output mismatch")
    sys.exit(1)

all_src = make_source("crc8dvb_all", range(len(cases)), FUNCS)
exe = tmp / "crc8dvbbin"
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
print("hash crc8 dvb sae smoke ok")
