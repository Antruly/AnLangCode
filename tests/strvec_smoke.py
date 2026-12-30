#!/usr/bin/env python3
"""Verify std.strvec owned-string dynamic array on interpreter, native, ASan/LSan."""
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


chunk = "0123456789abcdef" * 64  # 1024 bytes
tmp = Path(tempfile.mkdtemp(prefix="anlstrvec-"))
src = tmp / "strvec_smoke.anl"
src.write_text(f'''(anl 1 (module strvec_smoke_test)
  (import "{ROOT}/anlang/lib/std/strvec.anl"
    (only new len capacity push get set remove clear free))
  (import "{ROOT}/anlang/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_string))
  (import "{ROOT}/anlang/lib/std/string.anl" (only println_string))

  (fn check_invalid
    (params (h i64)) (ret unit) (effects abort alloc)
    (call assert_eq_u64 (call len h) (const u64 0))
    (call assert_eq_u64 (call capacity h) (const u64 0))
    (call assert_false (call push h "x"))
    (call assert_eq_string (call get h (const u64 0) "fb") "fb")
    (call assert_false (call set h (const u64 0) "x"))
    (call assert_false (call remove h (const u64 0)))
    (call assert_false (call clear h))
    (call free h)
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    ; basic create / push / get / bounds fallback
    (let h (call new (const u64 0)))
    (call assert_true (gt h (const i64 0)))
    (call assert_eq_u64 (call len h) (const u64 0))
    (call assert_eq_u64 (call capacity h) (const u64 8))
    (call assert_true (call push h "alpha"))
    (call assert_true (call push h ""))
    (call assert_true (call push h "beta"))
    (call assert_eq_u64 (call len h) (const u64 3))
    (call assert_eq_u64 (call capacity h) (const u64 8))
    (call assert_eq_string (call get h (const u64 0) "x") "alpha")
    (call assert_eq_string (call get h (const u64 1) "x") "")
    (call assert_eq_string (call get h (const u64 2) "x") "beta")
    (call assert_eq_string (call get h (const u64 3) "fallback") "fallback")
    (call assert_eq_string (call get h (const u64 18446744073709551615) "fb") "fb")

    ; owned copies: source view bytes modified/freed after push; returned copy survives clear
    (let b (bytes.new (const u64 8)))
    (call assert_true (bytes.append_str b "hello"))
    (let view (bytes.as_string b (const u64 0) (const u64 5)))
    (let h2 (call new (const u64 1)))
    (call assert_eq_u64 (call capacity h2) (const u64 8))
    (call assert_true (call push h2 view))
    (call assert_true (bytes.append_str b " world"))
    (bytes.free b)
    (call assert_eq_string (call get h2 (const u64 0) "x") "hello")
    (let got (call get h2 (const u64 0) "x"))
    (call assert_true (call clear h2))
    (call assert_eq_u64 (call len h2) (const u64 0))
    (call assert_eq_string got "hello")
    (call assert_eq_string (call get h2 (const u64 0) "none") "none")
    (call assert_true (call push h2 "again"))
    (call assert_eq_string (call get h2 (const u64 0) "x") "again")
    (call assert_true (call push h2 ""))

    ; embedded NUL and UTF-8 bytes are copied verbatim
    (let bin (bytes.new (const u64 8)))
    (call assert_true (bytes.append_u8 bin (const u32 97)))
    (call assert_true (bytes.append_u8 bin (const u32 0)))
    (call assert_true (bytes.append_u8 bin (const u32 98)))
    (call assert_true (call push h2 (bytes.as_string bin (const u64 0) (const u64 3))))
    (let nulv (call get h2 (const u64 2) "x"))
    (call assert_eq_u64 (str.len nulv) (const u64 3))
    (call assert_eq_u64 (cast wrap u64 (str.byte_at nulv (const u64 1))) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (str.byte_at nulv (const u64 2))) (const u64 98))
    (call assert_true (call push h2 "héllo"))
    (call assert_eq_string (call get h2 (const u64 3) "x") "héllo")
    (bytes.free bin)

    ; set overwrite, bounds, empty and tail reclaim loops
    (call assert_true (call set h (const u64 1) "middle"))
    (call assert_eq_string (call get h (const u64 1) "x") "middle")
    (call assert_false (call set h (const u64 3) "x"))
    (call assert_false (call set h (const u64 999) "x"))
    (call assert_eq_string (call get h (const u64 1) "x") "middle")
    (let i (const u64 0))
    (let ok (const bool true))
    (while (and ok (lt i (const u64 100))) (do
      (set ok (call set h (const u64 2) "tailvalue"))
      (set i (add i (const u64 1)))))
    (call assert_true ok)
    (call assert_eq_string (call get h (const u64 2) "x") "tailvalue")
    (call assert_true (call set h (const u64 1) ""))
    (call assert_eq_string (call get h (const u64 1) "x") "")
    (call assert_true (call set h (const u64 1) "reborn"))
    (call assert_eq_string (call get h (const u64 1) "x") "reborn")

    ; remove preserves order, rejects bounds, reclaims tails
    (call assert_true (call remove h (const u64 0)))
    (call assert_eq_u64 (call len h) (const u64 2))
    (call assert_eq_string (call get h (const u64 0) "x") "reborn")
    (call assert_eq_string (call get h (const u64 1) "x") "tailvalue")
    (call assert_false (call remove h (const u64 2)))
    (call assert_false (call remove h (const u64 999)))
    (call assert_true (call push h "third"))
    (call assert_eq_u64 (call len h) (const u64 3))
    (call assert_true (call remove h (const u64 1)))
    (call assert_eq_u64 (call len h) (const u64 2))
    (call assert_eq_string (call get h (const u64 0) "x") "reborn")
    (call assert_eq_string (call get h (const u64 1) "x") "third")
    (call assert_true (call remove h (const u64 1)))
    (call assert_true (call remove h (const u64 0)))
    (call assert_eq_u64 (call len h) (const u64 0))
    (call assert_false (call remove h (const u64 0)))
    ; push/remove cycle must not accumulate data length
    (let cyc (const u64 0))
    (let cok (const bool true))
    (let bigchunk "{chunk}")
    (while (and cok (lt cyc (const u64 100))) (do
      (if (not (call push h bigchunk)) (do (set cok (const bool false))) (do))
      (if (not (call remove h (const u64 0))) (do (set cok (const bool false))) (do))
      (set cyc (add cyc (const u64 1)))))
    (call assert_true cok)
    (call assert_eq_u64 (call len h) (const u64 0))
    (call assert_true (call push h "after-cycles"))
    (call assert_eq_string (call get h (const u64 0) "x") "after-cycles")
    (call assert_true (call clear h))

    ; slot capacity growth and content preservation
    (let hg (call new (const u64 8)))
    (let j (const u64 0))
    (let gok (const bool true))
    (while (and gok (lt j (const u64 200))) (do
      (if (not (call push hg (str.from_u64 j)))
        (do (set gok (const bool false)))
        (do))
      (set j (add j (const u64 1)))))
    (call assert_true gok)
    (call assert_eq_u64 (call len hg) (const u64 200))
    (call assert_true (ge (call capacity hg) (const u64 200)))
    (call assert_eq_u64 (call capacity hg) (const u64 256))
    (let k (const u64 0))
    (let vok (const bool true))
    (while (and vok (lt k (const u64 200))) (do
      (if (not (str.eq (call get hg k "x") (str.from_u64 k)))
        (do (set vok (const bool false)))
        (do))
      (set k (add k (const u64 1)))))
    (call assert_true vok)
    (call assert_true (call clear hg))
    (call assert_eq_u64 (call len hg) (const u64 0))
    (call assert_eq_u64 (call capacity hg) (const u64 256))
    (call assert_true (call push hg "reuse-cap"))
    (call assert_eq_string (call get hg (const u64 0) "x") "reuse-cap")
    (call free hg)

    ; large data growth then clear/free
    (let hl (call new (const u64 16)))
    (let m (const u64 0))
    (let lok (const bool true))
    (while (and lok (lt m (const u64 128))) (do
      (if (not (call push hl bigchunk))
        (do (set lok (const bool false)))
        (do))
      (set m (add m (const u64 1)))))
    (call assert_true lok)
    (call assert_eq_u64 (call len hl) (const u64 128))
    (call assert_eq_string (call get hl (const u64 127) "x") bigchunk)
    (call assert_true (call clear hl))
    (call assert_eq_u64 (call len hl) (const u64 0))
    (call assert_eq_string (call get hl (const u64 128) "empty") "empty")
    (call assert_true (call push hl "small"))
    (call assert_eq_string (call get hl (const u64 0) "x") "small")
    (call free hl)

    ; corrupted metadata/slot bounds checks and restoration
    (let hx (call new (const u64 8)))
    (call assert_true (call push hx "ok"))
    (call assert_true (bytes.store_u64_le hx (const u64 40) (const u64 1)))
    (call assert_eq_u64 (call len hx) (const u64 0))
    (call assert_false (call push hx "no"))
    (call assert_true (bytes.store_u64_le hx (const u64 40) (const u64 0)))
    (call assert_eq_u64 (call len hx) (const u64 1))
    (call assert_true (bytes.store_u64_le hx (const u64 64) (const u64 18446744073709551615)))
    (call assert_eq_string (call get hx (const u64 0) "fb") "fb")
    (call assert_true (bytes.store_u64_le hx (const u64 64) (const u64 0)))
    (call assert_eq_string (call get hx (const u64 0) "fb") "ok")
    (call free hx)

    ; 16 MiB owned data cap: 16 x 1 MiB fits, next push fails without changing len
    (let hc (call new (const u64 8)))
    (let mib (str.repeat "a" (const u64 1048576)))
    (let capi (const u64 0))
    (let capok (const bool true))
    (while (and capok (lt capi (const u64 16))) (do
      (if (not (call push hc mib)) (do (set capok (const bool false))) (do))
      (set capi (add capi (const u64 1)))))
    (call assert_true capok)
    (call assert_eq_u64 (call len hc) (const u64 16))
    (call assert_false (call push hc mib))
    (call assert_eq_u64 (call len hc) (const u64 16))
    (call assert_true (str.eq (call get hc (const u64 15) "x") mib))
    (call free hc)

    ; invalid, forged and freed handles fail safely
    (call check_invalid (const i64 0))
    (call check_invalid (const i64 -1))
    (let fake (bytes.new (const u64 96)))
    (call assert_true (bytes.is_live fake))
    (call check_invalid fake)
    (call assert_true (bytes.is_live fake))
    (bytes.free fake)
    (call free h)
    (call assert_eq_u64 (call len h) (const u64 0))
    (call assert_eq_u64 (call capacity h) (const u64 0))
    (call assert_false (call push h "x"))
    (call assert_eq_string (call get h (const u64 0) "gone") "gone")
    (call free h)
    (call free h2)
    (call assert_eq_u64 (call len h2) (const u64 0))
    (call assert_eq_string got "hello")
    (call println_string "strvec smoke ok")
    (return (const u32 0))))
''')

expected = b"strvec smoke ok\n"

checked = run([str(ANLANG), "check", str(src)])
if checked.returncode != 0 or checked.stderr.strip():
    fail("strvec: check failed", checked.stdout, checked.stderr)

interp = run([str(ANLANG), "run", str(src)])
iout = interp.stdout
if iout == expected + b"0\n":
    iout = expected
if interp.returncode != 0 or interp.stderr.strip():
    fail("strvec: interpreter failed",
         f"rc={interp.returncode}", f"stdout={iout!r}",
         f"stderr={interp.stderr!r}")
if iout != expected:
    fail("strvec: interpreter output mismatch",
         f"stdout={iout!r}", f"expected={expected!r}")

exe = tmp / "strvec_smoke"
built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
if built.returncode != 0 or built.stderr.strip():
    fail("strvec: native build failed", built.stdout, built.stderr)

native = run([str(exe)], env=asan_env())
check_sanitizer("strvec", native.stderr)
nout = native.stdout
if nout == expected + b"0\n":
    nout = expected
if native.returncode != 0 or native.stderr.strip():
    fail("strvec: native failed",
         f"rc={native.returncode}", f"stdout={nout!r}",
         f"stderr={native.stderr!r}")
if nout != iout:
    fail("strvec: interpreter/native stdout mismatch",
         f"interpreter={iout!r}", f"native={nout!r}")

print("strvec smoke ok")
