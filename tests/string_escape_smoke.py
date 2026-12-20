#!/usr/bin/env python3
"""Verify unicode string escapes survive import rewriting and both backends."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlescape-"))
src = tmp / "escape.anl"
src.write_text(f'''(anl 1 (module escapetest)
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io)
    (print "\\u{{1b}}[2J")
    (call println_string "\\u{{41}}\\u{{0a}}")
    (return (const u32 0))))
''')
expected = b"\x1b[2JA\n\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "escape"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0 or out != expected:
    print("interp rc:", ri.returncode, "build rc:", rb.returncode)
    print("interp:", out, "expected:", expected)
    print(ri.stderr.decode("utf-8", "replace")); print(rb.stderr.decode("utf-8", "replace"))
    sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or rn.stdout != expected:
    print("native:", rn.stdout, "expected:", expected); print(rn.stderr.decode("utf-8", "replace")); sys.exit(1)
fmt = tmp / "escape.fmt.anl"
rf = subprocess.run([str(ANLANG), "fmt", str(src), str(fmt)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rf.returncode != 0 or b"\\u{1b}" not in fmt.read_bytes():
    print("fmt failed:", rf.returncode, fmt.read_bytes() if fmt.exists() else b"")
    print(rf.stderr.decode("utf-8", "replace")); sys.exit(1)
rc = subprocess.run([str(ANLANG), "check", str(fmt)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rc.returncode != 0:
    print("fmt check failed:", rc.stdout.decode("utf-8", "replace"), rc.stderr.decode("utf-8", "replace")); sys.exit(1)
print("string escape smoke ok")
