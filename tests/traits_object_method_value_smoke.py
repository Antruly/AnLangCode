#!/usr/bin/env python3
"""BA-005 stage 8D method values (`(method ...)`).

Covers:
- concrete method values bound to shared/mutable/by-value receivers,
  static unbound concrete method values, and `(dyn Trait)` receiver method
  values (including direct local borrows, `with-borrow`, multiple impls and
  short `(method TRAIT METHOD RECEIVER)` inference);
- receiver borrows and captures, linear consumption and drop (including
  leaked-capture release verified by ASan/LSan on native builds), effect
  merging into callers, function type compatibility and higher-order
  `(call.fn ...)` invocation, and `.anlir` round-trips;
- stable diagnostics for unknown traits/methods, partial application,
  receiver mismatches, non-object-safe/dyn-unbound forms, unsafe/region
  targets, missing effects, missing `alloc` for non-inline by-value capture,
  linear reuse/drop-after-move, region escape and FFI/`(export c)` rejection;
- deterministic two-run `emit-llvm` SHA-256, unchanged static `fnref` values
  and trait-object-free modules, internal-only method thunk/fnval symbols,
  and synced docs/Makefile/CI/check_sync/STDLIB copies.
Prints TRAITS_OBJECT_METHOD_VALUE_OK on success.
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

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-object-method-value-"))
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
               expect_method_ir=True, expect_dyn_vtable=False):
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
                   "(trait ", "method.make", "method-fn"):
        if needle and needle in t1:
            fail(f"{label}: unexpected IR text leaked: {needle!r}", t1[:2000])
    if expect_method_ir:
        if not any(x in t1 for x in ("anl_method_thunk_", "anl_fnval_")):
            fail(f"{label}: missing method value descriptor/thunk in IR",
                 t1[:4000])
        for line in t1.splitlines():
            if line.startswith("define ") and "@anl_method_thunk_" in line \
                    and " internal " not in line:
                fail(f"{label}: method thunk lacks internal linkage", line)
        if re.search(r"^@anl_fnval_\S+ = (?!internal constant)", t1, re.M):
            fail(f"{label}: fnval descriptor is not internal constant")
    else:
        for needle in ("anl_method_thunk_", "anl_method_drop_",
                       "anl_fnval_", "anl_vtable_"):
            if needle in t1:
                fail(f"{label}: method metadata in plain IR: {needle!r}")
    if expect_dyn_vtable:
        if "anl_vtable_" not in t1 or "{ ptr, ptr }" not in t1:
            fail(f"{label}: expected dyn vtable metadata missing", t1[:4000])
    elif expect_method_ir:
        for needle in ("anl_vtable_", "anl_vtable_drop_"):
            if needle in t1:
                fail(f"{label}: unexpected dyn vtable metadata: {needle!r}")
    IR_COUNT += 1
    return t1


def test_docs_and_sync():
    global DOC_SYNC_COUNT
    header = (ROOT / "include" / "anlangc" / "layout.h").read_text(
        encoding="utf-8")
    if "#define ANL_VTABLE_ABI_VERSION 1u" not in header:
        fail("layout.h missing ANL_VTABLE_ABI_VERSION = 1")
    doc = DOCS_OBJECTS.read_text(encoding="utf-8")
    for needle in ("阶段 8D", "make traits-object-method-value-test",
                   "tests/traits_object_method_value_smoke.py",
                   "TRAITS_OBJECT_METHOD_VALUE_OK",
                   "method values for unsafe methods are not supported",
                   "method values for methods with region parameters are not "
                   "supported", "method value receiver does not match Self",
                   "unknown expression form"):
        if needle not in doc:
            fail("docs/TRAITS_OBJECTS.md missing 8D text", needle)
    traits = TRAITS_DOC.read_text(encoding="utf-8")
    for needle in ("阶段 8D", "traits-object-method-value-test",
                   "tests/traits_object_method_value_smoke.py",
                   "TRAITS_OBJECT_METHOD_VALUE_OK", "TRAITS_OBJECTS.md"):
        if needle not in traits:
            fail("docs/TRAITS.md missing 8D text", needle)
    ai = AI_DOC.read_text(encoding="utf-8")
    for needle in ("traits-object-method-value-test",
                   "tests/traits_object_method_value_smoke.py",
                   "TRAITS_OBJECT_METHOD_VALUE_OK"):
        if needle not in ai:
            fail("docs/AI_TOOLING.md missing 8D text", needle)
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^traits-object-method-value-test\s*:\s*all\s*$",
                     makefile, re.M):
        fail("Makefile missing traits-object-method-value-test target")
    if "python3 tests/traits_object_method_value_smoke.py" not in makefile:
        fail("Makefile target does not run method value smoke test")
    ci = CI.read_text(encoding="utf-8")
    if "make traits-object-method-value-test" not in ci:
        fail("CI workflow missing make traits-object-method-value-test step")
    sync = CHECK_SYNC.read_text(encoding="utf-8")
    for needle in ("traits-object-method-value-test",
                   "tests/traits_object_method_value_smoke.py"):
        if needle not in sync:
            fail("scripts/check_sync.py missing 8D sync", needle)
    changelog = CHANGELOG.read_text(encoding="utf-8")
    for needle in ("TRAITS_OBJECTS.md", "traits-object-method-value-test",
                   "TRAITS_OBJECT_METHOD_VALUE_OK"):
        if needle not in changelog:
            fail("CHANGELOG.md missing 8D entry", needle)
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    for path in (STDLIB_DOC, SUBMODULE_STDLIB_DOC):
        text = path.read_text(encoding="utf-8")
        if "traits-object-method-value-test" not in text or \
                "阶段 8D" not in text:
            fail(f"{path}: missing stage 8D status text")
    DOC_SYNC_COUNT += 1


def test_positive_dual_backend():
    ref_shared = '''(anl 1
  (module smoke.mv_ref_shared)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 41))
    (let g1 (method (Tr u64) get x))
    (let v1 (call.fn g1))
    (let v2 (with-borrow x b1 (call.fn (method Tr get b1))))
    (let v3 (with-borrow x b2 (call.fn (method (Tr u64) get b2))))
    (println v1)
    (println v2)
    (println v3)
    (drop g1)
    (return (const u32 0))))
'''
    p = write_case("pos_ref_shared", "main.anl", ref_shared)
    ir = check_dual("concrete_shared_ref_bindings", p, b"41\n41\n41\n", 0)
    if "anl_method_thunk_" not in ir:
        fail("shared reference method value missing thunk", ir[:3000])

    ref_mut = '''(anl 1
  (module smoke.mv_ref_mut)
  (trait Counter
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Counter u64
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 10))
    (let g (method (Counter u64) bump x))
    (let v (call.fn g (const u64 5)))
    (println v)
    (println x)
    (return (const u32 0))))
'''
    p = write_case("pos_ref_mut", "main.anl", ref_mut)
    check_dual("concrete_mutable_ref_receiver", p, b"15\n10\n", 0)

    by_value = '''(anl 1
  (module smoke.mv_by_value)
  (trait Tr
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 7))
    (let g (method (Tr u64) get x))
    (let h (method Tr get x))
    (let v (call.fn g))
    (let w (call.fn h))
    (let unused (method (Tr u64) get x))
    (println v)
    (println w)
    (return (const u32 0))))
'''
    p = write_case("pos_by_value", "main.anl", by_value)
    ir = check_dual("concrete_by_value_capture_and_drop", p, b"7\n7\n", 0)
    if "anl_method_drop_" not in ir:
        fail("by-value capture missing drop helper", ir[:3000])

    struct_cap = '''(anl 1
  (module smoke.mv_struct_capture)
  (type struct Pair (field a u64) (field b u64))
  (trait Tr
    (fn sum (params (c Self)) (ret u64) (effects)))
  (impl Tr Pair
    (fn sum (params (c Pair)) (ret u64) (effects)
      (return (add (get c a) (get c b)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let p (make Pair (field a (const u64 3)) (field b (const u64 4))))
    (let g (method (Tr Pair) sum p))
    (let v (call.fn g))
    (println v)
    (drop v)
    (return (const u32 0))))
'''
    p = write_case("pos_struct_capture", "main.anl", struct_cap)
    check_dual("by_value_struct_capture_alloc", p, b"7\n", 0)

    static_unbound = '''(anl 1
  (module smoke.mv_static_unbound)
  (trait Tr
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 9))
    (let f (method (Tr u64) get))
    (let v (call.fn f x))
    (println v)
    (drop f)
    (return (const u32 0))))
'''
    p = write_case("pos_static_unbound", "main.anl", static_unbound)
    ir = check_dual("static_unbound_concrete_method_value", p, b"9\n", 0)
    if "anl_fnval_" not in ir:
        fail("static unbound method value missing static descriptor", ir[:3000])

    dyn = '''(anl 1
  (module smoke.mv_dyn_receiver)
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
    (let b (const bool false))
    (let d1 (dyn.make Tr a))
    (let d2 (dyn.make Tr b))
    (let g1 (method (Tr (dyn Tr)) get d1))
    (let v1 (call.fn g1))
    (let v2 (with-borrow d2 bb (call.fn (method Tr get bb))))
    (println v1)
    (println v2)
    (drop g1)
    (drop d1)
    (drop d2)
    (return (const u32 0))))
'''
    p = write_case("pos_dyn_receiver", "main.anl", dyn)
    ir = check_dual("dyn_receiver_method_values", p, b"6\n20\n", 0,
                    expect_dyn_vtable=True)
    if "getelementptr i8, ptr" not in ir or "24" not in ir:
        fail("dynamic method value thunk missing vtable slot dispatch", ir[:4000])

    hof = '''(anl 1
  (module smoke.mv_hof)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self)) (k u64)) (ret u64)
      (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64)) (k u64)) (ret u64)
      (effects)
      (return (add (deref x) k))))
  (fn apply
    (params (f (fn (params u64) (ret u64) (effects))) (v u64))
    (ret u64) (effects)
    (return (call.fn f v)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 30))
    (let g (method (Tr u64) get x))
    (let v (call apply g (const u64 2)))
    (let w (call.fn (method (Tr u64) get x) (const u64 3)))
    (println v)
    (println w)
    (drop g)
    (return (const u32 0))))
'''
    p = write_case("pos_hof", "main.anl", hof)
    check_dual("method_value_function_type_compatibility", p,
               b"32\n33\n", 0)

    effect = '''(anl 1
  (module smoke.mv_effect)
  (trait Tr
    (fn noisy (regions r) (params (x (ref r Self))) (ret u64) (effects io)))
  (impl Tr u64
    (fn noisy (regions a) (params (x (ref a u64))) (ret u64) (effects io)
      (println (deref x))
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 5))
    (let g (method (Tr u64) noisy x))
    (let v (call.fn g))
    (println v)
    (drop g)
    (return (const u32 0))))
'''
    p = write_case("pos_effect", "main.anl", effect)
    check_dual("method_value_effect_merge_io", p, b"5\n5\n", 0)

    ret_own = '''(anl 1
  (module smoke.mv_ret_own)
  (trait Tr
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Tr u64
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn make_get (params (x u64)) (ret (fn (params) (ret u64) (effects)))
    (effects)
    (let g (method (Tr u64) get x))
    (return g))
  (fn main (params) (ret u32) (effects io)
    (let g (call make_get (const u64 12)))
    (let v (call.fn g))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("pos_ret_own", "main.anl", ret_own)
    check_dual("owned_capture_returned_once", p, b"12\n", 0)

    dyn_mut = '''(anl 1
  (module smoke.mv_dyn_mut)
  (trait Counter
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Counter u64
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 20))
    (let d (dyn.make Counter x))
    (let g (with-borrow-mut d b (method (Counter (dyn Counter)) bump b)))
    (let v (call.fn g (const u64 4)))
    (println v)
    (drop d)
    (return (const u32 0))))
'''
    p = write_case("pos_dyn_mut", "main.anl", dyn_mut)
    check_dual("dyn_mutable_receiver_method_value", p, b"24\n", 0,
               expect_dyn_vtable=True)

    mixed = '''(anl 1
  (module smoke.mv_mixed)
  (fn inc (params (x u64)) (ret u64) (effects)
    (return (add x (const u64 1))))
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 10)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let f (fnref inc))
    (let a (call.fn f (const u64 4)))
    (let b (call.fn f (const u64 5)))
    (let x (const u64 3))
    (let g (method (Tr u64) get x))
    (let c (call.fn g))
    (println a)
    (println b)
    (println c)
    (drop g)
    (return (const u32 0))))
'''
    p = write_case("pos_mixed", "main.anl", mixed)
    check_dual("fnref_and_method_value_same_module", p, b"5\n6\n13\n", 0)

    generic_mv = '''(anl 1
  (module smoke.mv_generic)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (add (deref x) (const u64 7)))))
  (fn call_mv (type-params (T)) (bounds (Tr T))
    (params (x T)) (ret u64) (effects)
    (let g (method (Tr T) get x))
    (return (call.fn g)))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 5))
    (let v (call (inst call_mv u64) x))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("pos_generic_mv", "main.anl", generic_mv)
    check_dual("generic_bounded_method_value", p, b"12\n", 0)

    rvalue = '''(anl 1
  (module smoke.mv_rvalue)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 3))
    (let g (method (Tr u64) get (add x (const u64 4))))
    (let v (call.fn g))
    (let w (call.fn g))
    (println v)
    (println w)
    (drop g)
    (return (const u32 0))))
'''
    p = write_case("pos_rvalue", "main.anl", rvalue)
    check_dual("rvalue_capture_ref_repeated_call", p, b"7\n7\n", 0)

    core = '''(anlir 1
  (module smoke.mv_core)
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
    (fn main (params) (ret u32) (effects io alloc)
      (locals (x u64) (g (fn (params) (ret u64) (effects) (method shared frame))) (v u64))
      (blocks (block @entry
        (let %0 (const u64 21))
        (store $x %0)
        (let %1 (borrow.shared !l0 frame $x))
        (let %2 (method (Tr u64) get %1))
        (loan.end !l0)
        (store $g %2)
        (let %3 (copy $g))
        (let %4 (call.indirect %3))
        (store $v %4)
        (let %5 (copy $v))
        (print %5)
        (print "\\n")
        (drop $g)
        (let %6 (const u32 0))
        (return %6))))))
'''
    p = write_case("pos_core", "main.anlir", core)
    check_dual("core_method_value_roundtrip", p, b"21\n", 0)

    d = TMP / "pos_import"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.mv_imp_lib)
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
  (module smoke.mv_imp_main)
  (import "lib.anl" (only Tr box))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 3))
    (let d (call box x))
    (let g (with-borrow d b (method (Tr (dyn Tr)) get b)))
    (let v (call.fn g))
    (println v)
    (drop g)
    (drop d)
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("imported_trait_method_value", main_path, b"103\n", 0,
               expect_dyn_vtable=True)


def test_regressions_and_boundaries():
    global REG_COUNT, CMD_COUNT
    # Static fnref function values remain unaffected when no method value is
    # present (IR has no method descriptors/thunks).
    fnref_src = '''(anl 1
  (module smoke.mv_fnref_regress)
  (fn inc (params (x u64)) (ret u64) (effects)
    (return (add x (const u64 1))))
  (fn main (params) (ret u32) (effects io)
    (let f (fnref inc))
    (let v (call.fn f (const u64 4)))
    (println v)
    (return (const u32 0))))
'''
    p = write_case("regress_fnref", "main.anl", fnref_src)
    ir = check_dual("fnref_static_value_unchanged", p, b"5\n", 0,
                    expect_method_ir=False)
    if "call i64 @" not in ir and "call i64 %" not in ir:
        fail("fnref indirect call lowered unexpectedly", ir[:3000])
    REG_COUNT += 1

    # Static trait dispatch modules stay free of method/vtable metadata.
    static_src = '''(anl 1
  (module smoke.mv_static_regress)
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
    check_dual("static_dispatch_no_method_metadata", p, b"7\n", 0,
               expect_method_ir=False)
    REG_COUNT += 1

    # `.anh` output for a method value module is deterministic and does not
    # leak internal lowering details.
    src = TMP / "pos_ref_shared" / "main.anl"
    a1 = run(["anh", src])
    a2 = run(["anh", src])
    if a1.returncode != 0 or a1.stderr or a1.stdout != a2.stdout:
        fail(".anh not deterministic for method value module",
             a1.stdout, a1.stderr)
    for needle in (b"anl_method_thunk", b"anl_fnval", b"method.make",
                   b"(method "):
        if needle in a1.stdout:
            fail(".anh leaked method value lowering detail", needle)
    CMD_COUNT += 1
    REG_COUNT += 1

    # Lowered Core preserves the source method form and is deterministic.
    r1 = run(["lower", src])
    r2 = run(["lower", src])
    if r1.returncode != 0 or r1.stderr or r1.stdout != r2.stdout:
        fail("lower not deterministic for method values", r1.stdout, r1.stderr)
    if b"(method (Tr u64) get " not in r1.stdout:
        fail("lower dropped method value form", r1.stdout)
    CMD_COUNT += 2
    REG_COUNT += 1

    # Native public interface still rejects trait-object signatures.
    native_public = '''(anl 1
  (module smoke.mv_native_public)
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

    # No global method vtable/thunk symbols in the linked native binary.
    exe = TMP / "method_syms.bin"
    rb = run(["build", src, "-o", exe, "--force"])
    if rb.returncode != 0 or rb.stderr:
        fail("method value native build failed", rb.stdout, rb.stderr)
    if shutil.which("nm"):
        nm = subprocess.run(["nm", "-g", str(exe)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=60)
        text = nm.stdout.decode("utf-8", "replace")
        for needle in ("anl_method_thunk", "anl_fnval", "anl_vtable",
                       "anl_impl_"):
            if needle in text:
                fail("method/vtable symbol leaked globally", needle, text[:2000])
    REG_COUNT += 1


def test_negative_diagnostics():
    trait_impl = '''  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))'''
    byval = '''  (trait ByVal
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl ByVal u64
    (fn get (params (c u64)) (ret u64) (effects) (return c)))'''

    def add(label, source, code, rule, msg, parse_may_pass=False,
            filename="main.anl", gate=False):
        path = write_case("neg_" + label, filename, source)
        if gate:
            expect_gate(label, path, code, rule, msg,
                        parse_may_pass=parse_may_pass)
        else:
            expect_diag(label, path, code, rule, msg,
                        parse_may_pass=parse_may_pass)

    add("receiver_mismatch", f'''(anl 1
  (module smoke.mv_neg_recv)
{trait_impl}
  (fn main (params) (ret u32) (effects io)
    (let y (const bool true))
    (let g (method (Tr u64) get y))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "method value receiver does not match Self", gate=True)

    add("mutable_shared_ref", '''(anl 1
  (module smoke.mv_neg_mut_shared)
  (trait Counter
    (fn bump (regions r) (params (x (ref-mut r Self)) (d u64))
      (ret u64) (effects)))
  (impl Counter u64
    (fn bump (regions a) (params (x (ref-mut a u64)) (d u64))
      (ret u64) (effects)
      (return (add (deref x) d))))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 1))
    (let g (with-borrow x b (method (Counter u64) bump b)))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "method value receiver does not match Self", gate=True)

    add("dyn_trait_mismatch", '''(anl 1
  (module smoke.mv_neg_dyn_trait)
  (trait A
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (trait B
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (impl A u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (impl B u64
    (fn get (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io alloc)
    (let x (const u64 1))
    (let d (dyn.make B x))
    (let g (method (A (dyn B)) get d))
    (drop g)
    (drop d)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "TYPE",
        "method value receiver does not match Self", gate=True)

    add("partial_application", f'''(anl 1
  (module smoke.mv_neg_partial)
{trait_impl}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method (Tr u64) get x x))
    (drop g)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "method value takes only a receiver; partial application is not "
        "supported in this version", gate=True)

    add("unknown_trait", '''(anl 1
  (module smoke.mv_neg_unknown_trait)
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method (Nope u64) get x))
    (drop g)
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait Nope", gate=True)

    add("unknown_method", f'''(anl 1
  (module smoke.mv_neg_unknown_method)
{trait_impl}
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method Tr nope x))
    (drop g)
    (return (const u32 0))))
''', "E_UNKNOWN_NAME", "NAME", "unknown trait method Tr.nope", gate=True)

    add("unsafe_method", '''(anl 1
  (module smoke.mv_neg_unsafe)
  (trait Tr
    (fn risky (regions r) (params (x (ref r Self))) (ret u64) (effects)
      (safety unsafe)))
  (impl Tr u64
    (fn risky (regions a) (params (x (ref a u64))) (ret u64) (effects)
      (safety unsafe)
      (return (deref x))))
  (fn main (params) (ret u32) (effects)
    (let x (const u64 1))
    (let g (method (Tr u64) risky x))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
        "method values for unsafe methods are not supported in this version",
        gate=True)

    add("region_target", f'''(anl 1
  (module smoke.mv_neg_region)
{trait_impl}
  (fn main (params) (ret u32) (effects)
    (let g (method (Tr u64) get))
    (drop g)
    (return (const u32 0))))
''', "E_UNSUPPORTED", "TYPE",
        "method values for methods with region parameters are not supported "
        "in this version", parse_may_pass=True, gate=True)

    add("effect_missing", '''(anl 1
  (module smoke.mv_neg_effect)
  (trait Tr
    (fn noisy (regions r) (params (x (ref r Self))) (ret u64) (effects io)))
  (impl Tr u64
    (fn noisy (regions a) (params (x (ref a u64))) (ret u64) (effects io)
      (println (deref x))
      (return (deref x))))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 5))
    (let g (method (Tr u64) noisy x))
    (let v (call.fn g))
    (drop g)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
        "operation effect is not allowed by function declaration",
        parse_may_pass=True, gate=True)

    add("capture_alloc_missing", '''(anl 1
  (module smoke.mv_neg_alloc)
  (type struct Pair (field a u64) (field b u64))
  (trait Tr
    (fn sum (params (c Self)) (ret u64) (effects)))
  (impl Tr Pair
    (fn sum (params (c Pair)) (ret u64) (effects)
      (return (add (get c a) (get c b)))))
  (fn main (params) (ret u32) (effects io)
    (let p (make Pair (field a (const u64 3)) (field b (const u64 4))))
    (let g (method (Tr Pair) sum p))
    (let v (call.fn g))
    (println v)
    (drop v)
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "V11",
        "operation effect is not allowed by function declaration",
        parse_may_pass=True, gate=True)

    add("linear_reuse", f'''(anl 1
  (module smoke.mv_neg_reuse)
{byval}
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 7))
    (let g (method (ByVal u64) get x))
    (let v1 (call.fn g))
    (let v2 (call.fn g))
    (println v1)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local",
        parse_may_pass=True, gate=True)

    add("linear_use_after_drop", f'''(anl 1
  (module smoke.mv_neg_after_drop)
{byval}
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 7))
    (let g (method (ByVal u64) get x))
    (drop g)
    (let v (call.fn g))
    (println v)
    (return (const u32 0))))
''', "E_INIT_READ", "V1", "use of moved local",
        parse_may_pass=True, gate=True)

    add("region_escape_return", f'''(anl 1
  (module smoke.mv_neg_escape)
{trait_impl}
  (fn leak (params (x u64)) (ret (fn (params) (ret u64) (effects)))
    (effects)
    (let g (method (Tr u64) get x))
    (return g))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
''', "E_REGION_ESCAPE", "V8",
        "reference to frame or dynamic region escapes by return",
        parse_may_pass=True, gate=True)

    add("non_object_safe_dyn_receiver", '''(anl 1
  (module smoke.mv_neg_obj)
  (trait Bad
    (fn get (params (c Self)) (ret u64) (effects)))
  (impl Bad u64
    (fn get (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects alloc)
    (let x (const u64 1))
    (let g (method (Bad (dyn Bad)) get x))
    (drop g)
    (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE",
        "trait Bad is not object-safe: method get takes Self by value",
        gate=True)

    add("dyn_unbound", '''(anl 1
  (module smoke.mv_neg_dyn_unbound)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self))) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects)
    (let g (method (Tr (dyn Tr)) get))
    (drop g)
    (return (const u32 0))))
''', "E_TRAIT_OBJECT", "TYPE", "dyn method value requires a receiver",
        gate=True)

    add("call_fn_arg_count", f'''(anl 1
  (module smoke.mv_neg_argc)
{trait_impl}
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 1))
    (let g (method (Tr u64) get x))
    (let v (call.fn g (const u64 2)))
    (println v)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "ANL", "call.fn argument count mismatch",
        gate=True)

    add("call_fn_arg_type", '''(anl 1
  (module smoke.mv_neg_argtype)
  (trait Tr
    (fn get (regions r) (params (x (ref r Self)) (k u32)) (ret u64)
      (effects)))
  (impl Tr u64
    (fn get (regions a) (params (x (ref a u64)) (k u32)) (ret u64)
      (effects)
      (return (deref x))))
  (fn main (params) (ret u32) (effects io)
    (let x (const u64 1))
    (let g (method (Tr u64) get x))
    (let v (call.fn g (const u64 5)))
    (println v)
    (return (const u32 0))))
''', "E_TYPE_MISMATCH", "ANL", "call.fn argument type mismatch",
        gate=True)

    add("export_c_dyn", f'''(anl 1
  (module smoke.mv_neg_export_c)
{trait_impl}
  (fn api (params (x u64)) (ret (dyn Tr)) (effects alloc) (export c)
    (return (dyn.make Tr x)))
  (fn main (params) (ret u32) (effects)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "TYPE",
        "trait-object type is not allowed in C ABI signatures",
        parse_may_pass=True, gate=True)


def test_sanitized_compiler():
    global SAN_COUNT
    if not ANLANG_SAN.exists():
        fail("sanitized anlangc missing; run make traits-object-method-value-test")
    pos = TMP / "pos_dyn_receiver" / "main.anl"
    r = run(["check", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized positive check failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    r = run(["run", pos], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive run", r.stderr)
    if r.returncode != 0 or r.stdout != b"6\n20\n0\n":
        fail("sanitized positive run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    ll = TMP / "san_pos.ll"
    r = run(["emit-llvm", pos, ll], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized positive emit", r.stderr)
    if r.returncode != 0 or not ll.exists():
        fail("sanitized positive emit failed", r.stdout, r.stderr)
    SAN_COUNT += 1
    own = TMP / "pos_by_value" / "main.anl"
    r = run(["run", own], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized by-value run", r.stderr)
    if r.returncode != 0 or r.stdout != b"7\n7\n0\n":
        fail("sanitized by-value run mismatch", r.stdout, r.stderr)
    SAN_COUNT += 1
    for label in ("receiver_mismatch", "unsafe_method", "region_target",
                  "effect_missing", "linear_reuse", "region_escape_return",
                  "call_fn_arg_type"):
        path = TMP / ("neg_" + label) / "main.anl"
        r = run(["check", path], exe=ANLANG_SAN, env=san_env())
        check_no_sanitizer(f"sanitized negative {label}", r.stderr)
        if r.returncode != 1 or b"E_" not in r.stderr:
            fail(f"sanitized negative {label} mismatch", r.stdout, r.stderr)
        SAN_COUNT += 1


def main():
    test_docs_and_sync()
    test_positive_dual_backend()
    test_regressions_and_boundaries()
    test_negative_diagnostics()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_OBJECT_METHOD_VALUE_OK: {POS_COUNT} dual-backend positive "
          f"checks, {NEG_COUNT} negative diagnostic checks, {CMD_COUNT} "
          f"command/JSON checks, {IR_COUNT} deterministic IR checks, "
          f"{REG_COUNT} regression/interface checks, {SAN_COUNT} sanitized "
          f"compiler checks, {DOC_SYNC_COUNT} doc sync check, {asan_note}")
    print("traits object method value smoke ok")


if __name__ == "__main__":
    main()
