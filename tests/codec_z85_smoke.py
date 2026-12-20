#!/usr/bin/env python3
"""Cross-check std.codec Z85 (ZeroMQ RFC 32) helpers against Python reference."""
import random, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#"
assert len(ALPHABET) == 85
DIGIT = {ch: i for i, ch in enumerate(ALPHABET)}

def ref_encode(data: bytes) -> bytes:
    if len(data) % 4 != 0:
        return b"BAD"
    out = []
    for i in range(0, len(data), 4):
        v = int.from_bytes(data[i:i + 4], "big")
        group = []
        for _ in range(5):
            group.append(ALPHABET[v % 85])
            v //= 85
        out.append("".join(reversed(group)))
    return "".join(out).encode("ascii")

def ref_decode(raw: bytes) -> bytes:
    if len(raw) % 5 != 0:
        return b"BAD"
    try:
        s = raw.decode("ascii")
    except UnicodeDecodeError:
        return b"BAD"
    out = bytearray()
    for i in range(0, len(s), 5):
        v = 0
        for ch in s[i:i + 5]:
            if ch not in DIGIT:
                return b"BAD"
            v = v * 85 + DIGIT[ch]
        if v > 0xFFFFFFFF:
            return b"BAD"
        out += v.to_bytes(4, "big")
    return bytes(out)

# Official ZeroMQ RFC 32 test vector and documented examples.
assert ref_encode(bytes.fromhex("864fd26fb559f75b")) == b"HelloWorld"
assert ref_decode(b"HelloWorld") == bytes.fromhex("864fd26fb559f75b")
assert ref_encode(b"\x00\x00\x00\x00") == b"00000"
assert ref_encode(b"\xff\xff\xff\xff") == b"%nSc0"
assert ref_encode(bytes.fromhex("01020304")) == b"0rJua"
assert ref_encode(bytes.fromhex("deadbeef")) == b"?MsJX"
assert 85 ** 5 - 1 > 0xFFFFFFFF
assert ref_decode(b"#####") == b"BAD"

valid_cases = [
    b"",
    b"\x00\x00\x00\x00",
    b"\xff\xff\xff\xff",
    bytes.fromhex("864fd26fb559f75b"),
    bytes.fromhex("01020304"),
    bytes.fromhex("deadbeef"),
    bytes(range(256)),
    b"The quick brown fox jumps over the lazy dog.",
]
assert len(b"The quick brown fox jumps over the lazy dog.") == 44
rng = random.Random(20261220)
for _ in range(40):
    ln = rng.randint(0, 100) * 4
    valid_cases.append(bytes(rng.randrange(256) for _ in range(ln)))

encode_fail_inputs = [
    b"\x01",
    b"\x01\x02",
    b"\x01\x02\x03",
    b"\x01\x02\x03\x04\x05",
    b"\x01\x02\x03\x04\x05\x06\x07",
    b"The quick brown fox jumps over the lazy dog",
]

decode_fail_inputs = [
    b"A", b"ABCD", b"ABCDEF",
    b"0000~", b"0000_", b"0000 ", b"0000\n",
    b"#####",
]

for item in decode_fail_inputs:
    assert ref_decode(item) == b"BAD", item

HEADER = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only z85_encode_or z85_decode_or))
  (import "{root}/lib/std/strbuf.anl" (only new append_byte finish free))
  (import "{root}/lib/std/string.anl" (only println_string))

  (fn hex_nib (params (c u8)) (ret i64) (effects alloc)
    (if (and (ge c (const u8 48)) (le c (const u8 57)))
      (do (return (cast wrap i64 (sub c (const u8 48))))) (do))
    (if (and (ge c (const u8 97)) (le c (const u8 102)))
      (do (return (add (const i64 10) (cast wrap i64 (sub c (const u8 97)))))) (do))
    (return (const i64 -1)))

  (fn hex_to_bytes (params (s string)) (ret string) (effects alloc)
    (let n (str.len s))
    (let h (call new (add n (const u64 8))))
    (let i (const u64 0))
    (let hi (const i64 0))
    (let lo (const i64 0))
    (let ok (const bool true))
    (while (and ok (lt i n)) (do
      (set hi (call hex_nib (str.byte_at s i)))
      (set lo (call hex_nib (str.byte_at s (add i (const u64 1)))))
      (set ok (call append_byte h (cast wrap u32 (add (mul hi (const i64 16)) lo))))
      (set i (add i (const u64 2)))))
    (let out (call finish h))
    (call free h)
    (return out))

  (fn str_eq (params (a string) (b string)) (ret bool) (effects alloc)
    (let n (str.len a))
    (if (ne n (str.len b)) (do (return (const bool false))) (do))
    (let i (const u64 0))
    (while (lt i n) (do
      (if (ne (str.byte_at a i) (str.byte_at b i))
        (do (return (const bool false)))
        (do))
      (set i (add i (const u64 1)))))
    (return (const bool true)))
'''

def make_source(mod, funcs):
    calls = "".join("    (set r (call %s))\n" % re.search(r"\(fn (\w+)", f).group(1) for f in funcs)
    return (HEADER.format(mod=mod, root=ROOT) + "".join(funcs)
            + "  (fn main (params) (ret u32) (effects io alloc)\n"
            + "    (let r (const u32 0))\n" + calls
            + "    (return (const u32 0)))\n)\n")

def fn_open(idx):
    return f"  (fn case{idx} (params) (ret u32) (effects io alloc)\n"

def fn_close():
    return "    (return (const u32 0)))\n"

def emit_valid_case(idx, data):
    enc = ref_encode(data)
    assert ref_decode(enc) == data
    assert enc.decode("ascii").isprintable()
    lines = [fn_open(idx)]
    lines.append(f'    (let s (call hex_to_bytes "{data.hex()}"))\n')
    lines.append('    (let e (call z85_encode_or s "BAD"))\n')
    lines.append(f'    (if (call str_eq e "{enc.decode("ascii")}")\n')
    lines.append('      (do (call println_string "OK"))\n')
    lines.append(f'      (do (call println_string "FAIL enc {idx}")))\n')
    lines.append(f'    (let ein (call hex_to_bytes "{enc.hex()}"))\n')
    lines.append('    (let d (call z85_decode_or ein "BAD"))\n')
    lines.append('    (if (call str_eq d s)\n')
    lines.append('      (do (call println_string "OK"))\n')
    lines.append(f'      (do (call println_string "FAIL dec {idx}")))\n')
    lines.append(fn_close())
    return "".join(lines), ["OK", "OK"]

def emit_encode_fail(idx, data):
    lines = [fn_open(idx)]
    lines.append(f'    (let s (call hex_to_bytes "{data.hex()}"))\n')
    lines.append('    (let e (call z85_encode_or s "BAD"))\n')
    lines.append('    (if (call str_eq e "BAD")\n')
    lines.append('      (do (call println_string "OK"))\n')
    lines.append(f'      (do (call println_string "FAIL enc-fail {idx}")))\n')
    lines.append(fn_close())
    return "".join(lines), ["OK"]

def emit_decode_fail(idx, raw):
    lines = [fn_open(idx)]
    lines.append(f'    (let s (call hex_to_bytes "{raw.hex()}"))\n')
    lines.append('    (let d (call z85_decode_or s "BAD"))\n')
    lines.append('    (if (call str_eq d "BAD")\n')
    lines.append('      (do (call println_string "OK"))\n')
    lines.append(f'      (do (call println_string "FAIL dec-fail {idx}")))\n')
    lines.append(fn_close())
    return "".join(lines), ["OK"]

groups = []
next_idx = 0
for data in valid_cases:
    groups.append(emit_valid_case(next_idx, data))
    next_idx += 1
fail_groups = []
for data in encode_fail_inputs:
    fail_groups.append(emit_encode_fail(next_idx, data))
    next_idx += 1
for raw in decode_fail_inputs:
    fail_groups.append(emit_decode_fail(next_idx, raw))
    next_idx += 1

def run_chunks(tmp, prefix, items, chunk_size):
    outputs = []
    for start in range(0, len(items), chunk_size):
        part = items[start:start + chunk_size]
        mod = f"{prefix}{start // chunk_size}"
        funcs = [src for src, _ in part]
        exps = [e for _, ex in part for e in ex]
        src = tmp / f"{mod}.anl"
        src.write_text(make_source(mod, funcs))
        exp_chunk = ("\n".join(exps) + "\n").encode()
        ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out = ri.stdout
        if out == exp_chunk + b"0\n":
            out = exp_chunk
        if ri.returncode != 0 or out != exp_chunk:
            print("interp mismatch:", mod)
            print(ri.stderr.decode(errors="replace"))
            print("got:", out[:400])
            print("expected:", exp_chunk[:400])
            sys.exit(1)
        outputs.append(out)
    return b"".join(outputs)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-z85-"))
interp_out = run_chunks(tmp, "z85v", groups, 3)
interp_out += run_chunks(tmp, "z85f", fail_groups, 8)

all_groups = groups + fail_groups
all_funcs = [src for src, _ in all_groups]
all_exps = [e for _, ex in all_groups for e in ex]
exp = ("\n".join(all_exps) + "\n").encode()
all_src = tmp / "z85_all.anl"
all_src.write_text(make_source("z85all", all_funcs))
exe = tmp / "z85_all"
rb = subprocess.run([str(ANLANG), "build", str(all_src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode != 0:
    print(rb.stderr.decode(errors="replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or interp_out != exp or rn.stdout != exp:
    print("mismatch")
    print("interp:", interp_out[:400])
    print("native:", rn.stdout[:400])
    print("expected:", exp[:400])
    sys.exit(1)
print("z85 smoke ok")
