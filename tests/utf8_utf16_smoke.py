#!/usr/bin/env python3
"""Verify std.utf8 UTF-16LE encode/decode against Python UTF-16LE reference."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
vectors = ["", "A", "hello", "é", "€", "😀", "héllo😀€"]
bad_hex = ["41", "3dd8", "3dd84100", "3dd83dd8", "00de"]
src_lines = [f'''(anl 1 (module utf16test)
  (import "{ROOT}/lib/std/utf8.anl" (only utf16le_encode utf16le_decode_or))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)''']
for s in vectors:
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    src_lines.append(f'    (call println_string (call hex_encode (call utf16le_encode "{esc}")))')
for s in vectors:
    esc = s.replace("\\", "\\\\").replace('"', '\\"')
    src_lines.append(
        f'    (call println_bool (str.eq (call utf16le_decode_or (call utf16le_encode "{esc}") "BAD") "{esc}"))'
    )
src_lines.append('    (let z (call hex_decode_or "0000" "BAD"))')
src_lines.append('    (call println_string (call hex_encode (call utf16le_decode_or z "BAD")))')
src_lines.append('    (call println_string (call hex_encode (call utf16le_encode (call utf16le_decode_or z "BAD"))))')
for b in bad_hex:
    src_lines.append(f'    (call println_string (call utf16le_decode_or (call hex_decode_or "{b}" "BAD") "BAD"))')
src_lines.append('    (return (const u32 0))))')
tmp = Path(tempfile.mkdtemp(prefix="anlutf16-"))
src = tmp / "utf16.anl"
src.write_text("\n".join(src_lines) + "\n")
expected_lines = [s.encode("utf-16-le").hex() for s in vectors]
expected_lines += ["true" for _ in vectors]
expected_lines += ["00", "0000"]
expected_lines += ["BAD" for _ in bad_hex]
expected = ("\n".join(expected_lines) + "\n").encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "utf16"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("expected:", expected)
    print("interp:", out)
    print("native:", rn.stdout)
    sys.exit(1)
print("utf8 utf16 smoke ok")
