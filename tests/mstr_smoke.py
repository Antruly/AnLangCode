#!/usr/bin/env python3
"""Verify the std.mstr pool and minimum mutable-string surface on both backends."""
import os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


s64 = "0123456789" * 6 + "abcd"
s100 = "0123456789" * 10
chunk = "a" * 16384

tmp = Path(tempfile.mkdtemp(prefix="anlmstr-"))
src = tmp / "mstr_smoke.anl"
src.write_text(f'''(anl 1 (module mstr_smoke_test)
  (import "{ROOT}/anlang/lib/std/mstr.anl"
    (only pool_new pool_destroy pool_live is_live new with_cap len capacity
          append append_byte append_slice clear reset reuse free))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_u64 println_bool))

  (fn content
    (params (pool i64) (h u64)) (ret string) (effects alloc)
    (let low (band h (const u64 4294967295)))
    (let slot (sub low (const u64 1)))
    (let so (add (const u64 64) (mul slot (const u64 32))))
    (let data (cast wrap i64
      (bytes.load_u64_le pool (add so (const u64 8)) (const u64 0))))
    (return (bytes.to_string data)))

  (fn check_bad
    (params (pool i64) (h u64)) (ret unit) (effects alloc abort)
    (call assert_false (call is_live pool h))
    (call assert_eq_u64 (call len pool h) (const u64 0))
    (call assert_eq_u64 (call capacity pool h) (const u64 0))
    (call assert_false (call append pool h "x"))
    (call assert_false (call append_byte pool h (const u32 65)))
    (call assert_false (call append_slice pool h "abc" (const u64 0) (const u64 1)))
    (call assert_false (call append_slice pool h "abc" (const u64 5) (const u64 1)))
    (call assert_false (call clear pool h))
    (call assert_false (call reset pool h))
    (call assert_false (call reuse pool h))
    (call assert_false (call free pool h))
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    ; pool_new clamping, invalid pool sentinels and forged pool handles
    (let pz (call pool_new (const u64 0)))
    (call assert_true (gt pz (const i64 0)))
    (call assert_eq_u64 (call pool_live pz) (const u64 0))
    (call assert_eq_i64 (call pool_new (const u64 1048577)) (const i64 0))
    (let z1 (call new pz)) (let z2 (call new pz))
    (let z3 (call new pz)) (let z4 (call new pz))
    (let z5 (call new pz)) (let z6 (call new pz))
    (let z7 (call new pz)) (let z8 (call new pz))
    (call assert_eq_u64 (call pool_live pz) (const u64 8))
    (call assert_eq_u64 (call new pz) (const u64 0))
    (call assert_eq_u64 (call pool_live pz) (const u64 8))
    (call assert_true (call pool_destroy pz))
    (let p3 (call pool_new (const u64 3)))
    (call assert_true (gt p3 (const i64 0)))
    (call println_string "pool_new ok")

    (call assert_eq_u64 (call pool_live (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call pool_live (const i64 -1)) (const u64 0))
    (call assert_false (call is_live (const i64 0) (const u64 1)))
    (call assert_eq_u64 (call new (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call with_cap (const i64 0) (const u64 8)) (const u64 0))
    (call assert_false (call append (const i64 0) (const u64 1) "x"))
    (call assert_false (call append_byte (const i64 0) (const u64 1) (const u32 65)))
    (call assert_false (call append_slice (const i64 0) (const u64 1) "x" (const u64 0) (const u64 1)))
    (call assert_eq_u64 (call len (const i64 0) (const u64 1)) (const u64 0))
    (call assert_eq_u64 (call capacity (const i64 0) (const u64 1)) (const u64 0))
    (call assert_false (call clear (const i64 0) (const u64 1)))
    (call assert_false (call reset (const i64 0) (const u64 1)))
    (call assert_false (call reuse (const i64 0) (const u64 1)))
    (call assert_false (call free (const i64 0) (const u64 1)))
    (call assert_false (call pool_destroy (const i64 0)))
    (call assert_false (call pool_destroy (const i64 -1)))
    (let fake (bytes.new (const u64 64)))
    (call assert_true (gt fake (const i64 0)))
    (call assert_false (call pool_destroy fake))
    (bytes.free fake)
    (call println_string "invalid_pool ok")

    ; new/with_cap/len/capacity
    (let p0 (call pool_new (const u64 0)))
    (call assert_true (gt p0 (const i64 0)))
    (let h (call new p0))
    (call assert_true (ne h (const u64 0)))
    (call assert_true (call is_live p0 h))
    (call assert_eq_u64 (call len p0 h) (const u64 0))
    (call assert_eq_u64 (call capacity p0 h) (const u64 64))
    (let hz (call with_cap p0 (const u64 0)))
    (call assert_eq_u64 (call capacity p0 hz) (const u64 64))
    (let hs (call with_cap p0 (const u64 3)))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 8))
    (let hc (call with_cap p0 (const u64 100)))
    (call assert_eq_u64 (call capacity p0 hc) (const u64 100))
    (call assert_eq_u64 (call with_cap p0 (const u64 16777217)) (const u64 0))
    (call assert_eq_u64 (call pool_live p0) (const u64 4))
    (call println_string "create ok")

    ; append, append_byte masking, append_slice clamping and growth
    (call assert_true (call append p0 hs ""))
    (call assert_eq_u64 (call len p0 hs) (const u64 0))
    (call assert_true (call append p0 hs "abc"))
    (call assert_eq_u64 (call len p0 hs) (const u64 3))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 8))
    (call assert_true (call append_byte p0 hs (const u32 321)))
    (call assert_eq_u64 (call len p0 hs) (const u64 4))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 8))
    (call println_string (call content p0 hs))
    (call assert_true (call append_slice p0 hs "hello world" (const u64 0) (const u64 5)))
    (call assert_eq_u64 (call len p0 hs) (const u64 9))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 16))
    (call println_string (call content p0 hs))
    (call assert_true (call append_slice p0 hs "hello world" (const u64 11) (const u64 20)))
    (call assert_eq_u64 (call len p0 hs) (const u64 9))
    (call assert_true (call append_slice p0 hs "hello world" (const u64 5) (const u64 5)))
    (call assert_eq_u64 (call len p0 hs) (const u64 9))
    (call assert_true (call append_slice p0 hs "hello world" (const u64 7) (const u64 3)))
    (call assert_eq_u64 (call len p0 hs) (const u64 9))
    (call assert_true (call append_slice p0 hs "" (const u64 0) (const u64 100)))
    (call assert_eq_u64 (call len p0 hs) (const u64 9))
    (call assert_true (call append_slice p0 hs "XY" (const u64 1) (const u64 99)))
    (call assert_eq_u64 (call len p0 hs) (const u64 10))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 16))
    (call println_string (call content p0 hs))
    (call assert_true (call append_slice p0 hs "XYZ" (const u64 0) (const u64 0)))
    (call assert_eq_u64 (call len p0 hs) (const u64 10))
    (call println_string "append ok")

    ; growth across doubling boundaries
    (let hg (call with_cap p0 (const u64 8)))
    (call assert_true (call append p0 hg "12345678"))
    (call assert_eq_u64 (call len p0 hg) (const u64 8))
    (call assert_eq_u64 (call capacity p0 hg) (const u64 8))
    (call assert_true (call append p0 hg "9"))
    (call assert_eq_u64 (call len p0 hg) (const u64 9))
    (call assert_eq_u64 (call capacity p0 hg) (const u64 16))
    (call assert_true (call append p0 hg "abcdefg"))
    (call assert_eq_u64 (call len p0 hg) (const u64 16))
    (call assert_eq_u64 (call capacity p0 hg) (const u64 16))
    (call assert_true (call append_byte p0 hg (const u32 90)))
    (call assert_eq_u64 (call len p0 hg) (const u64 17))
    (call assert_eq_u64 (call capacity p0 hg) (const u64 32))
    (call println_string (call content p0 hg))
    (call assert_true (call append p0 h "{s64}"))
    (call assert_eq_u64 (call len p0 h) (const u64 64))
    (call assert_eq_u64 (call capacity p0 h) (const u64 64))
    (call assert_true (call append_byte p0 h (const u32 66)))
    (call assert_eq_u64 (call len p0 h) (const u64 65))
    (call assert_eq_u64 (call capacity p0 h) (const u64 128))
    (call assert_true (call append p0 hc "{s100}"))
    (call assert_eq_u64 (call len p0 hc) (const u64 100))
    (call assert_eq_u64 (call capacity p0 hc) (const u64 100))
    (call assert_true (call append p0 hc "!"))
    (call assert_eq_u64 (call len p0 hc) (const u64 101))
    (call assert_eq_u64 (call capacity p0 hc) (const u64 200))
    (call println_string "growth ok")

    ; clear/reset/reuse keep capacity and generation
    (call assert_true (call clear p0 hs))
    (call assert_eq_u64 (call len p0 hs) (const u64 0))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 16))
    (call assert_true (call is_live p0 hs))
    (call println_string (call content p0 hs))
    (call assert_true (call append p0 hs "xy"))
    (call assert_eq_u64 (call len p0 hs) (const u64 2))
    (call assert_true (call reset p0 hs))
    (call assert_eq_u64 (call len p0 hs) (const u64 0))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 16))
    (call assert_true (call append p0 hs "z"))
    (call assert_true (call reuse p0 hs))
    (call assert_eq_u64 (call len p0 hs) (const u64 0))
    (call assert_eq_u64 (call capacity p0 hs) (const u64 16))
    (call assert_true (call is_live p0 hs))
    (call println_string "clear_reset_reuse ok")

    ; free, stale handle rejection on every operation, slot reuse with new generation
    (let hf (call with_cap p0 (const u64 8)))
    (call assert_true (call append p0 hf "dead"))
    (let live_before (call pool_live p0))
    (call assert_true (call free p0 hf))
    (call assert_eq_u64 (call pool_live p0) (sub live_before (const u64 1)))
    (call assert_false (call is_live p0 hf))
    (call assert_eq_u64 (call len p0 hf) (const u64 0))
    (call assert_eq_u64 (call capacity p0 hf) (const u64 0))
    (call assert_false (call append p0 hf "x"))
    (call assert_false (call append_byte p0 hf (const u32 65)))
    (call assert_false (call append_slice p0 hf "abc" (const u64 0) (const u64 1)))
    (call assert_false (call append_slice p0 hf "abc" (const u64 5) (const u64 1)))
    (call assert_false (call clear p0 hf))
    (call assert_false (call reset p0 hf))
    (call assert_false (call reuse p0 hf))
    (call assert_false (call free p0 hf))
    (let hf2 (call new p0))
    (call assert_true (ne hf2 (const u64 0)))
    (call assert_eq_u64 (band hf2 (const u64 4294967295))
      (band hf (const u64 4294967295)))
    (call assert_eq_u64 (shr hf2 (const u64 32))
      (add (shr hf (const u64 32)) (const u64 1)))
    (call assert_true (call is_live p0 hf2))
    (call assert_eq_u64 (call len p0 hf2) (const u64 0))
    (call assert_eq_u64 (call capacity p0 hf2) (const u64 64))
    (call assert_false (call is_live p0 hf))
    (call assert_false (call append p0 hf "x"))
    (call println_string "free_stale ok")

    ; forged handles: wrong generation, slot out of range, zero low bits, zero generation
    (let good (call new p3))
    (call assert_true (call is_live p3 good))
    (let good_low (band good (const u64 4294967295)))
    (let good_gen (shr good (const u64 32)))
    (let wrong_gen (bor (shl (add good_gen (const u64 1)) (const u64 32)) good_low))
    (let bad_slot (bor (shl good_gen (const u64 32)) (const u64 9)))
    (let bad_low (bor (shl good_gen (const u64 32)) (const u64 0)))
    (let bad_gen0 (bor (shl (const u64 0) (const u64 32)) (const u64 1)))
    (call check_bad p3 wrong_gen)
    (call check_bad p3 bad_slot)
    (call check_bad p3 bad_low)
    (call check_bad p3 bad_gen0)
    (call check_bad p3 (const u64 0))
    (call println_string "forged ok")

    ; pool full keeps live count and rejects creation without consuming a slot
    (let f2 (call new p3)) (let f3 (call new p3))
    (let f4 (call new p3)) (let f5 (call new p3))
    (let f6 (call new p3)) (let f7 (call new p3))
    (let f8 (call new p3))
    (call assert_eq_u64 (call pool_live p3) (const u64 8))
    (call assert_eq_u64 (call new p3) (const u64 0))
    (call assert_eq_u64 (call with_cap p3 (const u64 4)) (const u64 0))
    (call assert_eq_u64 (call pool_live p3) (const u64 8))
    (call assert_true (call free p3 good))
    (call assert_eq_u64 (call pool_live p3) (const u64 7))
    (call assert_false (call is_live p3 good))
    (let hre (call new p3))
    (call assert_true (call is_live p3 hre))
    (call assert_eq_u64 (call pool_live p3) (const u64 8))
    (call assert_eq_u64 (band hre (const u64 4294967295)) good_low)
    (call assert_eq_u64 (shr hre (const u64 32))
      (add good_gen (const u64 1)))
    (call assert_true (call pool_destroy p3))
    (call println_string "pool_full ok")

    ; pool_destroy releases live data buffers with no leaks
    (let pd (call pool_new (const u64 8)))
    (let d1 (call new pd))
    (let d2 (call with_cap pd (const u64 32)))
    (call assert_true (call append pd d1 "hello"))
    (call assert_true (call append pd d2 "world"))
    (call assert_eq_u64 (call pool_live pd) (const u64 2))
    (call assert_true (call pool_destroy pd))
    (call assert_true (call pool_destroy p0))
    (call println_string "pool_destroy ok")

    ; 16 MiB hard cap: fill exactly, reject further growth without changing state
    (let pbig (call pool_new (const u64 1)))
    (let hbig (call with_cap pbig (const u64 16777216)))
    (call assert_true (call is_live pbig hbig))
    (call assert_eq_u64 (call len pbig hbig) (const u64 0))
    (call assert_eq_u64 (call capacity pbig hbig) (const u64 16777216))
    (let chunk "{chunk}")
    (let i (const u64 0))
    (let ok (const bool true))
    (while (and ok (lt i (const u64 1024))) (do
      (set ok (call append_slice pbig hbig chunk (const u64 0) (const u64 16384)))
      (set i (add i (const u64 1)))))
    (call assert_true ok)
    (call assert_eq_u64 (call len pbig hbig) (const u64 16777216))
    (call assert_eq_u64 (call capacity pbig hbig) (const u64 16777216))
    (let lowbig (band hbig (const u64 4294967295)))
    (let sobig (add (const u64 64)
      (mul (sub lowbig (const u64 1)) (const u64 32))))
    (let dbig (cast wrap i64
      (bytes.load_u64_le pbig (add sobig (const u64 8)) (const u64 0))))
    (call assert_eq_u64 (cast wrap u64
      (bytes.get_u8 dbig (const u64 0) (const u32 0))) (const u64 97))
    (call assert_eq_u64 (cast wrap u64
      (bytes.get_u8 dbig (const u64 16777215) (const u32 0))) (const u64 97))
    (call assert_false (call append pbig hbig "x"))
    (call assert_false (call append_byte pbig hbig (const u32 120)))
    (call assert_false (call append_slice pbig hbig "x" (const u64 0) (const u64 1)))
    (call assert_eq_u64 (call len pbig hbig) (const u64 16777216))
    (call assert_eq_u64 (call capacity pbig hbig) (const u64 16777216))
    (call assert_true (call is_live pbig hbig))
    (call assert_eq_u64 (cast wrap u64
      (bytes.get_u8 dbig (const u64 16777215) (const u32 0))) (const u64 97))
    (call assert_true (call free pbig hbig))
    (call assert_eq_u64 (call pool_live pbig) (const u64 0))
    (call assert_true (call pool_destroy pbig))
    (call println_string "bigcap ok")

    (call println_string "mstr smoke ok")
    (return (const u32 0))))
''')

expected = b"""pool_new ok
invalid_pool ok
create ok
abcA
abcAhello
abcAhelloY
append ok
123456789abcdefgZ
growth ok

clear_reset_reuse ok
free_stale ok
forged ok
pool_full ok
pool_destroy ok
bigcap ok
mstr smoke ok
"""

checked = run([str(ANLANG), "check", str(src)])
if checked.returncode != 0 or checked.stderr.strip():
    fail("mstr: check failed", checked.stdout, checked.stderr)

interp = run([str(ANLANG), "run", str(src)])
iout = interp.stdout
if iout == expected + b"0\n":
    iout = expected
if interp.returncode != 0 or interp.stderr.strip():
    fail("mstr: interpreter failed",
         f"rc={interp.returncode}", f"stdout={iout!r}",
         f"stderr={interp.stderr!r}")
if iout != expected:
    fail("mstr: interpreter output mismatch",
         f"stdout={iout!r}", f"expected={expected!r}")

exe = tmp / "mstr_smoke"
built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
if built.returncode != 0 or built.stderr.strip():
    fail("mstr: native build failed", built.stdout, built.stderr)

native = run([str(exe)], env=asan_env())
check_sanitizer("mstr", native.stderr)
nout = native.stdout
if nout == expected + b"0\n":
    nout = expected
if native.returncode != 0 or native.stderr.strip():
    fail("mstr: native failed",
         f"rc={native.returncode}", f"stdout={nout!r}",
         f"stderr={native.stderr!r}")
if nout != iout:
    fail("mstr: interpreter/native stdout mismatch",
         f"interpreter={iout!r}", f"native={nout!r}")

print("mstr smoke ok")
