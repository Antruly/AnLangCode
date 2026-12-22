#!/usr/bin/env python3
"""Coroutine match pattern vertical slice gate.

Covers `(match ...)` statements inside `(coro ...)` state machines on both
the reference interpreter and the LLVM/native backend:

- `result` ok/err destructuring (ok binding, wildcard, err, err _) including
  checked arithmetic sources and cross-yield binding slots;
- user enum variants with scalar payload bindings, nested struct payloads,
  irrefutable struct subpatterns, wildcards and user enum ok/err variants;
- struct field patterns (named, shorthand, positional with wildcard,
  omitted fields, integer/bool/string literal tests, `(const TYPE LIT)`
  field tests, explicit `(struct TYPE ...)`, nested structs, empty pattern);
- nested match statements, nested binding/wildcard patterns, branch-local
  `let`/`set` preserved across yields, and scalar typed slot layout/descriptor
  compatibility with existing coro typed/float slots (`coro.slot_type` /
  `width` / `align` / `offset`);
- imported-module coroutine aggregate matches, generic instantiation call
  scrutinees and modules that also declare generic functions;
- stable negative diagnostics: non-exhaustive result/enum/struct matches,
  duplicate enum/result branches, duplicate struct fields, duplicate pattern
  bindings, unreachable branches, pattern/type mismatches, unknown variants
  and fields, effect mismatches, unsafe statements, unsupported non-Copy
  scalar bindings and string top-level scrutinees;
- interpreter/native line-by-line parity, native exit codes, ASan/LSan on the
  sanitized compiler and native binaries, and docs/Makefile/CI/sync checks.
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
COROUTINES = ROOT / "docs" / "COROUTINES.md"
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CHANGELOG = ROOT / "CHANGELOG.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-match-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-match-"))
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


def write_source(name, source, extra_files=None):
    for rel, text in (extra_files or {}).items():
        path = TMP / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    path = TMP / f"{name}.anl"
    path.write_text(source, encoding="utf-8")
    return path


def run_pair(name, source, expected_stdout, ret=0, boundary=False,
             extra_files=None, check_lower=None):
    """Run interpreter, sanitized compiler and native; compare output."""
    global POSITIVE, BOUNDARY, SANITIZED, NATIVE_CASES
    path = write_source(name, source, extra_files)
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

    sc = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-check", sc.stderr)
    if sc.returncode != 0 or sc.stderr:
        fail(f"{name}: sanitized check failed", sc.stderr)
    sp = run(["run", path], exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-run", sp.stderr)
    if sp.returncode != 0 or sp.stdout != interp_expected or sp.stderr:
        fail(f"{name}: sanitized interpreter mismatch",
             f"rc={sp.returncode}",
             f"stdout={sp.stdout!r}",
             f"expected={interp_expected!r}",
             f"stderr={sp.stderr!r}")
    sl = run(["emit-llvm", path, TMP / f"{name}.san.ll"],
             exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer(f"{name}/sanitized-emit-llvm", sl.stderr)
    if sl.returncode != 0:
        fail(f"{name}: sanitized emit-llvm failed", sl.stderr)
    if check_lower is not None:
        low = run(["lower", path])
        if low.returncode != 0:
            fail(f"{name}: lower failed", low.stderr)
        core = low.stdout.decode("utf-8", "replace")
        for needle in check_lower:
            if needle not in core:
                fail(f"{name}: lowered Core missing {needle!r}", core[:4000])
    SANITIZED += 1
    if boundary:
        BOUNDARY += 1
    else:
        POSITIVE += 1


def expect_reject(name, source, code, *needles, sanitized=True,
                  all_commands=False):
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
        for needle in needles:
            if needle not in text:
                fail(f"{name}: expected message {needle!r} for {argv[0]}",
                     text)
    if all_commands:
        for artifact in (TMP / f"{name}.ll", TMP / f"{name}.bin"):
            if artifact.exists():
                fail(f"{name}: rejected command produced {artifact.name}")
    if sanitized:
        sr = run(["check", path], exe=ANLANG_SAN, env=SAN_ENV)
        no_sanitizer(f"{name}/sanitized-check", sr.stderr)
        stext = (sr.stdout + sr.stderr).decode("utf-8", "replace")
        if sr.returncode == 0 or code not in stext:
            fail(f"{name}: sanitized expected {code}", stext)
        for needle in needles:
            if needle not in stext:
                fail(f"{name}: sanitized expected message {needle!r}", stext)
        SANITIZED += 1
    NEGATIVE += 1


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    checks = [
        ("Makefile", MAKEFILE, "coro-match-test"),
        ("Makefile", MAKEFILE, "tests/coro_match_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-match-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_match_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-match-test"),
        ("scripts/check_sync.py", SYNC, "coro-match-test"),
        ("scripts/check_sync.py", SYNC, "tests/coro_match_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-match-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "tests/coro_match_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "COROUTINES.md"),
        ("docs/COROUTINES.md", COROUTINES, "result/enum/struct"),
        ("docs/COROUTINES.md", COROUTINES, "coro-match-test"),
        ("docs/COROUTINES.md", COROUTINES, "coro.new_typed"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.state"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "result/enum/struct"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro-match-test"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro.new_typed"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "coro-match-test"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "result/enum/struct"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-match-test"),
        ("CHANGELOG.md", CHANGELOG, "coro-match-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


RESULT_SOURCE = '''(anl 1 (module smoke.coromresult)
  (fn make_res (params (n u32)) (ret (result u32)) (effects)
    (if (eq n (const u32 0))
      (do (return (div.checked (const u32 1) (const u32 0))))
      (do))
    (return (add.checked n (const u32 1))))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (call make_res n)
      (ok v) (do
        (yield v)
        (let extra (add v (const u32 10)))
        (set v (add v (const u32 1)))
        (yield extra)
        (yield v))
      (err _) (do
        (yield (const u32 77))
        (yield (const u32 88))))
    (match (add.checked (const u32 3) (const u32 4))
      (ok sum) (do (yield sum))
      (err) (do (yield (const u32 0))))
    (return (const u32 7)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 5)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (let h2 (call gen_new (const u32 0)))
    (while (not (call gen_done h2)) (do (println (call gen_next h2))))
    (call gen_free h2)
    (return (const u32 0))))
'''


def test_result():
    # ok: 6, 16, 7; checked ok: 7; return 7
    # err: 77, 88; checked ok: 7; return 7
    expected = b"6\n16\n7\n7\n7\n77\n88\n7\n7\n"
    run_pair("result_ok_err", RESULT_SOURCE, expected, check_lower=[
        'coro.new_typed', 'coro.slot_set_typed'])


ENUM_SOURCE = '''(anl 1 (module smoke.coromenum)
  (type struct point (field x u32) (field y u32))
  (type enum packet
    (variant empty)
    (variant small (field value u32))
    (variant full (field body point)))
  (type enum color (variant red) (variant green) (variant blue))
  (type enum pair_ok_err
    (variant ok (field value i64))
    (variant err (field code i64)))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (make packet small (field value n))
      (empty) (do (yield (const u32 0)))
      (small sv) (do
        (yield (add sv (const u32 2)))
        (yield (add sv (const u32 3))))
      (full (point (field x fx) (field y fy))) (do (yield (add fx fy))))
    (match (make packet full
        (field body (make point
          (field x (const u32 8)) (field y (const u32 9)))))
      (empty) (do (yield (const u32 0)))
      (small _) (do (yield (const u32 1)))
      (full (point (field x qx) (field y qy))) (do (yield (add qx qy))))
    (match (make packet empty)
      (empty) (do (yield (const u32 31)))
      (small _) (do (yield (const u32 32)))
      (full _) (do (yield (const u32 33))))
    (match (make color green)
      (red) (do (yield (const u32 1)))
      (green) (do (yield (const u32 2)))
      (blue) (do (yield (const u32 3))))
    (match (make pair_ok_err ok (field value (cast wrap i64 n)))
      (ok v) (do (yield (cast wrap u32 v)))
      (err e) (do (yield (cast wrap u32 e))))
    (match (make pair_ok_err err (field code (const i64 42)))
      (ok v) (do (yield (cast wrap u32 v)))
      (err e) (do (yield (cast wrap u32 e))))
    (return (const u32 99)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 5)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''


def test_enum():
    # packet small n=5: 7, 8; full: 17; empty: 31; green: 2;
    # user ok: 5; user err: 42; return 99
    expected = b"7\n8\n17\n31\n2\n5\n42\n99\n"
    run_pair("enum_variants", ENUM_SOURCE, expected)


STRUCT_SOURCE = '''(anl 1 (module smoke.coromstruct)
  (type struct point (field x u32) (field y u32) (field tag string))
  (type struct nested (field inner point) (field id u8))
  (type struct single (field value u16))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (make point (field x (const u32 3)) (field y (const u32 4))
             (field tag "hey"))
      (point (field x (const u32 3)) (field y py)) (do (yield py))
      (point px py _) (do (yield (add px py)))
      _ (do (yield (const u32 99))))
    (match (make point (field x (const u32 5)) (field y (const u32 6))
             (field tag "hey"))
      (point (field tag "hey") (field y py)) (do (yield py))
      _ (do (yield (const u32 99))))
    (match (make point (field x (const u32 1)) (field y (const u32 2))
             (field tag "z"))
      (struct (field x sx) (field y sy)) (do (yield (add sx sy))))
    (match (make point (field x (const u32 4)) (field y (const u32 5))
             (field tag "f"))
      (struct point (field x sx)) (do (yield sx)))
    (match (make nested
        (field inner (make point
          (field x (const u32 9)) (field y (const u32 10))
          (field tag "n")))
        (field id (const u8 6)))
      (nested (field inner (point (field x ix))) (field id ii)) (do
        (yield (add ix (cast wrap u32 ii)))))
    (match (make single (field value (const u16 300)))
      (single (field value v)) (do (yield (cast wrap u32 v))))
    (match (make point (field x (const u32 7)) (field y (const u32 8))
             (field tag "q"))
      (point (field x 7) (field y 8)) (do (yield (const u32 77)))
      _ (do (yield (const u32 0))))
    (match (make single (field value (const u16 5)))
      (struct (field value v)) (do (yield (add (cast wrap u32 v) n))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 4)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''


def test_struct_fields():
    # 4 (literal x=3), 6 (tag hey), 3 (explicit struct), 4 (struct point),
    # 15 (nested 9+6), 300 (single), 77 (literal x=7,y=8), 9 (5+4 param), 0
    expected = b"4\n6\n3\n4\n15\n300\n77\n9\n0\n"
    run_pair("struct_fields", STRUCT_SOURCE, expected)


NESTED_SOURCE = '''(anl 1 (module smoke.coromnested)
  (type struct inner (field a u8) (field b i16))
  (type enum outer
    (variant none)
    (variant one (field body inner))
    (variant two (field left u32) (field right u32)))
  (fn make_outer (params (n u32)) (ret outer) (effects)
    (if (eq n (const u32 0))
      (do (return (make outer none)))
      (do))
    (if (eq n (const u32 1))
      (do (return (make outer one
        (field body (make inner
          (field a (cast wrap u8 n))
          (field b (cast wrap i16 n)))))))
      (do))
    (return (make outer two
      (field left n)
      (field right (add n (const u32 5))))))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (call make_outer n)
      (none) (do (yield (const u32 500)))
      (one (inner (field a pa) (field b pb))) (do
        (let base (add (cast wrap u32 pa) (cast wrap u32 pb)))
        (yield base)
        (set base (add base (const u32 100)))
        (yield base)
        (match (add.checked base (const u32 1))
          (ok v) (do (yield v))
          (err) (do (yield (const u32 0)))))
      (two l r) (do
        (yield (add l r))
        (match (make inner
            (field a (cast wrap u8 n))
            (field b (cast wrap i16 n)))
          (inner (field a x) (field b _)) (do
            (yield (cast wrap u32 x))))))
    (return (const u32 11)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 1)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (let h2 (call gen_new (const u32 2)))
    (while (not (call gen_done h2)) (do (println (call gen_next h2))))
    (call gen_free h2)
    (return (const u32 0))))
'''


def test_nested_scopes():
    # n=1: one(inner 1,1): base=2 -> 2, 102, nested ok 103, return 11
    # n=2: two(2,7): 9; nested inner a=2 -> 2; return 11
    expected = b"2\n102\n103\n11\n9\n2\n11\n"
    run_pair("nested_scopes", NESTED_SOURCE, expected)


SLOT_SOURCE = '''(anl 1 (module smoke.coromslot)
  (type struct rec (field a u8) (field b i16) (field c f64))
  (coro gen (params (h u32)) (ret u32) (yield u32) (effects io alloc)
    (match (make rec
        (field a (cast wrap u8 h))
        (field b (cast wrap i16 h))
        (field c (cast bits f64 (const u64 4613937818241073152))))
      (rec (field a pa) (field b pb) (field c pc)) (do
        (yield (const u32 1))
        (let sum (add (cast wrap u32 pa) (cast wrap u32 pb)))
        (set sum (add sum (const u32 2)))
        (yield sum)
        (yield (cast wrap u32 (cast bits u64 pc)))))
    (return (const u32 7)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 4)))
    (println (coro.slot_type h (const u32 0)))
    (println (coro.slot_type h (const u32 1)))
    (println (coro.slot_type h (const u32 2)))
    (println (coro.slot_type h (const u32 3)))
    (println (coro.slot_width h (const u32 2)))
    (println (coro.slot_align h (const u32 3)))
    (println (coro.slot_offset h (const u32 3)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''


def test_slot_layout():
    # slot0 u32 param type 7; slot1 u8 type 2; slot2 i16 type 4; slot3 f64 type 11
    # width slot2 = 2; align slot3 = 8; offset slot3 = data layout:
    # header 48 + 4*8 descriptors = 80 data_offset; slot0 u32 align4 offset0 w4,
    # slot1 u8 align1 offset4 w1, slot2 i16 align2 offset6 w2, slot3 f64 align8 offset8.
    # yields 1, 10 (4+4+2), low32 of 3.0 bits = 0; return 7.
    expected = b"7\n2\n4\n11\n2\n8\n8\n1\n10\n0\n7\n"
    run_pair("slot_layout", SLOT_SOURCE, expected, check_lower=[
        'coro.new_typed', '"IBhdI"'])


IMPORT_LIB = '''(anl 1 (module smoke.coromlib)
  (type struct point (field x u32) (field y u16))
  (type enum opt (variant none) (variant some (field value i8)))
  (fn make_point (params (x u32)) (ret point) (effects)
    (return (make point (field x x) (field y (const u16 7)))))
  (fn make_opt (params (x i8)) (ret opt) (effects)
    (return (make opt some (field value x)))))
'''

IMPORT_MAIN = '''(anl 1 (module smoke.corommain)
  (import "lib.anl" (only point make_point make_opt))
  (type struct Box (type-params (T)) (field value T))
  (fn make_box (type-params (T)) (params (x T)) (ret (Box T)) (effects)
    (return (make (Box T) (field value x))))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (call make_point n)
      (point (field x px) (field y py)) (do
        (yield (add px (cast wrap u32 py)))))
    (match (call make_opt (cast wrap i8 n))
      (some v) (do (yield (cast wrap u32 v)))
      (none) (do (yield (const u32 0))))
    (match (call (inst make_box u32) n)
      (Box (field value bv)) (do (yield (add bv (const u32 1)))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 9)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''


def test_import_and_generic():
    # point(9,7) -> 16; opt some(9) -> 9; Box u32(9) -> 10; return 0
    expected = b"16\n9\n10\n0\n"
    run_pair("imported_and_generic", IMPORT_MAIN, expected,
             extra_files={"lib.anl": IMPORT_LIB})


BOUNDARY_SOURCE = '''(anl 1 (module smoke.corombound)
  (type enum unit_enum (variant only))
  (type struct empty (field tag u32))
  (type struct pair (field a u32) (field b u32))
  (fn id16 (type-params (T)) (params (x T)) (ret T) (effects)
    (return x))
  (coro gen (params (n u32)) (ret u32) (yield u32) (effects io alloc)
    (match (make unit_enum only)
      (only) (do (yield (const u32 1))))
    (match (make empty (field tag (const u32 5)))
      (empty) (do (yield (const u32 2))))
    (match (add.checked (const u32 2) (const u32 3))
      _ (do (yield (const u32 3))))
    (match (add.checked (const u32 2) (const u32 3))
      (ok _) (do (yield (const u32 4)))
      (err) (do (yield (const u32 0))))
    (match (make pair (field a (const u32 9)) (field b (const u32 10)))
      (struct (field a (const u32 9)) (field b (const u32 10))) (do
        (yield (const u32 5)))
      _ (do (yield (const u32 0))))
    (match (make pair (field a (const u32 1)) (field b (const u32 2)))
      (pair a b) (do (yield (add a b))))
    (match (add.checked n (const u32 1))
      (ok v) (do (yield (call (inst id16 u32) v)))
      (err) (do (yield (const u32 0))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const u32 4)))
    (while (not (call gen_done h)) (do (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''


def test_boundaries():
    # 1, 2, 3 (wildcard catch-all result), 4 (ok _), 5, 3 (1+2), 5 (n+1), 0
    expected = b"1\n2\n3\n4\n5\n3\n5\n0\n"
    run_pair("boundaries", BOUNDARY_SOURCE, expected, boundary=True,
             check_lower=['coro.new_typed'])


def test_negative_cases():
    # Exhaustiveness
    expect_reject("missing_result_err", '''(anl 1 (module smoke.cm1)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      (ok v) (do (yield v))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "result match must cover ok and err", all_commands=True)
    expect_reject("missing_enum_branch", '''(anl 1 (module smoke.cm2)
  (type enum e (variant a) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a)
      (a) (do (yield (const u32 1)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "enum match must cover every variant: missing enum branch")
    expect_reject("missing_struct_wildcard", '''(anl 1 (module smoke.cm3)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field x 1)) (do (yield (const u32 1)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "struct match requires a wildcard branch")

    # Duplicate branches / fields / bindings
    expect_reject("duplicate_result_ok", '''(anl 1 (module smoke.cm4)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      (ok a) (do (yield a))
      (ok b) (do (yield b))
      (err) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "duplicate match branch")
    expect_reject("duplicate_enum_branch", '''(anl 1 (module smoke.cm5)
  (type enum e (variant a) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a)
      (a) (do (yield (const u32 1)))
      (a) (do (yield (const u32 2)))
      (b) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "duplicate enum branch")
    expect_reject("duplicate_struct_field", '''(anl 1 (module smoke.cm6)
  (type struct p (field x u32) (field y u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)) (field y (const u32 2)))
      (p (field x a) (field x b)) (do (yield (add a b)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "duplicate struct field in pattern")
    expect_reject("duplicate_binding", '''(anl 1 (module smoke.cm7)
  (type enum e (variant a (field x u32) (field y u32)) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a (field x (const u32 1)) (field y (const u32 2)))
      (a x x) (do (yield x))
      (b) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_DUPLICATE_NAME", "duplicate pattern binding")

    # Unreachable branches
    expect_reject("unreachable_after_wildcard", '''(anl 1 (module smoke.cm8)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      _ (do (yield (const u32 1)))
      (ok v) (do (yield v))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "unreachable match branch", all_commands=True)
    expect_reject("unreachable_after_enum_complete", '''(anl 1 (module smoke.cm9)
  (type enum e (variant a) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a)
      (a) (do (yield (const u32 1)))
      (b) (do (yield (const u32 2)))
      _ (do (yield (const u32 3)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "unreachable match branch")
    expect_reject("unreachable_second_irrefutable_struct", '''(anl 1 (module smoke.cm10)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field x a)) (do (yield a))
      (p (field x b)) (do (yield b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "unreachable match branch")

    # Type and pattern mismatches
    expect_reject("bool_pattern_on_int", '''(anl 1 (module smoke.cm11)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field x true)) (do (yield (const u32 1)))
      _ (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "bool pattern requires a bool scrutinee")
    expect_reject("int_pattern_on_bool", '''(anl 1 (module smoke.cm12)
  (type struct p (field x bool))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const bool true)))
      (p (field x 1)) (do (yield (const u32 1)))
      _ (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "integer pattern requires an integer scrutinee")
    expect_reject("wrong_struct_pattern_type", '''(anl 1 (module smoke.cm13)
  (type struct a (field x u32))
  (type struct b (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make a (field x (const u32 1)))
      (b (field x q)) (do (yield q))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "struct pattern type does not match scrutinee type")
    expect_reject("result_refutable_payload", '''(anl 1 (module smoke.cm14)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      (ok 5) (do (yield (const u32 1)))
      (err) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "result ok pattern must be a binding or _")
    expect_reject("enum_refutable_payload", '''(anl 1 (module smoke.cm15)
  (type enum e (variant a (field x u32)) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a (field x (const u32 1)))
      (a 1) (do (yield (const u32 1)))
      (b) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID",
        "enum pattern field must be an irrefutable binding, wildcard, "
        "or struct pattern")
    expect_reject("const_pattern_type_mismatch", '''(anl 1 (module smoke.cm16)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field x (const u64 1))) (do (yield (const u32 1)))
      _ (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "const pattern type does not match scrutinee type")
    expect_reject("unknown_enum_variant", '''(anl 1 (module smoke.cm17)
  (type enum e (variant a) (variant b))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a)
      (a) (do (yield (const u32 1)))
      (c) (do (yield (const u32 2)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "unknown enum variant in pattern")
    expect_reject("unknown_struct_field", '''(anl 1 (module smoke.cm18)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field y q)) (do (yield q))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "unknown struct field in pattern")
    expect_reject("enum_field_count", '''(anl 1 (module smoke.cm19)
  (type enum e (variant a) (variant b (field x u32)))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make e a)
      (a) (do (yield (const u32 1)))
      (b) (do (yield (const u32 2)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "pattern binding count does not match variant fields")
    expect_reject("result_ok_count", '''(anl 1 (module smoke.cm20)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      (ok a b) (do (yield a))
      (err) (do (yield (const u32 0)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "result ok pattern takes one subpattern")
    expect_reject("result_err_binding", '''(anl 1 (module smoke.cm21)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (add.checked (const u32 1) (const u32 2))
      (ok a) (do (yield a))
      (err e) (do (yield e))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "result err pattern takes no binding")

    # Effects / unsafe / unsupported
    expect_reject("effect_mismatch_scrutinee", '''(anl 1 (module smoke.cm22)
  (type struct p (field x u32))
  (fn make_io (params) (ret p) (effects io)
    (println "io")
    (return (make p (field x (const u32 1)))))
  (coro g (params) (ret u32) (yield u32) (effects alloc)
    (match (call make_io)
      (p (field x v)) (do (yield v)))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_EFFECT_MISMATCH", "operation effect is not allowed by function declaration")
    expect_reject("unsafe_statement_in_match", '''(anl 1 (module smoke.cm23)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      (p (field x v)) (do (unsafe (yield v)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported unsafe statement inside coro")
    expect_reject("unsupported_string_binding", '''(anl 1 (module smoke.cm24)
  (type struct p (field x string))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x "a"))
      (p (field x s)) (do (yield (const u32 1)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro match binding type must be a Copy scalar")
    expect_reject("unsupported_aggregate_binding", '''(anl 1 (module smoke.cm25)
  (type struct p (field x u32))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u32 1)))
      whole (do (yield (const u32 1)))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro match binding type must be a Copy scalar")
    expect_reject("unsupported_string_scrutinee", '''(anl 1 (module smoke.cm26)
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match "abc"
      "abc" (do (yield (const u32 1)))
      _ (do (yield (const u32 0))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "bool and integer scrutinees")
    expect_reject("binding_wrong_use", '''(anl 1 (module smoke.cm27)
  (type struct p (field x u8))
  (coro g (params) (ret u32) (yield u32) (effects io alloc)
    (match (make p (field x (const u8 1)))
      (p (field x v)) (do (yield (add v (const u32 1)))))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro yield value must have type u32")


def main():
    try:
        test_docs_sync()
        test_result()
        test_enum()
        test_struct_fields()
        test_nested_scopes()
        test_import_and_generic()
        test_slot_layout()
        test_boundaries()
        test_negative_cases()
        print(f"CORO MATCH SMOKE OK: {POSITIVE} positive cases "
              f"({NATIVE_CASES} native dual-backend parity), "
              f"{BOUNDARY} boundary cases, {NEGATIVE} negative checks, "
              f"{SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
