#!/usr/bin/env python3
"""Coroutine entry-module vertical slice gate (BA-008 slice).

Covers `(coro ...)` declarations in the entry file (with no imports, so the
expansion fast path must expand them) plus the expanded coroutine statement
surface on both the reference interpreter and the LLVM/native backend:

- entry-file coro positive case with yield value passing;
- `for` loops (u32/u64 bounds, continue/break), standalone call statements,
  `match` statements (bool/integer/binding/wildcard), branch-local scoping and
  local state preserved across yields;
- negative diagnostics: yield outside coro, unsupported statements (`unsafe`,
  nested coro, `drop`), unsupported non-Copy-scalar signatures, yield/return
  value type mismatches, invalid for loop variable type, non-exhaustive match;
- forged/freed coroutine handles safely return deterministic sentinels;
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
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-entry-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-entry-"))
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


def run_pair(name, source, expected_stdout, ret=0, boundary=False):
    """Run interpreter, sanitized compiler and native; compare output."""
    global POSITIVE, BOUNDARY, SANITIZED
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
    SANITIZED += 1
    if boundary:
        BOUNDARY += 1
    else:
        POSITIVE += 1


def expect_reject(name, source, code, *needles, sanitized=True):
    global NEGATIVE, SANITIZED
    path = write_source(name, source)
    r = run(["check", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{name}: expected rejection", text)
    if code not in text:
        fail(f"{name}: expected diagnostic code {code}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{name}: expected message substring {needle!r}", text)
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


def test_positive_entry():
    entry = '''(anl 1 (module smoke.coroentry)
  (fn emit (params (x i64)) (ret unit) (effects io)
    (println x)
    (return (const unit)))
  (coro gen
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects io alloc)
    (let base (mul n (const i64 10)))
    (for i (const u32 0) (const u32 3) (do
      (let step (cast wrap i64 i))
      (if (eq i (const u32 0)) (do (continue)) (do))
      (call emit step)
      (set base (add base step))
      (yield (add base (const i64 1)))))
    (let picked (match base
      (const i64 26) (const i64 5)
      _ (const i64 6)))
    (match picked
      (const i64 5) (do
        (let local (add base (const i64 100)))
        (yield local)
        (yield (add local (const i64 1))))
      v (do
        (let local (add v (const i64 1)))
        (yield local)
        (yield (add v local))))
    (yield picked)
    (return (const i64 99)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call gen_new (const i64 2)))
    (while (not (call gen_done h)) (do
      (println (call gen_next h))))
    (call gen_free h)
    (return (const u32 0))))
'''
    run_pair("entry_positive", entry,
             b"1\n22\n2\n24\n7\n13\n6\n99\n")


def test_boundaries():
    boundary = '''(anl 1 (module smoke.corobound)
  (coro walk
    (params (n i64))
    (ret i64)
    (yield i64)
    (effects io alloc)
    (for i (const u64 0) (const u64 4) (do
      (if (eq i (const u64 2)) (do (break)) (do))
      (yield (cast wrap i64 i))))
    (let flag (gt n (const i64 0)))
    (match flag
      true (do
        (let t (const i64 -7))
        (yield t))
      false (do
        (let t (const i64 7))
        (yield t)))
    (return (const i64 99)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call walk_new (const i64 1)))
    (while (not (call walk_done h)) (do
      (println (call walk_next h))))
    (call walk_free h)
    (let forged (const i64 987654321))
    (println (call walk_done forged))
    (println (call walk_next forged))
    (call walk_free forged)
    (println (call walk_done forged))
    (let h2 (call walk_new (const i64 -1)))
    (while (not (call walk_done h2)) (do
      (println (call walk_next h2))))
    (call walk_free h2)
    (let h3 (call walk_new (const i64 1)))
    (call walk_free h3)
    (println (call walk_done h3))
    (println (call walk_next h3))
    (return (const u32 0))))
'''
    run_pair("boundary_u64_bool_forged", boundary,
             b"0\n1\n-7\n99\ntrue\n0\ntrue\n0\n1\n7\n99\ntrue\n0\n",
             boundary=True)


def test_negative_cases():
    expect_reject("yield_outside_coro", '''(anl 1 (module smoke.yieldout)
  (fn main (params) (ret u32) (effects)
    (yield (const i64 1))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "yield is only allowed inside a (coro ...) body")

    expect_reject("unsupported_unsafe_statement", '''(anl 1
  (module smoke.corounsafe)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (unsafe (return (const i64 1))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported unsafe statement inside coro")

    expect_reject("unsupported_nested_coro", '''(anl 1
  (module smoke.coronested)
  (coro outer (params) (ret i64) (yield i64) (effects alloc)
    (coro inner (params) (ret i64) (yield i64) (effects alloc)
      (yield (const i64 1)) (return (const i64 0)))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported nested coro declaration inside coro")

    expect_reject("unsupported_drop_statement", '''(anl 1
  (module smoke.corodrop)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (let x (const i64 1))
    (drop x)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported statement inside coro")

    expect_reject("non_i64_return_value", '''(anl 1
  (module smoke.cororeturn)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "i64")

    expect_reject("non_i64_yield_value", '''(anl 1
  (module smoke.coroyield)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (yield (const bool true)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "i64")

    expect_reject("unsupported_signature", '''(anl 1
  (module smoke.corosig)
  (coro g (params (s string)) (ret i64) (yield i64) (effects alloc)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "i64")

    expect_reject("for_var_i64", '''(anl 1
  (module smoke.corofor)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (for i (const i64 0) (const i64 2) (do (yield i)))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "u32 or u64")

    expect_reject("match_non_exhaustive", '''(anl 1
  (module smoke.coromatch)
  (coro g (params (n i64)) (ret i64) (yield i64) (effects alloc)
    (match n
      (const i64 1) (do (yield (const i64 1))))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "integer match requires a wildcard branch")


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    checks = [
        ("Makefile", MAKEFILE, "coro-entry-test"),
        ("Makefile", MAKEFILE, "tests/coro_entry_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-entry-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_entry_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-entry-test"),
        ("scripts/check_sync.py", SYNC, "coro-entry-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-entry-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "tests/coro_entry_smoke.py"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "(coro"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "yield"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "coro-entry-test"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-entry-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


def main():
    try:
        test_docs_sync()
        test_positive_entry()
        test_boundaries()
        test_negative_cases()
        print(f"coro entry smoke ok: {POSITIVE} positive entry cases, "
              f"{BOUNDARY} boundary cases, {NEGATIVE} negative checks, "
              f"{SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
