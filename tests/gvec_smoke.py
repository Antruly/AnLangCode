#!/usr/bin/env python3
"""Verify std.gvec generic Vec<T> container on interpreter and native backends."""
import os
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


def run(*args, cwd=ROOT):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(cwd),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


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


# Expected program output: for each element type the vector grows from the
# initial capacity 4 through 8, 16 to 32 while filling 20 elements, reports
# len/capacity/get_or hit+miss, then clear keeps capacity and push after
# clear appends one element.
expected_lines = []
for label, base, last, fallback, ops_base, setval, ops_fallback in [
    ("u8", 10, 29, 200, 40, 150, 255),
    ("u32", 1000, 1019, 3000000000, 4000, 123456, 3000000000),
    ("u64", 100000, 100019, 9000000000000, 100000, 777777,
     9000000000000),
]:
    expected_lines.extend([
        label,
        "20",
        "32",
        str(base),
        str(last),
        str(fallback),
        "cleared",
        "0",
        "32",
        "1",
        str(fallback),
        "ops",
        str(ops_base + 3),
        "3",
        "4",
        "4",
        "4",
        str(setval),
        str(setval),
        str(setval),
        str(ops_fallback),
        str(setval + 3),
        str(ops_fallback),
        "0",
        "8",
        str(ops_fallback),
        "ops ok",
    ])
expected_lines.extend(["sentinel ok", "bounds ok"])
for label, base, count in [("u8", 10, 20), ("u32", 1000, 20),
                           ("u64", 100000, 20)]:
    expected_lines.append(f"iter {label}")
    expected_lines.extend(str(base + i) for i in range(count))
    expected_lines.extend(["20", "0", "1"])
expected_lines.extend([
    "iter empty", "9999", "iter empty ok",
    "iter invalid", "iter invalid ok",
    "iter free", "11", "iter free ok",
    "iter ok", "gvec smoke ok",
])
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgvec-"))
src = tmp / "gvec_smoke.anl"
src.write_text(f'''(anl 1 (module gvec_smoke_test)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec Pop Iter IterStep new push pop set len capacity get_or
          clear free len_h capacity_h get_or_h pop_h set_h header_len
          max_cap initial_cap iter iter_next iter_remaining iter_free))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_u64 assert_eq_i64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))

  ; Build a header-only Vec value from Copy scalar fields so the Vec-taking
  ; read functions can be exercised without consuming the live vector.
  (fn snap
    (type-params (T))
    (params (h i64) (n u64) (c u64)) (ret (Vec T)) (effects)
    (return
      (make (Vec T)
        (field buf h)
        (field len n)
        (field cap c))))

  ; Thread push<T> through recursion because Vec<T> is a linear struct.
  (fn fill
    (type-params (T))
    (params (v (Vec T)) (n u64) (val u64)) (ret (Vec T)) (effects alloc)
    (if (eq n (const u64 0)) (do (return v)) (do))
    (let nv (call (inst push T) v (cast wrap T val)))
    (return
      (call (inst fill T) nv (sub n (const u64 1))
        (add val (const u64 1)))))

  ; Sum every byte of a live buffer so unchanged-buffer assertions compare
  ; the full header and element area, not just selected fields.
  (fn buf_sum
    (params (h i64) (off u64) (end u64)) (ret u64) (effects alloc)
    (if (ge off end) (do (return (const u64 0))) (do))
    (let b (cast wrap u64 (bytes.get_u8 h off (const u32 0))))
    (return
      (add b
        (call buf_sum h (add off (const u64 1)) end))))

  (fn pop_expect
    (type-params (T))
    (params (v (Vec T)) (fallback T) (expect u64) (cap u64))
    (ret (Vec T)) (effects alloc abort)
    (let r (call (inst pop T) v fallback))
    (let nv (get r vec))
    (let val (get r value))
    (drop r)
    (call assert_eq_u64 (cast wrap u64 val) expect)
    (call assert_eq_u64 (get nv cap) cap)
    (call assert_eq_u64 (call (inst capacity_h T) (get nv buf)) cap)
    (return nv))

  (fn check_ops_empty
    (type-params (T))
    (params (setval u64) (fallback T))
    (ret (Vec T)) (effects alloc abort)
    (let sz (sizeof T))
    (let v0 (call (inst new T)))
    (let h (get v0 buf))
    (call assert_true (gt h (const i64 0)))
    (call assert_eq_u64 (get v0 len) (const u64 0))
    (call assert_eq_u64 (get v0 cap) (const u64 4))
    (let total4 (add (call header_len) (mul (const u64 4) sz)))
    (let sum0 (call buf_sum h (const u64 0) total4))

    ; Empty pop returns fallback and leaves the buffer byte-for-byte unchanged.
    (let r0 (call (inst pop T) v0 fallback))
    (let pv0 (get r0 vec))
    (let val0 (get r0 value))
    (drop r0)
    (call assert_eq_u64 (cast wrap u64 val0) (cast wrap u64 fallback))
    (call assert_eq_i64 (get pv0 buf) h)
    (call assert_eq_u64 (get pv0 len) (const u64 0))
    (call assert_eq_u64 (get pv0 cap) (const u64 4))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 0) (const u64 0))
      (const u64 4))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8) (const u64 0))
      (const u64 0))
    (let sump0
      (cast wrap u64 (call (inst pop_h T) h fallback)))
    (call assert_eq_u64 sump0 (cast wrap u64 fallback))
    (call assert_eq_u64 (call buf_sum h (const u64 0) total4) sum0)

    ; Empty/out-of-range set and set_h are no-write failures.
    (let vs0 (call (inst set T) pv0 (const u64 0) (cast wrap T setval)))
    (call assert_eq_i64 (get vs0 buf) h)
    (call assert_eq_u64 (get vs0 len) (const u64 0))
    (call assert_eq_u64 (get vs0 cap) (const u64 4))
    (call assert_eq_u64 (call buf_sum h (const u64 0) total4) sum0)
    (call assert_false
      (call (inst set_h T) h (const u64 0)
        (cast wrap T (add setval (const u64 1)))))
    (call assert_eq_u64 (call buf_sum h (const u64 0) total4) sum0)
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 0) fallback))
      (cast wrap u64 fallback))

    (return vs0))

  (fn check_ops_basic
    (type-params (T))
    (params (vs0 (Vec T)) (base u64) (setval u64) (fallback T))
    (ret (Vec T)) (effects io alloc abort)
    (let h (get vs0 buf))
    (let sz (sizeof T))
    (let total4 (add (call header_len) (mul (const u64 4) sz)))
    ; Fill exactly to capacity 4, then pop across the capacity boundary.
    (let vfill (call (inst fill T) vs0 (const u64 4) base))
    (call assert_eq_i64 (get vfill buf) h)
    (call assert_eq_u64 (get vfill len) (const u64 4))
    (call assert_eq_u64 (get vfill cap) (const u64 4))
    (let r1 (call (inst pop T) vfill fallback))
    (let pv1 (get r1 vec))
    (let val1 (get r1 value))
    (drop r1)
    (call assert_eq_u64 (cast wrap u64 val1) (add base (const u64 3)))
    (call assert_eq_i64 (get pv1 buf) h)
    (call assert_eq_u64 (get pv1 len) (const u64 3))
    (call assert_eq_u64 (get pv1 cap) (const u64 4))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 3))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 4))
    (call assert_eq_u64 (bytes.len h) total4)
    (println "ops")
    (call println_u64 (cast wrap u64 val1))
    (call println_u64 (get pv1 len))
    (call println_u64 (get pv1 cap))

    ; Push after pop reuses the existing capacity (same handle, cap 4).
    (let vpush1 (call (inst push T) pv1 (cast wrap T setval)))
    (call assert_eq_i64 (get vpush1 buf) h)
    (call assert_eq_u64 (get vpush1 len) (const u64 4))
    (call assert_eq_u64 (get vpush1 cap) (const u64 4))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 4))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 4))
    (call assert_eq_u64 (bytes.len h) total4)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 3) fallback))
      setval)
    (call println_u64 (get vpush1 len))
    (call println_u64 (get vpush1 cap))
    (let vpush2
      (call (inst push T) vpush1
        (cast wrap T (add setval (const u64 1)))))
    (call assert_eq_i64 (get vpush2 buf) h)
    (call assert_eq_u64 (get vpush2 len) (const u64 5))
    (call assert_eq_u64 (get vpush2 cap) (const u64 8))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 8))

    ; set in range overwrites and is visible to get_or and get_or_h.
    (let vs1 (call (inst set T) vpush2 (const u64 1) (cast wrap T setval)))
    (call assert_eq_i64 (get vs1 buf) h)
    (call assert_eq_u64 (get vs1 len) (const u64 5))
    (call assert_eq_u64 (get vs1 cap) (const u64 8))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 5))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 1) fallback))
      setval)
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get vs1 len) (get vs1 cap))
          (const u64 1) fallback))
      setval)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 0) fallback))
      base)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 2) fallback))
      (add base (const u64 2)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 1) fallback)))
    (call println_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get vs1 len) (get vs1 cap))
          (const u64 1) fallback)))
    (return vs1))

  (fn check_ops_oor
    (type-params (T))
    (params (vs1 (Vec T)) (setval u64) (fallback T))
    (ret (Vec T)) (effects io alloc abort)
    (let h (get vs1 buf))
    ; set out of range (idx == len and u64 max) leaves the vector/buffer intact.
    (let vs2
      (call (inst set T) vs1 (const u64 5)
        (cast wrap T (add setval (const u64 7)))))
    (call assert_eq_i64 (get vs2 buf) h)
    (call assert_eq_u64 (get vs2 len) (const u64 5))
    (call assert_eq_u64 (get vs2 cap) (const u64 8))
    (let vs3
      (call (inst set T) vs2 (const u64 18446744073709551615)
        (cast wrap T (add setval (const u64 8)))))
    (call assert_eq_i64 (get vs3 buf) h)
    (call assert_eq_u64 (get vs3 len) (const u64 5))
    (call assert_eq_u64 (get vs3 cap) (const u64 8))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 5))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 1) fallback))
      setval)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 3) fallback))
      setval)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 4) fallback))
      (add setval (const u64 1)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 1) fallback)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 5) fallback)))

    ; set_h writes in range and rejects out-of-range indices with no write.
    (call assert_true
      (call (inst set_h T) h (const u64 2)
        (cast wrap T (add setval (const u64 3)))))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 5))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 2) fallback))
      (add setval (const u64 3)))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get vs3 len) (get vs3 cap))
          (const u64 2) fallback))
      (add setval (const u64 3)))
    (call assert_false
      (call (inst set_h T) h (const u64 5)
        (cast wrap T (add setval (const u64 9)))))
    (call assert_false
      (call (inst set_h T) h (const u64 18446744073709551615)
        (cast wrap T (add setval (const u64 10)))))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 2) fallback))
      (add setval (const u64 3)))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h (const u64 2) fallback)))
    (return vs3))

  (fn check_ops_popall
    (type-params (T))
    (params (vs3 (Vec T)) (base u64) (setval u64) (fallback T))
    (ret unit) (effects io alloc abort)
    (let h (get vs3 buf))
    (let sz (sizeof T))
    ; Pop every remaining element; capacity 8 is never shrunk.
    (let vp0
      (call (inst pop_expect T) vs3 fallback
        (add setval (const u64 1)) (const u64 8)))
    (call assert_eq_u64 (get vp0 len) (const u64 4))
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 4))
    (let vp1 (call (inst pop_expect T) vp0 fallback setval (const u64 8)))
    (call assert_eq_u64 (get vp1 len) (const u64 3))
    (let vp2
      (call (inst pop_expect T) vp1 fallback
        (add setval (const u64 3)) (const u64 8)))
    (call assert_eq_u64 (get vp2 len) (const u64 2))
    (let vp3 (call (inst pop_expect T) vp2 fallback setval (const u64 8)))
    (call assert_eq_u64 (get vp3 len) (const u64 1))
    (let vp4 (call (inst pop_expect T) vp3 fallback base (const u64 8)))
    (call assert_eq_u64 (get vp4 len) (const u64 0))
    (call assert_eq_u64 (get vp4 cap) (const u64 8))
    (call assert_eq_i64 (get vp4 buf) h)
    (call assert_eq_u64 (call (inst len_h T) h) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h) (const u64 8))
    (let total8 (add (call header_len) (mul (const u64 8) sz)))
    (call assert_eq_u64 (bytes.len h) total8)

    ; Empty pop on the len=0/cap=8 vector also leaves bytes unchanged.
    (let sume (call buf_sum h (const u64 0) total8))
    (let rempty (call (inst pop T) vp4 fallback))
    (let pve (get rempty vec))
    (let vale (get rempty value))
    (drop rempty)
    (call assert_eq_u64 (cast wrap u64 vale) (cast wrap u64 fallback))
    (call assert_eq_i64 (get pve buf) h)
    (call assert_eq_u64 (get pve len) (const u64 0))
    (call assert_eq_u64 (get pve cap) (const u64 8))
    (call assert_eq_u64 (call buf_sum h (const u64 0) total8) sume)
    (let ph (cast wrap u64 (call (inst pop_h T) h fallback)))
    (call assert_eq_u64 ph (cast wrap u64 fallback))
    (call assert_eq_u64 (call buf_sum h (const u64 0) total8) sume)
    (call println_u64 (cast wrap u64 vale))
    (call println_u64 (get pve len))
    (call println_u64 (get pve cap))
    (call println_u64 ph)
    (call (inst free T) pve)
    (return (const unit)))

  (fn check_ops_mismatch
    (type-params (T))
    (params (base u64) (setval u64) (fallback T))
    (ret unit) (effects alloc abort)
    (let sz (sizeof T))
    ; Header/field mismatch leaves pop/set unchanged; handle helpers validate
    ; the header directly instead of stale Vec fields.
    (let vv0 (call (inst new T)))
    (let vv1 (call (inst push T) vv0 (cast wrap T base)))
    (let vv2
      (call (inst push T) vv1 (cast wrap T (add base (const u64 1)))))
    (let hh (get vv2 buf))
    (let cap0 (get vv2 cap))
    (call assert_eq_u64 (call (inst len_h T) hh) (const u64 2))
    (let totalm (add (call header_len) (mul cap0 sz)))
    (let summ (call buf_sum hh (const u64 0) totalm))
    (let corrupt
      (call (inst snap T) hh (const u64 1)
        (add cap0 (const u64 1))))
    (let rm (call (inst pop T) corrupt fallback))
    (let cm (get rm vec))
    (let valm (get rm value))
    (drop rm)
    (call assert_eq_u64 (cast wrap u64 valm) (cast wrap u64 fallback))
    (call assert_eq_i64 (get cm buf) hh)
    (call assert_eq_u64 (get cm len) (const u64 1))
    (call assert_eq_u64 (get cm cap) (add cap0 (const u64 1)))
    (let cs (call (inst set T) cm (const u64 0) (cast wrap T setval)))
    (call assert_eq_i64 (get cs buf) hh)
    (call assert_eq_u64 (get cs len) (const u64 1))
    (call assert_eq_u64 (get cs cap) (add cap0 (const u64 1)))
    (call assert_eq_u64 (call buf_sum hh (const u64 0) totalm) summ)
    (call assert_eq_u64 (call (inst len_h T) hh) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h T) hh) cap0)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) hh (const u64 0) fallback))
      base)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) hh (const u64 1) fallback))
      (add base (const u64 1)))
    (let ph2 (cast wrap u64 (call (inst pop_h T) hh fallback)))
    (call assert_eq_u64 ph2 (add base (const u64 1)))
    (call assert_eq_u64 (call (inst len_h T) hh) (const u64 1))
    (call assert_true
      (call (inst set_h T) hh (const u64 0) (cast wrap T setval)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) hh (const u64 0) fallback))
      setval)
    (call assert_eq_u64 (call (inst len_h T) hh) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h T) hh) cap0)
    (drop vv2)
    (drop cs)
    (call (inst free T) (call (inst snap T) hh (const u64 1) cap0))
    (return (const unit)))

  (fn check_ops
    (type-params (T))
    (params (base u64) (setval u64) (fallback T))
    (ret unit) (effects io alloc abort)
    (let v0 (call (inst check_ops_empty T) setval fallback))
    (let v1 (call (inst check_ops_basic T) v0 base setval fallback))
    (let v2 (call (inst check_ops_oor T) v1 setval fallback))
    (call (inst check_ops_popall T) v2 base setval fallback)
    (call (inst check_ops_mismatch T) base setval fallback)
    (println "ops ok")
    (return (const unit)))

  (fn snap_iter
    (type-params (T))
    (params (h i64) (n u64) (c u64) (i u64)) (ret (Iter T)) (effects)
    (return
      (make (Iter T)
        (field buf h)
        (field len n)
        (field cap c)
        (field idx i))))

  (fn zero_iter
    (type-params (T))
    (params) (ret (Iter T)) (effects)
    (return
      (make (Iter T)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))
        (field idx (const u64 0)))))

  (fn iter_drain
    (type-params (T))
    (params (it (Iter T)) (base u64) (count u64) (step u64)
      (fallback T))
    (ret (Iter T)) (effects io alloc abort)
    (let h (get it buf))
    (let n (get it len))
    (let c (get it cap))
    (let i (get it idx))
    (call assert_eq_u64
      (call (inst iter_remaining T)
        (call (inst snap_iter T) h n c i))
      (sub count step))
    (let st (call (inst iter_next T) it fallback))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (if done
      (do
        (call assert_eq_u64 step count)
        (call assert_eq_u64 (get nit idx) count)
        (call assert_eq_u64 (get nit len) count)
        (let h2 (get nit buf))
        (let n2 (get nit len))
        (let c2 (get nit cap))
        (let i2 (get nit idx))
        (call assert_eq_u64
          (call (inst iter_remaining T)
            (call (inst snap_iter T) h2 n2 c2 i2))
          (const u64 0))
        (call assert_eq_u64 (cast wrap u64 val)
          (cast wrap u64 fallback))
        (return nit))
      (do
        (call assert_eq_u64 (cast wrap u64 val) (add base step))
        (call println_u64 (cast wrap u64 val))
        (return
          (call (inst iter_drain T) nit base count
            (add step (const u64 1)) fallback)))))

  (fn check_iter
    (type-params (T))
    (params (base u64) (count u64) (fallback T))
    (ret unit) (effects io alloc abort)
    (let v0 (call (inst new T)))
    (let v1 (call (inst fill T) v0 count base))
    (let it (call (inst iter T) v1))
    (let fin
      (call (inst iter_drain T) it base count (const u64 0) fallback))
    (call assert_eq_u64 (get fin idx) count)
    (call assert_eq_u64 (get fin len) count)
    (let fh (get fin buf))
    (let fn (get fin len))
    (let fc (get fin cap))
    (let fi (get fin idx))
    (let frem
      (call (inst iter_remaining T)
        (call (inst snap_iter T) fh fn fc fi)))
    (call assert_eq_u64 frem (const u64 0))
    (call println_u64 (get fin idx))
    (call println_u64 frem)
    (call assert_true (call (inst iter_free T) fin))
    (call println_u64 (const u64 1))
    (return (const unit)))

  (fn check_iter_empty
    (params) (ret unit) (effects io alloc abort)
    (let v (call (inst new u64)))
    (let it (call (inst iter u64) v))
    (let h (get it buf))
    (let n (get it len))
    (let c (get it cap))
    (let i (get it idx))
    (call assert_eq_u64
      (call (inst iter_remaining u64)
        (call (inst snap_iter u64) h n c i))
      (const u64 0))
    (let st (call (inst iter_next u64) it (const u64 9999)))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (call assert_true done)
    (call assert_eq_u64 val (const u64 9999))
    (call assert_eq_u64 (get nit len) (const u64 0))
    (call assert_eq_u64 (get nit idx) (const u64 0))
    (let nh (get nit buf))
    (let nn (get nit len))
    (let nc (get nit cap))
    (let ni (get nit idx))
    (call assert_eq_u64
      (call (inst iter_remaining u64)
        (call (inst snap_iter u64) nh nn nc ni))
      (const u64 0))
    (call println_u64 val)
    (call assert_true (call (inst iter_free u64) nit))
    (println "iter empty ok")
    (return (const unit)))

  (fn check_iter_invalid
    (params) (ret unit) (effects io alloc abort)
    (let z1 (call (inst zero_iter u64)))
    (call assert_eq_u64 (call (inst iter_remaining u64) z1)
      (const u64 0))
    (let z2 (call (inst zero_iter u64)))
    (let st (call (inst iter_next u64) z2 (const u64 4242)))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (call assert_true done)
    (call assert_eq_u64 val (const u64 4242))
    (call assert_eq_i64 (get nit buf) (const i64 0))
    (call assert_eq_u64 (get nit len) (const u64 0))
    (call assert_eq_u64 (get nit cap) (const u64 0))
    (call assert_eq_u64 (get nit idx) (const u64 0))
    (call assert_false (call (inst iter_free u64) nit))
    (let z3 (call (inst zero_iter u64)))
    (call assert_false (call (inst iter_free u64) z3))
    (let bad1 (call (inst new u16)))
    (let itb1 (call (inst iter u16) bad1))
    (call assert_eq_u64 (call (inst iter_remaining u16) itb1)
      (const u64 0))
    (let bad2 (call (inst new u16)))
    (let itb2 (call (inst iter u16) bad2))
    (let st2 (call (inst iter_next u16) itb2 (const u16 77)))
    (let done2 (get st2 done))
    (let val2 (get st2 value))
    (let nit2 (get st2 iter))
    (drop st2)
    (call assert_true done2)
    (call assert_eq_u64 (cast wrap u64 val2) (const u64 77))
    (call assert_eq_i64 (get nit2 buf) (const i64 0))
    (call assert_eq_u64 (get nit2 len) (const u64 0))
    (call assert_eq_u64 (get nit2 cap) (const u64 0))
    (call assert_eq_u64 (get nit2 idx) (const u64 0))
    (call assert_false (call (inst iter_free u16) nit2))
    (let bad3 (call (inst new u16)))
    (let itb3 (call (inst iter u16) bad3))
    (call assert_eq_i64 (get itb3 buf) (const i64 0))
    (call assert_eq_u64 (get itb3 len) (const u64 0))
    (call assert_eq_u64 (get itb3 cap) (const u64 0))
    (call assert_eq_u64 (get itb3 idx) (const u64 0))
    (call assert_false (call (inst iter_free u16) itb3))
    (println "iter invalid ok")
    (return (const unit)))

  (fn check_iter_free_once
    (params) (ret unit) (effects io alloc abort)
    (let v0 (call (inst new u64)))
    (let v1 (call (inst push u64) v0 (const u64 11)))
    (let v2 (call (inst push u64) v1 (const u64 22)))
    (let it (call (inst iter u64) v2))
    (let st (call (inst iter_next u64) it (const u64 0)))
    (let done (get st done))
    (let val (get st value))
    (let nit (get st iter))
    (drop st)
    (call assert_false done)
    (call assert_eq_u64 val (const u64 11))
    (call assert_eq_u64 (get nit idx) (const u64 1))
    (call assert_true (call (inst iter_free u64) nit))
    (call println_u64 val)
    (println "iter free ok")
    (return (const unit)))

  (fn check_vec
    (type-params (T))
    (params (base u64) (count u64) (fallback T))
    (ret unit) (effects io alloc abort)
    (let v1 (call (inst new T)))
    (call assert_eq_u64 (get v1 len) (const u64 0))
    (call assert_eq_u64 (get v1 cap) (const u64 4))
    (let h1 (get v1 buf))
    (call assert_true (gt h1 (const i64 0)))
    (call assert_eq_u64 (call (inst len_h T) h1) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) h1) (const u64 4))

    (let v2 (call (inst fill T) v1 count base))
    (let h (get v2 buf))
    (let n (call (inst len_h T) h))
    (let cap (call (inst capacity_h T) h))
    (call assert_eq_u64 n count)
    (call assert_eq_u64 cap (const u64 32))
    (call assert_eq_u64 (get v2 len) count)
    (call assert_eq_u64 (get v2 cap) (const u64 32))
    (call println_u64 n)
    (call println_u64 cap)

    ; Vec-taking len/capacity/get_or via snapshots of the live header.
    (call assert_eq_u64
      (call (inst len T)
        (call (inst snap T) h (get v2 len) (get v2 cap)))
      count)
    (call assert_eq_u64
      (call (inst capacity T)
        (call (inst snap T) h (get v2 len) (get v2 cap)))
      cap)
    (let first
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          (const u64 0) fallback)))
    (let last
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          (sub count (const u64 1)) fallback)))
    (let miss
      (cast wrap u64
        (call (inst get_or T)
          (call (inst snap T) h (get v2 len) (get v2 cap))
          count fallback)))
    (call assert_eq_u64 first base)
    (call assert_eq_u64 last (add base (sub count (const u64 1))))
    (call assert_eq_u64 miss (cast wrap u64 fallback))
    (call println_u64 first)
    (call println_u64 last)
    (call println_u64 miss)

    ; Handle-based hits, misses and index overflow.
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h T) h (const u64 7) fallback))
      (add base (const u64 7)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h count fallback))
      (cast wrap u64 fallback))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h T) h (const u64 18446744073709551615)
          fallback))
      (cast wrap u64 fallback))
    (let i (const u64 0))
    (while (lt i count) (do
      (call assert_eq_u64
        (cast wrap u64 (call (inst get_or_h T) h i fallback))
        (add base i))
      (set i (add i (const u64 1)))))

    ; clear keeps capacity and resets length; push reuses the cleared vector.
    (let vc (call (inst clear T) v2))
    (let hc (get vc buf))
    (call assert_true (eq hc h))
    (call assert_eq_u64 (get vc len) (const u64 0))
    (call assert_eq_u64 (get vc cap) cap)
    (call assert_eq_u64 (call (inst len_h T) hc) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h T) hc) cap)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) hc (const u64 0) fallback))
      (cast wrap u64 fallback))
    (println "cleared")
    (call println_u64 (get vc len))
    (call println_u64 (get vc cap))

    (let v3 (call (inst push T) vc fallback))
    (let h3 (get v3 buf))
    (call assert_eq_u64 (call (inst len_h T) h3) (const u64 1))
    (call assert_eq_u64 (call (inst capacity_h T) h3) cap)
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h T) h3 (const u64 0) fallback))
      (cast wrap u64 fallback))
    (call println_u64 (call (inst len_h T) h3))
    (call println_u64
      (cast wrap u64 (call (inst get_or_h T) h3 (const u64 0) fallback)))
    (call (inst free T) v3)
    (return (const unit)))

  (fn check_u16_unsupported
    (params) (ret unit) (effects alloc abort)
    ; Unsupported element stride: sentinel vector and no-op operations.
    (let inv (call (inst new u16)))
    (call assert_eq_i64 (get inv buf) (const i64 0))
    (call assert_eq_u64 (get inv len) (const u64 0))
    (call assert_eq_u64 (get inv cap) (const u64 0))
    (call assert_eq_u64 (call (inst len_h u16) (get inv buf)) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) (get inv buf))
      (const u64 0))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst get_or_h u16) (get inv buf) (const u64 0)
          (const u16 77)))
      (const u64 77))
    (let inv2 (call (inst push u16) inv (const u16 5)))
    (call assert_eq_i64 (get inv2 buf) (const i64 0))
    (call assert_eq_u64 (get inv2 len) (const u64 0))
    (call assert_eq_u64 (get inv2 cap) (const u64 0))
    (let inv3 (call (inst clear u16) inv2))
    (call assert_eq_i64 (get inv3 buf) (const i64 0))
    (let rpu (call (inst pop u16) inv3 (const u16 77)))
    (let rpuv (get rpu vec))
    (let rpuval (get rpu value))
    (drop rpu)
    (call assert_eq_i64 (get rpuv buf) (const i64 0))
    (call assert_eq_u64 (get rpuv len) (const u64 0))
    (call assert_eq_u64 (get rpuv cap) (const u64 0))
    (call assert_eq_u64 (cast wrap u64 rpuval) (const u64 77))
    (let su (call (inst set u16) rpuv (const u64 0) (const u16 9)))
    (call assert_eq_i64 (get su buf) (const i64 0))
    (call assert_eq_u64 (get su len) (const u64 0))
    (call assert_eq_u64 (get su cap) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_h u16) (const i64 0) (const u16 77)))
      (const u64 77))
    (call assert_false
      (call (inst set_h u16) (const i64 0) (const u64 0) (const u16 9)))
    (call (inst free u16) su)
    (return (const unit)))

  (fn check_invalid_sentinels
    (params) (ret unit) (effects alloc abort)
    ; Invalid handles and invalid Vec sentinels.
    (call assert_eq_u64 (call (inst len_h u64) (const i64 0)) (const u64 0))
    (call assert_eq_u64 (call (inst len_h u64) (const i64 -1)) (const u64 0))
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
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_h u64) (const i64 0) (const u64 4321)))
      (const u64 4321))
    (call assert_eq_u64
      (cast wrap u64
        (call (inst pop_h u64) (const i64 -1) (const u64 4322)))
      (const u64 4322))
    (call assert_false
      (call (inst set_h u64) (const i64 0) (const u64 0) (const u64 1)))
    (call assert_false
      (call (inst set_h u64) (const i64 -1) (const u64 0) (const u64 1)))
    (let bad
      (make (Vec u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))))
    (call assert_eq_u64
      (call (inst len u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst capacity u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap)))
      (const u64 0))
    (call assert_eq_u64
      (call (inst get_or u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap))
        (const u64 0) (const u64 55))
      (const u64 55))
    (let bad2
      (call (inst push u64)
        (call (inst snap u64) (get bad buf) (get bad len) (get bad cap))
        (const u64 1)))
    (call assert_eq_i64 (get bad2 buf) (const i64 0))
    (call assert_eq_u64 (get bad2 len) (const u64 0))
    (call assert_eq_u64 (get bad2 cap) (const u64 0))
    (let bad3 (call (inst clear u64) bad2))
    (call assert_eq_i64 (get bad3 buf) (const i64 0))
    (let rb (call (inst pop u64) bad3 (const u64 55)))
    (let rbv (get rb vec))
    (let rbval (get rb value))
    (drop rb)
    (call assert_eq_i64 (get rbv buf) (const i64 0))
    (call assert_eq_u64 (get rbv len) (const u64 0))
    (call assert_eq_u64 (get rbv cap) (const u64 0))
    (call assert_eq_u64 rbval (const u64 55))
    (let sb (call (inst set u64) rbv (const u64 0) (const u64 1)))
    (call assert_eq_i64 (get sb buf) (const i64 0))
    (call assert_eq_u64 (get sb len) (const u64 0))
    (call assert_eq_u64 (get sb cap) (const u64 0))
    (drop sb)
    (call (inst free u64)
      (call (inst snap u64) (const i64 0) (const u64 0) (const u64 0)))
    (drop bad)
    (return (const unit)))

  (fn check_forged_u8
    (params) (ret unit) (effects alloc abort)
    ; Forged bytes headers are rejected by validation.
    (let over (bytes.new (const u64 16)))
    (let s1 (bytes.set_len over (const u64 16)))
    (let s2 (bytes.store_u64_le over (const u64 0) (const u64 1048577)))
    (let s3 (bytes.store_u64_le over (const u64 8) (const u64 0)))
    (call assert_eq_u64 (call (inst len_h u8) over) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u8) over) (const u64 0))
    (let sumover (call buf_sum over (const u64 0) (const u64 16)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_h u8) over (const u8 9)))
      (const u64 9))
    (call assert_false
      (call (inst set_h u8) over (const u64 0) (const u8 9)))
    (call assert_eq_u64
      (call buf_sum over (const u64 0) (const u64 16)) sumover)
    (call assert_eq_u64 (bytes.load_u64_le over (const u64 0) (const u64 0))
      (const u64 1048577))
    (call assert_eq_u64 (bytes.load_u64_le over (const u64 8) (const u64 0))
      (const u64 0))
    (let rvo
      (call (inst pop u8)
        (call (inst snap u8) over (const u64 0) (const u64 1048577))
        (const u8 9)))
    (let rvov (get rvo vec))
    (let rvoval (get rvo value))
    (drop rvo)
    (call assert_eq_i64 (get rvov buf) over)
    (call assert_eq_u64 (get rvov len) (const u64 0))
    (call assert_eq_u64 (get rvov cap) (const u64 1048577))
    (call assert_eq_u64 (cast wrap u64 rvoval) (const u64 9))
    (let svo (call (inst set u8) rvov (const u64 0) (const u8 9)))
    (call assert_eq_i64 (get svo buf) over)
    (call assert_eq_u64 (get svo len) (const u64 0))
    (call assert_eq_u64 (get svo cap) (const u64 1048577))
    (call assert_eq_u64
      (call buf_sum over (const u64 0) (const u64 16)) sumover)
    (drop svo)
    (let s4 (bytes.store_u64_le over (const u64 0) (const u64 4)))
    (let s5 (bytes.store_u64_le over (const u64 8) (const u64 5)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst get_or_h u8) over (const u64 0) (const u8 9)))
      (const u64 9))
    (let sumover2 (call buf_sum over (const u64 0) (const u64 16)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_h u8) over (const u8 9)))
      (const u64 9))
    (call assert_false
      (call (inst set_h u8) over (const u64 0) (const u8 9)))
    (call assert_eq_u64
      (call buf_sum over (const u64 0) (const u64 16)) sumover2)
    (bytes.free over)

    (let badlen (bytes.new (const u64 20)))
    (let q1 (bytes.set_len badlen (const u64 20)))
    (let q2 (bytes.store_u64_le badlen (const u64 0) (const u64 4)))
    (let q3 (bytes.store_u64_le badlen (const u64 8) (const u64 5)))
    (call assert_eq_u64 (call (inst len_h u8) badlen) (const u64 0))
    (let sumbad (call buf_sum badlen (const u64 0) (const u64 20)))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_h u8) badlen (const u8 9)))
      (const u64 9))
    (call assert_false
      (call (inst set_h u8) badlen (const u64 0) (const u8 9)))
    (call assert_eq_u64
      (call buf_sum badlen (const u64 0) (const u64 20)) sumbad)
    (bytes.free badlen)
    (return (const unit)))

  (fn check_forged_u16
    (params) (ret unit) (effects alloc abort)
    ; Forged u16 header: unsupported stride rejects pop/set without writes.
    (let fake16 (bytes.new (const u64 24)))
    (let g1 (bytes.set_len fake16 (const u64 24)))
    (let g2 (bytes.store_u64_le fake16 (const u64 0) (const u64 4)))
    (let g3 (bytes.store_u64_le fake16 (const u64 8) (const u64 1)))
    (let sumfake (call buf_sum fake16 (const u64 0) (const u64 24)))
    (call assert_eq_u64 (call (inst len_h u16) fake16) (const u64 0))
    (call assert_eq_u64 (call (inst capacity_h u16) fake16) (const u64 0))
    (call assert_eq_u64
      (cast wrap u64 (call (inst pop_h u16) fake16 (const u16 77)))
      (const u64 77))
    (call assert_false
      (call (inst set_h u16) fake16 (const u64 0) (const u16 9)))
    (call assert_eq_u64
      (call buf_sum fake16 (const u64 0) (const u64 24)) sumfake)
    (let rf16
      (call (inst pop u16)
        (call (inst snap u16) fake16 (const u64 1) (const u64 4))
        (const u16 77)))
    (let rf16v (get rf16 vec))
    (let rf16val (get rf16 value))
    (drop rf16)
    (call assert_eq_i64 (get rf16v buf) fake16)
    (call assert_eq_u64 (get rf16v len) (const u64 1))
    (call assert_eq_u64 (get rf16v cap) (const u64 4))
    (call assert_eq_u64 (cast wrap u64 rf16val) (const u64 77))
    (let sf16
      (call (inst set u16) rf16v (const u64 0) (const u16 9)))
    (call assert_eq_i64 (get sf16 buf) fake16)
    (call assert_eq_u64 (get sf16 len) (const u64 1))
    (call assert_eq_u64 (get sf16 cap) (const u64 4))
    (call assert_eq_u64
      (call buf_sum fake16 (const u64 0) (const u64 24)) sumfake)
    (drop sf16)
    (bytes.free fake16)
    (return (const unit)))

  (fn main
    (params) (ret u32) (effects io alloc abort)
    (call assert_eq_u64 (call max_cap) (const u64 1048576))
    (call assert_eq_u64 (call initial_cap) (const u64 4))
    (println "u8")
    (call (inst check_vec u8) (const u64 10) (const u64 20) (const u8 200))
    (call (inst check_ops u8) (const u64 40) (const u64 150)
      (const u8 255))
    (println "u32")
    (call (inst check_vec u32) (const u64 1000) (const u64 20)
      (const u32 3000000000))
    (call (inst check_ops u32) (const u64 4000) (const u64 123456)
      (const u32 3000000000))
    (println "u64")
    (call (inst check_vec u64) (const u64 100000) (const u64 20)
      (const u64 9000000000000))
    (call (inst check_ops u64) (const u64 100000) (const u64 777777)
      (const u64 9000000000000))

    (call check_u16_unsupported)
    (call check_invalid_sentinels)
    (call check_forged_u8)
    (call check_forged_u16)

    ; Corrupted Vec header mirror leaves push/clear unchanged.
    (let vv1 (call (inst new u8)))
    (let vv2 (call (inst push u8) vv1 (const u8 3)))
    (let hh (get vv2 buf))
    (let corrupt
      (make (Vec u8)
        (field buf hh)
        (field len (get vv2 len))
        (field cap (add (get vv2 cap) (const u64 1)))))
    (let cor2 (call (inst push u8) corrupt (const u8 4)))
    (call assert_eq_i64 (get cor2 buf) hh)
    (call assert_eq_u64 (get cor2 len) (const u64 1))
    (call assert_eq_u64 (get cor2 cap) (const u64 5))
    (call assert_eq_u64 (call (inst capacity_h u8) hh) (const u64 4))
    (call assert_eq_u64 (call (inst len_h u8) hh) (const u64 1))
    (drop cor2)
    (call (inst free u8) vv2)
    (println "sentinel ok")

    ; Exact max capacity is valid and push returns it unchanged.
    (let hmax (bytes.new (const u64 1048592)))
    (let m1 (bytes.set_len hmax (const u64 1048592)))
    (let m2 (bytes.store_u64_le hmax (const u64 0) (const u64 1048576)))
    (let m3 (bytes.store_u64_le hmax (const u64 8) (const u64 1048576)))
    (call assert_eq_u64 (call (inst len_h u8) hmax) (const u64 1048576))
    (call assert_eq_u64 (call (inst capacity_h u8) hmax)
      (const u64 1048576))
    (let vmax
      (call (inst snap u8) hmax (const u64 1048576) (const u64 1048576)))
    (let vmax2 (call (inst push u8) vmax (const u8 9)))
    (call assert_eq_i64 (get vmax2 buf) hmax)
    (call assert_eq_u64 (get vmax2 len) (const u64 1048576))
    (call assert_eq_u64 (get vmax2 cap) (const u64 1048576))
    (call assert_eq_u64 (call (inst len_h u8) (get vmax2 buf))
      (const u64 1048576))
    (call (inst free u8) vmax2)
    (println "bounds ok")

    (println "iter u8")
    (call (inst check_iter u8) (const u64 10) (const u64 20)
      (const u8 200))
    (println "iter u32")
    (call (inst check_iter u32) (const u64 1000) (const u64 20)
      (const u32 3000000000))
    (println "iter u64")
    (call (inst check_iter u64) (const u64 100000) (const u64 20)
      (const u64 9000000000000))
    (println "iter empty")
    (call check_iter_empty)
    (println "iter invalid")
    (call check_iter_invalid)
    (println "iter free")
    (call check_iter_free_once)
    (println "iter ok")

    (println "gvec smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
ri = run("run", src)
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
if ri.stderr:
    fail("interpreter wrote diagnostics", ri.stderr)
interp_out = ri.stdout
if interp_out == expected + b"0\n":
    interp_out_lines = interp_out.splitlines()[:-1]
else:
    interp_out_lines = interp_out.splitlines()
if interp_out not in (expected, expected + b"0\n"):
    fail("interpreter stdout mismatch",
         f"expected: {expected!r}", f"got: {ri.stdout!r}")

# Native.
exe = tmp / "gvec_smoke"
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
if interp_out_lines != rn.stdout.splitlines():
    fail("interpreter/native stdout lines differ",
         interp_out_lines, rn.stdout.splitlines())

# emit-llvm determinism and no template forms.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
if b"anl_mono_" not in ll1.stdout:
    fail("emit-llvm missing monomorphized instances")
for forbidden in (b"(type-params", b"(inst "):
    if forbidden in ll1.stdout:
        fail(f"emit-llvm leaked {forbidden!r}")

# Type misuse diagnostics (wrong element type and wrong fallback type).
bad = tmp / "gvec_bad_type.anl"
bad.write_text(f'''(anl 1 (module gvec_bad_type)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new push))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let v2 (call (inst push u32) v (const u32 1)))
    (return (const u32 0))))
''')
rbad = run("check", bad)
bad_err = rbad.stderr.decode("utf-8", "replace")
if rbad.returncode == 0:
    fail("wrong element type: expected failure")
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad_err:
        fail(f"wrong element type: missing {needle!r}", bad_err)
print("type misuse diagnostic:", bad_err.strip().splitlines()[0])

bad2 = tmp / "gvec_bad_fallback.anl"
bad2.write_text(f'''(anl 1 (module gvec_bad_fallback)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new get_or))
  (fn main (params) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (return (call (inst get_or u64) v (const u64 0) (const u32 7)))))
''')
rbad2 = run("check", bad2)
bad2_err = rbad2.stderr.decode("utf-8", "replace")
if rbad2.returncode == 0:
    fail("wrong fallback type: expected failure")
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad2_err:
        fail(f"wrong fallback type: missing {needle!r}", bad2_err)
print("fallback misuse diagnostic:", bad2_err.strip().splitlines()[0])

bad3 = tmp / "gvec_bad_set_type.anl"
bad3.write_text(f'''(anl 1 (module gvec_bad_set_type)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new set))
  (fn main (params) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (let v2 (call (inst set u64) v (const u64 0) (const u32 7)))
    (return (call (inst len u64) v2))))
''')
rbad3 = run("check", bad3)
bad3_err = rbad3.stderr.decode("utf-8", "replace")
if rbad3.returncode == 0:
    fail("wrong set element type: expected failure")
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad3_err:
        fail(f"wrong set element type: missing {needle!r}", bad3_err)
print("set misuse diagnostic:", bad3_err.strip().splitlines()[0])

bad4 = tmp / "gvec_bad_iter_inst.anl"
bad4.write_text(f'''(anl 1 (module gvec_bad_iter_inst)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new iter iter_next))
  (fn main (params) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (let it (call (inst iter u64) v))
    (let s (call (inst iter_next u32) it (const u64 7)))
    (drop s)
    (return (const u64 0))))
''')
rbad4 = run("check", bad4)
bad4_err = rbad4.stderr.decode("utf-8", "replace")
if rbad4.returncode != 1:
    fail("iter mismatched instantiation: expected rc=1",
         f"rc={rbad4.returncode}", bad4_err)
for needle in ("E_TYPE_INVALID", "call argument type mismatch"):
    if needle not in bad4_err:
        fail(f"iter mismatched instantiation: missing {needle!r}", bad4_err)
print("iter inst misuse diagnostic:", bad4_err.strip().splitlines()[0])

bad5 = tmp / "gvec_bad_iter_missing_inst.anl"
bad5.write_text(f'''(anl 1 (module gvec_bad_iter_missing_inst)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new iter iter_next))
  (fn main (params) (ret u64) (effects alloc)
    (let v (call (inst new u64)))
    (let it (call (inst iter u64) v))
    (let s (call iter_next it (const u64 7)))
    (drop s)
    (return (const u64 0))))
''')
rbad5 = run("check", bad5)
bad5_err = rbad5.stderr.decode("utf-8", "replace")
if rbad5.returncode != 1:
    fail("iter missing inst: expected rc=1",
         f"rc={rbad5.returncode}", bad5_err)
for needle in ("E_TYPE_INVALID", "has type parameters; use (call (inst",
               "iter_next"):
    if needle not in bad5_err:
        fail(f"iter missing inst: missing {needle!r}", bad5_err)
print("iter missing inst diagnostic:", bad5_err.strip().splitlines()[0])

# Tiny program importing std.gvec directly from lib/std.
tiny = tmp / "gvec_tiny.anl"
tiny.write_text(f'''(anl 1 (module gvec_tiny)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push get_or_h free len_h))
  (fn main (params) (ret u32) (effects alloc)
    (let v1 (call (inst new u64)))
    (let v2 (call (inst push u64) v1 (const u64 7)))
    (let n (call (inst len_h u64) (get v2 buf)))
    (let x (call (inst get_or_h u64) (get v2 buf) (const u64 0) (const u64 0)))
    (if (and (eq n (const u64 1)) (eq x (const u64 7)))
      (call (inst free u64) v2)
      (call (inst free u64) v2))
    (return (const u32 0))))
''')
rcheck = run("check", tiny)
if rcheck.returncode != 0 or rcheck.stderr:
    fail("tiny check failed", rcheck.stderr)
if b"check ok: gvec_tiny" not in rcheck.stdout:
    fail("tiny check output mismatch", rcheck.stdout)
tiny_exe = tmp / "gvec_tiny"
rb2 = run("build", tiny, "-o", tiny_exe)
if rb2.returncode != 0 or rb2.stderr:
    fail("tiny build failed", rb2.stderr)
rt = subprocess.run([str(tiny_exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=asan_env())
if rt.returncode != 0 or rt.stdout or rt.stderr:
    fail("tiny native run failed", rt.stdout, rt.stderr)
rrun = run("run", tiny)
if rrun.returncode != 0 or rrun.stderr or rrun.stdout != b"0\n":
    fail("tiny interpreter run failed", rrun.stdout, rrun.stderr)

print("gvec smoke ok")
