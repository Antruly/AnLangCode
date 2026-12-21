#!/usr/bin/env python3
"""Verify std.gset generic GSet<K> module (stage A) on interpreter and native."""
import hashlib
import os
import random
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
    (call assert_eq_u64 (call (inst capacity_h K) fh) (const u64 8))
    (let k7 (cast wrap K (add base (const u64 7))))
    (let g7
      (call (inst insert K)
        (call (inst snap K) fh (const u64 6) (const u64 8) stk (const u32 0))
        k7 (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let g7ok (get g7 ok))
    (let g7ins (get g7 inserted))
    (let g7s (get g7 set))
    (drop g7)
    (let fh7 (get g7s buf))
    (let g7len (get g7s len))
    (let g7cap (get g7s cap))
    (let g7stride (get g7s stride))
    (let g7flags (get g7s flags))
    (drop g7s)
    (let grew7 (ne fh7 fh))
    (call assert_true g7ok)
    (call assert_true g7ins)
    (call assert_true grew7)
    (call assert_eq_u64 g7len (const u64 7))
    (call assert_eq_u64 g7cap (const u64 16))
    (call assert_eq_u64 (cast wrap u64 g7stride) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 g7flags) (const u64 0))
    (call assert_eq_u64 (call (inst len_h K) fh7) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h K) fh7) (const u64 16))
    (call assert_eq_u64 (bytes.len fh7) (const u64 304))
    (call assert_eq_u64
      (bytes.load_u64_le fh7 (const u64 16) (const u64 0)) (const u64 7))
    (call assert_eq_u64
      (bytes.load_u64_le fh7 (const u64 24) (const u64 0)) (const u64 0))
    (call (inst check_slot_tail K) fh7 (const u64 16))
    (call assert_true
      (call (inst contains_h K) fh7 k7
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_true
      (call (inst contains_h K) fh7 k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_true
      (call (inst contains_h K) fh7 k6
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call println_u64 (select g7ok (const u64 1) (const u64 0)))
    (call println_u64 (select g7ins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h K) fh7))
    (call println_u64 (call (inst capacity_h K) fh7))
    (call println_u64 (select grew7 (const u64 1) (const u64 0)))
    (println "full_dup")
    (let beforef (call snapshot_bytes fh7 (const u64 304)))
    (let cd
      (call (inst ins_code K) fh7 (const u64 7) (const u64 16) k1
        (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 cd (const u64 1))
    (call assert_eq_u64 (call (inst len_h K) fh7) (const u64 7))
    (let unchd (call same_bytes fh7 beforef (const u64 0) (const u64 304)))
    (call assert_true unchd)
    (call println_u64 cd)
    (call println_u64 (call (inst len_h K) fh7))
    (call println_u64 (select unchd (const u64 1) (const u64 0)))
    (bytes.free beforef)
    (call (inst free K)
      (call (inst snap K) fh7 (const u64 7) (const u64 16) stk (const u32 0)))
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

STATIC_B_HELPERS = r'''  (fn eq_false_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool false)))

  (fn eq_true_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool true)))

  (fn eq_false_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool false)))

  (fn eq_true_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool true)))

  (fn count_state
    (params (h i64) (cap u64) (want u64)) (ret u64) (effects alloc)
    (let c (const u64 0))
    (let i (const u64 0))
    (while (lt i cap) (do
      (let off (call slot_off i))
      (if (eq (bytes.load_u32_le h off (const u64 0)) want)
        (do (set c (add c (const u64 1))))
        (do))
      (set i (add i (const u64 1)))))
    (return c))

  (fn snapshot_range
    (params (h i64) (off u64) (n u64)) (ret i64) (effects alloc)
    (let dst (bytes.new n))
    (if (le dst (const i64 0)) (do (return dst)) (do))
    (let src (bytes.as_string h off n))
    (let ok (bytes.append_range dst src (const u64 0) n))
    (if (not ok) (do (bytes.free dst) (return (const i64 0))) (do))
    (return dst))

  (fn same_range
    (params (h i64) (off u64) (snap i64) (n u64)) (ret bool) (effects alloc)
    (let a (bytes.as_string h off n))
    (let b (bytes.as_string snap (const u64 0) n))
    (return (str.eq a b)))

  (fn forge
    (params (blen u64) (mg u64) (cap u64) (cnt u64) (tombs u64)
      (stride u64) (flags u64) (reserved u64))
    (ret i64) (effects alloc)
    (let h (bytes.new blen))
    (if (le h (const i64 0)) (do (return h)) (do))
    (if (not (bytes.set_len h blen))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (let s1 (bytes.store_u64_le h (const u64 0) mg))
    (let s2 (bytes.store_u64_le h (const u64 8) cap))
    (let s3 (bytes.store_u64_le h (const u64 16) cnt))
    (let s4 (bytes.store_u64_le h (const u64 24) tombs))
    (let s5 (bytes.store_u32_le h (const u64 32) (cast wrap u32 stride)))
    (let s6 (bytes.store_u32_le h (const u64 36) (cast wrap u32 flags)))
    (let s7 (bytes.store_u64_le h (const u64 40) reserved))
    (if (not (and (and (and s1 s2) (and s3 s4))
                  (and s5 (and s6 s7))))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (return h))

  (fn rm_code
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
      (call (inst remove K)
        (call (inst snap K) h cnt cap
          (cast wrap u32 (sizeof K)) (const u32 0))
        key hsh eql))
    (let ok (get r ok))
    (let rem (get r removed))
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
        (if rem
          (do (call assert_eq_u64 l (sub cnt (const u64 1))))
          (do (call assert_eq_u64 l cnt))))
      (do
        (call assert_false rem)
        (call assert_eq_u64 l cnt)))
    (return
      (add (select ok (const u64 1) (const u64 0))
           (select rem (const u64 2) (const u64 0)))))
'''

STATIC_REMOVE_CLEAR = r'''  (fn check_b_remove_clear
    (type-params (K))
    (params (label string)) (ret unit) (effects io alloc abort)
    (println label)
    (let stk (cast wrap u32 (sizeof K)))
    (let s0 (call (inst new K)))
    (let h (get s0 buf))
    (drop s0)
    (let k10 (cast wrap K (const u64 10)))
    (let k20 (cast wrap K (const u64 20)))
    (let k30 (cast wrap K (const u64 30)))
    (let k40 (cast wrap K (const u64 40)))
    (let k50 (cast wrap K (const u64 50)))
    (let k60 (cast wrap K (const u64 60)))
    (let k70 (cast wrap K (const u64 70)))
    (let k80 (cast wrap K (const u64 80)))
    (let k99 (cast wrap K (const u64 99)))
    (let c1
      (call (inst ins_code K) h (const u64 0) (const u64 8) k10
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let c2
      (call (inst ins_code K) h (const u64 1) (const u64 8) k20
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let c3
      (call (inst ins_code K) h (const u64 2) (const u64 8) k30
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let c4
      (call (inst ins_code K) h (const u64 3) (const u64 8) k40
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let c5
      (call (inst ins_code K) h (const u64 4) (const u64 8) k50
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 c1 (const u64 3))
    (call assert_eq_u64 c2 (const u64 3))
    (call assert_eq_u64 c3 (const u64 3))
    (call assert_eq_u64 c4 (const u64 3))
    (call assert_eq_u64 c5 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 1)) (const u64 5))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 2)) (const u64 0))
    (let r1
      (call (inst rm_code K) h (const u64 5) (const u64 8) k30
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 r1 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)) (const u64 4))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 2)) (const u64 1))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 1)) (const u64 4))
    (call assert_false
      (call (inst contains_h K) h k30
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_true
      (call (inst contains_h K) h k20
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_true
      (call (inst contains_h K) h k40
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (println "b_removed")
    (call println_u64 (band r1 (const u64 1)))
    (call println_u64 (shr r1 (const u64 1)))
    (call println_u64 (call (inst len_h K) h))
    (call println_u64 (call (inst capacity_h K) h))
    (call println_u64 (bytes.load_u64_le h (const u64 24) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K) h k30
          (fnref (inst hash_zero K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K) h k20
          (fnref (inst hash_zero K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (let r2
      (call (inst rm_code K) h (const u64 4) (const u64 8) k99
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 r2 (const u64 1))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 2)) (const u64 1))
    (call assert_false
      (call (inst contains_h K) h k99
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (println "b_remiss")
    (call println_u64 (band r2 (const u64 1)))
    (call println_u64 (shr r2 (const u64 1)))
    (call println_u64 (call (inst len_h K) h))
    (call println_u64 (call (inst capacity_h K) h))
    (call println_u64 (bytes.load_u64_le h (const u64 24) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K) h k99
          (fnref (inst hash_zero K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (let ir
      (call (inst insert K)
        (call (inst snap K) h (const u64 4) (const u64 8)
          stk (const u32 0))
        k30 (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let irok (get ir ok))
    (let irins (get ir inserted))
    (let irs (get ir set))
    (drop ir)
    (let irh (get irs buf))
    (let irl (get irs len))
    (let irc (get irs cap))
    (let irst (get irs stride))
    (let irfl (get irs flags))
    (drop irs)
    (call assert_true irok)
    (call assert_true irins)
    (call assert_eq_i64 irh h)
    (call assert_eq_u64 irl (const u64 5))
    (call assert_eq_u64 irc (const u64 8))
    (call assert_eq_u64 (cast wrap u64 irst) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 irfl) (const u64 0))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)) (const u64 5))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 2)) (const u64 0))
    (call assert_eq_u64
      (call count_state h (const u64 8) (const u64 1)) (const u64 5))
    (call assert_true
      (call (inst contains_h K) h k30
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (println "b_reuse")
    (call println_u64 (select irok (const u64 1) (const u64 0)))
    (call println_u64 (select irins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h K) h))
    (call println_u64 (call (inst capacity_h K) h))
    (call println_u64 (bytes.load_u64_le h (const u64 24) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K) h k30
          (fnref (inst hash_zero K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (let c6
      (call (inst ins_code K) h (const u64 5) (const u64 8) k60
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 c6 (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) h) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h K) h) (const u64 8))
    (let gr
      (call (inst insert K)
        (call (inst snap K) h (const u64 6) (const u64 8)
          stk (const u32 0))
        k70 (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let grok (get gr ok))
    (let grins (get gr inserted))
    (let grs (get gr set))
    (drop gr)
    (let grh (get grs buf))
    (let grl (get grs len))
    (let grc (get grs cap))
    (let grst (get grs stride))
    (let grfl (get grs flags))
    (drop grs)
    (let grew (ne grh h))
    (call assert_true grok)
    (call assert_true grins)
    (call assert_true grew)
    (call assert_eq_u64 grl (const u64 7))
    (call assert_eq_u64 grc (const u64 16))
    (call assert_eq_u64 (cast wrap u64 grst) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 grfl) (const u64 0))
    (call assert_eq_u64 (call (inst len_h K) grh) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h K) grh) (const u64 16))
    (call assert_eq_u64 (bytes.len grh) (const u64 304))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 16) (const u64 0)) (const u64 7))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 24) (const u64 0)) (const u64 0))
    (call assert_true
      (call (inst contains_h K) grh k70
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_true
      (call (inst contains_h K) grh k10
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (println "b_grow")
    (call println_u64 (select grok (const u64 1) (const u64 0)))
    (call println_u64 (select grins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h K) grh))
    (call println_u64 (call (inst capacity_h K) grh))
    (call println_u64 (select grew (const u64 1) (const u64 0)))
    (let rp
      (call (inst rm_code K) grh (const u64 7) (const u64 16) k20
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 rp (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) grh) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h K) grh) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 24) (const u64 0)) (const u64 1))
    (call assert_false
      (call (inst contains_h K) grh k20
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let sc
      (call (inst clear K)
        (call (inst snap K) grh (const u64 6) (const u64 16)
          stk (const u32 0))))
    (let scbuf (get sc buf))
    (let sclen (get sc len))
    (let sccap (get sc cap))
    (let scst (get sc stride))
    (let scfl (get sc flags))
    (drop sc)
    (call assert_eq_i64 scbuf grh)
    (call assert_eq_u64 sclen (const u64 0))
    (call assert_eq_u64 sccap (const u64 16))
    (call assert_eq_u64 (cast wrap u64 scst) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 scfl) (const u64 0))
    (call assert_eq_u64 (bytes.len grh) (const u64 304))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 0) (const u64 0)) (call magic))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 8) (const u64 0)) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 16) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le grh (const u64 32) (const u64 0)) (sizeof K))
    (call assert_eq_u64
      (bytes.load_u32_le grh (const u64 36) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 40) (const u64 0)) (const u64 0))
    (call check_zero_range grh (const u64 48) (const u64 304))
    (call assert_eq_u64
      (call count_state grh (const u64 16) (const u64 0)) (const u64 16))
    (call assert_eq_u64
      (call count_state grh (const u64 16) (const u64 1)) (const u64 0))
    (call assert_eq_u64
      (call count_state grh (const u64 16) (const u64 2)) (const u64 0))
    (println "b_clear")
    (call println_u64 (call (inst len_h K) grh))
    (call println_u64 (call (inst capacity_h K) grh))
    (call println_u64 (bytes.load_u64_le grh (const u64 24) (const u64 0)))
    (call println_u64 (bytes.len grh))
    (call println_u64
      (select
        (eq (bytes.load_u64_le grh (const u64 0) (const u64 0))
            (call magic))
        (const u64 1) (const u64 0)))
    (let uir
      (call (inst insert K)
        (call (inst snap K) grh (const u64 0) (const u64 16)
          stk (const u32 0))
        k80 (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let uirok (get uir ok))
    (let uirins (get uir inserted))
    (let uirs (get uir set))
    (drop uir)
    (let uirh (get uirs buf))
    (let uirl (get uirs len))
    (let uirc (get uirs cap))
    (let uirst (get uirs stride))
    (let uirfl (get uirs flags))
    (drop uirs)
    (call assert_true uirok)
    (call assert_true uirins)
    (call assert_eq_i64 uirh grh)
    (call assert_eq_u64 uirl (const u64 1))
    (call assert_eq_u64 uirc (const u64 16))
    (call assert_eq_u64 (cast wrap u64 uirst) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 uirfl) (const u64 0))
    (call assert_eq_u64 (call (inst len_h K) grh) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h K) grh) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 24) (const u64 0)) (const u64 0))
    (call assert_true
      (call (inst contains_h K) grh k80
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (let ur
      (call (inst rm_code K) grh (const u64 1) (const u64 16) k80
        (fnref (inst hash_zero K)) (fnref (inst eq_any K))))
    (call assert_eq_u64 ur (const u64 3))
    (call assert_eq_u64 (call (inst len_h K) grh) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h K) grh) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le grh (const u64 24) (const u64 0)) (const u64 1))
    (println "b_reuse_clear")
    (call println_u64 (select uirok (const u64 1) (const u64 0)))
    (call println_u64 (select uirins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h K) grh))
    (call println_u64 (call (inst capacity_h K) grh))
    (call println_u64 (bytes.load_u64_le grh (const u64 24) (const u64 0)))
    (call println_u64 (band ur (const u64 1)))
    (call println_u64 (shr ur (const u64 1)))
    (call println_u64 (call (inst len_h K) grh))
    (call println_u64 (bytes.load_u64_le grh (const u64 24) (const u64 0)))
    (call (inst free K)
      (call (inst snap K) grh (const u64 0) (const u64 16)
        stk (const u32 0)))
    (return (const unit)))
'''



def _ins_u64_src(tag, prev, nxt, key, cap, ln, grew, present=()):
    lines = [
        f'    (let {tag}hp (get {prev} buf))',
        f'    (let {tag}r (call (inst insert u64) {prev} '
        f'(const u64 {key}) (fnref hash_u64) (fnref eq_u64)))',
        f'    (let {tag}ok (get {tag}r ok))',
        f'    (let {tag}ins (get {tag}r inserted))',
        f'    (let {nxt} (get {tag}r set))',
        f'    (drop {tag}r)',
        f'    (let {tag}h (get {nxt} buf))',
        f'    (call assert_true {tag}ok)',
        f'    (call assert_true {tag}ins)',
        f'    (call assert_eq_u64 (get {nxt} len) (const u64 {ln}))',
        f'    (call assert_eq_u64 (get {nxt} cap) (const u64 {cap}))',
        f'    (call assert_eq_u64 (band (get {nxt} cap) '
        f'(sub (get {nxt} cap) (const u64 1))) (const u64 0))',
        f'    (call assert_{"true" if grew else "false"} '
        f'(ne {tag}h {tag}hp))',
        f'    (call assert_true (call (inst valid u64) {tag}h))',
        f'    (call assert_eq_u64 (call (inst len_h u64) {tag}h) '
        f'(const u64 {ln}))',
        f'    (call assert_eq_u64 (call (inst capacity_h u64) {tag}h) '
        f'(const u64 {cap}))',
        f'    (call assert_eq_u64 (bytes.len {tag}h) '
        f'(add (call header_len) (mul (const u64 {cap}) (call slot_size))))',
        f'    (call assert_true (call (inst contains_h u64) {tag}h '
        f'(const u64 {key}) (fnref hash_u64) (fnref eq_u64)))',
    ]
    for pk in present:
        lines.append(
            f'    (call assert_true (call (inst contains_h u64) {tag}h '
            f'(const u64 {pk}) (fnref hash_u64) (fnref eq_u64)))')
    return '\n'.join(lines)


def _rm_u64_src(tag, prev, nxt, key, ln, tombs, nrem, cap=16):
    return '\n'.join([
        f'    (let {tag}hp (get {prev} buf))',
        f'    (let {tag}r (call (inst remove u64) {prev} '
        f'(const u64 {key}) (fnref hash_u64) (fnref eq_u64)))',
        f'    (let {tag}ok (get {tag}r ok))',
        f'    (let {tag}rem (get {tag}r removed))',
        f'    (let {nxt} (get {tag}r set))',
        f'    (drop {tag}r)',
        f'    (let {tag}h (get {nxt} buf))',
        f'    (call assert_true {tag}ok)',
        f'    (call assert_true {tag}rem)',
        f'    (call assert_eq_i64 {tag}h {tag}hp)',
        f'    (call assert_eq_u64 (get {nxt} len) (const u64 {ln}))',
        f'    (call assert_eq_u64 (get {nxt} cap) (const u64 {cap}))',
        f'    (call assert_eq_u64 (bytes.load_u64_le {tag}h '
        f'(const u64 16) (const u64 0)) (const u64 {ln}))',
        f'    (call assert_eq_u64 (bytes.load_u64_le {tag}h '
        f'(const u64 24) (const u64 0)) (const u64 {tombs}))',
        f'    (call assert_eq_u64 (call count_state {tag}h '
        f'(const u64 {cap}) (const u64 2)) (const u64 {nrem}))',
        f'    (call assert_false (call (inst contains_h u64) {tag}h '
        f'(const u64 {key}) (fnref hash_u64) (fnref eq_u64)))',
    ])


def build_growth_tomb_src():
    lines = [
        '  (fn check_b_growth',
        '    (params) (ret unit) (effects io alloc abort)',
        '    (let gg0 (call (inst new u64)))',
    ]
    prev = 'gg0'
    caps = {1: 8, 2: 8, 3: 8, 4: 8, 5: 8, 6: 8, 7: 16, 8: 16, 9: 16,
            10: 16, 11: 16, 12: 16, 13: 32}
    for i in range(1, 14):
        nxt = f'gg{i}'
        grew = i in (7, 13)
        present = tuple(range(1, i + 1)) if grew else ()
        lines.append(_ins_u64_src(f'gg{i}', prev, nxt, i, caps[i], i,
                                  grew, present))
        if i == 7:
            lines.append('    (let g_cap7 (get gg7 cap))')
        if i == 12:
            lines.append('    (let g_cap12 (get gg12 cap))')
        if i == 13:
            lines.append('    (let g_cap13 (get gg13 cap))')
            lines.append('    (let g_len13 (get gg13 len))')
        prev = nxt
    lines.extend([
        '    (call (inst free u64) gg13)',
        '    (println "b_growth")',
        '    (call println_u64 g_cap7)',
        '    (call println_u64 g_cap12)',
        '    (call println_u64 g_cap13)',
        '    (call println_u64 g_len13)',
        '    (return (const unit)))',
    ])

    lines.extend([
        '',
        '  (fn check_b_tomb_build',
        '    (params) (ret (GSet u64)) (effects io alloc abort)',
        '    (let tt0 (call (inst new u64)))',
    ])
    prev = 'tt0'
    for i in range(1, 13):
        nxt = f'tt{i}'
        cap = 16 if i >= 7 else 8
        lines.append(_ins_u64_src(f'tt{i}', prev, nxt, i, cap, i,
                                  i == 7,
                                  tuple(range(1, i + 1)) if i == 7 else ()))
        prev = nxt
    lines.extend([
        '    (return tt12))',
        '',
        '  (fn check_b_tomb_remove',
        '    (params (m (GSet u64))) (ret (GSet u64))',
        '    (effects io alloc abort)',
    ])
    prev = 'm'
    for j, key in enumerate(range(1, 7), 1):
        nxt = f'tr{j}'
        lines.append(_rm_u64_src(f'tr{j}', prev, nxt, key,
                                 12 - j, j, j))
        prev = nxt
    lines.extend([
        '    (return tr6))',
        '',
        '  (fn check_b_tomb_final',
        '    (params (m (GSet u64))) (ret unit)',
        '    (effects io alloc abort)',
    ])
    lines.append(_ins_u64_src('tf', 'm', 'tfn', 13, 16, 7, True,
                              tuple(range(7, 14))))
    for pk in range(1, 7):
        lines.append(
            f'    (call assert_false (call (inst contains_h u64) tfh '
            f'(const u64 {pk}) (fnref hash_u64) (fnref eq_u64)))')
    lines.extend([
        '    (call assert_eq_u64 (call count_state tfh (const u64 16) '
        '(const u64 1)) (const u64 7))',
        '    (println "b_tomb")',
        '    (call println_u64 (call (inst capacity_h u64) tfh))',
        '    (call println_u64 (call (inst len_h u64) tfh))',
        '    (call println_u64 (bytes.load_u64_le tfh (const u64 24) '
        '(const u64 0)))',
        '    (call println_u64 (select (ne tfh tfhp) (const u64 1) '
        '(const u64 0)))',
        '    (call println_u64 (call count_state tfh (const u64 16) '
        '(const u64 2)))',
        '    (call println_u64 (select (call (inst contains_h u64) tfh '
        '(const u64 7) (fnref hash_u64) (fnref eq_u64)) (const u64 1) '
        '(const u64 0)))',
        '    (call println_u64 (select (call (inst contains_h u64) tfh '
        '(const u64 1) (fnref hash_u64) (fnref eq_u64)) (const u64 1) '
        '(const u64 0)))',
        '    (call println_u64 (select (call (inst contains_h u64) tfh '
        '(const u64 13) (fnref hash_u64) (fnref eq_u64)) (const u64 1) '
        '(const u64 0)))',
        '    (call (inst free u64) tfn)',
        '    (return (const unit)))',
    ])
    return '\n'.join(lines)


STATIC_GROWTH_TOMB = build_growth_tomb_src()



def _ins_k_src(tag, prev, nxt, key, cap, ln, grew, dtype='K',
               htext='hash_zero', etext='eq_any'):
    return '\n'.join([
        f'    (let {tag}hp (get {prev} buf))',
        f'    (let {tag}r (call (inst insert {dtype}) {prev} '
        f'(cast wrap {dtype} (const u64 {key})) '
        f'(fnref (inst {htext} {dtype})) (fnref (inst {etext} {dtype}))))',
        f'    (let {tag}ok (get {tag}r ok))',
        f'    (let {tag}ins (get {tag}r inserted))',
        f'    (let {nxt} (get {tag}r set))',
        f'    (drop {tag}r)',
        f'    (let {tag}h (get {nxt} buf))',
        f'    (call assert_true {tag}ok)',
        f'    (call assert_true {tag}ins)',
        f'    (call assert_eq_u64 (get {nxt} len) (const u64 {ln}))',
        f'    (call assert_eq_u64 (get {nxt} cap) (const u64 {cap}))',
        f'    (call assert_eq_u64 (band (get {nxt} cap) '
        f'(sub (get {nxt} cap) (const u64 1))) (const u64 0))',
        f'    (call assert_{"true" if grew else "false"} '
        f'(ne {tag}h {tag}hp))',
        f'    (call assert_true (call (inst valid {dtype}) {tag}h))',
        f'    (call assert_eq_u64 (call (inst len_h {dtype}) {tag}h) '
        f'(const u64 {ln}))',
        f'    (call assert_eq_u64 (call (inst capacity_h {dtype}) {tag}h) '
        f'(const u64 {cap}))',
    ])


def build_rehash_src():
    lines = [
        '  (fn rehash_bad_arg',
        '    (type-params (K))',
        '    (params (h i64) (cnt u64) (cap u64) (nc u64)',
        '      (hsh (fn (params K) (ret u64) (effects)))',
        '      (eql (fn (params K K) (ret bool) (effects))))',
        '    (ret unit) (effects alloc abort)',
        '    (let r (call (inst rehash K)',
        '      (call (inst snap K) h cnt cap',
        '        (cast wrap u32 (sizeof K)) (const u32 0))',
        '      nc hsh eql))',
        '    (call assert_eq_i64 (get r buf) h)',
        '    (call assert_eq_u64 (get r len) cnt)',
        '    (call assert_eq_u64 (get r cap) cap)',
        '    (call assert_eq_u64 (cast wrap u64 (get r stride)) (sizeof K))',
        '    (call assert_eq_u64 (cast wrap u64 (get r flags)) (const u64 0))',
        '    (drop r)',
        '    (return (const unit)))',
        '',
        '  (fn check_b_rehash_basic',
        '    (type-params (K))',
        '    (params (label string)) (ret unit) (effects io alloc abort)',
        '    (println label)',
        '    (let stk (cast wrap u32 (sizeof K)))',
        '    (let ra0 (call (inst new K)))',
    ]
    prev = 'ra0'
    for i in range(1, 6):
        nxt = f'ra{i}'
        lines.append(_ins_k_src(f'rai{i}', prev, nxt, i * 10, 8, i, False))
        prev = nxt
    lines.extend([
        '    (let rh_old (get ra5 buf))',
        '    (let ra5h (get ra5 buf))',
        '    (let rh16',
        '      (call (inst rehash K)',
        '        (call (inst snap K) ra5h (const u64 5) (const u64 8)',
        '          stk (const u32 0))',
        '        (const u64 16) (fnref (inst hash_zero K))',
        '        (fnref (inst eq_true_any K))))',
        '    (let rh16h (get rh16 buf))',
        '    (call assert_eq_u64 (get rh16 len) (const u64 5))',
        '    (call assert_eq_u64 (get rh16 cap) (const u64 16))',
        '    (call assert_eq_u64 (cast wrap u64 (get rh16 stride)) '
        '(sizeof K))',
        '    (call assert_eq_u64 (cast wrap u64 (get rh16 flags)) '
        '(const u64 0))',
        '    (drop rh16)',
        '    (let rh16grew (ne rh16h rh_old))',
        '    (call assert_true rh16grew)',
        '    (call assert_true (call (inst valid K) rh16h))',
        '    (call assert_eq_u64 (call (inst len_h K) rh16h) '
        '(const u64 5))',
        '    (call assert_eq_u64 (call (inst capacity_h K) rh16h) '
        '(const u64 16))',
        '    (call assert_eq_u64 (bytes.len rh16h) (const u64 304))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh16h (const u64 0) '
        '(const u64 0)) (call magic))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh16h (const u64 8) '
        '(const u64 0)) (const u64 16))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh16h (const u64 16) '
        '(const u64 0)) (const u64 5))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh16h (const u64 24) '
        '(const u64 0)) (const u64 0))',
        '    (call assert_eq_u64 (bytes.load_u32_le rh16h (const u64 32) '
        '(const u64 0)) (sizeof K))',
        '    (call assert_eq_u64 (bytes.load_u32_le rh16h (const u64 36) '
        '(const u64 0)) (const u64 0))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh16h (const u64 40) '
        '(const u64 0)) (const u64 0))',
    ])
    for k in (10, 20, 30, 40, 50):
        lines.append(
            f'    (call assert_true (call (inst contains_h K) rh16h '
            f'(cast wrap K (const u64 {k})) '
            f'(fnref (inst hash_zero K)) (fnref (inst eq_any K))))')
    lines.append(
        '    (call assert_false (call (inst contains_h K) rh16h '
        '(cast wrap K (const u64 99)) '
        '(fnref (inst hash_zero K)) (fnref (inst eq_any K))))')
    lines.extend([
        '    (call assert_eq_u64 (call count_state rh16h (const u64 16) '
        '(const u64 1)) (const u64 5))',
        '    (println "rh1")',
        '    (call println_u64 (call (inst len_h K) rh16h))',
        '    (call println_u64 (call (inst capacity_h K) rh16h))',
        '    (call println_u64 (bytes.load_u64_le rh16h (const u64 24) '
        '(const u64 0)))',
        '    (call println_u64 (select rh16grew (const u64 1) '
        '(const u64 0)))',
        '    (let rh8',
        '      (call (inst rehash K)',
        '        (call (inst snap K) rh16h (const u64 5) (const u64 16)',
        '          stk (const u32 0))',
        '        (const u64 8) (fnref (inst hash_zero K))',
        '        (fnref (inst eq_true_any K))))',
        '    (let rh8h (get rh8 buf))',
        '    (call assert_eq_u64 (get rh8 len) (const u64 5))',
        '    (call assert_eq_u64 (get rh8 cap) (const u64 8))',
        '    (drop rh8)',
        '    (let rh8grew (ne rh8h rh16h))',
        '    (call assert_true rh8grew)',
        '    (call assert_eq_u64 (call (inst len_h K) rh8h) '
        '(const u64 5))',
        '    (call assert_eq_u64 (call (inst capacity_h K) rh8h) '
        '(const u64 8))',
        '    (call assert_eq_u64 (bytes.len rh8h) (const u64 176))',
        '    (call assert_eq_u64 (bytes.load_u64_le rh8h (const u64 24) '
        '(const u64 0)) (const u64 0))',
    ])
    for k in (10, 20, 30, 40, 50):
        lines.append(
            f'    (call assert_true (call (inst contains_h K) rh8h '
            f'(cast wrap K (const u64 {k})) '
            f'(fnref (inst hash_zero K)) (fnref (inst eq_any K))))')
    lines.extend([
        '    (println "rh2")',
        '    (call println_u64 (call (inst len_h K) rh8h))',
        '    (call println_u64 (call (inst capacity_h K) rh8h))',
        '    (call println_u64 (bytes.load_u64_le rh8h (const u64 24) '
        '(const u64 0)))',
        '    (call (inst free K)',
        '      (call (inst snap K) rh8h (const u64 5) (const u64 8)',
        '        stk (const u32 0)))',
        '    (return (const unit)))',
        '',
        '  (fn check_b_rehash_invalid',
        '    (type-params (K))',
        '    (params) (ret unit) (effects io alloc abort)',
        '    (let ri0 (call (inst new K)))',
    ])
    prev = 'ri0'
    for i in range(1, 11):
        nxt = f'ri{i}'
        cap = 16 if i >= 7 else 8
        lines.append(_ins_k_src(f'rii{i}', prev, nxt, i, cap, i, i == 7,
                                dtype='K', htext='hash_any', etext='eq_any'))
        prev = nxt
    lines.extend([
        '    (let rih (get ri10 buf))',
        '    (call assert_eq_u64 (call (inst len_h K) rih) '
        '(const u64 10))',
        '    (call assert_eq_u64 (call (inst capacity_h K) rih) '
        '(const u64 16))',
        '    (let risnap (call snapshot_bytes rih (const u64 304)))',
    ])
    for nc in [0, 1, 4, 3, 12, 1048577, 2097152, 8]:
        lines.extend([
            f'    (call (inst rehash_bad_arg K) rih (const u64 10) '
            f'(const u64 16) (const u64 {nc})',
            f'      (fnref (inst hash_any K)) '
            f'(fnref (inst eq_true_any K)))',
        ])
    lines.extend([
        '    (let risnap2 (call snapshot_bytes rih (const u64 304)))',
        '    (call assert_true',
        '      (call same_bytes risnap risnap2 (const u64 0) (const u64 304)))',
        '    (bytes.free risnap)',
        '    (bytes.free risnap2)',
        '    (println "rinv")',
        '    (call println_u64 (call (inst len_h K) rih))',
        '    (call println_u64 (call (inst capacity_h K) rih))',
        '    (call println_u64 (bytes.load_u64_le rih (const u64 24) '
        '(const u64 0)))',
        '    (call println_u64 (const u64 1))',
        '    (call (inst free K) ri10)',
        '    (return (const unit)))',
        '',
        '  (fn check_b_rehash_rollback',
        '    (type-params (K))',
        '    (params) (ret unit) (effects io alloc abort)',
        '    (let stk (cast wrap u32 (sizeof K)))',
        '    (let rfb (call forge (const u64 304) (call magic) '
        '(const u64 16) (const u64 0) (const u64 0) '
        '(cast wrap u64 (sizeof K)) (const u64 0) (const u64 0)))',
        '    (let rfi (const u64 0))',
        '    (while (lt rfi (const u64 10)) (do',
        '      (let rfo (call slot_off rfi))',
        '      (let rfs1 (bytes.store_u64_le rfb (add rfo (const u64 8)) '
        '(add rfi (const u64 1))))',
        '      (let rfs2 (bytes.store_u32_le rfb rfo (const u32 1)))',
        '      (if (not (and rfs1 rfs2)) (do (abort)) (do))',
        '      (set rfi (add rfi (const u64 1)))))',
        '    (call assert_true (call valid_header rfb))',
        '    (call assert_true (call (inst valid K) rfb))',
        '    (let rfsnap (call snapshot_bytes rfb (const u64 304)))',
        '    (let rfr (call (inst rehash K)',
        '      (call (inst snap K) rfb (const u64 0) (const u64 16)',
        '        stk (const u32 0))',
        '      (const u64 8) (fnref (inst hash_zero K))',
        '      (fnref (inst eq_true_any K))))',
        '    (call assert_eq_i64 (get rfr buf) rfb)',
        '    (call assert_eq_u64 (get rfr len) (const u64 0))',
        '    (call assert_eq_u64 (get rfr cap) (const u64 16))',
        '    (call assert_eq_u64 (cast wrap u64 (get rfr stride)) '
        '(sizeof K))',
        '    (call assert_eq_u64 (cast wrap u64 (get rfr flags)) '
        '(const u64 0))',
        '    (let rfsnap2 (call snapshot_bytes rfb (const u64 304)))',
        '    (let rfsame',
        '      (call same_bytes rfsnap rfsnap2 (const u64 0) (const u64 304)))',
        '    (call assert_true rfsame)',
        '    (call assert_eq_u64',
        '      (bytes.load_u64_le rfb (const u64 16) (const u64 0)) '
        '(const u64 0))',
        '    (call assert_eq_u64',
        '      (bytes.load_u64_le rfb (const u64 24) (const u64 0)) '
        '(const u64 0))',
        '    (println "rrollback")',
        '    (call println_u64 (call (inst len_h K) rfb))',
        '    (call println_u64 (call (inst capacity_h K) rfb))',
        '    (call println_u64 (bytes.load_u64_le rfb (const u64 24) '
        '(const u64 0)))',
        '    (call println_u64 (select rfsame (const u64 1) '
        '(const u64 0)))',
        '    (bytes.free rfsnap)',
        '    (bytes.free rfsnap2)',
        '    (call (inst free K) rfr)',
        '    (return (const unit)))',
    ])
    return '\n'.join(lines)


STATIC_REHASH = build_rehash_src()



MASK64 = (1 << 64) - 1
MAX_CAP = 1048576


def _set_mix64(x):
    x &= MASK64
    x ^= x >> 33
    x = (x * 0xff51afd7ed558ccd) & MASK64
    x ^= x >> 33
    x = (x * 0xc4ceb9fe1a85ec53) & MASK64
    x ^= x >> 33
    return x


def _set_probe_start(hv, cap):
    return _set_mix64(hv) & (cap - 1)


class GSetModel:
    def __init__(self, hmode):
        self.hmode = hmode
        self.cap = 8
        self.states = [0] * self.cap
        self.keys = [0] * self.cap
        self.tombs = 0
        self.data = set()
        self.events = {'grow': 0, 'compact': 0, 'reuse': 0,
                       'clear': 0, 'rehash': 0, 'remove': 0}

    def hash(self, key):
        if self.hmode == 'zero':
            return 0
        if self.hmode == 'lowbit':
            return key & 1
        return key & MASK64

    def _check(self):
        live = {self.keys[i] for i in range(self.cap)
                if self.states[i] == 1}
        if live != self.data:
            raise AssertionError(f'model mismatch {live} != {self.data}')

    def _find_slot(self, key):
        hv = self.hash(key)
        slot = _set_probe_start(hv, self.cap)
        mask = self.cap - 1
        for _ in range(self.cap):
            st = self.states[slot]
            if st == 0:
                return self.cap
            if st == 1 and self.keys[slot] == key:
                return slot
            slot = (slot + 1) & mask
        return self.cap

    def _find_insert_slot(self, key):
        hv = self.hash(key)
        slot = _set_probe_start(hv, self.cap)
        mask = self.cap - 1
        first_tomb = self.cap
        for _ in range(self.cap):
            st = self.states[slot]
            if st == 0:
                return first_tomb if first_tomb != self.cap else slot
            if st == 1 and self.keys[slot] == key:
                return slot
            if st == 2 and first_tomb == self.cap:
                first_tomb = slot
            slot = (slot + 1) & mask
        return first_tomb if first_tomb != self.cap else self.cap

    def _rehash(self, new_cap):
        old_cap = self.cap
        old_states = self.states
        old_keys = self.keys
        ns = [0] * new_cap
        nk = [0] * new_cap
        mask = new_cap - 1
        for i in range(old_cap):
            if old_states[i] == 1:
                k = old_keys[i]
                slot = _set_probe_start(self.hash(k), new_cap)
                placed = False
                for _ in range(new_cap):
                    if ns[slot] == 0:
                        ns[slot] = 1
                        nk[slot] = k
                        placed = True
                        break
                    slot = (slot + 1) & mask
                if not placed:
                    raise AssertionError('model rehash overflow')
        self.cap = new_cap
        self.states = ns
        self.keys = nk
        self.tombs = 0
        self._check()

    def insert(self, key):
        cnt = len(self.data)
        if (cnt + self.tombs) * 10 >= self.cap * 7:
            if cnt * 10 >= self.cap * 7:
                if self.cap >= MAX_CAP:
                    return False, False
                self._rehash(self.cap * 2)
                self.events['grow'] += 1
            else:
                self._rehash(self.cap)
                self.events['compact'] += 1
        slot = self._find_insert_slot(key)
        if slot == self.cap:
            return False, False
        st = self.states[slot]
        if st == 1:
            if self.keys[slot] != key:
                raise AssertionError('model eq mismatch')
            return True, False
        if st == 2 and self.tombs > 0:
            self.tombs -= 1
            self.events['reuse'] += 1
        self.keys[slot] = key
        self.states[slot] = 1
        self.data.add(key)
        self._check()
        return True, True

    def remove(self, key):
        slot = self._find_slot(key)
        if slot == self.cap:
            return True, False
        self.states[slot] = 2
        self.tombs = self.tombs + 1 if self.tombs < self.cap else self.cap
        self.data.remove(key)
        self.events['remove'] += 1
        self._check()
        return True, True

    def contains(self, key):
        return self._find_slot(key) != self.cap

    def clear(self):
        self.states = [0] * self.cap
        self.keys = [0] * self.cap
        self.tombs = 0
        self.data = set()
        self.events['clear'] += 1
        self._check()

    def rehash(self, new_cap):
        if new_cap < 8 or new_cap > MAX_CAP:
            return
        if (new_cap & (new_cap - 1)) != 0:
            return
        if new_cap < len(self.data):
            return
        self._rehash(new_cap)
        self.events['rehash'] += 1


def build_fuzz_src():
    rng = random.Random(0x67736574)
    configs = [
        dict(name='fza', K='u8', ks=1, hmode='zero',
             href='(fnref (inst hash_zero u8))',
             eref='(fnref (inst eq_any u8))',
             keys=list(range(1, 9))),
        dict(name='fzb', K='u32', ks=4, hmode='lowbit',
             href='(fnref (inst hash_lowbit u32))',
             eref='(fnref (inst eq_any u32))',
             keys=list(range(1, 11))),
        dict(name='fzc', K='u64', ks=8, hmode='identity',
             href='(fnref hash_u64)', eref='(fnref eq_u64)',
             keys=list(range(1, 15))),
    ]
    chunk_defs = []
    runner_defs = []
    expected = ['fuzz']
    events_total = {}
    for cfg in configs:
        sim = GSetModel(cfg['hmode'])
        K = cfg['K']
        ks = cfg['ks']
        href = cfg['href']
        eref = cfg['eref']
        pool = cfg['keys']
        name = cfg['name']
        cfg_lines = [
            f'  (fn fuzz_run_{name}',
            '    (params) (ret unit) (effects io alloc abort)',
            f'    (let {name}q0 (call (inst new {K})))',
        ]
        orch_prev = f'{name}q0'
        chunk_lines = []
        chunk_ops = 0
        chunk_last = 'm'
        chunk_count = 0
        for idx in range(60):
            r = rng.randrange(100)
            base = f'{name}v{idx}'
            nm = f'{name}m{idx + 1}'
            label = f'{name}op{idx}'
            prev_m = 'm' if chunk_ops == 0 else chunk_last
            if r < 48:
                key = rng.choice(pool)
                ok, ins = sim.insert(key)
                chunk_lines.append(f'''    (let {base}r (call (inst insert {K}) {prev_m}
      (const {K} {key}) {href} {eref}))
    (let {base}ok (get {base}r ok))
    (let {base}ins (get {base}r inserted))
    (let {nm} (get {base}r set))
    (drop {base}r)
    (let {base}h (get {nm} buf))
    (println "{label}p")
    (call println_u64 (select {base}ok (const u64 1) (const u64 0)))
    (call println_u64 (select {base}ins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h {K}) {base}h))
    (call println_u64 (call (inst capacity_h {K}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}p', 1 if ok else 0,
                                 1 if ins else 0,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 78:
                key = rng.choice(pool)
                ok, rem = sim.remove(key)
                chunk_lines.append(f'''    (let {base}r (call (inst remove {K}) {prev_m}
      (const {K} {key}) {href} {eref}))
    (let {base}ok (get {base}r ok))
    (let {base}rem (get {base}r removed))
    (let {nm} (get {base}r set))
    (drop {base}r)
    (let {base}h (get {nm} buf))
    (println "{label}r")
    (call println_u64 (select {base}ok (const u64 1) (const u64 0)))
    (call println_u64 (select {base}rem (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h {K}) {base}h))
    (call println_u64 (call (inst capacity_h {K}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}r', 1 if ok else 0,
                                 1 if rem else 0,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 90:
                key = rng.choice(pool)
                found = sim.contains(key)
                chunk_lines.append(f'''    (let {base}h (get {prev_m} buf))
    (let {base}c (call (inst contains {K}) {prev_m}
      (const {K} {key}) {href} {eref}))
    (let {nm} (call (inst snap {K}) {base}h
      (const u64 {len(sim.data)}) (const u64 {sim.cap})
      (const u32 {ks}) (const u32 0)))
    (println "{label}c")
    (call println_u64 (select {base}c (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h {K}) {base}h))
    (call println_u64 (call (inst capacity_h {K}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}c', 1 if found else 0,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 95:
                sim.clear()
                chunk_lines.append(f'''    (let {nm} (call (inst clear {K}) {prev_m}))
    (let {base}h (get {nm} buf))
    (println "{label}x")
    (call println_u64 (call (inst len_h {K}) {base}h))
    (call println_u64 (call (inst capacity_h {K}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}x', 0, sim.cap, 0])
            else:
                nc = rng.choice([sim.cap, 3, 12, 4, 1048577, sim.cap])
                sim.rehash(nc)
                chunk_lines.append(f'''    (let {nm} (call (inst rehash {K}) {prev_m}
      (const u64 {nc}) {href} {eref}))
    (let {base}h (get {nm} buf))
    (println "{label}h")
    (call println_u64 (call (inst len_h {K}) {base}h))
    (call println_u64 (call (inst capacity_h {K}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}h', len(sim.data),
                                 sim.cap, sim.tombs])
            chunk_last = nm
            chunk_ops += 1
            if chunk_ops == 8 or idx == 59:
                fname = f'fuzz_{name}_{chunk_count}'
                chunk_defs.append(
                    f'  (fn {fname}\n'
                    f'    (params (m (GSet {K})))\n'
                    f'    (ret (GSet {K})) (effects io alloc abort)\n'
                    + "\n".join(chunk_lines) + "\n"
                    + f'    (return {chunk_last}))')
                resvar = f'{name}q{chunk_count + 1}'
                cfg_lines.append(
                    f'    (let {resvar} (call {fname} {orch_prev}))')
                orch_prev = resvar
                chunk_count += 1
                chunk_lines = []
                chunk_ops = 0
                chunk_last = 'm'
        for ev, cnt in sim.events.items():
            events_total[ev] = events_total.get(ev, 0) + cnt
        cfg_lines.append(f'    (call (inst free {K}) {orch_prev})')
        cfg_lines.append('    (return (const unit)))')
        runner_defs.append("\n".join(cfg_lines))
    check_lines = ['''  (fn check_fuzz
    (params) (ret unit) (effects io alloc abort)
    (println "fuzz")
    (call fuzz_run_fza)
    (call fuzz_run_fzb)
    (call fuzz_run_fzc)
    (println "fuzz ok")
    (return (const unit)))''']
    expected.append('fuzz ok')
    for need in ('grow', 'compact', 'reuse', 'clear', 'rehash', 'remove'):
        if events_total.get(need, 0) == 0:
            raise AssertionError(f'fuzz seed missing event {need}: '
                                 f'{events_total}')
    return "\n".join(chunk_defs + runner_defs + check_lines), [str(x) for x in expected]


STATIC_FUZZ, FUZZ_EXPECTED = build_fuzz_src()


def build_bad_fuzz_src():
    rng = random.Random(0x67736575)
    magic_val = 7454413357118914561

    def header_ok(blen, mg, cap, cnt, tombs, st, fl, rs):
        if blen < 48 or mg != magic_val:
            return False
        if cap < 8 or cap > MAX_CAP:
            return False
        if (cap & (cap - 1)) != 0:
            return False
        if blen != 48 + cap * 16:
            return False
        if cnt > cap or tombs > cap or cnt + tombs > cap:
            return False
        if st not in (1, 4, 8):
            return False
        if fl != 0 or rs != 0:
            return False
        return True

    helpers = r'''  (fn trap_hash_u64
    (params (k u64)) (ret u64) (effects)
    (let trap_r (call trap_hash_u64 k))
    (return trap_r))

  (fn trap_eq_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (let trap_r (call trap_eq_u64 a b))
    (return trap_r))

  (fn trap_hash_u16
    (params (k u16)) (ret u64) (effects)
    (let trap_r (call trap_hash_u16 k))
    (return trap_r))

  (fn trap_eq_u16
    (params (a u16) (b u16)) (ret bool) (effects)
    (let trap_r (call trap_eq_u16 a b))
    (return trap_r))

  (fn verify_bad_fuzz_u64
    (params (label string) (h i64) (blen u64)
      (cnt u64) (cap u64) (st u32) (fl u32))
    (ret unit) (effects io alloc abort)
    (println label)
    (let before (call snapshot_bytes h blen))
    (call assert_false (call valid_header h))
    (call assert_false (call (inst valid u64) h))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 0))
    (call assert_eq_u64
      (call (inst len u64) (call (inst snap u64) h cnt cap st fl))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64) (call (inst snap u64) h cnt cap st fl))
      (const u64 0))
    (call assert_false
      (call (inst contains_h u64) h (const u64 7)
        (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (call assert_false
      (call (inst contains u64) (call (inst snap u64) h cnt cap st fl)
        (const u64 7) (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (let ir (call (inst insert u64)
      (call (inst snap u64) h cnt cap st fl)
      (const u64 7) (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (call assert_false (get ir ok))
    (call assert_false (get ir inserted))
    (let irs (get ir set))
    (drop ir)
    (call assert_eq_i64 (get irs buf) h)
    (call assert_eq_u64 (get irs len) cnt)
    (call assert_eq_u64 (get irs cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get irs stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get irs flags))
      (cast wrap u64 fl))
    (drop irs)
    (let rr (call (inst remove u64)
      (call (inst snap u64) h cnt cap st fl)
      (const u64 7) (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (call assert_false (get rr ok))
    (call assert_false (get rr removed))
    (let rrs (get rr set))
    (drop rr)
    (call assert_eq_i64 (get rrs buf) h)
    (call assert_eq_u64 (get rrs len) cnt)
    (call assert_eq_u64 (get rrs cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get rrs stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get rrs flags))
      (cast wrap u64 fl))
    (drop rrs)
    (let cl (call (inst clear u64)
      (call (inst snap u64) h cnt cap st fl)))
    (call assert_eq_i64 (get cl buf) h)
    (call assert_eq_u64 (get cl len) cnt)
    (call assert_eq_u64 (get cl cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get cl stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get cl flags))
      (cast wrap u64 fl))
    (drop cl)
    (let rh (call (inst rehash u64)
      (call (inst snap u64) h cnt cap st fl)
      (const u64 16) (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (call assert_eq_i64 (get rh buf) h)
    (call assert_eq_u64 (get rh len) cnt)
    (call assert_eq_u64 (get rh cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get rh stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get rh flags))
      (cast wrap u64 fl))
    (drop rh)
    (call (inst free u64)
      (call (inst snap u64) h cnt cap st fl))
    (let after (call snapshot_bytes h blen))
    (call assert_true
      (call same_bytes before after (const u64 0) blen))
    (bytes.free before)
    (bytes.free after)
    (bytes.free h)
    (println "ok")
    (return (const unit)))

  (fn verify_bad_fuzz_u16
    (params (label string) (h i64) (blen u64)
      (cnt u64) (cap u64) (st u32) (fl u32))
    (ret unit) (effects io alloc abort)
    (println label)
    (let before (call snapshot_bytes h blen))
    (call assert_false (call (inst valid u16) h))
    (call assert_eq_u64 (call (inst len_h u16) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) h) (const u64 0))
    (call assert_eq_u64
      (call (inst len u16) (call (inst snap u16) h cnt cap st fl))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u16) (call (inst snap u16) h cnt cap st fl))
      (const u64 0))
    (call assert_false
      (call (inst contains_h u16) h (const u16 7)
        (fnref trap_hash_u16) (fnref trap_eq_u16)))
    (call assert_false
      (call (inst contains u16) (call (inst snap u16) h cnt cap st fl)
        (const u16 7) (fnref trap_hash_u16) (fnref trap_eq_u16)))
    (let ir (call (inst insert u16)
      (call (inst snap u16) h cnt cap st fl)
      (const u16 7) (fnref trap_hash_u16) (fnref trap_eq_u16)))
    (call assert_false (get ir ok))
    (call assert_false (get ir inserted))
    (let irs (get ir set))
    (drop ir)
    (call assert_eq_i64 (get irs buf) h)
    (call assert_eq_u64 (get irs len) cnt)
    (call assert_eq_u64 (get irs cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get irs stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get irs flags))
      (cast wrap u64 fl))
    (drop irs)
    (let rr (call (inst remove u16)
      (call (inst snap u16) h cnt cap st fl)
      (const u16 7) (fnref trap_hash_u16) (fnref trap_eq_u16)))
    (call assert_false (get rr ok))
    (call assert_false (get rr removed))
    (let rrs (get rr set))
    (drop rr)
    (call assert_eq_i64 (get rrs buf) h)
    (call assert_eq_u64 (get rrs len) cnt)
    (call assert_eq_u64 (get rrs cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get rrs stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get rrs flags))
      (cast wrap u64 fl))
    (drop rrs)
    (let cl (call (inst clear u16)
      (call (inst snap u16) h cnt cap st fl)))
    (call assert_eq_i64 (get cl buf) h)
    (call assert_eq_u64 (get cl len) cnt)
    (call assert_eq_u64 (get cl cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get cl stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get cl flags))
      (cast wrap u64 fl))
    (drop cl)
    (let rh (call (inst rehash u16)
      (call (inst snap u16) h cnt cap st fl)
      (const u64 16) (fnref trap_hash_u16) (fnref trap_eq_u16)))
    (call assert_eq_i64 (get rh buf) h)
    (call assert_eq_u64 (get rh len) cnt)
    (call assert_eq_u64 (get rh cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get rh stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get rh flags))
      (cast wrap u64 fl))
    (drop rh)
    (call (inst free u16)
      (call (inst snap u16) h cnt cap st fl))
    (let after (call snapshot_bytes h blen))
    (call assert_true
      (call same_bytes before after (const u64 0) blen))
    (bytes.free before)
    (bytes.free after)
    (bytes.free h)
    (println "ok")
    (return (const unit)))

  (fn fuzz_rollback_one
    (params (label string) (h i64) (cnt u64) (cap u64) (nc u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (let r (call (inst rehash u64)
      (call (inst snap u64) h cnt cap (const u32 8) (const u32 0))
      nc (fnref trap_hash_u64) (fnref trap_eq_u64)))
    (call assert_eq_i64 (get r buf) h)
    (call assert_eq_u64 (get r len) cnt)
    (call assert_eq_u64 (get r cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get r stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get r flags)) (const u64 0))
    (drop r)
    (println "ok")
    (return (const unit)))
'''
    lines = [helpers]
    lines.append('  (fn check_bad_fuzz\n'
                 '    (params) (ret unit) (effects io alloc abort)\n'
                 '    (println "bad_fuzz")')
    expected = ['bad_fuzz']

    def emit_forge(label, blen, mg_expr, cap, cnt, tombs, st, fl, rs,
                   scribbles, helper='verify_bad_fuzz_u64'):
        lines.append(
            f'    (let fz_{label} (call forge (const u64 {blen}) '
            f'{mg_expr} (const u64 {cap}) (const u64 {cnt}) '
            f'(const u64 {tombs}) (const u64 {st}) '
            f'(const u64 {fl}) (const u64 {rs})))')
        for off, val in scribbles:
            lines.append(
                f'    (call assert_true\n'
                f'      (bytes.set_u8 fz_{label} (const u64 {off}) '
                f'(const u32 {val})))')
        lines.append(
            f'    (call {helper} "{label}" fz_{label} '
            f'(const u64 {blen}) (const u64 {cnt}) '
            f'(const u64 {cap}) (const u32 {st}) (const u32 {fl}))')
        expected.extend([label, 'ok'])

    def emit_small(label, blen, cnt, cap, st, fl,
                   helper='verify_bad_fuzz_u64'):
        lines.append(
            f'    (let fz_{label} (call small_buf (const u64 {blen})))')
        lines.append(
            f'    (call {helper} "{label}" fz_{label} '
            f'(const u64 {blen}) (const u64 {cnt}) '
            f'(const u64 {cap}) (const u32 {st}) (const u32 {fl}))')
        expected.extend([label, 'ok'])

    def scribbles_for(blen):
        if blen <= 48:
            return []
        return [(rng.randrange(48, blen), rng.randrange(256))
                for _ in range(3)]

    m_expr = '(call magic)'
    edge = [
        ('magic0', 176, '(const u64 0)', 8, 0, 0, 8, 0, 0),
        ('magic1', 176, f'(const u64 {magic_val + 1})', 8, 0, 0, 8, 0, 0),
        ('cap0', 176, m_expr, 0, 0, 0, 8, 0, 0),
        ('cap1', 176, m_expr, 1, 0, 0, 8, 0, 0),
        ('cap4', 176, m_expr, 4, 0, 0, 8, 0, 0),
        ('cap3', 176, m_expr, 3, 0, 0, 8, 0, 0),
        ('cap7', 176, m_expr, 7, 0, 0, 8, 0, 0),
        ('cap12', 176, m_expr, 12, 0, 0, 8, 0, 0),
        ('capmax1', 176, m_expr, 1048577, 0, 0, 8, 0, 0),
        ('len9', 176, m_expr, 8, 9, 0, 8, 0, 0),
        ('tombs9', 176, m_expr, 8, 0, 9, 8, 0, 0),
        ('sum9', 176, m_expr, 8, 5, 4, 8, 0, 0),
        ('stride0', 176, m_expr, 8, 0, 0, 0, 0, 0),
        ('stride2', 176, m_expr, 8, 0, 0, 2, 0, 0),
        ('stride3', 176, m_expr, 8, 0, 0, 3, 0, 0),
        ('stride5', 176, m_expr, 8, 0, 0, 5, 0, 0),
        ('stride16', 176, m_expr, 8, 0, 0, 16, 0, 0),
        ('flags1', 176, m_expr, 8, 0, 0, 8, 1, 0),
        ('flags7', 176, m_expr, 8, 0, 0, 8, 7, 0),
        ('res1', 176, m_expr, 8, 0, 0, 8, 0, 1),
        ('resbig', 176, m_expr, 8, 0, 0, 8, 0, 123456789012345),
    ]
    for (label, blen, mg, cap, cnt, tombs, st, fl, rs) in edge:
        emit_forge(label, blen, mg, cap, cnt, tombs, st, fl, rs,
                   scribbles_for(blen))
    for (label, blen) in [('len48', 48), ('len64', 64),
                          ('len175', 175), ('len177', 177),
                          ('len304c8', 304)]:
        emit_forge(label, blen, m_expr, 8, 0, 0, 8, 0, 0,
                   scribbles_for(blen))
    for (label, blen) in [('trunc1', 1), ('trunc8', 8),
                          ('trunc10', 10), ('trunc47', 47)]:
        emit_small(label, blen, 0, 8, 8, 0)
    # Deterministic pseudo-random forged/corrupted headers.
    rand_label = 0
    while rand_label < 8:
        blen = rng.choice([48, 64, 175, 176, 176, 177, 200, 304])
        mg = rng.choice([magic_val, 0, magic_val + 1,
                         rng.randrange(1 << 64)])
        cap = rng.choice([0, 4, 8, 8, 12, 16, 32, 1048577])
        cnt = rng.randrange(0, 20)
        tombs = rng.randrange(0, 20)
        st = rng.choice([0, 1, 2, 3, 4, 5, 8, 16])
        fl = rng.choice([0, 1, 12345])
        rs = rng.choice([0, 1, 987654321])
        if header_ok(blen, mg, cap, cnt, tombs, st, fl, rs):
            continue
        label = f'rand{rand_label:02d}'
        rand_label += 1
        emit_forge(label, blen, f'(const u64 {mg})', cap, cnt, tombs,
                   st, fl, rs, scribbles_for(blen))
    # Unsupported u16 stride sentinel plus forged header cases.
    emit_forge('u16magic', 176, '(const u64 0)', 8, 2, 0, 8, 0, 0,
               scribbles_for(176), helper='verify_bad_fuzz_u16')
    emit_forge('u16valid', 176, m_expr, 8, 0, 0, 8, 0, 0,
               scribbles_for(176), helper='verify_bad_fuzz_u16')
    lines.append('    (let u16s (call (inst new u16)))')
    lines.append('    (call assert_eq_i64 (get u16s buf) (const i64 0))')
    lines.append('    (call assert_eq_u64 (get u16s len) (const u64 0))')
    lines.append('    (call assert_eq_u64 (get u16s cap) (const u64 0))')
    lines.append(
        '    (call assert_eq_u64 (cast wrap u64 (get u16s stride)) '
        '(const u64 0))')
    lines.append(
        '    (call assert_eq_u64 (cast wrap u64 (get u16s flags)) '
        '(const u64 0))')
    lines.append('    (call (inst free u16) u16s)')
    # Invalid rehash new_cap rollback with trap hash/eq.
    lines.append('    (let rb0 (call (inst new u64)))')
    prev = 'rb0'
    for i in range(1, 11):
        nxt = f'rb{i}'
        lines.append(
            f'    (let rri{i} (call (inst insert u64) {prev} '
            f'(const u64 {i}) (fnref hash_u64) (fnref eq_u64)))')
        lines.append(f'    (let {nxt} (get rri{i} set))')
        lines.append(f'    (drop rri{i})')
        prev = nxt
    lines.append('    (let rbh (get rb10 buf))')
    lines.append('    (drop rb10)')
    lines.append('    (call assert_eq_u64 (call (inst len_h u64) rbh) '
                 '(const u64 10))')
    lines.append('    (call assert_eq_u64 (call (inst capacity_h u64) rbh) '
                 '(const u64 16))')
    lines.append('    (let rbsnap (call snapshot_bytes rbh (const u64 304)))')
    lines.append('    (println "fuzz_rehash")')
    expected.append('fuzz_rehash')
    rollback_cases = [('rh_np2', 12), ('rh_small', 4), ('rh_ltlen', 8),
                      ('rh_zero', 0), ('rh_high', 1048577),
                      ('rh_high2', 2097152)]
    for label, nc in rollback_cases:
        lines.append(
            f'    (call fuzz_rollback_one "{label}" rbh '
            f'(const u64 10) (const u64 16) (const u64 {nc}))')
        expected.extend([label, 'ok'])
    lines.append('    (let rbsnap2 (call snapshot_bytes rbh (const u64 304)))')
    lines.append('    (let rbstable\n'
                 '      (call same_bytes rbsnap rbsnap2 '
                 '(const u64 0) (const u64 304)))')
    lines.append('    (call assert_true rbstable)')
    lines.append('    (bytes.free rbsnap)')
    lines.append('    (bytes.free rbsnap2)')
    lines.append('    (println "rh_stable")')
    lines.append('    (call println_u64 (select rbstable '
                 '(const u64 1) (const u64 0)))')
    expected.extend(['rh_stable', '1'])
    lines.append('    (let rv (call (inst rehash u64)\n'
                 '      (call (inst snap u64) rbh (const u64 10) '
                 '(const u64 16) (const u32 8) (const u32 0))\n'
                 '      (const u64 16) (fnref hash_u64) '
                 '(fnref trap_eq_u64)))')
    lines.append('    (let rvh (get rv buf))')
    lines.append('    (call assert_eq_u64 (call (inst len_h u64) rvh) '
                 '(const u64 10))')
    lines.append('    (call assert_eq_u64 (call (inst capacity_h u64) rvh) '
                 '(const u64 16))')
    for k in range(1, 11):
        lines.append(
            f'    (call assert_true (call (inst contains_h u64) rvh '
            f'(const u64 {k}) (fnref hash_u64) (fnref eq_u64)))')
    lines.append('    (call assert_false (call (inst contains_h u64) rvh '
                 '(const u64 11) (fnref hash_u64) (fnref eq_u64)))')
    lines.append('    (println "rh_valid")')
    lines.append('    (call println_u64 (call (inst len_h u64) rvh))')
    lines.append('    (call println_u64 (call (inst capacity_h u64) rvh))')
    lines.append('    (call println_u64 (const u64 1))')
    expected.extend(['rh_valid', '10', '16', '1'])
    lines.append('    (call (inst free u64) rv)')
    lines.append('    (println "fuzz_rehash ok")')
    expected.append('fuzz_rehash ok')
    lines.append('    (return (const unit)))')
    return "\n".join(lines), expected


STATIC_BAD_FUZZ, BAD_FUZZ_EXPECTED = build_bad_fuzz_src()


STATIC_MAX_CAP = r'''  (fn check_max_cap
    (params) (ret unit) (effects io alloc abort)
    (let mxcap (call max_cap))
    (let mxtotal (add (call header_len) (mul mxcap (call slot_size))))
    (let mxh (bytes.new mxtotal))
    (call assert_true (gt mxh (const i64 0)))
    (call assert_true (bytes.set_len mxh mxtotal))
    (call assert_true (bytes.store_u64_le mxh (const u64 0) (call magic)))
    (call assert_true (bytes.store_u64_le mxh (const u64 8) mxcap))
    (call assert_true
      (bytes.store_u64_le mxh (const u64 16) (const u64 734004)))
    (call assert_true
      (bytes.store_u64_le mxh (const u64 24) (const u64 0)))
    (call assert_true
      (bytes.store_u32_le mxh (const u64 32) (const u32 8)))
    (call assert_true
      (bytes.store_u32_le mxh (const u64 36) (const u32 0)))
    (call assert_true
      (bytes.store_u64_le mxh (const u64 40) (const u64 0)))
    (let mxoff0 (call slot_off (const u64 0)))
    (let mxoff1 (call slot_off (const u64 1)))
    (call assert_true
      (bytes.store_u64_le mxh (add mxoff0 (const u64 8))
        (const u64 7)))
    (call assert_true
      (bytes.store_u32_le mxh mxoff0 (const u32 1)))
    (call assert_true
      (bytes.store_u64_le mxh (add mxoff1 (const u64 8))
        (const u64 8)))
    (call assert_true
      (bytes.store_u32_le mxh mxoff1 (const u32 1)))
    (call assert_true (call valid_header mxh))
    (call assert_true (call (inst valid u64) mxh))
    (let mxm (call (inst snap u64) mxh
      (const u64 734004) mxcap (const u32 8) (const u32 0)))
    (let mxhdr (call snapshot_range mxh (const u64 0) (const u64 48)))
    (let mxsl0 (call snapshot_range mxh mxoff0 (const u64 16)))
    (let mxsl1 (call snapshot_range mxh mxoff1 (const u64 16)))
    (let mxput (call (inst insert u64) mxm
      (const u64 9) (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (let mxpok (get mxput ok))
    (let mxpins (get mxput inserted))
    (let mxpm (get mxput set))
    (drop mxput)
    (call assert_false mxpok)
    (call assert_false mxpins)
    (call assert_eq_i64 (get mxpm buf) mxh)
    (call assert_eq_u64 (get mxpm len) (const u64 734004))
    (call assert_eq_u64 (get mxpm cap) mxcap)
    (call assert_eq_u64 (cast wrap u64 (get mxpm stride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get mxpm flags)) (const u64 0))
    (let mxhsame
      (call same_range mxh (const u64 0) mxhdr (const u64 48)))
    (let mxs0same
      (call same_range mxh mxoff0 mxsl0 (const u64 16)))
    (let mxs1same
      (call same_range mxh mxoff1 mxsl1 (const u64 16)))
    (let mxslsame (and mxs0same mxs1same))
    (call assert_true mxhsame)
    (call assert_true mxs0same)
    (call assert_true mxs1same)
    (call assert_eq_u64
      (bytes.load_u64_le mxh (const u64 8) (const u64 0)) mxcap)
    (call assert_eq_u64
      (bytes.load_u64_le mxh (const u64 16) (const u64 0))
      (const u64 734004))
    (println "b_max")
    (println "maxfull")
    (call println_u64 (select mxpok (const u64 1) (const u64 0)))
    (call println_u64 (select mxpins (const u64 1) (const u64 0)))
    (call println_u64 (get mxpm len))
    (call println_u64 (get mxpm cap))
    (call println_u64 (select mxhsame (const u64 1) (const u64 0)))
    (call println_u64 (select mxslsame (const u64 1) (const u64 0)))
    (let mxrm (call (inst remove u64) mxpm
      (const u64 7) (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (let mxrok (get mxrm ok))
    (let mxrrem (get mxrm removed))
    (let mxr_m (get mxrm set))
    (drop mxrm)
    (call assert_true mxrok)
    (call assert_true mxrrem)
    (let mxrh (get mxr_m buf))
    (call assert_eq_u64 (call (inst len_h u64) mxrh)
      (const u64 734003))
    (call assert_eq_u64 (call (inst capacity_h u64) mxrh) mxcap)
    (call assert_eq_u64
      (bytes.load_u64_le mxrh (const u64 24) (const u64 0))
      (const u64 1))
    (call assert_eq_u64
      (bytes.load_u32_le mxrh mxoff0 (const u64 0)) (const u64 2))
    (println "maxremove")
    (call println_u64 (select mxrok (const u64 1) (const u64 0)))
    (call println_u64 (select mxrrem (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) mxrh))
    (call println_u64 (call (inst capacity_h u64) mxrh))
    (call println_u64
      (bytes.load_u64_le mxrh (const u64 24) (const u64 0)))
    (let mxput2 (call (inst insert u64) mxr_m
      (const u64 9) (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (let mx2ok (get mxput2 ok))
    (let mx2ins (get mxput2 inserted))
    (let mx2m (get mxput2 set))
    (drop mxput2)
    (call assert_true mx2ok)
    (call assert_true mx2ins)
    (let mx2h (get mx2m buf))
    (let mx2grew (ne mx2h mxrh))
    (call assert_true mx2grew)
    (call assert_eq_u64 (call (inst len_h u64) mx2h) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h u64) mx2h) mxcap)
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 16) (const u64 0))
      (const u64 2))
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 24) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.len mx2h) mxtotal)
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 8) (const u64 0)) mxcap)
    (call assert_true
      (call (inst contains_h u64) mx2h (const u64 8)
        (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (call assert_true
      (call (inst contains_h u64) mx2h (const u64 9)
        (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (call assert_false
      (call (inst contains_h u64) mx2h (const u64 7)
        (fnref (inst hash_zero u64)) (fnref eq_u64)))
    (println "maxcompact")
    (call println_u64 (select mx2ok (const u64 1) (const u64 0)))
    (call println_u64 (call (inst capacity_h u64) mx2h))
    (call println_u64 (call (inst len_h u64) mx2h))
    (call println_u64
      (bytes.load_u64_le mx2h (const u64 24) (const u64 0)))
    (call println_u64 (select mx2grew (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h u64) mx2h (const u64 8)
          (fnref (inst hash_zero u64)) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h u64) mx2h (const u64 9)
          (fnref (inst hash_zero u64)) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (bytes.free mxhdr)
    (bytes.free mxsl0)
    (bytes.free mxsl1)
    (call (inst free u64) mx2m)
    (return (const unit)))
'''


def build_bad_b_src():
    labels = []
    lines = [r'''  (fn check_bad_b_one
    (params (label string) (h i64) (blen u64)
      (cnt u64) (cap u64) (st u32) (fl u32))
    (ret unit) (effects io alloc abort)
    (println label)
    (let before (call snapshot_bytes h blen))
    (call assert_eq_u64 (call (inst len_h u64) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u64) h (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (let brr (call (inst remove u64)
      (call (inst snap u64) h cnt cap st fl)
      (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let brr_ok (get brr ok))
    (let brr_rem (get brr removed))
    (let brr_s (get brr set))
    (drop brr)
    (call assert_false brr_ok)
    (call assert_false brr_rem)
    (call assert_eq_i64 (get brr_s buf) h)
    (call assert_eq_u64 (get brr_s len) cnt)
    (call assert_eq_u64 (get brr_s cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get brr_s stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get brr_s flags))
      (cast wrap u64 fl))
    (drop brr_s)
    (let bcl (call (inst clear u64)
      (call (inst snap u64) h cnt cap st fl)))
    (call assert_eq_i64 (get bcl buf) h)
    (call assert_eq_u64 (get bcl len) cnt)
    (call assert_eq_u64 (get bcl cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get bcl stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get bcl flags))
      (cast wrap u64 fl))
    (drop bcl)
    (let brh (call (inst rehash u64)
      (call (inst snap u64) h cnt cap st fl)
      (const u64 16) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_i64 (get brh buf) h)
    (call assert_eq_u64 (get brh len) cnt)
    (call assert_eq_u64 (get brh cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get brh stride))
      (cast wrap u64 st))
    (call assert_eq_u64 (cast wrap u64 (get brh flags))
      (cast wrap u64 fl))
    (drop brh)
    (call (inst free u64)
      (call (inst snap u64) h cnt cap st fl))
    (let after (call snapshot_bytes h blen))
    (call assert_true
      (call same_bytes before after (const u64 0) blen))
    (bytes.free before)
    (bytes.free after)
    (bytes.free h)
    (println "ok")
    (return (const unit)))

  (fn small_buf
    (params (n u64)) (ret i64) (effects alloc)
    (let h (bytes.new n))
    (if (le h (const i64 0)) (do (return h)) (do))
    (if (not (bytes.set_len h n))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (return h))

  (fn check_bad_b_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid_b")''']
    cases = [
        ('b_magic0', 176, 0, 8, 0, 0, 8, 0, 0),
        ('b_magic1', 176, 'magic_plus1', 8, 0, 0, 8, 0, 0),
        ('b_cap0', 176, 'magic', 0, 0, 0, 8, 0, 0),
        ('b_cap4', 176, 'magic', 4, 0, 0, 8, 0, 0),
        ('b_cap3', 176, 'magic', 3, 0, 0, 8, 0, 0),
        ('b_cap12', 176, 'magic', 12, 0, 0, 8, 0, 0),
        ('b_capmax1', 176, 'magic', 1048577, 0, 0, 8, 0, 0),
        ('b_len9', 176, 'magic', 8, 9, 0, 8, 0, 0),
        ('b_tombs9', 176, 'magic', 8, 0, 9, 8, 0, 0),
        ('b_sum9', 176, 'magic', 8, 5, 4, 8, 0, 0),
        ('b_stride0', 176, 'magic', 8, 0, 0, 0, 0, 0),
        ('b_stride2', 176, 'magic', 8, 0, 0, 2, 0, 0),
        ('b_stride16', 176, 'magic', 8, 0, 0, 16, 0, 0),
        ('b_flags1', 176, 'magic', 8, 0, 0, 8, 1, 0),
        ('b_res1', 176, 'magic', 8, 0, 0, 8, 0, 1),
        ('b_len175', 175, 'magic', 8, 0, 0, 8, 0, 0),
        ('b_len177', 177, 'magic', 8, 0, 0, 8, 0, 0),
    ]

    def magic_expr(kind):
        if kind == 'magic':
            return '(call magic)'
        if kind == 'magic_plus1':
            return '(add (call magic) (const u64 1))'
        return f'(const u64 {kind})'

    for (label, blen, mg, cap, cnt, tombs, st, fl, rs) in cases:
        labels.append(label)
        lines.append(
            f'    (let bh_{label} (call forge (const u64 {blen})'
            f' {magic_expr(mg)} (const u64 {cap})'
            f' (const u64 {cnt}) (const u64 {tombs})'
            f' (const u64 {st}) (const u64 {fl})'
            f' (const u64 {rs})))')
        lines.append(
            f'    (call check_bad_b_one "{label}" bh_{label}'
            f' (const u64 {blen}) (const u64 {cnt})'
            f' (const u64 {cap}) (const u32 {st}) (const u32 {fl}))')
    for label, blen in [('b_trunc10', 10), ('b_trunc47', 47)]:
        labels.append(label)
        lines.append(f'    (let bh_{label} (call small_buf (const u64 {blen})))')
        lines.append(
            f'    (call check_bad_b_one "{label}" bh_{label}'
            f' (const u64 {blen}) (const u64 0) (const u64 8)'
            f' (const u32 8) (const u32 0))')
    lines.append('''    (println "invalid_b ok")
    (return (const unit)))

  (fn check_mismatch_u16_b
    (params) (ret unit) (effects io alloc abort)
    (let ms (call (inst new u64)))
    (let mh (get ms buf))
    (drop ms)
    (let mc1 (call (inst ins_code u64) mh (const u64 0) (const u64 8)
      (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let mc2 (call (inst ins_code u64) mh (const u64 1) (const u64 8)
      (const u64 9) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64 mc1 (const u64 3))
    (call assert_eq_u64 mc2 (const u64 3))
    (let msnap (call snapshot_bytes mh (const u64 176)))
    (println "mismatch_b")''')
    mismatches = [
        ('m_len', 3, 8, 8, 0),
        ('m_cap', 2, 16, 8, 0),
        ('m_stride', 2, 8, 4, 0),
        ('m_flags', 2, 8, 8, 1),
    ]
    for label, n, c, st, fl in mismatches:
        labels.append(label)
        lines.append(f'''    (println "{label}")
    (let {label}_rr (call (inst remove u64)
      (call (inst snap u64) mh (const u64 {n}) (const u64 {c})
        (const u32 {st}) (const u32 {fl}))
      (const u64 7) (fnref hash_u64) (fnref eq_u64)))
    (let {label}_ok (get {label}_rr ok))
    (let {label}_rem (get {label}_rr removed))
    (let {label}_s (get {label}_rr set))
    (drop {label}_rr)
    (call assert_false {label}_ok)
    (call assert_false {label}_rem)
    (call assert_eq_i64 (get {label}_s buf) mh)
    (call assert_eq_u64 (get {label}_s len) (const u64 {n}))
    (call assert_eq_u64 (get {label}_s cap) (const u64 {c}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_s stride))
      (const u64 {st}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_s flags))
      (const u64 {fl}))
    (drop {label}_s)
    (let {label}_cl (call (inst clear u64)
      (call (inst snap u64) mh (const u64 {n}) (const u64 {c})
        (const u32 {st}) (const u32 {fl}))))
    (call assert_eq_i64 (get {label}_cl buf) mh)
    (call assert_eq_u64 (get {label}_cl len) (const u64 {n}))
    (call assert_eq_u64 (get {label}_cl cap) (const u64 {c}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_cl stride))
      (const u64 {st}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_cl flags))
      (const u64 {fl}))
    (drop {label}_cl)
    (let {label}_rh (call (inst rehash u64)
      (call (inst snap u64) mh (const u64 {n}) (const u64 {c})
        (const u32 {st}) (const u32 {fl}))
      (const u64 16) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_i64 (get {label}_rh buf) mh)
    (call assert_eq_u64 (get {label}_rh len) (const u64 {n}))
    (call assert_eq_u64 (get {label}_rh cap) (const u64 {c}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_rh stride))
      (const u64 {st}))
    (call assert_eq_u64 (cast wrap u64 (get {label}_rh flags))
      (const u64 {fl}))
    (drop {label}_rh)
    (println "ok")''')
    lines.append('''    (let msnap2 (call snapshot_bytes mh (const u64 176)))
    (call assert_true
      (call same_bytes msnap msnap2 (const u64 0) (const u64 176)))
    (bytes.free msnap)
    (bytes.free msnap2)
    (println "mismatch_b ok")
    (println "u16_b")''')
    lines.append('''    (let u16before (call snapshot_bytes mh (const u64 176)))
    (let u16rr (call (inst remove u16)
      (call (inst snap u16) mh (const u64 2) (const u64 8)
        (const u32 2) (const u32 0))
      (const u16 7) (fnref (inst hash_any u16))
      (fnref (inst eq_any u16))))
    (let u16rok (get u16rr ok))
    (let u16rrem (get u16rr removed))
    (let u16rs (get u16rr set))
    (drop u16rr)
    (call assert_false u16rok)
    (call assert_false u16rrem)
    (call assert_eq_i64 (get u16rs buf) mh)
    (call assert_eq_u64 (get u16rs len) (const u64 2))
    (call assert_eq_u64 (get u16rs cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get u16rs stride)) (const u64 2))
    (call assert_eq_u64 (cast wrap u64 (get u16rs flags)) (const u64 0))
    (drop u16rs)
    (let u16cl (call (inst clear u16)
      (call (inst snap u16) mh (const u64 2) (const u64 8)
        (const u32 2) (const u32 0))))
    (call assert_eq_i64 (get u16cl buf) mh)
    (call assert_eq_u64 (get u16cl len) (const u64 2))
    (call assert_eq_u64 (get u16cl cap) (const u64 8))
    (drop u16cl)
    (let u16rh (call (inst rehash u16)
      (call (inst snap u16) mh (const u64 2) (const u64 8)
        (const u32 2) (const u32 0))
      (const u64 16) (fnref (inst hash_any u16))
      (fnref (inst eq_any u16))))
    (call assert_eq_i64 (get u16rh buf) mh)
    (call assert_eq_u64 (get u16rh len) (const u64 2))
    (call assert_eq_u64 (get u16rh cap) (const u64 8))
    (drop u16rh)
    (call (inst free u16)
      (call (inst snap u16) mh (const u64 2) (const u64 8)
        (const u32 2) (const u32 0)))
    (let u16after (call snapshot_bytes mh (const u64 176)))
    (call assert_true
      (call same_bytes u16before u16after (const u64 0) (const u64 176)))
    (bytes.free u16before)
    (bytes.free u16after)
    (call assert_eq_u64 (call (inst len_h u64) mh) (const u64 2))
    (call assert_true
      (call (inst contains_h u64) mh (const u64 7)
        (fnref hash_u64) (fnref eq_u64)))
    (call (inst free u64)
      (call (inst snap u64) mh (const u64 2) (const u64 8)
        (const u32 8) (const u32 0)))
    (println "u16_b ok")
    (return (const unit)))''')
    return '\n'.join(lines), labels


STATIC_BAD_B, BAD_B_LABELS = build_bad_b_src()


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
        "full", "1", "1", "7", "16", "1",
        "full_dup", "1", "7", "1",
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
])
for label in ("rb-u8", "rb-u32", "rb-u64"):
    expected_lines.extend([
        label,
        "b_removed", "1", "1", "4", "8", "1", "0", "1",
        "b_remiss", "1", "0", "4", "8", "1", "0",
        "b_reuse", "1", "1", "5", "8", "0", "1",
        "b_grow", "1", "1", "7", "16", "1",
        "b_clear", "0", "16", "0", "304", "1",
        "b_reuse_clear", "1", "1", "0", "16", "1", "1", "1", "0", "1",
    ])
expected_lines.extend([
    "b_growth", "16", "16", "32", "13",
    "b_tomb", "16", "7", "0", "1", "0", "1", "0", "1",
])
for label in ("rh-u8", "rh-u32", "rh-u64"):
    expected_lines.extend([
        label,
        "rh1", "5", "16", "0", "1",
        "rh2", "5", "8", "0",
        "rinv", "10", "16", "0", "1",
        "rrollback", "0", "16", "0", "1",
    ])
expected_lines.append("invalid_b")
for label in BAD_B_LABELS[:-4]:
    expected_lines.extend([label, "ok"])
expected_lines.extend(["invalid_b ok", "mismatch_b"])
for label in BAD_B_LABELS[-4:]:
    expected_lines.extend([label, "ok"])
expected_lines.extend([
    "mismatch_b ok",
    "u16_b", "u16_b ok",
])
expected_lines.extend(FUZZ_EXPECTED)
expected_lines.extend(BAD_FUZZ_EXPECTED)
expected_lines.append("gset smoke ok")
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgset-"))
src = tmp / "gset_smoke.anl"
src.write_text(f'''(anl 1 (module gset_smoke_test)
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert GSetRemove new len_h capacity_h len capacity
          contains contains_h insert remove clear rehash free
          max_cap initial_cap header_len slot_size magic slot_off
          supported mix64 probe_start valid_header valid load_key store_key
          invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_bool assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{STATIC_BASIC}
{STATIC_INVALID}
{STATIC_B_HELPERS}
{STATIC_REMOVE_CLEAR}
{STATIC_GROWTH_TOMB}
{STATIC_REHASH}
{STATIC_BAD_B}
{STATIC_FUZZ}
{STATIC_BAD_FUZZ}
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
    (call (inst check_b_remove_clear u8) "rb-u8")
    (call (inst check_b_remove_clear u32) "rb-u32")
    (call (inst check_b_remove_clear u64) "rb-u64")
    (call check_b_growth)
    (call check_b_tomb_final
      (call check_b_tomb_remove (call check_b_tomb_build)))
    (call (inst check_b_rehash_basic u8) "rh-u8")
    (call (inst check_b_rehash_invalid u8))
    (call (inst check_b_rehash_rollback u8))
    (call (inst check_b_rehash_basic u32) "rh-u32")
    (call (inst check_b_rehash_invalid u32))
    (call (inst check_b_rehash_rollback u32))
    (call (inst check_b_rehash_basic u64) "rh-u64")
    (call (inst check_b_rehash_invalid u64))
    (call (inst check_b_rehash_rollback u64))
    (call check_bad_b_invalid)
    (call check_mismatch_u16_b)
    (call check_fuzz)
    (call check_bad_fuzz)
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

# Max-capacity boundary test, native-only: the 1M-slot compression scan
# exceeds the interpreter's fixed instruction budget.
maxcap_lines = [
    "b_max",
    "maxfull", "0", "0", "734004", "1048576", "1", "1",
    "maxremove", "1", "1", "734003", "1048576", "1",
    "maxcompact", "1", "1048576", "2", "0", "1", "1", "1",
]
maxcap_expected = ("\n".join(maxcap_lines) + "\n").encode()
max_src = tmp / "gset_max_cap.anl"
max_src.write_text(f'''(anl 1 (module gset_max_cap_test)
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert GSetRemove new len_h capacity_h len capacity
          contains contains_h insert remove clear rehash free
          max_cap initial_cap header_len slot_size magic slot_off
          supported mix64 probe_start valid_header valid load_key store_key
          invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_bool assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{STATIC_B_HELPERS}
{STATIC_MAX_CAP}
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_max_cap)
    (return (const u32 0))))
''')
max_exe = tmp / "gset_max_cap"
rb_max = run("build", max_src, "-o", max_exe)
if rb_max.returncode != 0 or rb_max.stderr:
    fail("max-cap native build failed", rb_max.stderr)
rn_max = subprocess.run([str(max_exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        env=asan_env(), timeout=180)
if rn_max.returncode != 0:
    fail("max-cap native executable failed", f"rc={rn_max.returncode}",
         rn_max.stderr)
check_sanitizer("max-cap native", rn_max.stderr)
if rn_max.stderr:
    fail("max-cap native executable wrote stderr", rn_max.stderr)
if rn_max.stdout != maxcap_expected:
    fail("max-cap native stdout mismatch",
         f"expected: {maxcap_expected!r}", f"got: {rn_max.stdout!r}")
print("max-cap native stdout:")
sys.stdout.write(rn_max.stdout.decode("utf-8"))
print("max-cap native ASan/LSan: clean")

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
               "gset_5F_5Fremove__", "gset_5F_5Fclear__",
               "gset_5F_5Frehash__",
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
    (only GSet GSetInsert GSetRemove new insert remove clear rehash
          contains_h len_h capacity_h free))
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
    (return g5))
  (fn set_full
    (type-params (K))
    (params (a K) (b K)) (ret bool) (effects alloc)
    (let sf0 (call (inst new K)))
    (let sfr1 (call (inst insert K) sf0 a
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let sfok1 (get sfr1 ok))
    (let sfs1 (get sfr1 set))
    (drop sfr1)
    (let sfr2 (call (inst remove K) sfs1 a
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let sfok2 (get sfr2 ok))
    (let sfrem2 (get sfr2 removed))
    (let sfs2 (get sfr2 set))
    (drop sfr2)
    (let sfs3 (call (inst clear K) sfs2))
    (let sfs4 (call (inst rehash K) sfs3 (const u64 16)
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let sfr5 (call (inst insert K) sfs4 b
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let sfs5 (get sfr5 set))
    (drop sfr5)
    (let sfh (get sfs5 buf))
    (let sfc (call (inst capacity_h K) sfh))
    (let sfct (call (inst contains_h K) sfh b
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (call (inst free K) sfs5)
    (return
      (and sfok1 (and sfok2 (and sfrem2 (and sfct
        (eq sfc (const u64 16)))))))))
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
    "(type struct std__gset__GSetRemove (type-params (K)) "
    "(field set (std__gset__GSet K)) (field ok bool) "
    "(field removed bool))",
    "(fn std__gset__new (type-params (K))",
    "(fn std__gset__insert (type-params (K))",
    "(fn std__gset__remove (type-params (K))",
    "(fn std__gset__clear (type-params (K))",
    "(fn std__gset__rehash (type-params (K))",
    "(fn std__gset__contains_h (type-params (K))",
    "(fn hash_any (type-params (T))",
    "(fn eq_any (type-params (T))",
    "(fn set_roundtrip (type-params (K))",
    "(fn set_full (type-params (K))",
    "(call (inst std__gset__insert K)",
    "(fnref (inst hash_any K))",
    "(fnref (inst eq_any K))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
if re.search(r"^\s*\(fn\s+(?:std__gset__)?(?:find_slot|find_insert_slot|store_slot|rehash_buf)\b",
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

# Template body/signature/imported template change detection via anh --check.
lib_text = lib_src.read_text()
body_marker = "    (let h (get s2 buf))\n"
if lib_text.count(body_marker) != 1:
    fail("failed to locate set_roundtrip template body marker",
         f"count={lib_text.count(body_marker)}")
body_mut_text = lib_text.replace(
    body_marker,
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n" + body_marker, 1)
lib_body = cross / "gset_lib_body.anl"
lib_body.write_text(body_mut_text)
rbody = run("check", lib_body)
if (rbody.returncode != 0 or rbody.stderr or
        b"check ok: gset_cross_lib" not in rbody.stdout):
    fail("set_roundtrip template body edit check failed",
         rbody.stdout, rbody.stderr)
rbody_chk = run("anh", "--check", lib_anh, lib_body)
body_err = rbody_chk.stderr.decode("utf-8", "replace")
if rbody_chk.returncode != 1:
    fail("set_roundtrip template body edit --check expected rc=1",
         f"rc={rbody_chk.returncode}", body_err)
for needle in ("anh check failed:", "template function set_roundtrip:",
               "(fuzz_noop u64)"):
    if needle not in body_err:
        fail(f"set_roundtrip template body edit --check missing {needle!r}",
             body_err)
body_err_lines = body_err.strip().splitlines()
print("anh template body change:", body_err_lines[0])
print("anh template body change symbol:", body_err_lines[1][:120])

sig_marker = "    (params (k1 K) (k2 K)) (ret bool) (effects alloc)\n"
if lib_text.count(sig_marker) != 1:
    fail("failed to locate set_roundtrip template signature marker",
         f"count={lib_text.count(sig_marker)}")
sig_mut_text = lib_text.replace(
    sig_marker,
    "    (params (k1 K) (k2 K) (extra u64)) (ret bool) "
    "(effects alloc)\n", 1)
lib_sig = cross / "gset_lib_sig.anl"
lib_sig.write_text(sig_mut_text)
rsig = run("check", lib_sig)
if (rsig.returncode != 0 or rsig.stderr or
        b"check ok: gset_cross_lib" not in rsig.stdout):
    fail("set_roundtrip template signature edit check failed",
         rsig.stdout, rsig.stderr)
rsig_chk = run("anh", "--check", lib_anh, lib_sig)
sig_err = rsig_chk.stderr.decode("utf-8", "replace")
if rsig_chk.returncode != 1:
    fail("set_roundtrip template signature edit --check expected rc=1",
         f"rc={rsig_chk.returncode}", sig_err)
for needle in ("anh check failed:", "template function set_roundtrip:",
               "(params (k1 K) (k2 K) (extra u64))"):
    if needle not in sig_err:
        fail(f"set_roundtrip template signature edit --check missing "
             f"{needle!r}", sig_err)
sig_err_lines = sig_err.strip().splitlines()
print("anh template signature change:", sig_err_lines[0])
print("anh template signature change symbol:", sig_err_lines[1][:120])

gset_src_text = (ANLS / "gset.anl").read_text()
rehash_marker = "    (let nh (call (inst rehash_buf K) h new_cap hash eq))\n"
if gset_src_text.count(rehash_marker) != 1:
    fail("gset rehash template body marker not found",
         f"count={gset_src_text.count(rehash_marker)}")
gset_mut_text = gset_src_text.replace(
    rehash_marker,
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n" + rehash_marker, 1)
dep_mut = cross / "gset_dep_mut.anl"
dep_mut.write_text(gset_mut_text)
lib_dep = cross / "gset_lib_depmut.anl"
lib_dep_text = lib_text.replace(f"{ANLS}/gset.anl", str(dep_mut), 1)
if lib_dep_text == lib_text:
    fail("failed to point lib copy at mutated gset.anl")
lib_dep.write_text(lib_dep_text)
rdep = run("check", lib_dep)
if (rdep.returncode != 0 or rdep.stderr or
        b"check ok: gset_cross_lib" not in rdep.stdout):
    fail("std.gset template mutation check failed", rdep.stdout, rdep.stderr)
rdep_chk = run("anh", "--check", lib_anh, lib_dep)
dep_err = rdep_chk.stderr.decode("utf-8", "replace")
if rdep_chk.returncode != 1:
    fail("std.gset template change --check expected rc=1",
         f"rc={rdep_chk.returncode}", dep_err)
for needle in ("anh check failed:", "template function std__gset__rehash:",
               "(fuzz_noop u64)"):
    if needle not in dep_err:
        fail(f"std.gset template change --check missing {needle!r}",
             dep_err)
dep_err_lines = dep_err.strip().splitlines()
print("anh std.gset template change:", dep_err_lines[0])
print("anh std.gset template change symbol:", dep_err_lines[1][:120])

cross_src = cross / "gset_cross_main.anl"
cross_src_text = f'''(anl 1
  (module gset_cross_main)
  (import "{lib_src}" (only set_roundtrip set_full hash_any eq_any))
  (import "{ANLS}/gset.anl"
    (only GSet GSetInsert GSetRemove new insert remove clear rehash
          contains_h len_h capacity_h free))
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
    (call println_u64
      (select (call (inst set_full u64) (const u64 11) (const u64 12))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select (call (inst set_full u8) (const u8 5) (const u8 6))
        (const u64 1) (const u64 0)))
    (let t0 (call (inst new u64)))
    (let ti1 (call (inst insert u64) t0 (const u64 11)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ti1ok (get ti1 ok))
    (let ti1ins (get ti1 inserted))
    (let t1 (get ti1 set))
    (drop ti1)
    (let ti1h (get t1 buf))
    (call println_u64 (select ti1ok (const u64 1) (const u64 0)))
    (call println_u64 (select ti1ins (const u64 1) (const u64 0)))
    (call println_u64
      (select (call (inst contains_h u64) ti1h (const u64 11)
        (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) ti1h))
    (call println_u64 (call (inst capacity_h u64) ti1h))
    (let trm (call (inst remove u64) t1 (const u64 11)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let trmok (get trm ok))
    (let trmrem (get trm removed))
    (let t2 (get trm set))
    (drop trm)
    (let t2h (get t2 buf))
    (call println_u64 (select trmok (const u64 1) (const u64 0)))
    (call println_u64 (select trmrem (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) t2h))
    (call println_u64
      (select (call (inst contains_h u64) t2h (const u64 11)
        (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (let ti2 (call (inst insert u64) t2 (const u64 22)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ti2ok (get ti2 ok))
    (let ti2ins (get ti2 inserted))
    (let t3 (get ti2 set))
    (drop ti2)
    (let t3h (get t3 buf))
    (call println_u64 (select ti2ok (const u64 1) (const u64 0)))
    (call println_u64 (select ti2ins (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64) t3h))
    (let t4 (call (inst clear u64) t3))
    (let t4h (get t4 buf))
    (call println_u64 (call (inst len_h u64) t4h))
    (call println_u64 (call (inst capacity_h u64) t4h))
    (call println_u64
      (select (call (inst contains_h u64) t4h (const u64 22)
        (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (let t5 (call (inst rehash u64) t4 (const u64 16)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let t5h (get t5 buf))
    (call println_u64 (call (inst len_h u64) t5h))
    (call println_u64 (call (inst capacity_h u64) t5h))
    (call (inst free u64) t5)
    (return (const u32 0))))
'''
cross_src.write_text(cross_src_text)
cross_expected = (
    b"1\n1\n1\n1\n1\n0\n1\n8\n1\n0\n1\n"
    b"1\n1\n1\n1\n1\n1\n8\n1\n1\n0\n0\n1\n1\n1\n0\n8\n0\n0\n16\n"
)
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

# Deleting std.gset remove template from .anh triggers missing-template
# E_TYPE_INVALID [INTERFACE] on both anh --check and consumer build.
anh_lines = lib_anh.read_text().splitlines(keepends=True)
kept_anh_lines = [ln for ln in anh_lines
                  if "(fn std__gset__remove (type-params (K))" not in ln]
if len(kept_anh_lines) != len(anh_lines) - 1:
    fail("failed to delete std__gset__remove template entry",
         f"before={len(anh_lines)} after={len(kept_anh_lines)}")
missing_anh = cross / "gset_lib_missing.anh"
missing_anh.write_text("".join(kept_anh_lines))
rmiss = run("anh", "--check", missing_anh, lib_src)
miss_err = rmiss.stderr.decode("utf-8", "replace")
if rmiss.returncode != 1:
    fail("missing template --check expected rc=1",
         f"rc={rmiss.returncode}", miss_err)
miss_needles = (
    "anh check failed:",
    "template function std__gset__remove: missing in interface",
    "E_TYPE_INVALID [INTERFACE] generic template for "
    "gset_cross_lib.std__gset__remove<K> is missing from interface",
)
for needle in miss_needles:
    if needle not in miss_err:
        fail(f"missing template --check missing {needle!r}", miss_err)
miss_err_lines = miss_err.strip().splitlines()
print("anh missing std.gset template:", miss_err_lines[0])
print("anh missing std.gset template diagnostic:", miss_err_lines[-1])

missdir = cross / "missing_lib"
missdir.mkdir()
miss_lib_src = missdir / "gset_lib.anl"
miss_lib_src.write_text(lib_text)
(missdir / "gset_lib.anh").write_text("".join(kept_anh_lines))
miss_src = cross / "gset_missing_main.anl"
miss_src.write_text(cross_src_text.replace(str(lib_src),
                                          str(miss_lib_src), 1))
missclean = cross / "missing_clean"
missclean.mkdir()
miss_exe = missclean / "gset_missing"
rmiss_build = run("build", miss_src, "-o", miss_exe, cwd=missclean)
miss_build_err = rmiss_build.stderr.decode("utf-8", "replace")
if rmiss_build.returncode != 1:
    fail("consumer build with missing template expected rc=1",
         f"rc={rmiss_build.returncode}", miss_build_err)
for needle in ("interface mismatch:", "gset_lib.anh",
               "E_TYPE_INVALID [INTERFACE]", "generic template for",
               "std__gset__remove", "missing from interface"):
    if needle not in miss_build_err:
        fail(f"consumer build with missing template missing {needle!r}",
             miss_build_err)
if (miss_exe.exists() or
        Path(str(miss_exe) + ".anlcache").exists() or
        Path(str(miss_exe) + ".anlinstcache").exists() or
        list(missclean.iterdir())):
    fail("consumer build with missing template left output or cache",
         miss_build_err)
miss_build_lines = miss_build_err.strip().splitlines()
print("consumer build with missing template:", miss_build_lines[0])

# Tampering with a checked .anh signature rejects the consumer build and
# leaves no output or cache artifacts in the clean build directory.
orig_anh_text = lib_anh.read_text()
rehash_sig_needle = (
    "(fn std__gset__rehash (type-params (K)) "
    "(params (v (std__gset__GSet K)) (new_cap u64)"
)
if orig_anh_text.count(rehash_sig_needle) != 1:
    fail("failed to locate std__gset__rehash signature in .anh",
         f"count={orig_anh_text.count(rehash_sig_needle)}")
tampered_text = orig_anh_text.replace(
    rehash_sig_needle,
    "(fn std__gset__rehash (type-params (K)) "
    "(params (v (std__gset__GSet K)) (new_cap u32)", 1)
if tampered_text == orig_anh_text:
    fail("failed to construct tampered .anh copy")
tamperdir = cross / "tamper_lib"
tamperdir.mkdir()
tamp_lib_src = tamperdir / "gset_lib.anl"
tamp_lib_src.write_text(lib_text)
(tamperdir / "gset_lib.anh").write_text(tampered_text)
tamp_src = cross / "gset_tampered_main.anl"
tamp_src.write_text(cross_src_text.replace(str(lib_src),
                                          str(tamp_lib_src), 1))
tampclean = cross / "tamper_clean"
tampclean.mkdir()
tamp_exe = tampclean / "gset_tampered"
rtamp = run("build", tamp_src, "-o", tamp_exe, cwd=tampclean)
tamp_err = rtamp.stderr.decode("utf-8", "replace")
if rtamp.returncode != 1:
    fail("tampered .anh build expected rc=1",
         f"rc={rtamp.returncode}", tamp_err)
for needle in ("interface mismatch:", "gset_lib.anh",
               "template function std__gset__rehash:", "(new_cap u32)"):
    if needle not in tamp_err:
        fail(f"tampered .anh build missing {needle!r}", tamp_err)
if (tamp_exe.exists() or
        Path(str(tamp_exe) + ".anlcache").exists() or
        Path(str(tamp_exe) + ".anlinstcache").exists() or
        list(tampclean.iterdir())):
    fail("tampered .anh build left output or cache", tamp_err)
tamp_err_lines = tamp_err.strip().splitlines()
print("consumer build with tampered .anh:", tamp_err_lines[0])
print("consumer build with tampered .anh diff:",
      tamp_err_lines[1][:120] if len(tamp_err_lines) > 1 else "")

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
               "gset_5F_5Fremove__", "gset_5F_5Fclear__",
               "gset_5F_5Frehash__", "set_5Froundtrip__",
               "set_5Ffull__", "hash_5Fany__", "eq_5Fany__"):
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
probes.append((
    "moved GSetRemove",
    f'''(anl 1 (module gset_bad_moved_remove_res)
  (import "{ANLS}/gset.anl" (only GSet GSetRemove new remove))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn take_rm
    (params (r (GSetRemove u64))) (ret u64) (effects)
    (let s (get r set))
    (let ok (get r ok))
    (drop r)
    (drop s)
    (return (select ok (const u64 1) (const u64 0))))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst remove u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (let v (call take_rm r))
    (drop v)
    (let ok (get r ok))
    (drop ok)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "pure caller remove effect mismatch",
    f'''(anl 1 (module gset_bad_effect_remove)
  (import "{ANLS}/gset.anl" (only GSet GSetRemove new remove))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_remove
    (params (v (GSet u64)) (k u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GSetRemove u64)) (effects)
    (return (call (inst remove u64) v k h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call pure_remove m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller clear effect mismatch",
    f'''(anl 1 (module gset_bad_effect_clear)
  (import "{ANLS}/gset.anl" (only GSet new clear))
  (fn pure_clear (params (v (GSet u64))) (ret (GSet u64)) (effects)
    (return (call (inst clear u64) v)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call pure_clear m))
    (drop r)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller rehash effect mismatch",
    f'''(anl 1 (module gset_bad_effect_rehash)
  (import "{ANLS}/gset.anl" (only GSet new rehash))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_rehash
    (params (v (GSet u64)) (new_cap u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GSet u64)) (effects)
    (return (call (inst rehash u64) v new_cap h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call pure_rehash m (const u64 16)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "type GSetRemove zero args",
    f'''(anl 1 (module gset_bad_tyrm0)
  (import "{ANLS}/gset.anl" (only GSetRemove))
  (fn take (params (r (GSetRemove))) (ret unit) (effects)
    (drop r) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSetRemove expects 1 type argument, got 0"),
))
probes.append((
    "type GSetRemove two args",
    f'''(anl 1 (module gset_bad_tyrm2)
  (import "{ANLS}/gset.anl" (only GSetRemove))
  (fn take (params (r (GSetRemove u64 u32))) (ret unit) (effects)
    (drop r) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gset__GSetRemove expects 1 type argument, got 2"),
))
probes.append((
    "unknown type Nope in GSetRemove",
    f'''(anl 1 (module gset_bad_unknown_rm)
  (import "{ANLS}/gset.anl" (only GSetRemove))
  (fn take (params (r (GSetRemove Nope))) (ret unit) (effects)
    (drop r) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_UNKNOWN_NAME", "unknown type Nope"),
))
probes.append((
    "type-arg arity remove",
    f'''(anl 1 (module gset_bad_targs_remove)
  (import "{ANLS}/gset.anl" (only GSet GSetRemove new remove))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst remove u64 u32) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "function std__gset__remove expects 1 type argument, got 2"),
))
probes.append((
    "pure caller contains_h effect mismatch",
    f'''(anl 1 (module gset_bad_effect_ch)
  (import "{ANLS}/gset.anl" (only GSet new contains_h free))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_ch
    (params (h i64) (k u64)
      (hv (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret bool) (effects)
    (return (call (inst contains_h u64) h k hv e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let h (get m buf))
    (let c (call pure_ch h (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop c)
    (call (inst free u64) m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller len_h effect mismatch",
    f'''(anl 1 (module gset_bad_effect_lenh)
  (import "{ANLS}/gset.anl" (only GSet new len_h))
  (fn pure_len_h (params (h i64)) (ret u64) (effects)
    (return (call (inst len_h u64) h)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let h (get m buf))
    (let n (call pure_len_h h))
    (drop n)
    (drop m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller free effect mismatch",
    f'''(anl 1 (module gset_bad_effect_free)
  (import "{ANLS}/gset.anl" (only GSet new free))
  (fn pure_free (params (v (GSet u64))) (ret unit) (effects)
    (call (inst free u64) v)
    (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (call pure_free m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "moved GSet after remove",
    f'''(anl 1 (module gset_bad_moved_remove)
  (import "{ANLS}/gset.anl" (only GSet GSetRemove new remove len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst remove u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let n (call (inst len u64) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSet after clear",
    f'''(anl 1 (module gset_bad_moved_clear)
  (import "{ANLS}/gset.anl" (only GSet new clear len))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let m2 (call (inst clear u64) m))
    (let n (call (inst len u64) m))
    (drop n)
    (drop m2)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSet after rehash",
    f'''(anl 1 (module gset_bad_moved_rehash)
  (import "{ANLS}/gset.anl" (only GSet new rehash len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let m2 (call (inst rehash u64) m (const u64 16)
      (fnref hash_u64) (fnref eq_u64)))
    (let n (call (inst len u64) m))
    (drop n)
    (drop m2)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSet after free",
    f'''(anl 1 (module gset_bad_moved_free)
  (import "{ANLS}/gset.anl" (only GSet new free len))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (call (inst free u64) m)
    (let n (call (inst len u64) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSet field extraction",
    f'''(anl 1 (module gset_bad_moved_field)
  (import "{ANLS}/gset.anl" (only GSet new len))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let n (call (inst len u64) m))
    (drop n)
    (let b (get m buf))
    (drop b)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSetInsert field extraction after drop",
    f'''(anl 1 (module gset_bad_drop_insert_res)
  (import "{ANLS}/gset.anl" (only GSet GSetInsert new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let s (get r set))
    (drop s)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved GSetRemove field extraction after drop",
    f'''(anl 1 (module gset_bad_drop_remove_res)
  (import "{ANLS}/gset.anl" (only GSet GSetRemove new remove))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst remove u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let s (get r set))
    (drop s)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "unconsumed extracted GSetInsert field",
    f'''(anl 1 (module gset_bad_unconsumed_field)
  (import "{ANLS}/gset.anl" (only GSet GSetInsert new insert))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (let r (call (inst insert u64) m (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (let s (get r set))
    (drop s)
    (return (const u32 0))))
''',
    ("E_UNCONSUMED_VALUE",
     "owned local is not consumed before return"),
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

# Sync gate: docs/STDLIB.md copies are byte-identical and the module
# count matches the actual anlang/lib/std inventory.
stdlib_doc = ROOT / "docs" / "STDLIB.md"
sub_doc = ROOT / "anlang" / "docs" / "STDLIB.md"
if stdlib_doc.read_bytes() != sub_doc.read_bytes():
    fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
if "## `std.gset`" not in stdlib_doc.read_text():
    fail("docs/STDLIB.md missing std.gset section")
print("STDLIB docs identical and std.gset documented")

mods = sorted(f.name for f in ANLS.glob("*.anl"))
expected_count = len(mods)
if not mods:
    fail("no stdlib modules found")
readme_text = (ROOT / "README.md").read_text()
readme_cn_text = (ROOT / "README.zh-CN.md").read_text()
readme_needle = f"7 resources, {expected_count} stdlib modules"
if readme_needle not in readme_text:
    fail(f"README.md sync-test sample not updated to {expected_count}")
if readme_needle not in readme_cn_text:
    fail(f"README.zh-CN.md sync-test sample not updated to {expected_count}")
mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text()
if (f"List {expected_count} standard library modules" not in mcp_text or
        "std.gset" not in mcp_text):
    fail("mcp/anlang_mcp.py module count/listing not updated")
skill_text = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
if "std.gset" not in skill_text:
    fail(".claude/skills/anlang/SKILL.md missing std.gset")
sync_res = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_sync.py")],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if (sync_res.returncode != 0 or
        f"{expected_count} stdlib modules".encode() not in sync_res.stdout):
    fail("sync check failed", sync_res.stdout, sync_res.stderr)
print(f"sync check ok: 18 MCP tools, 7 resources, {expected_count} stdlib modules")

print("gset smoke ok")
