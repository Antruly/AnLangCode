#!/usr/bin/env python3
"""Full C FFI gate (BA-012).

Covers `.anlbind` parsing/layout/effects/unsafe, `ffi-check`/`ffi-run`/
`ffi-emit-llvm` end-to-end parity (interpreter vs clang native), libc and libm
calls, float/f32 returns, small aggregate returns, callbacks, globals,
`.anldep` runtime library policy, negative diagnostics, explicit interpreter
boundary rejections, and ASan/LSan runs when the host provides libasan.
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
CASES = Path(tempfile.mkdtemp(prefix="anl-ffi-smoke-"))

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not TESTLIB.exists():
    raise SystemExit(f"{TESTLIB} missing; run make test or make ffi-test")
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
    for needle in ("LeakSanitizer", "AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:", "SUMMARY: "):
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


def testlib_binding():
    runtime = sexpr_str(str(TESTLIB.resolve()))
    return f'''(anlbind 1 (id example.test)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{runtime}"))
  (types
    (type opaque handle)
    (type union value
      (field i c-int) (field f c-float)
      (layout-check (size 4) (align 4) (offset i 0) (offset f 0)))
    (type enum color
      (underlying c-int) (value red 0) (value blue 1)
      (layout-check (size 4) (align 4)))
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
    (type struct single_d
      (field x c-double)
      (layout-check (size 8) (align 8) (offset x 0)))
    (type struct large
      (field a c-int64) (field b c-int64) (field c c-int64)
      (layout-check (size 24) (align 8) (offset a 0) (offset b 8) (offset c 16)))
    (type struct int_array
      (field data (array c-int 4))
      (layout-check (size 16) (align 4) (offset data 0))))
  (functions
    (fn add_i32 (symbol "anl_test_add_i32")
      (params (a c-int) (b c-int)) (ret c-int) (effects pure) (unwind none))
    (fn add_i64 (symbol "anl_test_add_i64")
      (params (a c-int64) (b c-int64)) (ret c-int64) (effects pure) (unwind none))
    (fn scale (symbol "anl_test_scale")
      (params (x c-double) (k c-double)) (ret c-double) (effects pure) (unwind none))
    (fn dfromi (symbol "anl_test_double_from_int")
      (params (x c-int)) (ret c-double) (effects pure) (unwind none))
    (fn sum3_d (symbol "anl_test_sum3_d")
      (params (a c-int) (b c-double) (c c-int)) (ret c-double) (effects pure) (unwind none))
    (fn ffromi (symbol "anl_test_float_from_int")
      (params (x c-int)) (ret c-float) (effects pure) (unwind none))
    (fn fscale (symbol "anl_test_fscale")
      (params (x c-float) (k c-float)) (ret c-float) (effects pure) (unwind none))
    (fn is_even (symbol "anl_test_is_even")
      (params (x c-int)) (ret c-bool) (effects pure) (unwind none))
    (fn bool_arg (symbol "anl_test_bool_arg")
      (params (b c-bool)) (ret c-int) (effects pure) (unwind none))
    (fn greeting (symbol "anl_test_greeting")
      (params) (ret (ptr-const c-char)) (effects pure) (unwind none))
    (fn cstr_len (symbol "anl_test_cstr_len")
      (params (s (ptr-const c-char))) (ret c-int) (effects pure) (unwind none))
    (fn make_point (symbol "anl_test_make_point")
      (params (x c-int) (y c-int)) (ret point) (effects pure) (unwind none))
    (fn make_pair64 (symbol "anl_test_make_pair64")
      (params (a c-int64) (b c-int64)) (ret pair64) (effects pure) (unwind none))
    (fn make_dpair (symbol "anl_test_make_dpair")
      (params (x c-int) (y c-int)) (ret dpair) (effects pure) (unwind none))
    (fn make_mixed (symbol "anl_test_make_mixed")
      (params (a c-int) (b c-int)) (ret mixed) (effects pure) (unwind none))
    (fn make_mixed2 (symbol "anl_test_make_mixed2")
      (params (a c-int) (b c-int)) (ret mixed2) (effects pure) (unwind none))
    (fn make_single_d (symbol "anl_test_make_single_d")
      (params (a c-int)) (ret single_d) (effects pure) (unwind none))
    (fn point_sum (symbol "anl_test_point_sum")
      (params (p point)) (ret c-int) (effects pure) (unwind none))
    (fn make_large (symbol "anl_test_make_large")
      (params (a c-int)) (ret large) (effects pure) (unwind none))
    (fn make_dpair_d (symbol "anl_test_make_dpair_d")
      (params (x c-double) (y c-double)) (ret dpair) (effects pure) (unwind none))
    (fn sum4_i (symbol "anl_test_sum4_i")
      (params (a c-int) (b c-int) (c c-int) (d c-int)) (ret c-int) (effects pure) (unwind none))
    (fn sum4_d (symbol "anl_test_sum4_d")
      (params (a c-double) (b c-double) (c c-double) (d c-double)) (ret c-double) (effects pure) (unwind none))
    (fn sum7_i (symbol "anl_test_sum7_i")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int) (g c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_cb (symbol "anl_test_apply_cb")
      (params (cb (fnptr (params c-int c-int) (ret c-int))) (a c-int) (b c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_cb3 (symbol "anl_test_apply_cb3")
      (params (cb (fnptr (params c-int c-int c-int) (ret c-int)))
        (a c-int) (b c-int) (c c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_cb_double (symbol "anl_test_apply_cb_double")
      (params (cb (fnptr (params c-double) (ret c-double))) (x c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn call_cb_void (symbol "anl_test_call_cb_void")
      (params (cb (fnptr (params c-int) (ret c-void))) (x c-int))
      (ret c-void) (effects io) (unwind none))
    (fn apply_cb_strlen (symbol "anl_test_apply_cb_strlen")
      (params (cb (fnptr (params (ptr-const c-char)) (ret c-int)))
        (s (ptr-const c-char)))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_cb_bool (symbol "anl_test_apply_cb_bool")
      (params (cb (fnptr (params c-bool) (ret c-bool))) (b c-bool))
      (ret c-bool) (effects pure) (unwind none))
    (fn apply_two_cb (symbol "anl_test_apply_two_cb")
      (params (cb1 (fnptr (params c-int) (ret c-int)))
        (cb2 (fnptr (params c-int) (ret c-int))) (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_cb4d (symbol "anl_test_apply_cb4d")
      (params (cb (fnptr (params c-double c-double c-double c-double) (ret c-double)))
        (a c-double) (b c-double) (c c-double) (d c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn record (symbol "anl_test_record")
      (params (v c-int)) (ret c-void) (effects io) (unwind none)))
  (globals
    (global global_i32 (symbol "anl_test_global_i32") (type c-int) (mutable true))
    (global global_const (symbol "anl_test_global_const_i32") (type c-int) (mutable false))
    (global global_i64 (symbol "anl_test_global_i64") (type c-int64) (mutable true))
    (global global_f64 (symbol "anl_test_global_f64") (type c-double) (mutable true))
    (global global_bool (symbol "anl_test_global_bool") (type c-bool) (mutable true))
    (global global_cstr (symbol "anl_test_global_cstr") (type (ptr-const c-char)) (mutable false))
    (global global_point (symbol "anl_test_global_point") (type point) (mutable true))
    (global cb_last (symbol "anl_test_cb_last") (type c-int) (mutable true))))
'''


def libc_binding():
    return '''(anlbind 1 (id example.libc)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libc.so.6"))
  (functions
    (fn abs (symbol "abs") (params (x c-int)) (ret c-int)
      (effects pure) (unwind none))
    (fn labs (symbol "labs") (params (x c-long)) (ret c-long)
      (effects pure) (unwind none))
    (fn strerror (symbol "strerror") (params (errnum c-int)) (ret (ptr-const c-char))
      (effects io) (unwind none))
    (fn strlen (symbol "strlen") (params (s (ptr-const c-char))) (ret c-ulong)
      (effects pure) (unwind none))))
'''


def libm_binding():
    return '''(anlbind 1 (id example.libm)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libm.so.6"))
  (functions
    (fn sqrt (symbol "sqrt") (params (x c-double)) (ret c-double)
      (effects pure) (unwind none))
    (fn fabs (symbol "fabs") (params (x c-double)) (ret c-double)
      (effects pure) (unwind none))
    (fn fma (symbol "fma")
      (params (x c-double) (y c-double) (z c-double)) (ret c-double)
      (effects pure) (unwind none))
    (fn sqrtf (symbol "sqrtf") (params (x c-float)) (ret c-float)
      (effects pure) (unwind none))))
'''


def make_binding(name, text):
    path = CASES / f"{name}.anlbind"
    path.write_text(text)
    return path


def run_ffi_check(label, binding_path, src_path, anldep=None):
    args = [ANLANG, "ffi-check", ABI, binding_path, src_path]
    if anldep is not None:
        args.append(anldep)
    p = run(args)
    if p.returncode != 0 or b"ffi check ok:" not in p.stdout:
        fail(f"{label}: ffi-check failed", f"rc={p.returncode}", p.stdout, p.stderr)
    global CHECK_COUNT
    CHECK_COUNT += 1
    return p


def native_run(label, binding_path, src_path, expected_stdout, expected_ret=0,
               env=None, check_ir=None):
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
                        env=env if env is not None else clean_env(),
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
                   expected_ret=0, anldep=None, check_ir=None):
    global PAIR_COUNT
    run_ffi_check(label, binding_path, src_path, anldep)
    args = [ANLANG, "ffi-run", ABI, binding_path, src_path]
    if anldep is not None:
        args.append(anldep)
    pr = run(args)
    expected_run = expected_stdout + f"{expected_ret}\n".encode()
    if pr.returncode != 0 or pr.stderr or pr.stdout != expected_run:
        fail(f"{label}: ffi-run mismatch", f"rc={pr.returncode}",
             "stdout=" + repr(pr.stdout), "expected=" + repr(expected_run),
             pr.stderr)
    native_run(label, binding_path, src_path, expected_stdout, expected_ret,
               check_ir=check_ir)
    PAIR_COUNT += 1


def check_ffi_run_reject(label, binding_path, src_path, message_substrs,
                         code=b"E_UNSUPPORTED", anldep=None):
    global NEG_COUNT
    args = [ANLANG, "ffi-run", ABI, binding_path, src_path]
    if anldep is not None:
        args.append(anldep)
    p = run(args)
    combined = p.stdout + p.stderr
    if p.returncode == 0:
        fail(f"{label}: expected rejection, command succeeded", combined)
    if isinstance(code, str):
        code = code.encode()
    if code is not None and code not in combined:
        fail(f"{label}: missing diagnostic code {code!r}", combined)
    for needle in message_substrs:
        nb = needle.encode() if isinstance(needle, str) else needle
        if nb not in combined:
            fail(f"{label}: missing message {needle!r}", combined)
    NEG_COUNT += 1


def check_reject(label, args, code=None, substrings=()):
    global NEG_COUNT
    p = run(args)
    combined = p.stdout + p.stderr
    if p.returncode == 0:
        fail(f"{label}: expected rejection, command succeeded", combined)
    if isinstance(code, str):
        code = code.encode()
    if code is not None and code not in combined:
        fail(f"{label}: missing diagnostic code {code!r}", combined)
    for needle in substrings:
        nb = needle.encode() if isinstance(needle, str) else needle
        if nb not in combined:
            fail(f"{label}: missing message {needle!r}", combined)
    NEG_COUNT += 1


def check_asan_pair(label, binding_path, src_path, expected_stdout,
                    expected_ret=0):
    global ASAN_COUNT
    # Interpreter under LD_PRELOAD libasan (LSan/ASan interception).
    args = [ANLANG, "ffi-run", ABI, binding_path, src_path]
    pr = run(args, env=asan_env())
    expected_run = expected_stdout + f"{expected_ret}\n".encode()
    if pr.returncode != 0 or pr.stdout != expected_run:
        fail(f"{label}: asan ffi-run mismatch", pr.stdout, pr.stderr)
    check_no_sanitizer(f"{label} interpreter", pr.stderr)
    # Native binary under LD_PRELOAD libasan.
    ll = native_run(f"{label}_san_native", binding_path, src_path,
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


def minimal_anl(module="smoke.minimal"):
    return f'''(anl 1 (module {module})
  (fn main (params) (ret i32) (effects)
    (return (const i32 0))))
'''


TESTLIB_BINDING = make_binding("testlib", testlib_binding())
LIBC_BINDING = make_binding("libc", libc_binding())
LIBM_BINDING = make_binding("libm", libm_binding())


def test_binding_parse_layout_and_abi():
    proj, src = write_case("parse_ok", {"main.anl": minimal_anl("smoke.parse")})
    run_ffi_check("binding parse ok", TESTLIB_BINDING, src)

    bad_bindings = [
        ("top-level form",
         '(target-abi 1 (target "x86_64-unknown-linux-gnu") (c-abi sysv-amd64-v1))',
         None, ["expected (anlbind 1 ...)"]),
        ("missing required binding fields",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1))',
         "E_FFI_ABI", ["binding is missing id, target, c-abi, or runtime-name"]),
        ("target mismatch",
         '(anlbind 1 (id example.bad) (target "aarch64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) (functions))',
         "E_FFI_ABI", ["binding target does not match loaded target ABI"]),
        ("c-abi mismatch",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi other-abi-v1) (library (runtime-name "libbad.so")) (functions))',
         "E_FFI_ABI", ["binding target does not match loaded target ABI"]),
        ("layout size mismatch",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct point (field x c-int) (field y c-int) '
         '(layout-check (size 12)))) (functions))',
         "E_FFI_ABI", ["layout-check size mismatch"]),
        ("layout align mismatch",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct point (field x c-int) (field y c-int) '
         '(layout-check (align 8)))) (functions))',
         "E_FFI_ABI", ["layout-check align mismatch"]),
        ("layout offset mismatch",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct point (field x c-int) (field y c-int) '
         '(layout-check (offset y 0)))) (functions))',
         "E_FFI_ABI", ["layout-check field offset mismatch"]),
        ("unknown type name",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct box (field value missing_type))) (functions))',
         "E_FFI_ABI", ["unknown FFI type name"]),
        ("recursive by-value type",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct node (field next node))) (functions))',
         "E_FFI_ABI", ["recursive by-value FFI type"]),
        ("duplicate type name",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type struct a (field x c-int)) '
         '(type struct a (field y c-int))) (functions))',
         "E_FFI_ABI", ["duplicate FFI type name"]),
        ("opaque by-value field",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(types (type opaque handle) (type struct box (field h handle))) '
         '(functions))',
         "E_FFI_ABI", ["field type is incomplete by value"]),
        ("duplicate function symbol",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(functions '
         '(fn a (symbol "dup") (params) (ret c-int) (effects pure) (unwind none)) '
         '(fn b (symbol "dup") (params) (ret c-int) (effects pure) (unwind none))))',
         "E_FFI_ABI", ["duplicate function name or symbol in binding"]),
        ("duplicate global symbol",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) (functions) '
         '(globals '
         '(global a (symbol "dup_g") (type c-int) (mutable true)) '
         '(global b (symbol "dup_g") (type c-int) (mutable true))))',
         "E_FFI_ABI", ["duplicate global name or symbol"]),
        ("function/global symbol collision",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(functions (fn a (symbol "same") (params) (ret c-int) '
         '(effects pure) (unwind none))) '
         '(globals (global g (symbol "same") (type c-int) (mutable true))))',
         "E_FFI_ABI", ["function symbol collides with global symbol"]),
        ("unknown effect",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(functions (fn a (symbol "a") (params) (ret c-int) '
         '(effects bogus) (unwind none))))',
         "E_FFI_EFFECT", ["unknown FFI effect"]),
        ("missing unwind",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(functions (fn a (symbol "a") (params) (ret c-int) '
         '(effects pure))))',
         "E_FFI_ABI", ["fn binding is missing required fields"]),
        ("malformed function params",
         '(anlbind 1 (id example.bad) (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (library (runtime-name "libbad.so")) '
         '(functions (fn a (symbol "a") (params (x)) (ret c-int) '
         '(effects pure) (unwind none))))',
         None, ["malformed binding parameter"]),
    ]
    for name, text, code, needles in bad_bindings:
        bind = make_binding("bad_" + slug(name), text)
        check_reject(f"binding negative {name}",
                     [ANLANG, "ffi-check", ABI, bind, src],
                     code=code.encode() if code else None,
                     substrings=needles)

    bad_abis = [
        ("abi version",
         '(target-abi 2 (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1))',
         None, ["expected (target-abi 1 ...)"]),
        ("abi missing scalars",
         '(target-abi 1 (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (pointer (size 8) (align 8)))',
         "E_FFI_ABI",
         ["target ABI is missing target, c-abi, scalars, or pointer size"]),
        ("abi invalid pointer size",
         '(target-abi 1 (target "x86_64-unknown-linux-gnu") '
         '(c-abi sysv-amd64-v1) (pointer (size 0) (align 8)) '
         '(scalars (c-int (size 4) (align 4))))',
         None, ["invalid pointer size"]),
    ]
    for name, text, code, needles in bad_abis:
        abi_path = CASES / f"bad_abi_{slug(name)}.anlabi"
        abi_path.write_text(text)
        check_reject(f"abi negative {name}",
                     [ANLANG, "ffi-check", abi_path, TESTLIB_BINDING, src],
                     code=code.encode() if code else None,
                     substrings=needles)


def test_effects_and_unsafe():
    # safety unsafe function may call extern without an unsafe wrapper.
    src = '''(anl 1 (module smoke.unsafefn)
  (fn add_unsafe
    (params (a i32) (b i32))
    (ret i32)
    (effects)
    (safety unsafe)
    (return (call.extern example.test add_i32 a b)))
  (fn main (params) (ret i32) (effects io)
    (let v (unsafe (call add_unsafe (const i32 20) (const i32 22))))
    (println v)
    (return (const i32 0))))
'''
    proj, path = write_case("unsafe_fn", {"main.anl": src})
    check_ffi_pair("unsafe function call", TESTLIB_BINDING, path, b"42\n")

    bad_sources = [
        ("call.extern outside unsafe",
         '''(anl 1 (module smoke.badunsafe)
  (fn main (params) (ret i32) (effects)
    (let v (call.extern example.test add_i32 (const i32 1) (const i32 2)))
    (return v)))
''',
         "E_TYPE_INVALID", ["requires an unsafe block"]),
        ("call.extern effect mismatch",
         '''(anl 1 (module smoke.badeffect)
  (fn main (params) (ret i32) (effects)
    (unsafe (call.extern example.test record (const i32 1)))
    (return (const i32 0))))
''',
         "E_FFI_EFFECT", ["foreign call effect"]),
        ("call.extern unknown binding",
         '''(anl 1 (module smoke.badbind)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (call.extern example.none add_i32 (const i32 1) (const i32 2))))
    (return v)))
''',
         "E_TYPE_INVALID", ["unknown FFI binding"]),
        ("call.extern unknown function",
         '''(anl 1 (module smoke.badfn)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (call.extern example.test missing_fn (const i32 1))))
    (return v)))
''',
         "E_TYPE_INVALID", ["unknown FFI function"]),
        ("call.extern argument count mismatch",
         '''(anl 1 (module smoke.badargc)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (call.extern example.test add_i32 (const i32 1))))
    (return v)))
''',
         "E_TYPE_INVALID", ["FFI argument count mismatch"]),
        ("call.extern argument type mismatch",
         '''(anl 1 (module smoke.badargty)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (call.extern example.test add_i32 (const bool true) (const i32 1))))
    (return v)))
''',
         "E_TYPE_MISMATCH", ["operand type does not match"]),
        ("FFI pointer argument requires raw pointer",
         '''(anl 1 (module smoke.badptrarg)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (call.extern example.test cstr_len (const i32 1))))
    (return v)))
''',
         "E_TYPE_MISMATCH", ["FFI pointer argument requires a raw pointer"]),
        ("extern.global.get outside unsafe",
         '''(anl 1 (module smoke.badg1)
  (fn main (params) (ret i32) (effects io)
    (let v (extern.global.get example.test global_i32))
    (return (const i32 0))))
''',
         "E_TYPE_INVALID", ["requires an unsafe block"]),
        ("extern.global effect mismatch",
         '''(anl 1 (module smoke.badg2)
  (fn main (params) (ret i32) (effects)
    (let v (unsafe (extern.global.get example.test global_i32)))
    (return v)))
''',
         "E_FFI_EFFECT", ["foreign call effect"]),
        ("immutable global write",
         '''(anl 1 (module smoke.badg3)
  (fn main (params) (ret i32) (effects io)
    (unsafe (extern.global.set example.test global_const (const i32 1)))
    (return (const i32 0))))
''',
         "E_TYPE_INVALID", ["cannot write an immutable FFI global"]),
        ("callback signature mismatch",
         '''(anl 1 (module smoke.badcb)
  (fn wrong (params (a i32)) (ret i32) (effects) (export c)
    (return a))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr wrong)))
    (let v (unsafe (call.extern example.test apply_cb f (const i32 1) (const i32 2))))
    (println v)
    (return (const i32 0))))
''',
         "E_TYPE_MISMATCH", ["callback signature does not match binding"]),
        ("safe export with raw pointer",
         '''(anl 1 (module smoke.badexport)
  (fn bad (params (p (rawptr u8))) (ret i32) (effects) (export c)
    (return (const i32 0)))
  (fn main (params) (ret i32) (effects) (return (const i32 0))))
''',
         "E_TYPE_INVALID", ["raw pointer types are not allowed in a safe function signature"]),
    ]
    for name, source, code, needles in bad_sources:
        proj, path = write_case("neg_" + slug(name), {"main.anl": source})
        check_reject(f"negative {name}",
                     [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path],
                     code=code.encode(), substrings=needles)

    # lib.open requires io + alloc effects.
    effects_src = '''(anl 1 (module smoke.libopen_effects)
  (fn main (params) (ret i32) (effects io)
    (let h (unsafe (lib.open "%s")))
    (unsafe (lib.close h))
    (return (const i32 0))))
''' % sexpr_str(str(TESTLIB.resolve()))
    proj, path = write_case("neg_libopen_effect", {"main.anl": effects_src})
    check_reject("lib.open missing alloc effect",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path],
                 code=b"E_EFFECT_MISMATCH", substrings=["operation effect is not allowed"])


def test_libc_end_to_end():
    src = '''(anl 1 (module smoke.libc)
  (fn main (params) (ret i32) (effects io)
    (let a (unsafe (call.extern example.libc abs (const i32 -17))))
    (println a)
    (let b (unsafe (call.extern example.libc labs (const i64 -1234567890123))))
    (println b)
    (let p (unsafe (call.extern example.libc strerror (const i32 0))))
    (let is_null (unsafe (ptr.is_null p)))
    (println is_null)
    (let n (unsafe (call.extern example.libc strlen p)))
    (println n)
    (return (const i32 0))))
'''
    proj, path = write_case("libc", {"main.anl": src})
    expected = b"17\n1234567890123\nfalse\n7\n"
    check_ffi_pair("libc abs/labs/strerror/strlen", LIBC_BINDING, path, expected,
                   check_ir=['@"abs"', '@"strlen"', '@"labs"'])
    # Emit to stdout (no out path) also works.
    em = run([ANLANG, "ffi-emit-llvm", ABI, LIBC_BINDING, path])
    if em.returncode != 0 or b"define " not in em.stdout:
        fail("ffi-emit-llvm stdout mode failed", em.stdout, em.stderr)

    bad_type = '''(anl 1 (module smoke.libcbad)
  (fn main (params) (ret i32) (effects io)
    (let a (unsafe (call.extern example.libc abs (const bool true))))
    (return a)))
'''
    proj, path = write_case("libc_bad_type", {"main.anl": bad_type})
    check_reject("libc wrong argument type",
                 [ANLANG, "ffi-check", ABI, LIBC_BINDING, path],
                 code=b"E_TYPE_MISMATCH", substrings=["operand type does not match"])


def test_libm_end_to_end():
    src = '''(anl 1 (module smoke.libm)
  (fn main (params) (ret i32) (effects io)
    (let a (unsafe (call.extern example.libm sqrt (const f64 2.25))))
    (println a)
    (let b (unsafe (call.extern example.libm fabs (const f64 -2.5))))
    (println b)
    (let c (unsafe (call.extern example.libm fma (const f64 1.5) (const f64 2.0) (const f64 0.25))))
    (println c)
    (let d (unsafe (call.extern example.libm sqrtf (const f32 2.25))))
    (println d)
    (return (const i32 0))))
'''
    proj, path = write_case("libm", {"main.anl": src})
    expected = b"1.5\n2.5\n3.25\n1.5\n"
    check_ffi_pair("libm sqrt/fabs/fma/sqrtf", LIBM_BINDING, path, expected,
                   check_ir=['@"sqrt"(double)', '@"sqrtf"(float)',
                             '@"fma"(double, double, double)'])

    bad = '''(anl 1 (module smoke.libmbad)
  (fn main (params) (ret i32) (effects io)
    (let a (unsafe (call.extern example.libm sqrt (const i32 9))))
    (return (const i32 0))))
'''
    retfloat = '''(anl 1 (module smoke.libmret)
  (fn main (params) (ret f64) (effects)
    (return (unsafe (call.extern example.libm sqrt (const f64 6.25))))))
'''
    proj, path = write_case("libm_retfloat", {"main.anl": retfloat})
    run_ffi_check("ffi-run float return check", LIBM_BINDING, path)
    fr = run([ANLANG, "ffi-run", ABI, LIBM_BINDING, path])
    if fr.returncode != 0 or fr.stdout != b"2.5\n" or fr.stderr:
        fail("ffi-run float return mismatch", fr.stdout, fr.stderr)
    global CHECK_COUNT
    CHECK_COUNT += 1

    proj, path = write_case("libm_bad_type", {"main.anl": bad})
    check_reject("libm wrong argument type",
                 [ANLANG, "ffi-check", ABI, LIBM_BINDING, path],
                 code=b"E_TYPE_MISMATCH", substrings=["operand type does not match"])


def test_testlib_values_aggregates_globals():
    src = '''(anl 1 (module smoke.values)
  (fn add_unsafe
    (params (a i32) (b i32))
    (ret i32)
    (effects)
    (safety unsafe)
    (return (call.extern example.test add_i32 a b)))
  (fn main (params) (ret i32) (effects io)
    (let a (unsafe (call.extern example.test add_i32 (const i32 20) (const i32 22))))
    (println a)
    (let h (unsafe (call add_unsafe (const i32 1) (const i32 2))))
    (println h)
    (let i (unsafe (call.extern example.test add_i64 (const i64 9000000000) (const i64 123))))
    (println i)
    (let s (unsafe (call.extern example.test scale (const f64 2.5) (const f64 2.0))))
    (println s)
    (let d (unsafe (call.extern example.test dfromi (const i32 7))))
    (println d)
    (let m (unsafe (call.extern example.test sum3_d (const i32 1) (const f64 0.5) (const i32 2))))
    (println m)
    (let ff (unsafe (call.extern example.test ffromi (const i32 5))))
    (println ff)
    (let fs (unsafe (call.extern example.test fscale (const f32 1.5) (const f32 2.5))))
    (println fs)
    (let e1 (unsafe (call.extern example.test is_even (const i32 4))))
    (let e2 (unsafe (call.extern example.test is_even (const i32 5))))
    (println e1)
    (println e2)
    (let b1 (unsafe (call.extern example.test bool_arg (const bool true))))
    (let b2 (unsafe (call.extern example.test bool_arg (const bool false))))
    (println b1)
    (println b2)
    (let p1 (unsafe (call.extern example.test make_point (const i32 3) (const i32 4))))
    (let px (ffi.get p1 x))
    (println px)
    (let p2 (unsafe (call.extern example.test make_point (const i32 3) (const i32 4))))
    (let py (ffi.get p2 y))
    (println py)
    (let q1 (unsafe (call.extern example.test make_pair64 (const i64 9000000000) (const i64 123456789))))
    (let qa (ffi.get q1 a))
    (println qa)
    (let q2 (unsafe (call.extern example.test make_pair64 (const i64 9000000000) (const i64 123456789))))
    (let qb (ffi.get q2 b))
    (println qb)
    (let dp1 (unsafe (call.extern example.test make_dpair (const i32 3) (const i32 10))))
    (let dx (ffi.get dp1 x))
    (println dx)
    (let dp2 (unsafe (call.extern example.test make_dpair (const i32 3) (const i32 10))))
    (let dy (ffi.get dp2 y))
    (println dy)
    (let mx1 (unsafe (call.extern example.test make_mixed (const i32 3) (const i32 4))))
    (let mx_a (ffi.get mx1 a))
    (println mx_a)
    (let mx2 (unsafe (call.extern example.test make_mixed (const i32 3) (const i32 4))))
    (let mx_b (ffi.get mx2 b))
    (println mx_b)
    (let m21 (unsafe (call.extern example.test make_mixed2 (const i32 3) (const i32 4))))
    (let m2_x (ffi.get m21 x))
    (println m2_x)
    (let m22 (unsafe (call.extern example.test make_mixed2 (const i32 3) (const i32 4))))
    (let m2_a (ffi.get m22 a))
    (println m2_a)
    (let sd (unsafe (call.extern example.test make_single_d (const i32 4))))
    (let sdx (ffi.get sd x))
    (println sdx)
    (let g0 (unsafe (extern.global.get example.test global_i32)))
    (println g0)
    (unsafe (extern.global.set example.test global_i32 (const i32 99)))
    (let g1 (unsafe (extern.global.get example.test global_i32)))
    (println g1)
    (let gc (unsafe (extern.global.get example.test global_const)))
    (println gc)
    (let gi (unsafe (extern.global.get example.test global_i64)))
    (println gi)
    (let gf (unsafe (extern.global.get example.test global_f64)))
    (println gf)
    (unsafe (extern.global.set example.test global_f64 (const f64 1.25)))
    (let gf2 (unsafe (extern.global.get example.test global_f64)))
    (println gf2)
    (let gb (unsafe (extern.global.get example.test global_bool)))
    (println gb)
    (unsafe (extern.global.set example.test global_bool (const bool false)))
    (let gb2 (unsafe (extern.global.get example.test global_bool)))
    (println gb2)
    (let gs (unsafe (extern.global.get example.test global_cstr)))
    (let gsl (unsafe (call.extern example.test cstr_len gs)))
    (println gsl)
    (let gp1 (unsafe (extern.global.get example.test global_point)))
    (let gpx (ffi.get gp1 x))
    (println gpx)
    (let gp2 (unsafe (extern.global.get example.test global_point)))
    (let gpy (ffi.get gp2 y))
    (println gpy)
    (unsafe (extern.global.set example.test global_point
      (ffi.make example.test point (field x (const i32 9)) (field y (const i32 10)))))
    (let gp3 (unsafe (extern.global.get example.test global_point)))
    (let gpx2 (ffi.get gp3 x))
    (println gpx2)
    (return (const i32 0))))
'''
    proj, path = write_case("values", {"main.anl": src})
    lines = [
        "42", "3", "9000000123", "5", "7.5", "3.5", "2.5", "3.75",
        "true", "false", "7", "3",
        "3", "4", "9000000000", "123456789",
        "1.5", "2.5", "30000000004", "4.5", "3.25", "4000007", "4.5",
        "11", "99", "77", "1234567890123", "2.5", "1.25", "true", "false",
        "5", "5", "6", "9",
    ]
    expected = ("\n".join(lines) + "\n").encode()
    check_ffi_pair("testlib values/aggregates/globals", TESTLIB_BINDING, path,
                   expected)
    check_asan_pair("testlib values/aggregates/globals asan",
                    TESTLIB_BINDING, path, expected)


def test_callbacks():
    src = '''(anl 1 (module smoke.callbacks)
  (fn cb_add (params (a i32) (b i32)) (ret i32) (effects) (export c)
    (return (add a b)))
  (fn cb_add3 (params (a i32) (b i32) (c i32)) (ret i32) (effects) (export c)
    (return (add (add a b) c)))
  (fn cb_double (params (x f64)) (ret f64) (effects) (export c)
    (return (fmul x (const f64 3.0))))
  (fn cb_void (params (x i32)) (ret unit) (effects io) (safety unsafe) (export c)
    (call.extern example.test record x))
  (fn cb_strlen (params (p (rawptr u8))) (ret i32) (effects) (safety unsafe) (export c)
    (let n (call.extern example.test cstr_len p))
    (return (cast wrap i32 n)))
  (fn cb_bool (params (b bool)) (ret bool) (effects) (export c)
    (return (not b)))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb_add)))
    (let r1 (unsafe (call.extern example.test apply_cb f1 (const i32 4) (const i32 6))))
    (println r1)
    (let f2 (unsafe (export.fnptr cb_add3)))
    (let r2 (unsafe (call.extern example.test apply_cb3 f2 (const i32 1) (const i32 2) (const i32 3))))
    (println r2)
    (let f3 (unsafe (export.fnptr cb_double)))
    (let r3 (unsafe (call.extern example.test apply_cb_double f3 (const f64 2.5))))
    (println r3)
    (let f4 (unsafe (export.fnptr cb_void)))
    (unsafe (call.extern example.test call_cb_void f4 (const i32 42)))
    (let last (unsafe (extern.global.get example.test cb_last)))
    (println last)
    (let p (unsafe (call.extern example.test greeting)))
    (let f5 (unsafe (export.fnptr cb_strlen)))
    (let sl (unsafe (call.extern example.test apply_cb_strlen f5 p)))
    (println sl)
    (let p2 (unsafe (call.extern example.test greeting)))
    (let lc (unsafe (call.extern example.test cstr_len p2)))
    (println lc)
    (let og (unsafe (extern.global.get example.test global_cstr)))
    (let lc2 (unsafe (call.extern example.test cstr_len og)))
    (println lc2)
    (let f6 (unsafe (export.fnptr cb_bool)))
    (let rb (unsafe (call.extern example.test apply_cb_bool f6 (const bool true))))
    (println rb)
    (let rb2 (unsafe (call.extern example.test apply_cb_bool f6 (const bool false))))
    (println rb2)
    (return (const i32 0))))
'''
    proj, path = write_case("callbacks", {"main.anl": src})
    expected = b"10\n6\n7.5\n42\n5\n5\n5\nfalse\ntrue\n"
    check_ffi_pair("callbacks int/double/void/pointer/bool", TESTLIB_BINDING,
                   path, expected)
    check_asan_pair("callbacks asan", TESTLIB_BINDING, path, expected)


def test_lib_open_and_anldep_policy():
    runtime = sexpr_str(str(TESTLIB.resolve()))
    src = '''(anl 1 (module smoke.libopen)
  (fn main (params) (ret i32) (effects io alloc)
    (let h (unsafe (lib.open "%s")))
    (let f (unsafe (lib.symbol h example.test add_i32)))
    (let r (unsafe (call.fnptr f (const i32 20) (const i32 22))))
    (unsafe (lib.close h))
    (println r)
    (return (const i32 0))))
''' % runtime
    proj, path = write_case("libopen", {"main.anl": src})
    allow = proj / "allow.anldep"
    allow.write_text(f'''(anldep 1 (package smoke.app)
  (target "x86_64-unknown-linux-gnu")
  (ffi (allow-library "{runtime}")))
''')
    deny = proj / "deny.anldep"
    deny.write_text('''(anldep 1 (package smoke.app)
  (target "x86_64-unknown-linux-gnu")
  (ffi (allow-library "libother.so")))
''')
    empty = proj / "empty.anldep"
    empty.write_text('''(anldep 1 (package smoke.app)
  (target "x86_64-unknown-linux-gnu")
  (ffi))
''')
    bad_target = proj / "badtarget.anldep"
    bad_target.write_text(f'''(anldep 1 (package smoke.app)
  (target "aarch64-unknown-linux-gnu")
  (ffi (allow-library "{runtime}")))
''')
    missing_target = proj / "missing_target.anldep"
    missing_target.write_text('''(anldep 1 (package smoke.app)
  (ffi (allow-library "libc.so.6")))
''')
    bad_field = proj / "bad_field.anldep"
    bad_field.write_text(f'''(anldep 1 (package smoke.app)
  (target "x86_64-unknown-linux-gnu")
  (bogus true)
  (ffi (allow-library "{runtime}")))
''')
    bad_entry = proj / "bad_entry.anldep"
    bad_entry.write_text('''(anldep 1 (package smoke.app)
  (target "x86_64-unknown-linux-gnu")
  (ffi (allow-library 123)))
''')

    check_ffi_pair("lib.open/lib.symbol/call.fnptr/lib.close", TESTLIB_BINDING,
                   path, b"42\n", anldep=allow)
    check_reject("anldep disallowed library",
                 [ANLANG, "ffi-run", ABI, TESTLIB_BINDING, path, deny],
                 code=b"E_FFI_ABI", substrings=["not allowed by project manifest"])
    check_reject("anldep empty allow-list",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path, empty],
                 code=b"E_FFI_ABI", substrings=["not allowed by project manifest"])
    check_reject("anldep target mismatch",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path, bad_target],
                 code=b"E_FFI_ABI", substrings=["anldep target does not match"])
    check_reject("anldep missing target",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path, missing_target],
                 code=b"E_FFI_ABI", substrings=["anldep is missing target"])
    check_reject("anldep unknown field",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path, bad_field],
                 code=b"E_FFI_ABI", substrings=["unknown anldep field"])
    check_reject("anldep malformed allow entry",
                 [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path, bad_entry],
                 code=b"E_FFI_ABI", substrings=["allow-library"])


def test_interpreter_boundaries():
    # Aggregate arguments are accepted by checker/native but explicitly
    # rejected by the reference interpreter.
    agg_arg = '''(anl 1 (module smoke.aggarg)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.test point_sum
      (ffi.make example.test point (field x (const i32 3)) (field y (const i32 4))))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_agg_arg", {"main.anl": agg_arg})
    run_ffi_check("aggregate arg checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("aggregate arg interpreter rejected", TESTLIB_BINDING,
                         path, ["by-value FFI aggregate arguments"])
    native_run("aggregate arg native", TESTLIB_BINDING, path, b"7\n")

    large = '''(anl 1 (module smoke.large)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.test make_large (const i32 4))))
    (let a (ffi.get r a))
    (println a)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_large", {"main.anl": large})
    run_ffi_check("large aggregate checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("large aggregate interpreter rejected", TESTLIB_BINDING,
                         path, ["up to 16 bytes with scalar fields"])
    native_run("large aggregate native", TESTLIB_BINDING, path, b"4\n")

    float_agg = '''(anl 1 (module smoke.floatagg)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.test make_dpair_d
      (const f64 1.5) (const f64 2.5))))
    (let x (ffi.get r x))
    (println x)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_float_agg", {"main.anl": float_agg})
    run_ffi_check("float arg aggregate return checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("float arg aggregate return rejected", TESTLIB_BINDING,
                         path, ["floating-point arguments with FFI aggregate returns"])
    native_run("float arg aggregate return native", TESTLIB_BINDING, path, b"1.5\n")

    seven = '''(anl 1 (module smoke.seven)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.test sum7_i
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6) (const i32 7))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_seven", {"main.anl": seven})
    run_ffi_check("seven arg checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("seven arg interpreter rejected", TESTLIB_BINDING,
                         path, ["at most 6 FFI arguments"])
    native_run("seven arg native", TESTLIB_BINDING, path, b"28\n")

    four_floats = '''(anl 1 (module smoke.fourfloats)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.test sum4_d
      (const f64 1.25) (const f64 2.25) (const f64 3.0) (const f64 4.0))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_four_floats", {"main.anl": four_floats})
    run_ffi_check("four float args checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("four float args interpreter rejected", TESTLIB_BINDING,
                         path, ["at most 3 arguments when floating-point"])
    native_run("four float args native", TESTLIB_BINDING, path, b"10.5\n")

    two_cbs = '''(anl 1 (module smoke.twocbs)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let r (unsafe (call.extern example.test apply_two_cb f1 f2 (const i32 10))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_two_cbs", {"main.anl": two_cbs})
    run_ffi_check("two callbacks checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("two callbacks interpreter rejected", TESTLIB_BINDING,
                         path, ["one callback argument per FFI call"])
    native_run("two callbacks native", TESTLIB_BINDING, path, b"23\n")

    cb4d = '''(anl 1 (module smoke.cb4d)
  (fn cb4 (params (a f64) (b f64) (c f64) (d f64)) (ret f64) (effects) (export c)
    (return (fadd (fadd a b) (fadd c d))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb4)))
    (let r (unsafe (call.extern example.test apply_cb4d f
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0))))
    (println r)
    (return (const i32 0))))
'''
    proj, path = write_case("bound_cb4d", {"main.anl": cb4d})
    run_ffi_check("callback 4 doubles checker ok", TESTLIB_BINDING, path)
    check_ffi_run_reject("callback 4 doubles interpreter rejected",
                         TESTLIB_BINDING, path,
                         ["unsupported callback signature in reference interpreter"])
    native_run("callback 4 doubles native", TESTLIB_BINDING, path, b"10\n")


def test_core_validator_negatives():
    proj, _ = write_case("core_neg", {"dummy.txt": "x"})
    runtime = sexpr_str(str(TESTLIB.resolve()))

    cases = [
        ("core call outside unsafe",
         '''(anlir 1 (module smoke.coreunsafe)
  (functions (fn f (params (a i32) (b i32)) (ret i32) (effects)
    (blocks (block @entry (let %0 (copy $a)) (let %1 (copy $b))
      (let %2 (call.extern example.test add_i32 %0 %1)) (return %2))))))
''',
         "E_EXTERN_UNSAFE", ["unsafe block or function"]),
        ("core effect mismatch",
         '''(anlir 1 (module smoke.coreeffect)
  (functions (fn f (params (v i32)) (ret unit) (effects)
    (blocks (block @entry (let %0 (copy $v))
      (unsafe (call.extern example.test record %0)) (return))))))
''',
         "E_FFI_EFFECT", ["foreign call effect"]),
        ("core close with live fnptr",
         f'''(anlir 1 (module smoke.coreclose)
  (functions (fn f (params (a i32) (b i32)) (ret i32) (effects alloc io)
    (blocks (block @entry (let %0 (copy $a)) (let %1 (copy $b))
      (let %2 (unsafe (lib.open d0 "{runtime}")))
      (let %3 (unsafe (lib.symbol d0 %2 example.test add_i32)))
      (unsafe (lib.close %2))
      (let %4 (unsafe (call.fnptr %3 %0 %1))) (return %4))))))
''',
         "E_LIBRARY_CLOSE_LIVE", ["function pointer is still live"]),
        ("core library handle not closed",
         f'''(anlir 1 (module smoke.coreunclosed)
  (functions (fn f (params) (ret unit) (effects alloc io)
    (blocks (block @entry
      (let %0 (unsafe (lib.open d0 "{runtime}"))) (return))))))
''',
         "E_UNCONSUMED_VALUE", ["not closed"]),
        ("core lib.symbol library mismatch",
         '''(anlir 1 (module smoke.coremismatch)
  (functions (fn f (params (a i32) (b i32)) (ret i32) (effects alloc io)
    (blocks (block @entry (let %0 (copy $a)) (let %1 (copy $b))
      (let %2 (unsafe (lib.open d0 "libm.so.6")))
      (let %3 (unsafe (lib.symbol d0 %2 example.test add_i32)))
      (let %4 (unsafe (call.fnptr %3 %0 %1)))
      (unsafe (lib.close %2)) (return %4))))))
''',
         "E_FFI_ABI", ["library does not match binding runtime name"]),
        ("core write immutable global",
         '''(anlir 1 (module smoke.coreimm)
  (functions (fn f (params (x i32)) (ret unit) (effects io)
    (blocks (block @entry (let %0 (copy $x))
      (unsafe (extern.global.set example.test global_const %0)) (return))))))
''',
         "E_TYPE_INVALID", ["cannot write an immutable FFI global"]),
        ("core global outside unsafe",
         '''(anlir 1 (module smoke.coregunsafe)
  (functions (fn f (params) (ret i32) (effects io)
    (blocks (block @entry
      (let %0 (extern.global.get example.test global_i32)) (return %0))))))
''',
         "E_EXTERN_UNSAFE", ["unsafe block or function"]),
        ("core exported C ref parameter",
         '''(anlir 1 (module smoke.coreexport)
  (functions (fn bad (params (v (ref frame u32))) (ret unit) (effects) (export c)
    (blocks (block @entry (return))))))
''',
         "E_TYPE_INVALID", ["ABI-incompatible parameter type"]),
    ]
    idx = 0
    for name, text, code, needles in cases:
        idx += 1
        path = proj / f"case{idx}.anlir"
        path.write_text(text)
        check_reject(f"core negative {name}",
                     [ANLANG, "ffi-check", ABI, TESTLIB_BINDING, path],
                     code=code.encode(), substrings=needles)


def test_docs_sync():
    ai = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    if "make ffi-test" not in ai:
        fail("docs/AI_TOOLING.md missing make ffi-test entry")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make ffi-test" not in ci:
        fail("CI workflow missing make ffi-test step")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if '"ffi-test"' not in sync and "'ffi-test'" not in sync:
        fail("scripts/check_sync.py missing ffi-test target expectation")
    cffi = (ROOT / "docs" / "C_FFI.md").read_text(encoding="utf-8")
    for needle in ("make ffi-test", "tests/ffi_smoke.py", "参考解释器"):
        if needle not in cffi:
            fail(f"docs/C_FFI.md missing {needle!r}")
    stdlib = (ROOT / "docs" / "STDLIB.md").read_bytes()
    sub_stdlib = (ROOT / "anlang" / "docs" / "STDLIB.md").read_bytes()
    if stdlib != sub_stdlib:
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    dev_skill = (ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md").read_text(
        encoding="utf-8")
    if "make ffi-test" not in dev_skill:
        fail(".claude/skills/anlang-dev/SKILL.md missing make ffi-test")


def main():
    if shutil.which("clang") is None:
        fail("clang missing; cannot run FFI native parity checks")
    if LIBASAN is None:
        print("note: libasan not found; ASan/LSan LD_PRELOAD checks will note skip")
    test_binding_parse_layout_and_abi()
    test_effects_and_unsafe()
    test_libc_end_to_end()
    test_libm_end_to_end()
    test_testlib_values_aggregates_globals()
    test_callbacks()
    test_lib_open_and_anldep_policy()
    test_interpreter_boundaries()
    test_core_validator_negatives()
    test_docs_sync()
    shutil.rmtree(CASES, ignore_errors=True)
    print(f"ffi smoke ok: {CHECK_COUNT} checks, {PAIR_COUNT} dual-backend pairs, "
          f"{NEG_COUNT} negative/boundary cases, {ASAN_COUNT} ASan/LSan runs")


if __name__ == "__main__":
    main()
