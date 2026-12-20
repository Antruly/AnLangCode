#!/usr/bin/env python3
"""Verify std.strmap string-keyed open-addressing hash map on interpreter and native backends."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlstrmap-"))
src = tmp / "strmap.anl"
src.write_text(f'''(anl 1 (module strmaptest)
  (import "{ROOT}/lib/std/strmap.anl"
    (only new len put get_or contains remove clear free))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/lib/std/string.anl" (only format_u64 concat println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    ; minimum capacity and empty string key
    (let m0 (call new (const u64 0)))
    (call assert_true (gt m0 (const i64 0)))
    (call assert_eq_u64 (call len m0) (const u64 0))
    (call assert_true (call put m0 "" (const i64 11)))
    (call assert_true (call contains m0 ""))
    (call assert_eq_i64 (call get_or m0 "" (const i64 -1)) (const i64 11))
    (call free m0)

    ; invalid / too-large capacities fail cleanly
    (call assert_eq_i64 (call new (const u64 1048577)) (const i64 0))
    (call assert_eq_i64 (call new (const u64 18446744073709551615)) (const i64 0))

    ; basic put/get/contains, empty string, binary bytes and UTF-8
    (let m (call new (const u64 8)))
    (call assert_true (gt m (const i64 0)))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -7)) (const i64 -7))
    (call assert_true (call put m "alpha" (const i64 1)))
    (call assert_true (call put m "beta" (const i64 2)))
    (call assert_true (call put m "gamma" (const i64 -3)))
    (call assert_true (call put m "" (const i64 4)))
    (let b (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len b (const u64 5)))
    (call assert_true (bytes.set_u8 b (const u64 0) (const u32 65)))
    (call assert_true (bytes.set_u8 b (const u64 1) (const u32 0)))
    (call assert_true (bytes.set_u8 b (const u64 2) (const u32 255)))
    (call assert_true (bytes.set_u8 b (const u64 3) (const u32 67)))
    (call assert_true (bytes.set_u8 b (const u64 4) (const u32 0)))
    (let bin (bytes.slice_to_string b (const u64 0) (const u64 5)))
    (bytes.free b)
    (call assert_true (call put m bin (const i64 321)))
    (call assert_true (call put m "caf\\u{{e9}}" (const i64 9)))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 1))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 2))
    (call assert_eq_i64 (call get_or m "gamma" (const i64 -1)) (const i64 -3))
    (call assert_eq_i64 (call get_or m "" (const i64 -1)) (const i64 4))
    (call assert_eq_i64 (call get_or m bin (const i64 -1)) (const i64 321))
    (call assert_eq_i64 (call get_or m "caf\\u{{e9}}" (const i64 -1)) (const i64 9))
    (call assert_true (call contains m "alpha"))
    (call assert_true (call contains m bin))
    (call assert_false (call contains m "A"))

    ; update existing key keeps length
    (call assert_true (call put m "alpha" (const i64 42)))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 42))

    ; remove, tombstone and re-put
    (call assert_true (call remove m "beta"))
    (call assert_eq_u64 (call len m) (const u64 5))
    (call assert_false (call contains m "beta"))
    (call assert_eq_i64 (call get_or m "beta" (const i64 999)) (const i64 999))
    (call assert_false (call remove m "beta"))
    (call assert_true (call put m "beta" (const i64 22)))
    (call assert_eq_u64 (call len m) (const u64 6))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 22))

    ; clear resets entries and tombstones while keeping capacity
    (call assert_true (call clear m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call contains m "alpha"))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -5)) (const i64 -5))
    (call assert_true (call put m "alpha" (const i64 77)))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 77))
    (call free m)

    ; growth across 120 keys
    (let g (call new (const u64 8)))
    (call assert_true (gt g (const i64 0)))
    (let i (const u64 0))
    (while (lt i (const u64 120)) (do
      (let ks (call format_u64 i))
      (let key (call concat "k" ks))
      (call assert_true (call put g key (cast wrap i64 (mul i (const u64 7)))))
      (set i (add i (const u64 1)))))
    (call assert_eq_u64 (call len g) (const u64 120))
    (set i (const u64 0))
    (while (lt i (const u64 120)) (do
      (let ks2 (call format_u64 i))
      (let key2 (call concat "k" ks2))
      (call assert_true (call contains g key2))
      (call assert_eq_i64 (call get_or g key2 (const i64 -1))
        (cast wrap i64 (mul i (const u64 7))))
      (set i (add i (const u64 1)))))
    (call free g)

    ; invalid handles are safe
    (call assert_eq_u64 (call len (const i64 0)) (const u64 0))
    (call assert_false (call put (const i64 0) "a" (const i64 1)))
    (call assert_eq_i64 (call get_or (const i64 0) "a" (const i64 5)) (const i64 5))
    (call assert_false (call contains (const i64 0) "a"))
    (call assert_false (call remove (const i64 0) "a"))
    (call assert_false (call clear (const i64 0)))
    (call free (const i64 0))
    (call assert_eq_u64 (call len (const i64 -1)) (const u64 0))
    (call assert_false (call put (const i64 -1) "a" (const i64 1)))
    (call assert_eq_i64 (call get_or (const i64 -1) "a" (const i64 6)) (const i64 6))
    (call assert_false (call contains (const i64 -1) "a"))
    (call assert_false (call remove (const i64 -1) "a"))
    (call assert_false (call clear (const i64 -1)))
    (call free (const i64 -1))

    (call println_string "strmap smoke ok")
    (return (const u32 0))))
''')
expected = b"strmap smoke ok\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "strmap"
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
print("strmap smoke ok")
