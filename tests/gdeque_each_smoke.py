#!/usr/bin/env python3
"""Verify std.gdeque pure-callback each<T>/fold<T, U> on interpreter and native.

Phase 12(f2b2)-4f: each and fold are pure-AnLang templates in std.gdeque. Pure
callbacks have no observable side effect in v1, so fold accumulators assert
logical element order, values and invocation counts for u8/u32/u64 across
wrapped/head-nonzero deques; each is checked for execution, order, buffer
release (ASan/LSan), ownership consumption and empty/invalid/mismatched-header
sentinel paths (trap callbacks prove the callback is not called and valid
buffers are not freed). Both backends must produce identical stdout, emit-llvm
must be deterministic with single shared callback instances, .anh templates
must round-trip across modules, and callback signature/effect/ownership errors
must be rejected.
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

ANLS = ROOT / "anlang" / "lib" / "std"
module_text = (ANLS / "gdeque.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        print(f"gdeque.anl contains forbidden token {forbidden!r}")
        sys.exit(1)
print("gdeque.anl source check: no unsafe/ptr.* tokens")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None, timeout=120):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, timeout=timeout)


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
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


expected_lines = [
    "each u8", "each u8 ok",
    "each u32", "each u32 ok",
    "each u64", "each u64 order", "3", "each u64 order ok", "each u64 ok",
    "each wrapped", "each wrapped ok",
    "each empty", "each empty ok",
    "fold",
    "456",  # u64 hash, init 0, [4, 5, 6]
    "106",  # u64 generic add, init 100, [1, 2, 3]
    "42",   # direct call of the same add_generic<u64> instance
    "24",   # u64 multiply, init 2, [3, 4]
    "234",  # u32 hash, init 0, [2, 3, 4]
    "123",  # u8 hash, init 1, [2, 3]
    "456",  # fold<u8, u64> mixed accumulator, init 0, [4, 5, 6]
    "78",   # fold<u32, u64> mixed accumulator, init 0, [7, 8]
    "7",    # empty fold u8 accumulator
    "70000",  # empty fold u32 accumulator
    "7000000000",  # empty fold u64 accumulator
    "empty fold ok",
    "fold wrapped",
    "456",     # push_front/back wrapping u64 [4, 5, 6] with head = 6
    "23456789",  # wrapped u8 [2..9] with head = 1
    "fold wrapped ok",
    "invalid",
    "zero sentinel ok",
    "negative buf ok",
    "66",   # fold<u16, u64> on unsupported-stride sentinel
    "u16 sentinel ok",
    "mismatch ok",
    "corrupted header ok",
    "forged header ok",
    "invalid ok",
    "gdeque each smoke ok",
]
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgdequeeach-"))
src = tmp / "gdeque_each_smoke.anl"
src.write_text(f'''(anl 1 (module gdeque_each_smoke_test)
  (import "{ANLS}/gdeque.anl"
    (only Deque new len_h capacity_h get_or_h push_back push_front pop_front
          each fold))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_eq_u64))
  (import "{ANLS}/io.anl" (only println_u64))

  ; Build a Deque snapshot from Copy scalar fields without consuming a live
  ; deque (used to craft mismatched header/field handles).
  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64) (hd u64)) (ret (Deque T)) (effects)
    (return
      (make (Deque T)
        (field buf h)
        (field len n)
        (field cap c)
        (field head hd))))

  ; Thread push_back<T> through recursion because Deque<T> is a linear struct.
  (fn fill_back
    (type-params (T))
    (params (v (Deque T)) (n u64) (val u64)) (ret (Deque T)) (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push_back T) v (cast wrap T val)))
    (return
      (call (inst fill_back T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  ; Pure unit callbacks for each on non-empty deques.
  (fn unit_each_u8
    (params (x u8)) (ret unit) (effects)
    (let y (add x (const u8 9)))
    (drop y)
    (return (const unit)))
  (fn unit_each_u32
    (params (x u32)) (ret unit) (effects)
    (let y (add x (const u32 9)))
    (drop y)
    (return (const unit)))
  (fn unit_each_u64
    (params (x u64)) (ret unit) (effects)
    (let y (add x (const u64 9)))
    (drop y)
    (return (const unit)))

  ; Pure u64 callback that records each received element value into a
  ; 256-byte-aligned side buffer derived from the element value itself.
  ; Verifies each's invocation count and logical order observably.
  (fn record_each_u64
    (params (x u64)) (ret unit) (effects)
    (let base (band x (const u64 18446744073709551360)))
    (let caddr (add base (const u64 128)))
    (let cp (unsafe (ptr.from_u64 u64 caddr)))
    (let c (unsafe (ptr.load cp)))
    (let eaddr (add base (add (const u64 136) (mul c (const u64 8)))))
    (let ep (unsafe (ptr.from_u64 u64 eaddr)))
    (unsafe (ptr.store ep x))
    (let cp2 (unsafe (ptr.from_u64 u64 caddr)))
    (unsafe (ptr.store cp2 (add c (const u64 1))))
    (return (const unit)))

  ; Pure callbacks that never terminate if invoked; used to prove that
  ; empty/invalid/mismatched deques never call the callback.
  (fn trap_unit_u8
    (params (x u8)) (ret unit) (effects)
    (call trap_unit_u8 (add x (const u8 1)))
    (return (const unit)))
  (fn trap_unit_u16
    (params (x u16)) (ret unit) (effects)
    (call trap_unit_u16 (add x (const u16 1)))
    (return (const unit)))
  (fn trap_unit_u32
    (params (x u32)) (ret unit) (effects)
    (call trap_unit_u32 (add x (const u32 1)))
    (return (const unit)))
  (fn trap_unit_u64
    (params (x u64)) (ret unit) (effects)
    (call trap_unit_u64 (add x (const u64 1)))
    (return (const unit)))
  (fn trap_fold_u8_u64
    (params (acc u8) (x u64)) (ret u8) (effects)
    (let y (call trap_fold_u8_u64 acc x))
    (drop y)
    (return acc))
  (fn trap_fold_u32_u64
    (params (acc u32) (x u64)) (ret u32) (effects)
    (let y (call trap_fold_u32_u64 acc x))
    (drop y)
    (return acc))
  (fn trap_fold_u64_u64
    (params (acc u64) (x u64)) (ret u64) (effects)
    (let y (call trap_fold_u64_u64 acc x))
    (drop y)
    (return acc))
  (fn trap_fold_u16_u64
    (params (acc u64) (x u16)) (ret u64) (effects)
    (let y (call trap_fold_u16_u64 acc x))
    (drop y)
    (return acc))

  ; Pure fold callbacks; the hash callbacks verify order and values.
  (fn fold_hash_u64_u64
    (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add (mul acc (const u64 10)) x)))
  (fn fold_hash_u32_u32
    (params (acc u32) (x u32)) (ret u32) (effects)
    (return (add (mul acc (const u32 10)) x)))
  (fn fold_hash_u8_u8
    (params (acc u8) (x u8)) (ret u8) (effects)
    (return (add (mul acc (const u8 10)) x)))
  (fn fold_mul_u64_u64
    (params (acc u64) (x u64)) (ret u64) (effects)
    (return (mul acc x)))
  (fn fold_mix_u8_u64
    (params (acc u64) (x u8)) (ret u64) (effects)
    (return (add (mul acc (const u64 10)) (cast wrap u64 x))))
  (fn fold_mix_u32_u64
    (params (acc u64) (x u32)) (ret u64) (effects)
    (return (add (mul acc (const u64 10)) (cast wrap u64 x))))

  ; Generic pure callback used through both a direct call and a fnref inst,
  ; so the shared instance must be emitted only once.
  (fn add_generic
    (type-params (X))
    (params (acc X) (x X)) (ret X) (effects)
    (return (add acc x)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (println "each u8")
    (let v8 (call (inst fill_back u8) (call (inst new u8))
                 (const u64 3) (const u64 10)))
    (call (inst each u8) v8 (const u8 200) (fnref unit_each_u8))
    (println "each u8 ok")

    (println "each u32")
    (let v32 (call (inst fill_back u32) (call (inst new u32))
                  (const u64 3) (const u64 1000)))
    (call (inst each u32) v32 (const u32 3000000000)
          (fnref unit_each_u32))
    (println "each u32 ok")

    (println "each u64")
    (let v64 (call (inst fill_back u64) (call (inst new u64))
                  (const u64 3) (const u64 100000)))
    (call (inst each u64) v64 (const u64 9000000000)
          (fnref unit_each_u64))
    (println "each u64 order")
    (let side (bytes.new (const u64 512)))
    (let sl (bytes.set_len side (const u64 512)))
    (let raw (bytes.data_addr side))
    (let p (band (add raw (const u64 255))
                 (const u64 18446744073709551360)))
    (let off (sub p raw))
    (let ov0 (call (inst new u64)))
    (let ov1 (call (inst push_back u64) ov0 p))
    (let ov2 (call (inst push_back u64) ov1 (add p (const u64 8))))
    (let ov3 (call (inst push_back u64) ov2 (add p (const u64 16))))
    (call (inst each u64) ov3 (const u64 0) (fnref record_each_u64))
    (let cnt (bytes.load_u64_le side (add off (const u64 128))
                                (const u64 0)))
    (call assert_eq_u64 cnt (const u64 3))
    (let e0 (bytes.load_u64_le side (add off (const u64 136))
                               (const u64 0)))
    (let e1 (bytes.load_u64_le side (add off (const u64 144))
                               (const u64 0)))
    (let e2 (bytes.load_u64_le side (add off (const u64 152))
                               (const u64 0)))
    (call assert_true
      (and (eq e0 p)
        (and (eq e1 (add p (const u64 8)))
             (eq e2 (add p (const u64 16))))))
    (call println_u64 cnt)
    (println "each u64 order ok")
    (bytes.free side)
    (println "each u64 ok")

    ; Wrapped deque with head = 1 and logical index 7 mapped into slot 0.
    (println "each wrapped")
    (let sidew (bytes.new (const u64 512)))
    (let slw (bytes.set_len sidew (const u64 512)))
    (let raww (bytes.data_addr sidew))
    (let pw (band (add raww (const u64 255))
                  (const u64 18446744073709551360)))
    (let offw (sub pw raww))
    (let wa pw)
    (let wb (add pw (const u64 8)))
    (let wc (add pw (const u64 16)))
    (let w0 (call (inst new u64)))
    (let w1 (call (inst push_back u64) w0 wa))
    (let w2 (call (inst push_back u64) w1 wb))
    (let w3 (call (inst push_back u64) w2 wc))
    (let wp0 (call (inst pop_front u64) w3 (const u64 0)))
    (let wpv (get wp0 value))
    (drop wpv)
    (let w4 (get wp0 deque))
    (drop wp0)
    (let w5 (call (inst push_back u64) w4 wa))
    (let w6 (call (inst push_back u64) w5 wb))
    (let w7 (call (inst push_back u64) w6 wc))
    (let w8 (call (inst push_back u64) w7 wa))
    (let w9 (call (inst push_back u64) w8 wb))
    (let w10 (call (inst push_back u64) w9 wc))
    (call assert_eq_u64 (get w10 head) (const u64 1))
    (call assert_eq_u64 (get w10 len) (const u64 8))
    (call (inst each u64) w10 (const u64 0) (fnref record_each_u64))
    (let wcnt (bytes.load_u64_le sidew (add offw (const u64 128))
                                 (const u64 0)))
    (call assert_eq_u64 wcnt (const u64 8))
    (let we0 (bytes.load_u64_le sidew (add offw (const u64 136))
                                (const u64 0)))
    (let we1 (bytes.load_u64_le sidew (add offw (const u64 144))
                                (const u64 0)))
    (let we2 (bytes.load_u64_le sidew (add offw (const u64 152))
                                (const u64 0)))
    (let we3 (bytes.load_u64_le sidew (add offw (const u64 160))
                                (const u64 0)))
    (let we4 (bytes.load_u64_le sidew (add offw (const u64 168))
                                (const u64 0)))
    (let we5 (bytes.load_u64_le sidew (add offw (const u64 176))
                                (const u64 0)))
    (let we6 (bytes.load_u64_le sidew (add offw (const u64 184))
                                (const u64 0)))
    (let we7 (bytes.load_u64_le sidew (add offw (const u64 192))
                                (const u64 0)))
    (call assert_true
      (and (eq we0 wb)
        (and (eq we1 wc)
          (and (eq we2 wa)
            (and (eq we3 wb)
              (and (eq we4 wc)
                (and (eq we5 wa)
                  (and (eq we6 wb) (eq we7 wc)))))))))
    (bytes.free sidew)
    (println "each wrapped ok")

    (println "each empty")
    (call (inst each u8) (call (inst new u8)) (const u8 200)
          (fnref trap_unit_u8))
    (call (inst each u32) (call (inst new u32)) (const u32 3000000000)
          (fnref trap_unit_u32))
    (call (inst each u64) (call (inst new u64)) (const u64 9000000000)
          (fnref trap_unit_u64))
    (println "each empty ok")

    (println "fold")
    (let f64 (call (inst fill_back u64) (call (inst new u64))
                  (const u64 3) (const u64 4)))
    (call println_u64
      (call (inst fold u64 u64) f64 (const u64 0) (const u64 0)
            (fnref fold_hash_u64_u64)))
    (let f64b (call (inst fill_back u64) (call (inst new u64))
                   (const u64 3) (const u64 1)))
    (call println_u64
      (call (inst fold u64 u64) f64b (const u64 100) (const u64 0)
            (fnref (inst add_generic u64))))
    (call println_u64
      (call (inst add_generic u64) (const u64 40) (const u64 2)))
    (let fm (call (inst fill_back u64) (call (inst new u64))
                 (const u64 2) (const u64 3)))
    (call println_u64
      (call (inst fold u64 u64) fm (const u64 2) (const u64 0)
            (fnref fold_mul_u64_u64)))
    (let f32 (call (inst fill_back u32) (call (inst new u32))
                  (const u64 3) (const u64 2)))
    (call println_u64
      (cast wrap u64
        (call (inst fold u32 u32) f32 (const u32 0) (const u32 0)
              (fnref fold_hash_u32_u32))))
    (let f8 (call (inst fill_back u8) (call (inst new u8))
                 (const u64 2) (const u64 2)))
    (call println_u64
      (cast wrap u64
        (call (inst fold u8 u8) f8 (const u8 1) (const u8 0)
              (fnref fold_hash_u8_u8))))
    (let fm8 (call (inst fill_back u8) (call (inst new u8))
                  (const u64 3) (const u64 4)))
    (call println_u64
      (call (inst fold u8 u64) fm8 (const u64 0) (const u8 0)
            (fnref fold_mix_u8_u64)))
    (let fm32 (call (inst fill_back u32) (call (inst new u32))
                   (const u64 2) (const u64 7)))
    (call println_u64
      (call (inst fold u32 u64) fm32 (const u64 0) (const u32 0)
            (fnref fold_mix_u32_u64)))
    (call println_u64
      (cast wrap u64
        (call (inst fold u64 u8) (call (inst new u64))
              (const u8 7) (const u64 0)
              (fnref trap_fold_u8_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst fold u64 u32) (call (inst new u64))
              (const u32 70000) (const u64 0)
              (fnref trap_fold_u32_u64))))
    (call println_u64
      (call (inst fold u64 u64) (call (inst new u64))
            (const u64 7000000000) (const u64 0)
            (fnref trap_fold_u64_u64)))
    (println "empty fold ok")

    ; Fold order across a head = 6 ring wrap ([4, 5, 6] in slots 6, 7, 0).
    (println "fold wrapped")
    (let wf0 (call (inst new u64)))
    (let wf1 (call (inst push_front u64) wf0 (const u64 5)))
    (let wf2 (call (inst push_back u64) wf1 (const u64 6)))
    (let wf3 (call (inst push_front u64) wf2 (const u64 4)))
    (call assert_eq_u64 (get wf3 head) (const u64 6))
    (call assert_eq_u64 (get wf3 len) (const u64 3))
    (call println_u64
      (call (inst fold u64 u64) wf3 (const u64 0) (const u64 0)
            (fnref fold_hash_u64_u64)))

    ; Fold order across a full head = 1 ring ([2..9], logical 7 in slot 0).
    (let wg0 (call (inst fill_back u8) (call (inst new u8))
                   (const u64 3) (const u64 1)))
    (let wgp (call (inst pop_front u8) wg0 (const u8 0)))
    (let wgpv (get wgp value))
    (drop wgpv)
    (let wg1 (get wgp deque))
    (drop wgp)
    (let wg2 (call (inst push_back u8) wg1 (const u8 4)))
    (let wg3 (call (inst push_back u8) wg2 (const u8 5)))
    (let wg4 (call (inst push_back u8) wg3 (const u8 6)))
    (let wg5 (call (inst push_back u8) wg4 (const u8 7)))
    (let wg6 (call (inst push_back u8) wg5 (const u8 8)))
    (let wg7 (call (inst push_back u8) wg6 (const u8 9)))
    (call assert_eq_u64 (get wg7 head) (const u64 1))
    (call assert_eq_u64 (get wg7 len) (const u64 8))
    (call println_u64
      (call (inst fold u8 u64) wg7 (const u64 0) (const u8 0)
            (fnref fold_mix_u8_u64)))
    (println "fold wrapped ok")

    (println "invalid")
    (let z1
      (make (Deque u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field head (const u64 0))))
    (call (inst each u64) z1 (const u64 99) (fnref trap_unit_u64))
    (let z2
      (make (Deque u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field head (const u64 0))))
    (call assert_eq_u64
      (call (inst fold u64 u64) z2 (const u64 55) (const u64 99)
            (fnref trap_fold_u64_u64))
      (const u64 55))
    (println "zero sentinel ok")
    (let z3
      (make (Deque u64)
        (field buf (const i64 -1))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field head (const u64 0))))
    (call (inst each u64) z3 (const u64 99) (fnref trap_unit_u64))
    (let z4
      (make (Deque u64)
        (field buf (const i64 -1))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field head (const u64 0))))
    (call assert_eq_u64
      (call (inst fold u64 u64) z4 (const u64 33) (const u64 99)
            (fnref trap_fold_u64_u64))
      (const u64 33))
    (println "negative buf ok")

    ; Unsupported stride u16 instantiates to the sentinel path.
    (let u16a (call (inst new u16)))
    (call (inst each u16) u16a (const u16 77) (fnref trap_unit_u16))
    (let u16b (call (inst new u16)))
    (call println_u64
      (call (inst fold u16 u64) u16b (const u64 66) (const u16 77)
            (fnref trap_fold_u16_u64)))
    (println "u16 sentinel ok")

    ; Header/field mismatch on a valid buffer: callback not called, buffer
    ; neither read nor freed (verified by reading it afterwards).
    (let hv0 (call (inst new u64)))
    (let hv1 (call (inst push_back u64) hv0 (const u64 5)))
    (let hv2 (call (inst push_back u64) hv1 (const u64 6)))
    (let hh (get hv2 buf))
    (drop hv2)
    ; cap mismatch
    (let mcap1 (call (inst snap u64) hh (const u64 2) (const u64 5)
                     (const u64 0)))
    (call (inst each u64) mcap1 (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64 (call (inst len_h u64) hh) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h u64) hh) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 0) (const u64 0))
      (const u64 8))
    (let mcap2 (call (inst snap u64) hh (const u64 2) (const u64 5)
                     (const u64 0)))
    (call assert_eq_u64
      (call (inst fold u64 u64) mcap2 (const u64 81) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 81))
    ; len mismatch
    (let mlen1 (call (inst snap u64) hh (const u64 1) (const u64 8)
                     (const u64 0)))
    (call (inst each u64) mlen1 (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64 (call (inst len_h u64) hh) (const u64 2))
    (let mlen2 (call (inst snap u64) hh (const u64 1) (const u64 8)
                     (const u64 0)))
    (call assert_eq_u64
      (call (inst fold u64 u64) mlen2 (const u64 82) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 82))
    ; head mismatch
    (let mhead1 (call (inst snap u64) hh (const u64 2) (const u64 8)
                      (const u64 1)))
    (call (inst each u64) mhead1 (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 16) (const u64 0))
      (const u64 0))
    (let mhead2 (call (inst snap u64) hh (const u64 2) (const u64 8)
                      (const u64 1)))
    (call assert_eq_u64
      (call (inst fold u64 u64) mhead2 (const u64 83) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 83))
    (call assert_eq_u64 (bytes.len hh) (const u64 88))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 8) (const u64 0))
      (const u64 2))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 16) (const u64 0))
      (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 24) (const u64 0))
      (const u64 5))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 32) (const u64 0))
      (const u64 6))
    (call assert_eq_u64
      (call (inst get_or_h u64) hh (const u64 0) (const u64 0))
      (const u64 5))
    (call assert_eq_u64
      (call (inst get_or_h u64) hh (const u64 1) (const u64 0))
      (const u64 6))
    (println "mismatch ok")
    (bytes.free hh)

    ; Corrupted bytes headers (Deque fields match corrupted header, yet
    ; valid<T> rejects them): callback not called, no free, header intact.
    (let ch0 (call (inst new u64)))
    (let ch1 (call (inst push_back u64) ch0 (const u64 7)))
    (let ch2 (call (inst push_back u64) ch1 (const u64 8)))
    (let chh (get ch2 buf))
    (drop ch2)
    ; corrupted cap (3 is not a power of two and length disagrees)
    (let cs1 (bytes.store_u64_le chh (const u64 0) (const u64 3)))
    (let ccap1 (call (inst snap u64) chh (const u64 2) (const u64 3)
                     (const u64 0)))
    (call (inst each u64) ccap1 (const u64 0) (fnref trap_unit_u64))
    (let ccap2 (call (inst snap u64) chh (const u64 2) (const u64 3)
                     (const u64 0)))
    (call assert_eq_u64
      (call (inst fold u64 u64) ccap2 (const u64 71) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 71))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 0) (const u64 0))
      (const u64 3))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 8) (const u64 0))
      (const u64 2))
    (let cs2 (bytes.store_u64_le chh (const u64 0) (const u64 8)))
    ; corrupted len (9 > cap 8)
    (let cs3 (bytes.store_u64_le chh (const u64 8) (const u64 9)))
    (let clen1 (call (inst snap u64) chh (const u64 9) (const u64 8)
                     (const u64 0)))
    (call (inst each u64) clen1 (const u64 0) (fnref trap_unit_u64))
    (let clen2 (call (inst snap u64) chh (const u64 9) (const u64 8)
                     (const u64 0)))
    (call assert_eq_u64
      (call (inst fold u64 u64) clen2 (const u64 72) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 72))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 8) (const u64 0))
      (const u64 9))
    (let cs4 (bytes.store_u64_le chh (const u64 8) (const u64 2)))
    ; corrupted head (8 >= cap 8)
    (let cs5 (bytes.store_u64_le chh (const u64 16) (const u64 8)))
    (let chead1 (call (inst snap u64) chh (const u64 2) (const u64 8)
                      (const u64 8)))
    (call (inst each u64) chead1 (const u64 0) (fnref trap_unit_u64))
    (let chead2 (call (inst snap u64) chh (const u64 2) (const u64 8)
                      (const u64 8)))
    (call assert_eq_u64
      (call (inst fold u64 u64) chead2 (const u64 73) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 73))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 16) (const u64 0))
      (const u64 8))
    (let cs6 (bytes.store_u64_le chh (const u64 16) (const u64 0)))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 8) (const u64 0))
      (const u64 2))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 16) (const u64 0))
      (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 24) (const u64 0))
      (const u64 7))
    (call assert_eq_u64
      (bytes.load_u64_le chh (const u64 32) (const u64 0))
      (const u64 8))
    (println "corrupted header ok")
    (bytes.free chh)

    ; Forged bytes header with wrong logical size for u64 stride: invalid.
    (let forged (bytes.new (const u64 24)))
    (let s1 (bytes.set_len forged (const u64 24)))
    (let s2 (bytes.store_u64_le forged (const u64 0) (const u64 4)))
    (let s3 (bytes.store_u64_le forged (const u64 8) (const u64 1)))
    (let fv1 (call (inst snap u64) forged (const u64 1) (const u64 4)
                   (const u64 0)))
    (call (inst each u64) fv1 (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64
      (bytes.load_u64_le forged (const u64 0) (const u64 0))
      (const u64 4))
    (let fv2 (call (inst snap u64) forged (const u64 1) (const u64 4)
                   (const u64 0)))
    (call assert_eq_u64
      (call (inst fold u64 u64) fv2 (const u64 44) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 44))
    (call assert_eq_u64
      (bytes.load_u64_le forged (const u64 8) (const u64 0))
      (const u64 1))
    (call assert_eq_u64 (bytes.len forged) (const u64 24))
    (bytes.free forged)
    (println "forged header ok")

    (println "invalid ok")
    (println "gdeque each smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
try:
    ri = run("run", src)
except subprocess.TimeoutExpired:
    fail("interpreter timed out (a trap callback may have been invoked)")
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr, ri.stdout)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
if ri.stdout == expected + b"0\n":
    interp_lines = ri.stdout.splitlines()[:-1]
elif ri.stdout == expected:
    interp_lines = ri.stdout.splitlines()
else:
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")

# Native with ASan/LSan preloaded.
exe = tmp / "gdeque_each_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
try:
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=asan_env(), timeout=120)
except subprocess.TimeoutExpired:
    fail("native run timed out (a trap callback may have been invoked)")
if rn.returncode != 0:
    fail("native executable failed", f"rc={rn.returncode}", rn.stderr)
check_sanitizer("native", rn.stderr)
if rn.stderr:
    fail("native executable wrote stderr", rn.stderr)
if rn.stdout != expected:
    fail("native stdout mismatch",
         f"expected: {expected!r}", f"got: {rn.stdout!r}")
if interp_lines != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         interp_lines, rn.stdout.splitlines())
print("interpreter/native stdout lines match")

# emit-llvm determinism, instance symbols and no leaked template forms.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
h1 = sha256(ll1.stdout)
h2 = sha256(ll2.stdout)
if h1 != h2:
    fail("emit-llvm SHA-256 differs between runs", h1, h2)
print("emit-llvm sha256:", h1)
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")
ir = ll1.stdout.decode("utf-8", "replace")
defines = {}
for line in ir.splitlines():
    if line.startswith("define "):
        match = re.search(r"@([^\s(]+)\(", line)
        if match is not None:
            defines[match.group(1)] = defines.get(match.group(1), 0) + 1

required_instances = [
    "std_5F_5Fgdeque_5F_5Feach__1_2_u8",
    "std_5F_5Fgdeque_5F_5Feach__1_3_u32",
    "std_5F_5Fgdeque_5F_5Feach__1_3_u64",
    "std_5F_5Fgdeque_5F_5Feach__1_3_u16",
    "std_5F_5Fgdeque_5F_5Ffold__2_2_u8_3_u64",
    "std_5F_5Fgdeque_5F_5Ffold__2_3_u32_3_u32",
    "std_5F_5Fgdeque_5F_5Ffold__2_3_u64_3_u64",
    "std_5F_5Fgdeque_5F_5Ffold__2_3_u16_3_u64",
]
for needle in required_instances:
    if not any(needle in sym for sym in defines):
        fail(f"emit-llvm missing each/fold instance symbol containing {needle}")

add_inst = [sym for sym in defines if "add_5Fgeneric__1_3_u64" in sym]
if len(add_inst) != 1:
    fail("shared add_generic<u64> instance definition count mismatch",
         add_inst)
if defines[add_inst[0]] != 1:
    fail("shared add_generic<u64> instance defined more than once",
         f"{add_inst[0]}: {defines[add_inst[0]]}")
print("shared generic callback instance:", add_inst[0])

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
cb_lib_src = cross / "gdeque_cb_lib.anl"
cb_lib_src.write_text(f'''(anl 1
  (module gdeque_cb_cross_lib)
  (import "{ANLS}/gdeque.anl"
    (only Deque new push_back push_front each fold))
  (fn unit_cb (params (x u64)) (ret unit) (effects)
    (drop x)
    (return (const unit)))
  (fn hash_cb (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add (mul acc (const u64 10)) x)))
  (fn fold_sum_u64
    (params (x u64)) (ret u64) (effects alloc)
    (let d (call (inst new u64)))
    (let d1 (call (inst push_back u64) d x))
    (let d2 (call (inst push_back u64) d1 (add x (const u64 1))))
    (let d3 (call (inst push_front u64) d2 (const u64 0)))
    (return
      (call (inst fold u64 u64) d3 (const u64 0) (const u64 0)
        (fnref hash_cb))))
  (fn run_each_u64
    (params (x u64)) (ret u64) (effects alloc)
    (let d (call (inst new u64)))
    (let d1 (call (inst push_front u64) d x))
    (let d2 (call (inst push_back u64) d1 (add x (const u64 1))))
    (call (inst each u64) d2 (const u64 0) (fnref unit_cb))
    (return (add x (const u64 1)))))
''')
cb_lib_anh = cross / "gdeque_cb_lib.anh"
cb_lib_anh2 = cross / "gdeque_cb_lib2.anh"
r1 = run("anh", cb_lib_src, "-o", cb_lib_anh)
r2 = run("anh", cb_lib_src, "-o", cb_lib_anh2)
if r1.returncode != 0 or r1.stderr or r2.returncode != 0 or r2.stderr:
    fail("anh generation failed", r1.stderr, r2.stderr)
if not cb_lib_anh.exists() or not cb_lib_anh2.exists():
    fail("anh did not write interface files")
if cb_lib_anh.read_bytes() != cb_lib_anh2.read_bytes():
    fail("anh output is not deterministic")
cb_anh_text = cb_lib_anh.read_text()
cb_anh_needles = [
    "(templates",
    "(fn std__gdeque__each (type-params (T)) (params (v (std__gdeque__Deque T)) (fallback T) (f (fn (params T) (ret unit) (effects)))) (ret unit) (effects alloc)",
    "(fn std__gdeque__fold (type-params (T U)) (params (v (std__gdeque__Deque T)) (init U) (fallback T) (f (fn (params U T) (ret U) (effects)))) (ret U) (effects alloc)",
    "(fn fold_sum_u64",
    "(fn run_each_u64",
]
for needle in cb_anh_needles:
    if needle not in cb_anh_text:
        fail(f"cross-module .anh missing {needle!r}", cb_anh_text)
print(f"cross-module callback .anh sha256={sha256(cb_lib_anh.read_bytes())}")
rchk = run("anh", "--check", cb_lib_anh, cb_lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gdeque_cb_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cb_main_src = cross / "gdeque_cb_main.anl"
cb_main_src.write_text(f'''(anl 1
  (module gdeque_cb_cross_main)
  (import "{cb_lib_src}" (only fold_sum_u64 run_each_u64))
  (import "{ANLS}/gdeque.anl"
    (only Deque new push_back each fold))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn hash_local (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add (mul acc (const u64 10)) x)))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64 (call fold_sum_u64 (const u64 5)))
    (call println_u64 (call run_each_u64 (const u64 7)))
    (let d (call (inst new u64)))
    (let d1 (call (inst push_back u64) d (const u64 3)))
    (let d2 (call (inst push_back u64) d1 (const u64 4)))
    (call println_u64
      (call (inst fold u64 u64) d2 (const u64 0) (const u64 0)
        (fnref hash_local)))
    (return (const u32 0))))
''')
cb_cross_expected = b"56\n8\n34\n"
rc = run("check", cb_main_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gdeque_cb_cross_main" not in rc.stdout):
    fail("callback cross check failed", rc.stdout, rc.stderr)
print("callback cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cb_main_src)
if rr.returncode != 0 or rr.stderr:
    fail("callback cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cb_cross_interp_lines = (
    rr.stdout.splitlines()[:-1] if rr.stdout == cb_cross_expected + b"0\n"
    else rr.stdout.splitlines())
if cb_cross_expected + b"0\n" != rr.stdout and rr.stdout != cb_cross_expected:
    fail("callback cross interpreter stdout mismatch",
         f"expected: {cb_cross_expected!r}", f"got: {rr.stdout!r}")
cb_cross_exe = cross / "gdeque_cb_main"
rb2 = run("build", cb_main_src, "-o", cb_cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("callback cross native build failed", rb2.stderr)
print("callback cross build with matching .anh: ok")
rxn = subprocess.run([str(cb_cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env(), timeout=120)
if rxn.returncode != 0:
    fail("callback cross native executable failed", f"rc={rxn.returncode}",
         rxn.stderr)
check_sanitizer("callback cross native", rxn.stderr)
if rxn.stderr:
    fail("callback cross native executable wrote stderr", rxn.stderr)
if rxn.stdout != cb_cross_expected:
    fail("callback cross native stdout mismatch",
         f"expected: {cb_cross_expected!r}", f"got: {rxn.stdout!r}")
if cb_cross_interp_lines != rxn.stdout.splitlines():
    fail("callback cross interpreter/native stdout lines differ",
         cb_cross_interp_lines, rxn.stdout.splitlines())
print("callback cross program stdout:")
sys.stdout.write(rxn.stdout.decode("utf-8"))

# Negative callback signature/effect diagnostics.
negatives = [
    ("each io callback", f'''(anl 1 (module neg_gdeque_each_io)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u64)) (ret unit) (effects io)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("each alloc callback", f'''(anl 1 (module neg_gdeque_each_alloc)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u64)) (ret unit) (effects alloc)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("fold io callback", f'''(anl 1 (module neg_gdeque_fold_io)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects io)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("fold alloc callback", f'''(anl 1 (module neg_gdeque_fold_alloc)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects alloc)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (return (cast wrap u32 r))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong arity callback", f'''(anl 1 (module neg_gdeque_each_arity)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (a u64) (b u64)) (ret unit) (effects)
    (drop a) (drop b) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong param type callback", f'''(anl 1 (module neg_gdeque_each_param)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u32)) (ret unit) (effects)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong param type callback", f'''(anl 1 (module neg_gdeque_fold_param)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u32)) (ret u64) (effects)
    (drop x) (return acc))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong return callback", f'''(anl 1 (module neg_gdeque_each_ret)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u64)) (ret u64) (effects) (return x))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong return callback", f'''(anl 1 (module neg_gdeque_fold_ret)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u64)) (ret u32) (effects)
    (drop acc) (drop x) (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("each wrong fallback type", f'''(anl 1 (module neg_gdeque_each_fb)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u64)) (ret unit) (effects)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u32 0) (fnref cb))
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
    ("fold wrong fallback type", f'''(anl 1 (module neg_gdeque_fold_fb)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u32 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
''', ("call argument type mismatch", "function value signature mismatch")),
]
for name, text, messages in negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if ("E_TYPE_MISMATCH" not in combined and
            "E_TYPE_INVALID" not in combined and
            "E_EFFECT_MISMATCH" not in combined):
        fail(f"{name}: missing documented type/effect diagnostic", combined)
    if not any(msg in combined for msg in messages):
        fail(f"{name}: missing signature mismatch message", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

missing_inst_negatives = [
    ("each missing inst", f'''(anl 1 (module neg_gdeque_each_noinst)
  (import "{ANLS}/gdeque.anl" (only Deque new each))
  (fn cb (params (x u64)) (ret unit) (effects)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call each v (const u64 0) (fnref cb))
    (return (const u32 0))))
'''),
    ("fold missing inst", f'''(anl 1 (module neg_gdeque_fold_noinst)
  (import "{ANLS}/gdeque.anl" (only Deque new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call fold u64 u64 v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
'''),
]
for name, text in missing_inst_negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if "E_TYPE_INVALID" not in combined:
        fail(f"{name}: missing E_TYPE_INVALID", combined)
    if "has type parameters; use (call (inst" not in combined:
        fail(f"{name}: missing missing-inst diagnostic", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

ownership_negatives = [
    ("each consumes v", f'''(anl 1 (module neg_gdeque_each_consume)
  (import "{ANLS}/gdeque.anl" (only Deque new each len))
  (fn cb (params (x u64)) (ret unit) (effects)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (let n (call (inst len u64) v))
    (drop n)
    (return (const u32 0))))
'''),
    ("fold consumes v", f'''(anl 1 (module neg_gdeque_fold_consume)
  (import "{ANLS}/gdeque.anl" (only Deque new fold len))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (let n (call (inst len u64) v))
    (drop n)
    (return (cast wrap u32 r))))
'''),
]
for name, text in ownership_negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    if "E_INIT_READ" not in combined or "moved" not in combined:
        fail(f"{name}: expected use-of-moved diagnostic", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

print("gdeque each smoke ok")
