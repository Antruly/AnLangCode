#!/usr/bin/env python3
"""Reference interpreter / LLVM native FFI variadic callback gate.

Covers exported C function pointers passed after `...` in variadic FFI calls
per x86-64 System V: callback arguments occupy GP/stack slots, each receives
an independent trampoline slot, default argument promotions still apply to
mixed scalar varargs, and `%al` counts only the SSE registers actually used
even when a callback argument is present.  Positive programs are compared
line-for-line between `ffi-run` and a clang-compiled native executable
produced from `ffi-emit-llvm`; emitted LLVM IR asserts explicit variadic
function types with function pointer arguments; negative cases cover
unsupported callback signatures, non-callback invalid variadic types, the
16-callback limit and non-exported C functions; ASan/LSan runs cover both
backends.
"""
import hashlib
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
CASES = Path(tempfile.mkdtemp(prefix="anl-ffi-variadic-cb-smoke-"))

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not TESTLIB.exists():
    raise SystemExit(f"{TESTLIB} missing; run make variadic-callbacks-test")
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


MAIN_BINDING_TEXT = f'''(anlbind 1 (id example.vcb)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (types
    (type struct point (field x c-int) (field y c-int)
      (layout-check (size 8) (align 4) (offset x 0) (offset y 4))))
  (functions
    (fn apply_cb (symbol "anl_test_variadic_apply_cb")
      (params (n c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn two_cb (symbol "anl_test_variadic_two_cb")
      (params (x c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn cb_double (symbol "anl_test_variadic_cb_double")
      (params (n c-int)) (ret c-double) (effects pure) (unwind none)
      (variadic true))
    (fn cb_stack (symbol "anl_test_variadic_cb_stack")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int))
      (ret c-int) (effects pure) (unwind none) (variadic true))
    (fn mixed_cb (symbol "anl_test_variadic_mixed_cb")
      (params (n c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn cb_after_d (symbol "anl_test_variadic_cb_after_d")
      (params (n c-int)) (ret c-int) (effects pure) (unwind none)
      (variadic true))
    (fn cb_void (symbol "anl_test_variadic_cb_void")
      (params (n c-int)) (ret c-void) (effects io) (unwind none)
      (variadic true))
    (fn record (symbol "anl_test_record")
      (params (v c-int)) (ret c-void) (effects io) (unwind none))
    (fn apply_fixed (symbol "anl_test_apply_cb")
      (params (cb (fnptr (params c-int c-int) (ret c-int)))
        (a c-int) (b c-int))
      (ret c-int) (effects pure) (unwind none)))
  (globals
    (global cb_last (symbol "anl_test_cb_last") (type c-int) (mutable true))))
'''

MAIN_BINDING = CASES / "vcb.anlbind"
MAIN_BINDING.write_text(MAIN_BINDING_TEXT)


def make_binding(name, fn_text, types_text=""):
    path = CASES / f"{name}.anlbind"
    path.write_text(f'''(anlbind 1 (id example.vcbneg)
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
                fail(f"{label}: LLVM IR missing {needle!r}", text[:1600])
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
    ll = native_run(label, binding_path, src_path, expected_stdout,
                    expected_ret, check_ir=check_ir)
    PAIR_COUNT += 1
    return ll


def check_reject(label, args, code, substrings=()):
    global NEG_COUNT
    p = run(args)
    combined = p.stdout + p.stderr
    if p.returncode == 0:
        fail(f"{label}: expected rejection, command succeeded", combined)
    cb = code.encode() if isinstance(code, str) else code
    if cb not in combined:
        fail(f"{label}: missing diagnostic code {code!r}", combined)
    for needle in substrings:
        nb = needle.encode() if isinstance(needle, str) else needle
        if nb not in combined:
            fail(f"{label}: missing message {needle!r}", combined)
    NEG_COUNT += 1
    return p


def check_ffi_run_reject(label, binding_path, src_path, substrings,
                         code="E_UNSUPPORTED"):
    p = check_reject(label, [ANLANG, "ffi-run", ABI, binding_path, src_path],
                     code, substrings)
    combined = p.stdout + p.stderr
    if b"reference interpreter " not in combined:
        fail(f"{label}: message does not start with reference interpreter",
             combined)
    if p.returncode != 1 or p.stdout:
        fail(f"{label}: expected diagnostic exit 1 without stdout",
             f"rc={p.returncode}", p.stdout, p.stderr)
    return p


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
    return '''(anl 1 (module smoke.vcbpos)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn cbd (params (x f64)) (ret f64) (effects) (export c)
    (return (fmul x (const f64 2.0))))
  (fn cb_record (params (x i32)) (ret unit) (effects io) (safety unsafe) (export c)
    (call.extern example.vcb record x))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let fd (unsafe (export.fnptr cbd)))
    (let fv (unsafe (export.fnptr cb_record)))
    (println (unsafe (call.extern example.vcb apply_cb
      (const i32 2) f1 (const i32 10) (const i32 20))))
    (println (unsafe (call.extern example.vcb apply_cb
      (const i32 1) f2 (const i32 5))))
    (println (unsafe (call.extern example.vcb two_cb
      (const i32 10) f1 f2)))
    (println (unsafe (call.extern example.vcb two_cb
      (const i32 10) f2 f1)))
    (println (unsafe (call.extern example.vcb two_cb
      (const i32 10) f1 f1)))
    (println (unsafe (call.extern example.vcb cb_double
      (const i32 2) fd (const f32 1.5) (const f64 2.25))))
    (println (unsafe (call.extern example.vcb cb_double
      (const i32 2) fd (const f32 0.5) (const f32 1.25))))
    (println (unsafe (call.extern example.vcb cb_double (const i32 8) fd
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0) (const f64 8.0))))
    (println (unsafe (call.extern example.vcb cb_double (const i32 9) fd
      (const f64 1.0) (const f64 2.0) (const f64 3.0) (const f64 4.0)
      (const f64 5.0) (const f64 6.0) (const f64 7.0) (const f64 8.0)
      (const f64 9.0))))
    (println (unsafe (call.extern example.vcb cb_stack
      (const i32 1) (const i32 2) (const i32 3) (const i32 4)
      (const i32 5) (const i32 6) f1 (const i32 10))))
    (println (unsafe (call.extern example.vcb mixed_cb
      (const i32 1) f1 fd (const i32 4) (const f32 1.5))))
    (println (unsafe (call.extern example.vcb cb_after_d
      (const i32 1) (const f64 2.5) f1 (const i32 9))))
    (unsafe (call.extern example.vcb cb_void
      (const i32 2) fv (const i32 42) (const i32 99)))
    (println (unsafe (extern.global.get example.vcb cb_last)))
    (return (const i32 0))))
'''


def positive_expected():
    lines = [
        "32",   # single variadic callback, two C-side invocations
        "7",    # second callback function
        "122",  # two variadic callbacks ordered cb1, cb2
        "131",  # two variadic callbacks reversed cb2, cb1
        "121",  # same callback passed twice gets distinct slots
        "7.5",  # f32 promoted to double alongside callback
        "3.5",  # two f32 promotions alongside double callback
        "72",   # 8 SSE varargs + callback, AL=8
        "90",   # 9th SSE vararg stacks, AL remains 8 with callback
        "32",   # callback spilled to stack after six fixed ints
        "530",  # mixed int + double callbacks and promoted float arg
        "35",   # double vararg before callback in argument order
        "99",   # void callback variadic path records last argument
    ]
    return ("\n".join(lines) + "\n").encode()


def test_positive_dual_backend():
    proj, path = write_case("positive", {"main.anl": positive_program()})
    expected = positive_expected()
    needles = [
        'declare i32 @"anl_test_variadic_apply_cb"(i32, ...)',
        'declare double @"anl_test_variadic_cb_double"(i32, ...)',
        'call i32 (i32, ...) @"anl_test_variadic_apply_cb"(i32 2, ptr @cb1',
        'ptr @cb1',
        'ptr @cb2',
        'ptr @cbd',
        'call i32 (i32, ...) @"anl_test_variadic_two_cb"(i32 10, ptr @cb1, ptr @cb2)',
        'call double (i32, ...) @"anl_test_variadic_cb_double"(i32 2, ptr @cbd',
        'call i32 (i32, i32, i32, i32, i32, i32, ...) '
        '@"anl_test_variadic_cb_stack"(i32 1, i32 2, i32 3, i32 4, i32 5, '
        'i32 6, ptr @cb1, i32 10)',
        'call void (i32, ...) @"anl_test_variadic_cb_void"(i32 2, ptr @cb_record',
    ]
    check_ffi_pair("variadic callback positive parity", MAIN_BINDING, path,
                   expected, check_ir=needles)
    check_asan_pair("variadic callback positive asan", MAIN_BINDING, path,
                    expected)

    # Two emit-llvm runs for the variadic callback program are byte-identical.
    ll1 = CASES / "vcb_det1.ll"
    ll2 = CASES / "vcb_det2.ll"
    for out in (ll1, ll2):
        em = run([ANLANG, "ffi-emit-llvm", ABI, MAIN_BINDING, path, out])
        if em.returncode != 0 or em.stderr:
            fail("variadic callback emit-llvm determinism failed",
                 em.stdout, em.stderr)
    if hashlib.sha256(ll1.read_bytes()).digest() != hashlib.sha256(ll2.read_bytes()).digest():
        fail("variadic callback emit-llvm not deterministic")


def dynamic_source():
    runtime = sexpr_str(str(TESTLIB.resolve()))
    return f'''(anl 1 (module smoke.vcbdyn)
  (fn cb (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 3))))
  (fn main (params) (ret i32) (effects io alloc)
    (let f (unsafe (export.fnptr cb)))
    (let h (unsafe (lib.open "{runtime}")))
    (let sym (unsafe (lib.symbol h example.vcb apply_cb)))
    (let r (unsafe (call.fnptr sym (const i32 2) f (const i32 4) (const i32 6))))
    (unsafe (lib.close h))
    (println r)
    (return (const i32 0))))
'''


def test_dynamic_fnptr_path():
    proj, path = write_case("dynamic", {"main.anl": dynamic_source()})
    check_ffi_pair("variadic callback call.fnptr parity", MAIN_BINDING, path,
                   b"16\n",
                   check_ir=['call i32 (i32, ...) %'])


def test_negative_cases():
    # Unsupported callback signature (aggregate param/return) in variadic
    # position: checker accepts, interpreter rejects before touching target.
    poison_binding = make_binding(
        "poison",
        '(fn forbidden_var (symbol "anl_test_abort_aggregate") '
        "(params (n c-int)) (ret c-int) (effects pure) (unwind none) "
        "(variadic true)) "
        '(fn apply_fixed (symbol "anl_test_apply_cb") '
        "(params (cb (fnptr (params c-int c-int) (ret c-int))) "
        "(a c-int) (b c-int)) (ret c-int) (effects pure) (unwind none))",
        "(type struct point (field x c-int) (field y c-int) "
        "(layout-check (size 8) (align 4) (offset x 0) (offset y 4)))")
    _, path = write_case("neg_variadic_cb_aggregate", {"main.anl": '''(anl 1 (module smoke.vcbnegagg)
  (fn cb_pt (params (p (ffi example.vcbneg point))) (ret (ffi example.vcbneg point))
    (effects) (export c)
    (return p))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb_pt)))
    (let r (unsafe (call.extern example.vcbneg forbidden_var (const i32 1) f)))
    (println r)
    (return (const i32 0))))
'''})
    run_ffi_check("aggregate callback variadic checker ok",
                  poison_binding, path)
    check_ffi_run_reject("aggregate callback variadic rejected",
                         poison_binding, path,
                         ["unsupported callback signature in reference interpreter"])

    # Unsupported callback signature (four doubles) in variadic position.
    _, path = write_case("neg_variadic_cb_4d", {"main.anl": '''(anl 1 (module smoke.vcbneg4d)
  (fn cb4 (params (a f64) (b f64) (c f64) (d f64)) (ret f64) (effects) (export c)
    (return (fadd (fadd a b) (fadd c d))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb4)))
    (let r (unsafe (call.extern example.vcbneg forbidden_var (const i32 1) f)))
    (println r)
    (return (const i32 0))))
'''})
    run_ffi_check("four-double callback variadic checker ok",
                  poison_binding, path)
    check_ffi_run_reject("four-double callback variadic rejected",
                         poison_binding, path,
                         ["unsupported callback signature in reference interpreter"])

    # Wrong signature: callback argument not exported with C ABI.
    _, path = write_case("neg_variadic_cb_not_c", {"main.anl": '''(anl 1 (module smoke.vcbnegc)
  (fn cb (params (a i32)) (ret i32) (effects)
    (return (add a (const i32 1))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb)))
    (let r (unsafe (call.extern example.vcbneg forbidden_var (const i32 1) f)))
    (println r)
    (return (const i32 0))))
'''})
    check_reject("non-C exported callback rejected",
                 [ANLANG, "ffi-check", ABI, poison_binding, path],
                 "E_TYPE_INVALID", ["function is not exported with C ABI"])

    # Fixed callback signature mismatch still rejected by checker.
    _, path = write_case("neg_fixed_cb_sig", {"main.anl": '''(anl 1 (module smoke.vcbnegfix)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb1)))
    (let r (unsafe (call.extern example.vcbneg apply_fixed f
      (const i32 1) (const i32 2))))
    (println r)
    (return (const i32 0))))
'''})
    check_reject("fixed callback signature mismatch rejected",
                 [ANLANG, "ffi-check", ABI, poison_binding, path],
                 "E_TYPE_MISMATCH",
                 ["callback signature does not match binding"])

    # Non-callback invalid variadic argument type (string) remains rejected.
    _, path = write_case("neg_variadic_badtype", {"main.anl": '''(anl 1 (module smoke.vcbnegtype)
  (fn main (params) (ret i32) (effects io)
    (let r (unsafe (call.extern example.vcbneg forbidden_var
      (const i32 1) "hello")))
    (println r)
    (return (const i32 0))))
'''})
    check_reject("variadic string argument rejected",
                 [ANLANG, "ffi-check", ABI, poison_binding, path],
                 "E_TYPE_MISMATCH",
                 ["variadic FFI argument type is not supported"])
    check_reject("variadic string argument interpreter rejected",
                 [ANLANG, "ffi-run", ABI, poison_binding, path],
                 "E_TYPE_MISMATCH",
                 ["variadic FFI argument type is not supported"])

    # >16 callback parameters still rejected before touching the C target.
    cbs = "\n".join(f'''  (fn cb{i} (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 {i + 1}))))''' for i in range(17))
    lets = "\n".join(
        f"    (let f{i} (unsafe (export.fnptr cb{i})))" for i in range(17))
    args = " ".join(f"f{i}" for i in range(17))
    _, path = write_case("neg_variadic_17_cb", {"main.anl": f'''(anl 1 (module smoke.vcbneg17)
{cbs}
  (fn main (params) (ret i32) (effects io)
{lets}
    (let r (unsafe (call.extern example.vcbneg forbidden_var
      (const i32 1) {args})))
    (println r)
    (return (const i32 0))))
'''})
    run_ffi_check("17 variadic callbacks checker ok", poison_binding, path)
    check_ffi_run_reject("17 variadic callbacks rejected",
                         poison_binding, path,
                         ["at most 16 callback arguments per FFI call"])


def test_docs_sync():
    ai = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    if ("make variadic-callbacks-test" not in ai or
            "tests/variadic_callbacks_smoke.py" not in ai):
        fail("docs/AI_TOOLING.md missing make variadic-callbacks-test entry")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make variadic-callbacks-test" not in ci:
        fail("CI workflow missing make variadic-callbacks-test step")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if "variadic-callbacks-test" not in sync:
        fail("scripts/check_sync.py missing variadic-callbacks-test expectation")
    if "tests/variadic_callbacks_smoke.py" not in sync:
        fail("scripts/check_sync.py missing variadic_callbacks_smoke.py expectation")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    if not re.search(r"^variadic-callbacks-test:", makefile, re.M):
        fail("Makefile missing variadic-callbacks-test target")
    if "tests/variadic_callbacks_smoke.py" not in makefile:
        fail("Makefile variadic-callbacks-test does not run smoke file")
    cffi = (ROOT / "docs" / "C_FFI.md").read_text(encoding="utf-8")
    for needle in ("make variadic-callbacks-test",
                   "tests/variadic_callbacks_smoke.py",
                   "VARIADIC_CALLBACKS_OK"):
        if needle not in cffi:
            fail(f"docs/C_FFI.md missing {needle!r}")
    if "variadic callback arguments are not supported" in cffi:
        fail("docs/C_FFI.md still claims variadic callback arguments are rejected")
    completion = (ROOT / "docs" / "LANGUAGE_COMPLETION.md").read_text(
        encoding="utf-8")
    for needle in ("variadic-callbacks-test",
                   "tests/variadic_callbacks_smoke.py"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    skill = (ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md").read_text(
        encoding="utf-8")
    if "variadic-callbacks-test" not in skill:
        fail(".claude/skills/anlang-dev/SKILL.md missing variadic-callbacks-test")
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
    test_dynamic_fnptr_path()
    test_negative_cases()
    test_docs_sync()
    shutil.rmtree(CASES, ignore_errors=True)
    print(f"VARIADIC_CALLBACKS_OK: {CHECK_COUNT} checks, {PAIR_COUNT} "
          f"dual-backend pairs, {NEG_COUNT} negative/boundary cases, "
          f"{ASAN_COUNT} ASan/LSan runs")


if __name__ == "__main__":
    main()
