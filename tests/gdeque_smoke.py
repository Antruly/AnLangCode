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
    "invalid_b", "invalid_b ok",
    "forged_b", "forged_b ok",
    "u16_b", "u16_b ok",
])
for label, base, fb in [
    ("u8", 10, 200),
    ("u32", 1000, 3000000000),
    ("u64", 100000, 9000000000000),
]:
    expected_lines.extend([
        label,
        "pop",
        str(base + 10), str(base + 11), str(base + 12),
        str(base + 30), str(base + 4), str(base + 3), str(base + 2),
        str(base + 1), str(base + 0), str(base + 20),
        "single",
        str(base + 61), "0", str(base + 60), "0",
        "capboundary",
        str(base), "8", "8", str(base + 50),
        str(base + 50), str(base + 7), "8",
        "clear",
        "0", "8", "0", str(base + 72), str(base + 73), "0",
        "set",
        "true", str(base + 90), str(base + 91), "true",
        "handles",
        str(base + 80), str(base + 81), str(base + 82),
        str(fb), str(fb), "true", "false", str(base + 84),
    ])
for label, base, fb in [
    ("u8", 10, 200),
    ("u32", 1000, 3000000000),
    ("u64", 100000, 9000000000000),
]:
    expected_lines.extend([
        label,
        "iter",
        str(base + 10), "7",
        str(base + 11), "6",
        str(base + 12), "5",
        str(base + 0), "4",
        str(base + 1), "3",
        str(base + 2), "2",
        str(base + 3), "1",
        str(base + 4), "0",
        "true",
        "head7",
        str(base + 40),
        str(base + 30), str(base + 31), str(base + 32), str(base + 33),
        "true",
    ])
expected_lines.extend([
    "iter empty",
    "0",
    "9999",
    "0",
    "0",
    "true",
    "iter empty ok",
    "iter invalid",
    "iter invalid ok",
    "iter ok",
])
expected_lines.append("gdeque smoke ok")
expected = ("\n".join(expected_lines) + "\n").encode()

# ---------------------------------------------------------------------------
# AnLang smoke program.
# ---------------------------------------------------------------------------
tmp = Path(tempfile.mkdtemp(prefix="anlgdeque-"))
src = tmp / "gdeque_smoke.anl"
body = f'''(anl 1 (module gdeque_smoke_test)
  (import "{ANLS}/gdeque.anl"
    (only Deque DequePop DequeIter DequeStep new len_h capacity_h get_or_h
          len capacity get_or push_back push_front pop_front pop_back
          pop_front_h pop_back_h set set_h clear free max_cap initial_cap
          header_len supported slot_of elem_offset valid grow_h invalid
          iter iter_next iter_remaining iter_free))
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

  (fn copy_bytes
    (params (h i64) (off u64) (end u64) (dst i64)) (ret unit) (effects alloc)
    (if (ge off end) (do (return (const unit))) (do))
    (let b (bytes.get_u8 h off (const u32 0)))
    (let s (bytes.set_u8 dst off b))
    (call copy_bytes h (add off (const u64 1)) end dst)
    (return (const unit)))

  (fn same_bytes
    (params (a i64) (b i64) (off u64) (end u64)) (ret bool) (effects alloc)
    (if (ge off end) (do (return (const bool true))) (do))
    (let x (cast wrap u64 (bytes.get_u8 a off (const u32 0))))
    (let y (cast wrap u64 (bytes.get_u8 b off (const u32 0))))
    (if (ne x y) (do (return (const bool false))) (do))
    (return (call same_bytes a b (add off (const u64 1)) end)))

  (fn snapshot_bytes
    (params (h i64) (n u64)) (ret i64) (effects alloc)
    (let dst (bytes.new n))
    (if (le dst (const i64 0)) (do (return dst)) (do))
    (let t (bytes.set_len dst n))
    (if (not t) (do (bytes.free dst) (return (const i64 0))) (do))
    (call copy_bytes h (const u64 0) n dst)
    (return dst))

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

  (fn expect_pop_fail
    (type-params (T))
    (params (p (DequePop T)) (eb i64) (el u64) (ec u64) (eh u64) (fb T))
    (ret unit) (effects alloc abort)
    (let d (get p deque))
    (let val (get p value))
    (drop p)
    (call (inst check_fields T) d eb el ec eh)
    (call assert_eq_u64 (cast wrap u64 val) (cast wrap u64 fb))
    (return (const unit)))

  (fn mismatch_one
    (type-params (T))
    (params (h i64) (ec u64) (el u64) (eh u64) (xv u64) (fb T))
    (ret unit) (effects alloc abort)
    (let total (add (const u64 24) (mul (const u64 8) (sizeof T))))
    (let snap (call snapshot_bytes h total))
    (let pf
      (call (inst pop_front T)
        (call (inst snap T) h el ec eh) fb))
    (call (inst expect_pop_fail T) pf h el ec eh fb)
    (let pb
      (call (inst pop_back T)
        (call (inst snap T) h el ec eh) fb))
    (call (inst expect_pop_fail T) pb h el ec eh fb)
    (let st
      (call (inst set T)
        (call (inst snap T) h el ec eh) (const u64 0)
        (cast wrap T xv)))
    (call (inst check_fields T) st h el ec eh)
    (let cl
      (call (inst clear T)
        (call (inst snap T) h el ec eh)))
    (call (inst check_fields T) cl h el ec eh)
    (call assert_true (call same_bytes h snap (const u64 0) total))
    (bytes.free snap)
    (return (const unit)))

  (fn guard_forged
    (type-params (T))
    (params (h i64) (n u64) (fb T) (xval T)) (ret unit) (effects alloc abort)
    (let snap (call snapshot_bytes h n))
    (call assert_false (call (inst valid T) h))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_front_h T) h fb))
      (cast wrap u64 fb))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_back_h T) h fb))
      (cast wrap u64 fb))
    (call assert_false (call (inst set_h T) h (const u64 0) xval))
    (call assert_true (call same_bytes h snap (const u64 0) n))
    (bytes.free snap)
    (return (const unit)))

  (fn guard_forged_value
    (type-params (T))
    (params (h i64) (n u64) (ec u64) (el u64) (eh u64) (fb T) (xval T))
    (ret unit) (effects alloc abort)
    (let snap (call snapshot_bytes h n))
    (let pf
      (call (inst pop_front T)
        (call (inst snap T) h el ec eh) fb))
    (call (inst expect_pop_fail T) pf h el ec eh fb)
    (let pb
      (call (inst pop_back T)
        (call (inst snap T) h el ec eh) fb))
    (call (inst expect_pop_fail T) pb h el ec eh fb)
    (let st
      (call (inst set T)
        (call (inst snap T) h el ec eh) (const u64 0) xval))
    (call (inst check_fields T) st h el ec eh)
    (let cl
      (call (inst clear T)
        (call (inst snap T) h el ec eh)))
    (call (inst check_fields T) cl h el ec eh)
    (call assert_true (call same_bytes h snap (const u64 0) n))
    (bytes.free snap)
    (return (const unit)))

  (fn check_stageb_type
    (type-params (T))
    (params (label string) (base u64) (fb T))
    (ret unit) (effects io alloc abort)
    (println label)

    ; Wrap-around ordering for pop_front and pop_back.
    (let w0 (call (inst new T)))
    (let w1 (call (inst fill_back T) w0 (const u64 5) base))
    (let w2
      (call (inst push_front T) w1 (cast wrap T (add base (const u64 12)))))
    (let w3
      (call (inst push_front T) w2 (cast wrap T (add base (const u64 11)))))
    (let w4
      (call (inst push_front T) w3 (cast wrap T (add base (const u64 10)))))
    (let pf1 (call (inst pop_front T) w4 fb))
    (let pf1d (get pf1 deque))
    (let pf1v (get pf1 value))
    (drop pf1)
    (let pf2 (call (inst pop_front T) pf1d fb))
    (let pf2d (get pf2 deque))
    (let pf2v (get pf2 value))
    (drop pf2)
    (let pf3 (call (inst pop_front T) pf2d fb))
    (let pf3d (get pf3 deque))
    (let pf3v (get pf3 value))
    (drop pf3)
    (call assert_eq_u64 (get pf3d head) (const u64 0))
    (call assert_eq_u64 (get pf3d len) (const u64 5))
    (call assert_eq_u64 (get pf3d cap) (const u64 8))
    (println "pop")
    (call println_u64 (cast wrap u64 pf1v))
    (call println_u64 (cast wrap u64 pf2v))
    (call println_u64 (cast wrap u64 pf3v))
    (let w5
      (call (inst push_front T) pf3d
        (cast wrap T (add base (const u64 20)))))
    (let w6
      (call (inst push_back T) w5 (cast wrap T (add base (const u64 30)))))
    (let pb1 (call (inst pop_back T) w6 fb))
    (let pb1d (get pb1 deque))
    (let pb1v (get pb1 value))
    (drop pb1)
    (call println_u64 (cast wrap u64 pb1v))
    (let pb2 (call (inst pop_back T) pb1d fb))
    (let pb2d (get pb2 deque))
    (let pb2v (get pb2 value))
    (drop pb2)
    (call println_u64 (cast wrap u64 pb2v))
    (let pb3 (call (inst pop_back T) pb2d fb))
    (let pb3d (get pb3 deque))
    (let pb3v (get pb3 value))
    (drop pb3)
    (call println_u64 (cast wrap u64 pb3v))
    (let pb4 (call (inst pop_back T) pb3d fb))
    (let pb4d (get pb4 deque))
    (let pb4v (get pb4 value))
    (drop pb4)
    (call println_u64 (cast wrap u64 pb4v))
    (let pb5 (call (inst pop_back T) pb4d fb))
    (let pb5d (get pb5 deque))
    (let pb5v (get pb5 value))
    (drop pb5)
    (call println_u64 (cast wrap u64 pb5v))
    (let pb6 (call (inst pop_back T) pb5d fb))
    (let pb6d (get pb6 deque))
    (let pb6v (get pb6 value))
    (drop pb6)
    (call println_u64 (cast wrap u64 pb6v))
    (let pb7 (call (inst pop_back T) pb6d fb))
    (let pb7d (get pb7 deque))
    (let pb7v (get pb7 value))
    (drop pb7)
    (call assert_eq_u64 (get pb7d len) (const u64 0))
    (call assert_eq_u64 (get pb7d head) (const u64 0))
    (call assert_eq_u64 (get pb7d cap) (const u64 8))
    (call assert_eq_u64
      (bytes.load_u64_le (get pb7d buf) (const u64 16) (const u64 0))
      (const u64 0))
    (call println_u64 (cast wrap u64 pb7v))
    (call (inst free T) pb7d)

    ; Single-element pop normalizes head to 0.
    (println "single")
    (let s0 (call (inst new T)))
    (let s1
      (call (inst push_back T) s0 (cast wrap T (add base (const u64 60)))))
    (let s2
      (call (inst push_front T) s1 (cast wrap T (add base (const u64 61)))))
    (let sp1 (call (inst pop_front T) s2 fb))
    (let sp1d (get sp1 deque))
    (let sp1v (get sp1 value))
    (drop sp1)
    (call assert_eq_u64 (get sp1d head) (const u64 0))
    (call assert_eq_u64 (get sp1d len) (const u64 1))
    (call assert_eq_u64
      (bytes.load_u64_le (get sp1d buf) (const u64 16) (const u64 0))
      (const u64 0))
    (call println_u64 (cast wrap u64 sp1v))
    (call println_u64 (get sp1d head))
    (let sp2 (call (inst pop_front T) sp1d fb))
    (let sp2d (get sp2 deque))
    (let sp2v (get sp2 value))
    (drop sp2)
    (call assert_eq_u64 (get sp2d len) (const u64 0))
    (call assert_eq_u64 (get sp2d head) (const u64 0))
    (call println_u64 (cast wrap u64 sp2v))
    (call println_u64 (get sp2d head))
    (call (inst free T) sp2d)

    ; Pop at capacity boundary then push reuses capacity without growth.
    (let c0 (call (inst new T)))
    (let c1 (call (inst fill_back T) c0 (const u64 8) base))
    (let ch (get c1 buf))
    (let cp1 (call (inst pop_front T) c1 fb))
    (let cp1d (get cp1 deque))
    (let cp1v (get cp1 value))
    (drop cp1)
    (call assert_eq_i64 (get cp1d buf) ch)
    (call assert_eq_u64 (get cp1d len) (const u64 7))
    (call assert_eq_u64 (get cp1d cap) (const u64 8))
    (call assert_eq_u64 (get cp1d head) (const u64 1))
    (let c2
      (call (inst push_back T) cp1d
        (cast wrap T (add base (const u64 50)))))
    (call assert_eq_i64 (get c2 buf) ch)
    (call assert_eq_u64 (get c2 len) (const u64 8))
    (call assert_eq_u64 (get c2 cap) (const u64 8))
    (call assert_eq_u64 (get c2 head) (const u64 1))
    (call assert_eq_u64 (call (inst len_h T) ch) (const u64 8))
    (call assert_eq_u64 (call (inst capacity_h T) ch) (const u64 8))
    (println "capboundary")
    (call println_u64 (cast wrap u64 cp1v))
    (call println_u64 (get c2 cap))
    (call println_u64 (get c2 len))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) ch (const u64 7) fb)))
    (let cpb1 (call (inst pop_back T) c2 fb))
    (let cpb1d (get cpb1 deque))
    (let cpb1v (get cpb1 value))
    (drop cpb1)
    (let cpb2 (call (inst pop_back T) cpb1d fb))
    (let cpb2d (get cpb2 deque))
    (let cpb2v (get cpb2 value))
    (drop cpb2)
    (call assert_eq_u64 (get cpb2d cap) (const u64 8))
    (call assert_eq_u64 (get cpb2d len) (const u64 6))
    (call assert_eq_u64 (get cpb2d head) (const u64 1))
    (call println_u64 (cast wrap u64 cpb1v))
    (call println_u64 (cast wrap u64 cpb2v))
    (call println_u64 (get cpb2d cap))
    (call (inst free T) cpb2d)

    ; clear resets len/head while keeping cap and buffer, then allows re-push.
    (let cl0 (call (inst new T)))
    (let cl1
      (call (inst push_front T) cl0 (cast wrap T (add base (const u64 70)))))
    (let cl2
      (call (inst push_back T) cl1 (cast wrap T (add base (const u64 71)))))
    (let clh (get cl2 buf))
    (let cl3 (call (inst clear T) cl2))
    (call assert_eq_i64 (get cl3 buf) clh)
    (call assert_eq_u64 (get cl3 len) (const u64 0))
    (call assert_eq_u64 (get cl3 cap) (const u64 8))
    (call assert_eq_u64 (get cl3 head) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le clh (const u64 0) (const u64 0))
      (const u64 8))
    (call assert_eq_u64 (bytes.load_u64_le clh (const u64 8) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le clh (const u64 16) (const u64 0))
      (const u64 0))
    (call assert_eq_u64 (call (inst len_h T) clh) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) clh) (const u64 8))
    (println "clear")
    (call println_u64 (get cl3 len))
    (call println_u64 (get cl3 cap))
    (call println_u64 (get cl3 head))
    (let cl4
      (call (inst push_back T) cl3 (cast wrap T (add base (const u64 72)))))
    (let cl5
      (call (inst push_back T) cl4 (cast wrap T (add base (const u64 73)))))
    (call assert_eq_i64 (get cl5 buf) clh)
    (call assert_eq_u64 (get cl5 len) (const u64 2))
    (call assert_eq_u64 (get cl5 cap) (const u64 8))
    (call assert_eq_u64 (get cl5 head) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) clh (const u64 0) fb))
      (add base (const u64 72)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) clh (const u64 1) fb))
      (add base (const u64 73)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) clh (const u64 0) fb)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) clh (const u64 1) fb)))
    (call println_u64 (get cl5 head))
    (call (inst free T) cl5)

    ; set and set_h in range; out-of-range leaves the buffer unchanged.
    (let se0 (call (inst new T)))
    (let se1 (call (inst fill_back T) se0 (const u64 4) base))
    (let seh (get se1 buf))
    (let se2
      (call (inst set T) se1 (const u64 2)
        (cast wrap T (add base (const u64 90)))))
    (call assert_eq_i64 (get se2 buf) seh)
    (call assert_eq_u64 (get se2 len) (const u64 4))
    (call assert_eq_u64 (get se2 cap) (const u64 8))
    (call assert_eq_u64 (get se2 head) (const u64 0))
    (let setidx2 (call (inst get_or_h T) seh (const u64 2) fb))
    (call assert_eq_u64 (cast wrap u64 setidx2)
      (add base (const u64 90)))
    (let setok
      (call (inst set_h T) seh (const u64 3)
        (cast wrap T (add base (const u64 91)))))
    (call assert_true setok)
    (let setidx3 (call (inst get_or_h T) seh (const u64 3) fb))
    (call assert_eq_u64 (cast wrap u64 setidx3)
      (add base (const u64 91)))
    (let snapse (call snapshot_bytes seh (bytes.len seh)))
    (let oob
      (call (inst set T) se2 (const u64 4)
        (cast wrap T (add base (const u64 99)))))
    (call (inst check_fields T) oob seh (const u64 4) (const u64 8)
      (const u64 0))
    (call assert_false
      (call (inst set_h T) seh (const u64 4)
        (cast wrap T (add base (const u64 98)))))
    (call assert_false
      (call (inst set_h T) seh (const u64 999)
        (cast wrap T (add base (const u64 97)))))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) seh (const u64 2) fb))
      (add base (const u64 90)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) seh (const u64 3) fb))
      (add base (const u64 91)))
    (let same_se (call same_bytes seh snapse (const u64 0) (bytes.len seh)))
    (call assert_true same_se)
    (println "set")
    (call println_bool setok)
    (call println_u64 (cast wrap u64 setidx2))
    (call println_u64 (cast wrap u64 setidx3))
    (call println_bool same_se)
    (bytes.free snapse)
    (call (inst free T)
      (call (inst snap T) seh (const u64 4) (const u64 8)
        (const u64 0)))

    ; Non-consuming handle helpers: pop_front_h/pop_back_h/set_h.
    (let hh0 (call (inst new T)))
    (let hh1
      (call (inst fill_back T) hh0 (const u64 3) (add base (const u64 80))))
    (let hxh (get hh1 buf))
    (drop hh1)
    (let hv1 (call (inst pop_front_h T) hxh fb))
    (call assert_eq_u64 (call (inst len_h T) hxh) (const u64 2))
    (call assert_eq_u64 (bytes.load_u64_le hxh (const u64 16) (const u64 0))
      (const u64 1))
    (let hv2 (call (inst pop_front_h T) hxh fb))
    (call assert_eq_u64 (call (inst len_h T) hxh) (const u64 1))
    (call assert_eq_u64 (bytes.load_u64_le hxh (const u64 16) (const u64 0))
      (const u64 2))
    (let hv3 (call (inst pop_back_h T) hxh fb))
    (call assert_eq_u64 (call (inst len_h T) hxh) (const u64 0))
    (call assert_eq_u64 (bytes.load_u64_le hxh (const u64 16) (const u64 0))
      (const u64 0))
    (let hv4 (call (inst pop_front_h T) hxh fb))
    (call assert_eq_u64 (cast wrap u64 hv4) (cast wrap u64 fb))
    (let hv5 (call (inst pop_back_h T) hxh fb))
    (call assert_eq_u64 (cast wrap u64 hv5) (cast wrap u64 fb))
    (let hh2
      (call (inst push_back T)
        (call (inst snap T) hxh (const u64 0) (const u64 8)
          (const u64 0))
        (cast wrap T (add base (const u64 83)))))
    (let h2h (get hh2 buf))
    (let sh1
      (call (inst set_h T) h2h (const u64 0)
        (cast wrap T (add base (const u64 84)))))
    (let sh2
      (call (inst set_h T) h2h (const u64 1)
        (cast wrap T (add base (const u64 85)))))
    (call assert_true sh1)
    (call assert_false sh2)
    (let hval (call (inst get_or_h T) h2h (const u64 0) fb))
    (call assert_eq_u64 (cast wrap u64 hval)
      (add base (const u64 84)))
    (println "handles")
    (call println_u64 (cast wrap u64 hv1))
    (call println_u64 (cast wrap u64 hv2))
    (call println_u64 (cast wrap u64 hv3))
    (call println_u64 (cast wrap u64 hv4))
    (call println_u64 (cast wrap u64 hv5))
    (call println_bool sh1)
    (call println_bool sh2)
    (call println_u64 (cast wrap u64 hval))
    (call (inst free T) hh2)

    ; Empty pop fails with fallback and leaves the header/buffer untouched.
    (let em0 (call (inst new T)))
    (let emh (get em0 buf))
    (let emsum (call snapshot_bytes emh (bytes.len emh)))
    (let epf (call (inst pop_front T) em0 fb))
    (call (inst expect_pop_fail T) epf emh (const u64 0) (const u64 8)
      (const u64 0) fb)
    (let epb
      (call (inst pop_back T)
        (call (inst snap T) emh (const u64 0) (const u64 8)
          (const u64 0)) fb))
    (call (inst expect_pop_fail T) epb emh (const u64 0) (const u64 8)
      (const u64 0) fb)
    (call assert_true
      (call same_bytes emh emsum (const u64 0) (bytes.len emh)))
    (bytes.free emsum)
    (call (inst free T)
      (call (inst snap T) emh (const u64 0) (const u64 8)
        (const u64 0)))

    ; Header/field mismatch rejection for value APIs.
    (let dm0 (call (inst new T)))
    (let dm1 (call (inst push_back T) dm0 (cast wrap T base)))
    (let dm2
      (call (inst push_back T) dm1 (cast wrap T (add base (const u64 1)))))
    (let dmh (get dm2 buf))
    (call (inst mismatch_one T) dmh (const u64 9) (const u64 2)
      (const u64 0) (add base (const u64 5)) fb)
    (call (inst mismatch_one T) dmh (const u64 8) (const u64 1)
      (const u64 0) (add base (const u64 5)) fb)
    (call (inst mismatch_one T) dmh (const u64 8) (const u64 2)
      (const u64 1) (add base (const u64 5)) fb)
    (call (inst free T) dm2)
    (return (const unit)))

  (fn check_stageb_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "invalid_b")
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_front_h u64) (const i64 0) (const u64 4321)))
      (const u64 4321))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_front_h u64) (const i64 -1) (const u64 4322)))
      (const u64 4322))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_back_h u64) (const i64 0) (const u64 4323)))
      (const u64 4323))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_back_h u64) (const i64 -1) (const u64 4324)))
      (const u64 4324))
    (call assert_false
      (call (inst set_h u64) (const i64 0) (const u64 0) (const u64 7)))
    (call assert_false
      (call (inst set_h u64) (const i64 -1) (const u64 0) (const u64 7)))
    (let ipf
      (call (inst pop_front u64) (call (inst invalid u64)) (const u64 4325)))
    (call (inst expect_pop_fail u64) ipf (const i64 0) (const u64 0)
      (const u64 0) (const u64 0) (const u64 4325))
    (let ipb
      (call (inst pop_back u64) (call (inst invalid u64)) (const u64 4326)))
    (call (inst expect_pop_fail u64) ipb (const i64 0) (const u64 0)
      (const u64 0) (const u64 0) (const u64 4326))
    (let ist
      (call (inst set u64) (call (inst invalid u64)) (const u64 0)
        (const u64 9)))
    (call (inst check_fields u64) ist (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (let icl (call (inst clear u64) (call (inst invalid u64))))
    (call (inst check_fields u64) icl (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (println "invalid_b ok")
    (return (const unit)))

  (fn check_stageb_forged
    (params) (ret unit) (effects io alloc abort)
    (println "forged_b")
    (let b1 (bytes.new (const u64 24)))
    (let t1 (bytes.set_len b1 (const u64 24)))
    (let a1 (bytes.store_u64_le b1 (const u64 0) (const u64 1048577)))
    (let a2 (bytes.store_u64_le b1 (const u64 8) (const u64 0)))
    (let a3 (bytes.store_u64_le b1 (const u64 16) (const u64 0)))
    (call (inst guard_forged u8) b1 (const u64 24) (const u8 9)
      (const u8 5))
    (bytes.free b1)
    (let b2 (call forged_header (const u64 3) (const u64 1)
      (const u64 0) (const u64 27)))
    (call (inst guard_forged u8) b2 (const u64 27) (const u8 9)
      (const u8 5))
    (call (inst guard_forged_value u8) b2 (const u64 27) (const u64 3)
      (const u64 1) (const u64 0) (const u8 9) (const u8 5))
    (bytes.free b2)
    (let b3 (call forged_header (const u64 4) (const u64 5)
      (const u64 0) (const u64 28)))
    (call (inst guard_forged u8) b3 (const u64 28) (const u8 9)
      (const u8 5))
    (call (inst guard_forged_value u8) b3 (const u64 28) (const u64 4)
      (const u64 5) (const u64 0) (const u8 9) (const u8 5))
    (bytes.free b3)
    (let b4 (call forged_header (const u64 4) (const u64 1)
      (const u64 4) (const u64 28)))
    (call (inst guard_forged u8) b4 (const u64 28) (const u8 9)
      (const u8 5))
    (call (inst guard_forged_value u8) b4 (const u64 28) (const u64 4)
      (const u64 1) (const u64 4) (const u8 9) (const u8 5))
    (bytes.free b4)
    (let b5 (call forged_header (const u64 4) (const u64 1)
      (const u64 0) (const u64 20)))
    (call (inst guard_forged u8) b5 (const u64 20) (const u8 9)
      (const u8 5))
    (bytes.free b5)
    (let b6 (call forged_header (const u64 4) (const u64 1)
      (const u64 0) (const u64 32)))
    (call (inst guard_forged u8) b6 (const u64 32) (const u8 9)
      (const u8 5))
    (bytes.free b6)
    (let b7 (bytes.new (const u64 8)))
    (let t7 (bytes.set_len b7 (const u64 8)))
    (call (inst guard_forged u8) b7 (const u64 8) (const u8 9)
      (const u8 5))
    (bytes.free b7)
    (let b8 (call forged_header (const u64 2) (const u64 1)
      (const u64 0) (const u64 36)))
    (call (inst guard_forged u64) b8 (const u64 36) (const u64 77)
      (const u64 5))
    (bytes.free b8)
    (let b9 (call forged_header (const u64 6) (const u64 1)
      (const u64 0) (const u64 72)))
    (call (inst guard_forged u64) b9 (const u64 72) (const u64 77)
      (const u64 5))
    (call (inst guard_forged_value u64) b9 (const u64 72) (const u64 6)
      (const u64 1) (const u64 0) (const u64 77) (const u64 5))
    (bytes.free b9)
    (println "forged_b ok")
    (return (const unit)))

  (fn check_stageb_u16
    (params) (ret unit) (effects io alloc abort)
    (println "u16_b")
    (let s0 (call (inst new u16)))
    (let pf (call (inst pop_front u16) s0 (const u16 77)))
    (let pfd (get pf deque))
    (let pfv (get pf value))
    (drop pf)
    (call (inst check_fields u16) pfd (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 pfv) (const u64 77))
    (let pb
      (call (inst pop_back u16) (call (inst invalid u16)) (const u16 78)))
    (let pbd (get pb deque))
    (let pbv (get pb value))
    (drop pb)
    (call (inst check_fields u16) pbd (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 pbv) (const u64 78))
    (let st
      (call (inst set u16) (call (inst invalid u16)) (const u64 0)
        (const u16 5)))
    (call (inst check_fields u16) st (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (let cl (call (inst clear u16) (call (inst invalid u16))))
    (call (inst check_fields u16) cl (const i64 0) (const u64 0)
      (const u64 0) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_front_h u16) (const i64 0) (const u16 77)))
      (const u64 77))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_back_h u16) (const i64 0) (const u16 77)))
      (const u64 77))
    (call assert_false
      (call (inst set_h u16) (const i64 0) (const u64 0) (const u16 5)))
    (let b8 (call forged_header (const u64 4) (const u64 1)
      (const u64 0) (const u64 32)))
    (call (inst guard_forged u16) b8 (const u64 32) (const u16 77)
      (const u16 5))
    (bytes.free b8)
    (println "u16_b ok")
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

  (fn snap_iter
    (type-params (T))
    (params (h i64) (n u64) (c u64) (hd u64) (i u64))
    (ret (DequeIter T)) (effects)
    (return
      (make (DequeIter T)
        (field buf h)
        (field len n)
        (field cap c)
        (field head hd)
        (field idx i))))

  (fn zero_iter
    (type-params (T))
    (params) (ret (DequeIter T)) (effects)
    (return
      (make (DequeIter T)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field head (const u64 0))
        (field idx (const u64 0)))))

  (fn iter_remaining_at
    (type-params (T))
    (params (h i64) (n u64) (c u64) (hd u64) (i u64))
    (ret u64) (effects alloc)
    (return
      (call (inst iter_remaining T)
        (call (inst snap_iter T) h n c hd i))))

  (fn iter_wrap_walk
    (type-params (T))
    (params (it (DequeIter T)) (step u64) (base u64) (fb T))
    (ret (DequeIter T)) (effects io alloc abort)
    (let h (get it buf))
    (let n (get it len))
    (let c (get it cap))
    (let hd (get it head))
    (let i (get it idx))
    (call assert_eq_u64
      (call (inst iter_remaining_at T) h n c hd i)
      (sub (const u64 8) step))
    (let st (call (inst iter_next T) it fb))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (if done
      (do
        (call assert_eq_u64 step (const u64 8))
        (call assert_eq_u64 (cast wrap u64 val) (cast wrap u64 fb))
        (call assert_eq_u64 (get nit idx) (const u64 8))
        (let h2 (get nit buf))
        (let n2 (get nit len))
        (let c2 (get nit cap))
        (let hd2 (get nit head))
        (let i2 (get nit idx))
        (call assert_eq_u64
          (call (inst iter_remaining_at T) h2 n2 c2 hd2 i2)
          (const u64 0))
        (return nit))
      (do
        (let expected
          (if (lt step (const u64 3))
            (add (add base (const u64 10)) step)
            (add base (sub step (const u64 3)))))
        (call assert_eq_u64 (cast wrap u64 val) expected)
        (call println_u64 (cast wrap u64 val))
        (let h3 (get nit buf))
        (let n3 (get nit len))
        (let c3 (get nit cap))
        (let hd3 (get nit head))
        (let i3 (get nit idx))
        (let rem2 (call (inst iter_remaining_at T) h3 n3 c3 hd3 i3))
        (call assert_eq_u64 rem2 (sub (const u64 7) step))
        (call println_u64 rem2)
        (return
          (call (inst iter_wrap_walk T) nit
            (add step (const u64 1)) base fb)))))

  (fn iter_head7_walk
    (type-params (T))
    (params (it (DequeIter T)) (step u64) (base u64) (fb T))
    (ret (DequeIter T)) (effects io alloc abort)
    (let h (get it buf))
    (let n (get it len))
    (let c (get it cap))
    (let hd (get it head))
    (let i (get it idx))
    (call assert_eq_u64
      (call (inst iter_remaining_at T) h n c hd i)
      (sub (const u64 5) step))
    (let st (call (inst iter_next T) it fb))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (if done
      (do
        (call assert_eq_u64 step (const u64 5))
        (call assert_eq_u64 (cast wrap u64 val) (cast wrap u64 fb))
        (call assert_eq_u64 (get nit idx) (const u64 5))
        (let h2 (get nit buf))
        (let n2 (get nit len))
        (let c2 (get nit cap))
        (let hd2 (get nit head))
        (let i2 (get nit idx))
        (call assert_eq_u64
          (call (inst iter_remaining_at T) h2 n2 c2 hd2 i2)
          (const u64 0))
        (return nit))
      (do
        (let expected
          (if (eq step (const u64 0))
            (add base (const u64 40))
            (add (add base (const u64 29)) step)))
        (call assert_eq_u64 (cast wrap u64 val) expected)
        (call println_u64 (cast wrap u64 val))
        (return
          (call (inst iter_head7_walk T) nit
            (add step (const u64 1)) base fb)))))

  (fn check_stagec_type
    (type-params (T))
    (params (label string) (base u64) (fb T))
    (ret unit) (effects io alloc abort)
    (println label)
    (println "iter")
    (let w0 (call (inst new T)))
    (let w1 (call (inst fill_back T) w0 (const u64 5) base))
    (let w2
      (call (inst push_front T) w1 (cast wrap T (add base (const u64 12)))))
    (let w3
      (call (inst push_front T) w2 (cast wrap T (add base (const u64 11)))))
    (let w4
      (call (inst push_front T) w3 (cast wrap T (add base (const u64 10)))))
    (call assert_eq_u64 (get w4 head) (const u64 5))
    (call assert_eq_u64 (get w4 len) (const u64 8))
    (call assert_eq_u64 (get w4 cap) (const u64 8))
    (let wit (call (inst iter T) w4))
    (let wfin (call (inst iter_wrap_walk T) wit (const u64 0) base fb))
    (let wfreed (call (inst iter_free T) wfin))
    (call assert_true wfreed)
    (call println_bool wfreed)
    (println "head7")
    (let p0 (call (inst new T)))
    (let p1
      (call (inst fill_back T) p0 (const u64 4) (add base (const u64 30))))
    (let p2
      (call (inst push_front T) p1 (cast wrap T (add base (const u64 40)))))
    (call assert_eq_u64 (get p2 head) (const u64 7))
    (call assert_eq_u64 (get p2 len) (const u64 5))
    (let pit (call (inst iter T) p2))
    (let pfin (call (inst iter_head7_walk T) pit (const u64 0) base fb))
    (let pfreed (call (inst iter_free T) pfin))
    (call assert_true pfreed)
    (call println_bool pfreed)
    (return (const unit)))

  (fn check_stagec_empty
    (params) (ret unit) (effects io alloc abort)
    (println "iter empty")
    (let v (call (inst new u64)))
    (let it (call (inst iter u64) v))
    (let h (get it buf))
    (let n (get it len))
    (let c (get it cap))
    (let hd (get it head))
    (let i (get it idx))
    (call assert_true (gt h (const i64 0)))
    (call assert_eq_u64 n (const u64 0))
    (call assert_eq_u64 c (const u64 8))
    (call assert_eq_u64 hd (const u64 0))
    (call assert_eq_u64 i (const u64 0))
    (let rem0 (call (inst iter_remaining_at u64) h n c hd i))
    (call assert_eq_u64 rem0 (const u64 0))
    (call println_u64 rem0)
    (let st (call (inst iter_next u64) it (const u64 9999)))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (call assert_true done)
    (call assert_eq_u64 val (const u64 9999))
    (call assert_eq_i64 (get nit buf) h)
    (call assert_eq_u64 (get nit len) (const u64 0))
    (call assert_eq_u64 (get nit cap) (const u64 8))
    (call assert_eq_u64 (get nit head) (const u64 0))
    (call assert_eq_u64 (get nit idx) (const u64 0))
    (call println_u64 val)
    (let h2 (get nit buf))
    (let n2 (get nit len))
    (let c2 (get nit cap))
    (let hd2 (get nit head))
    (let i2 (get nit idx))
    (let rem1 (call (inst iter_remaining_at u64) h2 n2 c2 hd2 i2))
    (call assert_eq_u64 rem1 (const u64 0))
    (call println_u64 rem1)
    (call println_u64 i2)
    (let freed (call (inst iter_free u64) nit))
    (call assert_true freed)
    (call println_bool freed)
    (println "iter empty ok")
    (return (const unit)))

  (fn guard_iter_forged
    (type-params (T))
    (params (h i64) (n u64) (fb T)) (ret unit) (effects alloc abort)
    (let snap (call snapshot_bytes h n))
    (call assert_false (call (inst valid T) h))
    (call assert_eq_u64
      (call (inst iter_remaining T)
        (call (inst snap_iter T) h (const u64 4) (const u64 4)
          (const u64 0) (const u64 0)))
      (const u64 0))
    (let st
      (call (inst iter_next T)
        (call (inst snap_iter T) h (const u64 4) (const u64 4)
          (const u64 0) (const u64 0))
        fb))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (call assert_true done)
    (call assert_eq_u64 (cast wrap u64 val) (cast wrap u64 fb))
    (call assert_eq_i64 (get nit buf) h)
    (call assert_eq_u64 (get nit len) (const u64 4))
    (call assert_eq_u64 (get nit cap) (const u64 4))
    (call assert_eq_u64 (get nit head) (const u64 0))
    (call assert_eq_u64 (get nit idx) (const u64 0))
    (call assert_false (call (inst iter_free T) nit))
    (call assert_true (call same_bytes h snap (const u64 0) n))
    (bytes.free snap)
    (return (const unit)))

  (fn check_stagec_invalid
    (params) (ret unit) (effects io alloc abort)
    (println "iter invalid")
    (let z1 (call (inst zero_iter u64)))
    (call assert_eq_u64 (call (inst iter_remaining u64) z1) (const u64 0))
    (let z2 (call (inst zero_iter u64)))
    (let st (call (inst iter_next u64) z2 (const u64 4242)))
    (let zdone (get st done))
    (let zval (get st value))
    (let znit (get st iter))
    (drop st)
    (call assert_true zdone)
    (call assert_eq_u64 zval (const u64 4242))
    (call assert_eq_i64 (get znit buf) (const i64 0))
    (call assert_eq_u64 (get znit len) (const u64 0))
    (call assert_eq_u64 (get znit cap) (const u64 0))
    (call assert_eq_u64 (get znit head) (const u64 0))
    (call assert_eq_u64 (get znit idx) (const u64 0))
    (call assert_false (call (inst iter_free u64) znit))

    (let zr
      (call (inst snap_iter u64) (const i64 0) (const u64 4)
        (const u64 8) (const u64 0) (const u64 2)))
    (call assert_eq_u64 (call (inst iter_remaining u64) zr) (const u64 0))
    (let znext
      (call (inst snap_iter u64) (const i64 0) (const u64 4)
        (const u64 8) (const u64 0) (const u64 2)))
    (let stz (call (inst iter_next u64) znext (const u64 4243)))
    (let zdone2 (get stz done))
    (let zval2 (get stz value))
    (let znit2 (get stz iter))
    (drop stz)
    (call assert_true zdone2)
    (call assert_eq_u64 zval2 (const u64 4243))
    (call assert_eq_i64 (get znit2 buf) (const i64 0))
    (call assert_eq_u64 (get znit2 len) (const u64 4))
    (call assert_eq_u64 (get znit2 cap) (const u64 8))
    (call assert_eq_u64 (get znit2 head) (const u64 0))
    (call assert_eq_u64 (get znit2 idx) (const u64 2))
    (call assert_false (call (inst iter_free u64) znit2))

    (let zneg
      (call (inst snap_iter u64) (const i64 -1) (const u64 2)
        (const u64 8) (const u64 0) (const u64 1)))
    (call assert_eq_u64 (call (inst iter_remaining u64) zneg)
      (const u64 0))
    (let zneg2
      (call (inst snap_iter u64) (const i64 -1) (const u64 2)
        (const u64 8) (const u64 0) (const u64 1)))
    (let stn (call (inst iter_next u64) zneg2 (const u64 4244)))
    (let ndone (get stn done))
    (let nval (get stn value))
    (let nnit (get stn iter))
    (drop stn)
    (call assert_true ndone)
    (call assert_eq_u64 nval (const u64 4244))
    (call assert_eq_i64 (get nnit buf) (const i64 -1))
    (call assert_eq_u64 (get nnit len) (const u64 2))
    (call assert_eq_u64 (get nnit cap) (const u64 8))
    (call assert_eq_u64 (get nnit head) (const u64 0))
    (call assert_eq_u64 (get nnit idx) (const u64 1))
    (call assert_false (call (inst iter_free u64) nnit))

    ; iter on an invalid Deque sentinel yields an all-zero DequeIter.
    (let badv
      (call (inst snap u64) (const i64 0) (const u64 0)
        (const u64 0) (const u64 0)))
    (let bvit (call (inst iter u64) badv))
    (call assert_eq_i64 (get bvit buf) (const i64 0))
    (call assert_eq_u64 (get bvit len) (const u64 0))
    (call assert_eq_u64 (get bvit cap) (const u64 0))
    (call assert_eq_u64 (get bvit head) (const u64 0))
    (call assert_eq_u64 (get bvit idx) (const u64 0))
    (call assert_eq_u64
      (call (inst iter_remaining_at u64) (const i64 0) (const u64 0)
        (const u64 0) (const u64 0) (const u64 0))
      (const u64 0))
    (call assert_false (call (inst iter_free u64) bvit))

    ; Forged and corrupted headers with live buffers stay byte-identical.
    (let b1 (call forged_header (const u64 3) (const u64 1)
      (const u64 0) (const u64 27)))
    (call (inst guard_iter_forged u8) b1 (const u64 27) (const u8 9))
    (bytes.free b1)
    (let b2 (call forged_header (const u64 4) (const u64 5)
      (const u64 0) (const u64 56)))
    (call (inst guard_iter_forged u64) b2 (const u64 56) (const u64 77))
    (bytes.free b2)
    (let c0 (call (inst new u8)))
    (let ch (get c0 buf))
    (drop c0)
    (let cor (bytes.store_u64_le ch (const u64 0) (const u64 3)))
    (call (inst guard_iter_forged u8) ch (const u64 32) (const u8 9))
    (bytes.free ch)

    ; u16 unsupported stride: sentinel and forged header iterator handles.
    (let u0 (call (inst new u16)))
    (let uit (call (inst iter u16) u0))
    (call assert_eq_i64 (get uit buf) (const i64 0))
    (call assert_eq_u64 (get uit len) (const u64 0))
    (call assert_eq_u64 (get uit cap) (const u64 0))
    (call assert_eq_u64 (get uit head) (const u64 0))
    (call assert_eq_u64 (get uit idx) (const u64 0))
    (call assert_eq_u64
      (call (inst iter_remaining u16)
        (call (inst snap_iter u16) (const i64 0) (const u64 0)
          (const u64 0) (const u64 0) (const u64 0)))
      (const u64 0))
    (call assert_false (call (inst iter_free u16) uit))
    (let u1 (call (inst new u16)))
    (let uit1 (call (inst iter u16) u1))
    (let ust (call (inst iter_next u16) uit1 (const u16 77)))
    (let udone (get ust done))
    (let uval (get ust value))
    (let unit2 (get ust iter))
    (drop ust)
    (call assert_true udone)
    (call assert_eq_u64 (cast wrap u64 uval) (const u64 77))
    (call assert_eq_i64 (get unit2 buf) (const i64 0))
    (call assert_eq_u64 (get unit2 len) (const u64 0))
    (call assert_eq_u64 (get unit2 cap) (const u64 0))
    (call assert_eq_u64 (get unit2 head) (const u64 0))
    (call assert_eq_u64 (get unit2 idx) (const u64 0))
    (call assert_false (call (inst iter_free u16) unit2))
    (let b16 (call forged_header (const u64 4) (const u64 1)
      (const u64 0) (const u64 32)))
    (call (inst guard_iter_forged u16) b16 (const u64 32) (const u16 77))
    (bytes.free b16)
    (println "iter invalid ok")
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
    (call check_stageb_invalid)
    (call check_stageb_forged)
    (call check_stageb_u16)
    (call (inst check_stageb_type u8) "u8" (const u64 10)
      (const u8 200))
    (call (inst check_stageb_type u32) "u32" (const u64 1000)
      (const u32 3000000000))
    (call (inst check_stageb_type u64) "u64" (const u64 100000)
      (const u64 9000000000000))
    (call (inst check_stagec_type u8) "u8" (const u64 10)
      (const u8 200))
    (call (inst check_stagec_type u32) "u32" (const u64 1000)
      (const u32 3000000000))
    (call (inst check_stagec_type u64) "u64" (const u64 100000)
      (const u64 9000000000000))
    (call check_stagec_empty)
    (call check_stagec_invalid)
    (println "iter ok")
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
for needle in ("gdeque_5F_5Fpop_5Ffront__",
               "gdeque_5F_5Fpop_5Fback__",
               "gdeque_5F_5Fpop_5Ffront_5Fh__",
               "gdeque_5F_5Fpop_5Fback_5Fh__",
               "gdeque_5F_5Fset__",
               "gdeque_5F_5Fset_5Fh__",
               "gdeque_5F_5Fclear__",
               "gdeque_5F_5Fiter__",
               "gdeque_5F_5Fiter_5Fnext__",
               "gdeque_5F_5Fiter_5Fremaining__",
               "gdeque_5F_5Fiter_5Ffree__"):
    if not any(needle in sym for sym in syms):
        fail(f"emit-llvm missing monomorphized instance for {needle}")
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
    "(type struct std__gdeque__DequePop (type-params (T)) (field deque (std__gdeque__Deque T)) (field value T))",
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
    "(fn std__gdeque__pop_front_h (type-params (T))",
    "(fn std__gdeque__pop_back_h (type-params (T))",
    "(fn std__gdeque__set_h (type-params (T))",
    "(fn std__gdeque__pop_front (type-params (T))",
    "(fn std__gdeque__pop_back (type-params (T))",
    "(fn std__gdeque__set (type-params (T))",
    "(fn std__gdeque__set_h (type-params (T))",
    "(fn std__gdeque__clear (type-params (T))",
    "(fn std__gdeque__free (type-params (T))",
    "(type struct std__gdeque__DequeIter (type-params (T)) (field buf i64) (field len u64) (field cap u64) (field head u64) (field idx u64))",
    "(type struct std__gdeque__DequeStep (type-params (T)) (field done bool) (field value T) (field iter (std__gdeque__DequeIter T)))",
    "(fn std__gdeque__iter (type-params (T))",
    "(fn std__gdeque__iter_next (type-params (T))",
    "(fn std__gdeque__iter_remaining (type-params (T))",
    "(fn std__gdeque__iter_free (type-params (T))",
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

# Cross-module iterator use: .anh templates + consuming program with explicit inst.
iter_lib_src = cross / "gdeque_iter_lib.anl"
iter_lib_src.write_text(f'''(anl 1
  (module gdeque_iter_cross_lib)
  (import "{ANLS}/gdeque.anl"
    (only Deque DequeIter DequeStep new push_back push_front iter
          iter_next iter_remaining iter_free))
  (fn iter_sum_u64
    (params (x u64)) (ret u64) (effects alloc)
    (let d (call (inst new u64)))
    (let d1 (call (inst push_back u64) d x))
    (let d2 (call (inst push_front u64) d1 (add x (const u64 1))))
    (let d3 (call (inst push_back u64) d2 (add x (const u64 2))))
    (let it (call (inst iter u64) d3))
    (let s0 (call (inst iter_next u64) it (const u64 0)))
    (let v0 (get s0 value))
    (let it1 (get s0 iter))
    (drop s0)
    (let rem1
      (call (inst iter_remaining u64)
        (make (DequeIter u64)
          (field buf (get it1 buf))
          (field len (get it1 len))
          (field cap (get it1 cap))
          (field head (get it1 head))
          (field idx (get it1 idx)))))
    (let s1 (call (inst iter_next u64) it1 (const u64 0)))
    (let v1 (get s1 value))
    (let it2 (get s1 iter))
    (drop s1)
    (let s2 (call (inst iter_next u64) it2 (const u64 0)))
    (let v2 (get s2 value))
    (let it3 (get s2 iter))
    (drop s2)
    (let freed (call (inst iter_free u64) it3))
    (if freed
      (do
        (return (add (add v0 v1) (add v2 rem1))))
      (do
        (return (const u64 0))))))
''')
iter_lib_anh = cross / "gdeque_iter_lib.anh"
iter_lib_anh2 = cross / "gdeque_iter_lib2.anh"
ri1 = run("anh", iter_lib_src, "-o", iter_lib_anh)
ri2 = run("anh", iter_lib_src, "-o", iter_lib_anh2)
if ri1.returncode != 0 or ri1.stderr or ri2.returncode != 0 or ri2.stderr:
    fail("iter anh generation failed", ri1.stderr, ri2.stderr)
if not iter_lib_anh.exists() or not iter_lib_anh2.exists():
    fail("iter anh did not write interface files")
if iter_lib_anh.read_bytes() != iter_lib_anh2.read_bytes():
    fail("iter anh output is not deterministic")
iter_anh_text = iter_lib_anh.read_text()
iter_anh_needles = [
    "(type struct std__gdeque__DequeIter (type-params (T)) (field buf i64) (field len u64) (field cap u64) (field head u64) (field idx u64))",
    "(type struct std__gdeque__DequeStep (type-params (T)) (field done bool) (field value T) (field iter (std__gdeque__DequeIter T)))",
    "(fn std__gdeque__iter (type-params (T))",
    "(fn std__gdeque__iter_next (type-params (T))",
    "(fn std__gdeque__iter_remaining (type-params (T))",
    "(fn std__gdeque__iter_free (type-params (T))",
]
for needle in iter_anh_needles:
    if needle not in iter_anh_text:
        fail(f"iter .anh missing {needle!r}", iter_anh_text)
print(f"iter cross-module .anh sha256={sha256(iter_lib_anh.read_bytes())}")
rchk2 = run("anh", "--check", iter_lib_anh, iter_lib_src)
if (rchk2.returncode != 0 or rchk2.stderr or
        b"anh check ok: gdeque_iter_cross_lib" not in rchk2.stdout):
    fail("iter anh --check failed", rchk2.stdout, rchk2.stderr)
print("iter anh --check:", rchk2.stdout.decode("utf-8").strip())

iter_main_src = cross / "gdeque_iter_main.anl"
iter_main_src.write_text(f'''(anl 1
  (module gdeque_iter_cross_main)
  (import "{iter_lib_src}" (only iter_sum_u64))
  (import "{ANLS}/gdeque.anl"
    (only Deque DequeIter DequeStep new push_back push_front iter
          iter_next iter_remaining iter_free))
  (import "{ANLS}/io.anl" (only println_u64))
  (import "{ANLS}/testing.anl" (only assert_true assert_eq_u64))
  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call println_u64 (call iter_sum_u64 (const u64 41)))
    (let d (call (inst new u8)))
    (let d1 (call (inst push_front u8) d (const u8 5)))
    (let d2 (call (inst push_back u8) d1 (const u8 6)))
    (let it (call (inst iter u8) d2))
    (let s (call (inst iter_next u8) it (const u8 0)))
    (let val (get s value))
    (let it2 (get s iter))
    (drop s)
    (call assert_eq_u64 (cast wrap u64 val) (const u64 5))
    (call println_u64 (cast wrap u64 val))
    (let rem
      (call (inst iter_remaining u8)
        (make (DequeIter u8)
          (field buf (get it2 buf))
          (field len (get it2 len))
          (field cap (get it2 cap))
          (field head (get it2 head))
          (field idx (get it2 idx)))))
    (call assert_eq_u64 rem (const u64 1))
    (call println_u64 rem)
    (let freed (call (inst iter_free u8) it2))
    (call assert_true freed)
    (call println_u64 (const u64 1))
    (return (const u32 0))))
''')
iter_cross_expected = b"128\n5\n1\n1\n"
ric = run("check", iter_main_src)
if (ric.returncode != 0 or ric.stderr or
        b"check ok: gdeque_iter_cross_main" not in ric.stdout):
    fail("iter cross check failed", ric.stdout, ric.stderr)
print("iter cross check:", ric.stdout.decode("utf-8").strip())
rir = run("run", iter_main_src)
if rir.returncode != 0 or rir.stderr:
    fail("iter cross interpreter failed", f"rc={rir.returncode}", rir.stderr)
iter_cross_interp_lines = split_interp(rir.stdout, iter_cross_expected)
if iter_cross_interp_lines is None:
    fail("iter cross interpreter stdout mismatch",
         f"expected: {iter_cross_expected!r}", f"got: {rir.stdout!r}")
iter_cross_exe = cross / "gdeque_iter_main"
rib = run("build", iter_main_src, "-o", iter_cross_exe)
if rib.returncode != 0 or rib.stderr:
    fail("iter cross native build failed", rib.stderr)
ri_n = subprocess.run([str(iter_cross_exe)], cwd=str(ROOT),
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      env=asan_env())
if ri_n.returncode != 0:
    fail("iter cross native executable failed", f"rc={ri_n.returncode}",
         ri_n.stderr)
check_sanitizer("iter cross native", ri_n.stderr)
if ri_n.stderr:
    fail("iter cross native executable wrote stderr", ri_n.stderr)
if ri_n.stdout != iter_cross_expected:
    fail("iter cross native stdout mismatch",
         f"expected: {iter_cross_expected!r}", f"got: {ri_n.stdout!r}")
if iter_cross_interp_lines != ri_n.stdout.splitlines():
    fail("iter cross interpreter/native stdout lines differ",
         iter_cross_interp_lines, ri_n.stdout.splitlines())
print("iter cross program stdout:")
sys.stdout.write(ri_n.stdout.decode("utf-8"))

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
    ("set wrong value type",
     f'''(anl 1 (module gdeque_bad_set_type)
  (import "{ANLS}/gdeque.anl" (only Deque new set))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let d2 (call (inst set u64) d (const u64 0) (const u32 1)))
    (drop d2)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("pop_front wrong fallback type",
     f'''(anl 1 (module gdeque_bad_pop_type)
  (import "{ANLS}/gdeque.anl" (only Deque new pop_front))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let r (call (inst pop_front u64) d (const u32 0)))
    (drop r)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("set_h wrong value type",
     f'''(anl 1 (module gdeque_bad_set_h_type)
  (import "{ANLS}/gdeque.anl" (only Deque new set_h))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let h (get d buf))
    (let ok (call (inst set_h u64) h (const u64 0) (const u32 1)))
    (drop d)
    (drop ok)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("pop_back_h wrong arity",
     f'''(anl 1 (module gdeque_bad_pop_back_h_arity)
  (import "{ANLS}/gdeque.anl" (only Deque new pop_back_h))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let h (get d buf))
    (let x (call (inst pop_back_h u64) h))
    (drop d)
    (drop x)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID",)),
    ("consumed deque after pop_front",
     f'''(anl 1 (module gdeque_bad_moved_pop)
  (import "{ANLS}/gdeque.anl" (only Deque new pop_front))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let r (call (inst pop_front u64) d (const u64 0)))
    (let h (get d buf))
    (drop r)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("iter wrong arg type",
     f'''(anl 1 (module gdeque_bad_iter_type)
  (import "{ANLS}/gdeque.anl" (only Deque new iter))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u32)))
    (let it (call (inst iter u64) d))
    (drop it)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("iter_next wrong fallback type",
     f'''(anl 1 (module gdeque_bad_iter_next_type)
  (import "{ANLS}/gdeque.anl" (only Deque new iter iter_next))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let it (call (inst iter u64) d))
    (let s (call (inst iter_next u64) it (const u32 0)))
    (drop s)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "call argument type mismatch")),
    ("iter_next wrong arity",
     f'''(anl 1 (module gdeque_bad_iter_next_arity)
  (import "{ANLS}/gdeque.anl" (only Deque new iter iter_next))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let it (call (inst iter u64) d))
    (let s (call (inst iter_next u64) it))
    (drop s)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID",)),
    ("consumed iterator",
     f'''(anl 1 (module gdeque_bad_moved_iter)
  (import "{ANLS}/gdeque.anl" (only Deque new iter iter_next))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let it (call (inst iter u64) d))
    (let s (call (inst iter_next u64) it (const u64 0)))
    (let h (get it buf))
    (drop s)
    (return (const u32 0))))
''',
     ("E_INIT_READ", "use of moved local")),
    ("iter missing inst",
     f'''(anl 1 (module gdeque_bad_iter_inst)
  (import "{ANLS}/gdeque.anl" (only Deque new iter iter_next))
  (fn main (params) (ret u32) (effects alloc)
    (let d (call (inst new u64)))
    (let it (call (inst iter u64) d))
    (let s (call iter_next it (const u64 0)))
    (drop s)
    (return (const u32 0))))
''',
     ("E_TYPE_INVALID", "has type parameters; use (call (inst", "iter_next")),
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
