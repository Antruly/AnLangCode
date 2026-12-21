#!/usr/bin/env python3
"""Verify std.gmap generic GMap<K, V> module (stage A) on interpreter and native."""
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
    (let before (call snapshot_bytes h6 (const u64 320)))
    (let r7 (call (inst put u64 u32) m6
      (const u64 70) (const u32 700)
      (fnref hash_zero_u64) (fnref eq_u64)))
    (let ok7 (get r7 ok))
    (let had7 (get r7 had))
    (let old7 (get r7 old))
    (let m7 (get r7 map))
    (drop r7)
    (let h7 (get m7 buf))
    (let after7 (call snapshot_bytes h7 (const u64 320)))
    (let same7
      (call same_bytes before after7 (const u64 0) (const u64 320)))
    (call assert_false ok7)
    (call assert_false had7)
    (call assert_eq_u64 (cast wrap u64 old7) (const u64 0))
    (call assert_eq_i64 h7 h6)
    (call assert_true same7)
    (call assert_eq_u64 (call (inst len_h u64 u32) h7) (const u64 6))
    (call assert_eq_u64 (get m7 len) (const u64 6))
    (call assert_eq_u64
      (bytes.load_u64_le h7 (const u64 16) (const u64 0)) (const u64 6))
    (println "full")
    (call println_u64 (select ok7 (const u64 1) (const u64 0)))
    (call println_u64 (select had7 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old7))
    (drop old7)
    (call println_u64 (call (inst len_h u64 u32) h7))
    (call println_u64 (call (inst capacity_h u64 u32) h7))
    (call println_u64 (select same7 (const u64 1) (const u64 0)))
    (bytes.free before)
    (bytes.free after7)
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
    (call assert_eq_u64 (call (inst len_h u64 u32) h8) (const u64 6))
    (call assert_eq_u64 (get m8 len) (const u64 6))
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
    (call (inst check_slot_tail u64 u32) h8 (const u64 8))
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
    (let bf (call snapshot_bytes h6 (const u64 320)))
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
    (let af (call snapshot_bytes h7 (const u64 320)))
    (let sf (call same_bytes bf af (const u64 0) (const u64 320)))
    (call assert_false ok7)
    (call assert_false had7)
    (call assert_eq_u64 (cast wrap u64 old7) (const u64 0))
    (call assert_true sf)
    (call assert_eq_u64 (call (inst len_h u64 u32) h7) (const u64 8))
    (println "full")
    (call println_u64 (select ok7 (const u64 1) (const u64 0)))
    (call println_u64 (select had7 (const u64 1) (const u64 0)))
    (call println_u64 (cast wrap u64 old7))
    (call println_u64 (call (inst len_h u64 u32) h7))
    (call println_u64 (select sf (const u64 1) (const u64 0)))
    (drop old7)
    (bytes.free bf)
    (bytes.free af)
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
    "full", "0", "0", "0", "6", "8", "1",
    "over", "1", "1", "300", "6",
    "chain", "100", "200", "333", "400", "500", "600", "999", "0",
    "lowbit", "11", "22", "33", "44", "55", "66", "0",
    "collision ok",
    "states",
    "unknown", "2", "1", "66",
    "tomb", "1", "1", "0", "99", "0",
    "full", "0", "0", "0", "8", "1",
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
    "gmap smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgmap-"))
src = tmp / "gmap_smoke.anl"
src.write_text(f'''(anl 1 (module gmap_smoke_test)
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut new len_h capacity_h len capacity
          contains contains_h get_or get_or_h put free max_cap initial_cap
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
  (fn main
    (params) (ret u32) (effects io alloc abort)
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
    "(fn std__gmap__new (type-params (K V))",
    "(fn std__gmap__put (type-params (K V))",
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
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gmap_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gmap_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gmap_cross_main)
  (import "{lib_src}" (only map_get hash_any eq_any))
  (import "{ANLS}/gmap.anl"
    (only GMap GMapPut new put contains_h get_or_h len_h capacity_h free))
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
    (call (inst free u64 u32) m2)
    (return (const u32 0))))
''')
cross_expected = b"42\n9\n1\n0\n0\n42\n1\n0\n1\n8\n1\n1\n42\n43\n"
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
for needle in ("gmap_5F_5Fput__", "map_5Fget__", "hash_5Fany__",
               "eq_5Fany__"):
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

# Sync gate: docs/STDLIB.md copies are byte-identical and module count is 55.
stdlib_doc = ROOT / "docs" / "STDLIB.md"
sub_doc = ROOT / "anlang" / "docs" / "STDLIB.md"
if stdlib_doc.read_bytes() != sub_doc.read_bytes():
    fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
if "## `std.gmap`" not in stdlib_doc.read_text():
    fail("docs/STDLIB.md missing std.gmap section")
print("STDLIB docs identical and std.gmap documented")

mods = sorted(f.name for f in ANLS.glob("*.anl"))
if len(mods) != 55:
    fail("expected 55 stdlib modules", f"got {len(mods)}: {mods}")
readme_text = (ROOT / "README.md").read_text()
readme_cn_text = (ROOT / "README.zh-CN.md").read_text()
if "7 resources, 55 stdlib modules" not in readme_text:
    fail("README.md sync-test sample not updated to 55")
if "7 resources, 55 stdlib modules" not in readme_cn_text:
    fail("README.zh-CN.md sync-test sample not updated to 55")
mcp_text = (ROOT / "mcp" / "anlang_mcp.py").read_text()
if ("List 55 standard library modules" not in mcp_text or
        "std.gmap" not in mcp_text):
    fail("mcp/anlang_mcp.py module count/listing not updated")
skill_text = (ROOT / ".claude" / "skills" / "anlang" / "SKILL.md").read_text()
if "std.gmap" not in skill_text:
    fail(".claude/skills/anlang/SKILL.md missing std.gmap")
sync_res = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_sync.py")],
    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if (sync_res.returncode != 0 or
        b"55 stdlib modules" not in sync_res.stdout):
    fail("sync check failed", sync_res.stdout, sync_res.stderr)
print("sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules")

print("gmap smoke ok")
