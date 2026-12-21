#!/usr/bin/env python3
"""Windows native code generation smoke gate (Linux host).

Checks:
  * Linux `emit-llvm` output is byte-for-byte unchanged (fixture).
  * `--target windows` / `ANLANG_TARGET=windows` emit the COFF data layout
    and x86_64-pc-windows-gnu triple, with an otherwise identical IR body.
  * `build --dry-run` emits the expected clang and MinGW link arguments on
    both Linux and Windows targets (no external tools spawned).
  * When clang is available, the Windows IR compiles to a COFF object.
  * When clang + MinGW gcc + build-win/libanlangrt.a are available, a real
    Windows .exe is built for hello and the runtime smoke program, the PE
    header is checked, and Wine runs it if installed.
"""
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
FIXTURE = ROOT / "tests" / "win_native" / "linux_hello.ll"
HELLO = ROOT / "examples" / "hello" / "hello.anl"
SMOKE = ROOT / "tests" / "win_native" / "win_native_smoke.anl"

LINUX_TRIPLE = 'target triple = "x86_64-pc-linux-gnu"'
WIN_LAYOUT = ('target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-'
              'i64:64-i128:128-f80:128-n8:16:32:64-S128"')
WIN_TRIPLE = 'target triple = "x86_64-pc-windows-gnu"'


def fail(msg, proc=None):
    print("FAIL:", msg)
    if proc is not None:
        print("  rc:", proc.returncode)
        print("  stdout:", proc.stdout.decode("utf-8", "replace")[:2000])
        print("  stderr:", proc.stderr.decode("utf-8", "replace")[:2000])
    sys.exit(1)


def run(args, env=None, cwd=None):
    e = os.environ.copy()
    e.pop("ANLANG_TARGET", None)
    e.pop("ANLANG_CLANG", None)
    e.pop("ANLANG_MINGW_GCC", None)
    e.pop("ANLANG_RUNTIME_ARCHIVE", None)
    if env:
        e.update(env)
    return subprocess.run(args, cwd=str(cwd or ROOT), env=e,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def dry_lines(proc):
    out = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("dry-run: "):
            out.append(shlex.split(line[len("dry-run: "):]))
    return out


def emit_llvm(outdir, name, extra=None, env=None):
    out = outdir / name
    proc = run([str(CLI)] + (extra or []) +
               ["emit-llvm", str(HELLO), str(out)], env=env)
    if proc.returncode != 0:
        fail(f"emit-llvm failed ({extra}, {env})", proc)
    return out.read_bytes()


def has_arg(argv, value):
    return value in argv


def output_of(argv):
    if "-o" not in argv:
        return None
    idx = argv.index("-o")
    return argv[idx + 1] if idx + 1 < len(argv) else None


def find_tool_on_path(names):
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def check_pe64(path):
    data = path.read_bytes()
    if data[:2] != b"MZ":
        fail(f"{path} is not an MZ executable")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        fail(f"{path} missing PE signature")
    machine = struct.unpack_from("<H", data, pe + 4)[0]
    if machine != 0x8664:
        fail(f"{path} PE machine is 0x{machine:04x}, expected 0x8664")


def main():
    if not CLI.exists():
        fail("build/anlangc missing; run make first")
    with tempfile.TemporaryDirectory(prefix="anl-win-native-") as td:
        tmp = Path(td)

        # --- 1. Linux IR is byte-for-byte unchanged ---------------------
        expected_linux = FIXTURE.read_bytes()
        if not expected_linux.startswith(
                b"; anlang LLVM IR v1\n" + LINUX_TRIPLE.encode() + b"\n\n"):
            fail("fixture header malformed")
        linux_default = emit_llvm(tmp, "hello_default.ll")
        if linux_default != expected_linux:
            fail("default Linux IR differs from tests/win_native/linux_hello.ll")
        linux_explicit = emit_llvm(tmp, "hello_linux.ll",
                                   extra=["--target", "linux"])
        if linux_explicit != expected_linux:
            fail("--target linux IR differs from fixture")
        linux_eq = emit_llvm(tmp, "hello_linux_eq.ll",
                             extra=["--target=x86_64-pc-linux-gnu"])
        if linux_eq != expected_linux:
            fail("--target=x86_64-pc-linux-gnu IR differs from fixture")
        linux_env = emit_llvm(tmp, "hello_linux_env.ll",
                              env={"ANLANG_TARGET": "linux"})
        if linux_env != expected_linux:
            fail("ANLANG_TARGET=linux IR differs from fixture")
        if b"target datalayout" in linux_default:
            fail("Linux IR unexpectedly gained target datalayout")

        # Interpreter/native Linux parity for hello.
        interp = run([str(CLI), "run", str(HELLO)])
        native = run([str(CLI), "native-run", str(HELLO)])
        if interp.returncode != 0 or native.returncode != 0:
            fail("Linux hello interpreter/native-run failed", native)
        if not interp.stdout.startswith(b"Hello, World!") or \
                native.stdout != b"Hello, World!\n":
            fail(f"Linux hello parity mismatch: interp={interp.stdout!r} "
                 f"native={native.stdout!r}")
        print("ok: Linux IR unchanged and hello parity")

        # --- 2. Windows target IR header/body ----------------------------
        win_variants = [
            ("target flag", ["--target", "windows"], None),
            ("target triple flag", ["--target=x86_64-pc-windows-gnu"], None),
            ("target alias", ["--target=x86_64-w64-windows-gnu"], None),
            ("env", None, {"ANLANG_TARGET": "windows"}),
        ]
        linux_body = expected_linux.split(b"\n\n", 1)[1]
        for label, extra, env in win_variants:
            data = emit_llvm(tmp, "hello_win.ll", extra=extra, env=env)
            want_header = ("; anlang LLVM IR v1\n" + WIN_LAYOUT + "\n" +
                           WIN_TRIPLE + "\n\n").encode()
            if not data.startswith(want_header):
                fail(f"Windows IR header mismatch for {label}: "
                     f"{data[:300]!r}")
            if data[len(want_header):] != linux_body:
                fail(f"Windows IR body differs from Linux body for {label}")
        # Platform-specific helper IR: Linux uses POSIX wait decoding and an
        # i64 timespec tv_nsec offset; Windows target uses direct system()
        # exit codes, 32-bit tv_nsec and backslash -> slash cwd normalization.
        misc = ROOT / "tests" / "win32" / "winverify_misc.anl"
        linux_misc = tmp / "misc_linux.ll"
        win_misc = tmp / "misc_win.ll"
        p = run([str(CLI), "--target", "linux", "emit-llvm", str(misc),
                 str(linux_misc)])
        if p.returncode != 0:
            fail("misc Linux emit-llvm failed", p)
        p = run([str(CLI), "--target", "windows", "emit-llvm", str(misc),
                 str(win_misc)])
        if p.returncode != 0:
            fail("misc Windows emit-llvm failed", p)
        ltext = linux_misc.read_bytes()
        wtext = win_misc.read_bytes()
        if b"and i32 %rc, 127" not in ltext or b"and i32 %rc, 127" in wtext:
            fail("process.run helper target mismatch")
        if b"icmp eq i8 %ch, 92" not in wtext or                 b"load i32, ptr %ns32p" not in wtext:
            fail("Windows time/cwd helper IR missing")
        if b"load i32, ptr %ns32p" in ltext:
            fail("Linux IR unexpectedly has Windows timespec helper")
        print("ok: Windows IR target/datalayout and shared body")

        # Invalid target rejected.
        bad = run([str(CLI), "--target", "plan9", "emit-llvm", str(HELLO)])
        if bad.returncode != 2 or b"invalid --target" not in bad.stderr:
            fail("invalid --target was not rejected with exit 2", bad)
        bad_env = run([str(CLI), "emit-llvm", str(HELLO)],
                      env={"ANLANG_TARGET": "plan9"})
        if bad_env.returncode != 2 or b"invalid ANLANG_TARGET" not in bad_env.stderr:
            fail("invalid ANLANG_TARGET was not rejected with exit 2", bad_env)

        # --- 3. Linux dry-run argument construction ----------------------
        linux_out = tmp / "linux_out"
        proc = run([str(CLI), "build", str(HELLO), "-o", str(linux_out),
                    "--dry-run"], env={"ANLANG_CLANG": "clang"})
        if proc.returncode != 0:
            fail("Linux build --dry-run failed", proc)
        lines = dry_lines(proc)
        if len(lines) != 1:
            fail(f"Linux dry-run expected 1 command, got {lines}", proc)
        argv = lines[0]
        if argv[0] != "clang":
            fail(f"Linux dry-run compiler mismatch: {argv}")
        if not has_arg(argv, "-O2") or not has_arg(argv, "-x") or \
                not has_arg(argv, "ir") or has_arg(argv, "--target=x86_64-pc-windows-gnu"):
            fail(f"Linux dry-run compile args wrong: {argv}")
        for flag in ("-lz", "-ldl", "-lm", "-lpthread"):
            if not has_arg(argv, flag):
                fail(f"Linux dry-run missing {flag}: {argv}")
        for flag in ("-lws2_32", "-ladvapi32"):
            if has_arg(argv, flag):
                fail(f"Linux dry-run unexpectedly has Windows lib {flag}: {argv}")
        if linux_out.exists() or Path(str(linux_out) + ".anlcache").exists():
            fail("Linux dry-run created output/cache")
        # Default Linux output name remains a.out.
        proc = run([str(CLI), "build", str(HELLO), "--dry-run"], cwd=tmp,
                   env={"ANLANG_CLANG": "clang"})
        if proc.returncode != 0:
            fail("Linux default output dry-run failed", proc)
        lines = dry_lines(proc)
        if len(lines) != 1 or output_of(lines[0]) != "a.out":
            fail(f"Linux default output not a.out: {lines}", proc)
        print("ok: Linux driver dry-run arguments")

        # --- 4. Windows dry-run argument construction --------------------
        fake_rt = tmp / "fake_libanlangrt.a"
        fake_rt.write_bytes(b"!<arch>\n")
        win_out = tmp / "hello.exe"
        win_env = {
            "ANLANG_CLANG": "clang",
            "ANLANG_MINGW_GCC": "x86_64-w64-mingw32-gcc",
            "ANLANG_RUNTIME_ARCHIVE": str(fake_rt),
        }
        proc = run([str(CLI), "--target", "windows", "build", str(HELLO),
                    "-o", str(win_out), "--dry-run"], env=win_env)
        if proc.returncode != 0:
            fail("Windows build --dry-run failed", proc)
        lines = dry_lines(proc)
        if len(lines) != 2:
            fail(f"Windows dry-run expected 2 commands, got {lines}", proc)
        compile_argv, link_argv = lines
        if compile_argv[0] != "clang" or \
                "--target=x86_64-pc-windows-gnu" not in compile_argv:
            fail(f"Windows compile argv wrong: {compile_argv}")
        for flag in ("-O2", "-c", "-x", "ir"):
            if not has_arg(compile_argv, flag):
                fail(f"Windows compile argv missing {flag}: {compile_argv}")
        if "-lz" in compile_argv or "-static" in compile_argv:
            fail(f"Windows compile argv has link flags: {compile_argv}")
        obj_arg = compile_argv[compile_argv.index("-o") + 1]
        if not obj_arg.endswith(".o"):
            fail(f"Windows compile object not .o: {obj_arg}")
        if link_argv[0] != "x86_64-w64-mingw32-gcc":
            fail(f"Windows linker argv wrong: {link_argv}")
        for flag in ("-static", "-lws2_32", "-ladvapi32", "-lz", "-lm",
                     "-lpthread", str(fake_rt), obj_arg, str(win_out)):
            if not has_arg(link_argv, flag):
                fail(f"Windows link argv missing {flag}: {link_argv}")
        if "-ldl" in link_argv:
            fail(f"Windows link argv unexpectedly links -ldl: {link_argv}")
        if win_out.exists():
            fail("Windows dry-run created output")
        # Env-selected target produces the same structure.
        proc = run([str(CLI), "build", str(HELLO), "-o", str(win_out),
                    "--dry-run"],
                   env={**win_env, "ANLANG_TARGET": "windows"})
        if proc.returncode != 0:
            fail("ANLANG_TARGET=windows dry-run failed", proc)
        env_lines = dry_lines(proc)
        if len(env_lines) != 2 or \
                "--target=x86_64-pc-windows-gnu" not in env_lines[0] or \
                "-lws2_32" not in env_lines[1]:
            fail(f"ANLANG_TARGET=windows argv wrong: {env_lines}", proc)
        # Debug flags propagate; default output is a.exe; shared defaults to
        # lib<stem>.dll and links -shared.
        proc = run([str(CLI), "--target", "windows", "build", str(HELLO),
                    "-o", str(win_out), "--debug", "--dry-run"], env=win_env)
        if proc.returncode != 0:
            fail("Windows debug dry-run failed", proc)
        dbg_compile = dry_lines(proc)[0]
        if "-O0" not in dbg_compile or "-g" not in dbg_compile:
            fail(f"Windows debug compile flags wrong: {dbg_compile}")
        proc = run([str(CLI), "--target", "windows", "build", str(HELLO),
                    "--dry-run"], cwd=tmp, env=win_env)
        if proc.returncode != 0:
            fail("Windows default output dry-run failed", proc)
        if output_of(dry_lines(proc)[1]) != "a.exe":
            fail(f"Windows default output not a.exe: {dry_lines(proc)}", proc)
        proc = run([str(CLI), "--target", "windows", "build", str(HELLO),
                    "--shared", "--dry-run"], cwd=tmp, env=win_env)
        if proc.returncode != 0:
            fail("Windows shared dry-run failed", proc)
        shared_link = dry_lines(proc)[1]
        if "-shared" not in shared_link or \
                output_of(shared_link) != "libhello.dll":
            fail(f"Windows shared argv wrong: {shared_link}", proc)
        # Cross native-run is rejected on Linux hosts.
        proc = run([str(CLI), "--target", "windows", "native-run", str(HELLO)])
        if proc.returncode != 2 or b"cannot execute a Windows-target program" \
                not in proc.stderr:
            fail("Windows cross native-run was not rejected", proc)
        print("ok: Windows driver dry-run arguments")

        # --- 5. Clang compiles the Windows IR to COFF --------------------
        clang = os.environ.get("ANLANG_CLANG") or shutil.which("clang")
        if clang:
            win_ll = tmp / "hello_win_compile.ll"
            win_ll.write_bytes(emit_llvm(tmp, "hello_win_compile.ll",
                                         extra=["--target", "windows"]))
            obj = tmp / "hello_win_compile.o"
            p = run([clang, "--target=x86_64-pc-windows-gnu", "-O2", "-c",
                     "-x", "ir", str(win_ll), "-o", str(obj)])
            if p.returncode != 0:
                fail("clang failed to compile Windows IR to COFF", p)
            head = obj.read_bytes()[:2]
            if head != b"\x64\x86":
                fail(f"COFF object machine bytes wrong: {head!r}")
            print("ok: clang compiled Windows IR to x86-64 COFF")
        else:
            print("skip: clang not found; Windows IR -> COFF not run")

        # --- 6. Real cross build + Wine when toolchain is present --------
        mingw = os.environ.get("ANLANG_MINGW_GCC") or find_tool_on_path(
            ["x86_64-w64-mingw32-gcc", "x86_64-w64-mingw32-gcc-16-posix",
             "x86_64-w64-mingw32-gcc-posix", "x86_64-w64-mingw32-gcc-8.1.0"])
        rt = os.environ.get("ANLANG_RUNTIME_ARCHIVE") or (
            ROOT / "build-win" / "libanlangrt.a"
            if (ROOT / "build-win" / "libanlangrt.a").exists() else None)
        if clang and mingw and rt:
            env = {
                "ANLANG_CLANG": clang,
                "ANLANG_MINGW_GCC": mingw,
                "ANLANG_RUNTIME_ARCHIVE": str(rt),
            }
            hello_exe = tmp / "hello_native.exe"
            p = run([str(CLI), "--target", "windows", "build", str(HELLO),
                     "-o", str(hello_exe)], env=env)
            if p.returncode != 0:
                fail("real Windows cross build of hello failed", p)
            check_pe64(hello_exe)
            smoke_exe = tmp / "smoke_native.exe"
            p = run([str(CLI), "--target", "windows", "build", str(SMOKE),
                     "-o", str(smoke_exe)], env=env)
            if p.returncode != 0:
                fail("real Windows cross build of runtime smoke failed", p)
            check_pe64(smoke_exe)
            misc_exe = tmp / "misc_native.exe"
            p = run([str(CLI), "--target", "windows", "build", str(misc),
                     "-o", str(misc_exe)], env=env)
            if p.returncode != 0:
                fail("real Windows cross build of winverify_misc failed", p)
            check_pe64(misc_exe)
            print("ok: real Windows PE32+ executables built (hello + smoke + misc)")
            wine = shutil.which("wine")
            if wine:
                r = run([wine, str(hello_exe)], env={"WINEDEBUG": "-all"})
                if r.returncode != 0 or \
                        r.stdout.replace(b"\r\n", b"\n") != b"Hello, World!\n":
                    fail("Wine execution of hello.exe failed", r)
                r = run([wine, str(smoke_exe)], env={"WINEDEBUG": "-all"})
                want_out = (b"win-native-smoke\n"
                            b"true\n"
                            b"true\n"
                            b"ok\n"
                            b"true\n"
                            b"true\n"
                            b"true\n"
                            b"true\n"
                            b"win-native-smoke-done\n")
                if r.returncode != 0 or \
                        r.stdout.replace(b"\r\n", b"\n") != want_out or \
                        r.stderr.replace(b"\r\n", b"\n") != b"42\n":
                    fail("Wine execution of runtime smoke.exe failed", r)
                r = run([wine, str(misc_exe)], env={"WINEDEBUG": "-all"})
                mout = r.stdout.replace(b"\r\n", b"\n")
                if r.returncode != 0 or \
                        b"winverify-misc-start" not in mout or \
                        b"winverify-misc-done" not in mout or \
                        b"\n0\n7\n" not in mout or b"\\" in mout:
                    fail("Wine execution of winverify_misc.exe failed", r)
                print("ok: Wine executed Windows hello.exe, smoke.exe and misc.exe")
            else:
                print("skip: wine not found; built .exe not executed")
        else:
            missing = []
            if not clang:
                missing.append("clang")
            if not mingw:
                missing.append("MinGW gcc (ANLANG_MINGW_GCC)")
            if not rt:
                missing.append("build-win/libanlangrt.a (or ANLANG_RUNTIME_ARCHIVE)")
            print("skip: real Windows cross build not run; missing " +
                  ", ".join(missing))

    print("win native smoke ok")


if __name__ == "__main__":
    main()
