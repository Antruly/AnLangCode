#!/usr/bin/env python3
"""BA-005 stage 6 supertrait vertical-slice smoke test.

Covers:
- `(trait Child (supertrait Parent) ...)` and `(supertraits A B)` in `.anl`,
  `.anlir`, import-expanded modules and the `.anh` optional trait section;
- every `impl Child for T` (concrete, generic and blanket impls) requiring a
  matching `impl Parent for T` resolved directly or through impl bounds,
  otherwise stable `E_TRAIT_BOUND`;
- transitive bounds so `(bounds (Child T))` / `(where (Child T))` permit
  `(call.trait Parent m ...)` resolution, associated type projections and
  default-method bodies;
- coherence/orphan checks unchanged and existing diagnostics preserved;
- rejection of cycles, unknown supertraits, duplicate entries and supertraits
  on non-trait declarations with stable codes;
- interpreter vs LLVM native parity, deterministic trait-erased IR, `.anh`
  contract determinism/retention/change detection, and ASan/LSan checks with
  both the sanitized compiler and native binaries.
Prints TRAITS_SUPER_OK on success.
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
    raise SystemExit("sanitized anlangc missing; run make traits-super-test")

TRAITS_DOC = ROOT / "docs" / "TRAITS.md"
COMPLETION_DOC = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
MCP = ROOT / "mcp" / "anlang_mcp.py"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"

LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

TMP = Path(tempfile.mkdtemp(prefix="anl-traits-super-"))
PAIR_COUNT = 0
BOUNDARY_COUNT = 0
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
             "stderr: " + rn.stderr.decode("utf-8", "replace"))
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
    for needle in ("call.trait", "vtable", "supertrait", "assoc-type",
                   "assoc type"):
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


def test_contracts():
    global CONTRACT_COUNT
    doc = TRAITS_DOC.read_text(encoding="utf-8")
    for needle in (
            "(supertrait", "(supertraits", "E_TRAIT_BOUND",
            "cyclic supertrait relationship", "duplicate supertrait",
            "supertrait clause is only allowed in trait declarations",
            "supertrait clause must list trait names",
            "make traits-super-test", "tests/traits_super_smoke.py",
            "阶段 6"):
        if needle not in doc:
            fail(f"docs/TRAITS.md missing {needle!r}")
    CONTRACT_COUNT += 1

    anl_format = ANL_FORMAT.read_text(encoding="utf-8")
    if "(supertrait" not in anl_format or "(supertraits" not in anl_format:
        fail("docs/ANL_FORMAT.md missing supertrait syntax documentation")
    CONTRACT_COUNT += 1

    completion = COMPLETION_DOC.read_text(encoding="utf-8")
    for needle in ("make traits-super-test", "tests/traits_super_smoke.py",
                   "supertrait"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    CONTRACT_COUNT += 1

    ai_doc = AI_DOC.read_text(encoding="utf-8")
    for needle in ("traits-super-test", "tests/traits_super_smoke.py"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if not re.search(r"^traits-super-test\s*:\s*all\s*$", makefile, re.M):
        fail("Makefile missing traits-super-test target")
    if "python3 tests/traits_super_smoke.py" not in makefile:
        fail("Makefile traits-super-test does not run tests/traits_super_smoke.py")
    ci_text = CI.read_text(encoding="utf-8")
    if "make traits-super-test" not in ci_text:
        fail(".github/workflows/ci.yml missing make traits-super-test step")
    sync_text = CHECK_SYNC.read_text(encoding="utf-8")
    for needle in ("traits-super-test", "tests/traits_super_smoke.py"):
        if needle not in sync_text:
            fail(f"scripts/check_sync.py missing {needle!r}")
    CONTRACT_COUNT += 1

    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    stdlib_text = STDLIB_DOC.read_text(encoding="utf-8")
    mods = []
    for f in sorted((ROOT / "lib" / "std").glob("*.anl")):
        m = re.search(r"\(module\s+([^\s\)]+)", f.read_text(encoding="utf-8"))
        if m:
            mods.append(m.group(1))
            if m.group(1) not in stdlib_text:
                fail(f"stdlib module missing from docs/STDLIB.md: {m.group(1)}")
    mcp_text = MCP.read_text(encoding="utf-8")
    if f"List {len(mods)} standard library modules" not in mcp_text:
        fail(f"mcp/anlang_mcp.py stdlib module count is not {len(mods)}")
    CONTRACT_COUNT += 1


def test_positive():
    global BOUNDARY_COUNT
    # Single supertrait, default method in Child calling the parent trait,
    # multiple receiver impls, and Child impl declared before Base impl.
    p = write_src("concrete_single", '''(anl 1
  (module smoke.super_concrete)
  (trait Base
    (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects))
    (fn via_base (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl Child u64
    (fn child (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 2)))))
  (impl Child bool
    (fn child (params (c bool)) (ret u64) (effects)
      (if c (return (const u64 3)) (return (const u64 4)))))
  (impl Base bool
    (fn base (params (c bool)) (ret u64) (effects)
      (if c (return (const u64 10)) (return (const u64 20)))))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Base u64) base (const u64 10)))
    (println (call.trait (Child u64) child (const u64 10)))
    (println (call.trait (Child u64) via_base (const u64 10)))
    (println (call.trait (Child bool) via_base (const bool true)))
    (println (call.trait (Child bool) via_base (const bool false)))
    (return (const u32 0))))
''')
    check_dual("concrete_single", p, b"11\n12\n11\n10\n20\n")

    # Empty impl is legal when all Child methods are defaulted; the default
    # body resolves the Parent method through the supertrait requirement.
    p = write_src("empty_impl_default", '''(anl 1
  (module smoke.super_empty_impl)
  (trait Base
    (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn via (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 7)))))
  (impl Child u64)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Child u64) via (const u64 5)))
    (return (const u32 0))))
''')
    check_dual("empty_impl_default", p, b"12\n")
    BOUNDARY_COUNT += 2

    # (supertraits A B) alias with multiple parents and a default body
    # calling both parent methods.
    p = write_src("multiple_supertraits", '''(anl 1
  (module smoke.super_multi)
  (trait A (fn a (params (c Self)) (ret u64) (effects)))
  (trait B (fn b (params (c Self)) (ret u64) (effects)))
  (trait C
    (supertraits A B)
    (fn sum (params (c Self)) (ret u64) (effects)
      (return (add (call.trait A a c) (call.trait B b c)))))
  (impl A u64
    (fn a (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl B u64
    (fn b (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 2)))))
  (impl C u64)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (A u64) a (const u64 5)))
    (println (call.trait (B u64) b (const u64 5)))
    (println (call.trait (C u64) sum (const u64 5)))
    (return (const u32 0))))
''')
    check_dual("multiple_supertraits", p, b"6\n7\n13\n")
    BOUNDARY_COUNT += 1

    # Three-level chain with default methods; transitive bounds in generic
    # functions using both (bounds ...) and (where ...).
    p = write_src("transitive_chain", '''(anl 1
  (module smoke.super_chain)
  (trait Grand (fn g (params (c Self)) (ret u64) (effects)))
  (trait Base
    (supertrait Grand)
    (fn b (params (c Self)) (ret u64) (effects)
      (return (call.trait Grand g c))))
  (trait Child
    (supertrait Base)
    (fn c (params (c Self)) (ret u64) (effects)
      (return (call.trait Base b c))))
  (impl Grand u64
    (fn g (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 3)))))
  (impl Base u64)
  (impl Child u64)
  (fn via_bounds (type-params (T)) (bounds (Child T))
    (params (x T)) (ret u64) (effects)
    (let a (call.trait (Grand T) g x))
    (let b (call.trait (Base T) b x))
    (let d (call.trait (Child T) c x))
    (return (add (add a b) d)))
  (fn via_where (type-params (T)) (where (Child T))
    (params (x T)) (ret u64) (effects)
    (return (call.trait (Grand T) g x)))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst via_bounds u64) (const u64 10)))
    (println (call (inst via_where u64) (const u64 10)))
    (println (call.trait (Child u64) c (const u64 10)))
    (println (call.trait (Base u64) b (const u64 10)))
    (return (const u32 0))))
''')
    check_dual("transitive_chain", p, b"39\n13\n13\n13\n")
    BOUNDARY_COUNT += 1

    # Generic impl requiring the parent trait for Box<T> resolved through a
    # generic parent impl whose own bound is supplied by the child impl bound:
    # `impl<T: Base<T>> Child<Box<T>>` resolves Base<Box<T>> via
    # `impl<T: Base<T>> Base<Box<T>>`.
    p = write_src("generic_box_via_bounds", '''(anl 1
  (module smoke.super_box)
  (type struct Box (type-params (T)) (field value T))
  (trait Base
    (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects))
    (fn both (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl (type-params (T)) (bounds (Base T)) Base (Box T)
    (fn base (params (c (Box T))) (ret u64) (effects)
      (let v (get c value))
      (drop c)
      (return (call.trait (Base T) base v))))
  (impl (type-params (T)) (bounds (Base T)) Child (Box T)
    (fn child (params (c (Box T))) (ret u64) (effects)
      (let v (get c value))
      (drop c)
      (return (call.trait (Base T) base v))))
  (fn main (params) (ret u32) (effects io)
    (let b (make (Box u64) (field value (const u64 7))))
    (println (call.trait (Child (Box u64)) both b))
    (let c (make (Box u64) (field value (const u64 7))))
    (println (call.trait (Base (Box u64)) base c))
    (return (const u32 0))))
''')
    check_dual("generic_box_via_bounds", p, b"8\n8\n")
    BOUNDARY_COUNT += 1

    # Blanket impl with a bound discharges the supertrait obligation.
    p = write_src("blanket_bound", '''(anl 1
  (module smoke.super_blanket)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 5)))))
  (impl (type-params (T)) (bounds (Base T)) Child T
    (fn child (params (c T)) (ret u64) (effects)
      (return (call.trait (Base T) base c))))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Child u64) child (const u64 2)))
    (return (const u32 0))))
''')
    check_dual("blanket_bound", p, b"7\n")
    BOUNDARY_COUNT += 1

    # Supertrait + associated type transitive projection.
    p = write_src("associated_super", '''(anl 1
  (module smoke.super_assoc)
  (trait Base
    (assoc type Item)
    (fn first (params (c Self)) (ret Item) (effects))
    (fn take (params (c Self) (x Item)) (ret bool) (effects)))
  (trait Child
    (supertrait Base)
    (fn name (params (c Self)) (ret u64) (effects)))
  (impl Base u64
    (assoc type Item u64)
    (fn first (params (c u64)) (ret u64) (effects) (return c))
    (fn take (params (c u64) (x u64)) (ret bool) (effects)
      (return (eq c x))))
  (impl Child u64
    (fn name (params (c u64)) (ret u64) (effects) (return c)))
  (fn use (type-params (T)) (bounds (Child T))
    (params (a T) (b T)) (ret bool) (effects)
    (let x (call.trait (Base T) first a))
    (return (call.trait (Base T) take b x)))
  (fn main (params) (ret u32) (effects io)
    (if (call (inst use u64) (const u64 5) (const u64 5))
      (println "assoc-ok") (println "bad"))
    (println (call.trait (Child u64) name (const u64 4)))
    (return (const u32 0))))
''')
    check_dual("associated_super", p, b"assoc-ok\n4\n")

    # Cross-module import expansion preserves supertrait clauses, impls and
    # transitive generic bounds.
    d = TMP / "imported"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.super_imp_lib)
  (trait Base
    (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects))
    (fn via (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl Child u64
    (fn child (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 2)))))
  (fn use (type-params (T)) (bounds (Child T))
    (params (x T)) (ret u64) (effects)
    (return (call.trait (Base T) base x)))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    main = d / "main.anl"
    main.write_text('''(anl 1
  (module smoke.super_imp_main)
  (import "lib.anl" (only Base Child use lib_ok))
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (Base u64) base (const u64 1)))
    (println (call.trait (Child u64) via (const u64 1)))
    (println (call (inst use u64) (const u64 1)))
    (println (call.trait (Child u64) child (const u64 5)))
    (return (const u32 0))))
''', encoding="utf-8")
    check_dual("import_expansion", main, b"2\n2\n2\n7\n")

    # .anlir round-trip keeps supertrait clauses and runs on both backends.
    core_src = '''(anl 1
  (module smoke.super_core)
  (trait A (fn a (params (c Self)) (ret u64) (effects)))
  (trait B (fn b (params (c Self)) (ret u64) (effects)))
  (trait C
    (supertraits A B)
    (fn c (params (c Self)) (ret u64) (effects)
      (return (add (call.trait A a c) (call.trait B b c)))))
  (impl A u64
    (fn a (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl B u64
    (fn b (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 2)))))
  (impl C u64)
  (fn main (params) (ret u32) (effects io)
    (println (call.trait (C u64) c (const u64 4)))
    (return (const u32 0))))
'''
    p = write_src("core_src", core_src)
    rl = run(["lower", p])
    if rl.returncode != 0:
        fail("lower supertrait source failed", rl.stdout, rl.stderr)
    lower_text = rl.stdout.decode("utf-8", "replace")
    for needle in ("(supertraits A B)", "(impl C u64"):
        if needle not in lower_text:
            fail(f"lowered Core missing {needle!r}", lower_text)
    core_path = TMP / "core_roundtrip.anlir"
    core_path.write_bytes(rl.stdout)
    check_dual("anlir_roundtrip", core_path, b"11\n")


def test_negative():
    cases = [
        ("missing_parent", "E_TRAIT_BOUND",
         "no impl of trait Base for type u64", "TYPE", '''(anl 1
  (module smoke.super_missing)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl Child u64
    (fn child (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("missing_parent_generic", "E_TRAIT_BOUND",
         "no impl of trait Base for type (Box T)", "TYPE", '''(anl 1
  (module smoke.super_gen_missing)
  (type struct Box (type-params (T)) (field value T))
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl (type-params (T)) Child (Box T)
    (fn child (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (return (const u64 3))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("missing_grandparent", "E_TRAIT_BOUND",
         "no impl of trait Grand for type u64", "TYPE", '''(anl 1
  (module smoke.super_grand_missing)
  (trait Grand (fn g (params (c Self)) (ret u64) (effects)))
  (trait Base
    (supertrait Grand)
    (fn b (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn c (params (c Self)) (ret u64) (effects)))
  (impl Base u64 (fn b (params (c u64)) (ret u64) (effects) (return c)))
  (impl Child u64 (fn c (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("generic_parent_bound_unmet", "E_TRAIT_BOUND",
         "no impl of trait Base for type (Box T)", "TYPE", '''(anl 1
  (module smoke.super_gen_unmet)
  (type struct Box (type-params (T)) (field value T))
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl (type-params (T)) (bounds (Eq T)) Base (Box T)
    (fn base (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (return (const u64 1))))
  (impl (type-params (T)) Child (Box T)
    (fn child (params (c (Box T))) (ret u64) (effects)
      (let v (get c value)) (drop c) (return (const u64 2))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("unknown_supertrait", "E_UNKNOWN_NAME",
         "unknown trait Missing", "NAME", '''(anl 1
  (module smoke.super_unknown)
  (trait Child
    (supertrait Missing)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_supertrait_same_clause", "E_DUPLICATE_NAME",
         "duplicate supertrait Base", "NAME", '''(anl 1
  (module smoke.super_dup1)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertraits Base Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("duplicate_supertrait_cross_clause", "E_DUPLICATE_NAME",
         "duplicate supertrait Base", "NAME", '''(anl 1
  (module smoke.super_dup2)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("cycle_two", "E_TRAIT_BOUND",
         "cyclic supertrait relationship involving trait A", "TYPE", '''(anl 1
  (module smoke.super_cycle2)
  (trait A
    (supertrait B)
    (fn a (params (c Self)) (ret u64) (effects)))
  (trait B
    (supertrait A)
    (fn b (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("cycle_self", "E_TRAIT_BOUND",
         "cyclic supertrait relationship involving trait A", "TYPE", '''(anl 1
  (module smoke.super_cycleself)
  (trait A
    (supertrait A)
    (fn a (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("cycle_three", "E_TRAIT_BOUND",
         "cyclic supertrait relationship involving trait A", "TYPE", '''(anl 1
  (module smoke.super_cycle3)
  (trait A
    (supertrait B)
    (fn a (params (c Self)) (ret u64) (effects)))
  (trait B
    (supertrait C)
    (fn b (params (c Self)) (ret u64) (effects)))
  (trait C
    (supertrait A)
    (fn c (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("supertrait_on_non_trait_top", "E_TYPE_INVALID",
         "supertrait clause is only allowed in trait declarations", "TYPE",
         '''(anl 1
  (module smoke.super_nontrait_top)
  (supertrait Base)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("supertrait_on_non_trait_impl", "E_TYPE_INVALID",
         "supertrait clause is only allowed in trait declarations", "TYPE",
         '''(anl 1
  (module smoke.super_nontrait_impl)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (impl Base u64
    (supertrait Base)
    (fn base (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("supertrait_on_non_trait_type", "E_TYPE_INVALID",
         "supertrait clause is only allowed in trait declarations", "TYPE",
         '''(anl 1
  (module smoke.super_nontrait_type)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (type struct S (supertrait Base) (field x u32))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("supertrait_on_non_trait_fn", "E_TYPE_INVALID",
         "supertrait clause is only allowed in trait declarations", "TYPE",
         '''(anl 1
  (module smoke.super_nontrait_fn)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (fn f (supertrait Base) (params) (ret u32) (effects)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_supertrait_empty", "E_TYPE_INVALID",
         "supertrait clause must list trait names", "TYPE", '''(anl 1
  (module smoke.super_malformed1)
  (trait Child
    (supertrait)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("malformed_supertrait_nonatom", "E_TYPE_INVALID",
         "supertrait clause must list trait names", "TYPE", '''(anl 1
  (module smoke.super_malformed2)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait (Base))
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("bounds_not_reverse", "E_TRAIT_BOUND",
         "trait method Child.child requires bound (Child T)", "TYPE", '''(anl 1
  (module smoke.super_bounds_rev)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl Base u64 (fn base (params (c u64)) (ret u64) (effects) (return c)))
  (impl Child u64 (fn child (params (c u64)) (ret u64) (effects) (return c)))
  (fn bad (type-params (T)) (bounds (Base T))
    (params (x T)) (ret u64) (effects)
    (return (call.trait (Child T) child x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("missing_bound_parent", "E_TRAIT_BOUND",
         "trait method Base.base requires bound (Base T)", "TYPE", '''(anl 1
  (module smoke.super_missing_bound)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl Base u64 (fn base (params (c u64)) (ret u64) (effects) (return c)))
  (impl Child u64 (fn child (params (c u64)) (ret u64) (effects) (return c)))
  (fn bad (type-params (T)) (params (x T)) (ret u64) (effects)
    (return (call.trait (Base T) base x)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("coherence_conflict", "E_IMPL_CONFLICT",
         "conflicting impl of trait Child for type u64", "TYPE", '''(anl 1
  (module smoke.super_coherence)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (impl Base u64 (fn base (params (c u64)) (ret u64) (effects) (return c)))
  (impl Child u64 (fn child (params (c u64)) (ret u64) (effects) (return c)))
  (impl Child u64 (fn child (params (c u64)) (ret u64) (effects) (return c)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
        ("legacy_super_form", "E_UNSUPPORTED",
         "supertraits are not supported in this version", "TYPE", '''(anl 1
  (module smoke.super_legacy)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (super Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))'''),
    ]
    for label, code, msg, rule, src in cases:
        p = write_src("neg_" + label, src)
        expect_diag(label, p, code, msg, rule)

    # Orphan rule stays unchanged for traits with supertraits.
    d = TMP / "orphan_neg"
    d.mkdir()
    (d / "lib.anl").write_text('''(anl 1
  (module smoke.super_orph_lib)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects)))
  (type struct S (field x u32))
  (fn lib_ok (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    orphan = d / "main.anl"
    orphan.write_text('''(anl 1
  (module smoke.super_orph_main)
  (import "lib.anl" (only Base Child S lib_ok))
  (impl Child S
    (fn child (params (c S)) (ret u64) (effects) (return (const u64 0))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    expect_diag("orphan_supertrait_impl", orphan, "E_ORPHAN_IMPL",
                "orphan impl of trait Child for foreign type S", "TYPE")

    # Command/artifact consistency and --json for a syntax-level rejection.
    p = write_src("command_neg", '''(anl 1
  (module smoke.super_cmd)
  (trait Child
    (supertrait Missing)
    (fn child (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    expect_command_matrix("command_neg", p, "E_UNKNOWN_NAME", "NAME",
                          "unknown trait Missing")

    # Core .anlir validation/diagnostics for supertraits.
    core_cases = [
        ("core_unknown_super", "E_UNKNOWN_NAME", "unknown trait Missing",
         "NAME", '''(anlir 1 (module smoke.core_super_unknown)
  (trait Child (supertrait Missing) (fn c (params (x Self)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))'''),
        ("core_duplicate_super", "E_DUPLICATE_NAME",
         "duplicate supertrait Base", "NAME", '''(anlir 1 (module smoke.core_super_dup)
  (trait Base (fn b (params (x Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base) (supertraits Base)
    (fn c (params (x Self)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))'''),
        ("core_cycle_super", "E_TRAIT_BOUND",
         "cyclic supertrait relationship involving trait A", "TYPE",
         '''(anlir 1 (module smoke.core_super_cycle)
  (trait A (supertrait B) (fn a (params (x Self)) (ret u64) (effects)))
  (trait B (supertrait A) (fn b (params (x Self)) (ret u64) (effects)))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))'''),
        ("core_supertrait_nontrait", "E_TYPE_INVALID",
         "supertrait clause is only allowed in trait declarations", "TYPE",
         '''(anlir 1 (module smoke.core_super_nontrait)
  (supertrait Base)
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %0 (const u32 0)) (return %0))))))'''),
        ("core_missing_parent_impl", "E_TRAIT_BOUND",
         "no impl of trait Base for type u64", "TYPE", '''(anlir 1
  (module smoke.core_super_missing)
  (types
    (trait Base (fn base (params (c Self)) (ret u64) (effects)))
    (trait Child
      (supertrait Base)
      (fn child (params (c Self)) (ret u64) (effects)))
    (impl Child u64
      (fn child (params (c u64)) (ret u64) (effects)
        (blocks (block @entry (let %0 (const u64 1)) (return %0))))))
  (functions
    (fn main (params) (ret u32) (effects)
      (blocks (block @entry (let %1 (const u32 0)) (return %1))))))'''),
    ]
    for label, code, msg, rule, src in core_cases:
        p = write_src("neg_" + label, src, "main.anlir")
        expect_diag(label, p, code, msg, rule)


def test_anh_contract():
    global CONTRACT_COUNT
    d = TMP / "anh_super"
    d.mkdir()
    lib = d / "lib.anl"
    lib.write_text('''(anl 1
  (module smoke.super_anh_lib)
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Extra (fn extra (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertraits Base Extra)
    (fn child (params (c Self)) (ret u64) (effects))
    (fn via (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl Extra u64
    (fn extra (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 2)))))
  (impl Child u64
    (fn child (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 3)))))
  (fn helper (params) (ret u32) (effects) (return (const u32 0))))
''', encoding="utf-8")
    anh1 = d / "lib.anh"
    anh2 = d / "lib2.anh"
    for out in (anh1, anh2):
        r = run(["anh", lib, "-o", out])
        if r.returncode != 0 or r.stderr:
            fail("super anh generation failed", r.stdout, r.stderr)
    if anh1.read_bytes() != anh2.read_bytes():
        fail("super anh output is not deterministic")
    text = anh1.read_text(encoding="utf-8", errors="replace")
    for needle in ("(traits", "(impls",
                   "(supertraits Base Extra)",
                   "(trait Child (supertraits Base Extra)",
                   "(fn via"):
        if needle not in text:
            fail(f"super anh missing {needle!r}", text)
    r = run(["anh", "--check", anh1, lib])
    if r.returncode != 0 or b"anh check ok: smoke.super_anh_lib" not in r.stdout:
        fail("anh --check failed for supertrait source", r.stdout, r.stderr)
    CONTRACT_COUNT += 1

    # Removing a supertrait entry changes the interface contract.
    removed = d / "lib_removed.anl"
    removed.write_text(lib.read_text(encoding="utf-8").replace(
        "(supertraits Base Extra)", "(supertrait Base)", 1), encoding="utf-8")
    r = run(["anh", "--check", anh1, removed])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "trait Child" not in err:
        fail("anh --check missed supertrait change", err)
    CONTRACT_COUNT += 1

    # Trait-free .anh output stays byte-deterministic without trait sections.
    hello = ROOT / "examples" / "hello" / "hello.anl"
    r1 = run(["anh", hello])
    r2 = run(["anh", hello])
    if r1.returncode != 0 or r1.stdout != r2.stdout:
        fail("trait-free anh failed/non-deterministic", r1.stderr)
    if (b"(traits" in r1.stdout or b"(impls" in r1.stdout or
            b"supertrait" in r1.stdout):
        fail("trait-free .anh gained trait/supertrait sections", r1.stdout)
    CONTRACT_COUNT += 1

    # Native ABI still rejects public trait/impl declarations.
    r = run(["anh", "--native", lib])
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode == 0 or "public trait" not in err:
        fail("native .anh accepted public supertrait trait", r.stdout, r.stderr)
    CONTRACT_COUNT += 1


def test_sanitized_compiler():
    global SAN_COUNT
    ok = write_src("san_ok", '''(anl 1
  (module smoke.super_san)
  (type struct Box (type-params (T)) (field value T))
  (trait Base (fn base (params (c Self)) (ret u64) (effects)))
  (trait Child
    (supertrait Base)
    (fn child (params (c Self)) (ret u64) (effects))
    (fn via (params (c Self)) (ret u64) (effects)
      (return (call.trait Base base c))))
  (impl Base u64
    (fn base (params (c u64)) (ret u64) (effects)
      (return (add c (const u64 1)))))
  (impl (type-params (T)) (bounds (Base T)) Child T
    (fn child (params (c T)) (ret u64) (effects)
      (return (call.trait (Base T) base c))))
  (fn use (type-params (T)) (bounds (Child T))
    (params (x T)) (ret u64) (effects)
    (return (call.trait (Base T) base x)))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst use u64) (const u64 5)))
    (println (call.trait (Child u64) via (const u64 5)))
    (return (const u32 0))))
''')
    r = run(["check", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized check", r.stderr)
    if r.returncode != 0 or b"check ok:" not in r.stdout:
        fail("sanitized compiler check failed", r.stdout, r.stderr)
    r = run(["run", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized run", r.stderr)
    if r.returncode != 0 or r.stdout != b"6\n6\n0\n":
        fail("sanitized compiler run mismatch", r.stdout, r.stderr)
    r = run(["lower", ok], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized lower", r.stderr)
    if r.returncode != 0 or b"(supertrait Base)" not in r.stdout:
        fail("sanitized compiler lower failed", r.stdout, r.stderr)
    bad = TMP / "neg_missing_parent" / "main.anl"
    r = run(["check", bad], exe=ANLANG_SAN, env=san_env())
    check_no_sanitizer("sanitized negative", r.stderr)
    if r.returncode == 0 or b"E_TRAIT_BOUND" not in r.stderr:
        fail("sanitized compiler negative mismatch", r.stdout, r.stderr)
    SAN_COUNT += 4


def main():
    test_contracts()
    test_positive()
    test_negative()
    test_anh_contract()
    test_sanitized_compiler()
    shutil.rmtree(TMP, ignore_errors=True)
    asan_note = "ASan/LSan preload" if LIBASAN else "ASan/LSan preload unavailable"
    print(f"TRAITS_SUPER_OK: {PAIR_COUNT} dual-backend positive checks, "
          f"{BOUNDARY_COUNT} boundary checks, {NEG_COUNT} negative diagnostic "
          f"checks, {CONTRACT_COUNT} contract checks, {SAN_COUNT} sanitized "
          f"compiler checks, {asan_note}")
    print("traits super smoke ok")


if __name__ == "__main__":
    main()
