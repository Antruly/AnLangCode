#!/usr/bin/env python3
"""Verify result-style std.fs APIs on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlfsres-"))
path = tmp / "res.txt"
missing = tmp / "missing.txt"
src = tmp / "fsres.anl"
src.write_text(f'''(anl 1 (module fsrestest)
  (import "{ROOT}/lib/std/fs.anl" (only write_file_result read_file_result open_result remove_result error_name))
  (import "{ROOT}/lib/std/io.anl" (only println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_i64 (match (call write_file_result "{path}" "hello")
      (ok v) (select v (const i64 1) (const i64 0))
      (err e) e))
    (call println_string (match (call read_file_result "{path}")
      (ok v) v
      (err e) (call error_name e)))
    (call println_string (match (call read_file_result "{missing}")
      (ok v) v
      (err e) (call error_name e)))
    (call println_string (match (call open_result "{missing}" "rb")
      (ok v) "opened"
      (err e) (call error_name e)))
    (call println_i64 (match (call remove_result "{path}")
      (ok v) (select v (const i64 1) (const i64 0))
      (err e) e))
    (return (const u32 0))))
''')
expected = b"1\nhello\nENOENT\nENOENT\n1\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "fsres"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); print(rn.stderr.decode()); sys.exit(1)
print("fs result smoke ok")
