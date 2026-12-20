#!/usr/bin/env python3
"""Cross-check std.codec MIME base64 helpers against Python reference."""
import base64, random, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

cases = [
    b"", b"a", b"ab", b"abc", b"hello world",
    b"A" * 57, b"A" * 58, b"A" * 100, b"A" * 114, b"A" * 115,
    bytes(range(256)),
]
rng = random.Random(20261220)
for _ in range(20):
    ln = rng.randint(0, 200)
    cases.append(bytes(rng.randrange(256) for _ in range(ln)))

bad_inputs = [
    "A", "QQ=", "QQ==A", "Q Q==", "QQ==!", "====",
    "QQ==\t", "QQ==\n!", "====AAAA", "QQ==QQ==",
]

def ref_decode(s: str) -> bytes:
    t = bytes(c for c in s.encode() if c not in (10, 13))
    try:
        return base64.b64decode(t, validate=True)
    except Exception:
        return b"BAD"

assert base64.encodebytes(b"") == b""
assert base64.encodebytes(b"a") == b"YQ==\n"
assert base64.encodebytes(b"abc") == b"YWJj\n"
assert base64.encodebytes(b"A" * 57) == b"QUFB" * 19 + b"\n"
assert base64.encodebytes(b"A" * 58) == b"QUFB" * 19 + b"\nQQ==\n"
assert len(base64.encodebytes(b"A" * 114).splitlines()) == 2
assert len(base64.encodebytes(b"A" * 115).splitlines()) == 3

HEADER = '''(anl 1 (module {mod})
  (import "{root}/lib/std/codec.anl" (only base64_mime_encode base64_mime_decode_or hex_encode hex_decode_or))
  (import "{root}/lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc)
'''

def make_source(mod, stmts):
    return (HEADER.format(mod=mod, root=ROOT) + ''.join(stmts)
            + '    (return (const u32 0)))\n)\n')

def emit_encode(data: bytes):
    enc = base64.encodebytes(data)
    h = data.hex()
    stmt = f'    (call println_string (call hex_encode (call base64_mime_encode (call hex_decode_or "{h}" "BAD"))))\n'
    return stmt, enc.hex()

def emit_decode(raw: bytes):
    h = raw.hex()
    stmt = f'    (call println_string (call hex_encode (call base64_mime_decode_or (call hex_decode_or "{h}" "BAD") "BAD")))\n'
    return stmt, ref_decode(raw.decode("ascii")).hex()

case_groups = []
for data in cases:
    enc = base64.encodebytes(data)
    assert ref_decode(enc.decode("ascii")) == data
    group = [emit_encode(data),
             emit_decode(enc),
             emit_decode(enc.replace(b"\n", b"\r\n")),
             emit_decode(enc.replace(b"\n", b""))]
    case_groups.append(group)

# Interpreter runs are split into chunks so each stays below its step limit
# while every case is verified.
all_stmts = []
all_expected = []
for group in case_groups:
    for stmt, exp in group:
        all_stmts.append(stmt)
        all_expected.append(exp)
bad_stmts = []
bad_expected = []
for item in bad_inputs:
    stmt, exp = emit_decode(item.encode("ascii"))
    bad_stmts.append(stmt)
    bad_expected.append(exp)

tmp = Path(tempfile.mkdtemp(prefix="anlangc-b64mime-"))
interp_out = b""
chunk_size = 4
chunks = [(f"b64mime{i}", [s for g in case_groups[i:i + chunk_size] for s, _ in g],
           [e for g in case_groups[i:i + chunk_size] for _, e in g])
          for i in range(0, len(case_groups), chunk_size)]
chunks.append(("b64mimebad", bad_stmts, bad_expected))
for mod, stmts, exps in chunks:
    src = tmp / f"{mod}.anl"
    src.write_text(make_source(mod, stmts))
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    exp_chunk = ('\n'.join(exps) + '\n').encode()
    out = ri.stdout
    if out == exp_chunk + b"0\n":
        out = exp_chunk
    if ri.returncode != 0 or out != exp_chunk:
        print("interp mismatch:", mod)
        print(ri.stderr.decode(errors="replace"))
        print("got:", out[:400])
        print("expected:", exp_chunk[:400])
        sys.exit(1)
    interp_out += out

exp = ('\n'.join(all_expected + bad_expected) + '\n').encode()
all_src = tmp / "base64_mime.anl"
all_src.write_text(make_source("b64mimeall", all_stmts + bad_stmts))
exe = tmp / "base64_mime"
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
print("base64 mime smoke ok")
