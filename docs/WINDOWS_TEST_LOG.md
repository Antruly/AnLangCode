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
