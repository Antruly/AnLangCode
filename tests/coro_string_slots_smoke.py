#!/usr/bin/env python3
"""Owned coroutine string slots gate.

Covers `(coro ...)` owned `string` slots on both the reference interpreter
and the LLVM/native backend:

- string parameters, locals and return/yield values in
  `(ret (result string))` + `(yield string)` coroutines, stored across yields
  and replaced with `set`, with result ok/err and `(try ...)` paths;
- linear ownership: a string read in `let`/`set`/`yield`/`return` moves the
  local; using it again (including after a yield) is rejected with
  `E_INIT_READ` (`use of moved local`), while read-only `str.*` builtins
  borrow;
- `coro.new_typed` descriptor character `'s'`, type code 11 (`slot_type` 12),
  width 16 / align 8, deterministic offsets alongside scalar slots, and
  runtime-owned string storage with copy-in/move-out semantics;
- runtime safety: mixed-type slot access, invalid descriptor codes/lengths,
  legacy i64 access on string slots, double `coro.free`, access after free,
  replacement without double free, and cleanup on done transition / free /
  process exit;
- LLVM `%anl.coro.state`/`%anl.coro.slot` layout, runtime string calls,
  imported-module string coroutines, stable negative diagnostics, and
  interpreter/native line-by-line parity plus sanitized compiler/native
  ASan/LSan checks and docs/Makefile/CI/sync checks.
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
COROUTINES = ROOT / "docs" / "COROUTINES.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CHANGELOG = ROOT / "CHANGELOG.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-string-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-string-"))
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
PARITY = 0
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
             negative=False, extra_files=None):
    """Run interpreter, sanitized compiler and native; compare output."""
    global POSITIVE, BOUNDARY, NEGATIVE, PARITY, SANITIZED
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
    PARITY += 1
    if boundary:
        BOUNDARY += 1
    elif negative:
        NEGATIVE += 1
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


POSITIVE_SOURCE = '''(anl 1 (module smoke.corostrpos)
  (fn show (params (r (result string))) (ret unit) (effects io alloc)
    (match r
      (ok v) (do (println v))
      (err) (do (println "ERR")))
    (return (const unit)))
  (fn mk_err (params) (ret (result string)) (effects alloc)
    (return (result.err (result string))))
  (coro greet
    (params (name string))
    (ret (result string)) (yield string) (effects io alloc)
    (let saved name)
    (yield "hello")
    (set saved (str.concat saved "!"))
    (yield "tick")
    (return saved))
  (coro echo
    (params (s string))
    (ret (result string)) (yield string) (effects io alloc)
    (yield s)
    (return "after"))
  (coro multi
    (params (prefix string) (n u32) (tail string))
    (ret (result string)) (yield string) (effects io alloc)
    (let acc (str.concat prefix tail))
    (for i (const u32 0) n (do
      (yield "loop")
      (set acc (str.concat acc "!"))))
    (return acc))
  (coro tryc
    (params (s string))
    (ret (result string)) (yield string) (effects io alloc)
    (let v (try (result.ok s)))
    (yield "mid")
    (return v))
  (coro tryerr
    (params)
    (ret (result string)) (yield string) (effects io alloc)
    (let v (try (call mk_err)))
    (yield v)
    (return "never"))
  (coro directok
    (params (s string))
    (ret (result string)) (yield string) (effects io alloc)
    (let copy (str.concat s "?"))
    (yield "before")
    (return (result.ok copy)))
  (coro directerr
    (params)
    (ret (result string)) (yield string) (effects io alloc)
    (yield "never")
    (return (result.err (result string))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call greet_new "world"))
    (call show (call greet_next h))
    (call show (call greet_next h))
    (call show (call greet_next h))
    (println (call greet_done h))
    (call greet_free h)
    (let he (call echo_new "abc"))
    (call show (call echo_next he))
    (call show (call echo_next he))
    (println (call echo_done he))
    (call echo_free he)
    (let hm (call multi_new "p" (const u32 2) "t"))
    (call show (call multi_next hm))
    (call show (call multi_next hm))
    (call show (call multi_next hm))
    (println (call multi_done hm))
    (call multi_free hm)
    (let ht (call tryc_new "ok"))
    (call show (call tryc_next ht))
    (call show (call tryc_next ht))
    (println (call tryc_done ht))
    (call tryc_free ht)
    (let hte (call tryerr_new))
    (call show (call tryerr_next hte))
    (println (call tryerr_done hte))
    (call tryerr_free hte)
    (let ho (call directok_new "yes"))
    (call show (call directok_next ho))
    (call show (call directok_next ho))
    (println (call directok_done ho))
    (call directok_free ho)
    (let hd (call directerr_new))
    (call show (call directerr_next hd))
    (call show (call directerr_next hd))
    (println (call directerr_done hd))
    (call directerr_free hd)
    (return (const u32 0))))
'''


def test_positive_string_coroutines():
    expected = (
        b"hello\n"
        b"tick\n"
        b"world!\n"
        b"true\n"
        b"abc\n"
        b"after\n"
        b"true\n"
        b"loop\n"
        b"loop\n"
        b"pt!!\n"
        b"true\n"
        b"mid\n"
        b"ok\n"
        b"true\n"
        b"ERR\n"
        b"true\n"
        b"before\n"
        b"yes?\n"
        b"true\n"
        b"never\n"
        b"ERR\n"
        b"true\n"
    )
    run_pair("positive_string_coro", POSITIVE_SOURCE, expected)


BOUNDARY_SOURCE = '''(anl 1 (module smoke.corostrbound)
  (fn show (params (r (result string))) (ret unit) (effects io alloc)
    (match r
      (ok v) (do (println v))
      (err) (do (println "ERR")))
    (return (const unit)))
  (coro emptyc
    (params (s string))
    (ret (result string)) (yield string) (effects io alloc)
    (let kept s)
    (yield "zero")
    (return kept))
  (coro longc
    (params (s string) (n u32))
    (ret (result string)) (yield string) (effects io alloc)
    (let saved (str.concat s "-tail"))
    (let count (const u32 0))
    (while (lt count n) (do
      (yield "wait")
      (set count (add count (const u32 1)))))
    (return saved))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call emptyc_new ""))
    (call show (call emptyc_next h))
    (let r (call emptyc_next h))
    (match r
      (ok v) (do (println (str.len v)))
      (err) (do (println "ERR")))
    (println (call emptyc_done h))
    (call emptyc_free h)
    (let long (str.repeat "ab" (const u64 512)))
    (let hl (call longc_new long (const u32 2)))
    (call show (call longc_next hl))
    (call show (call longc_next hl))
    (let rl (call longc_next hl))
    (match rl
      (ok v) (do
        (println (str.len v))
        (println (str.slice v (const u64 0) (const u64 2))))
      (err) (do (println "ERR")))
    (println (call longc_done hl))
    (call longc_free hl)
    (return (const u32 0))))
'''


def test_boundary_string_coroutines():
    expected = (
        b"zero\n"
        b"0\n"
        b"true\n"
        b"wait\n"
        b"wait\n"
        b"1029\n"
        b"ab\n"
        b"true\n"
    )
    run_pair("boundary_string_coro", BOUNDARY_SOURCE, expected, boundary=True)


# Move-out views are kept alive by the runtime's process-lifetime atexit
# list until process exit (no per-get reclaim); repeated typed get/set grows
# that list. This locks current retention/validity and exit cleanup.
CLEANUP_BOUNDARY_SOURCE = '''(anl 1 (module smoke.corostrexit)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 1) "s"))
    (println (coro.slot_set_typed h (const u32 0) string "abc"))
    (let a (coro.slot_get_typed h (const u32 0) string))
    (println (str.len (coro.slot_get_typed h (const u32 0) string)))
    (println (coro.slot_set_typed h (const u32 0) string "defgh"))
    (let b (coro.slot_get_typed h (const u32 0) string))
    (coro.set_done h (const bool true))
    (println a)
    (println (str.len b))
    (coro.free h)
    (println a)
    (println b)
    (let h2 (coro.new_typed (const i64 0) (const u32 1) "s"))
    (let i (const u32 0))
    (let acc (const u64 0))
    (loop (do
      (if (lt i (const u32 256)) (do
        (let ok (coro.slot_set_typed h2 (const u32 0) string "xy"))
        (let v (coro.slot_get_typed h2 (const u32 0) string))
        (set acc (add acc (cast wrap u64 (str.len v))))
        (set i (add i (const u32 1))))
        (break))))
    (println acc)
    (println (str.len (coro.slot_get_typed h2 (const u32 0) string)))
    (coro.free h2)
    (println (str.len a))
    (return (const u32 0))))
'''


def test_cleanup_boundary_string_slots():
    expected = (
        b"true\n"
        b"0\n"
        b"true\n"
        b"abc\n"
        b"5\n"
        b"abc\n"
        b"defgh\n"
        b"512\n"
        b"0\n"
        b"3\n"
    )
    run_pair("cleanup_boundary_string_slots", CLEANUP_BOUNDARY_SOURCE, expected,
             boundary=True)


API_SOURCE = '''(anl 1 (module smoke.corostrapi)
  (fn dump (params (h i64) (idx u32)) (ret unit) (effects io alloc)
    (println (coro.slot_type h idx))
    (println (coro.slot_width h idx))
    (println (coro.slot_align h idx))
    (println (coro.slot_offset h idx)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 3) "lsl"))
    (call dump h (const u32 0))
    (call dump h (const u32 1))
    (call dump h (const u32 2))
    (println (coro.data_offset h))
    (println (coro.data_size h))
    (println (coro.slot_set_typed h (const u32 1) string "abc"))
    (println (coro.slot_get_typed h (const u32 1) string))
    (println (str.len (coro.slot_get_typed h (const u32 1) string)))
    (println (coro.slot_set_typed h (const u32 1) string "a"))
    (println (coro.slot_set_typed h (const u32 1) string "bb"))
    (println (coro.slot_get_typed h (const u32 1) string))
    (println (coro.slot_set_typed h (const u32 1) string ""))
    (println (str.len (coro.slot_get_typed h (const u32 1) string)))
    (println (coro.slot_get_typed h (const u32 1) i64))
    (println (coro.slot_set_typed h (const u32 1) i64 (const i64 5)))
    (println (coro.slot_set_typed h (const u32 0) string "x"))
    (println (str.len (coro.slot_get_typed h (const u32 0) string)))
    (println (coro.slot_set h (const u32 1) (const i64 1)))
    (println (coro.slot_get h (const u32 1)))
    (let h2 (coro.new_typed (const i64 0) (const u32 2) "ss"))
    (call dump h2 (const u32 0))
    (call dump h2 (const u32 1))
    (println (coro.data_offset h2))
    (println (coro.data_size h2))
    (println (coro.slot_set_typed h2 (const u32 0) string "one"))
    (println (coro.slot_set_typed h2 (const u32 1) string "two"))
    (println (coro.slot_get_typed h2 (const u32 0) string))
    (println (coro.slot_get_typed h2 (const u32 1) string))
    (println (coro.slot_set_typed h2 (const u32 0) string "replaced"))
    (println (coro.slot_get_typed h2 (const u32 0) string))
    (let bad (coro.new_typed (const i64 0) (const u32 2) "sx"))
    (println (eq bad (const i64 0)))
    (let bad2 (coro.new_typed (const i64 0) (const u32 1) "ss"))
    (println (eq bad2 (const i64 0)))
    (let bad3 (coro.new_typed (const i64 0) (const u32 2) "s"))
    (println (eq bad3 (const i64 0)))
    (println (coro.slot_width bad (const u32 0)))
    (println (coro.data_offset bad))
    (println (coro.slot_set_typed h (const u32 3) string "oob"))
    (println (str.len (coro.slot_get_typed h (const u32 3) string)))
    (println (coro.slot_set_typed h2 (const u32 1) string "keep"))
    (coro.set_done h2 (const bool false))
    (println (coro.slot_get_typed h2 (const u32 1) string))
    (println (coro.slot_set_typed h2 (const u32 1) string "gone"))
    (coro.set_done h2 (const bool true))
    (println (str.len (coro.slot_get_typed h2 (const u32 1) string)))
    (coro.free h)
    (coro.free h)
    (println (str.len (coro.slot_get_typed h (const u32 1) string)))
    (println (coro.done h))
    (coro.free h2)
    (coro.free h2)
    (return (const u32 0))))
'''


def test_api_layout_and_runtime_negative():
    expected = (
        # lsl layout: l 8/8/8@0, s 12/16/8@8, l 8/8/8@24; data_offset 72 size 32
        b"8\n8\n8\n0\n12\n16\n8\n8\n8\n8\n8\n24\n72\n32\n"
        b"true\nabc\n0\ntrue\ntrue\nbb\ntrue\n0\n0\nfalse\nfalse\n0\nfalse\n0\n"
        # ss layout: 12/16/8 @0 and @16; data_offset 64 size 32
        b"12\n16\n8\n0\n12\n16\n8\n16\n64\n32\n"
        b"true\ntrue\none\ntwo\ntrue\nreplaced\n"
        # invalid descriptors and out-of-range
        b"true\ntrue\ntrue\n0\n0\nfalse\n0\n"
        # done=false keeps value; done=true cleans up; double free safe
        b"true\nkeep\ntrue\n0\n0\ntrue\n"
    )
    run_pair("api_layout_negative", API_SOURCE, expected, negative=True)


IMPORT_LIB = '''(anl 1 (module smoke.corostrlib)
  (coro imported
    (params (x string))
    (ret (result string)) (yield string) (effects io alloc)
    (let copy (str.concat x "!"))
    (yield "phase")
    (return copy))
  (coro imported_try
    (params (x string))
    (ret (result string)) (yield string) (effects io alloc)
    (let v (try (result.ok x)))
    (yield "tryphase")
    (return v)))
'''


def test_imported_string_coro():
    main = '''(anl 1 (module smoke.corostrmain)
  (import "coro_string_lib.anl" (only imported_new imported_next imported_done imported_free imported_try_new imported_try_next imported_try_done imported_try_free))
  (fn show (params (r (result string))) (ret unit) (effects io alloc)
    (match r
      (ok v) (do (println v))
      (err) (do (println "ERR")))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call imported_new "hi"))
    (call show (call imported_next h))
    (call show (call imported_next h))
    (println (call imported_done h))
    (call imported_free h)
    (let ht (call imported_try_new "ok"))
    (call show (call imported_try_next ht))
    (call show (call imported_try_next ht))
    (println (call imported_try_done ht))
    (call imported_try_free ht)
    (return (const u32 0))))
'''
    run_pair("imported_string_coro", main,
             b"phase\nhi!\ntrue\ntryphase\nok\ntrue\n",
             extra_files={"coro_string_lib.anl": IMPORT_LIB})


IR_SOURCE = '''(anl 1 (module smoke.corostrir)
  (coro c_str
    (params (s string))
    (ret (result string)) (yield string) (effects alloc)
    (yield s)
    (return "done"))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 2) "sl"))
    (println (coro.slot_set_typed h (const u32 0) string "abc"))
    (println (coro.slot_get_typed h (const u32 0) string))
    (println (coro.slot_width h (const u32 0)))
    (coro.free h)
    (return (const u32 0))))
'''


def test_llvm_layout_and_types():
    global POSITIVE, PARITY, SANITIZED
    path = write_source("ir_string_layout", IR_SOURCE)
    out = TMP / "ir_string_layout.ll"
    r = run(["emit-llvm", path, out])
    if r.returncode != 0:
        fail("ir_string_layout: emit-llvm failed", r.stderr)
    ir = out.read_text(encoding="utf-8")
    checks = [
        "%anl.coro.state = type { i32, i32, i64, i64, i64, i64, ptr }",
        "%anl.coro.slot = type { i8, i8, i8, i8, i32 }",
        "declare ptr @anl_coro_new_typed(i64, i64, ptr, i64)",
        "declare { ptr, i64 } @anl_coro_slot_get_string(ptr, i64)",
        "declare i64 @anl_coro_slot_set_string(ptr, i64, ptr, i64)",
        "declare i64 @anl_coro_slot_width(ptr, i64)",
        "declare i64 @anl_coro_data_offset(ptr)",
        "call { ptr, i64 } @anl_coro_slot_get_string",
        "call i64 @anl_coro_slot_set_string",
        "call ptr @anl_coro_new_typed",
        "i64 @c_str_new({ ptr, i64 } %arg0)",
        "@c_str_next(i64",
    ]
    for needle in checks:
        if needle not in ir:
            fail(f"ir_string_layout: missing IR pattern {needle!r}", ir[:5000])
    expected_out = b"true\nabc\n16\n"
    ri = run(["run", path])
    if ri.returncode != 0 or ri.stdout != expected_out + b"0\n" or ri.stderr:
        fail("ir_string_layout: interpreter mismatch", ri.stdout, ri.stderr)
    exe = TMP / "ir_string_layout.bin"
    rb = run(["build", path, "-o", exe])
    if rb.returncode != 0:
        fail("ir_string_layout: native build failed", rb.stderr)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), env=NATIVE_ENV,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    no_sanitizer("ir_string_layout/native", rn.stderr)
    if rn.returncode != 0 or rn.stdout != expected_out:
        fail("ir_string_layout: native mismatch", rn.stdout, rn.stderr)
    sl = run(["emit-llvm", path, TMP / "ir_string_layout.san.ll"],
             exe=ANLANG_SAN, env=SAN_ENV)
    no_sanitizer("ir_string_layout/sanitized-emit-llvm", sl.stderr)
    if sl.returncode != 0:
        fail("ir_string_layout: sanitized emit-llvm failed", sl.stderr)
    SANITIZED += 1
    POSITIVE += 1
    PARITY += 1


def test_negative_cases():
    expect_reject("use_after_move_yield_return", '''(anl 1 (module smoke.strneg1)
  (coro bad (params (s string)) (ret (result string)) (yield string) (effects alloc)
    (yield s)
    (return s))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    expect_reject("use_after_move_let_yield_return", '''(anl 1 (module smoke.strneg2)
  (coro bad (params (s string)) (ret (result string)) (yield string) (effects alloc)
    (let a s)
    (yield "x")
    (return s))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    expect_reject("use_after_move_local_across_yield", '''(anl 1 (module smoke.strneg3)
  (coro bad (params (s string)) (ret (result string)) (yield string) (effects alloc)
    (let a s)
    (yield a)
    (return a))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    expect_reject("use_after_move_set_rhs", '''(anl 1 (module smoke.strneg4)
  (coro bad (params (s string)) (ret (result string)) (yield string) (effects alloc)
    (let a s)
    (yield "x")
    (set a (str.concat s "!"))
    (return a))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_INIT_READ", "use of moved local")

    expect_reject("yield_type_mismatch_string_mode", '''(anl 1 (module smoke.strneg5)
  (coro bad (params) (ret (result string)) (yield string) (effects alloc)
    (yield (const i64 1))
    (return "x"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro yield value must have type string")

    expect_reject("return_type_mismatch_string_mode", '''(anl 1 (module smoke.strneg6)
  (coro bad (params) (ret (result string)) (yield string) (effects alloc)
    (yield "x")
    (return (const i64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro return value must have type string")

    expect_reject("set_type_mismatch_string_mode", '''(anl 1 (module smoke.strneg7)
  (coro bad (params) (ret (result string)) (yield string) (effects alloc)
    (let a "x")
    (set a (const i64 1))
    (yield a)
    (return "y"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro set value must have type string")

    expect_reject("result_local_unsupported_string_mode", '''(anl 1 (module smoke.strneg8)
  (coro bad (params) (ret (result string)) (yield string) (effects alloc)
    (let r (result.ok "x"))
    (yield "a")
    (return "b"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("scalar_coro_string_param_rejected", '''(anl 1 (module smoke.strneg9)
  (coro bad (params (s string)) (ret i64) (yield i64) (effects alloc)
    (return (const i64 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("scalar_coro_bare_string_ret_rejected", '''(anl 1 (module smoke.strneg10)
  (coro bad (params) (ret string) (yield string) (effects alloc)
    (return "x"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("result_string_wrong_yield_rejected", '''(anl 1 (module smoke.strneg11)
  (coro bad (params) (ret (result string)) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("scalar_coro_string_local_rejected", '''(anl 1 (module smoke.strneg12)
  (coro bad (params) (ret i64) (yield i64) (effects alloc)
    (let s "hello")
    (yield (const i64 0))
    (return (const i64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")

    expect_reject("string_mode_match_string_binding_rejected", '''(anl 1 (module smoke.strneg13)
  (type struct p (field x string))
  (coro bad (params) (ret (result string)) (yield string) (effects io alloc)
    (match (make p (field x "a"))
      (p (field x s)) (do (yield "v")))
    (return "x"))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro match binding type must be a Copy scalar")

    expect_reject("typed_slot_string_value_mismatch", '''(anl 1 (module smoke.strneg14)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 1) "s"))
    (let ok (coro.slot_set_typed h (const u32 0) string (const i64 1)))
    (coro.free h)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "coro.slot_set_typed value type mismatch")

    expect_reject("typed_slot_scalar_set_with_string_value", '''(anl 1 (module smoke.strneg15)
  (fn main (params) (ret u32) (effects io alloc)
    (let h (coro.new_typed (const i64 0) (const u32 1) "l"))
    (let ok (coro.slot_set_typed h (const u32 0) i64 "x"))
    (coro.free h)
    (return (const u32 0))))
''', "E_TYPE_INVALID", "coro.slot_set_typed")


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    if not COROUTINES.is_file() or COROUTINES.stat().st_size == 0:
        fail("docs/COROUTINES.md missing or empty")
    checks = [
        ("Makefile", MAKEFILE, "coro-string-test"),
        ("Makefile", MAKEFILE, "tests/coro_string_slots_smoke.py"),
        ("Makefile", MAKEFILE, ".PHONY"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-string-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_string_slots_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-string-test"),
        ("scripts/check_sync.py", SYNC, "coro-string-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-string-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "tests/coro_string_slots_smoke.py"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "COROUTINES.md"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "string"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "'s'"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro.new_typed"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro-string-test"),
        ("docs/COROUTINES.md", COROUTINES, "coro.new_typed"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.state"),
        ("docs/COROUTINES.md", COROUTINES, "anl.coro.slot"),
        ("docs/COROUTINES.md", COROUTINES, "string"),
        ("docs/COROUTINES.md", COROUTINES, "'s'"),
        ("docs/COROUTINES.md", COROUTINES, "use of moved local"),
        ("docs/COROUTINES.md", COROUTINES, "coro-string-test"),
        ("docs/COROUTINES.md", COROUTINES, "进程级 `atexit` 链表"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "进程级 `atexit` 链表"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "进程级 `atexit` 链表"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-string-test"),
        ("CHANGELOG.md", CHANGELOG, "coro-string-test"),
        ("CHANGELOG.md", CHANGELOG, "CORO_STRING_OK"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


def main():
    try:
        test_docs_sync()
        test_positive_string_coroutines()
        test_boundary_string_coroutines()
        test_cleanup_boundary_string_slots()
        test_api_layout_and_runtime_negative()
        test_imported_string_coro()
        test_llvm_layout_and_types()
        test_negative_cases()
        print(f"CORO_STRING_OK: {POSITIVE} positive, {BOUNDARY} boundary, "
              f"{NEGATIVE} negative, {PARITY} parity, {SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
