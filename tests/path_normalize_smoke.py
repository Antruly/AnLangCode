#!/usr/bin/env python3
"""Verify std.path lexical normalize helpers on interpreter and native backends."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlpath-"))
nul_file = tmp / "nul.bin"
nul_file.write_bytes(b"a\x00b")
src = tmp / "pathnorm.anl"
src.write_text(f'''(anl 1 (module pathnormtest)
  (import "{ROOT}/lib/std/path.anl" (only normalize_or normalize is_normalized))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let nul (call read_file "{nul_file}"))
    (call println_string (call normalize_or "a//b/../c" "fb"))
    (call println_string (call normalize_or "/a/./b/../../c/" "fb"))
    (call println_string (call normalize_or "../../a" "fb"))
    (call println_string (call normalize_or "/../../a" "fb"))
    (call println_string (call normalize_or "." "fb"))
    (call println_string (call normalize_or "a/.." "fb"))
    (call println_string (call normalize_or "//" "fb"))
    (call println_string (call normalize_or "" "fb"))
    (call println_string (call normalize_or nul "fb"))
    (call println_string (call normalize ""))
    (call println_string (call normalize nul))
    (call println_bool (call is_normalized "a//b"))
    (call println_bool (call is_normalized "a/c"))
    (call println_bool (call is_normalized ""))
    (call println_bool (call is_normalized nul))
    (return (const u32 0))))
''')
expected = b"a/c\n/c\n../../a\n/a\n.\n.\n/\nfb\nfb\n\n\nfalse\ntrue\nfalse\nfalse\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "pathnorm"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout)
    print(ri.stderr.decode()); print(rn.stderr.decode()); sys.exit(1)
print("path normalize smoke ok")
