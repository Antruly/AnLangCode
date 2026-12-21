#!/usr/bin/env python3
"""Verify std.gset generic GSet<K> module (stage A) on interpreter and native."""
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


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None, timeout=180):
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


def split_interp(stdout, expected):
    if stdout == expected + b"0\n":
        return stdout.splitlines()[:-1]
    if stdout == expected:
        return stdout.splitlines()
    return None


module_text = (ANLS / "gset.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gset.anl contains forbidden token {forbidden!r}")
print("gset.anl source check: no unsafe/ptr.* tokens")

STATIC_HELPERS = r'''  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))

  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))

  (fn hash_zero
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (drop k)
    (return (const u64 0)))

  (fn hash_lowbit
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (band (cast wrap u64 k) (const u64 1))))

  (fn hash_u64
    (params (k u64)) (ret u64) (effects)
    (return k))

  (fn eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))

  (fn snap
    (type-params (K))
    (params (h i64) (n u64) (c u64) (st u32) (fl u32))
    (ret (GSet K)) (effects)
    (return
      (make (GSet K)
        (field buf h)
        (field len n)
        (field cap c)
        (field stride st)
        (field flags fl))))

  (fn copy_bytes
    (params (src i64) (off u64) (end u64) (dst i64)) (ret unit) (effects alloc)
    (let i off)
    (while (lt i end) (do
      (let b (bytes.get_u8 src i (const u32 0)))
      (let s (bytes.set_u8 dst i b))
      (drop s)
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn same_bytes
    (params (a i64) (b i64) (off u64) (end u64)) (ret bool) (effects alloc)
    (let n (sub end off))
    (let sa (bytes.as_string a off n))
    (let sb (bytes.as_string b off n))
    (return (str.eq sa sb)))

  (fn snapshot_bytes
    (params (h i64) (n u64)) (ret i64) (effects alloc)
    (let dst (bytes.new n))
    (if (le dst (const i64 0)) (do (return dst)) (do))
    (let src (bytes.as_string h (const u64 0) n))
    (let ok (bytes.append_range dst src (const u64 0) n))
    (if (not ok) (do (bytes.free dst) (return (const i64 0))) (do))
    (return dst))

  (fn check_zero_range
    (params (h i64) (off u64) (end u64)) (ret unit) (effects alloc abort)
    (let j off)
    (while (lt j end) (do
      (call assert_eq_u64
        (cast wrap u64 (bytes.get_u8 h j (const u32 0)))
        (const u64 0))
      (set j (add j (const u64 1)))))
    (return (const unit)))

  (fn check_slot_tail
    (type-params (K))
    (params (h i64) (count u64)) (ret unit) (effects alloc abort)
    (let ks (sizeof K))
    (let sz (call slot_size))
    (let i (const u64 0))
    (while (lt i count) (do
      (let base (call slot_off i))
      (call check_zero_range h (add base (const u64 4))
        (add base (const u64 8)))
      (call check_zero_range h (add (add base (const u64 8)) ks)
        (add base sz))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn check_header
    (type-params (K))
    (params (h i64)) (ret unit) (effects alloc abort)
    (call assert_eq_u64 (bytes.len h) (const u64 176))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 0) (const u64 0)) (call magic))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 8) (const u64 0)) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 32) (const u64 0)) (sizeof K))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 36) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 40) (const u64 0)) (const u64 0))
    (call assert_true (call valid_header h))
    (call assert_true (call (inst valid K) h))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (call check_zero_range h (const u64 48) (const u64 176))
    (return (const unit)))

  (fn check_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "helpers")
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 8))
    (call assert_eq_u64 (call header_len) (const u64 48))
    (call assert_eq_u64 (call slot_size) (const u64 16))
    (call assert_eq_u64 (call magic) (const u64 7454413357118914561))
    (call assert_eq_u64 (call slot_off (const u64 0)) (const u64 48))
    (call assert_eq_u64 (call slot_off (const u64 3)) (const u64 96))
    (call assert_true (call (inst supported u8)))
    (call assert_true (call (inst supported u32)))
    (call assert_true (call (inst supported u64)))
    (call assert_false (call (inst supported u16)))
    (call assert_eq_u64 (call mix64 (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call mix64 (const u64 1))
      (const u64 12994781566227106604))
    (call assert_eq_u64 (call mix64 (const u64 42))
      (const u64 9297814886316923340))
    (call assert_eq_u64 (call mix64 (const u64 1311768467463790320))
      (const u64 1781385183907554200))
    (call assert_eq_u64 (call probe_start (const u64 0) (const u64 8))
      (const u64 0))
    (call assert_eq_u64 (call probe_start (const u64 1) (const u64 8))
      (const u64 4))
    (call assert_eq_u64 (call probe_start (const u64 42) (const u64 8))
      (const u64 4))
    (call assert_eq_u64
      (call probe_start (const u64 1311768467463790320) (const u64 16))
      (const u64 8))
    (call println_u64 (call max_cap))
    (call println_u64 (call initial_cap))
    (call println_u64 (call header_len))
    (call println_u64 (call slot_size))
    (call println_u64 (call magic))
    (call println_u64 (call slot_off (const u64 0)))
    (call println_u64 (call mix64 (const u64 1)))
    (call println_u64 (call mix64 (const u64 42)))
    (call println_u64 (call mix64 (const u64 1311768467463790320)))
    (call println_u64 (call probe_start (const u64 1) (const u64 8)))
    (call println_u64 (call probe_start (const u64 42) (const u64 16)))
    (println "helpers ok")
    (return (const unit)))

  (fn check_stride_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "stride")
    (let h (bytes.new (const u64 32)))
    (if (le h (const i64 0)) (do (abort)) (do))
    (if (not (bytes.set_len h (const u64 32))) (do (abort)) (do))
    (call assert_true
      (call (inst store_key u64) h (const u64 0) (const u64 42)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_key u64) h (const u64 0)))
      (const u64 42))
    (call assert_true
      (call (inst store_key u8) h (const u64 8) (const u8 171)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_key u8) h (const u64 8)))
      (const u64 171))
    (call check_zero_range h (const u64 9) (const u64 16))
    (call assert_true
      (call (inst store_key u32) h (const u64 16) (const u32 287454020)))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 16) (const u64 0))
      (const u64 287454020))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 16)))
      (const u64 287454020))
    (call check_zero_range h (const u64 20) (const u64 32))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 32)))
      (const u64 0))
    (call assert_false
      (call (inst store_key u32) h (const u64 30) (const u32 1)))
    (call check_zero_range h (const u64 30) (const u64 32))
    (call println_u64
      (cast wrap u64 (call (inst load_key u8) h (const u64 8))))
    (call println_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 16))))
    (call println_u64
      (cast wrap u64 (call (inst load_key u64) h (const u64 0))))
    (call println_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 32))))
    (bytes.free h)
    (println "stride ok")
    (return (const unit)))

  (fn ins_code
    (type-params (K))
    (params
      (h i64)
      (cnt u64)
      (cap u64)
      (key K)
      (hsh (fn (params K) (ret u64) (effects)))
      (eql (fn (params K K) (ret bool) (effects))))
    (ret u64) (effects alloc abort)
    (let r
      (call (inst insert K)
        (call (inst snap K) h cnt cap
          (cast wrap u32 (sizeof K)) (const u32 0))
        key hsh eql))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let s (get r set))
    (drop r)
    (let b (get s buf))
    (let l (get s len))
    (let c (get s cap))
    (let st (get s stride))
    (let fl (get s flags))
    (drop s)
    (call assert_eq_i64 b h)
    (call assert_eq_u64 c cap)
    (call assert_eq_u64 (cast wrap u64 st) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 fl) (const u64 0))
    (if ok
      (do
        (if ins
          (do (call assert_eq_u64 l (add cnt (const u64 1))))
          (do (call assert_eq_u64 l cnt))))
      (do
        (call assert_false ins)
        (call assert_eq_u64 l cnt)))
    (return
      (add (select ok (const u64 1) (const u64 0))
           (select ins (const u64 2) (const u64 0)))))
'''

STATIC_BASIC = r'''  (fn check_basic
    (type-params (K))
    (params (label string) (base u64)) (ret unit) (effects io alloc abort)
    (println label)
    (let stk (cast wrap u32 (sizeof K)))
    (let k1 (cast wrap K (add base (const u64 1))))
    (let k2 (cast wrap K (add base (const u64 2))))
    (let k3 (cast wrap K (add base (const u64 3))))
    (let k4 (cast wrap K (add base (const u64 4))))
    (let k5 (cast wrap K (add base (const u64 5))))
    (let k6 (cast wrap K (add base (const u64 6))))
    (let s0 (call (inst new K)))
    (let h (get s0 buf))
    (drop s0)
    (call (inst check_header K) h)
    (let s1 (call (inst new K)))
    (let h1 (get s1 buf))
    (let n1 (call (inst len K) s1))
    (call assert_eq_u64 n1 (const u64 0))
    (call (inst free K)
      (call (inst snap K) h1 (const u64 0) (const u64 8) stk (const u32 0)))
    (let s2 (call (inst new K)))
    (let h2 (get s2 buf))
    (let c2 (call (inst capacity K) s2))
    (call assert_eq_u64 c2 (const u64 8))
    (call (inst free K)
      (call (inst snap K) h2 (const u64 0) (const u64 8) stk (const u32 0)))
    (println "init")
    (call println_u64 (call (inst len_h K) h))
    (call println_u64 (call (inst capacity_h K) h))
    (call println_u64 (bytes.len h))
    (println "val")
    (call println_u64 n1)
    (call println_u64 c2)
    (println "ins")
    (let code1
      (call (inst ins_code K) h (const u64 0) (const u64 8) k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 code1 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 1))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)) (const u64 1))
    (call (inst check_slot_tail K) h (const u64 8))
    (call println_u64 (band code1 (const u64 1)))
    (call println_u64 (shr code1 (const u64 1)))
    (call println_u64 (call (inst len_h K) h))
    (println "contains")
    (let ch1
      (call (inst contains_h K) h k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ch2
      (call (inst contains_h K) h k2
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_true ch1)
    (call assert_false ch2)
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 1))
    (let cv1
      (call (inst contains K)
        (call (inst snap K) h (const u64 1) (const u64 8) stk (const u32 0))
        k1 (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let cv2
      (call (inst contains K)
        (call (inst snap K) h (const u64 1) (const u64 8) stk (const u32 0))
        k2 (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_true cv1)
    (call assert_false cv2)
    (call println_u64 (select ch1 (const u64 1) (const u64 0)))
    (call println_u64 (select ch2 (const u64 1) (const u64 0)))
    (call println_u64 (select cv1 (const u64 1) (const u64 0)))
    (call println_u64 (select cv2 (const u64 1) (const u64 0)))
    (println "dup")
    (let before (call snapshot_bytes h (const u64 176)))
    (let code2
      (call (inst ins_code K) h (const u64 1) (const u64 8) k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 code2 (const u64 1))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 1))
    (let unch (call same_bytes h before (const u64 0) (const u64 176)))
    (call assert_true unch)
    (bytes.free before)
    (call println_u64 (band code2 (const u64 1)))
    (call println_u64 (shr code2 (const u64 1)))
    (call println_u64 (call (inst len_h K) h))
    (call println_u64 (select unch (const u64 1) (const u64 0)))
    (println "collide")
    (let sz (call (inst new K)))
    (let zh (get sz buf))
    (drop sz)
    (let zc1
      (call (inst ins_code K) zh (const u64 0) (const u64 8) k1
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let zc2
      (call (inst ins_code K) zh (const u64 1) (const u64 8) k2
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let zc3
      (call (inst ins_code K) zh (const u64 2) (const u64 8) k3
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let zc4
      (call (inst ins_code K) zh (const u64 3) (const u64 8) k4
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 zc1 (const u64 3))
    (call assert_eq_u64 zc2 (const u64 3))
    (call assert_eq_u64 zc3 (const u64 3))
    (call assert_eq_u64 zc4 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) zh) (const u64 4))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) zh
          (add (call slot_off (const u64 0)) (const u64 8))))
      (add base (const u64 1)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) zh
          (add (call slot_off (const u64 1)) (const u64 8))))
      (add base (const u64 2)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) zh
          (add (call slot_off (const u64 2)) (const u64 8))))
      (add base (const u64 3)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) zh
          (add (call slot_off (const u64 3)) (const u64 8))))
      (add base (const u64 4)))
    (call assert_eq_u64
      (bytes.load_u32_le zh (call slot_off (const u64 0)) (const u64 0))
      (const u64 1))
    (call assert_eq_u64
      (bytes.load_u32_le zh (call slot_off (const u64 1)) (const u64 0))
      (const u64 1))
    (call assert_eq_u64
      (bytes.load_u32_le zh (call slot_off (const u64 2)) (const u64 0))
      (const u64 1))
    (call assert_eq_u64
      (bytes.load_u32_le zh (call slot_off (const u64 3)) (const u64 0))
      (const u64 1))
    (call (inst check_slot_tail K) zh (const u64 8))
    (let zfound
      (call (inst contains_h K) zh k1
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let zmiss
      (call (inst contains_h K) zh
        (cast wrap K (add base (const u64 99)))
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_true zfound)
    (call assert_false zmiss)
    (call (inst free K)
      (call (inst snap K) zh (const u64 4) (const u64 8) stk (const u32 0)))
    (let sl (call (inst new K)))
    (let lh (get sl buf))
    (drop sl)
    (let lc1
      (call (inst ins_code K) lh (const u64 0) (const u64 8) k1
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let lc2
      (call (inst ins_code K) lh (const u64 1) (const u64 8) k2
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let lc3
      (call (inst ins_code K) lh (const u64 2) (const u64 8) k3
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let lc4
      (call (inst ins_code K) lh (const u64 3) (const u64 8) k4
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 lc1 (const u64 3))
    (call assert_eq_u64 lc2 (const u64 3))
    (call assert_eq_u64 lc3 (const u64 3))
    (call assert_eq_u64 lc4 (const u64 3))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) lh
          (add (call slot_off (const u64 0)) (const u64 8))))
      (add base (const u64 2)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) lh
          (add (call slot_off (const u64 1)) (const u64 8))))
      (add base (const u64 4)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) lh
          (add (call slot_off (const u64 4)) (const u64 8))))
      (add base (const u64 1)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key K) lh
          (add (call slot_off (const u64 5)) (const u64 8))))
      (add base (const u64 3)))
    (call assert_eq_u64
      (bytes.load_u32_le lh (call slot_off (const u64 2)) (const u64 0))
      (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le lh (call slot_off (const u64 3)) (const u64 0))
      (const u64 0))
    (call (inst check_slot_tail K) lh (const u64 8))
    (let l1
      (call (inst contains_h K) lh k1
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let l2
      (call (inst contains_h K) lh k2
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let l3
      (call (inst contains_h K) lh k3
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let l4
      (call (inst contains_h K) lh k4
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let lok (and (and l1 l2) (and l3 l4)))
    (let c5
      (call (inst contains_h K) lh
        (cast wrap K (add base (const u64 5)))
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (let c6
      (call (inst contains_h K) lh
        (cast wrap K (add base (const u64 6)))
        (fnref (inst hash_lowbit K)) (fnref (inst eq_any K))))
    (call assert_true lok)
    (call assert_false c5)
    (call assert_false c6)
    (call (inst free K)
      (call (inst snap K) lh (const u64 4) (const u64 8) stk (const u32 0)))
    (call println_u64 (select zfound (const u64 1) (const u64 0)))
    (call println_u64 (select zmiss (const u64 1) (const u64 0)))
    (call println_u64 (select lok (const u64 1) (const u64 0)))
    (call println_u64 (select c5 (const u64 1) (const u64 0)))
    (call println_u64 (select c6 (const u64 1) (const u64 0)))
    (println "full")
    (let sf (call (inst new K)))
    (let fh (get sf buf))
    (drop sf)
    (let fc1
      (call (inst ins_code K) fh (const u64 0) (const u64 8) k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let fc2
      (call (inst ins_code K) fh (const u64 1) (const u64 8) k2
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let fc3
      (call (inst ins_code K) fh (const u64 2) (const u64 8) k3
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let fc4
      (call (inst ins_code K) fh (const u64 3) (const u64 8) k4
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let fc5
      (call (inst ins_code K) fh (const u64 4) (const u64 8) k5
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let fc6
      (call (inst ins_code K) fh (const u64 5) (const u64 8) k6
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 fc1 (const u64 3))
    (call assert_eq_u64 fc2 (const u64 3))
    (call assert_eq_u64 fc3 (const u64 3))
    (call assert_eq_u64 fc4 (const u64 3))
    (call assert_eq_u64 fc5 (const u64 3))
    (call assert_eq_u64 fc6 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) fh) (const u64 6))
    (let beforef (call snapshot_bytes fh (const u64 176)))
    (let k7 (cast wrap K (add base (const u64 7))))
    (let c7
      (call (inst ins_code K) fh (const u64 6) (const u64 8) k7
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 c7 (const u64 0))
    (call assert_eq_u64 (call (inst len_h K) fh) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h K) fh) (const u64 8))
    (call assert_false
      (call (inst contains_h K) fh k7
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let unchf (call same_bytes fh beforef (const u64 0) (const u64 176)))
    (call assert_true unchf)
    (call println_u64 (band c7 (const u64 1)))
    (call println_u64 (shr c7 (const u64 1)))
    (call println_u64 (call (inst len_h K) fh))
    (call println_u64 (call (inst capacity_h K) fh))
    (call println_u64 (select unchf (const u64 1) (const u64 0)))
    (println "full_dup")
    (let cd
      (call (inst ins_code K) fh (const u64 6) (const u64 8) k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 cd (const u64 1))
    (call assert_eq_u64 (call (inst len_h K) fh) (const u64 6))
    (let unchd (call same_bytes fh beforef (const u64 0) (const u64 176)))
    (call assert_true unchd)
    (call println_u64 cd)
    (call println_u64 (call (inst len_h K) fh))
    (call println_u64 (select unchd (const u64 1) (const u64 0)))
    (bytes.free beforef)
    (call (inst free K)
      (call (inst snap K) fh (const u64 6) (const u64 8) stk (const u32 0)))
    (call (inst free K)
      (call (inst snap K) h (const u64 1) (const u64 8) stk (const u32 0)))
    (println "ok")
    (return (const unit)))
'''

STATIC_INVALID = r'''  (fn wu64
    (params (h i64) (off u64) (val u64)) (ret unit) (effects alloc abort)
    (if (not (bytes.store_u64_le h off val)) (do (abort)) (do))
    (return (const unit)))

  (fn wu32
    (params (h i64) (off u64) (val u64)) (ret unit) (effects alloc abort)
    (if (not (bytes.store_u32_le h off (cast wrap u32 val)))
      (do (abort))
      (do))
    (return (const unit)))

  (fn verify_bad
    (params (label string) (h i64) (n u64)) (ret unit) (effects io alloc abort)
    (println label)
    (let before (call snapshot_bytes h n))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 0))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_false
      (call (inst contains_h u64) h (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_false
      (call (inst contains u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0))
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let r
      (call (inst insert u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0))
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get r ok))
    (call assert_false (get r inserted))
    (let rs (get r set))
    (drop r)
    (call assert_eq_i64 (get rs buf) h)
    (call assert_eq_u64 (get rs len) (const u64 2))
    (call assert_eq_u64 (get rs cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs flags)) (const u64 0))
    (drop rs)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 2) (const u64 8)
        (const u32 8) (const u32 0)))
    (let after (call snapshot_bytes h n))
    (call assert_true (call same_bytes before after (const u64 0) n))
    (bytes.free before)
    (bytes.free after)
    (println "ok")
    (return (const unit)))

  (fn check_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid")
    (let s (call (inst new u64)))
    (let h (get s buf))
    (drop s)
    (let c1
      (call (inst ins_code u64) h (const u64 0) (const u64 8) (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (let c2
      (call (inst ins_code u64) h (const u64 1) (const u64 8) (const u64 9)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64 c1 (const u64 3))
    (call assert_eq_u64 c2 (const u64 3))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 2))
    (let orig (call snapshot_bytes h (const u64 176)))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 0) (const u64 0))
    (call verify_bad "magic0" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 0) (const u64 7454413357118914562))
    (call verify_bad "magic_plus1" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 0))
    (call verify_bad "cap0" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 4))
    (call verify_bad "cap4" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 3))
    (call verify_bad "cap3" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 12))
    (call verify_bad "cap12" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 1048577))
    (call verify_bad "cap1048577" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 8) (const u64 16))
    (call verify_bad "cap16_short" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 16) (const u64 9))
    (call verify_bad "len9" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 24) (const u64 9))
    (call verify_bad "tombs9" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 16) (const u64 5))
    (call wu64 h (const u64 24) (const u64 4))
    (call verify_bad "sum9" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu32 h (const u64 32) (const u64 0))
    (call verify_bad "stride0" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu32 h (const u64 32) (const u64 2))
    (call verify_bad "stride2" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu32 h (const u64 32) (const u64 16))
    (call verify_bad "stride16" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu32 h (const u64 36) (const u64 1))
    (call verify_bad "flags1" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (call wu64 h (const u64 40) (const u64 1))
    (call verify_bad "res1" h (const u64 176))
    (call copy_bytes orig (const u64 0) (const u64 176) h)
    (let sh (call snapshot_bytes orig (const u64 175)))
    (call verify_bad "short175" sh (const u64 175))
    (bytes.free sh)
    (let lg (bytes.new (const u64 177)))
    (if (le lg (const i64 0)) (do (abort)) (do))
    (if (not (bytes.set_len lg (const u64 177))) (do (abort)) (do))
    (call copy_bytes orig (const u64 0) (const u64 176) lg)
    (call verify_bad "long177" lg (const u64 177))
    (bytes.free lg)
    (let tr (bytes.new (const u64 47)))
    (if (le tr (const i64 0)) (do (abort)) (do))
    (if (not (bytes.set_len tr (const u64 47))) (do (abort)) (do))
    (call verify_bad "trunc47" tr (const u64 47))
    (bytes.free tr)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 2) (const u64 8)
        (const u32 8) (const u32 0)))
    (bytes.free orig)
    (println "invalid ok")
    (return (const unit)))

  (fn verify_zero_handle
    (params (h i64)) (ret unit) (effects alloc abort)
    (call assert_false (call valid_header h))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 0))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0)))
      (const u64 0))
    (call assert_false
      (call (inst contains_h u64) h (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_false
      (call (inst contains u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0))
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let r
      (call (inst insert u64)
        (call (inst snap u64) h (const u64 2) (const u64 8)
          (const u32 8) (const u32 0))
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get r ok))
    (call assert_false (get r inserted))
    (let rs (get r set))
    (drop r)
    (call assert_eq_i64 (get rs buf) h)
    (call assert_eq_u64 (get rs len) (const u64 2))
    (call assert_eq_u64 (get rs cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs flags)) (const u64 0))
    (drop rs)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 2) (const u64 8)
        (const u32 8) (const u32 0)))
    (return (const unit)))

  (fn check_bad_handles
    (params) (ret unit) (effects io alloc abort)
    (println "bad_handle")
    (call verify_zero_handle (const i64 0))
    (call verify_zero_handle (const i64 -1))
    (call verify_zero_handle (const i64 -100))
    (let inv (call (inst invalid u64)))
    (call assert_eq_i64 (get inv buf) (const i64 0))
    (call assert_eq_u64 (get inv len) (const u64 0))
    (call assert_eq_u64 (get inv cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get inv stride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get inv flags)) (const u64 0))
    (drop inv)
    (println "bad_handle ok")
    (return (const unit)))

  (fn check_mismatch_one
    (params (label string) (h i64) (n u64) (c u64) (st u32) (fl u32)
      (before i64))
    (ret unit) (effects io alloc abort)
    (println label)
    (call assert_false
      (call (inst contains u64)
        (call (inst snap u64) h n c st fl)
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let r
      (call (inst insert u64)
        (call (inst snap u64) h n c st fl)
        (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get r ok))
    (call assert_false (get r inserted))
    (let rs (get r set))
    (drop r)
    (call assert_eq_i64 (get rs buf) h)
    (call assert_eq_u64 (get rs len) n)
    (call assert_eq_u64 (get rs cap) c)
    (call assert_eq_u64 (cast wrap u64 (get rs stride)) (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get rs flags)) (cast wrap u64 fl))
    (drop rs)
    (let after (call snapshot_bytes h (const u64 176)))
    (call assert_true
      (call same_bytes before after (const u64 0) (const u64 176)))
    (bytes.free after)
    (println "ok")
    (return (const unit)))

  (fn check_mismatch
    (params) (ret unit) (effects io alloc abort)
    (println "mismatch")
    (let s (call (inst new u64)))
    (let h (get s buf))
    (drop s)
    (let c1
      (call (inst ins_code u64) h (const u64 0) (const u64 8) (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (let c2
      (call (inst ins_code u64) h (const u64 1) (const u64 8) (const u64 9)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64 c1 (const u64 3))
    (call assert_eq_u64 c2 (const u64 3))
    (let before (call snapshot_bytes h (const u64 176)))
    (call assert_true
      (call (inst contains_h u64) h (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call check_mismatch_one "len" h
      (const u64 3) (const u64 8) (const u32 8) (const u32 0) before)
    (call check_mismatch_one "cap" h
      (const u64 2) (const u64 16) (const u32 8) (const u32 0) before)
    (call check_mismatch_one "stride" h
      (const u64 2) (const u64 8) (const u32 4) (const u32 0) before)
    (call check_mismatch_one "flags" h
      (const u64 2) (const u64 8) (const u32 8) (const u32 1) before)
    (bytes.free before)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 2) (const u64 8)
        (const u32 8) (const u32 0)))
    (println "mismatch ok")
    (return (const unit)))

  (fn check_stride_mismatch
    (params) (ret unit) (effects io alloc abort)
    (println "stride_mismatch")
    (let s (call (inst new u64)))
    (let h (get s buf))
    (drop s)
    (let c1
      (call (inst ins_code u64) h (const u64 0) (const u64 8) (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64 c1 (const u64 3))
    (let before (call snapshot_bytes h (const u64 176)))
    (call assert_true (call valid_header h))
    (call assert_true (call (inst valid u64) h))
    (call assert_false (call (inst valid u8) h))
    (call assert_false (call (inst valid u32) h))
    (call assert_eq_u64 (call (inst len_h u8) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u32) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u8) h (const u8 7)
        (fnref (inst hash_any u8)) (fnref (inst eq_any u8))))
    (let r
      (call (inst insert u8)
        (call (inst snap u8) h (const u64 1) (const u64 8)
          (const u32 1) (const u32 0))
        (const u8 7)
        (fnref (inst hash_any u8)) (fnref (inst eq_any u8))))
    (call assert_false (get r ok))
    (call assert_false (get r inserted))
    (let rs (get r set))
    (drop r)
    (call assert_eq_i64 (get rs buf) h)
    (call assert_eq_u64 (get rs len) (const u64 1))
    (call assert_eq_u64 (get rs cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs stride)) (const u64 1))
    (call assert_eq_u64 (cast wrap u64 (get rs flags)) (const u64 0))
    (drop rs)
    (call (inst free u8)
      (call (inst snap u8) h (const u64 1) (const u64 8)
        (const u32 1) (const u32 0)))
    (call assert_true (call valid_header h))
    (let after (call snapshot_bytes h (const u64 176)))
    (call assert_true
      (call same_bytes before after (const u64 0) (const u64 176)))
    (bytes.free before)
    (bytes.free after)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 1) (const u64 8)
        (const u32 8) (const u32 0)))
    (println "ok")
    (return (const unit)))

  (fn check_u16
    (params) (ret unit) (effects io alloc abort)
    (println "u16")
    (let s16 (call (inst new u16)))
    (call assert_eq_i64 (get s16 buf) (const i64 0))
    (call assert_eq_u64 (get s16 len) (const u64 0))
    (call assert_eq_u64 (get s16 cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16 stride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get s16 flags)) (const u64 0))
    (drop s16)
    (let inv16 (call (inst invalid u16)))
    (call assert_eq_u64
      (call (inst len u16) inv16) (const u64 0))
    (let inv16b (call (inst invalid u16)))
    (call assert_eq_u64
      (call (inst capacity u16) inv16b) (const u64 0))
    (let inv16c (call (inst invalid u16)))
    (call assert_false
      (call (inst contains u16) inv16c (const u16 7)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (let inv16d (call (inst invalid u16)))
    (call (inst free u16) inv16d)
    (let s (call (inst new u64)))
    (let h (get s buf))
    (drop s)
    (let c1
      (call (inst ins_code u64) h (const u64 0) (const u64 8) (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64 c1 (const u64 3))
    (let before (call snapshot_bytes h (const u64 176)))
    (call assert_true (call valid_header h))
    (call assert_false (call (inst valid u16) h))
    (call assert_eq_u64 (call (inst len_h u16) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u16) h (const u16 7)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_eq_u64
      (call (inst len u16)
        (call (inst snap u16) h (const u64 1) (const u64 8)
          (const u32 2) (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u16)
        (call (inst snap u16) h (const u64 1) (const u64 8)
          (const u32 2) (const u32 0)))
      (const u64 0))
    (call assert_false
      (call (inst contains u16)
        (call (inst snap u16) h (const u64 1) (const u64 8)
          (const u32 2) (const u32 0))
        (const u16 7)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (let r
      (call (inst insert u16)
        (call (inst snap u16) h (const u64 1) (const u64 8)
          (const u32 2) (const u32 0))
        (const u16 7)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_false (get r ok))
    (call assert_false (get r inserted))
    (let rs (get r set))
    (drop r)
    (call assert_eq_i64 (get rs buf) h)
    (call assert_eq_u64 (get rs len) (const u64 1))
    (call assert_eq_u64 (get rs cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rs stride)) (const u64 2))
    (call assert_eq_u64 (cast wrap u64 (get rs flags)) (const u64 0))
    (drop rs)
    (call (inst free u16)
      (call (inst snap u16) h (const u64 1) (const u64 8)
        (const u32 2) (const u32 0)))
    (call assert_true (call valid_header h))
    (let after (call snapshot_bytes h (const u64 176)))
    (call assert_true
      (call same_bytes before after (const u64 0) (const u64 176)))
    (bytes.free before)
    (bytes.free after)
    (call (inst free u64)
      (call (inst snap u64) h (const u64 1) (const u64 8)
        (const u32 8) (const u32 0)))
    (println "u16 ok")
    (return (const unit)))
'''

INVALID_LABELS = [
    "magic0", "magic_plus1", "cap0", "cap4", "cap3", "cap12",
    "cap1048577", "cap16_short", "len9", "tombs9", "sum9",
    "stride0", "stride2", "stride16", "flags1", "res1",
    "short175", "long177", "trunc47",
]

expected_lines = [
    "helpers",
    "1048576", "8", "48", "16", "7454413357118914561", "48",
    "12994781566227106604", "9297814886316923340",
    "1781385183907554200", "4", "12",
    "helpers ok",
    "stride", "171", "287454020", "42", "0",
    "stride ok",
]
for label in ("u8", "u32", "u64"):
    expected_lines.extend([
        label,
        "init", "0", "8", "176",
        "val", "0", "8",
        "ins", "1", "1", "1",
        "contains", "1", "0", "1", "0",
        "dup", "1", "0", "1", "1",
        "collide", "1", "0", "1", "0", "0",
        "full", "0", "0", "6", "8", "1",
        "full_dup", "1", "6", "1",
        "ok",
    ])
expected_lines.append("invalid")
for label in INVALID_LABELS:
    expected_lines.extend([label, "ok"])
expected_lines.extend([
    "invalid ok",
    "bad_handle", "bad_handle ok",
    "mismatch", "len", "ok", "cap", "ok", "stride", "ok", "flags", "ok",
    "mismatch ok",
    "stride_mismatch", "ok",
    "u16", "u16 ok",
    "gset smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgset-"))
src = tmp / "gset_smoke.anl"
src.write_text(f'''(anl 1 (module gset_smoke_test)
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert new len_h capacity_h len capacity
          contains contains_h insert free
          max_cap initial_cap header_len slot_size magic slot_off
          supported mix64 probe_start valid_header valid load_key store_key
          invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_bool assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{STATIC_BASIC}
{STATIC_INVALID}
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_helpers)
    (call check_stride_helpers)
    (call (inst check_basic u8) "u8" (const u64 0))
    (call (inst check_basic u32) "u32" (const u64 100))
    (call (inst check_basic u64) "u64" (const u64 1000))
    (call check_invalid)
    (call check_bad_handles)
    (call check_mismatch)
    (call check_stride_mismatch)
    (call check_u16)
    (println "gset smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
ri = run("run", src)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
interp_lines = split_interp(ri.stdout, expected)
if interp_lines is None:
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")
print("interpreter stdout:")
sys.stdout.write(ri.stdout.decode("utf-8"))

# Native with ASan/LSan.
exe = tmp / "gset_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env(), timeout=180)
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
print("native stdout:")
sys.stdout.write(rn.stdout.decode("utf-8"))
print("native ASan/LSan: clean")

# emit-llvm determinism and monomorphized symbols.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
h1 = sha256(ll1.stdout)
h2 = sha256(ll2.stdout)
if b"anl_mono_" not in ll1.stdout:
    fail("emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")
syms = sorted(set(m.decode() for m in
                  re.findall(rb"anl_mono_[A-Za-z0-9_]+", ll1.stdout)))
for needle in ("gset_5F_5Fnew__", "gset_5F_5Finsert__",
               "gset_5F_5Fcontains__", "gset_5F_5Fcontains_5Fh__",
               "gset_5F_5Ffree__", "gset_5F_5Fvalid__",
               "gset_5F_5Fload_5Fkey__", "gset_5F_5Fstore_5Fkey__",
               "hash_5Fany__", "eq_5Fany__"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing monomorphized instance for {needle}")
print(f"emit-llvm sha256 run1={h1} run2={h2} identical=yes")
print(f"emit-llvm anl_mono symbols ({len(syms)}):",
      ", ".join(syms[:10]))

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gset_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gset_cross_lib)
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert new insert contains_h len_h capacity_h free))
  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))
  (fn set_roundtrip
    (type-params (K))
    (params (k1 K) (k2 K)) (ret bool) (effects alloc)
    (let s0 (call (inst new K)))
    (let r1 (call (inst insert K) s0 k1
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok1 (get r1 ok))
    (let ins1 (get r1 inserted))
    (let s1 (get r1 set))
    (drop r1)
    (let r2 (call (inst insert K) s1 k2
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok2 (get r2 ok))
    (let ins2 (get r2 inserted))
    (let s2 (get r2 set))
    (drop r2)
    (let h (get s2 buf))
    (let c1 (call (inst contains_h K) h k1
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let c2 (call (inst contains_h K) h k2
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let c3 (call (inst contains_h K) h k1
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let n (call (inst len_h K) h))
    (let cap (call (inst capacity_h K) h))
    (call (inst free K) s2)
    (let g1 (and ok1 ins1))
    (let g2 (and g1 (and ok2 ins2)))
    (let g3 (and g2 (and c1 c2)))
    (let g4 (and g3 c3))
    (let g5 (and g4 (and (eq n (const u64 2)) (eq cap (const u64 8)))))
    (return g5)))
''')
lib_anh = cross / "gset_lib.anh"
lib_anh2 = cross / "gset_lib2.anh"
r1 = run("anh", lib_src, "-o", lib_anh)
r2 = run("anh", lib_src, "-o", lib_anh2)
if r1.returncode != 0 or r1.stderr or r2.returncode != 0 or r2.stderr:
    fail("anh generation failed", r1.stderr, r2.stderr)
if not lib_anh.exists() or not lib_anh2.exists():
    fail("anh did not write interface files")
if lib_anh.read_bytes() != lib_anh2.read_bytes():
    fail("anh output is not deterministic")
anh_text = lib_anh.read_text()
anh_needles = [
    "(templates",
    "(type struct std__gset__GSet (type-params (K)) (field buf i64) "
    "(field len u64) (field cap u64) (field stride u32) "
    "(field flags u32))",
    "(type struct std__gset__GSetInsert (type-params (K)) "
    "(field set (std__gset__GSet K)) (field ok bool) "
    "(field inserted bool))",
    "(fn std__gset__new (type-params (K))",
    "(fn std__gset__insert (type-params (K))",
    "(fn std__gset__contains_h (type-params (K))",
    "(fn hash_any (type-params (T))",
    "(fn eq_any (type-params (T))",
    "(fn set_roundtrip (type-params (K))",
    "(call (inst std__gset__insert K)",
    "(fnref (inst hash_any K))",
    "(fnref (inst eq_any K))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
if re.search(r"^\s*\(fn\s+(?:std__gset__)?(?:find_slot|find_insert_slot|store_slot)\b",
             anh_text, re.MULTILINE):
    fail("cross-module .anh exported private helper template", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
print("cross-module .anh omits private probe helpers")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gset_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gset_cross_main.anl"
cross_src_text = f'''(anl 1
  (module gset_cross_main)
  (import "{lib_src}" (only set_roundtrip hash_any eq_any))
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert new insert contains_h len_h capacity_h free))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64
      (select (call (inst set_roundtrip u64) (const u64 7) (const u64 8))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select (call (inst set_roundtrip u8) (const u8 3) (const u8 4))
        (const u64 1) (const u64 0)))
    (let m0 (call (inst new u64)))
    (let r (call (inst insert u64) m0 (const u64 42)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok (get r ok))
    (let ins (get r inserted))
    (let m1 (get r set))
    (drop r)
    (call println_u64 (select ok (const u64 1) (const u64 0)))
    (call println_u64 (select ins (const u64 1) (const u64 0)))
    (let h (get m1 buf))
    (call println_u64
      (select (call (inst contains_h u64) h (const u64 42)
        (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select (call (inst contains_h u64) h (const u64 43)
        (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) h))
    (call println_u64 (call (inst capacity_h u64) h))
    (let r2 (call (inst insert u64) m1 (const u64 42)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok2 (get r2 ok))
    (let ins2 (get r2 inserted))
    (let m2 (get r2 set))
    (drop r2)
    (call println_u64 (select ok2 (const u64 1) (const u64 0)))
    (call println_u64 (select ins2 (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) (get m2 buf)))
    (call (inst free u64) m2)
    (return (const u32 0))))
'''
cross_src.write_text(cross_src_text)
cross_expected = b"1\n1\n1\n1\n1\n0\n1\n8\n1\n0\n1\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gset_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gset_cross_main"
rb2 = run("build", cross_src, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("cross native build failed", rb2.stderr)
print("cross build with matching .anh: ok")
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env(), timeout=180)
if rxn.returncode != 0:
    fail("cross native executable failed", f"rc={rxn.returncode}",
         rxn.stderr)
check_sanitizer("cross native", rxn.stderr)
if rxn.stderr:
    fail("cross native executable wrote stderr", rxn.stderr)
if rxn.stdout != cross_expected:
    fail("cross native stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rxn.stdout!r}")
if cross_interp_lines != rxn.stdout.splitlines():
    fail("cross interpreter/native stdout lines differ",
         cross_interp_lines, rxn.stdout.splitlines())
print("cross program stdout:")
sys.stdout.write(rxn.stdout.decode("utf-8"))

cll1 = run("emit-llvm", cross_src)
cll2 = run("emit-llvm", cross_src)
if (cll1.returncode != 0 or cll1.stderr or
        cll2.returncode != 0 or cll2.stderr):
    fail("cross emit-llvm failed", cll1.stderr, cll2.stderr)
if cll1.stdout != cll2.stdout:
    fail("cross emit-llvm is not deterministic")
ch1 = sha256(cll1.stdout)
ch2 = sha256(cll2.stdout)
if b"anl_mono_" not in cll1.stdout:
    fail("cross emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in cll1.stdout:
        fail(f"cross emit-llvm leaked {forbidden!r}")
csyms = sorted(set(m.decode() for m in
                   re.findall(rb"anl_mono_[A-Za-z0-9_]+", cll1.stdout)))
for needle in ("gset_5F_5Finsert__", "gset_5F_5Fcontains_5Fh__",
               "set_5Froundtrip__", "hash_5Fany__", "eq_5Fany__"):
    if not any(needle in sym for sym in csyms):
        fail(f"cross emit-llvm missing symbol {needle}")
print(f"cross emit-llvm sha256 run1={ch1} run2={ch2} identical=yes")

# Negative diagnostics probes.
probes = []
probes.append((
    "omitted inst insert",
    f'''(anl 1 (module gset_bad_inst)
  (import "{ANLS}/gset.anl" (only GSet new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call insert m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "has type parameters; use (call (inst",
     "std__gset__insert"),
))
probes.append((
    "wrong key type",
    f'''(anl 1 (module gset_bad_key)
  (import "{ANLS}/gset.anl" (only GSet new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64) m (const u32 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash io effect",
    f'''(anl 1 (module gset_bad_hash_io)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_io (params (k u64)) (ret u64) (effects io)
    (println "x") (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects io alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_io) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq alloc effect",
    f'''(anl 1 (module gset_bad_eq_alloc)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_alloc (params (a u64) (b u64)) (ret bool) (effects alloc)
    (drop a) (drop b) (return (const bool false)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_alloc)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash two params",
    f'''(anl 1 (module gset_bad_hash2)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash2 (params (a u64) (b u64)) (ret u64) (effects) (return a))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash2) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq one param",
    f'''(anl 1 (module gset_bad_eq1)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq1 (params (a u64)) (ret bool) (effects) (return (eq a a)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_u64) (fnref eq1)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq three params",
    f'''(anl 1 (module gset_bad_eq3)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq3 (params (a u64) (b u64) (c u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_u64) (fnref eq3)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash returns u32",
    f'''(anl 1 (module gset_bad_hash_ret)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_r (params (k u64)) (ret u32) (effects) (return (const u32 1)))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_r) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq returns u64",
    f'''(anl 1 (module gset_bad_eq_ret)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_r (params (a u64) (b u64)) (ret u64) (effects) (return a))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_r)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "type-arg arity insert",
    f'''(anl 1 (module gset_bad_targs)
  (import "{ANLS}/gset.anl" (only GSet new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64 u32) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH", "expects 1 type argument, got 2"),
))
probes.append((
    "type-arg arity new",
    f'''(anl 1 (module gset_bad_targs_new)
  (import "{ANLS}/gset.anl" (only GSet new))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (drop m)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH", "expects 1 type argument, got 2"),
))
probes.append((
    "type-arg arity new zero",
    f'''(anl 1 (module gset_bad_targs_new0)
  (import "{ANLS}/gset.anl" (only GSet new))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new)))
    (drop m)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH", "expects 1 type argument, got 0"),
))
probes.append((
    "type GSet zero args",
    f'''(anl 1 (module gset_bad_ty0)
  (import "{ANLS}/gset.anl" (only GSet))
  (fn take (params (m (GSet))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSet expects 1 type argument, got 0"),
))
probes.append((
    "type GSet two args",
    f'''(anl 1 (module gset_bad_ty2)
  (import "{ANLS}/gset.anl" (only GSet))
  (fn take (params (m (GSet u8 u32))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSet expects 1 type argument, got 2"),
))
probes.append((
    "type GSetInsert zero args",
    f'''(anl 1 (module gset_bad_tyi0)
  (import "{ANLS}/gset.anl" (only GSetInsert))
  (fn take (params (r (GSetInsert))) (ret unit) (effects)
    (drop r) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSetInsert expects 1 type argument, got 0"),
))
probes.append((
    "type GSetInsert two args",
    f'''(anl 1 (module gset_bad_tyi2)
  (import "{ANLS}/gset.anl" (only GSetInsert))
  (fn take (params (r (GSetInsert u64 u32))) (ret unit) (effects)
    (drop r) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSetInsert expects 1 type argument, got 2"),
))
probes.append((
    "pure caller new effect mismatch",
    f'''(anl 1 (module gset_bad_effect_new)
  (import "{ANLS}/gset.anl" (only GSet new))
  (fn pure_new (params) (ret (GSet u64)) (effects)
    (return (call (inst new u64))))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call pure_new))
    (drop m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller insert effect mismatch",
    f'''(anl 1 (module gset_bad_effect_insert)
  (import "{ANLS}/gset.anl" (only GSet GSetInsert new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_insert
    (params (v (GSet u64)) (k u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GSetInsert u64)) (effects)
    (return (call (inst insert u64) v k h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call pure_insert m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller contains effect mismatch",
    f'''(anl 1 (module gset_bad_effect_contains)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_contains
    (params (v (GSet u64)) (k u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret bool) (effects)
    (return (call (inst contains u64) v k h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call pure_contains m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "moved GSet after insert",
    f'''(anl 1 (module gset_bad_moved_insert)
  (import "{ANLS}/gset.anl" (only GSet new insert len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let n (call (inst len u64) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSet after contains",
    f'''(anl 1 (module gset_bad_moved_contains)
  (import "{ANLS}/gset.anl" (only GSet new contains len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop c)
    (let n (call (inst len u64) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSetInsert",
    f'''(anl 1 (module gset_bad_moved_insert_res)
  (import "{ANLS}/gset.anl" (only GSet GSetInsert new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn take_ins
    (params (r (GSetInsert u64))) (ret u64) (effects)
    (let s (get r set))
    (let ok (get r ok))
    (drop r)
    (drop s)
    (return (select ok (const u64 1) (const u64 0))))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (let v (call take_ins r))
    (drop v)
    (let ok (get r ok))
    (drop ok)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "bare generic hash function value",
    f'''(anl 1 (module gset_bad_generic_hash)
  (import "{ANLS}/gset.anl" (only GSet new contains))
  (fn hash_generic
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let c (call (inst contains u64) m (const u64 1)
      (fnref hash_generic) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID",
     "generic function hash_generic cannot be used as a function value"),
))
probes.append((
    "fn type declares type params",
    f'''(anl 1 (module gset_bad_fn_type_params)
  (import "{ANLS}/gset.anl" (only GSet new insert))
  (fn take
    (params (g (fn (type-params (K)) (params K) (ret u64) (effects))))
    (ret unit) (effects)
    (drop g) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "function types cannot declare type parameters"),
))
probes.append((
    "unknown type Nope in GSet",
    f'''(anl 1 (module gset_bad_unknown_type)
  (import "{ANLS}/gset.anl" (only GSet))
  (fn take (params (m (GSet Nope))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_UNKNOWN_NAME", "unknown type Nope"),
))
for idx, (label, text, needles) in enumerate(probes):
    probe = tmp / f"gset_probe_{idx}.anl"
    probe.write_text(text)
    rp = run("check", probe)
    perr = (rp.stdout + rp.stderr).decode("utf-8", "replace")
    if rp.returncode != 1:
        fail(f"{label}: expected rc=1", f"rc={rp.returncode}", perr)
    for needle in needles:
        if needle not in perr:
            fail(f"{label}: missing {needle!r}", perr)
    print(f"{label}:", f"rc={rp.returncode}",
          perr.strip().splitlines()[0])

# Sync gate: docs/STDLIB.md copies are byte-identical and module count is 56.
stdlib_doc = ROOT / "docs" / "STDLIB.md"
sub_doc = ROOT / "anlang" / "docs" / "STDLIB.md"
if stdlib_doc.read_bytes() != sub_doc.read_bytes():
    fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
if "## `std.gset`" not in stdlib_doc.read_text():
    fail("docs/STDLIB.md missing std.gset section")
print("STDLIB docs identical and std.gset documented")

mods = sorted(f.name for f in ANLS.glob("*.anl"))
if len(mods) != 56:
    fail("expected 56 stdlib modules", f"got {len(mods)}: {mods}")
readme_text = (ROOT / "README.md").read_text()
readme_cn_text = (ROOT / "README.zh-CN.md").read_text()
if "7 resources, 56 stdlib modules" not in readme_text:
    fail("README.md sync-test sample not updated to 56")
if "7 resources, 56 stdlib modules" not in readme_cn_text:
    fail("README.zh-CN.md sync-test sample not updated to 56")
mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text()
if ("List 56 standard library modules" not in mcp_text or
        "std.gset" not in mcp_text):
    fail("mcp/anlang_mcp.py module count/listing not updated")
skill_text = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
if "std.gset" not in skill_text:
    fail(".claude/skills/anlang/SKILL.md missing std.gset")
sync_res = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_sync.py")],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if (sync_res.returncode != 0 or
        b"56 stdlib modules" not in sync_res.stdout):
    fail("sync check failed", sync_res.stdout, sync_res.stderr)
print("sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules")

print("gset smoke ok")
