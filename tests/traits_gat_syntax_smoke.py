#!/usr/bin/env python3
"""BA-005 stage 7A generic associated types (GAT) syntax/data-model smoke test.

Covers:
- `.anl` frontend and import expansion accept and structurally represent GAT
  trait declarations `(assoc type NAME (type-params (T ...)))`, impl GAT
  binding forms `(assoc type NAME (type-params (U ...)) TYPE)` and parameterized
  projections `(assoc-type TRAIT ITEM SELF ARG...)`, preserving them through
  `lower` and `.anlir` round-trips;
- `.anlir` parser accepts the same structured forms and validates declarations,
  bindings and projection arity;
- stable structural diagnostics for malformed type-params, invalid/primitive/
  reserved/Self names, duplicate parameters/associated names/bindings, arity
  mismatches, missing/extra bindings and illegal binding types;
- stage-7B/7C/7D concrete and generic impl GAT declarations/bindings/
  projections and supertrait+GAT combinations check successfully after
  structural validation, while malformed empty GAT parameter lists are
  rejected with the stable `E_TYPE_INVALID [TYPE] associated type type-params
  must not be empty` diagnostic (exit code 1, no stdout, no IR/native
  artifacts);
- non-GAT stage 2-6 positive programs, trait-free output determinism and
  interpreter/LLVM native parity regressions.
Prints TRAITS_GAT_SYNTAX_OK on success.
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
    raise SystemExit("sanitized anlangc missing; run make traits-gat-syntax-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-gat-syntax-"))
ROUNDTRIP_COUNT = 0
NEG_COUNT = 0
GATE_COUNT = 0
PAIR_COUNT = 0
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


def write_case(name, filename, source):
    d = TMP / name
    d.mkdir(parents=True, exist_ok=True)
    path = d / filename
    path.write_text(source, encoding="utf-8")
    return path


def diag_regex(code, rule, message):
    return (r"^" + re.escape(code) + r" \[" + re.escape(rule) +
            r"\] at \d+:\d+: " + re.escape(message) + r"$")


def first_line(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return lines[0] if lines else ""


def assert_no_crash(label, text):
    for needle in ("Segmentation fault", "AddressSanitizer", "LeakSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "core dumped", "defined with type", "clang"):
        if needle in text:
            fail(f"{label}: crash/backend artifact leaked: {needle!r}", text)


def expect_json(label, path, code, rule, message):
    r = run(["--json", "check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1:
        fail(f"{label}: expected JSON exit code 1, got {r.returncode}", text)
    found = False
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("code") != code or obj.get("rule") != rule or \
                obj.get("message") != message:
            fail(f"{label}: JSON diagnostic mismatch", obj)
        if not isinstance(obj.get("line"), int) or \
                not isinstance(obj.get("column"), int):
            fail(f"{label}: JSON line/column missing", obj)
        found = True
    if not found:
        fail(f"{label}: no JSON diagnostic line", text)


def expect_diag(label, path, code, rule, message, commands=("check",)):
    global NEG_COUNT
    pattern = diag_regex(code, rule, message)
    for cmd in commands:
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        if not re.match(pattern, first_line(text)):
            fail(f"{label}/{cmd}: unstable diagnostic",
                 f"expected /{pattern}/", "got: " + repr(first_line(text)),
                 text)
        if out.strip():
            fail(f"{label}/{cmd}: unexpected stdout on diagnostic", out)
        assert_no_crash(f"{label}/{cmd}", text)
    expect_json(label, path, code, rule, message)
    NEG_COUNT += 1


def expect_empty_params_rejection(label, path, full_matrix=False):
    global GATE_COUNT
    pattern = diag_regex("E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)
    for cmd in ("parse", "check"):
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        if not re.match(pattern, first_line(text)):
            fail(f"{label}/{cmd}: gate diagnostic mismatch", text)
        if out.strip():
            fail(f"{label}/{cmd}: unexpected stdout before gate", out)
        assert_no_crash(f"{label}/{cmd}", text)
    expect_json(label, path, "E_TYPE_INVALID", "TYPE", GAT_EMPTY_TEXT)
    if full_matrix:
        r = run(["run", path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/run: unified rejection mismatch", text)
        if r.stdout.strip():
            fail(f"{label}/run: unexpected program stdout before rejection",
                 r.stdout)
        assert_no_crash(f"{label}/run", text)
        ll = TMP / f"gate_{label}.ll"
        r = run(["emit-llvm", path, ll])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/emit-llvm: unified rejection mismatch", text)
        if ll.exists():
            fail(f"{label}/emit-llvm: wrote LLVM IR despite gate")
        exe = TMP / f"gate_{label}.bin"
        r = run(["build", path, "-o", exe])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/build: unified rejection mismatch", text)
        if exe.exists():
            fail(f"{label}/build: produced binary despite gate")
        r = run(["native-run", path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/native-run: unified rejection mismatch", text)
        assert_no_crash(f"{label}/native-run", text)
    GATE_COUNT += 1


def expect_check_ok(label, path):
    r = run(["check", path])
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    text = out + err
    if r.returncode != 0 or "check ok:" not in text:
        fail(f"{label}: expected check success", text)
    assert_no_crash(label, text)


def test_roundtrip_and_imports():
    global ROUNDTRIP_COUNT
    # .anl lowering accepts and preserves GAT declarations, impl bindings and
    # projections; the lowered .anlir is structurally accepted and then gated.
    src = '''(anl 1
  (module smoke.gat_syntax_rt)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item (type-params (T)))
    (assoc type Pair (type-params (A B)))
    (fn first (params (c Self)) (ret (Item u64)) (effects))
    (fn both (params (c Self) (x (Item u64))) (ret u64) (effects)))
  (impl Container bool
    (assoc type Item (type-params (U)) (Box U))
    (assoc type Pair (type-params (A B)) (Box A))
    (fn first (params (c bool)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value (const u64 7)))))
    (fn both (params (c bool) (x (Box u64))) (ret u64) (effects)
      (let v (get x value)) (drop x) (drop c) (return v)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    path = write_case("roundtrip_anl", "main.anl", src)
    r1 = run(["lower", path])
    if r1.returncode != 0 or r1.stderr:
        fail("lower GAT source failed", r1.stdout, r1.stderr)
    r2 = run(["lower", path])
    if r2.returncode != 0 or r2.stderr or r1.stdout != r2.stdout:
        fail("lower GAT source not deterministic", r1.stdout, r2.stdout)
    low = r1.stdout.decode("utf-8", "replace")
    for needle in ("(assoc type Item (type-params (T)))",
                   "(assoc type Pair (type-params (A B)))",
                   "(ret (Item u64))",
                   "(x (Item u64))",
                   "(assoc type Item (type-params (U)) (Box U))",
                   "(assoc type Pair (type-params (A B)) (Box A))"):
        if needle not in low:
            fail(f"lowered GAT Core missing {needle!r}", low)
    core = TMP / "roundtrip.anlir"
    core.write_bytes(r1.stdout)
    expect_check_ok("anlir_roundtrip", core)
    expect_check_ok("anl_source_roundtrip", path)
    ROUNDTRIP_COUNT += 1

    # Explicit Core projection form in .anl sources is accepted and preserved.
    explicit_src = '''(anl 1
  (module smoke.gat_syntax_explicit)
  (trait Tr
    (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (assoc-type Tr Item Self bool)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    epath = write_case("roundtrip_explicit", "main.anl", explicit_src)
    r = run(["lower", epath])
    if r.returncode != 0 or r.stderr:
        fail("lower explicit projection failed", r.stdout, r.stderr)
    low = r.stdout.decode("utf-8", "replace")
    if "(assoc-type Tr Item Self bool)" not in low:
        fail("lowered explicit assoc-type projection missing", low)
    ecore = TMP / "explicit.anlir"
    ecore.write_bytes(r.stdout)
    expect_check_ok("anlir_explicit_projection", ecore)
    ROUNDTRIP_COUNT += 1

    # .anlir parser accepts parameterized projections structurally (including
    # nested arguments) and gates them after structural validation.
    proj_src = '''(anlir 1 (module smoke.gat_syntax_proj)
  (types
    (type struct Box (type-params (T)) (field value T))
    (trait Tr
    (assoc type Item (type-params (T)))
      (fn get (params (c u64)) (ret (Item bool)) (effects))))
  (functions
    (fn use (params (x (assoc-type Tr Item u64 (Box bool)))) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
'''
    ppath = write_case("roundtrip_proj", "main.anlir", proj_src)
    expect_diag("anlir_projection_nested_args_no_impl", ppath,
                "E_TRAIT_BOUND", "TYPE", "no impl of trait Tr for type u64",
                ("check",))
    ROUNDTRIP_COUNT += 1

    # Import expansion preserves GAT declarations, bindings and projections.
    d = TMP / "import_gat"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.gat_imp_lib)
  (type struct Box (type-params (T)) (field value T))
  (trait Container
    (assoc type Item (type-params (T)))
    (fn first (params (c Self)) (ret (Item u64)) (effects))
    (fn explicit (params (c Self))
      (ret (assoc-type Container Item Self bool)) (effects)))
  (impl Container bool
    (assoc type Item (type-params (U)) (Box U))
    (fn first (params (c bool)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value (const u64 1)))))
    (fn explicit (params (c bool)) (ret (Box bool)) (effects)
      (return (make (Box bool) (field value c)))))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.gat_imp_main)
  (import "lib.anl" (only helper))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    r = run(["lower", main_path])
    if r.returncode != 0 or r.stderr:
        fail("lower imported GAT module failed", r.stdout, r.stderr)
    low = r.stdout.decode("utf-8", "replace")
    for needle in ("(assoc type Item (type-params (T)))",
                   "(assoc type Item (type-params (U)) (",
                   "(ret (Item u64))",
                   "Item Self bool)"):
        if needle not in low:
            fail(f"import expansion lost GAT form {needle!r}", low)
    expect_check_ok("imported_gat_ok", main_path)
    ROUNDTRIP_COUNT += 1


def test_structural_negatives():
    neg = []

    def anl_trait(body, impl="", pre=""):
        return f'''(anl 1
  (module smoke.gat_neg)
  {pre}
  (trait Tr
    {body})
  {impl}
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

    def add(label, filename, source, code, rule, message, commands=("check",)):
        neg.append((label, filename, source, code, rule, message, commands))

    add("decl_type_params_bad_shape", "main.anl",
        anl_trait("(assoc type Item (type-params))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must be (type-params (T ...))")
    add("decl_type_params_empty", "main.anl",
        anl_trait("(assoc type Item (type-params ()))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must not be empty")
    add("decl_type_params_non_list", "main.anl",
        anl_trait("(assoc type Item (type-params T))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must be (type-params (T ...))")
    add("decl_type_params_non_atom", "main.anl",
        anl_trait("(assoc type Item (type-params ((T))))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must be (type-params (T ...))")
    add("decl_extra_field", "main.anl",
        anl_trait("(assoc type Item (type-params (T)) u64)"),
        "E_TYPE_INVALID", "TYPE",
        "associated type declaration must be (assoc type NAME) or "
        "(assoc type NAME (type-params (T ...)))")
    add("decl_duplicate_param", "main.anl",
        anl_trait("(assoc type Item (type-params (T T)))"),
        "E_DUPLICATE_NAME", "NAME",
        "duplicate associated type type parameter T")
    add("decl_primitive_param", "main.anl",
        anl_trait("(assoc type Item (type-params (u64)))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type parameter u64 collides with a primitive type")
    add("decl_self_param", "main.anl",
        anl_trait("(assoc type Item (type-params (Self)))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type parameter cannot be named Self")
    add("decl_reserved_param", "main.anl",
        anl_trait("(assoc type Item (type-params (anl_impl_T)))"),
        "E_DUPLICATE_NAME", "NAME",
        "name anl_impl_T uses reserved prefix anl_impl_")
    add("decl_invalid_param_name", "main.anl",
        anl_trait("(assoc type Item (type-params (1T)))"),
        "E_TYPE_INVALID", "TYPE",
        "invalid associated type type parameter name")
    add("decl_duplicate_assoc_name", "main.anl",
        anl_trait("(assoc type Item) (assoc type Item (type-params (T)))"),
        "E_DUPLICATE_NAME", "NAME", "duplicate associated type Item")
    add("decl_assoc_const_collision", "main.anl",
        anl_trait("(assoc const N u64 (const u64 1)) "
                  "(assoc type N (type-params (T)))"),
        "E_DUPLICATE_NAME", "NAME", "duplicate associated type N")
    add("decl_primitive_name", "main.anl",
        anl_trait("(assoc type u64 (type-params (T)))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type name u64 collides with a primitive type")
    add("decl_reserved_name", "main.anl",
        anl_trait("(assoc type anl_mono_Item (type-params (T)))"),
        "E_DUPLICATE_NAME", "NAME",
        "name anl_mono_Item uses reserved prefix anl_mono_")
    add("decl_invalid_name", "main.anl",
        anl_trait("(assoc type 1Item (type-params (T)))"),
        "E_TYPE_INVALID", "TYPE", "invalid associated type name")
    add("projection_too_many_args", "main.anl",
        anl_trait("(assoc type Item (type-params (T))) "
                  "(fn g (params (c Self)) (ret (Item u64 bool)) (effects))"),
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 2")
    add("projection_too_few_args", "main.anl",
        anl_trait("(assoc type Item (type-params (T U))) "
                  "(fn g (params (c Self)) (ret (Item u64)) (effects))"),
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 2 type arguments, got 1")
    add("projection_bare_gat_name", "main.anl",
        anl_trait("(assoc type Item (type-params (T))) "
                  "(fn g (params (c Self)) (ret Item) (effects))"),
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 0")
    add("projection_non_gat_applied_old", "main.anl",
        anl_trait("(assoc type Item) "
                  "(fn g (params (c Self)) (ret (Item u64)) (effects))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type Item cannot be applied to type arguments")

    gat_trait = ("(assoc type Item (type-params (T))) "
                 "(fn get (params (c Self)) (ret (Item u64)) (effects))")
    add("binding_missing_type_params", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item u64) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be (assoc type NAME "
        "(type-params (T ...)) TYPE)")
    add("binding_malformed_type_params", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params) (Box U)) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be (assoc type NAME "
        "(type-params (T ...)) TYPE)")
    add("binding_arity_mismatch", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params (U V)) (Box U V)) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding for Item must declare 1 type parameter")
    add("binding_duplicate_param", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params (U U)) (Box U)) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_DUPLICATE_NAME", "NAME",
        "duplicate associated type type parameter U")
    add("binding_primitive_param", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params (u64)) u64) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type parameter u64 collides with a primitive type")
    add("binding_self_param", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params (Self)) u64) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "associated type type parameter cannot be named Self")
    add("binding_reserved_param", "main.anl",
        anl_trait(
            gat_trait,
            "(impl Tr u64 (assoc type Item (type-params (anl_mono_U)) u64) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_DUPLICATE_NAME", "NAME",
        "name anl_mono_U uses reserved prefix anl_mono_")
    add("binding_shadow_impl_param", "main.anl",
        '''(anl 1
  (module smoke.gat_neg_shadow)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T))))
  (impl (type-params (T)) Tr (Box T)
    (assoc type Item (type-params (T)) (Box T)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''',
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding type parameter T shadows impl "
        "type parameter")
    add("binding_region_type", "main.anl",
        anl_trait(
            "(assoc type Item (type-params (T)))",
            "(impl Tr u64 (assoc type Item (type-params (U)) (ref r U)))"),
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be a concrete non-region type")
    add("binding_extra", "main.anl",
        anl_trait(
            "(assoc type Item (type-params (T)))",
            "(impl Tr u64 "
            "(assoc type Extra (type-params (U)) U) "
            "(assoc type Item (type-params (U)) U))"),
        "E_TRAIT_METHOD", "TYPE",
        "impl Tr u64 has extra associated type Extra")
    add("binding_missing", "main.anl",
        anl_trait("(assoc type Item (type-params (T)))",
                  "(impl Tr u64)"),
        "E_TRAIT_METHOD", "TYPE",
        "impl Tr u64 is missing associated type Item")
    add("binding_duplicate", "main.anl",
        anl_trait(
            "(assoc type Item (type-params (T)))",
            "(impl Tr u64 "
            "(assoc type Item (type-params (U)) U) "
            "(assoc type Item (type-params (U)) u64))"),
        "E_IMPL_CONFLICT", "TYPE",
        "conflicting associated type Item in impl Tr u64")
    add("binding_non_gat_shape_old", "main.anl",
        anl_trait(
            "(assoc type Item) "
            "(fn get (params (c Self)) (ret Item) (effects))",
            "(impl Tr u64 (assoc type Item (type-params (T)) u64) "
            "(fn get (params (c u64)) (ret u64) (effects) (return c)))"),
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be (assoc type NAME TYPE)")
    add("generic_trait_unsupported", "main.anl",
        '''(anl 1
  (module smoke.gat_neg_gentrait)
  (trait Tr (type-params (T))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''',
        "E_UNSUPPORTED", "TYPE",
        "generic traits are not supported in this version")
    add("generic_trait_method_unsupported", "main.anl",
        anl_trait("(assoc type Item (type-params (T))) "
                  "(fn g (type-params (U)) (params (c Self)) "
                  "(ret u64) (effects))"),
        "E_UNSUPPORTED", "TYPE",
        "generic trait methods are not supported in this version")

    ir_traits = '''(anlir 1 (module smoke.gat_neg_ir)
  %s
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %%0 (const u32 0))
        (return %%0))))))
'''
    add("ir_decl_bad_type_params", "main.anlir",
        ir_traits % "(trait Tr (assoc type Item (type-params)) "
                    "(fn g (params (c u64)) (ret u64) (effects)))",
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must be (type-params (T ...))",
        ("parse", "check"))
    add("ir_decl_type_params_empty", "main.anlir",
        ir_traits % "(trait Tr (assoc type Item (type-params ())) "
                    "(fn g (params (c u64)) (ret u64) (effects)))",
        "E_TYPE_INVALID", "TYPE",
        "associated type type-params must not be empty",
        ("parse", "check"))
    add("ir_decl_duplicate_param", "main.anlir",
        ir_traits % "(trait Tr (assoc type Item (type-params (T T))) "
                    "(fn g (params (c u64)) (ret u64) (effects)))",
        "E_DUPLICATE_NAME", "NAME",
        "duplicate associated type type parameter T",
        ("parse", "check"))
    add("ir_decl_extra_field", "main.anlir",
        ir_traits % "(trait Tr (assoc type Item (type-params (T)) u64) "
                    "(fn g (params (c u64)) (ret u64) (effects)))",
        "E_TYPE_INVALID", "TYPE",
        "associated type declaration must be (assoc type NAME) or "
        "(assoc type NAME (type-params (T ...)))",
        ("parse", "check"))
    add("ir_binding_arity_mismatch", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_bind)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (params (c u64)) (ret u64) (effects)))
  (types
    (impl Tr u64
      (assoc type Item (type-params (U V)) (Box U V))
      (fn g (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 0)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding for Item must declare 1 type parameter",
        ("parse", "check"))
    add("ir_binding_duplicate_param", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_binddup)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (params (c u64)) (ret u64) (effects)))
  (types
    (impl Tr u64
      (assoc type Item (type-params (U U)) (Box U))
      (fn g (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 0)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_DUPLICATE_NAME", "NAME",
        "duplicate associated type type parameter U",
        ("parse", "check"))
    add("ir_projection_too_many_args", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_proj)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params (x (assoc-type Tr Item u64 bool bool))) (ret u32)
      (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 2",
        ("parse", "check"))
    add("ir_projection_missing_args", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_proj2)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params (x (assoc-type Tr Item u64))) (ret u32)
      (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 0",
        ("parse", "check"))
    add("ir_projection_non_gat_extra_args", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_proj3)
  (trait Tr (assoc type Item)
    (fn g (params (c u64)) (ret u64) (effects)))
  (functions
    (fn main (params (x (assoc-type Tr Item u64 u64))) (ret u32)
      (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_INVALID", "TYPE",
        "assoc-type must be (assoc-type TRAIT ITEM TYPE)",
        ("parse", "check"))
    add("ir_list_projection_too_many_args", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_list)
  (trait Tr (assoc type Item (type-params (T)))
    (fn g (params (c u64)) (ret (Item bool bool)) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_MISMATCH", "TYPE",
        "associated type Tr.Item expects 1 type argument, got 2",
        ("parse", "check"))
    add("ir_binding_non_gat_shape_old", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_old)
  (trait Tr (assoc type Item)
    (fn g (params (c u64)) (ret u64) (effects)))
  (types
    (impl Tr u64
      (assoc type Item (type-params (T)) u64)
      (fn g (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 0)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TYPE_INVALID", "TYPE",
        "impl associated type binding must be (assoc type NAME TYPE)",
        ("parse", "check"))
    add("ir_binding_missing", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_miss)
  (trait Tr (assoc type Item (type-params (T))))
  (types
    (impl Tr u64))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TRAIT_METHOD", "TYPE",
        "impl Tr u64 is missing associated type Item",
        ("parse", "check"))
    add("ir_binding_extra", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_extra)
  (trait Tr (assoc type Item (type-params (T))))
  (types
    (impl Tr u64
      (assoc type Extra (type-params (U)) U)
      (assoc type Item (type-params (U)) U)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_TRAIT_METHOD", "TYPE",
        "impl Tr u64 has extra associated type Extra",
        ("parse", "check"))
    add("ir_binding_duplicate", "main.anlir",
        '''(anlir 1 (module smoke.gat_neg_ir_dup)
  (trait Tr (assoc type Item (type-params (T))))
  (types
    (impl Tr u64
      (assoc type Item (type-params (U)) U)
      (assoc type Item (type-params (U)) u64)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
''',
        "E_IMPL_CONFLICT", "TYPE",
        "conflicting associated type Item in impl Tr u64",
        ("parse", "check"))

    for label, filename, source, code, rule, message, commands in neg:
        path = write_case("neg_" + label, filename, source)
        expect_diag(label, path, code, rule, message, commands)


def test_gate_forms():
    # Stage-7B supported GAT forms check successfully after structural
    # validation; projections in concrete impls, default bodies and generic
    # functions are part of the 7B implementation.
    supported = [
        ("gat_single_decl", "main.anl", '''(anl 1
  (module smoke.gate_single)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_multi_decl", "main.anl", '''(anl 1
  (module smoke.gate_multi)
  (trait Tr (assoc type Item (type-params (T U)))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_method_projection", "main.anl", '''(anl 1
  (module smoke.gate_sig)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_nested_projection", "main.anl", '''(anl 1
  (module smoke.gate_nested)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item (Box bool))) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_explicit_projection", "main.anl", '''(anl 1
  (module smoke.gate_explicit)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self))
      (ret (assoc-type Tr Item Self u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_impl_binding", "main.anl", '''(anl 1
  (module smoke.gate_impl)
  (type struct Box (type-params (T)) (field value T))
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (impl Tr u64
    (assoc type Item (type-params (U)) (Box U))
    (fn get (params (c u64)) (ret (Box u64)) (effects)
      (return (make (Box u64) (field value c)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_const_trait_target", "main.anl", '''(anl 1
  (module smoke.gate_const)
  (trait Tr (assoc type Item (type-params (T))) (assoc const N u64 1)
    (fn get (params (c Self)) (ret u64) (effects)
      (return (const.trait (Tr (Item u64)) N))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_ir_trait_projection", "main.anlir", '''(anlir 1
  (module smoke.gate_ir)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c u64)) (ret (Item bool)) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
'''),
        ("gat_ir_impl_projection", "main.anlir", '''(anlir 1
  (module smoke.gate_ir_impl)
  (trait Tr (assoc type Item (type-params (T)))
    (fn get (params (c u64)) (ret u64) (effects)))
  (types
    (type struct Box (type-params (T)) (field value T))
    (impl Tr u64
      (assoc type Item (type-params (U)) (Box U))
      (fn get (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 0)) (return %0))))))
  (functions
    (fn use (params (x (assoc-type Tr Item u64 bool))) (ret u32)
      (effects)
      (blocks (block @entry
        (drop $x)
        (let %0 (const u32 0))
        (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (const u32 0))
        (return %0))))))
'''),
        ("gat_generic_impl_binding", "main.anl", '''(anl 1
  (module smoke.gate_genimpl)
  (type struct Box (type-params (T)) (field value T))
  (type struct Pair (type-params (A B)) (field first A) (field second B))
  (trait Container (assoc type Item (type-params (T))))
  (impl (type-params (T)) Container (Box T)
    (assoc type Item (type-params (U)) (Pair T U)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
        ("gat_supertrait", "main.anl", '''(anl 1
  (module smoke.gate_super)
  (trait Base (fn b (params (c Self)) (ret u64) (effects)))
  (trait Tr (assoc type Item (type-params (T)))
    (supertrait Base)
    (fn get (params (c Self)) (ret (Item u64)) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
    ]
    for label, filename, source in supported:
        path = write_case("gate_" + label, filename, source)
        expect_check_ok(label, path)

    # Empty GAT parameter list is a malformed declaration with a stable
    # structural diagnostic across all CLI commands.
    gate_cases = [
        ("gat_empty_params", "main.anl", '''(anl 1
  (module smoke.gate_empty)
  (trait Tr (assoc type Item (type-params ()))
    (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''),
    ]
    for label, filename, source in gate_cases:
        path = write_case("gate_" + label, filename, source)
        expect_empty_params_rejection(label, path, full_matrix=True)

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
    for needle in ("call.trait", "vtable", "assoc-type", "assoc type",
                   "type-params"):
        if needle in t1:
            fail(f"{label}: trait metadata leaked into LLVM IR: {needle}")
    PAIR_COUNT += 1


def test_dual_backend_regressions():
    traits_src = '''(anl 1
  (module smoke.gat_regress_traits)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (assoc type Item)
    (fn get (params (c Self)) (ret Item) (effects)))
  (trait Child
    (supertrait Base)
    (assoc const N u64 (const u64 4))
    (assoc type Extra)
    (fn total (params (c Self)) (ret u64) (effects)
      (return (add (const.trait (Child Self) N) (const u64 1)))))
  (impl Base bool
    (assoc type Item bool)
    (fn get (params (c bool)) (ret bool) (effects) (return c)))
  (impl Child bool
    (assoc const N 9)
    (assoc type Extra u64)
    (fn total (params (c bool)) (ret u64) (effects)
      (return (add (const.trait (Child bool) N) (const u64 2)))))
  (impl (type-params (T)) Base (Box T)
    (assoc type Item T)
    (fn get (params (c (Box T))) (ret T) (effects)
      (let v (get c value)) (drop c) (return v)))
  (fn main (params) (ret u32) (effects io)
    (let b (call.trait (Base bool) get (const bool true)))
    (println (const.trait (Child bool) N))
    (println (call.trait (Child bool) total (const bool true)))
    (println b)
    (let box (make (Box u64) (field value (const u64 21))))
    (println (call.trait (Base (Box u64)) get box))
    (return (const u32 0))))
'''
    p = write_case("regress_traits", "main.anl", traits_src)
    check_dual("stage2_6_traits_regression", p, b"9\n11\ntrue\n21\n")

    plain_src = '''(anl 1
  (module smoke.gat_regress_plain)
  (type struct Box (type-params (T)) (field value T))
  (fn get_box (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (get b value)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 8))))
    (println (call (inst get_box u64) b))
    (return (const u32 0))))
'''
    p = write_case("regress_plain", "main.anl", plain_src)
    check_dual("trait_free_generic_regression", p, b"8\n")

    # Trait-free lowering output stays deterministic and free of trait/GAT
    # forms, and trait-free .anh output keeps no trait/impl sections.
    r1 = run(["lower", p])
    r2 = run(["lower", p])
    if r1.returncode != 0 or r1.stderr or r1.stdout != r2.stdout:
        fail("trait-free lower not deterministic", r1.stdout, r2.stdout)
    low = r1.stdout.decode("utf-8", "replace")
    for needle in ("(trait", "(impl", "(assoc type", "(assoc-type",
                   "(traits", "(impls"):
        if needle in low:
            fail(f"trait-free lower gained trait/GAT form {needle!r}", low)
    a1 = run(["anh", p])
    a2 = run(["anh", p])
    if a1.returncode != 0 or a1.stderr or a1.stdout != a2.stdout:
        fail("trait-free anh not deterministic", a1.stdout, a1.stderr)
    if b"(traits" in a1.stdout or b"(impls" in a1.stdout or \
            b"assoc type" in a1.stdout:
        fail("trait-free .anh gained trait/impl/assoc sections", a1.stdout)


def test_sanitized_compiler():
    global SAN_COUNT
    path = TMP / "roundtrip_anl" / "main.anl"
    r = run(["lower", path], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower GAT", r.stderr)
    if r.returncode != 0 or b"(assoc type Item (type-params (T)))" not in r.stdout:
        fail("sanitized GAT lower mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    bad = TMP / "neg_decl_duplicate_param" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized structural negative", r.stderr)
    if r.returncode != 1 or b"E_DUPLICATE_NAME" not in r.stderr:
        fail("sanitized negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    gate = TMP / "gate_gat_empty_params" / "main.anl"
    r = run(["check", gate], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized empty-params negative", r.stderr)
    if r.returncode != 1 or GAT_EMPTY_TEXT.encode() not in r.stderr:
        fail("sanitized empty-params mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    ir = TMP / "neg_ir_decl_bad_type_params" / "main.anlir"
    r = run(["parse", ir], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized core parser negative", r.stderr)
    if r.returncode != 1 or b"E_TYPE_INVALID" not in r.stderr:
        fail("sanitized core parser negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1


def main():
    test_roundtrip_and_imports()
    test_structural_negatives()
    test_gate_forms()
    test_dual_backend_regressions()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_GAT_SYNTAX_OK: {ROUNDTRIP_COUNT} roundtrip/import checks, "
          f"{NEG_COUNT} structural negative checks, {GATE_COUNT} GAT gate "
          f"checks, {PAIR_COUNT} dual-backend positive checks, "
          f"{SAN_COUNT} sanitized compiler checks, {asan_note}")
    print("traits gat syntax smoke ok")


if __name__ == "__main__":
    main()
