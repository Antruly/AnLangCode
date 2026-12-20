#!/usr/bin/env python3
"""Verify std.path lexical relative_or helper on interpreter and native backends."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlrel-"))
nul_file = tmp / "nul.bin"
nul_file.write_bytes(b"a\x00b")
src = tmp / "pathrel.anl"
src.write_text(f'''(anl 1 (module pathreltest)
  (import "{ROOT}/lib/std/path.anl" (only relative_or))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let nul (call read_file "{nul_file}"))
    (call println_string (call relative_or "/a/b" "/a/b/c" "FB"))
    (call println_string (call relative_or "/a/b" "/a/b" "FB"))
    (call println_string (call relative_or "/a/b" "/a" "FB"))
    (call println_string (call relative_or "/a" "/b" "FB"))
    (call println_string (call relative_or "/" "/a/b" "FB"))
    (call println_string (call relative_or "/a/b" "/" "FB"))
    (call println_string (call relative_or "a/b" "a/b/c" "FB"))
    (call println_string (call relative_or "a" "b" "FB"))
    (call println_string (call relative_or "a/./b/" "a/c/../b/d//" "FB"))
    (call println_string (call relative_or "." "." "FB"))
    (call println_string (call relative_or "/a/../b" "/b" "FB"))
    (call println_string (call relative_or "a/b/" "a/b" "FB"))
    (call println_string (call relative_or "" "a" "FB"))
    (call println_string (call relative_or "a" "" "FB"))
    (call println_string (call relative_or "/a" "b" "FB"))
    (call println_string (call relative_or "a" "/b" "FB"))
    (call println_string (call relative_or "../a" "../a/b" "FB"))
    (call println_string (call relative_or "a" "../../b" "FB"))
    (call println_string (call relative_or nul "a" "FB"))
    (call println_string (call relative_or "a" nul "FB"))
    (return (const u32 0))))
''')
expected = (
    b"c\n.\n..\n../b\na/b\n../..\nc\n../b\nd\n.\n.\n.\n"
    b"FB\nFB\nFB\nFB\nFB\nFB\nFB\nFB\n"
)
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "pathrel"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout)
    print(ri.stderr.decode()); print(rn.stderr.decode()); sys.exit(1)
print("path relative smoke ok")
