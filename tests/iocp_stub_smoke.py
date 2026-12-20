#!/usr/bin/env python3
"""Verify std.os IOCP primitives compile to ENOSYS stubs on non-Windows platforms."""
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
        fail(f"{name}: expected ENOSYS iocp stubs on Linux", iout)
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


FIXTURE = f'''(anl 1 (module iocp_stub)
  (import "{ROOT}/lib/std/os.anl" (only iocp_create iocp_associate iocp_wait iocp_event_key iocp_event_bytes iocp_event_status iocp_event_token iocp_close errno))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_u64 println_bool))
  (import "{ROOT}/lib/std/errno.anl" (only enosys))

  (fn main
    (params)
    (ret u32)
    (effects io abort)
    ;; On Windows the real implementation is active; skip explicitly there.
    (let h (call iocp_create (const u32 0)))
    (if (ne h (const i64 -1))
      (do
        (call println_string "SKIP iocp stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (if (ne (call errno) (call enosys))
      (do
        (call println_string "SKIP iocp stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (call println_string "iocp_create stub errno=38")

    ;; iocp_associate returns false with ENOSYS on stubs.
    (if (call iocp_associate (const i64 1) (const i64 0) (const u64 7))
      (do (call println_string "iocp_associate stub returned true") (return (const u32 2))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_associate stub errno mismatch") (return (const u32 3))) (do))
    (call println_string "iocp_associate stub errno=38")

    ;; iocp_wait returns -1 with ENOSYS on stubs.
    (if (ne (call iocp_wait (const i64 1) (const i64 0)) (const i64 -1))
      (do (call println_string "iocp_wait stub result mismatch") (return (const u32 4))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_wait stub errno mismatch") (return (const u32 5))) (do))
    (call println_string "iocp_wait stub errno=38")

    ;; iocp_close returns false with ENOSYS on stubs.
    (if (call iocp_close (const i64 1))
      (do (call println_string "iocp_close stub returned true") (return (const u32 6))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_close stub errno mismatch") (return (const u32 7))) (do))
    (call println_string "iocp_close stub errno=38")

    ;; Event getters return 0 out of range and set ENOSYS on stubs.
    (if (ne (call iocp_event_key (const u64 0)) (const u64 0))
      (do (call println_string "iocp_event_key index 0 nonzero") (return (const u32 8))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_event_key errno mismatch") (return (const u32 9))) (do))
    (if (ne (call iocp_event_key (const u64 64)) (const u64 0))
      (do (call println_string "iocp_event_key index 64 nonzero") (return (const u32 10))) (do))
    (call println_string "iocp_event_key stub out_of_range=0")

    (if (ne (call iocp_event_bytes (const u64 0)) (const u64 0))
      (do (call println_string "iocp_event_bytes index 0 nonzero") (return (const u32 11))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_event_bytes errno mismatch") (return (const u32 12))) (do))
    (if (ne (call iocp_event_bytes (const u64 64)) (const u64 0))
      (do (call println_string "iocp_event_bytes index 64 nonzero") (return (const u32 13))) (do))
    (call println_string "iocp_event_bytes stub out_of_range=0")

    (if (ne (call iocp_event_status (const u64 0)) (const u64 0))
      (do (call println_string "iocp_event_status index 0 nonzero") (return (const u32 14))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_event_status errno mismatch") (return (const u32 15))) (do))
    (if (ne (call iocp_event_status (const u64 64)) (const u64 0))
      (do (call println_string "iocp_event_status index 64 nonzero") (return (const u32 16))) (do))
    (call println_string "iocp_event_status stub out_of_range=0")

    (if (ne (call iocp_event_token (const u64 0)) (const u64 0))
      (do (call println_string "iocp_event_token index 0 nonzero") (return (const u32 17))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_event_token errno mismatch") (return (const u32 18))) (do))
    (if (ne (call iocp_event_token (const u64 64)) (const u64 0))
      (do (call println_string "iocp_event_token index 64 nonzero") (return (const u32 19))) (do))
    (call println_string "iocp_event_token stub out_of_range=0")

    (call println_string "iocp stub smoke ok")
    (return (const u32 0))))
'''


tmp = Path(tempfile.mkdtemp(prefix="anliocpstub-"))
try:
    src = tmp / "iocp_stub.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"iocp_create stub errno=38",
        b"iocp_associate stub errno=38",
        b"iocp_wait stub errno=38",
        b"iocp_close stub errno=38",
        b"iocp_event_key stub out_of_range=0",
        b"iocp_event_bytes stub out_of_range=0",
        b"iocp_event_status stub out_of_range=0",
        b"iocp_event_token stub out_of_range=0",
        b"iocp stub smoke ok",
    ]) + b"\n"
    skip_expected = b"SKIP iocp stub smoke (real platform)\n"
    iout, nout, skipped = check_backends("iocp_stub", src, expected,
                                         skip_expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("iocp stub smoke ok")
