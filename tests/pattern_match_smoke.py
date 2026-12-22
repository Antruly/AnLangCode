#!/usr/bin/env python3
"""Pattern matching vertical slice gate (BA-011 slice).

Covers the `.anl` match expression on both the reference interpreter and the
LLVM/native backend:

- enum variants with payload bindings/wildcards, including non-Copy and
  generic payloads;
- bool / integer / string literal patterns (bare and `(const TYPE LIT)` forms);
- wildcard `_` and irrefutable binding patterns;
- struct/field bindings (named, positional, omitted fields, literal field
  tests, nested matches);
- built-in `result` ok/err destructuring and user enum ok/err variants;
- exhaustiveness (missing enum/result/bool/struct/int/string branch errors);
- duplicate and unreachable branch diagnostics;
- compile-time binding variable types in lowered Core;
- negative diagnostics for type mismatch and binding misuse;
- interpreter/native line-by-line output parity, native exit codes, ASan/LSan
  on the sanitized compiler and native binaries;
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
    raise SystemExit("sanitized anlangc missing; run make pattern-match-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-pattern-match-"))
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
    # Explicit line-by-line / byte parity: interpreter output is the program
    # output followed by the returned value printed by `anlangc run`.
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
        ("Makefile", MAKEFILE, "pattern-match-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "pattern-match-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/pattern_match_smoke.py"),
        (".github/workflows/ci.yml", CI, "make pattern-match-test"),
        ("scripts/check_sync.py", SYNC, "pattern-match-test"),
        ("scripts/check_sync.py", SYNC, "tests/pattern_match_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "tests/pattern_match_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "make pattern-match-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    fmt = ANL_FORMAT.read_text(encoding="utf-8")
    for needle in ("(match", "通配", "_", "穷尽", "不可达", "重复",
                   "struct", "result"):
        if needle not in fmt:
            fail(f"sync: docs/ANL_FORMAT.md missing {needle!r}")
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")


def test_positive_dual_backend():
    global BOUNDARY
    # Scalar literals, wildcard and irrefutable binding catch-alls.
    run_pair("literals", '''(anl 1
  (module smoke.pm_literals)
  (fn main (params) (ret u32) (effects io)
    (println (match (const bool true)
      true (const u32 10)
      false (const u32 20)))
    (println (match (const bool false)
      true (const u32 10)
      _ (const u32 30)))
    (println (match (const i32 -5)
      0 (const u32 1)
      -5 (const u32 2)
      _ (const u32 3)))
    (println (match (const i8 -128)
      -128 (const u32 4)
      _ (const u32 0)))
    (println (match (const i8 127)
      127 (const u32 5)
      _ (const u32 0)))
    (println (match (const i64 -9223372036854775808)
      -9223372036854775808 (const u32 6)
      _ (const u32 0)))
    (println (match (const u64 18446744073709551615)
      18446744073709551615 (const u32 7)
      _ (const u32 0)))
    (println (match "two"
      "one" (const u32 1)
      "two" (const u32 2)
      _ (const u32 3)))
    (println (match ""
      "" (const u32 8)
      _ (const u32 0)))
    (println (match "a\\nb"
      "a\\nb" (const u32 9)
      _ (const u32 0)))
    (println (match (const bool true)
      flag (select flag (const u32 11) (const u32 12))))
    (println (match (const u32 12)
      n (add n (const u32 1))))
    (println (match "hey"
      other (cast wrap u32 (str.len other))))
    (return (const u32 0))))
''', b"10\n30\n2\n4\n5\n6\n7\n2\n8\n9\n11\n13\n3\n", sanitized=True)

    # Enum variants with Copy / non-Copy payloads, wildcards and nesting.
    run_pair("enum_payload", '''(anl 1
  (module smoke.pm_enum)
  (type struct payload (field code u16) (field label string))
  (type enum packet
    (variant empty)
    (variant small (field value u32))
    (variant full (field body payload)))
  (type enum color (variant red) (variant green) (variant blue))
  (fn handle (params (p packet)) (ret u32) (effects)
    (return (match p
      (empty) (const u32 0)
      (small v) (add v (const u32 1))
      (full b) (cast wrap u32 (get b code)))))
  (fn main (params) (ret u32) (effects io)
    (println (call handle (make packet empty)))
    (println (call handle (make packet small (field value (const u32 41)))))
    (println (call handle
      (make packet full
        (field body (make payload
          (field code (const u16 77))
          (field label "full"))))))
    (println (match (make color red)
      (red) (const u32 1)
      (green) (const u32 2)
      (blue) (const u32 3)))
    (println (match (make color blue)
      (red) (const u32 1)
      (green) (const u32 2)
      (blue) (const u32 3)))
    (println (match (make packet small (field value (const u32 5)))
      (small _) (const u32 100)
      _ (const u32 0)))
    (let nested (make packet full
      (field body (make payload
        (field code (const u16 8))
        (field label "n")))))
    (println (match nested
      (full (payload (field code c))) (cast wrap u32 c)
      _ (const u32 0)))
    (return (const u32 0))))
''', b"0\n42\n77\n1\n3\n100\n8\n", sanitized=True)

    # struct/field bindings: named, positional, omitted fields, literals.
    run_pair("struct_fields", '''(anl 1
  (module smoke.pm_struct)
  (type struct point (field x u32) (field y u32) (field tag string))
  (type struct nested (field inner point) (field id u8))
  (fn main (params) (ret u32) (effects io)
    (let p1 (make point
      (field x (const u32 3))
      (field y (const u32 4))
      (field tag "p1")))
    (println (match p1
      (point (field x px) (field y py)) (add px py)))
    (let p2 (make point
      (field x (const u32 1))
      (field y (const u32 2))
      (field tag "p2")))
    (println (match p2
      (point (field x 1) (field y py)) py
      _ (const u32 99)))
    (let p3 (make point
      (field x (const u32 5))
      (field y (const u32 6))
      (field tag "p3")))
    (println (match p3
      (point (field x 1) (field y py)) py
      _ (const u32 99)))
    (let p4 (make point
      (field x (const u32 7))
      (field y (const u32 8))
      (field tag "hi")))
    (println (match p4
      (point x y s) (add x (add y (cast wrap u32 (str.len s))))))
    (let p5 (make point
      (field x (const u32 1))
      (field y (const u32 2))
      (field tag "hey")))
    (println (match p5
      (point (field tag "hey") (field y py)) py
      _ (const u32 0)))
    (let n (make nested
      (field inner (make point
        (field x (const u32 9))
        (field y (const u32 10))
        (field tag "n")))
      (field id (const u8 6))))
    (println (match n
      (nested (field inner (point (field x ix))) (field id i))
        (add ix (cast wrap u32 i))))
    (println (match (make point
        (field x (const u32 1))
        (field y (const u32 2))
        (field tag "e"))
      (struct (field x sx) (field y sy)) (add sx sy)))
    (println (match (make point
        (field x (const u32 4))
        (field y (const u32 5))
        (field tag "f"))
      (struct point (field x sx)) sx))
    (return (const u32 0))))
''', b"7\n2\n99\n17\n2\n15\n3\n4\n", sanitized=True)

    # Built-in result ok/err destructuring, wildcard payload and catch-all.
    run_pair("result_destructure", '''(anl 1
  (module smoke.pm_result)
  (type enum i64_result
    (variant ok (field value i64))
    (variant err (field code i64)))
  (fn main (params) (ret u32) (effects io)
    (let ok_r (add.checked (const u32 6) (const u32 7)))
    (println (match ok_r (ok v) v (err) (const u32 0)))
    (let err_r (div.checked (const u32 1) (const u32 0)))
    (println (match err_r (ok v) v (err) (const u32 55)))
    (let ok_r2 (add.checked (const u32 1) (const u32 2)))
    (println (match ok_r2 (ok _) (const u32 5) (err) (const u32 6)))
    (let ok_r3 (add.checked (const u32 3) (const u32 4)))
    (println (match ok_r3 (ok v) (mul v (const u32 2)) _ (const u32 0)))
    (let err_r3 (rem.checked (const u32 3) (const u32 0)))
    (println (match err_r3 (ok v) v whole
      (match whole (ok _) (const u32 1) (err) (const u32 66))))
    (let ur (make i64_result ok (field value (const i64 90))))
    (println (match ur (ok v) (cast wrap u32 v) (err e) (cast wrap u32 e)))
    (let ue (make i64_result err (field code (const i64 42))))
    (println (match ue (ok v) (cast wrap u32 v) (err e) (cast wrap u32 e)))
    (return (const u32 0))))
''', b"13\n55\n5\n14\n66\n90\n42\n", sanitized=True)

    # Nested matches in expression positions and one wildcard-only match.
    run_pair("nested_expressions", '''(anl 1
  (module smoke.pm_nested)
  (type enum maybe (variant nothing) (variant just (field value u32)))
  (fn double (params (x u32)) (ret u32) (effects)
    (return (mul x (const u32 2))))
  (fn classify (params (n i32)) (ret u32) (effects)
    (return (match n
      0 (const u32 0)
      _ (match (gt n (const i32 0))
        true (const u32 1)
        false (const u32 2)))))
  (fn main (params) (ret u32) (effects io)
    (println (add
      (match (const bool true) true (const u32 20) false (const u32 0))
      (match (const u32 5) 5 (const u32 3) _ (const u32 0))))
    (println (call double
      (match (const u32 4)
        4 (const u32 6)
        _ (const u32 0))))
    (println (match (const bool true)
      true (match (const u32 9)
        9 (const u32 45)
        _ (const u32 0))
      false (const u32 0)))
    (println (call classify (const i32 -3)))
    (println (call classify (const i32 0)))
    (println (call classify (const i32 8)))
    (let m (make maybe just (field value (const u32 12))))
    (println (match m
      (just v) (match v
        12 (const u32 120)
        _ (const u32 0))
      (nothing) (const u32 0)))
    (println (match (const u32 1) _ (const u32 77)))
    (return (const u32 0))))
''', b"23\n12\n45\n2\n0\n1\n120\n77\n", sanitized=True)

    # `(const TYPE LIT)` / `(string ...)` pattern aliases and generic types.
    run_pair("aliases_generics", '''(anl 1
  (module smoke.pm_aliases)
  (type struct Box (type-params (T)) (field value T))
  (type enum Option (type-params (T))
    (variant none)
    (variant some (field value T)))
  (fn unbox (type-params (T)) (params (b (Box T))) (ret T) (effects)
    (return (match b (Box (field value v)) v)))
  (fn opt_or (type-params (T)) (params (o (Option T)) (d T)) (ret T)
    (effects)
    (return (match o
      (some v) (do (drop d) v)
      (none) d)))
  (fn main (params) (ret u32) (effects io)
    (println (match (const bool true)
      (const bool true) (const u32 11)
      (const bool false) (const u32 12)))
    (println (match (const u32 7)
      (const u32 7) (const u32 21)
      _ (const u32 22)))
    (println (match "hi"
      (string "hi") (const u32 31)
      _ (const u32 32)))
    (let b (make (Box u32) (field value (const u32 42))))
    (println (call (inst unbox u32) b))
    (let o (make (Option string) some (field value "ok")))
    (println (str.len (call (inst opt_or string) o "no")))
    (let o2 (make (Option u32) none))
    (println (call (inst opt_or u32) o2 (const u32 9)))
    (return (const u32 0))))
''', b"11\n21\n31\n42\n2\n9\n", sanitized=True)

    # User locals that resemble hidden match temporaries must not collide.
    run_pair("hidden_name_collision", '''(anl 1
  (module smoke.pm_collision)
  (fn main (params) (ret u32) (effects io)
    (let match_tmp0 (const u32 1))
    (let match_scrut0 (const u32 2))
    (println (match (const bool true)
      true (add match_tmp0 match_scrut0)
      false (const u32 0)))
    (println (match (const u32 1)
      1 (match match_tmp0
        1 (const u32 33)
        _ (const u32 0))
      _ (const u32 0)))
    (return (const u32 0))))
''', b"3\n33\n")

    # Native exit code is main's returned match value.
    run_pair("return_code", '''(anl 1
  (module smoke.pm_ret)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1)
      1 (const u32 7)
      _ (const u32 9)))))
''', b"", ret=7)
    BOUNDARY += 1


def test_binding_types():
    global POSITIVE, BOUNDARY
    src = '''(anl 1
  (module smoke.pm_types)
  (type struct boxed (field tag u8) (field name string))
  (type enum maybe (variant none) (variant some (field payload boxed)))
  (type enum id_result
    (variant ok (field value i64))
    (variant err (field code i64)))
  (fn probe
    (params (m maybe) (r (result u16)) (ir id_result) (t bool) (n u8)
      (s string) (bx boxed))
    (ret u64) (effects)
    (let out_a (match m (some box_v) (get box_v tag) (none) (const u8 0)))
    (let out_b (match r (ok result_v) result_v (err) (const u16 0)))
    (let out_c (match ir (ok ok_v) ok_v (err err_v) err_v))
    (let out_d (match t flag_v (select flag_v (const u32 1) (const u32 0))))
    (let out_e (match n byte_v (cast wrap u32 byte_v)))
    (let out_f (match s str_v (cast wrap u32 (str.len str_v))))
    (let out_g (match bx
      (boxed (field tag bt) (field name bn))
        (add (cast wrap u32 bt) (cast wrap u32 (str.len bn)))))
    (return (cast wrap u64
      (add (cast wrap u32 out_a)
        (add (cast wrap u32 out_b)
          (add (cast wrap u32 out_c)
            (add out_d (add out_e (add out_f out_g)))))))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
'''
    path = write_source("binding_types", src)
    r = run(["check", path])
    if r.returncode != 0 or r.stderr:
        fail("binding_types: check failed", r.stderr)
    low = run(["lower", path])
    if low.returncode != 0 or low.stderr:
        fail("binding_types: lower failed", low.stderr)
    core = low.stdout.decode("utf-8", "replace")
    expected_locals = [
        ("box_v", "boxed"),
        ("result_v", "u16"),
        ("ok_v", "i64"),
        ("err_v", "i64"),
        ("flag_v", "bool"),
        ("byte_v", "u8"),
        ("str_v", "string"),
        ("bt", "u8"),
        ("bn", "string"),
    ]
    for name, typ in expected_locals:
        pattern = rf"\({re.escape(name)} {re.escape(typ)}\)"
        if not re.search(pattern, core):
            fail(f"binding_types: missing local declaration ({name} {typ})",
                 core[:2000])
    # Lowered branches must move non-Copy bindings and copy Copy bindings.
    if "(move (variant $match_scrut" not in core:
        fail("binding_types: expected move of non-Copy enum payload", core[:2000])
    if "(copy (field $match_scrut" not in core:
        fail("binding_types: expected copy of Copy struct field", core[:2000])
    POSITIVE += 1
    BOUNDARY += 1


def test_negative_cases():
    # Exhaustiveness.
    expect_reject("missing_enum_branch", '''(anl 1 (module smoke.n1)
  (type enum opt (variant none) (variant some (field value u32)))
  (fn main (params) (ret u32) (effects)
    (let o (make opt none))
    (return (match o (some v) v))))''',
        "E_TYPE_INVALID", "missing enum branch", all_commands=True)
    expect_reject("missing_result_branch", '''(anl 1 (module smoke.n2)
  (fn main (params) (ret u32) (effects)
    (return (match (add.checked (const u32 1) (const u32 2))
      (ok v) v))))''',
        "E_TYPE_INVALID", "result match must cover ok and err", all_commands=True)
    expect_reject("missing_bool_branch", '''(anl 1 (module smoke.n3)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      true (const u32 1)))))''',
        "E_TYPE_INVALID", "bool match must cover true and false")
    expect_reject("missing_int_wildcard", '''(anl 1 (module smoke.n4)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1)
      1 (const u32 1)
      2 (const u32 2)))))''',
        "E_TYPE_INVALID", "integer match requires a wildcard branch")
    expect_reject("missing_string_wildcard", '''(anl 1 (module smoke.n5)
  (fn main (params) (ret u32) (effects)
    (return (match "a"
      "a" (const u32 1)
      "b" (const u32 2)))))''',
        "E_TYPE_INVALID", "string match requires a wildcard branch")
    expect_reject("missing_struct_wildcard", '''(anl 1 (module smoke.n6)
  (type struct p (field x u32))
  (fn main (params) (ret u32) (effects)
    (let v (make p (field x (const u32 1))))
    (return (match v
      (p (field x 1)) (const u32 1)))))''',
        "E_TYPE_INVALID", "struct match requires a wildcard branch")

    # Duplicate branches.
    expect_reject("duplicate_enum_branch", '''(anl 1 (module smoke.n7)
  (type enum opt (variant none) (variant some (field value u32)))
  (fn main (params) (ret u32) (effects)
    (let o (make opt none))
    (return (match o
      (none) (const u32 1)
      (none) (const u32 2)
      (some v) v))))''',
        "E_TYPE_INVALID", "duplicate enum branch", all_commands=True)
    expect_reject("duplicate_bool_branch", '''(anl 1 (module smoke.n8)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      true (const u32 1)
      true (const u32 2)
      false (const u32 3)))))''',
        "E_TYPE_INVALID", "duplicate match branch")
    expect_reject("duplicate_int_branch_numeric", '''(anl 1 (module smoke.n9)
  (fn main (params) (ret u32) (effects)
    (return (match (const i32 1)
      1 (const u32 1)
      01 (const u32 2)
      _ (const u32 3)))))''',
        "E_TYPE_INVALID", "duplicate match branch")
    expect_reject("duplicate_string_branch", '''(anl 1 (module smoke.n10)
  (fn main (params) (ret u32) (effects)
    (return (match "a"
      "a" (const u32 1)
      "a" (const u32 2)
      _ (const u32 3)))))''',
        "E_TYPE_INVALID", "duplicate match branch")
    expect_reject("duplicate_result_branch", '''(anl 1 (module smoke.n11)
  (fn main (params) (ret u32) (effects)
    (return (match (add.checked (const u32 1) (const u32 2))
      (ok a) a
      (ok b) b
      (err) (const u32 0)))))''',
        "E_TYPE_INVALID", "duplicate match branch")

    # Unreachable branches.
    expect_reject("unreachable_after_wildcard", '''(anl 1 (module smoke.n12)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      _ (const u32 1)
      true (const u32 2)))))''',
        "E_TYPE_INVALID", "unreachable match branch", all_commands=True)
    expect_reject("unreachable_bool_complete", '''(anl 1 (module smoke.n13)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      true (const u32 1)
      false (const u32 2)
      _ (const u32 3)))))''',
        "E_TYPE_INVALID", "unreachable match branch")
    expect_reject("unreachable_enum_wildcard", '''(anl 1 (module smoke.n14)
  (type enum e (variant a) (variant b))
  (fn main (params) (ret u32) (effects)
    (let v (make e a))
    (return (match v
      (a) (const u32 1)
      (b) (const u32 2)
      _ (const u32 3)))))''',
        "E_TYPE_INVALID", "unreachable match branch")
    expect_reject("unreachable_result_catchall", '''(anl 1 (module smoke.n15)
  (fn main (params) (ret u32) (effects)
    (return (match (add.checked (const u32 1) (const u32 2))
      (ok a) a
      (err) (const u32 0)
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "unreachable match branch")
    expect_reject("unreachable_struct_irrefutable", '''(anl 1 (module smoke.n16)
  (type struct p (field x u32))
  (fn main (params) (ret u32) (effects)
    (let v (make p (field x (const u32 1))))
    (return (match v
      (p (field x a)) a
      (p (field x b)) b
      _ (const u32 0)))))''',
        "E_TYPE_INVALID", "unreachable match branch")

    # Type mismatches and malformed patterns.
    expect_reject("bool_pattern_on_int", '''(anl 1 (module smoke.n17)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1)
      true (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_MISMATCH", "bool pattern requires a bool scrutinee",
        all_commands=True)
    expect_reject("int_pattern_on_string", '''(anl 1 (module smoke.n18)
  (fn main (params) (ret u32) (effects)
    (return (match "a"
      1 (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_MISMATCH", "integer pattern requires an integer scrutinee")
    expect_reject("string_pattern_on_bool", '''(anl 1 (module smoke.n19)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      "x" (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_MISMATCH", "string pattern requires a string scrutinee")
    expect_reject("result_ok_pattern_arity", '''(anl 1 (module smoke.n20)
  (fn main (params) (ret u32) (effects)
    (return (match (add.checked (const u32 1) (const u32 2))
      (ok 5 6) (const u32 1)
      (err) (const u32 0)))))''',
        "E_TYPE_INVALID", "result ok pattern takes one subpattern")
    expect_reject("enum_nested_pattern_type_mismatch", '''(anl 1 (module smoke.n21)
  (type enum e (variant a (field x u32)) (variant b))
  (fn main (params) (ret u32) (effects)
    (let v (make e a (field x (const u32 1))))
    (return (match v
      (a (const u64 1)) (const u32 1)
      (b) (const u32 2)))))''',
        "E_TYPE_MISMATCH", "const pattern type does not match scrutinee type")
    expect_reject("struct_wrong_type", '''(anl 1 (module smoke.n22)
  (type struct a (field x u32))
  (type struct b (field x u32))
  (fn main (params) (ret u32) (effects)
    (let v (make a (field x (const u32 1))))
    (return (match v (b (field x q)) q))))''',
        "E_TYPE_MISMATCH", "struct pattern type does not match scrutinee type")
    expect_reject("struct_unknown_field", '''(anl 1 (module smoke.n23)
  (type struct p (field x u32))
  (fn main (params) (ret u32) (effects)
    (let v (make p (field x (const u32 1))))
    (return (match v (p (field y q)) q))))''',
        "E_TYPE_INVALID", "unknown struct field in pattern")
    expect_reject("struct_duplicate_field_spec", '''(anl 1 (module smoke.n24)
  (type struct p (field x u32))
  (fn main (params) (ret u32) (effects)
    (let v (make p (field x (const u32 1))))
    (return (match v (p (field x a) (field x b)) (add a b)))))''',
        "E_TYPE_INVALID", "duplicate struct field in pattern")
    expect_reject("enum_unknown_variant", '''(anl 1 (module smoke.n25)
  (type enum e (variant a) (variant b))
  (fn main (params) (ret u32) (effects)
    (let v (make e a))
    (return (match v (a) (const u32 1) (c) (const u32 2)))))''',
        "E_TYPE_INVALID", "unknown enum variant in pattern")
    expect_reject("enum_field_count", '''(anl 1 (module smoke.n26)
  (type enum e (variant a) (variant b (field x u32)))
  (fn main (params) (ret u32) (effects)
    (let v (make e a))
    (return (match v (a) (const u32 1) (b) (const u32 2)))))''',
        "E_TYPE_INVALID", "pattern binding count does not match variant fields")
    expect_reject("branch_type_mismatch", '''(anl 1 (module smoke.n27)
  (fn main (params) (ret u32) (effects)
    (return (match (const bool true)
      true (const u32 1)
      false (const u64 2)))))''',
        "E_TYPE_INVALID", "match branches have different types")
    expect_reject("const_pattern_type_mismatch", '''(anl 1 (module smoke.n28)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1)
      (const u64 1) (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_MISMATCH", "const pattern type does not match scrutinee type")
    expect_reject("int_pattern_out_of_range", '''(anl 1 (module smoke.n29)
  (fn main (params) (ret u32) (effects)
    (return (match (const u8 1)
      256 (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_INVALID", "invalid or out-of-range integer literal")
    expect_reject("negative_pattern_unsigned", '''(anl 1 (module smoke.n30)
  (fn main (params) (ret u32) (effects)
    (return (match (const u8 1)
      -1 (const u32 1)
      _ (const u32 2)))))''',
        "E_TYPE_INVALID", "invalid or out-of-range integer literal")
    expect_reject("unsupported_scrutinee", '''(anl 1 (module smoke.n31)
  (fn main (params) (ret u32) (effects)
    (let a (array u32 (const u32 1)))
    (return (match a _ (const u32 1)))))''',
        "E_TYPE_INVALID", "match requires a bool, integer, string, result, enum, or struct value")
    expect_reject("malformed_no_branches", '''(anl 1 (module smoke.n32)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1)))))''',
        "E_TYPE_INVALID", "match requires a scrutinee and PATTERN EXPR branch pairs")
    expect_reject("malformed_odd_branches", '''(anl 1 (module smoke.n33)
  (fn main (params) (ret u32) (effects)
    (return (match (const u32 1) _))))''',
        "E_TYPE_INVALID", "match requires a scrutinee and PATTERN EXPR branch pairs")

    # Binding misuse.
    expect_reject("binding_outside_branch", '''(anl 1 (module smoke.n34)
  (type struct p (field x u32) (field y u32))
  (fn main (params) (ret u32) (effects)
    (let v (make p (field x (const u32 1)) (field y (const u32 2))))
    (let out (match v (p (field x a) (field y b)) (add a b)))
    (return a)))''',
        "E_TYPE_INVALID", "unknown variable", all_commands=True)
    expect_reject("duplicate_binding", '''(anl 1 (module smoke.n35)
  (type enum pair (variant both (field a u32) (field b u32)))
  (fn main (params) (ret u32) (effects)
    (let v (make pair both
      (field a (const u32 1))
      (field b (const u32 2))))
    (return (match v (both x x) x))))''',
        "E_DUPLICATE_NAME", "duplicate pattern binding")
    expect_reject("binding_wrong_type_use", '''(anl 1 (module smoke.n36)
  (type enum opt (variant none) (variant some (field value string)))
  (fn main (params) (ret u32) (effects)
    (let o (make opt some (field value "s")))
    (return (match o
      (some v) (add v (const u32 1))
      (none) (const u32 0)))))''',
        "E_TYPE_INVALID", "arithmetic operands must have the same integer type")
    expect_reject("binding_noncopy_moved_twice", '''(anl 1 (module smoke.n37)
  (type struct s (field x u32))
  (fn take (params (x s)) (ret u32) (effects) (return (get x x)))
  (fn main (params) (ret u32) (effects)
    (let v (make s (field x (const u32 1))))
    (return (match v b (add (call take b) (call take b))))))''',
        "E_INIT_READ", "use of moved local")
    expect_reject("binding_name_reused_after_branch", '''(anl 1 (module smoke.n38)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 1))
    (let y (match x n (add n (const u32 1))))
    (let n (const u32 2))
    (return (add y n))))''',
        "E_TYPE_INVALID", "duplicate local name")

    check_sanitized_negative("san_missing_enum_branch", '''(anl 1
  (module smoke.nsan1)
  (type enum opt (variant none) (variant some (field value u32)))
  (fn main (params) (ret u32) (effects)
    (let o (make opt none))
    (return (match o (none) (const u32 0)))))''',
        "E_TYPE_INVALID")


def test_boundaries():
    global BOUNDARY, POSITIVE, NATIVE_CASES
    # Single-variant enum, empty struct pattern, result catch-all only.
    run_pair("single_variant_and_empty_struct", '''(anl 1
  (module smoke.pm_bound)
  (type enum unit_enum (variant only))
  (type struct empty (field tag u32))
  (fn main (params) (ret u32) (effects io)
    (println (match (make unit_enum only)
      (only) (const u32 1)))
    (println (match (make empty (field tag (const u32 5)))
      (empty) (const u32 2)))
    (let r (add.checked (const u32 2) (const u32 3)))
    (println (match r whole
      (match whole (ok _) (const u32 3) (err) (const u32 4))))
    (return (const u32 0))))
''', b"1\n2\n3\n")
    BOUNDARY += 2

    # Nested match three levels deep in one expression position.
    run_pair("deep_nesting", '''(anl 1
  (module smoke.pm_deep)
  (fn main (params) (ret u32) (effects io)
    (println
      (match (const u32 1)
        1 (match (const bool true)
            true (match "z"
                   "z" (const u32 111)
                   _ (const u32 0))
            false (const u32 0))
        _ (const u32 0)))
    (return (const u32 0))))
''', b"111\n")
    BOUNDARY += 1


def main():
    try:
        test_docs_sync()
        test_positive_dual_backend()
        test_binding_types()
        test_boundaries()
        test_negative_cases()
        print(f"pattern match smoke ok: {POSITIVE} positive cases "
              f"({NATIVE_CASES} native dual-backend parity), {NEGATIVE} negative checks, "
              f"{BOUNDARY} boundary checks, {SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
