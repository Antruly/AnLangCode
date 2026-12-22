#!/usr/bin/env python3
"""std.async cross-thread wake/stop vertical-slice gate.

Covers:
- positive cross-thread wakeup: a worker thread signals an explicit wake handle
  while the loop thread blocks in wait; both epoll and io_uring (when the
  kernel permits) wake within a bounded deadline;
- boundary behavior: bounded poll timeout, pre-signaled wake drained once,
  idempotent double stop, wake after stop, immediate return once stopped,
  wake handle close, loop close releasing bound wake handles, forged/zero
  handles and closed loops returning stable false/0/-1 with errno=EBADF;
- foreign-thread handles: loop handles remain thread-local (and interpreter
  logical-thread scoped), so a spawned worker cannot wait on or bind a wake
  handle to the main thread's loop while its own loop works normally;
- anio provider unchanged: the new wake/stop wrappers fail explicitly with
  errno=ENOSYS while existing loop/wait/close behavior stays intact;
- negative diagnostics: missing task effect, builtin arity/type shapes,
  non-unit expression statement, unknown name and invalid wrapper arguments,
  plus Core IR (`.anlir`) check-layer diagnostics;
- interpreter/native line-by-line parity, sanitized interpreter
  (build-san/anlangc), native ASan/LSan and sanitized ASan/UBSan/LSan IR
  builds, IoC builtin lowering details and docs/Makefile/CI/sync checks.

Prints `ASYNC_WAKEUP_OK` on success.
"""
import os
import resource
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
STD = ROOT / "lib" / "std"
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SYNC = ROOT / "scripts" / "check_sync.py"
STDLIB_DOC = ROOT / "docs" / "STDLIB.md"
SUBMODULE_STDLIB_DOC = ROOT / "anlang" / "docs" / "STDLIB.md"
CONCURRENCY = ROOT / "docs" / "CONCURRENCY.md"
ANL_FORMAT = ROOT / "docs" / "ANL_FORMAT.md"
COMPLETION = ROOT / "docs" / "LANGUAGE_COMPLETION.md"
AI_DOC = ROOT / "docs" / "AI_TOOLING.md"
CHANGELOG = ROOT / "docs" / ".." / "CHANGELOG.md"

if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

TMP = Path(tempfile.mkdtemp(prefix="anl-async-wakeup-"))
LIBASAN = next((p for p in [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
] if Path(p).exists()), None)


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
    for key in ("ANLANG_TARGET", "ANLANG_ASYNC_BACKEND", "ANLANG_NET_BACKEND",
                "ANLANG_BACKENDS_FILE", "ANLANG_CLANG",
                "ANLANG_RUNTIME_ARCHIVE", "LD_PRELOAD", "ASAN_OPTIONS",
                "UBSAN_OPTIONS"):
        env.pop(key, None)
    inc = str(ROOT / "lib")
    old = env.get("ANLANG_INCLUDE_PATH", "")
    env["ANLANG_INCLUDE_PATH"] = f"{inc}:{old}" if old else inc
    if extra:
        env.update(extra)
    return env


def san_env(extra=None):
    env = clean_env(extra)
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=1:abort_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    return env


def asan_env(extra=None):
    env = clean_env(extra)
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def run(args, exe=ANLANG, env=None, timeout=180):
    return subprocess.run([str(a) for a in ([exe] + list(args))],
                          cwd=str(ROOT),
                          env=env if env is not None else clean_env(),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


def raise_stack_limit():
    # The sanitized compiler's import expansion uses more stack than the
    # default 8 MiB ASan stack; mirror the documented larger-stack fixture
    # runs instead of skipping sanitized interpreter coverage.
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
        want = 64 * 1024 * 1024
        if hard != resource.RLIM_INFINITY:
            want = min(want, hard)
        if soft == resource.RLIM_INFINITY or soft < want:
            resource.setrlimit(resource.RLIMIT_STACK, (want, hard))
    except (ValueError, OSError):
        pass


def run_san(args, exe=ANLANG_SAN, env_extra=None, timeout=180):
    return subprocess.run([str(a) for a in ([exe] + list(args))],
                          cwd=str(ROOT), env=san_env(env_extra),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout,
                          preexec_fn=raise_stack_limit if os.name == "posix" else None)


def no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def normalize_run(stdout, expected):
    if stdout == expected + b"0\n":
        return expected
    return stdout


def build_native(name, src):
    exe = TMP / f"{name}_bin"
    rb = run(["build", src, "-o", exe])
    if rb.returncode != 0 or rb.stderr or not exe.exists():
        fail(f"{name}: native build failed",
             f"rc={rb.returncode}", rb.stdout, rb.stderr)
    return exe


def run_pair(name, src, expected, provider=None, sanitized=True, asan=True):
    """Run interpreter, native (ASan/LSan) and sanitized compiler."""
    env_extra = {"ANLANG_ASYNC_BACKEND": provider} if provider else None
    expected = expected.encode() if isinstance(expected, str) else expected

    ri = run(["run", src], env=clean_env(env_extra))
    if ri.returncode != 0 or normalize_run(ri.stdout, expected) != expected \
            or ri.stderr:
        fail(f"{name}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"expected={expected!r}", f"stderr={ri.stderr!r}")

    exe = build_native(name, src)
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        env=asan_env(env_extra) if asan else clean_env(env_extra),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120)
    if asan:
        no_sanitizer(f"{name}/native", rn.stderr)
    if rn.returncode != 0 or normalize_run(rn.stdout, expected) != expected:
        fail(f"{name}: native mismatch",
             f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
             f"expected={expected!r}", f"stderr={rn.stderr!r}")

    if sanitized:
        if not ANLANG_SAN.exists():
            fail(f"{name}: build-san/anlangc missing")
        sp = run_san(["run", src], env_extra=env_extra)
        no_sanitizer(f"{name}/sanitized-run", sp.stderr)
        if sp.returncode != 0 or normalize_run(sp.stdout, expected) != expected:
            fail(f"{name}: sanitized interpreter mismatch",
                 f"rc={sp.returncode}", f"stdout={sp.stdout!r}",
                 f"expected={expected!r}", f"stderr={sp.stderr!r}")
    return exe


def basic_source(prologue_guard):
    return f'''(anl 1 (module async_wakeup_basic)
  (import "{ROOT}/lib/std/async.anl"
    (only new wait wake wake_new stop stopped wake_close (close async_close)))
  (import "{ROOT}/lib/std/thread.anl" (only spawn_io_alloc join))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ms sleep_ms))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only ebadf enosys eperm))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn wake_worker
    (params (arg u64))
    (ret u64)
    (effects io alloc task)
    (let wh (cast wrap i64 arg))
    (call sleep_ms (const u64 40))
    (let wok (call wake wh))
    (if wok (do) (do))
    (return (const u64 7)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    {prologue_guard}
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    (let wh (call wake_new lp))
    (call println_bool (gt wh (const i64 0)))

    ;; positive: worker wakes a blocked wait before the deadline
    (let th (call spawn_io_alloc (fnref wake_worker) (cast wrap u64 wh)))
    (call println_bool (gt th (const i64 0)))
    (let t0 (call monotonic_ms))
    (let n1 (call wait lp (const i64 3000)))
    (let t1 (call monotonic_ms))
    (call println_i64 n1)
    (call println_bool (lt (sub t1 t0) (const u64 1500)))
    (call println_bool (eq (call join th) (const u64 7)))

    ;; boundary: bounded poll timeout returns 0 after the requested delay
    (let t2 (call monotonic_ms))
    (let n2 (call wait lp (const i64 60)))
    (let t3 (call monotonic_ms))
    (call println_i64 n2)
    (call println_bool (ge (sub t3 t2) (const u64 30)))
    (call println_bool (lt (sub t3 t2) (const u64 1000)))

    ;; boundary: pre-signaled wake is consumed once, then timeout resumes
    (call println_bool (call wake wh))
    (let t4 (call monotonic_ms))
    (let n3 (call wait lp (const i64 1000)))
    (let t5 (call monotonic_ms))
    (call println_i64 n3)
    (call println_bool (lt (sub t5 t4) (const u64 500)))
    (let t6 (call monotonic_ms))
    (let n4 (call wait lp (const i64 50)))
    (let t7 (call monotonic_ms))
    (call println_i64 n4)
    (call println_bool (ge (sub t7 t6) (const u64 20)))

    ;; boundary: idempotent double stop, wake after stop, immediate stopped waits
    (call println_bool (call stop wh))
    (call println_bool (call stop wh))
    (call println_bool (call stopped wh))
    (call println_bool (call wake wh))
    (call println_bool (call stopped wh))
    (let t8 (call monotonic_ms))
    (let n5 (call wait lp (const i64 1000)))
    (let t9 (call monotonic_ms))
    (call println_i64 n5)
    (call println_bool (lt (sub t9 t8) (const u64 500)))
    (let t10 (call monotonic_ms))
    (let n6 (call wait lp (const i64 1000)))
    (let t11 (call monotonic_ms))
    (call println_i64 n6)
    (call println_bool (lt (sub t11 t10) (const u64 500)))

    ;; boundary: close wake handle; stale/forged/foreign handles fail stably
    (call println_bool (call wake_close wh))
    (call println_bool (call wake_close wh))
    (let stale_wake (call wake wh))
    (let stale_err (call errno))
    (call println_bool stale_wake)
    (call println_bool (eq stale_err (call ebadf)))
    (let stale_stop (call stop wh))
    (let stale_stop_err (call errno))
    (call println_bool stale_stop)
    (call println_bool (eq stale_stop_err (call ebadf)))
    (let z_wake (call wake (const i64 0)))
    (let z_wake_err (call errno))
    (call println_bool z_wake)
    (call println_bool (eq z_wake_err (call ebadf)))
    (let forged_stop (call stop (const i64 12345)))
    (let forged_err (call errno))
    (call println_bool forged_stop)
    (call println_bool (eq forged_err (call ebadf)))
    (let forged_new (call wake_new (const i64 0)))
    (let forged_new_err (call errno))
    (call println_i64 forged_new)
    (call println_bool (eq forged_new_err (call ebadf)))
    (let forged_wait (call wait (const i64 12345) (const i64 0)))
    (let forged_wait_err (call errno))
    (call println_i64 forged_wait)
    (call println_bool (eq forged_wait_err (call ebadf)))

    ;; boundary: closing the loop releases bound wake handles
    (let wh2 (call wake_new lp))
    (call println_bool (gt wh2 (const i64 0)))
    (call async_close lp)
    (let after_wake (call wake wh2))
    (let after_err (call errno))
    (call println_bool after_wake)
    (call println_bool (eq after_err (call ebadf)))
    (let after_stopped (call stopped wh2))
    (call println_bool after_stopped)
    (let closed_wait (call wait lp (const i64 0)))
    (let closed_wait_err (call errno))
    (call println_i64 closed_wait)
    (call println_bool (eq closed_wait_err (call ebadf)))
    (let closed_new (call wake_new lp))
    (let closed_new_err (call errno))
    (call println_i64 closed_new)
    (call println_bool (eq closed_new_err (call ebadf)))
    (call println_string "basic wake/stop ok")
    (return (const u32 0))))
'''


BASIC_EXPECTED = [
    "true", "true", "true", "0", "true", "true",
    "0", "true", "true",
    "true", "0", "true",
    "0", "true",
    "true", "true", "true", "true", "true",
    "0", "true",
    "0", "true",
    "true", "false", "false", "true", "false", "true",
    "false", "true", "false", "true",
    "0", "true",
    "-1", "true",
    "true", "false", "true", "false",
    "-1", "true", "0", "true",
    "basic wake/stop ok",
]

FOREIGN_SOURCE = f'''(anl 1 (module async_wakeup_foreign)
  (import "{ROOT}/lib/std/async.anl"
    (only new wait wake wake_new wake_close (close async_close)))
  (import "{ROOT}/lib/std/thread.anl" (only spawn_io_alloc join))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only ebadf))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))

  (fn foreign_worker
    (params (arg u64))
    (ret u64)
    (effects io alloc task)
    (let lp (cast wrap i64 arg))
    (let n (call wait lp (const i64 0)))
    (let e1 (call errno))
    (call println_bool (eq n (const i64 -1)))
    (call println_bool (eq e1 (call ebadf)))
    (let bad (call wake_new lp))
    (let e2 (call errno))
    (call println_bool (eq bad (const i64 0)))
    (call println_bool (eq e2 (call ebadf)))

    ;; a worker's own loop and wake handle remain usable in its own scope
    (let own (call new))
    (call println_bool (gt own (const i64 0)))
    (let wh (call wake_new own))
    (call println_bool (gt wh (const i64 0)))
    (call println_bool (call wake wh))
    (let n2 (call wait own (const i64 1000)))
    (call println_bool (eq n2 (const i64 0)))
    (call println_bool (call wake_close wh))
    (call async_close own)
    (return (const u64 5)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    (let th (call spawn_io_alloc (fnref foreign_worker) (cast wrap u64 lp)))
    (call println_bool (gt th (const i64 0)))
    (call println_bool (eq (call join th) (const u64 5)))
    ;; main thread's own loop is still valid after the worker returns
    (let whm (call wake_new lp))
    (call println_bool (gt whm (const i64 0)))
    (call println_bool (call wake_close whm))
    (call async_close lp)
    (return (const u32 0))))
'''

FOREIGN_EXPECTED = "\n".join(["true"] * 14) + "\n"

ANIO_SOURCE = f'''(anl 1 (module async_wakeup_anio)
  (import "{ROOT}/lib/std/async.anl"
    (only new wait wake wake_new stop stopped wake_close (close async_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only enosys))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let lp (call new))
    (call println_bool (gt lp (const i64 0)))
    (let wh (call wake_new lp))
    (let e1 (call errno))
    (call println_i64 wh)
    (call println_bool (eq e1 (call enosys)))
    (let w (call wake (const i64 0)))
    (let e2 (call errno))
    (call println_bool w)
    (call println_bool (eq e2 (call enosys)))
    (let s (call stop (const i64 0)))
    (let e3 (call errno))
    (call println_bool s)
    (call println_bool (eq e3 (call enosys)))
    (call println_bool (call stopped (const i64 0)))
    (call println_bool (call wake_close (const i64 0)))
    (let n (call wait lp (const i64 30)))
    (call println_i64 n)
    (let whm (call wake_new lp))
    (let e4 (call errno))
    (call println_i64 whm)
    (call println_bool (eq e4 (call enosys)))
    (call async_close lp)
    (return (const u32 0))))
'''

ANIO_EXPECTED = "\n".join([
    "true", "0", "true",
    "false", "true",
    "false", "true",
    "false", "false", "0", "0", "true",
]) + "\n"

BASIC_EPOLL_EXPECTED = "\n".join(BASIC_EXPECTED) + "\n"


def test_basic(name, provider, prologue_guard):
    src_text = basic_source(prologue_guard)
    src = TMP / f"{name}.anl"
    src.write_text(src_text, encoding="utf-8")
    if provider == "io_uring":
        # Accept explicit provider-unavailable skip only if both backends agree.
        probe = run(["run", src], env=clean_env({"ANLANG_ASYNC_BACKEND": provider}))
        if probe.returncode == 0 and \
                normalize_run(probe.stdout, b"SKIP_URING\n") == b"SKIP_URING\n":
            exe = build_native(name, src)
            rn = subprocess.run([str(exe)], cwd=str(ROOT),
                                env=asan_env({"ANLANG_ASYNC_BACKEND": provider}),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=120)
            no_sanitizer(f"{name}/native-skip", rn.stderr)
            if rn.returncode != 0 or rn.stdout != b"SKIP_URING\n":
                fail(f"{name}: native skip mismatch",
                     f"rc={rn.returncode}", rn.stdout, rn.stderr)
            print(f"[skip] {name}: io_uring unavailable on this kernel")
            return
    run_pair(name, src, BASIC_EPOLL_EXPECTED, provider=provider, sanitized=True)
    if provider in (None, "epoll"):
        # Sanitized ASan/UBSan/LSan native IR build (sanitized runtime archive)
        emitted = run(["emit-llvm", src])
        if emitted.returncode != 0 or emitted.stderr:
            fail(f"{name}: emit-llvm failed", emitted.stdout, emitted.stderr)
        ir = emitted.stdout.decode("utf-8", "replace")
        for needle in ("@anl_async_wake_new", "@anl_async_wake(",
                       "@anl_async_stop(", "@anl_async_stopped(",
                       "@anl_async_wake_close("):
            if needle not in ir:
                fail(f"{name}: emitted IR missing {needle!r}")
        ll = TMP / f"{name}.ll"
        ll.write_text(ir, encoding="utf-8")
        clang = shutil.which("clang")
        cc = shutil.which("cc") or shutil.which("gcc")
        if not clang or not cc:
            fail(f"{name}: clang/cc missing for sanitized IR check")
        san_obj = TMP / f"{name}_san.o"
        san_exe = TMP / f"{name}_san"
        cobj = subprocess.run(
            [clang, "-O1", "-g", "-fsanitize=address,undefined",
             "-fno-omit-frame-pointer", "-c", "-x", "ir", str(ll),
             "-o", str(san_obj)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if cobj.returncode != 0 or cobj.stderr:
            fail(f"{name}: sanitized IR compile failed", cobj.stdout, cobj.stderr)
        runtime = ROOT / "build-san" / "libanlangrt.a"
        if not runtime.is_file():
            runtime = ROOT / "build" / "libanlangrt.a"
        link = subprocess.run(
            [cc, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
             str(san_obj), str(runtime), "-lz", "-ldl", "-lm", "-lpthread",
             "-o", str(san_exe)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if link.returncode != 0 or link.stderr:
            fail(f"{name}: sanitized IR link failed", link.stdout, link.stderr)
        for repeat in range(2):
            proc = subprocess.run([str(san_exe)], cwd=str(ROOT),
                                  env=san_env(), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=120)
            no_sanitizer(f"{name}/sanitized-ir-{repeat + 1}", proc.stderr)
            expected = BASIC_EPOLL_EXPECTED.encode()
            if proc.returncode != 0 or \
                    normalize_run(proc.stdout, expected) != expected:
                fail(f"{name}: sanitized IR run {repeat + 1} mismatch",
                     f"rc={proc.returncode}", f"stdout={proc.stdout!r}",
                     f"stderr={proc.stderr!r}")


def test_foreign():
    src = TMP / "foreign.anl"
    src.write_text(FOREIGN_SOURCE, encoding="utf-8")
    run_pair("foreign", src, FOREIGN_EXPECTED)


def test_anio():
    src = TMP / "anio.anl"
    src.write_text(ANIO_SOURCE, encoding="utf-8")
    # The vendored anio interpreter path has a pre-existing state-buffer leak
    # under LSan; keep unsanitized dual-backend + native ASan parity here and
    # leave sanitized interpreter/native coverage to the epoll/io_uring and
    # foreign-thread programs that exercise the new runtime handles.
    run_pair("anio-unsupported", src, ANIO_EXPECTED, provider="anio",
             sanitized=False)


def expect_reject(name, source, code, *needles):
    path = TMP / f"{name}.anl"
    path.write_text(source, encoding="utf-8")
    r = run(["check", "--json", path])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0:
        fail(f"{name}: expected rejection", text)
    if code not in text:
        fail(f"{name}: expected code {code}", text)
    for needle in needles:
        if needle not in text:
            fail(f"{name}: expected {needle!r}", text)
    if ANLANG_SAN.exists():
        sr = run_san(["check", "--json", path])
        no_sanitizer(f"{name}/sanitized-check", sr.stderr)
        stext = (sr.stdout + sr.stderr).decode("utf-8", "replace")
        if sr.returncode == 0 or code not in stext:
            fail(f"{name}: sanitized expected {code}", stext)
        for needle in needles:
            if needle not in stext:
                fail(f"{name}: sanitized expected {needle!r}", stext)


def neg_program(body):
    return f'''(anl 1 (module async_wakeup_neg)
  (import "{ROOT}/lib/std/async.anl"
    (only new wake wake_new stop stopped wake_close (close async_close)))
  (fn main
    (params)
    (ret u32)
    (effects io alloc)
    {body}
    (return (const u32 0))))
'''


def test_negatives():
    expect_reject(
        "neg_effect_wrapper",
        neg_program("(let lp (call new))\n    (let wh (call wake_new lp))"),
        "E_EFFECT_MISMATCH", "V11")
    expect_reject(
        "neg_effect_direct",
        f'''(anl 1 (module async_wakeup_neg_direct)
  (fn main (params) (ret u32) (effects io alloc)
    (let ok (async.stop (const i64 1)))
    (return (const u32 0))))
''',
        "E_EFFECT_MISMATCH", "V11")
    expect_reject(
        "neg_arity",
        neg_program("(let ok (async.wake))"),
        "E_TYPE_INVALID", "async wake op takes handle")
    expect_reject(
        "neg_type",
        neg_program("(let ok (async.stop (const u32 1)))"),
        "E_TYPE_INVALID", "async wake op requires i64")
    expect_reject(
        "neg_wake_new_type",
        neg_program("(let wh (async.wake_new (const i64 0)))"),
        "E_EFFECT_MISMATCH", "V11")
    expect_reject(
        "neg_unknown",
        neg_program("(let ok (async.wake_bogus (const i64 1)))"),
        "E_TYPE_INVALID", "unknown expression form")
    expect_reject(
        "neg_statement",
        neg_program("(let lp (call new))\n    (async.wake_close lp)"),
        "E_TYPE_INVALID", "expression statement must have unit type")
    expect_reject(
        "neg_wrapper_arg",
        neg_program("(let lp (call new))\n    (let wh (call wake_new (const u32 1)))"),
        "E_TYPE_INVALID", "argument type mismatch")

    # Core IR check-layer diagnostics (exercise check.c on .anlir input).
    core_type = TMP / "neg_core_type.anlir"
    core_type.write_text('''(anlir 1
  (module async.wakeup.coreneg)
  (functions
    (fn main
      (params)
      (ret bool)
      (effects task)
      (blocks
        (block @entry
          (let %0 (const u32 1))
          (let %1 (async.wake %0))
          (return %1))))))
''', encoding="utf-8")
    r = run(["check", "--json", core_type])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TYPE_MISMATCH" not in text or \
            "async wake op requires i64" not in text:
        fail("neg_core_type: expected E_TYPE_MISMATCH", text)

    core_shape = TMP / "neg_core_shape.anlir"
    core_shape.write_text('''(anlir 1
  (module async.wakeup.coreshape)
  (functions
    (fn main
      (params)
      (ret bool)
      (effects task)
      (blocks
        (block @entry
          (let %0 (const i64 1))
          (let %1 (async.wake_new %0 %0))
          (return %1))))))
''', encoding="utf-8")
    r = run(["check", "--json", core_shape])
    text = (r.stdout + r.stderr).decode("utf-8", "replace")
    if r.returncode == 0 or "E_TYPE_INVALID" not in text or \
            "async.wake_new takes loop" not in text:
        fail("neg_core_shape: expected E_TYPE_INVALID", text)


def test_docs_and_sync():
    if STDLIB_DOC.read_bytes() != SUBMODULE_STDLIB_DOC.read_bytes():
        fail("docs/STDLIB.md and anlang/docs/STDLIB.md differ")
    for doc_name, path in (("STDLIB.md", STDLIB_DOC),
                           ("STDLIB.md(submodule)", SUBMODULE_STDLIB_DOC)):
        text = path.read_text()
        for needle in ("wake_new", "wake_close", "async-wakeup-test",
                       "ASYNC_WAKEUP_OK", "跨线程唤醒/停止"):
            if needle not in text:
                fail(f"{doc_name}: missing {needle!r}")
    concurrency = CONCURRENCY.read_text()
    for needle in ("async.wake_new", "async.wake", "async.stop",
                   "async.stopped", "async.wake_close", "async-wakeup-test",
                   "ASYNC_WAKEUP_OK", "eventfd"):
        if needle not in concurrency:
            fail(f"docs/CONCURRENCY.md missing {needle!r}")
    anl_format = ANL_FORMAT.read_text()
    for needle in ("async.wake_new", "async.wake", "async.stop",
                   "async.stopped", "async.wake_close"):
        if needle not in anl_format:
            fail(f"docs/ANL_FORMAT.md missing {needle!r}")
    completion = COMPLETION.read_text()
    for needle in ("async-wakeup-test", "tests/async_wakeup_smoke.py",
                   "ASYNC_WAKEUP_OK", "跨线程唤醒"):
        if needle not in completion:
            fail(f"docs/LANGUAGE_COMPLETION.md missing {needle!r}")
    ai_doc = AI_DOC.read_text()
    for needle in ("async-wakeup-test", "tests/async_wakeup_smoke.py"):
        if needle not in ai_doc:
            fail(f"docs/AI_TOOLING.md missing {needle!r}")
    changelog = CHANGELOG.read_text()
    for needle in ("async.wake", "async.stop", "async-wakeup-test",
                   "ASYNC_WAKEUP_OK"):
        if needle not in changelog:
            fail(f"CHANGELOG.md missing {needle!r}")
    makefile = MAKEFILE.read_text()
    if "async-wakeup-test:" not in makefile or \
            "tests/async_wakeup_smoke.py" not in makefile:
        fail("Makefile missing async-wakeup-test target")
    ci = CI.read_text()
    if "async-wakeup-test" not in ci:
        fail("CI missing async-wakeup-test")
    sync = SYNC.read_text()
    if '"async-wakeup-test"' not in sync:
        fail("scripts/check_sync.py missing async-wakeup-test")
    skill = (ROOT / ".claude" / "skills" / "anlang-dev" / "SKILL.md").read_text()
    if "async-wakeup-test" not in skill:
        fail("anlang-dev skill missing async-wakeup-test")


def main():
    guard_epoll = ""
    guard_uring = '''(if (le (let pre (call new)) (const i64 0))
      (do
        (let ne (call errno))
        (if (or (eq ne (call enosys)) (eq ne (call eperm)))
          (do (call println_string "SKIP_URING") (return (const u32 0)))
          (do
            (call println_string "uring unavailable")
            (return (const u32 2)))))
      (do))
    '''
    # For uring, the guard creates a probe loop; close it before the main test.
    guard_uring = '''(let probe (call new))
    (if (le probe (const i64 0))
      (do
        (let ne (call errno))
        (if (or (eq ne (call enosys)) (eq ne (call eperm)))
          (do (call println_string "SKIP_URING") (return (const u32 0)))
          (do
            (call println_string "uring unavailable")
            (return (const u32 2)))))
      (do (call async_close probe)))
'''
    test_basic("basic_epoll", None, guard_epoll)
    test_basic("basic_uring", "io_uring", guard_uring)
    test_foreign()
    test_anio()
    test_negatives()
    test_docs_and_sync()
    shutil.rmtree(TMP, ignore_errors=True)
    print("ASYNC_WAKEUP_OK: 4 positive/boundary dual-backend programs, "
          "foreign-thread and anio provider checks, 8 negative diagnostics, "
          "sanitized interpreter/native ASan/UBSan/LSan checks")


if __name__ == "__main__":
    main()
