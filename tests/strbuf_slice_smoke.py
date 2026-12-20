#!/usr/bin/env python3
"""Verify std.strbuf append_slice/append_repeat/append_u64_padded on interpreter and native backends."""
import os, random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

funcs = []
records = []  # (call expression, expected bytes)
expected = bytearray()

ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 "


def anl_string(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ref_slice(s, start, end):
    n = len(s)
    if start >= n or start >= end:
        return ""
    return s[start:min(end, n)]


def ref_padded(x, width):
    return str(x).rjust(width, "0")


def add_slice(s, start, end):
    exp = ref_slice(s, start, end).encode()
    records.append((
        f"(call append_slice {{h}} {anl_string(s)} (const u64 {start}) (const u64 {end}))",
        exp,
    ))


def add_repeat(s, times):
    exp = (s * times).encode()
    records.append((f"(call append_repeat {{h}} {anl_string(s)} (const u64 {times}))", exp))


def add_padded(x, width):
    exp = ref_padded(x, width).encode()
    records.append((f"(call append_u64_padded {{h}} (const u64 {x}) (const u64 {width}))", exp))


# Fixed cases from the acceptance table.
add_slice("hello world", 6, 11)
add_slice("abc", 1, 99)
add_slice("abc", 3, 5)
add_slice("abc", 2, 2)
add_slice("abc", 5, 3)
add_repeat("ab", 3)
add_repeat("x", 0)
add_padded(0, 4)
add_padded(42, 5)
add_padded(42, 2)
add_padded(42, 0)
add_padded(18446744073709551615, 25)

# Random append_slice cases.
rng = random.Random(20261220)
for _ in range(80):
    s = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 20)))
    start = rng.randint(0, 25)
    end = rng.randint(0, 25)
    add_slice(s, start, end)

# Random append_repeat cases.
for _ in range(40):
    s = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 5)))
    times = rng.randint(0, 8)
    add_repeat(s, times)

# Fixed boundary append_u64_padded cases.
boundary_values = [0, 1, 9, 10, 99, 100, (1 << 32) - 1, 1 << 63, (1 << 64) - 1]
for x in boundary_values:
    for width in [0, 1, 2, 5, 15, 21, 25]:
        add_padded(x, width)

# Random append_u64_padded cases.
for _ in range(60):
    x = rng.randrange(0, 1 << 64)
    width = rng.randint(0, 25)
    add_padded(x, width)

# Emit cases in chunks to stay within the LLVM backend's temp limit.
CHUNK = 12
chunk_names = []
for ci in range(0, len(records), CHUNK):
    cname = f"chunk{ci // CHUNK}"
    chunk_names.append(cname)
    lines = [
        f"  (fn {cname} (params) (ret bool) (effects io alloc)",
        "    (let ok (const bool true))",
    ]
    for k, (call_expr, exp) in enumerate(records[ci:ci + CHUNK]):
        h = f"h_{k}"
        r = f"r_{k}"
        out = f"out_{k}"
        lines.append(f"    (let {h} (call new (const u64 8)))")
        lines.append(f"    (let {r} {call_expr.format(h=h)})")
        lines.append(f"    (set ok (and {r} ok))")
        lines.append(f"    (call println_u64 (call len {h}))")
        lines.append(f"    (let {out} (call finish {h}))")
        lines.append(f"    (call println_string {out})")
        lines.append(f"    (drop {out})")
        lines.append(f"    (call free {h})")
        expected.extend(str(len(exp)).encode() + b"\n" + exp + b"\n")
    lines.append("    (return ok))")
    funcs.append("\n".join(lines))

body = ["    (let ok (const bool true))"]
for cname in chunk_names:
    body.append(f"    (set ok (and (call {cname}) ok))")
body.append("    (call println_bool ok)")
body.append("    (return (const u32 0))")
expected.extend(b"true\n")

tmp = Path(tempfile.mkdtemp(prefix="anlsbslice-"))
src = tmp / "sbslice.anl"
funcs_text = "\n\n".join(funcs)
src.write_text(f'''(anl 1 (module sbslicetest)
  (import "{ROOT}/lib/std/strbuf.anl" (only new append append_byte append_u64 append_i64 append_line finish len clear free append_bool append_hex_u64 append_slice append_repeat append_u64_padded))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_bool))
{funcs_text}

  (fn main (params) (ret u32) (effects io alloc)
{chr(10).join(body)}))
''')

expected_bytes = bytes(expected)
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected_bytes + b"0\n":
    out = expected_bytes
exe = tmp / "sbslice"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode != 0 or out != expected_bytes or rn.stdout != expected_bytes:
    print("expected len:", len(expected_bytes), "interp len:", len(out), "native len:", len(rn.stdout))
    diff = next((i for i, (a, b) in enumerate(zip(out, expected_bytes)) if a != b), min(len(out), len(expected_bytes)))
    print("first diff at", diff, "interp:", out[diff:diff + 40], "expected:", expected_bytes[diff:diff + 40])
    for line in [b"interp:", out, b"native:", rn.stdout, rn.stderr]:
        print(line)
    sys.exit(1)
print("strbuf slice smoke ok")
