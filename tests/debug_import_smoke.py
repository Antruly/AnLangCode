#!/usr/bin/env python3
import re, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"

MAIN_SRC = """(anl 1
  (module debug_import.main)
  (import "util.anl" (only add_two))
  (fn main
    (params) (ret u32) (effects io)
    (let x (const u32 40))
    (println "debug import smoke")
    (println x)
    (let answer (call add_two (const u32 40)))
    (println answer)
    (return (const u32 0))))
"""

UTIL_SRC = """(anl 1
  (module debug_import.util)
  (fn add_two
    (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 2)))))
"""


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


tmp = Path(tempfile.mkdtemp(prefix="anlimpdbg-"))
main_src = tmp / "main.anl"
util_src = tmp / "util.anl"
main_src.write_text(MAIN_SRC)
util_src.write_text(UTIL_SRC)
exe = tmp / "main"

p = run([str(CLI), "build", str(main_src), "-o", str(exe), "--debug"])
if p.returncode != 0:
    fail("import debug build failed", p)

p = run([str(exe)])
if p.returncode != 0 or p.stdout != b"debug import smoke\n40\n42\n":
    fail("import debug run failed", p)

# Decoded line table maps back to original files/lines across imports.
p = run(["readelf", "--debug-dump=decodedline", str(exe)])
if p.returncode != 0:
    fail("readelf decodedline failed", p)
text = p.stdout.decode(errors="replace")
main_lines = set(int(m) for m in re.findall(r"main\.anl\s+(\d+)\b", text))
util_lines = set(int(m) for m in re.findall(r"util\.anl\s+(\d+)\b", text))
main_total = len(MAIN_SRC.splitlines())
util_total = len(UTIL_SRC.splitlines())
if len({8, 9, 10, 11} & main_lines) < 3:
    fail(f"main.anl original lines missing: {sorted(main_lines)}", p)
if 5 not in util_lines:
    fail(f"util.anl return line 5 missing: {sorted(util_lines)}", p)
if any(n > main_total for n in main_lines):
    fail(f"main.anl line out of range 1..{main_total}: {sorted(main_lines)}", p)
if any(n > util_total for n in util_lines):
    fail(f"util.anl line out of range 1..{util_total}: {sorted(util_lines)}", p)

if shutil.which("gdb") is not None:
    # Breakpoint in main at line 9 (let answer = add_two ...), locals visible.
    p = run(["gdb", "-q", "-batch",
             "-ex", f"break {main_src}:9", "-ex", "run",
             "-ex", "info line *$pc", "-ex", "info locals",
             "-ex", "print answer", "-ex", "quit", str(exe)])
    gout = p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")
    if "main.anl:9" not in gout or "No line 9" in gout:
        fail("gdb main.anl:9 breakpoint failed", p)
    if "answer" not in gout:
        fail("gdb main.anl:9 did not show answer", p)
    if not re.search(r"\$\d+ = ", gout):
        fail("gdb print answer at main.anl:9 failed", p)
    if not re.search(r'Line 9 of "(?:.*/)?main\.anl"', gout):
        fail("gdb info line did not report main.anl", p)

    # Breakpoint in imported file util.anl at the return line.
    p = run(["gdb", "-q", "-batch",
             "-ex", f"break {util_src}:5", "-ex", "run",
             "-ex", "info line *$pc", "-ex", "print x", "-ex", "bt 2",
             "-ex", "quit", str(exe)])
    gout = p.stdout.decode(errors="replace") + p.stderr.decode(errors="replace")
    if "util.anl:5" not in gout or "No line 5" in gout:
        fail("gdb util.anl:5 breakpoint failed", p)
    if not re.search(r'Line 5 of "(?:.*/)?util\.anl"', gout):
        fail("gdb info line did not report util.anl", p)
    if not re.search(r'\bx\s*=\s*40\b', gout):
        fail("gdb util.anl:5 print x failed", p)

print("debug import smoke ok")
