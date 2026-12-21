#!/usr/bin/env python3
"""BA-005 generic/blanket impl vertical-slice smoke test.

Covers:
- `.anl`, `.anlir`, import expansion and `.anh` contracts for generic impls
  `(impl (type-params (T)) (bounds (Eq T)) Trait (Box T) ...)`;
- impl-level type parameters, nested type applications, multiple parameters
  and bounds, blanket impls, default methods on generic impls, and bound
  obligation propagation through method bodies and recursive generic impls;
- coherence/orphan checks on instantiated patterns, structural validation,
  stable diagnostics (`E_TRAIT_BOUND`, `E_IMPL_CONFLICT`, `E_ORPHAN_IMPL`,
  `E_TRAIT_METHOD`, `E_TYPE_INVALID`, `E_UNKNOWN_NAME`, `E_UNSUPPORTED`,
  `E_EFFECT_MISMATCH`) including JSON and command/artifact consistency;
- interpreter vs LLVM native parity, deterministic trait-erased IR, `.anh`
  determinism/retention/change detection, and ASan/LSan checks with both the
  sanitized compiler build and native binaries.
Prints TRAITS_GENERIC_OK on success.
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
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-generic-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-generic-"))
PAIR_COUNT = 0
NEG_COUNT = 0
CONTRACT_COUNT = 0
SAN_COUNT = 0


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
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    env["LC_ALL"] = "C"
    return env


def asan_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
        env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=1"
    return env


def san_env():
    env = clean_env()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return env


def run(args, env=None, exe=ANLANG, timeout=180):
    return subprocess.run([str(exe)] + [str(a) for a in args], cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_src(name, source, filename="main.anl"):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / filename
    p.write_text(source, encoding="utf-8")
    return p


def check_dual(label, path, expected_stdout, expected_ret=0):
    global PAIR_COUNT
    rc = run(["check", path])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: check failed", text)
    ri = run(["run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != 0 or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".bin")
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail(f"{label}: native build failed",
             rb.stdout.decode("utf-8", "replace"),
             rb.stderr.decode("utf-8", "replace"))
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(label, rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected: " + repr(expected_stdout),
             "stderr: " + repr(rn.stderr))
    PAIR_COUNT += 1


def expect_diag(label, path, code, message_substr=None, rule=None):
    global NEG_COUNT
    r = run(["check", path])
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
    NEG_COUNT += 1
    rj = run(["--json", "check", path])
    textj = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    if rj.returncode == 0:
        fail(f"{label}: expected JSON failure", textj)
    found = False
    for line in textj.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (obj.get("code") == code and
                (rule is None or obj.get("rule") == rule) and
                isinstance(obj.get("line"), int) and
                isinstance(obj.get("column"), int)):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def test_positive():
    global CONTRACT_COUNT
    # Basic generic impl with impl-level bound, obligation transfer inside the
    # impl method body, and a generic function bound resolved through a
    # template impl.
    p = write_src("basic", '''(anl 1
  (module smoke.gt_basic)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box u64) (field value (const u64 7))))
    (let b (make (Box u64) (field value (const u64 7))))
    (if (call.trait Eq eq a b) (println "box-eq") (println "bad"))
    (let c (make (Box u64) (field value (const u64 8))))
    (let d (make (Box u64) (field value (const u64 9))))
    (if (call.trait Eq eq c d) (println "bad") (println "box-ne"))
    (let e (make (Box u64) (field value (const u64 7))))
    (let f (make (Box u64) (field value (const u64 7))))
    (if (call (inst same (Box u64)) e f) (println "fn-eq") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("basic_generic_impl", p, b"box-eq\nbox-ne\nfn-eq\n")

    # Recursive impl-bound chain: Box<Box<u64>> requires Eq (Box<u64>)
    # requires Eq u64 through the same generic impl template.
    p = write_src("chain", '''(anl 1
  (module smoke.gt_chain)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 5))))))
    (let b (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 5))))))
    (if (call.trait Eq eq a b) (println "deep-eq") (println "bad"))
    (let c (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 6))))))
    (let d (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 7))))))
    (if (call.trait Eq eq c d) (println "bad") (println "deep-ne"))
    (return (const u32 0))))
''')
    check_dual("recursive_bound_chain", p, b"deep-eq\ndeep-ne\n")

    # Nested type pattern, multiple type parameters/bounds, and disjoint
    # generic impl templates selected by concrete type.
    p = write_src("nested", '''(anl 1
  (module smoke.gt_nested)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field fst A) (field snd B))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Sum (fn sum (params (x Self)) (ret u64) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl Eq bool
    (fn eq (params (a bool) (b bool)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box (Box T))
    (fn eq (params (a (Box (Box T))) (b (Box (Box T)))) (ret bool) (effects)
      (let a1 (get a value))
      (let b1 (get b value))
      (drop a) (drop b)
      (let av (get a1 value))
      (let bv (get b1 value))
      (drop a1) (drop b1)
      (return (call.trait Eq eq av bv))))
  (impl (type-params (A B)) (bounds (Eq A) (Eq B)) Eq (Pair A B)
    (fn eq (params (x (Pair A B)) (y (Pair A B))) (ret bool) (effects)
      (let xa (get x fst))
      (let ya (get y fst))
      (let xb (get x snd))
      (let yb (get y snd))
      (drop x) (drop y)
      (let r1 (call.trait Eq eq xa ya))
      (let r2 (call.trait Eq eq xb yb))
      (return (and r1 r2))))
  (impl (type-params (T)) Sum (Box T)
    (fn sum (params (x (Box T))) (ret u64) (effects)
      (drop x) (return (const u64 1))))
  (impl (type-params (A B)) Sum (Pair A B)
    (fn sum (params (x (Pair A B))) (ret u64) (effects)
      (drop x) (return (const u64 2))))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 3))))))
    (let b (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 3))))))
    (if (call.trait Eq eq a b) (println "nested-eq") (println "bad"))
    (let p (make (Pair u64 bool)
              (field fst (const u64 1)) (field snd (const bool true))))
    (let q (make (Pair u64 bool)
              (field fst (const u64 1)) (field snd (const bool false))))
    (if (call.trait Eq eq p q) (println "bad") (println "pair-ne"))
    (let s1 (make (Box (Box u64))
              (field value (make (Box u64) (field value (const u64 0))))))
    (println (call.trait Sum sum s1))
    (let s2 (make (Pair u64 bool)
              (field fst (const u64 0)) (field snd (const bool true))))
    (println (call.trait Sum sum s2))
    (return (const u32 0))))
''')
    check_dual("nested_multi_param_disjoint", p,
               b"nested-eq\npair-ne\n1\n2\n")

    # Blanket impl over a bare type parameter (local trait, local coherence).
    p = write_src("blanket", '''(anl 1
  (module smoke.gt_blanket)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Same (fn same (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl Eq bool
    (fn eq (params (a bool) (b bool)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Same T
    (fn same (params (a T) (b T)) (ret bool) (effects)
      (return (call.trait Eq eq a b))))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait Same same (const u64 4) (const u64 4))
      (println "u64-same") (println "bad"))
    (if (call.trait Same same (const u64 4) (const u64 5))
      (println "bad") (println "u64-diff"))
    (if (call.trait Same same (const bool true) (const bool false))
      (println "bad") (println "bool-diff"))
    (return (const u32 0))))
''')
    check_dual("blanket_impl", p, b"u64-same\nu64-diff\nbool-diff\n")

    # Default method omitted by a generic impl and instantiated per concrete
    # receiver type; also generic function instantiation inside an impl method.
    p = write_src("default", '''(anl 1
  (module smoke.gt_default)
  (type struct Box (type-params (T)) (field value T))
  (fn id_u64 (type-params (T)) (params (x T)) (ret T) (effects)
    (return x))
  (fn show_u64 (params (x u64)) (ret u64) (effects)
    (return x))
  (trait Eq
    (fn eq (params (a Self) (b Self)) (ret bool) (effects))
    (fn ne (params (a Self) (b Self)) (ret bool) (effects)
      (return (not (call.trait Eq eq a b)))))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (let ax (call (inst id_u64 T) av))
      (let bx (call (inst id_u64 T) bv))
      (return (call.trait Eq eq ax bx))))
  (fn main (params) (ret u32) (effects io)
    (let x (make (Box u64) (field value (const u64 1))))
    (let y (make (Box u64) (field value (const u64 2))))
    (if (call.trait Eq ne x y) (println "default-ne") (println "bad"))
    (println (call show_u64 (const u64 42)))
    (return (const u32 0))))
''')
    check_dual("generic_default_and_inst", p, b"default-ne\n42\n")

    # Cross-module import expansion preserves generic impl header, bounds and
    # method bodies, and resolves the bound through the expanded impl table.
    d = TMP / "imported"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gt_imp_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn box_same (type-params (T)) (bounds (Eq (Box T)))
    (params (a (Box T)) (b (Box T))) (ret bool) (effects)
    (return (call.trait Eq eq a b))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.gt_imp_main)
  (import "lib.anl" (only Box Eq box_same))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box u64) (field value (const u64 8))))
    (let b (make (Box u64) (field value (const u64 8))))
    (if (call (inst box_same u64) a b) (println "imp-eq") (println "bad"))
    (let c (make (Box u64) (field value (const u64 9))))
    (let e (make (Box u64) (field value (const u64 10))))
    (if (call.trait Eq eq c e) (println "bad") (println "imp-ne"))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("cross_module_generic_impl", main, b"imp-eq\nimp-ne\n")

    # Orphan rule allows a foreign trait on a locally declared generic type
    # and a local trait on a foreign generic type.
    d = TMP / "orphan_ok"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gt_orph_lib)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (type struct Box (type-params (T)) (field value T))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b)))))
''', encoding="utf-8")
    mo = d / "main.anl"
    mo.write_text('''(anl 1
  (module smoke.gt_orph_main)
  (import "lib.anl" (only Eq Box))
  (type struct Local (type-params (T)) (field value T))
  (trait Mark (fn mark (params (x Self)) (ret u64) (effects)))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Local T)
    (fn eq (params (a (Local T)) (b (Local T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (impl (type-params (T)) Mark (Box T)
    (fn mark (params (x (Box T))) (ret u64) (effects)
      (drop x) (return (const u64 3))))
  (fn main (params) (ret u32) (effects io)
    (let u (make (Local u64) (field value (const u64 1))))
    (let v (make (Local u64) (field value (const u64 1))))
    (if (call.trait Eq eq u v) (println "local-ok") (println "bad"))
    (let b (make (Box u64) (field value (const u64 2))))
    (println (call.trait Mark mark b))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("orphan_allowed_directions", mo, b"local-ok\n3\n")

    # .anlir Core round-trip: lower a generic impl source and consume the
    # generated Core directly through check/run/build.
    core_src = write_src("core_src", '''(anl 1
  (module smoke.gt_core)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box u64) (field value (const u64 11))))
    (let b (make (Box u64) (field value (const u64 11))))
    (if (call.trait Eq eq a b) (println "core-eq") (println "bad"))
    (return (const u32 0))))
''')
    rl = run(["lower", core_src])
    if rl.returncode != 0 or rl.stderr:
        fail("lower generic impl failed", rl.stdout, rl.stderr)
    core_text = rl.stdout.decode("utf-8", "replace")
    if "(type-params (T))" not in core_text or "(bounds (Eq T))" not in core_text:
        fail("lowered Core missing generic impl header", core_text)
    core = write_src("core", core_text, "main.anlir")
    check_dual("core_anlir_generic_impl", core, b"core-eq\n")

    # LLVM determinism and trait/generic erasure.
    ll1 = run(["emit-llvm", p])
    ll2 = run(["emit-llvm", p])
    if (ll1.returncode != 0 or ll1.stderr or ll2.returncode != 0 or
            ll2.stderr or not ll1.stdout or ll1.stdout != ll2.stdout):
        fail("emit-llvm determinism failed", ll1.stderr, ll2.stderr)
    if b"anl_impl_" not in ll1.stdout:
        fail("emit-llvm missing anl_impl_ symbols")
    for forbidden in (b"call.trait", b"(type-params", b"(bounds", b"vtable",
                      b"Self"):
        if forbidden in ll1.stdout:
            fail(f"emit-llvm leaked {forbidden!r}")
    CONTRACT_COUNT += 1


def test_negative():
    global CONTRACT_COUNT
    cases = [
        ("missing_bound_impl", "E_TRAIT_BOUND",
         "no impl of trait Eq for type bool", "TYPE", '''(anl 1
  (module smoke.gt_neg_bound)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value)) (let bv (get b value)) (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn main (params) (ret u32) (effects)
    (let x (make (Box bool) (field value (const bool true))))
    (let y (make (Box bool) (field value (const bool false))))
    (if (call.trait Eq eq x y) (return (const u32 0)) (return (const u32 1)))))'''),
        ("missing_bound_fn", "E_TRAIT_BOUND",
         "no impl of trait Eq for type bool", "TYPE", '''(anl 1
  (module smoke.gt_neg_fnbound)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value)) (let bv (get b value)) (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects)
    (let x (make (Box bool) (field value (const bool true))))
    (let y (make (Box bool) (field value (const bool false))))
    (if (call (inst same (Box bool)) x y)
      (return (const u32 0)) (return (const u32 1)))))'''),
        ("conflict_template_template", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type (Box U)", "TYPE", '''(anl 1
  (module smoke.gt_neg_conf_tt)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (impl (type-params (U)) Eq (Box U)
    (fn eq (params (a (Box U)) (b (Box U))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("conflict_concrete_template", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type (Box T)", "TYPE", '''(anl 1
  (module smoke.gt_neg_conf_ct)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq (Box u64)
    (fn eq (params (a (Box u64)) (b (Box u64))) (ret bool) (effects)
      (return (const bool true))))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("conflict_unifiable_patterns", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type (Pair u64 T)", "TYPE", '''(anl 1
  (module smoke.gt_neg_conf_unif)
  (type struct Pair (type-params (A B)) (field fst A) (field snd B))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T U)) Eq (Pair T U)
    (fn eq (params (a (Pair T U)) (b (Pair T U))) (ret bool) (effects)
      (return (const bool true))))
  (impl (type-params (T)) Eq (Pair u64 T)
    (fn eq (params (a (Pair u64 T)) (b (Pair u64 T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("conflict_blanket_concrete", "E_IMPL_CONFLICT",
         "conflicting impl of trait Eq for type T", "TYPE", '''(anl 1
  (module smoke.gt_neg_conf_blanket)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) Eq T
    (fn eq (params (a T) (b T)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_missing", "E_TRAIT_METHOD",
         "impl Eq (Box T) is missing method eq", "TYPE", '''(anl 1
  (module smoke.gt_neg_missing)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_extra", "E_TRAIT_METHOD",
         "impl Eq (Box T) has extra method foo", "TYPE", '''(anl 1
  (module smoke.gt_neg_extra)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true)))
    (fn foo (params (a (Box T))) (ret unit) (effects) (return)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_signature", "E_TRAIT_METHOD",
         "method eq has incompatible signature", "TYPE", '''(anl 1
  (module smoke.gt_neg_sig)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b u64)) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("method_effect", "E_EFFECT_MISMATCH",
         "operation effect is not allowed", "EFFECT", '''(anl 1
  (module smoke.gt_neg_eff)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects io)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unused_type_param", "E_TYPE_INVALID",
         "impl type parameter T is not used in target type", "TYPE", '''(anl 1
  (module smoke.gt_neg_unused)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_without_params", "E_TYPE_INVALID",
         "impl bounds require type-params", "TYPE", '''(anl 1
  (module smoke.gt_neg_bounds_tp)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (bounds (Eq u64)) Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_both", "E_TYPE_INVALID",
         "impl cannot declare both bounds and where or duplicate clauses",
         "TYPE", '''(anl 1
  (module smoke.gt_neg_both)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) (bounds (Eq T)) (where (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_empty", "E_TYPE_INVALID",
         "bounds clause must list (TRAIT TYPE) obligations", "TYPE", '''(anl 1
  (module smoke.gt_neg_empty_bounds)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) (bounds) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_unknown_trait", "E_UNKNOWN_NAME",
         "unknown trait Nope", "NAME", '''(anl 1
  (module smoke.gt_neg_unknown_trait)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) (bounds (Nope T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("invalid_target_region", "E_TYPE_INVALID",
         "impl target type must be a concrete non-region type", "TYPE", '''(anl 1
  (module smoke.gt_neg_target)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (ref frame T)
    (fn eq (params (a T) (b T)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("applied_param_target", "E_TYPE_INVALID",
         "type parameter T cannot be applied to type arguments", "TYPE", '''(anl 1
  (module smoke.gt_neg_applied)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box (T u64))
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unknown_target_param", "E_UNKNOWN_NAME",
         "unknown type U", "NAME", '''(anl 1
  (module smoke.gt_neg_unknown_u)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box U)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("impl_body_missing_bound", "E_TRAIT_BOUND",
         "trait method Eq.eq requires bound (Eq T)", "TYPE", '''(anl 1
  (module smoke.gt_neg_body_bound)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value)) (let bv (get b value)) (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("generic_impl_method", "E_UNSUPPORTED",
         "generic impl methods are not supported in this version", "TYPE", '''(anl 1
  (module smoke.gt_neg_generic_method)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (type-params (U)) (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("impl_method_bounds", "E_TYPE_INVALID",
         "impl methods cannot declare trait bounds", "TYPE", '''(anl 1
  (module smoke.gt_neg_method_bounds)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (bounds (Eq T)) (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("recursive_impl", "E_TRAIT_BOUND",
         "recursive impl of trait Eq for type u64", "TYPE", '''(anl 1
  (module smoke.gt_neg_recursive)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl (type-params (T)) (bounds (Eq T)) Eq T
    (fn eq (params (a T) (b T)) (ret bool) (effects)
      (return (call.trait Eq eq a b))))
  (fn main (params) (ret u32) (effects)
    (let r (call.trait Eq eq (const u64 1) (const u64 2)))
    (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        p = write_src("neg_" + label, src)
        expect_diag(label, p, code, msg, rule)

    # Orphan generic impl in a root module importing trait and type.
    d = TMP / "neg_orphan"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gt_orph_lib)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (type struct Box (type-params (T)) (field value T)))
''', encoding="utf-8")
    m = d / "main.anl"
    m.write_text('''(anl 1
  (module smoke.gt_orph_main)
  (import "lib.anl" (only Eq Box))
  (impl (type-params (T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value)) (let bv (get b value)) (drop a) (drop b)
      (return (eq av bv))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_generic_impl", m, "E_ORPHAN_IMPL",
                "orphan impl of trait Eq for foreign type (Box T)", "TYPE")

    m2 = d / "main_blanket.anl"
    m2.write_text('''(anl 1
  (module smoke.gt_orph_blk)
  (import "lib.anl" (only Eq Box))
  (impl (type-params (T)) Eq T
    (fn eq (params (a T) (b T)) (ret bool) (effects)
      (return (eq a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_blanket_impl", m2, "E_ORPHAN_IMPL",
                "orphan impl of trait Eq for foreign type T", "TYPE")

    # Command matrix and artifact rejection for a representative structural
    # generic impl failure.
    bad = TMP / "neg_invalid_target_region" / "main.anl"
    for cmd in ("parse", "check", "run"):
        r = run([cmd, bad])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0 or "E_TYPE_INVALID" not in text:
            fail(f"command matrix {cmd} failed", text)
        if cmd == "run" and r.stdout:
            fail("run produced stdout before generic impl rejection", r.stdout)
        CONTRACT_COUNT += 1
    ll = TMP / "cmd" / "bad.ll"
    ll.parent.mkdir(exist_ok=True)
    r = run(["emit-llvm", bad, ll])
    if r.returncode == 0 or ll.exists():
        fail("emit-llvm wrote IR for generic impl structural failure")
    exe = TMP / "cmd" / "bad.bin"
    r = run(["build", bad, "-o", exe])
    if r.returncode == 0 or exe.exists():
        fail("build produced binary for generic impl structural failure")
    CONTRACT_COUNT += 2

    # Coherence failures are also rejected before emit-llvm/build artifacts.
    bad_conflict = TMP / "neg_conflict_template_template" / "main.anl"
    ll2 = TMP / "cmd" / "conflict.ll"
    r = run(["emit-llvm", bad_conflict, ll2])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_IMPL_CONFLICT" not in text or ll2.exists():
        fail("emit-llvm did not reject generic impl coherence failure", text)
    exe2 = TMP / "cmd" / "conflict.bin"
    r = run(["build", bad_conflict, "-o", exe2])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_IMPL_CONFLICT" not in text or exe2.exists():
        fail("build did not reject generic impl coherence failure", text)
    CONTRACT_COUNT += 2


def test_anh_contract():
    global CONTRACT_COUNT
    d = TMP / "anh_generic"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.gt_anh_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn helper (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    anh1 = d / "lib.anh"
    anh2 = d / "lib2.anh"
    for out in (anh1, anh2):
        r = run(["anh", lib, "-o", out])
        if r.returncode != 0 or r.stderr:
            fail("generic impl anh generation failed", r.stdout, r.stderr)
    if anh1.read_bytes() != anh2.read_bytes():
        fail("generic impl anh output is not deterministic")
    text = anh1.read_text()
    for needle in ("(impls", "(impl Eq u64 (fn eq ",
                   "(impl (type-params (T)) (bounds (Eq T)) Eq (Box T)"):
        if needle not in text:
            fail(f"generic anh missing {needle!r}", text)
    r = run(["anh", "--check", anh1, lib])
    if r.returncode != 0 or b"anh check ok: smoke.gt_anh_lib" not in r.stdout:
        fail("anh --check failed for generic impl source", r.stdout, r.stderr)
    CONTRACT_COUNT += 1

    # Changing impl only method bodies does not alter the contract.
    impl_changed = d / "lib_impl_changed.anl"
    impl_changed.write_text(lib.read_text().replace(
        "(call.trait Eq eq av bv)", "(const bool true)", 1),
        encoding="utf-8")
    r = run(["anh", "--check", anh1, impl_changed])
    if r.returncode != 0:
        fail("anh --check reacted to generic impl-only body change",
             r.stderr.decode("utf-8", "replace"))
    CONTRACT_COUNT += 1

    # Changing impl-level bounds must be detected.
    bounds_changed = d / "lib_bounds_changed.anl"
    bounds_changed.write_text(lib.read_text().replace(
        "(bounds (Eq T))", "(bounds (Eq T) (Eq T))", 1),
        encoding="utf-8")
    r = run(["anh", "--check", anh1, bounds_changed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "impl" not in err:
        fail("anh --check missed generic impl bounds change", err)
    CONTRACT_COUNT += 1

    # Trait-free .anh output still has no traits/impls sections.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    r = run(["anh", hello])
    if r.returncode != 0:
        fail("hello anh failed", r.stderr)
    if b"(traits" in r.stdout or b"(impls" in r.stdout:
        fail("trait-free .anh gained traits/impls sections", r.stdout)
    CONTRACT_COUNT += 1

    # Native ABI still rejects public traits/impls.
    r = run(["anh", "--native", lib])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "public trait" not in err:
        fail("native .anh accepted public trait/generic impl", r.stdout, r.stderr)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    ok = write_src("san_ok", '''(anl 1
  (module smoke.gt_san)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64
    (fn eq (params (a u64) (b u64)) (ret bool) (effects)
      (return (eq a b))))
  (impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
    (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
      (let av (get a value))
      (let bv (get b value))
      (drop a) (drop b)
      (return (call.trait Eq eq av bv))))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box u64) (field value (const u64 5))))
    (let b (make (Box u64) (field value (const u64 5))))
    (if (call.trait Eq eq a b) (println "san-ok") (println "bad"))
    (return (const u32 0))))
''')
    r = run(["check", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized compiler check failed", r.stdout, r.stderr)
    r = run(["run", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run", r.stderr)
    if r.returncode != 0 or r.stdout != b"san-ok\n0\n":
        fail("sanitized compiler run mismatch", r.stdout, r.stderr)
    r = run(["lower", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower", r.stderr)
    if r.returncode != 0 or b"anlir 1" not in r.stdout:
        fail("sanitized compiler lower failed", r.stdout, r.stderr)
    bad = TMP / "neg_missing_bound_impl" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized negative", r.stderr)
    if r.returncode == 0 or b"E_TRAIT_BOUND" not in r.stderr:
        fail("sanitized compiler negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 4


def main():
    test_positive()
    test_negative()
    test_anh_contract()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GENERIC_OK: {PAIR_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CONTRACT_COUNT} contract "
          f"checks, {SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits generic smoke ok")


if __name__ == "__main__":
    main()
