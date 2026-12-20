#!/usr/bin/env python3
"""Verify std.os IOCP overlapped I/O primitives compile to ENOSYS stubs on non-Windows platforms."""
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
        fail(f"{name}: expected ENOSYS iocp overlapped stubs on Linux", iout)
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


FIXTURE = f'''(anl 1 (module iocp_overlapped_stub)
  (import "{ROOT}/lib/std/os.anl" (only iocp_create iocp_overlapped_recv iocp_overlapped_send iocp_overlapped_accept iocp_overlapped_connect iocp_event_fd iocp_recv_data errno))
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
        (call println_string "SKIP iocp overlapped stub smoke (real platform)")
        (return (const u32 0)))
      (do))
    (if (ne (call errno) (call enosys))
      (do
        (call println_string "SKIP iocp overlapped stub smoke (real platform)")
        (return (const u32 0)))
      (do))

    ;; Overlapped submission ops return false with ENOSYS on stubs.
    (if (call iocp_overlapped_recv (const i64 1) (const i64 0) (const u64 16))
      (do (call println_string "iocp_overlapped_recv stub returned true") (return (const u32 2))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_overlapped_recv stub errno mismatch") (return (const u32 3))) (do))
    (call println_string "iocp overlapped recv stub errno=38")

    (if (call iocp_overlapped_send (const i64 1) (const i64 0) "hello")
      (do (call println_string "iocp_overlapped_send stub returned true") (return (const u32 4))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_overlapped_send stub errno mismatch") (return (const u32 5))) (do))
    (call println_string "iocp overlapped send stub errno=38")

    (if (call iocp_overlapped_accept (const i64 1) (const i64 0))
      (do (call println_string "iocp_overlapped_accept stub returned true") (return (const u32 6))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_overlapped_accept stub errno mismatch") (return (const u32 7))) (do))
    (call println_string "iocp overlapped accept stub errno=38")

    (if (call iocp_overlapped_connect (const i64 1) (const i64 0) "127.0.0.1" (const u32 80))
      (do (call println_string "iocp_overlapped_connect stub returned true") (return (const u32 8))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_overlapped_connect stub errno mismatch") (return (const u32 9))) (do))
    (call println_string "iocp overlapped connect stub errno=38")

    ;; Completion accessors return 0 / "" with ENOSYS on stubs.
    (if (ne (call iocp_event_fd (const u64 0)) (const i64 0))
      (do (call println_string "iocp_event_fd stub value nonzero") (return (const u32 10))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_event_fd stub errno mismatch") (return (const u32 11))) (do))
    (if (ne (call iocp_event_fd (const u64 64)) (const i64 0))
      (do (call println_string "iocp_event_fd out of range nonzero") (return (const u32 12))) (do))
    (call println_string "iocp event_fd stub value=0 errno=38")

    (if (not (str.eq (call iocp_recv_data (const u64 0)) ""))
      (do (call println_string "iocp_recv_data stub value nonempty") (return (const u32 13))) (do))
    (if (ne (call errno) (call enosys))
      (do (call println_string "iocp_recv_data stub errno mismatch") (return (const u32 14))) (do))
    (if (not (str.eq (call iocp_recv_data (const u64 64)) ""))
      (do (call println_string "iocp_recv_data out of range nonempty") (return (const u32 15))) (do))
    (call println_string "iocp recv_data stub empty errno=38")

    (call println_string "iocp overlapped stub smoke ok")
    (return (const u32 0))))
'''


tmp = Path(tempfile.mkdtemp(prefix="anliocpoverlappedstub-"))
try:
    src = tmp / "iocp_overlapped_stub.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"iocp overlapped recv stub errno=38",
        b"iocp overlapped send stub errno=38",
        b"iocp overlapped accept stub errno=38",
        b"iocp overlapped connect stub errno=38",
        b"iocp event_fd stub value=0 errno=38",
        b"iocp recv_data stub empty errno=38",
        b"iocp overlapped stub smoke ok",
    ]) + b"\n"
    skip_expected = b"SKIP iocp overlapped stub smoke (real platform)\n"
    iout, nout, skipped = check_backends("iocp_overlapped_stub", src, expected,
                                         skip_expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("iocp overlapped stub smoke ok")
