#!/usr/bin/env python3
"""Verify std.process signal_watch/signal_unwatch POSIX self-pipe handling.

Covers interpreter/native parity, SIGUSR1/SIGINT byte delivery, multiple and
shared watchers, duplicate watch idempotence, the 8-watcher per-signal limit,
unwatch restoring both SIG_IGN and the default disposition, invalid signal/fd
rejection, and ASan/UBSan/LSan runs on the sanitized compiler and a sanitized
native build linked with instrumented process/os runtime objects.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLANG_SAN = ROOT / "build-san" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
if not ANLANG_SAN.exists():
    raise SystemExit("sanitized anlangc missing; run make process-signal-watch-test")

CLANG = shutil.which("clang")
CC = shutil.which("cc") or shutil.which("gcc")
if not CLANG:
    raise SystemExit("clang missing; process signal watch smoke requires clang")
if not CC:
    raise SystemExit("cc missing; process signal watch smoke requires cc")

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
    sys.exit(1)


def run(cmd, env=None, timeout=120):
    return subprocess.run(cmd, cwd=str(ROOT),
                          env=env if env is not None else dict(os.environ),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)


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


def asan_preload_env():
    env = clean_env()
    if LIBASAN:
        env["LD_PRELOAD"] = LIBASAN
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def san_env():
    return clean_env({
        "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1:abort_on_error=1",
        "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1",
    })


def check_no_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "AddressSanitizer",
                   "UndefinedBehaviorSanitizer", "runtime error:",
                   "SUMMARY: "):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


TMP = Path(tempfile.mkdtemp(prefix="anl-signal-watch-"))

MAIN_SRC = f'''(anl 1 (module processsignalwatchtest)
  (import "{ROOT}/lib/std/process.anl"
    (only signal_watch signal_unwatch raise_signal signal_ignore signal_default))
  (import "{ROOT}/lib/std/os.anl"
    (only pipe pipe_write fd_set_nonblock read fd_close dup))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only length byte_at println_string))

  (fn report_i64
    (private)
    (params (label string) (v i64)) (ret unit) (effects io alloc)
    (call println_string (str.concat label (str.from_i64 v)))
    (return (const unit)))

  (fn report_bool
    (private)
    (params (label string) (v bool)) (ret unit) (effects io alloc)
    (call println_string (str.concat label (select v "true" "false")))
    (return (const unit)))

  (fn all_eq_byte
    (private)
    (params (s string) (n u64) (want u8)) (ret bool) (effects)
    (let ok (eq (call length s) n))
    (let i (const u64 0))
    (while (and ok (lt i n)) (do
      (if (ne (str.byte_at s i) want)
        (do (set ok (const bool false)))
        (do))
      (set i (add i (const u64 1)))))
    (return ok))

  (fn close_fd
    (private)
    (params (fd i64)) (ret unit) (effects io)
    (let ok (call fd_close fd))
    (drop ok)
    (return (const unit)))

  (fn section_a
    (private)
    (params) (ret unit) (effects io alloc)
    ; SIGUSR1 single watcher: no data before raise, 1 byte after.
    (let r (call pipe))
    (let w (call pipe_write))
    (let nbr (call fd_set_nonblock r))
    (let nbw (call fd_set_nonblock w))
    (drop nbr)
    (drop nbw)
    (call report_bool "A_watch=" (call signal_watch (const i64 10) w))
    (call report_i64 "A_before_len="
      (cast wrap i64 (call length (call read r (const u64 8)))))
    (call report_bool "A_raise=" (call raise_signal (const i64 10)))
    (let b (call read r (const u64 8)))
    (call report_i64 "A_len=" (cast wrap i64 (call length b)))
    (call report_i64 "A_byte="
      (cast wrap i64 (call byte_at b (const u64 0))))
    (call report_bool "A_unwatch=" (call signal_unwatch (const i64 10) w))
    (call report_bool "A_unwatch2=" (call signal_unwatch (const i64 10) w))
    (call close_fd r)
    (call close_fd w)
    (return (const unit)))

  (fn section_b
    (private)
    (params) (ret unit) (effects io alloc)
    ; SIGINT single watcher writes byte 2 without terminating.
    (let r (call pipe))
    (let w (call pipe_write))
    (let nbr (call fd_set_nonblock r))
    (let nbw (call fd_set_nonblock w))
    (drop nbr)
    (drop nbw)
    (call report_bool "B_watch=" (call signal_watch (const i64 2) w))
    (call report_bool "B_raise=" (call raise_signal (const i64 2)))
    (let b (call read r (const u64 8)))
    (call report_i64 "B_len=" (cast wrap i64 (call length b)))
    (call report_i64 "B_byte="
      (cast wrap i64 (call byte_at b (const u64 0))))
    (call report_bool "B_unwatch=" (call signal_unwatch (const i64 2) w))
    (call close_fd r)
    (call close_fd w)
    (return (const unit)))

  (fn section_c
    (private)
    (params) (ret unit) (effects io alloc)
    ; Multiple watchers and duplicate idempotence.
    (let r1 (call pipe))
    (let w1 (call pipe_write))
    (let r2 (call pipe))
    (let w2 (call pipe_write))
    (let n1 (call fd_set_nonblock r1))
    (let n2 (call fd_set_nonblock w1))
    (let n3 (call fd_set_nonblock r2))
    (let n4 (call fd_set_nonblock w2))
    (drop n1)
    (drop n2)
    (drop n3)
    (drop n4)
    (call report_bool "C_w1=" (call signal_watch (const i64 10) w1))
    (call report_bool "C_w2=" (call signal_watch (const i64 10) w2))
    (call report_bool "C_dup=" (call signal_watch (const i64 10) w1))
    (call report_bool "C_raise1=" (call raise_signal (const i64 10)))
    (let b1 (call read r1 (const u64 8)))
    (let b2 (call read r2 (const u64 8)))
    (call report_bool "C_r1_one=" (call all_eq_byte b1 (const u64 1) (const u8 10)))
    (call report_bool "C_r2_one=" (call all_eq_byte b2 (const u64 1) (const u8 10)))
    (call report_bool "C_unw1=" (call signal_unwatch (const i64 10) w1))
    (call report_bool "C_raise2=" (call raise_signal (const i64 10)))
    (let b3 (call read r1 (const u64 8)))
    (let b4 (call read r2 (const u64 8)))
    (call report_i64 "C_r1_after_len=" (cast wrap i64 (call length b3)))
    (call report_bool "C_r2_after_one=" (call all_eq_byte b4 (const u64 1) (const u8 10)))
    (call report_bool "C_unw2=" (call signal_unwatch (const i64 10) w2))
    (call close_fd r1)
    (call close_fd w1)
    (call close_fd r2)
    (call close_fd w2)
    (return (const unit)))

  (fn section_d
    (private)
    (params) (ret unit) (effects io alloc)
    ; 8 distinct watcher fds per signal; a 9th fails with false.
    (let r (call pipe))
    (let w0 (call pipe_write))
    (let w1 (call dup w0))
    (let w2 (call dup w0))
    (let w3 (call dup w0))
    (let w4 (call dup w0))
    (let w5 (call dup w0))
    (let w6 (call dup w0))
    (let w7 (call dup w0))
    (let w8 (call dup w0))
    (let n1 (call fd_set_nonblock r))
    (let n2 (call fd_set_nonblock w0))
    (drop n1)
    (drop n2)
    (call report_bool "D_w0=" (call signal_watch (const i64 10) w0))
    (call report_bool "D_dup_same=" (call signal_watch (const i64 10) w0))
    (call report_bool "D_w1=" (call signal_watch (const i64 10) w1))
    (call report_bool "D_w2=" (call signal_watch (const i64 10) w2))
    (call report_bool "D_w3=" (call signal_watch (const i64 10) w3))
    (call report_bool "D_w4=" (call signal_watch (const i64 10) w4))
    (call report_bool "D_w5=" (call signal_watch (const i64 10) w5))
    (call report_bool "D_w6=" (call signal_watch (const i64 10) w6))
    (call report_bool "D_w7=" (call signal_watch (const i64 10) w7))
    (call report_bool "D_ninth=" (call signal_watch (const i64 10) w8))
    (call report_bool "D_raise=" (call raise_signal (const i64 10)))
    (let b (call read r (const u64 32)))
    (call report_i64 "D_len=" (cast wrap i64 (call length b)))
    (call report_bool "D_all_byte=" (call all_eq_byte b (const u64 8) (const u8 10)))
    (call report_bool "D_unw0=" (call signal_unwatch (const i64 10) w0))
    (call report_bool "D_unw1=" (call signal_unwatch (const i64 10) w1))
    (call report_bool "D_unw2=" (call signal_unwatch (const i64 10) w2))
    (call report_bool "D_unw3=" (call signal_unwatch (const i64 10) w3))
    (call report_bool "D_unw4=" (call signal_unwatch (const i64 10) w4))
    (call report_bool "D_unw5=" (call signal_unwatch (const i64 10) w5))
    (call report_bool "D_unw6=" (call signal_unwatch (const i64 10) w6))
    (call report_bool "D_unw7=" (call signal_unwatch (const i64 10) w7))
    (call close_fd r)
    (call close_fd w0)
    (call close_fd w1)
    (call close_fd w2)
    (call close_fd w3)
    (call close_fd w4)
    (call close_fd w5)
    (call close_fd w6)
    (call close_fd w7)
    (call close_fd w8)
    (return (const unit)))

  (fn section_e
    (private)
    (params) (ret unit) (effects io alloc)
    ; Unwatch restores the previous SIG_IGN disposition (no byte afterward).
    (let r (call pipe))
    (let w (call pipe_write))
    (let n1 (call fd_set_nonblock r))
    (let n2 (call fd_set_nonblock w))
    (drop n1)
    (drop n2)
    (call report_bool "E_ignore=" (call signal_ignore (const i64 10)))
    (call report_bool "E_watch=" (call signal_watch (const i64 10) w))
    (call report_bool "E_raise1=" (call raise_signal (const i64 10)))
    (let b1 (call read r (const u64 8)))
    (call report_bool "E_byte1=" (call all_eq_byte b1 (const u64 1) (const u8 10)))
    (call report_bool "E_unwatch=" (call signal_unwatch (const i64 10) w))
    (call report_bool "E_raise2=" (call raise_signal (const i64 10)))
    (let b2 (call read r (const u64 8)))
    (call report_i64 "E_after_len=" (cast wrap i64 (call length b2)))
    (call report_bool "E_default=" (call signal_default (const i64 10)))
    (call close_fd r)
    (call close_fd w)
    (return (const unit)))

  (fn section_f
    (private)
    (params) (ret unit) (effects io alloc)
    ; Invalid signals and fds return false without changing disposition.
    (let r (call pipe))
    (let w (call pipe_write))
    (let r2 (call pipe))
    (let w2 (call pipe_write))
    (let n1 (call fd_set_nonblock r))
    (let n2 (call fd_set_nonblock w))
    (drop n1)
    (drop n2)
    (call report_bool "F_ignore=" (call signal_ignore (const i64 12)))
    (call report_bool "F_watch_sig0=" (call signal_watch (const i64 0) w))
    (call report_bool "F_watch_signeg=" (call signal_watch (const i64 -1) w))
    (call report_bool "F_watch_sig65=" (call signal_watch (const i64 65) w))
    (call report_bool "F_watch_sig999=" (call signal_watch (const i64 999) w))
    (call report_bool "F_watch_sigkill=" (call signal_watch (const i64 9) w))
    (call report_bool "F_watch_sigstop=" (call signal_watch (const i64 19) w))
    (call report_bool "F_watch_fdneg=" (call signal_watch (const i64 12) (const i64 -1)))
    (call report_bool "F_watch_fdhigh=" (call signal_watch (const i64 12) (const i64 2147483648)))
    (call report_bool "F_watch_fdintmax=" (call signal_watch (const i64 12) (const i64 2147483647)))
    (call report_bool "F_watch_readonly=" (call signal_watch (const i64 12) r))
    (call close_fd w2)
    (call report_bool "F_watch_closed=" (call signal_watch (const i64 12) w2))
    (call report_bool "F_unwatch_sig0=" (call signal_unwatch (const i64 0) w))
    (call report_bool "F_unwatch_sig65=" (call signal_unwatch (const i64 65) w))
    (call report_bool "F_unwatch_fdneg=" (call signal_unwatch (const i64 12) (const i64 -1)))
    (call report_bool "F_unwatch_fdhigh=" (call signal_unwatch (const i64 12) (const i64 2147483648)))
    (call report_bool "F_unwatch_readonly=" (call signal_unwatch (const i64 12) r))
    (call report_bool "F_unwatch_closed=" (call signal_unwatch (const i64 12) w2))
    (call report_bool "F_raise_ignored=" (call raise_signal (const i64 12)))
    (call report_i64 "F_no_bytes_len="
      (cast wrap i64 (call length (call read r (const u64 8)))))
    (call report_bool "F_default=" (call signal_default (const i64 12)))
    (call close_fd r)
    (call close_fd w)
    (call close_fd r2)
    (return (const unit)))

  (fn section_g
    (private)
    (params) (ret unit) (effects io alloc)
    ; The same fd can watch different signals and gets each signal byte.
    (let r (call pipe))
    (let w (call pipe_write))
    (let n1 (call fd_set_nonblock r))
    (let n2 (call fd_set_nonblock w))
    (drop n1)
    (drop n2)
    (call report_bool "G_watch10=" (call signal_watch (const i64 10) w))
    (call report_bool "G_watch12=" (call signal_watch (const i64 12) w))
    (call report_bool "G_raise10=" (call raise_signal (const i64 10)))
    (call report_bool "G_raise12=" (call raise_signal (const i64 12)))
    (let b (call read r (const u64 8)))
    (call report_i64 "G_len=" (cast wrap i64 (call length b)))
    (call report_i64 "G_byte0="
      (cast wrap i64 (call byte_at b (const u64 0))))
    (call report_i64 "G_byte1="
      (cast wrap i64 (call byte_at b (const u64 1))))
    (call report_bool "G_unw10=" (call signal_unwatch (const i64 10) w))
    (call report_bool "G_unw12=" (call signal_unwatch (const i64 12) w))
    (call close_fd r)
    (call close_fd w)
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc)
    (call section_a)
    (call section_b)
    (call section_c)
    (call section_d)
    (call section_e)
    (call section_f)
    (call section_g)
    (call println_string "PROCESS_SIGNAL_WATCH_SMOKE_OK")
    (return (const u32 0))))
'''

RESTORE_SRC = f'''(anl 1 (module processsignalwatchrestore)
  (import "{ROOT}/lib/std/process.anl"
    (only signal_default signal_watch signal_unwatch raise_signal))
  (import "{ROOT}/lib/std/os.anl"
    (only pipe pipe_write fd_set_nonblock fd_close))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))

  (fn main (params) (ret u32) (effects io alloc)
    (let r (call pipe))
    (let w (call pipe_write))
    (let n1 (call fd_set_nonblock r))
    (let n2 (call fd_set_nonblock w))
    (drop n1)
    (drop n2)
    (let d (call signal_default (const i64 10)))
    (drop d)
    (let sw (call signal_watch (const i64 10) w))
    (if (not sw) (do (return (const u32 1))) (do))
    (let su (call signal_unwatch (const i64 10) w))
    (if (not su) (do (return (const u32 2))) (do))
    (let raised (call raise_signal (const i64 10)))
    (drop raised)
    (call println_bool (const bool false))
    (let c1 (call fd_close r))
    (let c2 (call fd_close w))
    (drop c1)
    (drop c2)
    (return (const u32 7))))
'''

EXPECTED_LINES = [
    "A_watch=true",
    "A_before_len=0",
    "A_raise=true",
    "A_len=1",
    "A_byte=10",
    "A_unwatch=true",
    "A_unwatch2=true",
    "B_watch=true",
    "B_raise=true",
    "B_len=1",
    "B_byte=2",
    "B_unwatch=true",
    "C_w1=true",
    "C_w2=true",
    "C_dup=true",
    "C_raise1=true",
    "C_r1_one=true",
    "C_r2_one=true",
    "C_unw1=true",
    "C_raise2=true",
    "C_r1_after_len=0",
    "C_r2_after_one=true",
    "C_unw2=true",
    "D_w0=true",
    "D_dup_same=true",
    "D_w1=true",
    "D_w2=true",
    "D_w3=true",
    "D_w4=true",
    "D_w5=true",
    "D_w6=true",
    "D_w7=true",
    "D_ninth=false",
    "D_raise=true",
    "D_len=8",
    "D_all_byte=true",
    "D_unw0=true",
    "D_unw1=true",
    "D_unw2=true",
    "D_unw3=true",
    "D_unw4=true",
    "D_unw5=true",
    "D_unw6=true",
    "D_unw7=true",
    "E_ignore=true",
    "E_watch=true",
    "E_raise1=true",
    "E_byte1=true",
    "E_unwatch=true",
    "E_raise2=true",
    "E_after_len=0",
    "E_default=true",
    "F_ignore=true",
    "F_watch_sig0=false",
    "F_watch_signeg=false",
    "F_watch_sig65=false",
    "F_watch_sig999=false",
    "F_watch_sigkill=false",
    "F_watch_sigstop=false",
    "F_watch_fdneg=false",
    "F_watch_fdhigh=false",
    "F_watch_fdintmax=false",
    "F_watch_readonly=false",
    "F_watch_closed=false",
    "F_unwatch_sig0=false",
    "F_unwatch_sig65=false",
    "F_unwatch_fdneg=false",
    "F_unwatch_fdhigh=false",
    "F_unwatch_readonly=false",
    "F_unwatch_closed=false",
    "F_raise_ignored=true",
    "F_no_bytes_len=0",
    "F_default=true",
    "G_watch10=true",
    "G_watch12=true",
    "G_raise10=true",
    "G_raise12=true",
    "G_len=2",
    "G_byte0=10",
    "G_byte1=12",
    "G_unw10=true",
    "G_unw12=true",
    "PROCESS_SIGNAL_WATCH_SMOKE_OK",
]
EXPECTED = ("\n".join(EXPECTED_LINES) + "\n").encode()

try:
    src = TMP / "process_signal_watch.anl"
    src.write_text(MAIN_SRC)

    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail("check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(src)])
    out = interp.stdout
    if out == EXPECTED + b"0\n":
        out = EXPECTED
    if interp.returncode != 0 or out != EXPECTED or interp.stderr.strip():
        fail("interpreter mismatch", f"rc={interp.returncode}",
             f"stdout={interp.stdout!r}", f"expected={EXPECTED!r}",
             f"stderr={interp.stderr!r}")

    exe = TMP / "process_signal_watch"
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("native build failed", built.stdout, built.stderr)
    native = run([str(exe)])
    if native.returncode != 0 or native.stdout != EXPECTED or native.stderr.strip():
        fail("native mismatch", f"rc={native.returncode}",
             f"stdout={native.stdout!r}", f"expected={EXPECTED!r}",
             f"stderr={native.stderr!r}")

    # LD_PRELOAD LSan/ASan pass over the normal native binary.
    lsan = run([str(exe)], env=asan_preload_env())
    check_no_sanitizer("native ASan/LSan", lsan.stderr)
    if lsan.returncode != 0 or lsan.stdout != EXPECTED or lsan.stderr.strip():
        fail("native ASan/LSan mismatch", f"rc={lsan.returncode}",
             f"stdout={lsan.stdout!r}", f"stderr={lsan.stderr!r}")

    # Default disposition is restored after the last unwatch: SIGUSR1 kills.
    restore_src = TMP / "process_signal_watch_restore.anl"
    restore_src.write_text(RESTORE_SRC)
    rcheck = run([str(ANLANG), "check", str(restore_src)])
    if rcheck.returncode != 0 or rcheck.stderr.strip():
        fail("restore check failed", rcheck.stdout, rcheck.stderr)
    want_rc = -int(signal.SIGUSR1)
    rinterp = run([str(ANLANG), "run", str(restore_src)])
    if rinterp.returncode != want_rc or rinterp.stdout or rinterp.stderr:
        fail("restore default interpreter mismatch",
             f"rc={rinterp.returncode} want={want_rc}",
             f"stdout={rinterp.stdout!r}", f"stderr={rinterp.stderr!r}")
    rexe = TMP / "process_signal_watch_restore"
    rbuilt = run([str(ANLANG), "build", str(restore_src), "-o", str(rexe)])
    if rbuilt.returncode != 0 or rbuilt.stderr.strip():
        fail("restore native build failed", rbuilt.stdout, rbuilt.stderr)
    rnative = run([str(rexe)])
    if rnative.returncode != want_rc or rnative.stdout or rnative.stderr:
        fail("restore default native mismatch",
             f"rc={rnative.returncode} want={want_rc}",
             f"stdout={rnative.stdout!r}", f"stderr={rnative.stderr!r}")

    # Sanitized compiler: check/run interpreter under ASan+UBSan+LSan.
    senv = san_env()
    scheck = run([str(ANLANG_SAN), "check", str(src)], env=senv)
    if scheck.returncode != 0:
        fail("sanitized check failed", scheck.stdout, scheck.stderr)
    check_no_sanitizer("sanitized check", scheck.stderr)
    srun = run([str(ANLANG_SAN), "run", str(src)], env=senv)
    sout = srun.stdout
    if sout == EXPECTED + b"0\n":
        sout = EXPECTED
    if srun.returncode != 0 or sout != EXPECTED:
        fail("sanitized interpreter mismatch", f"rc={srun.returncode}",
             f"stdout={srun.stdout!r}", f"expected={EXPECTED!r}",
             f"stderr={srun.stderr!r}")
    check_no_sanitizer("sanitized interpreter", srun.stderr)

    # Sanitized native: instrument emitted IR plus process/os runtime objects.
    ll = TMP / "process_signal_watch.ll"
    emit = run([str(ANLANG), "emit-llvm", str(src), str(ll)])
    if emit.returncode != 0 or emit.stderr.strip():
        fail("emit-llvm failed", emit.stdout, emit.stderr)
    san_proc = TMP / "san_process_runtime.o"
    san_os = TMP / "san_os_runtime.o"
    san_obj = TMP / "san_module.o"
    san_exe = TMP / "process_signal_watch_san"
    cflags = [str(CLANG), "-O1", "-g", "-fsanitize=address,undefined",
              "-fno-omit-frame-pointer", "-D_GNU_SOURCE", "-Iinclude",
              "-Ithird_party/mbedtls/include", "-pthread", "-c"]
    for csrc, cobj in [("runtime/anl_process_runtime.c", san_proc),
                       ("runtime/anl_os_runtime.c", san_os)]:
        c = run(cflags + [csrc, "-o", str(cobj)])
        if c.returncode != 0:
            fail(f"sanitized runtime compile failed: {csrc}", c.stdout, c.stderr)
    cc_ir = run([str(CLANG), "-O1", "-g", "-fsanitize=address,undefined",
                 "-fno-omit-frame-pointer", "-c", "-x", "ir", str(ll),
                 "-o", str(san_obj)])
    if cc_ir.returncode != 0:
        fail("sanitized IR compile failed", cc_ir.stdout, cc_ir.stderr)
    runtime_archive = ROOT / "build" / "libanlangrt.a"
    if not runtime_archive.exists():
        fail("runtime archive missing", str(runtime_archive))
    # Use the system C driver for sanitizer runtime libraries; some clang
    # installations only ship compiler-rt for compile-time use.
    link = run([str(CC), "-fsanitize=address,undefined",
                "-fno-omit-frame-pointer", str(san_obj), str(san_proc),
                str(san_os), str(runtime_archive), "-lz", "-ldl", "-lm",
                "-lpthread", "-o", str(san_exe)])
    if link.returncode != 0:
        fail("sanitized native link failed", link.stdout, link.stderr)
    srun_native = run([str(san_exe)], env=senv)
    if (srun_native.returncode != 0 or
            srun_native.stdout != EXPECTED or srun_native.stderr.strip()):
        fail("sanitized native mismatch", f"rc={srun_native.returncode}",
             f"stdout={srun_native.stdout!r}", f"expected={EXPECTED!r}",
             f"stderr={srun_native.stderr!r}")
    check_no_sanitizer("sanitized native", srun_native.stderr)
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print("process signal watch smoke ok")
