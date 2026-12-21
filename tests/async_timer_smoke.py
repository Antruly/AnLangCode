#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
_inc = str(ROOT / "lib")
_old = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old}" if _old else _inc
tmp = Path(tempfile.mkdtemp(prefix="anltimer-"))
src = tmp / "timer.anl"
src.write_text(f'''(anl 1 (module timertest)
  (import "{ROOT}/lib/std/async.anl" (only new add remove wait ready_handle ready_events timer_new timer_read timer_close read_event (close async_close)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (let tm (call timer_new (const i64 20) (const i64 0)))
    (call println_bool (gt lp (const i64 0)))
    (call println_bool (gt tm (const i64 0)))
    (call println_bool (call add lp tm (call read_event)))
    (call println_i64 (call wait lp (const i64 1000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) tm))
    (call println_bool (gt (call timer_read tm) (const i64 0)))
    (call println_bool (call remove lp tm))
    (call println_i64 (call wait lp (const i64 20)))
    (call timer_close tm)
    (call async_close lp)
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\n1\ntrue\ntrue\ntrue\n0\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "timerbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("async timer smoke ok")
