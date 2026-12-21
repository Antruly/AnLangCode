#!/usr/bin/env python3
"""Verify all five std.anio* thin adapters on interpreter and native backends.

Covers:
  * std.anio loop/timer/ready events and the operation model
    (begin/finish/cancel, completion queue, deadline timeout);
  * std.anio_tcp loopback socket helpers;
  * std.anio_udp connected datagram send/recv;
  * std.anio_pipe non-blocking pipe write/read;
  * std.anio_op_tcp submit_connect/accept/send/recv and completion.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
STD_DIR = ROOT / "anlang" / "lib" / "std"
ADAPTERS = {
    "anio": STD_DIR / "anio.anl",
    "anio_tcp": STD_DIR / "anio_tcp.anl",
    "anio_udp": STD_DIR / "anio_udp.anl",
    "anio_pipe": STD_DIR / "anio_pipe.anl",
    "anio_op_tcp": STD_DIR / "anio_op_tcp.anl",
}


def fail(message, extra=b""):
    print(message, file=sys.stderr)
    if extra:
        sys.stderr.buffer.write(extra)
        if not extra.endswith(b"\n"):
            print(file=sys.stderr)
    sys.exit(1)


def check_clean(stage, proc):
    if proc.returncode != 0:
        fail(f"{stage} failed rc={proc.returncode}", proc.stdout + proc.stderr)
    combined = proc.stdout + proc.stderr
    text = combined.decode("utf-8", "replace")
    low = text.lower()
    if "warning" in low or "error" in low:
        fail(f"{stage} emitted diagnostics:\n{text}")


def make_source():
    anio = str(ADAPTERS["anio"])
    anio_tcp = str(ADAPTERS["anio_tcp"])
    anio_udp = str(ADAPTERS["anio_udp"])
    anio_pipe = str(ADAPTERS["anio_pipe"])
    anio_op_tcp = str(ADAPTERS["anio_op_tcp"])
    source = f'''(anl 1
  (module anio_revendor_smoke)
  (import "{anio}"
    (only loop_new loop_free loop_stop loop_stopped
          timer_start timer_stop timer_count poll
          ready_count ready_token ready_events add_fd remove_fd
          event_read event_write event_error event_timer
          op_begin op_finish op_cancel op_state op_token op_kind
          op_result op_error op_set_aux op_aux op_pending_count
          completion_count completion_op completion_token completion_kind
          completion_result completion_error clear_completions
          err_timeout))
  (import "{anio_tcp}"
    (only (socket_v4 tcp_socket_v4)
          (listen_v4 tcp_listen_v4)
          (local_port tcp_local_port)
          (accept tcp_accept)
          (connect_start tcp_connect_start)
          (send tcp_send)
          (recv tcp_recv)
          (shutdown_write tcp_shutdown_write)
          (close tcp_close)
          (last_errno tcp_last_errno)))
  (import "{anio_udp}"
    (only (socket_v4 udp_socket_v4)
          (bind_v4 udp_bind_v4)
          (local_port udp_local_port)
          (connect_peer udp_connect_peer)
          (send udp_send)
          (recv udp_recv)
          (last_errno udp_last_errno)
          (set_reuseaddr udp_set_reuseaddr)
          (close udp_close)
          (listen_new_v4 udp_listen_new_v4)))
  (import "{anio_pipe}"
    (only (set_nonblock pipe_set_nonblock)
          (create pipe_create)
          (read_fd pipe_read_fd)
          (write_fd pipe_write_fd)
          (read pipe_read)
          (write pipe_write)
          (close pipe_close)
          (close_pair pipe_close_pair)
          (last_errno pipe_last_errno)))
  (import "{anio_op_tcp}"
    (only (kind_connect op_tcp_kind_connect)
          (kind_accept op_tcp_kind_accept)
          (kind_recv op_tcp_kind_recv)
          (kind_send op_tcp_kind_send)
          (submit_connect op_tcp_submit_connect)
          (submit_accept op_tcp_submit_accept)
          (submit_recv op_tcp_submit_recv)
          (submit_send op_tcp_submit_send)
          (op_data op_tcp_op_data)))
  (import "{ROOT}/lib/std/time.anl" (only monotonic_ns))
  (import "{ROOT}/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u64
          assert_eq_u32 assert_eq_string))
  (import "{ROOT}/lib/std/string.anl" (only println_string))

  (fn wait_completions
    (params (loop i64) (target u64)) (ret unit) (effects io alloc abort)
    (let tries (const u64 0))
    (while (and (lt (call completion_count loop) target)
                (lt tries (const u64 400))) (do
      (let p (call poll loop (const i64 10)))
      (set tries (add tries (const u64 1)))))
    (assert_true (lt tries (const u64 400)))
    (assert_eq_u64 (call completion_count loop) target)
    (return (const unit)))

  (fn wait_ready
    (params (loop i64) (token u64) (timeout_ms i64))
    (ret unit) (effects io alloc abort)
    (let seen (const bool false))
    (let tries (const u64 0))
    (while (and (not seen) (lt tries (const u64 200))) (do
      (let n (call poll loop timeout_ms))
      (let rc (call ready_count loop))
      (let idx (const u64 0))
      (while (lt idx (cast wrap u64 rc)) (do
        (if (eq (call ready_token loop idx) token)
          (do (set seen (const bool true)))
          (do))
        (set idx (add idx (const u64 1)))))
      (set tries (add tries (const u64 1)))))
    (assert_true seen)
    (return (const unit)))

  (fn find_token
    (params (loop i64) (tok u64)) (ret u64) (effects io alloc abort)
    (let cc (call completion_count loop))
    (let i (const u64 0))
    (let found (const u64 18446744073709551615))
    (while (and (lt i cc) (eq found (const u64 18446744073709551615))) (do
      (if (eq (call completion_token loop i) tok)
        (do (set found i))
        (do))
      (set i (add i (const u64 1)))))
    (assert_true (ne found (const u64 18446744073709551615)))
    (return found))

  (fn case_loop_timer (params) (ret unit) (effects io alloc abort)
    (let loop (call loop_new))
    (assert_true (gt loop (const i64 0)))
    (let id (call timer_start loop (const u64 20) (const u64 0)))
    (assert_true (gt id (const i64 0)))
    (assert_eq_i64 (call timer_count loop) (const i64 1))
    (let t0 (call monotonic_ns))
    (let n (call poll loop (const i64 1000)))
    (let t1 (call monotonic_ns))
    (assert_true (ge (sub t1 t0) (const u64 10000000)))
    (assert_true (ge n (const i64 1)))
    (assert_true (ge (call ready_count loop) (const i64 1)))
    (assert_eq_u64 (call ready_token loop (const u64 0)) (cast wrap u64 id))
    (assert_eq_u32
      (band (call ready_events loop (const u64 0)) (call event_timer))
      (const u32 8))
    (assert_eq_i64 (call timer_count loop) (const i64 0))
    (assert_false (call timer_stop loop id))
    (assert_eq_u32 (call event_read) (const u32 1))
    (assert_eq_u32 (call event_write) (const u32 2))
    (assert_eq_u32 (call event_error) (const u32 4))
    (assert_eq_u32 (call event_timer) (const u32 8))
    (call loop_stop loop)
    (assert_true (call loop_stopped loop))
    (call loop_free loop)
    (return (const unit)))

  (fn case_op_model (params) (ret unit) (effects io alloc abort)
    (let loop (call loop_new))
    (assert_true (gt loop (const i64 0)))
    (assert_eq_i64 (call err_timeout) (const i64 110))
    (let tok (const u64 424242))
    (let id (call op_begin loop (const u32 7) tok (const i64 0)))
    (assert_true (gt id (const i64 0)))
    (assert_eq_u32 (call op_state loop id) (const u32 1))
    (assert_eq_u64 (call op_token loop id) tok)
    (assert_eq_u32 (call op_kind loop id) (const u32 7))
    (assert_eq_u64 (call op_pending_count loop) (const u64 1))
    (assert_true
      (call op_set_aux loop id (const u64 11) (const u64 22)
                          (const u64 33) (const u64 44)))
    (assert_eq_u64 (call op_aux loop id (const u64 2)) (const u64 33))
    (assert_true (call op_finish loop id (const i64 99) (const i64 5)))
    (assert_eq_u32 (call op_state loop id) (const u32 2))
    (assert_eq_i64 (call op_result loop id) (const i64 99))
    (assert_eq_i64 (call op_error loop id) (const i64 5))
    (assert_eq_u64 (call op_pending_count loop) (const u64 0))
    (assert_eq_u64 (call completion_count loop) (const u64 1))
    (assert_eq_i64 (call completion_op loop (const u64 0)) id)
    (assert_eq_u64 (call completion_token loop (const u64 0)) tok)
    (assert_eq_u32 (call completion_kind loop (const u64 0)) (const u32 7))
    (assert_eq_i64 (call completion_result loop (const u64 0)) (const i64 99))
    (assert_eq_i64 (call completion_error loop (const u64 0)) (const i64 5))
    (assert_eq_u64 (call clear_completions loop) (const u64 1))
    (assert_eq_u64 (call completion_count loop) (const u64 0))
    (assert_false (call op_finish loop id (const i64 1) (const i64 0)))
    (let cid (call op_begin loop (const u32 8) (const u64 5) (const i64 0)))
    (assert_true (gt cid (const i64 0)))
    (assert_true (call op_cancel loop cid))
    (assert_eq_u32 (call op_state loop cid) (const u32 3))
    (assert_eq_u64 (call completion_count loop) (const u64 0))
    (assert_false (call op_cancel loop cid))
    (let did (call op_begin loop (const u32 9) (const u64 77) (const i64 15)))
    (assert_true (gt did (const i64 0)))
    (call wait_completions loop (const u64 1))
    (assert_eq_i64 (call completion_op loop (const u64 0)) did)
    (assert_eq_i64 (call completion_error loop (const u64 0)) (call err_timeout))
    (assert_eq_u64 (call clear_completions loop) (const u64 1))
    (call loop_free loop)
    (return (const unit)))

  (fn case_pipe (params) (ret unit) (effects io alloc abort)
    (let pair (call pipe_create))
    (assert_true (gt pair (const i64 0)))
    (let rfd (call pipe_read_fd pair))
    (let wfd (call pipe_write_fd pair))
    (assert_true (gt rfd (const i64 0)))
    (assert_true (gt wfd (const i64 0)))
    (assert_true (call pipe_set_nonblock rfd))
    (assert_eq_i64 (call pipe_write wfd "pipe-ok") (const i64 7))
    (assert_eq_string (call pipe_read rfd (const u64 64)) "pipe-ok")
    (call pipe_close_pair pair)
    (return (const unit)))

  (fn case_udp (params) (ret unit) (effects io alloc abort)
    (let fd_a (call udp_listen_new_v4 "127.0.0.1" (const u32 0)))
    (let fd_b (call udp_listen_new_v4 "127.0.0.1" (const u32 0)))
    (assert_true (gt fd_a (const i64 0)))
    (assert_true (gt fd_b (const i64 0)))
    (let pa_i (call udp_local_port fd_a))
    (let pb_i (call udp_local_port fd_b))
    (assert_true (gt pa_i (const i64 0)))
    (assert_true (gt pb_i (const i64 0)))
    (assert_true
      (call udp_connect_peer fd_a "127.0.0.1" (cast wrap u32 pb_i)))
    (assert_true
      (call udp_connect_peer fd_b "127.0.0.1" (cast wrap u32 pa_i)))
    (let loop (call loop_new))
    (assert_true (gt loop (const i64 0)))
    (assert_true (call add_fd loop fd_b (call event_read) (const u64 901)))
    (assert_eq_i64 (call udp_send fd_a "udp-ping") (const i64 8))
    (call wait_ready loop (const u64 901) (const i64 50))
    (assert_eq_string (call udp_recv fd_b (const u64 64)) "udp-ping")
    (assert_true (call remove_fd loop fd_b))
    (call udp_close fd_a)
    (call udp_close fd_b)
    (call loop_free loop)
    (return (const unit)))

  (fn case_tcp_echo (params) (ret unit) (effects io alloc abort)
    (let listener (call tcp_listen_v4 "127.0.0.1" (const u32 0) (const u32 8)))
    (assert_true (gt listener (const i64 0)))
    (let port_i (call tcp_local_port listener))
    (assert_true (gt port_i (const i64 0)))
    (let client (call tcp_socket_v4))
    (assert_true (gt client (const i64 0)))
    (let loop (call loop_new))
    (assert_true (gt loop (const i64 0)))
    (assert_eq_u32 (call op_tcp_kind_connect) (const u32 4097))
    (assert_eq_u32 (call op_tcp_kind_accept) (const u32 4098))
    (assert_eq_u32 (call op_tcp_kind_recv) (const u32 4099))
    (assert_eq_u32 (call op_tcp_kind_send) (const u32 4100))
    (let op_acc (call op_tcp_submit_accept loop listener
                                        (const u64 1001) (const i64 5000)))
    (let op_conn (call op_tcp_submit_connect loop client "127.0.0.1"
                                             (cast wrap u32 port_i)
                                             (const u64 1002) (const i64 5000)))
    (assert_true (gt op_acc (const i64 0)))
    (assert_true (gt op_conn (const i64 0)))
    (assert_eq_u64 (call op_token loop op_conn) (const u64 1002))
    (assert_eq_u32 (call op_kind loop op_conn) (call op_tcp_kind_connect))
    (call wait_completions loop (const u64 2))
    (let ic (call find_token loop (const u64 1002)))
    (assert_eq_i64 (call completion_op loop ic) op_conn)
    (assert_eq_i64 (call completion_result loop ic) (const i64 0))
    (assert_eq_i64 (call completion_error loop ic) (const i64 0))
    (let ia (call find_token loop (const u64 1001)))
    (assert_eq_i64 (call completion_op loop ia) op_acc)
    (assert_eq_i64 (call completion_error loop ia) (const i64 0))
    (let server (call completion_result loop ia))
    (assert_true (gt server (const i64 0)))
    (assert_eq_u64 (call clear_completions loop) (const u64 2))
    (let op_s (call op_tcp_submit_send loop client "hello-op"
                                       (const u64 2001) (const i64 5000)))
    (let op_r (call op_tcp_submit_recv loop server (const u64 64)
                                       (const u64 2002) (const i64 5000)))
    (assert_true (gt op_s (const i64 0)))
    (assert_true (gt op_r (const i64 0)))
    (call wait_completions loop (const u64 2))
    (let is1 (call find_token loop (const u64 2001)))
    (let ir1 (call find_token loop (const u64 2002)))
    (assert_eq_i64 (call completion_result loop is1) (const i64 8))
    (assert_eq_i64 (call completion_error loop is1) (const i64 0))
    (assert_eq_i64 (call completion_result loop ir1) (const i64 8))
    (assert_eq_i64 (call completion_error loop ir1) (const i64 0))
    (assert_eq_string (call op_tcp_op_data loop op_r) "hello-op")
    (assert_eq_u64 (call clear_completions loop) (const u64 2))
    (assert_eq_i64 (call tcp_send server "ok-tcp") (const i64 6))
    (assert_true (call add_fd loop client (call event_read) (const u64 3001)))
    (call wait_ready loop (const u64 3001) (const i64 50))
    (assert_eq_string (call tcp_recv client (const u64 64)) "ok-tcp")
    (assert_true (call remove_fd loop client))
    (assert_true (call tcp_shutdown_write client))
    (call tcp_close server)
    (call tcp_close client)
    (call tcp_close listener)
    (call loop_free loop)
    (return (const unit)))

  (fn main (params) (ret u32) (effects io alloc abort)
    (call case_loop_timer)
    (call case_op_model)
    (call case_pipe)
    (call case_udp)
    (call case_tcp_echo)
    (call println_string "anio revendor smoke ok")
    (return (const u32 0))))
'''
    return source.replace('(assert_', '(call assert_')


def main():
    if not ANLANG.exists():
        fail(f"anlangc missing at {ANLANG}; run make first")
    for name, path in ADAPTERS.items():
        if not path.exists():
            fail(f"std.anio adapter missing: {name} at {path}")

    env = os.environ.copy()
    old_inc = env.get("ANLANG_INCLUDE_PATH", "")
    env["ANLANG_INCLUDE_PATH"] = (
        f"{ROOT}/lib:{old_inc}" if old_inc else str(ROOT / "lib")
    )

    with tempfile.TemporaryDirectory(prefix="anio-revendor-") as td:
        src = Path(td) / "anio_revendor_smoke.anl"
        src.write_text(make_source(), encoding="utf-8")

        check = subprocess.run(
            [str(ANLANG), "check", str(src)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("check", check)

        interp = subprocess.run(
            [str(ANLANG), "run", str(src)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("interpreter", interp)
        if b"anio revendor smoke ok" not in interp.stdout:
            fail("interpreter output missing marker", interp.stdout + interp.stderr)

        exe = Path(td) / "anio_revendor_smoke"
        build = subprocess.run(
            [str(ANLANG), "build", str(src), "-o", str(exe)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("native build", build)
        if not exe.exists():
            fail("native build did not produce executable")

        native = subprocess.run(
            [str(exe)],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        check_clean("native run", native)
        if b"anio revendor smoke ok" not in native.stdout:
            fail("native output missing marker", native.stdout + native.stderr)

    print("anio revendor smoke ok (interpreter + native)")


if __name__ == "__main__":
    main()
