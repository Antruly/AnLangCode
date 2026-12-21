# `std.async` / `std.sched` anio Provider Migration

Tracking: AnLang#19 / AnLang#14, RFC Antruly/anio#6 sections 2-4.

## Status

Implemented against the re-vendored anio snapshot (`anlang/lib/vendor/anio/anio.anl`
at `245d051`, adapters `anlang/lib/std/anio*.anl`). The `anio` backend is a real,
selectable `std.async` provider implemented in AnLang on top of the vendored
anio epoll loop and op model, `std.sched` drives anio poll/ready plus op
deadlines/tokens when that provider is selected, and `std.net` TCP transport
(connect/listen/accept/send/recv/wait_read/wait_write/local_port) delegates to
`std.anio_tcp` / `std.anio_op_tcp` when the anio provider is enabled. Existing C
`epoll` and `io_uring` providers remain the default/fallback and are unchanged.

## Provider selection

`std.async` reads the `async` provider key through `std.backend.is`:

- Environment variable: `ANLANG_ASYNC_BACKEND=anio`
- Config file: `.anlode/backends.conf` or `ANLANG_BACKENDS_FILE` with `async=anio`
- Priority remains environment > config file > built-in default (`epoll`).

`std.net` reads the `net` key (`ANLANG_NET_BACKEND=posix|anio`, config
`net=anio`) and also observes the selected `async` key:

- `net=anio` **or** `async=anio` selects the anio TCP transport;
- `net=posix` with `async=epoll` or `async=io_uring` keeps the legacy C
  runtime blocking/poll TCP fallback;
- any unknown `net` provider, and any unknown `async` provider while TCP
  operates, fails explicitly with `errno=EINVAL`;
- `async=kqueue` / `async=iocp` keep failing with `errno=ENOSYS`;
- there is no silent fallback from an invalid provider to `posix`/`epoll` or
  `anio`; UDP and Unix-domain sockets stay on the legacy runtime path.

`ANLANG_ASYNC_BACKEND=epoll` (default on Linux) and `io_uring` keep using the C
runtime providers (`runtime/anl_async_runtime.c`). Unknown providers still fail
explicitly with `errno=EINVAL`; `kqueue`/`iocp` still fail with `errno=ENOSYS`;
there is no silent fallback to `epoll` or to `anio`. The `anio` provider is only
selected by the exact provider name `anio`.

## Old / new API mapping

### `std.async`

| Public API | Before (epoll / io_uring) | `anio` provider mapping |
|---|---|---|
| `new() -> i64` | C loop handle (generation/slot table) via `anl_async_new` | `std.anio.loop_new()`; the loop header's reserved field 152 stores a provider marker (`1095337295`) used to reject forged/non-std.async handles |
| `add(loop, h, events) -> bool` | C `epoll_ctl` / io_uring poll with fd from `anl_net_fd`/`anl_timer_fd` | Validates loop, event mask (`1..3` else `EINVAL`) and handle liveness; resolves fd via `std.net.fd(h)` or `std.async.timer_fd(h)` (else `EBADF`); token is the opaque handle value (`u64`); calls `std.anio.add_fd(loop, fd, events, token)` |
| `remove(loop, h) -> bool` | C `epoll_ctl(DEL)` / io_uring slot removal | Resolves fd the same way and calls `std.anio.remove_fd(loop, fd)` |
| `wait(loop, timeout_ms) -> i64` | `epoll_wait` / io_uring wait | Loop validation (`EBADF`/`-1`), timeout clamp to 1,000,000 ms, `std.anio.poll(loop, timeout_ms)` |
| `ready_handle(loop, i) -> i64` | C decoded event handle | Loop/index validation, `std.anio.ready_token(loop, u64(i))` cast back to `i64` |
| `ready_events(loop, i) -> u32` | `1=read`, `2=write` | `std.anio.ready_events`; anio bit 4 (error/hangup) is folded into bit 1 so the public `1/2` contract is preserved |
| `close(loop)` | C loop release/close | Validates the marker/tombstone and calls `std.anio.loop_free(loop)`; repeated/invalid close is a safe no-op |
| `timer_new/read/close` | timerfd C handles | Unchanged timerfd handles; registered on the anio loop through `std.async.timer_fd(h)` |
| `timer_fd(h) -> i64` | (new) | Liveness-checked timerfd accessor (`-1` + `EBADF` on invalid/closed); provider adapter capability only, ownership stays with the handle |
| `std.net.fd(h) -> i64` | (new) | Liveness-checked socket descriptor accessor (`-1` + `EBADF` on invalid/closed); provider adapter capability only, ownership stays with the handle |

`std.os.set_errno(value) -> i64` exposes errno assignment for the AnLang
provider adapter so `EINVAL`/`EBADF`/`ENOMEM` behavior matches the C providers.
`bytes.is_live(h) -> bool` performs a non-dereferencing liveness check used to
validate anio loop handles safely in both interpreter and native builds.

### `std.sched`

Scheduler ownership of task ids/states, fairness FIFO, wait conditions and
cancellation/deadline policy is unchanged. The scheduler header field at offset
112 records whether the selected provider is `anio`.

| Scheduler operation | `epoll` / `io_uring` fallback | `anio` provider |
|---|---|---|
| `new()` | `std.async.new()` C loop | `std.async.new()` -> `std.anio.loop_new`; header stores `provider_anio=1` |
| `wait_io` / `wait_read` / `wait_write` | `std.async.add` on fd/timer handle | `std.async.add` -> `std.anio.add_fd` with stable opaque-handle token |
| `wait_timer` / `wait_deadline` | monotonic deadline in task slot; `wait` timeout bounded by earliest deadline | Same monotonic deadline plus `std.anio.op_begin(loop, kind=2, token=task_handle, deadline_ms=clamped_delta)`; op id stored in the task slot's wait field with `anio_op_live` flag; if op allocation fails the monotonic fallback path still applies |
| `run_once` polling | `std.async.wait` + `wake_due` | `std.async.wait` -> `std.anio.poll`; `drain_timer_completions` maps completion tokens back to waiting tasks, applies `err_timeout() == 110` to set `timed_out`, clears completions, recomputes the earliest deadline; non-blocking poll also runs while ready tasks exist so op deadlines progress |
| `cancel` / `complete` / `release` / `free` / `abort_active` | unregister fd wait + scheduler state transition | same, plus `std.anio.op_cancel` for any pending timer op (completed/reused op ids are ignored) |
| IO dispatch | `std.async.ready_handle` scans task wait handles | same public path; the anio loop returns the handle token registered at `add_fd` |

Stable timeout code remains `err_timeout() == 110`, and cancellation is
deterministic: pending op cancellation appends no completion record.

### `std.net` TCP transport

When the anio provider is enabled (`ANLANG_ASYNC_BACKEND=anio` or
`ANLANG_NET_BACKEND=anio`/`net=anio`), `std.net` TCP entry points branch to the
vendored anio adapters (`std.anio_tcp` socket/listen/connect/accept/send/recv/
local_port/close and `std.anio_op_tcp` submit_connect/submit_accept/submit_send/
submit_recv/op_data). Each synchronous call creates a private `std.anio` loop,
submits one op with the opaque handle value as its stable token (the raw fd for
a freshly created connect socket), waits for completion with the requested
deadline, then closes the loop and wraps the resulting nonblocking fd with
`net.wrap_fd` so `std.net` keeps its thread-local liveness table, `fd(h)` and
`close(h)` semantics.

| Public API | Before (posix runtime fallback) | `anio` provider mapping |
|---|---|---|
| `tcp_connect(host, port, timeout_ms) -> i64` | `net.tcp_connect` getaddrinfo + nonblocking connect + poll, blocking fd | resolve host to IPv4, `std.anio_tcp.socket_v4`, `submit_connect(loop, fd, ip, port, token, deadline_ms)` with relative deadline (`timeout_ms <= 0` defaults to 5000 ms, clamped to 1,000,000 ms), poll completion, map error/`err_timeout() == 110` to `errno`, wrap fd; failures return `0` |
| `tcp_listen(host, port, backlog) -> i64` | `net.tcp_listen` getaddrinfo AI_PASSIVE + bind/listen | resolve host (`""` -> `0.0.0.0`), `std.anio_tcp.listen_v4(ip, port, backlog)`, wrap fd; failures return `0` and preserve `errno` |
| `tcp_accept(listener, timeout_ms) -> i64` | `net.tcp_accept` poll + accept | `submit_accept(loop, fd, token, deadline_ms)`: `timeout_ms < 0` has no deadline and blocks; `0` polls once and calls `op_cancel` on miss (no completion record) with `EAGAIN`; `> 0` uses an op deadline and maps expiry to `110`/`ETIMEDOUT`; accepted fd wrapped |
| `send(h, data, timeout_ms) -> i64` | `net.send` MSG_NOSIGNAL loop with `SO_SNDTIMEO` | `submit_send` (op_tcp handles partial writes until all bytes sent); deadline expiry returns `-1` with `errno=110`; hard error returns bytes sent or `-1` with mapped `errno` |
| `recv_or(h, max_len, timeout_ms, fallback) -> string` | `net.recv_or` single recv, 1 MiB cap | `submit_recv` with `min(max_len, 1 MiB)`; `max_len > 1 MiB` returns fallback, `max_len == 0` returns `""` for a live handle; completion copies bytes via `op_data`; EOF returns `""`, error/deadline/`op_cancel` returns fallback with `errno` |
| `wait_read` / `wait_write(h, timeout_ms) -> bool` | `net.wait_read`/`wait_write` poll | `std.anio.add_fd` with read/write mask and stable handle token, `std.anio.poll`, readiness inspection via `ready_token`/`ready_events`, then `remove_fd`/`loop_free` |
| `local_port(h) -> i64` | `net.local_port` getsockname | liveness-checked `std.net.fd(h)` + `std.anio_tcp.local_port(fd)` |
| `close(h)`, `fd(h)` | runtime liveness table + fd accessor | unchanged ownership; wrapped fds share the same `std.net` handle table so `close`/`fd` and async `add`/`remove` registration keep working |

Error mapping: anio op errors are POSIX errno values; `std.anio.err_timeout()`
returns `110`, which is `ETIMEDOUT`, and is written to the thread-local `errno`
via `std.os.set_errno`. Negative/invalid arguments (`port > 65535`, empty
connect host, unresolvable host) return the documented failure sentinel and set
`errno=EINVAL`; closed/forged handles return `-1`/`0`/`false`/fallback with
`errno=EBADF`. anio TCP sockets are IPv4; hostnames are resolved through the
runtime resolver (preferring IPv4).

## Scope and limits

- The `anio` provider covers `std.async` loop create/close, fd readiness
  register/unregister/wait/ready queries, timerfd handles via the minimal
  `std.net.fd` / `std.async.timer_fd` capabilities, and `std.net` TCP
  connect/listen/accept/send/recv/wait/local_port through `std.anio_tcp` /
  `std.anio_op_tcp`.
- `std.net` UDP and Unix-domain stream/dgram handle paths still use the C
  runtime; only TCP transport is delegated. anio TCP is IPv4-only and uses a
  private per-operation loop, so it preserves synchronous `std.net` semantics
  (caller-visible blocking/timeout behavior) rather than exposing a long-lived
  shared loop.
- Handles without an fd mapping (`std.tls` handles, for example) are rejected
  by `add`/`remove` with `false` + `errno=EBADF` instead of being silently
  approximated. TLS transport migration onto anio remains out of scope.
- `std.async` timers still use Linux timerfd; `std.sched` deadlines use the
  anio op model under the `anio` provider. Migrating `std.async.timer_*` to the
  anio timer heap is left as follow-up work.
- Importing `lib/std/async.anl` now imports `lib/std/anio.anl` and the vendored
  anio modules. Because upstream anio imports `std/os.anl`, `std/errno.anl` and
  `std/time.anl` as standard paths, `ANLANG_INCLUDE_PATH` must include the
  repository `lib` directory (the existing test scripts and Make targets do
  this). As a convenience for this repository layout, the legacy resolver also
  tries parent directories of a `std/`-rooted import when neither the relative
  path nor `ANLANG_INCLUDE_PATH` matches, so vendored anio imports resolve
  without exporting the environment variable; explicit include paths still
  work. This matches the documented rule that vendor imports stay upstream
  verbatim.
- Loops remain single-thread objects; `std.async` still has no cross-thread
  stop/wakeup API (`std.anio.loop_stop` remains available to direct anio users).
- The C `epoll` and `io_uring` providers remain intact and are not removed; the
  default remains `epoll`.

## Tests and verification

- `tests/net_anio_smoke.py` / `make net-anio-test`:
  - provider selection via `ANLANG_ASYNC_BACKEND=anio`,
    `ANLANG_NET_BACKEND=anio`, config file and env precedence, explicit
    `EINVAL`/`ENOSYS` failures for unknown/reserved providers;
  - epoll/io_uring/posix fallback parity for TCP connect/accept/send/recv;
  - anio TCP functional coverage on interpreter and native (ASan/LSan):
    loopback connect/accept roundtrip, send/recv, `wait_read`/`wait_write`,
    `local_port`/`fd`, recv/accept deadline expiry (`err_timeout() == 110`),
    nonblocking accept cancellation + listener reuse, EOF/closed/forged handle
    error mapping, invalid host/port arguments and connection refusal;
  - large-payload partial-write echo against a Python peer on anio and epoll
    fallback.
- `tests/async_anio_smoke.py` / `make async-anio-test`:
  - provider selection via env/config and explicit failure for unknown/reserved
    providers;
  - `std.async` anio program covering net readiness, timerfd readiness, fd
    capabilities, loop/handle validation, `EINVAL`/`EBADF` errors, close
    tombstones on interpreter and native (ASan/LSan), plus the same program on
    the epoll fallback;
  - `std.sched` on `anio`: full core state/deadline/cancel suite (including
    `err_timeout() == 110` and cancellation of waiting timer tasks), concurrent
    socket/timer waits, IO cancellation, and the single-threaded echo server on
    interpreter and native, plus an epoll fallback echo run.
- Existing async/coro suites stay green: `make async-test`,
  `make async-timer-test`, `make async-provider-test`, `make coro-sched-test`,
  `make net-unix-test`, `make provider-conformance-test`, `make sync-test`,
  `make consistency-test`.

## Remaining work

- Wire `std.async.timer_*` to `std.anio.timer_start`/`timer_stop` timers for a
  fully anio-owned timer path (scheduler deadlines already use anio ops).
- Add a documented fd/transport bridge for `std.tls` handles if TLS readiness
  should be driven by the `anio` provider; keep explicit `EBADF` until then.
- Add `anio` cells to the broader provider conformance/security/perf matrix and
  consider making `ANLANG_INCLUDE_PATH` unnecessary through manifest-based
  resolution rather than changing legacy import rules.
