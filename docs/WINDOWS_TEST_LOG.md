# Windows 10 VM verification log

Status date: 2026-12-21. This file records the raw output and commands from
running the current branch's cross-compiled `anlangc.exe` in the local `win10`
QEMU guest (Windows 10 10.0.19045.2965). Status matrix and analysis:
[WINDOWS.md](WINDOWS.md).

## Build (Linux host)

Toolchain: portable MinGW-w64 GCC 16 (`x86_64-w64-mingw32-gcc-16-posix`,
posix threads) with zlib and winpthreads. Build command:

```sh
make -f Makefile.win -j4 \
  CC=x86_64-w64-mingw32-gcc-16-posix \
  AR=x86_64-w64-mingw32-ar

file build-win/anlangc.exe
# build-win/anlangc.exe: PE32+ executable for MS Windows 5.02 (console), x86-64, 18 sections
x86_64-w64-mingw32-objdump -p build-win/anlangc.exe | grep 'DLL Name'
# DLL Name: ADVAPI32.dll
# DLL Name: KERNEL32.dll
# DLL Name: msvcrt.dll
# DLL Name: WS2_32.dll
```

The build needed the `Makefile.win` fix that adds `src/abi/dual_abi.c` to the
compiler library; before that the Windows link failed with undefined
`anl_dual_*` references.

## Staging (Linux host -> share)

```sh
mkdir -p /home/zwy/vms/share/winverify/lib
cp build-win/anlangc.exe build-win/libanlangrt.a /home/zwy/vms/share/winverify/
cp -Lr lib/std /home/zwy/vms/share/winverify/lib/
cp -Lr examples /home/zwy/vms/share/winverify/
mkdir -p /home/zwy/vms/share/winverify/tests/cases
cp tests/cases/fnvalues_apply.anl tests/cases/fnvalues_fold.anl \
   tests/cases/dual_abi_parity.anl tests/cases/generics_parity_container.anl \
   /home/zwy/vms/share/winverify/tests/cases/
cp -r tests/win32 /home/zwy/vms/share/winverify/tests/
```

## Guest commands

The guest ran in an elevated Administrator `cmd.exe` on the Windows 10
desktop, driven through the QEMU HMP monitor; only one input driver was used.
The share script was copied into the guest's current directory and run:

```bat
copy /Y \\host.lan\Data\run.cmd
run.cmd
```

`run.cmd` (CRLF on the share; the guest copied files from
`\\host.lan\Data\winverify` to `C:\winverify`):

```bat
@echo off
setlocal
rmdir /s /q C:\winverify 2>nul
xcopy /E /I /Y /Q \\host.lan\Data\winverify C:\winverify >nul 2>&1
if errorlevel 1 (
  echo XCOPY_FAILED > \\host.lan\Data\winverify_out.txt
  exit /b 1
)
cd /d C:\winverify
set OUT=\\host.lan\Data\winverify_out.txt
echo == VER == > %OUT%
ver >> %OUT% 2>&1
echo == VERSION == >> %OUT%
C:\winverify\anlangc.exe --version >> %OUT% 2>&1
echo VERSION_RC=%errorlevel% >> %OUT%
echo == RUN_HELLO == >> %OUT%
anlangc.exe run examples/hello/hello.anl >> %OUT% 2>&1
echo RUN_HELLO_RC=%errorlevel% >> %OUT%
echo == CHECK_HELLO == >> %OUT%
anlangc.exe check examples/hello/hello.anl >> %OUT% 2>&1
echo CHECK_HELLO_RC=%errorlevel% >> %OUT%
echo == RUN_OS == >> %OUT%
anlangc.exe run tests/win32/winverify_os.anl >> %OUT% 2>&1
echo RUN_OS_RC=%errorlevel% >> %OUT%
echo == RUN_OS_SOCKET == >> %OUT%
anlangc.exe run tests/win32/winverify_os_socket.anl >> %OUT% 2>&1
echo RUN_OS_SOCKET_RC=%errorlevel% >> %OUT%
echo == RUN_NET == >> %OUT%
anlangc.exe run tests/win32/winverify_net.anl >> %OUT% 2>&1
echo RUN_NET_RC=%errorlevel% >> %OUT%
echo == RUN_CRYPTO == >> %OUT%
anlangc.exe run tests/win32/winverify_crypto.anl >> %OUT% 2>&1
echo RUN_CRYPTO_RC=%errorlevel% >> %OUT%
echo == RUN_UNSUPPORTED == >> %OUT%
anlangc.exe run tests/win32/winverify_unsupported.anl >> %OUT% 2>&1
echo RUN_UNSUPPORTED_RC=%errorlevel% >> %OUT%
echo == RUN_IOCP == >> %OUT%
anlangc.exe run tests/win32/winverify_iocp.anl >> %OUT% 2>&1
echo RUN_IOCP_RC=%errorlevel% >> %OUT%
echo == RUN_MISC == >> %OUT%
anlangc.exe run tests/win32/winverify_misc.anl >> %OUT% 2>&1
echo RUN_MISC_RC=%errorlevel% >> %OUT%
echo == EXISTING_STDLIB_DEMO == >> %OUT%
anlangc.exe run examples/stdlib/demo.anl >> %OUT% 2>&1
echo EXISTING_STDLIB_DEMO_RC=%errorlevel% >> %OUT%
echo == EXISTING_STDLIB_COVERAGE == >> %OUT%
anlangc.exe run examples/stdlib/coverage.anl >> %OUT% 2>&1
echo EXISTING_STDLIB_COVERAGE_RC=%errorlevel% >> %OUT%
echo == EXISTING_ADVANCED_DEMO == >> %OUT%
anlangc.exe run examples/advanced/demo.anl >> %OUT% 2>&1
echo EXISTING_ADVANCED_DEMO_RC=%errorlevel% >> %OUT%
echo == EXISTING_CASE_FNVALUES_APPLY == >> %OUT%
anlangc.exe run tests/cases/fnvalues_apply.anl >> %OUT% 2>&1
echo EXISTING_CASE_FNVALUES_APPLY_RC=%errorlevel% >> %OUT%
echo == EXISTING_CASE_FNVALUES_FOLD == >> %OUT%
anlangc.exe run tests/cases/fnvalues_fold.anl >> %OUT% 2>&1
echo EXISTING_CASE_FNVALUES_FOLD_RC=%errorlevel% >> %OUT%
echo == EXISTING_CASE_DUAL_ABI_PARITY == >> %OUT%
anlangc.exe run tests/cases/dual_abi_parity.anl >> %OUT% 2>&1
echo EXISTING_CASE_DUAL_ABI_PARITY_RC=%errorlevel% >> %OUT%
echo == EXISTING_CASE_GENERICS_CONTAINER == >> %OUT%
anlangc.exe run tests/cases/generics_parity_container.anl >> %OUT% 2>&1
echo EXISTING_CASE_GENERICS_CONTAINER_RC=%errorlevel% >> %OUT%
echo == EMIT_LLVM == >> %OUT%
anlangc.exe emit-llvm examples/hello/hello.anl C:\winverify\hello.ll >> %OUT% 2>&1
echo EMIT_LLVM_RC=%errorlevel% >> %OUT%
findstr /C:"target triple" C:\winverify\hello.ll >> %OUT% 2>&1
echo == BUILD_NATIVE == >> %OUT%
anlangc.exe build examples/hello/hello.anl -o C:\winverify\hello_native.exe >> %OUT% 2>&1
echo BUILD_NATIVE_RC=%errorlevel% >> %OUT%
echo == END WINVERIFY == >> %OUT%
```

## Raw guest output

Raw output was written by the guest to `\\host.lan\Data\winverify_out.txt`
(host path `/home/zwy/vms/share/winverify_out.txt`, 4738 bytes,
SHA-256 `68fabcd3ff49a17d24f12a1dd06852f15e43dd5e409e6655054600f333b9edee`). It is reproduced verbatim below with CRLF line endings
normalized to LF. The coverage example intentionally prints a few raw control
bytes (`0x06 0x05 0x04`) in its byte-printing section; they are preserved.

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
== CHECK_HELLO == 
check ok: example.hello
CHECK_HELLO_RC=0 
== RUN_OS == 
winverify-os-start
true
true
5
5
true
true
true
true
5
true
true
true
true
6
true
11
true
hello world
2
llo world
true
true
11
true
-1
true
true
true
-1
true
true
true
true
true
true
9
pipe-data
true
true
true
60
1
4
dup2
true
true
true
true
true
true
1
true
-1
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
true
true
false
-1
true
false
true
winverify-os-done
0
RUN_OS_RC=0 
== RUN_OS_SOCKET == 
winverify-os-socket-start
true
true
true
true
true
true
-1
0
true
7
os-ping
true
7
os-pong
true
true
true
true
true
winverify-os-socket-done
0
RUN_OS_SOCKET_RC=0 
== RUN_NET == 
winverify-net-start
true
true
true
4
ping
4
pong
winverify-net-done
0
RUN_NET_RC=0 
== RUN_CRYPTO == 
winverify-crypto-start
ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
true
true
true
true
true
true
true
hello hello hello hello
true
winverify-crypto-done
0
RUN_CRYPTO_RC=0 
== RUN_UNSUPPORTED == 
winverify-unsupported-start
-1
true
-1
true
-1
true
false
true
0
true
-1
true
-1
true
0
true
false
true
-1
true
false
true
-1
true
0
true
-1
0
true
0
true
false
true
0
true
-1
true
winverify-unsupported-done
0
RUN_UNSUPPORTED_RC=0 
== RUN_IOCP == 
winverify-iocp-start
iocp-create
true
iocp-wait-timeout
0
iocp-assoc-socket
true
true
true
iocp-assoc-regular-file
false
true
true
iocp-assoc-bad-handle
false
true
iocp-close
true
iocp-close-again
false
true
true
winverify-iocp-done
0
RUN_IOCP_RC=0 
== RUN_MISC == 
winverify-misc-start
time
true
true
1970-01-01T00:00:00Z
true
process
true
C:/winverify
true
0
7
env
true
true
yes
true
true
fallback
true
fs
true
true
true
true
10
alpha-beta
true
true
true
true
1
true
true
a.txt
b.txt
true
true
a.txt
b.txt
true
true
true
true
false
true
true
true
true
symlink-probe
true
true
true
2
3
true
true
true
winverify-misc-done
0
RUN_MISC_RC=0 
== EXISTING_STDLIB_DEMO == 
stdlib demo
6
5
true
8
anlang
6
true
Hello, anlang
anlang
7
true
true
true
Hello, anlang-lang
3
beta
3
alpha-beta-gamma
6
1
1
true
true
13
21
0
EXISTING_STDLIB_DEMO_RC=0 
== EXISTING_STDLIB_COVERAGE == 
3
7
-5
2
9
32
14
7
true
true
3
AB
7
6
xyxy
hi
1024
5
true
4
31
3
2
3
1
3
6
6
7
5
8
2
hi
hi
HELLO
hello
-1
3
65
2
3
4
4
63
3
16
4
67305985
16
5
1024
1.5
2.5
3.5
5
12345
99
77
2
3
true
false
3628800
123456
2
1
4
3
-123
0007
ab...
-4
4
-3
ff
beef
99
-7
true
-2
3
-1
1024
2.5
a+b-c
-123
99
255
48879
7
9
1335831723
11831194018420276491
2166136261
00ff
-007
42...
true
true
false
true
true
true
hello
a.b..
..a.b
0
1
2
3
1000000
false
false

0
false
false
true
1024
578437695752307201
2147483648
3.14
2.500
00042
65
1234
app.txt
/var/log
txt

/var/log/app.txt
/var/log/app.txt
.
true
false
true
true
5
true
true
true
true
1
HÉLLO
héllo
straße
hi
37
1
true
true
true
true
true
201
233
963
3
beta
3
2
c
3
3
2
3
true
3
bc
true
true
11
8
true
3
34359738375
9
true
14
14
true
99
98
pinned-data
pin-again
3
2
3
65
122
65
65
true
1
true
9
false
3
true
104
7
true
false
hAllo
All
true
hAhAl
true
3
true
hAh
66
53
3
6
192
152
true
true
0ppppttt|x#!'%'%
false
true
0ppphellox#!'%'%
true
72623859790382856
99
4
true
false
true
16
true
8
0
true
305419896
99
true
6510331791563235415
3978425819141910832
926299444
13106
51
2345
true
true
true
true
40
true
99
7
true
0101236789
true
0CDE236789
true
72623859790382856
true
72623859790382856

0
EXISTING_STDLIB_COVERAGE_RC=0 
== EXISTING_ADVANCED_DEMO == 
30
25
42
999
10
20
3
one-two-three
one:two:three
55
6
true
0
EXISTING_ADVANCED_DEMO_RC=0 
== EXISTING_CASE_FNVALUES_APPLY == 
11
EXISTING_CASE_FNVALUES_APPLY_RC=0 
== EXISTING_CASE_FNVALUES_FOLD == 
20
EXISTING_CASE_FNVALUES_FOLD_RC=0 
== EXISTING_CASE_DUAL_ABI_PARITY == 
42
16
0
EXISTING_CASE_DUAL_ABI_PARITY_RC=0 
== EXISTING_CASE_GENERICS_CONTAINER == 
41
anl
5
copy
0
EXISTING_CASE_GENERICS_CONTAINER_RC=0 
== EMIT_LLVM == 
EMIT_LLVM_RC=0 
target triple = "x86_64-pc-linux-gnu"
== BUILD_NATIVE == 
anlangc: spawn 'clang' failed: No such file or directory
BUILD_NATIVE_RC=127 
== END WINVERIFY == 
```

## IOCP post/cancel slice (host-side Wine pre-check; Windows 10 VM unverified)

The `os.iocp_post`/`os.iocp_cancel` Windows implementation was cross-compiled
with the same MinGW-w64 GCC 16 toolchain (`make -f Makefile.win -j4 ...`,
producing `build-win/anlangc.exe` and `libanlangrt.a` with `anl_os_iocp_post`/
`anl_os_iocp_cancel` symbols present). The guest agent loop was not running and
the QEMU monitor socket was not reachable from this worktree's shell, so the
new Windows test was **not** run in the Windows 10 VM in this slice and its VM
result is **unverified**.

Instead it was exercised as a host pre-check under Wine 10.0 on Linux (not
counted as Windows validation). Raw output:

```sh
WINEDEBUG=-all wine build-win/anlangc.exe run tests/win32/winverify_iocp_post_cancel.anl
```

```text
winverify-iocp-post-cancel-start
post-create
true
post-roundtrip
post-roundtrip-ok
post-bytes-overflow
post-bytes-overflow-ok
post-invalid-port
post-invalid-port-ok
cancel-invalid-handle
cancel-invalid-handle-ok
cancel-no-pending
cancel-no-pending-ok
cancel-pending-overlapped
cancel-pending-overlapped-ok
close-port
close-port-ok
post-closed-port
post-closed-port-ok
winverify-iocp-post-cancel-done
0
```

Exit status `0`. Existing `tests/win32/winverify_iocp.anl` also still exits
`0` under Wine.

## Native code generation slice (2026-12-21)

Status date: 2026-12-21. This section records the Windows native codegen
verification: platform-aware IR target triple/datalayout, driver cross-compile
arguments, Linux cross-built PE32+ executables, and their execution in the
same Windows 10 10.0.19045.2965 QEMU guest. Analysis and status matrix:
[WINDOWS.md](WINDOWS.md).

> Base note (rebase): the Windows 10 guest transcript below was collected on
> the pre-rebase lane commit `56e63bb` (base `1da0e33`, submodule `9df76fa`).
> It was not re-run in the Windows 10 VM after rebasing onto `9f9e3f0`
> (submodule `698808e`). On the rebased tree, the MinGW-w64 GCC 16 cross build
> of `build-win/anlangc.exe` + `build-win/libanlangrt.a` and the Linux host
> suites (`make -j4`, `make win-native-test` including the cross-built PE32+
> hello/smoke/misc programs under Wine, `make test`, `make sync-test`,
> `make consistency-test`) were re-run and passed; no new Windows 10 VM run
> was performed.

### Host build (Linux)

Toolchain: portable MinGW-w64 GCC 16 (`x86_64-w64-mingw32-gcc-16-posix`) and
`clang` 22.1.8 with `x86_64-pc-windows-gnu` support.

```sh
make -f Makefile.win -j4 \
  CC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix \
  AR=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-ar
# -> build-win/anlangc.exe (PE32+, 6,735,884 bytes) and
#    build-win/libanlangrt.a (includes runtime/anl_win32_libc.o)

make -j4 && PATH=/tmp/mingw64-root/usr/bin:$PATH make win-native-test
# python3 tests/win_native_smoke.py
# ok: Linux IR unchanged and hello parity
# ok: Windows IR target/datalayout and shared body
# ok: Linux driver dry-run arguments
# ok: Windows driver dry-run arguments
# ok: clang compiled Windows IR to x86-64 COFF
# ok: real Windows PE32+ executables built (hello + smoke + misc)
# ok: Wine executed Windows hello.exe, smoke.exe and misc.exe
# win native smoke ok
```

Cross-built executables (using the new driver, linked against
`build-win/libanlangrt.a`):

```sh
export ANLANG_CLANG=clang \
       ANLANG_MINGW_GCC=/tmp/mingw64-root/usr/bin/x86_64-w64-mingw32-gcc-16-posix \
       ANLANG_RUNTIME_ARCHIVE=$PWD/build-win/libanlangrt.a
./build/anlangc --target windows build examples/hello/hello.anl -o native_hello.exe
./build/anlangc --target windows build tests/win_native/win_native_smoke.anl -o native_smoke.exe
./build/anlangc --target windows build tests/win32/winverify_net.anl -o native_net.exe
./build/anlangc --target windows build tests/win32/winverify_crypto.anl -o native_crypto.exe
./build/anlangc --target windows build tests/win32/winverify_misc.anl -o native_misc.exe

file native_hello.exe
# native_hello.exe: PE32+ executable for MS Windows 5.02 (console), x86-64, 18 sections
```

`--debug` also produced a 21-section PE32+ executable with DWARF line info and
ran under Wine (`Hello, World!`, exit `0`); `--shared` produced a PE32+ DLL;
`anlo --target windows` produced an x86-64 COFF object. Wine output was used
only as a host pre-check and is not counted as Windows validation.

### Staging and guest commands

Staged under `/home/zwy/vms/share/win_native/` (visible in the guest as
`\\host.lan\Data\win_native`): `anlangc.exe`, `libanlangrt.a`, `lib/std`,
`examples`, `tests/win32`, `tests/win_native`, and the five cross-built
`native_*.exe` files. A CRLF guest script copied the directory to
`C:\win_native` and ran the checks, writing raw output to
`\\host.lan\Data\win_native_out.txt`. The guest was driven through the QEMU
monitor's `sendkey` into the elevated Administrator `cmd.exe` (the same
`copy /Y \\host.lan\Data\run.cmd` + `run.cmd` flow as above); `run.cmd`
contained:

```bat
@echo off
setlocal
cd /d C:\
if exist C:\win_native rmdir /s /q C:\win_native
xcopy /E /I /Y /Q \\host.lan\Data\win_native C:\win_native >nul 2>&1
if errorlevel 1 (
  echo XCOPY_FAILED > \\host.lan\Data\win_native_out.txt
  exit /b 1
)
cd /d C:\win_native
set OUT=\\host.lan\Data\win_native_out.txt
echo == VER == > %OUT%
ver >> %OUT% 2>&1
echo == VERSION == >> %OUT%
anlangc.exe --version >> %OUT% 2>&1
echo VERSION_RC=%errorlevel% >> %OUT%
echo == EMIT_DEFAULT == >> %OUT%
anlangc.exe emit-llvm examples\hello\hello.anl C:\win_native\hello_default.ll >> %OUT% 2>&1
echo EMIT_DEFAULT_RC=%errorlevel% >> %OUT%
findstr /C:"target datalayout" /C:"target triple" C:\win_native\hello_default.ll >> %OUT% 2>&1
echo == EMIT_TARGET_LINUX == >> %OUT%
anlangc.exe --target linux emit-llvm examples\hello\hello.anl C:\win_native\hello_linux.ll >> %OUT% 2>&1
echo EMIT_LINUX_RC=%errorlevel% >> %OUT%
findstr /C:"target datalayout" /C:"target triple" C:\win_native\hello_linux.ll >> %OUT% 2>&1
echo == EMIT_TARGET_WINDOWS == >> %OUT%
anlangc.exe --target windows emit-llvm examples\hello\hello.anl C:\win_native\hello_win.ll >> %OUT% 2>&1
echo EMIT_WINDOWS_RC=%errorlevel% >> %OUT%
findstr /C:"target datalayout" /C:"target triple" C:\win_native\hello_win.ll >> %OUT% 2>&1
echo == BUILD_DRYRUN == >> %OUT%
anlangc.exe --target windows build examples\hello\hello.anl -o C:\win_native\hello_dry.exe --dry-run >> %OUT% 2>&1
echo BUILD_DRYRUN_RC=%errorlevel% >> %OUT%
echo == BUILD_SELF == >> %OUT%
anlangc.exe --target windows build examples\hello\hello.anl -o C:\win_native\hello_self.exe >> %OUT% 2>&1
echo BUILD_SELF_RC=%errorlevel% >> %OUT%
echo == RUN_NATIVE_HELLO == >> %OUT%
C:\win_native\native_hello.exe >> %OUT% 2>&1
echo NATIVE_HELLO_RC=%errorlevel% >> %OUT%
echo == RUN_NATIVE_SMOKE == >> %OUT%
C:\win_native\native_smoke.exe > C:\win_native\smoke_out.txt 2> C:\win_native\smoke_err.txt
echo NATIVE_SMOKE_RC=%errorlevel% >> %OUT%
echo --stdout-- >> %OUT%
type C:\win_native\smoke_out.txt >> %OUT%
echo --stderr-- >> %OUT%
type C:\win_native\smoke_err.txt >> %OUT%
echo == RUN_NATIVE_NET == >> %OUT%
C:\win_native\native_net.exe >> %OUT% 2>&1
echo NATIVE_NET_RC=%errorlevel% >> %OUT%
echo == RUN_NATIVE_CRYPTO == >> %OUT%
C:\win_native\native_crypto.exe >> %OUT% 2>&1
echo NATIVE_CRYPTO_RC=%errorlevel% >> %OUT%
echo == RUN_NATIVE_MISC == >> %OUT%
C:\win_native\native_misc.exe >> %OUT% 2>&1
echo NATIVE_MISC_RC=%errorlevel% >> %OUT%
echo == END WIN_NATIVE == >> %OUT%
```

### Raw guest output

Raw output was written by the guest to `\\host.lan\Data\win_native_out.txt`
(host path `/home/zwy/vms/share/win_native_out.txt`, 2112 bytes, SHA-256
`6eb381799f6c7435e14c2f6e51bf9829ae910299fd58f128f3d1459beb4dfe02`). It is
reproduced verbatim below with CRLF line endings normalized to LF.

```text
== VER == 

Microsoft Windows [Version 10.0.19045.2965]
== VERSION == 
anlangc 0.1.0
VERSION_RC=0 
== EMIT_DEFAULT == 
EMIT_DEFAULT_RC=0 
target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-windows-gnu"
== EMIT_TARGET_LINUX == 
EMIT_LINUX_RC=0 
target triple = "x86_64-pc-linux-gnu"
== EMIT_TARGET_WINDOWS == 
EMIT_WINDOWS_RC=0 
target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-windows-gnu"
== BUILD_DRYRUN == 
dry-run: clang -O2 --target=x86_64-pc-windows-gnu -c -x ir C:/Users/Docker/AppData/Local/Temp/anlangc-ir-XXXXXXd4zx6g -o C:/Users/Docker/AppData/Local/Temp/anlangc-ir-XXXXXXd4zx6g.o
dry-run: gcc -static -o 'C:\win_native\hello_dry.exe' C:/Users/Docker/AppData/Local/Temp/anlangc-ir-XXXXXXd4zx6g.o C:/win_native/libanlangrt.a -lws2_32 -ladvapi32 -lz -lm -lpthread
BUILD_DRYRUN_RC=0 
== BUILD_SELF == 
anlangc: spawn 'clang' failed: No such file or directory
BUILD_SELF_RC=127 
== RUN_NATIVE_HELLO == 
Hello, World!
NATIVE_HELLO_RC=0 
== RUN_NATIVE_SMOKE == 
NATIVE_SMOKE_RC=0 
--stdout-- 
win-native-smoke
true
true
ok
true
true
true
true
win-native-smoke-done
--stderr-- 
42
== RUN_NATIVE_NET == 
winverify-net-start
true
true
true
4
ping
4
pong
winverify-net-done
NATIVE_NET_RC=0 
== RUN_NATIVE_CRYPTO == 
winverify-crypto-start
ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
true
true
true
true
true
true
true
hello hello hello hello
true
winverify-crypto-done
NATIVE_CRYPTO_RC=0 
== RUN_NATIVE_MISC == 
winverify-misc-start
time
true
true
1970-01-01T00:00:00Z
true
process
true
C:/win_native
true
0
7
env
true
true
yes
true
true
fallback
true
fs
true
true
true
true
10
alpha-beta
true
true
true
true
1
true
true
a.txt
b.txt
true
true
a.txt
b.txt
true
true
true
true
false
true
true
true
true
symlink-probe
true
true
true
2
3
true
true
true
winverify-misc-done
NATIVE_MISC_RC=0 
== END WIN_NATIVE == 
```

The cross-built `native_misc.exe` output matches the earlier Windows
interpreter `RUN_MISC` transcript above line-for-line except that the
interpreted `anlangc.exe run` prints the returned value (`0`) as an extra
trailing line and the working directory differs (`C:/win_native` here vs
`C:/winverify`). `native_hello.exe`, `native_net.exe` and `native_crypto.exe`
similarly match their interpreter transcripts (ignoring the trailing printed
return value). The `BUILD_SELF` failure (exit `127`, missing `clang`) is
expected because the Windows 10 guest has no compiler toolchain; the
`BUILD_DRYRUN` command line is the same clang + MinGW link sequence produced
by the Linux cross driver.


## Platform-independent stdlib suite (2026-12-22)

Status date: 2026-12-22. This slice adds `tests/win_suite/` (11 self-contained
programs covering containers, strings, JSON, UTF-8, math, regex contract, fs,
process/env, time, os and threads/sync), the host/guest driver
`scripts/win_test_suite.sh`, the Linux gate `make win-suite-test`, and the
Windows 10 VM run of both the interpreter and cross-built native executables
against golden outputs. The suite table, commands and status are summarized in
[WINDOWS.md](WINDOWS.md).

### Host build, cross-build and staging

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

`build-windows` produced 11 PE32+ executables in `build-win/win_suite/`
(`containers`, `strings`, `json`, `utf8`, `math`, `regex_contract`, `fs`,
`process`, `time`, `os`, `threads`). `stage` copies `lib/std` and `lib/vendor`
(the JSON adapter imports `../vendor/anjson/anjson.anl`), the tests, golden
outputs, `build-win/anlangc.exe`, `build-win/libanlangrt.a` and the `.exe`
files. The emitted CRLF guest batch mirrors
`\\host.lan\Data\win_suite` to `C:\win_suite` with `robocopy /MIR`,
runs `anlangc.exe run tests\win_suite\<name>.anl` and
`exe\<name>.exe` for every suite entry, and appends the report to
`\\host.lan\Data\win_suite_out.txt`.

The guest agent polling loop was not active in this session, so the commands
were issued in the elevated Administrator `cmd.exe` console (via the local
QEMU VNC console):

```bat
copy /Y \\host.lan\Data\run.cmd
run.cmd
```

The guest wrote `\\host.lan\Data\win_suite_out.txt` (host path
`/home/zwy/vms/share/win_suite_out.txt`, 9747 bytes, 1412 CRLF lines, SHA-256
`604277b1b79963aa666668fd577a7306ac429eb76224e1e66502642e931434b7`).
Every interpreter and native section matched its golden file
(`tests/win_suite/<name>.expected`, or `<name>.expected.windows` for the
Windows regex ENOSYS and `epoll` ENOSYS contracts) and every `*_RC` marker was
`0`.

### Raw guest output

CRLF line endings normalized to LF; otherwise verbatim:

```text
== WIN_SUITE_START == 

Microsoft Windows [Version 10.0.19045.2965]
== VERSION == 
anlangc 0.1.0
VERSION_RC=0 
== containers INTERP == 
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
0
containers_INTERP_RC=0 
== containers NATIVE == 
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
containers_NATIVE_RC=0 
== strings INTERP == 
strings-core
true
false
6
true
false
abcd
cde
2
18446744073709551615
true
true
true
3
X-b-X
X-b-a
ababab
hi
hi  
  hi
ABC-Z
abc-z
-1
1
0
strings-parse-format
12345
7
7
0
42
-9223372036854775808
99
255
0
10
-255
35
123
-45
ff
2.50
true
true
007
7..
strings-split-case
2
0
3
b

1

true
true
true
true
XXbB
3
bb
3
b
strings-uuid-distance
true
true
false
550e8400-e29b-41d4-a716-446655440000
550e8400-e29b-41d4-a716-446655440000
4
World
X
a
3
1
99
strings-strbuf
true
true
true
6
id=42!
strings-ok
0
strings_INTERP_RC=0 
== strings NATIVE == 
strings-core
true
false
6
true
false
abcd
cde
2
18446744073709551615
true
true
true
3
X-b-X
X-b-a
ababab
hi
hi  
  hi
ABC-Z
abc-z
-1
1
0
strings-parse-format
12345
7
7
0
42
-9223372036854775808
99
255
0
10
-255
35
123
-45
ff
2.50
true
true
007
7..
strings-split-case
2
0
3
b

1

true
true
true
true
XXbB
3
bb
3
b
strings-uuid-distance
true
true
false
550e8400-e29b-41d4-a716-446655440000
550e8400-e29b-41d4-a716-446655440000
4
World
X
a
3
1
99
strings-strbuf
true
true
true
6
id=42!
strings-ok
strings_NATIVE_RC=0 
== json INTERP == 
json-escape
"a\"b\\c"
line\nnext\t\"q\"
line
nextA
FB
18446744073709551615
-7
true
null
json-validate
true
true
true
true
true
false
false
false
false
false
false
false
4
2
0
json-writer
{"a":[1,{"b":"x"}]}
MIN
{
  "a": [
    1,
    2
  ]
}
PRETTY
PRETTY
json-parse-query
true
7
42
42
3.5
true
hi
20
9
3
6
0
2
v
true
json-pointer
a~1b~0c
a/b~c
FB
/a/b~1c
FB
20
10
5
true
6
2
none
77
json-ok
0
json_INTERP_RC=0 
== json NATIVE == 
json-escape
"a\"b\\c"
line\nnext\t\"q\"
line
nextA
FB
18446744073709551615
-7
true
null
json-validate
true
true
true
true
true
false
false
false
false
false
false
false
4
2
0
json-writer
{"a":[1,{"b":"x"}]}
MIN
{
  "a": [
    1,
    2
  ]
}
PRETTY
PRETTY
json-parse-query
true
7
42
42
3.5
true
hi
20
9
3
6
0
2
v
true
json-pointer
a~1b~0c
a/b~c
FB
/a/b~1c
FB
20
10
5
true
6
2
none
77
json-ok
json_NATIVE_RC=0 
== utf8 INTERP == 
utf8-core
true
true
true
true
5
2
233
128512
65533
é
😀
􏿿
1
3
6
128512
65533
él
😀

utf8-transcode
8
aé😀
8
aé😀
12
aé😀
12
aé😀
FB
FB
ok
a
aé
aé中
utf8-props-case
true
false
false
true
true
false
true
false
true
true
true
true
1
2
9
ABCÉ
abcé
abc
hi
utf8-grapheme-norm
3
👍🏽

👍🏽é
é
é
true
false
true
false
한
utf8-ok
0
utf8_INTERP_RC=0 
== utf8 NATIVE == 
utf8-core
true
true
true
true
5
2
233
128512
65533
é
😀
􏿿
1
3
6
128512
65533
él
😀

utf8-transcode
8
aé😀
8
aé😀
12
aé😀
12
aé😀
FB
FB
ok
a
aé
aé中
utf8-props-case
true
false
false
true
true
false
true
false
true
true
true
true
1
2
9
ABCÉ
abcé
abc
hi
utf8-grapheme-norm
3
👍🏽

👍🏽é
é
é
true
false
true
false
한
utf8-ok
utf8_NATIVE_RC=0 
== math INTERP == 
math-int
6
0
42
0
1024
445
0
4
9
10
12
-3
-2
2
0
3628800
0
120
0
60
12
13
3
0
math-prime
true
false
true
false
true
false
false
2
97
0
89
math-f64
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
true
true
true
true
true
true
true
math-ok
0
math_INTERP_RC=0 
== math NATIVE == 
math-int
6
0
42
0
1024
445
0
4
9
10
12
-3
-2
2
0
3628800
0
120
0
60
12
13
3
0
math-prime
true
false
true
false
true
false
false
2
97
0
89
math-f64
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
true
true
true
true
true
true
true
math-ok
math_NATIVE_RC=0 
== regex_contract INTERP == 
regex-contract
regex-enosys
true
false
true
false
true
true
true
regex-contract-ok
0
regex_contract_INTERP_RC=0 
== regex_contract NATIVE == 
regex-contract
regex-enosys
true
false
true
false
true
true
true
regex-contract-ok
regex_contract_NATIVE_RC=0 
== fs INTERP == 
fs-basic
true
true
true
true
10
alpha-beta
true
true
true
1
2
0
true
true
true
alpha
6
beta
0
true
true
fs-tree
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
true
true
false
fs-path
c.txt
/a/b
txt

/a/b/c.txt
/a/b/c.txt
true
false
/a/c/d
FB
true
false
true
false
true
../d/e
FB
c
/a/b/c.md
true
true
false
3
b

/a/b
fs-ok
0
fs_INTERP_RC=0 
== fs NATIVE == 
fs-basic
true
true
true
true
10
alpha-beta
true
true
true
1
2
0
true
true
true
alpha
6
beta
0
true
true
fs-tree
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
true
true
false
fs-path
c.txt
/a/b
txt

/a/b/c.txt
/a/b/c.txt
true
false
/a/c/d
FB
true
false
true
false
true
../d/e
FB
c
/a/b/c.md
true
true
false
3
b

/a/b
fs-ok
fs_NATIVE_RC=0 
== process INTERP == 
process-core
true
true
true
0
3
true
false
ok
ENOENT
ETIMEDOUT
EUNKNOWN
true
false
true
process-env
true
false
true
true
hello
true
true
world
true
fallback
true
true
true
true
true
true
process-ok
0
process_INTERP_RC=0 
== process NATIVE == 
process-core
true
true
true
0
3
true
false
ok
ENOENT
ETIMEDOUT
EUNKNOWN
true
false
true
process-env
true
false
true
true
hello
true
true
world
true
fallback
true
true
true
true
true
true
process-ok
process_NATIVE_RC=0 
== time INTERP == 
time-live
true
true
true
time-format
1970-01-01T00:00:00Z
2023-11-14T22:13:20Z
1969-12-31T23:59:59Z
9999-12-31T23:59:59Z
FB
2023
11
14
22
13
20
2
318
1970-01-01T01:30:00+01:30
1970-01-01T01:16:40-01:30
1970-01-01T18:30:00-05:30
FB
1700000000
7
1709164800
1
1709164800
-1
1
Thu, 01 Jan 1970 00:00:00 GMT
0
9
0
2
2023
46
2023-11-14
1699920000
1
time-duration
1002000003
1002000
1002
3
5000000
3000
2000
time-ok
0
time_INTERP_RC=0 
== time NATIVE == 
time-live
true
true
true
time-format
1970-01-01T00:00:00Z
2023-11-14T22:13:20Z
1969-12-31T23:59:59Z
9999-12-31T23:59:59Z
FB
2023
11
14
22
13
20
2
318
1970-01-01T01:30:00+01:30
1970-01-01T01:16:40-01:30
1970-01-01T18:30:00-05:30
FB
1700000000
7
1709164800
1
1709164800
-1
1
Thu, 01 Jan 1970 00:00:00 GMT
0
9
0
2
2023
46
2023-11-14
1699920000
1
time-duration
1002000003
1002000
1002
3
5000000
3000
2000
time-ok
time_NATIVE_RC=0 
== os INTERP == 
os-file
true
8
true
8
1
true
true
true
8
1
hello
0
hello-os
true
true
-1
true
-1
0
true
false
true
false
os-pipe-fd
-1
true
true
true
4
ping
true
true
3
dup
true
20
2
d2
true
-1
true
true
true
os-fcntl
true
true
true
2048
true
true
1
1
-1
true
false
true
-1
true
-1
true
true
true
os-platform-contract
epoll-enosys
true
-1
true
os-ok
0
os_INTERP_RC=0 
== os NATIVE == 
os-file
true
8
true
8
1
true
true
true
8
1
hello
0
hello-os
true
true
-1
true
-1
0
true
false
true
false
os-pipe-fd
-1
true
true
true
4
ping
true
true
3
dup
true
20
2
d2
true
-1
true
true
true
os-fcntl
true
true
true
2048
true
true
1
1
-1
true
false
true
-1
true
-1
true
true
true
os-platform-contract
epoll-enosys
true
-1
true
os-ok
os_NATIVE_RC=0 
== threads INTERP == 
threads-atomic
true
0
true
7
7
10
true
11
false
11
true
threads-spawn
true
true
true
0
0
2000
0
0
0
0
true
3
true
false
threads-mutex
true
true
false
true
true
true
true
true
true
true
true
false
false
1
threads-ok
0
threads_INTERP_RC=0 
== threads NATIVE == 
threads-atomic
true
0
true
7
7
10
true
11
false
11
true
threads-spawn
true
true
true
0
0
2000
0
0
0
0
true
3
true
false
threads-mutex
true
true
false
true
true
true
true
true
true
true
true
false
false
1
threads-ok
threads_NATIVE_RC=0 
== WIN_SUITE_DONE == 
```

## Windows distribution packaging slice (2026-12-22)

Built the deterministic Windows distribution zip on the Linux host with
`scripts/win_package.sh --skip-build --out dist/windows` (Makefile.win a
release `-O2` build with `-ffile-prefix-map`, `ar rcsD` and
`-Wl,--no-insert-timestamp`), then verified it on the Windows 10
10.0.19045.2965 QEMU guest through the share:

```sh
STAGE=/home/zwy/vms/share/win_packaging
cp dist/windows/anlangc-0.1.0-windows-x86_64.zip \
   dist/windows/anlangc-0.1.0-windows-x86_64.zip.sha256 \
   dist/windows/anlangc-0.1.0-windows-x86_64.manifest.json "$STAGE"/
# guest: copy the three files to C:\win_packaging, certutil SHA-256,
# PowerShell Expand-Archive, anlangc.exe --version / run hello,
# run examples\stdlib\demo.anl, run tests\win_suite\containers.anl,
# smoke.cmd, install.cmd C:\anlang-installed (run installed hello),
# PowerShell Get-FileHash over manifest.json, uninstall.cmd.
```

Package SHA-256:
`4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58`
(2,459,312 bytes). Raw guest report (3,290 bytes, SHA-256
`827241b19aa8373400a9ba6f1f03ab65e9705755fe4eacb0fcb6c9aa6efb7724`,
CRLF preserved) are stored in
[docs/evidence/windows/win-packaging/](evidence/windows/win-packaging/) with
per-artifact details in its `README.md`; the console screenshot (SHA-256
`d40fc06b0a9fabb38e3593572ac4ef6e0036afe2fcc4303997b5ec2aabae88ee`) is kept
outside the text-only evidence tree at
[docs/assets/evidence/win-packaging-console.png](assets/evidence/win-packaging-console.png). Every guest section exited `0`:
`CERTUTIL_RC=0`, `EXTRACT_RC=0`, `VERSION_RC=0`, `HELLO_RC=0`,
`STDLIB_DEMO_RC=0`, `STDLIB_SMOKE_RC=0`, `SMOKE_CMD_RC=0`, `INSTALL_RC=0`,
`INSTALLED_VERSION_RC=0`, `INSTALLED_HELLO_RC=0`,
`MANIFEST_CHECK_RC=0` (`FILES_CHECKED=263 BAD=0`), `UNINSTALL_RC=0`,
`UNINSTALL_CLEAN`.

Raw guest output (CRLF normalized to LF; trailing spaces trimmed; verbatim
CRLF copy in docs/evidence/windows/win-packaging/raw_output.txt):

```text
== WIN PACKAGING START ==

Microsoft Windows [Version 10.0.19045.2965]
== COPY ==
        1 file(s) copied.
        1 file(s) copied.
        1 file(s) copied.
== SHA256_FILE ==
4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58  anlangc-0.1.0-windows-x86_64.zip
== SHA256_CERTUTIL ==
SHA256 hash of anlangc-0.1.0-windows-x86_64.zip:
4eda2d1d7ed3099aadd5d296d575f6ef3392b8d46fa79e03218de4e68eee8e58
CertUtil: -hashfile command completed successfully.
CERTUTIL_RC=0
== EXTRACT ==
EXTRACT_RC=0
== FILES ==
anlangc.exe
examples
install.cmd
lib
libanlangrt.a
LICENSE
manifest.json
README.md
README.zh-CN.md
smoke.cmd
tests
third_party
THIRD_PARTY_NOTICES.md
uninstall.cmd
VERSION
== VERSION ==
anlangc 0.1.0
VERSION_RC=0
== HELLO ==
Hello, World!
0
HELLO_RC=0
== STDLIB_DEMO ==
stdlib demo
6
5
true
8
anlang
6
true
Hello, anlang
anlang
7
true
true
true
Hello, anlang-lang
3
beta
3
alpha-beta-gamma
6
1
1
true
true
13
21
0
STDLIB_DEMO_RC=0
== STDLIB_SMOKE ==
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
0
STDLIB_SMOKE_RC=0
== SMOKE_CMD ==
== AnLangCode smoke: version ==
anlangc 0.1.0
== AnLangCode smoke: hello ==
check ok: example.hello
Hello, World!
0
== AnLangCode smoke: stdlib ==
stdlib demo
6
5
true
8
anlang
6
true
Hello, anlang
anlang
7
true
true
true
Hello, anlang-lang
3
beta
3
alpha-beta-gamma
6
1
1
true
true
13
21
0
containers-vec
true
true
true
true
3
20
99
true
30
87
true
false
77
10
77
true
false
99
7
10
true
14
true
1
0
true
3
bc
containers-deque
true
8
true
true
true
3
0
2
9
0
2
1
true
42
false
true
0
7
0
8
containers-bitset
true
72
true
true
true
true
true
false
true
4
0
70
true
false
true
true
2
true
-1
-1
0
containers-pq
true
true
true
3
1
10
true
1
11
true
5
50
true
0
99
false
true
containers-map-set
true
true
true
2
111
7
true
true
false
1
1
2
1
200
0
true
true
false
true
true
2
true
true
false
true
3
true
true
true
1
true
false
true
2
false
true
false
0
containers-ok
0
AnLangCode smoke ok
SMOKE_CMD_RC=0
== INSTALL ==
Installed AnLangCode to "C:\anlang-installed"
Run "C:\anlang-installed\anlangc.exe --version" or add "C:\anlang-installed" to PATH.
INSTALL_RC=0
anlangc 0.1.0
INSTALLED_VERSION_RC=0
Hello, World!
0
INSTALLED_HELLO_RC=0
== MANIFEST_CHECK ==
FILES_CHECKED=263 BAD=0
MANIFEST_CHECK_RC=0
== UNINSTALL ==
Removed "C:\anlang-installed"
UNINSTALL_RC=0
UNINSTALL_CLEAN
== END WIN PACKAGING ==
```
