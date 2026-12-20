#!/usr/bin/env python3
"""Verify std.strbuf append_bool and append_hex_u64 on interpreter and native backends."""
import os, random, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

# Program builder and independent reference output.
funcs = []
body = []
expected = bytearray()


def call_bool(target, call, check="ok", lines=None):
    if lines is None:
        lines = body
    lines.append(f"    (set r {call})")
    lines.append(f"    (set {check} (and r {check}))")


def emit_builder_result(name, h, data):
    body.append(f"    (call println_u64 (call len {h}))")
    sname = f"s_{name}"
    body.append(f"    (let {sname} (call finish {h}))")
    body.append(f"    (call println_string {sname})")
    body.append(f"    (drop {sname})")
    body.append(f"    (call free {h})")
    expected.extend(str(len(data)).encode() + b"\n")
    expected.extend(data + b"\n")


# Section A: fixed cases plus many u64 hex values spread over helper
# functions so each function stays below the LLVM backend's temp limit.
rng = random.Random(20261220)
hex_values = [
    0, 10, 255, 16, 3735928559, 18446744073709551615, 9223372036854775808,
]
for k in range(0, 64):
    hex_values.append((1 << k) - 1)
    hex_values.append(1 << k)
for _ in range(120):
    hex_values.append(rng.randrange(0, 1 << 64))

a_data = bytearray()


def make_chunk(chunk_name, records):
    lines = [
        f"  (fn {chunk_name} (params (h i64)) (ret bool) (effects alloc)",
        "    (let ok (const bool true))",
        "    (let r (const bool true))",
    ]
    for text, x in records:
        if text is not None:
            call_bool("h", f'(call append_bool h (const bool {text}))', lines=lines)
        else:
            call_bool("h", f"(call append_hex_u64 h (const u64 {x}))", lines=lines)
        call_bool("h", "(call append_byte h (const u32 10))", lines=lines)
    lines.append("    (return ok))")
    funcs.append("\n".join(lines))


records = []
for bval, text in [(True, "true"), (False, "false")]:
    records.append((text, None))
    a_data.extend(text.encode() + b"\n")
for x in hex_values:
    records.append((None, x))
    a_data.extend(format(x, "x").encode() + b"\n")

chunk_names = []
for ci in range(0, len(records), 20):
    cname = f"chunk{ci // 20}"
    chunk_names.append(cname)
    make_chunk(cname, records[ci:ci + 20])

body.append("    (let ok (const bool true))")
body.append("    (let r (const bool true))")
body.append("    (let a (call new (const u64 8)))")
for cname in chunk_names:
    call_bool("a", f"(call {cname} a)")
emit_builder_result("a", "a", bytes(a_data))

# Section B: mixed order of append_bool, append_hex_u64, append_line, append_byte.
body.append("    (let m (call new (const u64 4)))")
call_bool("m", "(call append_bool m (const bool true))")
call_bool("m", "(call append_hex_u64 m (const u64 255))")
call_bool("m", '(call append_line m "end")')
call_bool("m", "(call append_bool m (const bool false))")
call_bool("m", "(call append_hex_u64 m (const u64 0))")
call_bool("m", "(call append_byte m (const u32 32))")
call_bool("m", '(call append_line m "z")')
m_data = b"trueffend\nfalse0 z\n"
emit_builder_result("m", "m", m_data)

# Section C: append to a builder after clear, then append more.
body.append("    (let c (call new (const u64 4)))")
call_bool("c", '(call append c "discard")')
body.append("    (call clear c)")
call_bool("c", "(call append_hex_u64 c (const u64 10))")
call_bool("c", '(call append c "|")')
call_bool("c", "(call append_hex_u64 c (const u64 16))")
call_bool("c", '(call append c "!")')
c_data = b"a|10!"
emit_builder_result("c", "c", c_data)

# Section D: empty builder directly append_hex_u64(h, 0).
body.append("    (let e (call new (const u64 4)))")
call_bool("e", "(call append_hex_u64 e (const u64 0))")
d_data = b"0"
emit_builder_result("d", "e", d_data)

# Section E: two independent handles do not affect each other.
body.append("    (let h1 (call new (const u64 4)))")
body.append("    (let h2 (call new (const u64 4)))")
call_bool("h1", "(call append_hex_u64 h1 (const u64 255))")
call_bool("h2", "(call append_hex_u64 h2 (const u64 16))")
call_bool("h1", "(call append_bool h1 (const bool true))")
call_bool("h2", "(call append_bool h2 (const bool false))")
call_bool("h1", "(call append_hex_u64 h1 (const u64 10))")
call_bool("h2", "(call append_byte h2 (const u32 33))")
e1_data = b"fftruea"
e2_data = b"10false!"
emit_builder_result("e1", "h1", e1_data)
emit_builder_result("e2", "h2", e2_data)

# Section F: input value is not modified by append_hex_u64.
body.append("    (let v (const u64 3735928559))")
body.append("    (let p (call new (const u64 4)))")
call_bool("p", "(call append_hex_u64 p v)")
call_bool("p", "(call append_u64 p v)")
call_bool("p", "(call append_hex_u64 p v)")
f_data = b"deadbeef3735928559deadbeef"
emit_builder_result("f", "p", f_data)

body.append("    (call println_bool ok)")
expected.extend(b"true\n")
body.append("    (return (const u32 0))")

tmp = Path(tempfile.mkdtemp(prefix="anlsbhex-"))
src = tmp / "sbhex.anl"
funcs_text = "\n\n".join(funcs)
src.write_text(f'''(anl 1 (module sbhextest)
  (import "{ROOT}/lib/std/strbuf.anl" (only new append append_byte append_u64 append_i64 append_line finish len clear free append_bool append_hex_u64))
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
exe = tmp / "sbhex"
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
print("strbuf hex smoke ok")
