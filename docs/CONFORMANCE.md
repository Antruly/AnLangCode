# Provider Conformance, Security and Performance Gate

This document is the executable conformance matrix for AnLang's replaceable
providers (AnLang issues #15 and #4; RFC Antruly/anio#6 section 5 capability
boundaries). It covers the asynchronous, networking and OS provider surfaces:

- `std.async` loops and timers (`epoll`, Linux `io_uring`, the AnLang `anio`
  provider, and explicit failure/blocking-fallback boundaries),
- `std.net` blocking TCP/UDP handles and vector/address parsers,
- `std.os` low-level epoll/eventfd/io_uring/socket/file/stat/zero-copy
  primitives, plus `kqueue`/IOCP stubs on Linux,
- `std.anio` loop/timer/wakeup adapter (vendored from Antruly/anio) and the
  `std.async`/`std.sched` `anio` provider (`make async-anio-test`),
- `std.tls` provider selection fail-closed contract (`ANLANG_TLS_BACKEND`;
  reserved `mbedtls`/unknown names reject with `ENOSYS`/`EINVAL` and
  `tls.last_error()==2`, never a silent OpenSSL fallback),
- `std.regex` / `std.zlib` provider selection fail-closed contract
  (`ANLANG_REGEX_BACKEND`: `posix` supported, reserved `pcre2`/`native` ->
  `ENOSYS`, unknown -> `EINVAL`; `ANLANG_ZLIB_BACKEND`: `zlib` supported,
  reserved `miniz` -> `ENOSYS`, unknown -> `EINVAL`; exposed through
  `compile_result`/`match_span`/`matches_span` and `*_result` error enums and
  legacy errno, covered by `regex_smoke.py`/`zlib_smoke.py`),
- `std.crypto` provider selection fail-closed contract
  (`ANLANG_CRYPTO_BACKEND`: `openssl`/`mbedtls` supported; unknown names fail
  closed with `errno=EINVAL`, provider-backed APIs return fallback/empty/`0`/
  `false`, never a silent OpenSSL fallback; pure `ct_equal`/PEM helpers are
  provider-independent; covered by `provider_conformance_smoke.py`),
- `std.fs` async file provider selection (`ANLANG_FS_ASYNC_BACKEND`: default
  `threadpool`; reserved `io_uring` -> `0` + `ENOSYS`, unknown -> `0` + `EINVAL`,
  no silent fallback; covered by `provider_conformance_smoke.py` and
  `fs_async_smoke.py`),
- provider selection (`ANLANG_ASYNC_BACKEND`, `ANLANG_NET_BACKEND`,
  `ANLANG_TLS_BACKEND`, `ANLANG_REGEX_BACKEND`, `ANLANG_ZLIB_BACKEND`,
  `ANLANG_CRYPTO_BACKEND`, `ANLANG_FS_ASYNC_BACKEND`,
  `ANLANG_BACKENDS_FILE`, `.anlode/backends.conf`, `std.backend`).

Run the gate with:

```sh
make provider-conformance-test
```

The target runs three focused suites and prints
`provider conformance smoke ok` plus the security/perf markers:

| Suite | Command | What it covers |
|---|---|---|
| Conformance | `python3 tests/provider_conformance_smoke.py` | provider selection/fallback (including TLS backend fail-closed), handle lifecycle/close/duplicate/stale-handle and duplicate-add contract, cancellation/deadline-timeout matrix across `epoll`/`io_uring`/`anio`, level-triggered readiness, EAGAIN/short IO/partial writes, timeouts, multiple loops, blocking fallback, cross-thread wakeup |
| Security/fuzz | `python3 tests/provider_security_smoke.py` | malformed handles/indices/lengths/buffers, path/stat/error handling, integer bounds, no-OOB negative tests, fixed-seed fuzz-lite and epoll/io_uring differential |
| Performance sanity | `python3 tests/provider_perf_smoke.py` | deterministic micro-workloads with generous pathological-regression thresholds (report-only timings) |

All conformance/security fixtures are dual-backend: each program runs on the
reference interpreter and as a native release binary built through `anlangc`;
native runs preload ASan/LSan (`detect_leaks=1`) and fail on any sanitizer
report. `io_uring` cells are only marked PASS when the host kernel accepts
`io_uring_setup`; otherwise the probe prints an explicit
`SKIP io_uring unavailable errno=...` line and both backends are checked for the
same documented failure errno. The `kqueue`/IOCP target paths are only
stub-verified on Linux (no macOS/BSD/Windows runner in CI).

## 1. Conformance matrix

Legend: **PASS** = exercised by `make provider-conformance-test` on this Linux
host (interpreter + native, ASan/LSan for security/conformance); **EXPECTED
ENOSYS** = non-target platform stub verified on Linux; **UNVERIFIED** = requires
a target-platform runner; **SKIP-IF-UNAVAILABLE** = explicit skip when the host
kernel lacks io_uring (CI logs the reason; not counted as a silent pass).

### 1.1 `std.async` providers

| Provider | Capability | Test command / case | Status |
|---|---|---|---|
| `epoll` (Linux default) | loop create/close, provider selection | `make provider-conformance-test` (`provider` cases, `default provider`) | PASS |
| `epoll` | handle lifecycle: valid, forged 0/-1/1/12345/i64 extremes, closed net, stale loop, slot reuse generation, double close | `provider_conformance_smoke.py` (`lifecycle epoll`) | PASS |
| `epoll` | event mask validation: 0/4/7 rejected with `EINVAL`, 1/3 accepted | `lifecycle epoll` | PASS |
| `epoll` | level-triggered readiness: repeated `wait(0)` on unread socket/timer; drained socket/timer stops reporting | `readiness epoll` | PASS |
| `epoll` | timers: one-shot, repeating, timerfd re-report before `timer_read`, drain to 0 | `readiness epoll` | PASS |
| `epoll` | timeouts: `wait(0)`, positive timeout bounds, `wait(-1)` blocks until timer | `readiness epoll`, `blocking net` | PASS |
| `epoll` | multiple loops isolated; closing loop A leaves loop B working | `readiness epoll` | PASS |
| `epoll` | cross-thread wakeup/stop | `std.async` wake/stop handles (`async.wake_new`/`wake`/`stop`/`stopped`/`wake_close`, eventfd); see `make async-wakeup-test` and `std.anio` below | PASS |
| `io_uring` (Linux optional) | loop create/close, timer/poll integration | `provider_conformance_smoke.py` (`epoll providers` + env `ANLANG_ASYNC_BACKEND=io_uring`) | PASS (SKIP-IF-UNAVAILABLE; verified on host) |
| `io_uring` | handle lifecycle (forged/stale/closed, generation reuse) | `lifecycle io_uring` | PASS (same skip rule) |
| `io_uring` | level-triggered readiness (poll re-armed at wait time; drained descriptor returns 0) | `readiness io_uring` | PASS (same skip rule) |
| `io_uring` | timers/timeouts/multiple loops | `readiness io_uring` | PASS (same skip rule) |
| `kqueue` / `iocp` | selection observed, create fails explicitly with `ENOSYS`, no silent fallback to epoll | `provider_conformance_smoke.py` (`reserved provider`), `provider_security_smoke.py` stubs | EXPECTED ENOSYS (Linux); target real path UNVERIFIED |
| all async | block-handle leak check for repeated loop create/close (io_uring) | existing `tests/async_provider_smoke.py` (`make async-provider-test`), ASan/LSan | PASS |
| `anio` (AnLang provider) | provider selection via env/config, explicit failure of unknown/reserved values, loop/ready/fd/timer operations via vendored `std.anio`, `std.net.fd`/`std.async.timer_fd` capabilities, `EINVAL`/`EBADF` validation, `std.sched` op-token deadlines (`err_timeout()==110`), timer/io cancellation, echo server, epoll fallback parity | `tests/async_anio_smoke.py` (`make async-anio-test`), interpreter + native ASan/LSan | PASS |
| `epoll` / `io_uring` / `anio` | close/duplicate/stale-handle edges: unregistered and repeated `remove` -> `false` + `ENOENT`; duplicate `add` preserves original mask; closing a registered net/timer handle drops it on the next `wait` and later handle operations return `EBADF`; a fresh timer adds/fires after a closed registered timer (io_uring stale poll slot pruned); closing a loop with a registration leaves the live handle addable to a new loop; double timer close; negative delay/interval clamp | `provider_conformance_smoke.py` (`lifecycle edge epoll` / `lifecycle edge io_uring` / `lifecycle edge anio`) | PASS (io_uring SKIP-IF-UNAVAILABLE) |
| `epoll` / `io_uring` / `anio` | cancellation and deadline timeout through `std.sched`: cancel a timer-waiting task, repeated cancel/release return `false`, task state `cancelled`, deadline expiry completes within bounded elapsed time with `err_timeout()==110`, stale scheduler handle after `free` rejects repeated free/cancel | `provider_conformance_smoke.py` (`cancel timeout epoll` / `cancel timeout io_uring` / `cancel timeout anio`) | PASS (io_uring SKIP-IF-UNAVAILABLE) |

### 1.2 Networking and blocking fallback

| Provider | Capability | Test command / case | Status |
|---|---|---|---|
| `net` (`posix`, blocking) | sync TCP echo/listen/connect/accept/send/recv, timeout fallback, EOF, `wait_read`/`wait_write` poll fallback | `provider_conformance_smoke.py` (`blocking net fallback`, run with `ANLANG_ASYNC_BACKEND=epoll`, `ANLANG_NET_BACKEND=posix`) | PASS |
| `net` `anio` TCP bridge | `ANLANG_ASYNC_BACKEND=anio`/`ANLANG_NET_BACKEND=anio`, config selection, unknown/reserved explicit failure, connect/accept/send/recv, wait_read/wait_write, deadline `err_timeout()==110`, nonblocking accept cancellation, negative args/handles, large partial-write echo, epoll/io_uring fallback parity | `tests/net_anio_smoke.py` (`make net-anio-test`), interpreter + native ASan/LSan | PASS |
| `net` | malformed/forged handles, double close, stale handle operations, max_len >1 MiB / 0 handling, UDP no-peer/timeout, overlong/empty resolve | `provider_security_smoke.py` (`net security`) | PASS |
| `net` | fixed-seed randomized parser differential (IPv4/CIDR/MAC/hostname/IPv6) | `provider_security_smoke.py` (`fuzz-lite differential`) | PASS |
| `net`/`os` | EAGAIN, short read, partial write, nonblocking accept, zero-copy short IO | `provider_conformance_smoke.py` (`eagain io`, `partial write ok`, `partial write_from ok`) | PASS |
| `net` | provider selection (`selected("net")`, `is("net","posix")`, env override, `posix`/`anio` dispatch) | `provider_conformance_smoke.py` (`backend selection`), `tests/net_anio_smoke.py` | PASS |

### 1.3 OS primitives and zero-copy buffers

| Provider | Capability | Test command / case | Status |
|---|---|---|---|
| `std.os` epoll/eventfd | invalid fd/args/error codes, out-of-range event indices, huge timeout clamp on ready fd, EAGAIN drain | `provider_security_smoke.py` (`os security`) | PASS |
| `std.os` file/stat/path | embedded NUL and >4096 path rejection (`EINVAL`/`ENAMETOOLONG`), empty/missing path `ENOENT`, valid file roundtrip | `os security` | PASS |
| `std.os` sockets | invalid fd/domain/IP/port/backlog/shutdown errors, clamped listen backlog, EAGAIN accept | `os security`, `eagain io` | PASS |
| `std.os` bytes/zero-copy | malformed handles (0/-1/forged/freed at zero-copy boundary), off/len overflow, `len==0` no-syscall/errno-preserving rule, buffer unchanged on errors, no OOB | `os security` | PASS |
| `std.os` io_uring raw/high-level | invalid entries 0/4097, forged/stale handles, invalid prep args (fd/buf/len/poll mask/accept flags/connect IP/port/NUL), submit/peek/result/user_data/destroy | `os security`, `provider_conformance_smoke.py`; existing `make io-uring-*-test` | PASS (SKIP-IF-UNAVAILABLE; verified on host) |
| `std.os` kqueue/IOCP stubs | Linux stub contract returns `-1`/`false`/`0`/`""` with `ENOSYS`; handle/event getters safe defaults | `os security` | EXPECTED ENOSYS (Linux); target real path UNVERIFIED |
| `std.os` timer (`std.async.timer_*`) | invalid/closed timer handles return `-1`; negative delay/interval clamp; double close safe | `os security`, `lifecycle` | PASS |
| Core `bytes` bounds | valid-handle index/offset/length/overflow checks, clamping slice, copy/xor/truncate/reserve/set_len bounds | `os security` | PASS |
| Core `bytes` sentinel handles | `0`/`-1` handled with documented fallbacks (both backends); forged/stale interpreter handles rejected by liveness table | `os security` | PASS for sentinel/interpreter; native direct-bytes forged test gap noted below |
| `std.anio` | loop/timer adapter, tombstone stale-loop rejection, double free | existing `make anio-adapter-test`; `provider_conformance_smoke.py` (`cross-thread wakeup`) | PASS |
| `std.anio` cross-thread wakeup | worker thread `loop_stop` wakes blocking `poll` via eventfd (native) and returns promptly | `provider_conformance_smoke.py` (`cross-thread wakeup`, interpreter + native) | PASS |
| `std.backend` selection | default values, `is(...)`, unknown provider returns `""`/false | `provider_conformance_smoke.py` (`backend selection`) | PASS |

### 1.4 Provider selection, config and fallback

| Capability | Test command / case | Status |
|---|---|---|
| default `async=epoll` on Linux | `provider_conformance_smoke.py` (`default provider`) | PASS |
| env `ANLANG_ASYNC_BACKEND=io_uring` (or explicit skip errno) | `io_uring provider` / `io_uring skipped` | PASS / explicit SKIP |
| unknown provider `foo` -> `EINVAL`, reserved `kqueue`/`iocp` -> `ENOSYS`, no silent fallback | `unknown provider`, `reserved provider` | PASS |
| env overrides `.conf`; empty env falls back to config; missing config falls back to default | `env overrides config`, `empty env uses config`, `missing config fallback` | PASS |
| malformed config: comments, no-`=`, overlong line, unknown key, duplicate last-wins, inline comment | `malformed config duplicate` | PASS |
| synchronous `std.net` blocking path unaffected by `epoll`/`io_uring` async selection | `blocking net fallback` with `ANLANG_ASYNC_BACKEND=epoll`, `ANLANG_NET_BACKEND=posix` | PASS |
| invalid `net`/`async` provider fails `std.net` TCP explicitly (`EINVAL`; reserved `kqueue`/`iocp` `ENOSYS`), no silent fallback; `net=anio` still validates `async` | `provider_conformance_smoke.py` (`net anio async unknown`/`kqueue`/`iocp`/`valid`), `tests/net_anio_smoke.py` provider matrix | PASS |
| `crypto` backend selection: unknown name fails closed with `EINVAL` across digest/HMAC/RNG/AEAD/KDF/Ed25519, no silent OpenSSL fallback; pure `ct_equal` unaffected | `provider_conformance_smoke.py` (`crypto backend unknown`, interpreter + native ASan/LSan), `make crypto-test` | PASS |
| `std.fs` async file provider selection: default/`threadpool` succeeds; reserved `io_uring` -> `0` + `ENOSYS`; unknown -> `0` + `EINVAL`, no silent fallback | `provider_conformance_smoke.py` (`fs async provider ...`), `tests/fs_async_smoke.py` (`make fs-async-test`) | PASS |
| epoll vs io_uring deterministic differential over loopback + timers (fixed seed) | `provider_security_smoke.py` (`provider differential epoll/io_uring`) | PASS (io_uring SKIP-IF-UNAVAILABLE) |
| duplicate `std.async.add` of an active handle returns `false` + `EEXIST` and preserves the original registration/mask (`epoll`, `io_uring`, `anio`) | `provider_conformance_smoke.py` (`lifecycle epoll` / `lifecycle io_uring` / `lifecycle edge epoll` / `lifecycle edge io_uring` / `lifecycle edge anio`), `tests/async_anio_smoke.py` (`make async-anio-test`), `tests/async_smoke.py` (`make async-test`) | PASS |
| `std.async` lifecycle edges across `epoll`/`io_uring`/`anio`: unregistered/repeated `remove` `false`+`ENOENT`, duplicate `add` preserves mask, closed registered handle dropped on next `wait` (io_uring stale poll slot pruned, fresh timer add succeeds), loop close invalidates only that loop, double timer close, negative timer delay clamp | `provider_conformance_smoke.py` (`lifecycle edge epoll` / `lifecycle edge io_uring` / `lifecycle edge anio`) | PASS (io_uring SKIP-IF-UNAVAILABLE) |
| `std.sched` cancel/deadline timeout across `epoll`/`io_uring`/`anio`: waiting timer cancel + double cancel/release `false`, deadline expiry `err_timeout()==110`, stale scheduler handle after `free` | `provider_conformance_smoke.py` (`cancel timeout epoll` / `cancel timeout io_uring` / `cancel timeout anio`), `tests/async_anio_smoke.py` | PASS (io_uring SKIP-IF-UNAVAILABLE) |
| TLS backend selection: `ANLANG_TLS_BACKEND=mbedtls` fails closed (`errno=ENOSYS`, `last_error()==2`), unknown name fails `errno=EINVAL` with `last_error()==2`, env overrides config, no silent OpenSSL fallback; covers connect/listen/listen_alpn/client_new/server_ctx_new/X.509 parse/verify | `provider_conformance_smoke.py` (`tls backend mbedtls` / `tls backend unknown` / config precedence), `tests/tls_smoke.py` (`make tls-test`, interpreter + native) | PASS |
| fixed-seed fuzz-lite interpreter/native differential (parsers, handles, bounds, paths) | `provider_security_smoke.py` (`fuzz-lite differential`, seed `0x5eed1234`) | PASS |

## 2. Performance sanity gate

`tests/provider_perf_smoke.py` builds one native `-O2` binary and runs
fixed-size deterministic workloads once per available async provider. It is a
pathological-regression guard, not a microbenchmark SLA: each workload has a
3,000,000,000 ns (3 s) ceiling while typical values are tens to hundreds of
microseconds, and deterministic checksums/counts must match exactly. Timings
are printed for visibility only; there are no tight wall-clock assertions.

| Workload | Size | Deterministic check | Threshold | Status |
|---|---|---|---|---|
| `loop_ready` (repeated `wait(0)` + ready handle/event validation on a ready timer) | 500 waits | ready count == 500; timer read/remove/close succeed | 3 s per provider | PASS (`epoll`; `io_uring` PASS/SKIP-IF-UNAVAILABLE) |
| `bytes_ops` (`set_u8`/`get_u8` over a 256-byte bytes handle) | 20,000 iterations | exact checksum and length 256 | 3 s | PASS |
| `string_ops` (`str.repeat` + `byte_at` scan over 2048-byte string) | 20,000 iterations | exact checksum and length 2048 | 3 s | PASS |
| `containers` (`std.vec` push + `get_or` sum) | 4,000 push + 4,000 reads | exact checksum and length 4,000 | 3 s | PASS |

The suite also enforces a 30 s subprocess timeout, so hangs fail hard. Sanitizer
coverage for the non-timing paths comes from the conformance/security suites
(ASan/LSan preload) and existing `make sanitize`; performance numbers are
measured without ASan preload to stay representative and stable.

## 3. Known gaps and unsupported semantics

- **Observability-only provider keys.** Per the 1.0 matrix in
  [OS_BACKENDS.md](OS_BACKENDS.md), `json`/`map`/`set`/`vec`/`coro` are
  native-only keys whose configured names are exposed by `std.backend`
  (`backends_smoke.py`), not dispatch switches with separate failure semantics;
  only the runtime-dispatched providers (`crypto`/`regex`/`zlib`/`tls`/`net`/
  `async` and the env-only `fs_async`) are required to fail closed.
- **`kqueue`/IOCP real paths are unverified.** The runtime primitives exist
  behind compile guards, but Linux CI only exercises the `ENOSYS` stubs and
  `make kqueue-compile-guard`. `std.async` providers `kqueue`/`iocp` are not
  wired in and return `ENOSYS` on Linux; no macOS/BSD/Windows runner is
  configured, so cells are marked UNVERIFIED rather than passed.
- **`std.async` cross-thread wakeup/stop scope.** Loops remain single-thread
  objects with a bounded per-thread generation table (64 slots, handle
  `(generation << 32) | (slot + 1)`, `0` invalid). Explicit cross-thread
  wake/stop is available through process-wide bounded wake handles
  (`std.async.wake_new`/`wake`/`stop`/`stopped`/`wake_close` backed by
  eventfd; `anio` returns `ENOSYS`, covered by `make async-wakeup-test`);
  callbacks are still not dispatched across threads, and `std.net`/timer
  handles keep thread-local liveness lists and are not shareable. `std.anio`
  retains its own `loop_stop` (eventfd) cross-thread wakeup path.
- **1.0 explicit rejections / post-1.0.** `async/await`, preemptive
  cancellation, cross-thread I/O handles, mbedTLS TLS, TLS-over-loop,
  OCSP/CRL/CT, `kqueue`/IOCP `std.async` providers, io_uring async file,
  zero-copy async spans/iov, async DNS/UDP/Unix providerization and
  per-instance provider injection are rejected or deferred (see
  [OS_BACKENDS.md](OS_BACKENDS.md) §7.1). Duplicate `async.add` is frozen as
  `false` + `EEXIST` across `epoll`/`io_uring`/`anio`.
- **`std.net` TCP provider selection and scope.** `net=anio` or `async=anio`
  selects the anio TCP bridge (`std.anio_tcp`/`std.anio_op_tcp`); `posix` with
  `async=epoll`/`io_uring` keeps the blocking/poll fallback; unknown `net` or
  `async` providers fail TCP operations explicitly (`EINVAL`, reserved
  `kqueue`/`iocp` `ENOSYS`) with no silent fallback. UDP and Unix-domain socket
  paths remain on the C runtime, and the anio TCP bridge is IPv4-only with a
  private loop per synchronous call.
- **Direct Core `bytes.*` forged positive handles.** Sentinel/negative handles
  (`0`/`-1`) are rejected in both backends, the interpreter rejects stale and
  forged handles via its live table, and the `std.os` zero-copy boundary
  validates handle liveness + range on both backends; arbitrary forged positive
  pointer values passed directly to native `bytes.*` builtins are not a
  supported input and remain a known hardening gap (treat `bytes` handles as
  runtime-owned, like raw-pointer surfaces).
- **Unsafe raw io_uring buffers.** `io_uring_prep_read/write` take a raw `u64`
  buffer address at the explicit `unsafe` boundary; callers must keep buffers
  alive/aligned until completion. The safe `bytes` zero-copy wrappers are
  synchronous and do not expose asynchronous buffer-span/iov operations yet.
- **RFC anio#6 section 5 capability gaps.** The vendored `std.anio` snapshot
  exposes the op-id/completion-queue/cancel/deadline model, and `std.sched`
  drives it when the `anio` async provider is selected (`make async-anio-test`);
  zero-copy async spans, async DNS, TLS transport hooks and async UDP remain
  out of scope for this gate. `std.sched` keeps a cooperative fallback path for
  `epoll`/`io_uring`, `std.async` provides readiness + timers, and synchronous
  `std.net` covers blocking TCP/UDP.
- **Event mask/error mapping nuance.** `std.async` maps error/hangup to the
  read bit (`1`) per its public API; `std.os.epoll_event_events` exposes a
  distinct error bit (`4`). Both are documented in [STDLIB.md](STDLIB.md).
  `std.async.add` rejects masks outside `1..3` with `EINVAL` consistently on
  all providers (epoll, io_uring and anio).

## 4. Security notes

- **Opaque handles and liveness.** `std.async` loops use a bounded 64-slot
  per-thread table with generation encoding; stale/forged/closed handles are
  rejected with `EBADF` before any dereference (and `close` is idempotent).
  The `anio` provider validates loops via `bytes.is_live` + length/marker/
  tombstone checks before calling `std.anio`, and maps handles through the
  liveness-checked `std.net.fd` / `std.async.timer_fd` capabilities.
  `std.net` and timer handles use thread-local live lists checked before
  dereference. Closed registered handles are pruned from the `io_uring`
  provider's registry before each `add`/`wait`, so pending polls for closed
  handles are dropped and cannot block a fresh handle with `EEXIST` or deliver
  stale readiness. `std.os` io_uring rings and kqueue/IOCP tables use bounded
  64-slot generation tables; `0`/negative handles never access memory.
- **Ranges and overflow.** Path/stat APIs copy into a bounded 4096-byte buffer
  and reject embedded NUL (`EINVAL`) and overlong paths (`ENAMETOOLONG`).
  I/O lengths are capped (16 MiB for `std.os` read/recv and raw io_uring
  buffer ops; 1 MiB for `std.net`/UDP recv) and range checks use subtraction
  (`off <= len && n <= len - off`) so `u64` index/length overflows do not wrap
  into memory accesses. Zero-copy APIs validate the bytes handle, then range,
  then `len == 0` (no syscall, errno preserved), then `fd < 0`.
- **Explicit error codes.** Invalid/stale handles return `EBADF`; invalid
  arguments/masks/indices return `EINVAL`; nonblocking resource exhaustion or
  queue backpressure returns `EAGAIN`; unsupported platform stubs return
  `ENOSYS`; handle-table exhaustion returns `EMFILE`. Failures return
  deterministic sentinels (`false`, `-1`, `0`, `""`, fallback) and preserve
  `errno` where documented.
- **No out-of-bounds access.** Negative fixtures cover forged handles, stale
  loop reuse, stale closed sockets/timers, out-of-range event/peek indices,
  bytes offsets/lengths including `U64_MAX`, path NUL/overlong inputs, invalid
  fd/domain/IP/port values and io_uring prep misuse. Native fixtures run with
  ASan/LSan preload and fail on any sanitizer report; existing `make sanitize`
  covers the runtime with ASan+UBSan. io_uring mmap'd ring memory is not
  ASan-instrumented, so wrapper offset/entry bounds checks remain the defense.
- **Deterministic differential testing.** The fuzz-lite suite uses a fixed seed
  (`0x5eed1234`) and compares interpreter vs native outputs over randomized
  parser inputs, malformed handles/indices/lengths, bytes bounds and paths; the
  provider differential compares `epoll` vs `io_uring` deterministic loopback +
  timer steps. Fixed seed means any failure is reproducible.

## 5. Verification commands

```sh
make -j4
make provider-conformance-test   # conformance + security/fuzz + perf sanity
make test                        # compiler/validator/stdlib suite
make sync-test                   # docs/skills/MCP/Makefile sync gate
make consistency-test            # interpreter/native + ASan/LSAN check

# related existing gates
make provider-test
make async-test && make async-timer-test && make async-provider-test
make os-test && make os-net-test && make os-fd-test && make os-meta-test
make os-zero-copy-test
make io-uring-test && make io-uring-ring-test && make io-uring-ops-test
make io-uring-sock-test
make kqueue-stub-test && make iocp-stub-test && make iocp-overlapped-stub-test && make win-iocp-test
make kqueue-compile-guard
make sanitize
```


### anio provider scope

`make async-anio-test` verifies the `anio` provider on Linux for `std.async`
loop/readiness/timerfd registration and `std.sched` op-token deadlines,
cancellation and echo. `make net-anio-test` verifies the `std.net` TCP bridge
(`std.anio_tcp`/`std.anio_op_tcp`), provider selection/fallback and
deadline/cancel/error mapping. Both use the minimal documented `std.net.fd` and
`std.async.timer_fd` capabilities; handles without an fd mapping (such as
`std.tls` handles) fail explicitly with `EBADF`, and `std.async` timers remain
timerfd-based. See [ASYNC_ANIO_MIGRATION.md](ASYNC_ANIO_MIGRATION.md).
