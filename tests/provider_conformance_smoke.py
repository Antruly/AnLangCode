#!/usr/bin/env python3
"""Provider conformance gate: async providers (epoll / io_uring / blocking
fallback), handle lifecycle, level-triggered readiness, EAGAIN/short IO/partial
writes, timeouts, multiple loops, cancellation/timeout scheduling,
close/duplicate/stale-handle edges across epoll/io_uring/anio, cross-thread wakeup
and provider selection.

Runs deterministic interpreter + native pairs with ASan/LSan preloaded where
applicable. Prints `provider conformance smoke ok` on success.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provider_testlib as T  # noqa: E402


LIFECYCLE_SOURCE = '''
(anl 1 (module provconf_lifecycle)
  (import "ROOT/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events
          timer_new timer_read timer_close read_event write_event
          (close async_close)))
  (import "ROOT/lib/std/net.anl" (only tcp_listen (close net_close)))
  (import "ROOT/lib/std/os.anl" (only errno))
  (import "ROOT/lib/std/errno.anl" (only ebadf einval eexist))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u32))
  (import "ROOT/lib/std/string.anl" (only println_string))

  (fn bad_loop
    (params (h i64))
    (ret unit)
    (effects io alloc abort)
    (call assert_false (call add h (const i64 12345) (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call remove h (const i64 12345)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call wait h (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call ready_handle h (const i64 0)) (const i64 0))
    (call assert_eq_u32 (call ready_events h (const i64 0)) (const u32 0))
    (call async_close h)
    (return (const unit)))

  (fn bad_net
    (params (lp i64) (h i64))
    (ret unit)
    (effects io alloc abort)
    (call assert_false (call add lp h (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call remove lp h))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call net_close h)
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call bad_loop (const i64 0))
    (call bad_loop (const i64 -1))
    (call bad_loop (const i64 1))
    (call bad_loop (const i64 12345))
    (call bad_loop (const i64 9223372036854775807))
    (call bad_loop (const i64 -9223372036854775808))

    (let lp (call new))
    (call assert_true (gt lp (const i64 0)))
    (call bad_net lp (const i64 0))
    (call bad_net lp (const i64 -1))
    (call bad_net lp (const i64 1))
    (call bad_net lp (const i64 12345))
    (call bad_net lp (const i64 9223372036854775807))

    (let l (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call assert_true (gt l (const i64 0)))
    (call assert_false (call add lp l (const u32 0)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call add lp l (const u32 4)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call add lp l (const u32 7)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_true (call add lp l (const u32 3)))
    (call assert_true (call remove lp l))
    (call assert_true (call add lp l (call read_event)))
    (call assert_false (call add lp l (call write_event)))
    (call assert_eq_i64 (call errno) (call eexist))
    (call assert_false (call add lp l (const u32 3)))
    (call assert_eq_i64 (call errno) (call eexist))
    (call assert_true (call remove lp l))
    (call net_close l)
    (call assert_false (call add lp l (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call remove lp l))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call net_close l)

    (let tm (call timer_new (const i64 5) (const i64 0)))
    (call assert_true (gt tm (const i64 0)))
    (call assert_eq_i64 (call timer_read tm) (const i64 0))
    (call assert_true (call add lp tm (call read_event)))
    (call assert_false (call add lp tm (call write_event)))
    (call assert_eq_i64 (call errno) (call eexist))
    (call assert_eq_i64 (call wait lp (const i64 100)) (const i64 1))
    (call assert_eq_i64 (call ready_handle lp (const i64 0)) tm)
    (call assert_eq_u32 (band (call ready_events lp (const i64 0)) (call write_event)) (const u32 0))
    (call timer_close tm)
    (call assert_eq_i64 (call timer_read tm) (const i64 -1))
    (call assert_false (call remove lp tm))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call wait lp (const i64 20)) (const i64 0))
    (call timer_close tm)
    (call assert_eq_i64 (call timer_read (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call timer_read (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call timer_read (const i64 12345)) (const i64 -1))
    (call timer_close (const i64 0))
    (call timer_close (const i64 12345))

    (call async_close lp)
    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call add lp (const i64 12345) (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call remove lp (const i64 12345)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call async_close lp)
    (call async_close lp)
    (call assert_eq_i64 (call ready_handle lp (const i64 0)) (const i64 0))

    (let lp2 (call new))
    (call assert_true (gt lp2 (const i64 0)))
    (call assert_true (ne lp2 lp))
    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call add lp (const i64 12345) (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call wait lp2 (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call ready_handle lp2 (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call ready_handle lp2 (const i64 -1)) (const i64 0))
    (call assert_eq_i64 (call ready_handle lp2 (const i64 100)) (const i64 0))
    (call assert_eq_u32 (call ready_events lp2 (const i64 0)) (const u32 0))
    (call assert_eq_u32 (call ready_events lp2 (const i64 -1)) (const u32 0))
    (call assert_eq_u32 (call ready_events lp2 (const i64 100)) (const u32 0))
    (call async_close lp2)
    (call assert_eq_i64 (call wait lp2 (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))

    (call println_string "lifecycle ok")
    (return (const u32 0))))
'''


LIFECYCLE_EDGE_SOURCE = '''
(anl 1 (module provconf_contract)
  (import "ROOT/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events
          timer_new timer_read timer_close read_event write_event
          (close async_close)))
  (import "ROOT/lib/std/net.anl" (only tcp_listen (close net_close)))
  (import "ROOT/lib/std/os.anl" (only errno))
  (import "ROOT/lib/std/errno.anl" (only ebadf eexist enoent))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u32))
  (import "ROOT/lib/std/string.anl" (only println_string))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let lp (call new))
    (call assert_true (gt lp (const i64 0)))

    ;; Removing a live but unregistered handle reports ENOENT; repeating the
    ;; remove keeps that failure without disturbing the handle.
    (let l (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call assert_true (gt l (const i64 0)))
    (call assert_false (call remove lp l))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_true (call add lp l (call read_event)))
    (call assert_true (call remove lp l))
    (call assert_false (call remove lp l))
    (call assert_eq_i64 (call errno) (call enoent))

    ;; Duplicate add (EEXIST) keeps the original mask; closing a registered
    ;; net handle drops it from the loop and leaves later operations EBADF.
    (call assert_true (call add lp l (call read_event)))
    (call assert_false (call add lp l (call write_event)))
    (call assert_eq_i64 (call errno) (call eexist))
    (call net_close l)
    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 0))
    (call assert_false (call remove lp l))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call net_close l)

    ;; Closed registered timer: dropped on the next wait; a fresh timer
    ;; reuses resources without spurious EEXIST and negative delays clamp.
    (let stale (call timer_new (const i64 5000) (const i64 0)))
    (call assert_true (gt stale (const i64 0)))
    (call assert_true (call add lp stale (call read_event)))
    (call timer_close stale)
    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 0))
    (call assert_false (call remove lp stale))
    (call assert_eq_i64 (call errno) (call ebadf))
    (let fresh (call timer_new (const i64 -5) (const i64 -7)))
    (call assert_true (gt fresh (const i64 0)))
    (call assert_true (call add lp fresh (call read_event)))
    (call assert_false (call add lp fresh (call write_event)))
    (call assert_eq_i64 (call errno) (call eexist))
    (call assert_eq_i64 (call wait lp (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle lp (const i64 0)) fresh)
    ;; The failed duplicate add left the original read-only mask intact.
    (call assert_eq_u32 (call ready_events lp (const i64 0)) (call read_event))
    (call assert_true (gt (call timer_read fresh) (const i64 0)))
    (call assert_true (call remove lp fresh))
    (call timer_close fresh)
    (call timer_close fresh)
    (call assert_eq_i64 (call timer_read fresh) (const i64 -1))

    ;; Closing a loop with a registered handle invalidates only that loop;
    ;; a new loop accepts the still-live handle.
    (let hold (call timer_new (const i64 5000) (const i64 0)))
    (call assert_true (gt hold (const i64 0)))
    (call assert_true (call add lp hold (call read_event)))
    (call async_close lp)
    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call add lp hold (call read_event)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (let lp2 (call new))
    (call assert_true (gt lp2 (const i64 0)))
    (call assert_true (call add lp2 hold (call read_event)))
    (call assert_true (call remove lp2 hold))
    (call timer_close hold)
    (call async_close lp2)
    (call println_string "contract ok")
    (return (const u32 0))))
'''


CANCEL_TIMEOUT_SOURCE = '''
(anl 1 (module provconf_cancel_timeout)
  (import "ROOT/lib/std/sched.anl"
    (only (new sch_new) (free sch_free) add task_state task_coro task_result
          task_timed_out wait_timer cancel complete release run_once run_until_idle
          (state_waiting_timer s_wait_timer) (state_done s_done)
          (state_cancelled s_cancelled) err_timeout))
  (import "ROOT/lib/std/coro.anl"
    (only (new c_new) (state c_state) (set_state c_set_state)
          (slot_get c_slot_get) (slot_set c_slot_set)))
  (import "ROOT/lib/std/time.anl" (only monotonic_ms))
  (import "ROOT/lib/std/io.anl" (only println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u32))

  (fn step
    (params (s i64) (task i64))
    (ret unit)
    (effects io alloc)
    (let c0 (call task_coro s task))
    (if (eq c0 (const i64 0)) (do (return (const unit))) (do))
    (let mode0 (call c_slot_get c0 (const u32 0)))
    (if (eq mode0 (const i64 4))
      (do
        (let tst (call c_state c0))
        (if (eq tst (const i64 0))
          (do
            (call c_set_state c0 (const i64 1))
            (let tdelay (call c_slot_get c0 (const u32 1)))
            (let twok (call wait_timer s task (cast wrap u64 tdelay)))
            (call c_slot_set c0 (const u32 5)
              (select twok (const i64 1) (const i64 0))))
          (do
            (let tto (call task_timed_out s task))
            (let tres (select tto (call err_timeout) (const i64 0)))
            (let tcok (call complete s task tres))
            (drop tcok))))
      (do))
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let s (call sch_new))
    (call assert_true (gt s (const i64 0)))

    ;; Cancel a task waiting on a timer; repeated cancel/release fail.
    (let c1 (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set c1 (const u32 0) (const i64 4))
    (call c_slot_set c1 (const u32 1) (const i64 5000))
    (let t1 (call add s c1))
    (call assert_true (gt t1 (const i64 0)))
    (call assert_eq_i64 (call run_until_idle s (fnref step)) (const i64 1))
    (call assert_eq_u32 (call task_state s t1) (call s_wait_timer))
    (call assert_true (call cancel s t1))
    (call assert_false (call cancel s t1))
    (call assert_eq_u32 (call task_state s t1) (call s_cancelled))
    (call assert_true (call release s t1))
    (call assert_false (call release s t1))

    ;; Deadline expiry completes the task with the stable timeout code 110.
    (let c2 (call c_new (const i64 0) (const u32 6)))
    (call c_slot_set c2 (const u32 0) (const i64 4))
    ;; Use a 2s timer and a 5s poll budget: the elapsed lower bound below
    ;; measures from just before run_once, so a short (15ms) deadline can
    ;; already expire while the slow interpreter runs the intermediate
    ;; assertions on a loaded runner, making run_once return in <5ms.
    (call c_slot_set c2 (const u32 1) (const i64 2000))
    (let t2 (call add s c2))
    (call assert_true (gt t2 (const i64 0)))
    (call assert_eq_i64 (call run_until_idle s (fnref step)) (const i64 1))
    (call assert_eq_u32 (call task_state s t2) (call s_wait_timer))
    (let m0 (call monotonic_ms))
    (call assert_eq_i64 (call run_once s (const i64 5000) (fnref step))
      (const i64 1))
    (let m1 (call monotonic_ms))
    (call assert_true (ge (sub m1 m0) (const u64 5)))
    (call assert_true (lt (sub m1 m0) (const u64 30000)))
    (call assert_eq_u32 (call task_state s t2) (call s_done))
    (call assert_eq_i64 (call task_result s t2) (call err_timeout))
    (call assert_true (call release s t2))

    ;; After free the scheduler handle is stale: repeated free and cancel fail.
    (call assert_true (call sch_free s))
    (call assert_false (call sch_free s))
    (call assert_false (call cancel s t2))
    (call assert_eq_u32 (call task_state s t2) (const u32 0))
    (call println_string "cancel timeout ok")
    (return (const u32 0))))
'''


READINESS_SOURCE = '''
(anl 1 (module provconf_readiness)
  (import "ROOT/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept send recv_or local_port
          (close net_close)))
  (import "ROOT/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events
          timer_new timer_read timer_close read_event (close async_close)))
  (import "ROOT/lib/std/time.anl" (only monotonic_ms))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u32 assert_eq_string))
  (import "ROOT/lib/std/string.anl" (only println_string))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 8)))
    (call assert_true (gt ls (const i64 0)))
    (let port (call local_port ls))
    (call assert_true (gt port (const i64 0)))
    (let pu (cast wrap u32 port))
    (let cl1 (call tcp_connect "127.0.0.1" pu (const i64 1000)))
    (let sv1 (call tcp_accept ls (const i64 1000)))
    (let cl2 (call tcp_connect "127.0.0.1" pu (const i64 1000)))
    (let sv2 (call tcp_accept ls (const i64 1000)))
    (call assert_true (and (gt cl1 (const i64 0))
                      (and (gt sv1 (const i64 0))
                           (and (gt cl2 (const i64 0)) (gt sv2 (const i64 0))))))

    (let la (call new))
    (let lb (call new))
    (call assert_true (and (gt la (const i64 0))
                      (and (gt lb (const i64 0)) (ne la lb))))
    (call assert_true (call add la cl1 (call read_event)))
    (call assert_true (call add lb cl2 (call read_event)))
    (call assert_eq_i64 (call wait la (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call wait lb (const i64 0)) (const i64 0))

    (call assert_eq_i64 (call send sv1 "hello" (const i64 1000)) (const i64 5))
    (call assert_eq_i64 (call send sv2 "world" (const i64 1000)) (const i64 5))
    (call assert_eq_i64 (call wait la (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) cl1)
    (call assert_eq_u32 (band (call ready_events la (const i64 0)) (call read_event))
                   (call read_event))
    ;; Level-triggered: unread data keeps reporting ready across waits.
    (call assert_eq_i64 (call wait la (const i64 0)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) cl1)
    (call assert_eq_string (call recv_or cl1 (const u64 2) (const i64 100) "fb") "he")
    (call assert_eq_i64 (call wait la (const i64 0)) (const i64 1))
    (call assert_eq_string (call recv_or cl1 (const u64 64) (const i64 100) "fb") "llo")
    (call assert_eq_i64 (call wait la (const i64 20)) (const i64 0))

    ;; Second loop is independent and still sees its own connection.
    (call assert_eq_i64 (call wait lb (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle lb (const i64 0)) cl2)
    (call assert_eq_u32 (band (call ready_events lb (const i64 0)) (call read_event))
                   (call read_event))
    (call assert_eq_i64 (call wait lb (const i64 0)) (const i64 1))
    (call assert_eq_string (call recv_or cl2 (const u64 64) (const i64 100) "fb") "world")
    (call assert_eq_i64 (call wait lb (const i64 0)) (const i64 0))

    ;; Timeout: 0 on expiry, bounded elapsed time (generous upper bound).
    (let t0 (call monotonic_ms))
    (call assert_eq_i64 (call wait la (const i64 30)) (const i64 0))
    (let t1 (call monotonic_ms))
    (call assert_true (ge (sub t1 t0) (const u64 5)))
    (call assert_true (lt (sub t1 t0) (const u64 30000)))

    ;; One-shot timer readiness and level-triggered re-report until drained.
    (let tm (call timer_new (const i64 10) (const i64 0)))
    (call assert_true (gt tm (const i64 0)))
    (call assert_true (call add la tm (call read_event)))
    (call assert_eq_i64 (call wait la (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) tm)
    (call assert_eq_i64 (call wait la (const i64 0)) (const i64 1))
    (call assert_true (gt (call timer_read tm) (const i64 0)))
    (call assert_eq_i64 (call wait la (const i64 20)) (const i64 0))
    (call assert_true (call remove la tm))
    (call timer_close tm)

    ;; Repeating timer fires again after drain.
    (let rtm (call timer_new (const i64 10) (const i64 10)))
    (call assert_true (gt rtm (const i64 0)))
    (call assert_true (call add la rtm (call read_event)))
    (call assert_eq_i64 (call wait la (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) rtm)
    (call assert_true (gt (call timer_read rtm) (const i64 0)))
    (call assert_eq_i64 (call wait la (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) rtm)
    (call assert_true (gt (call timer_read rtm) (const i64 0)))
    (call assert_true (call remove la rtm))
    (call timer_close rtm)

    ;; Negative timeout blocks until the timer fires.
    (let wt (call timer_new (const i64 15) (const i64 0)))
    (call assert_true (gt wt (const i64 0)))
    (call assert_true (call add la wt (call read_event)))
    (call assert_eq_i64 (call wait la (const i64 -1)) (const i64 1))
    (call assert_eq_i64 (call ready_handle la (const i64 0)) wt)
    (call assert_true (gt (call timer_read wt) (const i64 0)))
    (call assert_true (call remove la wt))
    (call timer_close wt)

    (call assert_true (call remove la cl1))
    (call assert_eq_i64 (call wait la (const i64 20)) (const i64 0))
    (call async_close la)

    ;; Closing loop A does not disturb loop B.
    (call assert_eq_i64 (call send sv2 "again" (const i64 1000)) (const i64 5))
    (call assert_eq_i64 (call wait lb (const i64 1000)) (const i64 1))
    (call assert_eq_i64 (call ready_handle lb (const i64 0)) cl2)
    (call assert_eq_string (call recv_or cl2 (const u64 64) (const i64 100) "fb") "again")
    (call assert_eq_i64 (call wait lb (const i64 0)) (const i64 0))
    (call assert_true (call remove lb cl2))
    (call async_close lb)

    (call net_close cl1)
    (call net_close sv1)
    (call net_close cl2)
    (call net_close sv2)
    (call net_close ls)
    (call println_string "readiness ok")
    (return (const u32 0))))
'''


EAGAIN_SOURCE = '''
(anl 1 (module provconf_eagain)
  (import "ROOT/lib/std/os.anl"
    (only pipe pipe_write fd_set_nonblock read write read_into write_from
          recv recv_into send send_from file_open_read errno pipe_write
          epoll_create epoll_add epoll_wait read_event write_event
          fd_close socket_stream bind_v4 listen accept connect_v4 local_port
          socket_error af_inet))
  (import "ROOT/lib/std/errno.anl"
    (only eagain einprogress enoent))
  (import "ROOT/lib/std/string.anl" (only println_string repeat))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u64 assert_eq_string))

  (fn wait_fd
    (params (fd i64) (events u32) (timeout_ms i64))
    (ret bool)
    (effects io alloc abort)
    (let ep (call epoll_create))
    (call assert_true (gt ep (const i64 0)))
    (call assert_true (call epoll_add ep fd events (const u64 1)))
    (let n (call epoll_wait ep timeout_ms))
    (call assert_true (call fd_close ep))
    (return (gt n (const i64 0))))

  (fn partial_pipe_writes
    (params (chunk string))
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (and (gt rfd (const i64 0)) (gt wfd (const i64 0))))
    (call assert_true (call fd_set_nonblock wfd))
    (let full (const bool false))
    (let last (const i64 0))
    (let tries (const u32 0))
    (while (and (not full) (lt tries (const u32 32)))
      (do
        (set last (call write wfd chunk))
        (if (lt last (const i64 65536))
          (do (set full (const bool true)))
          (do))
        (set tries (add tries (const u32 1)))))
    (call assert_true full)
    (call assert_true (lt last (const i64 65536)))
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (call println_string "partial write ok")
    (return (const unit)))

  (fn partial_write_from
    (params (chunk string))
    (ret unit)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (and (gt rfd (const i64 0)) (gt wfd (const i64 0))))
    (call assert_true (call fd_set_nonblock wfd))
    (let h (bytes.new (const u64 65536)))
    (call assert_true (bytes.append_str h chunk))
    (call assert_eq_u64 (bytes.len h) (const u64 65536))
    (let full (const bool false))
    (let last (const i64 0))
    (let tries (const u32 0))
    (while (and (not full) (lt tries (const u32 32)))
      (do
        (set last (call write_from wfd h (const u64 0) (const u64 65536)))
        (if (lt last (const i64 65536))
          (do (set full (const bool true)))
          (do))
        (set tries (add tries (const u32 1)))))
    (call assert_true full)
    (call assert_true (lt last (const i64 65536)))
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_eq_u64 (bytes.len h) (const u64 65536))
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
    (bytes.free h)
    (call println_string "partial write_from ok")
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (and (gt rfd (const i64 0)) (gt wfd (const i64 0))))
    (call assert_true (call fd_set_nonblock rfd))
    (call assert_true (call fd_set_nonblock wfd))

    ;; Empty nonblocking read -> EAGAIN; short reads consume exact requested bytes.
    (call assert_eq_string (call read rfd (const u64 64)) "")
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_eq_i64 (call write wfd "abcdef") (const i64 6))
    (call assert_eq_string (call read rfd (const u64 2)) "ab")
    (call assert_eq_string (call read rfd (const u64 10)) "cdef")
    (call assert_eq_string (call read rfd (const u64 10)) "")
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_eq_string (call read rfd (const u64 0)) "")

    ;; Zero-copy read_into keeps logical length and clamps to available bytes.
    (let h (bytes.new (const u64 8)))
    (call assert_true (bytes.append_str h "XXXXXXXX"))
    (call assert_eq_i64 (call write wfd "ABCD") (const i64 4))
    (call assert_eq_i64 (call read_into rfd h (const u64 2) (const u64 4)) (const i64 4))
    (call assert_eq_u64 (bytes.len h) (const u64 8))
    (call assert_eq_string (bytes.slice_to_string h (const u64 0) (const u64 8)) "XXABCDXX")
    (call assert_eq_i64 (call write wfd "xy") (const i64 2))
    (call assert_eq_i64 (call read_into rfd h (const u64 4) (const u64 4)) (const i64 2))
    (call assert_eq_string (bytes.slice_to_string h (const u64 0) (const u64 8)) "XXABxyXX")

    ;; len == 0 performs no syscall and leaves errno untouched.
    (let miss (call file_open_read "/nonexistent-anlang-provider-conformance"))
    (call assert_eq_i64 miss (const i64 -1))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_i64 (call read_into rfd h (const u64 0) (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_i64 (call write_from wfd h (const u64 0) (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call errno) (call enoent))
    (bytes.free h)
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))

    ;; Partial write and EAGAIN on a nonblocking pipe (std.os.write / write_from).
    (let chunk (call repeat "a" (const u64 65536)))
    (call partial_pipe_writes chunk)
    (call partial_write_from chunk)

    ;; Nonblocking socket: EAGAIN accept/recv, short recv, zero-copy socket IO.
    (let listener (call socket_stream (call af_inet)))
    (call assert_true (gt listener (const i64 0)))
    (call assert_true (call bind_v4 listener "127.0.0.1" (const u32 0)))
    (let port (call local_port listener))
    (call assert_true (gt port (const i64 0)))
    (let pu (cast wrap u32 port))
    ;; backlog is clamped to 4096 instead of overflowing.
    (call assert_true (call listen listener (const u32 4294967295)))
    (let nofd (call accept listener))
    (call assert_eq_i64 nofd (const i64 -1))
    (call assert_eq_i64 (call errno) (call eagain))

    (let client (call socket_stream (call af_inet)))
    (call assert_true (gt client (const i64 0)))
    (let cr (call connect_v4 client "127.0.0.1" pu))
    (let ce (call errno))
    (call assert_true (or (eq cr (const i64 0))
                     (and (eq cr (const i64 -1)) (eq ce (call einprogress)))))
    (call assert_true (call wait_fd client (call write_event) (const i64 2000)))
    (call assert_eq_i64 (call socket_error client) (const i64 0))
    (call assert_true (call wait_fd listener (call read_event) (const i64 2000)))
    (let server (call accept listener))
    (call assert_true (gt server (const i64 0)))

    (call assert_eq_i64 (call send client "hello world") (const i64 11))
    (call assert_true (call wait_fd server (call read_event) (const i64 2000)))
    (call assert_eq_string (call recv server (const u64 5)) "hello")
    (call assert_eq_string (call recv server (const u64 64)) " world")
    (call assert_eq_string (call recv server (const u64 64)) "")
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_eq_string (call recv server (const u64 0)) "")

    (let h2 (bytes.new (const u64 8)))
    (call assert_true (bytes.append_str h2 "--------"))
    (call assert_eq_i64 (call send client "WXYZ") (const i64 4))
    (call assert_true (call wait_fd server (call read_event) (const i64 2000)))
    (call assert_eq_i64 (call recv_into server h2 (const u64 1) (const u64 4)) (const i64 4))
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 0) (const u64 8)) "-WXYZ---")

    (let h3 (bytes.new (const u64 4)))
    (call assert_true (bytes.append_str h3 "ABCD"))
    (call assert_eq_i64 (call send_from client h3 (const u64 0) (const u64 4)) (const i64 4))
    (call assert_true (call wait_fd server (call read_event) (const i64 2000)))
    (call assert_eq_string (call recv server (const u64 64)) "ABCD")
    (call assert_eq_i64 (call send client "") (const i64 0))

    ;; Peer EOF: recv reports empty string and readiness stays readable.
    (call assert_true (call fd_close client))
    (call assert_true (call wait_fd server (call read_event) (const i64 2000)))
    (call assert_eq_string (call recv server (const u64 64)) "")

    (bytes.free h2)
    (bytes.free h3)
    (call assert_true (call fd_close server))
    (call assert_true (call fd_close listener))
    (call println_string "eagain io ok")
    (return (const u32 0))))
'''


BLOCKING_NET_SOURCE = '''
(anl 1 (module provconf_blocking)
  (import "ROOT/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept send recv_or wait_read wait_write
          local_port (close net_close)))
  (import "ROOT/lib/std/time.anl" (only monotonic_ms))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_string))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call assert_true (gt ls (const i64 0)))
    (let port (call local_port ls))
    (call assert_true (gt port (const i64 0)))
    (let pu (cast wrap u32 port))
    (let cl (call tcp_connect "127.0.0.1" pu (const i64 1000)))
    (let sv (call tcp_accept ls (const i64 1000)))
    (call assert_true (and (gt cl (const i64 0)) (gt sv (const i64 0))))
    (call assert_true (call wait_write cl (const i64 1000)))

    (let t0 (call monotonic_ms))
    (call assert_true (not (call wait_read cl (const i64 30))))
    (let t1 (call monotonic_ms))
    (call assert_true (ge (sub t1 t0) (const u64 5)))
    (call assert_true (lt (sub t1 t0) (const u64 30000)))
    (call assert_eq_string (call recv_or cl (const u64 64) (const i64 30) "timeout") "timeout")

    (call assert_eq_i64 (call send sv "pong" (const i64 1000)) (const i64 4))
    (call assert_true (call wait_read cl (const i64 1000)))
    (call assert_eq_string (call recv_or cl (const u64 64) (const i64 100) "fb") "pong")
    (call assert_eq_i64 (call send cl "bye" (const i64 1000)) (const i64 3))
    (call assert_true (call wait_read sv (const i64 1000)))
    (call assert_eq_string (call recv_or sv (const u64 64) (const i64 100) "fb") "bye")
    (let none (call tcp_accept ls (const i64 20)))
    (call assert_eq_i64 none (const i64 0))

    (call net_close cl)
    (call assert_true (call wait_read sv (const i64 1000)))
    (call assert_eq_string (call recv_or sv (const u64 64) (const i64 100) "fb") "")
    (call net_close sv)
    (call net_close ls)
    (call println_string "blocking net ok")
    (return (const u32 0))))
'''


CROSS_THREAD_SOURCE = '''
(anl 1 (module provconf_thread)
  (import "ROOT/lib/std/anio.anl"
    (only loop_new loop_free loop_stop loop_stopped poll ready_count
          timer_start))
  (import "ROOT/lib/std/thread.anl" (only spawn_io_alloc join))
  (import "ROOT/lib/std/time.anl" (only monotonic_ms sleep_ms))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_u64))
  (import "ROOT/lib/std/string.anl" (only println_string))

  (fn wake_worker
    (params (arg u64))
    (ret u64)
    (effects io alloc task)
    (let lp (cast wrap i64 arg))
    (call sleep_ms (const u64 20))
    (call loop_stop lp)
    (return (const u64 7)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task abort)
    (let lp (call loop_new))
    (call assert_true (gt lp (const i64 0)))
    (let th (call spawn_io_alloc (fnref wake_worker) (cast wrap u64 lp)))
    (call assert_true (gt th (const i64 0)))
    (let t0 (call monotonic_ms))
    (let n (call poll lp (const i64 1500)))
    (let t1 (call monotonic_ms))
    (call assert_eq_i64 n (const i64 0))
    ;; Native blocks in epoll_wait and wakes promptly via eventfd; interpreter
    ;; executes the worker synchronously at spawn, so elapsed stays small too.
    (call assert_true (lt (sub t1 t0) (const u64 10000)))
    (call assert_true (call loop_stopped lp))
    (call assert_eq_u64 (call join th) (const u64 7))
    (call loop_free lp)
    (call loop_free lp)
    (call assert_false (call loop_stopped lp))
    (call assert_eq_i64 (call ready_count lp) (const i64 0))
    (call assert_eq_i64 (call poll lp (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call timer_start lp (const u64 10) (const u64 0)) (const i64 0))
    (call println_string "cross-thread wakeup ok")
    (return (const u32 0))))
'''


PROVIDER_SOURCE = '''
(anl 1 (module provconf_provider)
  (import "ROOT/lib/std/async.anl" (only new (close async_close)))
  (import "ROOT/lib/std/os.anl" (only errno))
  (import "ROOT/lib/std/backend.anl" (only selected))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (let e (call errno))
    (call println_string (call selected "async"))
    (if (gt lp (const i64 0))
      (do
        (call println_bool (const bool true))
        (call println_i64 (const i64 0))
        (call async_close lp))
      (do
        (call println_bool (const bool false))
        (call println_i64 e)))
    (return (const u32 0))))
'''


BACKEND_SOURCE = '''
(anl 1 (module provconf_backend)
  (import "ROOT/lib/std/backend.anl" (only selected is))
  (import "ROOT/lib/std/testing.anl" (only assert_true assert_false assert_eq_string))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    (call assert_eq_string (call selected "async") "epoll")
    (call assert_eq_string (call selected "net") "posix")
    (call assert_eq_string (call selected "json") "native")
    (call assert_eq_string (call selected "map") "native")
    (call assert_eq_string (call selected "unknown") "")
    (call assert_true (call is "json" "native"))
    (call assert_true (call is "map" "native"))
    (call assert_true (call is "net" "posix"))
    (call assert_true (call is "async" "epoll"))
    (call assert_false (call is "unknown" "x"))
    (call println_string "backend selection ok")
    (return (const u32 0))))
'''


TLS_BACKEND_SOURCE = '''
(anl 1 (module provconf_tlsbackend)
  (import "ROOT/lib/std/backend.anl" (only selected))
  (import "ROOT/lib/std/tls.anl"
    (only connect client_new cert_parse_pem cert_verify_pem server_ctx_new last_error))
  (import "ROOT/lib/std/os.anl" (only errno))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "tls"))
    (let h (call connect "localhost" (const u32 1) (const i64 100)))
    (call println_bool (gt h (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let c (call client_new "localhost" "" (const bool true) ""))
    (call println_bool (gt c (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let sc (call server_ctx_new "x" "x" ""))
    (call println_bool (gt sc (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let x (call cert_parse_pem "x"))
    (call println_bool (gt x (const i64 0)))
    (call println_i64 (call last_error))
    (call println_i64 (call errno))
    (let v (call cert_verify_pem "x" "y" "localhost" (const i64 0)))
    (call println_i64 v)
    (call println_i64 (call errno))
    (return (const u32 0))))
'''

CRYPTO_PROVIDER_SOURCE = ('''
(anl 1 (module provconf_cryptoprovider)
  (import "ROOT/lib/std/crypto.anl"
    (only sha256_hex sha256_hex_or hmac_sha256_hex_or random_bytes_or
          aes128_gcm_encrypt_or pbkdf2_sha256_hex_or hkdf_sha256_or
          ed25519_keygen ed25519_verify ct_equal))
  (import "ROOT/lib/std/backend.anl" (only selected))
  (import "ROOT/lib/std/os.anl" (only errno set_errno))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string equals))
  (fn reset (params) (ret unit) (effects io)
    (let old (call set_errno (const i64 0)))
    (drop old)
    (return (const unit)))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "crypto"))
    (call reset)
    (let h (call sha256_hex "abc"))
    (call println_bool (eq (str.len h) (const u64 0)))
    (call println_i64 (call errno))
    (call reset)
    (let h2 (call sha256_hex_or "abc" "FB"))
    (call println_bool (call equals h2 "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let h3 (call hmac_sha256_hex_or "k" "m" "FB"))
    (call println_bool (call equals h3 "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let r (call random_bytes_or (const u64 8) "FB"))
    (call println_bool (call equals r "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let a (call aes128_gcm_encrypt_or "0123456789abcdef" "0123456789ab" "x" "" "FB"))
    (call println_bool (call equals a "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let p (call pbkdf2_sha256_hex_or "password" "salt" (const u32 1) (const u32 16) "FB"))
    (call println_bool (call equals p "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let k (call hkdf_sha256_or "ikm" "" "" (const u32 16) "FB"))
    (call println_bool (call equals k "FB"))
    (call println_i64 (call errno))
    (call reset)
    (let g (call ed25519_keygen))
    (call println_bool (eq g (const i64 0)))
    (call println_i64 (call errno))
    (call reset)
    (let v (call ed25519_verify "PK32" "m" "SIG64"))
    (call println_bool v)
    (call println_i64 (call errno))
    (let c (call ct_equal "a" "a"))
    (call println_bool c)
    (return (const u32 0))))
''').replace("PK32", "0" * 32).replace("SIG64", "0" * 64)

FS_ASYNC_PROVIDER_SOURCE = '''
(anl 1 (module provconf_fsasyncprovider)
  (import "ROOT/lib/std/fs.anl"
    (only async_backend async_pool_new async_pool_shutdown async_pool_free))
  (import "ROOT/lib/std/os.anl" (only errno set_errno))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc task)
    (call println_string (call async_backend))
    (let old (call set_errno (const i64 0)))
    (drop old)
    (let p (call async_pool_new (const u32 1) (const u32 3)))
    (if (gt p (const i64 0))
      (do
        (call println_bool (const bool true))
        (call println_bool (call async_pool_shutdown p))
        (call println_bool (call async_pool_free p)))
      (do
        (call println_bool (const bool false))
        (call println_i64 (call errno))))
    (return (const u32 0))))
'''

NET_PROVIDER_COMBO_SOURCE = '''
(anl 1 (module provconf_netcombo)
  (import "ROOT/lib/std/net.anl" (only tcp_listen (close net_close)))
  (import "ROOT/lib/std/backend.anl" (only selected))
  (import "ROOT/lib/std/os.anl" (only errno set_errno))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "net"))
    (call println_string (call selected "async"))
    (let old (call set_errno (const i64 0)))
    (drop old)
    (let l (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (if (gt l (const i64 0))
      (do
        (call println_bool (const bool true))
        (call net_close l))
      (do
        (call println_bool (const bool false))
        (call println_i64 (call errno))))
    (return (const u32 0))))
'''


NET_BACKEND_SOURCE = '''
(anl 1 (module provconf_netbackend)
  (import "ROOT/lib/std/backend.anl" (only selected is))
  (import "ROOT/lib/std/io.anl" (only println_bool))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "net"))
    (call println_bool (call is "net" "posix"))
    (return (const u32 0))))
'''


def run_provider_case(tmp, src, exe, label, env_extra, expected_sel,
                      expected_ok, expected_errno=None, trim_interp=True):
    interp = T.run_interp(src, env_extra=env_extra, label=label + " interp")
    isel, iok, ierr = T.parse_provider_output(
        label + " interp", interp.stdout, trim_return=trim_interp)
    native = T.run_native(exe, env_extra=env_extra, label=label + " native",
                          asan=True, timeout=30)
    nsel, nok, nerr = T.parse_provider_output(
        label + " native", native.stdout, trim_return=False)
    for side, sel, ok, err in (("interp", isel, iok, ierr),
                               ("native", nsel, nok, nerr)):
        if sel != expected_sel or ok != expected_ok:
            T.fail(f"{label}: {side} provider mismatch",
                   f"sel={sel!r} ok={ok!r} errno={err}",
                   f"expected sel={expected_sel!r} ok={expected_ok!r}")
        if expected_errno is not None and err != expected_errno:
            T.fail(f"{label}: {side} errno mismatch",
                   f"expected={expected_errno} got={err}")
    return isel, iok, ierr


def main():
    T.require_anlangc()
    tmp = T.make_tmp("anl-provider-conformance-")
    try:
        # 1. Async provider selection / configuration / fallback matrix.
        provider_src = T.write_source(tmp, "provider.anl", PROVIDER_SOURCE)
        T.check_source(provider_src, env=T.clean_env(), label="provider selection")
        provider_exe = T.build_native(provider_src, tmp / "provider_bin",
                                      label="provider selection")
        linux = sys.platform.startswith("linux")
        uring_ok, uring_errno, uring_skip = T.detect_io_uring(tmp)

        run_provider_case(tmp, provider_src, provider_exe, "default provider",
                          {}, "epoll", linux, None if linux else 38)
        if uring_ok:
            run_provider_case(tmp, provider_src, provider_exe, "io_uring provider",
                              {"ANLANG_ASYNC_BACKEND": "io_uring"},
                              "io_uring", True, 0)
        else:
            # Explicit skip path was printed by detect_io_uring; still verify
            # both backends return the same documented unavailable errno.
            run_provider_case(tmp, provider_src, provider_exe, "io_uring skipped",
                              {"ANLANG_ASYNC_BACKEND": "io_uring"},
                              "io_uring", False, uring_errno)

        run_provider_case(tmp, provider_src, provider_exe, "unknown provider",
                          {"ANLANG_ASYNC_BACKEND": "foo"}, "foo", False, 22)
        for name in ("kqueue", "iocp"):
            run_provider_case(tmp, provider_src, provider_exe,
                              f"reserved provider {name}",
                              {"ANLANG_ASYNC_BACKEND": name},
                              name, False, 38)

        cfg_epoll = tmp / "async_epoll.conf"
        cfg_epoll.write_text("async=epoll\n", encoding="utf-8")
        run_provider_case(tmp, provider_src, provider_exe, "env overrides config",
                          {"ANLANG_BACKENDS_FILE": str(cfg_epoll),
                           "ANLANG_ASYNC_BACKEND": "foo"},
                          "foo", False, 22)
        run_provider_case(tmp, provider_src, provider_exe, "empty env uses config",
                          {"ANLANG_BACKENDS_FILE": str(cfg_epoll),
                           "ANLANG_ASYNC_BACKEND": ""},
                          "epoll", linux, None if linux else 38)

        cfg_foo = tmp / "async_foo.conf"
        cfg_foo.write_text("async=foo\n", encoding="utf-8")
        run_provider_case(tmp, provider_src, provider_exe, "config foo no env",
                          {"ANLANG_BACKENDS_FILE": str(cfg_foo)},
                          "foo", False, 22)
        run_provider_case(tmp, provider_src, provider_exe, "config overridden by env",
                          {"ANLANG_BACKENDS_FILE": str(cfg_foo),
                           "ANLANG_ASYNC_BACKEND": "epoll"},
                          "epoll", linux, None if linux else 38)
        run_provider_case(tmp, provider_src, provider_exe, "missing config fallback",
                          {"ANLANG_BACKENDS_FILE": str(tmp / "missing.conf")},
                          "epoll", linux, None if linux else 38)

        cfg_malformed = tmp / "malformed.conf"
        cfg_malformed.write_text(
            "# comment only line\n"
            + "x" * 320 + "\n"
            + "no_equals_line\n"
            + "unknownkey=ignored\n"
            + "async=foo\n"
            + "async=epoll # inline comment\n",
            encoding="utf-8")
        run_provider_case(tmp, provider_src, provider_exe, "malformed config duplicate",
                          {"ANLANG_BACKENDS_FILE": str(cfg_malformed)},
                          "epoll", linux, None if linux else 38)

        # 2. Backend observability.
        backend_src = T.write_source(tmp, "backend.anl", BACKEND_SOURCE)
        T.run_pair("backend selection", backend_src,
                   b"backend selection ok\n", tmp=tmp)
        net_backend_src = T.write_source(tmp, "net_backend.anl",
                                         NET_BACKEND_SOURCE)
        T.run_pair("net backend selected default", net_backend_src,
                   b"posix\ntrue\n", tmp=tmp)
        T.run_pair("net backend selected env", net_backend_src,
                   b"custom\nfalse\n",
                   env_extra={"ANLANG_NET_BACKEND": "custom"}, tmp=tmp)

        # 2b. TLS provider selection fails closed (no silent OpenSSL fallback).
        tls_backend_src = T.write_source(tmp, "tls_backend.anl",
                                         TLS_BACKEND_SOURCE)
        def tls_expected(sel, err):
            return (
                f"{sel}\n"
                f"false\n2\n{err}\n"
                f"false\n2\n{err}\n"
                f"false\n2\n{err}\n"
                f"false\n2\n{err}\n"
                f"8\n{err}\n"
            ).encode()
        T.run_pair("tls backend mbedtls", tls_backend_src,
                   tls_expected("mbedtls", 38),
                   env_extra={"ANLANG_TLS_BACKEND": "mbedtls"},
                   tmp=tmp, exe_name="bin_tls_backend")
        T.run_pair("tls backend unknown", tls_backend_src,
                   tls_expected("foo", 22),
                   env_extra={"ANLANG_TLS_BACKEND": "foo"},
                   tmp=tmp, exe_name="bin_tls_backend")
        cfg_tls = tmp / "tls_mbedtls.conf"
        cfg_tls.write_text("tls=mbedtls\n", encoding="utf-8")
        T.run_pair("tls backend config mbedtls", tls_backend_src,
                   tls_expected("mbedtls", 38),
                   env_extra={"ANLANG_BACKENDS_FILE": str(cfg_tls)},
                   tmp=tmp, exe_name="bin_tls_backend")
        T.run_pair("tls backend env overrides config", tls_backend_src,
                   tls_expected("foo", 22),
                   env_extra={"ANLANG_BACKENDS_FILE": str(cfg_tls),
                              "ANLANG_TLS_BACKEND": "foo"},
                   tmp=tmp, exe_name="bin_tls_backend")

        # 2c. Crypto provider selection fails closed (no silent OpenSSL fallback).
        crypto_provider_src = T.write_source(tmp, "crypto_provider.anl",
                                             CRYPTO_PROVIDER_SOURCE)
        crypto_expected = (
            "bogus\n"
            + "true\n22\n" * 8
            + "false\n22\n"
            + "true\n"
        ).encode()
        T.run_pair("crypto backend unknown", crypto_provider_src,
                   crypto_expected,
                   env_extra={"ANLANG_CRYPTO_BACKEND": "bogus"},
                   tmp=tmp, exe_name="bin_crypto_provider")

        # 2d. Stdlib async file provider selection fails closed with stable errno.
        fs_async_src = T.write_source(tmp, "fs_async_provider.anl",
                                      FS_ASYNC_PROVIDER_SOURCE)
        T.run_pair("fs async provider default", fs_async_src,
                   b"threadpool\ntrue\ntrue\ntrue\n", tmp=tmp,
                   exe_name="bin_fs_async_provider")
        T.run_pair("fs async provider threadpool", fs_async_src,
                   b"threadpool\ntrue\ntrue\ntrue\n",
                   env_extra={"ANLANG_FS_ASYNC_BACKEND": "threadpool"},
                   tmp=tmp, exe_name="bin_fs_async_provider")
        T.run_pair("fs async provider io_uring", fs_async_src,
                   b"io_uring\nfalse\n38\n",
                   env_extra={"ANLANG_FS_ASYNC_BACKEND": "io_uring"},
                   tmp=tmp, exe_name="bin_fs_async_provider")
        T.run_pair("fs async provider unknown", fs_async_src,
                   b"bogus\nfalse\n22\n",
                   env_extra={"ANLANG_FS_ASYNC_BACKEND": "bogus"},
                   tmp=tmp, exe_name="bin_fs_async_provider")

        # 2e. net=anio validates async provider too (no invalid-async fallthrough).
        net_combo_src = T.write_source(tmp, "net_provider_combo.anl",
                                       NET_PROVIDER_COMBO_SOURCE)
        for label, env_extra, expected in (
            ("net anio async unknown",
             {"ANLANG_NET_BACKEND": "anio", "ANLANG_ASYNC_BACKEND": "foo"},
             b"anio\nfoo\nfalse\n22\n"),
            ("net anio async kqueue",
             {"ANLANG_NET_BACKEND": "anio", "ANLANG_ASYNC_BACKEND": "kqueue"},
             b"anio\nkqueue\nfalse\n38\n"),
            ("net anio async iocp",
             {"ANLANG_NET_BACKEND": "anio", "ANLANG_ASYNC_BACKEND": "iocp"},
             b"anio\niocp\nfalse\n38\n"),
            ("net bogus async anio",
             {"ANLANG_NET_BACKEND": "bogus", "ANLANG_ASYNC_BACKEND": "anio"},
             b"bogus\nanio\nfalse\n22\n"),
            ("net anio async epoll valid",
             {"ANLANG_NET_BACKEND": "anio", "ANLANG_ASYNC_BACKEND": "epoll"},
             b"anio\nepoll\ntrue\n"),
        ):
            T.run_pair(label, net_combo_src, expected, env_extra=env_extra,
                       tmp=tmp, exe_name="bin_net_provider_combo")

        # 3. Async loop/timer handle lifecycle (both providers).
        lifecycle_src = T.write_source(tmp, "lifecycle.anl", LIFECYCLE_SOURCE)
        providers = [("epoll", {})]
        if uring_ok:
            providers.append(("io_uring", {"ANLANG_ASYNC_BACKEND": "io_uring"}))
        if linux:
            providers.append(("anio", {"ANLANG_ASYNC_BACKEND": "anio"}))
        for name, env in providers:
            T.run_pair(f"lifecycle {name}", lifecycle_src, b"lifecycle ok\n",
                       env_extra=env, tmp=tmp, exe_name=f"bin_lifecycle_{name}")

        # 4. Level-triggered readiness, timeouts, multiple loops, timers.
        readiness_src = T.write_source(tmp, "readiness.anl", READINESS_SOURCE)
        for name, env in providers:
            T.run_pair(f"readiness {name}", readiness_src, b"readiness ok\n",
                       env_extra=env, tmp=tmp, exe_name=f"bin_readiness_{name}")

        # 4b. Close/duplicate/remove/stale-handle lifecycle edges.
        contract_src = T.write_source(tmp, "contract.anl",
                                      LIFECYCLE_EDGE_SOURCE)
        for name, env in providers:
            T.run_pair(f"lifecycle edge {name}", contract_src,
                       b"contract ok\n", env_extra=env, tmp=tmp,
                       exe_name=f"bin_contract_{name}")

        # 4c. Scheduler cancellation and deadline timeout per provider.
        cancel_src = T.write_source(tmp, "cancel_timeout.anl",
                                    CANCEL_TIMEOUT_SOURCE)
        for name, env in providers:
            T.run_pair(f"cancel timeout {name}", cancel_src,
                       b"cancel timeout ok\n", env_extra=env, tmp=tmp,
                       exe_name=f"bin_cancel_{name}")

        # 5. EAGAIN / short IO / partial writes (OS + zero-copy surface).
        eagain_src = T.write_source(tmp, "eagain.anl", EAGAIN_SOURCE)
        T.run_pair("eagain io", eagain_src,
                   b"partial write ok\npartial write_from ok\neagain io ok\n",
                   tmp=tmp)

        # 6. Blocking synchronous net fallback under epoll/posix providers
        #    (invalid net/async providers now fail TCP explicitly).
        blocking_src = T.write_source(tmp, "blocking.anl", BLOCKING_NET_SOURCE)
        T.run_pair("blocking net fallback", blocking_src, b"blocking net ok\n",
                   env_extra={"ANLANG_ASYNC_BACKEND": "epoll",
                              "ANLANG_NET_BACKEND": "posix"}, tmp=tmp)

        # 7. Cross-thread wakeup through std.anio loop_stop/eventfd.
        thread_src = T.write_source(tmp, "cross_thread.anl", CROSS_THREAD_SOURCE)
        T.run_pair("cross-thread wakeup", thread_src,
                   b"cross-thread wakeup ok\n", tmp=tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("provider conformance smoke ok")


if __name__ == "__main__":
    main()
