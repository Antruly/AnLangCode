#!/usr/bin/env python3
"""BA-005 stage 8B trait object safety, vtable layout and static construction.

Covers:
- object safety at `(dyn Trait)` type positions, `(dyn.make ...)` and
  `(call.dyn ...)`: trait type parameters, generic trait methods, associated
  types/consts, by-value/own `Self` receivers, `Self` outside borrowed
  receivers, recursive non-object-safe supertrait closures, default-body
  purity and duplicate/ambiguous forms with stable `E_TRAIT_OBJECT` messages;
- `(dyn.make ...)` static impl resolution, required `alloc` effect,
  `(dyn Trait)` two-pointer fat pointer layout, static read-only vtable
  layout/thunk/drop slot generation (`VTABLE_ABI_VERSION = 1`), supertrait
  closure depth-first slot order followed by trait method declaration order,
  deterministic internal symbols and two-run `emit-llvm` SHA-256 equality;
- `(drop ...)` exact-once consumption and release via the vtable drop slot,
  double-drop/use-after-move/unconsumed diagnostics, FFI/`(export c)` rejection
  with `trait-object type is not allowed in C ABI signatures`, and explicit
  `call.dyn` receiver/ownership gates in the stage 8B contract;
- reference interpreter and LLVM native backends (including ASan/LSan leak
  checks), sanitized compiler checks, trait-free/static-trait regression
  determinism and byte-clean trait-object-free metadata;
- existing `traits-object-syntax-test` / `traits-object-spec-test` contracts
  remain valid through the updated expectations.
Prints TRAITS_OBJECT_SAFETY_OK on success.
"""
import hashlib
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
DOCS_OBJECTS = ROOT / "docs" / "TRAITS_OBJECTS.md"
TRAITS_DOC = ROOT / "docs" / "TRAITS.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
CHANGELOG = ROOT / "CHANGELOG.md"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-object-safety-"))
POS_COUNT = 0
NEG_COUNT = 0
CMD_COUNT = 0
LAYOUT_COUNT = 0
SAN_COUNT = 0
REG_COUNT = 0
DOC_SYNC_COUNT = 0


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


def expect_diag(label, path, code, rule, message,
                commands=("parse", "check"), json_check=True,
                parse_may_pass=False):
    global NEG_COUNT, CMD_COUNT
    pattern = diag_regex(code, rule, message)
    for cmd in commands:
        r = run([cmd, path])
        out = r.stdout.decode("utf-8", "replace")
        err = r.stderr.decode("utf-8", "replace")
        text = out + err
        if cmd == "parse" and parse_may_pass and r.returncode == 0 and \
                "parse ok:" in out and not err:
            CMD_COUNT += 1
            continue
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
        CMD_COUNT += 1
    if json_check:
        r = run(["--json", "check", path])
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode != 1:
            fail(f"{label}/json: expected exit code 1, got {r.returncode}",
                 text)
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
                    obj.get("message") != message or \
                    not isinstance(obj.get("line"), int) or \
                    not isinstance(obj.get("column"), int):
                fail(f"{label}/json: diagnostic mismatch", obj)
            found = True
        if not found:
            fail(f"{label}/json: no JSON diagnostic line", text)
        CMD_COUNT += 1
    NEG_COUNT += 1


def expect_gate(label, path, code, rule, message, parse_may_pass=False):
    global NEG_COUNT, CMD_COUNT
    pattern = diag_regex(code, rule, message)
    expect_diag(label, path, code, rule, message,
                parse_may_pass=parse_may_pass)
    ll = TMP / f"{label}.ll"
    r = run(["emit-llvm", path, ll])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/emit-llvm: gate rejection mismatch", text)
    if ll.exists():
        fail(f"{label}/emit-llvm: wrote IR despite rejection")
    exe = TMP / f"{label}.bin"
    r = run(["build", path, "-o", exe])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/build: gate rejection mismatch", text)
    if exe.exists():
        fail(f"{label}/build: produced binary despite rejection")
    r = run(["run", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or not re.match(pattern, first_line(text)):
        fail(f"{label}/run: gate rejection mismatch", text)
    CMD_COUNT += 3
    NEG_COUNT += 1


def check_dual(label, path, expected_stdout=b"", expected_ret=0,
               expect_trait_object_ir=False):
    global POS_COUNT, CMD_COUNT
    rc = run(["check", path])
    text = (rc.stdout + rc.stderr).decode("utf-8", "replace")
    if rc.returncode != 0 or "check ok:" not in text or rc.stderr:
        fail(f"{label}: check failed", text)
    CMD_COUNT += 1
    ri = run(["run", path])
    expected = expected_stdout + f"{expected_ret}\n".encode()
    if ri.returncode != expected_ret or ri.stderr or ri.stdout != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode} expected={expected_ret}",
             "stdout: " + repr(ri.stdout),
             "expected: " + repr(expected),
             "stderr: " + ri.stderr.decode("utf-8", "replace"))
    POS_COUNT += 1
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
             "stderr: " + rn.stderr.decode("utf-8", "replace"))
    POS_COUNT += 1
    ll1 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".1.ll")
    ll2 = TMP / (re.sub(r"[^A-Za-z0-9_.-]", "_", label) + ".2.ll")
    for ll in (ll1, ll2):
        rl = run(["emit-llvm", path, ll])
        if rl.returncode != 0 or rl.stderr:
            fail(f"{label}: emit-llvm failed", rl.stdout, rl.stderr)
        CMD_COUNT += 1
    b1 = ll1.read_bytes()
    b2 = ll2.read_bytes()
    h1 = hashlib.sha256(b1).hexdigest()
    h2 = hashlib.sha256(b2).hexdigest()
    if b1 != b2 or h1 != h2:
        fail(f"{label}: emit-llvm not deterministic",
             f"sha1={h1} sha2={h2}")
    t1 = b1.decode("utf-8", "replace")
    for needle in ("call.trait", "dyn.make", "call.dyn", "(method ",
                   "(trait "):
        if needle and needle in t1:
            fail(f"{label}: unexpected IR text leaked: {needle!r}", t1[:2000])
    if expect_trait_object_ir:
        for needle in ("anl_vtable_", "{ ptr, ptr }", "internal constant"):
            if needle not in t1:
                fail(f"{label}: expected trait object IR missing {needle!r}",
                     t1[:4000])
    else:
        for needle in ("anl_vtable_", "anl_vtable_drop_", "anl_vtable_thunk_"):
            if needle in t1:
                fail(f"{label}: trait object metadata in non-dyn IR: {needle!r}")
    return t1


OBJ_TRAIT = '''  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))'''
OBJ_IMPL = '''  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))'''


def test_docs_and_sync():
    global DOC_SYNC_COUNT
    header = (ROOT / "include" / "anlangc" / "layout.h").read_text(
        encoding="utf-8")
    if "#define ANL_VTABLE_ABI_VERSION 1u" not in header:
        fail("layout.h missing ANL_VTABLE_ABI_VERSION = 1")
    doc = DOCS_OBJECTS.read_text(encoding="utf-8")
    for needle in ("阶段 8B", "VTABLE_ABI_VERSION = 1", "anl_vtable_",
                   "(dyn.make", "(drop", "E_TRAIT_OBJECT",
                   "make traits-object-safety-test",
                   "tests/traits_object_safety_smoke.py",
                   "TRAITS_OBJECT_SAFETY_OK",
                   "trait-object type is not allowed in C ABI signatures"):
        if needle not in doc:
            fail("docs/TRAITS_OBJECTS.md missing 8B text", needle)
    traits = TRAITS_DOC.read_text(encoding="utf-8")
    for needle in ("阶段 8B", "traits-object-safety-test",
                   "tests/traits_object_safety_smoke.py",
                   "TRAITS_OBJECT_SAFETY_OK", "TRAITS_OBJECTS.md"):
        if needle not in traits:
            fail("docs/TRAITS.md missing 8B text", needle)
    ai = AI_DOC.read_text(encoding="utf-8")
    for needle in ("traits-object-safety-test",
                   "tests/traits_object_safety_smoke.py",
                   "TRAITS_OBJECT_SAFETY_OK"):
        if needle not in ai:
            fail("docs/AI_TOOLING.md missing 8B text", needle)
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^traits-object-safety-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-object-safety-test target")
    if "python3 tests/traits_object_safety_smoke.py" not in makefile:
        fail("Makefile target does not run traits_object_safety_smoke.py")
    ci = CI.read_text(encoding="utf-8")
    if "make traits-object-safety-test" not in ci:
        fail("CI workflow missing make traits-object-safety-test step")
    sync = CHECK_SYNC.read_text(encoding="utf-8")
    for needle in ("traits-object-safety-test",
                   "tests/traits_object_safety_smoke.py"):
        if needle not in sync:
            fail("scripts/check_sync.py missing 8B sync", needle)
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("TRAITS_OBJECTS.md", "traits-object-safety-test",
                   "TRAITS_OBJECT_SAFETY_OK"):
        if needle not in changelog:
            fail("CHANGELOG.md missing 8B entry", needle)
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    for path in (STDLIB_DOC, SUBMODULE_STDLIB_DOC):
        text = path.read_text(encoding="utf-8")
        if "traits-object-safety-test" not in text or \
                "阶段 8B" not in text:
            fail(f"{path}: missing stage 8B status text")
    DOC_SYNC_COUNT += 1


def test_positive_dual_backend():
    basic = f'''(anl 1
  (module smoke.obj_safety_basic)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn make_one (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn consume (params (d (dyn Tr))) (ret u64) (effects io)
    (drop d)
    (println "dropped")
    (return (const u64 7)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 42))
    (let d (call make_one x))
    (let v (call consume d))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("pos_basic", "main.anl", basic)
    check_dual("basic_dyn_make_drop", p, b"dropped\n7\n", 0,
               expect_trait_object_ir=True)

    # Struct field containing dyn, automatic drop and method thunk with
    # arguments plus static (no receiver) method.
    holder = f'''(anl 1
  (module smoke.obj_safety_holder)
  (trait Tr
    (fn val (params (x u64)) (ret u64) (effects))
    (fn get (regions r) (params (x (ref r Self)) (k u32)) (ret u64) (effects)))
  (impl Tr u64
    (fn val (params (x u64)) (ret u64) (effects)
      (return (add x (const u64 1))))
    (fn get (regions a) (params (x (ref a u64)) (k u32)) (ret u64) (effects)
      (return (add (deref x) (cast wrap u64 k)))))
  (type struct Holder (field d (dyn Tr)) (field n u64))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 12))
    (let d (dyn.make Tr x))
    (let h (make Holder (field d d) (field n (const u64 3))))
    (let n (get h n))
    (drop h)
    (println n)
    (return (const u32 0))))
'''
    p = write_case("pos_holder", "main.anl", holder)
    check_dual("holder_field_and_multi_arg_thunk", p, b"3\n", 0,
               expect_trait_object_ir=True)

    # Default method bodies and blanket generic impl resolution.
    default = f'''(anl 1
  (module smoke.obj_safety_default)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (return (const u64 5))))
  (impl Tr u64)
  (fn box_it (type-params (T)) (bounds (Tr T))
    (params (x T)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 9))
    (let d (call (inst box_it u64) x))
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_default_generic", "main.anl", default)
    check_dual("default_method_and_generic_box", p, b"", 0,
               expect_trait_object_ir=True)

    blanket = f'''(anl 1
  (module smoke.obj_safety_blanket)
{OBJ_TRAIT}
  (impl (type-params (T)) Tr T
    (fn get (regions a) (params (x (ref a T))) (ret u64) (effects)
      (return (const u64 77))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_blanket", "main.anl", blanket)
    check_dual("blanket_impl_dyn_make", p, b"", 0,
               expect_trait_object_ir=True)

    # Borrowed view and extra stack/drop ordering.
    borrowed = f'''(anl 1
  (module smoke.obj_safety_borrow)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn take_ref (params (d (ref frame (dyn Tr)))) (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let r (with-borrow d b (call take_ref b)))
    (drop d)
    (return r)))
'''
    p = write_case("pos_borrow", "main.anl", borrowed)
    check_dual("borrowed_dyn_view", p, b"", 0,
               expect_trait_object_ir=True)

    # Imported trait/impl and dyn.make across modules.
    d = TMP / "pos_import"
    d.mkdir()
    (d / "lib.anl").write_text(f'''(anl 1
  (module smoke.obj_safety_imp_lib)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn helper (params) (ret u32) (effects) (return (const u32 1))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text(f'''(anl 1
  (module smoke.obj_safety_imp_main)
  (import "lib.anl" (only Tr helper))
  (fn use_it (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 5))
    (let d (call use_it x))
    (drop d)
    (println (call helper))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("imported_trait_object", main_path, b"1\n", 0,
               expect_trait_object_ir=True)

    # Core .anlir positive with an own-backed concrete value proving the
    # vtable drop slot runs business drop before freeing the data allocation.
    core = '''(anlir 1
  (module smoke.obj_safety_core_own)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (types
    (type struct Res (field h (own u64)))
    (impl Tr Res
      (fn get (regions a) (params (x (ref a Res))) (ret u64) (effects)
        (blocks
          (block @entry
            (let %0 (const u64 4))
            (return %0))))))
  (functions
    (fn main
      (params)
      (ret u32)
      (effects alloc)
      (blocks
        (block @entry
          (let %0 (const u64 4))
          (let %1 (own.new %0))
          (let %2 (make.struct Res (field h %1)))
          (let %3 (dyn.make Tr %2))
          (drop %3)
          (let %4 (const u32 0))
          (return %4)))))
)
'''
    p = write_case("pos_core_own", "main.anlir", core)
    ir = check_dual("core_own_drop_via_vtable", p, b"", 0,
                    expect_trait_object_ir=True)
    if "anl_obj_free" not in ir or "call void @anl_drop_" not in ir:
        fail("own-backed concrete type drop helper missing business drop",
             ir[:3000])


def test_vtable_layout_and_slots():
    global LAYOUT_COUNT
    super_src = f'''(anl 1
  (module smoke.obj_safety_super)
  (trait Grand
    (fn g0 (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn g1 (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Parent
    (supertrait Grand)
    (fn p0 (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Other
    (fn p0 (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Child
    (supertraits Parent Other)
    (fn c0 (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Grand u64
    (fn g0 (regions a) (params (x (ref a u64))) (ret u64) (effects) (return (deref x)))
    (fn g1 (regions a) (params (x (ref a u64))) (ret u64) (effects) (return (deref x))))
  (impl Parent u64
    (fn p0 (regions a) (params (x (ref a u64))) (ret u64) (effects) (return (deref x))))
  (impl Other u64
    (fn p0 (regions a) (params (x (ref a u64))) (ret u64) (effects) (return (deref x))))
  (impl Child u64
    (fn c0 (regions a) (params (x (ref a u64))) (ret u64) (effects) (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 9))
    (let d (dyn.make Child x))
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("layout_super", "main.anl", super_src)
    ir = check_dual("supertrait_vtable_slots", p, b"", 0,
                    expect_trait_object_ir=True)
    # Locate the vtable global initializer for Child/u64.
    m = re.search(r"@(anl_vtable_[A-Za-z0-9_]+__5_Child__3_u64) = "
                  r"internal constant (\{[^}]+\}) (\{[^}]+\})", ir)
    if not m:
        fail("missing deterministic internal Child/u64 vtable global", ir[:5000])
    sym, ty, init = m.group(1), m.group(2), m.group(3)
    if sym.startswith("anl_vtable_thunk_") or sym.startswith("anl_vtable_drop_"):
        fail("vtable symbol collision", sym)
    ptr_fields = ty.count("ptr")
    if not ty.startswith("{ i64, i64, ptr") or ptr_fields != 6:
        fail("vtable layout header/slots mismatch",
             f"type={ty!r}, ptr_fields={ptr_fields}")
    # u64 size/align are 8/8; header is exactly two i64 words then drop + 5 slots.
    if not init.startswith("{ i64 8, i64 8, ptr @anl_vtable_drop_"):
        fail("vtable size/align/drop header mismatch", init)
    expected_slots = [
        f"{sym.replace('anl_vtable_', 'anl_vtable_thunk_')}__0_g0",
        f"{sym.replace('anl_vtable_', 'anl_vtable_thunk_')}__1_g1",
        f"{sym.replace('anl_vtable_', 'anl_vtable_thunk_')}__2_p0",
        f"{sym.replace('anl_vtable_', 'anl_vtable_thunk_')}__3_p0",
        f"{sym.replace('anl_vtable_', 'anl_vtable_thunk_')}__4_c0",
    ]
    prev = -1
    for slot in expected_slots:
        idx = init.find(f"@ {slot}")
        if idx < 0:
            idx = init.find(f"@{slot}")
        if idx < 0 or idx <= prev:
            fail("vtable slot order mismatch", slot, init)
        prev = idx
    if len(re.findall(r"ptr @anl_vtable_thunk_", init)) != 5:
        fail("vtable method slot count mismatch", init)
    # Each thunk takes data pointer first, is internal, and calls the right impl.
    for slot_index, method in [(0, "g0"), (1, "g1"), (2, "p0"),
                               (3, "p0"), (4, "c0")]:
        thunk = sym.replace("anl_vtable_", "anl_vtable_thunk_") + \
            f"__{slot_index}_{method}"
        m2 = re.search(r"define internal dso_local i64 @" + re.escape(thunk) +
                       r"\(ptr %data[^)]*\) nounwind \{\nentry:\n"
                       r"  %rv = call i64 @([A-Za-z0-9_]+)\(ptr %data", ir)
        if not m2:
            fail("thunk signature/call missing", thunk, ir[:5000])
        if not m2.group(1).startswith("anl_impl_"):
            fail("thunk does not call anl_impl_ target", thunk, m2.group(1))
    drop_sym = sym.replace("anl_vtable_", "anl_vtable_drop_")
    if not re.search(r"define internal dso_local i8 @" + re.escape(drop_sym) +
                     r"\(ptr %data\) nounwind \{\nentry:\n  ret i8 0\n\}",
                     ir):
        fail("no-op concrete drop thunk malformed", drop_sym)
    # Fat pointer uses two words and stores data at offset 0 / vtable at 1.
    if not re.search(r"insertvalue \{ ptr, ptr \} undef, ptr %v\d+, 0", ir):
        fail("fat pointer data slot missing", ir[:3000])
    if not re.search(r"insertvalue \{ ptr, ptr \} %v\d+, ptr @" +
                     re.escape(sym) + r", 1", ir):
        fail("fat pointer vtable slot missing", ir[:3000])
    if re.search(r"^define .*" + re.escape(sym), ir, re.M):
        fail("vtable must not be exported as a function")
    LAYOUT_COUNT += 1

    # Concrete type size/align header for a 2xu32 struct (size 8, align 4).
    struct_src = f'''(anl 1
  (module smoke.obj_safety_layout_struct)
  (type struct Pair (field a u32) (field b u32))
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr Pair
    (fn get (regions a) (params (x (ref a Pair))) (ret u64) (effects)
      (return (const u64 1))))
  (fn main (params) (ret u32) (effects alloc)
    (let p (make Pair (field a (const u32 1)) (field b (const u32 2))))
    (let d (dyn.make Tr p))
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("layout_struct", "main.anl", struct_src)
    ir2 = check_dual("struct_vtable_size_align", p, b"", 0,
                     expect_trait_object_ir=True)
    m = re.search(r"@anl_vtable_[A-Za-z0-9_]+__2_Tr__4_Pair = internal "
                  r"constant \{ i64, i64, ptr, ptr \} \{ i64 8, i64 4, ptr @",
                  ir2)
    if not m:
        fail("struct vtable size/align header mismatch", ir2[:5000])
    LAYOUT_COUNT += 1


def test_object_safety_matrix():
    # Object safety at (dyn Trait) type positions and dyn.make.
    add = []

    def entry(label, source, code, rule, msg, filename="main.anl"):
        add.append((label, filename, source, code, rule, msg))

    entry("assoc_type_typepos", '''(anl 1
  (module smoke.os_assoc_type)
  (trait Bad
    (assoc type Item)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: associated type Item")
    entry("assoc_const_dyn_make", '''(anl 1
  (module smoke.os_assoc_const)
  (trait Bad
    (assoc const N u64 1)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: associated const N")
    entry("by_value_receiver", '''(anl 1
  (module smoke.os_byval)
  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value")
    entry("own_receiver", '''(anl 1
  (module smoke.os_ownrecv)
  (trait Bad (fn get (params (c (own Self))) (ret u64) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get takes Self by value")
    entry("returns_self", '''(anl 1
  (module smoke.os_retself)
  (trait Bad
    (fn get (regions r) (params (x (ref r Self))) (ret Self) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get returns Self")
    entry("returns_self_ref", '''(anl 1
  (module smoke.os_retselfref)
  (trait Bad
    (fn get (regions r) (params (x (ref r Self))) (ret (ref r Self)) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get mentions Self outside receiver")
    entry("self_outside_receiver", '''(anl 1
  (module smoke.os_selfother)
  (trait Bad
    (fn get (regions r) (params (x (ref r Self)) (y Self)) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get mentions Self outside receiver")
    entry("nested_self", '''(anl 1
  (module smoke.os_selfnested)
  (type struct Box (type-params (T)) (field value T))
  (trait Bad
    (fn get (regions r) (params (x (ref r Self))
                                (y (Box Self))) (ret u64) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: method get mentions Self outside receiver")
    entry("supertrait_closure", '''(anl 1
  (module smoke.os_super_closure)
  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Bad)
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Child x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Child is not object-safe: supertrait Bad is not object-safe")
    entry("generic_method_dyn_make", '''(anl 1
  (module smoke.os_generic_method)
  (trait Bad
    (fn foo (type-params (T)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: generic method foo")
    entry("generic_method_dyn_type", '''(anl 1
  (module smoke.os_generic_method_type)
  (trait Bad
    (fn foo (type-params (T)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (d (dyn Bad))) (ret u32) (effects)
    (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: generic method foo")
    entry("generic_trait_dyn_make", '''(anl 1
  (module smoke.os_generic_trait)
  (trait Bad (type-params (T))
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: trait type parameters")
    entry("generic_method_decl_only", '''(anl 1
  (module smoke.os_generic_decl)
  (trait Bad
    (fn foo (type-params (T)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "generic trait methods are not supported in this version")
    entry("generic_trait_decl_only", '''(anl 1
  (module smoke.os_generic_trait_decl)
  (trait Bad (type-params (T))
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "generic traits are not supported in this version")
    entry("method_bounds_decl_only", '''(anl 1
  (module smoke.os_bounds_decl)
  (trait Bad
    (fn get (bounds (Bad Self)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
         "trait method bounds are not supported in this version")
    entry("default_body_impure", '''(anl 1
  (module smoke.os_default_impure)
  (fn noisy (params) (ret unit) (effects io) (return))
  (trait Bad
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (call noisy)
      (return (const u64 5))))
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Bad x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "EFFECT",
         "trait default method body must only call pure functions: noisy declares effects")
    # .anlir generic method object safety precedence.
    entry("core_generic_method", '''(anlir 1 (module smoke.os_core_generic)
  (trait Bad
    (fn foo (type-params (T)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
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
         "trait Bad is not object-safe: generic method foo", "main.anlir")
    entry("core_generic_dyn_type", '''(anlir 1 (module smoke.os_core_generic_type)
  (trait Bad
    (fn foo (type-params (T)) (regions r)
      (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn f (params (x (dyn Bad))) (ret u32) (effects)
      (blocks (block @entry (drop $x) (let %0 (const u32 0)) (return %0))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TRAIT_OBJECT", "TYPE",
         "trait Bad is not object-safe: generic method foo", "main.anlir")
    # dyn.make construction / drop / ownership negatives.
    entry("dyn_make_malformed", f'''(anl 1
  (module smoke.os_malformed)
{OBJ_TRAIT}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Tr)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "dyn.make must be (dyn.make TRAIT EXPR)")
    entry("dyn_make_unknown_trait", f'''(anl 1
  (module smoke.os_unknown_trait)
{OBJ_TRAIT}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Missing x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Missing")
    entry("dyn_make_no_impl", f'''(anl 1
  (module smoke.os_no_impl)
{OBJ_TRAIT}
  (fn f (params (x bool)) (ret u32) (effects alloc)
    (let d (dyn.make Tr x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_BOUND", "TYPE", "no impl of trait Tr for type bool")
    entry("dyn_make_missing_alloc", f'''(anl 1
  (module smoke.os_missing_alloc)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn f (params (x u64)) (ret u32) (effects)
    (let d (dyn.make Tr x)) (drop d) (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
         "operation effect is not allowed by function declaration")
    entry("dyn_double_drop", f'''(anl 1
  (module smoke.os_double_drop)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Tr x))
    (drop d)
    (drop d)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")
    entry("dyn_use_after_move", f'''(anl 1
  (module smoke.os_use_after_move)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let d (dyn.make Tr x))
    (let e d)
    (drop d)
    (drop e)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local")
    entry("core_unconsumed_dyn", '''(anlir 1 (module smoke.os_unconsumed)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (types
    (impl Tr u64
      (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects alloc)
      (blocks (block @entry
        (let %0 (const u64 1))
        (let %1 (dyn.make Tr %0))
        (let %2 (const u32 0))
        (return %2))))))
''', "E_UNCONSUMED_VALUE", "V4",
         "owned temporary is not consumed before return", "main.anlir")
    entry("call_dyn_receiver_mismatch", f'''(anl 1
  (module smoke.os_call_dyn)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn f (params (x u64)) (ret u32) (effects alloc)
    (let y (call.dyn Tr get x))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
         "call.dyn receiver type mismatch")
    entry("method_still_rejected", f'''(anl 1
  (module smoke.os_method_value)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn f (params (x u64)) (ret u32) (effects)
    (let g (method (Tr u64) get x)) (drop g)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form")
    entry("dyn_unbound_method", f'''(anl 1
  (module smoke.os_method_unbound)
{OBJ_TRAIT}
  (fn f (params) (ret u32) (effects)
    (let g (method (Tr (dyn Tr)) get)) (drop g)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE", "dyn method value requires a receiver")
    entry("export_c_param", f'''(anl 1
  (module smoke.os_export_param)
{OBJ_TRAIT}
  (fn f (params (d (dyn Tr))) (ret unit) (effects) (export c)
    (drop d) (return))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "trait-object type is not allowed in C ABI signatures")
    entry("export_c_return", f'''(anl 1
  (module smoke.os_export_ret)
{OBJ_TRAIT}
  (fn f (params (x u64)) (ret (dyn Tr)) (effects alloc) (export c)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
         "trait-object type is not allowed in C ABI signatures")
    entry("export_c_core", '''(anlir 1 (module smoke.os_export_core)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (functions
    (fn f (params (d (dyn Tr))) (ret unit) (effects) (export c)
      (blocks (block @entry (drop $d) (return))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_TYPE_INVALID", "TYPE",
         "trait-object type is not allowed in C ABI signatures", "main.anlir")

    check_stage = {"dyn_make_no_impl", "dyn_make_missing_alloc",
                   "dyn_double_drop", "dyn_use_after_move",
                   "core_unconsumed_dyn", "call_dyn_receiver_mismatch"}
    for label, filename, source, code, rule, msg in add:
        path = write_case("neg_" + label, filename, source)
        expect_diag(label, path, code, rule, msg,
                    parse_may_pass=(label in check_stage))
    # Verify key gates reject across all commands without artifacts.
    for label, filename, source, code, rule, msg in add:
        if label in ("dyn_make_no_impl", "dyn_make_missing_alloc",
                     "dyn_make_unknown_trait", "dyn_double_drop",
                     "export_c_param", "call_dyn_receiver_mismatch"):
            path = TMP / ("neg_" + label) / filename
            expect_gate("gate_" + label, path, code, rule, msg,
                        parse_may_pass=(label in check_stage))


def test_ffi_and_regression_boundaries():
    global REG_COUNT, CMD_COUNT, NEG_COUNT
    # Static trait + associated type/const + supertrait + explicit fnref
    # callback remain byte-clean and deterministic with no vtable metadata.
    static_src = f'''(anl 1
  (module smoke.obj_safety_regress_static)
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
  (fn wrapper (params (c u64)) (ret u64) (effects)
    (return (call.trait (Container u64) first c)))
  (fn apply (params (f (fn (params u64) (ret u64) (effects))) (x u64))
    (ret u64) (effects)
    (return (call.fn f x)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) first (const u64 5)))
    (let y (call.trait (Counted u64) count (const u64 0)))
    (let z (call wrapper (const u64 6)))
    (println (add x (add y z)))
    (return (const u32 0))))
'''
    p = write_case("regress_static", "main.anl", static_src)
    check_dual("static_trait_no_dyn_metadata", p, b"15\n", 0,
               expect_trait_object_ir=False)
    # .anh must remain deterministic and must not gain trait-object metadata.
    a1 = run(["anh", p])
    a2 = run(["anh", p])
    if a1.returncode != 0 or a1.stderr or a1.stdout != a2.stdout:
        fail(".anh not deterministic for static traits", a1.stdout, a2.stderr)
    if b"(trait-objects" in a1.stdout or b"anl_vtable" in a1.stdout:
        fail(".anh gained trait-object metadata", a1.stdout)
    low1 = run(["lower", p])
    low2 = run(["lower", p])
    if low1.returncode != 0 or low1.stdout != low2.stdout:
        fail("lower not deterministic for static traits")
    for needle in (b"(dyn ", b"dyn.make", b"call.dyn", b"(method "):
        if needle in low1.stdout:
            fail("static trait lower gained dyn form", needle, low1.stdout)
    REG_COUNT += 1
    # Trait-free generic regression.
    generic = '''(anl 1
  (module smoke.obj_safety_regress_generic)
  (type struct Box (type-params (T)) (field value T))
  (fn get_box (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (get b value)))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 8))))
    (println (call (inst get_box u64) b))
    (return (const u32 0))))
'''
    p = write_case("regress_generic", "main.anl", generic)
    check_dual("trait_free_generic_no_dyn_metadata", p, b"8\n", 0,
               expect_trait_object_ir=False)
    REG_COUNT += 1

    # Native ABI public interface rejects trait-object signatures.
    native_public = f'''(anl 1
  (module smoke.obj_safety_native_public)
{OBJ_TRAIT}
{OBJ_IMPL}
  (fn api (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x))))
'''
    np = write_case("neg_native_public", "main.anl", native_public)
    r = run(["anh", "--native", np])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 1 or \
            "trait-object type is not allowed in C ABI signatures" not in err:
        fail("native ABI public dyn export accepted", r.stdout, r.stderr)
    CMD_COUNT += 1
    NEG_COUNT += 1
    REG_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    if not ANLANG_SAN.exists():
        fail("sanitized anlangc missing; run make traits-object-safety-test")
    pos = TMP / "pos_basic" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized positive check failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive run", r.stderr)
    if r.returncode != 0 or r.stdout != b"dropped\n7\n0\n":
        fail("sanitized positive run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    ll = TMP / "san_pos.ll"
    r = run(["emit-llvm", pos, ll], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive emit", r.stderr)
    if r.returncode != 0 or not ll.exists():
        fail("sanitized positive emit failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    for label, filename in [("assoc_type_typepos", "main.anl"),
                            ("dyn_make_no_impl", "main.anl"),
                            ("core_generic_method", "main.anlir"),
                            ("export_c_param", "main.anl")]:
        path = TMP / ("neg_" + label) / filename
        r = run(["check", path], exe=ANLANG_SAN, env=san_env())
        check_no_sanitizer(f"sanitized negative {label}", r.stderr)
        if r.returncode != 1 or b"E_" not in r.stderr:
            fail(f"sanitized negative {label} mismatch", r.stdout, r.stderr)
        SAN_COUNT += 1


def main():
    test_docs_and_sync()
    test_positive_dual_backend()
    test_vtable_layout_and_slots()
    test_object_safety_matrix()
    test_ffi_and_regression_boundaries()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_OBJECT_SAFETY_OK: {POS_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CMD_COUNT} command/JSON "
          f"checks, {LAYOUT_COUNT} vtable layout/slot/ABI checks, "
          f"{REG_COUNT} trait regression checks, {SAN_COUNT} sanitized "
          f"compiler checks, {DOC_SYNC_COUNT} doc sync check, {asan_note}")
    print("traits object safety smoke ok")


if __name__ == "__main__":
    main()
