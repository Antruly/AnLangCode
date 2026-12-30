#!/usr/bin/env python3
"""Thread exit ordering and coroutine string global-state concurrency gate.

Covers the RT-01 exit-ordering slice:

- generated native `main` drains residual `std.thread` workers before
  `anl_str_cleanup` (unjoined workers finish, print and allocate strings);
- concurrent coroutine owned-string slot allocation/replacement/free across
  threads and unjoined exit paths under ASan/UBSan/LSan;
- runtime C harness for `anl_coro_string_cleanup` (repeated calls + atexit),
  `anl_thread_drain` (nested workers, idempotence, self-skip, destructor
  fallback) and optional ThreadSanitizer when the toolchain supports it;
- interpreter/native parity, emitted IR ordering assertions and
  docs/Makefile/CI/sync checks.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("ANLANG") or (ROOT / "build" / "anlangc"))
ANLANG_SAN = Path(os.environ.get("ANLANG_SAN") or
                  (ROOT / "build-san" / "anlangc"))
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized build-san/anlangc missing; run make thread-exit-test")

TMP = Path(tempfile.mkdtemp(prefix="anl-thread-exit-"))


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
                "UBSAN_OPTIONS", "TSAN_OPTIONS"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def libasan_path():
    return next((p for p in [
        "/usr/lib/x86_64-linux-gnu/libasan.so.8",
        "/usr/lib/x86_64-linux-gnu/libasan.so.6",
    ] if Path(p).exists()), None)


def native_env():
    env = clean_env()
    libasan = libasan_path()
    if libasan:
        env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=0"
    return env


def san_env():
    env = clean_env()
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "ERROR: ThreadSanitizer",
                   "WARNING: ThreadSanitizer", "UndefinedBehaviorSanitizer",
                   "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def run(cmd, exe=None, **kwargs):
    if exe is not None:
        cmd = [exe] + list(cmd)
    return subprocess.run([str(c) for c in cmd], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=kwargs.pop("timeout", 120), **kwargs)


def compiler_supports_sanitizers(cc):
    probe_c = TMP / "_san_probe.c"
    probe_o = TMP / "_san_probe"
    probe_c.write_text("int main(void) { return 0; }\n")
    p = run([cc, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
             probe_c, "-o", probe_o])
    return p.returncode == 0


def emit_ir(path, out, exe=ANLANG, env=None):
    r = run(["emit-llvm", path, out], exe=exe, env=env)
    if r.returncode != 0 or r.stderr:
        fail(f"{path.name}: emit-llvm failed", r.stdout, r.stderr)
    return out.read_text(encoding="utf-8", errors="replace")


DRAIN_SOURCE = '''(anl 1
  (module thread.exit.drain)
  (import "{thread}" (only spawn_io_alloc))
  (import "{time}" (only sleep_ms))

  (fn worker
    (params (tid u64))
    (ret u64)
    (effects io alloc task)
    (let h (coro.new_typed (const i64 0) (const u32 2) "ss"))
    (let i (const u64 0))
    (let acc (const u64 0))
    (while (lt i (const u64 60)) (do
      (let a (str.concat "w" (str.from_u64 (add tid i))))
      (let ok0 (coro.slot_set_typed h (const u32 0) string a))
      (if ok0
        (do)
        (do (set acc (add acc (const u64 1000000)))))
      (set acc (add acc (str.len (coro.slot_get_typed h (const u32 0) string))))
      (let b (str.concat "x" (str.concat (str.from_u64 (add tid i)) "-!")))
      (let ok1 (coro.slot_set_typed h (const u32 1) string b))
      (if ok1
        (do)
        (do (set acc (add acc (const u64 1000000)))))
      (set acc (add acc (str.len (coro.slot_get_typed h (const u32 1) string))))
      (set i (add i (const u64 1)))))
    (coro.free h)
    (call sleep_ms (add (const u64 80) (mul tid (const u64 20))))
    (println (str.concat "done-" (str.from_u64 tid)))
    (return acc))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let h0 (call spawn_io_alloc (fnref worker) (const u64 0)))
    (if (eq h0 (const i64 0)) (do (return (const u32 1))) (do))
    (let h1 (call spawn_io_alloc (fnref worker) (const u64 1)))
    (if (eq h1 (const i64 0)) (do (return (const u32 2))) (do))
    (let h2 (call spawn_io_alloc (fnref worker) (const u64 2)))
    (if (eq h2 (const i64 0)) (do (return (const u32 3))) (do))
    (let h3 (call spawn_io_alloc (fnref worker) (const u64 3)))
    (if (eq h3 (const i64 0)) (do (return (const u32 4))) (do))
    (return (const u32 0))))
'''

CONCURRENT_SOURCE = '''(anl 1
  (module thread.exit.coro_concurrent)
  (import "{thread}" (only spawn_alloc join))
  (import "{io}" (only println_u64))

  (fn worker
    (params (tid u64))
    (ret u64)
    (effects alloc task)
    (let h (coro.new_typed (const i64 0) (const u32 2) "ss"))
    (let i (const u64 0))
    (let acc (const u64 0))
    (while (lt i (const u64 200)) (do
      (let a (str.concat "t" (str.from_u64 (add tid i))))
      (let b (str.concat "t" (str.concat (str.from_u64 (add tid i)) "-x!")))
      (if (coro.slot_set_typed h (const u32 0) string a)
        (do)
        (do (set acc (add acc (const u64 1000000)))))
      (set acc (add acc (str.len (coro.slot_get_typed h (const u32 0) string))))
      (if (coro.slot_set_typed h (const u32 1) string b)
        (do)
        (do (set acc (add acc (const u64 1000000)))))
      (set acc (add acc (str.len (coro.slot_get_typed h (const u32 1) string))))
      (set i (add i (const u64 1)))))
    (coro.free h)
    (return acc))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let h0 (call spawn_alloc (fnref worker) (const u64 0)))
    (let h1 (call spawn_alloc (fnref worker) (const u64 1)))
    (let h2 (call spawn_alloc (fnref worker) (const u64 2)))
    (let h3 (call spawn_alloc (fnref worker) (const u64 3)))
    (let h4 (call spawn_alloc (fnref worker) (const u64 4)))
    (let h5 (call spawn_alloc (fnref worker) (const u64 5)))
    (let h6 (call spawn_alloc (fnref worker) (const u64 6)))
    (let h7 (call spawn_alloc (fnref worker) (const u64 7)))
    (if (eq h0 (const i64 0)) (do (return (const u32 1))) (do))
    (if (eq h1 (const i64 0)) (do (return (const u32 2))) (do))
    (if (eq h2 (const i64 0)) (do (return (const u32 3))) (do))
    (if (eq h3 (const i64 0)) (do (return (const u32 4))) (do))
    (if (eq h4 (const i64 0)) (do (return (const u32 5))) (do))
    (if (eq h5 (const i64 0)) (do (return (const u32 6))) (do))
    (if (eq h6 (const i64 0)) (do (return (const u32 7))) (do))
    (if (eq h7 (const i64 0)) (do (return (const u32 8))) (do))
    (let total (const u64 0))
    (set total (add total (call join h0)))
    (set total (add total (call join h1)))
    (set total (add total (call join h2)))
    (set total (add total (call join h3)))
    (set total (add total (call join h4)))
    (set total (add total (call join h5)))
    (set total (add total (call join h6)))
    (set total (add total (call join h7)))
    (call println_u64 total)
    (return (const u32 0))))
'''

EXPECTED_CONCURRENT = sum(
    2 * (1 + len(str(tid + i))) + 3
    for tid in range(8)
    for i in range(200)
)
EXPECTED_CONCURRENT_NATIVE = f"{EXPECTED_CONCURRENT}\n".encode()
EXPECTED_CONCURRENT_INTERP = f"{EXPECTED_CONCURRENT}\n0\n".encode()

C_HARNESS = r'''#define _POSIX_C_SOURCE 200809L
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "anl_coro_runtime.h"
#include "anl_thread_runtime.h"

#define CORO_THREADS 8
#define CORO_ITERS 200

static int g_counter = 0;
static int g_child_ran = 0;
static const char *g_marker = NULL;

static void *coro_worker(void *p) {
  uintptr_t tid = (uintptr_t)p;
  static const uint8_t types[1] = {'s'};
  for (int i = 0; i < CORO_ITERS; ++i) {
    void *h = anl_coro_new_typed(0, 1, types, 1);
    if (!h) return (void *)(uintptr_t)1;
    char a[64];
    char b[96];
    int n = snprintf(a, sizeof a, "c%lu-%d", (unsigned long)tid, i);
    if (n <= 0) { anl_coro_free(h); return (void *)(uintptr_t)2; }
    if (!anl_coro_slot_set_string(h, 0, a, n)) {
      anl_coro_free(h);
      return (void *)(uintptr_t)3;
    }
    int m = snprintf(b, sizeof b, "c%lu-%d-replaced", (unsigned long)tid, i);
    if (m <= 0) { anl_coro_free(h); return (void *)(uintptr_t)4; }
    if (!anl_coro_slot_set_string(h, 0, b, m)) {
      anl_coro_free(h);
      return (void *)(uintptr_t)5;
    }
    anl_coro_string s = anl_coro_slot_get_string(h, 0);
    if (s.len != m || memcmp(s.data, b, (size_t)m) != 0) {
      anl_coro_free(h);
      return (void *)(uintptr_t)6;
    }
    if (!anl_coro_slot_set_string(h, 0, "z", 1)) {
      anl_coro_free(h);
      return (void *)(uintptr_t)7;
    }
    anl_coro_free(h);
  }
  return NULL;
}

static int64_t drain_child(int64_t raw) {
  (void)raw;
  struct timespec ts = {0, 30 * 1000 * 1000};
  (void)nanosleep(&ts, NULL);
  __atomic_fetch_add(&g_child_ran, 1, __ATOMIC_SEQ_CST);
  return 5;
}

typedef struct drain_arg {
  int spawn_child;
} drain_arg;

static int64_t drain_worker(int64_t raw) {
  drain_arg *a = (drain_arg *)(uintptr_t)raw;
  __atomic_fetch_add(&g_counter, 1, __ATOMIC_SEQ_CST);
  if (a != NULL && a->spawn_child) {
    int64_t ch = anl_thread_spawn((void *)drain_child, 0);
    if (ch == 0) return -1;
    /* Deliberately not joined by the parent; drain must join it. */
  }
  return 42;
}

static int64_t self_drain_worker(int64_t raw) {
  (void)raw;
  int64_t ch = anl_thread_spawn((void *)drain_child, 0);
  if (ch == 0) return -1;
  anl_thread_drain();
  return __atomic_load_n(&g_child_ran, __ATOMIC_SEQ_CST) ? 9 : -2;
}

static int64_t marker_worker(int64_t raw) {
  (void)raw;
  struct timespec ts = {0, 40 * 1000 * 1000};
  (void)nanosleep(&ts, NULL);
  if (g_marker == NULL) return 0;
  FILE *f = fopen(g_marker, "w");
  if (f == NULL) return 0;
  if (fputs("marked\n", f) < 0) {
    (void)fclose(f);
    return 0;
  }
  (void)fclose(f);
  return 1;
}

int main(int argc, char **argv) {
  if (argc > 1) g_marker = argv[1];
  pthread_t th[CORO_THREADS];
  for (uintptr_t t = 0; t < CORO_THREADS; ++t) {
    if (pthread_create(&th[t], NULL, coro_worker, (void *)t) != 0)
      return 10 + (int)t;
  }
  for (int t = 0; t < CORO_THREADS; ++t) {
    void *res = NULL;
    if (pthread_join(th[t], &res) != 0) return 10 + t;
    if (res != NULL) return 20 + (int)(uintptr_t)res;
  }
  anl_coro_string_cleanup();
  anl_coro_string_cleanup();
  {
    static const uint8_t types[1] = {'s'};
    void *h = anl_coro_new_typed(0, 1, types, 1);
    if (!h) return 30;
    if (!anl_coro_slot_set_string(h, 0, "tail", 4)) return 31;
    anl_coro_string s = anl_coro_slot_get_string(h, 0);
    if (s.len != 4 || memcmp(s.data, "tail", 4) != 0) return 32;
    anl_coro_free(h);
    anl_coro_string_cleanup();
    anl_coro_string_cleanup();
  }
  drain_arg nested = {1};
  drain_arg plain = {0};
  __atomic_store_n(&g_counter, 0, __ATOMIC_SEQ_CST);
  __atomic_store_n(&g_child_ran, 0, __ATOMIC_SEQ_CST);
  int64_t h1 = anl_thread_spawn((void *)drain_worker,
                                (uint64_t)(uintptr_t)&nested);
  int64_t h2 = anl_thread_spawn((void *)drain_worker,
                                (uint64_t)(uintptr_t)&plain);
  if (h1 == 0 || h2 == 0) return 40;
  anl_thread_drain();
  anl_thread_drain();
  if (__atomic_load_n(&g_counter, __ATOMIC_SEQ_CST) != 2) return 41;
  if (__atomic_load_n(&g_child_ran, __ATOMIC_SEQ_CST) != 1) return 42;
  __atomic_store_n(&g_child_ran, 0, __ATOMIC_SEQ_CST);
  int64_t h3 = anl_thread_spawn((void *)self_drain_worker, 0);
  if (h3 == 0) return 43;
  if (anl_thread_join(h3) != 9) return 44;
  if (argc > 1) {
    int64_t h4 = anl_thread_spawn((void *)marker_worker, 0);
    if (h4 == 0) return 45;
  }
  anl_coro_string_cleanup();
  return 0;
}
'''


def main():
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    clang = shutil.which("clang")
    if not cc or not clang:
        fail("clang/cc required")
    if not compiler_supports_sanitizers(cc):
        fail("compiler lacks ASan/UBSan support")

    thread_lib = ROOT / "lib" / "std" / "thread.anl"
    io_lib = ROOT / "lib" / "std" / "io.anl"
    time_lib = ROOT / "lib" / "std" / "time.anl"
    drain_src = TMP / "drain.anl"
    drain_src.write_text(DRAIN_SOURCE.format(
        thread=thread_lib, time=time_lib), encoding="utf-8")
    conc_src = TMP / "coro_concurrent.anl"
    conc_src.write_text(CONCURRENT_SOURCE.format(
        thread=thread_lib, io=io_lib), encoding="utf-8")

    # 1. check/interpreter baseline + emitted IR exit-order assertion.
    for src in (drain_src, conc_src):
        chk = run(["check", src], exe=ANLANG, env=clean_env())
        if chk.returncode != 0 or chk.stderr:
            fail(f"{src.name}: check failed", chk.stdout, chk.stderr)
        san_chk = run(["check", src], exe=ANLANG_SAN, env=san_env())
        check_sanitizer(f"{src.name}/sanitized-check", san_chk.stderr)
        if san_chk.returncode != 0 or san_chk.stderr:
            fail(f"{src.name}: sanitized check failed", san_chk.stderr)

    ll_text = emit_ir(drain_src, TMP / "drain.ll", env=clean_env())
    main_pos = ll_text.find("define dso_local i32 @main")
    if main_pos < 0:
        fail("drain.ll: missing main definition")
    next_def = ll_text.find("\ndefine", main_pos + 1)
    main_ir = ll_text[main_pos:] if next_def < 0 else ll_text[main_pos:next_def]
    drain_pos = main_ir.find("call void @anl_thread_drain()")
    cleanup_pos = main_ir.find("call void @anl_str_cleanup()")
    if drain_pos < 0 or cleanup_pos < 0 or drain_pos > cleanup_pos:
        fail("drain.ll: main must call anl_thread_drain before anl_str_cleanup",
             main_ir)
    if "declare void @anl_thread_drain()" not in ll_text:
        fail("drain.ll: missing anl_thread_drain declaration")
    print("[ok] emitted IR main drains before cleanup")

    # 2. Interpreter parity for unjoined workers (synchronous model).
    interp_drain = run(["run", drain_src], exe=ANLANG, env=clean_env())
    expected_interp_drain = b"done-0\ndone-1\ndone-2\ndone-3\n0\n"
    if interp_drain.returncode != 0 or interp_drain.stdout != expected_interp_drain \
            or interp_drain.stderr:
        fail("drain.anl: interpreter mismatch",
             f"rc={interp_drain.returncode}",
             f"stdout={interp_drain.stdout!r}",
             f"stderr={interp_drain.stderr!r}")
    interp_san_drain = run(["run", drain_src], exe=ANLANG_SAN, env=san_env())
    check_sanitizer("drain.anl/sanitized-interpreter", interp_san_drain.stderr)
    if interp_san_drain.returncode != 0 or \
            interp_san_drain.stdout != expected_interp_drain:
        fail("drain.anl: sanitized interpreter mismatch",
             f"rc={interp_san_drain.returncode}",
             f"stdout={interp_san_drain.stdout!r}",
             f"stderr={interp_san_drain.stderr!r}")

    interp_conc = run(["run", conc_src], exe=ANLANG, env=clean_env())
    if interp_conc.returncode != 0 or \
            interp_conc.stdout != EXPECTED_CONCURRENT_INTERP or \
            interp_conc.stderr:
        fail("coro_concurrent.anl: interpreter mismatch",
             f"rc={interp_conc.returncode}",
             f"stdout={interp_conc.stdout!r}",
             f"expected={EXPECTED_CONCURRENT_INTERP!r}",
             f"stderr={interp_conc.stderr!r}")
    interp_san_conc = run(["run", conc_src], exe=ANLANG_SAN, env=san_env())
    check_sanitizer("coro_concurrent.anl/sanitized-interpreter",
                    interp_san_conc.stderr)
    if interp_san_conc.returncode != 0 or \
            interp_san_conc.stdout != EXPECTED_CONCURRENT_INTERP:
        fail("coro_concurrent.anl: sanitized interpreter mismatch",
             f"rc={interp_san_conc.returncode}",
             f"stdout={interp_san_conc.stdout!r}",
             f"stderr={interp_san_conc.stderr!r}")
    print("[ok] interpreter and sanitized interpreter parity")

    # 3. Native drain test: unjoined workers must finish before exit and
    # cleanup; repeat under LD_PRELOAD ASan/LSan.
    drain_exe = TMP / "drain.bin"
    built = run(["build", drain_src, "-o", drain_exe], exe=ANLANG,
                env=clean_env())
    if built.returncode != 0 or built.stderr or not drain_exe.exists():
        fail("drain.anl: native build failed", built.stdout, built.stderr)
    expected_lines = {f"done-{i}".encode() for i in range(4)}
    for repeat in range(3):
        native = run([drain_exe], env=native_env())
        check_sanitizer(f"drain native repeat {repeat + 1}", native.stderr)
        lines = native.stdout.splitlines()
        if native.returncode != 0 or len(lines) != 4 or \
                set(lines) != expected_lines:
            fail(f"drain native repeat {repeat + 1} mismatch",
                 f"rc={native.returncode}",
                 f"stdout={native.stdout!r}",
                 f"stderr={native.stderr!r}")
    print("[ok] native main drains residual workers")

    # 4. Native concurrent corollary string slot test with joins.
    conc_exe = TMP / "coro_concurrent.bin"
    built = run(["build", conc_src, "-o", conc_exe], exe=ANLANG,
                env=clean_env())
    if built.returncode != 0 or built.stderr or not conc_exe.exists():
        fail("coro_concurrent.anl: native build failed",
             built.stdout, built.stderr)
    for repeat in range(2):
        native = run([conc_exe], env=native_env())
        check_sanitizer(f"coro_concurrent native repeat {repeat + 1}",
                        native.stderr)
        if native.returncode != 0 or \
                native.stdout != EXPECTED_CONCURRENT_NATIVE:
            fail(f"coro_concurrent native repeat {repeat + 1} mismatch",
                 f"rc={native.returncode}",
                 f"stdout={native.stdout!r}",
                 f"expected={EXPECTED_CONCURRENT_NATIVE!r}",
                 f"stderr={native.stderr!r}")
    print("[ok] native concurrent coroutine string slots")

    # 5. Sanitized emitted-IR builds (ASan/UBSan/LSan around generated main).
    runtime = ROOT / "build-san" / "libanlangrt.a"
    if not runtime.is_file():
        runtime = ROOT / "build" / "libanlangrt.a"
    for label, src, expected in (
            ("drain", drain_src, None),
            ("coro_concurrent", conc_src, EXPECTED_CONCURRENT_NATIVE)):
        ll_path = TMP / f"{label}.san.ll"
        emit_ir(src, ll_path, env=clean_env())
        obj = TMP / f"{label}.san.o"
        exe = TMP / f"{label}.san"
        c = run([clang, "-O1", "-g", "-fsanitize=address,undefined",
                 "-fno-omit-frame-pointer", "-c", "-x", "ir", ll_path,
                 "-o", obj])
        if c.returncode != 0 or c.stderr:
            fail(f"{label}: sanitized IR compile failed", c.stdout, c.stderr)
        l = run([cc, "-fsanitize=address,undefined",
                 "-fno-omit-frame-pointer", obj, runtime, "-lz", "-ldl",
                 "-lm", "-lpthread", "-o", exe])
        if l.returncode != 0 or l.stderr:
            fail(f"{label}: sanitized IR link failed", l.stdout, l.stderr)
        for repeat in range(2):
            proc = run([exe], env=san_env())
            check_sanitizer(f"{label} sanitized IR repeat {repeat + 1}",
                            proc.stderr)
            if proc.returncode != 0:
                fail(f"{label} sanitized IR repeat {repeat + 1} rc",
                     f"rc={proc.returncode}", proc.stderr)
            if expected is None:
                lines = proc.stdout.splitlines()
                if len(lines) != 4 or set(lines) != expected_lines:
                    fail(f"{label} sanitized IR repeat {repeat + 1} stdout",
                         proc.stdout)
            elif proc.stdout != expected:
                fail(f"{label} sanitized IR repeat {repeat + 1} mismatch",
                     proc.stdout)
    print("[ok] sanitized emitted-IR exits")

    # 6. C runtime harness: concurrent coro strings, repeated cleanup/atexit,
    # drain nested/idempotent/self-skip and destructor fallback.
    harness_c = TMP / "harness.c"
    harness_c.write_text(C_HARNESS, encoding="utf-8")
    marker = TMP / "marker.txt"
    harness = TMP / "harness_san"
    runtime_srcs = [ROOT / "runtime" / "anl_coro_runtime.c",
                    ROOT / "runtime" / "anl_thread_runtime.c"]
    c = run([cc, "-std=c11", "-O1", "-g", "-fsanitize=address,undefined",
             "-fno-omit-frame-pointer", "-I", ROOT / "runtime",
             harness_c, *runtime_srcs, "-lpthread", "-o", harness])
    if c.returncode != 0 or c.stderr:
        fail("C harness sanitized compile failed", c.stdout, c.stderr)
    for repeat in range(2):
        if marker.exists():
            marker.unlink()
        proc = run([harness, marker], env=san_env(), timeout=180)
        check_sanitizer(f"C harness ASan repeat {repeat + 1}", proc.stderr)
        if proc.returncode != 0:
            fail(f"C harness ASan repeat {repeat + 1} failed",
                 f"rc={proc.returncode}", proc.stderr)
        if not marker.exists() or marker.read_bytes() != b"marked\n":
            fail(f"C harness repeat {repeat + 1}: destructor did not join",
                 f"marker exists={marker.exists()}")
    print("[ok] C runtime harness (ASan/UBSan/LSan)")

    # 7. Optional TSan: probe toolchain and run only when supported.
    probe_c = TMP / "tsan_probe.c"
    probe_e = TMP / "tsan_probe"
    probe_c.write_text("int main(void) { return 0; }\n")
    probe = run([cc, "-fsanitize=thread", "-O1", probe_c, "-o", probe_e])
    tsan_status = None
    tsan_prefix = []
    if probe.returncode == 0:
        setarch = shutil.which("setarch")
        arch = os.uname().machine
        if setarch and arch:
            alt = run([setarch, arch, "-R", probe_e])
            if alt.returncode == 0:
                tsan_status = "supported"
                tsan_prefix = [setarch, arch, "-R"]
        if tsan_status is None:
            pr = run([probe_e])
            if pr.returncode == 0:
                tsan_status = "supported"
            else:
                tsan_status = f"unsupported (probe run rc={pr.returncode})"
    else:
        tsan_status = f"unsupported (probe compile rc={probe.returncode})"
    if tsan_status == "supported":
        tsan_exe = TMP / "harness_tsan"
        c = run([cc, "-std=c11", "-O1", "-g", "-fsanitize=thread",
                 "-I", ROOT / "runtime", harness_c, *runtime_srcs,
                 "-lpthread", "-o", tsan_exe])
        if c.returncode != 0 or c.stderr:
            fail("C harness TSan compile failed", c.stdout, c.stderr)
        tenv = clean_env({"TSAN_OPTIONS": "halt_on_error=1"})
        tproc = run([*tsan_prefix, tsan_exe], env=tenv, timeout=180)
        check_sanitizer("C harness TSan", tproc.stderr)
        if tproc.returncode != 0:
            fail("C harness TSan failed", f"rc={tproc.returncode}",
                 tproc.stderr)
        how = " (ASLR disabled via setarch -R)" if tsan_prefix else ""
        print(f"[ok] TSan harness ran rc={tproc.returncode}{how}")
    else:
        print(f"[skip] TSan {tsan_status}")

    # 8. Docs/Makefile/CI/sync wiring.
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    sync = (ROOT / "scripts" / "check_sync.py").read_text(encoding="utf-8")
    ai_doc = (ROOT / "docs" / "AI_TOOLING.md").read_text(encoding="utf-8")
    concurrency = (ROOT / "docs" / "CONCURRENCY.md").read_text(encoding="utf-8")
    memory = (ROOT / "docs" / "MEMORY.md").read_text(encoding="utf-8")
    for name, text, needle in (
            ("Makefile target", makefile, "thread-exit-test"),
            ("Makefile script", makefile, "tests/thread_exit_smoke.py"),
            ("CI target", ci, "thread-exit-test"),
            ("check_sync target", sync, "thread-exit-test"),
            ("AI_TOOLING target", ai_doc, "thread-exit-test"),
            ("CONCURRENCY drain", concurrency, "anl_thread_drain"),
            ("MEMORY drain", memory, "anl_thread_drain")):
        if needle not in text:
            fail(f"docs/make sync missing {name}: {needle!r}")
    print("[ok] docs/Makefile/CI/sync wiring")

    shutil.rmtree(TMP, ignore_errors=True)
    print("THREAD_EXIT_OK")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        shutil.rmtree(TMP, ignore_errors=True)
        raise
