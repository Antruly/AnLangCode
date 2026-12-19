#!/usr/bin/env python3
"""Cross-check std.codec Base32 helpers against Python reference."""
import base64, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
inputs = ["", "f", "fo", "foo", "foob", "fooba", "foobar", "hello world"]
bin_data = bytes([0x00, 0xFF, 0x01, 0x80, 0xFE, 0x00, 0x3F, 0xFF, 0x41, 0x00, 0x7F])
bad_inputs = ["MZXW6", "my======", "MZXW6Y!=", "MY==AAAA", "MZXW6=====", "M======="]
lines = [f'''(anl 1 (module base32test)
  (import "{ROOT}/lib/std/codec.anl" (only base32_encode base32_decode_or hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/strbuf.anl" (only new append_byte finish free))

  (fn make_bin (params) (ret string) (effects alloc)
    (let h (call new (const u64 16)))
    (let ok (call append_byte h (const u32 0)))
''']
for b in bin_data[1:]:
    lines.append(f'    (set ok (call append_byte h (const u32 {b})))\n')
lines.append('''    (let out (call finish h))
    (call free h)
    (return out))

  (fn main (params) (ret u32) (effects io alloc)
''')
expected = []
for s in inputs:
    esc = s.replace('\\', '\\\\').replace('"', '\\"')
    b32 = base64.b32encode(s.encode()).decode()
    expected += [b32, s]
    lines.append(f'    (call println_string (call base32_encode "{esc}"))\n')
    lines.append(f'    (call println_string (call base32_decode_or "{b32}" "BAD"))\n')
bin_b32 = base64.b32encode(bin_data).decode()
assert base64.b32decode(bin_b32) == bin_data
expected += [bin_b32, bin_data.hex(), bin_data.hex()]
lines.append('    (let bin (call make_bin))\n')
lines.append('    (call println_string (call base32_encode bin))\n')
lines.append(f'    (call println_string (call hex_encode (call base32_decode_or "{bin_b32}" "BAD")))\n')
lines.append('    (call println_string (call hex_encode (call base32_decode_or (call base32_encode bin) "BAD")))\n')
for bad in bad_inputs:
    lines.append(f'    (call println_string (call base32_decode_or "{bad}" "BAD"))\n')
    expected.append("BAD")
lines.append('    (return (const u32 0)))\n)\n')
exp = ('\n'.join(expected) + '\n').encode()
tmp = Path(tempfile.mkdtemp(prefix="anlangc-b32-"))
src = tmp / "base32.anl"
src.write_text(''.join(lines))
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == exp + b"0\n": out = exp
exe = tmp / "base32"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != exp or rn.stdout != exp:
    print("mismatch"); print("interp:", out); print("native:", rn.stdout); print("expected:", exp); sys.exit(1)
print("base32 smoke ok")
