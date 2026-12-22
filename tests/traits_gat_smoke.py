#!/usr/bin/env python3
"""BA-005 stage 7B generic associated types (GAT) implementation smoke test.

Covers:
- concrete impl GAT bindings `(assoc type NAME (type-params (U ...)) TYPE)`
  and projection resolution `(assoc-type TRAIT ITEM SELF ARG...)`, method
  signature substitution, default bodies with `Self`/GAT replacement,
  `(const.trait (TRAIT PROJECTION) NAME)` target normalization, and generic
  function projection monomorphization (including nested/multi-parameter
  projections and concrete `result`/struct/enum bindings);
- direct GAT trait declarations without impls and zero-arity associated type
  coexistence boundaries;
- `.anl` / `.anlir` lowering round-trips and cross-module import expansion;
- negative diagnostics for missing impl bindings, missing generic bounds,
  coherence ambiguity, duplicate bindings, recursive projection budgets/cycles,
  unknown associated types/traits, compatibility/arity mismatches, empty GAT
  parameter lists rejected as `E_TYPE_INVALID associated type type-params
  must not be empty` (also in generic impl/supertrait combinations) plus
  preserved 7A rejection shapes;
- interpreter vs LLVM native line-by-line parity, deterministic trait-erased
  IR, and ASan/LSan checks for both compiler and native binaries.
Prints TRAITS_GAT_OK on success.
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
    raise SystemExit("sanitized anlangc missing; run make traits-gat-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-"))
DUAL_COUNT = 0
BOUNDARY_COUNT = 0
NEG_COUNT = 0
CMD_COUNT = 0
SAN_COUNT = 0

GAT_EMPTY_TEXT = "associated type type-params must not be empty"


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


def assert_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def first_line(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return lines[0] if lines else ""


def check_dual(label, path, expected_stdout, expected_ret=0):
    global DUAL_COUNT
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
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=asan_env(),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180)
    check_no_sanitizer(f"{label}: native run", rn.stderr)
    if rn.returncode != expected_ret or rn.stdout != expected_stdout or \
            rn.stderr:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode} expected={expected_ret}",
             "stdout: " + repr(rn.stdout),
             "expected_stdout: " + repr(expected_stdout),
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
                   "assoc type", "type-params"):
        if needle in t1:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
    DUAL_COUNT += 1


def expect_diag(label, path, code, rule, message, exact=True,
                commands=("check",)):
    global NEG_COUNT
    for cmd in commands:
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        line = first_line(text)
        if exact:
            pattern = (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
                       r"\] at \d+:\d+: " + re.escape(message) + r"$")
            if not re.match(pattern, line):
                fail(f"{label}/{cmd}: unstable diagnostic",
                     f"expected /{pattern}/", "got: " + repr(line), text)
        else:
            if code not in line or f"[{rule}]" not in line:
                fail(f"{label}/{cmd}: wrong diagnostic code/rule", line, text)
            if message not in line:
                fail(f"{label}/{cmd}: missing diagnostic text {message!r}",
                     line, text)
        if cmd == "run" and out:
            fail(f"{label}/{cmd}: unexpected program stdout on diagnostic", out)
        assert_no_crash(f"{label}/{cmd}", text)
    rj = run(["--json", "check", path])
    textj = (rj.stdout + rj.stderr).decode("utf-8", "replace")
    if rj.returncode != 1:
        fail(f"{label}: expected JSON exit code 1, got {rj.returncode}",
             textj)
    found = False
    for ln in textj.splitlines():
        ln = ln.strip()
        if not ln.startswith("{"):
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError:
            continue
        msg = obj.get("message") or ""
        if obj.get("code") == code and obj.get("rule") == rule and \
                ((msg == message) if exact else (message in msg)) and \
                isinstance(obj.get("line"), int) and \
                isinstance(obj.get("column"), int):
            found = True
            break
    if not found:
        fail(f"{label}: JSON diagnostic missing", textj)
    NEG_COUNT += 1


def expect_command_matrix(label, path, code, rule, message, exact=True):
    global CMD_COUNT
    commands = ("check", "run")
    for cmd in commands:
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        line = first_line(text)
        if code not in line or f"[{rule}]" not in line:
            fail(f"{label}/{cmd}: wrong diagnostic", line, text)
        if exact and message not in line:
            fail(f"{label}/{cmd}: missing message {message!r}", line, text)
        if not exact and message not in line:
            fail(f"{label}/{cmd}: missing message {message!r}", line, text)
        if cmd == "run" and out:
            fail(f"{label}/run: unexpected program stdout", out)
        assert_no_crash(f"{label}/{cmd}", text)
        CMD_COUNT += 1
    ll = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.ll")
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text or ll.exists():
        fail(f"{label}/emit-llvm: expected rejection without IR", text)
    assert_no_crash(f"{label}/emit-llvm", text)
    CMD_COUNT += 1
    exe = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".neg.bin")
    r = run(["build", path, "-o", exe, "--force"])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text or exe.exists():
        fail(f"{label}/build: expected rejection without binary", text)
    assert_no_crash(f"{label}/build", text)
    CMD_COUNT += 1
    r = run(["native-run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or code not in text:
        fail(f"{label}/native-run: expected rejection", text)
    assert_no_crash(f"{label}/native-run", text)
    CMD_COUNT += 1


def test_positive_dual():
    # Concrete impl GAT bindings to struct and enum types, projection use in
    # trait method signatures/call.trait, and multi-argument projection.
    struct_enum = '''(anl 1
  (module smoke.gat_struct_enum)
  (type struct Box (type-params (T)) (field value T))
  (type enum Maybe (type-params (T))
    (variant none)
    (variant some (field value T)))
  (trait Container
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn take (params (c Self) (x (Item bool))) (ret bool) (effects)))
  (trait Pair
    (assoc type Out (type-params (A B)))
    (fn swap (params (x Self)) (ret (Out u64 bool)) (effects)))
  (impl Container u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x))))
    (fn take (params (c u64) (x (Box bool))) (ret bool) (effects)
      (let v (get x value))
      (drop x)
      (return (eq c (const u64 1)))))
  (impl Container bool
    (assoc type Item (type-params (U)) (Maybe U))
    (fn make (params (x bool)) (ret (Maybe u64)) (effects)
      (if x
        (return (make (Maybe u64) some (field value (const u64 8))))
        (return (make (Maybe u64) none))))
    (fn take (params (c bool) (x (Maybe bool))) (ret bool) (effects)
      (let v (match x
        (some y) y
        (none) (const bool false)))
      (return v)))
  (impl Pair u64
    (assoc type Out (type-params (A B)) (Box B))
    (fn swap (params (x u64)) (ret (Box bool)) (effects)
      (return (make (Box bool) (field value (eq x (const u64 9)))))))
  (fn main (params) (ret u32) (effects io)
    (let b (call.trait (Container u64) make (const u64 7)))
    (println (get b value))
    (drop b)
    (let m (call.trait (Container bool) make (const bool true)))
    (println (match m (some v) v (none) (const u64 0)))
    (let bx (make (Box bool) (field value (const bool true))))
    (if (call.trait (Container u64) take (const u64 1) bx)
      (println "take-u64-ok") (println "bad"))
    (let mb (make (Maybe bool) some (field value (const bool true))))
    (if (call.trait (Container bool) take (const bool false) mb)
      (println "take-bool-ok") (println "bad"))
    (let sw (call.trait (Pair u64) swap (const u64 9)))
    (println (get sw value))
    (drop sw)
    (return (const u32 0))))
'''
    p = write_case("struct_enum", "main.anl", struct_enum)
    check_dual("concrete_struct_enum_gat", p, b"7\n8\ntake-u64-ok\ntake-bool-ok\ntrue\n")

    # Default bodies using Self and GAT projections, plus const.trait target
    # normalization through a GAT projection in default methods.
    defaults = '''(anl 1
  (module smoke.gat_defaults)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 1))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn twice (params (c Self)) (ret (Item u64)) (effects)
      (return (call.trait (Tr Self) make c)))
    (fn item_const (params (c Self)) (ret u64) (effects)
      (return (const.trait (Tr (Item u64)) N))))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (assoc const N 11)
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Tr (Box u64)
    (assoc type Item (type-params (U)) U)
    (assoc const N 5)
    (fn make (params (x (Box u64))) (ret u64) (effects)
      (let v (get x value))
      (drop x)
      (return v)))
  (fn main (params) (ret u32) (effects io)
    (let a (call.trait (Tr u64) twice (const u64 33)))
    (println (get a value))
    (drop a)
    (println (call.trait (Tr u64) item_const (const u64 0)))
    (let bx (make (Box u64) (field value (const u64 27))))
    (println (call.trait (Tr (Box u64)) twice bx))
    (let bx2 (make (Box u64) (field value (const u64 27))))
    (println (call.trait (Tr (Box u64)) item_const bx2))
    (return (const u32 0))))
'''
    p = write_case("defaults", "main.anl", defaults)
    check_dual("default_body_const_gat", p, b"33\n5\n27\n11\n")

    # Generic function projections: nested projection arguments, concrete
    # receiver impl selection and const.trait target normalization.
    generic = '''(anl 1
  (module smoke.gat_generic)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (assoc const N u64 (const u64 1))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn deep (params (x Self)) (ret (Item (Item u64))) (effects)))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (assoc const N 7)
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x))))
    (fn deep (params (x u64)) (ret (Box (Box u64))) (effects)
      (let inner (make (Box u64) (field value x)))
      (return (make (Box (Box u64)) (field value inner)))))
  (impl Tr (Box u64)
    (assoc type Item (type-params (U)) U)
    (assoc const N 9)
    (fn make (params (x (Box u64))) (ret u64) (effects)
      (let v (get x value))
      (drop x)
      (return v))
    (fn deep (params (x (Box u64))) (ret u64) (effects)
      (let v (get x value))
      (drop x)
      (return v)))
  (fn wrap (type-params (T)) (bounds (Tr T))
    (params (x T)) (ret (assoc-type Tr Item T u64)) (effects)
    (return (call.trait (Tr T) make x)))
  (fn nested (type-params (T)) (bounds (Tr T))
    (params (x T))
    (ret (assoc-type Tr Item T (assoc-type Tr Item T u64))) (effects)
    (return (call.trait (Tr T) deep x)))
  (fn const_from_proj (type-params (T)) (bounds (Tr T))
    (params (x T)) (ret u64) (effects)
    (return (const.trait (Tr (assoc-type Tr Item T u64)) N)))
  (fn main (params) (ret u32) (effects io)
    (let b (call (inst wrap u64) (const u64 12)))
    (println (get b value))
    (drop b)
    (println (call (inst const_from_proj u64) (const u64 0)))
    (let d (call (inst nested u64) (const u64 14)))
    (let inner (get d value))
    (println (get inner value))
    (drop inner)
    (drop d)
    (let bx (make (Box u64) (field value (const u64 16))))
    (println (call (inst wrap (Box u64)) bx))
    (return (const u32 0))))
'''
    p = write_case("generic", "main.anl", generic)
    check_dual("generic_projection_nested_const", p, b"12\n9\n14\n16\n")

    # Concrete result type binding for a GAT.
    result_case = '''(anl 1
  (module smoke.gat_result)
  (trait Check
    (assoc type Item (type-params (T)))
    (fn run (params (x Self)) (ret (Item u64)) (effects)))
  (impl Check u64
    (assoc type Item (type-params (U)) (result U))
    (fn run (params (x u64)) (ret (result u64)) (effects)
      (return (add.checked x (const u64 1)))))
  (fn main (params) (ret u32) (effects io)
    (let r (call.trait (Check u64) run (const u64 4)))
    (println (match r (ok v) v (err) (const u64 0)))
    (return (const u32 0))))
'''
    p = write_case("result_binding", "main.anl", result_case)
    check_dual("result_gat_binding", p, b"5\n")

    # Zero-arity associated type and GAT coexistence boundary.
    mixed = '''(anl 1
  (module smoke.gat_mixed)
  (type struct Box (type-params (T)) (field value T))
  (trait Mixed
    (assoc type Plain)
    (assoc type Wrapped (type-params (T)))
    (fn plain (params (c Self)) (ret Plain) (effects))
    (fn wrapped (params (c Self)) (ret (Wrapped u64)) (effects)))
  (impl Mixed bool
    (assoc type Plain u64)
    (assoc type Wrapped (type-params (U)) (Box U))
    (fn plain (params (c bool)) (ret u64) (effects)
      (if c (return (const u64 3)) (return (const u64 4))))
    (fn wrapped (params (c bool)) (ret (Box u64)) (effects)
      (if c
        (return (make (Box u64) (field value (const u64 21))))
        (return (make (Box u64) (field value (const u64 22)))))))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Mixed bool) plain (const bool true)))
    (let w (call.trait (Mixed bool) wrapped (const bool false)))
    (println (get w value))
    (drop w)
    (return (const u32 0))))
'''
    p = write_case("mixed_arity", "main.anl", mixed)
    check_dual("zero_and_gat_coexist", p, b"3\n22\n")

    # Cross-module import expansion preserves GAT declarations, concrete
    # bindings, default bodies and generic function projections.
    d = TMP / "import_gat"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat_imp_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects))
    (fn again (params (x Self)) (ret (Item u64)) (effects)
      (return (call.trait (Tr Self) make x))))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (fn get_item (type-params (T)) (bounds (Tr T))
    (params (x T)) (ret (assoc-type Tr Item T u64)) (effects)
    (return (call.trait (Tr T) make x))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat_imp_main)
  (import "lib.anl" (only Tr Box get_item))
  (fn main (params) (ret u32) (effects io)
    (let b (call.trait (Tr u64) again (const u64 4)))
    (println (get b value))
    (drop b)
    (let c (call (inst get_item u64) (const u64 6)))
    (println (get c value))
    (drop c)
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("cross_module_gat", main_path, b"4\n6\n")

    # Lowered Core preserves GAT declarations/bindings/projections and runs
    # identically when fed back as .anlir on both backends.
    src = write_case("roundtrip", "main.anl", generic)
    rl = run(["lower", src])
    if rl.returncode != 0 or rl.stderr:
        fail("lower GAT source failed", rl.stdout, rl.stderr)
    low = rl.stdout.decode("utf-8", "replace")
    for needle in ("(assoc type Item (type-params (T)))",
                   "(assoc type Item (type-params (U))",
                   "(assoc-type Tr Item T u64)",
                   "(assoc-type Tr Item T (assoc-type Tr Item T u64))",
                   "(assoc-const Tr N (assoc-type Tr Item T u64))"):
        if needle not in low:
            fail(f"lowered GAT Core missing {needle!r}", low)
    core_path = TMP / "roundtrip.anlir"
    core_path.write_bytes(rl.stdout)
    check_dual("anlir_roundtrip_gat", core_path, b"12\n9\n14\n16\n")

    # Hand-written .anlir GAT positive (explicit projections in signature and
    # local types).
    ir = write_case("hand_ir", "main.anlir", '''(anlir 1
  (module smoke.gat_ir_pos)
  (types
    (type struct Box (type-params (T)) (field value T))
    (trait Tr
      (assoc type Item (type-params (T)))
      (fn make (params (x Self)) (ret (Item u64)) (effects)))
    (impl Tr u64
      (assoc type Item (type-params (U)) (Box U))
      (fn make (params (x u64)) (ret (Box u64)) (effects)
        (blocks (block @entry
          (let %1 (copy $x))
          (let %0 (make.struct (Box u64) (field value %1)))
          (drop $x)
          (return %0))))))
  (functions
    (fn wrap (type-params (T)) (bounds (Tr T))
      (params (x T))
      (ret (assoc-type Tr Item T u64))
      (effects)
      (blocks (block @entry
        (let %1 (copy $x))
        (let %0 (call.trait (Tr T) make %1))
        (drop $x)
        (return %0))))
    (fn main (params) (ret u32) (effects io)
      (locals (b (assoc-type Tr Item u64 u64)))
      (blocks (block @entry
        (let %0 (const u64 7))
        (let %1 (call (inst wrap u64) %0))
        (store $b %1)
        (let %2 (copy (field $b value)))
        (print %2)
        (print "\\n")
        (drop $b)
        (let %3 (const u32 0))
        (return %3))))))
''')
    check_dual("handwritten_anlir_gat", ir, b"7\n")


def test_positive_boundaries():
    global BOUNDARY_COUNT
    decl = write_case("boundary_decl_only", "main.anl", '''(anl 1
  (module smoke.gat_decl_only)
  (trait Tr
    (assoc type Item (type-params (T)))
    (assoc type Pair (type-params (A B)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    rc = run(["check", decl])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail("declaration-only GAT trait rejected", text)
    BOUNDARY_COUNT += 1

    ir_decl = write_case("boundary_ir_decl", "main.anlir", '''(anlir 1
  (module smoke.gat_ir_decl_only)
  (types
    (trait Tr
      (assoc type Item (type-params (T)))
      (fn get (params (c Self)) (ret (Item u64)) (effects))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''')
    rc = run(["check", ir_decl])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text:
        fail("declaration-only .anlir GAT trait rejected", text)
    BOUNDARY_COUNT += 1

    # GAT binding with nested generic instance and recursive bound resolution
    # on the precondition side (finite nesting, no recursion).
    nested_bound = write_case("boundary_nested_bound", "main.anl", '''(anl 1
  (module smoke.gat_bound_nested)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn id (params (x (Item u64))) (ret (Item u64)) (effects)))
  (impl Tr bool
    (assoc type Item (type-params (U)) (Box (Box U)))
    (fn id (params (x (Box (Box u64)))) (ret (Box (Box u64))) (effects)
      (return x)))
  (fn main (params) (ret u32) (effects io)
    (let x (make (Box (Box u64))
             (field value (make (Box u64) (field value (const u64 19))))))
    (let y (call.trait (Tr bool) id x))
    (let inner (get y value))
    (println (get inner value))
    (drop inner)
    (drop y)
    (return (const u32 0))))
''')
    check_dual("nested_binding_boundary", nested_bound, b"19\n")
    BOUNDARY_COUNT += 1


def test_negative():
    cases = []

    def add(label, filename, source, code, rule, message, exact=True,
            commands=("check",)):
        cases.append((label, filename, source, code, rule, message, exact,
                      commands))

    add("missing_impl_binding", "main.anl", '''(anl 1
  (module smoke.gat_neg_miss)
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (impl Tr u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_METHOD", "TYPE",
        "impl Tr u64 is missing associated type Item")

    add("missing_projection_bound", "main.anlir", '''(anlir 1
  (module smoke.gat_neg_bound)
  (types
    (type struct Box (type-params (T)) (field value T))
    (trait Tr
      (assoc type Item (type-params (T)))
      (fn make (params (x Self)) (ret (Item u64)) (effects)))
    (impl Tr u64
      (assoc type Item (type-params (U)) (Box U))
      (fn make (params (x u64)) (ret (Box u64)) (effects)
        (blocks (block @entry
          (let %0 (make.struct (Box u64) (field value $x)))
          (drop $x)
          (return %0))))))
  (functions
    (fn wrap (type-params (T))
      (params (x T))
      (ret (assoc-type Tr Item T u64))
      (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''', "E_TRAIT_BOUND", "TYPE",
        "associated type Tr.Item requires bound (Tr T)")

    add("coherence_ambiguity", "main.anl", '''(anl 1
  (module smoke.gat_neg_coh)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value x)))))
  (impl Tr u64
    (assoc type Item (type-params (U)) U)
    (fn make (params (x u64)) (ret u64) (effects) (return x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_IMPL_CONFLICT", "TYPE",
        "conflicting impl of trait Tr for type u64 (also declared earlier)")

    add("duplicate_binding", "main.anl", '''(anl 1
  (module smoke.gat_neg_dup)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (assoc type Item (type-params (U)) U))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_IMPL_CONFLICT", "TYPE",
        "conflicting associated type Item in impl Tr u64")

    add("recursion_budget", "main.anlir", '''(anlir 1
  (module smoke.gat_neg_depth)
  (types
    (type struct Box (type-params (T)) (field value T))
    (trait Tr (assoc type Item (type-params (T))))
    (impl Tr u64
      (assoc type Item (type-params (U))
        (assoc-type Tr Item u64 (Box U)))))
  (functions
    (fn use (type-params (T)) (bounds (Tr T))
      (params (x T))
      (ret (assoc-type Tr Item T u64))
      (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u64 0))
        (let %1 (call (inst use u64) %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))))
''', "E_TRAIT_BOUND", "TYPE",
        "associated type projection depth limit (32) exceeded",
        exact=False)

    add("recursive_cycle", "main.anlir", '''(anlir 1
  (module smoke.gat_neg_cycle)
  (types
    (trait Tr (assoc type Item (type-params (T))))
    (impl Tr u64
      (assoc type Item (type-params (U)) (assoc-type Tr Item u64 U))))
  (functions
    (fn use (type-params (T)) (bounds (Tr T))
      (params (x T))
      (ret (assoc-type Tr Item T u64))
      (effects)
      (blocks (block @entry (let %0 (copy $x)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u64 0))
        (let %1 (call (inst use u64) %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))))
''', "E_TRAIT_BOUND", "TYPE",
        "recursive impl of trait Tr for type u64", exact=False)

    add("unknown_assoc_type", "main.anl", '''(anl 1
  (module smoke.gat_neg_unk_assoc)
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn get (params (c Self))
      (ret (assoc-type Tr Nope Self u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown associated type Tr.Nope")

    add("unknown_trait", "main.anl", '''(anl 1
  (module smoke.gat_neg_unk_trait)
  (fn f (type-params (T)) (params (x T))
    (ret (assoc-type Nope Item T u64)) (effects) (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")

    add("signature_mismatch", "main.anl", '''(anl 1
  (module smoke.gat_neg_sig)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn make (params (x Self)) (ret (Item u64)) (effects)))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (fn make (params (x u64)) (ret (Box bool)) (effects)
      (return (make (Box bool) (field value (eq x (const u64 1)))))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_METHOD", "TYPE", "method make has incompatible signature")

    add("projection_arity_mismatch", "main.anl", '''(anl 1
  (module smoke.gat_neg_arity)
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64 bool)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 2")

    add("binding_arity_mismatch", "main.anl", '''(anl 1
  (module smoke.gat_neg_bindarity)
  (trait Tr (assoc type Item (type-params (T))))
  (impl Tr u64 (assoc type Item (type-params (U V)) U))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "impl associated type binding for Item must declare 1 type parameter")

    add("generic_impl_gat_empty_params_rejected", "main.anl", '''(anl 1
  (module smoke.gat_neg_genimpl_empty)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item (type-params (T)))
    (assoc type Bad (type-params ())))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item (type-params (U)) (Box U))
    (assoc type Bad u64))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)

    add("supertrait_gat_empty_params_rejected", "main.anl", '''(anl 1
  (module smoke.gat_neg_super_empty)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr
    (assoc type Item (type-params ()))
    (supertrait Base)
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)

    add("empty_type_params_rejected", "main.anl", '''(anl 1
  (module smoke.gat_neg_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)

    add("non_gat_applied_preserved", "main.anl", '''(anl 1
  (module smoke.gat_neg_non_gat_applied)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "associated type Item cannot be applied to type arguments")

    add("non_gat_binding_shape_preserved", "main.anl", '''(anl 1
  (module smoke.gat_neg_non_gat_bind)
  (trait Tr (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (impl Tr u64 (assoc type Item (type-params (T)) u64)
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be (assoc type NAME TYPE)")

    add("binding_region_rejected", "main.anl", '''(anl 1
  (module smoke.gat_neg_region)
  (trait Tr (assoc type Item (type-params (T))))
  (impl Tr u64 (assoc type Item (type-params (U)) (ref r U)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be a concrete non-region type")

    add("generic_trait_unsupported", "main.anl", '''(anl 1
  (module smoke.gat_neg_gentrait)
  (trait Tr (type-params (T))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
        "generic traits are not supported in this version")

    add("generic_trait_method_unsupported", "main.anl", '''(anl 1
  (module smoke.gat_neg_gentraitm)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (type-params (U)) (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
        "generic trait methods are not supported in this version")

    for label, filename, source, code, rule, message, exact, commands in cases:
        path = write_case("neg_" + label, filename, source)
        expect_diag(label, path, code, rule, message, exact=exact,
                    commands=commands)

    # Unified command/artifact rejection on representative monomorphization
    # and parser gates.
    matrix = {
        "missing_projection_bound": (
            TMP / "neg_missing_projection_bound" / "main.anlir"),
        "recursion_budget": (
            TMP / "neg_recursion_budget" / "main.anlir"),
        "empty_type_params_rejected": (
            TMP / "neg_empty_type_params_rejected" / "main.anl"),
    }
    for label, (code, rule, message, exact) in {
        "missing_projection_bound": (
            "E_TRAIT_BOUND", "TYPE",
            "associated type Tr.Item requires bound (Tr T)", True),
        "recursion_budget": (
            "E_TRAIT_BOUND", "TYPE",
            "associated type projection depth limit (32) exceeded", False),
        "empty_type_params_rejected": (
            "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT, True),
    }.items():
        expect_command_matrix(label, matrix[label], code, rule, message,
                              exact=exact)


def test_sanitized_compiler():
    global SAN_COUNT
    pos = TMP / "generic" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    check_no_sanitizer("sanitized check GAT", r.stderr)
    if r.returncode != 0 or "check ok:" not in text:
        fail("sanitized GAT check mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run GAT", r.stderr)
    if r.returncode != 0 or r.stdout != b"12\n9\n14\n16\n0\n" or r.stderr:
        fail("sanitized GAT run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    ir_pos = TMP / "hand_ir" / "main.anlir"
    r = run(["run", ir_pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run .anlir GAT", r.stderr)
    if r.returncode != 0 or r.stdout != b"7\n0\n" or r.stderr:
        fail("sanitized .anlir GAT run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    neg = TMP / "neg_recursion_budget" / "main.anlir"
    r = run(["check", neg], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized GAT negative", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or "E_TRAIT_BOUND" not in text:
        fail("sanitized GAT negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    neg2 = TMP / "neg_empty_type_params_rejected" / "main.anl"
    r = run(["check", neg2], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized GAT empty-params negative", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or GAT_EMPTY_TEXT not in text:
        fail("sanitized GAT empty-params mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1


def main():
    test_positive_dual()
    test_positive_boundaries()
    test_negative()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GAT_OK: {DUAL_COUNT} dual-backend positive checks, "
          f"{BOUNDARY_COUNT} boundary checks, {NEG_COUNT} negative diagnostic "
          f"checks, {CMD_COUNT} command-matrix checks, {SAN_COUNT} sanitized "
          f"compiler checks, {asan_note}")
    print("traits gat smoke ok")


if __name__ == "__main__":
    main()
