# Windows build and runtime status

Status date: 2026-12-21. This document tracks the first Windows adaptation slice:
building `anlangc.exe` with MinGW-w64, running it on Windows 10, and the current
`std.os` / runtime platform matrix. Anything not listed as verified below is
explicitly marked **unverified**.

## Summary

- The C compiler sources and runtime now build for Windows (`x86_64`) with
  MinGW-w64 into `build-win/anlangc.exe`.
- The reference interpreter (`anlangc run`) works on Windows for `.anl` files,
  including imports, file/stat/socket `std.os` primitives, `std.net` loopback
  TCP, `std.crypto` (bundled mbedTLS), and `std.zlib`.
- Native code generation (`anlangc build` / `native-run`) is **not** ported yet:
  the LLVM IR emitter still writes `target triple = "x86_64-pc-linux-gnu"` and
  the driver expects Linux clang arguments. `emit-llvm` emits IR but native
  Windows linking is unverified.
- Unsupported primitives fail explicitly with `errno = ENOSYS` (AnLang/Linux
  numbering: `38`), never with silent success.

## Build

### Cross-compile from Linux (verified)

```sh
# MinGW-w64 GCC/AR on PATH; output: build-win/anlangc.exe, libanlangrt.a
make -f Makefile.win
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

The binary produced in this workspace was built with the local MinGW-w64 GCC
8.1.0 (`x86_64-posix-seh`) toolchain and imports only `KERNEL32.dll`,
`msvcrt.dll`, `ADVAPI32.dll`, and `WS2_32.dll`.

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

## Verified Windows evidence

### Host-side pre-checks (Wine 10.0 on Linux)

`wine build-win/anlangc.exe ...` was used as a fast pre-check; Wine is not
counted as Windows validation. Observed:

- `--version` -> `anlangc 0.1.0`
- `run examples/hello/hello.anl` -> `Hello, World!` / `0`
- file/stat/rename/unlink/mkdir/rmdir/socket primitive program -> expected
  output and exit code `0`
- `std.net` loopback listen/connect/accept/send/recv -> `ping`/`pong`
- `std.crypto` SHA-256 of `"abc"` ->
  `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`
- `std.zlib` compress/decompress round-trip -> expected output

### Windows 10 VM (win10, `dockur/windows`)

Raw guest output copied from `\\host.lan\Data\winport_out.txt`:

```text
== VER == 

Microsoft Windows [Version 10.0.19045.2965]
== VERSION == 
anlangc 0.1.0
VERSION_RC=0 
== RUN_HELLO == 
Hello, World!
0
RUN_HELLO_RC=0 
== RUN_CHECK == 
check ok: example.hello
RUN_CHECK_RC=0 
== RUN_OS == 
win-os-test-start
true
true
5
true
5
true
true
true
true
hello
2
llo
true
true
true
true
-1
2
true
true
true
true
true
true
true
true
true
true
true
false
win-os-test-done
0
RUN_OS_RC=0 
== RUN_NET == 
true
true
true
4
ping
4
pong
win-net-test-done
0
RUN_NET_RC=0 
== RUN_CRYPTO == 
ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
true
true
true
hello hello hello hello
0
RUN_CRYPTO_RC=0 
== END WINPORT == 
```

The OS test exercises `mkdir`, `file_open_write/read`, `write`, `read`,
`seek`, `fd_close`, `stat_size/kind/mode/mtime`, `rename`, `unlink`, `rmdir`,
`errno` (`ENOENT == 2`), `socket_stream`, `set_reuseaddr`, `bind_v4`,
`local_port`, `listen`, `socket_dgram` on real Windows 10 19045.
The network test exercises `std.net` loopback listen/connect/accept/send/recv.
The crypto/zlib test checks SHA-256, random bytes, PBKDF2, and a zlib
compress/decompress round-trip on the guest.

### Linux regression checks

The Linux build and suites still pass after the portability changes:

```text
make -j4                    -> ok
make test                   -> anlangc tests: 24 run, 0 failed, version 0.1.0
make sync-test              -> sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules
make consistency-test       -> consistency ok: 6 programs
```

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

### Runtime

- `runtime/anl_win32.h`: shared Win32 helpers; maps Win32/Winsock errors to the
  Linux/AnLang errno numbering used by `std.errno`
  (`EAGAIN=11`, `EINPROGRESS=115`, `EADDRINUSE=98`, `ECONNRESET=104`,
  `ECONNREFUSED=111`, `EPIPE=32`, `ETIMEDOUT=110`, `ENOTSOCK=88`,
  `EAFNOSUPPORT=97`, `EOPNOTSUPP=95`, `ENOSYS=38`, ...); lazily calls
  `WSAStartup(MAKEWORD(2,2))`.
- `runtime/anl_os_runtime.c`: Windows handle table now backs `std.os` file,
  pipe, stat and socket primitives; handles use a 32-bit positive encoding
  (generation in bits 16+, slot index in low bits) so they fit Windows `long`
  (LLP64); raw small fd aliases are accepted for `dup2(old, N)` targets.
  Existing IOCP code is kept inside `#ifdef _WIN32` and shares the table.
- `runtime/anl_fs_runtime.c`: Windows `FindFirstFileA`/`GetFileAttributesExA`
  implementations for list_dir/walk/kind/mtime/mode/chmod/symlink.
- `runtime/anl_net_runtime.c`: Winsock backend for `std.net` (`connect`,
  `listen`, `accept`, UDP, TCP send/recv, resolve via `getnameinfo`,
  `WSAPoll` for waits, `SO_RCVTIMEO/SO_SNDTIMEO` as DWORD milliseconds).
- `runtime/anl_time_runtime.c`: `gmtime_r` replaced by `gmtime_s` on Windows.
- `runtime/anl_async_runtime.c`: non-Linux paths return `ENOSYS` (38).
- `runtime/anl_tls_runtime.c`: Windows stubs return `ENOSYS` (OpenSSL
  `SSL_set_fd` handle adaptation is not done yet).
- `runtime/anl_regex_runtime.c`: Windows stub returns `ENOSYS` (MinGW has no
  POSIX `<regex.h>`).
- `runtime/anl_backends.c`: default crypto backend on Windows is `mbedtls`
  (bundled, no external DLL); Linux default remains `openssl`.
- `runtime/anl_sync_runtime.c` / `anl_thread_runtime.c`: compile unchanged
  against MinGW winpthreads (`-pthread`, statically linked).

## Windows `std.os` matrix

| Area | Windows status | Notes |
|---|---|---|
| `read`/`read_into`/`write`/`write_from` | Supported | Win32 `ReadFile`/`WriteFile` and Winsock `recv`/`send` on table handles |
| `file_open_read`/`write`/`append`, `seek` | Supported | `CreateFileA`/`SetFilePointerEx`; append seeks to end on open |
| `stat_size/mode/mtime/kind`, `fstat_*` | Supported | mode synthesized: files `0644`/`0444`, dirs `0755`/`0555` from read-only attr; reparse point kind 3 |
| `rename`/`unlink`/`mkdir`/`rmdir`/`symlink` | Supported | `MoveFileExA`/`DeleteFileA`/`CreateDirectoryA`/`RemoveDirectoryA`/`CreateSymbolicLinkA`; symlink needs privilege |
| `pipe`/`pipe_write`/`dup`/`dup2`/`fd_close` | Supported | `CreatePipe`, `DuplicateHandle`/`WSADuplicateSocketA`; 64-slot handle table |
| `fd_set_nonblock`, `fd_set_cloexec`, `fd_get_cloexec`, `fcntl` | Partial | flags emulated per slot (O_NONBLOCK=2048, FD_CLOEXEC=1); `F_GETFD/F_SETFD/F_GETFL/F_SETFL/F_DUPFD_CLOEXEC`; other commands return `ENOSYS` |
| `socket_stream`/`socket_dgram`/`bind_v4`/`listen`/`accept`/`connect_v4`/`send`/`recv`/`recv_into`/`send_from`/`local_port`/`set_reuseaddr`/`socket_error`/`shutdown` | Supported | Winsock 2.2; domain numbers map `2->AF_INET`, `10->AF_INET6` (Windows 23), `1->AF_UNIX`; link `ws2_32` |
| `process.run/pid/cwd`, `time.*` | Supported | via compiler compat/builtins; `process.run` returns direct exit code; `file.last_error` still uses MSVCRT errno values |
| `std.net` | Supported | Verified loopback TCP on VM and Wine |
| `zlib`, `crypto` (default mbedTLS) | Supported | Verified SHA-256, random bytes, PBKDF2 and zlib compress round-trip on Windows 10 VM and Wine |
| `epoll_*`, `eventfd_*` | Unsupported | return `-1`/`false`/`0`, `errno=ENOSYS` (38) |
| `io_uring_*`, `mmap_shared`, `munmap` | Unsupported | `errno=ENOSYS` |
| `kqueue_*` | Unsupported | `errno=ENOSYS` |
| `iocp_*` / overlapped primitives | Compiles | Windows code exists and shares the handle table, but runtime behavior is **unverified** in this slice; `std.async` IOCP provider not wired |
| `std.async` | Unsupported (default) | default provider `epoll` returns 0/`ENOSYS`; no silent fallback |
| `std.tls` | Unsupported | returns `NULL`/`-1` with `errno=ENOSYS` |
| `std.regex` | Unsupported | compile returns `NULL` with `errno=ENOSYS` |
| native `anlangc build`/`native-run` | Unverified/not ported | requires Windows clang + target triple/link flag adaptation + runtime Windows archive link flags |

### Error values and paths

- Runtime errors on Windows are normalized to the Linux/AnLang numeric values
  (`std.errno` constants stay identical across platforms). The Win32 handle
  table is bounded at 64 entries (`EMFILE` when full).
- Paths internally use forward slashes. `realpath` normalizes `\` to `/` and
  checks existence, but does not resolve Windows junctions/reparse points like
  POSIX `realpath` resolves symlinks.
- File APIs use the ANSI (`A`) Win32 entry points; UTF-8 code pages are
  required for non-ASCII paths (no `wchar_t` conversion yet).

## Remaining tasks

1. Heap-allocate `imp_ctx` and `imp_rew` in `src/text/anl_imports.c` (or shrink
   their fixed arrays) so the compiler does not need the 16 MiB stack reserve;
   audit other large stack frames (`frontend.c` 4096-entry maps).
2. Port native code generation to Windows: target triple, clang invocation,
   `libanlangrt.a` link flags (`-lws2_32 -ladvapi32 -lz ...`), DLL/EXE naming,
   debug/DWARF behavior.
3. Add a native Windows build/CI job (MSYS2/MinGW-w64 or MSVC) and run the
   test suites there; currently only cross-compiled binaries are executed in
   the local win10 VM.
4. Wire `std.async` to IOCP and verify `os.iocp_*` / overlapped accept/recv
   paths on Windows.
5. Implement Windows TLS (OpenSSL with `SOCKET`-safe handle API or mbedTLS) and
   regex (or document permanent unsupported status).
6. Unify `file.last_error`/Winsock error reporting with AnLang errno values,
   widen handle table if needed, and support long/Unicode paths via wide APIs.
7. Document/verify symlink privilege requirements, `dup2` raw-fd alias
   semantics, and `mode_t` synthesis against the Windows test suite.

## Reproduce the VM check

```sh
make -f Makefile.win
mkdir -p /home/zwy/vms/share/winport
cp build-win/anlangc.exe build-win/libanlangrt.a /home/zwy/vms/share/winport/
cp examples/hello/hello.anl /home/zwy/vms/share/winport/
# copy anlang/lib/std/*.anl to /home/zwy/vms/share/winport/lib/std/
# write a CRLF run.cmd that copies these into C:\anlang-win and runs:
#   anlangc.exe --version
#   anlangc.exe run C:/anlang-win/hello.anl
# trigger the guest agent loop by creating /home/zwy/vms/share/run.now
```

The guest writes raw output to `\\host.lan\Data\winport_out.txt`.
