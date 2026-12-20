#!/usr/bin/env python3
"""Verify std.process pid/cwd/run_command on interpreter and native."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlproc-"))
src = tmp / "proc.anl"
src.write_text(f'''(anl 1 (module proctest)
  (import "{ROOT}/lib/std/process.anl" (only pid cwd run_command run_ok))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io)
    (call println_bool (gt (call pid) (const u64 0)))
    (let c (call cwd))
    (call println_bool (gt (str.len c) (const u64 0)))
    (drop c)
    (call println_i64 (call run_command "exit 3"))
    (call println_bool (call run_ok "true"))
    (call println_bool (call run_ok "false"))
    (return (const u32 0))))
''')
expected = b"true\ntrue\n3\ntrue\nfalse\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "proc"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); print(rn.stderr.decode()); sys.exit(1)
print("process smoke ok")
