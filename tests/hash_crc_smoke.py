#!/usr/bin/env python3
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlcrc-"))
src = tmp / "crc.anl"
src.write_text(f'''(anl 1 (module crctest)
  (import "{ROOT}/lib/std/hash.anl" (only crc32))
  (import "{ROOT}/lib/std/io.anl" (only println_u32))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_u32 (call crc32 ""))
    (call println_u32 (call crc32 "123456789"))
    (call println_u32 (call crc32 "The quick brown fox jumps over the lazy dog"))
    (call println_u32 (call crc32 "hello anlang"))
    (return (const u32 0))))
''')
expected = b"0\n3421780262\n1095738169\n907392395\n"
ri = subprocess.run([str(CLI), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "crcbin"
rb = subprocess.run([str(CLI), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("hash crc smoke ok")
