#!/usr/bin/env python3
"""Verify std.strmap arena-segment slot storage on interpreter and native backends.

Covers STDLIB_MEM.md stage 10(d2):
  * one 16 MiB std.mem arena segment up to 524288 slots, two segments at
    1048576 slots (second handle in header offset 56);
  * slot offsets 32 + local*32 with segment selection at slot 524288;
  * arena magic/version/capacity/length validation and duplicate/forged handle
    rejection in valid, with no payload/header modification on rejection;
  * rehash/clear failure paths leave the map and backing buffers unchanged;
  * unchanged keys buffer behavior, growth/compaction and public API.
"""
import os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLS = ROOT / "anlang" / "lib" / "std"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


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


ANL_SOURCE = f'''(anl 1 (module strmap_arena_test)
  (import "{ANLS}/strmap.anl"
    (only new len put get_or contains remove clear free rehash
          max_cap seg_slots slot_size magic seg_payload hash_of tag_of
          (valid strmap_valid)))
  (import "{ANLS}/mem.anl"
    (only arena_new arena_free (valid mem_valid)))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/string.anl" (only format_u64 concat println_string))

  (fn arena_magic
    (params) (ret u64) (effects)
    (return (const u64 4705782555407626289)))

  (fn check_arena
    (params (a i64) (payload u64)) (ret unit) (effects alloc abort)
    (call assert_true (gt a (const i64 0)))
    (call assert_true (bytes.is_live a))
    (call assert_true (call mem_valid a))
    (call assert_eq_u64 (bytes.load_u64_le a (const u64 0) (const u64 0))
      (call arena_magic))
    (call assert_eq_u64 (bytes.load_u64_le a (const u64 8) (const u64 0))
      (const u64 1))
    (call assert_eq_u64 (bytes.load_u64_le a (const u64 16) (const u64 0))
      payload)
    (call assert_eq_u64 (bytes.len a) (add (const u64 32) payload))
    (return (const unit)))

  (fn test_helpers
    (params) (ret unit) (effects io alloc abort)
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call seg_slots) (const u64 524288))
    (call assert_eq_u64 (call slot_size) (const u64 32))
    (call assert_eq_u64 (call magic) (const u64 6004514694953447473))
    (call assert_eq_u64 (call seg_payload (const u64 8)) (const u64 256))
    (call assert_eq_u64 (call seg_payload (const u64 524288))
      (const u64 16777216))
    (call assert_eq_u64 (call seg_payload (const u64 1048576))
      (const u64 16777216))
    (call println_string "helpers ok")
    (return (const unit)))

  (fn test_single_segment
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (gt m (const i64 0)))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 8) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 16) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 0))
      (const u64 0))
    (let s1u (bytes.load_u64_le m (const u64 32) (const u64 0)))
    (let ku (bytes.load_u64_le m (const u64 40) (const u64 0)))
    (let kl (bytes.load_u64_le m (const u64 48) (const u64 999)))
    (let s2u (bytes.load_u64_le m (const u64 56) (const u64 999)))
    (let s1 (cast wrap i64 s1u))
    (let keys (cast wrap i64 ku))
    (call assert_true (gt s1 (const i64 0)))
    (call assert_true (gt keys (const i64 0)))
    (call assert_true (ne s1 m))
    (call assert_true (ne keys m))
    (call assert_true (ne keys s1))
    (call assert_true (bytes.is_live keys))
    (call assert_eq_u64 s2u (const u64 0))
    (call assert_eq_u64 kl (const u64 0))
    (call assert_eq_u64 (bytes.len keys) (const u64 0))
    (call check_arena s1 (const u64 256))
    (call assert_true (call strmap_valid m))

    (call assert_true (call put m "alpha" (const i64 11)))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 11))
    (call assert_true (call contains m "alpha"))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 0))
      (const u64 5))
    (call assert_eq_u64 (bytes.len keys) (const u64 5))
    (call assert_eq_u64
      (cast wrap u64 (bytes.get_u8 keys (const u64 0) (const u32 0)))
      (const u64 97))
    (call assert_eq_u64
      (cast wrap u64 (bytes.get_u8 keys (const u64 4) (const u32 0)))
      (const u64 97))
    (call assert_true (call strmap_valid m))
    (call free m)
    (call assert_false (bytes.is_live m))
    (call assert_false (bytes.is_live s1))
    (call assert_false (bytes.is_live keys))
    (call println_string "single-segment ok")
    (return (const unit)))

  (fn test_boundary_caps
    (params) (ret unit) (effects io alloc abort)
    (call assert_eq_i64 (call new (const u64 1048577)) (const i64 0))
    (call assert_eq_i64 (call new (const u64 18446744073709551615))
      (const i64 0))

    ; exactly one segment at the 524288-slot boundary
    (let a (call new (const u64 524288)))
    (call assert_true (gt a (const i64 0)))
    (call assert_eq_u64 (bytes.load_u64_le a (const u64 8) (const u64 0))
      (const u64 524288))
    (call assert_eq_u64 (bytes.load_u64_le a (const u64 56) (const u64 999))
      (const u64 0))
    (let a1 (cast wrap i64
      (bytes.load_u64_le a (const u64 32) (const u64 0))))
    (call check_arena a1 (const u64 16777216))
    (call assert_true (call strmap_valid a))
    (call assert_true (call put a "one" (const i64 1)))
    (call assert_eq_i64 (call get_or a "one" (const i64 -1)) (const i64 1))
    (call free a)

    ; 524289 slots rounds up to 1048576 and uses two 16 MiB arena segments
    (let b (call new (const u64 524289)))
    (call assert_true (gt b (const i64 0)))
    (call assert_eq_u64 (bytes.load_u64_le b (const u64 8) (const u64 0))
      (const u64 1048576))
    (let b1u (bytes.load_u64_le b (const u64 32) (const u64 0)))
    (let bk (bytes.load_u64_le b (const u64 40) (const u64 0)))
    (let b2u (bytes.load_u64_le b (const u64 56) (const u64 0)))
    (call assert_true (gt b1u (const u64 0)))
    (call assert_true (gt b2u (const u64 0)))
    (call assert_false (eq b1u b2u))
    (call assert_false (eq b1u (cast wrap u64 b)))
    (call assert_false (eq b2u (cast wrap u64 b)))
    (call assert_false (eq b1u bk))
    (call assert_false (eq b2u bk))
    (call assert_true (bytes.is_live (cast wrap i64 bk)))
    (call check_arena (cast wrap i64 b1u) (const u64 16777216))
    (call check_arena (cast wrap i64 b2u) (const u64 16777216))
    (call assert_true (call strmap_valid b))
    (call assert_true (call put b "two" (const i64 2)))
    (call assert_eq_i64 (call get_or b "two" (const i64 -1)) (const i64 2))
    (call free b)
    (call assert_false (bytes.is_live (cast wrap i64 b1u)))
    (call assert_false (bytes.is_live (cast wrap i64 b2u)))
    (call assert_false (bytes.is_live (cast wrap i64 bk)))
    (call assert_false (bytes.is_live b))
    (call println_string "boundary-caps ok")
    (return (const unit)))

  (fn test_slot_layout
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 1048576)))
    (call assert_true (gt m (const i64 0)))
    (let i (const u64 0))
    (let lowkey "")
    (let lowslot (const u64 0))
    (let highkey "")
    (let highslot (const u64 0))
    (while (and (lt i (const u64 128))
                (or (eq (str.len lowkey) (const u64 0))
                    (eq (str.len highkey) (const u64 0)))) (do
      (let key (call concat "seg" (call format_u64 i)))
      (let slot (band (call tag_of (call hash_of key)) (const u64 1048575)))
      (if (and (lt slot (const u64 524288))
               (eq (str.len lowkey) (const u64 0)))
        (do (set lowkey key) (set lowslot slot))
        (do))
      (if (and (ge slot (const u64 524288))
               (eq (str.len highkey) (const u64 0)))
        (do (set highkey key) (set highslot slot))
        (do))
      (set i (add i (const u64 1)))))
    (call assert_true (gt (str.len lowkey) (const u64 0)))
    (call assert_true (gt (str.len highkey) (const u64 0)))
    (call assert_true (lt lowslot (const u64 524288)))
    (call assert_true (ge highslot (const u64 524288)))

    (call assert_true (call put m lowkey (const i64 101)))
    (call assert_true (call put m highkey (const i64 202)))
    (call assert_eq_i64 (call get_or m lowkey (const i64 -1)) (const i64 101))
    (call assert_eq_i64 (call get_or m highkey (const i64 -1))
      (const i64 202))
    (call assert_eq_u64 (call len m) (const u64 2))

    (let s1 (cast wrap i64
      (bytes.load_u64_le m (const u64 32) (const u64 0))))
    (let s2 (cast wrap i64
      (bytes.load_u64_le m (const u64 56) (const u64 0))))
    (let llen (str.len lowkey))
    (let hlen (str.len highkey))
    (let loff (add (const u64 32) (mul lowslot (const u64 32))))
    (let hlocal (sub highslot (const u64 524288)))
    (let hoff (add (const u64 32) (mul hlocal (const u64 32))))
    (call assert_eq_u64 (bytes.load_u64_le s1 loff (const u64 0))
      (call tag_of (call hash_of lowkey)))
    (call assert_eq_u64
      (bytes.load_u64_le s1 (add loff (const u64 8)) (const u64 0))
      (const u64 0))
    (call assert_eq_u64
      (bytes.load_u64_le s1 (add loff (const u64 16)) (const u64 0))
      llen)
    (call assert_eq_u64
      (bytes.load_u64_le s1 (add loff (const u64 24)) (const u64 0))
      (const u64 101))
    (call assert_eq_u64 (bytes.load_u64_le s2 hoff (const u64 0))
      (call tag_of (call hash_of highkey)))
    (call assert_eq_u64
      (bytes.load_u64_le s2 (add hoff (const u64 8)) (const u64 0))
      llen)
    (call assert_eq_u64
      (bytes.load_u64_le s2 (add hoff (const u64 16)) (const u64 0))
      hlen)
    (call assert_eq_u64
      (bytes.load_u64_le s2 (add hoff (const u64 24)) (const u64 0))
      (const u64 202))

    (call assert_true (call remove m highkey))
    (call assert_eq_u64 (bytes.load_u64_le s2 hoff (const u64 0))
      (const u64 1))
    (call assert_false (call contains m highkey))
    (call assert_eq_i64 (call get_or m highkey (const i64 -2)) (const i64 -2))

    (call assert_true (call clear m))
    (call assert_eq_u64 (bytes.load_u64_le s1 loff (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le s2 hoff (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 16) (const u64 9))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 9))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 9))
      (const u64 0))
    (call assert_true (call strmap_valid m))
    (call free m)
    (call println_string "slot-layout ok")
    (return (const unit)))

  (fn test_keys_behavior
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (let keys (cast wrap i64
      (bytes.load_u64_le m (const u64 40) (const u64 0))))
    (let oldseg (cast wrap i64
      (bytes.load_u64_le m (const u64 32) (const u64 0))))
    (call assert_true (call put m "alpha" (const i64 1)))
    (call assert_eq_u64 (bytes.len keys) (const u64 5))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 0))
      (const u64 5))
    (call assert_true (call put m "beta" (const i64 2)))
    (call assert_eq_u64 (bytes.len keys) (const u64 9))
    (call assert_true (call put m "alpha" (const i64 3)))
    (call assert_eq_u64 (bytes.len keys) (const u64 9))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 0))
      (const u64 9))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 3))

    (let bb (bytes.new (const u64 8)))
    (call assert_true (bytes.set_len bb (const u64 3)))
    (call assert_true (bytes.set_u8 bb (const u64 0) (const u32 65)))
    (call assert_true (bytes.set_u8 bb (const u64 1) (const u32 0)))
    (call assert_true (bytes.set_u8 bb (const u64 2) (const u32 66)))
    (let bin (bytes.slice_to_string bb (const u64 0) (const u64 3)))
    (bytes.free bb)
    (call assert_true (call put m bin (const i64 4)))
    (call assert_true (call contains m bin))
    (call assert_eq_i64 (call get_or m bin (const i64 -1)) (const i64 4))
    (call assert_true (call put m "caf\\u{{e9}}" (const i64 5)))
    (call assert_eq_i64 (call get_or m "caf\\u{{e9}}" (const i64 -1))
      (const i64 5))

    (call assert_true (call remove m "beta"))
    (call assert_eq_u64 (bytes.len keys) (const u64 17))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 0))
      (const u64 17))
    (call assert_true (call put m "beta" (const i64 22)))
    (call assert_eq_u64 (call len m) (const u64 4))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 22))
    (let before (bytes.len keys))
    (call assert_true (call rehash m (const u64 8)))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 3))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 22))
    (call assert_eq_i64 (call get_or m bin (const i64 -1)) (const i64 4))
    (call assert_eq_i64 (call get_or m "caf\\u{{e9}}" (const i64 -1))
      (const i64 5))
    (let nk (cast wrap i64
      (bytes.load_u64_le m (const u64 40) (const u64 0))))
    (let nkl (bytes.load_u64_le m (const u64 48) (const u64 0)))
    (call assert_true (ne nk keys))
    (call assert_false (bytes.is_live keys))
    (call assert_eq_u64 (bytes.len nk) nkl)
    (call assert_true (lt nkl before))

    (call assert_true (call clear m))
    (call assert_eq_u64 (bytes.len nk) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 48) (const u64 9))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 16) (const u64 9))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 24) (const u64 9))
      (const u64 0))
    (call assert_true (bytes.is_live nk))
    (call assert_true (call put m "z" (const i64 9)))
    (call assert_eq_i64 (call get_or m "z" (const i64 -1)) (const i64 9))
    (call free m)
    (call assert_false (bytes.is_live oldseg))
    (call println_string "keys ok")
    (return (const unit)))

  (fn test_rehash_transition
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (call put m "alpha" (const i64 1)))
    (call assert_true (call put m "beta" (const i64 2)))
    (let oldseg (cast wrap i64
      (bytes.load_u64_le m (const u64 32) (const u64 0))))
    (let oldkeys (cast wrap i64
      (bytes.load_u64_le m (const u64 40) (const u64 0))))
    (call assert_true (call rehash m (const u64 16)))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 8) (const u64 0))
      (const u64 16))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 56) (const u64 9))
      (const u64 0))
    (call assert_false (bytes.is_live oldseg))
    (call assert_false (bytes.is_live oldkeys))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 1))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 2))
    (call assert_true (call strmap_valid m))

    ; invalid rehash arguments must leave header and all buffers unchanged
    (let s1 (cast wrap i64
      (bytes.load_u64_le m (const u64 32) (const u64 0))))
    (let keys (cast wrap i64
      (bytes.load_u64_le m (const u64 40) (const u64 0))))
    (let hsnap (bytes.to_string m))
    (let s1snap (bytes.to_string s1))
    (let ksnap (bytes.to_string keys))
    (call assert_false (call rehash m (const u64 7)))
    (call assert_false (call rehash m (const u64 12)))
    (call assert_false (call rehash m (const u64 1048577)))
    (call assert_false (call rehash (const i64 0) (const u64 16)))
    (call assert_true (str.eq (bytes.to_string m) hsnap))
    (call assert_true (str.eq (bytes.to_string s1) s1snap))
    (call assert_true (str.eq (bytes.to_string keys) ksnap))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 1))

    ; single segment to two segments at max capacity
    (call assert_true (call rehash m (const u64 1048576)))
    (call assert_eq_u64 (bytes.load_u64_le m (const u64 8) (const u64 0))
      (const u64 1048576))
    (let ns1 (cast wrap i64
      (bytes.load_u64_le m (const u64 32) (const u64 0))))
    (let ns2 (cast wrap i64
      (bytes.load_u64_le m (const u64 56) (const u64 0))))
    (call check_arena ns1 (const u64 16777216))
    (call check_arena ns2 (const u64 16777216))
    (call assert_true (ne ns1 ns2))
    (call assert_false (bytes.is_live s1))
    (call assert_false (bytes.is_live keys))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1)) (const i64 1))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 2))
    (call assert_true (call strmap_valid m))
    (call free m)
    (call assert_false (bytes.is_live ns1))
    (call assert_false (bytes.is_live ns2))
    (call println_string "rehash-transition ok")
    (return (const unit)))

  (fn corrupt_one
    (params (m i64) (seg i64) (keys i64) (off u64) (bad u64) (good u64))
    (ret unit) (effects alloc abort)
    (call assert_true (bytes.store_u64_le m off bad))
    (let hs (bytes.to_string m))
    (let ss (bytes.to_string seg))
    (let ks (bytes.to_string keys))
    (call assert_false (call strmap_valid m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -55))
      (const i64 -55))
    (call assert_false (call contains m "alpha"))
    (call assert_false (call put m "alpha" (const i64 8)))
    (call assert_false (call put m "beta" (const i64 9)))
    (call assert_false (call remove m "alpha"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (str.eq (bytes.to_string m) hs))
    (call assert_true (str.eq (bytes.to_string seg) ss))
    (call assert_true (str.eq (bytes.to_string keys) ks))
    (call assert_true (bytes.store_u64_le m off good))
    (call assert_true (call strmap_valid m))
    (call assert_eq_u64 (call len m) (const u64 1))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1))
      (const i64 7))
    (return (const unit)))

  (fn corrupt_arena_field
    (params (m i64) (seg i64) (keys i64) (off u64) (bad u64))
    (ret unit) (effects alloc abort)
    (let good (bytes.load_u64_le seg off (const u64 0)))
    (let hs (bytes.to_string m))
    (let ks (bytes.to_string keys))
    (call assert_true (bytes.store_u64_le seg off bad))
    (let ss (bytes.to_string seg))
    (call assert_false (call strmap_valid m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -9))
      (const i64 -9))
    (call assert_false (call contains m "alpha"))
    (call assert_false (call put m "alpha" (const i64 9)))
    (call assert_false (call remove m "alpha"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (str.eq (bytes.to_string m) hs))
    (call assert_true (str.eq (bytes.to_string seg) ss))
    (call assert_true (str.eq (bytes.to_string keys) ks))
    (call assert_true (bytes.store_u64_le seg off good))
    (call assert_true (call strmap_valid m))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1))
      (const i64 7))
    (return (const unit)))

  (fn test_corrupt
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 8)))
    (call assert_true (call put m "alpha" (const i64 7)))
    (let s1u (bytes.load_u64_le m (const u64 32) (const u64 0)))
    (let ku (bytes.load_u64_le m (const u64 40) (const u64 0)))
    (let s1 (cast wrap i64 s1u))
    (let keys (cast wrap i64 ku))
    (let hself (cast wrap u64 m))
    (let klen (bytes.len keys))
    (let badneg (const u64 9223372036854775808))

    ; 64-byte outer header fields: magic/cap/cnt/tomb/seg1/keys/keylen/seg2
    (call corrupt_one m s1 keys (const u64 0) (const u64 123)
      (call magic))
    (call corrupt_one m s1 keys (const u64 8) (const u64 7)
      (const u64 8))
    (call corrupt_one m s1 keys (const u64 8) (const u64 16)
      (const u64 8))
    (call corrupt_one m s1 keys (const u64 8) (const u64 1048577)
      (const u64 8))
    (call corrupt_one m s1 keys (const u64 8) (const u64 524288)
      (const u64 8))
    (call corrupt_one m s1 keys (const u64 16) (const u64 9)
      (const u64 1))
    (call corrupt_one m s1 keys (const u64 24) (const u64 9)
      (const u64 0))
    (call corrupt_one m s1 keys (const u64 24) (const u64 8)
      (const u64 0))
    (call corrupt_one m s1 keys (const u64 32) (const u64 0) s1u)
    (call corrupt_one m s1 keys (const u64 32) hself s1u)
    (call corrupt_one m s1 keys (const u64 32) ku s1u)
    (call corrupt_one m s1 keys (const u64 32) badneg s1u)
    (call corrupt_one m s1 keys (const u64 40) (const u64 0) ku)
    (call corrupt_one m s1 keys (const u64 40) hself ku)
    (call corrupt_one m s1 keys (const u64 40) s1u ku)
    (call corrupt_one m s1 keys (const u64 40) badneg ku)
    (call corrupt_one m s1 keys (const u64 48) (const u64 0) klen)
    (call corrupt_one m s1 keys (const u64 48) (add klen (const u64 1))
      klen)
    (call corrupt_one m s1 keys (const u64 56) s1u (const u64 0))
    (call corrupt_one m s1 keys (const u64 56) ku (const u64 0))

    ; forged segment handles: non-arena bytes, wrong payload cap, bad magic,
    ; bad version, truncated arena length, used > cap
    (let plain (bytes.new (const u64 288)))
    (call assert_true (bytes.set_len plain (const u64 288)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 plain) s1u)
    (bytes.free plain)
    (let wrong (call arena_new (const u64 512)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 wrong) s1u)
    (call assert_true (call arena_free wrong))
    (let badmagic (call arena_new (const u64 256)))
    (call assert_true (bytes.store_u64_le badmagic (const u64 0)
      (const u64 123)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 badmagic) s1u)
    (call assert_true (bytes.store_u64_le badmagic (const u64 0)
      (call arena_magic)))
    (call assert_true (call arena_free badmagic))
    (let badver (call arena_new (const u64 256)))
    (call assert_true (bytes.store_u64_le badver (const u64 8)
      (const u64 2)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 badver) s1u)
    (call assert_true (bytes.store_u64_le badver (const u64 8)
      (const u64 1)))
    (call assert_true (call arena_free badver))
    (let badlen (call arena_new (const u64 256)))
    (call assert_true (bytes.truncate badlen (const u64 280)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 badlen) s1u)
    (call assert_true (bytes.set_len badlen (const u64 288)))
    (call assert_true (call arena_free badlen))
    (let usedbad (call arena_new (const u64 256)))
    (call assert_true (bytes.store_u64_le usedbad (const u64 24)
      (const u64 257)))
    (call corrupt_one m s1 keys (const u64 32) (cast wrap u64 usedbad) s1u)
    (call assert_true (bytes.store_u64_le usedbad (const u64 24)
      (const u64 0)))
    (call assert_true (call arena_free usedbad))

    ; arena header corruption of the live segment itself
    (call corrupt_arena_field m s1 keys (const u64 0) (const u64 123))
    (call corrupt_arena_field m s1 keys (const u64 8) (const u64 2))
    (call corrupt_arena_field m s1 keys (const u64 16) (const u64 512))
    (call corrupt_arena_field m s1 keys (const u64 24) (const u64 257))
    (let ssnap (bytes.to_string s1))
    (call assert_true (bytes.truncate s1 (const u64 280)))
    (call assert_false (call strmap_valid m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_false (call put m "alpha" (const i64 1)))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (bytes.set_len s1 (const u64 288)))
    (call assert_true (bytes.copy_from_str s1 (const u64 0) ssnap
      (const u64 0) (const u64 288)))
    (call assert_true (call strmap_valid m))
    (call assert_eq_i64 (call get_or m "alpha" (const i64 -1))
      (const i64 7))
    (call assert_true (call put m "beta" (const i64 8)))
    (call assert_eq_i64 (call get_or m "beta" (const i64 -1)) (const i64 8))
    (call free m)
    (call println_string "corrupt ok")
    (return (const unit)))

  (fn corrupt_two
    (params (m i64) (off u64) (bad u64) (good u64))
    (ret unit) (effects alloc abort)
    (call assert_true (bytes.store_u64_le m off bad))
    (let hsnap (bytes.to_string m))
    (call assert_false (call strmap_valid m))
    (call assert_eq_u64 (call len m) (const u64 0))
    (call assert_eq_i64 (call get_or m "two" (const i64 -77))
      (const i64 -77))
    (call assert_false (call contains m "two"))
    (call assert_false (call put m "x" (const i64 1)))
    (call assert_false (call remove m "two"))
    (call assert_false (call clear m))
    (call assert_false (call rehash m (const u64 16)))
    (call free m)
    (call assert_true (str.eq (bytes.to_string m) hsnap))
    (call assert_true (bytes.store_u64_le m off good))
    (call assert_true (call strmap_valid m))
    (call assert_eq_i64 (call get_or m "two" (const i64 0))
      (const i64 22))
    (return (const unit)))

  (fn test_two_segment_corrupt
    (params) (ret unit) (effects io alloc abort)
    (let m (call new (const u64 1048576)))
    (call assert_true (call put m "two" (const i64 22)))
    (let s1u (bytes.load_u64_le m (const u64 32) (const u64 0)))
    (let ku (bytes.load_u64_le m (const u64 40) (const u64 0)))
    (let s2u (bytes.load_u64_le m (const u64 56) (const u64 0)))
    (let hself (cast wrap u64 m))
    (call corrupt_two m (const u64 56) (const u64 0) s2u)
    (call corrupt_two m (const u64 56) s1u s2u)
    (call corrupt_two m (const u64 56) hself s2u)
    (call corrupt_two m (const u64 56) ku s2u)
    (call corrupt_two m (const u64 32) s2u s1u)
    (call corrupt_two m (const u64 32) (const u64 0) s1u)
    (call corrupt_two m (const u64 32) hself s1u)
    (call corrupt_two m (const u64 32) ku s1u)
    (call corrupt_two m (const u64 40) s2u ku)
    (call corrupt_two m (const u64 40) s1u ku)
    (call free m)
    (call println_string "two-segment-corrupt ok")
    (return (const unit)))

  (fn test_failure_atomic
    (params) (ret unit) (effects io alloc abort)
    ; Forged header with a dead keys handle: valid rejects it and clear/free
    ; must not touch the header or slot arena.
    (let a (call arena_new (const u64 256)))
    (call assert_true (gt a (const i64 0)))
    (let dead (bytes.new (const u64 16)))
    (bytes.free dead)
    (let fh (bytes.new (const u64 64)))
    (call assert_true (bytes.set_len fh (const u64 64)))
    (call assert_true (bytes.store_u64_le fh (const u64 0) (call magic)))
    (call assert_true (bytes.store_u64_le fh (const u64 8) (const u64 8)))
    (call assert_true (bytes.store_u64_le fh (const u64 16) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 24) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 32)
      (cast wrap u64 a)))
    (call assert_true (bytes.store_u64_le fh (const u64 40)
      (cast wrap u64 dead)))
    (call assert_true (bytes.store_u64_le fh (const u64 48) (const u64 0)))
    (call assert_true (bytes.store_u64_le fh (const u64 56) (const u64 0)))
    (let fhs (bytes.to_string fh))
    (let as (bytes.to_string a))
    (call assert_false (call strmap_valid fh))
    (call assert_eq_u64 (call len fh) (const u64 0))
    (call assert_false (call put fh "k" (const i64 1)))
    (call assert_eq_i64 (call get_or fh "k" (const i64 5)) (const i64 5))
    (call assert_false (call contains fh "k"))
    (call assert_false (call remove fh "k"))
    (call assert_false (call clear fh))
    (call assert_false (call rehash fh (const u64 16)))
    (call free fh)
    (call assert_true (str.eq (bytes.to_string fh) fhs))
    (call assert_true (str.eq (bytes.to_string a) as))

    ; Live keys handle but forged keylen mismatch: valid rejects, clear leaves
    ; the arena payload and header untouched.
    (let livek (bytes.new (const u64 16)))
    (call assert_true (bytes.store_u64_le fh (const u64 40)
      (cast wrap u64 livek)))
    (call assert_true (bytes.store_u64_le fh (const u64 48) (const u64 1)))
    (let fhs2 (bytes.to_string fh))
    (call assert_false (call strmap_valid fh))
    (call assert_false (call clear fh))
    (call assert_false (call put fh "key" (const i64 1)))
    (call free fh)
    (call assert_true (str.eq (bytes.to_string fh) fhs2))
    (call assert_true (str.eq (bytes.to_string a) as))
    (bytes.free livek)
    (bytes.free fh)
    (call assert_true (call arena_free a))
    (call println_string "failure-atomic ok")
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call test_helpers)
    (call test_single_segment)
    (call test_boundary_caps)
    (call test_slot_layout)
    (call test_keys_behavior)
    (call test_rehash_transition)
    (call test_corrupt)
    (call test_two_segment_corrupt)
    (call test_failure_atomic)
    (call println_string "STRMAP_ARENA_OK")
    (return (const u32 0)))
)
'''

expected = (
    "helpers ok\n"
    "single-segment ok\n"
    "boundary-caps ok\n"
    "slot-layout ok\n"
    "keys ok\n"
    "rehash-transition ok\n"
    "corrupt ok\n"
    "two-segment-corrupt ok\n"
    "failure-atomic ok\n"
    "STRMAP_ARENA_OK\n"
).encode()

tmp = Path(tempfile.mkdtemp(prefix="anlstrmaparena-"))
src = tmp / "strmap_arena.anl"
src.write_text(ANL_SOURCE)

ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr, ri.stdout)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
out = ri.stdout
if out == expected + b"0\n":
    out = expected
if out != expected:
    fail("interpreter stdout mismatch", f"expected:\n{expected.decode()}",
         f"got:\n{ri.stdout.decode()}", ri.stderr)

exe = tmp / "strmap_arena"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                    cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE)
if rb.returncode != 0:
    fail("native build failed", rb.stderr, rb.stdout)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
if rn.returncode != 0:
    fail("native executable failed", f"rc={rn.returncode}", rn.stderr,
         rn.stdout)
check_sanitizer("native", rn.stderr)
if rn.stderr:
    fail("native executable wrote stderr", rn.stderr)
if rn.stdout != expected:
    fail("native stdout mismatch", f"expected:\n{expected.decode()}",
         f"got:\n{rn.stdout.decode()}")
if out.splitlines() != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         out.decode(), rn.stdout.decode())
print("interpreter/native output match (exact lines)")
print(rn.stdout.decode(), end="")
print("native ASan/LSan: clean")
