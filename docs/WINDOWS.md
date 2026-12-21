# Windows build and runtime status

Status date: 2026-12-21. This document tracks the Windows adaptation slice:
building `anlangc.exe` with MinGW-w64, running it on Windows 10, and the current
`std.os` / runtime platform matrix. Anything not listed as verified below is
explicitly marked **unverified**. Raw guest output and the exact commands are in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md); the verification programs live in
`tests/win32/`.

## Summary

- The C compiler sources and runtime build for Windows (`x86_64`) with
  MinGW-w64 into `build-win/anlangc.exe` (PE32+, console, imports only
  `KERNEL32.dll`, `msvcrt.dll`, `ADVAPI32.dll`, `WS2_32.dll`).
- Verified on a real Windows 10 10.0.19045.2965 guest: `anlangc.exe --version`,
  `anlangc.exe check/run`, imports, `std.os` file/stat/pipe/dup/dup2/fcntl and
  socket primitives (including `std.os` loopback TCP and `std.net` loopback
  TCP), `std.crypto` (bundled mbedTLS SHA-256 vector, HMAC, SHA-512, PBKDF2,
  random bytes; new AES-GCM/ChaCha20-Poly1305/HKDF builtins compile against the
  same vendored mbedTLS subset, not re-verified in the Windows VM in this slice), `std.zlib` compress/decompress, `std.process`/`std.env`/`std.time`,
  `std.fs` file/dir/walk/realpath/symlink operations, and existing interpreter
  examples and test cases.
- Native code generation (`anlangc build` / `native-run`) is **not** ported yet:
  `emit-llvm` still writes `target triple = "x86_64-pc-linux-gnu"`, the driver
  expects Linux clang/link arguments, and the Windows 10 guest has no compiler
  toolchain (`anlangc build` fails with `spawn 'clang' failed: No such file or
  directory`, exit `127`). Native Windows linking is unverified.
- Unsupported primitives fail explicitly with `errno = ENOSYS` (AnLang/Linux
  numbering: `38`), never with silent success. Verified on Windows 10 for
  `std.os` epoll/eventfd/io_uring/mmap_shared/munmap/kqueue primitives,
  `std.async` `new`/`timer_new`, `std.tls` `connect`/`send`, and `std.regex`
  `compile`/`match`.
- IOCP basic lifecycle is verified on Windows 10 (`iocp_create`,
  `iocp_wait` timeout, socket `iocp_associate`, `iocp_close`). `os.iocp_post`
  and `os.iocp_cancel` are implemented behind `_WIN32` and verified on Linux by
  `make win-iocp-test` (imports/check/LLVM lowering, ENOSYS stubs and negative
  type/effect/arity cases); `tests/win32/winverify_iocp_post_cancel.anl` passes
  under Wine 10.0 as a host pre-check, but the Windows 10 VM path for
  post/cancel was not run in this slice and is **unverified**. Overlapped
  recv/send/accept/connect and the `std.async` IOCP provider remain unverified.

## Build

### Cross-compile from Linux (verified)

```sh
# MinGW-w64 GCC/AR on PATH; output: build-win/anlangc.exe, libanlangrt.a
make -f Makefile.win CC=x86_64-w64-mingw32-gcc AR=x86_64-w64-mingw32-ar
```

`Makefile.win` defaults to `x86_64-w64-mingw32-gcc` /
`x86_64-w64-mingw32-ar`, compiles the compiler library, `src/main.c`, all
runtime units, and the bundled mbedTLS sources, then links with:

- static runtime libs (`-static`), `-lws2_32` (Winsock), `-ladvapi32`
  (mbedTLS entropy on Windows), `-lz` (zlib), `-lm`, `-lpthread`
  (MinGW winpthreads, linked statically);
- `-D__USE_MINGW_ANSI_STDIO=1` so `%zu`/`%lld` formatting works through
  MinGW's ANSI stdio implementation;
- `-Wl,--stack,16777216`: the import resolver currently keeps large
  `imp_ctx`/`imp_rew` tables on the stack (roughly 1 MiB per frame), which
  overflows the default 1 MiB Windows stack. Raising the PE stack reserve is a
  first-slice workaround; see "Remaining work" for the heap refactor.

The 2026-12-21 verification built with a portable MinGW-w64 GCC 16
(`x86_64-w64-mingw32-gcc-16-posix`, posix threads) cross-compiler prefix with
zlib and winpthreads (`build-win/anlangc.exe`: 6,572,839 bytes, 18 sections,
imports `ADVAPI32.dll`, `KERNEL32.dll`, `msvcrt.dll`, `WS2_32.dll`). An earlier
slice also built with MinGW-w64 GCC 8.1.0 (`x86_64-posix-seh`).

The compiler library list in `Makefile.win` must track the POSIX `Makefile`:
this change adds `src/abi/dual_abi.c`, which is required for the `.anh`/`.anlo`
dual-ABI symbols (`anl_dual_*`). Without it the Windows link fails with
undefined references from `main.c` and `anl_imports.c`.

The Windows 10 guest VM has no compiler toolchain installed (probe: `cl`,
`clang`, `gcc`, `g++`, `cmake`, `ninja`, `make`, `git`, `zig`, `link`,
`mingw32-make` all missing; only the Python WindowsApps stub is present). The
validated flow is therefore: cross-compile on Linux, copy via the share, run on
Windows.

### Native MinGW-w64 on Windows (unverified)

The same `Makefile.win` is intended to work in an MSYS2/MinGW-w64 shell:

```sh
make -f Makefile.win CC=gcc AR=ar
```

This native build path was not exercised in this slice. MSVC is not supported
yet (no project file; many C sources use GCC/Clang extensions such as
`__int128`, `__atomic` builtins, `_Thread_local`).

### CI notes

CI currently runs Linux jobs only; there is no Windows build or VM job yet.
Adding a Linux cross-compile job (`gcc-mingw-w64-x86-64` plus Windows zlib)
and/or an MSYS2 native job remains on the task list.

## Verified Windows evidence

Raw guest transcript, commands and test-program inventory:
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md). The Windows 10 VM run on
2026-12-21 produced:

- `ver` -> `Microsoft Windows [Version 10.0.19045.2965]`
- `anlangc.exe --version` -> `anlangc 0.1.0` (exit `0`)
- `anlangc.exe run examples/hello/hello.anl` -> `Hello, World!` / `0`
- `anlangc.exe check examples/hello/hello.anl` -> `check ok: example.hello`
- `tests/win32/winverify_os.anl`: mkdir/open/append/write/read/seek/fstat/stat/
  rename/unlink/rmdir, `ENOENT == 2`, pipe/dup/dup2 raw-fd alias, fcntl
  cloexec + `ENOSYS` unknown command, socket create/bind/listen/dgram/reuseaddr/
  socket_error, invalid-domain `EAFNOSUPPORT`; exit `0`
- `tests/win32/winverify_os_socket.anl`: `std.os` loopback TCP
  (`connect_v4` -> `EINPROGRESS` then `socket_error == 0`, `accept`, `send`,
  `recv`, `shutdown`, close) exchanging `os-ping`/`os-pong`; exit `0`
- `tests/win32/winverify_net.anl`: `std.net` loopback listen/connect/accept/
  send/recv exchanging `ping`/`pong`; exit `0`
- `tests/win32/winverify_crypto.anl`: SHA-256 of `"abc"` ->
  `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`, SHA-256
  of `""`, HMAC-SHA-256 known vector, SHA-512 of `"abc"`, PBKDF2-SHA-256 known
  vector, 16-byte random output, and zlib compress/decompress round-trip; exit `0`
- `tests/win32/winverify_unsupported.anl`: each unsupported primitive returns
  `-1`/`false`/`0` with `errno == ENOSYS` (`38`); exit `0`
- `tests/win32/winverify_iocp.anl`: `iocp_create`, `iocp_wait(0)` timeout `0`,
  socket `iocp_associate` true, regular-file associate false with `EINVAL`
  (file opened without `FILE_FLAG_OVERLAPPED`), bad-handle associate false with
  `EBADF`, `iocp_close` true then repeated close false; exit `0`
- `tests/win32/winverify_misc.anl`: `std.time` unix/monotonic/sleep/ISO-8601,
  `std.process` pid/cwd/`run_command` exit codes `0` and `7`, `std.env`
  set/get/has/unset/get_or, `std.fs` write/append/read/exists/size/kind/mtime/
  mode/rename/remove/mkdir/rmdir/list_dir/walk/realpath, and symlink creation
  (elevated Administrator console: `kind == 3`, remove succeeds); exit `0`
- Existing interpreter programs: `examples/stdlib/demo.anl`,
  `examples/stdlib/coverage.anl`, `examples/advanced/demo.anl`,
  `tests/cases/fnvalues_apply.anl`, `tests/cases/fnvalues_fold.anl`,
  `tests/cases/dual_abi_parity.anl`, `tests/cases/generics_parity_container.anl`
  all exit `0`
- `emit-llvm` prints `target triple = "x86_64-pc-linux-gnu"`; `build` fails
  with `anlangc: spawn 'clang' failed: No such file or directory` (exit `127`).

### Host-side pre-checks (Wine 10.0 on Linux)

`wine build-win/anlangc.exe ...` was used as a fast pre-check; Wine is not
counted as Windows validation. For `winverify_os`, `winverify_os_socket`,
`winverify_net`, `winverify_crypto`, `winverify_unsupported`, and
`winverify_iocp`, the Wine output matched the Windows 10 VM output line for
line. (`winverify_misc` differs only in the host path shown by `process.cwd`
and the Wine symlink probe, which is not representative of Windows.)
`tests/win32/winverify_iocp_post_cancel.anl` (new in this slice) passed its
self-asserting post/cancel checks under Wine 10.0 (exit `0`, raw output in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md)), but was not run in the Windows 10
VM; its VM path remains unverified.

### Linux regression checks (2026-12-21)

The Linux build and suites still pass after the portability and runtime fixes:

```text
make -j4                    -> ok
make test                   -> anlangc tests: 24 run, 0 failed, version 0.1.0
make sync-test              -> sync check ok: 18 MCP tools, 7 resources, 58 stdlib modules
make consistency-test       -> consistency ok: 7 programs
```

## Windows `std.os` matrix

| Area | Windows status | Notes |
|---|---|---|
| `read`/`write` | Verified | File and pipe handles read/written through Win32 `ReadFile`/`WriteFile` and Winsock `recv`/`send` on table handles |
| `read_into`/`write_from`/`recv_into`/`send_from` | Unverified on Windows | Compiled but not exercised by the Windows VM programs; same handle/SOCKET paths as `read`/`write`/`recv`/`send` |
| `file_open_read`/`write`/`append`, `seek` | Verified | `CreateFileA`/`SetFilePointerEx`; append seeks to end on open |
| `stat_size/mode/mtime/kind`, `fstat_size/mode/mtime/kind` | Verified | Mode synthesized: files `0644`/`0444`, dirs `0755`/`0555` from read-only attribute; reparse point kind 3 |
| `rename`/`unlink`/`mkdir`/`rmdir`/`symlink` | Verified | `MoveFileExA`/`DeleteFileA`/`CreateDirectoryA`/`RemoveDirectoryA`/`CreateSymbolicLinkA`; symlink creation verified from an elevated Administrator console (`std.fs.symlink`, kind 3); non-elevated privilege rules not tested |
| `pipe`/`pipe_write`/`dup`/`dup2`/`fd_close` | Verified | `CreatePipe`, `DuplicateHandle`/`WSADuplicateSocketA`; 64-slot handle table; `dup2(old, 60)` raw-fd alias and cloexec bit verified; `fd_close(-1)` false |
| `fd_set_nonblock`, `fd_set_cloexec`, `fd_get_cloexec`, `fcntl` | Partial (verified subset) | `F_GETFD`/`F_SETFD` (`fd_get_cloexec` = 1 after `fd_set_cloexec`/`dup2`), `fd_set_nonblock` true, unknown command `999` returns `-1`/`ENOSYS`; `F_GETFL`/`F_SETFL` flag round-trip not asserted on Windows |
| `socket_stream`/`socket_dgram`/`bind_v4`/`listen`/`accept`/`connect_v4`/`send`/`recv`/`local_port`/`set_reuseaddr`/`socket_error`/`shutdown` | Verified | Winsock 2.2; `std.os` loopback TCP (`connect_v4` returns `-1`/`EINPROGRESS`, then `accept`/`send`/`recv`/`shutdown`) verified on VM; `af_inet6`/`af_unix` domain mapping not exercised; `recv_into`/`send_from` unverified |
| `process.run/pid/cwd`, `time.*`, `env.*` | Verified | `process.run` returns the command exit code (`0`, `7` verified); `process.cwd` returns forward-slash path; `time.monotonic_ns`/`sleep_ms`/`iso8601_utc` verified; `env.set/get/has/unset/get_or` verified; `file.last_error` still uses MSVCRT errno values and can be stale after success |
| `std.fs` (`file.*` builtins) | Verified subset | write_file/append_file/read_file/exists/size/kind/mtime/mode/rename/remove/mkdir/rmdir/list_dir/walk/realpath/symlink verified on VM; `file.chmod` and `file.copy_file` not exercised |
| `std.net` | Verified | Verified loopback TCP on VM and Wine |
| `zlib`, `crypto` (default mbedTLS) | Verified | SHA-256 known vectors, HMAC-SHA-256, SHA-512, PBKDF2-SHA-256, random bytes and zlib compress/decompress round-trip verified on Windows 10 VM |
| `epoll_*`, `eventfd_*` | Unsupported (verified) | Return `-1`/`false`/`0` with `errno=ENOSYS` (38) on VM |
| `io_uring_*`, `mmap_shared`, `munmap` | Unsupported (verified) | `io_uring_setup`/`io_uring_init` return `-1`, `mmap_shared` `0`, `munmap` false, all with `errno=ENOSYS` (38) on VM; remaining `io_uring_prep_*`/submit/peek share the same non-Linux stub branch |
| `kqueue_*` | Unsupported (verified) | `kqueue_create` `-1`, `kqueue_close` `false`, `kqueue_wait` `-1`, all with `errno=ENOSYS` (38) on VM; remaining kqueue event accessors/timer/user stubs not individually called |
| `iocp_*` / overlapped primitives | Partial (basic verified; post/cancel VM unverified) | `iocp_create`, `iocp_wait` timeout, socket `iocp_associate`, `iocp_close` and stale-handle rejection verified on VM. `os.iocp_post`/`os.iocp_cancel` implement `PostQueuedCompletionStatus(port, bytes, key, NULL)` and `CancelIoEx(handle, NULL)` (`ERROR_NOT_FOUND` -> `ENOENT`) behind `_WIN32` with `ENOSYS` stubs elsewhere; Linux stub/negative/LLVM tests pass via `make win-iocp-test` and the Windows-only `winverify_iocp_post_cancel.anl` passes on Wine (host pre-check), but its Windows 10 VM run is unverified in this slice. `std.os` regular file handles are opened without `FILE_FLAG_OVERLAPPED`, so associating one with an IOCP fails with `EINVAL` (verified). Overlapped recv/send/accept/connect and `std.async` IOCP provider remain unverified |
| `std.async` | Unsupported (verified) | Default provider `epoll`: `async.new` returns `0` with `errno=ENOSYS` (38) on VM; non-Linux `timer_new` returns `NULL`/`0` and `timer_read` `-1` with `errno=ENOSYS`; no silent fallback |
| `std.tls` | Unsupported (verified) | `tls.connect` returns `0`/`NULL`, `tls.send` returns `-1` with `errno=ENOSYS` on VM |
| `std.regex` | Unsupported (verified) | `regex.compile` returns `0`/`NULL`, `regex.match` returns `false` with `errno=ENOSYS` on VM |
| native `anlangc build`/`native-run` | Unverified / not ported | `emit-llvm` verified to still emit `target triple = "x86_64-pc-linux-gnu"`; `build` fails on VM with missing `clang` (exit `127`); Windows target triple, clang invocation, link flags, runtime archive and DLL/EXE naming are not implemented |

### Error values and paths

- Runtime errors on Windows are normalized to the Linux/AnLang numeric values
  (`std.errno` constants stay identical across platforms). The Win32 handle
  table is bounded at 64 entries (`EMFILE` when full).
- `os_iocp_map_error` now also maps Win32 errors (`ERROR_INVALID_PARAMETER` ->
  `EINVAL`, access-denied -> `EACCES`, file/path-not-found -> `ENOENT`,
  already-exists -> `EEXIST`, sharing violation -> `EBUSY`, not-supported ->
  `EOPNOTSUPP`, out-of-memory -> `ENOMEM`, broken pipe -> `EPIPE`) in addition
  to Winsock and NTSTATUS completion codes.
- Paths internally use forward slashes. `realpath` normalizes `\` to `/` and
  checks existence, but does not resolve Windows junctions/reparse points like
  POSIX `realpath` resolves symlinks.
- File APIs use the ANSI (`A`) Win32 entry points; UTF-8 code pages are
  required for non-ASCII paths (no `wchar_t` conversion yet).
- Error values in `file.last_error` are MSVCRT errno values (not normalized),
  and the value is only meaningful after a failed `file.*` operation.

## Source portability changes

### Compiler host layer

- `include/anlangc/win_compat.h`: POSIX-to-Win32 helpers for the compiler
  driver (`realpath` via `GetFullPathNameA` with forward-slash normalization,
  `getcwd`, `lstat`, `mkstemp`/`mkdtemp` mapped into the Windows temp directory
  with enlarged buffers, `clock_gettime`/`nanosleep` via QPC/Sleep,
  `setenv`/`unsetenv`, `dlopen`/`dlsym`/`dlclose`/`dlerror` via
  `LoadLibraryA`/`GetProcAddress`, `readlink("/proc/self/exe")` via
  `GetModuleFileNameA`, `_spawnvp` process launch hooks).
- `src/main.c`: process spawn uses `_spawnvp` on Windows; stdin redirection for
  archive commands duplicates/restores fd 0; `st_mtim` fingerprint uses
  `st_mtime` (nanoseconds 0); temporary templates enlarged to 1024 bytes.
- `src/eval/eval.c`: `dlopen` enabled on `_WIN32` via the compat layer;
  `process.run` treats `system()`'s return as the exit code on Windows;
  `process.pid/cwd`, `setenv/unsetenv`, `time.monotonic_ns/sleep_ms` use the
  compat layer; file builtins use the Windows-aware `anl_fs_*` runtime.
- `src/text/anl_manifest.c` / `src/text/anl_imports.c`: absolute-path detection
  accepts Windows drive-letter paths (`C:/...`), manifest root walking stops at
  drive roots, and directory splitting supports `C:/`.
- `dlopen` is also used by `runtime/anl_crypto_runtime.c` (Windows DLL names
  added) with a bundled-mbedTLS default on Windows.
- `Makefile.win`: compiler library list includes `src/abi/dual_abi.c` so the
  Windows link matches the POSIX build's dual-ABI symbols.

### Runtime

- `runtime/anl_win32.h`: shared Win32 helpers; maps Win32/Winsock errors to the
  Linux/AnLang errno numbering used by `std.errno`
  (`EAGAIN=11`, `EINPROGRESS=115`, `EADDRINUSE=98`, `ECONNRESET=104`,
  `ECONNREFUSED=111`, `EPIPE=32`, `ETIMEDOUT=110`, `ENOTSOCK=88`,
  `EAFNOSUPPORT=97`, `EOPNOTSUPP=95`, `ENOSYS=38`, ...); lazily calls
  `WSAStartup(MAKEWORD(2,2))`.
- `runtime/anl_os_runtime.c`: Windows handle table backs `std.os` file, pipe,
  stat and socket primitives; handles use a 32-bit positive encoding
  (generation in bits 16+, slot index in low bits) so they fit Windows `long`
  (LLP64); raw small fd aliases are accepted for `dup2(old, N)` targets.
  Existing IOCP code is kept inside `#ifdef _WIN32` and shares the table; the
  IOCP error mapper now covers common Win32 errors, including `ERROR_NOT_FOUND`
  -> `ENOENT` for `CancelIoEx` and canceled/overlapped completion states.
- `runtime/anl_fs_runtime.c`: Windows `FindFirstFileA`/`GetFileAttributesExA`
  implementations for list_dir/walk/kind/mtime/mode/chmod/symlink.
- `runtime/anl_net_runtime.c`: Winsock backend for `std.net` (`connect`,
  `listen`, `accept`, UDP, TCP send/recv, resolve via `getnameinfo`,
  `WSAPoll` for waits, `SO_RCVTIMEO/SO_SNDTIMEO` as DWORD milliseconds).
- `runtime/anl_time_runtime.c`: `gmtime_r` replaced by `gmtime_s` on Windows.
- `runtime/anl_async_runtime.c`: non-Linux paths return `ENOSYS` (38),
  including `timer_new`/`timer_read`.
- `runtime/anl_tls_runtime.c`: Windows stubs return `ENOSYS` (OpenSSL
  `SSL_set_fd` handle adaptation is not done yet).
- `runtime/anl_regex_runtime.c`: Windows stub returns `ENOSYS` (MinGW has no
  POSIX `<regex.h>`).
- `runtime/anl_backends.c`: default crypto backend on Windows is `mbedtls`
  (bundled, no external DLL); Linux default remains `openssl`.
- `runtime/anl_sync_runtime.c` / `anl_thread_runtime.c`: compile unchanged
  against MinGW winpthreads (`-pthread`, statically linked).

## Windows verification programs

`tests/win32/` contains the interpreter programs used by the Windows 10 VM
verification (not part of the Linux `make test` suite because several assert
Windows-specific failures):

- `winverify_os.anl`: std.os file/stat/pipe/dup/dup2/fcntl/socket matrix.
- `winverify_os_socket.anl`: std.os loopback TCP connect/accept/send/recv/shutdown.
- `winverify_net.anl`: std.net loopback TCP ping/pong.
- `winverify_crypto.anl`: SHA-256/SHA-512/HMAC/PBKDF2/random and zlib round-trip.
- `winverify_unsupported.anl`: ENOSYS probes for unsupported primitives.
- `winverify_iocp.anl`: IOCP create/wait/associate/close probes.
- `winverify_iocp_post_cancel.anl`: `iocp_post` round-trip/overflow/errors and
  `iocp_cancel` invalid/no-pending/pending-overlapped (`ECANCELED`) probes
  (passes under Wine pre-check; Windows 10 VM run unverified).
- `winverify_misc.anl`: std.time/std.process/std.env/std.fs probes.

## Remaining tasks

1. Heap-allocate `imp_ctx` and `imp_rew` in `src/text/anl_imports.c` (or shrink
   their fixed arrays) so the compiler does not need the 16 MiB stack reserve;
   audit other large stack frames (`frontend.c` 4096-entry maps).
2. Port native code generation to Windows: target triple (currently
   `x86_64-pc-linux-gnu` in `emit-llvm` output), clang invocation,
   `libanlangrt.a` link flags (`-lws2_32 -ladvapi32 -lz ...`), DLL/EXE naming,
   debug/DWARF behavior.
3. Add a native/cross Windows CI job (Linux MinGW-w64 cross-build and/or
   MSYS2 native) and run the test suites there; currently only cross-compiled
   binaries are executed in the local win10 VM.
4. Wire `std.async` to IOCP and verify `os.iocp_*` overlapped accept/recv/send/
   connect paths on Windows. Decide whether `std.os.file_open_*` needs an
   overlapped variant (regular file handles currently cannot associate with an
   IOCP because they lack `FILE_FLAG_OVERLAPPED`).
5. Implement Windows TLS (OpenSSL with `SOCKET`-safe handle API or mbedTLS) and
   regex (or document permanent unsupported status).
6. Unify `file.last_error`/Winsock error reporting with AnLang errno values,
   widen handle table if needed, and support long/Unicode paths via wide APIs.
7. Verify the remaining untested Windows paths: `read_into`/`write_from`/
   `recv_into`/`send_from`, `fd_set_nonblock` flag round-trip, `af_inet6`/
   `af_unix` domains, `file.chmod`/`file.copy_file`, directory symlink flag
   detection for relative targets, and non-elevated symlink privilege behavior.

## Reproduce the VM check

```sh
make -f Makefile.win CC=x86_64-w64-mingw32-gcc AR=x86_64-w64-mingw32-ar
mkdir -p /home/zwy/vms/share/winverify/lib
cp build-win/anlangc.exe build-win/libanlangrt.a /home/zwy/vms/share/winverify/
cp -Lr lib/std /home/zwy/vms/share/winverify/lib/
cp -Lr examples /home/zwy/vms/share/winverify/
mkdir -p /home/zwy/vms/share/winverify/tests/cases
cp tests/cases/fnvalues_apply.anl tests/cases/fnvalues_fold.anl \
   tests/cases/dual_abi_parity.anl tests/cases/generics_parity_container.anl \
   /home/zwy/vms/share/winverify/tests/cases/
cp -r tests/win32 /home/zwy/vms/share/winverify/tests/
# write a CRLF run.cmd that copies \\host.lan\Data\winverify to C:\winverify
# and runs anlangc.exe --version, check/run examples/hello/hello.anl, the
# tests/win32 programs (including
# `anlangc.exe run tests/win32/winverify_iocp_post_cancel.anl`), the existing
# examples/cases, emit-llvm, and build, appending output to
# \\host.lan\Data\winverify_out.txt.
```

In the Windows 10 guest Administrator console (or the guest agent loop with
`run.now`; use only one driver), copy and run the script:

```bat
copy /Y \\host.lan\Data\run.cmd
run.cmd
```

The guest writes raw output to `\\host.lan\Data\winverify_out.txt`.
