#!/usr/bin/env python3
"""Coroutine Result / `(try ...)` error-propagation vertical slice gate.

Covers result-returning stackless coroutines `(ret (result T))` with
`(yield T)` and `(try EXPR)` error propagation on both the reference
interpreter and the LLVM/native backend:

- `(try EXPR)` evaluates a built-in `(result T)` value; `ok` binds the payload
  and continues, `err` marks the coroutine done and returns an `err` result
  without disturbing the coroutine handle or scheduler task bookkeeping;
- success/error paths across yields, nested expressions, call arguments,
  loops, `set`, `yield (try ...)`, `return (try ...)`, result payloads of
  integer/bool/float scalar widths, `(result.ok ...)`/`(result.err ...)`
  constructors and imported-module coroutines;
- coexistence with coroutine match patterns (`coro_match_plan`/aggregate
  match states) in result-returning coroutines, including ok/err matches and
  branch bindings across yields;
- scheduler integration through `std.sched`: an error-terminated coroutine
  completes its task cleanly while sibling tasks still run and release;
- stable negative diagnostics: `try` outside `coro`, non-result `try`
  operand, malformed `try`, scalar-returning coroutine with `try`,
  propagation across `await`/`yield`, bare `await`, expression `yield`,
  nested `coro`, statement-position `try`, unsupported result payload/yield
  mismatch and invalid result constructor types;
- interpreter/native line-by-line parity, ASan/LSan sanitized compiler and
  native binaries, existing coroutine gates (`make coro-sched-test`,
  `make coro-entry-test`, `make coro-typed-test`) and docs/Makefile/CI/sync
  checks.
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
STD = ROOT / "anlang" / "lib" / "std"
MAKEFILE = ROOT / "Makefile"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
COROUTINES = ROOT / "docs" / "COROUTINES.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
CHANGELOG = ROOT / "CHANGELOG.md"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make coro-try-result-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-coro-try-result-"))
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
             extra_files=None, sanitized_compiler=True):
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

    if sanitized_compiler:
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


def test_positive_basic():
    src = '''(anl 1 (module smoke.trybasic)
  (fn bump (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1))))
  (fn add2 (params (a u32) (b u32)) (ret u32) (effects)
    (return (add a b)))
  (coro work
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let a (try (add.checked (call bump n) (const u32 0))))
    (yield (try (add.checked a (const u32 1))))
    (let b (try (add.checked (call add2 a (try (result.ok (const u32 4))))
                             (const u32 1))))
    (yield b)
    (return (try (add.checked b (const u32 2)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call work_new (const u32 4)))
    (while (not (call work_done h)) (do
      (let r (call work_next h))
      (println (match r (ok v) v (err) (const u32 999)))))
    (call work_free h)
    (return (const u32 0))))
'''
    run_pair("positive_basic", src, b"6\n10\n12\n")


def test_positive_match_coexistence():
    src = '''(anl 1 (module smoke.trymatch)
  (coro work
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let v (try (add.checked n (const u32 1))))
    (match (add.checked v (const u32 2))
      (ok x) (do (yield x) (yield (add x (const u32 1))))
      (err) (do (yield (const u32 0))))
    (match v
      (const u32 0) (do (yield (const u32 99)))
      _ (do (yield v)))
    (match (add.checked v (const u32 5))
      (ok done) (do (return (result.ok done)))
      (err) (do (return (result.err (result u32))))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call work_new (const u32 3)))
    (while (not (call work_done h)) (do
      (let r (call work_next h))
      (println (match r (ok v) v (err) (const u32 999)))))
    (call work_free h)
    (let h2 (call work_new (const u32 4294967295)))
    (let r2 (call work_next h2))
    (println (match r2 (ok v) v (err) (const u32 777)))
    (println (call work_done h2))
    (call work_free h2)
    (return (const u32 0))))
'''
    # n=3: v=4; checked 6 yield 6, yield 7, v yield 4, ok 9 returns; n=MAX -> err 777
    run_pair("positive_match_coexistence", src,
             b"6\n7\n4\n9\n777\ntrue\n")


def test_positive_error_termination():
    src = '''(anl 1 (module smoke.tryerr)
  (coro work
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let a (try (add.checked n (const u32 1))))
    (yield a)
    (let b (try (result.err (result u32))))
    (yield b)
    (return b))
  (coro ok
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (yield (try (result.ok n)))
    (return (try (add.checked n (const u32 5)))))
  (coro direct
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (if (eq n (const u32 0))
      (do (return (result.err (result u32))))
      (do
        (yield n)
        (return (result.ok (add n (const u32 1)))))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call work_new (const u32 9)))
    (let r1 (call work_next h))
    (println (match r1 (ok v) v (err) (const u32 999)))
    (println (call work_done h))
    (let r2 (call work_next h))
    (println (match r2 (ok v) v (err) (const u32 777)))
    (println (call work_done h))
    (println (call work_done h))
    (call work_free h)
    (println (call work_done h))
    (let h2 (call ok_new (const u32 8)))
    (let r3 (call ok_next h2))
    (println (match r3 (ok v) v (err) (const u32 555)))
    (println (call ok_done h2))
    (let r4 (call ok_next h2))
    (println (match r4 (ok v) v (err) (const u32 444)))
    (println (call ok_done h2))
    (call ok_free h2)
    (let hd (call direct_new (const u32 0)))
    (let rd (call direct_next hd))
    (println (match rd (ok v) v (err) (const u32 44)))
    (println (call direct_done hd))
    (call direct_free hd)
    (let hd2 (call direct_new (const u32 3)))
    (let rd2 (call direct_next hd2))
    (println (match rd2 (ok v) v (err) (const u32 45)))
    (let rd3 (call direct_next hd2))
    (println (match rd3 (ok v) v (err) (const u32 46)))
    (println (call direct_done hd2))
    (call direct_free hd2)
    (return (const u32 0))))
'''
    run_pair("positive_error_termination", src,
             b"10\nfalse\n777\ntrue\ntrue\ntrue\n8\nfalse\n13\ntrue\n44\ntrue\n3\n4\ntrue\n")


def test_positive_scalar_payloads():
    src = '''(anl 1 (module smoke.trytypes)
  (coro flag
    (params (b bool))
    (ret (result bool))
    (yield bool)
    (effects io alloc)
    (let v (try (result.ok b)))
    (yield v)
    (let e (try (result.err (result bool))))
    (yield e)
    (return v))
  (coro real
    (params (x f64))
    (ret (result f64))
    (yield f64)
    (effects io alloc)
    (let v (try (result.ok x)))
    (yield v)
    (return (try (result.ok (fadd x (const f64 0.5))))))
  (coro tiny
    (params (x u8))
    (ret (result u8))
    (yield u8)
    (effects io alloc)
    (let v (try (add.checked x (const u8 1))))
    (yield v)
    (return v))
  (fn main (params) (ret u32) (effects io alloc)
    (let hb (call flag_new (const bool true)))
    (while (not (call flag_done hb)) (do
      (let rb (call flag_next hb))
      (println (match rb
        (ok x) (do (println x) (const bool true))
        (err) (const bool false)))))
    (call flag_free hb)
    (let ht (call tiny_new (const u8 255)))
    (while (not (call tiny_done ht)) (do
      (let rt (call tiny_next ht))
      (println (match rt (ok v) v (err) (const u8 99)))))
    (call tiny_free ht)
    (let hf (call real_new (const f64 1.25)))
    (while (not (call real_done hf)) (do
      (let rf (call real_next hf))
      (println (match rf (ok v) v (err) (const f64 -1.0)))))
    (call real_free hf)
    (return (const u32 0))))
'''
    run_pair("positive_scalar_payloads", src,
             b"true\ntrue\nfalse\n99\n1.25\n1.75\n")


def test_positive_import():
    lib = '''(anl 1 (module smoke.trylib)
  (fn half (params (x u32)) (ret (result u32)) (effects)
    (if (eq x (const u32 0))
      (do (return (result.err (result u32))))
      (do (return (result.ok x)))))
  (coro worker
    (params (x u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let v (try (call half x)))
    (yield v)
    (let w (try (call half (const u32 0))))
    (return w)))
'''
    main = '''(anl 1 (module smoke.trylibmain)
  (import "trylib.anl" (only worker_new worker_next worker_done worker_free))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call worker_new (const u32 3)))
    (while (not (call worker_done h)) (do
      (let r (call worker_next h))
      (println (match r (ok v) v (err) (const u32 88)))))
    (call worker_free h)
    (let h2 (call worker_new (const u32 0)))
    (let r2 (call worker_next h2))
    (println (match r2 (ok v) v (err) (const u32 66)))
    (println (call worker_done h2))
    (call worker_free h2)
    (return (const u32 0))))
'''
    run_pair("positive_import", main, b"3\n88\n66\ntrue\n",
             extra_files={"trylib.anl": lib})


def test_positive_scheduler():
    sched = str(STD / "sched.anl")
    io = str(STD / "io.anl")
    src = f'''(anl 1 (module smoke.trysched)
  (import "{sched}"
    (only (new sch_new) (free sch_free) add task_coro task_result task_state
          complete release run_until_idle active_count
          (state_done s_done)))
  (import "{io}" (only println_i64 println_bool))
  (coro job
    (params (code i64))
    (ret (result i64))
    (yield i64)
    (effects io alloc)
    (if (eq code (const i64 0))
      (do
        (let bad (try (add.checked (const i64 9223372036854775807)
                                  (const i64 1))))
        (yield bad))
      (do))
    (yield code)
    (return (add code (const i64 10))))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (if (eq c (const i64 0)) (do (return (const unit))) (do))
    (let r (call job_next c))
    (let v (match r
      (ok x) (do (call println_i64 x) x)
      (err) (do (call println_i64 (const i64 -1)) (const i64 -1))))
    (if (call job_done c)
      (do (let ok (call complete s task v)) (drop ok))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (let c1 (call job_new (const i64 0)))
    (let c2 (call job_new (const i64 5)))
    (let t1 (call add s c1))
    (let t2 (call add s c2))
    (let steps (call run_until_idle s (fnref step)))
    (call println_i64 steps)
    (call println_i64 (call task_result s t1))
    (call println_i64 (call task_result s t2))
    (call println_bool (eq (call task_state s t1) (call s_done)))
    (call println_bool (eq (call task_state s t2) (call s_done)))
    (call println_bool (eq (cast wrap i64 (call active_count s)) (const i64 0)))
    (call println_bool (call release s t1))
    (call println_bool (call release s t2))
    (call println_bool (call sch_free s))
    (return (const u32 0))))
'''
    # std.sched pulls the deep vendored anio/std import chain; native ASan/LSan
    # still covers this case while the sanitized-compiler stack budget does not.
    run_pair("positive_scheduler", src,
             b"-1\n5\n15\n3\n-1\n15\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n",
             sanitized_compiler=False)


def test_boundaries():
    boundary = '''(anl 1 (module smoke.trybound)
  (coro walk
    (params (n u32))
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let i (const u32 0))
    (let acc (const u32 0))
    (while (lt i n) (do
      (let next (try (add.checked acc (const u32 3))))
      (set acc next)
      (yield acc)
      (set i (try (add.checked i (const u32 1))))))
    (if (eq n (const u32 2))
      (do
        (let fail (try (add.checked (const u32 4294967295)
                                    (const u32 1))))
        (yield fail))
      (do))
    (return acc))
  (coro nested
    (params)
    (ret (result u32))
    (yield u32)
    (effects io alloc)
    (let a (try (add.checked
                 (try (add.checked (const u32 1) (const u32 2)))
                 (const u32 3))))
    (yield a)
    (let b (try (result.ok (const u32 10))))
    (set b (try (add.checked b (const u32 5))))
    (if (eq (try (result.ok (const bool true))) (const bool false))
      (do (return (result.err (result u32))))
      (do))
    (return (try (add.checked b (const u32 7)))))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call walk_new (const u32 2)))
    (while (not (call walk_done h)) (do
      (let r (call walk_next h))
      (println (match r (ok v) v (err) (const u32 999)))))
    (call walk_free h)
    (let h2 (call walk_new (const u32 0)))
    (let r2 (call walk_next h2))
    (println (match r2 (ok v) v (err) (const u32 111)))
    (println (call walk_done h2))
    (call walk_free h2)
    (let hn (call nested_new))
    (while (not (call nested_done hn)) (do
      (let rn (call nested_next hn))
      (println (match rn (ok v) v (err) (const u32 222)))))
    (call nested_free hn)
    (let forged (const i64 424242))
    (println (call nested_done forged))
    (println (match (call nested_next forged) (ok v) v (err) (const u32 333)))
    (call nested_free forged)
    (return (const u32 0))))
'''
    run_pair("boundary_paths", boundary,
             b"3\n6\n999\n0\ntrue\n6\n22\ntrue\n0\n", boundary=True)


def test_negative_cases():
    expect_reject("try_outside_coro", '''(anl 1 (module smoke.negout)
  (fn main (params) (ret u32) (effects)
    (let x (try (add.checked (const u32 1) (const u32 2))))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "try is only allowed inside a (coro ...) body")

    expect_reject("try_in_non_coro_with_coro", '''(anl 1 (module smoke.negoutfn)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (result.ok (const u32 1))))
    (yield x)
    (return x))
  (fn helper (params) (ret u32) (effects)
    (let y (try (result.ok (const u32 2))))
    (return y))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "try is only allowed inside a (coro ...) body")

    expect_reject("try_non_result_value", '''(anl 1 (module smoke.negnonres)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (const u32 7)))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "try requires a (result T) value")

    expect_reject("try_malformed_arity", '''(anl 1 (module smoke.negmalformed)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "try requires one expression")

    expect_reject("try_scalar_coro", '''(anl 1 (module smoke.negscalar)
  (coro c (params) (ret u32) (yield u32) (effects alloc)
    (let x (try (add.checked (const u32 1) (const u32 2))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "try requires a coroutine returning (result T)")

    expect_reject("try_across_await", '''(anl 1 (module smoke.negawait)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (await (add.checked (const u32 1) (const u32 2)))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "result propagation across await is not supported")

    expect_reject("await_inside_coro", '''(anl 1 (module smoke.negawait2)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (await (add.checked (const u32 1) (const u32 2))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "await is not supported inside coro")

    expect_reject("await_outside_coro", '''(anl 1 (module smoke.negawait3)
  (fn main (params) (ret u32) (effects)
    (let x (await (const u32 1)))
    (return (const u32 0))))
''', "E_UNSUPPORTED", "await is not supported in this version")

    expect_reject("nested_coro", '''(anl 1 (module smoke.negnested)
  (coro outer (params) (ret (result u32)) (yield u32) (effects alloc)
    (coro inner (params) (ret (result u32)) (yield u32) (effects alloc)
      (yield (const u32 1))
      (return (const u32 0)))
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported nested coro declaration inside coro")

    expect_reject("nested_coro_in_try", '''(anl 1 (module smoke.negnested2)
  (coro outer (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (coro inner (params) (ret (result u32)) (yield u32)
                 (effects alloc)
                 (yield (const u32 1))
                 (return (const u32 0)))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "unsupported nested coro declaration inside coro")

    expect_reject("result_ret_non_scalar_payload", '''(anl 1 (module smoke.negpayload)
  (coro c (params) (ret (result string)) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "Copy scalar")

    expect_reject("result_ret_yield_mismatch", '''(anl 1 (module smoke.negmismatch)
  (coro c (params) (ret (result u32)) (yield u64) (effects alloc)
    (yield (const u64 1))
    (return (const u64 1)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "coro ret and yield types must match")

    expect_reject("result_err_bad_type", '''(anl 1 (module smoke.negerrtype)
  (fn bad (params) (ret u32) (effects)
    (let r (result.err u32))
    (return (const u32 0)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "result.err requires a (result T) type")

    expect_reject("try_across_yield", '''(anl 1 (module smoke.negacrossyield)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (yield (const u32 1))))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "result propagation across yield is not supported")

    expect_reject("yield_expr_in_coro", '''(anl 1 (module smoke.negyieldexpr)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (yield (const u32 1)))
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "yield is not supported as an expression inside coro")

    expect_reject("try_unsupported_payload", '''(anl 1 (module smoke.negtrypayload)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let x (try (result.ok "abc")))
    (yield x)
    (return x))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "try requires a (result T) value")

    expect_reject("result_err_bad_type_in_coro", '''(anl 1 (module smoke.negerrintry)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (yield (const u32 1))
    (return (result.err u32)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_MISMATCH", "result.err requires a (result T) type")

    expect_reject("try_statement_position", '''(anl 1 (module smoke.negtrystmt)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (try (result.ok (const u32 1)))
    (yield (const u32 2))
    (return (const u32 3)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_TYPE_INVALID", "try requires (try EXPR) in an expression position")

    expect_reject("result_local_not_scalar", '''(anl 1 (module smoke.negrlocal)
  (coro c (params) (ret (result u32)) (yield u32) (effects alloc)
    (let r (result.ok (const u32 1)))
    (yield (const u32 2))
    (return (const u32 3)))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''', "E_UNSUPPORTED", "coro local type must be a Copy scalar")


def test_docs_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    checks = [
        ("Makefile", MAKEFILE, "coro-try-result-test"),
        ("Makefile", MAKEFILE, "tests/coro_try_result_smoke.py"),
        ("docs/AI_TOOLING.md", AI_DOC, "coro-try-result-test"),
        ("docs/AI_TOOLING.md", AI_DOC, "tests/coro_try_result_smoke.py"),
        (".github/workflows/ci.yml", CI, "make coro-try-result-test"),
        ("scripts/check_sync.py", SYNC, "coro-try-result-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION, "coro-try-result-test"),
        ("docs/LANGUAGE_COMPLETION.md", COMPLETION,
         "tests/coro_try_result_smoke.py"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "coro-try-result-test"),
        ("docs/CONCURRENCY.md", CONCURRENCY, "(try"),
        ("docs/COROUTINES.md", COROUTINES, "(try"),
        ("docs/COROUTINES.md", COROUTINES, "result.ok"),
        ("docs/COROUTINES.md", COROUTINES, "coro-try-result-test"),
        ("docs/COROUTINES.md", COROUTINES, "tests/coro_try_result_smoke.py"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "(try"),
        ("docs/ANL_FORMAT.md", ANL_FORMAT, "coro-try-result-test"),
        ("CHANGELOG.md", CHANGELOG, "coro-try-result-test"),
        ("CHANGELOG.md", CHANGELOG, "CORO_TRY_RESULT_OK"),
        ("docs/STDLIB.md", STDLIB_DOC, "coro-try-result-test"),
        ("docs/STDLIB.md", STDLIB_DOC, "(try"),
        ("anlang/docs/STDLIB.md", SUBMODULE_STDLIB_DOC, "coro-try-result-test"),
    ]
    for label, path, needle in checks:
        if needle not in path.read_text(encoding="utf-8"):
            fail(f"docs sync: {label} missing {needle!r}")


def test_existing_coro_gates():
    if os.environ.get("CORO_TRY_SKIP_REGRESSION") == "1":
        return
    r = subprocess.run(
        ["make", "coro-sched-test", "coro-entry-test", "coro-typed-test",
         "coro-float-test", "coro-match-test"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=3600)
    if r.returncode != 0:
        fail("existing coroutine gates regressed", r.stdout, r.stderr)


def main():
    try:
        test_docs_sync()
        test_positive_basic()
        test_positive_match_coexistence()
        test_positive_error_termination()
        test_positive_scalar_payloads()
        test_positive_import()
        test_positive_scheduler()
        test_boundaries()
        test_negative_cases()
        test_existing_coro_gates()
        print(f"CORO_TRY_RESULT_OK: {POSITIVE} positive, {BOUNDARY} boundary, "
              f"{NEGATIVE} negative, {SANITIZED} sanitized checks")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
