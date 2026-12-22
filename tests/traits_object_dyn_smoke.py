#!/usr/bin/env python3
"""BA-005 stage 8C trait object dynamic dispatch (`call.dyn`).

Covers:
- `(call.dyn TRAIT METHOD RECEIVER ARG...)` fat-pointer vtable slot lookup
  and indirect invocation on the reference interpreter and LLVM native
  backend, for borrowed `(ref r (dyn Trait))`/`(ref-mut r (dyn Trait))`
  views and owning `(dyn Trait)` receivers, multi-argument methods,
  supertrait slot offsets, default methods, multiple concrete impls and
  imported traits;
- method thunk receiver borrow/ownership checks (shared vs mutable borrow,
  owned receiver exact-once consumption and release with ASan/LSan), effect
  merging into the caller, `unsafe` method context via `(unsafe ...)` or a
  `(safety unsafe)` function, and borrowed trait object region escape /
  loan diagnostics;
- deterministic two-run `emit-llvm` SHA-256, internal vtable symbols with no
  public export leakage, `(method ...)` retaining the stage 8D rejection
  text, FFI/`(export c)`/native public export rejection, and static trait /
  `.anh` layout regressions;
- new `make traits-object-dyn-test` gate and synced docs/AI tooling.
Prints TRAITS_OBJECT_DYN_OK on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-object-dyn-"))
POS_COUNT = 0
NEG_COUNT = 0
CMD_COUNT = 0
IR_COUNT = 0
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
               expect_indirect=True, expect_trait_object_ir=True):
    global POS_COUNT, CMD_COUNT, IR_COUNT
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
        if re.search(r"^define .*@anl_vtable_(?!thunk_|drop_)", t1, re.M):
            fail(f"{label}: vtable symbol exported as a function")
        if re.search(r"^@anl_vtable_\S+ = (?!internal constant)", t1, re.M):
            fail(f"{label}: vtable global is not internal constant")
        if expect_indirect:
            m = re.search(r"call i\d+ %v\d+\(ptr %v\d+", t1)
            if not m:
                fail(f"{label}: missing indirect vtable call in IR", t1[:4000])
    else:
        for needle in ("anl_vtable_", "anl_vtable_drop_", "anl_vtable_thunk_"):
            if needle in t1:
                fail(f"{label}: trait object metadata in non-dyn IR: {needle!r}")
    IR_COUNT += 1
    return t1


def test_docs_and_sync():
    global DOC_SYNC_COUNT
    header = (ROOT / "include" / "anlangc" / "layout.h").read_text(
        encoding="utf-8")
    if "#define ANL_VTABLE_ABI_VERSION 1u" not in header:
        fail("layout.h missing ANL_VTABLE_ABI_VERSION = 1")
    doc = DOCS_OBJECTS.read_text(encoding="utf-8")
    for needle in ("阶段 8C", "call.dyn", "call.dyn receiver type mismatch",
                   "call to unsafe trait method",
                   "make traits-object-dyn-test",
                   "tests/traits_object_dyn_smoke.py",
                   "TRAITS_OBJECT_DYN_OK",
                   "阶段 8D", "unknown expression form"):
        if needle not in doc:
            fail("docs/TRAITS_OBJECTS.md missing 8C text", needle)
    traits = TRAITS_DOC.read_text(encoding="utf-8")
    for needle in ("阶段 8C", "traits-object-dyn-test",
                   "tests/traits_object_dyn_smoke.py",
                   "TRAITS_OBJECT_DYN_OK", "TRAITS_OBJECTS.md"):
        if needle not in traits:
            fail("docs/TRAITS.md missing 8C text", needle)
    ai = AI_DOC.read_text(encoding="utf-8")
    for needle in ("traits-object-dyn-test",
                   "tests/traits_object_dyn_smoke.py",
                   "TRAITS_OBJECT_DYN_OK"):
        if needle not in ai:
            fail("docs/AI_TOOLING.md missing 8C text", needle)
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^traits-object-dyn-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-object-dyn-test target")
    if "python3 tests/traits_object_dyn_smoke.py" not in makefile:
        fail("Makefile target does not run traits_object_dyn_smoke.py")
    ci = CI.read_text(encoding="utf-8")
    if "make traits-object-dyn-test" not in ci:
        fail("CI workflow missing make traits-object-dyn-test step")
    sync = CHECK_SYNC.read_text(encoding="utf-8")
    for needle in ("traits-object-dyn-test",
                   "tests/traits_object_dyn_smoke.py"):
        if needle not in sync:
            fail("scripts/check_sync.py missing 8C sync", needle)
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("TRAITS_OBJECTS.md", "traits-object-dyn-test",
                   "TRAITS_OBJECT_DYN_OK"):
        if needle not in changelog:
            fail("CHANGELOG.md missing 8C entry", needle)
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    for path in (STDLIB_DOC, SUBMODULE_STDLIB_DOC):
        text = path.read_text(encoding="utf-8")
        if "traits-object-dyn-test" not in text or \
                "阶段 8C" not in text:
            fail(f"{path}: missing stage 8C status text")
    DOC_SYNC_COUNT += 1


def test_positive_dual_backend():
    basic = '''(anl 1
  (module smoke.dyn_basic)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 41))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_basic", "main.anl", basic)
    check_dual("basic_borrowed_call_dyn", p, b"41\n", 0)

    multi = '''(anl 1
  (module smoke.dyn_multi)
  (trait Counter
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Counter u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x)))
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 10))
    (let d (dyn.make Counter x))
    (let before
      (with-borrow-mut d b1 (call.dyn Counter bump b1 (const u64 5))))
    (let after (with-borrow d b2 (call.dyn Counter get b2)))
    (println before)
    (println after)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_multi", "main.anl", multi)
    ir = check_dual("multi_slot_mutable_call_dyn", p, b"15\n10\n", 0)
    if "i64 32" not in ir:
        fail("second vtable method slot offset 32 missing from IR", ir[:3000])

    owned = '''(anl 1
  (module smoke.dyn_owned)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn plus (regions r) (params (x (ref r Self)) (k u32)) (ret u64)
      (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x)))
    (fn plus (regions a) (params (x (ref a u64)) (k u32)) (ret u64)
      (effects)
      (return (add (deref x) (cast wrap u64 k)))))
  (fn call_owned (params (d (dyn Tr))) (ret u64) (effects)
    (return (call.dyn Tr plus d (const u32 8))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 12))
    (let d (dyn.make Tr x))
    (let v (call call_owned d))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("pos_owned", "main.anl", owned)
    check_dual("owned_receiver_consumed_and_released", p, b"20\n", 0)

    default = '''(anl 1
  (module smoke.dyn_default)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (return (const u64 9))))
  (impl Tr u64)
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_default", "main.anl", default)
    check_dual("default_method_via_call_dyn", p, b"9\n", 0)

    two_impl = '''(anl 1
  (module smoke.dyn_two_impl)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 1)))))
  (impl Tr bool
    (fn get (regions a) (params (x (ref a bool))) (ret u64) (effects)
      (if (deref x) (return (const u64 10)) (return (const u64 20)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let a (const u64 5))
    (let b (const bool true))
    (let d1 (dyn.make Tr a))
    (let d2 (dyn.make Tr b))
    (let v1 (with-borrow d1 r1 (call.dyn Tr get r1)))
    (let v2 (with-borrow d2 r2 (call.dyn Tr get r2)))
    (println v1)
    (println v2)
    (drop d1)
    (drop d2)
    (return (const u32 0))))
'''
    p = write_case("pos_two_impl", "main.anl", two_impl)
    check_dual("two_concrete_impls_same_slot", p, b"6\n10\n", 0)

    super_src = '''(anl 1
  (module smoke.dyn_super)
  (trait Parent
    (fn pget (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait Child
    (supertrait Parent)
    (fn cget (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Parent u64
    (fn pget (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 1)))))
  (impl Child u64
    (fn cget (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 2)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 10))
    (let d (dyn.make Child x))
    (let v (with-borrow d b (call.dyn Child cget b)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_super", "main.anl", super_src)
    ir = check_dual("supertrait_slot_offset_call_dyn", p, b"12\n", 0)
    m = re.search(
        r"@(anl_vtable_\S+__5_Child__3_u64) = internal constant "
        r"\{ i64, i64, ptr, ptr, ptr \} \{ i64 8, i64 8, ptr @\S+, "
        r"ptr @\S+__0_pget, ptr @\S+__1_cget \}", ir)
    if not m:
        fail("supertrait vtable layout changed in stage 8C", ir[:5000])
    if "i64 32" not in ir:
        fail("supertrait child method slot offset 32 missing", ir[:3000])

    unsafe_src = '''(anl 1
  (module smoke.dyn_unsafe)
  (trait Tr
    (fn risky (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (safety unsafe)))
  (impl Tr u64
    (fn risky (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (safety unsafe)
      (return (add (deref x) (const u64 1)))))
  (fn invoke (params (d (ref frame (dyn Tr)))) (ret u64) (effects)
    (safety unsafe)
    (return (call.dyn Tr risky d)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 10))
    (let d (dyn.make Tr x))
    (let v1 (with-borrow d b1 (unsafe (call.dyn Tr risky b1))))
    (let v2 (with-borrow d b2 (unsafe (call invoke b2))))
    (println v1)
    (println v2)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_unsafe", "main.anl", unsafe_src)
    check_dual("unsafe_method_context_both_forms", p, b"11\n11\n", 0)

    borrowed_param = '''(anl 1
  (module smoke.dyn_borrowed_param)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn call_get (params (d (ref frame (dyn Tr)))) (ret u64) (effects)
    (return (call.dyn Tr get d)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 33))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call call_get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_borrowed_param", "main.anl", borrowed_param)
    check_dual("borrowed_dyn_function_param", p, b"33\n", 0)

    generic_src = '''(anl 1
  (module smoke.dyn_generic_caller)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn call_get (type-params (T)) (params (d (dyn Tr))) (ret u64) (effects)
    (return (call.dyn Tr get d)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 8))
    (let d (dyn.make Tr x))
    (let v (call (inst call_get u64) d))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("pos_generic_caller", "main.anl", generic_src)
    check_dual("generic_caller_call_dyn", p, b"8\n", 0)

    struct_ret = '''(anl 1
  (module smoke.dyn_struct_ret)
  (type struct Pair (field a u64) (field b u32))
  (trait Tr
    (fn pair (regions r) (params (x (ref r Self))) (ret Pair) (effects)))
  (impl Tr u64
    (fn pair (regions a) (params (x (ref a u64))) (ret Pair) (effects)
      (return (make Pair (field a (deref x)) (field b (const u32 4))))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 21))
    (let d (dyn.make Tr x))
    (let p (with-borrow d r (call.dyn Tr pair r)))
    (println (get p a))
    (println (cast wrap u64 (get p b)))
    (drop p)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_struct_ret", "main.anl", struct_ret)
    check_dual("struct_return_call_dyn", p, b"21\n4\n", 0,
               expect_indirect=False)

    d = TMP / "pos_import"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.dyn_imp_lib)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 100)))))
  (fn box (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x))))
''', encoding="utf-8")
    main_path = d / "main.anl"
    main_path.write_text('''(anl 1
  (module smoke.dyn_imp_main)
  (import "lib.anl" (only Tr box))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 3))
    (let d (call box x))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("imported_trait_call_dyn", main_path, b"103\n", 0)

    mut_core = '''(anlir 1
  (module smoke.dyn_mut_core)
  (trait Counter
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects))
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (types
    (impl Counter u64
      (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
        (blocks (block @entry
          (let %0 (copy $x))
          (let %1 (copy (deref %0)))
          (return %1))))
      (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
        (ret u64) (effects)
        (blocks (block @entry
          (let %0 (copy $x))
          (let %1 (copy $d))
          (let %2 (copy (deref %0)))
          (let %3 (arith wrap add u64 %2 %1))
          (store (deref %0) %3)
          (let %4 (copy (deref %0)))
          (return %4))))))
  (functions
    (fn main (params) (ret u32) (effects io alloc)
      (locals (x u64) (d (dyn Counter)) (v u64))
      (blocks (block @entry
        (let %0 (const u64 10))
        (store $x %0)
        (let %1 (copy $x))
        (let %2 (dyn.make Counter %1))
        (store $d %2)
        (let %3 (borrow.mut !l0 frame $d))
        (let %4 (const u64 5))
        (let %5 (call.dyn Counter bump %3 %4))
        (loan.end !l0)
        (store $v %5)
        (let %6 (borrow.shared !l1 frame $d))
        (let %7 (call.dyn Counter get %6))
        (loan.end !l1)
        (let %8 (copy $v))
        (print %8)
        (print "\\n")
        (print %7)
        (print "\\n")
        (drop $d)
        (let %9 (const u32 0))
        (return %9))))))
'''
    p = write_case("pos_mut_core", "main.anlir", mut_core)
    check_dual("ref_mut_receiver_mutation_core", p, b"15\n15\n", 0)

    unit_core = '''(anlir 1
  (module smoke.dyn_unit_core)
  (trait Tr
    (fn show (regions r) (params (x (ref r Self))) (ret unit) (effects io)))
  (types
    (impl Tr u64
      (fn show (regions a) (params (x (ref a u64))) (ret unit) (effects io)
        (blocks (block @entry
          (let %0 (copy $x))
          (let %1 (copy (deref %0)))
          (print %1)
          (print "\\n")
          (return))))))
  (functions
    (fn main (params) (ret u32) (effects io alloc)
      (locals (x u64) (d (dyn Tr)))
      (blocks (block @entry
        (let %0 (const u64 5))
        (store $x %0)
        (let %1 (copy $x))
        (let %2 (dyn.make Tr %1))
        (store $d %2)
        (let %3 (move $d))
        (call.dyn Tr show %3)
        (let %4 (const u32 0))
        (return %4))))))
'''
    p = write_case("pos_unit_core", "main.anlir", unit_core)
    check_dual("unit_method_statement_core", p, b"5\n", 0)


def test_functional_and_import_boundaries():
    global REG_COUNT, CMD_COUNT
    # `.anl` lower keeps call.dyn before monomorphization, while native/legacy
    # `.anh` output stays deterministic and never exposes vtable symbols.
    src = '''(anl 1
  (module smoke.dyn_iface)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn box (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 6))
    (let d (call box x))
    (let v (with-borrow d b (call.dyn Tr get b)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    path = write_case("iface", "main.anl", src)
    r1 = run(["lower", path])
    r2 = run(["lower", path])
    if r1.returncode != 0 or r1.stderr or r1.stdout != r2.stdout:
        fail("lower not deterministic for call.dyn", r1.stdout, r1.stderr)
    if b"(call.dyn Tr get " not in r1.stdout:
        fail("lower dropped call.dyn form", r1.stdout)
    a1 = run(["anh", path])
    a2 = run(["anh", path])
    if a1.returncode != 0 or a1.stderr or a1.stdout != a2.stdout:
        fail(".anh not deterministic for call.dyn module", a1.stdout, a2.stderr)
    for needle in (b"anl_vtable", b"call.dyn", b"dyn.make"):
        if needle in a1.stdout:
            fail(".anh leaked trait object implementation detail",
                 needle, a1.stdout)
    # Native public interface rejects trait objects with the existing text.
    native_public = '''(anl 1
  (module smoke.dyn_native_public)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn api (params (x u64)) (ret (dyn Tr)) (effects alloc)
    (return (dyn.make Tr x))))
'''
    np = write_case("neg_native_public", "main.anl", native_public)
    r = run(["anh", "--native", np])
    err = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode != 1 or \
            "trait-object type is not allowed in C ABI signatures" not in err:
        fail("native ABI public dyn export accepted", r.stdout, r.stderr)
    CMD_COUNT += 1
    REG_COUNT += 1

    # No global vtable/impl symbols in the linked native binary.
    exe = TMP / "iface_syms.bin"
    rb = run(["build", path, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail("iface build failed", rb.stdout, rb.stderr)
    if shutil.which("nm"):
        nm = subprocess.run(["nm", "-g", str(exe)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=60)
        text = nm.stdout.decode("utf-8", "replace")
        for needle in ("anl_vtable", "anl_impl_"):
            if needle in text:
                fail("public/global symbol leaked", needle, text[:2000])
    REG_COUNT += 1

    # Static trait dispatch regression remains byte-clean without vtables.
    static_src = '''(anl 1
  (module smoke.dyn_regress_static)
  (trait Container
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects)))
  (impl Container u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects io)
    (let x (call.trait (Container u64) first (const u64 7)))
    (println x)
    (return (const u32 0))))
'''
    p = write_case("regress_static", "main.anl", static_src)
    check_dual("static_dispatch_no_dyn_metadata", p, b"7\n", 0,
               expect_trait_object_ir=False)
    REG_COUNT += 1


def test_negative_diagnostics():
    trait = '''  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))'''
    impl = '''  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))'''
    deny = '''  (trait Bad (fn get (params (c Self)) (ret u64) (effects)))'''

    def add(label, source, code, rule, msg, parse_may_pass=False,
            filename="main.anl", gate=False):
        path = write_case("neg_" + label, filename, source)
        if gate:
            expect_gate(label, path, code, rule, msg,
                        parse_may_pass=parse_may_pass)
        else:
            expect_diag(label, path, code, rule, msg,
                        parse_may_pass=parse_may_pass)

    add("receiver_not_dyn", f'''(anl 1
  (module smoke.dyn_neg_recv)
{trait}
{impl}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Tr get x))
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE", "call.dyn receiver type mismatch",
        parse_may_pass=True, gate=True)
    add("receiver_trait_mismatch", '''(anl 1
  (module smoke.dyn_neg_recv_trait)
  (trait A (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait B (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl A u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (impl B u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make A x))
    (let v (with-borrow d b (call.dyn B get b)))
    (drop d)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE", "call.dyn receiver type mismatch",
        parse_may_pass=True)
    add("mutable_method_shared_borrow", '''(anl 1
  (module smoke.dyn_neg_mut_shared)
  (trait Tr
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Tr u64
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr bump b (const u64 5))))
    (drop d)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "call.dyn mutable method requires a mutable trait object borrow",
        parse_may_pass=True)
    add("arg_count_mismatch", f'''(anl 1
  (module smoke.dyn_neg_argc)
{trait}
{impl}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr get b (const u64 2))))
    (drop d)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "call.dyn argument count does not match trait method signature",
        parse_may_pass=True)
    add("arg_type_mismatch", '''(anl 1
  (module smoke.dyn_neg_argtype)
  (trait Tr
    (fn add (regions r) (params (x (ref r Self)) (k u32)) (ret u64)
      (effects)))
  (impl Tr u64
    (fn add (regions a) (params (x (ref a u64)) (k u32)) (ret u64)
      (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr add b (const u64 5))))
    (drop d)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE", "call.dyn argument type mismatch",
        parse_may_pass=True)
    add("effect_missing", '''(anl 1
  (module smoke.dyn_neg_effect)
  (trait Tr
    (fn noisy (regions r) (params (x (ref r Self))) (ret u64) (effects io)))
  (impl Tr u64
    (fn noisy (regions a) (params (x (ref a u64))) (ret u64) (effects io)
      (println (deref x))
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 7))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr noisy b)))
    (drop d)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
        "operation effect is not allowed by function declaration",
        parse_may_pass=True, gate=True)
    add("unsafe_context_missing", '''(anl 1
  (module smoke.dyn_neg_unsafe)
  (trait Tr
    (fn risky (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (safety unsafe)))
  (impl Tr u64
    (fn risky (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (safety unsafe)
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 7))
    (let d (dyn.make Tr x))
    (let v (with-borrow d b (call.dyn Tr risky b)))
    (drop d)
    (return (const u32 0))))
''', "E_UNSAFE_CONTEXT", "UNSAFE",
        "call to unsafe trait method Tr.risky requires unsafe context",
        parse_may_pass=True, gate=True)
    add("region_escape_return", '''(anl 1
  (module smoke.dyn_neg_escape_ret)
  (trait Tr
    (fn borrow_it (regions r) (params (x (ref r Self)))
      (ret (ref r u64)) (effects)))
  (impl Tr u64
    (fn borrow_it (regions a) (params (x (ref a u64)))
      (ret (ref a u64)) (effects)
      (return x)))
  (fn leak (params (x u64)) (ret (ref frame u64)) (effects alloc)
    (let d (dyn.make Tr x))
    (let r (with-borrow d b (call.dyn Tr borrow_it b)))
    (drop d)
    (return r))
  (fn main (params) (ret u32) (effects alloc) (return (const u32 0))))
''', "E_REGION_ESCAPE", "V8",
        "reference to frame or dynamic region escapes by return",
        parse_may_pass=True)
    add("region_escape_aggregate", f'''(anl 1
  (module smoke.dyn_neg_escape_agg)
{trait}
{impl}
  (type struct Holder (field b (ref frame (dyn Tr))))
  (fn leak (params (x u64)) (ret Holder) (effects alloc)
    (let d (dyn.make Tr x))
    (let h (with-borrow d b (make Holder (field b b))))
    (return h))
  (fn main (params) (ret u32) (effects alloc) (return (const u32 0))))
''', "E_REGION_ESCAPE", "V8",
        "reference to frame or dynamic region escapes by return",
        parse_may_pass=True)
    add("loan_after_end_core", '''(anlir 1
  (module smoke.dyn_neg_after_loan)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (types
    (impl Tr u64
      (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
        (blocks (block @entry
          (let %0 (copy $x))
          (let %1 (copy (deref %0)))
          (return %1))))))
  (functions
    (fn f (params (x u64)) (ret u64) (effects alloc)
      (locals (d (dyn Tr)) (r (ref frame (dyn Tr))))
      (blocks (block @entry
        (let %0 (copy $x))
        (let %1 (dyn.make Tr %0))
        (store $d %1)
        (let %2 (borrow.shared !l0 frame $d))
        (store $r %2)
        (loan.end !l0)
        (let %3 (copy $r))
        (let %4 (call.dyn Tr get %3))
        (drop $d)
        (return %4))))
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))
''', "E_LOAN_AFTER_END", "V6",
        "reference used after its loan ended or on a non-active path",
        parse_may_pass=True, filename="main.anlir")
    add("owned_receiver_drop_after_move", f'''(anl 1
  (module smoke.dyn_neg_own_move)
{trait}
{impl}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (let v (call.dyn Tr get d))
    (drop d)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local", parse_may_pass=True)
    add("value_result_discarded", f'''(anl 1
  (module smoke.dyn_neg_discard)
{trait}
{impl}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let d (dyn.make Tr x))
    (call.dyn Tr get d)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "value-producing instruction must be bound with let",
        parse_may_pass=True)
    add("object_unsafe_call_dyn", f'''(anl 1
  (module smoke.dyn_neg_obj)
{deny}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Bad get x))
    (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
        "trait Bad is not object-safe: method get takes Self by value",
        gate=True)
    add("unknown_trait", f'''(anl 1
  (module smoke.dyn_neg_unknown_trait)
{trait}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Missing get x))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Missing", gate=True)
    add("unknown_method", f'''(anl 1
  (module smoke.dyn_neg_unknown_method)
{trait}
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let v (call.dyn Tr nope x))
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait method Tr.nope", gate=True)
    add("malformed_missing_receiver", f'''(anl 1
  (module smoke.dyn_neg_malformed)
{trait}
  (fn main (params) (ret u32) (effects alloc)
    (let v (call.dyn Tr get))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "call.dyn must be (call.dyn TRAIT METHOD RECEIVER ARG...)",
        gate=True)
    add("method_value_still_rejected", f'''(anl 1
  (module smoke.dyn_neg_method)
{trait}
{impl}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method (Tr u64)))
    (drop x)
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "ANL", "unknown expression form", gate=True)
    add("dyn_unbound_method_value", f'''(anl 1
  (module smoke.dyn_neg_method_unbound)
{trait}
  (fn main (params) (ret u32) (effects)
    (let g (method (Tr (dyn Tr)) get))
    (drop g)
    (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
        "dyn method value requires a receiver", gate=True)
    add("export_c_dyn", f'''(anl 1
  (module smoke.dyn_neg_export_c)
{trait}
{impl}
  (fn api (params (x u64)) (ret (dyn Tr)) (effects alloc) (export c)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "trait-object type is not allowed in C ABI signatures", gate=True)


def test_sanitized_compiler():
    global SAN_COUNT
    if not ANLANG_SAN.exists():
        fail("sanitized anlangc missing; run make traits-object-dyn-test")
    pos = TMP / "pos_multi" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized positive check failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive run", r.stderr)
    if r.returncode != 0 or r.stdout != b"15\n10\n0\n":
        fail("sanitized positive run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    ll = TMP / "san_pos.ll"
    r = run(["emit-llvm", pos, ll], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive emit", r.stderr)
    if r.returncode != 0 or not ll.exists():
        fail("sanitized positive emit failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    core = TMP / "pos_mut_core" / "main.anlir"
    r = run(["run", core], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized core mut run", r.stderr)
    if r.returncode != 0 or r.stdout != b"15\n15\n0\n":
        fail("sanitized core mut mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    for label in ("receiver_not_dyn", "effect_missing",
                  "unsafe_context_missing", "region_escape_return",
                  "region_escape_aggregate", "value_result_discarded"):
        path = TMP / ("neg_" + label) / "main.anl"
        r = run(["check", path], exe=ANLANG_SAN, env=san_env())
        check_no_sanitizer(f"sanitized negative {label}", r.stderr)
        if r.returncode != 1 or b"E_" not in r.stderr:
            fail(f"sanitized negative {label} mismatch", r.stdout, r.stderr)
        SAN_COUNT += 1


def main():
    test_docs_and_sync()
    test_positive_dual_backend()
    test_functional_and_import_boundaries()
    test_negative_diagnostics()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_OBJECT_DYN_OK: {POS_COUNT} dual-backend positive checks, "
          f"{NEG_COUNT} negative diagnostic checks, {CMD_COUNT} command/JSON "
          f"checks, {IR_COUNT} deterministic IR/vtable checks, "
          f"{REG_COUNT} interface/regression checks, {SAN_COUNT} sanitized "
          f"compiler checks, {DOC_SYNC_COUNT} doc sync check, {asan_note}")
    print("traits object dyn smoke ok")


if __name__ == "__main__":
    main()
