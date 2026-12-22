#!/usr/bin/env python3
"""BA-005 associated constant vertical-slice smoke test.

Covers:
- trait `(assoc const NAME TYPE VALUE)` declarations (integer scalar types,
  pure integer literal / existing const combinations) and impl
  `(assoc const NAME VALUE)` bindings (unique per declared constant, required
  for every impl, generic impl templates included);
- access form `(const.trait (TRAIT TYPE) NAME)` lowered to Core
  `(assoc-const TRAIT ITEM TYPE)` and statically resolved to a concrete Core
  `(const TYPE LITERAL)` during monomorphization;
- associated constant values in concrete impl methods, trait default method
  bodies and generic function projections with bounds;
- stable diagnostics (`E_TRAIT_METHOD`, `E_IMPL_CONFLICT`, `E_TYPE_INVALID`,
  `E_DUPLICATE_NAME`, `E_UNKNOWN_NAME`, `E_TRAIT_BOUND`, `E_UNSUPPORTED`) with
  `--json` and command/artifact consistency;
- `.anl`, `.anlir`, cross-module import expansion and `.anh` optional contracts
  (trait-free output unchanged/byte-deterministic);
- interpreter vs LLVM native parity, deterministic trait-erased IR and
  ASan/LSan checks with both the sanitized compiler and native binaries;
- empty GAT parameter lists are rejected as `E_TYPE_INVALID associated type
  type-params must not be empty`, and legacy supertraits remain rejected as
  `E_UNSUPPORTED` (concrete and generic GAT support is covered by
  traits_gat_smoke/traits_gat_generic_smoke/traits_gat_7d_smoke).
Prints TRAITS_CONST_OK on success.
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
    raise SystemExit("sanitized anlangc missing; run make traits-const-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-const-"))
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
    for needle in ("call.trait", "vtable", "assoc-type", "assoc-const",
                   "assoc type", "assoc const"):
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
    r = run(["native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{label}/native-run: expected unified rejection", text)
    NEG_COUNT += 1


def test_positive():
    # Concrete impl binding accessed from main, impl method and a trait default
    # method; the trait declaration value is preserved but the impl binding is
    # authoritative.
    p = write_src("basic", '''(anl 1
  (module smoke.const_basic)
  (trait Limits
    (assoc const BASE u64 (const u64 10))
    (assoc const EXTRA u64 (const u64 1))
    (fn scaled (params (c Self)) (ret u64) (effects))
    (fn boosted (params (c Self)) (ret u64) (effects)
      (return (add (call.trait (Limits Self) scaled c)
                   (const.trait (Limits Self) EXTRA)))))
  (impl Limits u64
    (assoc const BASE 7)
    (assoc const EXTRA 3)
    (fn scaled (params (c u64)) (ret u64) (effects)
      (return (add c (const.trait (Limits u64) BASE)))))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Limits u64) BASE))
    (println (const.trait (Limits u64) EXTRA))
    (println (call.trait (Limits u64) scaled (const u64 5)))
    (println (call.trait (Limits u64) boosted (const u64 5)))
    (return (const u32 0))))
''')
    check_dual("basic_concrete_assoc_const", p, b"7\n3\n12\n15\n")

    # Multiple associated constants with different integer widths/signedness,
    # existing const expressions and boundary literal values, plus multiple
    # impls of the same trait.
    p = write_src("widths_boundaries", '''(anl 1
  (module smoke.const_widths)
  (const BASE u32 (const u32 40))
  (trait Bounds
    (assoc const SMALL u8 (const u8 1))
    (assoc const SIGNED i32 (const i32 -1))
    (assoc const BIG u64 (const u64 0))
    (assoc const COMPUTED u32 (add BASE (const u32 2)))
    (fn peek (params (c Self)) (ret u64) (effects)))
  (impl Bounds u64
    (assoc const SMALL 255)
    (assoc const SIGNED -128)
    (assoc const BIG 18446744073709551615)
    (assoc const COMPUTED (add BASE (const u32 9)))
    (fn peek (params (c u64)) (ret u64) (effects)
      (return (const.trait (Bounds u64) BIG))))
  (impl Bounds bool
    (assoc const SMALL 0)
    (assoc const SIGNED 0)
    (assoc const BIG 42)
    (assoc const COMPUTED (const u32 3))
    (fn peek (params (c bool)) (ret u64) (effects)
      (if c (return (const.trait (Bounds bool) BIG))
            (return (const u64 0)))))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Bounds u64) SMALL))
    (println (const.trait (Bounds u64) SIGNED))
    (println (const.trait (Bounds u64) BIG))
    (println (const.trait (Bounds u64) COMPUTED))
    (println (call.trait (Bounds u64) peek (const u64 0)))
    (println (call.trait (Bounds bool) peek (const bool true)))
    (println (const.trait (Bounds bool) COMPUTED))
    (return (const u32 0))))
''')
    check_dual("widths_and_boundaries", p,
               b"255\n-128\n18446744073709551615\n49\n18446744073709551615\n"
               b"42\n3\n")

    # Generic impl template binding and generic function projection through a
    # trait bound; impl method accesses its own associated constant.
    p = write_src("generic_projection", '''(anl 1
  (module smoke.const_generic)
  (type struct Box (type-params (T)) (field value T))
  (trait Counted
    (assoc const N u64 (const u64 1))
    (fn val (params (c Self)) (ret u64) (effects)))
  (impl (type-params (T)) Counted (Box T)
    (assoc const N 9)
    (fn val (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v)
      (return (const.trait (Counted (Box T)) N))))
  (fn total (type-params (T)) (bounds (Counted T))
    (params (a T)) (ret u64) (effects)
    (let n (const.trait (Counted T) N))
    (let v (call.trait Counted val a))
    (return (add n v)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 3))))
    (println (call (inst total (Box u64)) b))
    (let b2 (make (Box u64) (field value (const u64 4))))
    (println (const.trait (Counted (Box u64)) N))
    (println (call.trait (Counted (Box u64)) val b2))
    (return (const u32 0))))
''')
    check_dual("generic_impl_function_projection", p, b"18\n9\n9\n")

    # Associated constant-only trait (no methods) and const access inside
    # if/let bindings; also validates const.trait type assignment.
    p = write_src("marker_const", '''(anl 1
  (module smoke.const_marker)
  (trait Marker
    (assoc const TAG u32 (const u32 0)))
  (impl Marker u64
    (assoc const TAG 77))
  (fn main (params) (ret u32) (effects io)
    (let tag (const.trait (Marker u64) TAG))
    (if (eq tag (const u32 77))
      (println "tag-ok") (println "bad"))
    (return (const u32 0))))
''')
    check_dual("marker_const_only_trait", p, b"tag-ok\n")

    # Cross-module import expansion preserves associated const declarations,
    # impl bindings, trait default bodies, generic projections and const
    # expressions.
    d = TMP / "imported"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.cconst_imp_lib)
  (const BONUS u64 (const u64 2))
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc const LIMIT u64 (add BONUS (const u64 3)))
    (fn first (params (c Self)) (ret u64) (effects))
    (fn second (params (c Self)) (ret u64) (effects)
      (return (add (call.trait (Container Self) first c)
                   (const.trait (Container Self) LIMIT)))))
  (impl (type-params (T)) Container (Box T)
    (assoc const LIMIT (add BONUS (const u64 5)))
    (fn first (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v)
      (return (const.trait (Container (Box T)) LIMIT))))
  (impl Container u64
    (assoc const LIMIT 12)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (fn both (type-params (T)) (bounds (Container T))
    (params (a T)) (ret u64) (effects)
    (let x (call.trait Container first a))
    (return (add x (const.trait (Container T) LIMIT))))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.cconst_imp_main)
  (import "lib.anl" (only Container Box both lib_ok))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Container u64) LIMIT))
    (let b (make (Box u64) (field value (const u64 6))))
    (println (call (inst both (Box u64)) b))
    (let b2 (make (Box u64) (field value (const u64 6))))
    (println (call.trait (Container (Box u64)) second b2))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("cross_module_assoc_const", main, b"12\n14\n14\n")

    # GAT projection and associated constant coexist on one trait and resolve
    # statically in both interpreter and native backends.
    p = write_src("gat_const_coexist", '''(anl 1
  (module smoke.const_gat_coexist)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 1))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn getn (params (c Self)) (ret u64) (effects)
      (return (add (const.trait (Tr Self) N) (const u64 1)))))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (assoc const N 4)
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x))))
    (fn getn (params (c u64)) (ret u64) (effects)
      (let v (const.trait (Tr u64) N))
      (drop c)
      (return (add v (const u64 1)))))
  (fn main (params) (ret u32) (effects io)
    (let b (call.trait (Tr u64) make (const u64 7)))
    (println (get b value))
    (drop b)
    (println (call.trait (Tr u64) getn (const u64 0)))
    (return (const u32 0))))
''')
    check_dual("gat_and_assoc_const_coexist", p, b"7\n5\n")

    # .anlir round-trip: lowered Core keeps assoc const declarations/bindings
    # and resolves (assoc-const ...) into concrete const instructions.
    core_src = '''(anl 1
  (module smoke.const_core)
  (trait Limits
    (assoc const BASE u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Limits u64
    (assoc const BASE 44)
    (fn get (params (c u64)) (ret u64) (effects)
      (return (const.trait (Limits u64) BASE))))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Limits u64) BASE))
    (println (call.trait (Limits u64) get (const u64 0)))
    (return (const u32 0))))
'''
    p = write_src("core_src", core_src)
    rl = run(["lower", p])
    if rl.returncode != 0:
        fail("lower assoc const source failed", rl.stdout, rl.stderr)
    lower_text = rl.stdout.decode("utf-8", "replace")
    for needle in ("(assoc const BASE u64 (const u64 1))",
                   "(assoc const BASE (const u64 44))",
                   "(assoc-const Limits BASE u64)"):
        if needle not in lower_text:
            fail(f"lowered Core missing {needle!r}", lower_text)
    core_path = TMP / "core_roundtrip.anlir"
    core_path.write_bytes(rl.stdout)
    check_dual("anlir_roundtrip", core_path, b"44\n44\n")

    # Hand-written .anlir with bare literal and (const TYPE LITERAL) values.
    core_hand = write_src("core_hand", '''(anlir 1
  (module smoke.const_core_hand)
  (types
    (trait Limits
      (assoc const A u64 (const u64 5))
      (assoc const B i32 (const i32 -7))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Limits u64
      (assoc const A 8)
      (assoc const B (const i32 -9))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (assoc-const Limits A u64)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects io)
      (blocks
        (block @entry
          (let %0 (const u64 1))
          (let %1 (call.trait (Limits u64) get %0))
          (print %1)
          (let %2 (const unit))
          (let %3 (const u64 2))
          (print %3)
          (let %4 (const unit))
          (let %5 (assoc-const Limits B u64))
          (print %5)
          (let %6 (const unit))
          (let %7 (const u32 0))
          (return %7))))))
''', filename="main.anlir")
    check_dual("anlir_handwritten", core_hand, b"82-9")


def test_negative():
    cases = [
        ("missing_binding", "E_TRAIT_METHOD",
         "impl Tr u64 is missing associated const N", "TYPE", '''(anl 1
  (module smoke.ac_missing)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("extra_binding", "E_TRAIT_METHOD",
         "impl Tr u64 has extra associated const X", "TYPE", '''(anl 1
  (module smoke.ac_extra)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N 1) (assoc const X 2)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_binding", "E_IMPL_CONFLICT",
         "conflicting associated const N in impl Tr u64", "TYPE", '''(anl 1
  (module smoke.ac_dup)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N 1) (assoc const N 2)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("binding_type_mismatch", "E_TYPE_INVALID",
         "impl Tr u64 associated const N value type mismatch", "TYPE", '''(anl 1
  (module smoke.ac_mismatch)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N (const u32 2))
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("binding_out_of_range", "E_TYPE_INVALID",
         "impl Tr u64 associated const N value type mismatch", "TYPE", '''(anl 1
  (module smoke.ac_range)
  (trait Tr (assoc const N u8 (const u8 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N 256)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("binding_negative_unsigned", "E_TYPE_INVALID",
         "impl Tr u64 associated const N value type mismatch", "TYPE", '''(anl 1
  (module smoke.ac_negu)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N -1)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("trait_value_mismatch", "E_TYPE_INVALID",
         "associated const N value type mismatch", "TYPE", '''(anl 1
  (module smoke.ac_traitmismatch)
  (trait Tr (assoc const N u64 (const bool true))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("invalid_const_type_bool", "E_TYPE_INVALID",
         "associated constant type must be an integer scalar type", "TYPE",
         '''(anl 1
  (module smoke.ac_badtype)
  (trait Tr (assoc const N bool (const bool true))
    (fn get (params (c Self)) (ret bool) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("invalid_const_type_float", "E_TYPE_INVALID",
         "associated constant type must be an integer scalar type", "TYPE",
         '''(anl 1
  (module smoke.ac_badtype2)
  (trait Tr (assoc const N f64 (const f64 1))
    (fn get (params (c Self)) (ret f64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("const_type_128bit", "E_UNSUPPORTED",
         "128-bit integer types (i128/u128) are not supported", "TYPE",
         '''(anl 1
  (module smoke.ac_i128)
  (trait Tr (assoc const N u128 (const u128 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("const_type_unknown", "E_UNKNOWN_NAME", "unknown type Nope", "NAME",
         '''(anl 1
  (module smoke.ac_unknown_type)
  (trait Tr (assoc const N Nope (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_trait_decl", "E_TYPE_INVALID",
         "associated const declaration must be (assoc const NAME TYPE VALUE)",
         "TYPE", '''(anl 1
  (module smoke.ac_malformed)
  (trait Tr (assoc const N u64)
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_impl_binding", "E_TYPE_INVALID",
         "impl associated const binding must be (assoc const NAME VALUE)",
         "TYPE", '''(anl 1
  (module smoke.ac_malformed_impl)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_trait_const", "E_DUPLICATE_NAME",
         "duplicate associated const N", "NAME", '''(anl 1
  (module smoke.ac_dupdecl)
  (trait Tr (assoc const N u64 (const u64 1))
            (assoc const N u64 (const u64 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("const_conflicts_with_assoc_type", "E_DUPLICATE_NAME",
         "duplicate associated const Item", "NAME", '''(anl 1
  (module smoke.ac_collide)
  (trait Tr (assoc type Item) (assoc const Item u64 (const u64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unknown_const_access", "E_UNKNOWN_NAME",
         "unknown associated const Tr.X", "NAME", '''(anl 1
  (module smoke.ac_unknown_access)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Tr u64) X))
    (return (const u32 0))))'''),
        ("unknown_trait_access", "E_UNKNOWN_NAME",
         "unknown trait Nope", "NAME", '''(anl 1
  (module smoke.ac_unknown_trait)
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Nope u64) X))
    (return (const u32 0))))'''),
        ("malformed_access_target", "E_TYPE_INVALID",
         "const.trait target must be (TRAIT TYPE)", "TYPE", '''(anl 1
  (module smoke.ac_bad_access)
  (trait Tr (assoc const N u64 (const u64 1)))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait Tr N))
    (return (const u32 0))))'''),
        ("no_impl", "E_TRAIT_BOUND",
         "no impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.ac_noimpl)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects io)
    (println (const.trait (Tr u64) N))
    (return (const u32 0))))'''),
        ("generic_missing_bound", "E_TRAIT_BOUND",
         "associated const Tr.N requires bound (Tr T)", "TYPE", '''(anl 1
  (module smoke.ac_nobound)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn use (type-params (T)) (params (a T)) (ret u64) (effects)
    (return (const.trait (Tr T) N)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("no_impl_generic_instance", "E_TRAIT_BOUND",
         "no impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.ac_noimplgen)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn use (type-params (T)) (bounds (Tr T))
    (params (a T)) (ret u64) (effects)
    (return (const.trait (Tr T) N)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst use u64) (const u64 1)))
    (return (const u32 0))))'''),
        ("coherence_conflict", "E_IMPL_CONFLICT",
         "conflicting impl of trait Tr for type u64", "TYPE", '''(anl 1
  (module smoke.ac_coherence)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (assoc const N 1)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (impl Tr u64 (assoc const N 2)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("generic_coherence_overlap", "E_IMPL_CONFLICT",
         "conflicting impl of trait Tr for type", "TYPE", '''(anl 1
  (module smoke.ac_gencoh)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl (type-params (T)) Tr (Box T) (assoc const N 1)
    (fn get (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v) (return (const u64 0))))
  (impl (type-params (T)) Tr (Box T) (assoc const N 2)
    (fn get (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("gat_empty_params_rejected", "E_TYPE_INVALID",
         "associated type type-params must not be empty", "TYPE",
         '''(anl 1
  (module smoke.ac_gat)
  (trait Tr
    (assoc type Item (type-params ()))
    (assoc const N u64 (const u64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("supertrait_still_unsupported", "E_UNSUPPORTED",
         "supertraits are not supported in this version", "TYPE", '''(anl 1
  (module smoke.ac_super)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr (super Base) (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        p = write_src("neg_" + label, src)
        expect_diag(label, p, code, msg, rule)

    # Orphan rule stays unchanged for generic/blanket impls with assoc consts.
    d = TMP / "orphan_neg"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.ac_orph_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Foreign (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    bare = d / "bare.anl"
    bare.write_text('''(anl 1
  (module smoke.ac_orph_bare)
  (import "lib.anl" (only Foreign Box lib_ok))
  (impl (type-params (T)) Foreign T (assoc const N 1)
    (fn get (params (c T)) (ret u64) (effects) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_bare_const", bare, "E_ORPHAN_IMPL",
                "orphan impl of trait", "TYPE")
    box = d / "box.anl"
    box.write_text('''(anl 1
  (module smoke.ac_orph_box)
  (import "lib.anl" (only Foreign Box lib_ok))
  (impl (type-params (T)) Foreign (Box T) (assoc const N 1)
    (fn get (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_foreign_box_const", box, "E_ORPHAN_IMPL",
                "orphan impl of trait", "TYPE")

    # Core .anlir parser/checker rejects missing/extra/duplicate/type-mismatch
    # assoc const bindings and non-const value forms.
    core_neg = write_src("core_neg", '''(anlir 1
  (module smoke.ac_core_neg)
  (types
    (trait Tr
      (assoc const N u64 (const u64 1))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Tr u64
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_missing_const_binding", core_neg, "E_TRAIT_METHOD",
                "impl Tr u64 is missing associated const N", "TYPE")

    core_extra = write_src("core_extra", '''(anlir 1
  (module smoke.ac_core_extra)
  (types
    (trait Tr
      (assoc const N u64 (const u64 1))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Tr u64
      (assoc const N (const u64 1))
      (assoc const X (const u64 2))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_extra_const_binding", core_extra, "E_TRAIT_METHOD",
                "impl Tr u64 has extra associated const X", "TYPE")

    core_dup = write_src("core_dup", '''(anlir 1
  (module smoke.ac_core_dup)
  (types
    (trait Tr
      (assoc const N u64 (const u64 1))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Tr u64
      (assoc const N (const u64 1))
      (assoc const N (const u64 2))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_dup_const_binding", core_dup, "E_IMPL_CONFLICT",
                "conflicting associated const N in impl Tr u64", "TYPE")

    core_type = write_src("core_type", '''(anlir 1
  (module smoke.ac_core_type)
  (types
    (trait Tr
      (assoc const N u64 (const u64 1))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Tr u64
      (assoc const N (const u32 2))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_const_type_mismatch", core_type, "E_TYPE_INVALID",
                "impl Tr u64 associated const N value type mismatch", "TYPE")

    core_value = write_src("core_value", '''(anlir 1
  (module smoke.ac_core_value)
  (types
    (trait Tr
      (assoc const N u64 (const u64 1))
      (fn get (params (c Self)) (ret u64) (effects)))
    (impl Tr u64
      (assoc const N (add (const u64 1) (const u64 2)))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))
''', filename="main.anlir")
    expect_diag("core_nonliteral_const_value", core_value, "E_TYPE_INVALID",
                "impl Tr u64 associated const N value type mismatch", "TYPE")

    # Command/artifact consistency for an assoc const diagnostic.
    p = write_src("command_neg", '''(anl 1
  (module smoke.ac_cmd)
  (trait Tr (assoc const N u64 (const u64 1))
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64 (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    expect_command_matrix("command_neg", p, "E_TRAIT_METHOD", "TYPE",
                          "is missing associated const N")


def test_anh_contract():
    global CONTRACT_COUNT
    d = TMP / "anh_const"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.ac_anh_lib)
  (type struct Box (type-params (T)) (field value T))
  (const BASE u64 (const u64 2))
  (trait Container
    (assoc const LIMIT u64 (add BASE (const u64 3)))
    (fn first (params (c Self)) (ret u64) (effects))
    (fn second (params (c Self)) (ret u64) (effects)
      (return (add (call.trait (Container Self) first c)
                   (const.trait (Container Self) LIMIT)))))
  (impl Container bool
    (assoc const LIMIT 5)
    (fn first (params (c bool)) (ret u64) (effects)
      (if c (return (const.trait (Container bool) LIMIT)) (return (const u64 0)))))
  (impl (type-params (T)) Container (Box T)
    (assoc const LIMIT 7)
    (fn first (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v)
      (return (const.trait (Container (Box T)) LIMIT))))
  (fn helper (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    anh1 = d / "lib.anh"
    anh2 = d / "lib2.anh"
    for out in (anh1, anh2):
        r = run(["anh", lib, "-o", out])
        if r.returncode != 0 or r.stderr:
            fail("assoc const anh generation failed", r.stdout, r.stderr)
    if anh1.read_bytes() != anh2.read_bytes():
        fail("assoc const anh output is not deterministic")
    text = anh1.read_text()
    for needle in ("(traits", "(impls",
                   "(assoc const LIMIT u64 (const u64 5))",
                   "(impl Container bool (assoc const LIMIT (const u64 5))",
                   "(impl (type-params (T)) Container (Box T) "
                   "(assoc const LIMIT (const u64 7))",
                   "(fn second"):
        if needle not in text:
            fail(f"assoc const anh missing {needle!r}", text)
    r = run(["anh", "--check", anh1, lib])
    if r.returncode != 0 or b"anh check ok: smoke.ac_anh_lib" not in r.stdout:
        fail("anh --check failed for assoc const source", r.stdout, r.stderr)
    CONTRACT_COUNT += 1

    # Changing only an impl method body does not alter the contract.
    body_changed = d / "lib_body_changed.anl"
    body_changed.write_text(lib.read_text().replace(
        "(return (const.trait (Container bool) LIMIT))",
        "(return (const u64 5))", 1), encoding="utf-8")
    r = run(["anh", "--check", anh1, body_changed])
    if r.returncode != 0:
        fail("anh --check reacted to identical assoc const impl body",
             r.stderr.decode("utf-8", "replace"))
    CONTRACT_COUNT += 1

    # Changing an impl associated const binding is detected.
    binding_changed = d / "lib_binding_changed.anl"
    binding_changed.write_text(lib.read_text().replace(
        "(impl Container bool\n    (assoc const LIMIT 5)",
        "(impl Container bool\n    (assoc const LIMIT 6)", 1),
        encoding="utf-8")
    r = run(["anh", "--check", anh1, binding_changed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "impl" not in err:
        fail("anh --check missed assoc const binding change", err)
    CONTRACT_COUNT += 1

    # Changing the trait declaration const value/type is detected.
    trait_changed = d / "lib_trait_changed.anl"
    trait_changed.write_text(lib.read_text().replace(
        "(assoc const LIMIT u64 (add BASE (const u64 3)))",
        "(assoc const LIMIT u64 (add BASE (const u64 4)))", 1),
        encoding="utf-8")
    r = run(["anh", "--check", anh1, trait_changed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "trait" not in err:
        fail("anh --check missed assoc const trait declaration change", err)
    CONTRACT_COUNT += 1

    # Trait-free .anh output has no traits/impls/assoc sections and is
    # byte-deterministic.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    r1 = run(["anh", hello])
    r2 = run(["anh", hello])
    if r1.returncode != 0 or r1.stdout != r2.stdout:
        fail("trait-free anh failed/non-deterministic", r1.stderr)
    if (b"(traits" in r1.stdout or b"(impls" in r1.stdout or
            b"assoc const" in r1.stdout or b"assoc type" in r1.stdout):
        fail("trait-free .anh gained trait/assoc const sections", r1.stdout)
    CONTRACT_COUNT += 1

    # Native ABI still rejects public trait/impl declarations.
    r = run(["anh", "--native", lib])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "public trait" not in err:
        fail("native .anh accepted public assoc const trait", r.stdout, r.stderr)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    ok = write_src("san_ok", '''(anl 1
  (module smoke.ac_san)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc const N u64 (const u64 3))
    (fn first (params (c Self)) (ret u64) (effects))
    (fn second (params (c Self)) (ret u64) (effects)
      (return (add (call.trait (Container Self) first c)
                   (const.trait (Container Self) N)))))
  (impl (type-params (T)) Container (Box T)
    (assoc const N 5)
    (fn first (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (drop v)
      (return (const.trait (Container (Box T)) N))))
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
    if r.returncode != 0 or r.stdout != b"10\n0\n":
        fail("sanitized compiler run mismatch", r.stdout, r.stderr)
    r = run(["lower", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower", r.stderr)
    if r.returncode != 0 or b"(assoc const N (const u64 5))" not in r.stdout:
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
    print(f"TRAITS_CONST_OK: {PAIR_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CONTRACT_COUNT} contract "
          f"checks, {SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits associated constant smoke ok")


if __name__ == "__main__":
    main()
