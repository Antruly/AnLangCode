#!/usr/bin/env python3
"""Verify std.mstr slice/view/finish/dup semantics on both backends."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlmstrview-"))
src = tmp / "mstr_view_smoke.anl"
src.write_text(f'''(anl 1 (module mstr_view_smoke_test)
  (import "{ROOT}/anlang/lib/std/mstr.anl"
    (only pool_new pool_destroy pool_live is_live new with_cap len capacity
          append append_byte append_slice clear reset reuse free
          slice view finish dup))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string equals))
  (import "{ROOT}/anlang/lib/std/io.anl" (only println_u64 println_bool))

  (fn check_view_bad
    (params (pool i64) (h u64)) (ret unit) (effects alloc abort)
    ; slice/view/finish/dup all return the empty sentinel "" for invalid,
    ; stale or forged pool/handle inputs.
    (call assert_true (call equals (call slice pool h (const u64 0) (const u64 4)) ""))
    (call assert_true (call equals (call view pool h (const u64 0) (const u64 4)) ""))
    (call assert_true (call equals (call finish pool h) ""))
    (call assert_true (call equals (call dup pool h) ""))
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    ; slice/view clamping edges: full range, partial, len == 0, len beyond
    ; remainder, start at length, start beyond length, empty handle content.
    (let p0 (call pool_new (const u64 8)))
    (call assert_true (gt p0 (const i64 0)))
    (let h1 (call new p0))
    (call assert_true (call append p0 h1 "abcdefghij"))
    (call assert_eq_u64 (call len p0 h1) (const u64 10))

    (let s_full (call slice p0 h1 (const u64 0) (const u64 10)))
    (let v_full (call view p0 h1 (const u64 0) (const u64 10)))
    (call assert_true (call equals s_full v_full))
    (call assert_true (call equals s_full "abcdefghij"))
    (call println_string s_full)
    (call println_string v_full)

    (let s_part (call slice p0 h1 (const u64 2) (const u64 4)))
    (let v_part (call view p0 h1 (const u64 2) (const u64 4)))
    (call assert_true (call equals s_part v_part))
    (call assert_true (call equals s_part "cdef"))
    (call println_string s_part)
    (call println_string v_part)

    (let s_zero (call slice p0 h1 (const u64 3) (const u64 0)))
    (let v_zero (call view p0 h1 (const u64 3) (const u64 0)))
    (call assert_true (call equals s_zero v_zero))
    (call assert_true (call equals s_zero ""))
    (call println_string s_zero)
    (call println_string v_zero)

    (let s_tail (call slice p0 h1 (const u64 7) (const u64 99)))
    (let v_tail (call view p0 h1 (const u64 7) (const u64 99)))
    (call assert_true (call equals s_tail v_tail))
    (call assert_true (call equals s_tail "hij"))
    (call println_string s_tail)
    (call println_string v_tail)

    (let s_at (call slice p0 h1 (const u64 10) (const u64 5)))
    (let v_at (call view p0 h1 (const u64 10) (const u64 5)))
    (call assert_true (call equals s_at v_at))
    (call assert_true (call equals s_at ""))
    (call println_string s_at)
    (call println_string v_at)

    (let s_past (call slice p0 h1 (const u64 99) (const u64 5)))
    (let v_past (call view p0 h1 (const u64 99) (const u64 5)))
    (call assert_true (call equals s_past v_past))
    (call assert_true (call equals s_past ""))
    (call println_string s_past)
    (call println_string v_past)

    (let he (call new p0))
    (call assert_eq_u64 (call len p0 he) (const u64 0))
    (let se (call slice p0 he (const u64 0) (const u64 5)))
    (let ve (call view p0 he (const u64 0) (const u64 5)))
    (call assert_true (call equals se ve))
    (call assert_true (call equals se ""))
    (call assert_true (call equals (call finish p0 he) ""))
    (call assert_true (call equals (call dup p0 he) ""))
    (call println_string se)
    (call println_string ve)
    (call println_string (call finish p0 he))
    (call println_string (call dup p0 he))
    (call assert_true (call free p0 he))
    (call println_string "clamp ok")

    ; view is a live borrow: read it immediately after creation, then mutate
    ; h. The pre-mutation view is no longer read after the mutation; fresh
    ; slice/view calls observe the new content.
    (let h2 (call new p0))
    (call assert_true (call append p0 h2 "abc"))
    (let live_view (call view p0 h2 (const u64 0) (const u64 3)))
    (call assert_true (call equals live_view "abc"))
    (call println_string live_view)
    (call assert_true (call append p0 h2 "def"))
    (let fresh_s (call slice p0 h2 (const u64 0) (const u64 6)))
    (let fresh_v (call view p0 h2 (const u64 0) (const u64 6)))
    (call assert_true (call equals fresh_s "abcdef"))
    (call assert_true (call equals fresh_v "abcdef"))
    (call println_string fresh_s)
    (call println_string fresh_v)
    (call assert_true (call free p0 h2))
    (call println_string "view_borrow ok")

    ; finish/dup return independent copies: later append, reset and clear on
    ; h do not alter captured strings.
    (let h3 (call new p0))
    (call assert_true (call append p0 h3 "keepme"))
    (let cap_fin (call finish p0 h3))
    (let cap_dup (call dup p0 h3))
    (call assert_true (call is_live p0 h3))
    (call assert_eq_u64 (call len p0 h3) (const u64 6))
    (call assert_true (call equals cap_fin "keepme"))
    (call assert_true (call equals cap_dup "keepme"))
    (call assert_true (call append p0 h3 "MORE"))
    (call assert_eq_u64 (call len p0 h3) (const u64 10))
    (call assert_true (call reset p0 h3))
    (call assert_eq_u64 (call len p0 h3) (const u64 0))
    (call assert_true (call is_live p0 h3))
    (call assert_true (call equals cap_fin "keepme"))
    (call assert_true (call equals cap_dup "keepme"))
    (call println_string cap_fin)
    (call println_string cap_dup)
    (call assert_true (call append p0 h3 "later"))
    (call assert_true (call clear p0 h3))
    (call assert_eq_u64 (call len p0 h3) (const u64 0))
    (call assert_true (call equals cap_fin "keepme"))
    (call assert_true (call equals cap_dup "keepme"))
    (call println_string cap_fin)
    (call println_string cap_dup)

    ; finish/dup do not consume h: is_live stays true and len is unchanged.
    (let h4 (call new p0))
    (call assert_true (call append p0 h4 "live"))
    (let before (call len p0 h4))
    (let f4 (call finish p0 h4))
    (call assert_true (call is_live p0 h4))
    (call assert_eq_u64 (call len p0 h4) before)
    (let d4 (call dup p0 h4))
    (call assert_true (call is_live p0 h4))
    (call assert_eq_u64 (call len p0 h4) before)
    (call assert_true (call equals f4 "live"))
    (call assert_true (call equals d4 "live"))
    (call println_string f4)
    (call println_string d4)
    (call assert_true (call free p0 h3))
    (call assert_true (call free p0 h4))
    (call println_string "finish_dup ok")

    ; Cross-handle aliasing: appending handle B's view into handle A is only
    ; legal when A != B and no mutation of B occurs during the call. The
    ; passing case below takes an independent slice copy of B instead; B is
    ; unchanged and remains live after A is modified.
    (let ha (call new p0))
    (let hb (call new p0))
    (call assert_true (call append p0 ha "AB"))
    (call assert_true (call append p0 hb "xyz"))
    (let bcopy (call slice p0 hb (const u64 0) (const u64 3)))
    (call assert_true (call append p0 ha bcopy))
    (call assert_eq_u64 (call len p0 ha) (const u64 5))
    (call assert_eq_u64 (call len p0 hb) (const u64 3))
    (call assert_true (call is_live p0 hb))
    (call assert_true (call equals (call finish p0 ha) "ABxyz"))
    (call assert_true (call equals (call finish p0 hb) "xyz"))
    (call println_string (call finish p0 ha))
    (call println_string (call finish p0 hb))
    (call assert_true (call free p0 ha))
    (call assert_true (call free p0 hb))
    (call println_string "aliasing ok")

    ; Invalid pools: 0 and -1 return "" from all four accessors.
    (call check_view_bad (const i64 0) (const u64 1))
    (call check_view_bad (const i64 -1) (const u64 1))
    (call check_view_bad (const i64 0) (const u64 0))
    (call assert_true (call equals
      (call slice (const i64 -1) (const u64 1) (const u64 0) (const u64 2)) ""))
    (call assert_true (call equals
      (call view (const i64 -1) (const u64 1) (const u64 0) (const u64 2)) ""))
    (call assert_true (call equals (call finish (const i64 -1) (const u64 1)) ""))
    (call assert_true (call equals (call dup (const i64 -1) (const u64 1)) ""))
    (call println_string "invalid_pool ok")

    ; Stale handle after free and double-free: all four accessors return "".
    (let ps (call pool_new (const u64 1)))
    (let hs (call new ps))
    (call assert_true (call append ps hs "gone"))
    (call assert_true (call equals
      (call slice ps hs (const u64 0) (const u64 4)) "gone"))
    (call assert_true (call free ps hs))
    (call assert_false (call is_live ps hs))
    (call assert_false (call free ps hs))
    (call check_view_bad ps hs)
    (call assert_eq_u64 (call pool_live ps) (const u64 0))
    (call assert_true (call pool_destroy ps))
    (call println_string "stale_free ok")

    ; Forged handles: wrong generation and slot+1 out of range.
    (let pfg (call pool_new (const u64 1)))
    (let good (call new pfg))
    (call assert_true (call append pfg good "ok"))
    (let good_low (band good (const u64 4294967295)))
    (let good_gen (shr good (const u64 32)))
    (let wrong_gen (bor (shl (add good_gen (const u64 1)) (const u64 32)) good_low))
    (let bad_slot (bor (shl good_gen (const u64 32)) (const u64 2)))
    (call check_view_bad pfg wrong_gen)
    (call check_view_bad pfg bad_slot)
    (call check_view_bad pfg (const u64 0))
    (call assert_true (call equals (call finish pfg good) "ok"))
    (call assert_true (call free pfg good))
    (call assert_true (call pool_destroy pfg))
    (call println_string "forged ok")

    ; Release the remaining handle and destroy the pool with no leaks.
    (call assert_true (call free p0 h1))
    (call assert_eq_u64 (call pool_live p0) (const u64 0))
    (call assert_true (call pool_destroy p0))
    (call println_string "mstr view smoke ok")
    (return (const u32 0))))
''')

expected = b"""abcdefghij
abcdefghij
cdef
cdef


hij
hij








clamp ok
abc
abcdef
abcdef
view_borrow ok
keepme
keepme
keepme
keepme
live
live
finish_dup ok
ABxyz
xyz
aliasing ok
invalid_pool ok
stale_free ok
forged ok
mstr view smoke ok
"""

checked = run([str(ANLANG), "check", str(src)])
if checked.returncode != 0 or checked.stderr.strip():
    fail("mstr view: check failed", checked.stdout, checked.stderr)

interp = run([str(ANLANG), "run", str(src)])
iout = interp.stdout
if iout == expected + b"0\n":
    iout = expected
if interp.returncode != 0 or interp.stderr.strip():
    fail("mstr view: interpreter failed",
         f"rc={interp.returncode}", f"stdout={iout!r}",
         f"stderr={interp.stderr!r}")
if iout != expected:
    fail("mstr view: interpreter output mismatch",
         f"stdout={iout!r}", f"expected={expected!r}")

exe = tmp / "mstr_view_smoke"
built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
if built.returncode != 0 or built.stderr.strip():
    fail("mstr view: native build failed", built.stdout, built.stderr)

native = run([str(exe)], env=asan_env())
check_sanitizer("mstr view", native.stderr)
nout = native.stdout
if nout == expected + b"0\n":
    nout = expected
if native.returncode != 0 or native.stderr.strip():
    fail("mstr view: native failed",
         f"rc={native.returncode}", f"stdout={nout!r}",
         f"stderr={native.stderr!r}")
if nout != iout:
    fail("mstr view: interpreter/native stdout mismatch",
         f"interpreter={iout!r}", f"native={nout!r}")

print("mstr view smoke ok")
