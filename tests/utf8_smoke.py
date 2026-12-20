#!/usr/bin/env python3
"""Verify std.utf8 validation/count/decode/encode against Python UTF-8 reference."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlutf8-"))
src = tmp / "utf8.anl"
src.write_text(f'''(anl 1 (module utf8test)
  (import "{ROOT}/lib/std/utf8.anl" (only valid char_count codepoint_at encode_codepoint next_index char_offset char_at char_slice))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64 println_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call valid "héllo"))
    (call println_bool (call valid "😀"))
    (call println_u64 (call char_count "héllo"))
    (call println_u32 (call codepoint_at "héllo" (const u64 1)))
    (call println_u32 (call codepoint_at "😀" (const u64 0)))
    (call println_string (call encode_codepoint (const u32 233)))
    (call println_string (call encode_codepoint (const u32 128512)))
    (call println_u64 (call next_index "héllo" (const u64 0)))
    (call println_u64 (call next_index "héllo" (const u64 1)))
    (call println_u64 (call char_offset "héllo😀" (const u64 5)))
    (call println_u32 (call char_at "héllo😀" (const u64 5)))
    (call println_string (call char_slice "héllo😀" (const u64 1) (const u64 2)))
    (return (const u32 0))))
''')
expected = "true\ntrue\n5\n233\n128512\né\n😀\n1\n3\n6\n128512\nél\n".encode()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "utf8"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); sys.exit(1)
print("utf8 smoke ok")
