#!/usr/bin/env python3
"""Verify LLVM lowering of raw pointer operations and repr(C) layout."""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")


def fail(label, *details):
    print(label)
    for detail in details:
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        print(detail)
    sys.exit(1)


def run(cmd):
    return subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def emit_llvm(tmp, name, rel):
    fixture = ROOT / rel
    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0:
        fail(f"{rel}: check failed", checked.stdout, checked.stderr)
    out = tmp / f"{name}.ll"
    emitted = run([str(ANLANG), "emit-llvm", str(fixture), str(out)])
    if emitted.returncode != 0 or emitted.stderr:
        fail(f"{rel}: emit-llvm failed", emitted.stdout, emitted.stderr)
    return out.read_text(encoding="utf-8")


def check_policy(rel, ll):
    for banned in ("nonnull", "dereferenceable", "!tbaa", "!noalias"):
        if banned in ll:
            fail(f"{rel}: emitted IR contains forbidden {banned!r}")
    loaded = set(re.findall(r"^\s*(%[^\s=]+)\s*=\s*load\b", ll, re.M))
    for line in ll.splitlines():
        m = re.search(r"^\s*(%[^\s=]+)\s*=\s*freeze\b", line)
        if m and m.group(1) in loaded:
            fail(f"{rel}: freeze applied to load result {m.group(1)}", line)


def check_parity(rel, expected_return):
    fixture = ROOT / rel
    interp = run([str(ANLANG), "run", str(fixture)])
    expected_stdout = f"{expected_return}\n".encode()
    if interp.returncode != 0 or interp.stderr:
        fail(f"{rel}: interpreter run failed",
             "rc: " + str(interp.returncode),
             interp.stdout, interp.stderr)
    if interp.stdout != expected_stdout:
        fail(f"{rel}: interpreter stdout {interp.stdout!r}, "
             f"expected {expected_stdout!r}")
    native = run([str(ANLANG), "native-run", str(fixture)])
    # The interpreter prints the program return value on stdout and exits 0;
    # the native executable exposes the same return value as its exit status.
    if native.returncode != expected_return:
        fail(f"{rel}: native-run exit status {native.returncode}, "
             f"expected {expected_return}",
             native.stdout, native.stderr)
    if native.stdout or native.stderr:
        fail(f"{rel}: native-run emitted unexpected output",
             native.stdout, native.stderr)


tmp = Path(tempfile.mkdtemp(prefix="anlrawptrllvm-"))
try:
    ops_rel = "tests/cases/rawptr_ops.anl"
    ops_ll = emit_llvm(tmp, "rawptr_ops", ops_rel)
    check_policy(ops_rel, ops_ll)

    gep_lines = [line for line in ops_ll.splitlines()
                 if "getelementptr" in line]
    if not gep_lines:
        fail(f"{ops_rel}: emitted IR has no getelementptr")
    if not any("getelementptr i8" in line and "inbounds" not in line
               for line in gep_lines):
        fail(f"{ops_rel}: missing non-inbounds getelementptr i8 for ptr.offset",
             "\n".join(gep_lines))
    for line in gep_lines:
        if "getelementptr i8" in line and "inbounds" in line:
            fail(f"{ops_rel}: ptr.offset GEP must not use inbounds", line)

    lines = ops_ll.splitlines()
    if not any(re.search(r"=\s*load\b.*\balign\b", line) for line in lines):
        fail(f"{ops_rel}: emitted IR has no aligned load")
    if not any(re.search(r"^\s*store\b.*\balign\b", line) for line in lines):
        fail(f"{ops_rel}: emitted IR has no aligned store")
    if "inttoptr " not in ops_ll:
        fail(f"{ops_rel}: emitted IR has no inttoptr")

    native_rel = "tests/cases/rawptr_native_pos.anl"
    native_ll = emit_llvm(tmp, "rawptr_native_pos", native_rel)
    check_policy(native_rel, native_ll)
    if "ptrtoint " not in native_ll:
        fail(f"{native_rel}: emitted IR has no ptrtoint")
    if "inttoptr " not in native_ll:
        fail(f"{native_rel}: emitted IR has no inttoptr")
    if "%struct.packed_pair = type <{" not in native_ll:
        fail(f"{native_rel}: packed struct type was not emitted as packed")
    if not any(re.search(r"=\s*load\s+i32,.*\balign 1\b", line)
               for line in native_ll.splitlines()):
        fail(f"{native_rel}: packed u32 field access missing align 1")
    if "getelementptr inbounds i8" in native_ll:
        fail(f"{native_rel}: unexpected inbounds i8 GEP")

    check_parity(ops_rel, 11)
    check_parity(native_rel, 0)

    # Sanitized builds are optional; do not require make sanitize here.
    san = ROOT / "build-san" / "anlangc"
    if san.exists():
        r = run([str(san), "native-run", str(ROOT / native_rel)])
        if r.returncode != 0 or r.stdout or r.stderr:
            fail("sanitized native-run of rawptr_native_pos failed",
                 "rc: " + str(r.returncode), r.stdout, r.stderr)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("rawptr llvm smoke ok")
