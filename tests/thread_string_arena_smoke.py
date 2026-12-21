#!/usr/bin/env python3
"""Stress the process-lifetime string arena from std.thread workers and from
concurrent C ABI library calls (shared .so and static archive)."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = Path(os.environ.get("ANLANG") or (ROOT / "build" / "anlangc"))
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "ERROR: ThreadSanitizer", "SUMMARY: AddressSanitizer",
                   "runtime error:"):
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


CABI_SOURCE = '''(anl 1
  (module cabi.thread_arena)
  (fn arena_stress
    (params (seed u64) (iters u64))
    (ret u64)
    (effects alloc)
    (export c)
    (let acc (const u64 0))
    (let i (const u64 0))
    (while (lt i iters) (do
      (let x (add seed i))
      (let ds (str.from_u64 x))
      (let tag (str.concat "c" ds))
      (let line (str.concat tag (str.repeat "-xy" (const u64 2))))
      (let upper (str.to_upper line))
      (set acc (add acc (str.len upper)))
      (if (not (str.eq (str.slice upper (const u64 0) (const u64 1)) "C"))
        (do (set acc (add acc (const u64 1099511627776)))) (do))
      (let pid (str.pin upper))
      (let ps (str.pinned pid))
      (if (not (str.eq ps upper))
        (do (set acc (add acc (const u64 1099511627776)))) (do))
      (set acc (add acc (str.len ps)))
      (str.unpin pid)
      (let b (bytes.new (const u64 2)))
      (let a1 (bytes.append_str b tag))
      (let a2 (bytes.append_str b upper))
      (if (not (and a1 a2))
        (do (set acc (add acc (const u64 1099511627776)))) (do))
      (let bstr (bytes.to_string b))
      (if (not (str.eq bstr (str.concat tag upper)))
        (do (set acc (add acc (const u64 1099511627776)))) (do))
      (set acc (add acc (str.len bstr)))
      (bytes.free b)
      (let tb (bytes.new (const u64 4)))
      (let tok (bytes.append_str tb tag))
      (let taken (bytes.take_string tb))
      (bytes.free tb)
      (if (not (and tok (str.eq taken tag)))
        (do (set acc (add acc (const u64 1099511627776)))) (do))
      (set acc (add acc (str.len taken)))
      (set i (add i (const u64 1)))))
    (return acc)))
'''

CABI_HARNESS = r'''#include <pthread.h>
#include <stdint.h>
#include <stdio.h>

extern uint64_t arena_stress(uint64_t seed, uint64_t iters);

#define NTHREADS 8
#define ROUNDS 8
#define ITERS 160

struct job {
  uint64_t seed;
  uint64_t iters;
  uint64_t result;
};

static void *run_job(void *p) {
  struct job *j = (struct job *)p;
  j->result = arena_stress(j->seed, j->iters);
  return NULL;
}

int main(void) {
  uint64_t baseline[NTHREADS];
  for (int t = 0; t < NTHREADS; ++t)
    baseline[t] = arena_stress((uint64_t)(1000 + t), ITERS);

  for (int r = 0; r < ROUNDS; ++r) {
    pthread_t th[NTHREADS];
    struct job jobs[NTHREADS];
    for (int t = 0; t < NTHREADS; ++t) {
      jobs[t].seed = (uint64_t)(1000 + t);
      jobs[t].iters = ITERS;
      jobs[t].result = 0;
      if (pthread_create(&th[t], NULL, run_job, &jobs[t]) != 0) {
        fprintf(stderr, "pthread_create failed\n");
        return 1;
      }
    }
    for (int t = 0; t < NTHREADS; ++t) {
      if (pthread_join(th[t], NULL) != 0) {
        fprintf(stderr, "pthread_join failed\n");
        return 1;
      }
      if (jobs[t].result != baseline[t]) {
        fprintf(stderr, "round %d thread %d mismatch: %llu != %llu\n", r, t,
                (unsigned long long)jobs[t].result,
                (unsigned long long)baseline[t]);
        return 1;
      }
    }
  }
  printf("c abi arena stress ok\n");
  return 0;
}
'''


def expected_stress_total():
    total = 0
    for seed in range(100, 108):
        for i in range(256):
            digits = len(str(seed + i))
            total += 7 * digits + 33
    return total


tmp = Path(tempfile.mkdtemp(prefix="anlthreadarena-"))
try:
    fixture = ROOT / "tests" / "cases" / "thread_string_arena.anl"
    expected_value = expected_stress_total()
    expected_native = f"{expected_value}\n".encode()
    expected_interp = f"{expected_value}\n0\n".encode()

    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0 or checked.stderr:
        fail("thread_string_arena.anl: check failed", checked.stdout,
             checked.stderr)

    interp = run([str(ANLANG), "run", str(fixture)])
    if interp.returncode != 0 or interp.stdout != expected_interp \
            or interp.stderr:
        fail("thread_string_arena.anl: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={interp.stdout!r}",
             f"stderr={interp.stderr!r}")

    emitted = run([str(ANLANG), "emit-llvm", str(fixture)])
    if emitted.returncode != 0 or emitted.stderr:
        fail("thread_string_arena.anl: emit-llvm failed", emitted.stderr)
    ir_text = emitted.stdout.decode("utf-8", "replace")
    for needle in ("@anl_str_lock", "atomicrmw xchg",
                   "@anl_str_lock_acquire", "@anl_str_lock_release"):
        if needle not in ir_text:
            fail(f"emitted IR missing thread-safe arena helper {needle!r}")

    exe = tmp / "thread_string_arena"
    built = run([str(ANLANG), "build", str(fixture), "-o", str(exe)])
    if built.returncode != 0 or built.stderr:
        fail("thread_string_arena.anl: native build failed", built.stdout,
             built.stderr)

    env = asan_env()
    for repeat in range(3):
        native = subprocess.run([str(exe)], cwd=str(ROOT),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env)
        check_sanitizer(f"thread_string_arena native repeat {repeat + 1}",
                        native.stderr)
        if native.returncode != 0 or native.stdout != expected_native:
            fail(f"thread_string_arena native repeat {repeat + 1} mismatch",
                 f"rc={native.returncode}",
                 f"stdout={native.stdout!r}",
                 f"stderr={native.stderr!r}")

    # Build an instrumented native binary from the emitted IR when the local
    # clang/cc toolchain can provide the sanitizer runtimes.
    ll_path = tmp / "thread_string_arena.ll"
    ll_path.write_text(ir_text)
    clang = shutil.which("clang")
    cc = shutil.which("cc") or shutil.which("gcc")
    if clang and cc and compiler_supports_sanitizers(cc, tmp):
        san_obj = tmp / "thread_string_arena_san.o"
        san_exe = tmp / "thread_string_arena_san"
        cobj = subprocess.run(
            [clang, "-O1", "-g", "-fsanitize=address,undefined",
             "-fno-omit-frame-pointer", "-c", "-x", "ir", str(ll_path),
             "-o", str(san_obj)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if cobj.returncode == 0:
            runtime = ROOT / "build" / "libanlangrt.a"
            link = subprocess.run(
                [cc, "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                 str(san_obj), str(runtime), "-lz", "-ldl", "-lm", "-lpthread",
                 "-o", str(san_exe)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if link.returncode == 0:
                san_run = subprocess.run([str(san_exe)], cwd=str(ROOT),
                                         stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE)
                check_sanitizer("thread_string_arena sanitized IR", san_run.stderr)
                if san_run.returncode != 0 or san_run.stdout != expected_native:
                    fail("thread_string_arena sanitized IR mismatch",
                         f"rc={san_run.returncode}",
                         f"stdout={san_run.stdout!r}",
                         f"stderr={san_run.stderr!r}")

    # C ABI shared library and static archive under a pthread host hammer.
    cabi_src = tmp / "cabi_arena.anl"
    cabi_src.write_text(CABI_SOURCE)
    checked = run([str(ANLANG), "check", str(cabi_src)])
    if checked.returncode != 0 or checked.stderr:
        fail("cabi_arena.anl: check failed", checked.stdout, checked.stderr)

    harness_c = tmp / "arena_harness.c"
    harness_c.write_text(CABI_HARNESS)

    shared_lib = tmp / "libcabi_arena.so"
    built = run([str(ANLANG), "build", "--shared", str(cabi_src),
                 "-o", str(shared_lib)])
    if built.returncode != 0 or built.stderr:
        fail("cabi_arena.anl: shared build failed", built.stdout, built.stderr)

    static_lib = tmp / "libcabi_arena.anla"
    built = run([str(ANLANG), "build", "--static", str(cabi_src),
                 "-o", str(static_lib)])
    if built.returncode != 0 or built.stderr:
        fail("cabi_arena.anl: static build failed", built.stdout, built.stderr)

    if not cc:
        fail("no C compiler for C ABI host harness")

    san_flags = []
    if compiler_supports_sanitizers(cc, tmp):
        san_flags = ["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]

    shared_harness = tmp / "arena_shared_harness"
    built = run([cc, "-O2", *san_flags, "-pthread", str(harness_c),
                 str(shared_lib), f"-Wl,-rpath,{tmp}", "-lz", "-ldl", "-lm",
                 "-o", str(shared_harness)])
    if built.returncode != 0:
        fail("compile shared C ABI harness failed", built.stdout, built.stderr)
    for repeat in range(2):
        host = run([str(shared_harness)])
        check_sanitizer(f"shared C ABI harness repeat {repeat + 1}", host.stderr)
        if host.returncode != 0 or host.stdout != b"c abi arena stress ok\n":
            fail(f"shared C ABI harness repeat {repeat + 1} failed",
                 f"rc={host.returncode}",
                 f"stdout={host.stdout!r}",
                 f"stderr={host.stderr!r}")

    static_harness = tmp / "arena_static_harness"
    built = run([cc, "-O2", *san_flags, "-pthread", str(harness_c),
                 str(static_lib), "-lz", "-ldl", "-lm", "-o", str(static_harness)])
    if built.returncode != 0:
        fail("compile static C ABI harness failed", built.stdout, built.stderr)
    for repeat in range(2):
        host = run([str(static_harness)])
        check_sanitizer(f"static C ABI harness repeat {repeat + 1}", host.stderr)
        if host.returncode != 0 or host.stdout != b"c abi arena stress ok\n":
            fail(f"static C ABI harness repeat {repeat + 1} failed",
                 f"rc={host.returncode}",
                 f"stdout={host.stdout!r}",
                 f"stderr={host.stderr!r}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("thread arena smoke ok")
