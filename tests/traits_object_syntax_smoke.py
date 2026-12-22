#!/usr/bin/env python3
"""BA-005 stage 8A trait objects and method values syntax/diagnostic smoke test.

Covers:
- `.anl` frontend, `.anlir` Core parser and import expansion structurally
  parse and preserve `(dyn Trait)`, `(dyn.make ...)`, `(call.dyn ...)` and all
  three `(method ...)` forms through `lower` and `.anlir` round-trips;
- malformed dyn types, unknown traits and malformed dyn.make/call.dyn/method
  forms produce stable `E_TYPE_INVALID`/`E_UNKNOWN_NAME` diagnostics;
- `E_TRAIT_OBJECT` is emitted for non-object-safe traits in dyn.make/call.dyn
  and for an unbound `(method (TRAIT (dyn Trait)) METHOD)` form;
- structurally valid unsupported execution paths are uniformly rejected after
  structural validation (`(dyn Trait)` keeps `unknown type dyn`,
  dyn.make/call.dyn report explicit `E_UNSUPPORTED`, method values keep the
  existing `unknown expression form` rejection), on `.anl`, `.anlir` and
  imports, across check/parse/run/emit-llvm/build/native-run and `--json`;
- existing non-trait generics and static trait/impl dispatch remain unchanged
  on both the interpreter and LLVM native backend with ASan/LSan;
- the sanitized compiler handles the new forms without sanitizer reports.
Prints TRAITS_OBJECT_SYNTAX_OK on success.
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
    raise SystemExit("sanitized anlangc missing; run make traits-object-syntax-test")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-object-syntax-"))
ROUNDTRIP_COUNT = 0
NEG_COUNT = 0
GATE_COUNT = 0
PAIR_COUNT = 0
SAN_COUNT = 0
CMD_COUNT = 0

OBJ_TRAIT = '''  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))'''

BAD_SELF_TRAIT = '''  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))'''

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
    global CMD_COUNT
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
    CMD_COUNT += 1


def expect_diag(label, path, code, rule, message,
                commands=("parse", "check")):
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


def expect_gate(label, path, code, rule, message, full_matrix=False,
                parse_can_pass=False):
    global GATE_COUNT, CMD_COUNT
    pattern = diag_regex(code, rule, message)
    for cmd in ("parse", "check"):
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if cmd == "parse" and parse_can_pass:
            if r.returncode != 0 or "parse ok:" not in out or err:
                fail(f"{label}/{cmd}: expected parse ok, got {r.returncode}",
                     text)
            CMD_COUNT += 1
            continue
        if r.returncode != 1:
            fail(f"{label}/{cmd}: expected exit code 1, got {r.returncode}",
                 text)
        if not re.match(pattern, first_line(text)):
            fail(f"{label}/{cmd}: gate diagnostic mismatch", text)
        if out.strip():
            fail(f"{label}/{cmd}: unexpected stdout before gate", out)
        assert_no_crash(f"{label}/{cmd}", text)
    expect_json(label, path, code, rule, message)
    if full_matrix:
        for cmd in ("run",):
            r = run([cmd, path])
            out = r.stdout.decode("utf-8", "replace")
            err = r.stderr.decode("utf-8", "replace")
            text = out + err
            if r.returncode != 1 or not re.match(pattern, first_line(text)):
                fail(f"{label}/{cmd}: unified rejection mismatch", text)
            if out.strip():
                fail(f"{label}/{cmd}: unexpected program stdout", out)
            assert_no_crash(f"{label}/{cmd}", text)
            CMD_COUNT += 1
        ll = TMP / f"gate_{label}.ll"
        r = run(["emit-llvm", path, ll])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/emit-llvm: unified rejection mismatch", text)
        if ll.exists():
            fail(f"{label}/emit-llvm: wrote LLVM IR despite gate")
        CMD_COUNT += 1
        exe = TMP / f"gate_{label}.bin"
        r = run(["build", path, "-o", exe])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/build: unified rejection mismatch", text)
        if exe.exists():
            fail(f"{label}/build: produced binary despite gate")
        CMD_COUNT += 1
        r = run(["native-run", path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1 or not re.match(pattern, first_line(text)):
            fail(f"{label}/native-run: unified rejection mismatch", text)
        assert_no_crash(f"{label}/native-run", text)
        CMD_COUNT += 1
    GATE_COUNT += 1


def test_roundtrip_and_imports():
    global ROUNDTRIP_COUNT
    src = f'''(anl 1
  (module smoke.obj_syntax_rt)
  (type struct Holder (type-params (T)) (field value T))
  (type struct Wrap (field value (dyn Tr)))
{OBJ_TRAIT}
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn by_fn_type
    (params (f (fn (params (dyn Tr)) (ret u64) (effects))))
    (ret u32) (effects)
    (return (const u32 0)))
  (fn takes_dyn (params (d (dyn Tr))) (ret u64) (effects)
    (return (call.dyn Tr get d)))
  (fn makes_dyn (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn methods (params (x u64)) (ret u32) (effects)
    (let f (method (Tr u64) get x))
    (let g (method Tr get x))
    (let h (method (Tr u64) get))
    (drop f) (drop g) (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    path = write_case("roundtrip_anl", "main.anl", src)
    r1 = run(["lower", path])
    if r1.returncode != 0 or r1.stderr:
        fail("lower dyn syntax source failed", r1.stdout, r1.stderr)
    r2 = run(["lower", path])
    if r2.returncode != 0 or r2.stderr or r1.stdout != r2.stdout:
        fail("lower dyn syntax source not deterministic", r1.stdout, r2.stdout)
    low = r1.stdout.decode("utf-8", "replace")
    for needle in (
            "(field value (dyn Tr))",
            "(params (f (fn (params (dyn Tr)) (ret u64) (effects))))",
            "(params (d (dyn Tr)))",
            "(dyn.make Tr ",
            "(call.dyn Tr get ",
            "(method (Tr u64) get ",
            "(method Tr get ",
            "(method (Tr u64) get)"):
        if needle not in low:
            fail(f"lowered dyn Core missing {needle!r}", low)
    if low.count("(dyn Tr)") < 4:
        fail("lowered dyn type not preserved in all positions", low)
    core = TMP / "roundtrip.anlir"
    core.write_bytes(r1.stdout)
    # The saved lowered Core is structurally accepted and rejected by the
    # execution-path gate (dyn.make has priority over the plain dyn type).
    expect_gate(
        "anlir_roundtrip_combined", core, "E_UNSUPPORTED", "TYPE",
        "method values for methods with region parameters are not supported "
        "in this version", parse_can_pass=True)
    ROUNDTRIP_COUNT += 1

    # Import expansion preserves all four forms and mangles imported traits.
    d = TMP / "import_dyn"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.obj_syntax_imp_lib)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.obj_syntax_imp_main)
  (import "lib.anl" (only Tr helper))
  (fn takes (params (d (dyn Tr))) (ret u64) (effects)
    (return (call.dyn Tr get d)))
  (fn makes (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn methods (params (x u64)) (ret u32) (effects)
    (let f (method (Tr u64) get x))
    (let g (method Tr get x))
    (let h (method (Tr u64) get))
    (drop f) (drop g) (drop h)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    r = run(["lower", main_path])
    if r.returncode != 0 or r.stderr:
        fail("lower imported dyn module failed", r.stdout, r.stderr)
    low = r.stdout.decode("utf-8", "replace")
    mangled = "smoke__obj_syntax_imp_lib__Tr"
    for needle in (f"(dyn {mangled})", f"(dyn.make {mangled} ",
                   f"(call.dyn {mangled} get ",
                   f"(method ({mangled} u64) get ",
                   f"(method {mangled} get ",
                   f"(method ({mangled} u64) get)"):
        if needle not in low:
            fail(f"import expansion lost resolved dyn form {needle!r}", low)
    expect_gate(
        "imported_dyn_gate", main_path, "E_TRAIT_BOUND", "TYPE",
        "no impl of trait smoke__obj_syntax_imp_lib__Tr for type u64",
        parse_can_pass=True)
    ROUNDTRIP_COUNT += 1

    # Trait not visible in the importing module reports an unknown trait.
    bad_imp = TMP / "import_dyn_missing_trait"
    bad_imp.mkdir()
    (bad_imp / "lib.anl").write_text('''(anl 1
  (module smoke.obj_syntax_imp_missing_lib)
  (trait Hidden
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    bad_main = bad_imp / "main.anl"
    bad_main.write_text('''(anl 1
  (module smoke.obj_syntax_imp_missing_main)
  (import "lib.anl" (only helper))
  (fn takes (params (d (dyn Hidden))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (call helper))))
''', encoding="utf-8")
    expect_diag("import_unknown_trait", bad_main, "E_UNKNOWN_NAME", "NAME",
                "unknown trait Hidden")
    ROUNDTRIP_COUNT += 1


def test_anlir_forms():
    global GATE_COUNT, ROUNDTRIP_COUNT
    trait = ("  (trait Tr (fn get (regions r) (params (x (ref r Self))) "
             "(ret u64) (effects)))\n")
    main_fn = '''    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
'''
    # Stage 8B: valid `(dyn Trait)` in .anlir is accepted and round-trips.
    ir_pos = ("(anlir 1 (module smoke.obj_syntax_ir_dyn_type)\n" + trait +
              '''  (functions
    (fn use (params (x (dyn Tr))) (ret u32) (effects)
      (blocks (block @entry (drop $x) (let %0 (const u32 0)) (return %0))))
''' + main_fn + "  ))\n")
    pos_path = write_case("ir_dyn_type_pos", "main.anlir", ir_pos)
    r = run(["check", pos_path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text or r.stderr:
        fail("ir_dyn_type positive check failed", text)
    r = run(["run", pos_path])
    if r.returncode != 0 or r.stdout != b"0\n" or r.stderr:
        fail("ir_dyn_type positive run failed", r.stdout, r.stderr)
    exe = TMP / "ir_dyn_type_pos.bin"
    r = run(["build", pos_path, "-o", exe, "--force"])
    if r.returncode != 0 or r.stderr:
        fail("ir_dyn_type positive build failed", r.stdout, r.stderr)
    llp = TMP / "ir_dyn_type_pos.ll"
    r = run(["emit-llvm", pos_path, llp])
    if r.returncode != 0 or r.stderr or not llp.exists():
        fail("ir_dyn_type positive emit failed", r.stdout, r.stderr)
    if "anl_vtable" in llp.read_text(encoding="utf-8", errors="replace"):
        fail("ir_dyn_type positive leaked vtable metadata")
    ROUNDTRIP_COUNT += 1
    forms = [
        ("ir_dyn_make", '''  (functions
    (fn f (params (x u64)) (ret u32) (effects alloc)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (dyn.make Tr %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))
''' + main_fn + "  ))\n",
         "E_TRAIT_BOUND", "TYPE",
         "no impl of trait Tr for type u64"),
        ("ir_call_dyn", '''  (functions
    (fn f (params (x u64)) (ret u64) (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (call.dyn Tr get %0))
        (return %1))))
''' + main_fn + "  ))\n",
         "E_TYPE_MISMATCH", "TYPE",
         "call.dyn receiver type mismatch"),
        ("ir_method", '''  (functions
    (fn f (params (x u64)) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (method (Tr u64) get %0))
        (let %2 (const u32 0))
        (return %2))))
''' + main_fn + "  ))\n",
         "E_TRAIT_BOUND", "TYPE",
         "no impl of trait Tr for type u64"),
    ]
    for label, functions, code, rule, msg in forms:
        src = ("(anlir 1 (module smoke.obj_syntax_" + label + ")\n" +
               trait + functions)
        path = write_case(label, "main.anlir", src)
        expect_gate(label, path, code, rule, msg,
                    full_matrix=(label in ("ir_dyn_make", "ir_call_dyn",
                                           "ir_method")),
                    parse_can_pass=(label in ("ir_dyn_make", "ir_call_dyn",
                                              "ir_method")))
        ROUNDTRIP_COUNT += 1

    # Malformed / unknown trait forms in .anlir share the same structural
    # diagnostics as the .anl frontend (no FORMAT [SYNTAX] unknown type form).
    bad = [
        ("ir_dyn_malformed_empty", '''(anlir 1 (module smoke.obj_syntax_ir_bad1)
  (trait Tr (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn use (params (x (dyn))) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE", "dyn type must be (dyn TRAIT)"),
        ("ir_dyn_malformed_multi", '''(anlir 1 (module smoke.obj_syntax_ir_bad2)
  (trait Tr (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Tr2 (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn use (params (x (dyn Tr Tr2))) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
         "dyn type takes exactly one trait in this version"),
        ("ir_dyn_unknown_trait", '''(anlir 1 (module smoke.obj_syntax_ir_bad3)
  (functions
    (fn use (params (x (dyn Nope))) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope"),
        ("ir_dyn_make_unknown_trait", '''(anlir 1 (module smoke.obj_syntax_ir_bad4)
  (functions
    (fn f (params (x u64)) (ret u32) (effects alloc)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (dyn.make Nope %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope"),
        ("ir_call_dyn_unknown_method", '''(anlir 1 (module smoke.obj_syntax_ir_bad5)
  (trait Tr (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn f (params (x u64)) (ret u64) (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (call.dyn Tr nope %0))
        (return %1))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait method Tr.nope"),
        ("ir_method_unknown_trait", '''(anlir 1 (module smoke.obj_syntax_ir_bad6)
  (functions
    (fn f (params (x u64)) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (method (Nope u64) get %0))
        (let %2 (const u32 0))
        (return %2))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope"),
        ("ir_method_partial_application", '''(anlir 1 (module smoke.obj_syntax_ir_bad7)
  (trait Tr (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn f (params (x u64)) (ret u32) (effects)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (method (Tr u64) get %0 %0))
        (let %2 (const u32 0))
        (return %2))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
         "method value takes only a receiver; partial application is not "
         "supported in this version"),
        ("ir_dyn_object_unsafe", '''(anlir 1 (module smoke.obj_syntax_ir_bad8)
  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))
  (functions
    (fn f (params (x u64)) (ret u32) (effects alloc)
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (dyn.make Bad %0))
        (drop %1)
        (let %2 (const u32 0))
        (return %2))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value"),
    ]
    for label, source, code, rule, msg in bad:
        path = write_case(label, "main.anlir", source)
        expect_diag(label, path, code, rule, msg)
        ROUNDTRIP_COUNT += 1


def test_structural_negatives():
    neg = []

    def body(src_body, pre=OBJ_TRAIT, ret="u32"):
        return f'''(anl 1
  (module smoke.obj_syntax_neg)
{pre}
  (fn f (params (x u64)) (ret {ret}) (effects alloc)
    {src_body})
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''

    def add(label, source, code, rule, msg, filename="main.anl",
            commands=("parse", "check")):
        neg.append((label, filename, source, code, rule, msg, commands))

    add("bare_dyn", '''(anl 1
  (module smoke.obj_syntax_bare)
  (fn f (params (x dyn)) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "dyn type must be (dyn TRAIT)")
    add("dyn_empty_list", '''(anl 1
  (module smoke.obj_syntax_empty)
  (fn f (params (x (dyn))) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "dyn type must be (dyn TRAIT)")
    add("dyn_non_atom_arg", f'''(anl 1
  (module smoke.obj_syntax_nonatom)
{OBJ_TRAIT}
  (fn f (params (x (dyn (Tr)))) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE", "dyn type must be (dyn TRAIT)")
    add("dyn_multi_trait", f'''(anl 1
  (module smoke.obj_syntax_multi)
{OBJ_TRAIT}
  (trait Tr2 (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x (dyn Tr Tr2))) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "dyn type takes exactly one trait in this version")
    add("dyn_unknown_trait", '''(anl 1
  (module smoke.obj_syntax_unknown)
  (fn f (params (x (dyn Nope))) (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("dyn_unknown_trait_return", '''(anl 1
  (module smoke.obj_syntax_unknown_ret)
  (fn f (params) (ret (dyn Nope)) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("dyn_unknown_trait_field", '''(anl 1
  (module smoke.obj_syntax_unknown_field)
  (type struct S (field value (dyn Nope)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("dyn_unknown_trait_generic_arg", '''(anl 1
  (module smoke.obj_syntax_unknown_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn f (params (x (Box (dyn Nope)))) (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("dyn_unknown_trait_fn_type", '''(anl 1
  (module smoke.obj_syntax_unknown_fntype)
  (fn f (params (cb (fn (params (dyn Nope)) (ret u64) (effects))))
    (ret u32) (effects) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("dyn_make_missing_expr", body("(let d (dyn.make Tr)) (drop d) "
                                      "(return (const u32 0))"),
        "E_TYPE_INVALID", "TYPE",
        "dyn.make must be (dyn.make TRAIT EXPR)")
    add("dyn_make_bad_trait_atom", '''(anl 1
  (module smoke.obj_syntax_make_bad)
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make 5 x))
    (drop d)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "dyn.make must be (dyn.make TRAIT EXPR)")
    add("dyn_make_unknown_trait", body(
        "(let d (dyn.make Nope x)) (drop d) (return (const u32 0))"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("call_dyn_missing_receiver", body(
        "(return (call.dyn Tr get))", ret="u64"),
        "E_TYPE_INVALID", "TYPE",
        "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)")
    add("call_dyn_bad_method_name", body(
        "(return (call.dyn Tr 5 x))", ret="u64"),
        "E_TYPE_INVALID", "TYPE",
        "call.dyn method must be a method name")
    add("call_dyn_unknown_trait", body(
        "(return (call.dyn Nope get x))", ret="u64"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("call_dyn_unknown_method", body(
        "(return (call.dyn Tr nope x))", ret="u64"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait method Tr.nope")
    add("method_partial_application", body(
        "(let g (method (Tr u64) get x x)) (drop g) "
        "(return (const u32 0))"),
        "E_TYPE_INVALID", "TYPE",
        "method value takes only a receiver; partial application is not "
        "supported in this version")
    add("method_unknown_trait", body(
        "(let g (method (Nope u64) get x)) (drop g) "
        "(return (const u32 0))"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("method_short_unknown_trait", body(
        "(let g (method Nope get x)) (drop g) "
        "(return (const u32 0))"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait Nope")
    add("method_unknown_method", body(
        "(let g (method Tr nope x)) (drop g) "
        "(return (const u32 0))"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait method Tr.nope")
    add("method_bad_method_name", body(
        "(let g (method (Tr u64) 5 x)) (drop g) "
        "(return (const u32 0))"),
        "E_TYPE_INVALID", "TYPE",
        "method value method must be a method name")
    add("method_bad_shape_missing_method", f'''(anl 1
  (module smoke.obj_syntax_method_shape)
{OBJ_TRAIT}
  (fn f (params (x u64)) (ret u32) (effects)
    (let g (method (Tr u64))) (drop g) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form")
    add("method_object_unsafe_dyn_unbound", f'''(anl 1
  (module smoke.obj_syntax_method_dyn)
{OBJ_TRAIT}
  (fn f (params) (ret u32) (effects)
    (let g (method (Tr (dyn Tr)) get)) (drop g)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE", "dyn method value requires a receiver")
    add("dyn_make_object_safe_self_value", f'''(anl 1
  (module smoke.obj_syntax_obj1)
{BAD_SELF_TRAIT}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value")
    add("dyn_make_object_safe_assoc_type", '''(anl 1
  (module smoke.obj_syntax_obj2)
  (trait Bad
    (assoc type Item)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: associated type Item")
    add("dyn_make_object_safe_assoc_const", '''(anl 1
  (module smoke.obj_syntax_obj3)
  (trait Bad
    (assoc const N u64 1)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: associated const N")
    add("dyn_make_object_safe_returns_self", '''(anl 1
  (module smoke.obj_syntax_obj4)
  (trait Bad
    (fn get (regions r) (params (x (ref r Self))) (ret Self) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get returns Self")
    add("dyn_make_object_safe_mentions_self", '''(anl 1
  (module smoke.obj_syntax_obj5)
  (trait Bad
    (fn get (regions r) (params (x (ref r Self)) (y Self)) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get mentions Self outside "
         "receiver")
    add("dyn_make_object_safe_supertrait", f'''(anl 1
  (module smoke.obj_syntax_obj6)
{BAD_SELF_TRAIT}
  (trait Child
    (supertrait Bad)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Child x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Child is not object-safe: supertrait Bad is not object-safe")
    add("call_dyn_object_safe_self_value", f'''(anl 1
  (module smoke.obj_syntax_obj7)
{BAD_SELF_TRAIT}
  (fn f (params (x u64)) (ret u64) (effects)
    (return (call.dyn Bad get x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value")
    add("method_object_safe_dyn_receiver_bound", f'''(anl 1
  (module smoke.obj_syntax_obj8)
{BAD_SELF_TRAIT}
  (fn f (params) (ret u32) (effects)
    (let g (method (Bad (dyn Bad)) get (const u64 1))) (drop g)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value")
    # Imported unknown trait on dyn.make.
    add("dyn_make_unknown_via_fn", body(
        "(let d (dyn.make Missing x)) (drop d) (return (const u32 0))"),
        "E_UNKNOWN_NAME", "NAME", "unknown trait Missing")

    for label, filename, source, code, rule, msg, commands in neg:
        path = write_case("neg_" + label, filename, source)
        expect_diag(label, path, code, rule, msg, commands)


def test_gates():
    trait = ("  (trait Tr (fn get (regions r) (params (x (ref r Self))) "
             "(ret u64) (effects)))")
    cases = [
        ("gate_dyn_make", f'''(anl 1
  (module smoke.obj_syntax_gate_m)
{trait}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Tr x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
         "no impl of trait Tr for type u64"),
        ("gate_call_dyn", f'''(anl 1
  (module smoke.obj_syntax_gate_c)
{trait}
  (fn f (params (x u64)) (ret u64) (effects)
    (return (call.dyn Tr get x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
         "call.dyn receiver type mismatch"),
        ("gate_method_short", f'''(anl 1
  (module smoke.obj_syntax_gate_m1)
{trait}
  (fn f (params (x u64)) (ret u32) (effects)
    (let g (method Tr get x)) (drop g) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
         "no impl of trait Tr for type u64"),
        ("gate_method_explicit", f'''(anl 1
  (module smoke.obj_syntax_gate_m2)
{trait}
  (fn f (params (x u64)) (ret u32) (effects)
    (let g (method (Tr u64) get x)) (drop g) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE",
         "no impl of trait Tr for type u64"),
        ("gate_method_unbound", f'''(anl 1
  (module smoke.obj_syntax_gate_m3)
{trait}
  (fn f (params) (ret u32) (effects)
    (let g (method (Tr u64) get)) (drop g) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "method values for methods with region parameters are not supported "
         "in this version"),
    ]
    for label, source, code, rule, msg in cases:
        path = write_case(label, "main.anl", source)
        expect_gate(label, path, code, rule, msg,
                    full_matrix=label in ("gate_dyn_make",
                                          "gate_call_dyn", "gate_method_short"),
                    parse_can_pass=(label in ("gate_dyn_make", "gate_call_dyn",
                                              "gate_method_short",
                                              "gate_method_explicit",
                                              "gate_method_unbound")))
    # Stage 8B: previously gated object-safe dyn type is accepted.
    pos_type = f'''(anl 1
  (module smoke.obj_syntax_gate_t_pos)
{trait}
  (fn use (params (x (dyn Tr))) (ret u32) (effects)
    (drop x) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    pos_path = write_case("gate_dyn_type_pos", "main.anl", pos_type)
    r = run(["check", pos_path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 0 or "check ok:" not in text or r.stderr:
        fail("gate_dyn_type positive check failed", text)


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
    for needle in ("call.trait", "vtable", "dyn.make", "call.dyn",
                   "(method "):
        if needle in t1:
            fail(f"{label}: dyn/trait metadata leaked into LLVM IR: {needle}")
    PAIR_COUNT += 1


def test_dual_backend_regressions():
    static_trait = '''(anl 1
  (module smoke.obj_syntax_regress_trait)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (trait Counted
    (assoc const N u64 3)
    (fn count (params (c Self)) (ret u64) (effects)
      (return (const.trait (Counted Self) N))))
  (impl Counted u64
    (assoc const N 4))
  (fn wrapper_first (params (c u64)) (ret u64) (effects)
    (return (call.trait (Container u64) first c)))
  (fn apply
    (params (f (fn (params u64) (ret u64) (effects))) (x u64))
    (ret u64) (effects)
    (return (call.fn f x)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) first (const u64 5)))
    (let y (call.trait (Counted u64) count (const u64 0)))
    (let z (call apply (fnref wrapper_first) (const u64 6)))
    (println (add x (add y z)))
    (return (const u32 0))))
'''
    p = write_case("regress_static_trait", "main.anl", static_trait)
    check_dual("static_trait_dispatch_regression", p, b"15\n")

    trait_free = '''(anl 1
  (module smoke.obj_syntax_regress_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn get_box (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (get b value)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 8))))
    (println (call (inst get_box u64) b))
    (return (const u32 0))))
'''
    p2 = write_case("regress_generic", "main.anl", trait_free)
    check_dual("trait_free_generic_regression", p2, b"8\n")
    r1 = run(["lower", p2])
    r2 = run(["lower", p2])
    if r1.returncode != 0 or r1.stderr or r1.stdout != r2.stdout:
        fail("trait-free lower not deterministic", r1.stdout, r2.stdout)
    low = r1.stdout.decode("utf-8", "replace")
    for needle in ("(dyn ", "dyn.make", "call.dyn", "(method "):
        if needle in low:
            fail(f"trait-free lower gained dyn form {needle!r}", low)
    a1 = run(["anh", p2])
    a2 = run(["anh", p2])
    if a1.returncode != 0 or a1.stderr or a1.stdout != a2.stdout:
        fail("trait-free anh not deterministic", a1.stdout, a1.stderr)
    if b"(trait-objects" in a1.stdout or b"dyn" in a1.stdout:
        fail("trait-free .anh gained dyn metadata", a1.stdout)


def test_sanitized_compiler():
    global SAN_COUNT
    path = TMP / "roundtrip_anl" / "main.anl"
    r = run(["lower", path], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower dyn syntax", r.stderr)
    if r.returncode != 0 or b"(dyn " not in r.stdout or \
            b"(dyn.make " not in r.stdout or \
            b"(call.dyn " not in r.stdout or \
            b"(method " not in r.stdout:
        fail("sanitized dyn lower mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    bad = TMP / "neg_dyn_multi_trait" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized structural negative", r.stderr)
    if r.returncode != 1 or b"E_TYPE_INVALID" not in r.stderr:
        fail("sanitized structural negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    obj = TMP / "neg_dyn_make_object_safe_self_value" / "main.anl"
    r = run(["check", obj], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized E_TRAIT_OBJECT negative", r.stderr)
    if r.returncode != 1 or b"E_TRAIT_OBJECT" not in r.stderr:
        fail("sanitized E_TRAIT_OBJECT mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    gate = TMP / "gate_dyn_make" / "main.anl"
    r = run(["check", gate], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized gate negative", r.stderr)
    if r.returncode != 1 or b"no impl of trait Tr for type u64" \
            not in r.stderr:
        fail("sanitized gate mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1

    ir = TMP / "ir_dyn_type_pos" / "main.anlir"
    r = run(["check", ir], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized core parser dyn", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout or r.stderr:
        fail("sanitized core parser dyn mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1


def main():
    test_roundtrip_and_imports()
    test_anlir_forms()
    test_structural_negatives()
    test_gates()
    test_dual_backend_regressions()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_OBJECT_SYNTAX_OK: {ROUNDTRIP_COUNT} roundtrip/import/IR "
          f"checks, {NEG_COUNT} structural negative checks, {GATE_COUNT} "
          f"post-structural gate checks, {PAIR_COUNT} dual-backend positive "
          f"checks, {CMD_COUNT} command/JSON checks, {SAN_COUNT} sanitized "
          f"compiler checks, {asan_note}")
    print("traits object syntax smoke ok")


if __name__ == "__main__":
    main()
