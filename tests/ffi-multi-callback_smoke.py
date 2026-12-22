#!/usr/bin/env python3
"""Reference interpreter FFI multi-callback gate.

Covers multiple callback arguments in one FFI call: distinct callback slots for
same-signature callbacks, weighted ordering and repeated invocation, mixed
integer/floating callback signatures, callbacks spilled to the stack, the
maximum 16-callback boundary, nested/reentrant FFI calls from inside callbacks,
dynamic `lib.open`/`lib.symbol`/`call.fnptr` invocation, over-limit and
unsupported-signature rejections that never call the C target, callback
signature checker rejections, dual-backend interpreter/clang native parity,
and ASan/LSan runs when the host provides libasan.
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
CASES = Path(tempfile.mkdtemp(prefix="anl-ffi-multi-cb-smoke-"))

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not TESTLIB.exists():
    raise SystemExit(f"{TESTLIB} missing; run make ffi-multi-callback-test")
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


def cb_param(name):
    return f"({name} (fnptr (params c-int) (ret c-int)))"


MULTI_BINDING_TEXT = f'''(anlbind 1 (id example.multi)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
  (functions
    (fn apply_two_cb (symbol "anl_test_apply_two_cb")
      (params {cb_param("cb1")} {cb_param("cb2")} (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_three_cb (symbol "anl_test_apply_three_cb")
      (params {cb_param("cb1")} {cb_param("cb2")} {cb_param("cb3")}
        (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_four_cb (symbol "anl_test_apply_four_cb")
      (params {cb_param("cb1")} {cb_param("cb2")} {cb_param("cb3")}
        {cb_param("cb4")} (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_two_cb_twice (symbol "anl_test_apply_two_cb_twice")
      (params {cb_param("cb1")} {cb_param("cb2")} (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_mixed_cb (symbol "anl_test_apply_mixed_cb")
      (params {cb_param("ci")}
        (cd (fnptr (params c-double) (ret c-double)))
        (a c-int) (b c-double))
      (ret c-double) (effects pure) (unwind none))
    (fn apply_cb_stack (symbol "anl_test_apply_cb_stack")
      (params (a c-int) (b c-int) (c c-int) (d c-int) (e c-int) (f c-int)
        {cb_param("cb1")} {cb_param("cb2")} (x c-int))
      (ret c-int) (effects pure) (unwind none))
    (fn apply_16_cb (symbol "anl_test_apply_16_cb")
      (params {chr(32).join(cb_param(f"cb{i}") for i in range(16))}
        (x c-int))
      (ret c-int64) (effects pure) (unwind none))))
'''

MAIN_BINDING = CASES / "multi.anlbind"
MAIN_BINDING.write_text(MULTI_BINDING_TEXT)


def make_binding(name, fn_text):
    path = CASES / f"{name}.anlbind"
    path.write_text(f'''(anlbind 1 (id example.neg)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "{sexpr_str(str(TESTLIB.resolve()))}"))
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
    return p


def check_ffi_run_reject(label, binding_path, src_path, message_substrs,
                         code=b"E_UNSUPPORTED"):
    p = check_reject(label, [ANLANG, "ffi-run", ABI, binding_path, src_path],
                     code=code, substrings=message_substrs)
    if b"reference interpreter " not in (p.stdout + p.stderr):
        fail(f"{label}: message does not start with reference interpreter",
             p.stdout + p.stderr)
    if p.returncode != 1:
        fail(f"{label}: expected diagnostic exit code 1 (target not called)",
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


def same_signature_source():
    return '''(anl 1 (module smoke.multi_same)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn cb3 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 3))))
  (fn cb4 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 4))))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let f3 (unsafe (export.fnptr cb3)))
    (let f4 (unsafe (export.fnptr cb4)))
    (println (unsafe (call.extern example.multi apply_two_cb
      f1 f2 (const i32 10))))
    (println (unsafe (call.extern example.multi apply_two_cb
      f1 f1 (const i32 10))))
    (println (unsafe (call.extern example.multi apply_two_cb_twice
      f1 f2 (const i32 10))))
    (println (unsafe (call.extern example.multi apply_three_cb
      f1 f2 f3 (const i32 10))))
    (println (unsafe (call.extern example.multi apply_four_cb
      f1 f2 f3 f4 (const i32 10))))
    (return (const i32 0))))
'''


def mixed_stack_source():
    return '''(anl 1 (module smoke.multi_mixed)
  (fn cb_i (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb_d (params (x f64)) (ret f64) (effects) (export c)
    (return (fmul x (const f64 2.0))))
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn main (params) (ret i32) (effects io)
    (let fi (unsafe (export.fnptr cb_i)))
    (let fd (unsafe (export.fnptr cb_d)))
    (println (unsafe (call.extern example.multi apply_mixed_cb
      fi fd (const i32 4) (const f64 1.25))))
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (println (unsafe (call.extern example.multi apply_cb_stack
      (const i32 1) (const i32 2) (const i32 3)
      (const i32 4) (const i32 5) (const i32 6)
      f1 f2 (const i32 10))))
    (return (const i32 0))))
'''


def reentrant_source():
    return '''(anl 1 (module smoke.multi_reentrant)
  (fn cb_inner1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb_inner2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn cb_other (params (a i32)) (ret i32) (effects) (export c)
    (return (mul a (const i32 3))))
  (fn cb_outer (params (a i32)) (ret i32) (effects) (export c)
    (let fi1 (unsafe (export.fnptr cb_inner1)))
    (let fi2 (unsafe (export.fnptr cb_inner2)))
    (let r (unsafe (call.extern example.multi apply_two_cb fi1 fi2 a)))
    (return (add r (const i32 100))))
  (fn main (params) (ret i32) (effects io)
    (let fo (unsafe (export.fnptr cb_outer)))
    (let ft (unsafe (export.fnptr cb_other)))
    (println (unsafe (call.extern example.multi apply_two_cb
      fo ft (const i32 10))))
    (println (unsafe (call.extern example.multi apply_two_cb
      fo fo (const i32 10))))
    (return (const i32 0))))
'''


def dynamic_source():
    runtime = sexpr_str(str(TESTLIB.resolve()))
    return f'''(anl 1 (module smoke.multi_dynamic)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb2 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 2))))
  (fn main (params) (ret i32) (effects io alloc)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb2)))
    (let h (unsafe (lib.open "{runtime}")))
    (let sym (unsafe (lib.symbol h example.multi apply_two_cb)))
    (let r (unsafe (call.fnptr sym f1 f2 (const i32 10))))
    (unsafe (lib.close h))
    (println r)
    (return (const i32 0))))
'''


def boundary_16_source():
    lines = ["(anl 1 (module smoke.multi_boundary16)"]
    for i in range(16):
        off = i * 7 + 1
        lines.append(f'''  (fn cb{i} (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 {off}))))''')
    lines.append("  (fn main (params) (ret i32) (effects io)")
    for i in range(16):
        lines.append(f"    (let f{i} (unsafe (export.fnptr cb{i})))")
    args = " ".join(f"f{i}" for i in range(16))
    lines.append(f'''    (println (unsafe (call.extern example.multi apply_16_cb
      {args} (const i32 10))))
    (return (const i32 0))))''')
    return "\n".join(lines) + "\n"


def boundary_16_expected():
    h = 0
    for i in range(16):
        val = 10 + i * 7 + 1
        h = (h * 131 + val) & 0xffffffff
    return f"{h}\n".encode()


def test_positive_dual_backend():
    proj, path = write_case("same_sig", {"main.anl": same_signature_source()})
    expected = b"23\n22\n15331\n1431\n18641\n"
    check_ffi_pair("same-signature multi callbacks", MAIN_BINDING, path,
                   expected, check_ir=[", ptr ", "call i32 @\"anl_test_apply_two_cb\""])

    proj, path = write_case("mixed_stack", {"main.anl": mixed_stack_source()})
    expected = b"7.5\n1331\n"
    check_ffi_pair("mixed-signature and stack multi callbacks", MAIN_BINDING,
                   path, expected)

    proj, path = write_case("reentrant", {"main.anl": reentrant_source()})
    expected = b"153\n246\n"
    check_ffi_pair("nested/reentrant multi callbacks", MAIN_BINDING, path,
                   expected)

    proj, path = write_case("dynamic", {"main.anl": dynamic_source()})
    check_ffi_pair("dynamic lib.symbol multi callbacks", MAIN_BINDING, path,
                   b"23\n")

    proj, path = write_case("boundary16", {"main.anl": boundary_16_source()})
    check_ffi_pair("16 callback boundary", MAIN_BINDING, path,
                   boundary_16_expected())

    # Two emit-llvm runs for the multi-callback program are byte-identical.
    proj, path = write_case("determinism", {"main.anl": same_signature_source()})
    ll1 = CASES / "multi_det1.ll"
    ll2 = CASES / "multi_det2.ll"
    for out in (ll1, ll2):
        em = run([ANLANG, "ffi-emit-llvm", ABI, MAIN_BINDING, path, out])
        if em.returncode != 0 or em.stderr:
            fail("multi callback emit-llvm determinism failed", em.stdout, em.stderr)
    if hashlib.sha256(ll1.read_bytes()).digest() != hashlib.sha256(ll2.read_bytes()).digest():
        fail("multi callback emit-llvm not deterministic")

    # ASan/LSan on interpreter and clang native.
    check_asan_pair("multi callback same-signature asan", MAIN_BINDING,
                    path, b"23\n22\n15331\n1431\n18641\n")


def test_negative_and_boundary():
    # Checker: second callback signature mismatch must be rejected.
    proj, path = write_case("neg_sig", {"main.anl": '''(anl 1 (module smoke.multi_bad_sig)
  (fn good (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn bad (params (a i32) (b i32)) (ret i32) (effects) (export c)
    (return (add a b)))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr good)))
    (let f2 (unsafe (export.fnptr bad)))
    (let r (unsafe (call.extern example.multi apply_two_cb
      f1 f2 (const i32 10))))
    (println r)
    (return (const i32 0))))
'''})
    check_reject("second callback signature mismatch checker",
                 [ANLANG, "ffi-check", ABI, MAIN_BINDING, path],
                 code="E_TYPE_MISMATCH",
                 substrings=["callback signature does not match binding"])
    check_reject("second callback signature mismatch emit-llvm",
                 [ANLANG, "ffi-emit-llvm", ABI, MAIN_BINDING, path,
                  CASES / "neg_sig.ll"],
                 code="E_TYPE_MISMATCH",
                 substrings=["callback signature does not match binding"])

    # Over the 16-callback limit (C target aborts if called).
    cb17 = " ".join(f"(cb{i} (fnptr (params c-int) (ret c-int)))"
                    for i in range(17))
    binding17 = make_binding(
        "neg_17_cb",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        f"(params {cb17} (x c-int)) "
        "(ret c-int) (effects pure) (unwind none))")
    args17 = " ".join(["f"] * 17)
    proj, path = write_case("neg_17_cb", {"main.anl": f'''(anl 1 (module smoke.multi_17)
  (fn cb (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn main (params) (ret i32) (effects io)
    (let f (unsafe (export.fnptr cb)))
    (let r (unsafe (call.extern example.neg forbidden
      {args17} (const i32 10))))
    (println r)
    (return (const i32 0))))
'''})
    run_ffi_check("17 callbacks checker ok", binding17, path)
    check_ffi_run_reject("17 callbacks over limit interpreter rejected",
                         binding17, path,
                         ["at most 16 callback arguments per FFI call"])

    # Unsupported callback signature among multiple callbacks; abort target
    # must not be called.
    binding_unsup = make_binding(
        "neg_unsup_second",
        '(fn forbidden (symbol "anl_test_abort_aggregate") '
        "(params (cb1 (fnptr (params c-int) (ret c-int))) "
        "(cb2 (fnptr (params c-double c-double c-double c-double) "
        "(ret c-double))) (x c-int)) "
        "(ret c-int) (effects pure) (unwind none))")
    proj, path = write_case("neg_unsup_second", {"main.anl": '''(anl 1 (module smoke.multi_unsup)
  (fn cb1 (params (a i32)) (ret i32) (effects) (export c)
    (return (add a (const i32 1))))
  (fn cb4 (params (a f64) (b f64) (c f64) (d f64)) (ret f64) (effects) (export c)
    (return (fadd (fadd a b) (fadd c d))))
  (fn main (params) (ret i32) (effects io)
    (let f1 (unsafe (export.fnptr cb1)))
    (let f2 (unsafe (export.fnptr cb4)))
    (let r (unsafe (call.extern example.neg forbidden
      f1 f2 (const i32 10))))
    (println r)
    (return (const i32 0))))
'''})
    run_ffi_check("unsupported second callback checker ok",
                  binding_unsup, path)
    check_ffi_run_reject("unsupported second callback interpreter rejected",
                         binding_unsup, path,
                         ["unsupported callback signature in reference interpreter"])


def test_docs_sync():
    ai = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    if "make ffi-multi-callback-test" not in ai or \
            "tests/ffi-multi-callback_smoke.py" not in ai:
        fail("docs/AI_TOOLING.md missing make ffi-multi-callback-test entry")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    if "make ffi-multi-callback-test" not in ci:
        fail("CI workflow missing make ffi-multi-callback-test step")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    if "ffi-multi-callback-test" not in sync:
        fail("scripts/check_sync.py missing ffi-multi-callback-test expectation")
    cffi = (ROOT / "docs" / "C_FFI.md").read_text(encoding="utf-8")
    for needle in ("make ffi-multi-callback-test",
                   "tests/ffi-multi-callback_smoke.py",
                   "16 个回调参数"):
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
    test_negative_and_boundary()
    test_docs_sync()
    shutil.rmtree(CASES, ignore_errors=True)
    print(f"FFI_MULTI_CALLBACK_OK: {CHECK_COUNT} checks, {PAIR_COUNT} "
          f"dual-backend pairs, {NEG_COUNT} negative/boundary cases, "
          f"{ASAN_COUNT} ASan/LSan runs")


if __name__ == "__main__":
    main()
