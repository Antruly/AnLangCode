#!/usr/bin/env python3
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

MAIN_SRC = """(anl 1
  (module incr.main)
  (import "util.anl" (only add_two))
  (fn main
    (params) (ret u32) (effects io)
    (println "Hello, World!")
    (let answer (call add_two (const u32 40)))
    (println answer)
    (return (const u32 0))))
"""

UTIL_SRC = """(anl 1
  (module incr.util)
  (fn add_two
    (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 2)))))
"""

HELLO = "Hello, World!\n"


def fail(msg, proc=None):
    print(msg)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode(errors="replace"))
        print("stderr:", proc.stderr.decode(errors="replace"))
    sys.exit(1)


tmp = Path(tempfile.mkdtemp(prefix="anlincr-"))
main_src = tmp / "main.anl"
util_src = tmp / "util.anl"
exe = tmp / "main"
dbg = tmp / "main_dbg"
main_src.write_text(MAIN_SRC)
util_src.write_text(UTIL_SRC)

real_clang = shutil.which("clang")
if real_clang is None:
    fail("clang not found")

wrapper = tmp / "clang-wrap.sh"
log = tmp / "clang-count.log"
wrapper.write_text(
    "#!/bin/sh\n"
    'echo call >> "$ANLANG_COUNT_LOG"\n'
    'exec "$ANLANG_REAL_CLANG" "$@"\n'
)
wrapper.chmod(0o755)
log.write_text("")

env = os.environ.copy()
env["ANLANG_CLANG"] = str(wrapper)
env["ANLANG_REAL_CLANG"] = real_clang
env["ANLANG_COUNT_LOG"] = str(log)


def clang_calls():
    return len(log.read_text().splitlines())


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=str(tmp), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kw)


def build(args, expect_calls, need_uptodate=False):
    before = clang_calls()
    p = run([str(CLI), "build"] + args)
    if p.returncode != 0:
        fail(f"build failed: {args}", p)
    if clang_calls() != expect_calls or expect_calls != before + (
            0 if need_uptodate else 1):
        fail(f"clang call count mismatch for {args}: got {clang_calls()}, "
             f"expected {expect_calls}", p)
    if need_uptodate and b"up to date" not in p.stderr:
        fail(f"missing up-to-date message for {args}", p)
    return p


def run_exe(path, expected):
    p = run([str(path)])
    if p.returncode != 0:
        fail(f"native run failed: {path}", p)
    if p.stdout.decode(errors="replace") != expected:
        fail(f"unexpected output for {path}: {p.stdout!r}, "
             f"expected {expected!r}", p)


# 1: first build compiles once
build([str(main_src), "-o", str(exe)], 1)
if not exe.exists() or not Path(str(exe) + ".anlcache").exists():
    fail("first build missing output or cache")
run_exe(exe, HELLO + "42\n")

# 2: unchanged rebuild hits the cache without invoking clang
build([str(main_src), "-o", str(exe)], 1, need_uptodate=True)
run_exe(exe, HELLO + "42\n")

# 3: --force always invokes clang
build([str(main_src), "-o", str(exe), "--force"], 2)
run_exe(exe, HELLO + "42\n")

# 4: editing the entry source invalidates the cache
main_src.write_text(MAIN_SRC.replace("(const u32 40)", "(const u32 50)"))
build([str(main_src), "-o", str(exe)], 3)
run_exe(exe, HELLO + "52\n")

# 5: restoring the entry and editing an imported file invalidates too
main_src.write_text(MAIN_SRC)
util_src.write_text(UTIL_SRC.replace("(const u32 2)", "(const u32 5)"))
build([str(main_src), "-o", str(exe)], 4)
run_exe(exe, HELLO + "45\n")

# 6: deleting the output rebuilds
exe.unlink()
build([str(main_src), "-o", str(exe)], 5)
run_exe(exe, HELLO + "45\n")

# 7: a corrupt cache file is ignored and rewritten
cache = Path(str(exe) + ".anlcache")
cache.write_text("{{{")
build([str(main_src), "-o", str(exe)], 6)
run_exe(exe, HELLO + "45\n")
build([str(main_src), "-o", str(exe)], 6, need_uptodate=True)

# 8: debug and release outputs keep independent caches
build([str(main_src), "-o", str(dbg), "--debug"], 7)
if not Path(str(dbg) + ".anlcache").exists():
    fail("debug build missing cache")
run_exe(dbg, HELLO + "45\n")
build([str(main_src), "-o", str(dbg), "--debug"], 7, need_uptodate=True)
build([str(main_src), "-o", str(exe)], 7, need_uptodate=True)
run_exe(dbg, HELLO + "45\n")
run_exe(exe, HELLO + "45\n")

print("incremental smoke ok")
