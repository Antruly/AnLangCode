#!/usr/bin/env python3
"""Reference interpreter FFI aggregate/float SysV call-boundary gate.

Covers by-value aggregate arguments (x86-64 System V eightbyte coercion and
stack passing), small register aggregate returns, >16-byte sret returns,
array-containing aggregate returns, mixed integer/floating-point argument
lists beyond the old 6/3 limits, and explicit E_UNSUPPORTED rejections for
union/nested/variadic/multi-callback forms without calling the C target.
Interpreter output is compared line-for-line against clang native output.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TESTLIB = ANLANG.parent / "libanltest.so"
ABI = ROOT / "tests" / "ffi" / "x86_64-linux.anlabi"
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)
CASES = Path(tempfile.mkdtemp(prefix="anl-ffi-agg-smoke-"))

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not TESTLIB.exists():
    raise SystemExit(f"{TESTLIB} missing; run make ffi-aggregate-test")
if not ABI.exists():
    raise SystemExit(f"ABI fixture missing: {ABI}")

CHECK_COUNT = 0
PAIR_COUNT = 0
NEG_COUNT = 0
ASAN_COUNT = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    if extra:
        env.update(extra)
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def run(args, env=None, timeout=120):
    return subprocess.run([str(a) for a in args], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:", "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def sexpr_str(text):
    return (text.replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n"))


def write_case(name, files, entry="main.anl"):
    proj = CASES / name
    proj.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        path = proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return proj, proj / entry


def slug(label):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", label)


MAIN_BINDING = f'''(anlbind 1 (id example.agg)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (types
    (type struct point
      (field x c-int) (field y c-int)
      (layout-check (size 8) (align 4) (offset x 0) (offset y 4)))
    (type struct pair64
      (field a c-int64) (field b c-int64)
      (layout-check (size 16) (align 8) (offset a 0) (offset b 8)))
    (type struct dpair
      (field x c-double) (field y c-double)
      (layout-check (size 16) (align 8) (offset x 0) (offset y 8)))
    (type struct mixed
      (field a c-int64) (field b c-double)
      (layout-check (size 16) (align 8) (offset a 0) (offset b 8)))
    (type struct mixed2
      (field x c-double) (field a c-int64)
      (layout-check (size 16) (align 8) (offset x 0) (offset a 8)))
    (type struct large
      (field a c-int64) (field b c-int64) (field c c-int64)
      (layout-check (size 24) (align 8) (offset a 0) (offset b 8) (offset c 16)))
    (type struct fpair
      (field x c-float) (field y c-float)
      (layout-check (size 8) (align 4) (offset x 0) (offset y 4)))
    (type struct dfpair
      (field x c-double) (field y c-float)
      (layout-check (size 16) (align 8) (offset x 0) (offset y 8)))
    (type struct float_int
      (field f c-float) (field i c-int)
      (layout-check (size 8) (align 4) (offset f 0) (offset i 4)))
    (type struct small_mix
      (field a c-int8) (field b c-int16) (field c c-int32)
      (layout-check (size 8) (align 4) (offset a 0) (offset b 2) (offset c 4)))
    (type struct three_i32
      (field a c-int) (field b c-int) (field c c-int)
      (layout-check (size 12) (align 4) (offset a 0) (offset b 4) (offset c 8)))
    (type struct int_array
      (field data (array c-int 4))
      (layout-check (size 16) (align 4) (offset data 0)))
    (type struct float_array
      (field data (array c-float 4))
      (layout-check (size 16) (align 4) (offset data 0)))
    (type struct big_array
      (field data (array c-int 8))
      (layout-check (size 32) (align 4) (offset data 0))))
  (functions
    (fn point_sum (symbol "anl_test_point_sum")
      (params (p point)) (ret c-int) (effects pure) (unwind none))
    (fn point_scaled (symbol "anl_test_point_scaled")
      (params (p point) (k c-int)) (ret c-int) (effects pure) (unwind none))
    (fn make_point (symbol "anl_test_make_point")
      (params (x c-int) (y c-int)) (ret point) (effects pure) (unwind none))
    (fn make_pair64 (symbol "anl_test_make_pair64")
      (params (a c-int64) (b c-int64)) (ret pair64) (effects pure) (unwind none))
    (fn make_dpair (symbol "anl_test_make_dpair")
      (params (x c-int) (y c-int)) (ret dpair) (effects pure) (unwind none))
    (fn make_dpair_d (symbol "anl_test_make_dpair_d")
      (params (x c-double) (y c-double)) (ret dpair) (effects pure) (unwind none))
    (fn make_mixed (symbol "anl_test_make_mixed")
      (params (a c-int) (b c-int)) (ret mixed) (effects pure) (unwind none))
    (fn make_mixed2 (symbol "anl_test_make_mixed2")
      (params (a c-int) (b c-int)) (ret mixed2) (effects pure) (unwind none))
    (fn make_large (symbol "anl_test_make_large")
      (params (a c-int)) (ret large) (effects pure) (unwind none))
    (fn scale_large (symbol "anl_test_scale_large")
      (params (a large) (k c-int)) (ret large) (effects pure) (unwind none))
    (fn make_fpair (symbol "anl_test_make_fpair")
      (params (x c-float) (y c-float)) (ret fpair) (effects pure) (unwind none))
    (fn make_dfpair (symbol "anl_test_make_dfpair")
      (params (x c-double) (y c-float)) (ret dfpair) (effects pure) (unwind none))
    (fn make_float_int (symbol "anl_test_make_float_int")
      (params (f c-float) (i c-int)) (ret float_int) (effects pure) (unwind none))
    (fn float_int_sum (symbol "anl_test_float_int_sum")
      (params (v float_int)) (ret c-int) (effects pure) (unwind none))
    (fn make_small_mix (symbol "anl_test_make_small_mix")
      (params (a c-int)) (ret small_mix) (effects pure) (unwind none))
    (fn small_mix_sum (symbol "anl_test_small_mix_sum")
      (params (v small_mix)) (ret c-int) (effects pure) (unwind none))
    (fn make_three_i32 (symbol "anl_test_make_three_i32")
      (params (a c-int)) (ret three_i32) (effects pure) (unwind none))
    (fn three_i32_sum (symbol "anl_test_three_i32_sum")
      (params (v three_i32)) (ret c-int) (effects pure) (unwind none))
    (fn add_mixed (symbol "anl_test_add_mixed")
      (params (a mixed) (b mixed)) (ret mixed) (effects pure) (unwind none))
    (fn dpair_dot (symbol "anl_test_dpair_dot")
      (params (a dpair) (b dpair)) (ret c-double) (effects pure) (unwind none))
    (fn sum7_i (symbol "anl_test_sum7_i")
      (params (a c-int) (b c-int) (c c-int) (d c-int)
        (e c-int) (f c-int) (g c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn sum9_i (symbol "anl_test_sum9_i")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int)
        (f c-int) (g c-int) (h c-int) (i c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn sum4_d (symbol "anl_test_sum4_d")
      (params (a c-double) (b c-double) (c c-double) (d c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn sum10_d (symbol "anl_test_sum10_d")
      (params (a c-double) (b c-double) (c c-double) (d c-double)
        (e c-double) (f c-double) (g c-double) (h c-double)
        (i c-double) (j c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn many_mixed (symbol "anl_test_many_mixed")
      (params (i0 c-int) (d0 c-double) (i1 c-int) (d1 c-double)
        (i2 c-int) (d2 c-double) (i3 c-int) (d3 c-double)
        (i4 c-int) (d4 c-double) (i5 c-int) (d5 c-double)
        (i6 c-int) (d6 c-double) (i7 c-int) (d7 c-double)
        (i8 c-int) (d8 c-double))
      (ret c-int) (effects pure) (unwind none))
    (fn spill_point (symbol "anl_test_spill_point")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int)
        (p point) (x c-double) (y c-double) (z c-double) (w c-double)
        (u c-double) (v c-double) (t c-double) (s c-double))
      (ret c-int) (effects pure) (unwind none))
    (fn make_int_array (symbol "anl_test_make_int_array")
      (params (base c-int)) (ret int_array) (effects pure) (unwind none))
    (fn sum_int_array (symbol "anl_test_sum_int_array")
      (params (a int_array)) (ret c-int) (effects pure) (unwind none))
    (fn make_float_array (symbol "anl_test_make_float_array")
      (params (base c-float)) (ret float_array) (effects pure) (unwind none))
    (fn sum_float_array (symbol "anl_test_sum_float_array")
      (params (a float_array)) (ret c-float) (effects pure) (unwind none))
    (fn make_big_array (symbol "anl_test_make_big_array")
      (params (base c-int)) (ret big_array) (effects pure) (unwind none))
    (fn sum_big_array (symbol "anl_test_sum_big_array")
      (params (a big_array)) (ret c-int64) (effects pure) (unwind none))
    (fn spill_dpair (symbol "anl_test_spill_dpair")
      (params (a c-double) (b c-double) (c c-double) (d c-double)
        (e c-double) (f c-double) (g c-double) (h c-double)
        (p dpair) (k c-int))
      (ret c-double) (effects pure) (unwind none))
    (fn spill_mixed (symbol "anl_test_spill_mixed")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int)
        (m mixed))
      (ret c-int) (effects pure) (unwind none))))
'''


def make_binding(name, types_text, fn_text):
    path = CASES / f"{name}.anlbind"
    path.write_text(f'''(anlbind 1 (id example.neg)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (types {types_text})
  (functions {fn_text}))
''')
    return path


MAIN_BINDING_PATH = CASES / "agg.anlbind"
MAIN_BINDING_PATH.write_text(MAIN_BINDING)


def run_ffi_check(label, binding_path, src_path):
    p = run([ANLANG, "ffi-check", ABI, binding_path, src_path])
    if p.returncode != 0 or b"ffi check ok:" not in p.stdout:
        fail(f"{label}: ffi-check failed", f"rc={p.returncode}", p.stdout, p.stderr)
    global CHECK_COUNT
    CHECK_COUNT += 1
    return p


def native_run(label, binding_path, src_path, expected_stdout, expected_ret=0,
               check_ir=None):
    ll = CASES / (slug(label) + ".ll")
    em = run([ANLANG, "ffi-emit-llvm", ABI, binding_path, src_path, ll])
    if em.returncode != 0 or em.stderr:
        fail(f"{label}: ffi-emit-llvm failed", em.stdout, em.stderr)
    if not ll.exists() or ll.stat().st_size == 0:
        fail(f"{label}: ffi-emit-llvm produced no IR")
    if check_ir is not None:
        text = ll.read_text(encoding="utf-8")
        for needle in check_ir:
            if needle not in text:
                fail(f"{label}: LLVM IR missing {needle!r}", text[:800])
    exe = CASES / (slug(label) + ".bin")
    cc = run(["clang", "-O2", str(ll), "-o", str(exe),
              f"-L{ANLANG.parent}", "-lanltest",
              f"-Wl,-rpath,{ANLANG.parent}", "-lm", "-ldl"])
    if cc.returncode != 0 or cc.stderr:
        fail(f"{label}: clang FFI IR failed", cc.stdout, cc.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        env=clean_env(), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, timeout=60)
    if rn.returncode != (expected_ret & 0xff) or rn.stdout != expected_stdout:
        fail(f"{label}: ffi native mismatch",
             f"rc={rn.returncode} expected={expected_ret & 0xff}",
             "stdout=" + repr(rn.stdout),
             "expected=" + repr(expected_stdout), rn.stderr)
    if rn.stderr:
        fail(f"{label}: ffi native stderr not empty", rn.stderr)
    return ll


def check_ffi_pair(label, binding_path, src_path, expected_stdout,
                   expected_ret=0, check_ir=None):
    global PAIR_COUNT
    run_ffi_check(label, binding_path, src_path)
    pr = run([ANLANG, "ffi-run", ABI, binding_path, src_path])
    expected_run = expected_stdout + f"{expected_ret}\n".encode()
    if pr.returncode != 0 or pr.stderr or pr.stdout != expected_run:
        fail(f"{label}: ffi-run mismatch", f"rc={pr.returncode}",
             "stdout=" + repr(pr.stdout), "expected=" + repr(expected_run),
             pr.stderr)
    native_run(label, binding_path, src_path, expected_stdout, expected_ret,
               check_ir=check_ir)
    PAIR_COUNT += 1


def check_ffi_run_reject(label, binding_path, src_path, message_substrs,
                         code=b"E_UNSUPPORTED"):
    global NEG_COUNT
    p = run([ANLANG, "ffi-run", ABI, binding_path, src_path])
    combined = p.stdout + p.stderr
    if p.returncode == 0:
        fail(f"{label}: expected rejection, command succeeded", combined)
    if code not in combined:
        fail(f"{label}: missing diagnostic code {code!r}", combined)
    if b"reference interpreter " not in combined:
        fail(f"{label}: message does not start with reference interpreter",
             combined)
    for needle in message_substrs:
        nb = needle.encode() if isinstance(needle, str) else needle
        if nb not in combined:
            fail(f"{label}: missing message {needle!r}", combined)
    NEG_COUNT += 1


def check_asan_pair(label, binding_path, src_path, expected_stdout,
                    expected_ret=0):
    global ASAN_COUNT
    pr = run([ANLANG, "ffi-run", ABI, binding_path, src_path], env=asan_env())
    expected_run = expected_stdout + f"{expected_ret}\n".encode()
    if pr.returncode != 0 or pr.stdout != expected_run:
        fail(f"{label}: asan ffi-run mismatch", pr.stdout, pr.stderr)
    check_no_sanitizer(f"{label} interpreter", pr.stderr)
    native_run(f"{label}_san_native", binding_path, src_path,
               expected_stdout, expected_ret)
    exe = CASES / (slug(f"{label}_san_native") + ".bin")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
    if rn.returncode != (expected_ret & 0xff) or rn.stdout != expected_stdout:
        fail(f"{label}: asan native mismatch", rn.stdout, rn.stderr)
    check_no_sanitizer(f"{label} native", rn.stderr)
    ASAN_COUNT += 1
    if LIBASAN is None:
        print(f"note: {label}: libasan not found; ASan/LSan skipped")


def positive_program():
    return '''(anl 1 (module smoke.aggpos)
  (fn main (params) (ret i32) (effects io)
    (println (unsafe (call.extern example.agg point_sum
      (ffi.make example.agg point (field x (const i32 3)) (field y (const i32 4))))))
    (println (unsafe (call.extern example.agg point_scaled
      (ffi.make example.agg point (field x (const i32 3)) (field y (const i32 4)))
      (const i32 5))))
    (let p1 (unsafe (call.extern example.agg make_point (const i32 8) (const i32 9))))
    (println (ffi.get p1 x))
    (let p2 (unsafe (call.extern example.agg make_point (const i32 8) (const i32 9))))
    (println (ffi.get p2 y))
    (let q (unsafe (call.extern example.agg make_pair64
      (const i64 9000000000) (const i64 123456789))))
    (println (ffi.get q b))
    (let dp (unsafe (call.extern example.agg make_dpair_d
      (const f64 1.5) (const f64 2.5))))
    (println (ffi.get dp x))
    (let dp2 (unsafe (call.extern example.agg make_dpair_d
      (const f64 1.5) (const f64 2.5))))
    (println (ffi.get dp2 y))
    (let m1 (unsafe (call.extern example.agg make_mixed (const i32 3) (const i32 4))))
    (println (ffi.get m1 b))
    (let m2 (unsafe (call.extern example.agg make_mixed2 (const i32 3) (const i32 4))))
    (println (ffi.get m2 x))
    (let m3 (unsafe (call.extern example.agg make_mixed2 (const i32 3) (const i32 4))))
    (println (ffi.get m3 a))
    (let l1 (unsafe (call.extern example.agg make_large (const i32 4))))
    (println (ffi.get l1 a))
    (let l2 (unsafe (call.extern example.agg make_large (const i32 4))))
    (println (ffi.get l2 b))
    (let l3 (unsafe (call.extern example.agg make_large (const i32 4))))
    (println (ffi.get l3 c))
    (let sl1 (unsafe (call.extern example.agg scale_large
      (ffi.make example.agg large (field a (const i64 3))
        (field b (const i64 5)) (field c (const i64 8))) (const i32 4))))
    (println (ffi.get sl1 a))
    (let sl2 (unsafe (call.extern example.agg scale_large
      (ffi.make example.agg large (field a (const i64 3))
        (field b (const i64 5)) (field c (const i64 8))) (const i32 4))))
    (println (ffi.get sl2 b))
    (let sl3 (unsafe (call.extern example.agg scale_large
      (ffi.make example.agg large (field a (const i64 3))
        (field b (const i64 5)) (field c (const i64 8))) (const i32 4))))
    (println (ffi.get sl3 c))
    (let fp (unsafe (call.extern example.agg make_fpair
      (const f32 1.25) (const f32 2.5))))
    (println (ffi.get fp x))
    (let fp2 (unsafe (call.extern example.agg make_fpair
      (const f32 1.25) (const f32 2.5))))
    (println (ffi.get fp2 y))
    (let df (unsafe (call.extern example.agg make_dfpair
      (const f64 7.5) (const f32 1.25))))
    (println (ffi.get df x))
    (let df2 (unsafe (call.extern example.agg make_dfpair
      (const f64 7.5) (const f32 1.25))))
    (println (ffi.get df2 y))
    (let fi (unsafe (call.extern example.agg make_float_int
      (const f32 3.0) (const i32 9))))
    (println (ffi.get fi i))
    (println (unsafe (call.extern example.agg float_int_sum
      (ffi.make example.agg float_int (field f (const f32 3.0)) (field i (const i32 9))))))
    (let sm (unsafe (call.extern example.agg make_small_mix (const i32 5))))
    (println (ffi.get sm b))
    (println (unsafe (call.extern example.agg small_mix_sum
      (ffi.make example.agg small_mix (field a (const i8 5))
        (field b (const i16 10)) (field c (const i32 15))))))
    (let t3 (unsafe (call.extern example.agg make_three_i32 (const i32 3))))
    (println (unsafe (call.extern example.agg three_i32_sum t3)))
    (let am1 (unsafe (call.extern example.agg add_mixed
      (ffi.make example.agg mixed (field a (const i64 10000000001)) (field b (const f64 1.5)))
      (ffi.make example.agg mixed (field a (const i64 2)) (field b (const f64 2.25))))))
    (println (ffi.get am1 a))
    (let am2 (unsafe (call.extern example.agg add_mixed
      (ffi.make example.agg mixed (field a (const i64 10000000001)) (field b (const f64 1.5)))
      (ffi.make example.agg mixed (field a (const i64 2)) (field b (const f64 2.25))))))
    (println (ffi.get am2 b))
    (println (unsafe (call.extern example.agg dpair_dot
      (ffi.make example.agg dpair (field x (const f64 2.0)) (field y (const f64 3.0)))
      (ffi.make example.agg dpair (field x (const f64 4.0)) (field y (const f64 5.0))))))
    (println (unsafe (call.extern example.agg sum7_i
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6) (const i32 7))))
    (println (unsafe (call.extern example.agg sum9_i
      (const i32 1) (const i32 2) (const i32 3) (const i32 4) (const i32 5)
      (const i32 6) (const i32 7) (const i32 8) (const i32 9))))
    (println (unsafe (call.extern example.agg sum4_d
      (const f64 1.25) (const f64 2.25) (const f64 3.0) (const f64 4.0))))
    (println (unsafe (call.extern example.agg sum10_d
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0) (const f64 5.0)
      (const f64 6.0) (const f64 7.0) (const f64 8.0) (const f64 9.0) (const f64 10.0))))
    (println (unsafe (call.extern example.agg many_mixed
      (const i32 1) (const f64 1.0) (const i32 2) (const f64 2.0)
      (const i32 3) (const f64 3.0) (const i32 4) (const f64 4.0)
      (const i32 5) (const f64 5.0) (const i32 6) (const f64 6.0)
      (const i32 7) (const f64 7.0) (const i32 8) (const f64 8.0)
      (const i32 9) (const f64 9.0))))
    (println (unsafe (call.extern example.agg spill_point
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6)
      (ffi.make example.agg point (field x (const i32 7)) (field y (const i32 8)))
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0) (const f64 8.0))))
    (let ia (unsafe (call.extern example.agg make_int_array (const i32 10))))
    (println (unsafe (call.extern example.agg sum_int_array ia)))
    (let fa (unsafe (call.extern example.agg make_float_array (const f32 1.0))))
    (println (unsafe (call.extern example.agg sum_float_array fa)))
    (let ba (unsafe (call.extern example.agg make_big_array (const i32 10))))
    (println (unsafe (call.extern example.agg sum_big_array ba)))
    (println (unsafe (call.extern example.agg sum_int_array
      (ffi.make example.agg int_array
        (field data (array i32 (const i32 2) (const i32 3) (const i32 4) (const i32 5)))))))
    (println (unsafe (call.extern example.agg spill_dpair
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0) (const f64 8.0)
      (ffi.make example.agg dpair (field x (const f64 2.0)) (field y (const f64 3.0)))
      (const i32 10))))
    (println (unsafe (call.extern example.agg spill_mixed
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6)
      (ffi.make example.agg mixed (field a (const i64 7)) (field b (const f64 2.0))))))
    (return (const i32 0))))
'''


def test_positive_dual_backend():
    proj, path = write_case("agg_positive", {"main.anl": positive_program()})
    lines = [
        "7", "35", "8", "9", "123456789",
        "1.5", "2.5", "4.5", "3.25", "4000007", "4", "5", "6",
        "12", "9", "4",
        "1.25", "2.5", "7.5", "1.25", "9", "12",
        "10", "30", "345",
        "10000000003", "3.75", "23",
        "28", "45", "10.5", "55", "1095", "927",
        "46", "7", "108", "14", "59", "30",
    ]
    expected = ("\n".join(lines) + "\n").encode()
    check_ffi_pair("aggregate/float SysV positive parity", MAIN_BINDING_PATH,
                   path, expected,
                   check_ir=["define dso_local i32 @main"])
    check_asan_pair("aggregate/float SysV positive asan", MAIN_BINDING_PATH,
                    path, expected)


def test_negative_boundaries():
    # Union argument (C target aborts if called).
    union_binding = make_binding(
        "neg_union_arg",
        "(type union uvalue (field i c-int) (field f c-float) "
        "(layout-check (size 4) (align 4) (offset i 0) (offset f 0)))",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (v uvalue)) (ret c-int) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_union_arg)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.neg forbidden
      (ffi.make example.neg uvalue (field i (const i32 7)) (field f (const f32 1.0))))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("neg_union_arg", {"main.anl": src})
    run_ffi_check("union arg checker ok", union_binding, path)
    check_ffi_run_reject("union arg interpreter rejected", union_binding, path,
                         ["union FFI aggregate arguments"])

    # Union return.
    union_ret_binding = make_binding(
        "neg_union_ret",
        "(type union uvalue (field i c-int) (field f c-float) "
        "(layout-check (size 4) (align 4) (offset i 0) (offset f 0)))",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params) (ret uvalue) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_union_ret)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.neg forbidden)))
    (println (ffi.get r i))
    (return (const i32 0))))
'''
    proj, path = write_case("neg_union_ret", {"main.anl": src})
    run_ffi_check("union ret checker ok", union_ret_binding, path)
    check_ffi_run_reject("union ret interpreter rejected", union_ret_binding,
                         path, ["union FFI aggregate returns"])

    # Nested aggregate argument.
    nested_binding = make_binding(
        "neg_nested_arg",
        "(type struct inner (field x c-int) (field y c-int) "
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4))) "
        "(type struct outer (field inner inner) (field z c-int) "
        "(layout-check (size 12) (align 4) (offset inner 0) (offset z 8)))",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (v outer)) (ret c-int) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_nested_arg)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.neg forbidden
      (ffi.make example.neg outer
        (field inner (ffi.make example.neg inner
          (field x (const i32 1)) (field y (const i32 2))))
        (field z (const i32 3))))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("neg_nested_arg", {"main.anl": src})
    run_ffi_check("nested arg checker ok", nested_binding, path)
    check_ffi_run_reject("nested arg interpreter rejected", nested_binding, path,
                         ["nested FFI aggregate arguments"])

    # Nested aggregate return.
    nested_ret_binding = make_binding(
        "neg_nested_ret",
        "(type struct inner (field x c-int) (field y c-int) "
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4))) "
        "(type struct outer (field inner inner) (field z c-int) "
        "(layout-check (size 12) (align 4) (offset inner 0) (offset z 8)))",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params) (ret outer) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_nested_ret)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.neg forbidden)))
    (println (ffi.get r z))
    (return (const i32 0))))
'''
    proj, path = write_case("neg_nested_ret", {"main.anl": src})
    run_ffi_check("nested ret checker ok", nested_ret_binding, path)
    check_ffi_run_reject("nested ret interpreter rejected",
                         nested_ret_binding, path,
                         ["nested FFI aggregate returns"])

    # Variadic declarations (field form and ellipsis form).
    for name, params in (("neg_varargs_field", "(params (n c-int))"),
                         ("neg_varargs_ellipsis", "(params (n c-int) ...)")):
        var_binding = make_binding(
            name, "",
            '(fn forbidden (symbol "anl_test_abort_aggregate") '
            f"{params} (ret c-int) (effects pure) (unwind none) "
            "(variadic true))")
        src = '''(anl 1 (module smoke.neg_varargs)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.neg forbidden (const i32 5))))
    (println r)
    (return (const i32 0))))
'''
        proj, path = write_case(name, {"main.anl": src})
        run_ffi_check(f"{name} checker ok", var_binding, path)
        check_ffi_run_reject(f"{name} interpreter rejected", var_binding, path,
                             ["variadic FFI calls"])

    # Multiple callback arguments (C target aborts if called).
    cbbinding = make_binding(
        "neg_two_cb",
        "",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (cb1 (fnptr (params c-int) (ret c-int))) "
        "(cb2 (fnptr (params c-int) (ret c-int))) (x c-int)) "
        "(ret c-int) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_two_cb)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let r (unsafe (call.extern example.neg forbidden f1 f2 (const i32 10))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("neg_two_cb", {"main.anl": src})
    run_ffi_check("two callbacks checker ok", cbbinding, path)
    check_ffi_run_reject("two callbacks interpreter rejected", cbbinding, path,
                         ["one callback argument per FFI call"])

    # Callback signature with aggregate parameter (C target aborts if called).
    cb_agg_binding = make_binding(
        "neg_cb_agg",
        "(type struct point (field x c-int) (field y c-int) "
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4)))",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (cb (fnptr (params point) (ret point)))) "
        "(ret c-int) (effects pure) (unwind none))")
    src = '''(anl 1 (module smoke.neg_cb_agg)
  (fn cb_pt (params (p (ffi example.neg point))) (ret (ffi example.neg point))
    (effects) (export c)
    (return p))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb_pt)))
    (let r (unsafe (call.extern example.neg forbidden f)))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("neg_cb_agg", {"main.anl": src})
    run_ffi_check("callback aggregate checker ok", cb_agg_binding, path)
    check_ffi_run_reject("callback aggregate interpreter rejected",
                         cb_agg_binding, path,
                         ["unsupported callback signature"])


def test_docs_sync():
    ai = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    if "make ffi-aggregate-test" not in ai:
        fail("docs/AI_TOOLING.md missing make ffi-aggregate-test entry")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make ffi-aggregate-test" not in ci:
        fail("CI workflow missing make ffi-aggregate-test step")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if '"ffi-aggregate-test"' not in sync and "'ffi-aggregate-test'" not in sync:
        fail("scripts/check_sync.py missing ffi-aggregate-test expectation")
    cffi = (ROOT / "docs" / "C_FFI.md").read_text(encoding="utf-8")
    for needle in ("make ffi-aggregate-test", "tests/ffi_aggregate_smoke.py",
                   "sret", "union"):
        if needle not in cffi:
            fail(f"docs/C_FFI.md missing {needle!r}")
    stdlib = (ROOT / "docs" / "STDLIB.md").read_bytes()
    sub_stdlib = (ROOT / "anlang" / "docs" / "STDLIB.md").read_bytes()
    if stdlib != sub_stdlib:
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def main():
    if shutil.which("clang") is None:
        fail("clang missing; cannot run FFI native parity checks")
    if LIBASAN is None:
        print("note: libasan not found; ASan/LSan LD_PRELOAD checks will note skip")
    test_positive_dual_backend()
    test_negative_boundaries()
    test_docs_sync()
    shutil.rmtree(CASES, ignore_errors=True)
    print(f"ffi aggregate smoke ok: {CHECK_COUNT} checks, {PAIR_COUNT} "
          f"dual-backend pairs, {NEG_COUNT} negative/boundary cases, "
          f"{ASAN_COUNT} ASan/LSan runs")


if __name__ == "__main__":
    main()
