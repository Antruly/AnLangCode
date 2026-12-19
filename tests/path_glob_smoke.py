#!/usr/bin/env python3
"""Verify std.path glob_match helper on interpreter and native backends."""
import subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="anlglob-"))
nul_file = tmp / "nul.bin"
nul_file.write_bytes(b"a\x00b")
src = tmp / "glob.anl"
src.write_text(f'''(anl 1 (module globtest)
  (import "{ROOT}/lib/std/path.anl" (only glob_match))
  (import "{ROOT}/lib/std/fs.anl" (only read_file))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let nul (call read_file "{nul_file}"))
    (call println_bool (call glob_match "*" "abc"))
    (call println_bool (call glob_match "*" ""))
    (call println_bool (call glob_match "" ""))
    (call println_bool (call glob_match "" "a"))
    (call println_bool (call glob_match "a*c" "abc"))
    (call println_bool (call glob_match "a*c" "ac"))
    (call println_bool (call glob_match "a*c" "abbbbbc"))
    (call println_bool (call glob_match "a*c" "abd"))
    (call println_bool (call glob_match "a?c" "abc"))
    (call println_bool (call glob_match "a?c" "ac"))
    (call println_bool (call glob_match "a?c" "abbc"))
    (call println_bool (call glob_match "a/*/c" "a/b/c"))
    (call println_bool (call glob_match "a/*/c" "a/b/d/c"))
    (call println_bool (call glob_match "*.anl" "x.anl"))
    (call println_bool (call glob_match "*.anl" "a/x.anl"))
    (call println_bool (call glob_match "*.anl" ".anl"))
    (call println_bool (call glob_match "a**b" "ab"))
    (call println_bool (call glob_match "a**b" "axyb"))
    (call println_bool (call glob_match "**" "a/b"))
    (call println_bool (call glob_match "a[b]c" "a[b]c"))
    (call println_bool (call glob_match "a[b]c" "abc"))
    (call println_bool (call glob_match "a\\\\b" "a\\\\b"))
    (call println_bool (call glob_match "*a*a*a*a*a*a*a*a*a*a*b" "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaac"))
    (call println_bool (call glob_match nul "abc"))
    (call println_bool (call glob_match "*" nul))
    (return (const u32 0))))
''')
expected = (b"true\ntrue\ntrue\nfalse\ntrue\ntrue\ntrue\nfalse\ntrue\nfalse\nfalse\n"
            b"true\nfalse\ntrue\nfalse\ntrue\ntrue\ntrue\nfalse\ntrue\nfalse\ntrue\n"
            b"false\nfalse\nfalse\n")
t0 = time.monotonic()
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
interp_elapsed = time.monotonic() - t0
out = ri.stdout
if out == expected + b"0\n":
    out = expected
exe = tmp / "globtest"
t0 = time.monotonic()
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
build_elapsed = time.monotonic() - t0
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
t0 = time.monotonic()
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
native_elapsed = time.monotonic() - t0
if (rn.returncode != 0 or out != expected or rn.stdout != expected
        or interp_elapsed > 10 or native_elapsed > 10):
    print("interp:", out); print("native:", rn.stdout)
    print(f"elapsed: interp={interp_elapsed:.3f}s build={build_elapsed:.3f}s native={native_elapsed:.3f}s")
    print(ri.stderr.decode()); print(rn.stderr.decode()); sys.exit(1)
print("path glob smoke ok")
