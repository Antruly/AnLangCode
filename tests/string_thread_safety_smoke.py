#!/usr/bin/env python3
"""String runtime thread-safety smoke test (Issue #21).

Covers the generated native string arena, bytes live-handle list and pin
freelist under concurrent std.thread workers and concurrent host calls into
C ABI shared libraries and native `.anl.so` dynamic libraries:

- interpreter and native positive stress fixture with concurrent string
  concat/compare/slice/replace/pin/bytes/strbuf/free operations and
  cross-thread pinned string handles;
- emitted IR assertions for the internal spinlock and all guarded lists;
- native ASan/UBSan/LSan builds from emitted IR, sanitized interpreter runs
  and repeated native executions;
- negative compile diagnostics (missing task effect) and runtime invalid
  handle/boundary checks on both backends;
- pthread C host calling a `--shared` C ABI `.so` (whose exported function
  itself spawns std.thread workers) and a `--anl-shared` `.anl.so` dynamic
  library concurrently, including parallel std.thread + dynamic calls.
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
    raise SystemExit("sanitized build-san/anlangc missing; run make string-thread-test")

EXPECTED_TOTAL = sum(
    7 * len(str(seed + i)) + 33
    for seed in range(200, 208)
    for i in range(192)
)
EXPECTED_NATIVE = f"{EXPECTED_TOTAL}\n".encode()
EXPECTED_INTERP = f"{EXPECTED_TOTAL}\n0\n".encode()


def fail(label, *details):
    print("FAIL:", label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def libasan_path():
    return next((p for p in [
        "/usr/lib/x86_64-linux-gnu/libasan.so.8",
        "/usr/lib/x86_64-linux-gnu/libasan.so.6",
    ] if Path(p).exists()), None)


def asan_env():
    env = dict(os.environ)
    libasan = libasan_path()
    if libasan:
        env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=0"
    return env


def sanitizer_env():
    env = dict(os.environ)
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    env["UBSAN_OPTIONS"] = "print_stacktrace=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "ERROR: ThreadSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def compiler_supports_sanitizers(cc, workdir):
    probe_c = workdir / "_san_probe.c"
    probe_o = workdir / "_san_probe"
    try:
        probe_c.write_text("int main(void) { return 0; }\n")
        p = subprocess.run(
            [cc, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
             str(probe_c), "-o", str(probe_o)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode == 0
    finally:
        probe_c.unlink(missing_ok=True)
        probe_o.unlink(missing_ok=True)


def build_sanitized_ir(src, tmp, label, expected):
    emitted = run([str(ANLANG), "emit-llvm", str(src)])
    if emitted.returncode != 0 or emitted.stderr:
        fail(f"{label}: emit-llvm failed", emitted.stdout, emitted.stderr)
    ll_path = tmp / f"{label}.ll"
    ll_path.write_text(emitted.stdout.decode("utf-8", "replace"))
    clang = shutil.which("clang")
    cc = shutil.which("cc") or shutil.which("gcc")
    if not clang or not cc:
        fail(f"{label}: clang/cc required for ASan/UBSan/LSan native check")
    if not compiler_supports_sanitizers(cc, tmp):
        fail(f"{label}: compiler lacks ASan/UBSan support")
    san_obj = tmp / f"{label}_san.o"
    san_exe = tmp / f"{label}_san"
    cobj = subprocess.run(
        [clang, "-O1", "-g", "-fsanitize=address,undefined",
         "-fno-omit-frame-pointer", "-c", "-x", "ir", str(ll_path),
         "-o", str(san_obj)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if cobj.returncode != 0 or cobj.stderr:
        fail(f"{label}: clang sanitized IR compile failed",
             cobj.stdout, cobj.stderr)
    runtime = ROOT / "build-san" / "libanlangrt.a"
    if not runtime.is_file():
        runtime = ROOT / "build" / "libanlangrt.a"
    link = subprocess.run(
        [cc, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
         str(san_obj), str(runtime), "-lz", "-ldl", "-lm", "-lpthread",
         "-o", str(san_exe)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if link.returncode != 0 or link.stderr:
        fail(f"{label}: sanitized IR link failed", link.stdout, link.stderr)
    for repeat in range(2):
        proc = subprocess.run([str(san_exe)], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=sanitizer_env())
        check_sanitizer(f"{label} sanitized IR repeat {repeat + 1}",
                        proc.stderr)
        if proc.returncode != 0 or proc.stdout != expected:
            fail(f"{label} sanitized IR repeat {repeat + 1} mismatch",
                 f"rc={proc.returncode}",
                 f"stdout={proc.stdout!r}",
                 f"expected={expected!r}",
                 f"stderr={proc.stderr!r}")
    return emitted.stdout.decode("utf-8", "replace")


NEGATIVE_SOURCE = '''(anl 1
  (module neg.string_handles)
  (fn main
    (params)
    (ret u32)
    (effects io alloc)
    (if (not (str.eq (str.pinned (const i64 0)) ""))
      (do (return (const u32 1))) (do))
    (if (not (str.eq (str.pinned (const i64 -1)) ""))
      (do (return (const u32 2))) (do))
    (str.unpin (const i64 0))
    (str.unpin (const i64 -1))
    (if (not (str.eq (str.slice "abc" (const u64 99) (const u64 5)) ""))
      (do (return (const u32 3))) (do))
    (if (not (str.eq (str.slice "abc" (const u64 2) (const u64 99)) "c"))
      (do (return (const u32 4))) (do))
    (if (not (eq (str.compare "A" "B") (const i32 -1)))
      (do (return (const u32 5))) (do))
    (if (not (eq (str.compare "B" "A") (const i32 1)))
      (do (return (const u32 6))) (do))
    (if (not (eq (str.compare "ab" "abc") (const i32 -1)))
      (do (return (const u32 7))) (do))
    (bytes.free (const i64 0))
    (bytes.free (const i64 -1))
    (if (bytes.is_live (const i64 0))
      (do (return (const u32 8))) (do))
    (if (bytes.is_live (const i64 -1))
      (do (return (const u32 9))) (do))
    (if (bytes.append_str (const i64 0) "x")
      (do (return (const u32 10))) (do))
    (if (ne (bytes.get_u8 (const i64 0) (const u64 0) (const u32 77))
            (const u32 77))
      (do (return (const u32 11))) (do))
    (if (bytes.set_u8 (const i64 0) (const u64 0) (const u32 1))
      (do (return (const u32 12))) (do))
    (if (ne (bytes.len (const i64 0)) (const u64 0))
      (do (return (const u32 13))) (do))
    (if (ne (bytes.capacity (const i64 0)) (const u64 0))
      (do (return (const u32 14))) (do))
    (if (not (str.eq (bytes.to_string (const i64 0)) ""))
      (do (return (const u32 15))) (do))
    (if (not (str.eq (bytes.take_string (const i64 0)) ""))
      (do (return (const u32 16))) (do))
    (if (not (str.eq (bytes.slice_to_string (const i64 0)
                                             (const u64 0) (const u64 4)) ""))
      (do (return (const u32 17))) (do))
    (if (bytes.truncate (const i64 0) (const u64 0))
      (do (return (const u32 18))) (do))
    (if (bytes.reserve (const i64 0) (const u64 4))
      (do (return (const u32 19))) (do))
    (println "negative handles ok")
    (return (const u32 0))))
'''

NEGATIVE_COMPILE_TEMPLATE = '''(anl 1
  (module neg.thread_effect)
  (import "{lib}" (only spawn))
  (fn worker
    (params (x u64))
    (ret u64)
    (effects task)
    (return x))
  (fn main
    (params)
    (ret u32)
    (effects alloc)
    (let h (call spawn (fnref worker) (const u64 1)))
    (return (const u32 0))))
'''

CABI_SOURCE = '''(anl 1
  (module cabi.string_thread)
  (import "THREAD_LIB" (only spawn_alloc join))

  (fn check_str
    (params (seed u64) (iters u64))
    (ret u64)
    (effects alloc)
    (let i (const u64 0))
    (while (lt i iters)
      (do
        (let x (add seed i))
        (let ds (str.from_u64 x))
        (let tag (str.concat "c" ds))
        (let line (str.concat tag (str.repeat "-xy" (const u64 2))))
        (let upper (str.to_upper line))
        (if (not (str.eq (str.slice upper (const u64 0) (const u64 1)) "C"))
          (do (return (const u64 1))) (do))
        (if (not (eq (str.compare upper upper) (const i32 0)))
          (do (return (const u64 2))) (do))
        (if (not (eq (str.compare "A" "B") (const i32 -1)))
          (do (return (const u64 3))) (do))
        (if (not (str.eq (str.replace line "-xy-xy" "-q")
                         (str.concat tag "-q")))
          (do (return (const u64 4))) (do))
        (let pid (str.pin upper))
        (if (not (str.eq (str.pinned pid) upper))
          (do (str.unpin pid) (return (const u64 5))) (do))
        (str.unpin pid)
        (let b (bytes.new (const u64 2)))
        (let a1 (bytes.append_str b tag))
        (let a2 (bytes.append_str b upper))
        (if (not (and a1 a2))
          (do (bytes.free b) (return (const u64 6))) (do))
        (if (not (str.eq (bytes.to_string b) (str.concat tag upper)))
          (do (bytes.free b) (return (const u64 7))) (do))
        (if (ne (bytes.get_u8 b (const u64 9999) (const u32 88))
                (const u32 88))
          (do (bytes.free b) (return (const u64 8))) (do))
        (bytes.free b)
        (if (bytes.is_live b) (do (return (const u64 9))) (do))
        (bytes.free b)
        (if (bytes.is_live (const i64 0)) (do (return (const u64 10))) (do))
        (if (bytes.append_str (const i64 0) "x")
          (do (return (const u64 11))) (do))
        (if (not (str.eq (str.pinned (const i64 0)) ""))
          (do (return (const u64 12))) (do))
        (str.unpin (const i64 0))
        (set i (add i (const u64 1)))))
    (return (const u64 0)))

  (fn pin_worker
    (params (arg u64))
    (ret u64)
    (effects alloc task)
    (let s (str.pinned (cast wrap i64 arg)))
    (if (not (str.eq s "cabi-shared-pin-0123456789"))
      (do (return (const u64 1))) (do))
    (if (not (str.eq (str.slice s (const u64 0) (const u64 4)) "cabi"))
      (do (return (const u64 2))) (do))
    (return (const u64 0)))

  (fn thread_worker
    (params (seed u64))
    (ret u64)
    (effects alloc task)
    (return (call check_str seed (const u64 32))))

  (fn cabi_string_stress
    (params (seed u64) (iters u64))
    (ret u64)
    (effects alloc)
    (export c)
    (return (call check_str seed iters)))

  (fn cabi_thread_stress
    (params (seed u64))
    (ret u64)
    (effects alloc task)
    (export c)
    (let pinned (str.pin "cabi-shared-pin-0123456789"))
    (let hp (call spawn_alloc (fnref pin_worker) (cast wrap u64 pinned)))
    (let h0 (call spawn_alloc (fnref thread_worker) seed))
    (let h1 (call spawn_alloc (fnref thread_worker)
                (add seed (const u64 1))))
    (let bad (const u64 0))
    (if (eq hp (const i64 0)) (do (set bad (add bad (const u64 1)))) (do))
    (if (eq h0 (const i64 0)) (do (set bad (add bad (const u64 2)))) (do))
    (if (eq h1 (const i64 0)) (do (set bad (add bad (const u64 4)))) (do))
    (if (eq bad (const u64 0))
      (do
        (if (ne (call join hp) (const u64 0))
          (do (set bad (add bad (const u64 8)))) (do))
        (if (ne (call join h0) (const u64 0))
          (do (set bad (add bad (const u64 16)))) (do))
        (if (ne (call join h1) (const u64 0))
          (do (set bad (add bad (const u64 32)))) (do)))
      (do))
    (str.unpin pinned)
    (return bad)))
'''

ANLSO_SOURCE = '''(anl 1
  (module dyn.string_thread)
  (fn dyn_string_stress
    (params (seed u64) (iters u64))
    (ret u64)
    (effects alloc)
    (export c)
    (let i (const u64 0))
    (while (lt i iters)
      (do
        (let x (add seed i))
        (let ds (str.from_u64 x))
        (let tag (str.concat "a" ds))
        (let upper (str.to_upper tag))
        (if (not (str.eq (str.slice upper (const u64 0) (const u64 1)) "A"))
          (do (return (const u64 1))) (do))
        (if (not (eq (str.compare upper upper) (const i32 0)))
          (do (return (const u64 2))) (do))
        (let pid (str.pin upper))
        (if (not (str.eq (str.pinned pid) upper))
          (do (str.unpin pid) (return (const u64 3))) (do))
        (str.unpin pid)
        (let b (bytes.new (const u64 2)))
        (let ok (bytes.append_str b upper))
        (if (not ok)
          (do (bytes.free b) (return (const u64 4))) (do))
        (if (not (str.eq (bytes.to_string b) upper))
          (do (bytes.free b) (return (const u64 5))) (do))
        (bytes.free b)
        (if (bytes.is_live b) (do (return (const u64 6))) (do))
        (set i (add i (const u64 1)))))
    (return (const u64 0)))
  (fn main (params) (ret u32) (effects alloc) (return (const u32 0))))
'''

HOST_C = r'''#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

extern uint64_t cabi_string_stress(uint64_t seed, uint64_t iters);
extern uint64_t cabi_thread_stress(uint64_t seed);
typedef uint64_t (*stress_fn)(uint64_t, uint64_t);

#define NTHREADS 8
#define ROUNDS 6
#define ITERS 64

struct job {
  int kind;
  uint64_t seed;
  uint64_t result;
  stress_fn dyn;
};

static void *run_job(void *p) {
  struct job *j = (struct job *)p;
  if (j->kind == 0) {
    j->result = cabi_string_stress(j->seed, ITERS);
  } else if (j->kind == 1) {
    j->result = cabi_thread_stress(j->seed);
  } else {
    j->result = j->dyn(j->seed, ITERS);
  }
  return NULL;
}

int main(int argc, char **argv) {
  if (argc < 2) {
    fprintf(stderr, "usage: host <lib.anl.so>\n");
    return 2;
  }
  void *dl = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
  if (!dl) {
    fprintf(stderr, "dlopen failed: %s\n", dlerror());
    return 3;
  }
  stress_fn dyn = (stress_fn)dlsym(dl, "dyn_string_stress");
  if (!dyn) {
    fprintf(stderr, "dlsym failed: %s\n", dlerror());
    return 4;
  }
  for (int r = 0; r < ROUNDS; ++r) {
    pthread_t th[NTHREADS];
    struct job jobs[NTHREADS];
    for (int t = 0; t < NTHREADS; ++t) {
      jobs[t].kind = (t + r) % 3;
      jobs[t].seed = (uint64_t)(1000 + t * 17 + r);
      jobs[t].dyn = dyn;
      jobs[t].result = 1;
      if (pthread_create(&th[t], NULL, run_job, &jobs[t]) != 0) {
        fprintf(stderr, "pthread_create failed\n");
        return 5;
      }
    }
    for (int t = 0; t < NTHREADS; ++t) {
      if (pthread_join(th[t], NULL) != 0) {
        fprintf(stderr, "pthread_join failed\n");
        return 6;
      }
      if (jobs[t].result != 0) {
        fprintf(stderr, "round %d thread %d kind %d result %llu\n", r, t,
                jobs[t].kind, (unsigned long long)jobs[t].result);
        return 7;
      }
    }
  }
  /* Keep the dynamic library mapped until process exit: shared-library string
   * arenas are process-lifetime and have no generated main cleanup boundary. */
  printf("string thread safety c abi ok\n");
  return 0;
}
'''

tmp = Path(tempfile.mkdtemp(prefix="anlstrthread-"))
try:
    fixture = ROOT / "tests" / "cases" / "string_thread_safety.anl"

    # 1. Positive fixture: check, interpreter, sanitized interpreter, native.
    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0 or checked.stderr:
        fail("string_thread_safety.anl: check failed", checked.stdout,
             checked.stderr)

    interp = run([str(ANLANG), "run", str(fixture)])
    if interp.returncode != 0 or interp.stdout != EXPECTED_INTERP \
            or interp.stderr:
        fail("string_thread_safety.anl: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={interp.stdout!r}",
             f"stderr={interp.stderr!r}")

    interp_san = subprocess.run([str(ANLANG_SAN), "run", str(fixture)],
                                cwd=str(ROOT), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=sanitizer_env())
    check_sanitizer("string_thread_safety.anl sanitized interpreter",
                    interp_san.stderr)
    if interp_san.returncode != 0 or interp_san.stdout != EXPECTED_INTERP:
        fail("string_thread_safety.anl: sanitized interpreter mismatch",
             f"rc={interp_san.returncode}",
             f"stdout={interp_san.stdout!r}",
             f"stderr={interp_san.stderr!r}")

    emitted = run([str(ANLANG), "emit-llvm", str(fixture)])
    if emitted.returncode != 0 or emitted.stderr:
        fail("string_thread_safety.anl: emit-llvm failed",
             emitted.stdout, emitted.stderr)
    ir_text = emitted.stdout.decode("utf-8", "replace")
    for needle in ("@anl_str_lock", "atomicrmw xchg",
                   "@anl_str_lock_acquire", "@anl_str_lock_release",
                   "@anl_str_head", "@anl_bytes_live_head",
                   "@anl_str_pin_freelist", "@anl_alloc_or_abort",
                   "@anl_str_free_tracked", "@anl_str_cleanup"):
        if needle not in ir_text:
            fail(f"emitted IR missing thread-safe arena symbol {needle!r}")

    exe = tmp / "string_thread_safety"
    built = run([str(ANLANG), "build", str(fixture), "-o", str(exe)])
    if built.returncode != 0 or built.stderr:
        fail("string_thread_safety.anl: native build failed",
             built.stdout, built.stderr)
    for repeat in range(3):
        native = subprocess.run([str(exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=asan_env())
        check_sanitizer(f"string_thread_safety native repeat {repeat + 1}",
                        native.stderr)
        if native.returncode != 0 or native.stdout != EXPECTED_NATIVE:
            fail(f"string_thread_safety native repeat {repeat + 1} mismatch",
                 f"rc={native.returncode}",
                 f"stdout={native.stdout!r}",
                 f"stderr={native.stderr!r}")

    build_sanitized_ir(fixture, tmp, "string_thread_safety",
                       EXPECTED_NATIVE)
    print("[ok] fixture check/interpreter/native/ASan-UBSan-LSan")

    # 2. Negative compile case: missing task effect on spawn call.
    neg_effect = tmp / "neg_effect.anl"
    neg_effect.write_text(NEGATIVE_COMPILE_TEMPLATE.format(
        lib=ROOT / "lib" / "std" / "thread.anl"))
    bad = run([str(ANLANG), "check", str(neg_effect)])
    err = bad.stderr.decode("utf-8", "replace")
    if bad.returncode == 0 or "E_EFFECT_MISMATCH" not in err:
        fail("negative compile case: expected E_EFFECT_MISMATCH",
             bad.stdout, bad.stderr)

    # 3. Negative runtime handles/boundaries on both backends + sanitizers.
    neg_src = tmp / "negative_handles.anl"
    neg_src.write_text(NEGATIVE_SOURCE)
    checked = run([str(ANLANG), "check", str(neg_src)])
    if checked.returncode != 0 or checked.stderr:
        fail("negative_handles.anl: check failed", checked.stdout,
             checked.stderr)
    expected_neg_interp = b"negative handles ok\n0\n"
    expected_neg_native = b"negative handles ok\n"
    neg_interp = run([str(ANLANG), "run", str(neg_src)])
    if neg_interp.returncode != 0 or neg_interp.stdout != expected_neg_interp \
            or neg_interp.stderr:
        fail("negative_handles.anl: interpreter mismatch",
             f"rc={neg_interp.returncode}",
             f"stdout={neg_interp.stdout!r}",
             f"stderr={neg_interp.stderr!r}")
    neg_interp_san = subprocess.run([str(ANLANG_SAN), "run", str(neg_src)],
                                    cwd=str(ROOT), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,
                                    env=sanitizer_env())
    check_sanitizer("negative_handles.anl sanitized interpreter",
                    neg_interp_san.stderr)
    if neg_interp_san.returncode != 0 or \
            neg_interp_san.stdout != expected_neg_interp:
        fail("negative_handles.anl: sanitized interpreter mismatch",
             f"rc={neg_interp_san.returncode}",
             f"stdout={neg_interp_san.stdout!r}",
             f"stderr={neg_interp_san.stderr!r}")
    neg_exe = tmp / "negative_handles"
    built = run([str(ANLANG), "build", str(neg_src), "-o", str(neg_exe)])
    if built.returncode != 0 or built.stderr:
        fail("negative_handles.anl: native build failed",
             built.stdout, built.stderr)
    neg_native = subprocess.run([str(neg_exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=asan_env())
    check_sanitizer("negative_handles native", neg_native.stderr)
    if neg_native.returncode != 0 or neg_native.stdout != expected_neg_native:
        fail("negative_handles.anl: native mismatch",
             f"rc={neg_native.returncode}",
             f"stdout={neg_native.stdout!r}",
             f"stderr={neg_native.stderr!r}")
    build_sanitized_ir(neg_src, tmp, "negative_handles",
                       expected_neg_native)
    print("[ok] negative compile/runtime cases on interpreter and native")

    # 4. C ABI shared library plus native .anl.so dynamic library under a
    #    pthread host; the C ABI export also spawns std.thread workers.
    cabi_src = tmp / "cabi_string_thread.anl"
    cabi_src.write_text(CABI_SOURCE.replace(
        "THREAD_LIB", str(ROOT / "lib" / "std" / "thread.anl")))
    checked = run([str(ANLANG), "check", str(cabi_src)])
    if checked.returncode != 0 or checked.stderr:
        fail("cabi_string_thread.anl: check failed", checked.stdout,
             checked.stderr)
    shared_lib = tmp / "libstring_thread_cabi.so"
    built = run([str(ANLANG), "build", "--shared", str(cabi_src),
                 "-o", str(shared_lib)])
    if built.returncode != 0 or built.stderr:
        fail("cabi_string_thread.anl: shared build failed",
             built.stdout, built.stderr)

    anlso_src = tmp / "dyn_string_thread.anl"
    anlso_src.write_text(ANLSO_SOURCE)
    checked = run([str(ANLANG), "check", str(anlso_src)])
    if checked.returncode != 0 or checked.stderr:
        fail("dyn_string_thread.anl: check failed", checked.stdout,
             checked.stderr)
    anlso = tmp / "libstring_thread_dyn.anl.so"
    built = run([str(ANLANG), "build", "--anl-shared", str(anlso_src),
                 "-o", str(anlso)])
    if built.returncode != 0 or built.stderr:
        fail("dyn_string_thread.anl: anl-shared build failed",
             built.stdout, built.stderr)
    runtime_so = ROOT / "build" / "libanlangrt.so.1"
    if not runtime_so.is_file():
        fail("libanlangrt.so.1 missing; run make first")
    shutil.copyfile(runtime_so, tmp / "libanlangrt.so.1")

    nm = shutil.which("nm")
    if nm:
        for lib, syms in (
                (shared_lib, ("cabi_string_stress", "cabi_thread_stress")),
                (anlso, ("dyn_string_stress",))):
            p = subprocess.run([nm, "-D", "--defined-only", str(lib)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if p.returncode != 0:
                fail(f"nm failed for {lib}", p.stdout, p.stderr)
            text = p.stdout.decode("utf-8", "replace")
            for sym in syms:
                if f" {sym}" not in text:
                    fail(f"{lib.name} missing export {sym}")

    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        fail("no C compiler for C ABI host harness")
    if not compiler_supports_sanitizers(cc, tmp):
        fail("C compiler lacks ASan/UBSan support for C ABI host harness")
    host_src = tmp / "string_thread_host.c"
    host_src.write_text(HOST_C)
    host_exe = tmp / "string_thread_host"
    built = subprocess.run(
        [cc, "-O1", "-g", "-fsanitize=address,undefined",
         "-fno-omit-frame-pointer", "-pthread", str(host_src),
         str(shared_lib), f"-Wl,-rpath,{tmp}", "-ldl", "-lz", "-lm",
         "-o", str(host_exe)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if built.returncode != 0 or built.stderr:
        fail("compile C ABI host harness failed", built.stdout, built.stderr)
    host_env = sanitizer_env()
    host_env["LD_LIBRARY_PATH"] = str(tmp)
    for repeat in range(2):
        host = subprocess.run([str(host_exe), str(anlso)], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=host_env)
        check_sanitizer(f"C ABI/.anl.so host repeat {repeat + 1}",
                        host.stderr)
        if host.returncode != 0 or \
                host.stdout != b"string thread safety c abi ok\n":
            fail(f"C ABI/.anl.so host repeat {repeat + 1} mismatch",
                 f"rc={host.returncode}",
                 f"stdout={host.stdout!r}",
                 f"stderr={host.stderr!r}")
    print("[ok] std.thread + C ABI shared .so + native .anl.so concurrent host "
          "(ASan/UBSan/LSan)")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("string thread safety smoke ok")
