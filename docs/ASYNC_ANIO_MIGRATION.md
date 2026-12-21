# `std.async` / `std.sched` anio Provider Migration

Tracking: AnLang#19 / AnLang#14, RFC Antruly/anio#6 sections 2-4.

## Status

Implemented against the re-vendored anio snapshot (`anlang/lib/vendor/anio/anio.anl`
at `245d051`, adapter `anlang/lib/std/anio.anl`). The `anio` backend is a real,
selectable `std.async` provider implemented in AnLang on top of the vendored
anio epoll loop and op model, and `std.sched` drives anio poll/ready plus op
deadlines/tokens when that provider is selected. Existing C `epoll` and
`io_uring` providers remain the default/fallback and are unchanged.

## Provider selection

`std.async` reads the `async` provider key through `std.backend.is`:

- Environment variable: `ANLANG_ASYNC_BACKEND=anio`
- Config file: `.anlode/backends.conf` or `ANLANG_BACKENDS_FILE` with `async=anio`
- Priority remains environment > config file > built-in default (`epoll`).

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

## Scope and limits

- The `anio` provider covers `std.async` loop create/close, fd readiness
  register/unregister/wait/ready queries, and timerfd handles via the minimal
  `std.net.fd` / `std.async.timer_fd` capabilities.
- Handles without an fd mapping (`std.tls` handles, for example) are rejected
  by `add`/`remove` with `false` + `errno=EBADF` instead of being silently
  approximated. Full network/TLS transport migration to `std.anio_tcp` /
  `std.anio_op_tcp` is not claimed.
- `std.async` timers still use Linux timerfd; `std.sched` deadlines use the
  anio op model under the `anio` provider. Migrating `std.async.timer_*` to the
  anio timer heap is left as follow-up work.
- Importing `lib/std/async.anl` now imports `lib/std/anio.anl` and the vendored
  anio modules. Because upstream anio imports `std/os.anl`, `std/errno.anl` and
  `std/time.anl` as standard paths, `ANLANG_INCLUDE_PATH` must include the
  repository `lib` directory (the existing test scripts and Make targets do
  this). This matches the documented rule that vendor imports stay upstream
  verbatim.
- Loops remain single-thread objects; `std.async` still has no cross-thread
  stop/wakeup API (`std.anio.loop_stop` remains available to direct anio users).
- The C `epoll` and `io_uring` providers remain intact and are not removed; the
  default remains `epoll`.

## Tests and verification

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
  `make provider-conformance-test`, `make sync-test`, `make consistency-test`.

## Remaining work

- Wire `std.async.timer_*` to `std.anio.timer_start`/`timer_stop` timers for a
  fully anio-owned timer path (scheduler deadlines already use anio ops).
- Add a documented fd/transport bridge for `std.tls` handles if TLS readiness
  should be driven by the `anio` provider; keep explicit `EBADF` until then.
- Evaluate migrating `std.net` transport calls onto `std.anio_tcp` /
  `std.anio_op_tcp` while preserving synchronous `std.net` fallback semantics.
- Add `anio` cells to the broader provider conformance/security/perf matrix and
  consider making `ANLANG_INCLUDE_PATH` unnecessary through manifest-based
  resolution rather than changing legacy import rules.
