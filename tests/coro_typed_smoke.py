#!/usr/bin/env python3
"""BA-009 typed coroutine slice gate.

Covers `(coro ...)` scalar type expansion beyond i64 on both the reference
interpreter and the LLVM/native backend:

- all Copy scalar widths (u8/u16/u32/u64/i8/i16/i32/i64/bool) as params,
  return values, yields and typed locals, including boundary values;
- typed slot allocation (`coro.new_typed`/`coro.slot_*_typed`/layout queries)
  with deterministic width/alignment/offset layout shared by the interpreter
  runtime and the LLVM `%anl.coro.state`/`%anl.coro.slot` struct layout;
- `loop` statements (nested loops, yield/break/continue, branch-local typed
  locals across yields) and imported-module typed coroutines;
- stable negative diagnostics (nested coro, unsafe, unsupported statements,
  unsupported scalar types, ret/yield mismatch, yield/return/set mismatches,
  malformed loop, for/match diagnostics);
- interpreter/native line-by-line parity, native exit codes, ASan/LSan on the
  sanitized compiler and native binaries, LLVM IR layout/signature checks and
  docs/Makefile/CI/sync checks.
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
COROUTINES = ROOT / "docs" / "COROUTINES.md"
COMPILER = ROOT / "docs" / "COMPILER.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CHANGELOG = ROOT / "CHANGELOG.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-typed-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-typed-"))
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


def write_source(name, source, extra_files=None):
    for rel, text in (extra_files or {}).items():
        path = TMP / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    path = TMP / f"{name}.anl"
    path.write_text(source, encoding="utf-8")
    return path


def run_pair(name, source, expected_stdout, ret=0, boundary=False,
             extra_files=None):
    """Run interpreter, sanitized compiler and native; compare output."""
    global POSITIVE, BOUNDARY, SANITIZED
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
    return path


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


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    if not COROUTINES.is_file() or COROUTINES.stat().st_size == 0:
        fail("docs/COROUTINES.md missing or empty")
    checks = [
        ("Makefile", MAKEFILE, "coro-typed-test"),
        ("Makefile", MAKEFILE, "tests/coro_typed_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-typed-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_typed_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-typed-test"),
        ("scripts/check_sync.py", SYNC, "coro-typed-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-typed-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "tests/coro_typed_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "COROUTINES.md"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "(coro"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "loop"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro.new_typed"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "coro-typed-test"),
        ("docs/COROUTINES.md", COROUTINES, "coro.new_typed"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.state"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.slot"),
        ("docs/COMPILER.md", COMPILER, "COROUTINES.md"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-typed-test"),
        ("CHANGELOG.md", CHANGELOG, "coro-typed-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


ALL_SCALAR_TYPES = '''(anl 1 (module smoke.corotyped)
  (fn inc_u8 (params (x u8)) (ret u8) (effects)
    (return (add x (const u8 1))))
  (coro e_i8 (params (x i8)) (ret i8) (yield i8) (effects io alloc)
    (yield x) (return x))
  (coro e_u8 (params (x u8)) (ret u8) (yield u8) (effects io alloc)
    (yield x) (return x))
  (coro e_i16 (params (x i16)) (ret i16) (yield i16) (effects io alloc)
    (yield x) (return x))
  (coro e_u16 (params (x u16)) (ret u16) (yield u16) (effects io alloc)
    (yield x) (return x))
  (coro e_i32 (params (x i32)) (ret i32) (yield i32) (effects io alloc)
    (yield x) (return x))
  (coro e_u32 (params (x u32)) (ret u32) (yield u32) (effects io alloc)
    (yield x) (return x))
  (coro e_i64 (params (x i64)) (ret i64) (yield i64) (effects io alloc)
    (yield x) (return x))
  (coro e_u64 (params (x u64)) (ret u64) (yield u64) (effects io alloc)
    (yield x) (return x))
  (coro e_bool (params (x bool)) (ret bool) (yield bool) (effects io alloc)
    (yield x)
    (if x (do (return (const bool false))) (do (return (const bool true)))))
  (coro mixed
    (params (a i8) (b u8) (c i16) (d u16) (e i32) (f u32) (g i64) (h u64) (flag bool))
    (ret i64) (yield i64) (effects io alloc)
    (let s1 (cast wrap i64 a))
    (let s2 (cast wrap i64 b))
    (let s3 (cast wrap i64 c))
    (let s4 (cast wrap i64 d))
    (let s5 (cast wrap i64 e))
    (let s6 (cast wrap i64 f))
    (let s7 (add g (cast wrap i64 h)))
    (let acc (add (add (add s1 s2) (add s3 s4)) (add (add s5 s6) s7)))
    (if flag (do (yield acc)) (do (yield (sub acc (const i64 1)))))
    (return acc))
  (coro locals (params (x u8)) (ret u8) (yield u8) (effects io alloc)
    (let flag (gt x (const u8 10)))
    (let picked (match x
      (const u8 1) (const u8 11)
      _ (const u8 22)))
    (let carried (const i16 300))
    (if flag (do (yield (add picked (const u8 1)))) (do (yield picked)))
    (set carried (add carried (const i16 7)))
    (yield (cast wrap u8 carried))
    (return (call inc_u8 picked)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call e_i8_new (const i8 -128)))
    (println (call e_i8_next h1)) (println (call e_i8_next h1))
    (println (call e_i8_done h1)) (call e_i8_free h1)
    (let h2 (call e_u8_new (const u8 255)))
    (println (call e_u8_next h2)) (println (call e_u8_next h2))
    (println (call e_u8_done h2)) (call e_u8_free h2)
    (let h3 (call e_i16_new (const i16 -32768)))
    (println (call e_i16_next h3)) (println (call e_i16_next h3))
    (println (call e_i16_done h3)) (call e_i16_free h3)
    (let h4 (call e_u16_new (const u16 65535)))
    (println (call e_u16_next h4)) (println (call e_u16_next h4))
    (println (call e_u16_done h4)) (call e_u16_free h4)
    (let h5 (call e_i32_new (const i32 -2147483648)))
    (println (call e_i32_next h5)) (println (call e_i32_next h5))
    (println (call e_i32_done h5)) (call e_i32_free h5)
    (let h6 (call e_u32_new (const u32 4294967295)))
    (println (call e_u32_next h6)) (println (call e_u32_next h6))
    (println (call e_u32_done h6)) (call e_u32_free h6)
    (let h7 (call e_i64_new (const i64 -9223372036854775808)))
    (println (call e_i64_next h7)) (println (call e_i64_next h7))
    (println (call e_i64_done h7)) (call e_i64_free h7)
    (let h8 (call e_u64_new (const u64 18446744073709551615)))
    (println (call e_u64_next h8)) (println (call e_u64_next h8))
    (println (call e_u64_done h8)) (call e_u64_free h8)
    (let h9 (call e_bool_new (const bool true)))
    (println (call e_bool_next h9)) (println (call e_bool_next h9))
    (println (call e_bool_done h9)) (call e_bool_free h9)
    (let hm (call mixed_new
      (const i8 -2) (const u8 5) (const i16 -7) (const u16 9)
      (const i32 -11) (const u32 13) (const i64 17) (const u64 19)
      (const bool true)))
    (println (call mixed_next hm))
    (println (call mixed_next hm))
    (println (call mixed_done hm))
    (call mixed_free hm)
    (let hl (call locals_new (const u8 1)))
    (while (not (call locals_done hl)) (do
      (println (call locals_next hl))))
    (call locals_free hl)
    (return (const u32 0))))
'''


def test_all_scalar_types():
    expected = (
        b"-128\n-128\ntrue\n"
        b"255\n255\ntrue\n"
        b"-32768\n-32768\ntrue\n"
        b"65535\n65535\ntrue\n"
        b"-2147483648\n-2147483648\ntrue\n"
        b"4294967295\n4294967295\ntrue\n"
        b"-9223372036854775808\n-9223372036854775808\ntrue\n"
        b"18446744073709551615\n18446744073709551615\ntrue\n"
        b"true\nfalse\ntrue\n"
        b"43\n43\ntrue\n"
        b"11\n51\n12\n"
    )
    run_pair("all_scalar_types", ALL_SCALAR_TYPES, expected, boundary=True)


LOOP_SOURCE = '''(anl 1 (module smoke.coroloop)
  (coro counter (params (n u8)) (ret u8) (yield u8) (effects io alloc)
    (let i (const u8 0))
    (loop (do
      (if (ge i n) (do (break)) (do))
      (set i (add i (const u8 1)))
      (if (eq i (const u8 2)) (do (continue)) (do))
      (yield i)))
    (return i))
  (coro nested (params (n u8)) (ret u8) (yield u8) (effects io alloc)
    (let outer (const u8 0))
    (let last (const u8 0))
    (loop (do
      (if (ge outer n) (do (break)) (do))
      (set outer (add outer (const u8 1)))
      (let inner (const u8 0))
      (loop (do
        (if (ge inner (const u8 2)) (do (break)) (do))
        (set inner (add inner (const u8 1)))
        (set last (add outer inner))
        (yield last)))
      (if (eq outer n) (do (break)) (do))))
    (return last))
  (coro fory (params) (ret u32) (yield u32) (effects io alloc)
    (for i (const u32 0) (const u32 4) (do
      (if (eq i (const u32 1)) (do (continue)) (do))
      (yield i)))
    (return (const u32 9)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h1 (call counter_new (const u8 5)))
    (while (not (call counter_done h1)) (do (println (call counter_next h1))))
    (call counter_free h1)
    (let h2 (call nested_new (const u8 3)))
    (while (not (call nested_done h2)) (do (println (call nested_next h2))))
    (call nested_free h2)
    (let h3 (call fory_new))
    (while (not (call fory_done h3)) (do (println (call fory_next h3))))
    (call fory_free h3)
    (return (const u32 0))))
'''


def test_loop_and_scope():
    run_pair("loop_and_scope", LOOP_SOURCE,
             b"1\n3\n4\n5\n5\n"
             b"2\n3\n3\n4\n4\n5\n5\n"
             b"0\n2\n3\n9\n",
             boundary=True)


def test_imported_typed_coro():
    lib = '''(anl 1 (module smoke.corolibtyped)
  (coro imported
    (params (x i16) (y u16))
    (ret i32) (yield i32)
    (effects io alloc)
    (let carry (cast wrap i16 y))
    (let z (add (cast wrap i32 x) (cast wrap i32 carry)))
    (yield z)
    (set carry (add carry (const i16 1)))
    (yield (cast wrap i32 (add x carry)))
    (return (const i32 9))))
'''
    main = '''(anl 1 (module smoke.coromaintyped)
  (import "coro_lib_typed.anl" (only imported_new imported_next imported_done imported_free))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call imported_new (const i16 -4) (const u16 10)))
    (println (call imported_next h))
    (println (call imported_next h))
    (println (call imported_next h))
    (println (call imported_done h))
    (call imported_free h)
    (return (const u32 0))))
'''
    run_pair("imported_typed_coro", main,
             b"6\n7\n9\ntrue\n",
             extra_files={"coro_lib_typed.anl": lib})


LAYOUT_SOURCE = '''(anl 1 (module smoke.corolayout)
  (fn dump_slot (params (h i64) (idx u32)) (ret unit) (effects io alloc)
    (println (coro.slot_type h idx))
    (println (coro.slot_width h idx))
    (println (coro.slot_align h idx))
    (println (coro.slot_offset h idx)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 6) "cBlHbI"))
    (call dump_slot h (const u32 0))
    (call dump_slot h (const u32 1))
    (call dump_slot h (const u32 2))
    (call dump_slot h (const u32 3))
    (call dump_slot h (const u32 4))
    (call dump_slot h (const u32 5))
    (println (coro.data_offset h))
    (println (coro.data_size h))
    (println (coro.slot_set_typed h (const u32 0) i8 (const i8 -5)))
    (println (coro.slot_get_typed h (const u32 0) i8))
    (println (coro.slot_get h (const u32 0)))
    (println (coro.slot_set h (const u32 0) (const i64 7)))
    (println (coro.slot_get_typed h (const u32 0) i8))
    (println (coro.slot_set_typed h (const u32 1) u8 (const u8 255)))
    (println (coro.slot_get_typed h (const u32 1) u8))
    (println (coro.slot_set_typed h (const u32 2) i64 (const i64 9223372036854775807)))
    (println (coro.slot_get_typed h (const u32 2) i64))
    (println (coro.slot_set_typed h (const u32 3) u16 (const u16 65535)))
    (println (coro.slot_get_typed h (const u32 3) u16))
    (println (coro.slot_set_typed h (const u32 4) bool (const bool true)))
    (println (coro.slot_get_typed h (const u32 4) bool))
    (println (coro.slot_get h (const u32 4)))
    (println (coro.slot_set_typed h (const u32 4) bool (const bool false)))
    (println (coro.slot_get_typed h (const u32 4) bool))
    (println (coro.slot_set_typed h (const u32 5) u32 (const u32 4294967295)))
    (println (coro.slot_get_typed h (const u32 5) u32))
    (println (coro.slot_set_typed h (const u32 0) u16 (const u16 1)))
    (println (coro.slot_get_typed h (const u32 0) u8))
    (println (coro.slot_type h (const u32 6)))
    (println (coro.slot_width h (const u32 6)))
    (println (coro.slot_align h (const u32 6)))
    (println (eq (coro.slot_offset h (const u32 6)) (const u64 18446744073709551615)))
    (let bad (coro.new_typed (const i64 0) (const u32 2) "zz"))
    (println (eq bad (const i64 0)))
    (println (coro.data_offset bad))
    (println (coro.data_size bad))
    (println (coro.slot_width bad (const u32 0)))
    (let lh (coro.new (const i64 0) (const u32 3)))
    (println (coro.data_offset lh))
    (println (coro.data_size lh))
    (call dump_slot lh (const u32 0))
    (call dump_slot lh (const u32 1))
    (call dump_slot lh (const u32 2))
    (println (coro.slot_set lh (const u32 0) (const i64 42)))
    (println (coro.slot_get lh (const u32 0)))
    (println (coro.slot_get_typed lh (const u32 0) i64))
    (println (coro.slot_set_typed lh (const u32 0) i64 (const i64 43)))
    (println (coro.slot_get lh (const u32 0)))
    (println (coro.slot_set_typed lh (const u32 0) u32 (const u32 1)))
    (coro.free h)
    (coro.free lh)
    (coro.free h)
    (println (coro.slot_width h (const u32 0)))
    (println (coro.data_offset h))
    (println (coro.slot_type (const i64 12345) (const u32 0)))
    (println (coro.data_size (const i64 12345)))
    (return (const u32 0))))
'''


def test_typed_slot_layout_and_api():
    expected = (
        # c i8: type 1, width 1, align 1, offset 0
        b"1\n1\n1\n0\n"
        # B u8: type 2, width 1, align 1, offset 1
        b"2\n1\n1\n1\n"
        # l i64: type 8, width 8, align 8, offset 8
        b"8\n8\n8\n8\n"
        # H u16: type 5, width 2, align 2, offset 16
        b"5\n2\n2\n16\n"
        # b bool: type 3, width 1, align 1, offset 18
        b"3\n1\n1\n18\n"
        # I u32: type 7, width 4, align 4, offset 20
        b"7\n4\n4\n20\n"
        # data offset 96, data size 24
        b"96\n24\n"
        b"true\n-5\n-5\ntrue\n7\n"
        b"true\n255\n"
        b"true\n9223372036854775807\n"
        b"true\n65535\n"
        b"true\ntrue\n1\ntrue\nfalse\n"
        b"true\n4294967295\n"
        b"false\n0\n"
        b"0\n0\n0\ntrue\n"
        b"true\n0\n0\n0\n"
        # legacy all-i64 handle: data offset 72, size 24; type 8 width 8 align 8 offs 0/8/16
        b"72\n24\n"
        b"8\n8\n8\n0\n"
        b"8\n8\n8\n8\n"
        b"8\n8\n8\n16\n"
        b"true\n42\n42\ntrue\n43\nfalse\n"
        b"0\n0\n0\n0\n"
    )
    run_pair("typed_slot_layout", LAYOUT_SOURCE, expected, boundary=True)


IR_SOURCE = '''(anl 1 (module smoke.coroir)
  (coro c_i8 (params (x i8)) (ret i8) (yield i8) (effects alloc)
    (yield x) (return x))
  (coro c_u8 (params (x u8)) (ret u8) (yield u8) (effects alloc)
    (yield x) (return x))
  (coro c_i16 (params (x i16)) (ret i16) (yield i16) (effects alloc)
    (yield x) (return x))
  (coro c_u16 (params (x u16)) (ret u16) (yield u16) (effects alloc)
    (yield x) (return x))
  (coro c_i32 (params (x i32)) (ret i32) (yield i32) (effects alloc)
    (yield x) (return x))
  (coro c_u32 (params (x u32)) (ret u32) (yield u32) (effects alloc)
    (yield x) (return x))
  (coro c_i64 (params (x i64)) (ret i64) (yield i64) (effects alloc)
    (yield x) (return x))
  (coro c_u64 (params (x u64)) (ret u64) (yield u64) (effects alloc)
    (yield x) (return x))
  (coro c_bool (params (x bool)) (ret bool) (yield bool) (effects alloc)
    (yield x) (return x))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 2) "cL"))
    (let ok (coro.slot_set_typed h (const u32 0) i8 (const i8 -1)))
    (let v (coro.slot_get_typed h (const u32 0) i8))
    (println ok)
    (println v)
    (coro.free h)
    (return (const u32 0))))
'''


def test_llvm_layout_and_types():
    global POSITIVE, SANITIZED
    path = write_source("ir_layout", IR_SOURCE)
    out = TMP / "ir_layout.ll"
    r = run(["emit-llvm", path, out])
    if r.returncode != 0:
        fail("ir_layout: emit-llvm failed", r.stderr)
    ir = out.read_text(encoding="utf-8")
    checks = [
        "%anl.coro.state = type { i32, i32, i64, i64, i64, i64, ptr }",
        "%anl.coro.slot = type { i8, i8, i8, i8, i32 }",
        "declare ptr @anl_coro_new_typed(i64, i64, ptr, i64)",
        "declare i64 @anl_coro_slot_get_typed(ptr, i64, i64)",
        "declare i64 @anl_coro_slot_set_typed(ptr, i64, i64, i64)",
        "declare i64 @anl_coro_slot_width(ptr, i64)",
        "declare i64 @anl_coro_data_offset(ptr)",
        "i8 @c_i8_next(i64 %arg0)",
        "i8 @c_u8_next(i64 %arg0)",
        "i16 @c_i16_next(i64 %arg0)",
        "i16 @c_u16_next(i64 %arg0)",
        "i32 @c_i32_next(i64 %arg0)",
        "i32 @c_u32_next(i64 %arg0)",
        "i64 @c_i64_next(i64 %arg0)",
        "i64 @c_u64_next(i64 %arg0)",
        "i1 @c_bool_next(i64 %arg0)",
        "i64 @c_i8_new(i8 %arg0)",
        "i64 @c_i16_new(i16 %arg0)",
        "i64 @c_i32_new(i32 %arg0)",
        "i64 @c_i64_new(i64 %arg0)",
        "i64 @c_bool_new(i1 %arg0)",
        "trunc i64",
        "zext i8",
        "call i64 @anl_coro_slot_get_typed",
        "call i64 @anl_coro_slot_set_typed",
    ]
    for needle in checks:
        if needle not in ir:
            fail(f"ir_layout: missing IR pattern {needle!r}", ir[:4000])
    # Native compile/execute and interpreter parity for the same source.
    ri = run(["run", path])
    if ri.returncode != 0 or ri.stdout != b"true\n-1\n0\n" or ri.stderr:
        fail("ir_layout: interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "ir_layout.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0:
        fail("ir_layout: native build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer("ir_layout/native", rn.stderr)
    if rn.returncode != 0 or rn.stdout != b"true\n-1\n":
        fail("ir_layout: native mismatch", rn.stdout, rn.stderr)
    sl = run(["emit-llvm", path, TMP / "ir_layout.san.ll"],
             exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer("ir_layout/sanitized-emit-llvm", sl.stderr)
    if sl.returncode != 0:
        fail("ir_layout: sanitized emit-llvm failed", sl.stderr)
    SANITIZED += 1
    POSITIVE += 1


def test_negative_cases():
    expect_reject("yield_outside_coro", '''(anl 1 (module smoke.typedyieldout)
  (fn main (params) (ret u32) (effects)
    (yield (const i8 1))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "yield is only allowed inside a (coro ...) body")

    expect_reject("nested_coro", '''(anl 1 (module smoke.typednested)
  (coro outer (params) (ret i8) (yield i8) (effects alloc)
    (coro inner (params) (ret i8) (yield i8) (effects alloc)
      (yield (const i8 1)) (return (const i8 0)))
    (return (const i8 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported nested coro declaration inside coro")

    expect_reject("unsafe_statement", '''(anl 1 (module smoke.typedunsafe)
  (coro g (params) (ret i8) (yield i8) (effects alloc)
    (unsafe (return (const i8 1))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported unsafe statement inside coro")

    expect_reject("unsupported_drop_statement", '''(anl 1 (module smoke.typeddrop)
  (coro g (params) (ret i8) (yield i8) (effects alloc)
    (let x (const i8 1))
    (drop x)
    (return (const i8 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported statement inside coro")

    expect_reject("unsupported_param_type", '''(anl 1 (module smoke.typedparam)
  (coro g (params (s string)) (ret i64) (yield i64) (effects alloc)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar", "i64")

    expect_reject("unsupported_ret_float", '''(anl 1 (module smoke.typedfloat)
  (coro g (params) (ret f32) (yield f32) (effects alloc)
    (return (const f32 1.0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("unsupported_local_string", '''(anl 1 (module smoke.typedlocal)
  (coro g (params) (ret i8) (yield i8) (effects alloc)
    (let s "hello")
    (yield (const i8 0))
    (return (const i8 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("ret_yield_mismatch", '''(anl 1 (module smoke.typedmatch)
  (coro g (params) (ret u32) (yield u8) (effects alloc)
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")

    expect_reject("yield_value_mismatch", '''(anl 1 (module smoke.typedyield)
  (coro g (params) (ret u8) (yield u8) (effects alloc)
    (yield (const bool true))
    (return (const u8 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro yield value must have type u8")

    expect_reject("return_value_mismatch", '''(anl 1 (module smoke.typedreturn)
  (coro g (params) (ret bool) (yield bool) (effects alloc)
    (yield (const bool true))
    (return (const u8 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro return value must have type bool")

    expect_reject("set_value_mismatch", '''(anl 1 (module smoke.typedset)
  (coro g (params) (ret u8) (yield u8) (effects alloc)
    (let x (const u8 1))
    (set x (const u16 2))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro set value must have type u8")

    expect_reject("malformed_loop", '''(anl 1 (module smoke.typedloopbad)
  (coro g (params) (ret i8) (yield i8) (effects alloc)
    (loop)
    (return (const i8 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "loop must be (loop (do ...))")

    expect_reject("for_var_i64", '''(anl 1 (module smoke.typedfor)
  (coro g (params) (ret i64) (yield i64) (effects alloc)
    (for i (const i64 0) (const i64 2) (do (yield i)))
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "u32 or u64")

    expect_reject("match_non_exhaustive", '''(anl 1 (module smoke.typedmatch2)
  (coro g (params (n u8)) (ret u8) (yield u8) (effects alloc)
    (match n
      (const u8 1) (do (yield (const u8 2))))
    (return (const u8 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "integer match requires a wildcard branch")


def main():
    try:
        test_docs_sync()
        test_all_scalar_types()
        test_loop_and_scope()
        test_imported_typed_coro()
        test_typed_slot_layout_and_api()
        test_llvm_layout_and_types()
        test_negative_cases()
        print(f"CORO TYPED SMOKE OK: {POSITIVE} positive, {BOUNDARY} boundary, "
              f"{NEGATIVE} negative, {SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
