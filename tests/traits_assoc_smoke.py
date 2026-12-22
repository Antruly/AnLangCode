#!/usr/bin/env python3
"""BA-005 associated type vertical-slice smoke test.

Covers:
- trait `(assoc type NAME)` declarations and impl `(assoc type NAME TYPE)`
  bindings (concrete types, nested generic instances and generic impl
  type-parameter bindings);
- associated type names in trait method signatures, trait default method
  bodies and `call.trait` type checking/substitution;
- monomorphization and impl resolution of projections in generic functions
  and generic impl default methods;
- coherence/orphan rules and generic blanket impl judgments unchanged;
- stable diagnostics (`E_TRAIT_METHOD`, `E_IMPL_CONFLICT`, `E_TYPE_INVALID`,
  `E_UNKNOWN_NAME`, `E_TRAIT_BOUND`, `E_UNSUPPORTED`; associated constants
  moved to the separate traits_const_smoke slice while empty GAT parameter
  lists are rejected as `E_TYPE_INVALID associated type type-params must not
  be empty` and legacy `(super ...)` forms stay `E_UNSUPPORTED`; concrete and
  generic GAT support lives in traits_gat_smoke/traits_gat_generic_smoke) with
  `--json` and command/artifact consistency;
- `.anl`, `.anlir`, import expansion and `.anh` optional contracts (trait-free
  output unchanged/byte-deterministic);
- interpreter vs LLVM native parity, deterministic trait-erased IR and
  ASan/LSan checks with both the sanitized compiler and native binaries.
Prints TRAITS_ASSOC_OK on success.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make traits-assoc-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-assoc-"))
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
    ll1 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".1.ll")
    ll2 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".2.ll")
    for ll in (ll1, ll2):
        rl = run(["emit-llvm", path, ll])
        if rl.returncode != 0 or rl.stderr:
            fail(f"{label}: emit-llvm failed", rl.stdout, rl.stderr)
    t1 = ll1.read_text(encoding="utf-8", errors="replace")
    t2 = ll2.read_text(encoding="utf-8", errors="replace")
    if t1 != t2:
        fail(f"{label}: emit-llvm not deterministic")
    for needle in ("call.trait", "vtable", "assoc-type", "assoc type"):
        if needle in t1:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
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
                isinstance(obj.get("column"), int) and
                (message_substr is None or
                 message_substr in (obj.get("message") or ""))):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def expect_command_matrix(label, path, code, rule, message_substr):
    global NEG_COUNT
    for cmd in ("parse", "check", "run"):
        r = run([cmd, path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{label}/{cmd}: expected rejection", text)
        first = text.splitlines()[0] if text.splitlines() else ""
        if code not in first or f"[{rule}]" not in first:
            fail(f"{label}/{cmd}: wrong diagnostic", text)
        if message_substr not in text:
            fail(f"{label}/{cmd}: missing message", text)
        if cmd == "run" and r.stdout:
            fail(f"{label}/run: unexpected stdout", r.stdout)
        NEG_COUNT += 1
    ll = TMP / (label.replace(".", "_") + ".neg.ll")
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text or ll.exists():
        fail(f"{label}/emit-llvm: expected unified rejection", text)
    NEG_COUNT += 1
    exe = TMP / (label.replace(".", "_") + ".neg.bin")
    r = run(["build", path, "-o", exe, "--force"])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text or exe.exists():
        fail(f"{label}/build: expected unified rejection", text)
    NEG_COUNT += 1


def test_positive():
    # Concrete impl association binding replaces trait method signature and
    # call.trait argument/return types.
    p = write_src("basic", '''(anl 1
  (module smoke.assoc_basic)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn take (params (c Self) (x Item)) (ret bool) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn take (params (c u64) (x u64)) (ret bool) (effects)
      (return (eq c x))))
  (impl Container bool
    (assoc type Item u64)
    (fn first (params (c bool)) (ret u64) (effects)
      (if c (return (const u64 1)) (return (const u64 0))))
    (fn take (params (c bool) (x u64)) (ret bool) (effects)
      (if c (return (eq x (const u64 1))) (return (eq x (const u64 0))))))
  (fn main (params) (ret u32) (effects io)
    (let a (call.trait (Container u64) first (const u64 7)))
    (println a)
    (if (call.trait (Container u64) take (const u64 7) (const u64 7))
      (println "u64-same") (println "bad"))
    (let b (call.trait (Container bool) first (const bool true)))
    (println b)
    (if (call.trait (Container bool) take (const bool true) (const u64 1))
      (println "bool-same") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("basic_concrete_assoc", p, b"7\nu64-same\n1\nbool-same\n")

    # Multiple associated types, nested generic instance binding and nested
    # generic application in trait method signatures.
    p = write_src("nested_generic", '''(anl 1
  (module smoke.assoc_nested)
  (type struct Box (type-params (T)) (field value T))
  (trait Convert
    (assoc type In)
    (assoc type Out)
    (fn convert (params (c Self) (x In)) (ret Out) (effects))
    (fn same (params (c Self) (x In) (y In)) (ret bool) (effects)))
  (impl Convert u64
    (assoc type In u64)
    (assoc type Out bool)
    (fn convert (params (c u64) (x u64)) (ret bool) (effects)
      (return (eq c x)))
    (fn same (params (c u64) (x u64) (y u64)) (ret bool) (effects)
      (return (eq x y))))
  (trait Boxed
    (assoc type Item)
    (fn boxit (params (x Item)) (ret (Box Item)) (effects)))
  (impl Boxed u64
    (assoc type Item u64)
    (fn boxit (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (trait Wrap
    (assoc type Item)
    (fn wrap (params (x Self)) (ret Item) (effects)))
  (impl Wrap u64
    (assoc type Item (Box u64))
    (fn wrap (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait (Convert u64) convert (const u64 3) (const u64 3))
      (println "convert-ok") (println "bad"))
    (if (call.trait (Convert u64) same (const u64 0) (const u64 4) (const u64 5))
      (println "bad") (println "same-ne"))
    (let b (call.trait (Boxed u64) boxit (const u64 9)))
    (println (get b value))
    (drop b)
    (let w (call.trait (Wrap u64) wrap (const u64 21)))
    (println (get w value))
    (drop w)
    (return (const u32 0))))
''')
    check_dual("multiple_nested_assoc", p,
               b"convert-ok\nsame-ne\n9\n21\n")

    # Default trait method using its own associated type, omitted by impl.
    p = write_src("default_body", '''(anl 1
  (module smoke.assoc_default)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn second (params (c Self)) (ret Item) (effects)
      (return (call.trait (Container Self) first c))))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) second (const u64 33)))
    (println x)
    (return (const u32 0))))
''')
    check_dual("default_method_assoc", p, b"33\n")

    # Generic impl binding using an impl type parameter, default method
    # instantiated per concrete receiver, and nested generic binding.
    p = write_src("generic_impl", '''(anl 1
  (module smoke.assoc_gen_impl)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn second (params (c Self)) (ret Item) (effects)
      (return (call.trait (Container Self) first c))))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item T)
    (fn first (params (c (Box T))) (ret T) (effects)
      (let v (get c value))
      (drop c)
      (return v)))
  (trait Nest
    (assoc type Item)
    (fn unbox (params (c Self)) (ret Item) (effects)))
  (impl (type-params (T)) Nest (Box T)
    (assoc type Item (Box T))
    (fn unbox (params (c (Box T))) (ret (Box T)) (effects)
      (return c)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 11))))
    (println (call.trait (Container (Box u64)) second b))
    (let b2 (make (Box u64) (field value (const u64 44))))
    (let inner (call.trait (Nest (Box u64)) unbox b2))
    (println (get inner value))
    (drop inner)
    (return (const u32 0))))
''')
    check_dual("generic_impl_assoc", p, b"11\n44\n")

    # Generic function with a bound uses associated type projections as locals
    # and as arguments to another trait method.
    p = write_src("generic_projection", '''(anl 1
  (module smoke.assoc_proj)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn take (params (c Self) (x Item)) (ret bool) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn take (params (c u64) (x u64)) (ret bool) (effects)
      (return (eq c x))))
  (fn use_item (type-params (T)) (bounds (Container T))
    (params (a T) (b T)) (ret bool) (effects)
    (let x (call.trait Container first a))
    (return (call.trait Container take b x)))
  (fn main (params) (ret u32) (effects io)
    (if (call (inst use_item u64) (const u64 5) (const u64 5))
      (println "proj-ok") (println "bad"))
    (if (call (inst use_item u64) (const u64 5) (const u64 6))
      (println "bad") (println "proj-ne"))
    (return (const u32 0))))
''')
    check_dual("generic_function_projection", p, b"proj-ok\nproj-ne\n")

    # Impl override of a defaulted method using associated types, and a
    # method-less trait with an associated binding (boundary case).
    p = write_src("override_and_marker", '''(anl 1
  (module smoke.assoc_override)
  (trait Convert
    (assoc type Out)
    (fn to (params (x Self)) (ret Out) (effects))
    (fn twice (params (x Self)) (ret Out) (effects)
      (return (call.trait (Convert Self) to x))))
  (impl Convert u64
    (assoc type Out bool)
    (fn to (params (x u64)) (ret bool) (effects)
      (return (eq x (const u64 8))))
    (fn twice (params (x u64)) (ret bool) (effects)
      (return (eq (eq x (const u64 8)) (const bool true)))))
  (trait Marker (assoc type Item))
  (impl Marker u32 (assoc type Item u64))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait (Convert u64) to (const u64 8))
      (println "to-ok") (println "bad"))
    (if (call.trait (Convert u64) twice (const u64 8))
      (println "override-ok") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("override_and_marker", p, b"to-ok\noverride-ok\n")

    # GAT with a non-empty parameter list coexists with a zero-arity
    # associated type; concrete impl projection resolves on both backends.
    p = write_src("gat_positive", '''(anl 1
  (module smoke.assoc_gat_positive)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item)
    (assoc type Wrap (type-params (T)))
    (fn first (params (c Self)) (ret Item) (effects))
    (fn wrap (params (c Self) (x (Wrap u64))) (ret u64) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (assoc type Wrap (type-params (U)) (Box U))
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn wrap (params (c u64) (x (Box u64))) (ret u64) (effects)
      (let v (get x value))
      (drop x)
      (return (add c v))))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Container u64) first (const u64 4)))
    (let b (make (Box u64) (field value (const u64 6))))
    (println (call.trait (Container u64) wrap (const u64 3) b))
    (return (const u32 0))))
''')
    check_dual("positive_gat_empty_boundary", p, b"4\n9\n")

    # Cross-module import expansion preserves associated declarations,
    # generic impl bindings, default bodies and generic projections.
    d = TMP / "imported"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.assoc_imp_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn take (params (c Self) (x Item)) (ret bool) (effects))
    (fn second (params (c Self)) (ret Item) (effects)
      (return (call.trait (Container Self) first c))))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item T)
    (fn first (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v))
    (fn take (params (c (Box T)) (x T)) (ret bool) (effects)
      (let v (get c value)) (drop c) (return (eq v x))))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn take (params (c u64) (x u64)) (ret bool) (effects)
      (return (eq c x))))
  (fn both (type-params (T)) (bounds (Container T))
    (params (a T) (b T)) (ret bool) (effects)
    (let x (call.trait Container first a))
    (return (call.trait Container take b x)))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.assoc_imp_main)
  (import "lib.anl" (only Container Box both lib_ok))
  (fn main (params) (ret u32) (effects io)
    (let a (make (Box u64) (field value (const u64 8))))
    (let b (make (Box u64) (field value (const u64 8))))
    (if (call (inst both (Box u64)) a b) (println "imp-box-ok") (println "bad"))
    (let c (make (Box u64) (field value (const u64 9))))
    (let e (make (Box u64) (field value (const u64 10))))
    (if (call (inst both (Box u64)) c e) (println "bad") (println "imp-box-ne"))
    (let u (call.trait (Container u64) second (const u64 12)))
    (println u)
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("cross_module_assoc", main, b"imp-box-ok\nimp-box-ne\n12\n")

    # .anlir round-trip: lowered Core keeps assoc declarations/bindings and runs
    # identically through interpreter and native backend.
    core_src = '''(anl 1
  (module smoke.assoc_core)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects)))
  (impl Container u64
    (assoc type Item bool)
    (fn first (params (c u64)) (ret bool) (effects)
      (return (eq c (const u64 0)))))
  (fn main (params) (ret u32) (effects io)
    (if (call.trait (Container u64) first (const u64 0))
      (println "core-assoc-ok") (println "bad"))
    (return (const u32 0))))
'''
    p = write_src("core_src", core_src)
    rl = run(["lower", p])
    if rl.returncode != 0:
        fail("lower assoc source failed", rl.stdout, rl.stderr)
    lower_text = rl.stdout.decode("utf-8", "replace")
    for needle in ("(assoc type Item)", "(assoc type Item bool)"):
        if needle not in lower_text:
            fail(f"lowered Core missing {needle!r}", lower_text)
    core_path = TMP / "core_roundtrip.anlir"
    core_path.write_bytes(rl.stdout)
    check_dual("anlir_roundtrip", core_path, b"core-assoc-ok\n")


def test_negative():
    cases = [
        ("missing_binding", "E_TRAIT_METHOD",
         "impl Tr u64 is missing associated type Item", "TYPE", '''(anl 1
  (module smoke.assoc_missing)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_binding", "E_IMPL_CONFLICT",
         "conflicting associated type Item in impl Tr u64", "TYPE", '''(anl 1
  (module smoke.assoc_dup)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item u64) (assoc type Item bool)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("extra_binding", "E_TRAIT_METHOD",
         "impl Tr u64 has extra associated type Nope", "TYPE", '''(anl 1
  (module smoke.assoc_extra)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item u64) (assoc type Nope bool)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("invalid_binding_ref", "E_TYPE_INVALID",
         "impl associated type binding must be a concrete non-region type",
         "TYPE", '''(anl 1
  (module smoke.assoc_badbind)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item (ref r u64))
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("binding_128bit", "E_UNSUPPORTED",
         "128-bit integer types (i128/u128) are not supported", "TYPE", '''(anl 1
  (module smoke.assoc_i128)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item u128)
    (fn get (params (c u64)) (ret u128) (effects) (return (const u128 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("binding_unknown_type", "E_UNKNOWN_NAME",
         "unknown type Nope", "NAME", '''(anl 1
  (module smoke.assoc_unknownbind)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item Nope)
    (fn get (params (c u64)) (ret Nope) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_binding", "E_TYPE_INVALID",
         "impl associated type binding must be (assoc type NAME TYPE)", "TYPE",
         '''(anl 1
  (module smoke.assoc_malformed)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("signature_mismatch", "E_TRAIT_METHOD",
         "method get has incompatible signature", "TYPE", '''(anl 1
  (module smoke.assoc_sig)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item bool)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unknown_assoc_in_trait", "E_UNKNOWN_NAME",
         "unknown type Missing", "NAME", '''(anl 1
  (module smoke.assoc_unknownsig)
  (trait Tr (fn get (params (c Self)) (ret Missing) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("assoc_outside_scope", "E_UNKNOWN_NAME",
         "unknown type Item", "NAME", '''(anl 1
  (module smoke.assoc_scope)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (fn main (params (x Item)) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_assoc_decl", "E_DUPLICATE_NAME",
         "duplicate associated type Item", "NAME", '''(anl 1
  (module smoke.assoc_dupdecl)
  (trait Tr (assoc type Item) (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("assoc_primitive_name", "E_TYPE_INVALID",
         "collides with a primitive type", "TYPE", '''(anl 1
  (module smoke.assoc_prim)
  (trait Tr (assoc type u64) (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("no_impl_call", "E_TRAIT_BOUND",
         "no impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.assoc_noimpl)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Tr u64) get (const u64 1)))
    (println x)
    (return (const u32 0))))'''),
        ("no_impl_projection_instance", "E_TRAIT_BOUND",
         "no impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.assoc_noimplgen)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (fn use (type-params (T)) (bounds (Tr T))
    (params (a T)) (ret bool) (effects)
    (let x (call.trait Tr get a))
    (return (eq x x)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst use u64) (const u64 1)))
    (return (const u32 0))))'''),
        ("coherence_conflict", "E_IMPL_CONFLICT",
         "conflicting impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.assoc_coherence)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (impl Tr u64 (assoc type Item bool)
    (fn get (params (c u64)) (ret bool) (effects) (return (const bool true))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("generic_coherence_overlap", "E_IMPL_CONFLICT",
         "conflicting impl of trait Tr for type", "TYPE", '''(anl 1
  (module smoke.assoc_gencoh)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item T)
    (fn get (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v)))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item u64)
    (fn get (params (c (Box T))) (ret u64) (effects)
      (drop c) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_assoc_const", "E_TYPE_INVALID",
         "associated const declaration must be (assoc const NAME TYPE VALUE)",
         "TYPE", '''(anl 1
  (module smoke.assoc_const)
  (trait Tr (assoc const N u64)
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("assoc_gat_empty_params", "E_TYPE_INVALID",
         "associated type type-params must not be empty", "TYPE",
         '''(anl 1
  (module smoke.assoc_gat)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("assoc_supertrait", "E_UNSUPPORTED",
         "supertraits are not supported in this version", "TYPE", '''(anl 1
  (module smoke.assoc_super)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr (super Base) (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("old_assoc_item_rejected", "E_UNSUPPORTED",
         "trait associated items are not supported", "TYPE", '''(anl 1
  (module smoke.assoc_old)
  (trait Tr (type Item u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        p = write_src("neg_" + label, src)
        expect_diag(label, p, code, msg, rule)

    # Orphan rule stays unchanged for generic/blanket impls with assoc bindings.
    d = TMP / "orphan_neg"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.assoc_orph_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Foreign (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    bare = d / "bare.anl"
    bare.write_text('''(anl 1
  (module smoke.assoc_orph_bare)
  (import "lib.anl" (only Foreign Box lib_ok))
  (impl (type-params (T)) Foreign T
    (assoc type Item u64)
    (fn get (params (c T)) (ret u64) (effects) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_bare_assoc", bare, "E_ORPHAN_IMPL",
                "orphan impl of trait", "TYPE")
    box = d / "box.anl"
    box.write_text('''(anl 1
  (module smoke.assoc_orph_box)
  (import "lib.anl" (only Foreign Box lib_ok))
  (impl (type-params (T)) Foreign (Box T)
    (assoc type Item T)
    (fn get (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_foreign_box_assoc", box, "E_ORPHAN_IMPL",
                "orphan impl of trait", "TYPE")

    # Core .anlir parser/checker rejects missing assoc binding and accepts valid
    # .anlir through the negative/positive paths.
    core_neg = write_src("core_neg", '''(anlir 1
  (module smoke.assoc_core_neg)
  (types
    (trait Tr
      (assoc type Item)
      (fn get (params (c Self)) (ret Item) (effects)))
    (impl Tr u64
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_missing_binding", core_neg, "E_TRAIT_METHOD",
                "impl Tr u64 is missing associated type Item", "TYPE")

    core_extra = write_src("core_extra", '''(anlir 1
  (module smoke.assoc_core_extra)
  (types
    (trait Tr
      (assoc type Item)
      (fn get (params (c Self)) (ret Item) (effects)))
    (impl Tr u64
      (assoc type Item u64)
      (assoc type Nope bool)
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_extra_binding", core_extra, "E_TRAIT_METHOD",
                "impl Tr u64 has extra associated type Nope", "TYPE")

    # Command/artifact consistency for an assoc diagnostic.
    p = write_src("command_neg", '''(anl 1
  (module smoke.assoc_cmd)
  (trait Tr (assoc type Item) (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    expect_command_matrix("command_neg", p, "E_TRAIT_METHOD", "TYPE",
                          "is missing associated type Item")


def test_anh_contract():
    global CONTRACT_COUNT
    d = TMP / "anh_assoc"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.assoc_anh_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn second (params (c Self)) (ret Item) (effects)
      (return (call.trait (Container Self) first c))))
  (impl Container bool
    (assoc type Item bool)
    (fn first (params (c bool)) (ret bool) (effects) (return c)))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item T)
    (fn first (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v)))
  (fn helper (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    anh1 = d / "lib.anh"
    anh2 = d / "lib2.anh"
    for out in (anh1, anh2):
        r = run(["anh", lib, "-o", out])
        if r.returncode != 0 or r.stderr:
            fail("assoc anh generation failed", r.stdout, r.stderr)
    if anh1.read_bytes() != anh2.read_bytes():
        fail("assoc anh output is not deterministic")
    text = anh1.read_text()
    for needle in ("(traits", "(impls", "(assoc type Item)",
                   "(impl Container bool (assoc type Item bool)",
                   "(impl (type-params (T)) Container (Box T) (assoc type Item T)",
                   "(fn second"):
        if needle not in text:
            fail(f"assoc anh missing {needle!r}", text)
    r = run(["anh", "--check", anh1, lib])
    if r.returncode != 0 or b"anh check ok: smoke.assoc_anh_lib" not in r.stdout:
        fail("anh --check failed for assoc source", r.stdout, r.stderr)
    CONTRACT_COUNT += 1

    # Changing only an impl method body does not alter the contract.
    body_changed = d / "lib_body_changed.anl"
    body_changed.write_text(lib.read_text().replace(
        "(return c)))", "(return c)))", 1), encoding="utf-8")
    r = run(["anh", "--check", anh1, body_changed])
    if r.returncode != 0:
        fail("anh --check reacted to identical assoc impl body",
             r.stderr.decode("utf-8", "replace"))
    CONTRACT_COUNT += 1

    # Changing an associated type binding is detected.
    binding_changed = d / "lib_binding_changed.anl"
    changed = lib.read_text().replace(
        "(impl Container bool\n    (assoc type Item bool)\n    (fn first (params (c bool)) (ret bool)",
        "(impl Container bool\n    (assoc type Item u64)\n    (fn first (params (c bool)) (ret u64)", 1)
    changed = changed.replace(
        "(fn first (params (c bool)) (ret u64) (effects) (return c)))",
        "(fn first (params (c bool)) (ret u64) (effects) (return (const u64 3))))", 1)
    binding_changed.write_text(changed, encoding="utf-8")
    r = run(["anh", "--check", anh1, binding_changed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "impl" not in err:
        fail("anh --check missed associated type binding change", err)
    CONTRACT_COUNT += 1

    # Trait-free .anh output has no traits/impls/assoc sections and is
    # byte-deterministic.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    r1 = run(["anh", hello])
    r2 = run(["anh", hello])
    if r1.returncode != 0 or r1.stdout != r2.stdout:
        fail("trait-free anh failed/non-deterministic", r1.stderr)
    if (b"(traits" in r1.stdout or b"(impls" in r1.stdout or
            b"assoc type" in r1.stdout):
        fail("trait-free .anh gained trait/assoc sections", r1.stdout)
    CONTRACT_COUNT += 1

    # Native ABI still rejects public trait/impl declarations.
    r = run(["anh", "--native", lib])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "public trait" not in err:
        fail("native .anh accepted public assoc trait", r.stdout, r.stderr)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    ok = write_src("san_ok", '''(anl 1
  (module smoke.assoc_san)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn second (params (c Self)) (ret Item) (effects)
      (return (call.trait (Container Self) first c))))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item T)
    (fn first (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 5))))
    (println (call.trait (Container (Box u64)) second b))
    (return (const u32 0))))
''')
    r = run(["check", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized compiler check failed", r.stdout, r.stderr)
    r = run(["run", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run", r.stderr)
    if r.returncode != 0 or r.stdout != b"5\n0\n":
        fail("sanitized compiler run mismatch", r.stdout, r.stderr)
    r = run(["lower", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower", r.stderr)
    if r.returncode != 0 or b"(assoc type Item T)" not in r.stdout:
        fail("sanitized compiler lower failed", r.stdout, r.stderr)
    bad = TMP / "neg_missing_binding" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized negative", r.stderr)
    if r.returncode == 0 or b"E_TRAIT_METHOD" not in r.stderr:
        fail("sanitized compiler negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 4


def main():
    test_positive()
    test_negative()
    test_anh_contract()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_ASSOC_OK: {PAIR_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CONTRACT_COUNT} contract "
          f"checks, {SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits associated type smoke ok")


if __name__ == "__main__":
    main()
