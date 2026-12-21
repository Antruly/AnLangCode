# AnLang Public API Index

The canonical standard-library API reference is [STDLIB.md](STDLIB.md)
(byte-identical copy at `anlang/docs/STDLIB.md`). Provider configuration and
selection rules are documented in [BACKENDS.md](BACKENDS.md), with conformance
coverage in [CONFORMANCE.md](CONFORMANCE.md).

## `std.net` TCP provider surface

- Public entry points: `tcp_connect`, `tcp_listen`, `tcp_accept`, `local_port`,
  `send`, `recv_or`, `recv`, `wait_read`, `wait_write`, `close`, `fd`.
- Provider selection:
  - `ANLANG_NET_BACKEND=anio` or `ANLANG_ASYNC_BACKEND=anio` (or
    `net=anio`/`async=anio` in `.anlode/backends.conf` / `ANLANG_BACKENDS_FILE`)
    selects the anio TCP transport backed by `std.anio_tcp` and
    `std.anio_op_tcp`;
  - `net=posix` with `async=epoll` or `async=io_uring` keeps the C runtime
    blocking/poll fallback;
  - unknown `net`/`async` providers fail TCP calls explicitly with
    `errno=EINVAL` (reserved `kqueue`/`iocp` use `errno=ENOSYS`), with no
    silent fallback.
- anio path contract: stable op tokens per call, relative deadlines clamped to
  1,000,000 ms, `err_timeout() == 110` (`ETIMEDOUT`) mapping, `tcp_accept`
  timeout `0` polls once and cancels the pending op, and returned nonblocking
  fds are wrapped so `std.net` handle liveness, error sentinels (`0`, `-1`,
  `false`, fallback) and `fd(h)`/`close(h)` semantics stay unchanged.
- UDP and Unix-domain sockets remain on the C runtime path.

See [ASYNC_ANIO_MIGRATION.md](ASYNC_ANIO_MIGRATION.md) for the complete mapping
and verification matrix (`make net-anio-test`, `make async-anio-test`,
`make provider-conformance-test`).
