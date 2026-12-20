#!/usr/bin/env python3
"""Verify high-level std.os io_uring read/write/poll/close ops on interpreter and native."""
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


FIXTURE = f'''(anl 1 (module io_uring_ops)
  (import "{ROOT}/lib/std/os.anl" (only io_uring_init io_uring_prep_read io_uring_prep_write io_uring_prep_poll io_uring_prep_close io_uring_submit io_uring_peek io_uring_result io_uring_user_data io_uring_destroy errno pipe pipe_write fd_close write read_event))
  (import "{ROOT}/lib/std/string.anl" (only println_string concat format_i64))
  (import "{ROOT}/lib/std/errno.anl" (only enosys eperm einval ebadf))
  (import "{ROOT}/lib/std/time.anl" (only sleep_ms))

  (fn ld_u8
    (params (base u64) (off u64)) (ret u8) (effects)
    (let p (unsafe (ptr.from_u64 u8 (add base off))))
    (return (unsafe (ptr.load p))))

  (fn st_u8
    (params (base u64) (off u64) (val u8)) (ret unit) (effects)
    (let p (unsafe (ptr.from_u64 u8 (add base off))))
    (unsafe (ptr.store p val))
    (return (const unit)))

  ;; Retry submit/peek up to 50 times until the matching user_data completes.
  ;; Returns the CQE res, or -777777777 when no completion was found.
  (fn wait_cqe
    (params (hh i64) (ud u64)) (ret i64) (effects io alloc abort)
    (let res (const i64 -777777777))
    (let found (const bool false))
    (let tries (const u32 0))
    (while (and (not found) (lt tries (const u32 50)))
      (do
        (let s (call io_uring_submit hh (const i64 1) (const i64 -1)))
        (if (lt s (const i64 0))
          (do (set tries (const u32 50)))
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
                    (set j (add j (const u64 1)))))
                (if found
                  (do (set tries (const u32 50)))
                  (do
                    (call sleep_ms (const u64 1))
                    (set tries (add tries (const u32 1)))))))))))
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
    (call println_string "REAL io_uring ops available")

    ;; Pipe for read/write/poll probes.
    (let rfd (call pipe))
    (if (lt rfd (const i64 0))
      (do (call println_string "pipe failed") (return (const u32 3))) (do))
    (let wfd (call pipe_write))
    (if (lt wfd (const i64 0))
      (do (call println_string "pipe_write failed") (return (const u32 4))) (do))

    ;; Preload one message so the read end is pollable before prep_poll.
    (let pre (call write wfd "hello"))
    (if (ne pre (const i64 5))
      (do (call println_string "pipe preload failed") (return (const u32 5))) (do))

    ;; Local buffers: wbuf holds "hello", rbuf starts zeroed.
    (let wbuf (array u64 (const u64 0) (const u64 0)))
    (let rbuf (array u64 (const u64 0) (const u64 0)))
    (let wptr (unsafe (addr wbuf)))
    (let waddr (unsafe (ptr.to_u64 wptr)))
    (let rptr (unsafe (addr rbuf)))
    (let raddr (unsafe (ptr.to_u64 rptr)))
    (call st_u8 waddr (const u64 0) (const u8 104))
    (call st_u8 waddr (const u64 1) (const u8 101))
    (call st_u8 waddr (const u64 2) (const u8 108))
    (call st_u8 waddr (const u64 3) (const u8 108))
    (call st_u8 waddr (const u64 4) (const u8 111))

    ;; prep_poll on readable pipe end.
    (let pud (call io_uring_prep_poll h rfd (call read_event)))
    (if (eq pud (const u64 0))
      (do (call println_string "prep_poll failed") (return (const u32 6))) (do))
    (let pres (call wait_cqe h pud))
    (if (eq pres (const i64 -777777777))
      (do (call println_string "poll completion timeout") (return (const u32 7))) (do))
    (if (eq (band pres (const i64 1)) (const i64 0))
      (do (call println_string (call concat "poll not readable revents=" (call format_i64 pres)))
          (return (const u32 8)))
      (do))
    (call println_string (call concat "POLL readable revents=" (call format_i64 pres)))

    ;; prep_write 5 bytes from wbuf at current pipe offset.
    (let wud (call io_uring_prep_write h wfd waddr (const u32 5) (const u64 18446744073709551615)))
    (if (eq wud (const u64 0))
      (do (call println_string "prep_write failed") (return (const u32 9))) (do))
    (let wres (call wait_cqe h wud))
    (if (eq wres (const i64 -777777777))
      (do (call println_string "write completion timeout") (return (const u32 10))) (do))
    (if (ne wres (const i64 5))
      (do (call println_string (call concat "write res mismatch res=" (call format_i64 wres)))
          (return (const u32 11)))
      (do))
    (call println_string (call concat "WRITE res=" (call format_i64 wres)))

    ;; prep_read 5 bytes into rbuf and verify "hello" bytes.
    (let rud (call io_uring_prep_read h rfd raddr (const u32 5) (const u64 18446744073709551615)))
    (if (eq rud (const u64 0))
      (do (call println_string "prep_read failed") (return (const u32 12))) (do))
    (let rres (call wait_cqe h rud))
    (if (eq rres (const i64 -777777777))
      (do (call println_string "read completion timeout") (return (const u32 13))) (do))
    (if (ne rres (const i64 5))
      (do (call println_string (call concat "read res mismatch res=" (call format_i64 rres)))
          (return (const u32 14)))
      (do))
    (let b0 (cast wrap i64 (call ld_u8 raddr (const u64 0))))
    (let b1 (cast wrap i64 (call ld_u8 raddr (const u64 1))))
    (let b2 (cast wrap i64 (call ld_u8 raddr (const u64 2))))
    (let b3 (cast wrap i64 (call ld_u8 raddr (const u64 3))))
    (let b4 (cast wrap i64 (call ld_u8 raddr (const u64 4))))
    (if (ne b0 (const i64 104))
      (do (call println_string "read byte0 mismatch") (return (const u32 15))) (do))
    (if (ne b1 (const i64 101))
      (do (call println_string "read byte1 mismatch") (return (const u32 16))) (do))
    (if (ne b2 (const i64 108))
      (do (call println_string "read byte2 mismatch") (return (const u32 17))) (do))
    (if (ne b3 (const i64 108))
      (do (call println_string "read byte3 mismatch") (return (const u32 18))) (do))
    (if (ne b4 (const i64 111))
      (do (call println_string "read byte4 mismatch") (return (const u32 19))) (do))
    (call println_string (call concat "READ res=" (call format_i64 rres)))
    (call println_string
      (call concat "READ bytes="
        (call concat (call format_i64 b0)
          (call concat "," (call concat (call format_i64 b1)
            (call concat "," (call concat (call format_i64 b2)
              (call concat "," (call concat (call format_i64 b3)
                (call concat "," (call format_i64 b4)))))))))))

    ;; prep_close transfers wfd ownership to the kernel; never close it again.
    (let cud (call io_uring_prep_close h wfd))
    (if (eq cud (const u64 0))
      (do (call println_string "prep_close failed") (return (const u32 20))) (do))
    (let cres (call wait_cqe h cud))
    (if (eq cres (const i64 -777777777))
      (do (call println_string "close completion timeout") (return (const u32 21))) (do))
    (if (ne cres (const i64 0))
      (do (call println_string (call concat "close res mismatch res=" (call format_i64 cres)))
          (return (const u32 22)))
      (do))
    (call println_string (call concat "CLOSE res=" (call format_i64 cres)))

    ;; Destroy h, then stale-handle probes must fail with EBADF.
    (if (not (call io_uring_destroy h))
      (do (call println_string "destroy failed") (return (const u32 23))) (do))

    (let sr (call io_uring_prep_read h rfd raddr (const u32 5) (const u64 0)))
    (let se_r (call errno))
    (if (ne sr (const u64 0))
      (do (call println_string "stale prep_read unexpected") (return (const u32 24))) (do))
    (if (ne se_r (call ebadf))
      (do (call println_string "stale prep_read errno mismatch") (return (const u32 25))) (do))
    (call println_string (call concat "STALE prep_read rejected errno=" (call format_i64 se_r)))

    (let sp (call io_uring_prep_poll h rfd (const u32 1)))
    (let se_p (call errno))
    (if (ne sp (const u64 0))
      (do (call println_string "stale prep_poll unexpected") (return (const u32 26))) (do))
    (if (ne se_p (call ebadf))
      (do (call println_string "stale prep_poll errno mismatch") (return (const u32 27))) (do))
    (call println_string (call concat "STALE prep_poll rejected errno=" (call format_i64 se_p)))

    (let sc (call io_uring_prep_close h rfd))
    (let se_c (call errno))
    (if (ne sc (const u64 0))
      (do (call println_string "stale prep_close unexpected") (return (const u32 28))) (do))
    (if (ne se_c (call ebadf))
      (do (call println_string "stale prep_close errno mismatch") (return (const u32 29))) (do))
    (call println_string (call concat "STALE prep_close rejected errno=" (call format_i64 se_c)))

    ;; Invalid-argument probes on a fresh ring.
    (let h2 (call io_uring_init (const u32 8)))
    (if (le h2 (const i64 0))
      (do (call println_string "second ring init failed") (return (const u32 30))) (do))

    (let p0 (call io_uring_prep_poll h2 rfd (const u32 0)))
    (let e_p0 (call errno))
    (if (ne p0 (const u64 0))
      (do (call println_string "poll zero events unexpected") (return (const u32 31))) (do))
    (if (ne e_p0 (call einval))
      (do (call println_string "poll zero events errno mismatch") (return (const u32 32))) (do))
    (call println_string (call concat "INVALID poll zero events errno=" (call format_i64 e_p0)))

    (let p8 (call io_uring_prep_poll h2 rfd (const u32 8)))
    (let e_p8 (call errno))
    (if (ne p8 (const u64 0))
      (do (call println_string "poll unknown bit unexpected") (return (const u32 33))) (do))
    (if (ne e_p8 (call einval))
      (do (call println_string "poll unknown bit errno mismatch") (return (const u32 34))) (do))
    (call println_string (call concat "INVALID poll unknown bit errno=" (call format_i64 e_p8)))

    (let wn (call io_uring_prep_write h2 (const i64 -1) waddr (const u32 5) (const u64 0)))
    (let e_wn (call errno))
    (if (ne wn (const u64 0))
      (do (call println_string "write negative fd unexpected") (return (const u32 35))) (do))
    (if (ne e_wn (call ebadf))
      (do (call println_string "write negative fd errno mismatch") (return (const u32 36))) (do))
    (call println_string (call concat "INVALID write negative fd errno=" (call format_i64 e_wn)))

    (let rn (call io_uring_prep_read h2 rfd (const u64 0) (const u32 5) (const u64 0)))
    (let e_rn (call errno))
    (if (ne rn (const u64 0))
      (do (call println_string "read null buffer unexpected") (return (const u32 37))) (do))
    (if (ne e_rn (call einval))
      (do (call println_string "read null buffer errno mismatch") (return (const u32 38))) (do))
    (call println_string (call concat "INVALID read null buffer errno=" (call format_i64 e_rn)))

    (let rz (call io_uring_prep_read h2 rfd raddr (const u32 0) (const u64 0)))
    (let e_rz (call errno))
    (if (ne rz (const u64 0))
      (do (call println_string "read zero len unexpected") (return (const u32 39))) (do))
    (if (ne e_rz (call einval))
      (do (call println_string "read zero len errno mismatch") (return (const u32 40))) (do))
    (call println_string (call concat "INVALID read zero len errno=" (call format_i64 e_rz)))

    (if (not (call io_uring_destroy h2))
      (do (call println_string "second ring destroy failed") (return (const u32 41))) (do))

    ;; Only the read end remains open (wfd ownership moved to kernel).
    (if (not (call fd_close rfd))
      (do (call println_string "fd_close rfd failed") (return (const u32 42))) (do))

    (call println_string "io uring ops smoke ok")
    (return (const u32 0))))
'''


tmp = Path(tempfile.mkdtemp(prefix="anliouringops-"))
try:
    src = tmp / "io_uring_ops.anl"
    src.write_text(FIXTURE)
    expected = b"\n".join([
        b"REAL io_uring ops available",
        b"POLL readable revents=1",
        b"WRITE res=5",
        b"READ res=5",
        b"READ bytes=104,101,108,108,111",
        b"CLOSE res=0",
        b"STALE prep_read rejected errno=9",
        b"STALE prep_poll rejected errno=9",
        b"STALE prep_close rejected errno=9",
        b"INVALID poll zero events errno=22",
        b"INVALID poll unknown bit errno=22",
        b"INVALID write negative fd errno=9",
        b"INVALID read null buffer errno=22",
        b"INVALID read zero len errno=22",
        b"io uring ops smoke ok",
    ]) + b"\n"
    iout, nout, skipped = check_backends("io_uring_ops", src, expected, tmp)
    if not skipped:
        if b"REAL io_uring ops available" not in iout:
            fail("io_uring_ops: real path marker missing", iout)
        print("interpreter stdout:")
        sys.stdout.write(iout.decode("utf-8", "replace"))
        print("native stdout:")
        sys.stdout.write(nout.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("io uring ops smoke ok")
