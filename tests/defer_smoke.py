#!/usr/bin/env python3
"""Defer scope-exit cleanup vertical slice gate.

Covers `(defer STATEMENT)` on the reference interpreter and the LLVM/native
backend:

- LIFO execution within a scope, across nested scopes and loop iterations;
- normal block exit, explicit `return`, `break` and `continue`;
- function-entry defers running after the return value is evaluated;
- nested `(if ...)` / `(do ...)` blocks and per-iteration loop semantics;
- ownership: `(defer (drop h))` consumes `h` at declaration time so later
  uses and duplicate defers fail with `E_INIT_READ`;
- `(defer (call ...))`, `(defer (call.fn ...))`, `(defer (ptr.store ...))`,
  `(defer (unsafe ...))` and deferred unit builtins (`bytes.free`, etc.);
- effects merged into the enclosing function (`E_EFFECT_MISMATCH`) and
  unsafe-context validation (`E_UNSAFE_CONTEXT`);
- stable diagnostics for non-unit expressions, nested return/yield/defer and
  unsupported control statements, plus Core `.anlir` uninitialized reads;
- interpreter/native line-by-line output parity, native exit codes,
  ASan/LSan on the sanitized compiler and native binaries;
- docs/Makefile/CI/check_sync and STDLIB dual-copy sync.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
CORE_TEXT = ROOT / "docs" / "CORE_TEXT.md"
COMPILER = ROOT / "docs" / "COMPILER.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CHANGELOG = ROOT / "CHANGELOG.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make defer-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-defer-"))
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)

SAN_ENV = dict(os.environ)
SAN_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
SAN_ENV["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
SAN_ENV.pop("LD_PRELOAD", None)

NATIVE_ENV = dict(os.environ)
if LIBASAN:
    NATIVE_ENV["LD_PRELOAD"] = LIBASAN
NATIVE_ENV["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"

POSITIVE = 0
NEGATIVE = 0
BOUNDARY = 0
SANITIZED = 0
NATIVE_CASES = 0


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)


def clean_env(extra=None):
    env = dict(os.environ)
    for key in ("ANLANG_TARGET", "ANLANG_INCLUDE_PATH", "ANLANG_ASYNC_BACKEND",
                "ANLANG_NET_BACKEND", "ANLANG_BACKENDS_FILE",
                "ANLANG_CLANG", "ANLANG_MINGW_GCC",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def run(args, exe=ANLANG, env=None, timeout=180):
    return subprocess.run([str(a) for a in ([exe] + list(args))],
                          cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def write_source(name, source):
    path = TMP / f"{name}.anl"
    path.write_text(source, encoding="utf-8")
    return path


def run_pair(name, source, expected_stdout, ret=0, boundary=False,
             sanitized=True):
    """Run interpreter and native; compare program output line-by-line."""
    global POSITIVE, NATIVE_CASES, SANITIZED, BOUNDARY
    path = write_source(name, source)
    ri = run(["run", path])
    interp_expected = expected_stdout + f"{ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{name}: interpreter mismatch",
             f"rc={ri.returncode}",
             f"stdout={ri.stdout!r}",
             f"expected={interp_expected!r}",
             f"stderr={ri.stderr!r}")

    exe = TMP / f"{name}.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail(f"{name}: native build failed",
             f"rc={rb.returncode}",
             f"stdout={rb.stdout!r}",
             f"stderr={rb.stderr!r}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer(f"{name}/native", rn.stderr)
    if rn.returncode != ret or rn.stdout != expected_stdout:
        fail(f"{name}: native mismatch",
             f"rc={rn.returncode} (expected {ret})",
             f"stdout={rn.stdout!r}",
             f"expected={expected_stdout!r}",
             f"stderr={rn.stderr!r}")
    interp_lines = ri.stdout.splitlines()
    native_lines = rn.stdout.splitlines()
    if interp_lines[:len(native_lines)] != native_lines:
        fail(f"{name}: dual-backend line mismatch",
             f"interpreter={ri.stdout!r}", f"native={rn.stdout!r}")
    NATIVE_CASES += 1
    if boundary:
        BOUNDARY += 1
    else:
        POSITIVE += 1

    if sanitized:
        sp = run(["run", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-run", sp.stderr)
        if sp.returncode != 0 or sp.stdout != interp_expected or sp.stderr:
            fail(f"{name}: sanitized interpreter mismatch", sp.stderr)
        sc = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-check", sc.stderr)
        if sc.returncode != 0 or sc.stderr:
            fail(f"{name}: sanitized check failed", sc.stderr)
        sl = run(["emit-llvm", path, TMP / f"{name}.san.ll"],
                 exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-emit-llvm", sl.stderr)
        if sl.returncode != 0:
            fail(f"{name}: sanitized emit-llvm failed", sl.stderr)
        SANITIZED += 1


def expect_reject(name, source, code, message, all_commands=False,
                  suffix=".anl"):
    global NEGATIVE, SANITIZED
    path = TMP / f"{name}{suffix}"
    path.write_text(source, encoding="utf-8")
    cmds = [["check", path]]
    if all_commands:
        cmds += [["run", path], ["emit-llvm", path, TMP / f"{name}.ll"],
                 ["build", path, "-o", TMP / f"{name}.bin"],
                 ["native-run", path]]
    for argv in cmds:
        r = run(argv)
        text = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0:
            fail(f"{name}: expected rejection for {argv[0]}", text)
        if code not in text:
            fail(f"{name}: expected code {code} for {argv[0]}", text)
        if message not in text:
            fail(f"{name}: expected message {message!r} for {argv[0]}", text)
        if "defined with type" in text or "error:" in text:
            fail(f"{name}: malformed diagnostic leaked", text)
    for artifact in (TMP / f"{name}.ll", TMP / f"{name}.bin"):
        if artifact.exists():
            fail(f"{name}: rejected command produced {artifact.name}")
    sr = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"sanitized negative {name}", sr.stderr)
    stext = (sr.stdout + sr.stderr).decode("utf-8", "replace")
    if sr.returncode == 0 or code not in stext:
        fail(f"{name}: sanitized negative expected {code}", stext)
    SANITIZED += 1
    NEGATIVE += 1


def test_docs_sync():
    checks = [
        ("Makefile", MAKEFILE, "defer-test"),
        ("Makefile", MAKEFILE, "tests/defer_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "make defer-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/defer_smoke.py"),
        (".github/workflows/ci.yml", CI, "make defer-test"),
        ("scripts/check_sync.py", SYNC, "defer-test"),
        ("scripts/check_sync.py", SYNC, "tests/defer_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "tests/defer_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "make defer-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "(defer"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "(defer"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "LIFO"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "后进先出"),
        ("docs/CORE_TEXT.md", CORE_TEXT, "(defer"),
        ("docs/COMPILER.md", COMPILER, "defer"),
        ("CHANGELOG.md", CHANGELOG, "(defer"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def test_positive_dual_backend():
    # LIFO order; return value evaluation precedes function-entry defers.
    run_pair("lifo_return", '''(anl 1
  (module smoke.defer_lifo)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn value (params) (ret u32) (effects io)
    (call mark (const u32 1))
    (return (const u32 7)))
  (fn main (params) (ret u32) (effects io)
    (defer (call mark (const u32 9)))
    (defer (call mark (const u32 8)))
    (let r (call value))
    (println r)
    (return (const u32 0))))
''', b"1\n7\n8\n9\n")

    # Nested if/do scopes: normal branch exit, return from branch, LIFO
    # within each scope, outer entry defer after inner scope defers.
    run_pair("nested_scopes", '''(anl 1
  (module smoke.defer_nested)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn f (params (c bool)) (ret u32) (effects io)
    (defer (call mark (const u32 100)))
    (if c
      (do
        (defer (call mark (const u32 10)))
        (call mark (const u32 1))
        (return (const u32 7)))
      (do
        (defer (call mark (const u32 20)))
        (defer (call mark (const u32 21)))
        (call mark (const u32 2))))
    (call mark (const u32 3))
    (return (const u32 0)))
  (fn do_block (params) (ret u32) (effects io)
    (let v (do
      (defer (call mark (const u32 44)))
      (defer (call mark (const u32 43)))
      (call mark (const u32 33))
      (const u32 9)))
    (return v))
  (fn main (params) (ret u32) (effects io)
    (let a (call f (const bool false)))
    (let b (call f (const bool true)))
    (let d (call do_block))
    (call mark (add a (add b d)))
    (return (const u32 0))))
''', b"2\n21\n20\n3\n100\n1\n10\n100\n33\n43\n44\n16\n")

    # Loop semantics: each iteration runs its defers on normal end,
    # continue and break; for loops too; defer in a nested if inside a loop.
    run_pair("loop_iterations", '''(anl 1
  (module smoke.defer_loops)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn while_fn (params) (ret u32) (effects io)
    (let i (const u32 0))
    (while (lt i (const u32 4))
      (do
        (defer (call mark (add i (const u32 50))))
        (set i (add i (const u32 1)))
        (if (eq i (const u32 2))
          (do (continue))
          (do))
        (if (eq i (const u32 3))
          (do
            (defer (call mark (const u32 77)))
            (break))
          (do))))
    (return (const u32 0)))
  (fn for_fn (params) (ret u32) (effects io)
    (for i (const u32 0) (const u32 5)
      (do
        (defer (call mark i))
        (if (eq i (const u32 1)) (do (continue)) (do))
        (if (eq i (const u32 3)) (do (break)) (do))
        (call mark (add i (const u32 10)))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects io)
    (let r (call while_fn))
    (let q (call for_fn))
    (call mark (add r q))
    (return (const u32 0))))
''', b"50\n51\n77\n52\n10\n0\n1\n12\n2\n3\n0\n")

    # return from inside a loop runs the loop-body defers then the entry
    # defers before returning the value.
    run_pair("return_from_loop", '''(anl 1
  (module smoke.defer_loopret)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn f (params) (ret u32) (effects io)
    (defer (call mark (const u32 100)))
    (let i (const u32 0))
    (loop (do
      (defer (call mark (add i (const u32 50))))
      (if (eq i (const u32 1))
        (do (return (const u32 7)))
        (do (set i (add i (const u32 1)))))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects io)
    (let r (call f))
    (call mark r)
    (return (const u32 0))))
''', b"50\n51\n100\n7\n")

    # Ownership: deferred drop consumes non-Copy and Copy handles; the
    # captured value is released once at scope exit (LSan/ASan clean).
    run_pair("ownership_drop", '''(anl 1
  (module smoke.defer_drop)
  (type struct box (field x u32))
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn take_box (params) (ret unit) (effects)
    (let b (make box (field x (const u32 5))))
    (defer (drop b))
    (return))
  (fn take_copy (params) (ret unit) (effects)
    (let h (const i64 3))
    (defer (drop h))
    (return))
  (fn release (params (b box)) (ret unit) (effects io)
    (let x (get b x))
    (drop b)
    (println x)
    (return))
  (fn take_call (params) (ret unit) (effects io)
    (let b (make box (field x (const u32 6))))
    (defer (call release b))
    (return))
  (fn main (params) (ret u32) (effects io)
    (call take_box)
    (call take_copy)
    (call take_call)
    (call mark (const u32 1))
    (return (const u32 0))))
''', b"6\n1\n")

    # Deferred unit builtins: bytes.free/vec.free_u32 cleanup runs at exit.
    run_pair("builtin_frees", '''(anl 1
  (module smoke.defer_builtins)
  (fn main (params) (ret u32) (effects io alloc)
    (let b (bytes.new (const u64 8)))
    (defer (bytes.free b))
    (let v (vec.new_u32 (const u64 4)))
    (defer (vec.free_u32 v))
    (println (bytes.len b))
    (println (vec.len_u32 v))
    (return (const u32 0))))
''', b"0\n0\n")

    # Deferred ptr.store in an unsafe function and wrapped in unsafe in a
    # safe function; the write happens at scope exit.
    run_pair("ptr_store", '''(anl 1
  (module smoke.defer_ptr)
  (fn unsafe_fn
    (params)
    (ret u32)
    (effects)
    (safety unsafe)
    (let x (const u32 4))
    (let p (addr x))
    (do
      (defer (ptr.store p (const u32 13)))
      (const unit))
    (return (ptr.load p)))
  (fn main (params) (ret u32) (effects io)
    (let a (unsafe (call unsafe_fn)))
    (println a)
    (let y (const u32 5))
    (let q (unsafe (addr y)))
    (do
      (defer (unsafe (ptr.store q (const u32 17))))
      (const unit))
    (println y)
    (return (const u32 0))))
''', b"13\n17\n")

    # Indirect call statements are captured at declaration time and executed
    # at scope exit; nested `println` defer bodies execute in LIFO order.
    run_pair("call_fn_stmt", '''(anl 1
  (module smoke.defer_fn)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn main (params) (ret u32) (effects io)
    (let f (fnref mark))
    (defer (call.fn f (const u32 8)))
    (defer (println (const u32 7)))
    (call mark (const u32 1))
    (return (const u32 0))))
''', b"1\n7\n8\n")


def test_boundaries():
    # Unit function natural end with a defer in an otherwise empty body.
    run_pair("natural_end", '''(anl 1
  (module smoke.defer_nat)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn helper (params) (ret unit) (effects io)
    (defer (call mark (const u32 5)))
    (call mark (const u32 4)))
  (fn main (params) (ret u32) (effects io)
    (call helper)
    (return (const u32 0))))
''', b"4\n5\n", boundary=True)

    # Zero-iteration loop: defer never executes. Nested loops: breaking the
    # inner loop does not run the outer loop's defer early.
    run_pair("zero_iter_and_nested_loops", '''(anl 1
  (module smoke.defer_bound)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn main (params) (ret u32) (effects io)
    (let z (const u32 0))
    (while (lt z (const u32 0))
      (do (defer (call mark (const u32 99)))))
    (let i (const u32 0))
    (while (lt i (const u32 2))
      (do
        (defer (call mark (add i (const u32 20))))
        (let j (const u32 0))
        (while (lt j (const u32 2))
          (do
            (defer (call mark (add j (const u32 10))))
            (set j (add j (const u32 1)))
            (if (eq j (const u32 1)) (do (break)) (do))))
        (set i (add i (const u32 1)))))
    (return (const u32 0))))
''', b"10\n20\n10\n21\n", boundary=True)

    # Defer capturing a value at declaration time: later `set` of a Copy
    # local does not change the captured argument.
    run_pair("capture_at_declaration", '''(anl 1
  (module smoke.defer_capture)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn main (params) (ret u32) (effects io)
    (let x (const u32 1))
    (defer (call mark x))
    (set x (const u32 2))
    (call mark x)
    (return (const u32 0))))
''', b"2\n1\n", boundary=True)


def test_negative_cases():
    # Deferred drop consumes at declaration: later use is E_INIT_READ.
    expect_reject("use_after_defer_drop", '''(anl 1
  (module smoke.use_after)
  (type struct box (field x u32))
  (fn main (params) (ret u32) (effects)
    (let b (make box (field x (const u32 1))))
    (defer (drop b))
    (drop b)
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local", all_commands=True)

    # Duplicate defer consuming the same handle is E_INIT_READ.
    expect_reject("duplicate_defer_drop", '''(anl 1
  (module smoke.dup)
  (type struct box (field x u32))
  (fn main (params) (ret u32) (effects)
    (let b (make box (field x (const u32 1))))
    (defer (drop b))
    (defer (drop b))
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local", all_commands=True)

    # A non-Copy handle passed to a unit release call in a defer is moved at
    # declaration as well; both duplicate defer and later use fail.
    expect_reject("call_defer_consume", '''(anl 1
  (module smoke.call_consume)
  (type struct box (field x u32))
  (fn release (params (b box)) (ret unit) (effects)
    (drop b)
    (return))
  (fn main (params) (ret u32) (effects)
    (let b (make box (field x (const u32 1))))
    (defer (call release b))
    (defer (call release b))
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    # Using a value moved before the defer declaration.
    expect_reject("defer_uses_moved_value", '''(anl 1
  (module smoke.moved_before)
  (type struct box (field x u32))
  (fn main (params) (ret u32) (effects)
    (let b (make box (field x (const u32 1))))
    (drop b)
    (defer (drop b))
    (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    # Defer referencing an undeclared local.
    expect_reject("defer_unknown_local", '''(anl 1
  (module smoke.unknown)
  (fn main (params) (ret u32) (effects)
    (defer (drop b))
    (let b (const u32 1))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "unknown variable")

    # Core `.anlir` defer reading an uninitialized local is rejected by the
    # validator with the existing V1 diagnostic.
    expect_reject("core_defer_uninit", '''(anlir 1
  (module smoke.coredefer)
  (functions
    (fn main
      (params)
      (ret unit)
      (effects)
      (locals (h u32))
      (blocks
        (block @entry
          (defer (drop $h))
          (return))))))
''', "E_INIT_READ", "read of uninitialized local", suffix=".anlir")

    # Non-unit expressions/calls in defer.
    expect_reject("defer_nonunit_add", '''(anl 1
  (module smoke.nonunit_add)
  (fn main (params) (ret u32) (effects)
    (defer (add (const u32 1) (const u32 2)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "defer expression must have unit type")

    expect_reject("defer_nonunit_call", '''(anl 1
  (module smoke.nonunit_call)
  (fn value (params) (ret u32) (effects)
    (return (const u32 1)))
  (fn main (params) (ret u32) (effects)
    (defer (call value))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "defer expression must have unit type")

    # Nested return/yield/defer and control statements are unsupported.
    expect_reject("defer_nested_return", '''(anl 1
  (module smoke.ret)
  (fn main (params) (ret u32) (effects)
    (defer (return (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "return is not allowed inside defer")

    expect_reject("defer_nested_yield", '''(anl 1
  (module smoke.yield)
  (fn main (params) (ret u32) (effects)
    (defer (yield (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "yield is not allowed inside defer")

    expect_reject("defer_nested_defer", '''(anl 1
  (module smoke.nested)
  (fn main (params) (ret u32) (effects)
    (defer (defer (return (const u32 1))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "nested defer is not allowed")

    expect_reject("defer_unsupported_let", '''(anl 1
  (module smoke.unsup_let)
  (fn main (params) (ret u32) (effects)
    (defer (let x (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported statement in defer")

    expect_reject("defer_unsupported_if", '''(anl 1
  (module smoke.unsup_if)
  (fn main (params) (ret u32) (effects)
    (defer (if (const bool true) (do) (do)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported statement in defer")

    expect_reject("defer_bad_arity", '''(anl 1
  (module smoke.arity)
  (fn main (params) (ret u32) (effects)
    (defer)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "defer must be (defer STATEMENT)")

    # Effects are merged into the enclosing function: a pure function cannot
    # hide io or alloc behind defer.
    expect_reject("defer_effect_io", '''(anl 1
  (module smoke.effect_io)
  (fn note (params) (ret unit) (effects io)
    (println (const u32 1))
    (return))
  (fn pure (params) (ret u32) (effects)
    (defer (call note))
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH",
        "operation effect is not allowed by function declaration",
        all_commands=True)

    expect_reject("defer_effect_alloc", '''(anl 1
  (module smoke.effect_alloc)
  (fn alloc_unit (params) (ret unit) (effects alloc)
    (return))
  (fn pure (params) (ret u32) (effects)
    (defer (call alloc_unit))
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH",
        "operation effect is not allowed by function declaration")

    # Raw pointer operation in a deferred statement still requires unsafe.
    expect_reject("defer_unsafe_context", '''(anl 1
  (module smoke.unsafe_ctx)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 4))
    (let p (unsafe (addr x)))
    (defer (ptr.store p (const u32 13)))
    (return (const u32 0))))
''', "E_UNSAFE_CONTEXT",
        "raw pointer operation requires unsafe context: ptr.store",
        all_commands=True)


def main():
    try:
        test_docs_sync()
        test_positive_dual_backend()
        test_boundaries()
        test_negative_cases()
        print(f"defer smoke ok: {POSITIVE} positive cases "
              f"({NATIVE_CASES} native dual-backend parity), {NEGATIVE} "
              f"negative checks, {BOUNDARY} boundary checks, {SANITIZED} "
              f"sanitized checks")
        print("DEFER_SMOKE_OK")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
