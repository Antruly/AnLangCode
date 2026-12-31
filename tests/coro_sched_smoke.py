#!/usr/bin/env python3
"""Coroutine scheduler + timer integration smoke and microbench tests.

Covers std.sched over std.async providers (epoll default, io_uring when
available) on the interpreter and native backends:

- scheduler queue, fair FIFO round-robin, timers/deadlines, task states,
  completion results, cancellation and cleanup, invalid/double cancel/free;
- wait conditions on sockets and timers with multiple concurrent tasks;
- single-threaded coroutine echo server (two concurrent clients);
- cancellation of waiting tasks unregisters loop interest and frees state;
- deterministic churn/fuzz loop for slot reuse and leak checks;
- 1k/10k task-switch microbench (native timing) and interpreter switch smoke.

The interpreter has a fixed evaluation step budget (ANL_EVAL_MAX_STEPS); the
10k switch timing therefore runs on the native backend, while smaller switch
counts verify interpreter/native parity.
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
ANLS = ROOT / "anlang" / "lib" / "std"
_inc = str(ROOT / "lib")
_old = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old}" if _old else _inc
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd, env=None, timeout=60):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env, timeout=timeout)


def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env


def clean_env(extra=None):
    env = dict(os.environ)
    env.pop("ANLANG_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    if extra:
        env.update(extra)
    return env


def check_sanitizer(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:",
                   "UndefinedBehaviorSanitizer"):
        if needle in text:
            fail(f"{label}: sanitizer report: {needle}", stderr)


def normalize(stdout, expected):
    if stdout == expected + b"0\n":
        return expected
    return stdout


def expected_bytes(lines):
    return ("\n".join(lines) + "\n").encode()


def build_native(label, src, out):
    rb = run([str(ANLANG), "build", str(src), "-o", str(out)])
    if rb.returncode != 0 or rb.stderr.strip():
        fail(f"{label}: native build failed", rb.stdout, rb.stderr)
    return out


def run_pair(label, src_text, expected_lines, tmp, provider=None, asan=True):
    """Run one AnLang program on interpreter and native, compare exact output."""
    env_extra = {"ANLANG_ASYNC_BACKEND": provider} if provider else {}
    src = tmp / f"{label}.anl"
    src.write_text(src_text)
    exe = tmp / f"{label}_bin"
    build_native(label, src, exe)
    expected = expected_bytes(expected_lines)

    env_i = clean_env(env_extra)
    ri = run([str(ANLANG), "run", str(src)], env=env_i)
    outi = normalize(ri.stdout, expected)
    if ri.returncode != 0 or outi != expected:
        fail(f"{label}: interpreter mismatch",
             f"rc={ri.returncode}", f"stdout={ri.stdout!r}",
             f"stderr={ri.stderr!r}", f"expected={expected!r}")

    env_n = clean_env(env_extra)
    if asan:
        env_n = asan_env()
        env_n.pop("ANLANG_ASYNC_BACKEND", None)
        env_n.pop("ANLANG_BACKENDS_FILE", None)
        env_n.update(env_extra)
    rn = run([str(exe)], env=env_n)
    if asan:
        check_sanitizer(label, rn.stderr)
    outn = normalize(rn.stdout, expected)
    if rn.returncode != 0 or outn != expected:
        fail(f"{label}: native mismatch",
             f"rc={rn.returncode}", f"stdout={rn.stdout!r}",
             f"stderr={rn.stderr!r}", f"expected={expected!r}")
    return ri.stdout, rn.stdout


CORE_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro task_result
          task_timed_out wait_io wait_read wait_write wait_timer cancel complete
          release run_once run_until_idle active_count ready_count
          (state_free s_free_state) (state_ready s_ready)
          (state_waiting_io s_wait_io) (state_waiting_timer s_wait_timer)
          (state_done s_done) (state_cancelled s_cancelled)
          (state_running s_running) err_timeout))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (free c_free) (state c_state) (set_state c_set_state)
          (slot_get c_slot_get) (slot_set c_slot_set) (done c_done) (set_done c_set_done)))
  (import "{ANLS}/io.anl"
    (only println_i64 println_bool println_u32))
  (import "{ANLS}/time.anl"
    (only monotonic_ms))
  (import "{ANLS}/string.anl"
    (only (println_string pstr)))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c0 (call task_coro s task))
    (if (eq c0 (const i64 0)) (do (return (const unit))) (do))
    (let mode0 (call c_slot_get c0 (const u32 0)))
    (if (eq mode0 (const i64 0))
      (do
        (let ylbl (call c_slot_get c0 (const u32 2)))
        (let ylog (cast wrap i64 (call c_slot_get c0 (const u32 4))))
        (if (gt ylog (const i64 0))
          (do (let yap (bytes.append_u8 ylog (cast wrap u32 ylbl))) (drop yap))
          (do))
        (let ycnt (add (call c_slot_get c0 (const u32 3)) (const i64 1)))
        (call c_slot_set c0 (const u32 3) ycnt)
        (if (ge ycnt (call c_slot_get c0 (const u32 1)))
          (do (call c_set_done c0 (const bool true)))
          (do)))
      (do))
    (if (eq mode0 (const i64 1))
      (do
        (let c_res (call c_slot_get c0 (const u32 2)))
        (let c_ok (call complete s task c_res))
        (call println_bool c_ok))
      (do))
    (if (eq mode0 (const i64 2))
      (do
        (let x_ok (call cancel s task))
        (call println_bool x_ok))
      (do))
    (if (eq mode0 (const i64 3))
      (do
        (let w1 (call wait_io s task (const i64 0) (const u32 0)))
        (let w2 (call wait_io s task (const i64 0) (const u32 4)))
        (let w3 (call wait_read s task (const i64 0)))
        (let w4 (call wait_write s task (const i64 -5)))
        (call println_bool (not w1))
        (call println_bool (not w2))
        (call println_bool (not w3))
        (call println_bool (not w4))
        (let wb_ok (call complete s task (const i64 7)))
        (call println_bool wb_ok))
      (do))
    (if (eq mode0 (const i64 4))
      (do
        (let tst (call c_state c0))
        (if (eq tst (const i64 0))
          (do
            (call c_set_state c0 (const i64 1))
            (let tdelay (call c_slot_get c0 (const u32 1)))
            (let twok (call wait_timer s task (cast wrap u64 tdelay)))
            (call c_slot_set c0 (const u32 5) (select twok (const i64 1) (const i64 0))))
          (do
            (let tto (call task_timed_out s task))
            (let tres (select tto (call err_timeout) (const i64 0)))
            (let tcok (call complete s task tres))
            (call println_bool tcok))))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    ;; invalid scheduler handles
    (call println_bool (eq (call active_count (const i64 0)) (const u64 0)))
    (call println_bool (eq (call ready_count (const i64 -1)) (const u64 0)))
    (call println_i64 (call run_once (const i64 0) (const i64 0) (fnref step)))
    (call println_bool (call sch_free (const i64 0)))
    (call println_bool (eq (call task_state (const i64 0) (const i64 1)) (const u32 0)))
    (call println_bool (call cancel (const i64 0) (const i64 1)))
    (let ctmp (call c_new (const i64 0) (const u32 2)))
    (call println_bool (eq (call add (const i64 0) ctmp) (const i64 0)))
    (call c_free ctmp)
    ;; new scheduler
    (let s (call sch_new))
    (call println_bool (gt s (const i64 0)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_bool (eq (call add s (const i64 0)) (const i64 0)))
    (call println_bool (eq (call add s (const i64 -3)) (const i64 0)))
    (call println_bool (eq (call add s (const i64 123456789)) (const i64 0)))
    (let cd (call c_new (const i64 0) (const u32 2)))
    (call c_set_done cd (const bool true))
    (call println_bool (eq (call add s cd) (const i64 0)))
    (call c_free cd)
    ;; fairness round-robin
    (let log (bytes.new (const u64 32)))
    (let cf1 (call c_new (const i64 0) (const u32 6)))
    (let cf2 (call c_new (const i64 0) (const u32 6)))
    (let cf3 (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set cf1 (const u32 0) (const i64 0))
    (call c_slot_set cf2 (const u32 0) (const i64 0))
    (call c_slot_set cf3 (const u32 0) (const i64 0))
    (call c_slot_set cf1 (const u32 1) (const i64 2))
    (call c_slot_set cf2 (const u32 1) (const i64 2))
    (call c_slot_set cf3 (const u32 1) (const i64 2))
    (call c_slot_set cf1 (const u32 2) (const i64 49))
    (call c_slot_set cf2 (const u32 2) (const i64 50))
    (call c_slot_set cf3 (const u32 2) (const i64 51))
    (call c_slot_set cf1 (const u32 4) log)
    (call c_slot_set cf2 (const u32 4) log)
    (call c_slot_set cf3 (const u32 4) log)
    (let tf1 (call add s cf1))
    (let tf2 (call add s cf2))
    (let tf3 (call add s cf3))
    (call println_bool (and (gt tf1 (const i64 0)) (and (gt tf2 (const i64 0)) (gt tf3 (const i64 0)))))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_bool (eq (call add s cf1) (const i64 0)))
    (call println_bool (eq (call task_state s tf1) (call s_ready)))
    (call println_bool (eq (call task_coro s tf1) cf1))
    (call println_bool (not (call wait_timer s tf1 (const u64 10))))
    (call println_bool (not (call release s tf1)))
    (let fsteps (call run_until_idle s (fnref step)))
    (call println_i64 fsteps)
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (let flog (bytes.to_string log))
    (call pstr flog)
    (bytes.free log)
    (call println_bool (eq (call task_state s tf1) (call s_done)))
    (call println_bool (eq (call task_state s tf2) (call s_done)))
    (call println_bool (eq (call task_state s tf3) (call s_done)))
    (call println_bool (eq (call task_coro s tf1) (const i64 0)))
    (call println_bool (eq (call task_result s tf1) (const i64 0)))
    (call println_bool (call release s tf1))
    (call println_bool (call release s tf1))
    (call println_bool (eq (call task_state s tf1) (call s_free_state)))
    (let forged (add tf2 (const i64 65536)))
    (call println_bool (eq (call task_state s forged) (const u32 0)))
    (call println_bool (not (call cancel s forged)))
    (call println_bool (not (call complete s forged (const i64 1))))
    (call println_bool (not (call release s forged)))
    (call println_bool (eq (call task_coro s forged) (const i64 0)))
    (call println_bool (eq (call task_result s forged) (const i64 0)))
    (call println_bool (not (call task_timed_out s forged)))
    (call println_bool (call release s tf2))
    (call println_bool (call release s tf3))
    ;; explicit completion with result
    (let ccr (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set ccr (const u32 0) (const i64 1))
    (call c_slot_set ccr (const u32 2) (const i64 42))
    (let tcr (call add s ccr))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call println_bool (eq (call task_state s tcr) (call s_done)))
    (call println_bool (eq (call task_result s tcr) (const i64 42)))
    (call println_bool (not (call cancel s tcr)))
    (call println_bool (not (call complete s tcr (const i64 9))))
    (call println_bool (call release s tcr))
    (call println_bool (not (call release s tcr)))
    ;; self cancellation
    (let csc (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set csc (const u32 0) (const i64 2))
    (let tsc (call add s csc))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call println_bool (eq (call task_state s tsc) (call s_cancelled)))
    (call println_bool (not (call cancel s tsc)))
    (call println_bool (call release s tsc))
    ;; invalid wait arguments while running
    (let cwb (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set cwb (const u32 0) (const i64 3))
    (let twb (call add s cwb))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call println_bool (eq (call task_state s twb) (call s_done)))
    (call println_bool (eq (call task_result s twb) (const i64 7)))
    (call println_bool (call release s twb))
    ;; cancel a queued ready task removes it from the queue
    (let log2 (bytes.new (const u64 32)))
    (let cq1 (call c_new (const i64 0) (const u32 6)))
    (let cq2 (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set cq1 (const u32 0) (const i64 0))
    (call c_slot_set cq2 (const u32 0) (const i64 0))
    (call c_slot_set cq1 (const u32 1) (const i64 5))
    (call c_slot_set cq2 (const u32 1) (const i64 5))
    (call c_slot_set cq1 (const u32 2) (const i64 55))
    (call c_slot_set cq2 (const u32 2) (const i64 56))
    (call c_slot_set cq1 (const u32 4) log2)
    (call c_slot_set cq2 (const u32 4) log2)
    (let tq1 (call add s cq1))
    (let tq2 (call add s cq2))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_bool (call cancel s tq1))
    (call println_bool (not (call cancel s tq1)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (let qsteps (call run_until_idle s (fnref step)))
    (call println_i64 qsteps)
    (let qlog (bytes.to_string log2))
    (call pstr qlog)
    (bytes.free log2)
    (call println_bool (call release s tq2))
    (call println_bool (call release s tq1))
    ;; timer deadline and timeout code
    (let ctm (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set ctm (const u32 0) (const i64 4))
    (call c_slot_set ctm (const u32 1) (const i64 300))
    (let ttm (call add s ctm))
    (call println_i64 (call run_until_idle s (fnref step)))
    (call println_i64 (cast wrap i64 (call task_state s ttm)))
    (call println_bool (eq (call task_state s ttm) (call s_wait_timer)))
    (let tm0 (call monotonic_ms))
    (call println_i64 (call run_once s (const i64 1000) (fnref step)))
    (let tm1 (call monotonic_ms))
    (call println_bool (ge (sub tm1 tm0) (const u64 20)))
    (call println_bool (eq (call task_state s ttm) (call s_done)))
    (call println_bool (eq (call task_result s ttm) (call err_timeout)))
    (call println_bool (call release s ttm))
    ;; cancel waiting timer and saturated huge delay
    (let ctw (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set ctw (const u32 0) (const i64 4))
    (call c_slot_set ctw (const u32 1) (const i64 1000))
    (let ttw (call add s ctw))
    (call println_i64 (call run_until_idle s (fnref step)))
    (call println_bool (call cancel s ttw))
    (call println_bool (not (call cancel s ttw)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_bool (call release s ttw))
    (let chg (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set chg (const u32 0) (const i64 4))
    (call c_slot_set chg (const u32 1) (cast wrap i64 (const u64 18446744073709551615)))
    (let thg (call add s chg))
    (call println_i64 (call run_until_idle s (fnref step)))
    (call println_bool (eq (call task_state s thg) (call s_wait_timer)))
    (call println_bool (call cancel s thg))
    (call println_bool (call release s thg))
    ;; idle run_once with negative timeout does not block; invalid after free
    (call println_i64 (call run_once s (const i64 -1) (fnref step)))
    (let cxf (call c_new (const i64 0) (const u32 2)))
    (call println_bool (call sch_free s))
    (call println_bool (not (call sch_free s)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call println_i64 (call run_until_idle s (fnref step)))
    (call println_bool (eq (call task_state s tf1) (const u32 0)))
    (call println_bool (not (call cancel s tf1)))
    (call println_bool (not (call release s tf1)))
    (call println_bool (not (call complete s tf1 (const i64 1))))
    (call println_bool (not (call wait_timer s tf1 (const u64 10))))
    (call println_bool (eq (call add s cxf) (const i64 0)))
    (call c_free cxf)
    (return (const u32 0))))
'''

# Verified deterministic output of CORE_SOURCE (105 lines before the trailing
# interpreter return value; every check is true/count 0/6/1/3 etc.).
CORE_EXPECTED = [
    'true', 'true', '-1', 'false', 'true', 'false', 'true', 'true',
    '0', '0', 'true', 'true', 'true', 'true', 'true', '3',
    '3', 'true', 'true', 'true', 'true', 'true', '6', '0',
    '0', '123123', 'true', 'true', 'true', 'true', 'true', 'true',
    'false', 'true', 'true', 'true', 'true', 'true', 'true', 'true',
    'true', 'true', 'true', 'true', '1', 'true', 'true', 'true',
    'true', 'true', 'true', 'true', '1', 'true', 'true', 'true',
    'true', 'true', 'true', 'true', 'true', '1', 'true', 'true',
    'true', '2', 'true', 'true', '1', '5', '88888', 'true',
    'true', '1', '3', 'true', 'true', '1', 'true', 'true',
    'true', 'true', '1', 'true', 'true', '0', 'true', '1',
    'true', 'true', 'true', '0', 'true', 'true', '0', '0',
    '-1', '-1', 'true', 'true', 'true', 'true', 'true', 'true',
]

CANCEL_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro task_result
          cancel complete release run_once run_until_idle active_count ready_count
          wait_read (state_waiting_io s_wait_io) (state_cancelled s_cancelled)
          (state_done s_done)))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (free c_free) (state c_state) (set_state c_set_state)
          (slot_get c_slot_get) (slot_set c_slot_set) (done c_done) (set_done c_set_done)))
  (import "{ANLS}/net.anl"
    (only tcp_connect send recv_or (close net_close)))
  (import "{ANLS}/io.anl" (only println_i64 println_bool))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let st (call c_state c))
    (if (eq st (const i64 0))
      (do
        (call c_set_state c (const i64 1))
        (let h (cast wrap i64 (call c_slot_get c (const u32 2))))
        (let ok (call wait_read s task h))
        (if ok
          (do (call c_slot_set c (const u32 1) (const i64 1)))
          (do
            (let cf (call complete s task (const i64 99)))
            (call println_bool cf))))
      (do
        (let h2 (cast wrap i64 (call c_slot_get c (const u32 2))))
        (let got (call recv_or h2 (const u64 64) (const i64 100) "fb"))
        (let glen (str.len got))
        (call println_i64 (cast wrap i64 glen))
        (call net_close h2)
        (let okd (call complete s task (const i64 5)))
        (call println_bool okd)))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (let h (call tcp_connect "127.0.0.1" (const u32 {{port}}) (const i64 1000)))
    (call println_bool (gt h (const i64 0)))
    (let sent (call send h "x" (const i64 1000)))
    (call println_bool (gt sent (const i64 0)))
    (let c (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set c (const u32 2) h)
    (let t (call add s c))
    (let n (call run_until_idle s (fnref step)))
    (call println_i64 n)
    (call println_bool (eq (call task_state s t) (call s_wait_io)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_bool (call cancel s t))
    (call println_bool (not (call cancel s t)))
    (call println_bool (eq (call task_state s t) (call s_cancelled)))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_i64 (call run_once s (const i64 0) (fnref step)))
    (call net_close h)
    ;; registration on a closed handle fails safely without dangling state
    (let c2 (call c_new (const i64 0) (const u32 4)))
    (call c_slot_set c2 (const u32 2) h)
    (let t2 (call add s c2))
    (let r2 (call run_once s (const i64 0) (fnref step)))
    (call println_i64 r2)
    (call println_bool (eq (call c_slot_get c2 (const u32 1)) (const i64 0)))
    (call println_bool (eq (call task_state s t2) (call s_done)))
    (call println_bool (eq (call task_result s t2) (const i64 99)))
    (call println_bool (call release s t))
    (call println_bool (call release s t2))
    (call println_bool (call sch_free s))
    (call println_bool (not (call sch_free s)))
    (return (const u32 0))))
'''

CANCEL_EXPECTED = [
    'true', 'true', '1', 'true', '1', '0', 'true', 'true',
    'true', '0', '0', '0', 'true', '1', 'true', 'true',
    'true', 'true', 'true', 'true', 'true',
]

MULTI_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro task_result
          task_timed_out wait_read wait_timer complete release run_once run_until_idle
          active_count ready_count (state_waiting_io sw_io) (state_waiting_timer sw_timer)
          (state_done sw_done)))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (free c_free) (state c_state) (set_state c_set_state)
          (slot_get c_slot) (slot_set c_set) (done c_done) (set_done c_set_done)))
  (import "{ANLS}/net.anl"
    (only tcp_connect send recv_or (close net_close)))
  (import "{ANLS}/io.anl" (only println_i64 println_bool))
  (import "{ANLS}/time.anl" (only monotonic_ms))
  (import "{ANLS}/string.anl"
    (only (length slen) (byte_at sbyte)))
  (fn has_byte (params (h i64) (b u32)) (ret bool) (effects alloc)
    (let n (bytes.len h))
    (let i (const u64 0))
    (let found (const bool false))
    (while (and (lt i n) (not found))
      (do
        (let v (bytes.get_u8 h i (const u32 0)))
        (if (eq v b) (do (set found (const bool true))) (do))
        (set i (add i (const u64 1)))))
    (return found))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let mode (call c_slot c (const u32 0)))
    (if (eq mode (const i64 1))
      (do
        (let st (call c_state c))
        (if (eq st (const i64 0))
          (do
            (call c_set_state c (const i64 1))
            (let dly (call c_slot c (const u32 1)))
            (let wok (call wait_timer s task (cast wrap u64 dly)))
            (call c_set c (const u32 5) (select wok (const i64 1) (const i64 0))))
          (do
            (let to (call task_timed_out s task))
            (let okw (and to (eq (call c_slot c (const u32 5)) (const i64 1))))
            (if okw
              (do
                (let lbl (call c_slot c (const u32 2)))
                (let lg (cast wrap i64 (call c_slot c (const u32 4))))
                (let ap (bytes.append_u8 lg (cast wrap u32 lbl)))
                (drop ap))
              (do))
            (let res (select to (const i64 110) (const i64 0)))
            (let cok (call complete s task res))
            (drop cok))))
      (do))
    (if (eq mode (const i64 2))
      (do
        (let st2 (call c_state c))
        (if (eq st2 (const i64 0))
          (do
            (call c_set_state c (const i64 1))
            (let wh (cast wrap i64 (call c_slot c (const u32 2))))
            (let wr (call wait_read s task wh))
            (call c_set c (const u32 5) (select wr (const i64 1) (const i64 0))))
          (do
            (let sh (cast wrap i64 (call c_slot c (const u32 2))))
            (let got (call recv_or sh (const u64 64) (const i64 1000) "fb"))
            (let glen (call slen got))
            (let lastb (call sbyte got (const u64 4)))
            (let expb (cast wrap u8 (call c_slot c (const u32 3))))
            (let okd (and (eq glen (const u64 5)) (eq lastb expb)))
            (let lg2 (cast wrap i64 (call c_slot c (const u32 4))))
            (let lbl3 (call c_slot c (const u32 6)))
            (if okd
              (do
                (let ap2 (bytes.append_u8 lg2 (cast wrap u32 lbl3)))
                (drop ap2))
              (do))
            (call net_close sh)
            (let res2 (select okd (const i64 1) (const i64 0)))
            (let cok2 (call complete s task res2))
            (drop cok2))))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (call println_bool (gt s (const i64 0)))
    (let ha (call tcp_connect "127.0.0.1" (const u32 {{port_a}}) (const i64 1000)))
    (let hb (call tcp_connect "127.0.0.1" (const u32 {{port_b}}) (const i64 1000)))
    (call println_bool (and (gt ha (const i64 0)) (gt hb (const i64 0))))
    (let sa (call send ha "fromA" (const i64 1000)))
    (let sb (call send hb "fromB" (const i64 1000)))
    (call println_bool (and (eq sa (const i64 5)) (eq sb (const i64 5))))
    (let log (bytes.new (const u64 32)))
    (let ct1 (call c_new (const i64 0) (const u32 8)))
    (let ct2 (call c_new (const i64 0) (const u32 8)))
    (let csa (call c_new (const i64 0) (const u32 8)))
    (let csb (call c_new (const i64 0) (const u32 8)))
    (call c_set ct1 (const u32 0) (const i64 1))
    (call c_set ct2 (const u32 0) (const i64 1))
    (call c_set ct1 (const u32 1) (const i64 300))
    (call c_set ct2 (const u32 1) (const i64 700))
    (call c_set ct1 (const u32 2) (const i64 49))
    (call c_set ct2 (const u32 2) (const i64 50))
    (call c_set ct1 (const u32 4) log)
    (call c_set ct2 (const u32 4) log)
    (call c_set csa (const u32 0) (const i64 2))
    (call c_set csb (const u32 0) (const i64 2))
    (call c_set csa (const u32 2) ha)
    (call c_set csb (const u32 2) hb)
    (call c_set csa (const u32 3) (const i64 65))
    (call c_set csb (const u32 3) (const i64 66))
    (call c_set csa (const u32 4) log)
    (call c_set csb (const u32 4) log)
    (call c_set csa (const u32 6) (const i64 65))
    (call c_set csb (const u32 6) (const i64 66))
    (let tt1 (call add s ct1))
    (let tt2 (call add s ct2))
    (let tsa (call add s csa))
    (let tsb (call add s csb))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (let steps0 (call run_until_idle s (fnref step)))
    (call println_i64 steps0)
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_bool (eq (call task_state s tt1) (call sw_timer)))
    (call println_bool (eq (call task_state s tt2) (call sw_timer)))
    (call println_bool (eq (call task_state s tsa) (call sw_io)))
    (call println_bool (eq (call task_state s tsb) (call sw_io)))
    (let t0 (call monotonic_ms))
    (let loops (const i64 0))
    (let running (const bool true))
    (while (and running (lt loops (const i64 1000)))
      (do
        (if (eq (call active_count s) (const u64 0))
          (do (set running (const bool false)))
          (do
            (let rr (call run_once s (const i64 1000) (fnref step)))
            (if (lt rr (const i64 0))
              (do (set running (const bool false)))
              (do (set loops (add loops (const i64 1)))))))))
    (let t1 (call monotonic_ms))
    (call println_bool (eq (call active_count s) (const u64 0)))
    (call println_bool (ge (sub t1 t0) (const u64 200)))
    (call println_i64 (cast wrap i64 (bytes.len log)))
    (call println_bool (call has_byte log (const u32 49)))
    (call println_bool (call has_byte log (const u32 50)))
    (call println_bool (call has_byte log (const u32 65)))
    (call println_bool (call has_byte log (const u32 66)))
    (call println_bool (eq (call task_result s tt1) (const i64 110)))
    (call println_bool (eq (call task_result s tt2) (const i64 110)))
    (call println_bool (eq (call task_result s tsa) (const i64 1)))
    (call println_bool (eq (call task_result s tsb) (const i64 1)))
    (call println_bool (eq (call task_state s tt1) (call sw_done)))
    (call println_bool (eq (call task_state s tt2) (call sw_done)))
    (call println_bool (eq (call task_state s tsa) (call sw_done)))
    (call println_bool (eq (call task_state s tsb) (call sw_done)))
    (call println_bool (call release s tt1))
    (call println_bool (call release s tt2))
    (call println_bool (call release s tsa))
    (call println_bool (call release s tsb))
    (bytes.free log)
    (call println_bool (call sch_free s))
    (return (const u32 0))))
'''

MULTI_EXPECTED = [
    "true", "true", "true", "4", "4", "4", "4", "0",
    "true", "true", "true", "true",
    "true", "true", "4",
    "true", "true", "true", "true",
    "true", "true", "true", "true",
    "true", "true", "true", "true",
    "true", "true", "true", "true", "true",
]

ECHO_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_coro run_once active_count wait_read))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (state c_state) (set_state c_set_state)
          (slot_get c_slot) (slot_set c_set) (done c_done) (set_done c_set_done)))
  (import "{ANLS}/net.anl"
    (only tcp_listen tcp_accept send recv_or (close net_close)))
  (import "{ANLS}/io.anl" (only println_i64 println_bool))
  (import "{ANLS}/string.anl" (only (length slen) (println_string pstr)))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let mode (call c_slot c (const u32 0)))
    (if (eq mode (const i64 0))
      (do
        (let st0 (call c_state c))
        (if (eq st0 (const i64 0))
          (do
            (call c_set_state c (const i64 1))
            (let lh0 (cast wrap i64 (call c_slot c (const u32 2))))
            (let ok0 (call wait_read s task lh0))
            (drop ok0))
          (do
            (let lh1 (cast wrap i64 (call c_slot c (const u32 2))))
            (let conn (call tcp_accept lh1 (const i64 0)))
            (if (gt conn (const i64 0))
              (do
                (let hc (call c_new (const i64 0) (const u32 8)))
                (let lg0 (call c_slot c (const u32 4)))
                (call c_set hc (const u32 0) (const i64 1))
                (call c_set hc (const u32 2) conn)
                (call c_set hc (const u32 4) lg0)
                (let htask (call add s hc))
                (drop htask)
                (let acc (add (call c_slot c (const u32 1)) (const i64 1)))
                (call c_set c (const u32 1) acc)
                (if (ge acc (const i64 2))
                  (do
                    (call net_close lh1)
                    (call c_set_done c (const bool true)))
                  (do
                    (let ok1 (call wait_read s task lh1))
                    (drop ok1))))
              (do
                (let ok2 (call wait_read s task lh1))
                (drop ok2))))))
      (do))
    (if (eq mode (const i64 1))
      (do
        (let st1 (call c_state c))
        (if (eq st1 (const i64 0))
          (do
            (call c_set_state c (const i64 1))
            (let ch0 (cast wrap i64 (call c_slot c (const u32 2))))
            (let okh (call wait_read s task ch0))
            (drop okh))
          (do
            (let ch1 (cast wrap i64 (call c_slot c (const u32 2))))
            (let data (call recv_or ch1 (const u64 64) (const i64 1000) "fb"))
            (let dlen (call slen data))
            (let sent (call send ch1 data (const i64 1000)))
            (if (and (gt dlen (const u64 0)) (eq sent (cast wrap i64 dlen)))
              (do
                (let lg1 (cast wrap i64 (call c_slot c (const u32 4))))
                (let ap (bytes.append_u8 lg1 (const u32 33)))
                (drop ap))
              (do))
            (call net_close ch1)
            (call c_set_done c (const bool true)))))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (if (le s (const i64 0))
      (do
        (call pstr "SKIP")
        (return (const u32 0)))
      (do))
    (call println_bool (const bool true))
    (let listener (call tcp_listen "127.0.0.1" (const u32 {{port}}) (const u32 4)))
    (call println_bool (gt listener (const i64 0)))
    (let log (bytes.new (const u64 32)))
    (let lc (call c_new (const i64 0) (const u32 8)))
    (call c_set lc (const u32 0) (const i64 0))
    (call c_set lc (const u32 1) (const i64 0))
    (call c_set lc (const u32 2) listener)
    (call c_set lc (const u32 4) log)
    (let lt (call add s lc))
    (call println_bool (gt lt (const i64 0)))
    (let iters (const i64 0))
    (let running (const bool true))
    (while (and running (lt iters (const i64 10000)))
      (do
        (if (eq (call active_count s) (const u64 0))
          (do (set running (const bool false)))
          (do
            (let rr (call run_once s (const i64 1000) (fnref step)))
            (if (lt rr (const i64 0))
              (do (set running (const bool false)))
              (do (set iters (add iters (const i64 1)))))))))
    (call println_i64 (cast wrap i64 (bytes.len log)))
    (call println_bool (eq (call active_count s) (const u64 0)))
    (bytes.free log)
    (call println_bool (call sch_free s))
    (call pstr "echo-server-ok")
    (return (const u32 0))))
'''

ECHO_EXPECTED = ["true", "true", "true", "2", "true", "true", "echo-server-ok"]

FUZZ_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro task_result
          cancel complete release run_until_idle active_count ready_count))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (free c_free) (state c_state) (set_state c_set_state)
          (slot_get c_slot) (slot_set c_set) (done c_done) (set_done c_set_done)))
  (import "{ANLS}/io.anl" (only println_i64 println_bool))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let mode (call c_slot c (const u32 0)))
    (if (eq mode (const i64 0))
      (do
        (let cnt (add (call c_slot c (const u32 3)) (const i64 1)))
        (call c_set c (const u32 3) cnt)
        (if (ge cnt (call c_slot c (const u32 1)))
          (do (call c_set_done c (const bool true)))
          (do)))
      (do))
    (if (eq mode (const i64 1))
      (do
        (let cr (call c_slot c (const u32 2)))
        (let okc (call complete s task cr))
        (drop okc))
      (do))
    (if (eq mode (const i64 2))
      (do
        (let okx (call cancel s task))
        (drop okx))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (let bad (const i64 0))
    (let rel (const i64 0))
    (let i (const i64 0))
    (while (lt i (const i64 60))
      (do
        (let ca (call c_new (const i64 0) (const u32 5)))
        (let cb (call c_new (const i64 0) (const u32 5)))
        (let cc (call c_new (const i64 0) (const u32 5)))
        (call c_set ca (const u32 0) (const i64 0))
        (call c_set cb (const u32 0) (const i64 1))
        (call c_set cc (const u32 0) (const i64 2))
        (call c_set ca (const u32 1) (const i64 1))
        (call c_set cb (const u32 2) (const i64 7))
        (let ta (call add s ca))
        (let tb (call add s cb))
        (let tc (call add s cc))
        (let rem3 (match (rem i (const i64 3)) (ok rv) rv (err) (const i64 0)))
        (if (eq rem3 (const i64 0))
          (do
            (let cx (call cancel s tb))
            (if (not cx) (do (set bad (add bad (const i64 1)))) (do)))
          (do))
        (let stp (call run_until_idle s (fnref step)))
        (if (lt stp (const i64 1))
          (do (set bad (add bad (const i64 1))))
          (do))
        (if (ne (call active_count s) (const u64 0))
          (do (set bad (add bad (const i64 1))))
          (do))
        (if (ne (call ready_count s) (const u64 0))
          (do (set bad (add bad (const i64 1))))
          (do))
        (if (call release s ta) (do (set rel (add rel (const i64 1)))) (do (set bad (add bad (const i64 1)))))
        (if (call release s tb) (do (set rel (add rel (const i64 1)))) (do (set bad (add bad (const i64 1)))))
        (if (call release s tc) (do (set rel (add rel (const i64 1)))) (do (set bad (add bad (const i64 1)))))
        (if (eq i (const i64 29))
          (do
            (let freed (call sch_free s))
            (if (not freed) (do (set bad (add bad (const i64 1)))) (do))
            (set s (call sch_new))
            (if (le s (const i64 0)) (do (set bad (add bad (const i64 1)))) (do)))
          (do))
        (set i (add i (const i64 1)))))
    (call println_i64 bad)
    (call println_i64 rel)
    (call println_i64 (cast wrap i64 (call active_count s)))
    (call println_i64 (cast wrap i64 (call ready_count s)))
    (call println_bool (call sch_free s))
    (return (const u32 0))))
'''

FUZZ_EXPECTED = ["0", "180", "0", "0", "true"]

BENCH_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl"
    (only (new sch_new) (free sch_free) add task_coro run_until_idle active_count release))
  (import "{ANLS}/coro.anl"
    (only (new c_new) (free c_free) (slot_get c_slot) (slot_set c_set) (set_done c_set_done)))
  (import "{ANLS}/time.anl" (only monotonic_ns))
  (import "{ANLS}/io.anl" (only println_i64 println_u64 println_bool))
  (fn step (params (s i64) (task i64)) (ret unit) (effects io alloc)
    (let c (call task_coro s task))
    (let n (add (call c_slot c (const u32 1)) (const i64 1)))
    (call c_set c (const u32 1) n)
    (if (ge n (call c_slot c (const u32 2)))
      (do (call c_set_done c (const bool true)))
      (do))
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (let lim (const i64 {{lim}}))
    (let c1 (call c_new (const i64 0) (const u32 4)))
    (let c2 (call c_new (const i64 0) (const u32 4)))
    (call c_set c1 (const u32 2) lim)
    (call c_set c2 (const u32 2) lim)
    (let t1 (call add s c1))
    (let t2 (call add s c2))
    (let t0 (call monotonic_ns))
    (let n (call run_until_idle s (fnref step)))
    (let t1m (call monotonic_ns))
    (call println_i64 n)
    (call println_u64 (sub t1m t0))
    (call println_i64 (cast wrap i64 (call active_count s)))
    (let r1 (call release s t1))
    (let r2 (call release s t2))
    (let okf (call sch_free s))
    (call println_bool (and (and r1 r2) okf))
    (return (const u32 0))))
'''

PROBE_SOURCE = f'''(anl 1 (module {{mod}})
  (import "{ANLS}/sched.anl" (only (new sch_new) (free sch_free)))
  (import "{ANLS}/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let s (call sch_new))
    (call println_bool (gt s (const i64 0)))
    (let freed (const bool false))
    (if (gt s (const i64 0))
      (do (set freed (call sch_free s)))
      (do))
    (call println_bool freed)
    (return (const u32 0))))
'''


def free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def provider_available(tmp, provider):
    src = tmp / f"probe_{provider or 'default'}.anl"
    src.write_text(PROBE_SOURCE.format(mod=f"probe_{provider or 'default'}"))
    exe = tmp / f"probe_{provider or 'default'}_bin"
    build_native(f"probe {provider}", src, exe)
    env = clean_env({"ANLANG_ASYNC_BACKEND": provider} if provider else {})
    for mode, cmd in (("interp", [str(ANLANG), "run", str(src)]),
                      ("native", [str(exe)])):
        r = run(cmd, env=env)
        if r.returncode != 0:
            fail(f"probe {provider}/{mode}: failed", r.stdout, r.stderr)
        lines = r.stdout.decode().splitlines()
        if lines and lines[-1] == "0":
            lines = lines[:-1]
        if len(lines) != 2:
            fail(f"probe {provider}/{mode}: malformed output", r.stdout, r.stderr)
        if lines[0] not in ("true", "false"):
            fail(f"probe {provider}/{mode}: malformed bool", r.stdout)
        if lines[0] == "true" and lines[1] != "true":
            fail(f"probe {provider}/{mode}: free failed after new", r.stdout)
        if lines[0] == "false" and lines[1] != "false":
            fail(f"probe {provider}/{mode}: bad free marker", r.stdout)
    # Use the native probe result as authoritative (same runtime/backend).
    r = run([str(exe)], env=env)
    return r.stdout.decode().splitlines()[0] == "true"


def echo_case(tmp, provider, mode, payloads):
    port = free_port()
    src = tmp / f"echo_{provider or 'epoll'}_{mode}.anl"
    src.write_text(ECHO_SOURCE.format(mod=f"echo_{provider or 'epoll'}_{mode}", port=port))
    exe = tmp / f"echo_{provider or 'epoll'}_{mode}_bin"
    build_native(f"echo {provider} {mode}", src, exe)

    stop = threading.Event()
    errors = []
    results = {}

    def client(payload):
        sock = None
        try:
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline and not stop.is_set():
                try:
                    sock = socket.create_connection(("127.0.0.1", port), timeout=0.25)
                    break
                except OSError:
                    time.sleep(0.01)
            if sock is None:
                if not stop.is_set():
                    errors.append(f"{payload!r}: connect failed")
                return
            sock.settimeout(5.0)
            sock.sendall(payload)
            data = b""
            while len(data) < len(payload):
                chunk = sock.recv(64)
                if not chunk:
                    break
                data += chunk
            results[payload] = data
        except OSError as exc:
            if not stop.is_set():
                errors.append(f"{payload!r}: {exc}")
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    threads = [threading.Thread(target=client, args=(p,), daemon=True) for p in payloads]
    for t in threads:
        t.start()
    env = clean_env({"ANLANG_ASYNC_BACKEND": provider} if provider else {})
    if mode == "interp":
        r = run([str(ANLANG), "run", str(src)], env=env, timeout=30)
        out = normalize(r.stdout, expected_bytes(ECHO_EXPECTED))
    else:
        env = asan_env()
        env.pop("ANLANG_ASYNC_BACKEND", None)
        env.pop("ANLANG_BACKENDS_FILE", None)
        if provider:
            env["ANLANG_ASYNC_BACKEND"] = provider
        r = run([str(exe)], env=env, timeout=30)
        check_sanitizer(f"echo {provider} {mode}", r.stderr)
        out = normalize(r.stdout, expected_bytes(ECHO_EXPECTED))
    for t in threads:
        t.join(timeout=6.0)
    stop.set()
    if r.returncode != 0 or out != expected_bytes(ECHO_EXPECTED):
        fail(f"echo {provider} {mode}: output mismatch",
             f"rc={r.returncode}", f"stdout={r.stdout!r}",
             f"stderr={r.stderr!r}")
    if errors:
        fail(f"echo {provider} {mode}: client errors", *errors)
    for payload in payloads:
        if results.get(payload) != payload:
            fail(f"echo {provider} {mode}: echo mismatch",
                 f"sent={payload!r}", f"got={results.get(payload)!r}")
    print(f"echo server ok ({provider or 'epoll'} {mode})")


def delayed_server(delay, errs, label):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def worker():
        conn = None
        try:
            srv.settimeout(60.0)
            conn, _ = srv.accept()
            conn.settimeout(2.0)
            data = b""
            while len(data) < 5:
                chunk = conn.recv(64)
                if not chunk:
                    break
                data += chunk
            time.sleep(delay / 1000.0)
            conn.sendall(data)
        except OSError as exc:
            errs.append(f"{label}: {exc}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            try:
                srv.close()
            except OSError:
                pass

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    return port, th


def multi_case(tmp, provider, mode):
    errs = []
    port_a, th_a = delayed_server(900, errs, "A")
    port_b, th_b = delayed_server(500, errs, "B")
    name = f"multi_{provider or 'epoll'}_{mode}"
    src = tmp / f"{name}.anl"
    src.write_text(MULTI_SOURCE.format(mod=name, port_a=port_a, port_b=port_b))
    exe = tmp / f"{name}_bin"
    build_native(name, src, exe)
    env_extra = {"ANLANG_ASYNC_BACKEND": provider} if provider else {}

    env = clean_env(env_extra)
    ri = run([str(ANLANG), "run", str(src)], env=env, timeout=30)
    expected = expected_bytes(MULTI_EXPECTED)
    if ri.returncode != 0 or normalize(ri.stdout, expected) != expected:
        fail(f"{name}: interpreter mismatch", ri.stdout, ri.stderr)
    th_a.join(timeout=2.0)
    th_b.join(timeout=2.0)
    if errs:
        fail(f"{name}: server errors", *errs)

    errs = []
    port_a, th_a = delayed_server(900, errs, "A2")
    port_b, th_b = delayed_server(500, errs, "B2")
    src.write_text(MULTI_SOURCE.format(mod=name + "_n", port_a=port_a, port_b=port_b))
    build_native(name + "_n", src, exe)
    env = asan_env()
    env.pop("ANLANG_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    env.update(env_extra)
    rn = run([str(exe)], env=env, timeout=30)
    check_sanitizer(name, rn.stderr)
    if rn.returncode != 0 or normalize(rn.stdout, expected) != expected:
        fail(f"{name}: native mismatch", rn.stdout, rn.stderr)
    th_a.join(timeout=2.0)
    th_b.join(timeout=2.0)
    if errs:
        fail(f"{name}: server errors", *errs)
    print(f"multi tasks ok ({provider or 'epoll'} {mode})")


def cancel_case(tmp, provider, mode):
    name = f"cancel_{provider or 'epoll'}"
    src = tmp / f"{name}.anl"
    exe = tmp / f"{name}_bin"
    expected = expected_bytes(CANCEL_EXPECTED)
    env_extra = {"ANLANG_ASYNC_BACKEND": provider} if provider else {}

    def one(run_mode):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]
        errs = []
        stop = threading.Event()

        def worker():
            conn = None
            try:
                srv.settimeout(0.2)
                while not stop.is_set():
                    try:
                        conn, _ = srv.accept()
                        break
                    except socket.timeout:
                        continue
                if conn is None:
                    return
                conn.settimeout(0.2)
                try:
                    conn.recv(16)
                except OSError:
                    pass
                time.sleep(0.4)
            except OSError as exc:
                if not stop.is_set():
                    errs.append(str(exc))
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
                try:
                    srv.close()
                except OSError:
                    pass

        src.write_text(CANCEL_SOURCE.format(mod=f"{name}_{run_mode}", port=port))
        build_native(name, src, exe)
        th = threading.Thread(target=worker, daemon=True)
        th.start()
        if run_mode == "interp":
            env = clean_env(env_extra)
            r = run([str(ANLANG), "run", str(src)], env=env)
            out = normalize(r.stdout, expected)
            check = None
        else:
            env = asan_env()
            env.pop("ANLANG_ASYNC_BACKEND", None)
            env.pop("ANLANG_BACKENDS_FILE", None)
            env.update(env_extra)
            r = run([str(exe)], env=env)
            out = normalize(r.stdout, expected)
            check = r.stderr
        stop.set()
        th.join(timeout=1.0)
        if r.returncode != 0 or out != expected:
            fail(f"{name} {run_mode}: mismatch",
                 f"rc={r.returncode}", f"stdout={r.stdout!r}",
                 f"stderr={r.stderr!r}", f"expected={expected!r}")
        if check is not None:
            check_sanitizer(f"{name} {run_mode}", check)
        if errs:
            fail(f"{name} {run_mode}: server errors", *errs)

    one("interp")
    one("native")
    print(f"cancel cleanup ok ({provider or 'epoll'})")


def bench_native(tmp, n):
    lim = n // 2
    name = f"bench_{n}"
    src = tmp / f"{name}.anl"
    src.write_text(BENCH_SOURCE.format(mod=name, lim=lim))
    exe = tmp / f"{name}_bin"
    build_native(name, src, exe)
    env = clean_env()
    r = run([str(exe)], env=env, timeout=30)
    if r.returncode != 0:
        fail(f"{name}: failed", r.stdout, r.stderr)
    lines = r.stdout.decode().splitlines()
    if len(lines) != 4:
        fail(f"{name}: malformed output", r.stdout)
    steps, elapsed, active, free_ok = lines
    if steps != str(n) or active != "0" or free_ok != "true":
        fail(f"{name}: bad result", r.stdout)
    try:
        elapsed_ns = int(elapsed)
    except ValueError:
        fail(f"{name}: bad elapsed", r.stdout)
    if elapsed_ns < 0 or elapsed_ns > 10_000_000_000:
        fail(f"{name}: elapsed out of bounds", r.stdout)
    return elapsed_ns


def bench_interp(tmp, n):
    lim = n // 2
    name = f"bench_i_{n}"
    src = tmp / f"{name}.anl"
    src.write_text(BENCH_SOURCE.format(mod=name, lim=lim))
    env = clean_env()
    r = run([str(ANLANG), "run", str(src)], env=env, timeout=30)
    if r.returncode != 0:
        fail(f"{name}: failed", r.stdout, r.stderr)
    lines = r.stdout.decode().splitlines()
    if lines and lines[-1] == "0":
        lines = lines[:-1]
    if len(lines) != 4:
        fail(f"{name}: malformed output", r.stdout)
    steps, elapsed, active, free_ok = lines
    if steps != str(n) or active != "0" or free_ok != "true":
        fail(f"{name}: bad result", r.stdout)
    return int(elapsed)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="anlcorosched-"))
    try:
        # Reject forbidden tokens in the pure-AnLang scheduler module.
        sched_text = (ANLS / "sched.anl").read_text()
        for forbidden in ("unsafe", "ptr."):
            if forbidden in sched_text:
                fail(f"sched.anl contains forbidden token {forbidden!r}")

        # Provider probes pass through std.async's provider selection without
        # silent fallback.
        if not provider_available(tmp, None):
            fail("default epoll async provider unavailable")
        if provider_available(tmp, "foo"):
            fail("unknown async provider unexpectedly succeeded")
        providers = [None]
        if sys.platform.startswith("linux"):
            if provider_available(tmp, "io_uring"):
                providers.append("io_uring")
                print("io_uring scheduler provider available")
            else:
                print("io_uring scheduler provider unavailable; skipped")
            for reserved in ("kqueue", "iocp"):
                if provider_available(tmp, reserved):
                    fail(f"reserved async provider {reserved} unexpectedly succeeded")

        for provider in providers:
            prov = provider or "epoll"
            core_src = CORE_SOURCE.format(mod=f"core_{prov}")
            run_pair(f"core_{prov}", core_src, CORE_EXPECTED, tmp, provider=provider)
            print(f"core scheduler ok ({prov})")

            # Rebuild cancel source with a fresh port for each mode inside
            # cancel_case; run_pair handles interpreter/native parity.
            cancel_case(tmp, provider, "pair")

            multi_case(tmp, provider, "interp")
            multi_case(tmp, provider, "native")

            for mode in ("interp", "native"):
                echo_case(tmp, provider, mode, [b"alpha", b"beta"])

        # Deterministic churn/fuzz (slot reuse + scheduler free/recreate).
        fuzz_src = FUZZ_SOURCE.format(mod="fuzz")
        run_pair("fuzz", fuzz_src, FUZZ_EXPECTED, tmp)
        print("scheduler churn/fuzz ok")

        # Microbench: interpreter switch parity with a small count (the
        # interpreter has a fixed per-process step budget), native 1k/10k.
        interp_ns = bench_interp(tmp, 100)
        print(f"switch bench interpreter N=100 elapsed={interp_ns}ns")
        for n in (1000, 10000):
            elapsed = bench_native(tmp, n)
            per = elapsed / n
            print(f"switch bench native N={n} elapsed={elapsed}ns ({per:.1f}ns/switch)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("coro sched smoke ok")


if __name__ == "__main__":
    main()
