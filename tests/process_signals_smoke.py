#!/usr/bin/env python3
"""Verify std.process spawn/stream/wait/signal/timeout/env/workdir on interpreter and native."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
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


def anl_str(s):
    return json.dumps(s)


tmp = Path(tempfile.mkdtemp(prefix="anlpsig-"))
try:
    tmp_resolved = str(tmp.resolve())
    root_resolved = str(ROOT.resolve())
    py = sys.executable
    child = tmp / "child.py"
    child.write_text(
        "import os, sys, time\n"
        "mode = sys.argv[1]\n"
        "if mode == 'stream':\n"
        "    os.write(1, b'line1\\n')\n"
        "    line = sys.stdin.buffer.readline().strip().decode()\n"
        "    os.write(1, ('got:' + line + '\\n').encode())\n"
        "    os.write(2, b'errstream\\n')\n"
        "    sys.exit(5)\n"
        "if mode == 'big':\n"
        "    chunk = b'X' * 65536\n"
        "    for _ in range(16):\n"
        "        sys.stdout.buffer.write(chunk)\n"
        "    sys.stdout.buffer.flush()\n"
        "    sys.stderr.buffer.write(b'E' * 300000)\n"
        "    sys.stderr.buffer.flush()\n"
        "    sys.exit(11)\n"
        "if mode == 'sleep':\n"
        "    time.sleep(30)\n"
        "    sys.exit(0)\n"
        "if mode == 'signal':\n"
        "    os.write(1, b'ready\\n')\n"
        "    time.sleep(30)\n"
        "    sys.exit(0)\n"
        "if mode == 'waitstdin':\n"
        "    sys.stdin.buffer.read()\n"
        "    sys.exit(6)\n"
        "if mode == 'exit0':\n"
        "    sys.exit(0)\n"
        "if mode == 'envcwd':\n"
        "    data = sys.stdin.buffer.read().decode()\n"
        "    print('CWD=' + os.getcwd())\n"
        "    print('ONLY=' + os.environ.get('ONLYVAR', '<unset>'))\n"
        "    print('EMPTY=' + os.environ.get('EMPTYV', '<unset>'))\n"
        "    print('PARENT=' + os.environ.get('ANL_PSIG_PARENT', '<unset>'))\n"
        "    print('STDIN=' + data)\n"
        "    sys.exit(0)\n"
        "sys.exit(99)\n"
    )

    replaced_env_out = (
        "CWD=" + tmp_resolved + "\n"
        "ONLY=yes\n"
        "EMPTY=\n"
        "PARENT=<unset>\n"
        "STDIN=in\n\n"
    )
    inherited_env_out = (
        "CWD=" + root_resolved + "\n"
        "ONLY=<unset>\n"
        "EMPTY=<unset>\n"
        "PARENT=parentval\n"
        "STDIN=\n"
    )
    big_in = "A" * 300000

    src = tmp / "process_signals.anl"
    src.write_text(f'''(anl 1 (module processsignalstest)
  (import "{ROOT}/lib/std/process.anl"
    (only argv_new argv_add argv_finish argv_free spawn spawn_result spawn_replace_env
      capture child_pid stdin_fd stdout_fd stderr_fd close_stdin close_stdout close_stderr
      send_signal terminate kill signal_pid raise_signal signal_ignore signal_default
      signal_name signal_term signal_kill signal_int signal_pipe
      wait wait_result try_wait exit_code wait_signal free
      read_stdout_timeout read_stderr_timeout read_stdout try_read_stdout read_result
      write_stdin write_stdin_timeout try_write_stdin write_result
      env_new env_add env_finish env_free cwd))
  (import "{ROOT}/lib/std/env.anl" (only (get env_get)))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64 println_u64))
  (import "{ROOT}/lib/std/string.anl" (only println_string length))

  (fn mk_argv1
    (private)
    (params (a string)) (ret string) (effects alloc)
    (let h (call argv_new))
    (let r0 (call argv_add h a))
    (let done (call argv_finish h))
    (call argv_free h)
    (return done))

  (fn mk_argv3
    (private)
    (params (a string) (b string) (c string)) (ret string) (effects alloc)
    (let h (call argv_new))
    (let r0 (call argv_add h a))
    (let r1 (call argv_add h b))
    (let r2 (call argv_add h c))
    (let done (call argv_finish h))
    (call argv_free h)
    (return done))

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

  (fn report_str
    (private)
    (params (label string) (v string)) (ret unit) (effects io alloc)
    (call println_string (str.concat label v))
    (return (const unit)))

  (fn section_a
    (private)
    (params) (ret unit) (effects io alloc)
    ; --- streaming pipes, stdin/stdout/stderr, exit code ---
    (let b_stream (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "stream"))
    (match (call spawn b_stream "" "")
      (err sc) (do (call report_i64 "A_spawn_err=" sc) (const unit))
      (ok ch) (do
        (call report_bool "A_pid_pos=" (gt (call child_pid ch) (const u64 0)))
        (call report_bool "A_stdout_fd=" (gt (call stdout_fd ch) (const i64 0)))
        (match (call read_stdout_timeout ch (const u64 4096) (const i64 3000))
          (data line1) (do
            (call report_bool "A_line1=" (str.eq line1 "line1\\n"))
            (const unit))
          (eof) (do (call report_str "A_line1=" "eof") (const unit))
          (retry) (do (call report_str "A_line1=" "retry") (const unit))
          (err re) (do (call report_i64 "A_line1_err=" re) (const unit)))
        (match (call try_wait ch)
          (running) (do (call report_bool "A_stream_running=" (const bool true)) (const unit))
          (exited ec) (do (call report_i64 "A_stream_running_exited=" ec) (const unit))
          (signaled sg) (do (call report_i64 "A_stream_signal=" sg) (const unit))
          (timed_out sg) (do (call report_str "A_stream_running=" "timed_out") (const unit))
          (err ee) (do (call report_i64 "A_stream_wait_err=" ee) (const unit)))
        (match (call write_stdin ch "ping\\n")
          (ok wn) (do (call report_i64 "A_written=" wn) (const unit))
          (err we) (do (call report_i64 "A_write_err=" we) (const unit)))
        (match (call read_stdout_timeout ch (const u64 4096) (const i64 3000))
          (data got) (do
            (call report_bool "A_got=" (str.eq got "got:ping\\n"))
            (const unit))
          (eof) (do (call report_str "A_got=" "eof") (const unit))
          (retry) (do (call report_str "A_got=" "retry") (const unit))
          (err re2) (do (call report_i64 "A_got_err=" re2) (const unit)))
        (match (call read_stderr_timeout ch (const u64 4096) (const i64 3000))
          (data er) (do
            (call report_bool "A_stderr=" (str.eq er "errstream\\n"))
            (const unit))
          (eof) (do (call report_str "A_stderr=" "eof") (const unit))
          (retry) (do (call report_str "A_stderr=" "retry") (const unit))
          (err re3) (do (call report_i64 "A_stderr_err=" re3) (const unit)))
        (match (call read_stdout_timeout ch (const u64 4096) (const i64 3000))
          (eof) (do (call report_bool "A_stdout_eof=" (const bool true)) (const unit))
          (data extra) (do (call report_str "A_stdout_eof=" extra) (const unit))
          (retry) (do (call report_str "A_stdout_eof=" "retry") (const unit))
          (err re4) (do (call report_i64 "A_stdout_eof_err=" re4) (const unit)))
        (match (call wait ch (const i64 3000))
          (exited ec) (do
            (call report_i64 "A_exit_code=" ec)
            (call report_i64 "A_wait_signal=" (call wait_signal ch))
            (call report_i64 "A_exit_code_get=" (call exit_code ch))
            (const unit))
          (signaled sg) (do (call report_i64 "A_wait_signal=" sg) (const unit))
          (timed_out sg) (do (call report_str "A_wait=" "timed_out") (const unit))
          (running) (do (call report_str "A_wait=" "running") (const unit))
          (err we2) (do (call report_i64 "A_wait_err=" we2) (const unit)))
        (match (call wait ch (const i64 0))
          (exited ec2) (do
            (call report_bool "A_wait_repeat=" (eq ec2 (const i64 5)))
            (const unit))
          (signaled sg2) (do (call report_i64 "A_wait_repeat_sig=" sg2) (const unit))
          (timed_out sg2) (do (call report_str "A_wait_repeat=" "timed_out") (const unit))
          (running) (do (call report_str "A_wait_repeat=" "running") (const unit))
          (err we3) (do (call report_i64 "A_wait_repeat_err=" we3) (const unit)))
        (call report_bool "A_free=" (call free ch))
        (call report_bool "A_free2=" (call free ch))
        (const unit)))

    (return (const unit)))

  (fn section_b
    (private)
    (params) (ret unit) (effects io alloc)
    ; --- capture: large output, caps, timeout, env/workdir, early stdin close ---
    (let b_big (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "big"))
    (match (call capture b_big "" (const u64 2097152) (const i64 10000) "" "" (const bool true))
      (ok out err ec sig) (do
        (call report_i64 "B_big_out=" (cast wrap i64 (call length out)))
        (call report_i64 "B_big_err=" (cast wrap i64 (call length err)))
        (call report_i64 "B_big_exit=" ec)
        (call report_i64 "B_big_sig=" sig)
        (const unit))
      (err bc) (do (call report_i64 "B_big_err_code=" bc) (const unit)))
    (let b_big2 (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "big"))
    (match (call capture b_big2 "" (const u64 1024) (const i64 10000) "" "" (const bool true))
      (ok out2 err2 ec2 sig2) (do (call report_str "B_cap=" "unexpected_ok") (const unit))
      (err bc2) (do (call report_i64 "B_cap=" bc2) (const unit)))
    (let b_sleep1 (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call capture b_sleep1 "" (const u64 1024) (const i64 100) "" "" (const bool true))
      (ok out3 err3 ec3 sig3) (do (call report_str "B_timeout=" "unexpected_ok") (const unit))
      (err bc3) (do (call report_i64 "B_timeout=" bc3) (const unit)))
    (let b_missing (call mk_argv1 "/definitely/not/anlang-proc-xyz"))
    (match (call capture b_missing "" (const u64 1024) (const i64 1000) "" "" (const bool true))
      (ok out4 err4 ec4 sig4) (do (call report_str "B_missing=" "unexpected_ok") (const unit))
      (err bc4) (do (call report_i64 "B_missing=" bc4) (const unit)))
    (let b_max0 (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "exit0"))
    (match (call capture b_max0 "" (const u64 0) (const i64 1000) "" "" (const bool true))
      (ok out5 err5 ec5 sig5) (do (call report_str "B_badmax0=" "unexpected_ok") (const unit))
      (err bc5) (do (call report_i64 "B_badmax0=" bc5) (const unit)))
    (let b_maxhi (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "exit0"))
    (match (call capture b_maxhi "" (const u64 268435457) (const i64 1000) "" "" (const bool true))
      (ok out6 err6 ec6 sig6) (do (call report_str "B_badmaxhi=" "unexpected_ok") (const unit))
      (err bc6) (do (call report_i64 "B_badmaxhi=" bc6) (const unit)))
    (let big_input (str.repeat "A" (const u64 300000)))
    (let b_big3 (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "big"))
    (match (call capture b_big3 big_input (const u64 2097152) (const i64 10000) "" "" (const bool true))
      (ok out7 err7 ec7 sig7) (do
        (call report_i64 "B_big_in_out=" (cast wrap i64 (call length out7)))
        (call report_i64 "B_big_in_exit=" ec7)
        (const unit))
      (err bc7) (do (call report_i64 "B_big_in_err=" bc7) (const unit)))
    (let eb (call env_new))
    (call report_bool "B_envadd=" (call env_add eb "ONLYVAR" "yes"))
    (call report_bool "B_envadd2=" (call env_add eb "EMPTYV" ""))
    (call report_bool "B_envbad1=" (call env_add eb "" "x"))
    (call report_bool "B_envbad2=" (call env_add eb "A=B" "x"))
    (let eblob (call env_finish eb))
    (call env_free eb)
    (let b_env (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "envcwd"))
    (match (call capture b_env "in\\n" (const u64 65536) (const i64 5000) {anl_str(tmp_resolved)} eblob (const bool false))
      (ok eout eerr eec esig) (do
        (call report_bool "B_env_exact=" (str.eq eout {anl_str(replaced_env_out)}))
        (call report_i64 "B_env_exit=" eec)
        (const unit))
      (err bec) (do (call report_i64 "B_env_err=" bec) (const unit)))
    (let b_inherit (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "envcwd"))
    (match (call capture b_inherit "" (const u64 65536) (const i64 5000) "" "" (const bool true))
      (ok iout ierr iec isig) (do
        (call report_bool "B_inherit_exact=" (str.eq iout {anl_str(inherited_env_out)}))
        (call report_i64 "B_inherit_exit=" iec)
        (const unit))
      (err iec2) (do (call report_i64 "B_inherit_err=" iec2) (const unit)))
    (call report_str "B_parent_env=" (call env_get "ANL_PSIG_PARENT"))
    (let b_badenv (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "exit0"))
    (match (call spawn_replace_env b_badenv "" "BADENV")
      (ok badch) (do (let bf (call free badch)) (drop bf) (call report_str "B_badenv=" "unexpected_ok") (const unit))
      (err bec2) (do (call report_i64 "B_badenv=" bec2) (const unit)))
    (let b_badwd (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "exit0"))
    (match (call spawn b_badwd "/no/such/anlang-workdir-xyz" "")
      (ok bwch) (do (let bwf (call free bwch)) (drop bwf) (call report_str "B_badworkdir=" "unexpected_ok") (const unit))
      (err bwc) (do (call report_i64 "B_badworkdir=" bwc) (const unit)))

    (return (const unit)))

  (fn section_c1
    (private)
    (params) (ret unit) (effects io alloc)
    ; --- signals and reliable wait ---
    (let b_sig (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "signal"))
    (match (call spawn b_sig "" "")
      (err ss) (do (call report_i64 "C_sig_spawn_err=" ss) (const unit))
      (ok sch) (do
        (match (call read_stdout_timeout sch (const u64 1024) (const i64 3000))
          (data ready) (do (call report_bool "C_ready=" (str.eq ready "ready\\n")) (const unit))
          (eof) (do (call report_str "C_ready=" "eof") (const unit))
          (retry) (do (call report_str "C_ready=" "retry") (const unit))
          (err sre) (do (call report_i64 "C_ready_err=" sre) (const unit)))
        (call report_bool "C_terminate=" (call terminate sch))
        (match (call wait sch (const i64 2000))
          (signaled sg) (do
            (call report_str "C_wait_signal_name=" (call signal_name sg))
            (call report_i64 "C_exit_code_sig=" (call exit_code sch))
            (call report_i64 "C_wait_signal_num=" (call wait_signal sch))
            (const unit))
          (exited ec) (do (call report_i64 "C_unexpected_exit=" ec) (const unit))
          (timed_out sg) (do (call report_str "C_wait=" "timed_out") (const unit))
          (running) (do (call report_str "C_wait=" "running") (const unit))
          (err swe) (do (call report_i64 "C_wait_err=" swe) (const unit)))
        (match (call wait sch (const i64 0))
          (signaled sg2) (do (call report_bool "C_wait_repeat=" (eq sg2 (const i64 15))) (const unit))
          (exited ec2) (do (call report_i64 "C_wait_repeat_exit=" ec2) (const unit))
          (timed_out sg2) (do (call report_str "C_wait_repeat=" "timed_out") (const unit))
          (running) (do (call report_str "C_wait_repeat=" "running") (const unit))
          (err swe2) (do (call report_i64 "C_wait_repeat_err=" swe2) (const unit)))
        (call report_bool "C_sig_free=" (call free sch))
        (call report_bool "C_sig_free2=" (call free sch))
        (const unit)))

    (let b_kill (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call spawn b_kill "" "")
      (ok kch) (do
        (call report_bool "C_kill_send=" (call send_signal kch (call signal_kill)))
        (match (call wait kch (const i64 2000))
          (signaled sg) (do (call report_i64 "C_kill_signal=" sg) (const unit))
          (exited ec) (do (call report_i64 "C_kill_exit=" ec) (const unit))
          (timed_out sg) (do (call report_str "C_kill=" "timed_out") (const unit))
          (running) (do (call report_str "C_kill=" "running") (const unit))
          (err ke) (do (call report_i64 "C_kill_err=" ke) (const unit)))
        (let kf (call free kch))
        (drop kf)
        (const unit))
      (err kse) (do (call report_i64 "C_kill_spawn_err=" kse) (const unit)))

    (let b_kill2 (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call spawn b_kill2 "" "")
      (ok k2ch) (do
        (call report_bool "C_kill2=" (call kill k2ch))
        (match (call wait k2ch (const i64 2000))
          (signaled sg2) (do (call report_i64 "C_kill2_signal=" sg2) (const unit))
          (exited ec2) (do (call report_i64 "C_kill2_exit=" ec2) (const unit))
          (timed_out sg2) (do (call report_str "C_kill2=" "timed_out") (const unit))
          (running) (do (call report_str "C_kill2=" "running") (const unit))
          (err k2e) (do (call report_i64 "C_kill2_err=" k2e) (const unit)))
        (let k2f (call free k2ch))
        (drop k2f)
        (const unit))
      (err k2se) (do (call report_i64 "C_kill2_spawn_err=" k2se) (const unit)))

    (return (const unit)))

  (fn section_c2
    (private)
    (params) (ret unit) (effects io alloc)
    (let b_to (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call spawn b_to "" "")
      (ok tch) (do
        (let tpid (call child_pid tch))
        (match (call wait tch (const i64 80))
          (timed_out tsig) (do
            (call report_i64 "C_timeout_sig=" tsig)
            (call report_i64 "C_timeout_exit=" (call exit_code tch))
            (call report_i64 "C_timeout_signal=" (call wait_signal tch))
            (const unit))
          (exited ec) (do (call report_i64 "C_timeout_exit_unexpected=" ec) (const unit))
          (signaled sg) (do (call report_i64 "C_timeout_signaled=" sg) (const unit))
          (running) (do (call report_str "C_timeout=" "running") (const unit))
          (err te) (do (call report_i64 "C_timeout_err=" te) (const unit)))
        (call report_bool "C_timeout_free=" (call free tch))
        (call report_i64 "C_timeout_reaped=" (call signal_pid (cast wrap i64 tpid) (const i64 0)))
        (const unit))
      (err tse) (do (call report_i64 "C_timeout_spawn_err=" tse) (const unit)))

    (let b_free (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call spawn b_free "" "")
      (ok fch) (do
        (let fpid (call child_pid fch))
        (call report_bool "C_free_running=" (call free fch))
        (call report_bool "C_free_running2=" (call free fch))
        (call report_i64 "C_free_reaped=" (call signal_pid (cast wrap i64 fpid) (const i64 0)))
        (const unit))
      (err fse) (do (call report_i64 "C_free_spawn_err=" fse) (const unit)))

    (let b_waitstdin (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "waitstdin"))
    (match (call spawn b_waitstdin "" "")
      (ok wch) (do
        (match (call try_wait wch)
          (running) (do (call report_bool "C_try_wait_running=" (const bool true)) (const unit))
          (exited ec) (do (call report_i64 "C_try_wait_exited=" ec) (const unit))
          (signaled sg) (do (call report_i64 "C_try_wait_signal=" sg) (const unit))
          (timed_out sg) (do (call report_str "C_try_wait_running=" "timed_out") (const unit))
          (err we) (do (call report_i64 "C_try_wait_err=" we) (const unit)))
        (call report_bool "C_close_stdin=" (call close_stdin wch))
        (call report_bool "C_close_stdin2=" (call close_stdin wch))
        (call report_bool "C_close_stdout=" (call close_stdout wch))
        (call report_bool "C_close_stdout2=" (call close_stdout wch))
        (call report_bool "C_close_stderr=" (call close_stderr wch))
        (call report_bool "C_close_stderr2=" (call close_stderr wch))
        (match (call wait wch (const i64 2000))
          (exited ec2) (do
            (call report_i64 "C_waitstdin_exit=" ec2)
            (call report_i64 "C_waitstdin_exit_get=" (call exit_code wch))
            (const unit))
          (signaled sg2) (do (call report_i64 "C_waitstdin_signal=" sg2) (const unit))
          (timed_out sg2) (do (call report_str "C_waitstdin=" "timed_out") (const unit))
          (running) (do (call report_str "C_waitstdin=" "running") (const unit))
          (err we2) (do (call report_i64 "C_waitstdin_err=" we2) (const unit)))
        (match (call wait wch (const i64 0))
          (exited ec3) (do (call report_bool "C_waitstdin_repeat=" (eq ec3 (const i64 6))) (const unit))
          (signaled sg3) (do (call report_i64 "C_waitstdin_repeat_sig=" sg3) (const unit))
          (timed_out sg3) (do (call report_str "C_waitstdin_repeat=" "timed_out") (const unit))
          (running) (do (call report_str "C_waitstdin_repeat=" "running") (const unit))
          (err we3) (do (call report_i64 "C_waitstdin_repeat_err=" we3) (const unit)))
        (call report_bool "C_waitstdin_free=" (call free wch))
        (const unit))
      (err wse) (do (call report_i64 "C_waitstdin_spawn_err=" wse) (const unit)))

    (let b_epipe (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "exit0"))
    (match (call spawn b_epipe "" "")
      (ok ech) (do
        (match (call wait ech (const i64 2000))
          (exited ee) (do (call report_i64 "C_epipe_exit=" ee) (const unit))
          (signaled sg) (do (call report_i64 "C_epipe_sig=" sg) (const unit))
          (timed_out sg) (do (call report_str "C_epipe=" "timed_out") (const unit))
          (running) (do (call report_str "C_epipe=" "running") (const unit))
          (err ee2) (do (call report_i64 "C_epipe_err=" ee2) (const unit)))
        (match (call write_stdin ech "after-exit")
          (ok n) (do (call report_i64 "C_epipe_written=" n) (const unit))
          (err ee3) (do (call report_i64 "C_epipe_write_err=" ee3) (const unit)))
        (let ef (call free ech))
        (drop ef)
        (const unit))
      (err ese) (do (call report_i64 "C_epipe_spawn_err=" ese) (const unit)))

    (return (const unit)))

  (fn section_d
    (private)
    (params) (ret unit) (effects io alloc)
    ; signal disposition and names
    (call report_str "D_sig15=" (call signal_name (const i64 15)))
    (call report_str "D_sig9=" (call signal_name (const i64 9)))
    (call report_str "D_sig2=" (call signal_name (const i64 2)))
    (call report_str "D_sigunk=" (call signal_name (const i64 999)))
    (call report_bool "D_ignore=" (call signal_ignore (call signal_term)))
    (call report_bool "D_raise=" (call raise_signal (call signal_term)))
    (call report_bool "D_default=" (call signal_default (call signal_term)))
    (call report_i64 "D_sigterm=" (call signal_term))
    (call report_i64 "D_sigkill=" (call signal_kill))
    (call report_i64 "D_sigint=" (call signal_int))
    (call report_i64 "D_sigpipe=" (call signal_pipe))

    (return (const unit)))

  (fn section_e
    (private)
    (params) (ret unit) (effects io alloc)
    ; invalid handles and read/write boundaries
    (call report_i64 "E_invalid_pid=" (cast wrap i64 (call child_pid (const i64 0))))
    (call report_i64 "E_invalid_in=" (call stdin_fd (const i64 0)))
    (call report_i64 "E_invalid_out=" (call stdout_fd (const i64 0)))
    (call report_i64 "E_invalid_errfd=" (call stderr_fd (const i64 0)))
    (call report_bool "E_invalid_close=" (call close_stdin (const i64 0)))
    (call report_bool "E_invalid_send=" (call send_signal (const i64 0) (const i64 15)))
    (call report_bool "E_invalid_free=" (call free (const i64 0)))
    (match (call wait (const i64 0) (const i64 0))
      (err ie) (do (call report_i64 "E_invalid_wait=" ie) (const unit))
      (exited ec) (do (call report_i64 "E_invalid_wait_exit=" ec) (const unit))
      (signaled sg) (do (call report_i64 "E_invalid_wait_sig=" sg) (const unit))
      (timed_out sg) (do (call report_str "E_invalid_wait=" "timed_out") (const unit))
      (running) (do (call report_str "E_invalid_wait=" "running") (const unit)))

    (let b_idle (call mk_argv3 {anl_str(py)} {anl_str(str(child))} "sleep"))
    (match (call spawn b_idle "" "")
      (ok ich) (do
        (match (call read_stdout_timeout ich (const u64 1024) (const i64 0))
          (retry) (do (call report_bool "E_retry=" (const bool true)) (const unit))
          (eof) (do (call report_str "E_retry=" "eof") (const unit))
          (data d) (do (call report_str "E_retry=" "data") (const unit))
          (err re) (do (call report_i64 "E_retry_err=" re) (const unit)))
        (match (call read_stdout_timeout ich (const u64 0) (const i64 0))
          (err re2) (do (call report_i64 "E_read_zero=" re2) (const unit))
          (eof) (do (call report_str "E_read_zero=" "eof") (const unit))
          (retry) (do (call report_str "E_read_zero=" "retry") (const unit))
          (data d2) (do (call report_str "E_read_zero=" "data") (const unit)))
        (match (call read_stdout_timeout ich (const u64 16777217) (const i64 0))
          (err re3) (do (call report_i64 "E_read_big=" re3) (const unit))
          (eof) (do (call report_str "E_read_big=" "eof") (const unit))
          (retry) (do (call report_str "E_read_big=" "retry") (const unit))
          (data d3) (do (call report_str "E_read_big=" "data") (const unit)))
        (match (call try_read_stdout ich (const u64 64))
          (retry) (do (call report_bool "E_try_read=" (const bool true)) (const unit))
          (eof) (do (call report_str "E_try_read=" "eof") (const unit))
          (data d4) (do (call report_str "E_try_read=" "data") (const unit))
          (err re4) (do (call report_i64 "E_try_read_err=" re4) (const unit)))
        (match (call try_write_stdin ich "xyz")
          (ok wn) (do (call report_i64 "E_try_write=" wn) (const unit))
          (err we) (do (call report_i64 "E_try_write_err=" we) (const unit)))
        (call report_bool "E_idle_free=" (call free ich))
        (const unit))
      (err ise) (do (call report_i64 "E_idle_spawn_err=" ise) (const unit)))

    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc)
    (call section_a)
    (call section_b)
    (call section_c1)
    (call section_c2)
    (call section_d)
    (call section_e)
    (call println_string "PROCESS_SIGNALS_SMOKE_OK")
    (return (const u32 0))))
''')

    expected_lines = [
        "A_pid_pos=true",
        "A_stdout_fd=true",
        "A_line1=true",
        "A_stream_running=true",
        "A_written=5",
        "A_got=true",
        "A_stderr=true",
        "A_stdout_eof=true",
        "A_exit_code=5",
        "A_wait_signal=0",
        "A_exit_code_get=5",
        "A_wait_repeat=true",
        "A_free=true",
        "A_free2=false",
        "B_big_out=1048576",
        "B_big_err=300000",
        "B_big_exit=11",
        "B_big_sig=0",
        "B_cap=27",
        "B_timeout=110",
        "B_missing=2",
        "B_badmax0=22",
        "B_badmaxhi=22",
        "B_big_in_out=1048576",
        "B_big_in_exit=11",
        "B_envadd=true",
        "B_envadd2=true",
        "B_envbad1=false",
        "B_envbad2=false",
        "B_env_exact=true",
        "B_env_exit=0",
        "B_inherit_exact=true",
        "B_inherit_exit=0",
        "B_parent_env=parentval",
        "B_badenv=22",
        "B_badworkdir=2",
        "C_ready=true",
        "C_terminate=true",
        "C_wait_signal_name=SIGTERM",
        "C_exit_code_sig=-1",
        "C_wait_signal_num=15",
        "C_wait_repeat=true",
        "C_sig_free=true",
        "C_sig_free2=false",
        "C_kill_send=true",
        "C_kill_signal=9",
        "C_kill2=true",
        "C_kill2_signal=9",
        "C_timeout_sig=9",
        "C_timeout_exit=-1",
        "C_timeout_signal=9",
        "C_timeout_free=true",
        "C_timeout_reaped=-3",
        "C_free_running=true",
        "C_free_running2=false",
        "C_free_reaped=-3",
        "C_try_wait_running=true",
        "C_close_stdin=true",
        "C_close_stdin2=false",
        "C_close_stdout=true",
        "C_close_stdout2=false",
        "C_close_stderr=true",
        "C_close_stderr2=false",
        "C_waitstdin_exit=6",
        "C_waitstdin_exit_get=6",
        "C_waitstdin_repeat=true",
        "C_waitstdin_free=true",
        "C_epipe_exit=0",
        "C_epipe_write_err=32",
        "D_sig15=SIGTERM",
        "D_sig9=SIGKILL",
        "D_sig2=SIGINT",
        "D_sigunk=SIGUNKNOWN",
        "D_ignore=true",
        "D_raise=true",
        "D_default=true",
        "D_sigterm=15",
        "D_sigkill=9",
        "D_sigint=2",
        "D_sigpipe=13",
        "E_invalid_pid=0",
        "E_invalid_in=-1",
        "E_invalid_out=-1",
        "E_invalid_errfd=-1",
        "E_invalid_close=false",
        "E_invalid_send=false",
        "E_invalid_free=false",
        "E_invalid_wait=22",
        "E_retry=true",
        "E_read_zero=22",
        "E_read_big=22",
        "E_try_read=true",
        "E_try_write=3",
        "E_idle_free=true",
        "PROCESS_SIGNALS_SMOKE_OK",
    ]
    expected = ("\n".join(expected_lines) + "\n").encode()

    env = dict(os.environ)
    env["ANL_PSIG_PARENT"] = "parentval"
    env.pop("ONLYVAR", None)
    env.pop("EMPTYV", None)

    checked = run([str(ANLANG), "check", str(src)])
    if checked.returncode != 0 or checked.stderr.strip():
        fail("check failed", checked.stdout, checked.stderr)

    interp = run([str(ANLANG), "run", str(src)], env=env, timeout=90)
    out = interp.stdout
    if out == expected + b"0\n":
        out = expected
    if interp.returncode != 0 or out != expected or interp.stderr.strip():
        fail("interpreter mismatch",
             f"rc={interp.returncode}",
             f"stdout={out!r}",
             f"expected={expected!r}",
             f"stderr={interp.stderr!r}")

    exe = tmp / "process_signals"
    built = run([str(ANLANG), "build", str(src), "-o", str(exe)])
    if built.returncode != 0 or built.stderr.strip():
        fail("native build failed", built.stdout, built.stderr)
    native = run([str(exe)], env=env, timeout=90)
    if native.returncode != 0 or native.stdout != expected or native.stderr.strip():
        fail("native mismatch",
             f"rc={native.returncode}",
             f"stdout={native.stdout!r}",
             f"expected={expected!r}",
             f"stderr={native.stderr!r}")

    # Leak check on the native runtime without preloading ASan into child execs.
    lsan_src = tmp / "process_signals_lsan.anl"
    lsan_src.write_text(f'''(anl 1 (module processsignalslsan)
      (import "{ROOT}/lib/std/process.anl"
        (only spawn_replace_env close_stdin wait wait_result free))
      (import "{ROOT}/lib/std/io.anl" (only println_bool))
      (fn main (params) (ret u32) (effects io alloc)
        (let blob "/bin/true")
        (match (call spawn_replace_env blob "" "")
          (ok ch) (do
            (let cl (call close_stdin ch))
            (drop cl)
            (match (call wait ch (const i64 2000))
              (exited ec) (do
                (call println_bool (eq ec (const i64 0)))
                (const unit))
              (signaled sg) (do (call println_bool (const bool false)) (const unit))
              (timed_out sg) (do (call println_bool (const bool false)) (const unit))
              (running) (do (call println_bool (const bool false)) (const unit))
              (err ee) (do (call println_bool (const bool false)) (const unit)))
            (let freed (call free ch))
            (call println_bool freed)
            (const unit))
          (err sc) (do (call println_bool (const bool false)) (const unit)))
        (return (const u32 0))))
''')
    lsan_exe = tmp / "process_signals_lsan"
    lsan_built = run([str(ANLANG), "build", str(lsan_src), "-o", str(lsan_exe)])
    if lsan_built.returncode != 0 or lsan_built.stderr.strip():
        fail("lsan native build failed", lsan_built.stdout, lsan_built.stderr)
    lsan_env = asan_env()
    lsan_env["ANL_PSIG_PARENT"] = "parentval"
    lsan = run([str(lsan_exe)], env=lsan_env, timeout=30)
    check_asan_stderr("lsan", lsan.stderr)
    if lsan.returncode != 0 or lsan.stdout != b"true\ntrue\n":
        fail("lsan native run mismatch",
             f"rc={lsan.returncode}",
             f"stdout={lsan.stdout!r}",
             f"stderr={lsan.stderr!r}")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("process signals smoke ok")
