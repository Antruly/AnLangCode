#!/usr/bin/env python3
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kw)


def fail(msg, proc=None):
    print(msg)
    if proc is not None:
        print("rc:", proc.returncode)
        print("stdout:", proc.stdout.decode(errors="replace"))
        print("stderr:", proc.stderr.decode(errors="replace"))
    sys.exit(1)


# b: debug build of the line-table fixture compiles and runs
out_dir = ROOT / "build" / "debug"
out_dir.mkdir(parents=True, exist_ok=True)
demo = out_dir / "debug_demo"
p = run([str(CLI), "build", "tests/cases/debug_demo.anl", "-o", str(demo), "--debug"])
if p.returncode != 0:
    fail("debug_demo build failed", p)
r = run([str(demo)])
if r.returncode != 0 or r.stdout != b"20\n":
    fail("debug_demo run failed", r)

# c: decoded line table has at least 5 distinct source lines including line 18
p = run(["readelf", "--debug-dump=decodedline", str(demo)])
if p.returncode != 0:
    fail("readelf decodedline failed", p)
text = p.stdout.decode(errors="replace")
lines = set(int(m) for m in re.findall(r"debug_demo\.anl\s+(\d+)\b", text))
if 18 not in lines or len(lines) < 5:
    fail(f"decodedline assertion failed: lines={sorted(lines)}", p)

# d: minimal DI info contains filename and subprogram names
p = run(["readelf", "--debug-dump=info", str(demo)])
info = p.stdout.decode(errors="replace")
for need in ("debug_demo.anl", "add2", "main"):
    if need not in info:
        fail(f"debug info missing {need!r}", p)

# e: gdb source line breakpoint works twice inside loop body
if shutil.which("gdb") is not None:
    p = run(["gdb", "-q", "-batch",
             "-ex", "break debug_demo.anl:18", "-ex", "run",
             "-ex", "info line *$pc", "-ex", "continue",
             "-ex", "info line *$pc", "-ex", "bt 2", "-ex", "quit",
             str(demo)])
    gout = p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")
    if "No line 18 in file" in gout or "debug_demo.anl:18" not in gout:
        fail("gdb line breakpoint failed", p)
    if len(re.findall(r'Line 18 of "debug_demo\.anl"', gout)) < 2:
        fail("gdb did not stop at line 18 twice", p)

# f: hello example line table
hello_dbg = Path(tempfile.mkdtemp(prefix="anldbg-")) / "hello_dbg"
p = run([str(CLI), "build", "examples/hello/hello.anl", "-o", str(hello_dbg), "--debug"])
if p.returncode != 0:
    fail("hello debug build failed", p)
p = run(["readelf", "--debug-dump=decodedline", str(hello_dbg)])
if p.returncode != 0 or b"hello.anl" not in p.stdout or not re.search(rb"hello\.anl\s+8\b", p.stdout):
    fail("hello decodedline missing line 8", p)
if shutil.which("gdb") is not None:
    p = run(["gdb", "-q", "-batch", "-ex", "break hello.anl:8", "-ex", "run",
             "-ex", "bt", "-ex", "quit", str(hello_dbg)])
    gout = p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")
    if "hello.anl:8" not in gout or "No line 8" in gout:
        fail("hello gdb break failed", p)

# g: release build and default emit-llvm contain no debug metadata
rel = Path(tempfile.mkdtemp(prefix="anlrel-")) / "hello_rel"
p = run([str(CLI), "build", "examples/hello/hello.anl", "-o", str(rel)])
if p.returncode != 0:
    fail("hello release build failed", p)
p = run(["readelf", "-S", str(rel)])
count = p.stdout.decode(errors="replace").count(".debug")
if count != 0:
    fail(f"release binary has {count} .debug sections", p)
p = run([str(CLI), "emit-llvm", "examples/hello/hello.anl"])
if p.returncode != 0 or b"!dbg" in p.stdout:
    fail("release emit-llvm contains !dbg", p)

# import-bearing source still builds with debug and runs
adv = Path(tempfile.mkdtemp(prefix="anladv-")) / "adv_dbg"
p = run([str(CLI), "build", "examples/advanced/demo.anl", "-o", str(adv), "--debug"])
if p.returncode != 0:
    fail("import debug build failed", p)

print("debug line smoke ok")
