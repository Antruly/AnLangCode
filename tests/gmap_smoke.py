#!/usr/bin/env python3
"""Verify std.gmap generic GMap<K, V> module (stage A+B+C) on interpreter and native."""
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


module_text = (ANLS / "gmap.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gmap.anl contains forbidden token {forbidden!r}")
print("gmap.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Static AnLang helpers for the generated smoke program.
# ---------------------------------------------------------------------------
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

  (fn hash_zero_u64
    (params (k u64)) (ret u64) (effects)
    (drop k)
    (return (const u64 0)))

  (fn hash_lowbit_u64
    (params (k u64)) (ret u64) (effects)
    (return (band k (const u64 1))))

  (fn snap
    (type-params (K V))
    (params (h i64) (n u64) (c u64) (ks u32) (vs u32) (fl u32))
    (ret (GMap K V)) (effects)
    (return
      (make (GMap K V)
        (field buf h)
        (field len n)
        (field cap c)
        (field kstride ks)
        (field vstride vs)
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
    (type-params (K V))
    (params (h i64) (count u64)) (ret unit) (effects alloc abort)
    (let ks (sizeof K))
    (let vs (sizeof V))
    (let sz (call slot_size))
    (let i (const u64 0))
    (while (lt i count) (do
      (let base (call slot_off i))
      (call check_zero_range h (add base (const u64 4))
        (add base (const u64 8)))
      (call check_zero_range h (add (add base (const u64 8)) ks)
        (add base (const u64 16)))
      (call check_zero_range h (add (add base (const u64 16)) vs)
        (add base (const u64 24)))
      (call check_zero_range h (add base (const u64 24)) (add base sz))
      (set i (add i (const u64 1)))))
    (return (const unit)))

  (fn check_header
    (params (h i64) (ks u64) (vs u64)) (ret unit) (effects alloc abort)
    (call assert_eq_u64 (bytes.len h) (const u64 320))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 0) (const u64 0)) (call magic))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 8) (const u64 0)) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 16) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 32) (const u64 0)) ks)
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 36) (const u64 0)) vs)
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 40) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 44) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 48) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le h (const u64 56) (const u64 0)) (const u64 0))
    (return (const unit)))

  (fn check_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "helpers")
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 8))
    (call assert_eq_u64 (call header_len) (const u64 64))
    (call assert_eq_u64 (call slot_size) (const u64 32))
    (call assert_eq_u64 (call magic) (const u64 7452720092032270337))
    (call assert_eq_u64 (call slot_off (const u64 0)) (const u64 64))
    (call assert_eq_u64 (call slot_off (const u64 3)) (const u64 160))
    (call assert_true (call (inst supported_k u8)))
    (call assert_true (call (inst supported_k u32)))
    (call assert_true (call (inst supported_k u64)))
    (call assert_false (call (inst supported_k u16)))
    (call assert_true (call (inst supported_v u8)))
    (call assert_true (call (inst supported_v u32)))
    (call assert_true (call (inst supported_v u64)))
    (call assert_false (call (inst supported_v u16)))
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
      (call (inst store_val u32) h (const u64 16) (const u32 287454020)))
    (call assert_eq_u64
      (bytes.load_u32_le h (const u64 16) (const u64 0))
      (const u64 287454020))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_val u32) h (const u64 16)))
      (const u64 287454020))
    (call check_zero_range h (const u64 20) (const u64 32))
    (call assert_eq_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 32)))
      (const u64 0))
    (call assert_false
      (call (inst store_val u32) h (const u64 30) (const u32 1)))
    (call check_zero_range h (const u64 30) (const u64 32))
    (call println_u64
      (cast wrap u64 (call (inst load_key u8) h (const u64 8))))
    (call println_u64
      (cast wrap u64 (call (inst load_val u32) h (const u64 16))))
    (call println_u64
      (cast wrap u64 (call (inst load_key u64) h (const u64 0))))
    (call println_u64
      (cast wrap u64 (call (inst load_key u32) h (const u64 32))))
    (bytes.free h)
    (println "stride ok")
    (return (const unit)))

  (fn check_pair
    (type-params (K V))
    (params (label string) (base u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (let ks (cast wrap u32 (sizeof K)))
    (let vs (cast wrap u32 (sizeof V)))
    (let m0 (call (inst new K V)))
    (let h0 (get m0 buf))
    (call assert_true (gt h0 (const i64 0)))
    (call assert_eq_u64 (bytes.len h0) (const u64 320))
    (call assert_eq_u64 (get m0 len) (const u64 0))
    (call assert_eq_u64 (get m0 cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get m0 kstride)) (sizeof K))
    (call assert_eq_u64 (cast wrap u64 (get m0 vstride)) (sizeof V))
    (call assert_eq_u64 (cast wrap u64 (get m0 flags)) (const u64 0))
    (call assert_true (call valid_header h0))
    (call assert_true (call (inst valid K V) h0))
    (call check_header h0 (sizeof K) (sizeof V))
    (call assert_eq_u64 (call (inst len_h K V) h0) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h K V) h0) (const u64 8))
    (call assert_eq_u64
      (call (inst len K V)
        (call (inst snap K V) h0 (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity K V)
        (call (inst snap K V) h0 (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 8))
    (call (inst check_slot_tail K V) h0 (const u64 8))
    (println "init")
    (call println_u64 (call (inst len_h K V) h0))
    (call println_u64 (call (inst capacity_h K V) h0))
    (call println_u64 (bytes.len h0))
    (let k1 (cast wrap K (add base (const u64 1))))
    (let k2 (cast wrap K (add base (const u64 2))))
    (let km (cast wrap K (add base (const u64 99))))
    (let v1 (cast wrap V (add base (const u64 11))))
    (let v2 (cast wrap V (add base (const u64 22))))
    (let v3 (cast wrap V (add base (const u64 33))))
    (let fb (cast wrap V (add base (const u64 99))))
    (let r1 (call (inst put K V) m0 k1 v1
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok1 (get r1 ok))
    (let had1 (get r1 had))
    (let old1 (get r1 old))
    (let m1 (get r1 map))
    (drop r1)
    (call assert_true ok1)
    (call assert_false had1)
    (call assert_eq_u64 (cast wrap u64 old1) (const u64 0))
    (let h1 (get m1 buf))
    (call assert_eq_u64 (get m1 len) (const u64 1))
    (println "put")
    (call println_u64 (select ok1 (const u64 1) (const u64 0)))
    (call println_u64 (select had1 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old1))
    (drop old1)
    (let r2 (call (inst put K V) m1 k2 v2
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok2 (get r2 ok))
    (let had2 (get r2 had))
    (let old2 (get r2 old))
    (let m2 (get r2 map))
    (drop r2)
    (call assert_true ok2)
    (call assert_false had2)
    (call assert_eq_u64 (cast wrap u64 old2) (const u64 0))
    (drop old2)
    (let h2 (get m2 buf))
    (call assert_eq_u64 (get m2 len) (const u64 2))
    (call assert_eq_u64 (call (inst len_h K V) h2) (const u64 2))
    (println "vals")
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h2 k1 fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h2 k2 fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h2 km fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (select
        (call (inst contains_h K V) h2 k1
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K V) h2 k2
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K V) h2 km
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (let r3 (call (inst put K V) m2 k1 v3
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok3 (get r3 ok))
    (let had3 (get r3 had))
    (let old3 (get r3 old))
    (let m3 (get r3 map))
    (drop r3)
    (call assert_true ok3)
    (call assert_true had3)
    (call assert_eq_u64 (cast wrap u64 old3) (const u64 11))
    (let h3 (get m3 buf))
    (call assert_eq_u64 (get m3 len) (const u64 2))
    (call assert_eq_u64 (call (inst len_h K V) h3) (const u64 2))
    (call (inst check_slot_tail K V) h3 (const u64 8))
    (println "over")
    (call println_u64 (select ok3 (const u64 1) (const u64 0)))
    (call println_u64 (select had3 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old3))
    (drop old3)
    (println "final")
    (call println_u64 (call (inst len_h K V) h3))
    (call println_u64 (call (inst capacity_h K V) h3))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h3 k1 fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h3 k2 fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) h3 km fb
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (select
        (call (inst contains_h K V) h3 k1
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K V) h3 k2
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h K V) h3 km
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (println "h")
    (call println_u64
      (select
        (call (inst contains K V)
          (call (inst snap K V) h3 (const u64 2) (const u64 8)
            ks vs (const u32 0))
          k1 (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains K V)
          (call (inst snap K V) h3 (const u64 2) (const u64 8)
            ks vs (const u32 0))
          km (fnref (inst hash_any K)) (fnref (inst eq_any K)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or K V)
          (call (inst snap K V) h3 (const u64 2) (const u64 8)
            ks vs (const u32 0))
          k2 fb (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or K V)
          (call (inst snap K V) h3 (const u64 2) (const u64 8)
            ks vs (const u32 0))
          km fb (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (call (inst len K V)
        (call (inst snap K V) h3 (const u64 2) (const u64 8)
          ks vs (const u32 0))))
    (call println_u64
      (call (inst capacity K V)
        (call (inst snap K V) h3 (const u64 2) (const u64 8)
          ks vs (const u32 0))))
    (call (inst free K V) m3)
    (println "pair ok")
    (return (const unit)))

  (fn eq_false_u64
    (params (a u64) (b u64)) (ret bool) (effects)
    (drop a)
    (drop b)
    (return (const bool false)))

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
'''

STATIC_EMPTY = r'''  (fn check_empty
    (params) (ret unit) (effects io alloc abort)
    (println "empty")
    (let m0 (call (inst new u64 u32)))
    (let h (get m0 buf))
    (let ks (cast wrap u32 (const u64 8)))
    (let vs (cast wrap u32 (const u64 4)))
    (call assert_eq_u64 (call (inst len_h u64 u32) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h) (const u64 8))
    (call assert_false
      (call (inst contains_h u64 u32) h (const u64 5)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h (const u64 5) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (call assert_false
      (call (inst contains u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0))
        (const u64 5) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u64 u32)
          (call (inst snap u64 u32) h (const u64 0) (const u64 8)
            ks vs (const u32 0))
          (const u64 5) (const u32 88)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 88))
    (call assert_eq_u64
      (call (inst len u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 8))
    (call (inst check_slot_tail u64 u32) h (const u64 8))
    (call println_u64 (call (inst len_h u64 u32) h))
    (call println_u64 (call (inst capacity_h u64 u32) h))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h (const u64 5)
          (fnref hash_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h (const u64 5) (const u32 77)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (select
        (call (inst contains u64 u32)
          (call (inst snap u64 u32) h (const u64 0) (const u64 8)
            ks vs (const u32 0))
          (const u64 5) (fnref hash_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or u64 u32)
          (call (inst snap u64 u32) h (const u64 0) (const u64 8)
            ks vs (const u32 0))
          (const u64 5) (const u32 88)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (call (inst len u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0))))
    (call println_u64
      (call (inst capacity u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0))))
    (call (inst free u64 u32) m0)
    (println "empty ok")
    (return (const unit)))
'''


def build_collision_src():
    lines = ['  (fn check_collision',
             '    (params) (ret unit) (effects io alloc abort)',
             '    (println "collision")',
             '    (let m0 (call (inst new u64 u32)))']
    pairs = [(10, 100), (20, 200), (30, 300), (40, 400), (50, 500),
             (60, 600)]
    for i, (k, v) in enumerate(pairs, 1):
        lines.append(f'''    (let r{i} (call (inst put u64 u32) m{i - 1}
      (const u64 {k}) (const u32 {v})
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok{i} (get r{i} ok))
    (let had{i} (get r{i} had))
    (let old{i} (get r{i} old))
    (let m{i} (get r{i} map))
    (drop r{i})
    (call assert_true ok{i})
    (call assert_false had{i})
    (call assert_eq_u64 (cast wrap u64 old{i}) (const u64 0))
    (drop old{i})''')
    lines.append('''    (let h6 (get m6 buf))
    (call assert_eq_u64 (get m6 len) (const u64 6))
    (call assert_eq_u64 (call (inst len_h u64 u32) h6) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h6) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le h6 (const u64 24) (const u64 0)) (const u64 0))
    (let r7 (call (inst put u64 u32) m6
      (const u64 70) (const u32 700)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok7 (get r7 ok))
    (let had7 (get r7 had))
    (let old7 (get r7 old))
    (let m7 (get r7 map))
    (drop r7)
    (let h7 (get m7 buf))
    (let grew7 (ne h7 h6))
    (call assert_true ok7)
    (call assert_false had7)
    (call assert_eq_u64 (cast wrap u64 old7) (const u64 0))
    (call assert_true grew7)
    (call assert_eq_u64 (call (inst len_h u64 u32) h7) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h7) (const u64 16))
    (call assert_eq_u64 (get m7 len) (const u64 7))
    (call assert_eq_u64 (get m7 cap) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le h7 (const u64 16) (const u64 0)) (const u64 7))
    (call assert_eq_u64
      (bytes.load_u64_le h7 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len h7) (const u64 576))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h7 (const u64 70) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 700))
    (println "full")
    (call println_u64 (select ok7 (const u64 1) (const u64 0)))
    (call println_u64 (select had7 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old7))
    (drop old7)
    (call println_u64 (call (inst len_h u64 u32) h7))
    (call println_u64 (call (inst capacity_h u64 u32) h7))
    (call println_u64 (select grew7 (const u64 1) (const u64 0)))
    (let r8 (call (inst put u64 u32) m7
      (const u64 30) (const u32 333)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok8 (get r8 ok))
    (let had8 (get r8 had))
    (let old8 (get r8 old))
    (let m8 (get r8 map))
    (drop r8)
    (let h8 (get m8 buf))
    (call assert_true ok8)
    (call assert_true had8)
    (call assert_eq_u64 (cast wrap u64 old8) (const u64 300))
    (call assert_eq_u64 (call (inst len_h u64 u32) h8) (const u64 7))
    (call assert_eq_u64 (get m8 len) (const u64 7))
    (call assert_eq_u64 (get m8 cap) (const u64 16))
    (println "over")
    (call println_u64 (select ok8 (const u64 1) (const u64 0)))
    (call println_u64 (select had8 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old8))
    (drop old8)
    (call println_u64 (call (inst len_h u64 u32) h8))
    (println "chain")''')
    for k, v in [(10, 100), (20, 200), (30, 333), (40, 400), (50, 500),
                 (60, 600)]:
        lines.append(f'''    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h8 (const u64 {k})
          (const u32 999) (fnref hash_zero_u64) (fnref eq_u64))))''')
    lines.append('''    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h8 (const u64 99)
          (const u32 999) (fnref hash_zero_u64) (fnref eq_u64))))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h8 (const u64 99)
          (fnref hash_zero_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call (inst check_slot_tail u64 u32) h8 (const u64 16))
    (call (inst free u64 u32) m8)
    (println "lowbit")
    (let lm0 (call (inst new u64 u32)))''')
    lpairs = [(1, 11), (2, 22), (3, 33), (4, 44), (5, 55)]
    for i, (k, v) in enumerate(lpairs, 1):
        lines.append(f'''    (let lr{i} (call (inst put u64 u32) lm{i - 1}
      (const u64 {k}) (const u32 {v})
      (fnref hash_lowbit_u64) (fnref eq_u64)))
    (let lok{i} (get lr{i} ok))
    (let lhad{i} (get lr{i} had))
    (let lold{i} (get lr{i} old))
    (let lm{i} (get lr{i} map))
    (drop lr{i})
    (call assert_true lok{i})
    (call assert_false lhad{i})
    (call assert_eq_u64 (cast wrap u64 lold{i}) (const u64 0))
    (drop lold{i})''')
    lines.append('''    (let lh5 (get lm5 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) lh5) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) lh5) (const u64 8))''')
    for k, v in lpairs:
        lines.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lh5 (const u64 {k})
          (const u32 66) (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 {v}))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lh5 (const u64 {k})
          (const u32 66) (fnref hash_lowbit_u64) (fnref eq_u64))))''')
    lines.append('''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lh5 (const u64 6)
          (const u32 66) (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 66))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lh5 (const u64 6)
          (const u32 66) (fnref hash_lowbit_u64) (fnref eq_u64))))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) lh5 (const u64 6)
          (fnref hash_lowbit_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call (inst free u64 u32) lm5)
    (println "collision ok")
    (return (const unit)))
''')
    return "\n".join(lines)


STATIC_COLLISION = build_collision_src()

STATIC_STATES = r'''  (fn check_states
    (params) (ret unit) (effects io alloc abort)
    (println "states")
    (let m0 (call (inst new u64 u32)))
    (let r1 (call (inst put u64 u32) m0
      (const u64 5) (const u32 55)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok1 (get r1 ok))
    (let had1 (get r1 had))
    (let old1 (get r1 old))
    (let m1 (get r1 map))
    (drop r1)
    (call assert_true ok1)
    (call assert_false had1)
    (call assert_eq_u64 (cast wrap u64 old1) (const u64 0))
    (drop old1)
    (let h1 (get m1 buf))
    (let off0 (call slot_off (const u64 0)))
    (call assert_eq_u64
      (bytes.load_u32_le h1 off0 (const u64 0)) (const u64 1))
    (let s7 (bytes.store_u32_le h1 off0 (const u32 7)))
    (drop s7)
    (call assert_false
      (call (inst contains_h u64 u32) h1 (const u64 5)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (let r2 (call (inst put u64 u32) m1
      (const u64 5) (const u32 66)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok2 (get r2 ok))
    (let had2 (get r2 had))
    (let old2 (get r2 old))
    (let m2 (get r2 map))
    (drop r2)
    (call assert_true ok2)
    (call assert_false had2)
    (call assert_eq_u64 (cast wrap u64 old2) (const u64 0))
    (drop old2)
    (let h2 (get m2 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) h2) (const u64 2))
    (call assert_eq_u64 (get m2 len) (const u64 2))
    (call assert_eq_u64
      (bytes.load_u32_le h2 off0 (const u64 0)) (const u64 7))
    (call assert_eq_u64
      (bytes.load_u32_le h2 (call slot_off (const u64 1)) (const u64 0))
      (const u64 1))
    (call assert_true
      (call (inst contains_h u64 u32) h2 (const u64 5)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h2 (const u64 5) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 66))
    (println "unknown")
    (call println_u64 (call (inst len_h u64 u32) h2))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h2 (const u64 5)
          (fnref hash_zero_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h2 (const u64 5) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call (inst free u64 u32) m2)
    (let m3 (call (inst new u64 u32)))
    (let r4 (call (inst put u64 u32) m3
      (const u64 5) (const u32 55)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok4 (get r4 ok))
    (let had4 (get r4 had))
    (let old4 (get r4 old))
    (let m4 (get r4 map))
    (drop r4)
    (call assert_true ok4)
    (call assert_false had4)
    (call assert_eq_u64 (cast wrap u64 old4) (const u64 0))
    (drop old4)
    (let h4 (get m4 buf))
    (let ts (bytes.store_u32_le h4 off0 (const u32 2)))
    (let tb (bytes.store_u64_le h4 (const u64 24) (const u64 1)))
    (let tl (bytes.store_u64_le h4 (const u64 16) (const u64 0)))
    (call assert_true ts)
    (call assert_true tb)
    (call assert_true tl)
    (call assert_true (call valid_header h4))
    (call assert_eq_u64 (call (inst len_h u64 u32) h4) (const u64 0))
    (drop m4)
    (let m4s (call (inst snap u64 u32) h4
      (const u64 0) (const u64 8) (const u32 8) (const u32 4)
      (const u32 0)))
    (let r5 (call (inst put u64 u32) m4s
      (const u64 9) (const u32 99)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok5 (get r5 ok))
    (let had5 (get r5 had))
    (let old5 (get r5 old))
    (let m5 (get r5 map))
    (drop r5)
    (call assert_true ok5)
    (call assert_false had5)
    (call assert_eq_u64 (cast wrap u64 old5) (const u64 0))
    (drop old5)
    (let h5 (get m5 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) h5) (const u64 1))
    (call assert_eq_u64
      (bytes.load_u64_le h5 (const u64 16) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (bytes.load_u64_le h5 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le h5 off0 (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_key u64) h5 (add off0 (const u64 8))))
      (const u64 9))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst load_val u32) h5 (add off0 (const u64 16))))
      (const u64 99))
    (call assert_true
      (call (inst contains_h u64 u32) h5 (const u64 9)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_false
      (call (inst contains_h u64 u32) h5 (const u64 5)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h5 (const u64 9) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 99))
    (println "tomb")
    (call println_u64 (call (inst len_h u64 u32) h5))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h5 (const u64 9)
          (fnref hash_zero_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h5 (const u64 5)
          (fnref hash_zero_u64) (fnref eq_u64))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h5 (const u64 9) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call println_u64
      (bytes.load_u64_le h5 (const u64 24) (const u64 0)))
    (call (inst free u64 u32) m5)
    (let m6 (call (inst new u64 u32)))
    (let h6 (get m6 buf))
    (let i (const u64 0))
    (while (lt i (const u64 8)) (do
      (let off (call slot_off i))
      (let sk (bytes.store_u64_le h6 (add off (const u64 8))
                (add i (const u64 1))))
      (let sv (bytes.store_u32_le h6 (add off (const u64 16))
                (cast wrap u32 (add i (const u64 100)))))
      (let ss (bytes.store_u32_le h6 off (const u32 1)))
      (if (not (and sk (and sv ss))) (do (abort)) (do))
      (set i (add i (const u64 1)))))
    (let hl (bytes.store_u64_le h6 (const u64 16) (const u64 8)))
    (call assert_true hl)
    (call assert_true (call valid_header h6))
    (call assert_true (call (inst valid u64 u32) h6))
    (call assert_eq_u64 (call (inst len_h u64 u32) h6) (const u64 8))
    (drop m6)
    (let m6s (call (inst snap u64 u32) h6
      (const u64 8) (const u64 8) (const u32 8) (const u32 4)
      (const u32 0)))
    (let r7 (call (inst put u64 u32) m6s
      (const u64 9) (const u32 99)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok7 (get r7 ok))
    (let had7 (get r7 had))
    (let old7 (get r7 old))
    (let m7 (get r7 map))
    (drop r7)
    (let h7 (get m7 buf))
    (let grew7 (ne h7 h6))
    (call assert_true ok7)
    (call assert_false had7)
    (call assert_eq_u64 (cast wrap u64 old7) (const u64 0))
    (call assert_true grew7)
    (call assert_eq_u64 (call (inst len_h u64 u32) h7) (const u64 9))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h7) (const u64 16))
    (call assert_eq_u64 (get m7 len) (const u64 9))
    (call assert_eq_u64 (get m7 cap) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le h7 (const u64 16) (const u64 0)) (const u64 9))
    (call assert_eq_u64
      (bytes.load_u64_le h7 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len h7) (const u64 576))
    (println "full")
    (call println_u64 (select ok7 (const u64 1) (const u64 0)))
    (call println_u64 (select had7 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old7))
    (call println_u64 (call (inst len_h u64 u32) h7))
    (call println_u64 (call (inst capacity_h u64 u32) h7))
    (call println_u64 (select grew7 (const u64 1) (const u64 0)))
    (drop old7)
    (call (inst free u64 u32) m7)
    (println "states ok")
    (return (const unit)))

  (fn small_buf
    (params (n u64)) (ret i64) (effects alloc)
    (let h (bytes.new n))
    (if (le h (const i64 0)) (do (return h)) (do))
    (if (not (bytes.set_len h n))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (return h))

  (fn forge
    (params (blen u64) (mg u64) (cap u64) (cnt u64) (tombs u64)
      (ks u64) (vs u64) (flags u64) (pad u64) (r0 u64) (r1 u64))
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
    (let s5 (bytes.store_u32_le h (const u64 32) (cast wrap u32 ks)))
    (let s6 (bytes.store_u32_le h (const u64 36) (cast wrap u32 vs)))
    (let s7 (bytes.store_u32_le h (const u64 40) (cast wrap u32 flags)))
    (let s8 (bytes.store_u32_le h (const u64 44) (cast wrap u32 pad)))
    (let s9 (bytes.store_u64_le h (const u64 48) r0))
    (let sa (bytes.store_u64_le h (const u64 56) r1))
    (if (not (and (and (and s1 s2) (and s3 s4))
                  (and (and (and s5 s6) (and s7 s8)) (and s9 sa))))
      (do (bytes.free h) (return (const i64 0)))
      (do))
    (return h))

  (fn check_bad_handle
    (params (label string) (h i64)) (ret unit) (effects io alloc abort)
    (println label)
    (let ks (cast wrap u32 (const u64 8)))
    (let vs (cast wrap u32 (const u64 4)))
    (call assert_eq_u64 (call (inst len_h u64 u32) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) h (const u64 1)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (call assert_eq_u64
      (call (inst len u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_false
      (call (inst contains u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0))
        (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u64 u32)
          (call (inst snap u64 u32) h (const u64 0) (const u64 8)
            ks vs (const u32 0))
          (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (let r (call (inst put u64 u32)
      (call (inst snap u64 u32) h (const u64 0) (const u64 8)
        ks vs (const u32 0))
      (const u64 1) (const u32 5) (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get r ok))
    (call assert_false (get r had))
    (call assert_eq_u64 (cast wrap u64 (get r old)) (const u64 0))
    (let rm (get r map))
    (drop r)
    (call assert_eq_i64 (get rm buf) h)
    (call assert_eq_u64 (get rm len) (const u64 0))
    (call assert_eq_u64 (get rm cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rm kstride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rm vstride)) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get rm flags)) (const u64 0))
    (call (inst free u64 u32) rm)
    (println "ok")
    (return (const unit)))

  (fn check_bad_buf
    (params (label string) (h i64) (blen u64))
    (ret unit) (effects io alloc abort)
    (println label)
    (let ks (cast wrap u32 (const u64 8)))
    (let vs (cast wrap u32 (const u64 4)))
    (let before (call snapshot_bytes h blen))
    (call assert_eq_u64 (call (inst len_h u64 u32) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) h (const u64 1)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (call assert_eq_u64
      (call (inst len u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0)))
      (const u64 0))
    (call assert_false
      (call (inst contains u64 u32)
        (call (inst snap u64 u32) h (const u64 0) (const u64 8)
          ks vs (const u32 0))
        (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u64 u32)
          (call (inst snap u64 u32) h (const u64 0) (const u64 8)
            ks vs (const u32 0))
          (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (let r (call (inst put u64 u32)
      (call (inst snap u64 u32) h (const u64 0) (const u64 8)
        ks vs (const u32 0))
      (const u64 1) (const u32 5) (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get r ok))
    (call assert_false (get r had))
    (call assert_eq_u64 (cast wrap u64 (get r old)) (const u64 0))
    (let rm (get r map))
    (drop r)
    (call assert_eq_i64 (get rm buf) h)
    (call assert_eq_u64 (get rm len) (const u64 0))
    (call assert_eq_u64 (get rm cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rm kstride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rm vstride)) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get rm flags)) (const u64 0))
    (call (inst free u64 u32) rm)
    (let after1 (call snapshot_bytes h blen))
    (call assert_true
      (call same_bytes before after1 (const u64 0) blen))
    (bytes.free after1)
    (bytes.free before)
    (bytes.free h)
    (println "ok")
    (return (const unit)))
'''


def _const_u64(val):
    return f"(const u64 {val})"


def _magic_expr(kind):
    if kind == "magic":
        return "(call magic)"
    if kind == "magic_plus1":
        return "(add (call magic) (const u64 1))"
    return f"(const u64 {kind})"


def build_invalid_src():
    lines = ['''  (fn check_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid")
    (call check_bad_handle "h0" (const i64 0))
    (call check_bad_handle "hneg1" (const i64 -1))
    (call check_bad_handle "hneg100" (const i64 -100))
    (let sb10 (call small_buf (const u64 10)))
    (call assert_false (call valid_header sb10))
    (call check_bad_buf "trunc10" sb10 (const u64 10))
    (let sb63 (call small_buf (const u64 63)))
    (call assert_false (call valid_header sb63))
    (call check_bad_buf "trunc63" sb63 (const u64 63))''']
    # (label, blen, mg, cap, cnt, tombs, ks, vs, flags, pad, r0, r1, valid_header)
    base = dict(blen=320, mg="magic", cap=8, cnt=0, tombs=0, ks=8, vs=4,
                flags=0, pad=0, r0=0, r1=0, vh=False)
    cases = []

    def add(label, **kw):
        c = dict(base)
        c.update(kw)
        c["label"] = label
        cases.append(c)

    add("len319", blen=319)
    add("len321", blen=321)
    add("len64", blen=64)
    add("magic0", mg=0)
    add("magic_plus1", mg="magic_plus1")
    add("cap0", cap=0)
    add("cap4", cap=4)
    add("cap3", cap=3)
    add("cap5", cap=5)
    add("cap7", cap=7)
    add("cap12", cap=12)
    add("cap1048577", cap=1048577)
    add("cap2097152", cap=2097152)
    add("len9", cnt=9)
    add("tombs9", tombs=9)
    add("sum9", cnt=5, tombs=4)
    add("ks0", ks=0)
    add("ks2", ks=2)
    add("ks16", ks=16)
    add("vs0", vs=0)
    add("vs2", vs=2)
    add("vs16", vs=16)
    add("flags1", flags=1)
    add("pad1", pad=1)
    add("res0", r0=1)
    add("res1", r1=1)
    add("ks4_vs4", ks=4, vs=4, vh=True)
    add("ks8_vs8", ks=8, vs=8, vh=True)
    add("ks1_vs4", ks=1, vs=4, vh=True)
    add("ks8_vs1", ks=8, vs=1, vh=True)
    for idx, c in enumerate(cases):
        var = f"fg{idx}"
        lines.append(f'''    (let {var} (call forge {_const_u64(c['blen'])}
      {_magic_expr(c['mg'])} {_const_u64(c['cap'])}
      {_const_u64(c['cnt'])} {_const_u64(c['tombs'])}
      {_const_u64(c['ks'])} {_const_u64(c['vs'])}
      {_const_u64(c['flags'])} {_const_u64(c['pad'])}
      {_const_u64(c['r0'])} {_const_u64(c['r1'])}))
    (call assert_{'true' if c['vh'] else 'false'}
      (call valid_header {var}))''')
        if c["vh"]:
            lines.append(f'''    (call assert_false
      (call (inst valid u64 u32) {var}))''')
        lines.append(
            f'    (call check_bad_buf "{c["label"]}" {var} '
            f'{_const_u64(c["blen"])})')
    lines.append('''    (println "invalid ok")
    (return (const unit)))
''')
    return "\n".join(lines)


STATIC_INVALID = build_invalid_src()


def build_mismatch_src():
    lines = ['''  (fn check_mismatch
    (params) (ret unit) (effects io alloc abort)
    (println "mismatch")
    (let m0 (call (inst new u64 u32)))
    (let r1 (call (inst put u64 u32) m0
      (const u64 1) (const u32 5)
      (fnref hash_u64) (fnref eq_u64)))
    (let ok1 (get r1 ok))
    (let had1 (get r1 had))
    (let old1 (get r1 old))
    (let m1 (get r1 map))
    (drop r1)
    (call assert_true ok1)
    (call assert_false had1)
    (call assert_eq_u64 (cast wrap u64 old1) (const u64 0))
    (drop old1)
    (let h1 (get m1 buf))
    (call assert_true (call valid_header h1))
    (call assert_true (call (inst valid u64 u32) h1))
    (call assert_eq_u64 (call (inst len_h u64 u32) h1) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h1) (const u64 8))
    (call assert_true
      (call (inst contains_h u64 u32) h1 (const u64 1)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h1 (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 5))
    (let before (call snapshot_bytes h1 (const u64 320)))''']
    configs = [
        ("mlen", 0, 8, 8, 4, 0),
        ("mcap", 1, 16, 8, 4, 0),
        ("mks", 1, 8, 4, 4, 0),
        ("mvs", 1, 8, 8, 8, 0),
        ("mflags", 1, 8, 8, 4, 1),
    ]
    for idx, (label, n, c, ksv, vsv, fl) in enumerate(configs):
        var = f"ms{idx}"
        snap = (f"(call (inst snap u64 u32) h1 "
                f"(const u64 {n}) (const u64 {c}) "
                f"(const u32 {ksv}) (const u32 {vsv}) "
                f"(const u32 {fl}))")
        lines.append(f'''    (call assert_eq_u64
      (call (inst len u64 u32) {snap})
      (const u64 1))
    (call assert_eq_u64
      (call (inst capacity u64 u32) {snap})
      (const u64 8))
    (call assert_false
      (call (inst contains u64 u32) {snap}
        (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u64 u32) {snap}
          (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (let {var} (call (inst put u64 u32) {snap}
      (const u64 2) (const u32 9)
      (fnref hash_u64) (fnref eq_u64)))
    (call assert_false (get {var} ok))
    (call assert_false (get {var} had))
    (call assert_eq_u64 (cast wrap u64 (get {var} old)) (const u64 0))
    (let {var}m (get {var} map))
    (drop {var})
    (call assert_eq_i64 (get {var}m buf) h1)
    (call assert_eq_u64 (get {var}m len) (const u64 {n}))
    (call assert_eq_u64 (get {var}m cap) (const u64 {c}))
    (call assert_eq_u64 (cast wrap u64 (get {var}m kstride))
      (const u64 {ksv}))
    (call assert_eq_u64 (cast wrap u64 (get {var}m vstride))
      (const u64 {vsv}))
    (call assert_eq_u64 (cast wrap u64 (get {var}m flags))
      (const u64 {fl}))
    (drop {var}m)''')
    lines.append('''    (let afterm (call snapshot_bytes h1 (const u64 320)))
    (call assert_true
      (call same_bytes before afterm (const u64 0) (const u64 320)))
    (bytes.free before)
    (bytes.free afterm)
    (call (inst free u64 u32) m1)
    (println "mismatch ok")
    (return (const unit)))''')
    return "\n".join(lines)


STATIC_MISMATCH = build_mismatch_src()

STATIC_U16 = r'''  (fn check_u16
    (params) (ret unit) (effects io alloc abort)
    (println "u16")
    (let a (call (inst new u16 u32)))
    (call assert_eq_i64 (get a buf) (const i64 0))
    (call assert_eq_u64 (get a len) (const u64 0))
    (call assert_eq_u64 (get a cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get a kstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get a vstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get a flags)) (const u64 0))
    (call (inst free u16 u32) a)
    (let b (call (inst new u32 u16)))
    (call assert_eq_i64 (get b buf) (const i64 0))
    (call assert_eq_u64 (get b len) (const u64 0))
    (call assert_eq_u64 (get b cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get b kstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get b vstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get b flags)) (const u64 0))
    (call (inst free u32 u16) b)
    (let c (call (inst new u16 u16)))
    (call assert_eq_i64 (get c buf) (const i64 0))
    (call assert_eq_u64 (get c len) (const u64 0))
    (call assert_eq_u64 (get c cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get c kstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get c vstride)) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 (get c flags)) (const u64 0))
    (call (inst free u16 u16) c)
    (let m0 (call (inst new u64 u32)))
    (let r1 (call (inst put u64 u32) m0
      (const u64 1) (const u32 5)
      (fnref hash_u64) (fnref eq_u64)))
    (let ok1 (get r1 ok))
    (let had1 (get r1 had))
    (let old1 (get r1 old))
    (let m1 (get r1 map))
    (drop r1)
    (call assert_true ok1)
    (call assert_false had1)
    (call assert_eq_u64 (cast wrap u64 old1) (const u64 0))
    (drop old1)
    (let h1 (get m1 buf))
    (let before (call snapshot_bytes h1 (const u64 320)))
    (call assert_eq_u64 (call (inst len_h u16 u32) h1) (const u64 0))
    (call assert_eq_u64
      (call (inst capacity_h u16 u32) h1) (const u64 0))
    (call assert_false
      (call (inst contains_h u16 u32) h1 (const u16 1)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u16 u32) h1 (const u16 1) (const u32 9)
          (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
      (const u64 9))
    (let r2 (call (inst put u16 u32)
      (call (inst snap u16 u32) h1 (const u64 1) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0))
      (const u16 1) (const u32 5)
      (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_false (get r2 ok))
    (call assert_false (get r2 had))
    (call assert_eq_u64 (cast wrap u64 (get r2 old)) (const u64 0))
    (let r2m (get r2 map))
    (drop r2)
    (call assert_eq_i64 (get r2m buf) h1)
    (call assert_eq_u64 (get r2m len) (const u64 1))
    (call assert_eq_u64 (get r2m cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get r2m kstride)) (const u64 2))
    (call assert_eq_u64 (cast wrap u64 (get r2m vstride)) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get r2m flags)) (const u64 0))
    (drop r2m)
    (call (inst free u16 u32)
      (call (inst snap u16 u32) h1 (const u64 1) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0)))
    (call assert_true (call valid_header h1))
    (let afteru (call snapshot_bytes h1 (const u64 320)))
    (call assert_true
      (call same_bytes before afteru (const u64 0) (const u64 320)))
    (bytes.free before)
    (bytes.free afteru)
    (call (inst free u64 u32) m1)
    (println "u16 ok")
    (return (const unit)))
'''


def _fref(name):
    return name if name.startswith('(') else f'(fnref {name})'


def _put_u64u32(tag, m_in, m_out, key, val, ok=True, had=False, old=0,
                href='hash_u64', eref='eq_u64'):
    hrf = _fref(href)
    erf = _fref(eref)
    return f'''    (let {tag}r (call (inst put u64 u32) {m_in}
      (const u64 {key}) (const u32 {val}) {hrf} {erf}))
    (let {tag}ok (get {tag}r ok))
    (let {tag}had (get {tag}r had))
    (let {tag}old (get {tag}r old))
    (let {m_out} (get {tag}r map))
    (drop {tag}r)
    (call assert_{'true' if ok else 'false'} {tag}ok)
    (call assert_{'true' if had else 'false'} {tag}had)
    (call assert_eq_u64 (cast wrap u64 {tag}old) (const u64 {old}))
    (drop {tag}old)
'''


def _remove_u64u32(tag, m_in, m_out, key, ok=True, had=False, old=0,
                   href='hash_u64', eref='eq_u64'):
    hrf = _fref(href)
    erf = _fref(eref)
    return f'''    (let {tag}r (call (inst remove u64 u32) {m_in}
      (const u64 {key}) {hrf} {erf}))
    (let {tag}ok (get {tag}r ok))
    (let {tag}had (get {tag}r had))
    (let {tag}old (get {tag}r old))
    (let {m_out} (get {tag}r map))
    (drop {tag}r)
    (call assert_{'true' if ok else 'false'} {tag}ok)
    (call assert_{'true' if had else 'false'} {tag}had)
    (call assert_eq_u64 (cast wrap u64 {tag}old) (const u64 {old}))
    (drop {tag}old)
'''


def build_stage_b_source():
    lines = []

    # ------------------------------------------------------------------
    # check_b_remove_clear
    # ------------------------------------------------------------------
    b = []
    b.append('''  (fn check_b_remove_clear
    (params) (ret (GMap u64 u32)) (effects io alloc abort)
    (println "b_remove_clear")
    (let bm0 (call (inst new u64 u32)))''')
    prev = 'bm0'
    for i, (k, v) in enumerate([(10, 100), (20, 200), (30, 300),
                                (40, 400), (50, 500)], 1):
        nxt = f'bm{i}'
        b.append(_put_u64u32(f'bi{i}', prev, nxt, k, v,
                             href='hash_zero_u64', eref='eq_u64'))
        prev = nxt
    b.append('''    (let bh5 (get bm5 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bh5) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bh5) (const u64 8))''')
    b.append(_remove_u64u32('br1', 'bm5', 'bm6', 20, True, True, 200,
                            href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bh6 (get bm6 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bh6) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bh6) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bh6 (const u64 16) (const u64 0)) (const u64 4))
    (call assert_eq_u64
      (bytes.load_u64_le bh6 (const u64 24) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (call count_state bh6 (const u64 8) (const u64 2)) (const u64 1))
    (call assert_false
      (call (inst contains_h u64 u32) bh6 (const u64 20)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) bh6 (const u64 20) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 999))''')
    for k, v in [(10, 100), (30, 300), (40, 400), (50, 500)]:
        b.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) bh6 (const u64 {k}) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 {v}))''')
    b.append('''    (println "b_removed")
    (call println_u64 (select br1ok (const u64 1) (const u64 0)))
    (call println_u64 (select br1had (const u64 1) (const u64 0)))
    (call println_u64 (const u64 200))
    (call println_u64 (call (inst len_h u64 u32) bh6))
    (call println_u64 (call (inst capacity_h u64 u32) bh6))
    (call println_u64
      (bytes.load_u64_le bh6 (const u64 24) (const u64 0)))''')
    b.append(_remove_u64u32('br2', 'bm6', 'bm7', 20, True, False, 0,
                            href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bh7 (get bm7 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bh7) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bh7) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bh7 (const u64 24) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (call count_state bh7 (const u64 8) (const u64 2)) (const u64 1))''')
    b.append(_remove_u64u32('br3', 'bm7', 'bm8', 99, True, False, 0,
                            href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bh8 (get bm8 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bh8) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bh8) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bh8 (const u64 24) (const u64 0)) (const u64 1))
    (println "b_remiss")
    (call println_u64 (select br3ok (const u64 1) (const u64 0)))
    (call println_u64 (select br3had (const u64 1) (const u64 0)))
    (call println_u64 (const u64 0))
    (call println_u64 (call (inst len_h u64 u32) bh8))
    (call println_u64 (call (inst capacity_h u64 u32) bh8))
    (call println_u64
      (bytes.load_u64_le bh8 (const u64 24) (const u64 0)))''')
    b.append(_put_u64u32('bi6', 'bm8', 'bm9', 20, 222, True, False, 0,
                         href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bh9 (get bm9 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bh9) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bh9) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bh9 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (call count_state bh9 (const u64 8) (const u64 2)) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) bh9 (const u64 20) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 222))
    (println "b_reinsert")
    (call println_u64 (select bi6ok (const u64 1) (const u64 0)))
    (call println_u64 (select bi6had (const u64 1) (const u64 0)))
    (call println_u64 (const u64 0))
    (call println_u64 (call (inst len_h u64 u32) bh9))
    (call println_u64 (call (inst capacity_h u64 u32) bh9))
    (call println_u64
      (bytes.load_u64_le bh9 (const u64 24) (const u64 0)))''')
    b.append('''    (let lbl0 (call (inst new u64 u32)))''')
    prev = 'lbl0'
    for i, (k, v) in enumerate([(1, 11), (2, 22), (3, 33), (4, 44),
                                (5, 55)], 1):
        nxt = f'lbl{i}'
        b.append(_put_u64u32(f'lbi{i}', prev, nxt, k, v,
                             href='hash_lowbit_u64', eref='eq_u64'))
        prev = nxt
    b.append(_remove_u64u32('lbr1', 'lbl5', 'lbl6', 2, True, True, 22,
                            href='hash_lowbit_u64', eref='eq_u64'))
    b.append('''    (let lblh6 (get lbl6 buf))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh6 (const u64 4) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 44))
    (call assert_false
      (call (inst contains_h u64 u32) lblh6 (const u64 2)
        (fnref hash_lowbit_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh6 (const u64 3) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 33))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh6 (const u64 5) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 55))''')
    b.append(_remove_u64u32('lbr2', 'lbl6', 'lbl7', 1, True, True, 11,
                            href='hash_lowbit_u64', eref='eq_u64'))
    b.append('''    (let lblh7 (get lbl7 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) lblh7) (const u64 3))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) lblh7) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le lblh7 (const u64 24) (const u64 0)) (const u64 2))
    (call assert_false
      (call (inst contains_h u64 u32) lblh7 (const u64 1)
        (fnref hash_lowbit_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh7 (const u64 4) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 44))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh7 (const u64 3) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 33))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh7 (const u64 5) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64)))
      (const u64 55))
    (println "b_lowbit")
    (call println_u64 (call (inst len_h u64 u32) lblh7))
    (call println_u64 (call (inst capacity_h u64 u32) lblh7))
    (call println_u64
      (bytes.load_u64_le lblh7 (const u64 24) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh7 (const u64 4) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) lblh7 (const u64 3) (const u32 99)
          (fnref hash_lowbit_u64) (fnref eq_u64))))
    (call (inst free u64 u32) lbl7)''')
    b.append(_remove_u64u32('br4', 'bm9', 'bm10', 30, True, True, 300,
                            href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bh10 (get bm10 buf))
    (call assert_eq_u64
      (bytes.load_u64_le bh10 (const u64 24) (const u64 0)) (const u64 1))
    (let bmc (call (inst clear u64 u32) bm10))
    (let bhc (get bmc buf))
    (call assert_eq_i64 bhc bh10)
    (call assert_eq_u64 (get bmc len) (const u64 0))
    (call assert_eq_u64 (get bmc cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmc kstride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmc vstride)) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get bmc flags)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 0) (const u64 0)) (call magic))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 8) (const u64 0)) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 16) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le bhc (const u64 32) (const u64 0)) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u32_le bhc (const u64 36) (const u64 0)) (const u64 4))
    (call assert_eq_u64
      (bytes.load_u32_le bhc (const u64 40) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u32_le bhc (const u64 44) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 48) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le bhc (const u64 56) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call count_state bhc (const u64 8) (const u64 0))
      (const u64 8))
    (call check_zero_range bhc (const u64 64) (const u64 320))
    (call assert_eq_u64 (bytes.len bhc) (const u64 320))
    (println "b_clear")
    (call println_u64 (call (inst len_h u64 u32) bhc))
    (call println_u64 (call (inst capacity_h u64 u32) bhc))
    (call println_u64
      (bytes.load_u64_le bhc (const u64 24) (const u64 0)))
    (call println_u64 (bytes.len bhc))''')
    b.append(_put_u64u32('bi7', 'bmc', 'bmr1', 7, 77, True, False, 0,
                         href='hash_zero_u64', eref='eq_u64'))
    b.append(_remove_u64u32('br5', 'bmr1', 'bmr2', 7, True, True, 77,
                            href='hash_zero_u64', eref='eq_u64'))
    b.append(_put_u64u32('bi8', 'bmr2', 'bmr3', 8, 88, True, False, 0,
                         href='hash_zero_u64', eref='eq_u64'))
    b.append('''    (let bmrc (call (inst clear u64 u32) bmr3))
    (let bmrc4 (call (inst put u64 u32) bmrc
      (const u64 9) (const u32 99)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let bmrcok (get bmrc4 ok))
    (let bmrchad (get bmrc4 had))
    (let bmr4mold (get bmrc4 old))
    (let bmr4m (get bmrc4 map))
    (drop bmrc4)
    (call assert_true bmrcok)
    (call assert_false bmrchad)
    (call assert_eq_u64 (cast wrap u64 bmr4mold) (const u64 0))
    (drop bmr4mold)
    (let bmr4h (get bmr4m buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) bmr4h) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) bmr4h)
      (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le bmr4h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) bmr4h (const u64 7)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_false
      (call (inst contains_h u64 u32) bmr4h (const u64 8)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) bmr4h (const u64 9) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 99))
    (println "b_reuse")
    (call println_u64 (call (inst len_h u64 u32) bmr4h))
    (call println_u64 (call (inst capacity_h u64 u32) bmr4h))
    (call println_u64
      (bytes.load_u64_le bmr4h (const u64 24) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) bmr4h (const u64 9) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64))))''')
    b.append('''    (let bmr4h2 (get bmr4m buf))
    (let bmsn1 (call snapshot_bytes bmr4h2 (const u64 320)))
    (let bmisr (call (inst remove u64 u32)
      (call (inst snap u64 u32) bmr4h2 (const u64 2) (const u64 8)
        (const u32 8) (const u32 4) (const u32 0))
      (const u64 9) (fnref hash_zero_u64) (fnref eq_u64)))
    (let bmisrok (get bmisr ok))
    (let bmisrhad (get bmisr had))
    (let bmisrold (get bmisr old))
    (let bmismap (get bmisr map))
    (drop bmisr)
    (call assert_false bmisrok)
    (call assert_false bmisrhad)
    (call assert_eq_u64 (cast wrap u64 bmisrold) (const u64 0))
    (drop bmisrold)
    (call assert_eq_i64 (get bmismap buf) bmr4h2)
    (call assert_eq_u64 (get bmismap len) (const u64 2))
    (call assert_eq_u64 (get bmismap cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmismap kstride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmismap vstride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get bmismap flags))
      (const u64 0))
    (drop bmismap)
    (let bmisc (call (inst clear u64 u32)
      (call (inst snap u64 u32) bmr4h2 (const u64 0) (const u64 8)
        (const u32 8) (const u32 4) (const u32 0))))
    (call assert_eq_i64 (get bmisc buf) bmr4h2)
    (call assert_eq_u64 (get bmisc len) (const u64 0))
    (call assert_eq_u64 (get bmisc cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmisc kstride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get bmisc vstride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get bmisc flags))
      (const u64 0))
    (drop bmisc)
    (let bmsn2 (call snapshot_bytes bmr4h2 (const u64 320)))
    (call assert_true
      (call same_bytes bmsn1 bmsn2 (const u64 0) (const u64 320)))
    (bytes.free bmsn1)
    (bytes.free bmsn2)
    (call (inst free u64 u32) bmr4m)
    (return (const unit)))''')
    bsrc = "\n".join(b)
    split_at = bsrc.index("    (let br4r (call (inst remove u64 u32) bm9")
    lines.append(bsrc[:split_at] + "\n    (return bm9))")
    lines.append("  (fn check_b_clear\n"
                 "    (params (bm9 (GMap u64 u32)))\n"
                 "    (ret unit) (effects io alloc abort)\n"
                 + bsrc[split_at:])

    # ------------------------------------------------------------------
    # check_growth
    # ------------------------------------------------------------------
    g = []
    g.append('''  (fn check_growth
    (params) (ret unit) (effects io alloc abort)
    (let gm0 (call (inst new u64 u32)))''')
    prev = 'gm0'
    for i in range(1, 7):
        nxt = f'gm{i}'
        g.append(_put_u64u32(f'gpi{i}', prev, nxt, i, i * 11))
        prev = nxt
    g.append('''    (let gh6 (get gm6 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) gh6) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) gh6) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le gh6 (const u64 24) (const u64 0)) (const u64 0))
    (println "g1")
    (call println_u64 (call (inst len_h u64 u32) gh6))
    (call println_u64 (call (inst capacity_h u64 u32) gh6))
    (call println_u64
      (bytes.load_u64_le gh6 (const u64 24) (const u64 0)))''')
    g.append(_put_u64u32('gpi7', 'gm6', 'gm7', 7, 77))
    g.append('''    (let gh7 (get gm7 buf))
    (let ggrew7 (ne gh7 gh6))
    (call assert_true ggrew7)
    (call assert_eq_u64 (call (inst len_h u64 u32) gh7) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) gh7)
      (const u64 16))
    (call assert_eq_u64 (get gm7 len) (const u64 7))
    (call assert_eq_u64 (get gm7 cap) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le gh7 (const u64 16) (const u64 0)) (const u64 7))
    (call assert_eq_u64
      (bytes.load_u64_le gh7 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len gh7) (const u64 576))
    (call assert_eq_u64
      (band (get gm7 cap) (sub (get gm7 cap) (const u64 1))) (const u64 0))''')
    for k in range(1, 8):
        g.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) gh7 (const u64 {k}) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 {k * 11}))''')
    g.append('''    (println "b_growth")
    (call println_u64 (select gpi7ok (const u64 1) (const u64 0)))
    (call println_u64 (select gpi7had (const u64 1) (const u64 0)))
    (call println_u64 (call (inst capacity_h u64 u32) gh7))
    (call println_u64 (call (inst len_h u64 u32) gh7))
    (call println_u64
      (bytes.load_u64_le gh7 (const u64 24) (const u64 0)))''')
    # oops gpi7 old variable dropped by helper, ok
    g.append('''    (let gpw (call (inst put u64 u32) gm7
      (const u64 5) (const u32 555)
      (fnref hash_u64) (fnref eq_u64)))
    (let gpwok (get gpw ok))
    (let gpwhad (get gpw had))
    (let gpwold (get gpw old))
    (let gmw8 (get gpw map))
    (drop gpw)
    (call assert_true gpwok)
    (call assert_true gpwhad)
    (call assert_eq_u64 (cast wrap u64 gpwold) (const u64 55))
    (drop gpwold)
    (let gh8 (get gmw8 buf))
    (call assert_eq_i64 gh8 gh7)
    (call assert_eq_u64 (call (inst len_h u64 u32) gh8) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) gh8)
      (const u64 16))
    (println "g3")
    (call println_u64 (select gpwok (const u64 1) (const u64 0)))
    (call println_u64 (select gpwhad (const u64 1) (const u64 0)))
    (call println_u64 (const u64 55))
    (call println_u64 (call (inst len_h u64 u32) gh8))
    (call println_u64 (call (inst capacity_h u64 u32) gh8))''')
    prev = 'gmw8'
    for i in range(8, 13):
        nxt = f'gm{i}'
        g.append(_put_u64u32(f'gpi{i}', prev, nxt, i, i * 11))
        prev = nxt
    g.append('''    (let gh12 (get gm12 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) gh12) (const u64 12))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) gh12)
      (const u64 16))
    (call assert_eq_u64
      (band (get gm12 cap) (sub (get gm12 cap) (const u64 1))) (const u64 0))
    (println "g4")
    (call println_u64 (call (inst len_h u64 u32) gh12))
    (call println_u64 (call (inst capacity_h u64 u32) gh12))''')
    g.append(_put_u64u32('gpi13', 'gm12', 'gm13', 13, 143))
    g.append('''    (let gh13 (get gm13 buf))
    (let ggrew13 (ne gh13 gh12))
    (call assert_true ggrew13)
    (call assert_eq_u64 (call (inst len_h u64 u32) gh13) (const u64 13))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) gh13)
      (const u64 32))
    (call assert_eq_u64 (get gm13 len) (const u64 13))
    (call assert_eq_u64 (get gm13 cap) (const u64 32))
    (call assert_eq_u64
      (bytes.load_u64_le gh13 (const u64 16) (const u64 0)) (const u64 13))
    (call assert_eq_u64
      (bytes.load_u64_le gh13 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len gh13) (const u64 1088))
    (call assert_eq_u64
      (band (get gm13 cap) (sub (get gm13 cap) (const u64 1))) (const u64 0))''')
    for k in range(1, 14):
        expv = 555 if k == 5 else k * 11
        g.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) gh13 (const u64 {k}) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 {expv}))''')
    g.append('''    (println "g5")
    (call println_u64 (call (inst len_h u64 u32) gh13))
    (call println_u64 (call (inst capacity_h u64 u32) gh13))
    (call println_u64
      (bytes.load_u64_le gh13 (const u64 24) (const u64 0)))
    (call println_u64 (select ggrew13 (const u64 1) (const u64 0)))
    (println "gvals")
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) gh13 (const u64 13) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) gh13 (const u64 5) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call (inst free u64 u32) gm13)
    (return (const unit)))''')
    lines.append("\n".join(g))

    # ------------------------------------------------------------------
    # check_growth_pair
    # ------------------------------------------------------------------
    gp = []
    gp.append('''  (fn check_growth_pair
    (type-params (K V))
    (params (label string))
    (ret unit) (effects io alloc abort)
    (println label)
    (let gxm0 (call (inst new K V)))''')
    prev = 'gxm0'
    for i in range(1, 8):
        nxt = f'gxm{i}'
        gp.append(f'''    (let gxr{i} (call (inst put K V) {prev}
      (cast wrap K (const u64 {i}))
      (cast wrap V (const u64 {i * 11}))
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let gxok{i} (get gxr{i} ok))
    (let gxhad{i} (get gxr{i} had))
    (let gxold{i} (get gxr{i} old))
    (let {nxt} (get gxr{i} map))
    (drop gxr{i})
    (call assert_true gxok{i})
    (call assert_false gxhad{i})
    (call assert_eq_u64 (cast wrap u64 gxold{i}) (const u64 0))
    (drop gxold{i})''')
        prev = nxt
    gp.append('''    (let gxh7 (get gxm7 buf))
    (call assert_eq_u64 (call (inst len_h K V) gxh7) (const u64 7))
    (call assert_eq_u64 (call (inst capacity_h K V) gxh7) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le gxh7 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len gxh7)
      (add (call header_len) (mul (const u64 16) (call slot_size))))''')
    for i in range(1, 8):
        gp.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h K V) gxh7
          (cast wrap K (const u64 {i}))
          (cast wrap V (const u64 999))
          (fnref (inst hash_any K)) (fnref (inst eq_any K))))
      (const u64 {i * 11}))''')
    gp.append('''    (let gxrem (call (inst remove K V) gxm7
      (cast wrap K (const u64 3))
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let gxrok (get gxrem ok))
    (let gxrhad (get gxrem had))
    (let gxrold (get gxrem old))
    (let gxm8 (get gxrem map))
    (drop gxrem)
    (call assert_true gxrok)
    (call assert_true gxrhad)
    (call assert_eq_u64 (cast wrap u64 gxrold) (const u64 33))
    (drop gxrold)
    (let gxh8 (get gxm8 buf))
    (call assert_eq_u64 (call (inst len_h K V) gxh8) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h K V) gxh8) (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le gxh8 (const u64 24) (const u64 0)) (const u64 1))
    (println "gp")
    (call println_u64 (call (inst capacity_h K V) gxh8))
    (call println_u64 (call (inst len_h K V) gxh8))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) gxh8
          (cast wrap K (const u64 1))
          (cast wrap V (const u64 0))
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h K V) gxh8
          (cast wrap K (const u64 7))
          (cast wrap V (const u64 0))
          (fnref (inst hash_any K)) (fnref (inst eq_any K)))))
    (call (inst free K V) gxm8)
    (return (const unit)))''')
    lines.append("\n".join(gp))

    # ------------------------------------------------------------------
    # check_b_tombstones
    # ------------------------------------------------------------------
    t = []
    t.append('''  (fn check_b_tombstones
    (params) (ret unit) (effects io alloc abort)
    (let tm0 (call (inst new u64 u32)))''')
    prev = 'tm0'
    for i, (k, v) in enumerate([(10, 100), (20, 200), (30, 300),
                                (40, 400), (50, 500), (60, 600)], 1):
        nxt = f'tm{i}'
        t.append(_put_u64u32(f'tpi{i}', prev, nxt, k, v,
                             href='hash_zero_u64', eref='eq_u64'))
        prev = nxt
    t.append('''    (let th6 (get tm6 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) th6) (const u64 6))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) th6) (const u64 8))''')
    t.append(_remove_u64u32('tri1', 'tm6', 'tm7', 10, True, True, 100,
                            href='hash_zero_u64', eref='eq_u64'))
    t.append(_remove_u64u32('tri2', 'tm7', 'tm8', 20, True, True, 200,
                            href='hash_zero_u64', eref='eq_u64'))
    t.append('''    (let th8 (get tm8 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) th8) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) th8) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le th8 (const u64 24) (const u64 0)) (const u64 2))''')
    t.append(_put_u64u32('tpi7', 'tm8', 'tm9', 70, 700, True, False, 0,
                         href='hash_zero_u64', eref='eq_u64'))
    t.append('''    (let th9 (get tm9 buf))
    (let tcomp (ne th9 th8))
    (call assert_true tcomp)
    (call assert_eq_u64 (call (inst len_h u64 u32) th9) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) th9) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le th9 (const u64 16) (const u64 0)) (const u64 5))
    (call assert_eq_u64
      (bytes.load_u64_le th9 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len th9) (const u64 320))
    (call assert_eq_u64
      (call count_state th9 (const u64 8) (const u64 2)) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) th9 (const u64 10)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_false
      (call (inst contains_h u64 u32) th9 (const u64 20)
        (fnref hash_zero_u64) (fnref eq_u64)))''')
    for k, v in [(30, 300), (40, 400), (50, 500), (60, 600), (70, 700)]:
        t.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) th9 (const u64 {k}) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 {v}))''')
    t.append('''    (println "b_tomb")
    (call println_u64 (select tpi7ok (const u64 1) (const u64 0)))
    (call println_u64 (call (inst capacity_h u64 u32) th9))
    (call println_u64 (call (inst len_h u64 u32) th9))
    (call println_u64
      (bytes.load_u64_le th9 (const u64 24) (const u64 0)))
    (call println_u64 (select tcomp (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) th9 (const u64 70) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call (inst free u64 u32) tm9)''')
    t.append('''    (let trm0 (call (inst new u64 u32)))''')
    t.append(_put_u64u32('tri3', 'trm0', 'trm1', 1, 11,
                         href='hash_zero_u64', eref='eq_u64'))
    t.append(_put_u64u32('tri4', 'trm1', 'trm2', 2, 22,
                         href='hash_zero_u64', eref='eq_u64'))
    t.append(_remove_u64u32('tri5', 'trm2', 'trm3', 1, True, True, 11,
                            href='hash_zero_u64', eref='eq_u64'))
    t.append(_put_u64u32('tri6', 'trm3', 'trm4', 3, 33,
                         href='hash_zero_u64', eref='eq_u64'))
    t.append('''    (let trh4 (get trm4 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) trh4) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) trh4) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le trh4 (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (call count_state trh4 (const u64 8) (const u64 1)) (const u64 2))
    (call assert_eq_u64
      (call count_state trh4 (const u64 8) (const u64 2)) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) trh4 (const u64 1)
        (fnref hash_zero_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) trh4 (const u64 2) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 22))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) trh4 (const u64 3) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 33))
    (println "treuse")
    (call println_u64 (call (inst len_h u64 u32) trh4))
    (call println_u64
      (bytes.load_u64_le trh4 (const u64 24) (const u64 0)))
    (call println_u64 (call (inst capacity_h u64 u32) trh4))
    (call println_u64
      (call count_state trh4 (const u64 8) (const u64 2)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) trh4 (const u64 2) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) trh4 (const u64 3) (const u32 0)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call (inst free u64 u32) trm4)
    (return (const unit)))''')
    lines.append("\n".join(t))

    # ------------------------------------------------------------------
    # check_rehash
    # ------------------------------------------------------------------
    r = []
    r.append('''  (fn check_rehash
    (params) (ret unit) (effects io alloc abort)
    (let rhm0 (call (inst new u64 u32)))''')
    prev = 'rhm0'
    for i in range(1, 6):
        nxt = f'rhm{i}'
        r.append(_put_u64u32(f'rhp{i}', prev, nxt, i, i * 10))
        prev = nxt
    r.append('''    (let rhm5h (get rhm5 buf))
    (let rh16 (call (inst rehash u64 u32) rhm5
      (const u64 16) (fnref hash_u64) (fnref eq_false_u64)))
    (let rh16h (get rh16 buf))
    (let rh16grew (ne rh16h rhm5h))
    (call assert_true rh16grew)
    (call assert_eq_u64 (get rh16 len) (const u64 5))
    (call assert_eq_u64 (get rh16 cap) (const u64 16))
    (call assert_eq_u64 (cast wrap u64 (get rh16 kstride)) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rh16 vstride)) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get rh16 flags)) (const u64 0))
    (call assert_eq_u64 (call (inst len_h u64 u32) rh16h) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) rh16h)
      (const u64 16))
    (call assert_eq_u64
      (bytes.load_u64_le rh16h (const u64 16) (const u64 0)) (const u64 5))
    (call assert_eq_u64
      (bytes.load_u64_le rh16h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len rh16h) (const u64 576))''')
    for i in range(1, 6):
        r.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh16h (const u64 {i}) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 {i * 10}))''')
    r.append('''    (println "b_rehash")
    (println "rh1")
    (call println_u64 (call (inst len_h u64 u32) rh16h))
    (call println_u64 (call (inst capacity_h u64 u32) rh16h))
    (call println_u64
      (bytes.load_u64_le rh16h (const u64 24) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh16h (const u64 1) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh16h (const u64 5) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (let rh8 (call (inst rehash u64 u32) rh16
      (const u64 8) (fnref hash_u64) (fnref eq_u64)))
    (let rh8h (get rh8 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) rh8h) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) rh8h)
      (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le rh8h (const u64 24) (const u64 0)) (const u64 0))''')
    for i in range(1, 6):
        r.append(f'''    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh8h (const u64 {i}) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 {i * 10}))''')
    r.append('''    (println "rh2")
    (call println_u64 (call (inst len_h u64 u32) rh8h))
    (call println_u64 (call (inst capacity_h u64 u32) rh8h))
    (call println_u64
      (bytes.load_u64_le rh8h (const u64 24) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh8h (const u64 1) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rh8h (const u64 5) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))''')
    r.append(_remove_u64u32('rhr1', 'rh8', 'rhmr3', 3, True, True, 30))
    r.append('''    (let rhc (call (inst rehash u64 u32) rhmr3
      (const u64 8) (fnref hash_u64) (fnref eq_u64)))
    (let rhch (get rhc buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) rhch) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) rhch)
      (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le rhch (const u64 24) (const u64 0)) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) rhch (const u64 3)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rhch (const u64 1) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 10))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rhch (const u64 5) (const u32 999)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 50))
    (println "rh3")
    (call println_u64 (call (inst len_h u64 u32) rhch))
    (call println_u64 (call (inst capacity_h u64 u32) rhch))
    (call println_u64
      (bytes.load_u64_le rhch (const u64 24) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rhch (const u64 1) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) rhch (const u64 3) (const u32 999)
          (fnref hash_u64) (fnref eq_u64))))
    (call (inst free u64 u32) rhc)''')
    r.append('''    (let rim0 (call (inst new u64 u32)))''')
    prev = 'rim0'
    for i in range(1, 11):
        nxt = f'rim{i}'
        r.append(_put_u64u32(f'rip{i}', prev, nxt, i, i * 10))
        prev = nxt
    r.append('''    (let rih10 (get rim10 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) rih10) (const u64 10))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) rih10)
      (const u64 16))
    (let risnap (call snapshot_bytes rih10 (const u64 576)))''')
    prev = 'rim10'
    for idx, nc in enumerate([0, 1, 4, 3, 12, 1048577, 2097152, 8]):
        nxt = f'rimx{idx}'
        r.append(f'''    (let {nxt} (call (inst rehash u64 u32) {prev}
      (const u64 {nc}) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_i64 (get {nxt} buf) rih10)
    (call assert_eq_u64 (get {nxt} len) (const u64 10))
    (call assert_eq_u64 (get {nxt} cap) (const u64 16))
    (call assert_eq_u64 (cast wrap u64 (get {nxt} kstride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get {nxt} vstride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get {nxt} flags))
      (const u64 0))''')
        prev = nxt
    r.append(f'''    (let risnap2 (call snapshot_bytes rih10 (const u64 576)))
    (call assert_true
      (call same_bytes risnap risnap2 (const u64 0) (const u64 576)))
    (bytes.free risnap)
    (bytes.free risnap2)
    (println "rinv")
    (call println_u64 (call (inst len_h u64 u32) rih10))
    (call println_u64 (call (inst capacity_h u64 u32) rih10))
    (call println_u64
      (bytes.load_u64_le rih10 (const u64 24) (const u64 0)))
    (call println_u64 (const u64 1))
    (call (inst free u64 u32) {prev})''')
    r.append('''    (let rfb (call forge (const u64 576) (call magic) (const u64 16)
      (const u64 0) (const u64 0) (const u64 8) (const u64 4)
      (const u64 0) (const u64 0) (const u64 0) (const u64 0)))''')
    for i in range(10):
        r.append(f'''    (call assert_true
      (bytes.store_u64_le rfb (add (call slot_off (const u64 {i}))
        (const u64 8)) (const u64 {i + 1})))
    (call assert_true
      (bytes.store_u32_le rfb (add (call slot_off (const u64 {i}))
        (const u64 16)) (const u32 {100 + i})))
    (call assert_true
      (bytes.store_u32_le rfb (call slot_off (const u64 {i}))
        (const u32 1)))''')
    r.append('''    (call assert_true (call valid_header rfb))
    (let rfsnap (call snapshot_bytes rfb (const u64 576)))
    (let rfs (call (inst snap u64 u32) rfb
      (const u64 0) (const u64 16) (const u32 8) (const u32 4)
      (const u32 0)))
    (let rfr (call (inst rehash u64 u32) rfs
      (const u64 8) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_i64 (get rfr buf) rfb)
    (call assert_eq_u64 (get rfr len) (const u64 0))
    (call assert_eq_u64 (get rfr cap) (const u64 16))
    (call assert_eq_u64 (cast wrap u64 (get rfr kstride))
      (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get rfr vstride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get rfr flags))
      (const u64 0))
    (let rfsnap2 (call snapshot_bytes rfb (const u64 576)))
    (let rfsame
      (call same_bytes rfsnap rfsnap2 (const u64 0) (const u64 576)))
    (call assert_true rfsame)
    (call assert_eq_u64
      (bytes.load_u64_le rfb (const u64 16) (const u64 0)) (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le rfb (const u64 24) (const u64 0)) (const u64 0))
    (println "rrollback")
    (call println_u64 (call (inst len_h u64 u32) rfb))
    (call println_u64 (call (inst capacity_h u64 u32) rfb))
    (call println_u64
      (bytes.load_u64_le rfb (const u64 24) (const u64 0)))
    (call println_u64 (select rfsame (const u64 1) (const u64 0)))
    (bytes.free rfsnap)
    (bytes.free rfsnap2)
    (call (inst free u64 u32) rfr)
    (return (const unit)))''')
    rsrc = "\n".join(r)
    rsplit = rsrc.index("    (let rim0 (call (inst new u64 u32)))")
    lines.append(rsrc[:rsplit] + "\n    (return (const unit)))")
    lines.append("  (fn check_rehash_invalid\n"
                 "    (params) (ret unit) (effects io alloc abort)\n"
                 + rsrc[rsplit:])

    # ------------------------------------------------------------------
    # check_max_cap
    # ------------------------------------------------------------------
    m = []
    m.append('''  (fn check_max_cap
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
      (bytes.store_u32_le mxh (const u64 36) (const u32 4)))
    (call assert_true
      (bytes.store_u32_le mxh (const u64 40) (const u32 0)))
    (call assert_true
      (bytes.store_u32_le mxh (const u64 44) (const u32 0)))
    (call assert_true
      (bytes.store_u64_le mxh (const u64 48) (const u64 0)))
    (call assert_true
      (bytes.store_u64_le mxh (const u64 56) (const u64 0)))
    (let mxoff0 (call slot_off (const u64 0)))
    (let mxoff1 (call slot_off (const u64 1)))
    (call assert_true
      (bytes.store_u64_le mxh (add mxoff0 (const u64 8)) (const u64 7)))
    (call assert_true
      (bytes.store_u32_le mxh (add mxoff0 (const u64 16)) (const u32 77)))
    (call assert_true
      (bytes.store_u32_le mxh mxoff0 (const u32 1)))
    (call assert_true
      (bytes.store_u64_le mxh (add mxoff1 (const u64 8)) (const u64 8)))
    (call assert_true
      (bytes.store_u32_le mxh (add mxoff1 (const u64 16)) (const u32 88)))
    (call assert_true
      (bytes.store_u32_le mxh mxoff1 (const u32 1)))
    (call assert_true (call valid_header mxh))
    (call assert_true (call (inst valid u64 u32) mxh))
    (let mxm (call (inst snap u64 u32) mxh
      (const u64 734004) mxcap (const u32 8) (const u32 4) (const u32 0)))
    (let mxhdr (call snapshot_bytes mxh (const u64 64)))
    (let mxsl0 (call snapshot_range mxh mxoff0 (const u64 32)))
    (let mxsl1 (call snapshot_range mxh mxoff1 (const u64 32)))
    (let mxput (call (inst put u64 u32) mxm
      (const u64 9) (const u32 99)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let mxpok (get mxput ok))
    (let mxphad (get mxput had))
    (let mxpold (get mxput old))
    (let mxpm (get mxput map))
    (drop mxput)
    (call assert_false mxpok)
    (call assert_false mxphad)
    (call assert_eq_u64 (cast wrap u64 mxpold) (const u64 0))
    (drop mxpold)
    (call assert_eq_i64 (get mxpm buf) mxh)
    (call assert_eq_u64 (get mxpm len) (const u64 734004))
    (call assert_eq_u64 (get mxpm cap) mxcap)
    (let mxhsame
      (call same_bytes mxhdr mxh (const u64 0) (const u64 64)))
    (let mxs0same
      (call same_range mxh mxoff0 mxsl0 (const u64 32)))
    (let mxs1same
      (call same_range mxh mxoff1 mxsl1 (const u64 32)))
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
    (call println_u64 (select mxphad (const u64 1) (const u64 0)))
    (call println_u64 (const u64 0))
    (call println_u64 (get mxpm len))
    (call println_u64 (get mxpm cap))
    (call println_u64 (select mxhsame (const u64 1) (const u64 0)))
    (call println_u64 (select mxslsame (const u64 1) (const u64 0)))
    (let mxrm (call (inst remove u64 u32) mxpm
      (const u64 7) (fnref hash_zero_u64) (fnref eq_u64)))
    (let mxrok (get mxrm ok))
    (let mxrhad (get mxrm had))
    (let mxrold (get mxrm old))
    (let mxr_m (get mxrm map))
    (drop mxrm)
    (call assert_true mxrok)
    (call assert_true mxrhad)
    (call assert_eq_u64 (cast wrap u64 mxrold) (const u64 77))
    (drop mxrold)
    (let mxrh (get mxr_m buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) mxrh)
      (const u64 734003))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) mxrh) mxcap)
    (call assert_eq_u64
      (bytes.load_u64_le mxrh (const u64 24) (const u64 0)) (const u64 1))
    (call assert_eq_u64
      (bytes.load_u32_le mxrh mxoff0 (const u64 0)) (const u64 2))
    (println "maxremove")
    (call println_u64 (select mxrok (const u64 1) (const u64 0)))
    (call println_u64 (select mxrhad (const u64 1) (const u64 0)))
    (call println_u64 (const u64 77))
    (call println_u64 (call (inst len_h u64 u32) mxrh))
    (call println_u64 (call (inst capacity_h u64 u32) mxrh))
    (call println_u64
      (bytes.load_u64_le mxrh (const u64 24) (const u64 0)))
    (let mxput2 (call (inst put u64 u32) mxr_m
      (const u64 9) (const u32 99)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let mx2ok (get mxput2 ok))
    (let mx2had (get mxput2 had))
    (let mx2old (get mxput2 old))
    (let mx2m (get mxput2 map))
    (drop mxput2)
    (call assert_true mx2ok)
    (call assert_false mx2had)
    (call assert_eq_u64 (cast wrap u64 mx2old) (const u64 0))
    (drop mx2old)
    (let mx2h (get mx2m buf))
    (let mx2grew (ne mx2h mxrh))
    (call assert_true mx2grew)
    (call assert_eq_u64 (call (inst len_h u64 u32) mx2h) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) mx2h) mxcap)
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 16) (const u64 0)) (const u64 2))
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 24) (const u64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len mx2h) mxtotal)
    (call assert_eq_u64
      (bytes.load_u64_le mx2h (const u64 8) (const u64 0)) mxcap)
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) mx2h (const u64 8) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 88))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) mx2h (const u64 9) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 99))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) mx2h (const u64 7) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64)))
      (const u64 999))
    (println "maxcompact")
    (call println_u64 (select mx2ok (const u64 1) (const u64 0)))
    (call println_u64 (call (inst capacity_h u64 u32) mx2h))
    (call println_u64 (call (inst len_h u64 u32) mx2h))
    (call println_u64
      (bytes.load_u64_le mx2h (const u64 24) (const u64 0)))
    (call println_u64 (select mx2grew (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) mx2h (const u64 8) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) mx2h (const u64 9) (const u32 999)
          (fnref hash_zero_u64) (fnref eq_u64))))
    (bytes.free mxhdr)
    (bytes.free mxsl0)
    (bytes.free mxsl1)
    (call (inst free u64 u32) mx2m)
    (return (const unit)))''')
    lines.append("\n".join(m))

    return "\n".join(lines)


STATIC_STAGE_B = build_stage_b_source()


def build_bad_stage_b_src():
    labels = []
    lines = [r'''  (fn check_bad_b_stage_b
    (params (label string) (h i64) (blen u64)
      (cnt u64) (cap u64) (ks u32) (vs u32) (fl u32))
    (ret unit) (effects io alloc abort)
    (println label)
    (let before (call snapshot_bytes h blen))
    (call assert_eq_u64 (call (inst len_h u64 u32) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64 u32) h) (const u64 0))
    (call assert_false
      (call (inst contains_h u64 u32) h (const u64 1)
        (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (call assert_eq_u64
      (call (inst len u64 u32)
        (call (inst snap u64 u32) h cnt cap ks vs fl))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64 u32)
        (call (inst snap u64 u32) h cnt cap ks vs fl))
      (const u64 0))
    (call assert_false
      (call (inst contains u64 u32)
        (call (inst snap u64 u32) h cnt cap ks vs fl)
        (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u64 u32)
          (call (inst snap u64 u32) h cnt cap ks vs fl)
          (const u64 1) (const u32 77)
          (fnref hash_u64) (fnref eq_u64)))
      (const u64 77))
    (let bpr (call (inst put u64 u32)
      (call (inst snap u64 u32) h cnt cap ks vs fl)
      (const u64 2) (const u32 9)
      (fnref hash_u64) (fnref eq_u64)))
    (let bprok (get bpr ok))
    (let bprhad (get bpr had))
    (let bprold (get bpr old))
    (let bprm (get bpr map))
    (drop bpr)
    (call assert_false bprok)
    (call assert_false bprhad)
    (call assert_eq_u64 (cast wrap u64 bprold) (const u64 0))
    (drop bprold)
    (call assert_eq_i64 (get bprm buf) h)
    (call assert_eq_u64 (get bprm len) cnt)
    (call assert_eq_u64 (get bprm cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get bprm kstride))
      (cast wrap u64 ks))
    (call assert_eq_u64 (cast wrap u64 (get bprm vstride))
      (cast wrap u64 vs))
    (call assert_eq_u64 (cast wrap u64 (get bprm flags))
      (cast wrap u64 fl))
    (drop bprm)
    (let brr (call (inst remove u64 u32)
      (call (inst snap u64 u32) h cnt cap ks vs fl)
      (const u64 2) (fnref hash_u64) (fnref eq_u64)))
    (let brrok (get brr ok))
    (let brrhad (get brr had))
    (let brrold (get brr old))
    (let brrm (get brr map))
    (drop brr)
    (call assert_false brrok)
    (call assert_false brrhad)
    (call assert_eq_u64 (cast wrap u64 brrold) (const u64 0))
    (drop brrold)
    (call assert_eq_i64 (get brrm buf) h)
    (call assert_eq_u64 (get brrm len) cnt)
    (call assert_eq_u64 (get brrm cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get brrm kstride))
      (cast wrap u64 ks))
    (call assert_eq_u64 (cast wrap u64 (get brrm vstride))
      (cast wrap u64 vs))
    (call assert_eq_u64 (cast wrap u64 (get brrm flags))
      (cast wrap u64 fl))
    (drop brrm)
    (let bcm (call (inst clear u64 u32)
      (call (inst snap u64 u32) h cnt cap ks vs fl)))
    (call assert_eq_i64 (get bcm buf) h)
    (call assert_eq_u64 (get bcm len) cnt)
    (call assert_eq_u64 (get bcm cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get bcm kstride))
      (cast wrap u64 ks))
    (call assert_eq_u64 (cast wrap u64 (get bcm vstride))
      (cast wrap u64 vs))
    (call assert_eq_u64 (cast wrap u64 (get bcm flags))
      (cast wrap u64 fl))
    (drop bcm)
    (let brm (call (inst rehash u64 u32)
      (call (inst snap u64 u32) h cnt cap ks vs fl)
      (const u64 16) (fnref hash_u64) (fnref eq_u64)))
    (call assert_eq_i64 (get brm buf) h)
    (call assert_eq_u64 (get brm len) cnt)
    (call assert_eq_u64 (get brm cap) cap)
    (call assert_eq_u64 (cast wrap u64 (get brm kstride))
      (cast wrap u64 ks))
    (call assert_eq_u64 (cast wrap u64 (get brm vstride))
      (cast wrap u64 vs))
    (call assert_eq_u64 (cast wrap u64 (get brm flags))
      (cast wrap u64 fl))
    (drop brm)
    (call (inst free u64 u32)
      (call (inst snap u64 u32) h cnt cap ks vs fl))
    (let after (call snapshot_bytes h blen))
    (call assert_true
      (call same_bytes before after (const u64 0) blen))
    (bytes.free before)
    (bytes.free after)
    (bytes.free h)
    (println "ok")
    (return (const unit)))

  (fn check_bad_stage_b
    (params) (ret unit) (effects io alloc abort)''']

    def magic_expr(kind):
        if kind == 'magic':
            return '(call magic)'
        if kind == 'magic_plus1':
            return '(add (call magic) (const u64 1))'
        return f'(const u64 {kind})'

    cases = [
        ('bad_magic0', 320, 0, 8, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_magic1', 320, 'magic_plus1', 8, 0, 0, 8, 4, 0, 0, 0, 0),
        ('bad_cap0', 320, 'magic', 0, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_cap4', 320, 'magic', 4, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_cap3', 320, 'magic', 3, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_cap12', 320, 'magic', 12, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_capmax1', 320, 'magic', 1048577, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_len9', 320, 'magic', 8, 9, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_tombs9', 320, 'magic', 8, 0, 9, 8, 4, 0, 0, 0, 0, 0),
        ('bad_sum9', 320, 'magic', 8, 5, 4, 8, 4, 0, 0, 0, 0, 0),
        ('bad_ks0', 320, 'magic', 8, 0, 0, 0, 4, 0, 0, 0, 0, 0),
        ('bad_ks2', 320, 'magic', 8, 0, 0, 2, 4, 0, 0, 0, 0, 0),
        ('bad_ks16', 320, 'magic', 8, 0, 0, 16, 4, 0, 0, 0, 0, 0),
        ('bad_vs0', 320, 'magic', 8, 0, 0, 8, 0, 0, 0, 0, 0, 0),
        ('bad_vs2', 320, 'magic', 8, 0, 0, 8, 2, 0, 0, 0, 0, 0),
        ('bad_vs16', 320, 'magic', 8, 0, 0, 8, 16, 0, 0, 0, 0, 0),
        ('bad_flags1', 320, 'magic', 8, 0, 0, 8, 4, 1, 0, 0, 0, 0),
        ('bad_pad1', 320, 'magic', 8, 0, 0, 8, 4, 0, 1, 0, 0, 0),
        ('bad_res0', 320, 'magic', 8, 0, 0, 8, 4, 0, 0, 1, 0, 0),
        ('bad_res1', 320, 'magic', 8, 0, 0, 8, 4, 0, 0, 0, 1, 0),
        ('bad_ks4', 320, 'magic', 8, 0, 0, 4, 4, 0, 0, 0, 0, 0),
        ('bad_vs8', 320, 'magic', 8, 0, 0, 8, 8, 0, 0, 0, 0, 0),
        ('bad_ks1', 320, 'magic', 8, 0, 0, 1, 4, 0, 0, 0, 0, 0),
        ('bad_vs1', 320, 'magic', 8, 0, 0, 8, 1, 0, 0, 0, 0, 0),
        ('bad_len319', 319, 'magic', 8, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_len321', 321, 'magic', 8, 0, 0, 8, 4, 0, 0, 0, 0, 0),
        ('bad_slot_magic', 320, 0, 8, 0, 0, 8, 4, 0, 0, 0, 0, 1),
        ('bad_slot_cap3', 320, 'magic', 3, 0, 0, 8, 4, 0, 0, 0, 0, 1),
        ('bad_slot_flags', 320, 'magic', 8, 0, 0, 8, 4, 1, 0, 0, 0, 1),
    ]
    rng = random.Random(0x676d6171)
    for c in cases:
        if len(c) == 12:
            c = c + (0,)
        (label, blen, mg, cap, cnt, tombs, ks, vs, flags, pad, r0,
         r1, scribble) = c
        labels.append(label)
        lines.append(f'    (let bh_{label} (call forge (const u64 {blen})'
                     f' {magic_expr(mg)} (const u64 {cap})'
                     f' (const u64 {cnt}) (const u64 {tombs})'
                     f' (const u64 {ks}) (const u64 {vs})'
                     f' (const u64 {flags}) (const u64 {pad})'
                     f' (const u64 {r0}) (const u64 {r1})))')
        if scribble:
            for _ in range(4):
                slot = rng.randrange(8)
                off = 64 + slot * 32
                st = rng.choice([3, 7, 99, 4294967295])
                key = rng.randrange(1 << 32)
                val = rng.randrange(1 << 32)
                lines.append(f'''    (call assert_true
      (bytes.store_u32_le bh_{label} (const u64 {off})
        (const u32 {st})))
    (call assert_true
      (bytes.store_u64_le bh_{label} (const u64 {off + 8})
        (const u64 {key})))
    (call assert_true
      (bytes.store_u32_le bh_{label} (const u64 {off + 16})
        (const u32 {val})))''')
        lines.append(f'''    (call check_bad_b_stage_b "{label}" bh_{label}
      (const u64 {blen}) (const u64 {cnt}) (const u64 {cap})
      (const u32 {ks}) (const u32 {vs}) (const u32 {flags}))''')
    for label, blen in [('bad_trunc10', 10), ('bad_trunc63', 63)]:
        labels.append(label)
        lines.append(f'    (let bh_{label} (call small_buf (const u64 {blen})))')
        lines.append(f'''    (call check_bad_b_stage_b "{label}" bh_{label}
      (const u64 {blen}) (const u64 0) (const u64 8)
      (const u32 8) (const u32 4) (const u32 0))''')
    lines.append('''    (println "u16ops")
    (let u16m0 (call (inst new u64 u32)))
    (let u16r1 (call (inst put u64 u32) u16m0
      (const u64 1) (const u32 11)
      (fnref hash_u64) (fnref eq_u64)))
    (let u16ok1 (get u16r1 ok))
    (let u16had1 (get u16r1 had))
    (let u16old1 (get u16r1 old))
    (let u16m1 (get u16r1 map))
    (drop u16r1)
    (call assert_true u16ok1)
    (call assert_eq_u64 (cast wrap u64 u16old1) (const u64 0))
    (drop u16old1)
    (let u16r2 (call (inst put u64 u32) u16m1
      (const u64 2) (const u32 22)
      (fnref hash_u64) (fnref eq_u64)))
    (let u16m2 (get u16r2 map))
    (drop u16r2)
    (let u16h (get u16m2 buf))
    (call assert_eq_u64 (call (inst len_h u64 u32) u16h) (const u64 2))
    (let u16before (call snapshot_bytes u16h (const u64 320)))
    (let u16p (call (inst put u16 u32)
      (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0))
      (const u16 3) (const u32 33)
      (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (let u16pok (get u16p ok))
    (let u16phad (get u16p had))
    (let u16pold (get u16p old))
    (let u16pm (get u16p map))
    (drop u16p)
    (call assert_false u16pok)
    (call assert_false u16phad)
    (call assert_eq_u64 (cast wrap u64 u16pold) (const u64 0))
    (drop u16pold)
    (call assert_eq_i64 (get u16pm buf) u16h)
    (call assert_eq_u64 (get u16pm len) (const u64 2))
    (call assert_eq_u64 (get u16pm cap) (const u64 8))
    (call assert_eq_u64 (cast wrap u64 (get u16pm kstride))
      (const u64 2))
    (call assert_eq_u64 (cast wrap u64 (get u16pm vstride))
      (const u64 4))
    (call assert_eq_u64 (cast wrap u64 (get u16pm flags))
      (const u64 0))
    (drop u16pm)
    (let u16rm (call (inst remove u16 u32)
      (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0))
      (const u16 1)
      (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (let u16rok (get u16rm ok))
    (let u16rhad (get u16rm had))
    (let u16rold (get u16rm old))
    (let u16rmm (get u16rm map))
    (drop u16rm)
    (call assert_false u16rok)
    (call assert_false u16rhad)
    (call assert_eq_u64 (cast wrap u64 u16rold) (const u64 0))
    (drop u16rold)
    (call assert_eq_i64 (get u16rmm buf) u16h)
    (call assert_eq_u64 (get u16rmm len) (const u64 2))
    (call assert_eq_u64 (get u16rmm cap) (const u64 8))
    (drop u16rmm)
    (let u16cm (call (inst clear u16 u32)
      (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0))))
    (call assert_eq_i64 (get u16cm buf) u16h)
    (call assert_eq_u64 (get u16cm len) (const u64 2))
    (call assert_eq_u64 (get u16cm cap) (const u64 8))
    (drop u16cm)
    (let u16rh (call (inst rehash u16 u32)
      (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0))
      (const u64 16)
      (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_eq_i64 (get u16rh buf) u16h)
    (call assert_eq_u64 (get u16rh len) (const u64 2))
    (call assert_eq_u64 (get u16rh cap) (const u64 8))
    (drop u16rh)
    (call assert_eq_u64 (call (inst len_h u16 u32) u16h) (const u64 0))
    (call assert_eq_u64
      (call (inst capacity_h u16 u32) u16h) (const u64 0))
    (call assert_false
      (call (inst contains_h u16 u32) u16h (const u16 1)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u16 u32) u16h (const u16 1) (const u32 9)
          (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
      (const u64 9))
    (call assert_false
      (call (inst contains u16 u32)
        (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
          (const u32 2) (const u32 4) (const u32 0))
        (const u16 1)
        (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u16 u32)
          (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
            (const u32 2) (const u32 4) (const u32 0))
          (const u16 1) (const u32 9)
          (fnref (inst hash_any u16)) (fnref (inst eq_any u16))))
      (const u64 9))
    (call (inst free u16 u32)
      (call (inst snap u16 u32) u16h (const u64 2) (const u64 8)
        (const u32 2) (const u32 4) (const u32 0)))
    (let u16after (call snapshot_bytes u16h (const u64 320)))
    (call assert_true
      (call same_bytes u16before u16after (const u64 0) (const u64 320)))
    (bytes.free u16before)
    (bytes.free u16after)
    (call assert_eq_u64 (call (inst len_h u64 u32) u16h) (const u64 2))
    (call assert_true
      (call (inst contains_h u64 u32) u16h (const u64 1)
        (fnref hash_u64) (fnref eq_u64)))
    (call (inst free u64 u32) u16m2)
    (println "ok")
    (return (const unit)))''')
    labels.append('u16ops')
    return "\n".join(lines), labels


STATIC_BAD_STAGE_B, BAD_STAGE_B_LABELS = build_bad_stage_b_src()


MASK64 = (1 << 64) - 1
MAX_CAP = 1048576


def _mix64(x):
    x &= MASK64
    x ^= x >> 33
    x = (x * 0xff51afd7ed558ccd) & MASK64
    x ^= x >> 33
    x = (x * 0xc4ceb9fe1a85ec53) & MASK64
    x ^= x >> 33
    return x


def _probe_start(hv, cap):
    return _mix64(hv) & (cap - 1)


class GMapModel:
    def __init__(self, hmode):
        self.hmode = hmode
        self.cap = 8
        self.states = [0] * self.cap
        self.keys = [0] * self.cap
        self.vals = [0] * self.cap
        self.tombs = 0
        self.data = {}
        self.events = {'grow': 0, 'compact': 0, 'reuse': 0,
                       'clear': 0, 'rehash': 0, 'remove': 0}

    def hash(self, key):
        if self.hmode == 'zero':
            return 0
        if self.hmode == 'lowbit':
            return key & 1
        return key & MASK64

    def _check(self):
        live = {}
        for i in range(self.cap):
            if self.states[i] == 1:
                live[self.keys[i]] = self.vals[i]
        if live != self.data:
            raise AssertionError(f'model mismatch {live} != {self.data}')

    def _find_slot(self, key):
        hv = self.hash(key)
        slot = _probe_start(hv, self.cap)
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
        slot = _probe_start(hv, self.cap)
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
        old_vals = self.vals
        ns = [0] * new_cap
        nk = [0] * new_cap
        nv = [0] * new_cap
        mask = new_cap - 1
        for i in range(old_cap):
            if old_states[i] == 1:
                k = old_keys[i]
                v = old_vals[i]
                slot = _probe_start(self.hash(k), new_cap)
                placed = False
                for _ in range(new_cap):
                    if ns[slot] == 0:
                        ns[slot] = 1
                        nk[slot] = k
                        nv[slot] = v
                        placed = True
                        break
                    slot = (slot + 1) & mask
                if not placed:
                    raise AssertionError('model rehash overflow')
        self.cap = new_cap
        self.states = ns
        self.keys = nk
        self.vals = nv
        self.tombs = 0
        self._check()

    def put(self, key, val):
        cnt = len(self.data)
        if (cnt + self.tombs) * 10 >= self.cap * 7:
            if cnt * 10 >= self.cap * 7:
                if self.cap >= MAX_CAP:
                    return False, False, 0
                self._rehash(self.cap * 2)
                self.events['grow'] += 1
            else:
                self._rehash(self.cap)
                self.events['compact'] += 1
        slot = self._find_insert_slot(key)
        if slot == self.cap:
            return False, False, 0
        st = self.states[slot]
        if st == 1:
            old = self.vals[slot]
            if self.keys[slot] != key:
                raise AssertionError('model eq mismatch')
            self.vals[slot] = val
            self.data[key] = val
            self._check()
            return True, True, old
        if st == 2 and self.tombs > 0:
            self.tombs -= 1
            self.events['reuse'] += 1
        self.keys[slot] = key
        self.vals[slot] = val
        self.states[slot] = 1
        self.data[key] = val
        self._check()
        return True, False, 0

    def remove(self, key):
        slot = self._find_slot(key)
        if slot == self.cap:
            return True, False, 0
        old = self.vals[slot]
        self.states[slot] = 2
        self.tombs = self.tombs + 1 if self.tombs < self.cap else self.cap
        del self.data[key]
        self.events['remove'] += 1
        self._check()
        return True, True, old

    def get_or(self, key, fallback):
        slot = self._find_slot(key)
        if slot == self.cap:
            return fallback
        return self.vals[slot]

    def contains(self, key):
        return self._find_slot(key) != self.cap

    def clear(self):
        self.states = [0] * self.cap
        self.keys = [0] * self.cap
        self.vals = [0] * self.cap
        self.tombs = 0
        self.data = {}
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
    rng = random.Random(0x676d6170)
    configs = [
        dict(name='fza', K='u8', V='u8', ks=1, vs=1, hmode='zero',
             href='(fnref (inst hash_zero u8))',
             eref='(fnref (inst eq_any u8))',
             keys=list(range(1, 9))),
        dict(name='fzb', K='u32', V='u64', ks=4, vs=8, hmode='lowbit',
             href='(fnref (inst hash_lowbit u32))',
             eref='(fnref (inst eq_any u32))',
             keys=list(range(1, 11))),
        dict(name='fzc', K='u64', V='u32', ks=8, vs=4, hmode='identity',
             href='(fnref hash_u64)', eref='(fnref eq_u64)',
             keys=list(range(1, 15))),
    ]
    chunk_defs = []
    runner_defs = []
    expected = ['fuzz']
    events_total = {}
    for cfg in configs:
        sim = GMapModel(cfg['hmode'])
        K = cfg['K']
        V = cfg['V']
        ks = cfg['ks']
        vs = cfg['vs']
        href = cfg['href']
        eref = cfg['eref']
        pool = cfg['keys']
        name = cfg['name']
        cfg_lines = [
            f'  (fn fuzz_run_{name}',
            '    (params) (ret unit) (effects io alloc abort)',
            f'    (let {name}q0 (call (inst new {K} {V})))',
        ]
        orch_prev = f'{name}q0'
        chunk_lines = []
        chunk_ops = 0
        chunk_last = 'm'
        chunk_count = 0
        for idx in range(50):
            r = rng.randrange(100)
            base = f'{name}v{idx}'
            nm = f'{name}m{idx + 1}'
            label = f'{name}op{idx}'
            prev_m = 'm' if chunk_ops == 0 else chunk_last
            if r < 50:
                key = rng.choice(pool)
                val = rng.randrange(1, 200)
                ok, had, old = sim.put(key, val)
                chunk_lines.append(f'''    (let {base}r (call (inst put {K} {V}) {prev_m}
      (const {K} {key}) (const {V} {val}) {href} {eref}))
    (let {base}ok (get {base}r ok))
    (let {base}had (get {base}r had))
    (let {base}old (get {base}r old))
    (let {nm} (get {base}r map))
    (drop {base}r)
    (let {base}h (get {nm} buf))
    (println "{label}p")
    (call println_u64 (select {base}ok (const u64 1) (const u64 0)))
    (call println_u64 (select {base}had (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 {base}old))
    (drop {base}old)
    (call println_u64 (call (inst len_h {K} {V}) {base}h))
    (call println_u64 (call (inst capacity_h {K} {V}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}p', 1 if ok else 0,
                                 1 if had else 0, old,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 80:
                key = rng.choice(pool)
                ok, had, old = sim.remove(key)
                chunk_lines.append(f'''    (let {base}r (call (inst remove {K} {V}) {prev_m}
      (const {K} {key}) {href} {eref}))
    (let {base}ok (get {base}r ok))
    (let {base}had (get {base}r had))
    (let {base}old (get {base}r old))
    (let {nm} (get {base}r map))
    (drop {base}r)
    (let {base}h (get {nm} buf))
    (println "{label}r")
    (call println_u64 (select {base}ok (const u64 1) (const u64 0)))
    (call println_u64 (select {base}had (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 {base}old))
    (drop {base}old)
    (call println_u64 (call (inst len_h {K} {V}) {base}h))
    (call println_u64 (call (inst capacity_h {K} {V}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}r', 1 if ok else 0,
                                 1 if had else 0, old,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 88:
                key = rng.choice(pool)
                fb = rng.randrange(1, 200)
                got = sim.get_or(key, fb)
                chunk_lines.append(f'''    (let {base}h (get {prev_m} buf))
    (let {base}got (call (inst get_or {K} {V}) {prev_m}
      (const {K} {key}) (const {V} {fb}) {href} {eref}))
    (let {nm} (call (inst snap {K} {V}) {base}h
      (const u64 {len(sim.data)}) (const u64 {sim.cap})
      (const u32 {ks}) (const u32 {vs}) (const u32 0)))
    (println "{label}g")
    (call println_u64 (cast wrap u64 {base}got))
    (drop {base}got)
    (call println_u64 (const u64 {len(sim.data)}))
    (call println_u64 (const u64 {sim.cap}))
    (call println_u64 (const u64 {sim.tombs}))''')
                expected.extend([f'{label}g', got, len(sim.data),
                                 sim.cap, sim.tombs])
            elif r < 94:
                key = rng.choice(pool)
                found = sim.contains(key)
                chunk_lines.append(f'''    (let {base}h (get {prev_m} buf))
    (let {base}c (call (inst contains {K} {V}) {prev_m}
      (const {K} {key}) {href} {eref}))
    (let {nm} (call (inst snap {K} {V}) {base}h
      (const u64 {len(sim.data)}) (const u64 {sim.cap})
      (const u32 {ks}) (const u32 {vs}) (const u32 0)))
    (println "{label}c")
    (call println_u64 (select {base}c (const u64 1) (const u64 0)))
    (call println_u64 (const u64 {len(sim.data)}))
    (call println_u64 (const u64 {sim.cap}))
    (call println_u64 (const u64 {sim.tombs}))''')
                expected.extend([f'{label}c', 1 if found else 0,
                                 len(sim.data), sim.cap, sim.tombs])
            elif r < 96:
                sim.clear()
                chunk_lines.append(f'''    (let {nm} (call (inst clear {K} {V}) {prev_m}))
    (let {base}h (get {nm} buf))
    (println "{label}x")
    (call println_u64 (call (inst len_h {K} {V}) {base}h))
    (call println_u64 (call (inst capacity_h {K} {V}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}x', 0, sim.cap, 0])
            else:
                nc = rng.choice([sim.cap, 3, 12, 4, 1048577,
                                 sim.cap])
                sim.rehash(nc)
                chunk_lines.append(f'''    (let {nm} (call (inst rehash {K} {V}) {prev_m}
      (const u64 {nc}) {href} {eref}))
    (let {base}h (get {nm} buf))
    (println "{label}h")
    (call println_u64 (call (inst len_h {K} {V}) {base}h))
    (call println_u64 (call (inst capacity_h {K} {V}) {base}h))
    (call println_u64
      (bytes.load_u64_le {base}h (const u64 24) (const u64 0)))''')
                expected.extend([f'{label}h', len(sim.data),
                                 sim.cap, sim.tombs])
            chunk_last = nm
            chunk_ops += 1
            if chunk_ops == 8 or idx == 49:
                fname = f'fuzz_{name}_{chunk_count}'
                chunk_defs.append(
                    f'  (fn {fname}\n'
                    f'    (params (m (GMap {K} {V})))\n'
                    f'    (ret (GMap {K} {V})) (effects io alloc abort)\n'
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
        cfg_lines.append(f'    (call (inst free {K} {V}) {orch_prev})')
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
    for need in ('grow', 'compact', 'reuse', 'clear', 'rehash'):
        if events_total.get(need, 0) == 0:
            raise AssertionError(f'fuzz seed missing event {need}: '
                                 f'{events_total}')
    return "\n".join(chunk_defs + runner_defs + check_lines), [str(x) for x in expected]

STATIC_FUZZ, FUZZ_EXPECTED = build_fuzz_src()

STATIC_STAGE_B_RUN = '''  (fn run_stage_b_core
    (params) (ret unit) (effects io alloc abort)
    (let bmid (call check_b_remove_clear))
    (call check_b_clear bmid)
    (call check_growth)
    (call (inst check_growth_pair u8 u8) "grow-u8-u8")
    (call (inst check_growth_pair u8 u32) "grow-u8-u32")
    (call (inst check_growth_pair u8 u64) "grow-u8-u64")
    (call (inst check_growth_pair u32 u8) "grow-u32-u8")
    (call (inst check_growth_pair u32 u32) "grow-u32-u32")
    (call (inst check_growth_pair u32 u64) "grow-u32-u64")
    (call (inst check_growth_pair u64 u8) "grow-u64-u8")
    (call (inst check_growth_pair u64 u32) "grow-u64-u32")
    (call (inst check_growth_pair u64 u64) "grow-u64-u64")
    (call check_b_tombstones)
    (call check_rehash)
    (call check_rehash_invalid)
    (call check_bad_stage_b)
    (return (const unit)))

  (fn run_stage_b_fuzz
    (params) (ret unit) (effects io alloc abort)
    (call check_fuzz)
    (return (const unit)))
'''

# ---------------------------------------------------------------------------
# Expected stdout and main smoke program.
# ---------------------------------------------------------------------------
expected_lines = [
    "helpers",
    "1048576", "8", "64", "32", "7452720092032270337", "64",
    "12994781566227106604", "9297814886316923340",
    "1781385183907554200", "4", "12",
    "helpers ok",
    "stride", "171", "287454020", "42", "0", "stride ok",
]
for k in ("u8", "u32", "u64"):
    for v in ("u8", "u32", "u64"):
        expected_lines.append(f"{k}-{v}")
        expected_lines.extend([
            "init", "0", "8", "320",
            "put", "1", "0", "0",
            "vals", "11", "22", "99", "1", "1", "0",
            "over", "1", "1", "11",
            "final", "2", "8", "33", "22", "99", "1", "1", "0",
            "h", "1", "0", "22", "99", "2", "8",
            "pair ok",
        ])
expected_lines.extend([
    "empty", "0", "8", "0", "77", "0", "88", "0", "8", "empty ok",
    "collision",
    "full", "1", "0", "0", "7", "16", "1",
    "over", "1", "1", "300", "7",
    "chain", "100", "200", "333", "400", "500", "600", "999", "0",
    "lowbit", "11", "22", "33", "44", "55", "66", "0",
    "collision ok",
    "states",
    "unknown", "2", "1", "66",
    "tomb", "1", "1", "0", "99", "0",
    "full", "1", "0", "0", "9", "16", "1",
    "states ok",
])
invalid_labels = [
    "h0", "hneg1", "hneg100", "trunc10", "trunc63",
    "len319", "len321", "len64", "magic0", "magic_plus1",
    "cap0", "cap4", "cap3", "cap5", "cap7", "cap12",
    "cap1048577", "cap2097152",
    "len9", "tombs9", "sum9",
    "ks0", "ks2", "ks16", "vs0", "vs2", "vs16",
    "flags1", "pad1", "res0", "res1",
    "ks4_vs4", "ks8_vs8", "ks1_vs4", "ks8_vs1",
]
expected_lines.append("invalid")
for label in invalid_labels:
    expected_lines.extend([label, "ok"])
expected_lines.extend([
    "invalid ok",
    "mismatch", "mismatch ok",
    "u16", "u16 ok",
])
expected_lines.extend([
    "b_remove_clear",
    "b_removed", "1", "1", "200", "4", "8", "1",
    "b_remiss", "1", "0", "0", "4", "8", "1",
    "b_reinsert", "1", "0", "0", "5", "8", "0",
    "b_lowbit", "3", "8", "2", "44", "33",
    "b_clear", "0", "8", "0", "320",
    "b_reuse", "1", "8", "0", "99",
    "g1", "6", "8", "0",
    "b_growth", "1", "0", "16", "7", "0",
    "g3", "1", "1", "55", "7", "16",
    "g4", "12", "16",
    "g5", "13", "32", "0", "1",
    "gvals", "143", "555",
])
for k in ("u8", "u32", "u64"):
    for v in ("u8", "u32", "u64"):
        expected_lines.extend([
            f"grow-{k}-{v}", "gp", "16", "6", "11", "77",
        ])
expected_lines.extend([
    "b_tomb", "1", "8", "5", "0", "1", "700",
    "treuse", "2", "0", "8", "0", "22", "33",
    "b_rehash",
    "rh1", "5", "16", "0", "10", "50",
    "rh2", "5", "8", "0", "10", "50",
    "rh3", "4", "8", "0", "10", "999",
    "rinv", "10", "16", "0", "1",
    "rrollback", "0", "16", "0", "1",
])
for label in BAD_STAGE_B_LABELS:
    expected_lines.extend([label, "ok"])
expected_lines.extend(FUZZ_EXPECTED)
expected_lines.append("gmap smoke ok")
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgmap-"))
src = tmp / "gmap_smoke.anl"
src.write_text(f'''(anl 1 (module gmap_smoke_test)
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut GMapRemove new len_h capacity_h len capacity
          contains contains_h get_or get_or_h put remove clear rehash free
          max_cap initial_cap
          header_len slot_size magic slot_off supported_k supported_v mix64
          probe_start valid_header valid load_key store_key load_val store_val
          invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_bool assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{STATIC_EMPTY}
{STATIC_COLLISION}
{STATIC_STATES}
{STATIC_INVALID}
{STATIC_MISMATCH}
{STATIC_U16}
{STATIC_STAGE_B}
{STATIC_BAD_STAGE_B}
{STATIC_FUZZ}
{STATIC_STAGE_B_RUN}
  (fn run_stage_a_checks
    (params) (ret unit) (effects io alloc abort)
    (call check_helpers)
    (call check_stride_helpers)
    (call (inst check_pair u8 u8) "u8-u8" (const u64 0))
    (call (inst check_pair u8 u32) "u8-u32" (const u64 0))
    (call (inst check_pair u8 u64) "u8-u64" (const u64 0))
    (call (inst check_pair u32 u8) "u32-u8" (const u64 0))
    (call (inst check_pair u32 u32) "u32-u32" (const u64 0))
    (call (inst check_pair u32 u64) "u32-u64" (const u64 0))
    (call (inst check_pair u64 u8) "u64-u8" (const u64 0))
    (call (inst check_pair u64 u32) "u64-u32" (const u64 0))
    (call (inst check_pair u64 u64) "u64-u64" (const u64 0))
    (call check_empty)
    (call check_collision)
    (call check_states)
    (call check_invalid)
    (call check_mismatch)
    (call check_u16)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call run_stage_a_checks)
    (call run_stage_b_core)
    (call run_stage_b_fuzz)
    (println "gmap smoke ok")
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
exe = tmp / "gmap_smoke"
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

# Max-capacity boundary test, native-only: the 1M-slot tombstone compression
# scan exceeds the interpreter's fixed instruction budget.
maxcap_lines = [
    "b_max",
    "maxfull", "0", "0", "0", "734004", "1048576", "1", "1",
    "maxremove", "1", "1", "77", "734003", "1048576", "1",
    "maxcompact", "1", "1048576", "2", "0", "1", "88", "99",
]
maxcap_expected = ("\n".join(maxcap_lines) + "\n").encode()
max_stage = STATIC_STAGE_B[STATIC_STAGE_B.index("  (fn check_max_cap"):]
max_src = tmp / "gmap_max_cap.anl"
max_src.write_text(f'''(anl 1 (module gmap_max_cap_test)
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut GMapRemove new len_h capacity_h len capacity
          contains contains_h get_or get_or_h put remove clear rehash free
          max_cap initial_cap
          header_len slot_size magic slot_off supported_k supported_v mix64
          probe_start valid_header valid load_key store_key load_val store_val
          invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_bool assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64))

{STATIC_HELPERS}
{max_stage}
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_max_cap)
    (return (const u32 0))))
''')
max_exe = tmp / "gmap_max_cap"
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
for needle in ("gmap_5F_5Fnew__", "gmap_5F_5Fput__",
               "gmap_5F_5Fget_5For__", "gmap_5F_5Fcontains__",
               "gmap_5F_5Ffree__", "gmap_5F_5Fvalid__",
               "gmap_5F_5Fload_5Fkey__", "gmap_5F_5Fstore_5Fkey__",
               "gmap_5F_5Fload_5Fval__", "gmap_5F_5Fstore_5Fval__",
               "hash_5Fany__", "eq_5Fany__"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing monomorphized instance for {needle}")
print(f"emit-llvm sha256 run1={h1} run2={h2} identical=yes")
print(f"emit-llvm anl_mono symbols ({len(syms)}):",
      ", ".join(syms[:10]))

# Cross-module .anh template round-trip and consumption.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gmap_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gmap_cross_lib)
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut new put get_or_h free len_h capacity_h))
  (fn hash_any
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_any
    (type-params (T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (eq a b)))
  (fn map_get
    (type-params (K V))
    (params (k K) (v V) (fb V)) (ret V) (effects alloc)
    (let m0 (call (inst new K V)))
    (let r (call (inst put K V) m0 k v
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let ok (get r ok))
    (let had (get r had))
    (let old (get r old))
    (let m1 (get r map))
    (drop r)
    (drop ok)
    (drop had)
    (drop old)
    (let h (get m1 buf))
    (let got (call (inst get_or_h K V) h k fb
      (fnref (inst hash_any K)) (fnref (inst eq_any K))))
    (let n (call (inst len_h K V) h))
    (drop n)
    (call (inst free K V) m1)
    (return got)))
''')
lib_anh = cross / "gmap_lib.anh"
lib_anh2 = cross / "gmap_lib2.anh"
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
    "(type struct std__gmap__GMap (type-params (K V)) (field buf i64) "
    "(field len u64) (field cap u64) (field kstride u32) "
    "(field vstride u32) (field flags u32))",
    "(type struct std__gmap__GMapPut (type-params (K V)) "
    "(field map (std__gmap__GMap K V)) (field ok bool) "
    "(field had bool) (field old V))",
    "(type struct std__gmap__GMapRemove (type-params (K V)) "
    "(field map (std__gmap__GMap K V)) (field ok bool) "
    "(field had bool) (field old V))",
    "(fn std__gmap__new (type-params (K V))",
    "(fn std__gmap__put (type-params (K V))",
    "(fn std__gmap__remove (type-params (K V))",
    "(fn std__gmap__clear (type-params (K V))",
    "(fn std__gmap__rehash (type-params (K V))",
    "(fn std__gmap__get_or_h (type-params (K V))",
    "(fn std__gmap__contains (type-params (K V))",
    "(fn hash_any (type-params (T))",
    "(fn eq_any (type-params (T))",
    "(fn map_get (type-params (K V))",
    "(call (inst std__gmap__put K V)",
    "(fnref (inst hash_any K))",
    "(fnref (inst eq_any K))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
if re.search(r"^\s*\(fn\s+(?:std__gmap__)?rehash_buf\b", anh_text,
             re.MULTILINE):
    fail("cross-module .anh exported private rehash_buf template", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
print("cross-module .anh omits private rehash_buf template")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gmap_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

# Template body/signature/imported template change detection via anh --check.
lib_text = lib_src.read_text()
body_marker = "    (let h (get m1 buf))\n"
if lib_text.count(body_marker) != 1:
    fail("failed to locate map_get template body marker",
         f"count={lib_text.count(body_marker)}")
body_mut_text = lib_text.replace(
    body_marker,
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n" + body_marker, 1)
lib_body = cross / "gmap_lib_body.anl"
lib_body.write_text(body_mut_text)
rbody = run("check", lib_body)
if (rbody.returncode != 0 or rbody.stderr or
        b"check ok: gmap_cross_lib" not in rbody.stdout):
    fail("map_get template body edit check failed", rbody.stdout, rbody.stderr)
rbody_chk = run("anh", "--check", lib_anh, lib_body)
body_err = rbody_chk.stderr.decode("utf-8", "replace")
if rbody_chk.returncode != 1:
    fail("map_get template body edit --check expected rc=1",
         f"rc={rbody_chk.returncode}", body_err)
for needle in ("anh check failed:", "template function map_get:",
               "(fuzz_noop u64)"):
    if needle not in body_err:
        fail(f"map_get template body edit --check missing {needle!r}",
             body_err)
body_err_lines = body_err.strip().splitlines()
print("anh template body change:", body_err_lines[0])
print("anh template body change symbol:", body_err_lines[1][:120])

sig_marker = "    (params (k K) (v V) (fb V)) (ret V) (effects alloc)\n"
if lib_text.count(sig_marker) != 1:
    fail("failed to locate map_get template signature marker",
         f"count={lib_text.count(sig_marker)}")
sig_mut_text = lib_text.replace(
    sig_marker,
    "    (params (k K) (v V) (fb V) (extra u64)) (ret V) "
    "(effects alloc)\n", 1)
lib_sig = cross / "gmap_lib_sig.anl"
lib_sig.write_text(sig_mut_text)
rsig = run("check", lib_sig)
if (rsig.returncode != 0 or rsig.stderr or
        b"check ok: gmap_cross_lib" not in rsig.stdout):
    fail("map_get template signature edit check failed", rsig.stdout,
         rsig.stderr)
rsig_chk = run("anh", "--check", lib_anh, lib_sig)
sig_err = rsig_chk.stderr.decode("utf-8", "replace")
if rsig_chk.returncode != 1:
    fail("map_get template signature edit --check expected rc=1",
         f"rc={rsig_chk.returncode}", sig_err)
for needle in ("anh check failed:", "template function map_get:",
               "(params (k K) (v V) (fb V) (extra u64))"):
    if needle not in sig_err:
        fail(f"map_get template signature edit --check missing {needle!r}",
             sig_err)
sig_err_lines = sig_err.strip().splitlines()
print("anh template signature change:", sig_err_lines[0])
print("anh template signature change symbol:", sig_err_lines[1][:120])

gmap_src_text = (ANLS / "gmap.anl").read_text()
rehash_marker = "    (let nh (call (inst rehash_buf K V) h new_cap hash eq))\n"
if gmap_src_text.count(rehash_marker) != 1:
    fail("gmap rehash template body marker not found",
         f"count={gmap_src_text.count(rehash_marker)}")
gmap_mut_text = gmap_src_text.replace(
    rehash_marker,
    "    (let fuzz_noop (const u64 0))\n"
    "    (drop fuzz_noop)\n" + rehash_marker, 1)
dep_mut = cross / "gmap_dep_mut.anl"
dep_mut.write_text(gmap_mut_text)
lib_dep = cross / "gmap_lib_depmut.anl"
lib_dep_text = lib_text.replace(f"{ANLS}/gmap.anl", str(dep_mut), 1)
if lib_dep_text == lib_text:
    fail("failed to point lib copy at mutated gmap.anl")
lib_dep.write_text(lib_dep_text)
rdep = run("check", lib_dep)
if (rdep.returncode != 0 or rdep.stderr or
        b"check ok: gmap_cross_lib" not in rdep.stdout):
    fail("std.gmap template mutation check failed", rdep.stdout, rdep.stderr)
rdep_chk = run("anh", "--check", lib_anh, lib_dep)
dep_err = rdep_chk.stderr.decode("utf-8", "replace")
if rdep_chk.returncode != 1:
    fail("std.gmap template change --check expected rc=1",
         f"rc={rdep_chk.returncode}", dep_err)
for needle in ("anh check failed:", "template function std__gmap__rehash:",
               "(fuzz_noop u64)"):
    if needle not in dep_err:
        fail(f"std.gmap template change --check missing {needle!r}",
             dep_err)
dep_err_lines = dep_err.strip().splitlines()
print("anh std.gmap template change:", dep_err_lines[0])
print("anh std.gmap template change symbol:", dep_err_lines[1][:120])

cross_src = cross / "gmap_cross_main.anl"
cross_src_text = f'''(anl 1
  (module gmap_cross_main)
  (import "{lib_src}" (only map_get hash_any eq_any))
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut GMapRemove new put remove clear rehash
          contains_h get_or_h len_h capacity_h free))
  (import "{ANLS}/io.anl" (only println_u64))
  (fn main
    (params) (ret u32) (effects io alloc)
    (call println_u64
      (cast wrap u64
        (call (inst map_get u64 u32)
          (const u64 7) (const u32 42) (const u32 9))))
    (call println_u64
      (cast wrap u64
        (call (inst map_get u8 u8)
          (const u8 3) (const u8 9) (const u8 1))))
    (let m0 (call (inst new u64 u32)))
    (let r1 (call (inst put u64 u32) m0
      (const u64 7) (const u32 42)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok1 (get r1 ok))
    (let had1 (get r1 had))
    (let old1 (get r1 old))
    (let m1 (get r1 map))
    (drop r1)
    (call println_u64 (select ok1 (const u64 1) (const u64 0)))
    (call println_u64 (select had1 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old1))
    (let h1 (get m1 buf))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h1 (const u64 7) (const u32 0)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h1 (const u64 7)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h1 (const u64 8)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64 (call (inst len_h u64 u32) h1))
    (call println_u64 (call (inst capacity_h u64 u32) h1))
    (let r2 (call (inst put u64 u32) m1
      (const u64 7) (const u32 43)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok2 (get r2 ok))
    (let had2 (get r2 had))
    (let old2 (get r2 old))
    (let m2 (get r2 map))
    (drop r2)
    (call println_u64 (select ok2 (const u64 1) (const u64 0)))
    (call println_u64 (select had2 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old2))
    (let h2 (get m2 buf))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h2 (const u64 7) (const u32 0)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))))
    (let r3 (call (inst put u64 u32) m2
      (const u64 8) (const u32 99)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok3 (get r3 ok))
    (let had3 (get r3 had))
    (let old3 (get r3 old))
    (let m3 (get r3 map))
    (drop r3)
    (call println_u64 (select ok3 (const u64 1) (const u64 0)))
    (call println_u64 (select had3 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old3))
    (let h3 (get m3 buf))
    (call println_u64 (call (inst len_h u64 u32) h3))
    (let r4 (call (inst remove u64 u32) m3
      (const u64 7)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let ok4 (get r4 ok))
    (let had4 (get r4 had))
    (let old4 (get r4 old))
    (let m4 (get r4 map))
    (drop r4)
    (call println_u64 (select ok4 (const u64 1) (const u64 0)))
    (call println_u64 (select had4 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old4))
    (let h4 (get m4 buf))
    (call println_u64 (call (inst len_h u64 u32) h4))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h4 (const u64 7)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h4 (const u64 8)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h4 (const u64 8) (const u32 0)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))))
    (let m5 (call (inst rehash u64 u32) m4 (const u64 16)
      (fnref (inst hash_any u64)) (fnref (inst eq_any u64))))
    (let h5 (get m5 buf))
    (call println_u64 (call (inst len_h u64 u32) h5))
    (call println_u64 (call (inst capacity_h u64 u32) h5))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h5 (const u64 8) (const u32 0)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))))
    (let m6 (call (inst clear u64 u32) m5))
    (let h6 (get m6 buf))
    (call println_u64 (call (inst len_h u64 u32) h6))
    (call println_u64 (call (inst capacity_h u64 u32) h6))
    (call println_u64
      (select
        (call (inst contains_h u64 u32) h6 (const u64 8)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))
        (const u64 1) (const u64 0)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h u64 u32) h6 (const u64 8) (const u32 0)
          (fnref (inst hash_any u64)) (fnref (inst eq_any u64)))))
    (call (inst free u64 u32) m6)
    (return (const u32 0))))
'''
cross_src.write_text(cross_src_text)
cross_expected = (
    b"42\n9\n1\n0\n0\n42\n1\n0\n1\n8\n1\n1\n42\n43\n"
    b"1\n0\n0\n2\n1\n1\n43\n1\n0\n1\n99\n1\n16\n99\n0\n16\n0\n0\n"
)
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gmap_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gmap_cross_main"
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

# Deleting std.gmap put template from .anh triggers missing-template
# E_TYPE_INVALID [INTERFACE] on both anh --check and consumer build.
anh_lines = lib_anh.read_text().splitlines(keepends=True)
kept_anh_lines = [ln for ln in anh_lines
                  if "(fn std__gmap__put (type-params (K V))" not in ln]
if len(kept_anh_lines) != len(anh_lines) - 1:
    fail("failed to delete std__gmap__put template entry",
         f"before={len(anh_lines)} after={len(kept_anh_lines)}")
missing_anh = cross / "gmap_lib_missing.anh"
missing_anh.write_text("".join(kept_anh_lines))
rmiss = run("anh", "--check", missing_anh, lib_src)
miss_err = rmiss.stderr.decode("utf-8", "replace")
if rmiss.returncode != 1:
    fail("missing template --check expected rc=1",
         f"rc={rmiss.returncode}", miss_err)
miss_needles = (
    "anh check failed:",
    "template function std__gmap__put: missing in interface",
    "E_TYPE_INVALID [INTERFACE] generic template for "
    "gmap_cross_lib.std__gmap__put<K,V> is missing from interface",
)
for needle in miss_needles:
    if needle not in miss_err:
        fail(f"missing template --check missing {needle!r}", miss_err)
miss_err_lines = miss_err.strip().splitlines()
print("anh missing std.gmap template:", miss_err_lines[0])
print("anh missing std.gmap template diagnostic:", miss_err_lines[-1])

missdir = cross / "missing_lib"
missdir.mkdir()
miss_lib_src = missdir / "gmap_lib.anl"
miss_lib_src.write_text(lib_text)
(missdir / "gmap_lib.anh").write_text("".join(kept_anh_lines))
miss_src = cross / "gmap_missing_main.anl"
miss_src.write_text(cross_src_text.replace(str(lib_src),
                                          str(miss_lib_src), 1))
missclean = cross / "missing_clean"
missclean.mkdir()
miss_exe = missclean / "gmap_missing"
rmiss_build = run("build", miss_src, "-o", miss_exe, cwd=missclean)
miss_build_err = rmiss_build.stderr.decode("utf-8", "replace")
if rmiss_build.returncode != 1:
    fail("consumer build with missing template expected rc=1",
         f"rc={rmiss_build.returncode}", miss_build_err)
for needle in ("interface mismatch:", "gmap_lib.anh",
               "E_TYPE_INVALID [INTERFACE]", "generic template for",
               "std__gmap__put", "missing from interface"):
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
    "(fn std__gmap__rehash (type-params (K V)) "
    "(params (v (std__gmap__GMap K V)) (new_cap u64)"
)
if orig_anh_text.count(rehash_sig_needle) != 1:
    fail("failed to locate std__gmap__rehash signature in .anh",
         f"count={orig_anh_text.count(rehash_sig_needle)}")
tampered_text = orig_anh_text.replace(
    rehash_sig_needle,
    "(fn std__gmap__rehash (type-params (K V)) "
    "(params (v (std__gmap__GMap K V)) (new_cap u32)", 1)
if tampered_text == orig_anh_text:
    fail("failed to construct tampered .anh copy")
tamperdir = cross / "tamper_lib"
tamperdir.mkdir()
tamp_lib_src = tamperdir / "gmap_lib.anl"
tamp_lib_src.write_text(lib_text)
(tamperdir / "gmap_lib.anh").write_text(tampered_text)
tamp_src = cross / "gmap_tampered_main.anl"
tamp_src.write_text(cross_src_text.replace(str(lib_src),
                                          str(tamp_lib_src), 1))
tampclean = cross / "tamper_clean"
tampclean.mkdir()
tamp_exe = tampclean / "gmap_tampered"
rtamp = run("build", tamp_src, "-o", tamp_exe, cwd=tampclean)
tamp_err = rtamp.stderr.decode("utf-8", "replace")
if rtamp.returncode != 1:
    fail("tampered .anh build expected rc=1",
         f"rc={rtamp.returncode}", tamp_err)
for needle in ("interface mismatch:", "gmap_lib.anh",
               "template function std__gmap__rehash:", "(new_cap u32)"):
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
for needle in ("gmap_5F_5Fput__", "gmap_5F_5Fremove__",
               "gmap_5F_5Fclear__", "gmap_5F_5Frehash__",
               "gmap_5F_5Fcontains_5Fh__", "gmap_5F_5Fget_5For_5Fh__",
               "map_5Fget__", "hash_5Fany__", "eq_5Fany__"):
    if not any(needle in sym for sym in csyms):
        fail(f"cross emit-llvm missing symbol {needle}")
print(f"cross emit-llvm sha256 run1={ch1} run2={ch2} identical=yes")

# Negative diagnostics probes.
probes = []
probes.append((
    "omitted inst put",
    f'''(anl 1 (module gmap_bad_inst)
  (import "{ANLS}/gmap.anl" (only GMap new put free))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call put m (const u64 1) (const u32 2)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (call (inst free u64 u32) m)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "has type parameters; use (call (inst",
     "std__gmap__put"),
))
probes.append((
    "wrong key type",
    f'''(anl 1 (module gmap_bad_key)
  (import "{ANLS}/gmap.anl" (only GMap new put free))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst put u64 u32) m
      (const u32 1) (const u32 2) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (call (inst free u64 u32) m)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "wrong value type",
    f'''(anl 1 (module gmap_bad_val)
  (import "{ANLS}/gmap.anl" (only GMap new put free))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst put u64 u32) m
      (const u64 1) (const u64 2) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (call (inst free u64 u32) m)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "wrong fallback type",
    f'''(anl 1 (module gmap_bad_fb)
  (import "{ANLS}/gmap.anl" (only GMap new get_or))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let x (call (inst get_or u64 u32) m
      (const u64 1) (const u64 9) (fnref hash_u64) (fnref eq_u64)))
    (drop x)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash io effect",
    f'''(anl 1 (module gmap_bad_hash_io)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_io (params (k u64)) (ret u64) (effects io)
    (println "x") (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects io alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_io) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq alloc effect",
    f'''(anl 1 (module gmap_bad_eq_alloc)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_alloc (params (a u64) (b u64)) (ret bool) (effects alloc)
    (drop a) (drop b) (return (const bool false)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq_alloc)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash two params",
    f'''(anl 1 (module gmap_bad_hash2)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash2 (params (a u64) (b u64)) (ret u64) (effects) (return a))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash2) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq one param",
    f'''(anl 1 (module gmap_bad_eq1)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq1 (params (a u64)) (ret bool) (effects) (return (eq a a)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq1)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq three params",
    f'''(anl 1 (module gmap_bad_eq3)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq3 (params (a u64) (b u64) (c u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq3)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "hash returns u32",
    f'''(anl 1 (module gmap_bad_hash_ret)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_r (params (k u64)) (ret u32) (effects) (return (const u32 1)))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_r) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "eq returns u64",
    f'''(anl 1 (module gmap_bad_eq_ret)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_r (params (a u64) (b u64)) (ret u64) (effects) (return a))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq_r)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID", "call argument type mismatch"),
))
probes.append((
    "type-arg arity put",
    f'''(anl 1 (module gmap_bad_targs)
  (import "{ANLS}/gmap.anl" (only GMap new put))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst put u64) m
      (const u64 1) (const u32 2) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH", "expects 2 type arguments, got 1"),
))
probes.append((
    "type-arg arity new",
    f'''(anl 1 (module gmap_bad_targs_new)
  (import "{ANLS}/gmap.anl" (only GMap new))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64)))
    (drop m)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH", "expects 2 type arguments, got 1"),
))
probes.append((
    "type GMap one arg",
    f'''(anl 1 (module gmap_bad_ty1)
  (import "{ANLS}/gmap.anl" (only GMap))
  (fn take (params (m (GMap u64))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gmap__GMap expects 2 type arguments, got 1"),
))
probes.append((
    "type GMap three args",
    f'''(anl 1 (module gmap_bad_ty3)
  (import "{ANLS}/gmap.anl" (only GMap))
  (fn take (params (m (GMap u8 u32 u64))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "type std__gmap__GMap expects 2 type arguments, got 3"),
))
probes.append((
    "type-arg arity three",
    f'''(anl 1 (module gmap_bad_targs3)
  (import "{ANLS}/gmap.anl" (only GMap new put))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst put u64 u32 u8) m
      (const u64 1) (const u32 2) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_TYPE_MISMATCH",
     "function std__gmap__put expects 2 type arguments, got 3"),
))
probes.append((
    "pure caller new effect mismatch",
    f'''(anl 1 (module gmap_bad_effect_new)
  (import "{ANLS}/gmap.anl" (only GMap new))
  (fn pure_new (params) (ret (GMap u64 u32)) (effects)
    (return (call (inst new u64 u32))))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call pure_new))
    (drop m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller put effect mismatch",
    f'''(anl 1 (module gmap_bad_effect_put)
  (import "{ANLS}/gmap.anl" (only GMap GMapPut new put))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_put
    (params (v (GMap u64 u32)) (k u64) (val u32)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GMapPut u64 u32)) (effects)
    (return (call (inst put u64 u32) v k val h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call pure_put m (const u64 1) (const u32 2)
      (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller contains_h effect mismatch",
    f'''(anl 1 (module gmap_bad_effect_ch)
  (import "{ANLS}/gmap.anl" (only GMap new contains_h free))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_ch
    (params (h i64) (k u64)
      (hv (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret bool) (effects)
    (return (call (inst contains_h u64 u32) h k hv e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let h (get m buf))
    (let c (call pure_ch h (const u64 1)
      (fnref hash_u64) (fnref eq_u64)))
    (drop c)
    (call (inst free u64 u32) m)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "moved map after put",
    f'''(anl 1 (module gmap_bad_moved_put)
  (import "{ANLS}/gmap.anl" (only GMap new put len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst put u64 u32) m
      (const u64 1) (const u32 2) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let n (call (inst len u64 u32) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "moved map after contains",
    f'''(anl 1 (module gmap_bad_moved_contains)
  (import "{ANLS}/gmap.anl" (only GMap new contains len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (drop c)
    (let n (call (inst len u64 u32) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "bare generic hash function value",
    f'''(anl 1 (module gmap_bad_generic_hash)
  (import "{ANLS}/gmap.anl" (only GMap new contains))
  (fn hash_generic
    (type-params (T))
    (params (k T)) (ret u64) (effects)
    (return (cast wrap u64 k)))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let c (call (inst contains u64 u32) m
      (const u64 1) (fnref hash_generic) (fnref eq_u64)))
    (drop c)
    (return (const u32 0))))
''',
    ("E_TYPE_INVALID",
     "generic function hash_generic cannot be used as a function value"),
))
probes.append((
    "moved map after remove",
    f'''(anl 1 (module gmap_bad_moved_remove)
  (import "{ANLS}/gmap.anl" (only GMap new remove len))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let r (call (inst remove u64 u32) m
      (const u64 1) (fnref hash_u64) (fnref eq_u64)))
    (drop r)
    (let n (call (inst len u64 u32) m))
    (drop n)
    (return (const u32 0))))
''',
    ("E_INIT_READ", "use of moved local"),
))
probes.append((
    "fn type declares type params",
    f'''(anl 1 (module gmap_bad_fn_type_params)
  (import "{ANLS}/gmap.anl" (only GMap new put))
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
    "unknown type Nope in GMap",
    f'''(anl 1 (module gmap_bad_unknown_type)
  (import "{ANLS}/gmap.anl" (only GMap))
  (fn take (params (m (GMap Nope u64))) (ret unit) (effects)
    (drop m) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (return (const u32 0))))
''',
    ("E_UNKNOWN_NAME", "unknown type Nope"),
))
probes.append((
    "loan conflict alias handle contains_h",
    f'''(anl 1 (module gmap_bad_loan_alias)
  (import "{ANLS}/gvec.anl" (only Vec (new gvnew) push get_ref))
  (import "{ANLS}/gmap.anl" (only GMap new contains_h))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn main (params) (ret u32) (effects alloc io)
    (let v (call (inst gvnew u64)))
    (let v1 (call (inst push u64) v (const u64 11)))
    (let x (with-vec-ref v1 (const u64 0) (r)
      (do
        (let h (get v1 buf))
        (let c (call (inst contains_h u64 u32) h (const u64 1)
          (fnref hash_u64) (fnref eq_u64)))
        (drop c)
        (deref r))
      (const u64 0)))
    (drop x) (drop v1)
    (return (const u32 0))))
''',
    ("E_LOAN_CONFLICT [V5]",
     "cannot mutate alias handle while a borrowed element reference is live"),
))
probes.append((
    "pure caller remove effect mismatch",
    f'''(anl 1 (module gmap_bad_effect_remove)
  (import "{ANLS}/gmap.anl" (only GMap GMapRemove new remove))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_remove
    (params (v (GMap u64 u32)) (k u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GMapRemove u64 u32)) (effects)
    (return (call (inst remove u64 u32) v k h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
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
    f'''(anl 1 (module gmap_bad_effect_clear)
  (import "{ANLS}/gmap.anl" (only GMap new clear))
  (fn pure_clear
    (params (v (GMap u64 u32)))
    (ret (GMap u64 u32)) (effects)
    (return (call (inst clear u64 u32) v)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let m2 (call pure_clear m))
    (drop m2)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
probes.append((
    "pure caller rehash effect mismatch",
    f'''(anl 1 (module gmap_bad_effect_rehash)
  (import "{ANLS}/gmap.anl" (only GMap new rehash))
  (fn hash_u64 (params (k u64)) (ret u64) (effects) (return k))
  (fn eq_u64 (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b)))
  (fn pure_rehash
    (params (v (GMap u64 u32)) (new_cap u64)
      (h (fn (params u64) (ret u64) (effects)))
      (e (fn (params u64 u64) (ret bool) (effects))))
    (ret (GMap u64 u32)) (effects)
    (return (call (inst rehash u64 u32) v new_cap h e)))
  (fn main (params) (ret u32) (effects alloc)
    (let m (call (inst new u64 u32)))
    (let m2 (call pure_rehash m (const u64 16)
      (fnref hash_u64) (fnref eq_u64)))
    (drop m2)
    (return (const u32 0))))
''',
    ("E_EFFECT_MISMATCH",
     "operation effect is not allowed by function declaration"),
))
for idx, (label, text, needles) in enumerate(probes):
    probe = tmp / f"gmap_probe_{idx}.anl"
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
if "## `std.gmap`" not in stdlib_doc.read_text():
    fail("docs/STDLIB.md missing std.gmap section")
print("STDLIB docs identical and std.gmap documented")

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
        "std.gmap" not in mcp_text):
    fail("mcp/anlang_mcp.py module count/listing not updated")
skill_text = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
if "std.gmap" not in skill_text:
    fail(".claude/skills/anlang/SKILL.md missing std.gmap")
sync_res = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_sync.py")],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if (sync_res.returncode != 0 or
        f"{expected_count} stdlib modules".encode() not in sync_res.stdout):
    fail("sync check failed", sync_res.stdout, sync_res.stderr)
print(f"sync check ok: 18 MCP tools, 7 resources, {expected_count} stdlib modules")

print("gmap smoke ok")
