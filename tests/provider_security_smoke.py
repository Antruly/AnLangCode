#!/usr/bin/env python3
"""Provider security and robustness gate.

Covers malformed handles / indices / lengths / buffers, path and stat error
handling, integer bounds, no-OOB guarantees, stub error codes, plus fixed-seed
fuzz-lite interpreter/native and epoll/io_uring differential tests.

Prints `provider security smoke ok seed=...` on success.
"""
import random
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import provider_testlib as T  # noqa: E402


FUZZ_SEED = 0x5EED1234


def os_security_source(include_uring_positive, include_stubs):
    uring_positive = ""
    if include_uring_positive:
        uring_positive = '''
    (let ring (call io_uring_init (const u32 8)))
    (call assert_true (gt ring (const i64 0)))

    (call assert_eq_u64 (call io_uring_prep_read ring (const i64 -1)
                         (const u64 1) (const u32 4) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_read ring rfd
                         (const u64 0) (const u32 4) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_read ring rfd
                         (const u64 1) (const u32 0) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_read ring rfd
                         (const u64 1) (const u32 16777217) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_write ring rfd
                         (const u64 0) (const u32 4) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_write ring rfd
                         (const u64 1) (const u32 0) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))

    (call assert_eq_u64 (call io_uring_prep_poll ring rfd (const u32 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_poll ring rfd (const u32 8)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_poll ring (const i64 -1) (const u32 1)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_accept ring rfd (const u32 1)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_close ring (const i64 -1)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_timeout ring (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_connect ring rfd "bad" (const u32 80)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_connect ring rfd "127.0.0.1" (const u32 70000)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_connect ring rfd badpath (const u32 80)) (const u64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_prep_connect ring (const i64 -1)
                         "127.0.0.1" (const u32 80)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))

    (call assert_eq_i64 (call io_uring_peek ring (const u32 0)) (const i64 0))
    (call assert_eq_i64 (call io_uring_result ring (const u64 100)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call io_uring_user_data ring (const u64 100)) (const u64 0))
    (call assert_true (call io_uring_destroy ring))
    (call assert_false (call io_uring_destroy ring))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_nop ring) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call io_uring_submit ring (const i64 0) (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call io_uring_peek ring (const u32 4)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
'''
    stubs = ""
    if include_stubs:
        stubs = '''
    ;; kqueue / IOCP stubs on non-target platforms must fail with ENOSYS.
    (call assert_eq_i64 (call kqueue_create) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call kqueue_close (const i64 1)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call kqueue_add (const i64 1) (const i64 0) (const i32 0)
                         (const u32 0) (const u32 0) (const i64 0) (const u64 0)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call kqueue_remove (const i64 1) (const i64 0) (const i32 0)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_eq_i64 (call kqueue_wait (const i64 1) (const u32 8) (const i64 0))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call kqueue_timer_set (const i64 1) (const u64 0)
                         (const i64 10) (const i64 0)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call kqueue_user_trigger (const i64 1) (const u64 0)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_eq_u64 (call kqueue_event_token (const u64 0)) (const u64 0))
    (call assert_eq_i32 (call kqueue_event_filter (const u64 0)) (const i32 0))
    (call assert_eq_u32 (call kqueue_event_flags (const u64 0)) (const u32 0))
    (call assert_eq_i64 (call kqueue_event_data (const u64 0)) (const i64 0))

    (call assert_eq_i64 (call iocp_create (const u32 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_associate (const i64 1) (const i64 2) (const u64 0)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_post (const i64 1) (const u64 2) (const u64 3)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_cancel (const i64 1)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_eq_i64 (call iocp_wait (const i64 1) (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_close (const i64 1)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_overlapped_recv (const i64 1) (const i64 2) (const u64 16)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_overlapped_send (const i64 1) (const i64 2) "x"))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_overlapped_accept (const i64 1) (const i64 2)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_false (call iocp_overlapped_connect (const i64 1) (const i64 2)
                         "127.0.0.1" (const u32 80)))
    (call assert_eq_i64 (call errno) (call enosys))
    (call assert_eq_u64 (call iocp_event_key (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call iocp_event_bytes (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call iocp_event_status (const u64 0)) (const u64 0))
    (call assert_eq_u64 (call iocp_event_token (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call iocp_event_fd (const u64 0)) (const i64 0))
    (call assert_eq_string (call iocp_recv_data (const u64 0)) "")
'''
    return '''
(anl 1 (module provsec_os)
  (import "ROOT/lib/std/os.anl"
    (only pipe pipe_write fd_set_nonblock read write recv send seek dup dup2 fcntl
          fd_set_cloexec fd_get_cloexec file_open_read file_open_write
          stat_size stat_mode stat_mtime stat_kind rename unlink mkdir rmdir
          symlink socket_stream socket_dgram bind_v4 listen accept connect_v4
          local_port set_reuseaddr socket_error shutdown fd_close errno
          epoll_create epoll_add epoll_mod epoll_del epoll_wait epoll_event_token
          epoll_event_events eventfd_create eventfd_signal eventfd_drain
          read_into write_from recv_into send_from read_event write_event
          af_inet shut_write
          io_uring_init io_uring_prep_nop io_uring_prep_timeout
          io_uring_prep_read io_uring_prep_write io_uring_prep_poll
          io_uring_prep_close io_uring_prep_accept io_uring_prep_connect
          io_uring_submit io_uring_peek io_uring_result io_uring_user_data
          io_uring_destroy
          kqueue_create kqueue_close kqueue_add kqueue_remove kqueue_wait
          kqueue_event_token kqueue_event_filter kqueue_event_flags
          kqueue_event_data kqueue_timer_set kqueue_user_trigger
          iocp_create iocp_associate iocp_post iocp_cancel iocp_wait
          iocp_event_key iocp_event_bytes
          iocp_event_status iocp_event_token iocp_close
          iocp_overlapped_recv iocp_overlapped_send iocp_overlapped_accept
          iocp_overlapped_connect iocp_event_fd iocp_recv_data))
  (import "ROOT/lib/std/async.anl" (only timer_new timer_read timer_close))
  (import "ROOT/lib/std/errno.anl"
    (only ebadf einval enoent enametoolong eagain enosys))
  (import "ROOT/lib/std/string.anl" (only repeat println_string))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i32 assert_eq_i64 assert_eq_u32
          assert_eq_u64 assert_eq_string))

  (fn bad_uring
    (params (h i64))
    (ret unit)
    (effects io alloc abort)
    (call assert_eq_u64 (call io_uring_prep_nop h) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_timeout h (const u64 10)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_read h (const i64 0) (const u64 1)
                         (const u32 1) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_write h (const i64 0) (const u64 1)
                         (const u32 1) (const u64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_poll h (const i64 0) (const u32 1))
                        (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_close h (const i64 0)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_accept h (const i64 0) (const u32 0))
                        (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_prep_connect h (const i64 0) "127.0.0.1"
                         (const u32 80)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call io_uring_submit h (const i64 0) (const i64 0))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call io_uring_peek h (const u32 4)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call io_uring_result h (const u64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call io_uring_user_data h (const u64 0)) (const u64 0))
    (call assert_false (call io_uring_destroy h))
    (call assert_eq_i64 (call errno) (call ebadf))
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call assert_eq_i64 (call pipe_write) (const i64 -1))

    ;; Invalid fd / argument handling.
    (call assert_eq_string (call read (const i64 -1) (const u64 8)) "")
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_string (call recv (const i64 -1) (const u64 8)) "")
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call write (const i64 -1) "x") (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call send (const i64 -1) "x") (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call fd_close (const i64 -1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call fd_set_nonblock (const i64 -1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call fd_set_cloexec (const i64 -1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call fd_get_cloexec (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call seek (const i64 -1) (const i64 0) (const u32 0))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call dup (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call dup2 (const i64 -1) (const i64 25)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call fcntl (const i64 -1) (const u32 1) (const i64 0))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))

    (let rfd (call pipe))
    (let wfd (call pipe_write))
    (call assert_true (and (gt rfd (const i64 0)) (gt wfd (const i64 0))))
    (call assert_eq_i64 (call dup2 rfd rfd) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call seek rfd (const i64 0) (const u32 0))
                        (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))

    ;; Path / stat validation: embedded NUL, overlong, empty and missing paths.
    (let nulb (bytes.new (const u64 8)))
    (call assert_true (bytes.append_str nulb "abc"))
    (call assert_true (bytes.append_u8 nulb (const u32 0)))
    (call assert_true (bytes.append_str nulb "def"))
    (let badpath (bytes.slice_to_string nulb (const u64 0) (const u64 7)))
    (bytes.free nulb)
    (let longpath (call repeat "a" (const u64 4100)))

    (call assert_eq_i64 (call file_open_read badpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call file_open_write badpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call stat_size badpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call stat_mode badpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call stat_mtime badpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u32 (call stat_kind badpath) (const u32 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call unlink badpath))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call mkdir badpath (const u32 493)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call rmdir badpath))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call rename badpath "TMPDIR/other"))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call symlink badpath "TMPDIR/link2"))
    (call assert_eq_i64 (call errno) (call einval))

    (call assert_eq_i64 (call file_open_read longpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_eq_i64 (call file_open_write longpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_eq_i64 (call stat_size longpath) (const i64 -1))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_eq_u32 (call stat_kind longpath) (const u32 0))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_false (call unlink longpath))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_false (call mkdir longpath (const u32 493)))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_false (call rename longpath "TMPDIR/x"))
    (call assert_eq_i64 (call errno) (call enametoolong))
    (call assert_false (call symlink "TMPDIR/ok" longpath))
    (call assert_eq_i64 (call errno) (call enametoolong))

    (call assert_eq_i64 (call file_open_read "") (const i64 -1))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_i64 (call stat_size "") (const i64 -1))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_u32 (call stat_kind "") (const u32 0))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_false (call mkdir "" (const u32 493)))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_false (call unlink ""))
    (call assert_eq_i64 (call errno) (call enoent))

    (call assert_eq_i64 (call stat_size "TMPDIR/missing") (const i64 -1))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_u32 (call stat_kind "TMPDIR/missing") (const u32 0))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_false (call unlink "TMPDIR/missing"))
    (call assert_eq_i64 (call errno) (call enoent))

    (let okfd (call file_open_write "TMPDIR/ok"))
    (call assert_true (gt okfd (const i64 0)))
    (call assert_eq_i64 (call write okfd "hi") (const i64 2))
    (call assert_eq_i64 (call seek okfd (const i64 0) (const u32 0)) (const i64 0))
    (call assert_true (call fd_close okfd))
    (call assert_eq_i64 (call stat_size "TMPDIR/ok") (const i64 2))
    (call assert_eq_u32 (call stat_kind "TMPDIR/ok") (const u32 1))
    (call assert_true (call unlink "TMPDIR/ok"))

    ;; Malformed IP/port/socket arguments and error codes.
    (let s (call socket_stream (call af_inet)))
    (call assert_true (gt s (const i64 0)))
    (call assert_false (call bind_v4 s "999.999.999.999" (const u32 0)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call bind_v4 s badpath (const u32 0)))
    (call assert_eq_i64 (call errno) (call einval))
    (let longip (call repeat "1" (const u64 64)))
    (call assert_false (call bind_v4 s longip (const u32 0)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call bind_v4 s "127.0.0.1" (const u32 70000)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_false (call bind_v4 (const i64 -1) "127.0.0.1" (const u32 0)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call connect_v4 s "bad" (const u32 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call connect_v4 (const i64 -1) "127.0.0.1" (const u32 80))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call listen (const i64 -1) (const u32 0)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call accept (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call shutdown (const i64 -1) (const u32 0)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call shutdown s (const u32 99)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call local_port (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call socket_error (const i64 -1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call set_reuseaddr (const i64 -1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (let baddom (call socket_stream (const u32 4294967295)))
    (call assert_eq_i64 baddom (const i64 -1))
    (call assert_true (gt (call errno) (const i64 0)))
    (let baddg (call socket_dgram (const u32 4294967295)))
    (call assert_eq_i64 baddg (const i64 -1))
    (call assert_true (call fd_close s))

    ;; epoll / eventfd bounds and out-of-range indices.
    (let epfd (call epoll_create))
    (let efd (call eventfd_create))
    (call assert_true (and (gt epfd (const i64 0)) (gt efd (const i64 0))))
    (call assert_true (call fd_set_nonblock efd))
    (call assert_eq_i64 (call epoll_wait (const i64 -1) (const i64 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call epoll_add (const i64 -1) efd (call read_event) (const u64 1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call epoll_add epfd (const i64 -1) (call read_event) (const u64 1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call epoll_event_token (const u64 0)) (const u64 0))
    (call assert_eq_u32 (call epoll_event_events (const u64 0)) (const u32 0))
    (call assert_eq_u64 (call epoll_event_token (const u64 18446744073709551615))
                        (const u64 0))
    (call assert_eq_u32 (call epoll_event_events (const u64 18446744073709551615))
                        (const u32 0))
    (call assert_false (call eventfd_signal (const i64 -1) (const u64 1)))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_false (call eventfd_signal efd (const u64 0)))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_u64 (call eventfd_drain (const i64 -1)) (const u64 0))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_u64 (call eventfd_drain efd) (const u64 0))
    (call assert_eq_i64 (call errno) (call eagain))
    (call assert_true (call epoll_add epfd efd (call read_event) (const u64 99)))
    (call assert_true (call eventfd_signal efd (const u64 5)))
    ;; Huge timeout must be clamped and return immediately for a ready fd.
    (call assert_eq_i64 (call epoll_wait epfd (const i64 9223372036854775807))
                        (const i64 1))
    (call assert_eq_u64 (call epoll_event_token (const u64 0)) (const u64 99))
    (call assert_eq_u32 (band (call epoll_event_events (const u64 0))
                              (call read_event)) (call read_event))
    (call assert_eq_u64 (call epoll_event_token (const u64 1)) (const u64 0))
    (call assert_eq_u32 (call epoll_event_events (const u64 1)) (const u32 0))
    (call assert_eq_u64 (call eventfd_drain efd) (const u64 5))
    (call assert_true (call epoll_del epfd efd))
    (call assert_false (call epoll_del epfd efd))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_false (call epoll_mod epfd efd (call read_event) (const u64 1)))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_i64 (call epoll_wait epfd (const i64 0)) (const i64 0))
    (call assert_eq_u64 (call epoll_event_token (const u64 0)) (const u64 0))
    (call assert_eq_u32 (call epoll_event_events (const u64 0)) (const u32 0))
    (call assert_true (call fd_close epfd))
    (call assert_true (call fd_close efd))

    ;; bytes handle/index/length/overflow bounds (safe checked surface).
    (let h (bytes.new (const u64 16)))
    (call assert_true (bytes.append_str h "0123456789abcdef"))
    (call assert_eq_u64 (bytes.len h) (const u64 16))
    (call assert_eq_u32 (bytes.get_u8 h (const u64 16) (const u32 99)) (const u32 99))
    (call assert_eq_u32 (bytes.get_u8 h (const u64 18446744073709551615)
                                       (const u32 99)) (const u32 99))
    (call assert_eq_u32 (bytes.get_u8 h (const u64 15) (const u32 0)) (const u32 102))
    (call assert_false (bytes.set_u8 h (const u64 16) (const u32 65)))
    (call assert_false (bytes.set_u8 h (const u64 18446744073709551615) (const u32 65)))
    (call assert_true (bytes.set_u8 h (const u64 15) (const u32 65)))
    (call assert_eq_string (bytes.slice_to_string h (const u64 15) (const u64 1)) "A")
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 9) (const u64 777))
                        (const u64 777))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 18446744073709551615)
                         (const u64 777)) (const u64 777))
    (call assert_false (bytes.store_u64_le h (const u64 9) (const u64 123)))
    (call assert_false (bytes.store_u64_le h (const u64 18446744073709551615)
                         (const u64 123)))
    (call assert_true (bytes.store_u64_le h (const u64 8) (const u64 1234567890123)))
    (call assert_eq_u64 (bytes.load_u64_le h (const u64 8) (const u64 0))
                        (const u64 1234567890123))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 13) (const u64 555))
                        (const u64 555))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 18446744073709551615)
                         (const u64 555)) (const u64 555))
    (call assert_false (bytes.store_u32_le h (const u64 13) (const u32 7)))
    (call assert_false (bytes.store_u32_le h (const u64 18446744073709551615)
                         (const u32 7)))
    (call assert_true (bytes.store_u32_le h (const u64 12) (const u32 305419896)))
    (call assert_eq_u64 (bytes.load_u32_le h (const u64 12) (const u64 0))
                        (const u64 305419896))
    (call assert_false (bytes.copy_within h (const u64 10) (const u64 0) (const u64 10)))
    (call assert_false (bytes.copy_within h (const u64 18446744073709551615)
                         (const u64 0) (const u64 1)))
    (call assert_true (bytes.copy_within h (const u64 0) (const u64 0) (const u64 0)))
    (call assert_true (bytes.copy_within h (const u64 0) (const u64 4) (const u64 4)))
    (call assert_eq_string (bytes.slice_to_string h (const u64 0) (const u64 4)) "4567")
    (call assert_false (bytes.xor_pattern h (const u64 10) (const u64 10) "a"))
    (call assert_false (bytes.xor_pattern h (const u64 18446744073709551615)
                         (const u64 1) "a"))
    (call assert_true (bytes.xor_pattern h (const u64 0) (const u64 0) "a"))
    (call assert_true (bytes.xor_pattern h (const u64 0) (const u64 4) ""))
    (bytes.free h)

    (let h2 (bytes.new (const u64 16)))
    (call assert_true (bytes.append_str h2 "0123456789abcdef"))
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 100) (const u64 5)) "")
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 8) (const u64 100))
                           "89abcdef")
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 18446744073709551615)
                            (const u64 1)) "")
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 0)
                            (const u64 18446744073709551615)) "0123456789abcdef")
    (call assert_true (bytes.copy_from_str h2 (const u64 10) "hello"
                        (const u64 100) (const u64 200)))
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 0) (const u64 16))
                           "0123456789abcdef")
    (call assert_false (bytes.copy_from_str h2 (const u64 12) "hello"
                         (const u64 0) (const u64 5)))
    (call assert_true (bytes.copy_from_str h2 (const u64 10) "hello"
                        (const u64 0) (const u64 5)))
    (call assert_eq_string (bytes.slice_to_string h2 (const u64 10) (const u64 5))
                           "hello")
    (call assert_false (bytes.truncate h2 (const u64 17)))
    (call assert_true (bytes.truncate h2 (const u64 8)))
    (call assert_false (bytes.truncate h2 (const u64 9)))
    (call assert_true (bytes.reserve h2 (const u64 32)))
    (call assert_true (ge (bytes.capacity h2) (const u64 32)))
    (call assert_false (bytes.reserve h2 (const u64 18446744073709551615)))
    (call assert_false (bytes.set_len h2 (const u64 33)))
    (call assert_true (bytes.set_len h2 (const u64 16)))
    (call assert_true (gt (bytes.data_addr h2) (const u64 0)))
    (call assert_eq_u64 (bytes.data_addr (const i64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.capacity (const i64 0)) (const u64 0))

    ;; Sentinel handles 0/-1 return documented defaults without touching memory.
    (call assert_eq_u64 (bytes.len (const i64 0)) (const u64 0))
    (call assert_eq_u64 (bytes.len (const i64 -1)) (const u64 0))
    (call assert_eq_u32 (bytes.get_u8 (const i64 0) (const u64 0) (const u32 42))
                        (const u32 42))
    (call assert_false (bytes.set_u8 (const i64 0) (const u64 0) (const u32 1)))
    (call assert_eq_u64 (bytes.load_u64_le (const i64 0) (const u64 0)
                         (const u64 7)) (const u64 7))
    (call assert_false (bytes.store_u64_le (const i64 0) (const u64 0) (const u64 1)))
    (call assert_eq_string (bytes.slice_to_string (const i64 0) (const u64 0)
                            (const u64 4)) "")
    (call assert_false (bytes.xor_pattern (const i64 0) (const u64 0)
                         (const u64 0) "a"))
    (call assert_false (bytes.truncate (const i64 0) (const u64 0)))
    (call assert_false (bytes.reserve (const i64 0) (const u64 1)))
    (call assert_false (bytes.set_len (const i64 0) (const u64 1)))
    (call assert_eq_u64 (bytes.data_addr (const i64 0)) (const u64 0))
    (bytes.free (const i64 0))
    (bytes.free (const i64 -1))
    (bytes.free h2)

    ;; Zero-copy validation order, range overflow and freed-handle rejection.
    (let zh (bytes.new (const u64 8)))
    (call assert_true (bytes.append_str zh "ABCDEFGH"))
    (let miss (call file_open_read "TMPDIR/missing"))
    (call assert_eq_i64 miss (const i64 -1))
    (call assert_eq_i64 (call errno) (call enoent))
    (call assert_eq_i64 (call read_into (const i64 -1) zh (const u64 9)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call read_into (const i64 -1) zh
                         (const u64 18446744073709551615) (const u64 1))
                        (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call read_into (const i64 -1) zh (const u64 0)
                         (const u64 0)) (const i64 0))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call read_into (const i64 -1) zh (const u64 0)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call write_from (const i64 -1) zh (const u64 0)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call recv_into (const i64 -1) zh (const u64 0)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call send_from (const i64 -1) zh (const u64 0)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call ebadf))
    (call assert_eq_i64 (call read_into (const i64 -1) (const i64 12345)
                         (const u64 0) (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call read_into (const i64 -1) (const i64 0)
                         (const u64 0) (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (bytes.free zh)
    (call assert_eq_i64 (call read_into (const i64 -1) zh (const u64 0)
                         (const u64 1)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))

    ;; Timer handle sentinels.
    (let tm (call timer_new (const i64 60000) (const i64 0)))
    (call assert_true (gt tm (const i64 0)))
    (call assert_eq_i64 (call timer_read tm) (const i64 0))
    (call timer_close tm)
    (call assert_eq_i64 (call timer_read tm) (const i64 -1))
    (call timer_close tm)
    (call assert_eq_i64 (call timer_read (const i64 12345)) (const i64 -1))
    (call timer_close (const i64 12345))
    (let tmneg (call timer_new (const i64 -5) (const i64 -5)))
    (call assert_true (gt tmneg (const i64 0)))
    (call timer_close tmneg)

    ;; Forged io_uring handles never dereference.
    (call assert_eq_i64 (call io_uring_init (const u32 0)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call assert_eq_i64 (call io_uring_init (const u32 4097)) (const i64 -1))
    (call assert_eq_i64 (call errno) (call einval))
    (call bad_uring (const i64 1))
    (call bad_uring (const i64 -1))
    (call bad_uring (const i64 12345))
    (call bad_uring (const i64 9223372036854775807))
URING_POSITIVE
    ;; Close the security pipe only after io_uring invalid-fd probes used rfd.
    (call assert_true (call fd_close wfd))
    (call assert_true (call fd_close rfd))
STUBS
    (call println_string "os security ok")
    (return (const u32 0))))
'''.replace("URING_POSITIVE", uring_positive).replace("STUBS", stubs)


NET_SECURITY_SOURCE = '''
(anl 1 (module provsec_net)
  (import "ROOT/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept send recv_or local_port wait_read
          wait_write udp_send_last udp_recvfrom_or udp_bind resolve_or
          (close net_close)))
  (import "ROOT/lib/std/os.anl" (only errno))
  (import "ROOT/lib/std/errno.anl" (only eagain))
  (import "ROOT/lib/std/string.anl" (only repeat println_string))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_false assert_eq_i64 assert_eq_string))

  (fn bad_handle
    (params (h i64))
    (ret unit)
    (effects io alloc abort)
    (call assert_eq_i64 (call send h "x" (const i64 10)) (const i64 -1))
    (call assert_eq_string (call recv_or h (const u64 16) (const i64 10) "fb") "fb")
    (call assert_eq_string (call udp_recvfrom_or h (const u64 16) (const i64 10)
                            "fb") "fb")
    (call assert_eq_i64 (call local_port h) (const i64 -1))
    (call assert_false (call wait_read h (const i64 0)))
    (call assert_false (call wait_write h (const i64 0)))
    (call assert_eq_i64 (call tcp_accept h (const i64 0)) (const i64 0))
    (call assert_eq_i64 (call udp_send_last h "x" (const i64 10)) (const i64 -1))
    (call net_close h)
    (call net_close h)
    (return (const unit)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc abort)
    (call bad_handle (const i64 0))
    (call bad_handle (const i64 -1))
    (call bad_handle (const i64 1))
    (call bad_handle (const i64 12345))
    (call bad_handle (const i64 9223372036854775807))
    (call bad_handle (const i64 -9223372036854775808))

    ;; Invalid ports/hosts return 0 handles; overlong/empty host resolutions fall back.
    (call assert_eq_i64 (call tcp_connect "127.0.0.1" (const u32 70000)
                         (const i64 100)) (const i64 0))
    (call assert_eq_i64 (call tcp_listen "127.0.0.1" (const u32 70000)
                         (const u32 4)) (const i64 0))
    (call assert_eq_i64 (call tcp_connect "" (const u32 80)
                         (const i64 100)) (const i64 0))
    (call assert_eq_string (call resolve_or "" "fb") "fb")
    (let longhost (call repeat "a" (const u64 1025)))
    (call assert_eq_string (call resolve_or longhost "fb") "fb")

    ;; Valid handle, closed handle and double close.
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call assert_true (gt ls (const i64 0)))
    (let port (call local_port ls))
    (call assert_true (gt port (const i64 0)))
    (let pu (cast wrap u32 port))
    (let cl (call tcp_connect "127.0.0.1" pu (const i64 1000)))
    (let sv (call tcp_accept ls (const i64 1000)))
    (call assert_true (and (gt cl (const i64 0)) (gt sv (const i64 0))))
    (call assert_eq_i64 (call send sv "payload" (const i64 1000)) (const i64 7))
    (call assert_true (call wait_read cl (const i64 1000)))
    ;; recv max_len above 1 MiB returns fallback without consuming buffered data.
    (call assert_eq_string (call recv_or cl (const u64 1048577) (const i64 100)
                            "bigfb") "bigfb")
    ;; recv max_len 0 returns empty string without consuming buffered data.
    (call assert_eq_string (call recv_or cl (const u64 0) (const i64 100) "zerofb")
                           "")
    (call assert_eq_string (call recv_or cl (const u64 64) (const i64 100) "fb")
                           "payload")
    (call net_close cl)
    (call assert_eq_i64 (call send cl "x" (const i64 10)) (const i64 -1))
    (call assert_eq_string (call recv_or cl (const u64 16) (const i64 10) "fb") "fb")
    (call assert_eq_i64 (call local_port cl) (const i64 -1))
    (call assert_false (call wait_read cl (const i64 0)))
    (call assert_false (call wait_write cl (const i64 0)))
    (call assert_eq_i64 (call tcp_accept cl (const i64 0)) (const i64 0))
    (call net_close cl)
    (call net_close cl)
    (call net_close sv)
    (call net_close ls)

    ;; UDP: no remembered peer -> send_last fails; timeout returns fallback.
    (let ud (call udp_bind "127.0.0.1" (const u32 0)))
    (call assert_true (gt ud (const i64 0)))
    (call assert_eq_i64 (call udp_send_last ud "x" (const i64 10)) (const i64 -1))
    (call assert_eq_string (call udp_recvfrom_or ud (const u64 16) (const i64 20)
                            "nofb") "nofb")
    (call net_close ud)

    (call println_string "net security ok")
    (return (const u32 0))))
'''


def generate_fuzz_source(seed, tmpdir):
    rng = random.Random(seed)
    lines = []
    lines.append('(anl 1 (module provsec_fuzz)')
    lines.append('''  (import "ROOT/lib/std/net.anl"
    (only ipv4_is_valid ipv4_parse_or cidr_v4_network_or mac_is_valid
          mac_to_u64_or hostname_is_valid ipv6_is_valid ipv6_canonical_or
          cidr_v6_network_or ipv4_ptr_name_or send recv_or local_port
          wait_read wait_write tcp_accept resolve_or (close net_close)))
  (import "ROOT/lib/std/os.anl"
    (only read write seek fstat_size fstat_kind epoll_add epoll_wait
          epoll_event_token epoll_event_events read_into write_from recv_into
          send_from file_open_read stat_size stat_kind
          io_uring_prep_nop io_uring_prep_timeout io_uring_submit
          io_uring_peek io_uring_result io_uring_user_data io_uring_destroy
          errno))
  (import "ROOT/lib/std/async.anl"
    (only add remove wait ready_handle ready_events timer_read timer_close
          (close async_close)))
  (import "ROOT/lib/std/string.anl" (only println_string length byte_at))
  (import "ROOT/lib/std/io.anl" (only println_bool println_i64 println_u32 println_u64))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (bytes.new (const u64 16)))
    (let ap (bytes.append_str h "0123456789abcdef"))
''')
    alphabet = "0123456789abcdefABCDEFgG.-:/ _,+"
    random_strings = ["", "127.0.0.1", "255.255.255.255", "1.2.3.4/24",
                      "01.2.3.4", "::1", "2001:db8::1", "aa:bb:cc:dd:ee:ff",
                      "localhost", "-bad.example", "a" * 80]
    for _ in range(24):
        n = rng.randint(0, 24)
        random_strings.append("".join(rng.choice(alphabet) for _ in range(n)))

    for idx, s in enumerate(random_strings):
        escaped = s.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'    (call println_string "case{idx}")')
        lines.append(f'    (call println_bool (call ipv4_is_valid "{escaped}"))')
        lines.append(f'    (call println_u64 (cast wrap u64 (call ipv4_parse_or "{escaped}" (const u32 305419896))))')
        lines.append(f'    (call println_string (call cidr_v4_network_or "{escaped}" "FB"))')
        lines.append(f'    (call println_bool (call mac_is_valid "{escaped}"))')
        lines.append(f'    (call println_u64 (call mac_to_u64_or "{escaped}" (const u64 123456789)))')
        lines.append(f'    (call println_bool (call hostname_is_valid "{escaped}"))')
        lines.append(f'    (call println_bool (call ipv6_is_valid "{escaped}"))')
        lines.append(f'    (call println_string (call ipv6_canonical_or "{escaped}" "FB"))')
        lines.append(f'    (call println_string (call cidr_v6_network_or "{escaped}" "FB"))')
        lines.append(f'    (call println_string (call ipv4_ptr_name_or "{escaped}" "FB"))')

    handle_pool = [0, -1, 1, 12345, 9223372036854775807,
                   -9223372036854775808]
    for _ in range(16):
        v = rng.getrandbits(63)
        handle_pool.append(v if rng.random() < 0.5 else -v - 1)
    idx_pool = [0, 1, 2, 4, 7, 8, 9, 15, 16, 17, 32, 64, 1000,
                18446744073709551615]

    def rhex():
        return rng.randint(2, 1 << 62)

    def neg_fd():
        return -1 - rng.randint(0, 100000)

    ops = []
    for i in range(90):
        kind = rng.randrange(0, 22)
        p = f'o{i}'
        hsel = rng.choice(handle_pool)
        if kind == 0:
            fd = neg_fd()
            ln = rng.choice(idx_pool)
            ops += [f'    (call println_string "{p}")',
                    f'    (let r{i} (call read (const i64 {fd}) (const u64 {ln})))',
                    f'    (call println_i64 (cast wrap i64 (call length r{i})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 1:
            fd = neg_fd()
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call write (const i64 {fd}) "x"))',
                    f'    (call println_i64 (call errno))']
        elif kind == 2:
            fd = neg_fd()
            off = rng.choice(handle_pool)
            whence = rng.randrange(0, 5)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call seek (const i64 {fd}) (const i64 {off}) (const u32 {whence})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 3:
            fd = neg_fd()
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call fstat_size (const i64 {fd})))',
                    f'    (call println_i64 (cast wrap i64 (call fstat_kind (const i64 {fd}))))',
                    f'    (call println_i64 (call errno))']
        elif kind == 4:
            ix = rng.choice(idx_pool)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_u64 (call epoll_event_token (const u64 {ix})))',
                    f'    (call println_u32 (call epoll_event_events (const u64 {ix})))']
        elif kind == 5:
            ep = neg_fd()
            tmo = rng.randrange(0, 4)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call epoll_wait (const i64 {ep}) (const i64 {tmo})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 6:
            ep = neg_fd()
            fd = neg_fd()
            ev = rng.randrange(0, 10)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_bool (call epoll_add (const i64 {ep}) (const i64 {fd}) (const u32 {ev}) (const u64 1)))',
                    f'    (call println_i64 (call errno))']
        elif kind == 7:
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_u64 (call io_uring_prep_nop (const i64 {hsel})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 8:
            tmo = rng.randint(1, 1000)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_u64 (call io_uring_prep_timeout (const i64 {hsel}) (const u64 {tmo})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 9:
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call io_uring_submit (const i64 {hsel}) (const i64 0) (const i64 0)))',
                    f'    (call println_i64 (call errno))']
        elif kind == 10:
            mx = rng.randrange(0, 70)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call io_uring_peek (const i64 {hsel}) (const u32 {mx})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 11:
            ix = rng.choice(idx_pool)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call io_uring_result (const i64 {hsel}) (const u64 {ix})))',
                    f'    (call println_u64 (call io_uring_user_data (const i64 {hsel}) (const u64 {ix})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 12:
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_bool (call io_uring_destroy (const i64 {hsel})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 13:
            tmo = rng.randrange(0, 2)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call wait (const i64 {hsel}) (const i64 {tmo})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 14:
            ix = rng.choice(idx_pool)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call ready_handle (const i64 {hsel}) (const i64 {ix})))',
                    f'    (call println_i64 (cast wrap i64 (call ready_events (const i64 {hsel}) (const i64 {ix}))))']
        elif kind == 15:
            net_h = rng.choice(handle_pool)
            ev = rng.randrange(0, 8)
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_bool (call add (const i64 {hsel}) (const i64 {net_h}) (const u32 {ev})))',
                    f'    (call println_bool (call remove (const i64 {hsel}) (const i64 {net_h})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 16:
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call timer_read (const i64 {hsel})))',
                    f'    (call println_i64 (call local_port (const i64 {hsel})))',
                    f'    (call println_i64 (call tcp_accept (const i64 {hsel}) (const i64 0)))',
                    f'    (call println_bool (call wait_read (const i64 {hsel}) (const i64 0)))',
                    f'    (call println_bool (call wait_write (const i64 {hsel}) (const i64 0)))']
        elif kind == 17:
            mx = rng.choice([0, 1, 16, 64, 1048577])
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_string (call recv_or (const i64 {hsel}) (const u64 {mx}) (const i64 0) "fb"))']
        elif kind == 18:
            ix = rng.choice(idx_pool)
            off = rng.choice(idx_pool)
            ln = rng.choice(idx_pool)
            if rng.random() < 0.3:
                bh = rng.choice([0, -1])
            else:
                bh = "h"
            bh_expr = f'(const i64 {bh})' if isinstance(bh, int) else 'h'
            fd = neg_fd()
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_u64 (bytes.len {bh_expr}))',
                    f'    (call println_u32 (bytes.get_u8 {bh_expr} (const u64 {ix}) (const u32 4242)))',
                    f'    (call println_bool (bytes.set_u8 {bh_expr} (const u64 {ix}) (const u32 {ix & 255})))',
                    f'    (call println_u64 (bytes.load_u64_le {bh_expr} (const u64 {off}) (const u64 777)))',
                    f'    (call println_u64 (bytes.load_u32_le {bh_expr} (const u64 {off}) (const u64 555)))',
                    f'    (call println_bool (bytes.copy_within {bh_expr} (const u64 {ix}) (const u64 {off}) (const u64 {ln})))',
                    f'    (call println_i64 (call read_into (const i64 {fd}) {bh_expr} (const u64 {off}) (const u64 {ln})))',
                    f'    (call println_i64 (call errno))']
        elif kind == 19:
            off = rng.choice(idx_pool)
            ln = rng.choice(idx_pool)
            ops += [f'    (call println_string "{p}")',
                    f'    (let sl{i} (bytes.slice_to_string h (const u64 {off}) (const u64 {ln})))',
                    f'    (call println_u64 (cast wrap u64 (call length sl{i})))']
        else:
            tag = rng.randint(0, 4)
            if tag == 0:
                path = str(Path(tmpdir) / f"fuzz-missing-{i}-{rng.getrandbits(32):x}")
            elif tag == 1:
                path = str(Path(tmpdir) / f".fuzz-{i}-{rng.getrandbits(16):x}")
            elif tag == 2:
                path = ""
            elif tag == 3:
                path = "/nonexistent-" + "a" * rng.randint(1, 64)
            else:
                path = str(Path(tmpdir) / ("sub" * rng.randint(1, 12)))
            safe_path = path.replace("\\", "\\\\").replace('"', '\\"')
            ops += [f'    (call println_string "{p}")',
                    f'    (call println_i64 (call stat_size "{safe_path}"))',
                    f'    (call println_i64 (cast wrap i64 (call stat_kind "{safe_path}")))',
                    f'    (call println_i64 (call file_open_read "{safe_path}"))',
                    f'    (call println_i64 (call errno))']
    lines.extend(ops)
    lines.append('    (call timer_close (const i64 12345))')
    lines.append('    (bytes.free h)')
    lines.append('    (call println_string "fuzz end")')
    lines.append('    (return (const u32 0))))')
    return "\n".join(lines) + "\n"


def generate_provider_diff_source(seed):
    rng = random.Random(seed ^ 0xA5A5)
    chunks = []
    for i in range(20):
        n = rng.randint(1, 8)
        chunks.append("".join(rng.choice("abc123XYZ") for _ in range(n)))
    lines = ['''
(anl 1 (module provsec_diff)
  (import "ROOT/lib/std/net.anl"
    (only tcp_listen tcp_connect tcp_accept send recv_or local_port
          (close net_close)))
  (import "ROOT/lib/std/async.anl"
    (only new add remove wait ready_handle ready_events timer_new timer_read
          timer_close read_event (close async_close)))
  (import "ROOT/lib/std/testing.anl"
    (only assert_true assert_eq_i64 assert_eq_u32 assert_eq_string))
  (import "ROOT/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    (let ls (call tcp_listen "127.0.0.1" (const u32 0) (const u32 4)))
    (call assert_true (gt ls (const i64 0)))
    (let port (call local_port ls))
    (call assert_true (gt port (const i64 0)))
    (let pu (cast wrap u32 port))
    (let cl (call tcp_connect "127.0.0.1" pu (const i64 1000)))
    (let sv (call tcp_accept ls (const i64 1000)))
    (call assert_true (and (gt cl (const i64 0)) (gt sv (const i64 0))))
    (let lp (call new))
    (call assert_true (gt lp (const i64 0)))
    (call assert_true (call add lp cl (call read_event)))
'''.strip("\n")]
    expected = []
    for i, data in enumerate(chunks):
        if i in (5, 11, 17):
            lines += [
                '    (call assert_true (call remove lp cl))',
                '    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 0))',
                '    (call assert_true (call add lp cl (call read_event)))',
            ]
        if i % 7 == 3:
            tm = f"tm{i}"
            lines += [
                f'    (let {tm} (call timer_new (const i64 5) (const i64 0)))',
                f'    (call assert_true (gt {tm} (const i64 0)))',
                f'    (call assert_true (call add lp {tm} (call read_event)))',
                '    (call assert_eq_i64 (call wait lp (const i64 1000)) (const i64 1))',
                f'    (call assert_eq_i64 (call ready_handle lp (const i64 0)) {tm})',
                f'    (call assert_true (gt (call timer_read {tm}) (const i64 0)))',
                f'    (call assert_true (call remove lp {tm}))',
                f'    (call timer_close {tm})',
            ]
        lines += [
            f'    (call assert_eq_i64 (call send sv "{data}" (const i64 1000)) (const i64 {len(data)}))',
            '    (call assert_eq_i64 (call wait lp (const i64 1000)) (const i64 1))',
            '    (call assert_eq_i64 (call ready_handle lp (const i64 0)) cl)',
            '    (call assert_eq_u32 (band (call ready_events lp (const i64 0)) (call read_event)) (call read_event))',
            f'    (call assert_eq_string (call recv_or cl (const u64 64) (const i64 100) "fb") "{data}")',
            '    (call assert_eq_i64 (call wait lp (const i64 0)) (const i64 0))',
            f'    (call println_string "step{i}:{data}")',
        ]
        expected.append(f"step{i}:{data}")
    lines += [
        '    (call assert_true (call remove lp cl))',
        '    (call async_close lp)',
        '    (call net_close cl)',
        '    (call net_close sv)',
        '    (call net_close ls)',
        '    (call println_string "provider differential ok")',
        '    (return (const u32 0))))',
    ]
    expected.append("provider differential ok")
    return "\n".join(lines) + "\n", ("\n".join(expected) + "\n").encode()


def main():
    T.require_anlangc()
    tmp = T.make_tmp("anl-provider-security-")
    try:
        linux = sys.platform.startswith("linux")
        uring_ok, uring_errno, _ = T.detect_io_uring(tmp)

        os_src = T.write_source(
            tmp, "os_security.anl",
            os_security_source(uring_ok, linux)
            .replace("ROOT", str(T.ROOT))
            .replace("TMPDIR", str(tmp)))
        T.run_pair("os security", os_src, b"os security ok\n", tmp=tmp)

        net_src = T.write_source(tmp, "net_security.anl", NET_SECURITY_SOURCE)
        T.run_pair("net security", net_src, b"net security ok\n", tmp=tmp)

        # Fixed-seed fuzz-lite interpreter/native differential.
        fuzz_src = T.write_source(
            tmp, "fuzz_lite.anl", generate_fuzz_source(FUZZ_SEED, tmp))
        fuzz_out = T.run_pair_dynamic("fuzz-lite differential", fuzz_src,
                                      tmp=tmp, timeout=120)
        if b"fuzz end" not in fuzz_out or len(fuzz_out) < 1000:
            T.fail("fuzz-lite: suspiciously short/damaged output", fuzz_out[-500:])
        print(f"provider security fuzz ok seed=0x{FUZZ_SEED:x} "
              f"bytes={len(fuzz_out)}")

        # Fixed-seed provider differential (epoll vs io_uring, interp vs native).
        diff_src_text, diff_expected = generate_provider_diff_source(FUZZ_SEED)
        diff_src = T.write_source(tmp, "provider_diff.anl", diff_src_text)
        providers = [("epoll", {})]
        if uring_ok:
            providers.append(("io_uring", {"ANLANG_ASYNC_BACKEND": "io_uring"}))
        outputs = []
        for name, env in providers:
            _, nout = T.run_pair(
                f"provider differential {name}", diff_src, diff_expected,
                env_extra=env, tmp=tmp, exe_name=f"bin_diff_{name}", timeout=60)
            outputs.append(nout)
        if uring_ok and outputs[0] != outputs[1]:
            T.fail("provider differential: epoll/io_uring output mismatch",
                   outputs[0], outputs[1])
        if uring_ok:
            print("provider differential ok epoll/io_uring")
        else:
            print(f"provider differential io_uring skipped errno={uring_errno}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"provider security smoke ok seed=0x{FUZZ_SEED:x}")


if __name__ == "__main__":
    main()
