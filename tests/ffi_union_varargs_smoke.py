#!/usr/bin/env python3
"""Reference interpreter / LLVM native FFI union, nested aggregate and variadic gate.

Covers by-value union and nested aggregate arguments/returns (x86-64 System V
eightbyte classification including SSE-only unions, merged double/integer
unions, >16-byte sret/byval unions and nested structs, register-pressure
spills), variadic C calls with default argument promotions, aggregate varargs,
variadic calls over the register/stack boundary, and the %al vector-register
count.  Positive programs are compared line-for-line between `ffi-run` and a
clang-compiled native executable produced from `ffi-emit-llvm`; boundary/ABI
classification assertions inspect emitted LLVM IR; negative diagnostics check
argument-count, variadic type, callback, union-make and layout-check errors;
ASan/LSan runs cover both backends.  Remaining unsupported callback signatures
stay covered by `make ffi-aggregate-test` / `make ffi-test` which
`make ffi-union-varargs-test` also runs.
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
CASES = Path(tempfile.mkdtemp(prefix="anl-ffi-uv-smoke-"))

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not TESTLIB.exists():
    raise SystemExit(f"{TESTLIB} missing; run make ffi-union-varargs-test")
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


MAIN_BINDING = f'''(anlbind 1 (id example.uv)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (types
    (type union uvalue
      (field i c-int) (field f c-float)
      (layout-check (size 4) (align 4) (offset i 0) (offset f 0)))
    (type union fonly
      (field a c-float) (field b c-float)
      (layout-check (size 4) (align 4) (offset a 0) (offset b 0)))
    (type union dvalue
      (field d c-double) (field i c-int64)
      (layout-check (size 8) (align 8) (offset d 0) (offset i 0)))
    (type struct dpair
      (field x c-double) (field y c-double)
      (layout-check (size 16) (align 8) (offset x 0) (offset y 8)))
    (type union dvec
      (field pair dpair) (field d (array c-double 2))
      (layout-check (size 16) (align 8) (offset pair 0) (offset d 0)))
    (type struct large
      (field a c-int64) (field b c-int64) (field c c-int64)
      (layout-check (size 24) (align 8) (offset a 0) (offset b 8) (offset c 16)))
    (type union ularge
      (field s large) (field arr (array c-int64 4))
      (layout-check (size 32) (align 8) (offset s 0) (offset arr 0)))
    (type struct inner
      (field x c-int) (field y c-int)
      (layout-check (size 8) (align 4) (offset x 0) (offset y 4)))
    (type struct outer
      (field inner inner) (field z c-int)
      (layout-check (size 12) (align 4) (offset inner 0) (offset z 8)))
    (type struct with_u
      (field u uvalue) (field k c-int)
      (layout-check (size 8) (align 4) (offset u 0) (offset k 4)))
    (type struct with_dv
      (field k c-int) (field u dvalue)
      (layout-check (size 16) (align 8) (offset k 0) (offset u 8)))
    (type struct nest_f
      (field inner inner) (field d c-double)
      (layout-check (size 16) (align 8) (offset inner 0) (offset d 8)))
    (type struct nest_big
      (field inner inner) (field a c-int64) (field b c-int64)
      (layout-check (size 24) (align 8) (offset inner 0) (offset a 8) (offset b 16)))
    (type struct nest_deep
      (field wu with_u) (field in inner)
      (layout-check (size 16) (align 4) (offset wu 0) (offset in 8)))
    (type struct point
      (field x c-int) (field y c-int)
      (layout-check (size 8) (align 4) (offset x 0) (offset y 4))))
  (functions
    (fn make_uvalue_i (symbol "anl_test_make_uvalue_i")
      (params (i c-int)) (ret uvalue) (effects pure) (unwind none))
    (fn add_uvalue (symbol "anl_test_add_uvalue")
      (params (a uvalue) (b uvalue)) (ret uvalue) (effects pure) (unwind none))
    (fn uvalue_i (symbol "anl_test_uvalue_i")
      (params (v uvalue)) (ret c-int) (effects pure) (unwind none))
    (fn uvalue_f (symbol "anl_test_uvalue_f")
      (params (v uvalue)) (ret c-float) (effects pure) (unwind none))
    (fn make_fonly (symbol "anl_test_make_fonly")
      (params (x c-float)) (ret fonly) (effects pure) (unwind none))
    (fn fonly_plus_f (symbol "anl_test_fonly_plus_f")
      (params (v fonly) (k c-float)) (ret c-float) (effects pure) (unwind none))
    (fn fonly_plus_d (symbol "anl_test_fonly_plus_d")
      (params (v fonly) (d c-double)) (ret c-double) (effects pure) (unwind none))
    (fn make_dvalue_d (symbol "anl_test_make_dvalue_d")
      (params (d c-double)) (ret dvalue) (effects pure) (unwind none))
    (fn make_dvalue_i (symbol "anl_test_make_dvalue_i")
      (params (i c-int64)) (ret dvalue) (effects pure) (unwind none))
    (fn dvalue_bits (symbol "anl_test_dvalue_bits")
      (params (v dvalue)) (ret c-int64) (effects pure) (unwind none))
    (fn dvalue_mix (symbol "anl_test_dvalue_mix")
      (params (v dvalue) (d c-double)) (ret c-double) (effects pure) (unwind none))
    (fn make_dvec (symbol "anl_test_make_dvec")
      (params (a c-double) (b c-double)) (ret dvec) (effects pure) (unwind none))
    (fn dvec_plus (symbol "anl_test_dvec_plus")
      (params (v dvec) (d c-double)) (ret c-double) (effects pure) (unwind none))
    (fn make_ularge (symbol "anl_test_make_ularge")
      (params (base c-int64)) (ret ularge) (effects pure) (unwind none))
    (fn ularge_sum (symbol "anl_test_ularge_sum")
      (params (v ularge)) (ret c-int64) (effects pure) (unwind none))
    (fn with_u_sum (symbol "anl_test_with_u_sum")
      (params (v with_u)) (ret c-int) (effects pure) (unwind none))
    (fn with_dv_sum (symbol "anl_test_with_dv_sum")
      (params (v with_dv)) (ret c-double) (effects pure) (unwind none))
    (fn make_with_dv (symbol "anl_test_make_with_dv")
      (params (k c-int) (d c-double)) (ret with_dv) (effects pure) (unwind none))
    (fn make_with_u (symbol "anl_test_make_with_u")
      (params (i c-int) (k c-int)) (ret with_u) (effects pure) (unwind none))
    (fn make_outer (symbol "anl_test_make_outer")
      (params (x c-int) (y c-int) (z c-int)) (ret outer) (effects pure) (unwind none))
    (fn outer_sum (symbol "anl_test_outer_sum")
      (params (v outer)) (ret c-int) (effects pure) (unwind none))
    (fn make_nest_f (symbol "anl_test_make_nest_f")
      (params (x c-int) (y c-int) (d c-double)) (ret nest_f)
      (effects pure) (unwind none))
    (fn nest_f_sum (symbol "anl_test_nest_f_sum")
      (params (v nest_f)) (ret c-double) (effects pure) (unwind none))
    (fn make_nest_big (symbol "anl_test_make_nest_big")
      (params (x c-int) (y c-int) (a c-int64) (b c-int64)) (ret nest_big)
      (effects pure) (unwind none))
    (fn nest_big_sum (symbol "anl_test_nest_big_sum")
      (params (v nest_big)) (ret c-int64) (effects pure) (unwind none))
    (fn make_nest_deep (symbol "anl_test_make_nest_deep")
      (params (i c-int) (k c-int) (x c-int) (y c-int)) (ret nest_deep)
      (effects pure) (unwind none))
    (fn nest_deep_sum (symbol "anl_test_nest_deep_sum")
      (params (v nest_deep)) (ret c-int) (effects pure) (unwind none))
    (fn variadic_sum (symbol "anl_test_variadic_sum")
      (params (n c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn variadic_dsum (symbol "anl_test_variadic_dsum")
      (params (n c-int) ...) (ret c-double) (effects pure) (unwind none))
    (fn variadic_mixed (symbol "anl_test_variadic_mixed")
      (params (n c-int) ...) (ret c-double) (effects pure) (unwind none))
    (fn variadic_point (symbol "anl_test_variadic_point")
      (params (n c-int) ...) (ret c-int) (effects pure) (unwind none))
    (fn variadic_make_point (symbol "anl_test_variadic_make_point")
      (params (x c-int) ...) (ret point) (effects pure) (unwind none))
    (fn variadic_make_large (symbol "anl_test_variadic_make_large")
      (params (a c-int) ...) (ret large) (effects pure) (unwind none))
    (fn variadic_fixed_mix (symbol "anl_test_variadic_fixed_mix")
      (params (base c-double) (n c-int) ...) (ret c-double)
      (effects pure) (unwind none))
    (fn variadic_large_sum (symbol "anl_test_variadic_large_sum")
      (params (n c-int) ...) (ret c-int64) (effects pure) (unwind none))
    (fn variadic_fonly (symbol "anl_test_variadic_fonly")
      (params (n c-int) ...) (ret c-double) (effects pure) (unwind none))
    (fn variadic_cstrlen (symbol "anl_test_variadic_cstrlen")
      (params (n c-int) ...) (ret c-int) (effects pure) (unwind none))
    (fn greeting (symbol "anl_test_greeting")
      (params) (ret (ptr-const c-char)) (effects pure) (unwind none))
    (fn spill_nested (symbol "anl_test_spill_nested")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int)
        (v nest_f) (x c-double)) (ret c-int) (effects pure) (unwind none))
    (fn spill_dvec (symbol "anl_test_spill_dvec")
      (params (a c-double) (b c-double) (c c-double) (d c-double)
        (e c-double) (f c-double) (g c-double) (v dvec) (x c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn variadic_apply_cb (symbol "anl_test_variadic_apply_cb")
      (params (n c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn variadic_two_cb (symbol "anl_test_variadic_two_cb")
      (params (x c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn variadic_cb_double (symbol "anl_test_variadic_cb_double")
      (params (n c-int)) (ret c-double) (effects pure) (unwind none)
      (variadic true))))
'''

MAIN_BINDING_PATH = CASES / "uv.anlbind"
MAIN_BINDING_PATH.write_text(MAIN_BINDING)


def make_binding(name, types_text, fn_text):
    path = CASES / f"{name}.anlbind"
    path.write_text(f'''(anlbind 1 (id example.uvneg)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (types {types_text})
  (functions {fn_text}))
''')
    return path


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
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=clean_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=60)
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
    ll = native_run(label, binding_path, src_path, expected_stdout, expected_ret,
                    check_ir=check_ir)
    PAIR_COUNT += 1
    return ll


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


def check_reject(label, args, code, message_substrs):
    global NEG_COUNT
    p = run(args)
    combined = p.stdout + p.stderr
    if p.returncode == 0:
        fail(f"{label}: expected rejection, command succeeded", combined)
    cb = code.encode() if isinstance(code, str) else code
    if cb not in combined:
        fail(f"{label}: missing diagnostic code {code!r}", combined)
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
    return '''(anl 1 (module smoke.uvpos)
  (fn main (params) (ret i32) (effects io)
    (let u1 (unsafe (call.extern example.uv make_uvalue_i (const i32 7))))
    (println (ffi.get u1 i))
    (let u2 (unsafe (call.extern example.uv make_uvalue_i (const i32 7))))
    (println (ffi.get u2 f))
    (let u3 (unsafe (call.extern example.uv add_uvalue
      (ffi.make example.uv uvalue (field i (const i32 3)))
      (ffi.make example.uv uvalue (field i (const i32 4))))))
    (println (ffi.get u3 i))
    (println (unsafe (call.extern example.uv uvalue_i
      (ffi.make example.uv uvalue (field i (const i32 42))))))
    (let uf (unsafe (call.extern example.uv make_uvalue_i (const i32 1065353216))))
    (println (ffi.get uf f))
    (println (ffi.get (ffi.make example.uv uvalue (field f (const f32 1.5))) i))
    (let fo1 (unsafe (call.extern example.uv make_fonly (const f32 1.5))))
    (println (ffi.get fo1 b))
    (let fo2 (unsafe (call.extern example.uv make_fonly (const f32 1.5))))
    (println (unsafe (call.extern example.uv fonly_plus_f fo2 (const f32 2.25))))
    (let fo3 (unsafe (call.extern example.uv make_fonly (const f32 1.5))))
    (println (unsafe (call.extern example.uv fonly_plus_d fo3 (const f64 3.5))))
    (let dv1 (unsafe (call.extern example.uv make_dvalue_d (const f64 2.5))))
    (println (unsafe (call.extern example.uv dvalue_bits dv1)))
    (let dv2 (unsafe (call.extern example.uv make_dvalue_d (const f64 2.5))))
    (println (unsafe (call.extern example.uv dvalue_mix dv2 (const f64 0.25))))
    (let dvi (unsafe (call.extern example.uv make_dvalue_i (const i64 1234567890123))))
    (println (unsafe (call.extern example.uv dvalue_bits dvi)))
    (let dvec1 (unsafe (call.extern example.uv make_dvec (const f64 1.25) (const f64 2.5))))
    (println (ffi.get (ffi.get dvec1 pair) x))
    (let dvec2 (unsafe (call.extern example.uv make_dvec (const f64 1.25) (const f64 2.5))))
    (println (unsafe (call.extern example.uv dvec_plus dvec2 (const f64 4.0))))
    (let ul1 (unsafe (call.extern example.uv make_ularge (const i64 10))))
    (println (unsafe (call.extern example.uv ularge_sum ul1)))
    (println (unsafe (call.extern example.uv ularge_sum
      (ffi.make example.uv ularge
        (field s (ffi.make example.uv large (field a (const i64 1))
          (field b (const i64 2)) (field c (const i64 3))))))))
    (println (unsafe (call.extern example.uv ularge_sum
      (ffi.make example.uv ularge
        (field arr (array i64 (const i64 1) (const i64 2)
          (const i64 3) (const i64 4)))))))
    (let wu1 (unsafe (call.extern example.uv make_with_u (const i32 5) (const i32 6))))
    (println (unsafe (call.extern example.uv with_u_sum wu1)))
    (let wu2 (unsafe (call.extern example.uv make_with_u (const i32 5) (const i32 6))))
    (println (ffi.get (ffi.get wu2 u) i))
    (println (unsafe (call.extern example.uv with_u_sum
      (ffi.make example.uv with_u
        (field u (ffi.make example.uv uvalue (field i (const i32 9))))
        (field k (const i32 4))))))
    (let wdv1 (unsafe (call.extern example.uv make_with_dv (const i32 4) (const f64 2.5))))
    (println (unsafe (call.extern example.uv with_dv_sum wdv1)))
    (let wdv2 (unsafe (call.extern example.uv make_with_dv (const i32 4) (const f64 2.5))))
    (println (ffi.get (ffi.get wdv2 u) d))
    (println (unsafe (call.extern example.uv outer_sum
      (ffi.make example.uv outer
        (field inner (ffi.make example.uv inner (field x (const i32 3)) (field y (const i32 4))))
        (field z (const i32 5))))))
    (let out1 (unsafe (call.extern example.uv make_outer (const i32 3) (const i32 4) (const i32 5))))
    (println (ffi.get (ffi.get out1 inner) y))
    (let nf1 (unsafe (call.extern example.uv make_nest_f (const i32 2) (const i32 3) (const f64 1.5))))
    (println (ffi.get nf1 d))
    (let nf2 (unsafe (call.extern example.uv make_nest_f (const i32 2) (const i32 3) (const f64 1.5))))
    (println (unsafe (call.extern example.uv nest_f_sum nf2)))
    (let nb1 (unsafe (call.extern example.uv make_nest_big (const i32 1) (const i32 2) (const i64 3000000000) (const i64 4000000000))))
    (println (unsafe (call.extern example.uv nest_big_sum nb1)))
    (let nb2 (unsafe (call.extern example.uv make_nest_big (const i32 1) (const i32 2) (const i64 3000000000) (const i64 4000000000))))
    (println (ffi.get nb2 b))
    (let nd1 (unsafe (call.extern example.uv make_nest_deep (const i32 1) (const i32 2) (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.uv nest_deep_sum nd1)))
    (println (unsafe (call.extern example.uv variadic_sum (const i32 4) (const i32 1) (const i32 2) (const i32 3) (const i32 4))))
    (println (unsafe (call.extern example.uv variadic_sum (const i32 9) (const i32 1) (const i32 2) (const i32 3) (const i32 4) (const i32 5) (const i32 6) (const i32 7) (const i32 8) (const i32 9))))
    (println (unsafe (call.extern example.uv variadic_sum (const i32 2) (const i8 -3) (const u16 60000))))
    (println (unsafe (call.extern example.uv variadic_sum (const i32 3)
      (const bool true) (const u8 250) (const i16 -300))))
    (println (unsafe (call.extern example.uv variadic_dsum (const i32 2) (const f32 1.5) (const f64 2.25))))
    (println (unsafe (call.extern example.uv variadic_dsum (const i32 10)
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0) (const f64 5.0)
      (const f64 6.0) (const f64 7.0) (const f64 8.0) (const f64 9.0) (const f64 10.0))))
    (println (unsafe (call.extern example.uv variadic_mixed (const i32 2)
      (const i32 1) (const f64 0.5) (const i32 2) (const f64 1.25))))
    (println (unsafe (call.extern example.uv variadic_point (const i32 2)
      (ffi.make example.uv point (field x (const i32 1)) (field y (const i32 2)))
      (ffi.make example.uv point (field x (const i32 3)) (field y (const i32 4))))))
    (let vp (unsafe (call.extern example.uv variadic_make_point (const i32 8) (const i32 9))))
    (println (ffi.get vp y))
    (let vl (unsafe (call.extern example.uv variadic_make_large (const i32 3) (const i32 4) (const i32 5))))
    (println (ffi.get vl c))
    (println (unsafe (call.extern example.uv variadic_fixed_mix
      (const f64 1.5) (const i32 8)
      (const f64 2.0) (const f64 3.0) (const f64 4.0) (const f64 5.0)
      (const f64 6.0) (const f64 7.0) (const f64 8.0) (const f64 9.0))))
    (println (unsafe (call.extern example.uv variadic_large_sum (const i32 2)
      (ffi.make example.uv large (field a (const i64 1)) (field b (const i64 2)) (field c (const i64 3)))
      (ffi.make example.uv large (field a (const i64 10)) (field b (const i64 20)) (field c (const i64 30))))))
    (println (unsafe (call.extern example.uv variadic_fonly (const i32 2)
      (ffi.make example.uv fonly (field a (const f32 1.5)))
      (ffi.make example.uv fonly (field a (const f32 2.25))))))
    (let s1 (unsafe (call.extern example.uv greeting)))
    (let s2 (unsafe (call.extern example.uv greeting)))
    (println (unsafe (call.extern example.uv variadic_cstrlen (const i32 2) s1 s2)))
    (println (unsafe (call.extern example.uv spill_nested
      (const i32 1) (const i32 2) (const i32 3) (const i32 4) (const i32 5) (const i32 6)
      (ffi.make example.uv nest_f
        (field inner (ffi.make example.uv inner (field x (const i32 2)) (field y (const i32 3))))
        (field d (const f64 1.5)))
      (const f64 0.5))))
    (println (unsafe (call.extern example.uv spill_dvec
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0)
      (ffi.make example.uv dvec
        (field pair (ffi.make example.uv dpair (field x (const f64 2.0)) (field y (const f64 3.0)))))
      (const f64 0.5))))
    (return (const i32 0))))
'''


def positive_expected():
    lines = [
        "7",                      # uvalue i
        "9.80909e-45",            # uvalue f reinterprets int bits 7
        "7",                      # union add
        "42",                     # union argument built from active field
        "1",                      # union f reinterprets 0x3f800000
        "1069547520",             # union i reinterprets float 1.5 bits
        "1.5",                    # fonly float-only union return (SSE)
        "3.75",                   # fonly argument + float (SSE)
        "5",                      # fonly argument + double (mixed registers)
        "4612811918334230528",    # dvalue double bits (merged INTEGER)
        "2.75",                   # dvalue argument + double
        "1234567890123",          # dvalue int bits
        "1.25",                   # dvec nested dpair field
        "9",                      # dvec SSE/SSE argument + double
        "33",                     # ularge sret/byval return sum
        "6",                      # ularge active large member argument
        "10",                     # ularge active array member argument
        "11",                     # with_u nested union argument
        "5",                      # nested union field via ffi.get
        "13",                     # with_u built with union member
        "6.5",                    # padded struct containing aligned union (arg)
        "2.5",                    # nested union inside padded struct return
        "12",                     # outer nested struct ffi.make sum
        "4",                      # nested ffi.get on struct result
        "1.5",                    # nest_f nested mixed return field
        "6.5",                    # nest_f mixed INTEGER/SSE argument
        "7000000003",             # nest_big >16 sret/byval sum
        "4000000000",             # nest_big field
        "10",                     # nest_deep nested return sum
        "10",                     # variadic 4 ints
        "45",                     # variadic 9 ints (stack overflow)
        "59997",                  # variadic narrow int promotions (-3 + 60000)
        "-49",                    # variadic bool/u8/i16 promotions (1+250-300)
        "3.75",                   # variadic f32 -> double promotion
        "55",                     # variadic 10 doubles (>8 SSE)
        "31.75",                  # variadic mixed int/double
        "46",                     # variadic point aggregate arguments
        "9",                      # variadic small aggregate return
        "5",                      # variadic >16 aggregate sret return
        "45.5",                   # fixed double + variadic doubles, AL=8
        "66",                     # variadic >16 aggregates (byval)
        "3.75",                   # variadic float-only union (SSE)
        "10",                     # variadic pointer arguments (two "hello")
        "356",                    # nested aggregate spilled to stack
        "41.5",                   # SSE union spilled entirely to stack
    ]
    return ("\n".join(lines) + "\n").encode()


def check_ir_declarations(label, ll_path):
    text = ll_path.read_text(encoding="utf-8")
    needles = [
        # Union class merges: all-float => SSE; double+int => INTEGER.
        "declare float @\"anl_test_make_fonly\"(float)",
        "declare float @\"anl_test_fonly_plus_f\"(float, float)",
        "declare double @\"anl_test_fonly_plus_d\"(float, double)",
        "declare i64 @\"anl_test_make_dvalue_d\"(double)",
        "declare double @\"anl_test_dvalue_mix\"(i64, double)",
        "declare { double, double } @\"anl_test_make_dvec\"(double, double)",
        # >16-byte union and nested aggregates use sret/byval.
        "declare void @\"anl_test_make_ularge\"(ptr sret([4 x i64]), i64)",
        "declare i64 @\"anl_test_ularge_sum\"(ptr byval([4 x i64]))",
        "declare void @\"anl_test_make_nest_big\"(ptr sret({ { i32, i32 }, i64, i64 })",
        "declare { i64, double } @\"anl_test_make_nest_f\"(i32, i32, double)",
        "declare i32 @\"anl_test_spill_nested\"(i32, i32, i32, i32, i32, i32, "
        "ptr byval({ { i32, i32 }, double }), double)",
        # Variadic declarations and explicit varargs call types.
        "declare i32 @\"anl_test_variadic_sum\"(i32, ...)",
        "declare double @\"anl_test_variadic_dsum\"(i32, ...)",
        "call i32 (i32, ...) @\"anl_test_variadic_sum\"",
        "call double (i32, ...) @\"anl_test_variadic_dsum\"",
        "call i64 (i32, ...) @\"anl_test_variadic_large_sum\""
        "(i32 2, ptr byval({ i64, i64, i64 })",
    ]
    for needle in needles:
        if needle not in text:
            fail(f"{label}: ABI/classification IR missing {needle!r}", text[:2000])


def test_positive_dual_backend():
    proj, path = write_case("uv_positive", {"main.anl": positive_program()})
    expected = positive_expected()
    ll = check_ffi_pair("union/nested/variadic positive parity",
                        MAIN_BINDING_PATH, path, expected)
    check_ir_declarations("union/nested/variadic ABI", ll)
    check_asan_pair("union/nested/variadic positive asan", MAIN_BINDING_PATH,
                    path, expected)


def test_fnptr_variadic_parity():
    src = '''(anl 1 (module smoke.uvfnptr)
  (fn main (params) (ret i32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (let f (unsafe (lib.symbol h example.uv variadic_sum)))
    (println (unsafe (call.fnptr f (const i32 3) (const i32 4) (const i32 5) (const i32 6))))
    (unsafe (lib.close h))
    (return (const i32 0))))
''' % sexpr_str(str(TESTLIB.resolve()))
    proj, path = write_case("uv_fnptr", {"main.anl": src})
    ll = check_ffi_pair("variadic lib.symbol/call.fnptr parity",
                        MAIN_BINDING_PATH, path, b"15\n",
                        check_ir=["call i32 (i32, ...) %"])
    text = ll.read_text(encoding="utf-8")
    if "call i32 (i32, ...) %" not in text:
        fail("variadic call.fnptr missing explicit varargs function type")


def test_variadic_callback_parity():
    src = '''(anl 1 (module smoke.uvvcb)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn cbd (params (x f64)) (ret f64) (effects) (export c)
    (return (fmul x (const f64 2.0))))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let fd (unsafe (export.fnptr cbd)))
    (println (unsafe (call.extern example.uv variadic_apply_cb
      (const i32 2) f1 (const i32 10) (const i32 20))))
    (println (unsafe (call.extern example.uv variadic_two_cb
      (const i32 10) f1 f2)))
    (println (unsafe (call.extern example.uv variadic_cb_double
      (const i32 2) fd (const f32 1.5) (const f64 2.25))))
    (println (unsafe (call.extern example.uv variadic_cb_double
      (const i32 9) fd
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0) (const f64 8.0)
      (const f64 9.0))))
    (return (const i32 0))))
'''
    _, path = write_case("uv_variadic_cb", {"main.anl": src})
    check_ffi_pair("variadic callback extras parity", MAIN_BINDING_PATH, path,
                   b"32\n122\n7.5\n90\n",
                   check_ir=['call i32 (i32, ...) @\"anl_test_variadic_apply_cb\"',
                             'call i32 (i32, ...) @\"anl_test_variadic_two_cb\"',
                             'call double (i32, ...) @\"anl_test_variadic_cb_double\"',
                             'ptr @cbd'])


def test_negative_boundaries():
    # Variable-argument binding whose C target aborts if actually called.
    var_binding = make_binding(
        "neg_variadic", "",
        '(fn forbidden_var (symbol "anl_test_abort_aggregate") '
        "(params (n c-int)) (ret c-int) (effects pure) (unwind none) "
        "(variadic true)) "
        '(fn add2 (symbol "anl_test_add_i32") '
        "(params (a c-int) (b c-int)) (ret c-int) (effects pure) (unwind none))")
    # Too few fixed arguments for a variadic call.
    src = '''(anl 1 (module smoke.uv_too_few)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.uvneg forbidden_var)))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_variadic_too_few", {"main.anl": src})
    check_reject("variadic too few arguments",
                 [ANLANG, "ffi-run", ABI, var_binding, path],
                 "E_TYPE_INVALID", ["FFI argument count mismatch"])

    # Extra argument to a non-variadic binding still rejected.
    src = '''(anl 1 (module smoke.uv_extra)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.uvneg add2
      (const i32 1) (const i32 2) (const i32 3))))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_nonvariadic_extra", {"main.anl": src})
    check_reject("non-variadic extra argument",
                 [ANLANG, "ffi-run", ABI, var_binding, path],
                 "E_TYPE_INVALID", ["FFI argument count mismatch"])

    # Unsupported extra argument type for a variadic call.
    src = '''(anl 1 (module smoke.uv_badtype)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.uvneg forbidden_var
      (const i32 1) "hello")))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_variadic_badtype", {"main.anl": src})
    check_reject("variadic unsupported extra type",
                 [ANLANG, "ffi-run", ABI, var_binding, path],
                 "E_TYPE_MISMATCH",
                 ["variadic FFI argument type is not supported"])

    # Variadic callback extras with an unsupported callback signature
    # (four doubles) are rejected by the interpreter before touching target.
    src = '''(anl 1 (module smoke.uv_badcb)
  (fn cb (params (a f64) (b f64) (c f64) (d f64)) (ret f64)
    (effects) (export c)
    (return (fadd (fadd a b) (fadd c d))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb)))
    (let r (unsafe (call.extern example.uvneg forbidden_var (const i32 1) f)))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_variadic_cb", {"main.anl": src})
    run_ffi_check("variadic callback checker accepts signature", var_binding,
                  path)
    check_ffi_run_reject("variadic callback wrong signature rejected",
                         var_binding, path,
                         ["unsupported callback signature in reference interpreter"])

    # Over-limit argument list (64 fixed/variadic arguments maximum).
    args = " ".join("(const i32 1)" for _ in range(64))
    src = f'''(anl 1 (module smoke.uv_many)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.uvneg forbidden_var
      (const i32 1) {args})))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_variadic_many", {"main.anl": src})
    check_reject("variadic argument limit",
                 [ANLANG, "ffi-run", ABI, var_binding, path],
                 "E_TYPE_INVALID", ["too many FFI arguments"])

    agg_types = (
        "(type union uvalue (field i c-int) (field f c-float) "
        "(layout-check (size 4) (align 4) (offset i 0) (offset f 0))) "
        "(type struct point (field x c-int) (field y c-int) "
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4)))")
    agg_binding = make_binding(
        "neg_union_make", agg_types,
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (v point)) (ret c-int) (effects pure) (unwind none))")
    # Union ffi.make requires at least one field.
    src = '''(anl 1 (module smoke.uv_union0)
  (fn main (params) (ret i32) (effects io)
    (let u (ffi.make example.uvneg uvalue))
    (let r (unsafe (call.extern example.uvneg forbidden
      (ffi.make example.uvneg point (field x (const i32 1)) (field y (const i32 2))))))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_union_empty_make", {"main.anl": src})
    check_reject("union ffi.make requires a field",
                 [ANLANG, "ffi-run", ABI, agg_binding, path],
                 "E_TYPE_MISMATCH",
                 ["ffi.make union requires at least one field"])

    # Struct ffi.make still requires every field.
    src = '''(anl 1 (module smoke.uv_struct_partial)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.uvneg forbidden
      (ffi.make example.uvneg point (field x (const i32 1))))))
    (println r)
    (return (const i32 0))))
'''
    _, path = write_case("neg_struct_partial_make", {"main.anl": src})
    check_reject("struct ffi.make requires every field",
                 [ANLANG, "ffi-run", ABI, agg_binding, path],
                 "E_TYPE_MISMATCH",
                 ["ffi.make must supply every aggregate field"])

    # Union layout-check mismatch is rejected by binding parsing.
    bad_layout_binding = make_binding(
        "neg_union_layout",
        "(type union uvalue (field i c-int) (field f c-float) "
        "(layout-check (size 8) (align 4) (offset i 0) (offset f 0)))", "")
    trivial = '''(anl 1 (module smoke.uv_layout)
  (fn main (params) (ret i32) (effects io)
    (return (const i32 0))))
'''
    _, path = write_case("neg_union_layout", {"main.anl": trivial})
    check_reject("union layout-check mismatch",
                 [ANLANG, "ffi-check", ABI, bad_layout_binding, path],
                 "E_FFI_ABI", ["layout-check size mismatch"])


def test_docs_sync():
    ai = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    if ("make ffi-union-varargs-test" not in ai or
            "tests/ffi_union_varargs_smoke.py" not in ai):
        fail("docs/AI_TOOLING.md missing make ffi-union-varargs-test entry")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make ffi-union-varargs-test" not in ci:
        fail("CI workflow missing make ffi-union-varargs-test step")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if "ffi-union-varargs-test" not in sync:
        fail("scripts/check_sync.py missing ffi-union-varargs-test expectation")
    if "tests/ffi_union_varargs_smoke.py" not in sync:
        fail("scripts/check_sync.py missing ffi_union_varargs_smoke.py expectation")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    if not re.search(r"^ffi-union-varargs-test:", makefile, re.M):
        fail("Makefile missing ffi-union-varargs-test target")
    if "tests/ffi_union_varargs_smoke.py" not in makefile:
        fail("Makefile ffi-union-varargs-test does not run smoke file")
    cffi = (ROOT / "docs" / "C_FFI.md").read_text(encoding="utf-8")
    for needle in ("make ffi-union-varargs-test",
                   "tests/ffi_union_varargs_smoke.py",
                   "FFI_UNION_VARARGS_OK",
                   "union", "variadic"):
        if needle not in cffi:
            fail(f"docs/C_FFI.md missing {needle!r}")
    completion = (ROOT / "docs" / "LANGUAGE_COMPLETION.md").read_text(
        encoding="utf-8")
    for needle in ("ffi-union-varargs-test", "tests/ffi_union_varargs_smoke.py"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    skill = (ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md").read_text(
        encoding="utf-8")
    if "ffi-union-varargs-test" not in skill:
        fail(".claude/skills/anlang-dev/SKILL.md missing ffi-union-varargs-test")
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
    test_fnptr_variadic_parity()
    test_variadic_callback_parity()
    test_negative_boundaries()
    test_docs_sync()
    shutil.rmtree(CASES, ignore_errors=True)
    print(f"ffi union/varargs smoke ok: {CHECK_COUNT} checks, {PAIR_COUNT} "
          f"dual-backend pairs, {NEG_COUNT} negative/boundary cases, "
          f"{ASAN_COUNT} ASan/LSan runs")
    print("FFI_UNION_VARARGS_OK")


if __name__ == "__main__":
    main()
