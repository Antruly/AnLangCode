# Windows build and runtime status

Status date: 2026-12-22. This document tracks the Windows adaptation slice:
building `anlangc.exe` with MinGW-w64, running it on Windows 10, and the current
`std.os` / runtime platform matrix. Anything not listed as verified below is
explicitly marked **unverified**. Raw guest output and the exact commands are in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md); the Windows-specific probe programs
live in `tests/win32/`, and the platform-independent standard-library suite
live in `tests/win_suite/` with the host/guest driver
`scripts/win_test_suite.sh`. Distribution packaging is built and verified by
`scripts/win_package.sh`, `scripts/win_package.py` and `make win-packaging-test`.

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
- Platform-independent standard-library suite added on 2026-12-22
  (`tests/win_suite/`, 11 programs covering containers, strings, JSON, UTF-8,
  math, regex contract, fs, process/env, time, os and threads/sync). On the
  Windows 10 VM every program passed on both `anlangc.exe run` (interpreter)
  and the cross-built native `.exe` against golden output (22/22 sections,
  all exit `0`), including the Windows `std.regex` and `epoll` ENOSYS
  contracts. The Linux gate `make win-suite-test` checks the manifest, driver
  script syntax/negative cases and all 11 programs on the host interpreter and
  native backend. Raw guest output:
  [WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md).
- Reproducible Windows distribution package added on 2026-12-22:
  `scripts/win_package.sh` cross-builds with `Makefile.win` and
  `scripts/win_package.py` emits a deterministic
  `anlangc-<version>-windows-x86_64.zip` plus `.manifest.json` and
  `.zip.sha256` sidecars. The zip contains `anlangc.exe`, `libanlangrt.a`,
  `lib/std` + `lib/vendor`, the vendored mbedTLS subset with its license,
  `LICENSE`/`README`/notices, examples, `tests/win_suite`, and CRLF
  `install.cmd`/`uninstall.cmd`/`smoke.cmd`; internal `manifest.json` hashes
  every payload file. Version consistency is checked across
  `include/anlangc/version.h`, `anlangc.exe --version`, `VERSION`, the
  manifest, the zip filename and the mbedTLS README. Verified on the Windows
  10 VM by SHA-256 check, `Expand-Archive`, hello/stdlib smoke, installer run
  and manifest hash verification; raw output is in
  [docs/evidence/windows/win-packaging/](evidence/windows/win-packaging/) and
  the console screenshot is archived at
  [docs/assets/evidence/win-packaging-console.png](assets/evidence/win-packaging-console.png).
  Linux gate: `make win-packaging-test`; `make -f Makefile.win win-dist`
  builds the package through `scripts/win_package.sh`.
- Native code generation is ported for the Windows GNU target:
  `emit-llvm` emits `target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"`
  and `target triple = "x86_64-pc-windows-gnu"` when targeting Windows (the
  default on `_WIN32` hosts; selected on Linux by `--target windows` or
  `ANLANG_TARGET=windows`), while Linux-target IR stays byte-for-byte
  unchanged. The driver compiles IR to a COFF object with
  `clang --target=x86_64-pc-windows-gnu -c -x ir` and links with MinGW gcc
  (`-static ... -lws2_32 -ladvapi32 -lz -lm -lpthread`) against
  `build-win/libanlangrt.a`. Linux cross builds produced PE32+ `.exe` programs
  (hello, a runtime smoke program, and the `winverify` net/crypto/os/misc
  programs) that ran in the Windows 10 VM with exit `0` and output matching
  the Windows interpreter line-for-line (raw output in
  [WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md)). `--dry-run` prints the exact
  clang/linker argv without spawning tools. The Windows 10 guest still has no
  compiler toolchain, so `anlangc.exe build` invoked *on the VM* fails with
  `spawn 'clang' failed: No such file or directory` (exit `127`); building on
  a real Windows host with MinGW-w64/LLVM installed remains unverified.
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
- Native AnLang ABI (`.anh --native` / `.anlo` / `.anl.so`) targets Linux ELF64
  only: `--anl-shared` rejects Windows, and `--target windows anlo` emits a COFF
  object whose `.anh`/`.anlmeta` target metadata remains the Linux baseline
  (see [DUAL_ABI.md](DUAL_ABI.md)). The verified Windows slice covers
  `anlangc.exe`, interpreter/native executables and the C ABI `--target windows
  build --shared` PE32+ DLL path (dry-run/driver argv covered by
  `make win-native-test`); real Windows-host linking and DLL consumption remain
  unverified.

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
- no custom PE stack reserve: import expansion and frontend lowering keep
  module/import/symbol/function-generation tables in dynamically grown
  arena/heap storage instead of multi-megabyte stack frames (`imp_ctx` and
  `imp_rew` are small pointer/counter shells over heap-backed tables), so the
  linker no longer passes a 16 MiB stack override. `make import-limits-test`
  verifies 1 MiB stack operation on Linux; re-verifying the Windows-host
  build with the default 1 MiB stack remains in "Remaining tasks" (unverified).

The 2026-12-21 verification built with a portable MinGW-w64 GCC 16
(`x86_64-w64-mingw32-gcc-16-posix`, posix threads) cross-compiler prefix with
zlib and winpthreads (`build-win/anlangc.exe`: 6,572,839 bytes, 18 sections,
imports `ADVAPI32.dll`, `KERNEL32.dll`, `msvcrt.dll`, `WS2_32.dll`). An earlier
slice also built with MinGW-w64 GCC 8.1.0 (`x86_64-posix-seh`).

The compiler library list in `Makefile.win` must track the POSIX `Makefile`:
it includes `src/abi/dual_abi.c` for the `.anh`/`.anlo` dual-ABI symbols
(`anl_dual_*`), `src/abi/anla_archive.c` for the deterministic `.anla` CLI,
`src/repro_manifest.c` for `--repro-manifest`/`verify-repro-manifest`, and
`runtime/anl_module_runtime.c` in the runtime archive (with the Windows
`win_compat.h` `LoadLibraryA` dynamic-loading shim). Without them the Windows
link fails with undefined references from `main.c`, `eval.c` and
`anl_imports.c`.

`Makefile.win` defaults to a release `-O2` build (no `-g` DWARF tables) and
carries deterministic build flags for packaging: `-ffile-prefix-map=$(CURDIR)=.`
on compiler/runtime/mbedTLS objects, `ar rcsD` (zero timestamps/uid/gid in
archives) and `-Wl,--no-insert-timestamp` (deterministic PE header). The
2026-12-22 build with the same portable MinGW-w64 GCC 16 produced
`build-win/anlangc.exe` (3,079,205 bytes, PE32+, 18 sections, imports
`ADVAPI32.dll`, `KERNEL32.dll`, `msvcrt.dll`, `WS2_32.dll`) and
`build-win/libanlangrt.a` (427,554 bytes).

### Native code generation (`--target windows`) cross-compile from Linux (verified)

With the MinGW-w64 toolchain and an LLVM `clang` that supports the
`x86_64-pc-windows-gnu` target on the Linux host, no compiler is needed on
Windows: compile on Linux, copy the `.exe` through the share, run on Windows.

Base note: the Windows 10 VM guest runs recorded in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md) were collected on the pre-rebase
lane commit `56e63bb` (base `1da0e33`, submodule `9df76fa`). After rebasing
onto `9f9e3f0` (submodule `698808e`) the Linux cross build with MinGW-w64 GCC
16 and the Linux host test suites were re-run and passed, but the guest was
not re-run, so no additional Windows 10 VM execution is claimed for the
rebased base.

```sh
# 1. Build the Windows compiler + Windows runtime archive (includes the
#    Windows libc shim runtime/anl_win32_libc.c).
make -f Makefile.win -j4 \
  CC=/path/to/x86_64-w64-mingw32-gcc AR=/path/to/x86_64-w64-mingw32-ar

# 2. Cross-build a native Windows executable from .anl.
ANLANG_CLANG=clang \
ANLANG_MINGW_GCC=/path/to/x86_64-w64-mingw32-gcc \
./build/anlangc --target windows build examples/hello/hello.anl -o hello.exe

# 3. Inspect the exact tool invocation without running tools.
./build/anlangc --target windows build examples/hello/hello.anl -o hello.exe --dry-run
# dry-run: clang -O2 --target=x86_64-pc-windows-gnu -c -x ir <tmp>.ll -o <tmp>.ll.o
# dry-run: ...x86_64-w64-mingw32-gcc -static -o hello.exe <tmp>.ll.o \
#          build-win/libanlangrt.a -lws2_32 -ladvapi32 -lz -lm -lpthread

# 4. Emit Windows / Linux IR headers explicitly.
./build/anlangc --target windows emit-llvm examples/hello/hello.anl hello_win.ll
./build/anlangc --target linux   emit-llvm examples/hello/hello.anl hello_linux.ll
```

`--target windows` selects `x86_64-pc-windows-gnu`; `--target linux` keeps the
historical `x86_64-pc-linux-gnu` header byte-for-byte. `ANLANG_TARGET` is the
environment default; `ANLANG_RUNTIME_ARCHIVE` overrides the runtime archive
path. Linux cross hosts default to `build-win/libanlangrt.a`; a Windows host
uses the sibling `libanlangrt.a` next to `anlangc.exe`, then
`build-win/libanlangrt.a`. `--shared` produces a PE32+ DLL (`lib<stem>.dll` by
default), and default executable output on Windows target is `a.exe`.
`--debug` emits DWARF debug info in the COFF object/PE executable. Runtime
functions use fixed-width 64-bit boundary types (`int64_t`/`uint64_t`) so the
generated IR's `i64` ABI matches Windows LLP64, and
`runtime/anl_win32_libc.c` supplies the POSIX-shaped libc symbols the IR
helpers call (`stdout`/`stderr`/`stdin`, `dprintf`, `getline`, `memmem`,
`__errno_location`, `setenv`/`unsetenv`, `dlopen`/`dlsym`/`dlclose`).
Windows-target helper IR also matches Windows semantics for `process.run`
(`system()` returns the command exit code directly), `process.cwd`
(forward-slash normalization), and `time.monotonic_ns`/`sleep_ms`
(`struct timespec` has a 32-bit `tv_nsec` on Windows).

The Windows 10 guest VM has no compiler toolchain installed (probe: `cl`,
`clang`, `gcc`, `g++`, `cmake`, `ninja`, `make`, `git`, `zig`, `link`,
`mingw32-make` all missing; only the Python WindowsApps stub is present). The
validated flow is therefore: cross-compile on Linux, copy via the share, run on
Windows. On the VM `anlangc.exe --target windows build ... --dry-run` prints
the expected clang/gcc command, while a real `anlangc.exe build` fails with
`spawn 'clang' failed` (exit `127`).

### Native MinGW-w64 on Windows (unverified)

The same `Makefile.win` is intended to work in an MSYS2/MinGW-w64 shell:

```sh
make -f Makefile.win CC=gcc AR=ar
```

This native build path was not exercised in this slice. Building native
Windows programs on a Windows host (`anlangc.exe --target windows build`)
additionally requires `clang` and MinGW `gcc` on that host; the VM has neither,
so only the Linux cross-compile path and Windows-host `emit-llvm`/`--dry-run`
are verified. MSVC is not supported yet (no project file; many C sources use
GCC/Clang extensions such as `__int128`, `__atomic` builtins, `_Thread_local`).

### CI notes

CI runs Linux jobs only; there is no native Windows runner or VM job yet.
The Linux gates shard (shard 1) installs `gcc-mingw-w64-x86-64` and
`libz-mingw-w64-dev`, cross-builds `build-win/anlangc.exe` +
`build-win/libanlangrt.a` with `make -f Makefile.win -j4`, and runs
`make win-packaging-test` to verify manifest/hashes/version consistency,
script syntax, negative/tamper cases and Linux-side zip reproducibility.
Adding an MSYS2 native job and a Windows-host/VM CI runner remains on the
task list.

### Windows distribution package (verified)

`scripts/win_package.sh` builds `build-win/anlangc.exe` + `libanlangrt.a`
through `Makefile.win` (unless `--skip-build`) and calls
`scripts/win_package.py build`. The result is written to `dist/windows/`
(override with `--out`):

- `anlangc-<version>-windows-x86_64.zip`: deterministic archive (entries
  sorted by path, fixed 1980-01-01 timestamps, fixed `0644` attributes,
  DEFLATE level 9, no directory/symlink entries). Layout:
  - `anlangc.exe`, `libanlangrt.a` (sibling runtime archive, so an
    on-Windows `anlangc.exe build` can find it);
  - `lib/std/` (all 63 modules) and `lib/vendor/` (anjson, anhttp1/2/3,
    angrpc, anio);
  - `third_party/mbedtls/` (vendored subset sources + headers, `LICENSE`,
    `README.md` with version `2.28.8`);
  - `examples/hello/hello.anl`, `examples/stdlib/demo.anl` (plus other
    examples), `tests/win_suite/` (11 stdlib programs and golden outputs);
  - `LICENSE`, `THIRD_PARTY_NOTICES.md`, `README.md`, `README.zh-CN.md`,
    `VERSION`;
  - CRLF `install.cmd` (`xcopy` to `%LOCALAPPDATA%\AnLangCode` or an explicit
    destination), `uninstall.cmd` (refuses to remove a directory without
    `anlangc.exe`) and `smoke.cmd` (version, hello check/run, stdlib demo and
    `tests/win_suite/containers.anl`);
  - `manifest.json` (canonical compact JSON, schema
    `anlang.windows-package/1`) listing every other payload file with
    `path`/`size`/`sha256`, plus compiler/runtime/stdlib/vendor/mbedTLS
    metadata and `install_scripts`.
- `anlangc-<version>-windows-x86_64.manifest.json`: the internal manifest
  plus an `archive` block (`file`, `size`, `sha256`, `sha256_file`) binding
  the external sidecars.
- `anlangc-<version>-windows-x86_64.zip.sha256`: standard
  `<hex>  <filename>\n` sidecar.

Version consistency is enforced at build and verify time:
`include/anlangc/version.h` numeric macros must equal its
`ANLANG_VERSION_STRING`; `anlangc.exe` must be PE32+ x86-64 and report the
same version via `--version` (direct on Windows, through Wine on Linux when
available, otherwise the version string must exist in the PE bytes);
`libanlangrt.a` must be an ar archive containing `anl_win32_libc` and
`anl_module_runtime`; `VERSION`, manifest `version`, zip filename and
mbedTLS README version must all agree. `win_package.py verify --zip ...`
re-verifies the sidecar, canonical external/internal manifests, sorted zip
entries/timestamps, every member size/SHA-256, required files, PE/ar checks,
compiler version and mbedTLS metadata.

The Windows distribution zip was verified on the Windows 10 19045 VM on
2026-12-22: the SHA-256 sidecar matched `certutil -hashfile`, PowerShell
`Expand-Archive` extracted the zip, `anlangc.exe --version` printed
`anlangc 0.1.0`, `anlangc.exe run examples\hello\hello.anl` printed
`Hello, World!`, `anlangc.exe run examples\stdlib\demo.anl` and
`anlangc.exe run tests\win_suite\containers.anl` matched golden output,
`smoke.cmd` exited `0`, `install.cmd C:\anlang-installed` installed and ran
the compiler, and a PowerShell manifest check verified all 263 hashed files
(`BAD=0`). Raw guest output is stored under
[docs/evidence/windows/win-packaging/](evidence/windows/win-packaging/); the
console screenshot is archived at
[docs/assets/evidence/win-packaging-console.png](assets/evidence/win-packaging-console.png).

`make win-packaging-test` (`tests/win_packaging_smoke.py`) builds the real
package twice into different output directories, `TMPDIR`s and working
directories and requires byte-identical zip/manifest/sha256; checks the
manifest schema/hashes, required payload, zip determinism invariants, version
and mbedTLS consistency; extracts the package and runs hello + stdlib
(`demo.anl`, `tests/win_suite/containers.anl`) on the host interpreter; and
covers negative/boundary cases (missing args, bad PE/ar, version mismatch,
bad/missing sidecars, tampered zip/member, extra/missing member, path
traversal, non-canonical/malformed manifests). It requires the cross-built
`build-win` artifacts (CI builds them before running the gate).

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
- Native code generation slice:
  - Windows-host `anlangc.exe emit-llvm` (default target) now prints
    `target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"`
    and `target triple = "x86_64-pc-windows-gnu"`;
    `--target linux emit-llvm` prints `target triple = "x86_64-pc-linux-gnu"`
  - Windows-host `anlangc.exe --target windows build ... --dry-run` prints
    `clang -O2 --target=x86_64-pc-windows-gnu -c -x ir ...` and
    `gcc -static -o ... -lws2_32 -ladvapi32 -lz -lm -lpthread` (exit `0`)
  - Windows-host `anlangc.exe build` still fails with
    `anlangc: spawn 'clang' failed: No such file or directory` (exit `127`)
    because the guest has no compiler toolchain
  - Cross-built on Linux and executed on the VM: `native_hello.exe` ->
    `Hello, World!`; `native_smoke.exe` (stdout/stderr split, env, pid/time,
    sleep) exit `0` with stderr `42`; `native_net.exe` loopback TCP ping/pong;
    `native_crypto.exe` SHA/HMAC/PBKDF2/zlib vectors; `native_misc.exe` time,
    process, env and fs probes; all exit `0`. `net`/`crypto`/`misc`/`hello`
    native output matched the Windows interpreter output line-for-line
    (ignoring `anlangc run`'s trailing printed return value and the differing
    working-directory path).

### Windows distribution package (2026-12-22)

The final released zip for this slice was built with
`scripts/win_package.sh --skip-build` from the deterministic
`build-win/anlangc.exe` + `build-win/libanlangrt.a` and verified on the
Windows 10 10.0.19045.2965 QEMU guest. The guest output and exact script are
stored under
[docs/evidence/windows/win-packaging/](evidence/windows/win-packaging/)
(`raw_output.txt`, `README.md`), and the VNC console screenshot is archived at
[docs/assets/evidence/win-packaging-console.png](assets/evidence/win-packaging-console.png);
the full transcript is also in [WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md).

### Platform-independent stdlib suite (2026-12-22)

`tests/win_suite/manifest.txt` lists 11 self-contained programs; each has a
golden `.expected` (plus `.expected.windows` for the platform contracts
`regex_contract` and `os`). The suite runs the same programs through the
interpreter and as cross-built PE32+ executables:

| Test | Category | Coverage highlights |
|---|---|---|
| `containers` | containers | `std.vec`, `std.deque`, `std.bitset`, `std.pq`, `std.map`, `std.set` positive/negative/boundary cases |
| `strings` | strings | length/slice/find/replace/split/case/parse/format/uuid/edit distance and `std.strbuf`; overflow/empty/invalid inputs |
| `json` | json | escape/quote/unescape, validation offsets, minify/pretty fallbacks, DOM parse/path queries, RFC 6901 pointer escape/lookup |
| `utf8` | utf-8 | validation/count/decode/encode, UTF-16/32 transcode and invalid-input fallbacks, properties/case, graphemes and NFC/NFD |
| `math` | math | gcd/lcm/pow/mod_pow, primes (32/64-bit), signed division helpers, roots/binomial/factorial and `f64` math vectors |
| `regex_contract` | regex | Linux supported path; Windows `compile`/`match`/`matches` return `0`/`false` with `errno=ENOSYS` |
| `fs` | fs | file write/append/read/open/seek/close/rename/remove/copy/mkdir/rmdir/list/walk/realpath plus `std.path` helpers |
| `process` | process | pid/cwd/`chdir`/`run_command` exit codes/`run_ok`/`error_name` and `std.env` get/set/unset/has/count/entry/name/value |
| `time` | time | live clock/sleep, UTC formatting (including pre-1970 and range boundaries), parsing, offsets, HTTP dates, ISO week and durations |
| `os` | os | file/fstat/seek/pipe/dup/dup2/fcntl/cloexec/nonblock; Linux epoll supported path; Windows `epoll` ENOSYS contract |
| `threads` | threads | atomics (load/store/add/cas/free), `spawn`/`spawn_alloc`/`join`, mutex/condvar lifecycle, `thread_id` |

Commands on the Linux host:

```sh
export ANLANG_CLANG=/home/zwy/.local/bin/clang
export ANLANG_MINGW_GCC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix
scripts/win_test_suite.sh list
scripts/win_test_suite.sh linux
scripts/win_test_suite.sh build-windows
scripts/win_test_suite.sh stage /home/zwy/vms/share/win_suite
scripts/win_test_suite.sh emit-cmd /home/zwy/vms/share/run.cmd
```

`build-windows` rebuilds the 11 PE32+ executables under `build-win/win_suite/`
(clearing stale `.anlcache` files first); `stage` also copies `lib/vendor`
because `lib/std/json.anl` imports the vendored `anjson` module; `emit-cmd`
writes a CRLF batch that mirrors the share with `robocopy /MIR`, runs
`anlangc.exe run tests\win_suite\<name>.anl` and `exe\<name>.exe`, and
writes `\\host.lan\Data\win_suite_out.txt`. The suite also demonstrated and
fixed four Windows compatibility issues: `process.chdir` and environment
iteration (`env.count`/`env.entry_at`) were stubs, UTC formatting rejected
pre-1970 timestamps on MinGW `gmtime_s`, and relative imports failed when the
source path used backslash separators.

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

### Linux regression checks (updated 2026-12-22)

The Linux build and suites still pass after the portability and runtime fixes:

```text
make -j4                    -> ok
make win-native-test        -> win native smoke ok (Linux IR fixture, Windows IR,
                               dry-run argv, clang COFF compile; real PE + Wine
                               when MinGW + build-win/libanlangrt.a are available)
make win-suite-test         -> win suite smoke ok
scripts/win_test_suite.sh linux -> win suite linux ok: 11 tests
make win-packaging-test     -> win packaging smoke ok
make test                   -> anlangc tests: 24 run, 0 failed, version 0.1.0
make sync-test              -> sync check ok: 18 MCP tools, 7 resources, 64 stdlib modules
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
| `fd_set_nonblock`, `fd_set_cloexec`, `fd_get_cloexec`, `fcntl` | Verified subset | `F_GETFD`/`F_SETFD` (`fd_get_cloexec` = 1 after `fd_set_cloexec`/`dup2`), `fd_set_nonblock` true, `F_GETFL` non-negative and repeatable, `O_NONBLOCK` (`2048`) observed after `fd_set_nonblock`, unknown command `999` returns `-1`/`ENOSYS`; Windows `F_GETFL` reports `0`/`2048` rather than Linux's access-mode bits, and the suite asserts the portable round-trip contract instead |
| `socket_stream`/`socket_dgram`/`bind_v4`/`listen`/`accept`/`connect_v4`/`send`/`recv`/`local_port`/`set_reuseaddr`/`socket_error`/`shutdown` | Verified | Winsock 2.2; `std.os` loopback TCP (`connect_v4` returns `-1`/`EINPROGRESS`, then `accept`/`send`/`recv`/`shutdown`) verified on VM; `af_inet6`/`af_unix` domain mapping not exercised; `recv_into`/`send_from` unverified |
| `process.run/pid/cwd/chdir`, `time.*`, `env.*` | Verified | `process.run` returns the command exit code (`0`, `7` verified); `process.cwd` returns a forward-slash path; `process.chdir` accepts forward-slash paths (verified by suite, implemented with `SetCurrentDirectoryA`); `time.monotonic_ns`/`sleep_ms`/`iso8601_utc` verified including pre-1970 timestamps and expanded years; `env.set/get/has/unset/get_or/count/entry_at/name/value` verified (CRT `_environ` backed); `file.last_error` still uses MSVCRT errno values and can be stale after success |
| `std.fs` (`file.*` builtins) | Verified subset | write_file/append_file/read_file/exists/size/kind/mtime/mode/rename/remove/mkdir/rmdir/list_dir/walk/realpath/symlink verified on VM; `file.copy_file` and `std.path` helpers also verified by the 2026-12-22 suite; `file.chmod` not exercised |
| `std.net` | Verified | Verified loopback TCP on VM and Wine |
| `zlib`, `crypto` (default mbedTLS) | Verified | SHA-256 known vectors, HMAC-SHA-256, SHA-512, PBKDF2-SHA-256, random bytes and zlib compress/decompress round-trip verified on Windows 10 VM |
| `epoll_*`, `eventfd_*` | Unsupported (verified) | Return `-1`/`false`/`0` with `errno=ENOSYS` (38) on VM |
| `io_uring_*`, `mmap_shared`, `munmap` | Unsupported (verified) | `io_uring_setup`/`io_uring_init` return `-1`, `mmap_shared` `0`, `munmap` false, all with `errno=ENOSYS` (38) on VM; remaining `io_uring_prep_*`/submit/peek share the same non-Linux stub branch |
| `kqueue_*` | Unsupported (verified) | `kqueue_create` `-1`, `kqueue_close` `false`, `kqueue_wait` `-1`, all with `errno=ENOSYS` (38) on VM; remaining kqueue event accessors/timer/user stubs not individually called |
| `iocp_*` / overlapped primitives | Partial (basic verified; post/cancel VM unverified) | `iocp_create`, `iocp_wait` timeout, socket `iocp_associate`, `iocp_close` and stale-handle rejection verified on VM. `os.iocp_post`/`os.iocp_cancel` implement `PostQueuedCompletionStatus(port, bytes, key, NULL)` and `CancelIoEx(handle, NULL)` (`ERROR_NOT_FOUND` -> `ENOENT`) behind `_WIN32` with `ENOSYS` stubs elsewhere; Linux stub/negative/LLVM tests pass via `make win-iocp-test` and the Windows-only `winverify_iocp_post_cancel.anl` passes on Wine (host pre-check), but its Windows 10 VM run is unverified in this slice. `std.os` regular file handles are opened without `FILE_FLAG_OVERLAPPED`, so associating one with an IOCP fails with `EINVAL` (verified). Overlapped recv/send/accept/connect and `std.async` IOCP provider remain unverified |
| `std.async` | Unsupported (verified) | Default provider `epoll`: `async.new` returns `0` with `errno=ENOSYS` (38) on VM; non-Linux `timer_new` returns `NULL`/`0` and `timer_read` `-1` with `errno=ENOSYS`; no silent fallback |
| `std.tls` | Unsupported (verified) | `tls.connect` returns `0`/`NULL`, `tls.send` returns `-1` with `errno=ENOSYS` on VM |
| `std.regex` | Unsupported (verified) | `regex.compile` returns `0`/`NULL`, `regex.match`/`matches` return `false` with `errno=ENOSYS` on VM (re-verified on interpreter and native by the 2026-12-22 `regex_contract` suite program) |
| platform-independent stdlib suite (`tests/win_suite/`, `scripts/win_test_suite.sh`) | Verified (2026-12-22) | 11 programs x {interpreter, native} matched golden output on the Windows 10 VM (22/22 exit `0`); `make win-suite-test` gates manifest/script syntax/negative cases and host interpreter+native runs |
| native code generation (`emit-llvm`/`build`/`native-run`) | Partial (verified cross-build + VM execution) | Target triple/datalayout platform-aware (`--target`/`ANLANG_TARGET`/`_WIN32`); Linux IR unchanged byte-for-byte; Linux cross-build (`clang --target=x86_64-pc-windows-gnu` + MinGW gcc `-lws2_32 -ladvapi32 -lz -lm -lpthread`) produced PE32+ `.exe` for hello, runtime smoke and `winverify_net/crypto/os/misc`, executed on Windows 10 VM matching interpreter output; `--dry-run` argv verified on Linux and Windows. Unverified: `anlangc.exe build` on a Windows host with MinGW/LLVM installed (VM lacks `clang`/`gcc`; on-VM `build` fails exit `127`), `--static` Windows archive, debugging Windows native `.exe` DWARF in VS Code, and debug runtime behavior beyond building/running a `--debug` PE under Wine |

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
  drive roots, directory splitting supports `C:/`, and relative import
  resolution treats backslash as a path separator when the importing file was
  invoked with a Windows path (e.g. `anlangc.exe run tests\win_suite\x.anl`).
- `dlopen` is also used by `runtime/anl_crypto_runtime.c` (Windows DLL names
  added) with a bundled-mbedTLS default on Windows.
- `Makefile.win`: compiler library list includes `src/abi/dual_abi.c` so the
  Windows link matches the POSIX build's dual-ABI symbols; Windows runtime
  archive includes `runtime/anl_win32_libc.c`.
- `src/backend/llvm.c` / `include/anlangc/backend.h`: target-aware IR header
  (`anl_llvm_target` Linux/Windows-GNU, `anl_llvm_host_target`,
  `anl_llvm_emit_target`); Linux header unchanged byte-for-byte, Windows emits
  the COFF data layout + `x86_64-pc-windows-gnu` triple; Windows-target
  variants of the `time`/`process.run`/`process.cwd` helper IR handle
  Windows `timespec`, `system()` exit codes and forward-slash paths.
- `src/main.c`: `--target`/`ANLANG_TARGET` target selection, `--dry-run`
  command printing, target flag for clang, COFF compile + MinGW link path,
  target-aware runtime archive discovery, `.anlcache`/instance cache target
  key, `.exe`/`.dll` default names, and rejection of Windows-target
  `native-run` on non-Windows hosts (and Linux-target builds on Windows hosts).

### Runtime

- Runtime API boundary types migrated from `long`/`unsigned long` to
  `int64_t`/`uint64_t` in the runtime headers/implementations so the generated
  LLVM IR `i64` ABI matches Windows LLP64 (on Linux x86-64 these are the same
  types, so behavior/ABI is unchanged).
- `runtime/anl_win32_libc.c` (Windows runtime archive only): libc shims for
  the POSIX-shaped symbols emitted by native IR (`stdout`/`stderr`/`stdin`
  pointer globals backed by `__acrt_iob_func`, `dprintf`, `getline`, `memmem`,
  `__errno_location`, `setenv`/`unsetenv`, `dlopen`/`dlsym`/`dlclose`);
  `clock_gettime`/`nanosleep` come from winpthreads.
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
- `runtime/anl_time_runtime.c`: UTC calendar conversion is now a portable
  civil-from-days implementation instead of `gmtime_r`/`gmtime_s`, so Windows
  and Linux agree on pre-1970 timestamps (e.g. `-1`) and expanded years while
  keeping `tm_wday`/`tm_yday` conventions.
- `runtime/anl_process_runtime.c`: Windows `anl_env_count`/`anl_env_entry_at`
  enumerate the CRT `_environ` list, and `anl_process_chdir` implements
  `SetCurrentDirectoryA` with forward-slash normalization instead of returning
  a failure stub.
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

`tests/win_suite/` contains the platform-independent stdlib suite used by
`make win-suite-test` and the Windows VM run:

- `manifest.txt`: `<name> <category> <modes>` list for 11 tests.
- `containers`, `strings`, `json`, `utf8`, `math`, `regex_contract`, `fs`,
  `process`, `time`, `os`, `threads` (`.anl` sources with `.expected` golden
  output, plus `.expected.windows` for `regex_contract` and `os`).
- `scripts/win_test_suite.sh`: `list`, `linux`, `build-windows`, `stage`,
  `emit-cmd` and `vm-commands` commands; the Windows batch generator uses CRLF
  and `robocopy /MIR` and writes raw sections to
  `\\host.lan\Data\win_suite_out.txt`.
- `tests/win_suite_smoke.py`: Linux gate (`make win-suite-test`) covering
  manifest integrity, `bash -n`, positive/negative CLI cases, generated batch
  structure, `--only` selection and host interpreter+native runs.

## Remaining tasks

1. Re-verify Windows-host native builds and VM execution with the default
   1 MiB PE stack after the import/frontend table heap refactor (Linux
   `make import-limits-test` passes with `ulimit -s 1024`; the Windows-host
   default-stack run is still unverified).
2. Verify Windows-host native code generation with an installed MinGW-w64 +
   clang toolchain (the VM currently has no compiler), `--static` Windows
   archive creation, and debug/DWARF debugging of Windows `.exe` programs in
   the VS Code extension (release builds must still refuse debug).
3. Add a native Windows/MSYS2 CI job and a Windows-host/VM runner; CI now
   runs a Linux MinGW-w64 cross-build plus `make win-packaging-test` in
   gates shard 1, but `make win-native-test`/`make win-suite-test` real PE
   paths and VM execution still rely on the local win10 VM.
4. Wire `std.async` to IOCP and verify `os.iocp_*` overlapped accept/recv/send/
   connect paths on Windows. Decide whether `std.os.file_open_*` needs an
   overlapped variant (regular file handles currently cannot associate with an
   IOCP because they lack `FILE_FLAG_OVERLAPPED`).
5. Implement Windows TLS (OpenSSL with `SOCKET`-safe handle API or mbedTLS) and
   regex (or document permanent unsupported status).
6. Unify `file.last_error`/Winsock error reporting with AnLang errno values,
   widen handle table if needed, and support long/Unicode paths via wide APIs.
7. Verify the remaining untested Windows paths: `read_into`/`write_from`/
   `recv_into`/`send_from`, `af_inet6`/`af_unix` domains, `file.chmod`,
   directory symlink flag detection for relative targets, and non-elevated
   symlink privilege behavior.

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

For the native codegen slice, build the cross `.exe` files on Linux with the
command above, stage `build-win/anlangc.exe`, `build-win/libanlangrt.a`,
`lib/std`, `examples`, `tests/win32`, `tests/win_native` and the `.exe` files
under the share, then run a guest script that exercises `emit-llvm` (default /
`--target linux` / `--target windows`), `build --dry-run`, `build` (expected
toolchain-missing exit `127`), and the cross-built `.exe` programs. The exact
staging, script and raw guest output from 2026-12-21 are in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md).

### Platform-independent stdlib suite VM check

```sh
make -f Makefile.win -j4 \
  CC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix \
  AR=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-ar
export ANLANG_CLANG=/home/zwy/.local/bin/clang
export ANLANG_MINGW_GCC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix
scripts/win_test_suite.sh build-windows
scripts/win_test_suite.sh stage /home/zwy/vms/share/win_suite
scripts/win_test_suite.sh emit-cmd /home/zwy/vms/share/run.cmd
```

In the Windows 10 guest Administrator console (or through the guest agent loop
with `run.now`; use only one driver), run:

```bat
copy /Y \\host.lan\Data\run.cmd
run.cmd
```

The guest writes raw output to `\\host.lan\Data\win_suite_out.txt`; the
2026-12-22 transcript (22 interpreter/native sections, all exit `0`) is in
[WINDOWS_TEST_LOG.md](WINDOWS_TEST_LOG.md).

### Windows distribution package VM check

```sh
make -f Makefile.win -j4 \
  CC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix \
  AR=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-ar
scripts/win_package.sh --skip-build --out dist/windows
python3 scripts/win_package.py verify \
  --zip dist/windows/anlangc-0.1.0-windows-x86_64.zip
```

Copy the `.zip`, `.zip.sha256` and `.manifest.json` into the guest share, then
in the Windows 10 guest Administrator console verify `certutil -hashfile`,
extract with PowerShell `Expand-Archive`, run `anlangc.exe --version`,
`run examples\hello\hello.anl`, `run examples\stdlib\demo.anl`,
`run tests\win_suite\containers.anl`, `smoke.cmd` and
`install.cmd C:\anlang-installed`, and check every manifest hash with
PowerShell `Get-FileHash`. The 2026-12-22 raw output is in
[docs/evidence/windows/win-packaging/](evidence/windows/win-packaging/) and the
screenshot is archived at
[docs/assets/evidence/win-packaging-console.png](assets/evidence/win-packaging-console.png).

The package can also be built directly through the Windows makefile:

```sh
make -f Makefile.win win-dist
```
