#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlfswalk-"))
data = tmp / "data"; (data / "dir" / "sub").mkdir(parents=True)
(data / "a.txt").write_text("a")
(data / "dir" / "b.txt").write_text("b")
(data / "dir" / "sub" / "c.txt").write_text("c")
src = tmp / "walk.anl"
src.write_text(f'''(anl 1 (module fswalktest)
  (import "{ROOT}/lib/std/fs.anl" (only walk walk_or))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call walk "{data}" (const u32 0) (const u32 100)))
    (call println_string (call walk "{data}" (const u32 1) (const u32 100)))
    (call println_string (call walk "{data}" (const u32 2) (const u32 100)))
    (call println_string (call walk_or "{data}" (const u32 2) (const u32 2) "fb"))
    (call println_string (call walk_or "{data}/missing" (const u32 2) (const u32 100) "fb2"))
    (return (const u32 0))))
''')
expected = b"a.txt\ndir\na.txt\ndir\ndir/b.txt\ndir/sub\na.txt\ndir\ndir/b.txt\ndir/sub\ndir/sub/c.txt\nfb\nfb2\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "walkbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("fs walk smoke ok")
