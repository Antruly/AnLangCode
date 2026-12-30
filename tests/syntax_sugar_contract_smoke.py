#!/usr/bin/env python3
"""Syntax-sugar 1.0 contract golden, positive and negative gate.

Locks the current language contract without changing semantics:

- `.anlir` goldens for `match` (function full form), `defer` (normal
  functions) and `(coro ...)`/`yield` with `(ret (result T))` + `(try ...)`,
  checked for deterministic lowering, validator consumption and identical
  interpreter/native execution;
- positive dual-backend cases (stdout parity, ASan/LSan) for function
  `match`, `defer` LIFO/loops/ownership, eager `and`/`or`, literals, scalar
  and `(result T)` coroutines, coroutine match expression/statement subset,
  and the implemented-but-pending owned string coroutine behaviour;
- stable rejection diagnostics for unimplemented or deferred syntax and
  boundaries (`or`/`range`/guard/float match, coroutine statement match
  restrictions, `defer` in coroutine and limits, `unit`/aggregate/pointer
  coroutine signatures, `unsafe`/nested `coro`/`await`, `try` boundaries,
  `result.err` payload, generated-name collisions, non-decimal/negative
  unsigned integer literals), with check/run/emit-llvm/build/native-run
  agreement where selected and no artifacts on rejection;
- docs/Makefile/CI/check_sync/CHANGELOG/skill sync and stale-wording guards.

Exit marker: SYNTAX_SUGAR_CONTRACT_OK.
"""
import hashlib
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
CI = ROOT / ".github" / "workflows" / "ci.yml"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
SKILL_DEV = ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
CORE_TEXT = ROOT / "docs" / "CORE_TEXT.md"
CORE_IR = ROOT / "docs" / "CORE_IR.md"
COROUTINES = ROOT / "docs" / "COROUTINES.md"
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CHANGELOG = ROOT / "CHANGELOG.md"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CASES = ROOT / "tests" / "cases"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make syntax-sugar-contract-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-syntax-sugar-"))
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
BOUNDARY = 0
NEGATIVE = 0
SANITIZED = 0
GOLDEN = 0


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


def write_source(name, source, suffix=".anl"):
    path = TMP / f"{name}{suffix}"
    path.write_text(source, encoding="utf-8")
    return path


def run_pair(name, source, expected_stdout, ret=0, boundary=False,
             sanitized=True):
    global POSITIVE, BOUNDARY, SANITIZED
    path = write_source(name, source)
    ri = run(["run", path])
    interp_expected = expected_stdout + f"{ret}\n".encode()
    if ri.returncode != 0 or ri.stdout != interp_expected or ri.stderr:
        fail(f"{name}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"expected={interp_expected!r}", f"stderr={ri.stderr!r}")
    exe = TMP / f"{name}.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail(f"{name}: native build failed", f"rc={rb.returncode}",
             f"stderr={rb.stderr!r}")
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer(f"{name}/native", rn.stderr)
    if rn.returncode != ret or rn.stdout != expected_stdout:
        fail(f"{name}: native mismatch",
             f"rc={rn.returncode} (expected {ret})",
             f"stdout={rn.stdout!r}", f"expected={expected_stdout!r}",
             f"stderr={rn.stderr!r}")
    if sanitized:
        sc = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-check", sc.stderr)
        if sc.returncode != 0 or sc.stderr:
            fail(f"{name}: sanitized check failed", sc.stderr)
        sp = run(["run", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-run", sp.stderr)
        if sp.returncode != 0 or sp.stdout != interp_expected or sp.stderr:
            fail(f"{name}: sanitized interpreter mismatch",
                 f"rc={sp.returncode}", f"stdout={sp.stdout!r}",
                 f"expected={interp_expected!r}", f"stderr={sp.stderr!r}")
        sl = run(["emit-llvm", path, TMP / f"{name}.san.ll"],
                 exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-emit-llvm", sl.stderr)
        if sl.returncode != 0:
            fail(f"{name}: sanitized emit-llvm failed", sl.stderr)
        SANITIZED += 1
    if boundary:
        BOUNDARY += 1
    else:
        POSITIVE += 1


def expect_reject(name, source, code, *needles, all_commands=False,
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
        for needle in needles:
            if needle not in text:
                fail(f"{name}: expected message {needle!r} for {argv[0]}",
                     text)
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
    for needle in needles:
        if needle not in stext:
            fail(f"{name}: sanitized negative expected {needle!r}", stext)
    SANITIZED += 1
    NEGATIVE += 1


GOLDEN_FILES = {
    "syntax_sugar_match": (
        "tests/cases/syntax_sugar_match.anl",
        "tests/cases/syntax_sugar_match.anlir",
    ),
    "syntax_sugar_defer": (
        "tests/cases/syntax_sugar_defer.anl",
        "tests/cases/syntax_sugar_defer.anlir",
    ),
    "syntax_sugar_coro": (
        "tests/cases/syntax_sugar_coro.anl",
        "tests/cases/syntax_sugar_coro.anlir",
    ),
}

GOLDENS = [
    ("match", "syntax_sugar_match", b"6\n", [
        "result.make-ok", "result.make-err", "result.ok-place",
        "result.is-ok", "switch", "variant", "tag",
    ]),
    ("defer", "syntax_sugar_defer", b"4\n3\ntrue\n2\n1\n", [
        "(defer ", "(select bool", "(call note",
    ]),
    ("coro", "syntax_sugar_coro", b"1\n2\n13\n", [
        "coro.new_typed", "coro.slot_set_typed", "coro.slot_get_typed",
        "coro.set_state", "coro.set_done", "coro.free", "coro.done",
        "result.make-ok", "result.make-err", "result.is-ok",
    ]),
]


def test_goldens():
    global GOLDEN, POSITIVE, SANITIZED
    for label, base, expected, markers in GOLDENS:
        anl_rel, golden_rel = GOLDEN_FILES[base]
        anl = ROOT / anl_rel
        golden = ROOT / golden_rel
        if not anl.is_file() or not golden.is_file():
            fail(f"golden {label}: fixture missing")
        golden_bytes = golden.read_bytes()
        r1 = run(["lower", anl])
        r2 = run(["lower", anl])
        if r1.returncode != 0 or r1.stderr:
            fail(f"golden {label}: lower failed", r1.stderr)
        if r1.stdout != golden_bytes:
            fail(f"golden {label}: lower differs from golden",
                 f"expected {len(golden_bytes)} bytes, got {len(r1.stdout)}")
        if r1.stdout != r2.stdout:
            fail(f"golden {label}: lowering not deterministic")
        text = golden_bytes.decode("utf-8")
        for marker in markers:
            if marker not in text:
                fail(f"golden {label}: missing marker {marker!r}")
        for rel, expected_bytes in [("anl", expected), ("anlir", expected)]:
            src = anl if rel == "anl" else golden
            rc = run(["check", src])
            if rc.returncode != 0 or rc.stderr:
                fail(f"golden {label}/{rel}: check failed", rc.stderr)
            ri = run(["run", src])
            full = expected_bytes + b"0\n"
            if ri.returncode != 0 or ri.stdout != full or ri.stderr:
                fail(f"golden {label}/{rel}: interpreter mismatch",
                     f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
                     f"expected={full!r}", f"stderr={ri.stderr!r}")
            LL1 = TMP / f"{label}_{rel}_1.ll"
            LL2 = TMP / f"{label}_{rel}_2.ll"
            for ll in (LL1, LL2):
                rl = run(["emit-llvm", src, ll])
                if rl.returncode != 0 or rl.stderr or not ll.exists():
                    fail(f"golden {label}/{rel}: emit-llvm failed", rl.stderr)
            d1 = hashlib.sha256(LL1.read_bytes()).hexdigest()
            d2 = hashlib.sha256(LL2.read_bytes()).hexdigest()
            if d1 != d2:
                fail(f"golden {label}/{rel}: emit-llvm not deterministic")
            exe = TMP / f"{label}_{rel}.bin"
            rb = run(["build", src, "-o", exe])
            if rb.returncode != 0 or rb.stderr or not exe.exists():
                fail(f"golden {label}/{rel}: build failed", rb.stderr)
            rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=120)
            no_sanitizer(f"golden {label}/{rel}/native", rn.stderr)
            if rn.returncode != 0 or rn.stdout != expected_bytes:
                fail(f"golden {label}/{rel}: native mismatch",
                     f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
                     f"expected={expected_bytes!r}", f"stderr={rn.stderr!r}")
        sr = run(["lower", anl], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"golden {label}/sanitized-lower", sr.stderr)
        if sr.returncode != 0 or sr.stdout != golden_bytes:
            fail(f"golden {label}: sanitized lower mismatch", sr.stderr)
        sp = run(["run", anl], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"golden {label}/sanitized-run", sp.stderr)
        if sp.returncode != 0 or sp.stdout != expected + b"0\n" or sp.stderr:
            fail(f"golden {label}: sanitized run mismatch",
                 f"stdout={sp.stdout!r}", f"stderr={sp.stderr!r}")
        SANITIZED += 1
        GOLDEN += 1
        POSITIVE += 1


EAGER_SOURCE = '''(anl 1 (module smoke.sseager)
  (fn lft (params) (ret bool) (effects io)
    (println "L")
    (return (const bool true)))
  (fn rgt (params) (ret bool) (effects io)
    (println "R")
    (return (const bool false)))
  (fn main (params) (ret u32) (effects io)
    (let a (and (call lft) (call rgt)))
    (println a)
    (let b (or (call lft) (call rgt)))
    (println b)
    (let c (and (call rgt) (call lft)))
    (println c)
    (let d (or (call rgt) (call lft)))
    (println d)
    (return (const u32 0))))
'''

LITERALS_SOURCE = '''(anl 1 (module smoke.sslit)
  (fn main (params) (ret u32) (effects io)
    (println "a\\nb\\tc\\\\d\\"e\\u{41}")
    (let u8max (const u8 255))
    (let i8min (const i8 -128))
    (let i64min (const i64 -9223372036854775808))
    (let u64max (const u64 18446744073709551615))
    (println u8max)
    (println i8min)
    (println i64min)
    (println u64max)
    (return (const u32 0))))
'''

MATCH_FULL_SOURCE = '''(anl 1 (module smoke.ssmatchfull)
  (type enum inner (variant none) (variant some (field value u32)))
  (type enum outer (variant wrap (field inner inner)))
  (fn classify (params (o outer)) (ret u32) (effects)
    (return (match o
      (wrap (some 0)) (const u32 10)
      (wrap (some v)) v
      (wrap (none)) (const u32 0))))
  (fn main (params) (ret u32) (effects io)
    (println (call classify (make outer wrap (field inner (make inner some (field value (const u32 0)))))))
    (println (call classify (make outer wrap (field inner (make inner some (field value (const u32 7)))))))
    (println (call classify (make outer wrap (field inner (make inner none)))))
    (let s "abc")
    (let a (match s "abc" (const u32 1) "x" (const u32 2) _ (const u32 3)))
    (println a)
    (let b (match (const bool true) true (const u32 4) false (const u32 5)))
    (println b)
    (let n (const u32 3))
    (let c (match n 1 (const u32 6) 3 (const u32 7) _ (const u32 8)))
    (println c)
    (let r (result.err (result u32)))
    (let d (match r (ok v) v (err) (const u32 9)))
    (println d)
    (return (const u32 0))))
'''

DEFER_LOOP_SOURCE = '''(anl 1 (module smoke.ssdeferloop)
  (type struct box (field x u32))
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn main (params) (ret u32) (effects io)
    (for i (const u32 0) (const u32 3) (do
      (defer (call mark (add i (const u32 10))))
      (if (eq i (const u32 1)) (do (continue)) (do))
      (call mark i)))
    (let b (make box (field x (const u32 5))))
    (let v (get b x))
    (defer (drop b))
    (call mark v)
    (return (const u32 0))))
'''

CORO_TRY_FLOAT_SOURCE = '''(anl 1 (module smoke.sscorotry)
  (coro runner
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let v (try (add.checked n (const u32 1))))
    (yield v)
    (let w (try (add.checked v (const u32 2))))
    (yield w)
    (return (try (add.checked w (const u32 3)))))
  (coro failer
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (yield (try (add.checked n (const u32 1))))
    (let bad (try (result.err (result u32))))
    (yield bad)
    (return bad))
  (coro real
    (params (x f64))
    (ret (result f64))
    (yield f64)
    (effects io alloc)
    (yield (try (result.ok x)))
    (return (try (result.ok (fadd x (const f64 0.5))))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call runner_new (const u32 4)))
    (while (not (call runner_done h)) (do
      (let r1 (call runner_next h))
      (println (match r1 (ok rv) rv (err) (const u32 999)))))
    (call runner_free h)
    (let hf (call failer_new (const u32 7)))
    (while (not (call failer_done hf)) (do
      (let r2 (call failer_next hf))
      (println (match r2 (ok fv) fv (err) (const u32 888)))))
    (call failer_free hf)
    (let hr (call real_new (const f64 1.25)))
    (while (not (call real_done hr)) (do
      (let r3 (call real_next hr))
      (println (match r3 (ok dv) dv (err) (const f64 -1.0)))))
    (call real_free hr)
    (return (const u32 0))))
'''

CORO_STRING_SOURCE = '''(anl 1 (module smoke.sscorostr)
  (coro words
    (params (prefix string))
    (ret (result string))
    (yield string)
    (effects io alloc)
    (yield (str.concat prefix "a"))
    (yield (str.concat prefix "b"))
    (return (str.concat prefix "c")))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call words_new "p"))
    (while (not (call words_done h)) (do
      (let r (call words_next h))
      (println (match r (ok s) s (err) "e"))))
    (call words_free h)
    (return (const u32 0))))
'''

CORO_MATCH_SOURCE = '''(anl 1 (module smoke.sscoromatch)
  (type enum inner (variant none) (variant some (field value u32)))
  (type enum outer (variant wrap (field v inner)))
  (fn mk (params (n u32)) (ret outer) (effects alloc)
    (if (eq n (const u32 0))
      (do (return (make outer wrap (field v (make inner some (field value n))))))
      (do (return (make outer wrap (field v (make inner none)))))))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (let x (match (call mk n)
      (wrap (some 0)) (const u32 100)
      (wrap (some v)) (add v (const u32 1))
      (wrap (none)) (const u32 0)))
    (yield x)
    (let k (add (const u32 1) (const u32 1)))
    (match k
      1 (do (yield (const u32 11)))
      2 (do (yield (const u32 22)))
      _ (do (yield (const u32 33))))
    (match (add.checked x (const u32 1))
      (ok v) (do (yield v))
      (err) (do (yield (const u32 44))))
    (return (const u32 5)))
  (fn main (params) (ret u32) (effects io alloc)
    (for n (const u32 0) (const u32 3) (do
      (let h (call gen_new n))
      (while (not (call gen_done h)) (do (println (call gen_next h))))
      (call gen_free h)))
    (return (const u32 0))))
'''


CORO_NAME_ESCAPE_SOURCE = '''(anl 1 (module smoke.sscoroesc)
  (const coro_h u32 41)
  (coro c (params (coro_v0 u32)) (ret u32) (yield u32) (effects alloc)
    (let x (add coro_v0 coro_h))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call c_new (const u32 1)))
    (let a (call c_next h))
    (let b (call c_next h))
    (call c_free h)
    (println a)
    (println b)
    (return (const u32 0))))
'''

DEFER_CORO_BOUNDARY_SOURCE = '''(anl 1 (module smoke.ssdefcorob)
  (fn mark (params (n u32)) (ret unit) (effects io)
    (println n)
    (return))
  (fn f (params) (ret u32) (effects io)
    (defer (call mark (const u32 9)))
    (return (const u32 3)))
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (yield (add (call f) (const u32 1)))
    (return (const u32 4)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call c_new))
    (let a (call c_next h))
    (let b (call c_next h))
    (call c_free h)
    (println a)
    (println b)
    (return (const u32 0))))
'''


def test_positive_cases():
    run_pair("eager_and_or", EAGER_SOURCE,
             b"L\nR\nfalse\nL\nR\ntrue\nR\nL\nfalse\nR\nL\ntrue\n")
    run_pair("literals_escapes", LITERALS_SOURCE,
             b'a\nb\tc\\d"eA\n255\n-128\n-9223372036854775808\n'
             b'18446744073709551615\n')
    run_pair("match_full", MATCH_FULL_SOURCE,
             b"10\n7\n0\n1\n4\n7\n9\n")
    run_pair("defer_loop_ownership", DEFER_LOOP_SOURCE,
             b"0\n10\n11\n2\n12\n5\n")
    run_pair("coro_try_float", CORO_TRY_FLOAT_SOURCE,
             b"5\n7\n10\n8\n888\n1.25\n1.75\n")
    # Implemented string coroutine: current behaviour locked as boundary while
    # its 1.0 inclusion is a pending decision (COROUTINES.md section 6).
    run_pair("coro_string_pending", CORO_STRING_SOURCE, b"pa\npb\npc\n",
             boundary=True)
    run_pair("coro_match_expr_stmt", CORO_MATCH_SOURCE,
             b"100\n22\n101\n5\n0\n22\n1\n5\n0\n22\n1\n5\n")
    run_pair("coro_name_escape_ok", CORO_NAME_ESCAPE_SOURCE,
             b"42\n42\n")
    run_pair("defer_coro_boundary_ok", DEFER_CORO_BOUNDARY_SOURCE,
             b"9\n4\n4\n")


def test_negative_cases():
    expect_reject("defer_in_coro", '''(anl 1 (module smoke.negdefcoro)
  (fn main (params) (ret u32) (effects io alloc)
    (return (const u32 0)))
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (defer (println "d"))
    (yield (const u32 1))
    (return (const u32 2))))
''', "E_UNSUPPORTED", "defer is not supported inside coro",
        all_commands=True)
    expect_reject("defer_in_coro_nested", '''(anl 1 (module smoke.negdefcoron)
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (if (const bool true) (do (defer (println "d"))) (do))
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects io alloc) (return (const u32 0))))
''', "E_UNSUPPORTED", "defer is not supported inside coro",
        all_commands=True)
    expect_reject("defer_in_string_coro", '''(anl 1 (module smoke.negdefcoros)
  (coro c (params) (ret (result string)) (yield string) (effects io alloc)
    (defer (println "d"))
    (yield "a")
    (return "b"))
  (fn main (params) (ret u32) (effects io alloc) (return (const u32 0))))
''', "E_UNSUPPORTED", "defer is not supported inside coro",
        all_commands=True)

    lines = ["(anl 1 (module smoke.negdeflim)",
             "(fn mark (params (n u32)) (ret unit) (effects) (return))",
             "(fn main (params) (ret u32) (effects)"]
    for i in range(129):
        lines.append(f"(defer (call mark (const u32 {i})))")
    lines.append("(return (const u32 0))))")
    expect_reject("defer_too_many", "\n".join(lines) + "\n",
                  "E_TYPE_INVALID", "too many defer statements")

    expect_reject("defer_nonunit", '''(anl 1 (module smoke.negdefunit)
  (fn main (params) (ret u32) (effects)
    (defer (add (const u32 1) (const u32 2)))
    (return (const u32 0))))
''', "E_TYPE_INVALID", "defer expression must have unit type")
    expect_reject("defer_nested", '''(anl 1 (module smoke.negdefnest)
  (fn main (params) (ret u32) (effects)
    (defer (defer (return (const u32 1))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "nested defer is not allowed")
    expect_reject("defer_nested_return", '''(anl 1 (module smoke.negdefret)
  (fn main (params) (ret u32) (effects)
    (defer (return (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "return is not allowed inside defer")
    expect_reject("defer_effect_io", '''(anl 1 (module smoke.negdefeff)
  (fn note (params) (ret unit) (effects io)
    (println "x")
    (return))
  (fn pure (params) (ret u32) (effects)
    (defer (call note))
    (return (const u32 0))))
''', "E_EFFECT_MISMATCH",
        "operation effect is not allowed by function declaration")

    expect_reject("match_or_pattern", '''(anl 1 (module smoke.negmor)
  (fn f (params (x u32)) (ret u32) (effects)
    (return (match x
      (or (const u32 1) (const u32 2)) (const u32 1)
      _ (const u32 0)))))
''', "E_TYPE_MISMATCH", "pattern does not match scrutinee type")
    expect_reject("match_range_pattern", '''(anl 1 (module smoke.negmrange)
  (fn f (params (x u32)) (ret u32) (effects)
    (return (match x
      (range (const u32 1) (const u32 5)) (const u32 1)
      _ (const u32 0)))))
''', "E_TYPE_MISMATCH", "pattern does not match scrutinee type")
    expect_reject("match_guard", '''(anl 1 (module smoke.negmguard)
  (fn f (params (x u32)) (ret u32) (effects)
    (return (match x
      1 (if (const bool true)) (const u32 1)
      _ (const u32 0)))))
''', "E_TYPE_INVALID",
        "match requires a scrutinee and PATTERN EXPR branch pairs")
    expect_reject("match_float_scrutinee", '''(anl 1 (module smoke.negmfloat)
  (fn f (params (x f32)) (ret u32) (effects)
    (return (match x
      1.0 (const u32 1)
      _ (const u32 0)))))
''', "E_TYPE_INVALID",
        "match requires a bool, integer, string, result, enum, or struct value")
    expect_reject("match_non_exhaustive", '''(anl 1 (module smoke.negmexh)
  (fn f (params (r (result u32))) (ret u32) (effects)
    (return (match r
      (ok v) v))))
''', "E_TYPE_INVALID", "result match must cover ok and err")
    expect_reject("match_unreachable", '''(anl 1 (module smoke.negmunreach)
  (fn f (params (r (result u32))) (ret u32) (effects)
    (return (match r
      _ (const u32 0)
      (ok v) v))))
''', "E_TYPE_INVALID", "unreachable match branch")

    expect_reject("coro_stmt_nested_refutable", '''(anl 1 (module smoke.negcstmt1)
  (type enum inner (variant none) (variant some (field value u32)))
  (type enum outer (variant wrap (field v inner)))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make outer wrap (field v (make inner some (field value (const u32 5)))))
      (wrap (some v)) (do (yield v))
      (wrap (none)) (do (yield (const u32 0))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID",
        "enum pattern field must be an irrefutable binding, wildcard, or struct pattern")
    expect_reject("coro_stmt_nested_refutable_result", '''(anl 1 (module smoke.negcstmt1r)
  (type enum wrap (variant w (field r (result u32))))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make wrap w (field r (add.checked (const u32 1) (const u32 2))))
      (w (ok v)) (do (yield v))
      (w (err)) (do (yield (const u32 0))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID",
        "enum pattern field must be an irrefutable binding, wildcard, or struct pattern")
    expect_reject("coro_stmt_string_scrutinee", '''(anl 1 (module smoke.negcstmt2)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match "abc"
      "abc" (do (yield (const u32 1)))
      _ (do (yield (const u32 0))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro match currently supports bool and integer scrutinees")
    expect_reject("coro_stmt_string_binding", '''(anl 1 (module smoke.negcstmt3)
  (type struct p (field x string))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x "a"))
      (p (field x s)) (do (yield (const u32 1)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro match binding type must be a Copy scalar")

    expect_reject("yield_outside_coro", '''(anl 1 (module smoke.negyieldout)
  (fn main (params) (ret u32) (effects)
    (yield (const u32 1))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "yield is only allowed inside a (coro ...) body",
        all_commands=True)
    expect_reject("try_outside_coro", '''(anl 1 (module smoke.negtryout)
  (fn main (params) (ret u32) (effects)
    (let x (try (result.ok (const u32 1))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "try is only allowed inside a (coro ...) body",
        all_commands=True)
    expect_reject("try_statement_position", '''(anl 1 (module smoke.negtrystmt)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (try (result.ok (const u32 1)))
    (yield (const u32 2))
    (return (const u32 3)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "try requires (try EXPR) in an expression position")
    expect_reject("try_non_result", '''(anl 1 (module smoke.negtrynonres)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (const u32 7)))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "try requires a (result T) value")
    expect_reject("try_scalar_coro", '''(anl 1 (module smoke.negtryscalar)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (let x (try (add.checked (const u32 1) (const u32 2))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "try requires a coroutine returning (result T)")
    expect_reject("try_across_yield", '''(anl 1 (module smoke.negtryyield)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (yield (const u32 1))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "result propagation across yield is not supported")
    expect_reject("try_across_await", '''(anl 1 (module smoke.negtryawait)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (await (add.checked (const u32 1) (const u32 2)))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "result propagation across await is not supported")
    expect_reject("result_err_payload", '''(anl 1 (module smoke.negerrpay)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (result.err (const u32 7))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "result.err requires a (result T) type",
        all_commands=True)

    expect_reject("coro_unsafe", '''(anl 1 (module smoke.negunsafe)
  (coro c (params) (ret i64) (yield i64) (effects alloc)
    (unsafe (return (const i64 1))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported unsafe statement inside coro")
    expect_reject("coro_nested", '''(anl 1 (module smoke.negnested)
  (coro outer (params) (ret i64) (yield i64) (effects alloc)
    (coro inner (params) (ret i64) (yield i64) (effects alloc)
      (yield (const i64 1)) (return (const i64 0)))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported nested coro declaration inside coro")
    expect_reject("coro_await", '''(anl 1 (module smoke.negawait)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (let x (await (const u32 1)))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "await is not supported inside coro")
    expect_reject("await_outside_coro", '''(anl 1 (module smoke.negawaitout)
  (fn main (params) (ret u32) (effects)
    (let x (await (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "await is not supported in this version",
        all_commands=True)
    expect_reject("coro_unit_ret", '''(anl 1 (module smoke.negunit)
  (coro c (params) (ret unit) (yield unit) (effects alloc)
    (yield (const unit))
    (return (const unit)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro ret type must be a Copy scalar",
        all_commands=True)
    expect_reject("coro_ret_ptr", '''(anl 1 (module smoke.negptr)
  (coro c (params) (ret (ptr u8)) (yield (ptr u8)) (effects alloc)
    (yield (ptr.null u8))
    (return (ptr.null u8)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro ret type must be a Copy scalar")
    expect_reject("coro_yield_array", '''(anl 1 (module smoke.negarray)
  (coro c (params) (ret u32) (yield (array u32 (const u32 2))) (effects alloc)
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro yield type must be a Copy scalar")
    expect_reject("coro_param_struct", '''(anl 1 (module smoke.negparam)
  (type struct s (field x u32))
  (coro c (params (v s)) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro param type must be a Copy scalar")
    expect_reject("coro_local_struct", '''(anl 1 (module smoke.neglocal)
  (type struct s (field x u32))
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (let v (make s (field x (const u32 1))))
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")
    expect_reject("coro_ret_string_scalar", '''(anl 1 (module smoke.negretstr)
  (coro c (params) (ret string) (yield string) (effects alloc)
    (yield "a")
    (return "b"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro ret type must be a Copy scalar")
    expect_reject("coro_ret_yield_mismatch", '''(anl 1 (module smoke.negmismatch)
  (coro c (params) (ret (result u32)) (yield u64) (effects alloc)
    (yield (const u64 1))
    (return (const u64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")
    expect_reject("coro_name_collision", '''(anl 1 (module smoke.negcoll)
  (fn c_new (params) (ret i64) (effects alloc)
    (return (const i64 0)))
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects io alloc)
    (return (const u32 0))))
''', "FORMAT", "duplicate function name", all_commands=True)
    for suffix in ("_next", "_done", "_free"):
        expect_reject(f"coro_name_collision{suffix}", f'''(anl 1 (module smoke.negcoll{suffix[1:]})
  (fn c{suffix} (params) (ret i64) (effects alloc)
    (return (const i64 0)))
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects io alloc)
    (return (const u32 0))))
''', "FORMAT", "duplicate function name", all_commands=True)
    expect_reject("coro_name_collision_after", '''(anl 1 (module smoke.negcollafter)
  (coro c (params) (ret u32) (yield u32) (effects io alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn c_new (params) (ret i64) (effects alloc)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects io alloc)
    (return (const u32 0))))
''', "FORMAT", "duplicate function name", all_commands=True)
    expect_reject("coro_duplicate_decl", '''(anl 1 (module smoke.negcdupt)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1)))
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "FORMAT", "duplicate function name", all_commands=True)
    expect_reject("coro_const_name_collision", '''(anl 1 (module smoke.negcconst)
  (const c_new i64 5)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_DUPLICATE_NAME",
        "top-level const name c_new duplicates a function name")
    expect_reject("coro_duplicate_param", '''(anl 1 (module smoke.negcparticip)
  (coro c (params (x u32) (x u32)) (ret u32) (yield u32) (effects alloc)
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "duplicate variable")
    expect_reject("coro_param_const_collision", '''(anl 1 (module smoke.negcparconst)
  (const x u32 9)
  (coro c (params (x u32)) (ret u32) (yield u32) (effects alloc)
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_DUPLICATE_NAME", "local name x collides with top-level const")
    expect_reject("coro_local_const_collision", '''(anl 1 (module smoke.negclocconst)
  (const x u32 9)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (let x (const u32 3))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_DUPLICATE_NAME", "local name x collides with top-level const")
    params16 = " ".join(
        f"(coro{'%d_' % i if i else '_'}x u32)" for i in range(16))
    expect_reject("coro_internal_name_clash", f'''(anl 1 (module smoke.negcclash)
  (coro c (params {params16}) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "too many coro internal name clashes")
    consts16 = "\n".join(
        f"  (const coro{'%d_' % i if i else '_'}h u32 1)" for i in range(16))
    expect_reject("coro_internal_const_clash", f'''(anl 1 (module smoke.negccclash)
{consts16}
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "too many coro internal name clashes")
    params33 = " ".join(f"(p{i} u32)" for i in range(33))
    expect_reject("coro_limit_params", f'''(anl 1 (module smoke.negclimparam)
  (coro c (params {params33}) (ret u32) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "too many coro params")
    params32 = " ".join(f"(p{i} u32)" for i in range(32))
    lets225 = "\n".join(
        f"    (let v{i} (const u32 {i}))" for i in range(225))
    expect_reject("coro_limit_slots", f'''(anl 1 (module smoke.negclimslots)
  (coro c (params {params32}) (ret u32) (yield u32) (effects alloc)
{lets225}
    (yield (const u32 1))
    (return (const u32 2)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "too many coro slots")
    yields512 = "\n".join(
        f"    (yield (const u32 {i}))" for i in range(512))
    expect_reject("coro_limit_states", f'''(anl 1 (module smoke.negclimstates)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
{yields512}
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "too many coro states")

    expect_reject("int_hex_literal", '''(anl 1 (module smoke.neghex)
  (fn main (params) (ret u32) (effects)
    (return (const u32 0x10))))
''', "E_TYPE_INVALID", "invalid integer literal for type")
    expect_reject("int_binary_literal", '''(anl 1 (module smoke.negbin)
  (fn main (params) (ret u32) (effects)
    (return (const u32 0b101))))
''', "E_TYPE_INVALID", "invalid integer literal for type")
    expect_reject("int_underscore_literal", '''(anl 1 (module smoke.negunder)
  (fn main (params) (ret u32) (effects)
    (return (const u32 1_000))))
''', "E_TYPE_INVALID", "invalid integer literal for type")
    expect_reject("int_negative_unsigned", '''(anl 1 (module smoke.negnegu)
  (fn main (params) (ret u32) (effects)
    (return (const u32 -1))))
''', "E_TYPE_INVALID", "invalid integer literal for type")


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("sync: docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    checks = [
        ("Makefile", MAKEFILE, "syntax-sugar-contract-test"),
        ("Makefile", MAKEFILE, "tests/syntax_sugar_contract_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "make syntax-sugar-contract-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/syntax_sugar_contract_smoke.py"),
        ("CI", CI, "make syntax-sugar-contract-test"),
        ("check_sync", SYNC, "syntax-sugar-contract-test"),
        ("check_sync", SYNC, "tests/syntax_sugar_contract_smoke.py"),
        ("skill", SKILL_DEV, "syntax-sugar-contract-test"),
        ("CHANGELOG", CHANGELOG, "syntax-sugar-contract-test"),
        ("CHANGELOG", CHANGELOG, "SYNTAX_SUGAR_CONTRACT_OK"),
        ("LANGUAGE_COMPLETION", COMPLETION, "syntax-sugar-contract-test"),
        ("LANGUAGE_COMPLETION", COMPLETION,
         "tests/syntax_sugar_contract_smoke.py"),
        ("LANGUAGE_COMPLETION", COMPLETION, "COROUTINES.md"),
        ("ANL_FORMAT", ANL_FORMAT, "1.0 契约锁定"),
        ("ANL_FORMAT", ANL_FORMAT, "两操作数都会先求值"),
        ("ANL_FORMAT", ANL_FORMAT, "invalid integer literal for type"),
        ("ANL_FORMAT", ANL_FORMAT, "too many defer statements"),
        ("ANL_FORMAT", ANL_FORMAT, "or-pattern"),
        ("ANL_FORMAT", ANL_FORMAT, "**语句**为受限子集"),
        ("ANL_FORMAT", ANL_FORMAT, "syntax-sugar-contract-test"),
        ("ANL_FORMAT", ANL_FORMAT, "defer is not supported inside coro"),
        ("ANL_FORMAT", ANL_FORMAT, "too many coro internal name clashes"),
        ("ANL_FORMAT", ANL_FORMAT, "512 状态/256 槽位/32 参数"),
        ("CORE_TEXT", CORE_TEXT, "result.make-ok"),
        ("CORE_TEXT", CORE_TEXT, "result.make-err"),
        ("CORE_TEXT", CORE_TEXT, "result.ok-place"),
        ("CORE_TEXT", CORE_TEXT, "coro.new_typed"),
        ("CORE_TEXT", CORE_TEXT, "coro.slot_get_typed"),
        ("CORE_TEXT", CORE_TEXT, "coro.set_done"),
        ("CORE_TEXT", CORE_TEXT, "### 4.14"),
        ("CORE_TEXT", CORE_TEXT, "当前 `err` 无载荷"),
        ("CORE_TEXT", CORE_TEXT, "defer is not supported inside coro"),
        ("CORE_TEXT", CORE_TEXT, "CORO_MAX_STATES"),
        ("CORE_TEXT", CORE_TEXT, "进程级 `atexit` 链表"),
        ("CORE_TEXT", CORE_TEXT, "too many coro internal name clashes"),
        ("CORE_IR", CORE_IR, "无载荷 `err`"),
        ("CORE_IR", CORE_IR, "待 1.0 决策"),
        ("COROUTINES", COROUTINES, "## 6. 1.0 契约状态与待决策项"),
        ("COROUTINES", COROUTINES, "result.err"),
        ("COROUTINES", COROUTINES, "字符串协程"),
        ("COROUTINES", COROUTINES, "`defer`"),
        ("COROUTINES", COROUTINES, "match"),
        ("COROUTINES", COROUTINES, "coro.*"),
        ("COROUTINES", COROUTINES, "syntax-sugar-contract-test"),
        ("COROUTINES", COROUTINES, "defer is not supported inside coro"),
        ("COROUTINES", COROUTINES, "too many coro internal name clashes"),
        ("COROUTINES", COROUTINES, "CORO_MAX_STATES"),
        ("COROUTINES", COROUTINES, "512 状态"),
        ("COROUTINES", COROUTINES, "256 槽位"),
        ("COROUTINES", COROUTINES, "32 参数"),
        ("COROUTINES", COROUTINES, "进程级 `atexit` 链表"),
        ("COROUTINES", COROUTINES, "post-1.0"),
        ("CONCURRENCY", CONCURRENCY, "syntax-sugar-contract-test"),
        ("CONCURRENCY", CONCURRENCY, "defer is not supported inside coro"),
        ("CONCURRENCY", CONCURRENCY, "too many coro internal name clashes"),
        ("CONCURRENCY", CONCURRENCY, "512 状态/256 槽位/32 参数"),
        ("CONCURRENCY", CONCURRENCY, "CORO_MAX_STATES"),
        ("CONCURRENCY", CONCURRENCY, "COROUTINES.md"),
        ("CONCURRENCY", CONCURRENCY, "§6"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"sync: {label} missing {needle!r}")
    stale = [
        (ANL_FORMAT, "字符串字面量作为值仍不是一等类型"),
        (ANL_FORMAT, "仅能被解析/检查接受"),
        (ANL_FORMAT, "专用 `defer is not supported inside coro` 诊断待后续边界硬化"),
        (ANL_FORMAT, "当前以 `E_UNSUPPORTED [TYPE] unsupported statement inside coro` 拒绝"),
        (COROUTINES, "专用 `defer is not supported inside coro` 诊断待后续边界硬化"),
        (CORE_TEXT, "err(error)"),
        (CORE_IR, "err(error)"),
    ]
    for path, needle in stale:
        if needle in path.read_text(encoding="utf-8"):
            fail(f"stale wording still present in {path.name}: {needle!r}")


def main():
    try:
        test_docs_sync()
        test_goldens()
        test_positive_cases()
        test_negative_cases()
        print(f"SYNTAX_SUGAR_CONTRACT_OK: {GOLDEN} golden, {POSITIVE} positive, "
              f"{BOUNDARY} boundary, {NEGATIVE} negative, "
              f"{SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
