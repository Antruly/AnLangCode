#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlzlib-"))
src = tmp / "zlib.anl"
src.write_text(f'''(anl 1 (module zlibtest)
  (import "{ROOT}/lib/std/zlib.anl" (only compress decompress decompress_or gzip_compress gzip_decompress gzip_decompress_or))
  (import "{ROOT}/lib/std/string.anl" (only equals length println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64))
  (fn main (params) (ret u32) (effects io alloc)
    (let orig "hello hello hello anlang zlib runtime hello!")
    (let comp (call compress orig (const i64 6)))
    (call println_bool (gt (call length comp) (const u64 0)))
    (let back (call decompress comp (const u64 1024)))
    (call println_bool (call equals back orig))
    (call println_bool (call equals (call decompress_or "bad data" (const u64 1024) "fb") "fb"))
    (call println_bool (call equals (call decompress_or comp (const u64 4) "small") "small"))
    (let gz (call gzip_compress orig (const i64 6)))
    (call println_bool (eq (str.byte_at gz (const u64 0)) (const u8 31)))
    (call println_bool (eq (str.byte_at gz (const u64 1)) (const u8 139)))
    (call println_bool (call equals (call gzip_decompress gz (const u64 1024)) orig))
    (call println_bool (call equals (call gzip_decompress_or "bad" (const u64 1024) "fb") "fb"))
    (call println_bool (call equals (call gzip_decompress_or gz (const u64 4) "small") "small"))
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "zlibbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if out != expected or rn.stdout != expected:
    print(out, rn.stdout, rn.stderr.decode()); sys.exit(1)
print("zlib smoke ok")
