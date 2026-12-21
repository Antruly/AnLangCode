#!/usr/bin/env python3
"""Verify std.gvec pure-callback each<T>/fold<T, U> on interpreter and native.

Phase 12(f2b2)-4d: each and fold are pure-AnLang templates in std.gvec. Pure
callbacks have no observable side effect in v1, so fold accumulators assert
element order, values and invocation counts for u8/u32/u64; each is checked
for execution, buffer release (ASan/LSan), ownership consumption and
empty/invalid sentinel paths (trap callbacks prove the callback is not
called). Both backends must produce identical stdout, emit-llvm must be
deterministic with single shared callback instances, and callback signature
mismatches must be rejected.
"""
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


expected_lines = [
    "each u8", "each u8 ok",
    "each u32", "each u32 ok",
    "each u64", "each u64 order", "3", "each u64 order ok", "each u64 ok",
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
    "invalid",
    "zero sentinel ok",
    "negative buf ok",
    "66",   # fold<u16, u64> on unsupported-stride sentinel
    "u16 sentinel ok",
    "mismatch u64 ok",
    "mismatch header ok",
    "invalid ok",
    "gvec each smoke ok",
]
expected = ("\n".join(expected_lines) + "\n").encode()

tmp = Path(tempfile.mkdtemp(prefix="anlgveceach-"))
src = tmp / "gvec_each_smoke.anl"
src.write_text(f'''(anl 1 (module gvec_each_smoke_test)
  (import "{ROOT}/lib/std/gvec.anl"
    (only Vec new push len_h capacity_h get_or_h each fold))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_eq_u64))
  (import "{ROOT}/lib/std/io.anl" (only println_u64))

  ; Build a Vec snapshot from Copy scalar fields without consuming a live
  ; vector (used to craft mismatched header/field handles).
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

  ; Pure unit callbacks for each on non-empty vectors.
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

  ; Pure u64 callback that records each received element address into a
  ; 256-byte-aligned side buffer derived from the element value itself.
  ; Verifies each's invocation count and ascending order observably.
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
  ; empty/invalid vectors never call the callback. They are never called in
  ; a correct run.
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
    (let v8 (call (inst fill u8) (call (inst new u8))
                 (const u64 3) (const u64 10)))
    (call (inst each u8) v8 (const u8 200) (fnref unit_each_u8))
    (println "each u8 ok")

    (println "each u32")
    (let v32 (call (inst fill u32) (call (inst new u32))
                  (const u64 3) (const u64 1000)))
    (call (inst each u32) v32 (const u32 3000000000)
          (fnref unit_each_u32))
    (println "each u32 ok")

    (println "each u64")
    (let v64 (call (inst fill u64) (call (inst new u64))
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
    (let ov1 (call (inst push u64) ov0 p))
    (let ov2 (call (inst push u64) ov1 (add p (const u64 8))))
    (let ov3 (call (inst push u64) ov2 (add p (const u64 16))))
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

    (println "each empty")
    (call (inst each u8) (call (inst new u8)) (const u8 200)
          (fnref trap_unit_u8))
    (call (inst each u32) (call (inst new u32)) (const u32 3000000000)
          (fnref trap_unit_u32))
    (call (inst each u64) (call (inst new u64)) (const u64 9000000000)
          (fnref trap_unit_u64))
    (println "each empty ok")

    (println "fold")
    (let f64 (call (inst fill u64) (call (inst new u64))
                  (const u64 3) (const u64 4)))
    (call println_u64
      (call (inst fold u64 u64) f64 (const u64 0) (const u64 0)
            (fnref fold_hash_u64_u64)))
    (let f64b (call (inst fill u64) (call (inst new u64))
                   (const u64 3) (const u64 1)))
    (call println_u64
      (call (inst fold u64 u64) f64b (const u64 100) (const u64 0)
            (fnref (inst add_generic u64))))
    (call println_u64
      (call (inst add_generic u64) (const u64 40) (const u64 2)))
    (let fm (call (inst fill u64) (call (inst new u64))
                 (const u64 2) (const u64 3)))
    (call println_u64
      (call (inst fold u64 u64) fm (const u64 2) (const u64 0)
            (fnref fold_mul_u64_u64)))
    (let f32 (call (inst fill u32) (call (inst new u32))
                  (const u64 3) (const u64 2)))
    (call println_u64
      (cast wrap u64
        (call (inst fold u32 u32) f32 (const u32 0) (const u32 0)
              (fnref fold_hash_u32_u32))))
    (let f8 (call (inst fill u8) (call (inst new u8))
                 (const u64 2) (const u64 2)))
    (call println_u64
      (cast wrap u64
        (call (inst fold u8 u8) f8 (const u8 1) (const u8 0)
              (fnref fold_hash_u8_u8))))
    (let fm8 (call (inst fill u8) (call (inst new u8))
                  (const u64 3) (const u64 4)))
    (call println_u64
      (call (inst fold u8 u64) fm8 (const u64 0) (const u8 0)
            (fnref fold_mix_u8_u64)))
    (let fm32 (call (inst fill u32) (call (inst new u32))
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

    (println "invalid")
    (let z1
      (make (Vec u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))))
    (call (inst each u64) z1 (const u64 99) (fnref trap_unit_u64))
    (let z2
      (make (Vec u64)
        (field buf (const i64 0))
        (field len (const u64 0))
        (field cap (const u64 0))))
    (call assert_eq_u64
      (call (inst fold u64 u64) z2 (const u64 55) (const u64 99)
            (fnref trap_fold_u64_u64))
      (const u64 55))
    (println "zero sentinel ok")
    (let z3
      (make (Vec u64)
        (field buf (const i64 -1))
        (field len (const u64 0))
        (field cap (const u64 0))))
    (call (inst each u64) z3 (const u64 99) (fnref trap_unit_u64))
    (let z4
      (make (Vec u64)
        (field buf (const i64 -1))
        (field len (const u64 0))
        (field cap (const u64 0))))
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
    (let hv1 (call (inst push u64) hv0 (const u64 5)))
    (let hv2 (call (inst push u64) hv1 (const u64 6)))
    (let hh (get hv2 buf))
    (drop hv2)
    (let bcap (call (inst snap u64) hh (const u64 2) (const u64 5)))
    (call (inst each u64) bcap (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64 (call (inst len_h u64) hh) (const u64 2))
    (call assert_eq_u64 (call (inst capacity_h u64) hh) (const u64 4))
    (call assert_eq_u64
      (call (inst get_or_h u64) hh (const u64 0) (const u64 0))
      (const u64 5))
    (call assert_eq_u64
      (call (inst get_or_h u64) hh (const u64 1) (const u64 0))
      (const u64 6))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 0) (const u64 0))
      (const u64 4))
    (call assert_eq_u64
      (bytes.load_u64_le hh (const u64 8) (const u64 0))
      (const u64 2))
    (let blen (call (inst snap u64) hh (const u64 1) (const u64 4)))
    (call assert_eq_u64
      (call (inst fold u64 u64) blen (const u64 88) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 88))
    (call assert_eq_u64 (call (inst len_h u64) hh) (const u64 2))
    (call assert_eq_u64
      (call (inst get_or_h u64) hh (const u64 0) (const u64 0))
      (const u64 5))
    (println "mismatch u64 ok")
    (bytes.free hh)

    ; Forged bytes header with wrong logical length for u64 stride: invalid.
    (let forged (bytes.new (const u64 24)))
    (let s1 (bytes.set_len forged (const u64 24)))
    (let s2 (bytes.store_u64_le forged (const u64 0) (const u64 4)))
    (let s3 (bytes.store_u64_le forged (const u64 8) (const u64 1)))
    (let fv1 (call (inst snap u64) forged (const u64 1) (const u64 4)))
    (call (inst each u64) fv1 (const u64 0) (fnref trap_unit_u64))
    (call assert_eq_u64
      (bytes.load_u64_le forged (const u64 0) (const u64 0))
      (const u64 4))
    (let fv2 (call (inst snap u64) forged (const u64 1) (const u64 4)))
    (call assert_eq_u64
      (call (inst fold u64 u64) fv2 (const u64 44) (const u64 0)
            (fnref trap_fold_u64_u64))
      (const u64 44))
    (call assert_eq_u64
      (bytes.load_u64_le forged (const u64 8) (const u64 0))
      (const u64 1))
    (bytes.free forged)
    (println "mismatch header ok")

    (println "invalid ok")
    (println "gvec each smoke ok")
    (return (const u32 0))))
''')

# Interpreter.
try:
    ri = run("run", src)
except subprocess.TimeoutExpired:
    fail("interpreter timed out (a trap callback may have been invoked)")
if ri.returncode != 0:
    fail("interpreter failed", f"rc={ri.returncode}", ri.stderr)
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
exe = tmp / "gvec_each_smoke"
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

# emit-llvm determinism, instance symbols and no leaked template forms.
ll1 = run("emit-llvm", src)
ll2 = run("emit-llvm", src)
if ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or ll2.stderr:
    fail("emit-llvm failed", ll1.stderr, ll2.stderr)
if ll1.stdout != ll2.stdout:
    fail("emit-llvm is not deterministic")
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
    "std_5F_5Fgvec_5F_5Feach__1_2_u8",
    "std_5F_5Fgvec_5F_5Feach__1_3_u32",
    "std_5F_5Fgvec_5F_5Feach__1_3_u64",
    "std_5F_5Fgvec_5F_5Feach__1_3_u16",
    "std_5F_5Fgvec_5F_5Ffold__2_2_u8_3_u64",
    "std_5F_5Fgvec_5F_5Ffold__2_3_u32_3_u32",
    "std_5F_5Fgvec_5F_5Ffold__2_3_u64_3_u64",
    "std_5F_5Fgvec_5F_5Ffold__2_3_u16_3_u64",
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

# Negative callback signature/effect diagnostics.
negatives = [
    ("each io callback", f'''(anl 1 (module neg_each_io)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new each))
  (fn cb (params (x u64)) (ret unit) (effects io)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
'''),
    ("each alloc callback", f'''(anl 1 (module neg_each_alloc)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new each))
  (fn cb (params (x u64)) (ret unit) (effects alloc)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
'''),
    ("fold io callback", f'''(anl 1 (module neg_fold_io)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects io)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects io alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
'''),
    ("fold alloc callback", f'''(anl 1 (module neg_fold_alloc)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new fold))
  (fn cb (params (acc u64) (x u64)) (ret u64) (effects alloc)
    (return (add acc x)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (return (cast wrap u32 r))))
'''),
    ("each wrong arity callback", f'''(anl 1 (module neg_each_arity)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new each))
  (fn cb (params (a u64) (b u64)) (ret unit) (effects)
    (drop a) (drop b) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
'''),
    ("each wrong return callback", f'''(anl 1 (module neg_each_ret)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new each))
  (fn cb (params (x u64)) (ret u64) (effects) (return x))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (return (const u32 0))))
'''),
    ("fold wrong return callback", f'''(anl 1 (module neg_fold_ret)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new fold))
  (fn cb (params (acc u64) (x u64)) (ret u32) (effects)
    (drop acc) (drop x) (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (let r (call (inst fold u64 u64) v (const u64 0) (const u64 0)
                 (fnref cb)))
    (drop r)
    (return (const u32 0))))
'''),
]
for name, text in negatives:
    path = tmp / (name.replace(" ", "_") + ".anl")
    path.write_text(text)
    r = run("check", path)
    combined = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{name}: expected rc=1", f"rc={r.returncode}", combined)
    # The compiler currently reports call-argument signature/effect
    # differences with E_TYPE_INVALID [ANL] "call argument type mismatch"
    # (the design doc predicted E_TYPE_MISMATCH [TYPE] "function value
    # signature mismatch"); accept either documented/actual diagnostic.
    if ("E_TYPE_MISMATCH" not in combined and
            "E_TYPE_INVALID" not in combined):
        fail(f"{name}: missing type mismatch diagnostic", combined)
    if ("call argument type mismatch" not in combined and
            "function value signature mismatch" not in combined):
        fail(f"{name}: missing signature mismatch message", combined)
    print(f"{name}:", combined.strip().splitlines()[0])

ownership_negatives = [
    ("each consumes v", f'''(anl 1 (module neg_each_consume)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new each len))
  (fn cb (params (x u64)) (ret unit) (effects)
    (drop x) (return (const unit)))
  (fn main (params) (ret u32) (effects alloc)
    (let v (call (inst new u64)))
    (call (inst each u64) v (const u64 0) (fnref cb))
    (let n (call (inst len u64) v))
    (drop n)
    (return (const u32 0))))
'''),
    ("fold consumes v", f'''(anl 1 (module neg_fold_consume)
  (import "{ROOT}/lib/std/gvec.anl" (only Vec new fold len))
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

print("gvec each smoke ok")
