#!/usr/bin/env python3
"""Verify high-level std.os io_uring accept/connect ops on interpreter and native."""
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


def check_backends(name, src, expected, tmpdir):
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
    skipped = b"SKIP io_uring unavailable" in iout
    if not skipped and iout != expected:
        fail(f"{name}: interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={iout!r}",
             f"stderr={interp.stderr!r}")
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
    if not skipped and nout != iout:
        fail(f"{name}: interpreter/native stdout mismatch",
             f"interpreter={iout!r}",
             f"native={nout!r}")
    if not skipped and nout != expected:
        fail(f"{name}: native mismatch", f"stdout={nout!r}")
    if skipped:
        if not nout.startswith(b"SKIP io_uring unavailable"):
            fail(f"{name}: native did not report the same skip", nout)
        print(f"{name}: {iout.decode('utf-8', 'replace').strip()}")
    return iout, nout, skipped


FIXTURE = f'''(anl 1 (module io_uring_sock)
  (import "{ROOT}/lib/std/os.anl" (only io_uring_init io_uring_prep_accept io_uring_prep_connect io_uring_submit io_uring_peek io_uring_result io_uring_user_data io_uring_destroy errno socket_stream set_reuseaddr bind_v4 local_port listen fd_close af_inet))
  (import "{ROOT}/lib/std/io.anl" (only println_i64 println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string concat format_i64))
  (import "{ROOT}/lib/std/errno.anl" (only enosys eperm einval ebadf))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))

  ;; Retry peek up to 50 rounds; submit(1, -1) and sleep between misses.
  ;; Returns the CQE res for ud, or -777777777 when no completion was found.
  (fn wait_cqe
    (params (hh i64) (ud u64)) (ret i64) (effects io alloc abort)
    (let res (const i64 -777777777))
    (let found (const bool false))
    (let tries (const u32 0))
    (while (and (not found) (lt tries (const u32 50)))
      (do
        (let n (call io_uring_peek hh (const u32 8)))
        (if (lt n (const i64 0))
          (do (set tries (const u32 50)))
          (do
            (let cnt (cast wrap u64 n))
            (let j (const u64 0))
            (while (lt j cnt)
              (do
                (if (eq (call io_uring_user_data hh j) ud)
                  (do
                    (set found (const bool true))
                    (set res (call io_uring_result hh j)))
                  (do))
                (set j (add j (const u64 1)))))))
        (if (and (not found) (lt tries (const u32 50)))
          (do
            (let s (call io_uring_submit hh (const i64 1) (const i64 -1)))
            (if (lt s (const i64 0))
              (do (set tries (const u32 50)))
              (do
                (call sleep_ms (const u64 1))
                (set tries (add tries (const u32 1))))))
          (do))))
    (return res))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let h (call io_uring_init (const u32 8)))
    (if (lt h (const i64 0))
      (do
        (let e (call errno))
        (if (or (eq e (call enosys)) (eq e (call eperm)))
          (do
            (call println_string (call concat "SKIP io_uring unavailable errno=" (call format_i64 e)))
            (return (const u32 0)))
          (do
            (call println_string (call concat "io_uring init failed errno=" (call format_i64 e)))
            (return (const u32 2)))))
      (do))
    (call println_string "REAL io_uring ring available")

    ;; Loopback listener + client sockets.
    (let lfd (call socket_stream (call af_inet)))
    (if (le lfd (const i64 0))
      (do (call println_string "listener socket failed") (return (const u32 3))) (do))
    (if (not (call set_reuseaddr lfd))
      (do (call println_string "set_reuseaddr failed") (return (const u32 4))) (do))
    (if (not (call bind_v4 lfd "127.0.0.1" (const u32 0)))
      (do (call println_string "bind_v4 failed") (return (const u32 5))) (do))
    (let port (call local_port lfd))
    (if (le port (const i64 0))
      (do (call println_string "local_port failed") (return (const u32 6))) (do))
    (let port_u32 (cast wrap u32 port))
    (if (not (call listen lfd (const u32 8)))
      (do (call println_string "listen failed") (return (const u32 7))) (do))
    (let cfd (call socket_stream (call af_inet)))
    (if (le cfd (const i64 0))
      (do (call println_string "client socket failed") (return (const u32 8))) (do))

    ;; Stale handle after destroy.
    (if (not (call io_uring_destroy h))
      (do (call println_string "destroy h failed") (return (const u32 9))) (do))
    (let stale (call io_uring_prep_accept h cfd (const u32 0)))
    (if (ne stale (const u64 0))
      (do (call println_string "stale prep_accept unexpected") (return (const u32 10))) (do))
    (if (ne (call errno) (call ebadf))
      (do (call println_string "stale prep_accept errno mismatch") (return (const u32 11))) (do))
    (call println_string "NEG accept stale handle EBADF")

    (let h2 (call io_uring_init (const u32 8)))
    (if (le h2 (const i64 0))
      (do (call println_string "ring init h2 failed") (return (const u32 12))) (do))

    ;; Accept negative validation.
    (let badfd (call io_uring_prep_accept h2 (const i64 -1) (const u32 0)))
    (if (ne badfd (const u64 0))
      (do (call println_string "accept neg fd unexpected") (return (const u32 13))) (do))
    (if (ne (call errno) (call ebadf))
      (do (call println_string "accept neg fd errno mismatch") (return (const u32 14))) (do))
    (call println_string "NEG accept negative fd EBADF")

    (let badflags (call io_uring_prep_accept h2 lfd (const u32 256)))
    (if (ne badflags (const u64 0))
      (do (call println_string "accept bad flags unexpected") (return (const u32 15))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "accept bad flags errno mismatch") (return (const u32 16))) (do))
    (call println_string "NEG accept invalid flags EINVAL")

    ;; Connect negative validation.
    (let badip (call io_uring_prep_connect h2 cfd "999.1.1.1" (const u32 80)))
    (if (ne badip (const u64 0))
      (do (call println_string "connect bad ip unexpected") (return (const u32 17))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "connect bad ip errno mismatch") (return (const u32 18))) (do))
    (call println_string "NEG connect invalid ip EINVAL")

    (let badport (call io_uring_prep_connect h2 cfd "127.0.0.1" (const u32 70000)))
    (if (ne badport (const u64 0))
      (do (call println_string "connect bad port unexpected") (return (const u32 19))) (do))
    (if (ne (call errno) (call einval))
      (do (call println_string "connect bad port errno mismatch") (return (const u32 20))) (do))
    (call println_string "NEG connect invalid port EINVAL")

    (let badnfd (call io_uring_prep_connect h2 (const i64 -1) "127.0.0.1" (const u32 80)))
    (if (ne badnfd (const u64 0))
      (do (call println_string "connect neg fd unexpected") (return (const u32 21))) (do))
    (if (ne (call errno) (call ebadf))
      (do (call println_string "connect neg fd errno mismatch") (return (const u32 22))) (do))
    (call println_string "NEG connect negative fd EBADF")

    ;; Loopback connect -> accept.
    (let udc (call io_uring_prep_connect h2 cfd "127.0.0.1" port_u32))
    (if (eq udc (const u64 0))
      (do (call println_string "prep_connect failed") (return (const u32 23))) (do))
    (let sc (call io_uring_submit h2 (const i64 1) (const i64 -1)))
    (if (lt sc (const i64 0))
      (do (call println_string "submit connect failed") (return (const u32 24))) (do))
    (let cres (call wait_cqe h2 udc))
    (if (ne cres (const i64 0))
      (do (call println_string (call concat "connect res mismatch=" (call format_i64 cres)))
          (return (const u32 25)))
      (do))
    (call println_string (call concat "CONNECT res=" (call format_i64 cres)))

    (let uda (call io_uring_prep_accept h2 lfd (const u32 0)))
    (if (eq uda (const u64 0))
      (do (call println_string "prep_accept failed") (return (const u32 26))) (do))
    (let sa (call io_uring_submit h2 (const i64 1) (const i64 -1)))
    (if (lt sa (const i64 0))
      (do (call println_string "submit accept failed") (return (const u32 27))) (do))
    (let ares (call wait_cqe h2 uda))
    (if (le ares (const i64 0))
      (do (call println_string (call concat "accept res invalid=" (call format_i64 ares)))
          (return (const u32 28)))
      (do))
    (call println_string "ACCEPT fd>0")
    (let afd ares)
    (if (not (call fd_close afd))
      (do (call println_string "accepted fd close failed") (return (const u32 29))) (do))
    (if (not (call fd_close cfd))
      (do (call println_string "client fd close failed") (return (const u32 30))) (do))
    (if (not (call fd_close lfd))
      (do (call println_string "listener fd close failed") (return (const u32 31))) (do))
    (if (not (call io_uring_destroy h2))
      (do (call println_string "destroy h2 failed") (return (const u32 32))) (do))

    (call println_string "io uring sock smoke ok")
    (return (const u32 0))))
'''


tmp = Path(tempfile.mkdtemp(prefix="anliouringsock-"))
try:
    src = tmp / "io_uring_sock.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"REAL io_uring ring available",
        b"NEG accept stale handle EBADF",
        b"NEG accept negative fd EBADF",
        b"NEG accept invalid flags EINVAL",
        b"NEG connect invalid ip EINVAL",
        b"NEG connect invalid port EINVAL",
        b"NEG connect negative fd EBADF",
        b"CONNECT res=0",
        b"ACCEPT fd>0",
        b"io uring sock smoke ok",
    ]) + b"\n"
    iout, nout, skipped = check_backends("io_uring_sock", src, expected, tmp)
    if not skipped:
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("io uring sock smoke ok")
