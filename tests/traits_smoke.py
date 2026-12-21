#!/usr/bin/env python3
"""BA-005 stage 2 trait/impl vertical-slice smoke test.

Covers parsing/structural checks, static monomorphization dispatch, coherence,
orphan rule, bounds obligations, method signature/effect validation and
interpreter vs LLVM native parity. Prints TRAITS_OK on success.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-"))
ASAN_LIB = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

POS = 0
NEG = 0
CHECKS = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env():
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE"):
        env.pop(key, None)
    return env


def asan_env():
    env = clean_env()
    if ASAN_LIB:
        env["LD_PRELOAD"] = ASAN_LIB
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def run(args, cwd=ROOT, env=None, timeout=180):
    return subprocess.run([str(a) for a in args], cwd=str(cwd),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def write_src(name, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / "main.anl"
    p.write_text(source, encoding="utf-8")
    return p


def expect_ok_check(label, path):
    global CHECKS
    r = run([ANLANG, "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    CHECKS += 1


def check_dual(label, path, expected_stdout, expected_ret=0):
    global POS
    expect_ok_check(label, path)
    ri = run([ANLANG, "run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    POS += 1
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run([ANLANG, "build", path, "-o", exe])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             rb.stdout.decode("utf-8", "replace"),
             rb.stderr.decode("utf-8", "replace"))
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    nerr = rn.stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in nerr:
            fail(f"{label}: sanitizer report: {needle}", nerr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + repr(rn.stderr))
    POS += 1


def expect_diag(label, path, code, message_substr=None, rule=None):
    global NEG
    r = run([ANLANG, "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{label}: expected failure ({code})", text)
    first = text.splitlines()[0] if text.splitlines() else ""
    if code not in first:
        fail(f"{label}: wrong diagnostic code", first, text)
    if rule is not None and f"[{rule}]" not in first:
        fail(f"{label}: wrong rule", first)
    if message_substr is not None and message_substr not in text:
        fail(f"{label}: missing message {message_substr!r}", text)
    if "clang" in text or "defined with type" in text:
        fail(f"{label}: leaked backend diagnostic", text)
    NEG += 1
    # JSON diagnostics must carry the same code/rule/position.
    rj = run([ANLANG, "--json", "check", path])
    if rj.returncode == 0:
        fail(f"{label}: expected JSON failure", text)
    found = False
    for line in (rj.stdout + rj.stderr).decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("code") == code and isinstance(obj.get("line"), int):
            found = True
            if rule is not None and obj.get("rule") != rule:
                fail(f"{label}: JSON rule mismatch", obj)
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", text)
    NEG += 1


def test_positive():
    p = write_src("basic", '''(anl 1
  (module smoke.tr_basic)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (if (call (inst same u64) (const u64 7) (const u64 7))
      (println "equal") (println "different"))
    (if (call (inst same u64) (const u64 7) (const u64 8))
      (println "bad") (println "unequal"))
    (return (const u32 0))))
''')
    check_dual("basic_dispatch", p, b"equal\nunequal\n")

    p = write_src("multi", '''(anl 1
  (module smoke.tr_multi)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (impl Eq bool (fn eq (params (a bool) (b bool)) (ret bool) (effects)
    (return (eq a b))))
  (fn same (type-params (T)) (where (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (if (call (inst same u64) (const u64 3) (const u64 3))
      (println "u64-eq") (println "u64-ne"))
    (if (call (inst same bool) (const bool true) (const bool false))
      (println "bool-eq") (println "bool-ne"))
    (return (const u32 0))))
''')
    check_dual("multi_impl_selection", p, b"u64-eq\nbool-ne\n")

    p = write_src("two_traits", '''(anl 1
  (module smoke.tr_twotraits)
  (trait Eq (fn check (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Less (fn check (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn check (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (impl Less u64 (fn check (params (a u64) (b u64)) (ret bool) (effects)
    (return (lt a b))))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 2))
    (let y (const u64 5))
    (if (call.trait Eq check x y) (println "eq") (println "not-eq"))
    (if (call.trait Less check x y) (println "lt") (println "not-lt"))
    (return (const u32 0))))
''')
    check_dual("two_traits_same_method", p, b"not-eq\nlt\n")

    p = write_src("explicit_self", '''(anl 1
  (module smoke.tr_explicit)
  (trait Zero (fn zero (params) (ret Self) (effects)))
  (impl Zero u64 (fn zero (params) (ret u64) (effects)
    (return (const u64 7))))
  (fn make0 (type-params (T)) (bounds (Zero T)) (params) (ret T) (effects)
    (return (call.trait (Zero T) zero)))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst make0 u64)))
    (return (const u32 0))))
''')
    check_dual("explicit_self_no_param", p, b"7\n")

    p = write_src("unit_effects", '''(anl 1
  (module smoke.tr_unit)
  (trait Show (fn show (params (x Self)) (ret unit) (effects io)))
  (impl Show u64 (fn show (params (x u64)) (ret unit) (effects io)
    (println x) (return)))
  (fn emit (type-params (T)) (bounds (Show T))
    (params (x T)) (ret unit) (effects io)
    (call.trait Show show x)
    (return))
  (fn main (params) (ret u32) (effects io)
    (call (inst emit u64) (const u64 42))
    (return (const u32 0))))
''')
    check_dual("unit_method_and_effects", p, b"42\n")

    p = write_src("struct_impl", '''(anl 1
  (module smoke.tr_struct)
  (type struct S (field x u32))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq S (fn eq (params (a S) (b S)) (ret bool) (effects)
    (let ax (get a x))
    (let bx (get b x))
    (drop a) (drop b)
    (return (eq ax bx))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (let a (make S (field x (const u32 9))))
    (let b (make S (field x (const u32 9))))
    (if (call (inst same S) a b) (println "struct-eq") (println "struct-ne"))
    (return (const u32 0))))
''')
    check_dual("struct_target_impl", p, b"struct-eq\n")

    p = write_src("generic_target", '''(anl 1
  (module smoke.tr_generic_target)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq (Box u64)
    (fn eq (params (a (Box u64)) (b (Box u64))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (eq av bv))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (let x (make (Box u64) (field value (const u64 5))))
    (let y (make (Box u64) (field value (const u64 5))))
    (if (call (inst same (Box u64)) x y) (println "box-eq") (println "box-ne"))
    (return (const u32 0))))
''')
    check_dual("generic_type_target_impl", p, b"box-eq\n")

    p = write_src("regions", '''(anl 1
  (module smoke.tr_regions)
  (trait Pick (fn pick (regions r) (params (x (ref r Self))) (ret Self) (effects)))
  (impl Pick u64
    (fn pick (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn go (type-params (T)) (bounds (Pick T))
    (params (a T)) (ret T) (effects)
    (let r (with-borrow a b (call.trait Pick pick b)))
    (drop a)
    (return r))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst go u64) (const u64 11)))
    (return (const u32 0))))
''')
    check_dual("trait_regions_alpha", p, b"11\n")

    p = write_src("concrete", '''(anl 1
  (module smoke.tr_concrete)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn same (params (a u64) (b u64)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (if (call same (const u64 1) (const u64 2)) (println "eq") (println "ne"))
    (return (const u32 0))))
''')
    check_dual("concrete_call_trait", p, b"ne\n")

    # Imported trait/impl/bounds/call.trait propagation.
    d = TMP / "imported"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.tr_lib)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.tr_import_main)
  (import "lib.anl" (only same))
  (fn main (params) (ret u32) (effects io)
    (if (call (inst same u64) (const u64 4) (const u64 4))
      (println "import-eq") (println "import-ne"))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("imported_trait_dispatch", main, b"import-eq\n")

    # Compatibility with top-level const, match expressions and runtime slice
    # bounds in the same module, including const references from impl methods.
    p = write_src("compat_const_match_slice", '''(anl 1
  (module smoke.tr_compat)
  (const LIMIT u64 3)
  (const STEP u32 4)
  (trait Score (fn score (params (x Self)) (ret u32) (effects)))
  (impl Score u64 (fn score (params (x u64)) (ret u32) (effects)
    (return (match (lt x LIMIT)
      true (const u32 10)
      false (const u32 20)))))
  (fn total (type-params (T)) (bounds (Score T))
    (params (x T)) (ret u32) (effects)
    (let s (call.trait Score score x))
    (return (add s STEP)))
  (fn main (params) (ret u32) (effects io)
    (let arr (array u32 (const u32 5) (const u32 6)
                        (const u32 7) (const u32 8)))
    (let st (const u64 1))
    (let len (with-slice arr st LIMIT sl1 (len sl1)))
    (let elem (with-slice arr st LIMIT sl2
      (with-index sl2 (const u64 1) r (deref r) (const u32 0))))
    (println (call (inst total u64) (const u64 2)))
    (println (call (inst total u64) (const u64 9)))
    (println len)
    (println elem)
    (return (const u32 0))))
''')
    check_dual("compat_const_match_slice", p, b"14\n24\n3\n7\n")

    # Compatible selective import of both a const and a trait, with the
    # imported impl method referencing its own module's const.
    d = TMP / "compat_import"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.tr_compat_lib)
  (const BASE u32 5)
  (const SECRET (private) u32 9)
  (trait Show (fn show (params (x Self)) (ret u32) (effects)))
  (impl Show u32 (fn show (params (x u32)) (ret u32) (effects)
    (return (add x BASE))))
  (fn libmain (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    cmain = d / "main.anl"
    cmain.write_text('''(anl 1
  (module smoke.tr_compat_main)
  (import "lib.anl" (only BASE Show))
  (fn total (type-params (T)) (bounds (Show T))
    (params (x T)) (ret u32) (effects)
    (return (add (call.trait Show show x) BASE)))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait Show show (const u32 2)))
    (println (call (inst total u32) (const u32 3)))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("compat_import_const_trait", cmain, b"7\n13\n")

    # LLVM determinism and trait erasure.
    multi = TMP / "multi" / "main.anl"
    ll1 = run([ANLANG, "emit-llvm", multi])
    ll2 = run([ANLANG, "emit-llvm", multi])
    if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or
            ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    if b"anl_impl_" not in ll1.stdout:
        fail("emit-llvm missing anl_impl_ symbols")
    for forbidden in (b"call.trait", b"(type-params", b"(bounds", b"vtable"):
        if forbidden in ll1.stdout:
            fail(f"emit-llvm leaked {forbidden!r}")
    global CHECKS
    CHECKS += 1


def test_negative():
    global CHECKS, NEG
    cases = [
        ("missing_impl", "E_TRAIT_BOUND", "no impl of trait Eq for type u64",
         "TYPE", '''(anl 1 (module smoke.tr_miss)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst same u64) (const u64 1) (const u64 1)))
    (return (const u32 0))))'''),
        ("duplicate_impl", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type u64", "TYPE", '''(anl 1
  (module smoke.tr_dup)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (ne a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_unsatisfied", "E_TRAIT_BOUND",
         "no impl of trait Eq for type bool", "TYPE", '''(anl 1
  (module smoke.tr_bounds)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst same bool) (const bool true) (const bool false)))
    (return (const u32 0))))'''),
        ("method_missing", "E_TRAIT_METHOD",
         "impl Eq u64 is missing method eq", "TYPE", '''(anl 1
  (module smoke.tr_method_missing)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_extra", "E_TRAIT_METHOD",
         "impl Eq u64 has extra method extra", "TYPE", '''(anl 1
  (module smoke.tr_method_extra)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects) (return (eq a b)))
    (fn extra (params (a u64)) (ret unit) (effects) (return)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_signature", "E_TRAIT_METHOD",
         "method eq has incompatible signature", "TYPE", '''(anl 1
  (module smoke.tr_method_sig)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b bool)) (ret bool) (effects)
    (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_effect", "E_EFFECT_MISMATCH",
         "operation effect is not allowed", "EFFECT", '''(anl 1
  (module smoke.tr_method_eff)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects io)
    (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_region_shape", "E_TRAIT_METHOD",
         "method pick has incompatible signature", "TYPE", '''(anl 1
  (module smoke.tr_method_reg)
  (trait Pick (fn pick (regions r) (params (x (ref r Self))) (ret Self) (effects)))
  (impl Pick u64 (fn pick (params (x u64)) (ret u64) (effects)
    (return x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("trait_as_type", "E_UNKNOWN_NAME", "unknown type Eq", "NAME", '''(anl 1
  (module smoke.tr_as_type)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects)
    (let x (const Eq 1))
    (return (const u32 0))))'''),
        ("trait_as_param_type", "E_UNKNOWN_NAME", "unknown type Eq", "NAME", '''(anl 1
  (module smoke.tr_as_param)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn f (params (x Eq)) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("ambiguous_call", "E_TYPE_INVALID", "cannot infer Self for call.trait",
         "TYPE", '''(anl 1
  (module smoke.tr_ambig)
  (trait Zero (fn zero (params) (ret Self) (effects)))
  (impl Zero u64 (fn zero (params) (ret u64) (effects) (return (const u64 1))))
  (fn make0 (type-params (T)) (bounds (Zero T)) (params) (ret T) (effects)
    (return (call.trait Zero zero)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("conflicting_self", "E_TYPE_INVALID",
         "conflicting Self types in call.trait arguments", "TYPE", '''(anl 1
  (module smoke.tr_conflict_self)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn main (params) (ret u32) (effects)
    (let r (call.trait Eq eq (const u64 1) (const bool true)))
    (return (const u32 0))))'''),
        ("missing_bound", "E_TRAIT_BOUND", "requires bound (Eq T)", "TYPE", '''(anl 1
  (module smoke.tr_nobound)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn same (type-params (T)) (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unknown_trait", "E_UNKNOWN_NAME", "unknown trait Nope", "NAME", '''(anl 1
  (module smoke.tr_unknown)
  (fn main (params) (ret u32) (effects) (return (const u32 0)))
  (impl Nope u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b)))))'''),
        ("unknown_method", "E_UNKNOWN_NAME", "unknown trait method Eq.nope",
         "NAME", '''(anl 1
  (module smoke.tr_unknown_m)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn main (params) (ret u32) (effects)
    (let r (call.trait Eq nope (const u64 1)))
    (return (const u32 0))))'''),
        ("arg_type_mismatch", "E_TYPE_MISMATCH",
         "call.trait argument type mismatch", "TYPE", '''(anl 1
  (module smoke.tr_argtype)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (fn main (params) (ret u32) (effects)
    (let r (call.trait Eq eq (const u64 1) (const u64 2)))
    (let z (call.trait (Eq u64) eq (const u64 1) (const bool true)))
    (return (const u32 0))))'''),
        ("invalid_impl_target", "E_TYPE_INVALID",
         "impl target type must be a concrete non-region type", "TYPE", '''(anl 1
  (module smoke.tr_target)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq (ref frame u64)
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("default_method_impure", "E_EFFECT_MISMATCH",
         "trait default method body must only use Self, parameters, and pure functions",
         "EFFECT", '''(anl 1
  (module smoke.tr_default)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)
    (println a)
    (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("associated_item_unsupported", "E_UNSUPPORTED",
         "trait associated items are not supported", "TYPE", '''(anl 1
  (module smoke.tr_assoc)
  (trait Eq (type Item u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("reserved_impl_prefix", "E_DUPLICATE_NAME",
         "reserved prefix anl_impl_", "NAME", '''(anl 1
  (module smoke.tr_reserved)
  (fn anl_impl_x (params) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("top_level_where", "E_UNSUPPORTED",
         "where clauses are not supported in this version", "TYPE", '''(anl 1
  (module smoke.tr_topwhere)
  (where (Eq u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_both_clauses", "E_TYPE_INVALID",
         "function cannot declare both bounds and where", "TYPE", '''(anl 1
  (module smoke.tr_both)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn f (type-params (T)) (bounds (Eq T)) (where (Eq T))
    (params (x T)) (ret T) (effects) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_trait", "E_DUPLICATE_NAME", "duplicate trait Eq", "NAME",
         '''(anl 1
  (module smoke.tr_duptrait)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_method", "E_DUPLICATE_NAME",
         "duplicate trait method eq", "NAME", '''(anl 1
  (module smoke.tr_dupmethod)
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects))
    (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        p = write_src("neg_" + label, src)
        expect_diag(label, p, code, msg, rule)

    # Chained instantiation diagnostics include the template chain.
    p = write_src("neg_chain", '''(anl 1
  (module smoke.tr_chain)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn inline_eq (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn outer (type-params (U))
    (params (a U) (b U)) (ret bool) (effects)
    (return (call (inst inline_eq U) a b)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst outer u64) (const u64 1) (const u64 2)))
    (return (const u32 0))))
''')
    r = run([ANLANG, "check", p])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TRAIT_BOUND" not in text or "(from " not in text:
        fail("chained instance context missing", text)
    NEG += 1

    # Orphan impl: both trait and named type imported from another module.
    d = TMP / "neg_orphan"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.tr_orphlib)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (type struct S (field x u32)))
''', encoding="utf-8")
    m = d / "main.anl"
    m.write_text('''(anl 1
  (module smoke.tr_orphmain)
  (import "lib.anl" (only Eq S))
  (impl Eq S (fn eq (params (a S) (b S)) (ret bool) (effects)
    (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_impl", m, "E_ORPHAN_IMPL",
                "orphan impl of trait Eq for foreign type S", "TYPE")

    # Forward reference from an impl method to a top-level const declared
    # later must still be rejected deterministically.
    p = write_src("neg_const_forward", '''(anl 1
  (module smoke.tr_const_fwd)
  (trait Show (fn show (params (x Self)) (ret u32) (effects)))
  (impl Show u32 (fn show (params (x u32)) (ret u32) (effects)
    (return (add x LATE))))
  (const LATE u32 5)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait Show show (const u32 2)))
    (return (const u32 0))))
''')
    expect_diag("const_forward_from_impl", p, "E_UNKNOWN_NAME",
                "forward reference to top-level const LATE before its "
                "declaration", "NAME")

    # Command matrix for a representative semantic failure: no artifacts.
    bad = TMP / "neg_invalid_impl_target" / "main.anl"
    for cmd in ("check", "run", "parse"):
        r = run([ANLANG, cmd, bad])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0 or "E_TYPE_INVALID" not in text:
            fail(f"command matrix {cmd} failed", text)
        if cmd == "run" and r.stdout:
            fail("run produced stdout before trait rejection", r.stdout)
        CHECKS += 1
    ll = TMP / "neg_invalid_impl_target" / "out.ll"
    r = run([ANLANG, "emit-llvm", bad, ll])
    if r.returncode == 0 or ll.exists():
        fail("emit-llvm wrote IR for trait failure")
    exe = TMP / "neg_invalid_impl_target" / "out.bin"
    r = run([ANLANG, "build", bad, "-o", exe])
    if r.returncode == 0 or exe.exists():
        fail("build produced binary for trait failure")
    CHECKS += 2

    # Missing-impl failures are rejected before emit-llvm/build artifacts.
    bad = TMP / "neg_missing_impl" / "main.anl"
    ll = TMP / "neg_missing_impl" / "out.ll"
    r = run([ANLANG, "emit-llvm", bad, ll])
    if r.returncode == 0 or "E_TRAIT_BOUND" not in (r.stdout + r.stderr).decode("utf-8", "replace") or ll.exists():
        fail("emit-llvm did not reject missing impl")
    exe = TMP / "neg_missing_impl" / "out.bin"
    r = run([ANLANG, "build", bad, "-o", exe])
    if r.returncode == 0 or "E_TRAIT_BOUND" not in (r.stdout + r.stderr).decode("utf-8", "replace") or exe.exists():
        fail("build did not reject missing impl")
    CHECKS += 2


def main():
    test_positive()
    test_negative()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if ASAN_LIB else "ASan/LSan unavailable"
    print(f"TRAITS_OK: {POS} dual-backend positive checks, "
          f"{NEG} negative diagnostic checks, {CHECKS} contract checks, "
          f"{asan_note}")
    print("traits smoke ok")


if __name__ == "__main__":
    main()
