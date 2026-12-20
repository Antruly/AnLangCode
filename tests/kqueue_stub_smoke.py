#!/usr/bin/env python3
"""Verify std.os kqueue primitives compile to ENOSYS stubs on non-BSD platforms."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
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


def check_asan_stderr(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def check_backends(name, src, expected, skip_expected, tmpdir):
    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail(f"{name}: check failed", checked.stdout, checked.stderr)
    interp = run([str(ANLANG), "run", str(src)])
    iout = interp.stdout
    if iout == expected + b"0\n":
        iout = expected
    if interp.returncode != 0 or interp.stderr.strip():
        fail(f"{name}: interpreter failed",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    skipped = iout == skip_expected
    if not skipped and iout != expected:
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
    if skipped and sys.platform.startswith("linux"):
        fail(f"{name}: expected ENOSYS kqueue stubs on Linux", iout)
    exe = tmpdir / name
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail(f"{name}: native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=asan_env())
    check_asan_stderr(name, native.stderr)
    nout = native.stdout
    if native.returncode != 0 or native.stderr.strip():
        fail(f"{name}: native failed",
             f"rc={native.returncode}",
             f"stdout={nout!r}",
             f"stderr={native.stderr!r}")
    if nout != iout:
        fail(f"{name}: interpreter/native stdout mismatch",
             f"interpreter={iout!r}",
             f"native={nout!r}")
    if not skipped and nout != expected:
        fail(f"{name}: native mismatch", f"stdout={nout!r}")
    if skipped:
        print(f"{name}: {iout.decode('utf-8', 'replace').strip()}")
    return iout, nout, skipped


FIXTURE = f'''(anl 1 (module kqueue_stub)
  (import "{ROOT}/lib/std/os.anl" (only kqueue_create kqueue_close kqueue_add kqueue_remove kqueue_wait kqueue_event_token kqueue_event_filter kqueue_event_flags kqueue_event_data kqueue_timer_set kqueue_user_trigger errno))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/errno.anl" (only enosys))

  (fn main
    (params)
    (ret u32)
    (effects io abort)
    ;; On BSD/macOS the real implementation is active; skip explicitly there.
    (let h (call kqueue_create))
    (if (ne h (const i64 -1))
      (do
        (call println_string "SKIP kqueue stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (if (ne (call errno) (call enosys))
      (do
        (call println_string "SKIP kqueue stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (call println_string "kqueue stub create ENOSYS")

    ;; kqueue_wait returns -1 with ENOSYS.
    (let w (call kqueue_wait (const i64 1) (const u32 64) (const i64 0)))
    (if (ne w (const i64 -1))
      (do (call println_string "kqueue wait result mismatch") (return (const u32 2))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue wait errno mismatch") (return (const u32 3))) (do))
    (call println_string "kqueue stub wait ENOSYS")

    ;; All boolean operations return false and set ENOSYS.
    (if (call kqueue_close (const i64 1))
      (do (call println_string "kqueue close returned true") (return (const u32 4))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue close errno mismatch") (return (const u32 5))) (do))

    (if (call kqueue_add (const i64 1) (const i64 0) (const i32 -1) (const u32 1) (const u32 0) (const i64 0) (const u64 7))
      (do (call println_string "kqueue add returned true") (return (const u32 6))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue add errno mismatch") (return (const u32 7))) (do))

    (if (call kqueue_remove (const i64 1) (const i64 0) (const i32 -1))
      (do (call println_string "kqueue remove returned true") (return (const u32 8))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue remove errno mismatch") (return (const u32 9))) (do))

    (if (call kqueue_timer_set (const i64 1) (const u64 7) (const i64 100) (const i64 0))
      (do (call println_string "kqueue timer_set returned true") (return (const u32 10))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue timer_set errno mismatch") (return (const u32 11))) (do))

    (if (call kqueue_user_trigger (const i64 1) (const u64 7))
      (do (call println_string "kqueue user_trigger returned true") (return (const u32 12))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue user_trigger errno mismatch") (return (const u32 13))) (do))
    (call println_string "kqueue stub bool false")

    ;; Event getters return zero on stubs.
    (if (ne (call kqueue_event_token (const u64 0)) (const u64 0))
      (do (call println_string "kqueue token nonzero") (return (const u32 14))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "kqueue token errno mismatch") (return (const u32 15))) (do))
    (if (ne (call kqueue_event_filter (const u64 1)) (const i32 0))
      (do (call println_string "kqueue filter nonzero") (return (const u32 16))) (do))
    (if (ne (call kqueue_event_flags (const u64 2)) (const u32 0))
      (do (call println_string "kqueue flags nonzero") (return (const u32 17))) (do))
    (if (ne (call kqueue_event_data (const u64 3)) (const i64 0))
      (do (call println_string "kqueue data nonzero") (return (const u32 18))) (do))
    (call println_string "kqueue stub getters zero")

    (call println_string "kqueue stub smoke ok")
    (return (const u32 0))))
'''


tmp = Path(tempfile.mkdtemp(prefix="anlkqueuestub-"))
try:
    src = tmp / "kqueue_stub.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"kqueue stub create ENOSYS",
        b"kqueue stub wait ENOSYS",
        b"kqueue stub bool false",
        b"kqueue stub getters zero",
        b"kqueue stub smoke ok",
    ]) + b"\n"
    skip_expected = b"SKIP kqueue stub smoke (real platform)\n"
    iout, nout, skipped = check_backends("kqueue_stub", src, expected,
                                         skip_expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("kqueue stub smoke ok")
