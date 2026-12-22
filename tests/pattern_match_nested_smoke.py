#!/usr/bin/env python3
"""Nested pattern matching vertical slice gate.

Covers nested refutable patterns in `.anl` match expressions on both the
reference interpreter and the LLVM/native backend:

- nested enum payload patterns (generic/non-generic, bool/int/string
  literals, multiple branches sharing one outer variant, inactive variant
  projections never evaluated);
- nested `result` ok patterns (`(ok (some v))`, literal payloads, result of
  result, enum/struct payloads) and `err` coverage;
- nested struct/enum/result combinations, omitted fields, positional struct
  patterns and nested refutable field tests;
- non-Copy payload bindings and partial-move cleanup;
- structural exhaustiveness/usefulness diagnostics for nested patterns
  (missing inner variants, duplicate/unreachable nested branches);
- malformed nested patterns, type mismatches, duplicate bindings, moved
  non-Copy bindings and binding scoping;
- compile-time binding types in lowered Core and `result.ok-place` place
  projections;
- interpreter/native line-by-line parity, native exit codes, ASan/LSan on
  sanitized compiler/native binaries;
- docs/Makefile/CI/check_sync and STDLIB dual-copy sync.
"""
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
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make pattern-match-nested-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-pattern-match-nested-"))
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
                          cwd=str(ROOT), env=env if env is not None else clean_env(),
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


def run_pair(name, source, expected_stdout, ret=0, sanitized=False):
    """Run interpreter and native; compare program output line-by-line."""
    global POSITIVE, NATIVE_CASES, SANITIZED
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


def expect_reject(name, source, code, message, all_commands=False):
    global NEGATIVE, SANITIZED
    path = write_source(name, source)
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
    NEGATIVE += 1


def check_sanitized_negative(name, source, code):
    global SANITIZED
    path = write_source(name, source)
    r = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"sanitized negative {name}", r.stderr)
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or code not in text:
        fail(f"{name}: sanitized negative expected {code}", text)
    SANITIZED += 1


def test_docs_sync():
    checks = [
        ("Makefile", MAKEFILE, "pattern-match-nested-test"),
        ("Makefile", MAKEFILE, "tests/pattern_match_nested_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "pattern-match-nested-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/pattern_match_nested_smoke.py"),
        (".github/workflows/ci.yml", CI, "make pattern-match-nested-test"),
        ("scripts/check_sync.py", SYNC, "pattern-match-nested-test"),
        ("scripts/check_sync.py", SYNC, "tests/pattern_match_nested_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "tests/pattern_match_nested_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "make pattern-match-nested-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    fmt = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("嵌套", "result.ok-place", "穷尽", "不可达", "重复"):
        if needle not in fmt:
            fail(f"sync: docs/ANL_FORMAT.md missing {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def test_positive_dual_backend():
    global BOUNDARY
    run_pair("nested_enums", '''(anl 1
  (module smoke.pmn_enums)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn classify_u32 (params (o (Option (Option u32)))) (ret u32) (effects)
    (return (match o
      (some (some 7)) (const u32 70)
      (some (some 0)) (const u32 0)
      (some (some v)) (add v (const u32 1))
      (some (none)) (const u32 100)
      (none) (const u32 101))))
  (fn classify_bool (params (o (Option (Option bool)))) (ret u32) (effects)
    (return (match o
      (some (some true)) (const u32 1)
      (some (some false)) (const u32 2)
      (some (none)) (const u32 3)
      (none) (const u32 4))))
  (fn classify_str (params (o (Option (Option string)))) (ret u32) (effects)
    (return (match o
      (some (some "a\\nb")) (const u32 10)
      (some (some "")) (const u32 20)
      (some (some s)) (cast wrap u32 (str.len s))
      (some (none)) (const u32 30)
      (none) (const u32 40))))
  (fn main (params) (ret u32) (effects io)
    (println (call classify_u32 (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 7)))))))
    (println (call classify_u32 (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 8)))))))
    (println (call classify_u32 (make (Option (Option u32)) some
      (field value (make (Option u32) none)))))
    (println (call classify_u32 (make (Option (Option u32)) none)))
    (println (call classify_bool (make (Option (Option bool)) some
      (field value (make (Option bool) some (field value (const bool true)))))))
    (println (call classify_bool (make (Option (Option bool)) some
      (field value (make (Option bool) some (field value (const bool false)))))))
    (println (call classify_bool (make (Option (Option bool)) some
      (field value (make (Option bool) none)))))
    (println (call classify_bool (make (Option (Option bool)) none)))
    (println (call classify_str (make (Option (Option string)) some
      (field value (make (Option string) some (field value "a\\nb"))))))
    (println (call classify_str (make (Option (Option string)) some
      (field value (make (Option string) some (field value ""))))))
    (println (call classify_str (make (Option (Option string)) some
      (field value (make (Option string) some (field value "hello"))))))
    (println (call classify_str (make (Option (Option string)) some
      (field value (make (Option string) none)))))
    (println (call classify_str (make (Option (Option string)) none)))
    (return (const u32 0))))
''', b"70\n9\n100\n101\n1\n2\n3\n4\n10\n20\n5\n30\n40\n", sanitized=True)

    run_pair("nested_results", '''(anl 1
  (module smoke.pmn_results)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type enum Boxed
    (variant wrap (field r (result (Option u32)))))
  (fn unwrap_opt (params (r (result (Option u32)))) (ret u32) (effects)
    (return (match r
      (ok (some v)) v
      (ok (none)) (const u32 11)
      (err) (const u32 12))))
  (fn classify_lit (params (r (result u32))) (ret u32) (effects)
    (return (match r
      (ok 5) (const u32 50)
      (ok v) (add v (const u32 1))
      (err) (const u32 0))))
  (fn classify_rr (params (r (result (result u32)))) (ret u32) (effects)
    (return (match r
      (ok (ok 5)) (const u32 55)
      (ok (ok v)) v
      (ok (err)) (const u32 66)
      (err) (const u32 77))))
  (fn classify_box (params (b Boxed)) (ret u32) (effects)
    (return (match b
      (wrap (ok (some v))) v
      (wrap (ok (none))) (const u32 21)
      (wrap (err)) (const u32 22))))
  (fn main (params) (ret u32) (effects io)
    (let ok_some (result.ok (make (Option u32) some (field value (const u32 9)))))
    (let ok_none (result.ok (make (Option u32) none)))
    (let err_opt (result.err (result (Option u32))))
    (println (call unwrap_opt ok_some))
    (println (call unwrap_opt ok_none))
    (println (call unwrap_opt err_opt))
    (println (call classify_lit (add.checked (const u32 2) (const u32 3))))
    (println (call classify_lit (add.checked (const u32 2) (const u32 4))))
    (println (call classify_lit (div.checked (const u32 1) (const u32 0))))
    (let rr_ok (result.ok (add.checked (const u32 2) (const u32 3))))
    (let rr_other (result.ok (add.checked (const u32 2) (const u32 4))))
    (let rr_inner_err (result.ok (result.err (result u32))))
    (let rr_err (result.err (result (result u32))))
    (println (call classify_rr rr_ok))
    (println (call classify_rr rr_other))
    (println (call classify_rr rr_inner_err))
    (println (call classify_rr rr_err))
    (let box_some (result.ok (make (Option u32) some (field value (const u32 9)))))
    (let box_none (result.ok (make (Option u32) none)))
    (let box_err (result.err (result (Option u32))))
    (println (call classify_box (make Boxed wrap (field r box_some))))
    (println (call classify_box (make Boxed wrap (field r box_none))))
    (println (call classify_box (make Boxed wrap (field r box_err))))
    (return (const u32 0))))
''', b"9\n11\n12\n50\n7\n0\n55\n6\n66\n77\n9\n21\n22\n", sanitized=True)

    run_pair("nested_structs", '''(anl 1
  (module smoke.pmn_structs)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type struct Point (field x u32) (field y u32) (field tag string))
  (type enum Shape (variant empty) (variant full (field p Point)))
  (type struct Holder
    (field o (Option u32))
    (field r (result u32)))
  (fn classify_shape (params (s Shape)) (ret u32) (effects)
    (return (match s
      (full (Point (field x 1) (field y y))) y
      (full (Point (field x 2) (field tag "hi"))) (const u32 200)
      (full (Point (field x x))) x
      (empty) (const u32 300))))
  (fn classify_shape_pos (params (s Shape)) (ret u32) (effects)
    (return (match s
      (full (Point x y _)) (add x y)
      (empty) (const u32 0))))
  (fn classify_holder (params (h Holder)) (ret u32) (effects)
    (return (match h
      (Holder (field o (some v)) (field r (ok k))) (add v k)
      (Holder (field o (some v))) v
      (Holder (field r (ok k))) k
      _ (const u32 99))))
  (fn main (params) (ret u32) (effects io)
    (println (call classify_shape
      (make Shape full (field p (make Point
        (field x (const u32 1)) (field y (const u32 5))
        (field tag "z"))))))
    (println (call classify_shape
      (make Shape full (field p (make Point
        (field x (const u32 2)) (field y (const u32 3))
        (field tag "hi"))))))
    (println (call classify_shape
      (make Shape full (field p (make Point
        (field x (const u32 2)) (field y (const u32 4))
        (field tag "no"))))))
    (println (call classify_shape
      (make Shape full (field p (make Point
        (field x (const u32 9)) (field y (const u32 8))
        (field tag "q"))))))
    (println (call classify_shape (make Shape empty)))
    (println (call classify_shape_pos
      (make Shape full (field p (make Point
        (field x (const u32 6)) (field y (const u32 7))
        (field tag "p"))))))
    (let v1 (add.checked (const u32 1) (const u32 2)))
    (println (call classify_holder (make Holder
      (field o (make (Option u32) some (field value (const u32 4))))
      (field r v1))))
    (let v2 (add.checked (const u32 1) (const u32 2)))
    (println (call classify_holder (make Holder
      (field o (make (Option u32) some (field value (const u32 8))))
      (field r (div.checked (const u32 1) (const u32 0))))))
    (let v3 (add.checked (const u32 1) (const u32 2)))
    (println (call classify_holder (make Holder
      (field o (make (Option u32) none))
      (field r v3))))
    (println (call classify_holder (make Holder
      (field o (make (Option u32) none))
      (field r (div.checked (const u32 1) (const u32 0))))))
    (return (const u32 0))))
''', b"5\n200\n2\n9\n300\n13\n7\n8\n3\n99\n", sanitized=True)

    run_pair("nested_noncopy", '''(anl 1
  (module smoke.pmn_noncopy)
  (type struct Payload (field code u32) (field text string))
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn take (params (p Payload)) (ret u32) (effects)
    (return (add (get p code) (cast wrap u32 (str.len (get p text))))))
  (fn main (params) (ret u32) (effects io)
    (let o (make (Option Payload) some
      (field value (make Payload
        (field code (const u32 10))
        (field text "abc")))))
    (println (match o
      (some p) (call take p)
      (none) (const u32 0)))
    (let r (result.ok (make Payload
      (field code (const u32 20))
      (field text "xy"))))
    (println (match r
      (ok (Payload (field code c) (field text s)))
        (add c (cast wrap u32 (str.len s)))
      (err) (const u32 0)))
    (return (const u32 0))))
''', b"13\n22\n")


def test_positive_kinds():
    global BOUNDARY, POSITIVE
    # Multiple branches sharing an outer enum variant with nested literals,
    # catchalls, wildcard/bind nesting and result/enum cross nesting.
    run_pair("nested_dispatch_order", '''(anl 1
  (module smoke.pmn_order)
  (type enum Color (variant red) (variant blue))
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn f (params (o (Option (Option u32)))) (ret u32) (effects)
    (return (match o
      (some (some 3)) (const u32 30)
      (some (some 4)) (const u32 40)
      (some (some _)) (const u32 50)
      (some (none)) (const u32 60)
      (none) (const u32 70))))
  (fn g (params (o (Option (Option u32)))) (ret u32) (effects)
    (return (match o
      (some _) (const u32 100)
      (none) (const u32 200))))
  (fn h (params (o (Option u32))) (ret u32) (effects)
    (return (match o
      (some (const u32 1)) (const u32 1)
      (some v) v
      (none) (const u32 0))))
  (fn main (params) (ret u32) (effects io)
    (println (call f (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 3)))))))
    (println (call f (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 4)))))))
    (println (call f (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 9)))))))
    (println (call f (make (Option (Option u32)) some
      (field value (make (Option u32) none)))))
    (println (call f (make (Option (Option u32)) none)))
    (println (call g (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 9)))))))
    (println (call g (make (Option (Option u32)) none)))
    (println (call h (make (Option u32) some (field value (const u32 1)))))
    (println (call h (make (Option u32) some (field value (const u32 7)))))
    (println (call h (make (Option u32) none)))
    (println (match (make Color blue)
      (red) (const u32 1)
      (blue) (const u32 2)))
    (return (const u32 0))))
''', b"30\n40\n50\n60\n70\n100\n200\n1\n7\n0\n2\n", sanitized=True)

    # Lowered Core binding types and result payload place projection.
    src = '''(anl 1
  (module smoke.pmn_types)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type struct Payload (field tag u8) (field text string))
  (fn probe (params (o (Option (Option u32)))
      (rs (result (Option string)))
      (p (Option Payload)))
    (ret u32) (effects)
    (let a (match o
      (some (some v)) v
      (some (none)) (const u32 0)
      (none) (const u32 1)))
    (let b (match rs
      (ok (some s)) (cast wrap u32 (str.len s))
      (ok (none)) (const u32 2)
      (err) (const u32 3)))
    (let c (match p
      (some (Payload (field tag t) (field text s)))
        (add (cast wrap u32 t) (cast wrap u32 (str.len s)))
      (none) (const u32 0)))
    (return (add a (add b c))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    path = write_source("nested_types", src)
    r = run(["check", path])
    if r.returncode != 0 or r.stderr:
        fail("nested_types: check failed", r.stderr)
    low = run(["lower", path])
    if low.returncode != 0 or low.stderr:
        fail("nested_types: lower failed", low.stderr)
    core = low.stdout.decode("utf-8", "replace")
    for name, typ in [
        ("v", "u32"),
        ("s", "string"),
        ("t", "u8"),
    ]:
        if not re.search(rf"\({re.escape(name)} {re.escape(typ)}\)", core):
            fail(f"nested_types: missing local declaration ({name} {typ})",
                 core[:3000])
    if "result.ok-place" not in core:
        fail("nested_types: expected result.ok-place projection", core[:3000])
    if "(variant (result.ok-place" not in core:
        fail("nested_types: expected nested result/enum projection", core[:3000])
    core_path = TMP / "nested_types.anlir"
    core_path.write_bytes(low.stdout)
    cr = run(["check", core_path])
    if cr.returncode != 0 or cr.stderr:
        fail("nested_types: lowered Core check failed", cr.stderr)
    POSITIVE += 1
    BOUNDARY += 1


def test_generic_and_imports():
    run_pair("nested_generic_functions", '''(anl 1
  (module smoke.pmn_generic)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn count (type-params (T)) (params (o (Option (Option T))))
    (ret u32) (effects)
    (return (match o
      (some (some _)) (const u32 2)
      (some (none)) (const u32 1)
      (none) (const u32 0))))
  (fn unwrap_or (type-params (T))
    (params (o (Option (Option T))) (d T)) (ret T) (effects)
    (return (match o
      (some (some v)) (do (drop d) v)
      (some (none)) d
      (none) d)))
  (fn main (params) (ret u32) (effects io)
    (println (call (inst count u32)
      (make (Option (Option u32)) some
        (field value (make (Option u32) some (field value (const u32 7)))))))
    (println (call (inst count string)
      (make (Option (Option string)) some
        (field value (make (Option string) none)))))
    (println (call (inst unwrap_or u32)
      (make (Option (Option u32)) some (field value (make (Option u32) none)))
      (const u32 9)))
    (println (str.len (call (inst unwrap_or string)
      (make (Option (Option string)) some
        (field value (make (Option string) some (field value "xyz"))))
      "no")))
    (return (const u32 0))))
''', b"2\n1\n9\n3\n")

    lib_path = write_source("nested_import_lib", '''(anl 1
  (module smoke.pmn_lib)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn classify (params (o (Option (Option u32)))) (ret u32) (effects)
    (return (match o
      (some (some 4)) (const u32 40)
      (some (some v)) v
      (some (none)) (const u32 11)
      (none) (const u32 12)))))
''')
    run_pair("nested_import", f'''(anl 1
  (module smoke.pmn_main)
  (import "{lib_path}" (only Option classify))
  (fn main (params) (ret u32) (effects io)
    (println (call classify (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 4)))))))
    (println (call classify (make (Option (Option u32)) some
      (field value (make (Option u32) some (field value (const u32 8)))))))
    (println (call classify (make (Option (Option u32)) some
      (field value (make (Option u32) none)))))
    (println (call classify (make (Option (Option u32)) none)))
    (return (const u32 0))))
''', b"40\n8\n11\n12\n")


def test_boundaries():
    global BOUNDARY, POSITIVE, NATIVE_CASES
    # Value ranges, deep nesting, single-variant enums and empty patterns.
    run_pair("nested_boundaries", '''(anl 1
  (module smoke.pmn_bounds)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type enum Only (variant one (field value u32)))
  (fn deep (params (o (Option (Option (Option (Option u32))))))
    (ret u32) (effects)
    (return (match o
      (some (some (some (some v)))) v
      (some (some (some (none)))) (const u32 1)
      (some (some (none))) (const u32 2)
      (some (none)) (const u32 3)
      (none) (const u32 4))))
  (fn one (params (o (Option Only))) (ret u32) (effects)
    (return (match o
      (some (one (const u32 5))) (const u32 5)
      (some (one v)) v
      (none) (const u32 0))))
  (fn extremes (params (o (Option (Option u8)))
      (s (Option (Option i8))))
    (ret u32) (effects)
    (return (add
      (match o
        (some (some 0)) (const u32 10)
        (some (some 255)) (const u32 20)
        (some (some _)) (const u32 30)
        (some (none)) (const u32 40)
        (none) (const u32 50))
      (match s
        (some (some -128)) (const u32 1)
        (some (some 127)) (const u32 2)
        (some (some _)) (const u32 3)
        (some (none)) (const u32 4)
        (none) (const u32 5)))))
  (fn main (params) (ret u32) (effects io)
    (let d (make (Option (Option (Option (Option u32)))) some
      (field value (make (Option (Option (Option u32))) some
        (field value (make (Option (Option u32)) some
          (field value (make (Option u32) some
            (field value (const u32 42))))))))))
    (println (call deep d))
    (println (call one (make (Option Only) some
      (field value (make Only one (field value (const u32 5)))))))
    (println (call one (make (Option Only) some
      (field value (make Only one (field value (const u32 8)))))))
    (println (call one (make (Option Only) none)))
    (println (call extremes
      (make (Option (Option u8)) some
        (field value (make (Option u8) some (field value (const u8 0)))))
      (make (Option (Option i8)) some
        (field value (make (Option i8) some (field value (const i8 -128)))))))
    (println (call extremes
      (make (Option (Option u8)) some
        (field value (make (Option u8) some (field value (const u8 255)))))
      (make (Option (Option i8)) some
        (field value (make (Option i8) some (field value (const i8 127)))))))
    (println (call extremes
      (make (Option (Option u8)) some (field value (make (Option u8) none)))
      (make (Option (Option i8)) none)))
    (return (const u32 0))))
''', b"42\n5\n8\n0\n11\n22\n45\n")
    BOUNDARY += 2

    # Native exit code comes from a nested match result.
    run_pair("nested_return_code", '''(anl 1
  (module smoke.pmn_ret)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (return (match (make (Option (Option u32)) some
        (field value (make (Option u32) some (field value (const u32 7)))))
      (some (some 7)) (const u32 9)
      (some (some _)) (const u32 1)
      (some (none)) (const u32 2)
      (none) (const u32 3)))))
''', b"", ret=9)
    BOUNDARY += 1


def test_negative_cases():
    # Nested exhaustiveness holes.
    expect_reject("nested_enum_missing_inner", '''(anl 1 (module smoke.pmn_n1)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some v)) v
      (none) (const u32 0)))))''',
        "E_TYPE_INVALID", "enum match must cover every variant", all_commands=True)
    expect_reject("nested_enum_missing_bool", '''(anl 1 (module smoke.pmn_n2)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option bool) none))
    (return (match o
      (some true) (const u32 1)
      (none) (const u32 0)))))''',
        "E_TYPE_INVALID", "enum match must cover every variant")
    expect_reject("nested_result_missing_inner", '''(anl 1 (module smoke.pmn_n3)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let r (result.ok (make (Option u32) none)))
    (return (match r
      (ok (some v)) v
      (err) (const u32 0)))))''',
        "E_TYPE_INVALID", "result match must cover ok and err")
    expect_reject("nested_struct_missing_inner", '''(anl 1 (module smoke.pmn_n4)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type struct Wrap (field o (Option bool)))
  (fn main (params) (ret u32) (effects)
    (let w (make Wrap (field o (make (Option bool) none))))
    (return (match w
      (Wrap (field o (some true))) (const u32 1)))))''',
        "E_TYPE_INVALID", "struct match requires a wildcard branch")
    expect_reject("nested_result_int_missing_wildcard", '''(anl 1 (module smoke.pmn_n5)
  (fn make_r (params) (ret (result u32)) (effects)
    (return (add.checked (const u32 1) (const u32 2))))
  (fn main (params) (ret u32) (effects)
    (return (match (call make_r)
      (ok 1) (const u32 1)
      (ok 2) (const u32 2)
      (err) (const u32 0)))))''',
        "E_TYPE_INVALID", "result match must cover ok and err")

    # Nested duplicate/unreachable diagnostics.
    expect_reject("nested_duplicate_enum", '''(anl 1 (module smoke.pmn_n6)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some 1)) (const u32 1)
      (some (some 01)) (const u32 2)
      (some (some _)) (const u32 3)
      (some (none)) (const u32 4)
      (none) (const u32 5)))))''',
        "E_TYPE_INVALID", "duplicate enum branch", all_commands=True)
    expect_reject("nested_unreachable_enum", '''(anl 1 (module smoke.pmn_n7)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some _) (const u32 1)
      (some (none)) (const u32 2)
      (none) (const u32 3)))))''',
        "E_TYPE_INVALID", "unreachable match branch")
    expect_reject("nested_duplicate_result", '''(anl 1 (module smoke.pmn_n8)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let r (result.ok (make (Option u32) none)))
    (return (match r
      (ok (some 1)) (const u32 1)
      (ok (some 1)) (const u32 2)
      (ok (some _)) (const u32 3)
      (ok (none)) (const u32 4)
      (err) (const u32 5)))))''',
        "E_TYPE_INVALID", "duplicate match branch")
    expect_reject("nested_unreachable_result", '''(anl 1 (module smoke.pmn_n9)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let r (result.ok (make (Option u32) none)))
    (return (match r
      (ok _) (const u32 1)
      (ok (some 1)) (const u32 2)
      (err) (const u32 3)))))''',
        "E_TYPE_INVALID", "unreachable match branch", all_commands=True)
    expect_reject("nested_unreachable_wildcard", '''(anl 1 (module smoke.pmn_n10)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some _) (const u32 1)
      _ (const u32 2)
      (none) (const u32 3)))))''',
        "E_TYPE_INVALID", "unreachable match branch")

    # Malformed nested patterns and type mismatches.
    expect_reject("nested_bool_on_int", '''(anl 1 (module smoke.pmn_n11)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option u32) none))
    (return (match o
      (some true) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_MISMATCH", "bool pattern requires a bool scrutinee",
        all_commands=True)
    expect_reject("nested_int_on_string", '''(anl 1 (module smoke.pmn_n12)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option string) none))
    (return (match o
      (some 1) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_MISMATCH", "integer pattern requires an integer scrutinee")
    expect_reject("nested_string_on_bool", '''(anl 1 (module smoke.pmn_n13)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option bool) none))
    (return (match o
      (some "x") (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_MISMATCH", "string pattern requires a string scrutinee")
    expect_reject("nested_result_arity", '''(anl 1 (module smoke.pmn_n14)
  (fn main (params) (ret u32) (effects)
    (return (match (add.checked (const u32 1) (const u32 2))
      (ok 1 2) (const u32 1)
      (err) (const u32 0)))))''',
        "E_TYPE_INVALID", "result ok pattern takes one subpattern")
    expect_reject("nested_enum_field_count", '''(anl 1 (module smoke.pmn_n15)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some 1 2)) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "pattern binding count does not match variant fields")
    expect_reject("nested_unknown_variant", '''(anl 1 (module smoke.pmn_n16)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (bogus)) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "unknown enum variant in pattern")
    expect_reject("nested_unknown_struct_field", '''(anl 1 (module smoke.pmn_n17)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type struct Point (field x u32))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option Point) none))
    (return (match o
      (some (Point (field z 1))) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "unknown struct field in pattern")
    expect_reject("nested_const_type_mismatch", '''(anl 1 (module smoke.pmn_n18)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some (const u64 1))) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_MISMATCH", "const pattern type does not match scrutinee type")
    expect_reject("nested_int_out_of_range", '''(anl 1 (module smoke.pmn_n19)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u8)) none))
    (return (match o
      (some (some 256)) (const u32 1)
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "invalid or out-of-range integer literal")

    # Binding misuse across nested patterns.
    expect_reject("nested_duplicate_binding", '''(anl 1 (module smoke.pmn_n20)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (type enum Pair (variant both (field a u32) (field b u32)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option Pair) none))
    (return (match o
      (some (both x x)) x
      _ (const u32 0)))))''',
        "E_DUPLICATE_NAME", "duplicate pattern binding")
    expect_reject("nested_binding_outside_branch", '''(anl 1 (module smoke.pmn_n21)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (let r (match o
      (some (some v)) v
      _ (const u32 0)))
    (return v)))''',
        "E_TYPE_INVALID", "unknown variable", all_commands=True)
    expect_reject("nested_noncopy_moved_twice", '''(anl 1 (module smoke.pmn_n22)
  (type struct Payload (field text string))
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn take (params (p Payload)) (ret u32) (effects)
    (return (cast wrap u32 (str.len (get p text)))))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option Payload) none))
    (return (match o
      (some p) (add (call take p) (call take p))
      (none) (const u32 0)))))''',
        "E_INIT_READ", "use of moved local")
    expect_reject("nested_branch_type_mismatch", '''(anl 1 (module smoke.pmn_n23)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some v)) v
      (some (none)) (const u64 1)
      (none) (const u32 2)))))''',
        "E_TYPE_INVALID", "match branches have different types")

    check_sanitized_negative("san_nested_missing_inner", '''(anl 1
  (module smoke.pmn_nsan)
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn main (params) (ret u32) (effects)
    (let o (make (Option (Option u32)) none))
    (return (match o
      (some (some v)) v
      (none) (const u32 0)))))''',
        "E_TYPE_INVALID")


def main():
    try:
        test_docs_sync()
        test_positive_dual_backend()
        test_positive_kinds()
        test_generic_and_imports()
        test_boundaries()
        test_negative_cases()
        print(f"PATTERN_MATCH_NESTED_OK: pattern match nested smoke ok: "
              f"{POSITIVE} positive cases ({NATIVE_CASES} native dual-backend parity), "
              f"{NEGATIVE} negative checks, {BOUNDARY} boundary checks, "
              f"{SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
