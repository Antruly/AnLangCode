# AnLang Backend Provider Selection

AnLang's upper-level standard-library ABI stays fixed; implementations under it are replaceable.

## Configuration

Priority: environment variable > `.anlode/backends.conf` > built-in default.
`ANLANG_BACKENDS_FILE=/path/to/backends.conf` selects an explicit config file.

| Provider | Env var | Default | Available now | Future/replacement |
|---|---|---|---|---|
| json | `ANLANG_JSON_BACKEND` | `native` | `native` (pure AnLang SIMD DOM + validate) | community providers |
| crypto | `ANLANG_CRYPTO_BACKEND` | `openssl` | `openssl` (dlopen libcrypto), `mbedtls` (vendored subset: SHA/HMAC/PBKDF2/CSPRNG/AES-GCM/ChaCha20-Poly1305, plus bundled RFC 8032 Ed25519 / RFC 7748 X25519 on vendored SHA-512); unknown names fail closed with `EINVAL` (no silent OpenSSL fallback; provider-backed APIs return fallback/empty/`0`/`false`), pure `ct_equal`/PEM helpers stay provider-independent (`make crypto-test`, `make provider-conformance-test`) | community providers |
| regex | `ANLANG_REGEX_BACKEND` | `posix` | `posix` (POSIX ERE); `compile_result`/`match_span`/`matches_span` return explicit errno result enums alongside legacy APIs; reserved `pcre2`/`native` fail closed with `ENOSYS`, unknown names with `EINVAL`, Windows `posix` fails with `ENOSYS` (`make regex-test`, `make provider-conformance-test`) | pcre2/native |
| zlib | `ANLANG_ZLIB_BACKEND` | `zlib` | `zlib` (system libz); `*_result` APIs return explicit errno result enums (`EINVAL`/`EFBIG`/`ENOMEM`/`EIO`), legacy APIs keep fallback/empty-string plus errno; reserved `miniz` fails closed with `ENOSYS`, unknown names with `EINVAL` (`make zlib-test`, `make provider-conformance-test`) | miniz/community |
| tls | `ANLANG_TLS_BACKEND` | `openssl` | `openssl` (Linux runtime dlopen; Windows returns `ENOSYS`); `mbedtls` is a reserved name and fails closed (`ENOSYS` + `tls.last_error()==2`), unknown names fail with `EINVAL`, never a silent OpenSSL fallback (`make tls-test`, `make provider-conformance-test`) | `mbedtls` TLS (post-1.0) |
| map | `ANLANG_MAP_BACKEND` | `native` | `native` (`std.map`, open-addressing hash table) | third-party |
| set | `ANLANG_SET_BACKEND` | `native` | `native` (`std.set`, open-addressing hash table) | third-party |
| vec | `ANLANG_VEC_BACKEND` | `native` | `native` (`std.vec`) | community |
| net | `ANLANG_NET_BACKEND` | `posix` | `posix` (`std.net` TCP + poll fallback), `anio` (`std.net` TCP delegated to `std.anio_tcp`/`std.anio_op_tcp` when `net=anio` or `async=anio`; `make net-anio-test`); both `net` and `async` are validated even for `net=anio`, so unknown/reserved names fail TCP explicitly with `EINVAL`/`ENOSYS` (`make provider-conformance-test`) | future async/community |
| async | `ANLANG_ASYNC_BACKEND` | `epoll` (Linux) | `epoll` platform loop; optional `io_uring` provider on Linux; optional `anio` provider backed by the vendored pure-AnLang `std.anio` epoll loop/op model (loop/ready/timer registration via `std.net.fd` and `std.async.timer_fd`, `std.sched` op tokens/deadlines; `make async-anio-test`); `kqueue` (BSD/macOS) and IOCP (Windows) runtime primitives behind compile guards, Linux stub-verified with real-platform paths unverified ([design](OS_BACKENDS.md)); duplicate `add` of an active handle returns `false` + `EEXIST` consistently on `epoll`/`io_uring`/`anio` | `kqueue` / IOCP `std.async` providers (still return `ENOSYS` when unavailable) |
| fs_async | `ANLANG_FS_ASYNC_BACKEND` | `threadpool` | `threadpool` (`std.fs` async worker pool, env-only selection); reserved `io_uring` returns `0` + `ENOSYS`, unknown names return `0` + `EINVAL`, never a silent fallback (`make fs-async-test`, `make provider-conformance-test`) | Linux `io_uring` async file provider |
| coro | `ANLANG_CORO_BACKEND` | `native` | `native` stackless state runtime (observability-only key per [OS_BACKENDS.md](OS_BACKENDS.md) 1.0 matrix) | compiler-lowered coroutine providers |

The `std.backend` module exposes `selected(provider)` and `is(provider, name)` so application
and library code can inspect the active provider. `std.json` uses the pure
AnLang SIMD DOM/validator (`native`), checked by `tests/json_native_parity.py`.

## Safe-provider contract

1. User-facing API remains anlang-native (`std.json`, `std.regex`, `std.zlib`, `std.crypto`, `std.map`, ...).
2. Never expose raw C pointers; use opaque i64 handles or strings/values.
3. Failures return explicit fallback/result values; no unchecked exceptions/aborts across FFI.
4. Bounded sizes on input/output (e.g. zlib `max_out`, crypto random cap).
5. Explicit free functions for handles; runtime validates magic before release.
6. Every provider must pass the dual-backend interpreter/native smoke tests plus sanitizer/C17/mcp/sync suites.

## Containers

`std.map` / `std.set` / `std.vec` are the container abstraction layer. The provider keys `map`,
`set`, and `vec` are reserved so a future implementation can replace the current anlang-native
the current open-addressing hash-table containers with a third-party implementation without changing
the upper API, error semantics, or tests.

## Architecture: AnLang is the abstraction layer

AnLang standard-library modules are thin, safe abstraction layers: they define
the public types, effect annotations, result/fallback semantics, bounds checks,
memory/lifetime rules, and backend-selection contract. They do not hard-code a
single implementation.

Concrete engines sit below that abstraction as replaceable provider adapters:

- JSON: pure AnLang SIMD DOM/iterate validator (`native`)
- crypto/TLS: `openssl` (runtime dlopen) or vendored `mbedtls` subset for crypto (unknown crypto names fail closed with `EINVAL`, no silent OpenSSL fallback); TLS/X.509 is OpenSSL-only and fails closed with `ENOSYS`/`EINVAL` for other configured names
- regex: POSIX ERE (`posix`)
- compression: system `zlib`
- network: POSIX sockets (`posix` default blocking/poll fallback; `anio` delegates `std.net` TCP to the vendored `std.anio_tcp`/`std.anio_op_tcp` op model with stable op tokens/deadlines, keeping UDP/Unix on the runtime path)
- async readiness: platform-native loop (`epoll` default on Linux; optional `io_uring` provider on Linux; optional `anio` provider implemented in AnLang over the vendored `std.anio` loop with stable handle tokens and `std.sched` op deadlines; `kqueue` (BSD/macOS) and IOCP (Windows) runtime primitives implemented behind compile guards, Linux stub-verified, real-platform paths not verified; `std.async` providers `kqueue`/`iocp` still return `ENOSYS` when unavailable; see [platform backend design](OS_BACKENDS.md) and [anio migration](ASYNC_ANIO_MIGRATION.md))
- containers: `map`/`set`/`vec` native AnLang implementations, replaceable later

Upper AnLang code only sees the abstraction layer; providers can be swapped via
`ANLANG_<PROVIDER>_BACKEND` or `.anlode/backends.conf`, and each provider must
uphold the safety contract (opaque handles, explicit fallback/result, bounded
sizes, sanitizer/dual-backend tests).

## Conformance gate

Run `make provider-test` to execute all provider smoke tests plus malformed-config/unknown-provider fallback checks. CI runs this gate with sanitizer/C17/mcp/sync suites.

Run `make provider-conformance-test` for the async/net/OS conformance, security/fuzz-lite and performance sanity gate (handle lifecycle, level-triggered readiness, EAGAIN/short IO/partial writes, timeouts, multiple loops, cross-thread wakeup, malformed handles/indices/lengths/buffers, fixed-seed differential and bounded micro-workload thresholds). The provider x capability matrix, known gaps and security notes live in [CONFORMANCE.md](CONFORMANCE.md).
