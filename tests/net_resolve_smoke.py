#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlresolve-"))
src = tmp / "resolve.anl"
src.write_text(f'''(anl 1 (module resolvetest)
  (import "{ROOT}/lib/std/net.anl" (only resolve resolve_or))
  (import "{ROOT}/lib/std/string.anl" (only equals println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call equals (call resolve_or "localhost" "fb") "127.0.0.1"))
    (call println_bool (call equals (call resolve "localhost") "127.0.0.1"))
    (call println_string (call resolve_or "" "fb"))
    (return (const u32 0))))
''')
expected = b"true\ntrue\nfb\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "resolvebin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("net resolve smoke ok")
