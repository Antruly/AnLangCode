#!/usr/bin/env python3
"""Verify std.vec64 dynamic u64 vector on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlvec64-"))
src = tmp / "vec64.anl"
src.write_text(f'''(anl 1 (module vec64test)
  (import "{ROOT}/lib/std/vec64.anl"
    (only new len capacity push pop get_or set clear reserve free))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    (let v (call new (const u64 4)))
    (call assert_true (gt v (const i64 0)))
    (call assert_eq_u64 (call capacity v) (const u64 8))
    (call assert_eq_u64 (call len v) (const u64 0))
    (call assert_eq_u64 (call pop v (const u64 777)) (const u64 777))
    (call assert_eq_u64 (call get_or v (const u64 0) (const u64 888)) (const u64 888))

    (let i (const u64 0))
    (while (lt i (const u64 10)) (do
      (call assert_true (call push v (add i (const u64 1))))
      (set i (add i (const u64 1)))))
    (call assert_eq_u64 (call len v) (const u64 10))
    (set i (const u64 0))
    (while (lt i (const u64 10)) (do
      (call assert_eq_u64 (call get_or v i (const u64 0)) (add i (const u64 1)))
      (set i (add i (const u64 1)))))
    (call assert_eq_u64 (call get_or v (const u64 10) (const u64 999)) (const u64 999))

    (call assert_true (call set v (const u64 3) (const u64 42)))
    (call assert_eq_u64 (call get_or v (const u64 3) (const u64 0)) (const u64 42))
    (call assert_false (call set v (const u64 10) (const u64 1)))
    (call assert_false (call set v (const u64 99) (const u64 1)))

    (set i (const u64 0))
    (while (lt i (const u64 10)) (do
      (let idx (sub (const u64 9) i))
      (let expect (if (eq idx (const u64 3)) (const u64 42) (add idx (const u64 1))))
      (call assert_eq_u64 (call pop v (const u64 555)) expect)
      (set i (add i (const u64 1)))))
    (call assert_eq_u64 (call len v) (const u64 0))
    (call assert_eq_u64 (call pop v (const u64 556)) (const u64 556))

    ; growth past initial capacity with more than 100 values
    (set i (const u64 0))
    (while (lt i (const u64 150)) (do
      (call assert_true (call push v (add (const u64 1000) i)))
      (set i (add i (const u64 1)))))
    (call assert_eq_u64 (call len v) (const u64 150))
    (call assert_true (ge (call capacity v) (const u64 150)))
    (set i (const u64 0))
    (while (lt i (const u64 150)) (do
      (call assert_eq_u64 (call get_or v i (const u64 0))
        (add (const u64 1000) i))
      (set i (add i (const u64 1)))))

    ; reserve raises capacity without changing length or contents
    (let c0 (call capacity v))
    (call assert_true (call reserve v (const u64 400)))
    (call assert_true (ge (call capacity v) (const u64 400)))
    (call assert_true (gt (call capacity v) c0))
    (call assert_eq_u64 (call len v) (const u64 150))
    (call assert_eq_u64 (call get_or v (const u64 149) (const u64 0)) (const u64 1149))
    (call assert_true (call reserve v (const u64 400)))
    (call assert_false (call reserve v (const u64 1048577)))
    (call assert_eq_u64 (call get_or v (const u64 0) (const u64 0)) (const u64 1000))

    ; clear keeps capacity and allows reuse
    (call assert_true (call clear v))
    (call assert_eq_u64 (call len v) (const u64 0))
    (call assert_eq_u64 (call pop v (const u64 444)) (const u64 444))
    (call assert_true (call push v (const u64 9)))
    (call assert_eq_u64 (call len v) (const u64 1))
    (call assert_eq_u64 (call get_or v (const u64 0) (const u64 0)) (const u64 9))

    ; invalid handles are safe
    (call assert_eq_u64 (call len (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call capacity (const i64 0)) (const u64 0))
    (call assert_false (call push (const i64 0) (const u64 1)))
    (call assert_eq_u64 (call pop (const i64 0) (const u64 71)) (const u64 71))
    (call assert_eq_u64 (call get_or (const i64 0) (const u64 0) (const u64 72)) (const u64 72))
    (call assert_false (call set (const i64 0) (const u64 0) (const u64 1)))
    (call assert_false (call clear (const i64 0)))
    (call assert_false (call reserve (const i64 0) (const u64 16)))
    (call free (const i64 0))

    (call assert_eq_u64 (call len (const i64 -1)) (const u64 0))
    (call assert_eq_u64 (call capacity (const i64 -1)) (const u64 0))
    (call assert_false (call push (const i64 -1) (const u64 1)))
    (call assert_eq_u64 (call pop (const i64 -1) (const u64 73)) (const u64 73))
    (call assert_eq_u64 (call get_or (const i64 -1) (const u64 0) (const u64 74)) (const u64 74))
    (call assert_false (call set (const i64 -1) (const u64 0) (const u64 1)))
    (call assert_false (call clear (const i64 -1)))
    (call assert_false (call reserve (const i64 -1) (const u64 16)))
    (call free (const i64 -1))

    (call free v)
    (call println_string "vec64 smoke ok")
    (return (const u32 0))))
''')
expected = b"vec64 smoke ok\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "vec64"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print("interp stderr:", ri.stderr.decode())
    print("build stderr:", rb.stderr.decode())
    sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
nerr = rn.stderr.decode("utf-8", "replace")
if (rn.returncode != 0 or out != expected or rn.stdout != expected
        or "LeakSanitizer" in nerr or "ERROR: AddressSanitizer" in nerr):
    print("interp:", out)
    print("native:", rn.stdout)
    print("native stderr:", nerr)
    print("interp stderr:", ri.stderr.decode())
    sys.exit(1)
if ri.stderr:
    print("interp diagnostics:", ri.stderr.decode())
    sys.exit(1)
print("vec64 smoke ok")
