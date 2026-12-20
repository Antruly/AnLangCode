#!/usr/bin/env python3
"""Smoke-test stdin, file I/O, program args and environment across both backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlio-"))
path = tmp / "io.txt"
src = tmp / "io.anl"
src.write_text(f'''(anl 1 (module iotest)
  (import "{ROOT}/lib/std/io.anl" (only stdin_read_line stdin_read stdin_read_all println_bool println_i64 println_u64))
  (import "{ROOT}/lib/std/fs.anl" (only write_file append_file read_file open_read read seek_set close copy_file size remove read_file_or mkdir rmdir last_error))
  (import "{ROOT}/lib/std/string.anl" (only concat println_string))
  (import "{ROOT}/lib/std/args.anl" (only count (get aget)))
  (import "{ROOT}/lib/std/env.anl" (only (get eget) has set unset))
  (fn main (params) (ret u32) (effects io)
    (call println_bool (call write_file "{path}" "abc"))
    (call println_bool (call append_file "{path}" "def"))
    (let s (call read_file "{path}"))
    (call println_string (call concat "FILE=" s))
    (drop s)
    (let fd (call open_read "{path}"))
    (call println_i64 (call seek_set fd (const i64 2)))
    (let part (call read fd (const u64 3)))
    (call println_string (call concat "PART=" part))
    (call println_i64 (call close fd))
    (drop part)
    (call println_bool (call copy_file "{path}" "{tmp}/copy.txt"))
    (call println_i64 (call size "{tmp}/copy.txt"))
    (call println_bool (call remove "{tmp}/copy.txt"))
    (call println_bool (call mkdir "{tmp}/subdir"))
    (call println_bool (call rmdir "{tmp}/subdir"))
    (let orv (call read_file_or "{tmp}/missing.txt" "missing"))
    (call println_string (call concat "OR=" orv))
    (drop orv)
    (call println_i64 (call last_error))
    (let l1 (call stdin_read_line))
    (call println_string (call concat "L1=" l1))
    (drop l1)
    (let l2 (call stdin_read_line))
    (call println_string (call concat "L2=" l2))
    (drop l2)
    (let rest (call stdin_read_all))
    (call println_string (call concat "REST=" rest))
    (drop rest)
    (call println_u64 (call count))
    (let a0 (call aget (const u64 0)))
    (call println_string (call concat "A0=" a0))
    (drop a0)
    (let a1 (call aget (const u64 1)))
    (call println_string (call concat "A1=" a1))
    (drop a1)
    (let a2 (call aget (const u64 5)))
    (call println_string (call concat "A2=" a2))
    (drop a2)
    (let ev (call eget "ANLANG_TEST_ENV"))
    (call println_string (call concat "ENV=" ev))
    (drop ev)
    (call println_bool (call has "ANLANG_TEST_ENV"))
    (call println_bool (call has "ANLANG_MISSING_ENV"))
    (call println_bool (call set "ANLANG_SET_ENV" "hello"))
    (let sv (call eget "ANLANG_SET_ENV"))
    (call println_string (call concat "SET=" sv))
    (drop sv)
    (call println_bool (call unset "ANLANG_SET_ENV"))
    (call println_bool (call has "ANLANG_SET_ENV"))
    (return (const u32 0))))
''')
inp = b"first line\r\nsecond\nabcdefREST"
expected = (b"true\ntrue\nFILE=abcdef\n2\nPART=cde\n0\n"
            b"true\n6\ntrue\ntrue\ntrue\nOR=missing\n2\nL1=first line\nL2=second\nREST=abcdefREST\n"
            b"2\nA0=alpha\nA1=beta\nA2=\nENV=world\ntrue\nfalse\ntrue\nSET=hello\ntrue\nfalse\n")
env = dict(os.environ)
env["ANLANG_TEST_ENV"] = "world"
r1 = subprocess.run([str(ANLANG), "run", str(src), "--", "alpha", "beta"], cwd=str(ROOT), input=inp,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
out1 = r1.stdout
if out1 == expected + b"0\n":
    out1 = expected
exe = tmp / "io"
r2 = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if r1.returncode != 0 or r2.returncode != 0:
    print(r1.stderr.decode("utf-8", "replace")); print(r2.stderr.decode("utf-8", "replace")); sys.exit(1)
r3 = subprocess.run([str(exe), "alpha", "beta"], cwd=str(ROOT), input=inp,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if r3.returncode != 0 or out1 != expected or r3.stdout != expected:
    print("interpreter:", out1); print("native:", r3.stdout); print("expected:", expected); sys.exit(1)
print("io smoke ok")
