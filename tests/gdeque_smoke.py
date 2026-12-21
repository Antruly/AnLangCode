#!/usr/bin/env python3
"""Verify std.gdeque generic Deque<T> module on interpreter and native backends."""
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


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(*args, cwd=ROOT, env=None):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env)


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


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def split_interp(stdout, expected):
    if stdout == expected + b"0\n":
        return stdout.splitlines()[:-1]
    if stdout == expected:
        return stdout.splitlines()
    return None


ANLS = ROOT / "anlang" / "lib" / "std"
module_text = (ANLS / "gdeque.anl").read_text()
for forbidden in ("unsafe", "ptr."):
    if forbidden in module_text:
        fail(f"gdeque.anl contains forbidden token {forbidden!r}")
print("gdeque.anl source check: no unsafe/ptr.* tokens")

# ---------------------------------------------------------------------------
# Expected stdout.
# ---------------------------------------------------------------------------
expected_lines = [
    "helpers",
    "1048576", "8", "24",
    "true", "true", "true", "false",
    "7", "0", "7",
    "24", "36", "80",
    "helpers ok",
]
for label, base, fb in [
    ("u8", 10, 200),
    ("u32", 1000, 3000000000),
    ("u64", 100000, 9000000000000),
]:
    expected_lines.extend([
        label,
        "init", "0", "8", str(fb),
        "back8", "8", "8", str(base), str(base + 7), str(fb),
        "back9", "9", "16", str(base + 8), str(base + 4),
        "wrap", "17", "32",
    ])
    order = [base + 10, base + 11, base + 12]
    order.extend(base + i for i in range(9))
    order.extend(base + i for i in range(13, 18))
    expected_lines.extend(str(x) for x in order)
    expected_lines.extend([
        str(fb),
        "wrapapi", "17", "32", str(base + 2), str(base + 17),
        "frontgrow", "9", "16", "15",
    ])
    expected_lines.extend(str(base + 38 - i) for i in range(9))
    expected_lines.extend([
        str(fb),
        "frontapi", "9", "16",
        "basic ok",
    ])
expected_lines.extend([
    "grow_direct",
    "true", "16", "2", "10", "20", "99",
    "grow_direct ok",
    "u16", "sentinel ok",
    "invalid", "invalid ok",
    "forged", "forged ok",
    "mismatch", "mismatch ok",
    "bounds", "bounds ok",
    "gdeque smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

# ---------------------------------------------------------------------------
# AnLang smoke program.
# ---------------------------------------------------------------------------
tmp = Path(tempfile.mkdtemp(prefix="anlgdeque-"))
src = tmp / "gdeque_smoke.anl"
body = f'''(anl 1 (module gdeque_smoke_test)
  (import "{ANLS}/gdeque.anl"
    (only Deque new len_h capacity_h get_or_h len capacity get_or
          push_back push_front free max_cap initial_cap header_len
          supported slot_of elem_offset valid grow_h invalid))
  (import "{ANLS}/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ANLS}/io.anl" (only println_u64 println_bool))

  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64) (hd u64)) (ret (Deque T)) (effects)
    (return
      (make (Deque T)
        (field buf h)
        (field len n)
        (field cap c)
        (field head hd))))

  (fn check_fields
    (type-params (T))
    (params (v (Deque T)) (eb i64) (el u64) (ec u64) (eh u64))
    (ret unit) (effects alloc abort)
    (call assert_eq_i64 (get v buf) eb)
    (call assert_eq_u64 (get v len) el)
    (call assert_eq_u64 (get v cap) ec)
    (call assert_eq_u64 (get v head) eh)
    (drop v)
    (return (const unit)))

  (fn buf_sum
    (params (h i64) (off u64) (end u64)) (ret u64) (effects alloc)
    (if (ge off end) (do (return (const u64 0))) (do))
    (let b (cast wrap u64 (bytes.get_u8 h off (const u32 0))))
    (return
      (add b
        (call buf_sum h (add off (const u64 1)) end))))

  (fn fill_back
    (type-params (T))
    (params (v (Deque T)) (n u64) (val u64)) (ret (Deque T))
    (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push_back T) v (cast wrap T val)))
    (return
      (call (inst fill_back T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  (fn fill_front
    (type-params (T))
    (params (v (Deque T)) (n u64) (val u64)) (ret (Deque T))
    (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push_front T) v (cast wrap T val)))
    (return
      (call (inst fill_front T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  (fn check_type
    (type-params (T))
    (params (label string) (base u64) (fb T))
    (ret unit) (effects io alloc abort)
    (println label)
    (let sz (sizeof T))
    (let d0 (call (inst new T)))
    (let h0 (get d0 buf))
    (call assert_true (gt h0 (const i64 0)))
    (call assert_eq_u64 (bytes.len h0)
      (add (call header_len) (mul (const u64 8) sz)))
    (call assert_true (call (inst valid T) h0))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 8) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le h0 (const u64 16) (const u64 0))
      (const u64 0))
    (println "init")
    (call println_u64 (call (inst len_h T) h0))
    (call println_u64 (call (inst capacity_h T) h0))
    (call assert_eq_u64
      (call (inst len T) (call (inst snap T) h0 (const u64 0)
        (const u64 8) (const u64 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity T) (call (inst snap T) h0 (const u64 0)
        (const u64 8) (const u64 0)))
      (const u64 8))
    (call println_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h0 (const u64 0) (const u64 8) (const u64 0))
          (const u64 0) fb)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h0 (const u64 0) fb))
      (cast wrap u64 fb))
    (drop d0)

    ; Fill cap 8 with push_back, then push_back once more to grow 8 -> 16.
    (let d1 (call (inst new T)))
    (let d1a (call (inst fill_back T) d1 (const u64 8) base))
    (let h1a (get d1a buf))
    (call assert_eq_u64 (call (inst len_h T) h1a) (const u64 8))
    (call assert_eq_u64 (call (inst capacity_h T) h1a) (const u64 8))
    (println "back8")
    (call println_u64 (call (inst len_h T) h1a))
    (call println_u64 (call (inst capacity_h T) h1a))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h1a (const u64 0) fb)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h T) h1a (const u64 7) fb)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or_h T) h1a (const u64 8) fb)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h T) h1a (const u64 7) fb))
      (add base (const u64 7)))
    (let d1b
      (call (inst push_back T) d1a
        (cast wrap T (add base (const u64 8)))))
    (let h1b (get d1b buf))
    (call assert_eq_u64 (call (inst len_h T) h1b) (const u64 9))
    (call assert_eq_u64 (call (inst capacity_h T) h1b) (const u64 16))
    (call assert_eq_u64 (bytes.load_u64_le h1b (const u64 16) (const u64 0))
      (const u64 0))
    (println "back9")
    (call println_u64 (call (inst len_h T) h1b))
    (call println_u64 (call (inst capacity_h T) h1b))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h1b (const u64 8) fb)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h1b (const u64 9) (const u64 16)
            (const u64 0))
          (const u64 4) fb)))

    ; Interleave push_front and push_back across the ring boundary, then
    ; trigger the wrap-around grow path (head + len > cap).
    (let d2
      (call (inst push_front T) d1b
        (cast wrap T (add base (const u64 12)))))
    (let d3
      (call (inst push_front T) d2
        (cast wrap T (add base (const u64 11)))))
    (let d4
      (call (inst push_front T) d3
        (cast wrap T (add base (const u64 10)))))
    (let d5
      (call (inst push_back T) d4
        (cast wrap T (add base (const u64 13)))))
    (let d6
      (call (inst push_back T) d5
        (cast wrap T (add base (const u64 14)))))
    (let d7
      (call (inst push_back T) d6
        (cast wrap T (add base (const u64 15)))))
    (let d8
      (call (inst push_back T) d7
        (cast wrap T (add base (const u64 16)))))
    (let h8 (get d8 buf))
    (call assert_eq_u64 (call (inst len_h T) h8) (const u64 16))
    (call assert_eq_u64 (call (inst capacity_h T) h8) (const u64 16))
    (let d9
      (call (inst push_back T) d8
        (cast wrap T (add base (const u64 17)))))
    (let h9 (get d9 buf))
    (call assert_eq_u64 (call (inst len_h T) h9) (const u64 17))
    (call assert_eq_u64 (call (inst capacity_h T) h9) (const u64 32))
    (call assert_eq_u64 (bytes.load_u64_le h9 (const u64 16) (const u64 0))
      (const u64 0))
    (println "wrap")
    (call println_u64 (call (inst len_h T) h9))
    (call println_u64 (call (inst capacity_h T) h9))
    (call (inst print_index T) h9 (const u64 0) fb)
    (call (inst print_index T) h9 (const u64 1) fb)
    (call (inst print_index T) h9 (const u64 2) fb)
    (call (inst print_index T) h9 (const u64 3) fb)
    (call (inst print_index T) h9 (const u64 4) fb)
    (call (inst print_index T) h9 (const u64 5) fb)
    (call (inst print_index T) h9 (const u64 6) fb)
    (call (inst print_index T) h9 (const u64 7) fb)
    (call (inst print_index T) h9 (const u64 8) fb)
    (call (inst print_index T) h9 (const u64 9) fb)
    (call (inst print_index T) h9 (const u64 10) fb)
    (call (inst print_index T) h9 (const u64 11) fb)
    (call (inst print_index T) h9 (const u64 12) fb)
    (call (inst print_index T) h9 (const u64 13) fb)
    (call (inst print_index T) h9 (const u64 14) fb)
    (call (inst print_index T) h9 (const u64 15) fb)
    (call (inst print_index T) h9 (const u64 16) fb)
    (call (inst print_index T) h9 (const u64 17) fb)
    (println "wrapapi")
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h9 (const u64 17) (const u64 32)
          (const u64 0)))
      (const u64 17))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h9 (const u64 17) (const u64 32)
          (const u64 0)))
      (const u64 32))
    (call println_u64 (call (inst len_h T) h9))
    (call println_u64 (call (inst capacity_h T) h9))
    (call println_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h9 (const u64 17) (const u64 32)
            (const u64 0))
          (const u64 5) fb)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h9 (const u64 17) (const u64 32)
            (const u64 0))
          (const u64 16) fb)))

    ; push_front growth from a full head=0 ring.
    (let f1 (call (inst new T)))
    (let f2 (call (inst fill_front T) f1 (const u64 8)
      (add base (const u64 30))))
    (let f3
      (call (inst push_front T) f2
        (cast wrap T (add base (const u64 38)))))
    (let hf3 (get f3 buf))
    (call assert_eq_u64 (call (inst len_h T) hf3) (const u64 9))
    (call assert_eq_u64 (call (inst capacity_h T) hf3) (const u64 16))
    (call assert_eq_u64 (bytes.load_u64_le hf3 (const u64 16) (const u64 0))
      (const u64 15))
    (println "frontgrow")
    (call println_u64 (call (inst len_h T) hf3))
    (call println_u64 (call (inst capacity_h T) hf3))
    (call println_u64 (get f3 head))
    (call (inst print_index T) hf3 (const u64 0) fb)
    (call (inst print_index T) hf3 (const u64 1) fb)
    (call (inst print_index T) hf3 (const u64 2) fb)
    (call (inst print_index T) hf3 (const u64 3) fb)
    (call (inst print_index T) hf3 (const u64 4) fb)
    (call (inst print_index T) hf3 (const u64 5) fb)
    (call (inst print_index T) hf3 (const u64 6) fb)
    (call (inst print_index T) hf3 (const u64 7) fb)
    (call (inst print_index T) hf3 (const u64 8) fb)
    (call (inst print_index T) hf3 (const u64 9) fb)
    (println "frontapi")
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) hf3 (const u64 9) (const u64 16)
          (const u64 15)))
      (const u64 9))
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) hf3 (const u64 9) (const u64 16)
          (const u64 15)))
      (const u64 16))
    (call println_u64 (call (inst len_h T) hf3))
    (call println_u64 (call (inst capacity_h T) hf3))
    (call (inst free T) f3)
    (call (inst free T) d9)
    (println "basic ok")
    (return (const unit)))

  (fn print_index
    (type-params (T))
    (params (h i64) (idx u64) (fb T)) (ret unit) (effects io alloc)
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h idx fb)))
    (return (const unit)))

  (fn check_helpers
    (params) (ret unit) (effects io alloc abort)
    (println "helpers")
    (call println_u64 (call max_cap))
    (call println_u64 (call initial_cap))
    (call println_u64 (call header_len))
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 8))
    (call assert_eq_u64 (call header_len) (const u64 24))
    (call assert_true (call (inst supported u8)))
    (call println_bool (call (inst supported u8)))
    (call println_bool (call (inst supported u32)))
    (call println_bool (call (inst supported u64)))
    (call assert_true (call (inst supported u32)))
    (call assert_true (call (inst supported u64)))
    (call assert_false (call (inst supported u16)))
    (call println_bool (call (inst supported u16)))
    (call assert_eq_u64
      (call slot_of (const u64 8) (const u64 6) (const u64 1))
      (const u64 7))
    (call println_u64
      (call slot_of (const u64 8) (const u64 6) (const u64 1)))
    (call assert_eq_u64
      (call slot_of (const u64 8) (const u64 7) (const u64 1))
      (const u64 0))
    (call println_u64
      (call slot_of (const u64 8) (const u64 7) (const u64 1)))
    (call assert_eq_u64
      (call slot_of (const u64 8) (const u64 7) (const u64 8))
      (const u64 7))
    (call println_u64
      (call slot_of (const u64 8) (const u64 7) (const u64 8)))
    (call assert_eq_u64 (call (inst elem_offset u8) (const u64 0))
      (const u64 24))
    (call println_u64 (call (inst elem_offset u8) (const u64 0)))
    (call assert_eq_u64 (call (inst elem_offset u32) (const u64 3))
      (const u64 36))
    (call println_u64 (call (inst elem_offset u32) (const u64 3)))
    (call assert_eq_u64 (call (inst elem_offset u64) (const u64 7))
      (const u64 80))
    (call println_u64 (call (inst elem_offset u64) (const u64 7)))
    (println "helpers ok")
    (return (const unit)))

  (fn check_grow_direct
    (params) (ret unit) (effects io alloc abort)
    (println "grow_direct")
    (let g0 (call (inst new u64)))
    (let g1 (call (inst push_front u64) g0 (const u64 20)))
    (let g2 (call (inst push_front u64) g1 (const u64 10)))
    (let hg (get g2 buf))
    (drop g2)
    ; head=6, len=2: head + len <= cap exercises the non-wrap shift.
    (call assert_eq_u64 (bytes.load_u64_le hg (const u64 16) (const u64 0))
      (const u64 6))
    (let gok (call (inst grow_h u64) hg))
    (call assert_true gok)
    (call println_bool gok)
    (call assert_eq_u64 (call (inst capacity_h u64) hg)
      (const u64 16))
    (call assert_eq_u64 (call (inst len_h u64) hg) (const u64 2))
    (call assert_eq_u64 (bytes.load_u64_le hg (const u64 16) (const u64 0))
      (const u64 0))
    (call println_u64 (call (inst capacity_h u64) hg))
    (call println_u64 (call (inst len_h u64) hg))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h u64) hg (const u64 0)
        (const u64 99))))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h u64) hg (const u64 1)
        (const u64 99))))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h u64) hg (const u64 2)
        (const u64 99))))
    (call (inst free u64)
      (call (inst snap u64) hg (const u64 2) (const u64 16)
        (const u64 0)))
    (println "grow_direct ok")
    (return (const unit)))

  (fn check_u16
    (params) (ret unit) (effects io alloc abort)
    (println "u16")
    (let s0 (call (inst new u16)))
    (call (inst check_fields u16) s0 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (let inv (call (inst invalid u16)))
    (call (inst check_fields u16) inv (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (call assert_eq_u64 (call (inst len_h u16) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) (const i64 0))
      (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u16) (const i64 0) (const u64 0)
          (const u16 77)))
      (const u64 77))
    (call assert_false (call (inst valid u16) (const i64 0)))
    (let s1
      (call (inst push_back u16) (call (inst snap u16) (const i64 0)
        (const u64 0) (const u64 0) (const u64 0)) (const u16 5)))
    (call (inst check_fields u16) s1 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (let s2
      (call (inst push_front u16) (call (inst snap u16) (const i64 0)
        (const u64 0) (const u64 0) (const u64 0)) (const u16 5)))
    (call (inst check_fields u16) s2 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (call assert_eq_u64
      (call (inst len u16)
        (call (inst snap u16) (const i64 0) (const u64 0) (const u64 0)
          (const u64 0)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u16)
        (call (inst snap u16) (const i64 0) (const u64 0) (const u64 0)
          (const u64 0)))
      (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or u16)
          (call (inst snap u16) (const i64 0) (const u64 0)
            (const u64 0) (const u64 0))
          (const u64 0) (const u16 77)))
      (const u64 77))
    (call (inst free u16)
      (call (inst snap u16) (const i64 0) (const u64 0) (const u64 0)
        (const u64 0)))
    (println "sentinel ok")
    (return (const unit)))

  (fn check_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid")
    (call assert_eq_u64 (call (inst len_h u64) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst len_h u64) (const i64 -1))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) (const i64 -1))
      (const u64 0))
    (call assert_eq_u64
      (call (inst get_or_h u64) (const i64 0) (const u64 0)
        (const u64 4321))
      (const u64 4321))
    (call assert_eq_u64
      (call (inst get_or_h u64) (const i64 -1) (const u64 0)
        (const u64 4322))
      (const u64 4322))
    (call assert_false (call (inst valid u64) (const i64 0)))
    (call assert_false (call (inst valid u64) (const i64 -1)))
    (let z0 (call (inst invalid u64)))
    (call (inst check_fields u64) z0 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (let z1
      (call (inst push_back u64)
        (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)
          (const u64 0))
        (const u64 9)))
    (call (inst check_fields u64) z1 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (let z2
      (call (inst push_front u64)
        (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)
          (const u64 0))
        (const u64 9)))
    (call (inst check_fields u64) z2 (const i64 0) (const u64 0) (const u64 0)
      (const u64 0))
    (let z3 (call (inst invalid u64)))
    (call assert_eq_u64 (call (inst len u64) z3) (const u64 0))
    (let z4 (call (inst invalid u64)))
    (call assert_eq_u64 (call (inst capacity u64) z4) (const u64 0))
    (let z5 (call (inst invalid u64)))
    (call assert_eq_u64
      (call (inst get_or u64) z5 (const u64 0) (const u64 55))
      (const u64 55))
    (call (inst free u64)
      (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)
        (const u64 0)))
    (call (inst free u64)
      (call (inst snap u64) (const i64 -1) (const u64 0) (const u64 0)
        (const u64 0)))
    (println "invalid ok")
    (return (const unit)))

  (fn forged_header
    (params (cap u64) (n u64) (head u64) (total u64))
    (ret i64) (effects alloc)
    (let h (bytes.new total))
    (if (le h (const i64 0)) (do (return h)) (do))
    (let ok (bytes.set_len h total))
    (if (not ok) (do (bytes.free h) (return (const i64 0))) (do))
    (let s1 (bytes.store_u64_le h (const u64 0) cap))
    (let s2 (bytes.store_u64_le h (const u64 8) n))
    (let s3 (bytes.store_u64_le h (const u64 16) head))
    (return h))

  (fn check_forged
    (params) (ret unit) (effects io alloc abort)
    (println "forged")
    ; cap above max_cap.
    (let b1 (bytes.new (const u64 24)))
    (let t1 (bytes.set_len b1 (const u64 24)))
    (let a1 (bytes.store_u64_le b1 (const u64 0) (const u64 1048577)))
    (let a2 (bytes.store_u64_le b1 (const u64 8) (const u64 0)))
    (let a3 (bytes.store_u64_le b1 (const u64 16) (const u64 0)))
    (let s1 (call buf_sum b1 (const u64 0) (const u64 24)))
    (call assert_false (call (inst valid u64) b1))
    (call assert_eq_u64 (call (inst len_h u64) b1) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) b1) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u64) b1 (const u64 0)
        (const u64 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b1 (const u64 0) (const u64 24)) s1)
    (bytes.free b1)

    ; Non-power-of-two capacity with exact byte length.
    (let b2 (bytes.new (const u64 48)))
    (let t2 (bytes.set_len b2 (const u64 48)))
    (let c1 (bytes.store_u64_le b2 (const u64 0) (const u64 3)))
    (let c2 (bytes.store_u64_le b2 (const u64 8) (const u64 0)))
    (let c3 (bytes.store_u64_le b2 (const u64 16) (const u64 0)))
    (let s2 (call buf_sum b2 (const u64 0) (const u64 48)))
    (call assert_false (call (inst valid u64) b2))
    (call assert_eq_u64 (call (inst len_h u64) b2) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) b2) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u64) b2 (const u64 0)
        (const u64 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b2 (const u64 0) (const u64 48)) s2)
    (bytes.free b2)

    ; len > cap.
    (let b3 (call forged_header (const u64 4) (const u64 5)
      (const u64 0) (const u64 28)))
    (let s3 (call buf_sum b3 (const u64 0) (const u64 28)))
    (call assert_false (call (inst valid u8) b3))
    (call assert_eq_u64 (call (inst len_h u8) b3) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u8) b3) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) b3 (const u64 0)
        (const u8 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b3 (const u64 0) (const u64 28)) s3)
    (bytes.free b3)

    ; head >= cap.
    (let b4 (call forged_header (const u64 4) (const u64 1)
      (const u64 4) (const u64 28)))
    (let s4 (call buf_sum b4 (const u64 0) (const u64 28)))
    (call assert_false (call (inst valid u8) b4))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) b4 (const u64 0)
        (const u8 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b4 (const u64 0) (const u64 28)) s4)
    (bytes.free b4)

    ; Wrong byte length: too short (header length 20) and too long (32).
    (let b5 (call forged_header (const u64 4) (const u64 0)
      (const u64 0) (const u64 20)))
    (let s5 (call buf_sum b5 (const u64 0) (const u64 20)))
    (call assert_false (call (inst valid u8) b5))
    (call assert_eq_u64 (call (inst len_h u8) b5) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u8) b5) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) b5 (const u64 0)
        (const u8 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b5 (const u64 0) (const u64 20)) s5)
    (bytes.free b5)

    (let b6 (call forged_header (const u64 4) (const u64 0)
      (const u64 0) (const u64 32)))
    (let s6 (call buf_sum b6 (const u64 0) (const u64 32)))
    (call assert_false (call (inst valid u8) b6))
    (call assert_eq_u64 (call (inst len_h u8) b6) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u8) b6) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) b6 (const u64 0)
        (const u8 9)))
      (const u64 9))
    (call assert_eq_u64 (call buf_sum b6 (const u64 0) (const u64 32)) s6)
    (bytes.free b6)

    ; Too-short header (< 24 bytes).
    (let b7 (bytes.new (const u64 8)))
    (let t7 (bytes.set_len b7 (const u64 8)))
    (call assert_false (call (inst valid u64) b7))
    (call assert_eq_u64 (call (inst len_h u64) b7) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u64) b7) (const u64 0))
    (bytes.free b7)

    ; Forged u16-looking header is still rejected by unsupported<T>.
    (let b8 (call forged_header (const u64 4) (const u64 1)
      (const u64 0) (const u64 32)))
    (call assert_false (call (inst valid u16) b8))
    (call assert_eq_u64 (call (inst len_h u16) b8) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) b8) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u16) b8 (const u64 0)
        (const u16 77)))
      (const u64 77))
    (let s8 (call buf_sum b8 (const u64 0) (const u64 32)))
    (call assert_eq_u64 (cast wrap u64
      (call (inst get_or_h u16) b8 (const u64 1) (const u16 77)))
      (const u64 77))
    (call assert_eq_u64 (call buf_sum b8 (const u64 0) (const u64 32)) s8)
    (bytes.free b8)
    (println "forged ok")
    (return (const unit)))

  (fn check_mismatch
    (params) (ret unit) (effects io alloc abort)
    (println "mismatch")
    (let d0 (call (inst new u8)))
    (let d1 (call (inst push_back u8) d0 (const u8 3)))
    (let mh (get d1 buf))
    (let msum (call buf_sum mh (const u64 0) (const u64 32)))
    ; Wrong cap field.
    (let mc
      (call (inst push_back u8)
        (call (inst snap u8) mh (const u64 1) (const u64 9)
          (const u64 0))
        (const u8 4)))
    (call (inst check_fields u8) mc mh (const u64 1) (const u64 9) (const u64 0))
    ; Wrong len field.
    (let ml
      (call (inst push_front u8)
        (call (inst snap u8) mh (const u64 2) (const u64 8)
          (const u64 0))
        (const u8 4)))
    (call (inst check_fields u8) ml mh (const u64 2) (const u64 8) (const u64 0))
    ; Wrong head field.
    (let mhd
      (call (inst push_back u8)
        (call (inst snap u8) mh (const u64 1) (const u64 8)
          (const u64 1))
        (const u8 4)))
    (call (inst check_fields u8) mhd mh (const u64 1) (const u64 8) (const u64 1))
    ; Wrong len on push_front, wrong head on push_front.
    (let ml2
      (call (inst push_front u8)
        (call (inst snap u8) mh (const u64 0) (const u64 8)
          (const u64 0))
        (const u8 4)))
    (call (inst check_fields u8) ml2 mh (const u64 0) (const u64 8) (const u64 0))
    (let mhd2
      (call (inst push_front u8)
        (call (inst snap u8) mh (const u64 1) (const u64 8)
          (const u64 7))
        (const u8 4)))
    (call (inst check_fields u8) mhd2 mh (const u64 1) (const u64 8) (const u64 7))
    ; Buffer byte-for-byte unchanged after all rejected pushes.
    (call assert_eq_u64 (call buf_sum mh (const u64 0) (const u64 32))
      msum)
    (call assert_eq_u64 (call (inst len_h u8) mh) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h u8) mh) (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le mh (const u64 8) (const u64 0))
      (const u64 1))
    (call assert_eq_u64 (bytes.load_u64_le mh (const u64 16) (const u64 0))
      (const u64 0))
    (call (inst free u8) d1)
    (println "mismatch ok")
    (return (const unit)))

  (fn check_bounds
    (params) (ret unit) (effects io alloc abort)
    (println "bounds")
    (let total (add (const u64 24) (const u64 1048576)))
    (let hmax (bytes.new total))
    (call assert_true (gt hmax (const i64 0)))
    (let t1 (bytes.set_len hmax total))
    (let s1 (bytes.store_u64_le hmax (const u64 0) (const u64 1048576)))
    (let s2 (bytes.store_u64_le hmax (const u64 8) (const u64 1048576)))
    (let s3 (bytes.store_u64_le hmax (const u64 16) (const u64 0)))
    (call assert_true (call (inst valid u8) hmax))
    (call assert_eq_u64 (call (inst len_h u8) hmax) (const u64 1048576))
    (call assert_eq_u64 (call (inst capacity_h u8) hmax)
      (const u64 1048576))
    (call assert_false (call (inst grow_h u8) hmax))
    (call assert_eq_u64 (bytes.load_u64_le hmax (const u64 0) (const u64 0))
      (const u64 1048576))
    (call assert_eq_u64 (bytes.load_u64_le hmax (const u64 8) (const u64 0))
      (const u64 1048576))
    (call assert_eq_u64 (bytes.load_u64_le hmax (const u64 16) (const u64 0))
      (const u64 0))
    (let m1
      (call (inst push_back u8)
        (call (inst snap u8) hmax (const u64 1048576)
          (const u64 1048576) (const u64 0))
        (const u8 9)))
    (call (inst check_fields u8) m1 hmax (const u64 1048576)
      (const u64 1048576) (const u64 0))
    (let m2
      (call (inst push_front u8)
        (call (inst snap u8) hmax (const u64 1048576)
          (const u64 1048576) (const u64 0))
        (const u8 9)))
    (call (inst check_fields u8) m2 hmax (const u64 1048576)
      (const u64 1048576) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le hmax (const u64 8) (const u64 0))
      (const u64 1048576))
    (call (inst free u8)
      (call (inst snap u8) hmax (const u64 1048576)
        (const u64 1048576) (const u64 0)))
    (println "bounds ok")
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call check_helpers)
    (call (inst check_type u8) "u8" (const u64 10) (const u8 200))
    (call (inst check_type u32) "u32" (const u64 1000) (const u32 3000000000))
    (call (inst check_type u64) "u64" (const u64 100000)
      (const u64 9000000000000))
    (call check_grow_direct)
    (call check_u16)
    (call check_invalid)
    (call check_forged)
    (call check_mismatch)
    (call check_bounds)
    (println "gdeque smoke ok")
    (return (const u32 0))))
'''
src.write_text(body)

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
exe = tmp / "gdeque_smoke"
rb = run("build", src, "-o", exe)
if rb.returncode != 0 or rb.stderr:
    fail("native build failed", rb.stderr)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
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
print(f"emit-llvm sha256 run1={h1} run2={h2} identical=yes")
print(f"emit-llvm anl_mono symbols ({len(syms)}):",
      ", ".join(syms[:10]))

# Non-generic hello control: deterministic IR, no mono symbols, same output.
hello = ROOT / "examples" / "hello" / "hello.anl"
hl1 = run("emit-llvm", hello)
hl2 = run("emit-llvm", hello)
if hl1.returncode != 0 or hl1.stderr or hl2.returncode != 0 or hl2.stderr:
    fail("hello emit-llvm failed", hl1.stderr, hl2.stderr)
if hl1.stdout != hl2.stdout:
    fail("hello emit-llvm is not deterministic")
if b"anl_mono_" in hl1.stdout:
    fail("non-generic hello IR unexpectedly has anl_mono_ symbols")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in hl1.stdout:
        fail(f"non-generic hello IR leaked {forbidden!r}")
hello_exe = tmp / "hello"
hbuild = run("build", hello, "-o", hello_exe)
if hbuild.returncode != 0 or hbuild.stderr:
    fail("hello native build failed", hbuild.stderr)
hres = subprocess.run([str(hello_exe)], cwd=str(ROOT),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      env=asan_env())
if hres.returncode != 0 or hres.stderr or hres.stdout != b"Hello, World!\n":
    fail("non-generic hello regression",
         f"rc={hres.returncode}", hres.stdout, hres.stderr)
print("non-generic hello unchanged: Hello, World!")

# Cross-module use: anh templates + consuming program with explicit inst.
cross = tmp / "cross"
cross.mkdir()
lib_src = cross / "gdeque_lib.anl"
lib_src.write_text(f'''(anl 1
  (module gdeque_cross_lib)
  (import "{ANLS}/gdeque.anl"
    (only Deque new push_back push_front get_or_h len_h free))
  (fn roundtrip_u64
    (params (x u64)) (ret u64) (effects alloc)
    (let d (call (inst new u64)))
    (let d2 (call (inst push_back u64) d x))
    (let d3
      (call (inst push_front u64) d2 (add x (const u64 1))))
    (let h (get d3 buf))
    (let v (call (inst get_or_h u64) h (const u64 0) (const u64 0)))
    (let n (call (inst len_h u64) h))
    (call (inst free u64) d3)
    (return (add v n)))
  (fn front_u32
    (params (x u32)) (ret u32) (effects alloc)
    (let d (call (inst new u32)))
    (let d2 (call (inst push_back u32) d x))
    (let d3 (call (inst push_front u32) d2 (const u32 8)))
    (let h (get d3 buf))
    (let v (call (inst get_or_h u32) h (const u64 0) (const u32 0)))
    (call (inst free u32) d3)
    (return v)))
''')
lib_anh = cross / "gdeque_lib.anh"
lib_anh2 = cross / "gdeque_lib2.anh"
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
    "(type struct std__gdeque__Deque (type-params (T))",
    "(field buf i64)",
    "(field len u64)",
    "(field cap u64)",
    "(field head u64)",
    "(fn std__gdeque__max_cap",
    "(fn std__gdeque__initial_cap",
    "(fn std__gdeque__header_len",
    "(fn std__gdeque__supported (type-params (T))",
    "(fn std__gdeque__slot_of",
    "(fn std__gdeque__elem_offset (type-params (T))",
    "(fn std__gdeque__valid (type-params (T))",
    "(fn std__gdeque__grow_h (type-params (T))",
    "(fn std__gdeque__load_elem (type-params (T))",
    "(fn std__gdeque__store_elem (type-params (T))",
    "(fn std__gdeque__invalid (type-params (T))",
    "(fn std__gdeque__new (type-params (T))",
    "(fn std__gdeque__len_h (type-params (T))",
    "(fn std__gdeque__capacity_h (type-params (T))",
    "(fn std__gdeque__get_or_h (type-params (T))",
    "(fn std__gdeque__len (type-params (T))",
    "(fn std__gdeque__capacity (type-params (T))",
    "(fn std__gdeque__get_or (type-params (T))",
    "(fn std__gdeque__push_back (type-params (T))",
    "(fn std__gdeque__push_front (type-params (T))",
    "(fn std__gdeque__free (type-params (T))",
]
for needle in anh_needles:
    if needle not in anh_text:
        fail(f"cross-module .anh missing {needle!r}", anh_text)
print(f"cross-module .anh sha256={sha256(lib_anh.read_bytes())}")
for needle in anh_needles:
    print(f"  anh templates contains: {needle}")
rchk = run("anh", "--check", lib_anh, lib_src)
if (rchk.returncode != 0 or rchk.stderr or
        b"anh check ok: gdeque_cross_lib" not in rchk.stdout):
    fail("anh --check failed", rchk.stdout, rchk.stderr)
print("anh --check:", rchk.stdout.decode("utf-8").strip())

cross_src = cross / "gdeque_cross_main.anl"
cross_src.write_text(f'''(anl 1
  (module gdeque_cross_main)
  (import "{lib_src}" (only roundtrip_u64 front_u32))
  (import "{ANLS}/gdeque.anl"
    (only Deque new push_back push_front get_or_h len_h free))
  (import "{ANLS}/io.anl" (only println_u64))
  (import "{ANLS}/testing.anl" (only assert_eq_u64))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call roundtrip_u64 (const u64 41)))
    (call println_u64
      (cast wrap u64 (call front_u32 (const u32 7))))
    (let d (call (inst new u8)))
    (let d2 (call (inst push_back u8) d (const u8 7)))
    (let d3 (call (inst push_front u8) d2 (const u8 3)))
    (let h (get d3 buf))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h u8) h (const u64 0)
        (const u8 0))))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h u8) h (const u64 1)
        (const u8 0))))
    (call println_u64 (call (inst len_h u8) h))
    (call (inst free u8) d3)
    (return (const u32 0))))
''')
cross_expected = b"44\n8\n3\n7\n2\n"
rc = run("check", cross_src)
if (rc.returncode != 0 or rc.stderr or
        b"check ok: gdeque_cross_main" not in rc.stdout):
    fail("cross check failed", rc.stdout, rc.stderr)
print("cross check:", rc.stdout.decode("utf-8").strip())
rr = run("run", cross_src)
if rr.returncode != 0 or rr.stderr:
    fail("cross interpreter failed", f"rc={rr.returncode}", rr.stderr)
cross_interp_lines = split_interp(rr.stdout, cross_expected)
if cross_interp_lines is None:
    fail("cross interpreter stdout mismatch",
         f"expected: {cross_expected!r}", f"got: {rr.stdout!r}")
cross_exe = cross / "gdeque_cross_main"
rb2 = run("build", cross_src, "-o", cross_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("cross native build failed", rb2.stderr)
print("cross build with matching .anh: ok")
rxn = subprocess.run([str(cross_exe)], cwd=str(ROOT),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     env=asan_env())
if rxn.returncode != 0:
    fail("cross native executable failed", f"rc={rxn.returncode}", rxn.stderr)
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

# Negative probes.
probes = [
    ("wrong arg type",
     f'''(anl 1 (module gdeque_bad_type)
  (import "{ANLS}/gdeque.anl" (only Deque new push_back))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let d2 (call (inst push_back u64) d (const u32 1)))
    (drop d2)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("wrong value arity",
     f'''(anl 1 (module gdeque_bad_arity)
  (import "{ANLS}/gdeque.anl" (only Deque new get_or_h))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let h (get d buf))
    (let x (call (inst get_or_h u64) h (const u64 0)))
    (drop d)
    (drop x)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID",)),
    ("wrong type-arg arity",
     f'''(anl 1 (module gdeque_bad_targs)
  (import "{ANLS}/gdeque.anl" (only Deque new push_back))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let d2 (call (inst push_back u64 u32) d (const u64 1)))
    (drop d2)
    (return (const u32 0))))
''',
     ("E_TYPE_MISMATCH", "expects 1 type argument")),
    ("effect mismatch",
     f'''(anl 1 (module gdeque_bad_effect)
  (import "{ANLS}/gdeque.anl" (only Deque new))
  (fn pure_make (params) (ret (Deque u64)) (effects)
    (return (call (inst new u64))))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call pure_make))
    (drop d)
    (return (const u32 0))))
''',
     ("E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")),
    ("consumed read",
     f'''(anl 1 (module gdeque_bad_moved)
  (import "{ANLS}/gdeque.anl" (only Deque new push_back))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let d2 (call (inst push_back u64) d (const u64 1)))
    (let h (get d buf))
    (drop d2)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("omitted inst",
     f'''(anl 1 (module gdeque_bad_inst)
  (import "{ANLS}/gdeque.anl" (only Deque new))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call new))
    (drop d)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst")),
]
for idx, (label, text, needles) in enumerate(probes):
    probe = tmp / f"gdeque_probe_{idx}.anl"
    probe.write_text(text)
    rp = run("check", probe)
    perr = rp.stderr.decode("utf-8", "replace")
    if rp.returncode != 1:
        fail(f"{label}: expected rc=1", f"rc={rp.returncode}", perr)
    for needle in needles:
        if needle not in perr:
            fail(f"{label}: missing {needle!r}", perr)
    print(f"{label}:", f"rc={rp.returncode}",
          perr.strip().splitlines()[0])

print("gdeque smoke ok")
