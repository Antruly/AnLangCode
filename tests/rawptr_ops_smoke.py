#!/usr/bin/env python3
"""Verify unsafe raw pointer parsing, checking, validation and Core lowering."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlrawptrops-"))
try:
    fixture = ROOT / "tests/cases/rawptr_ops.anl"
    lowered = run([str(ANLANG), "lower", str(fixture)])
    if lowered.returncode != 0:
        fail("lower failed", lowered.stderr)
    lowtext = lowered.stdout.decode("utf-8", "replace")
    for needle in ["(ptr.addr $x)", "(ptr.load ", "(ptr.store ",
                   "(ptr.offset ", "(ptr.from_u64 header", "(ptr.is_null ",
                   "(ptr-mut u32)", "(ptr-mut header)", "(repr c)"]:
        if needle not in lowtext:
            fail(f"lower output missing {needle!r}", lowtext)
    if "(rawptr" in lowtext:
        fail("lower output still contains rawptr types", lowtext)

    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0:
        fail("check of rawptr_ops failed", checked.stdout, checked.stderr)

    lowered_file = tmp / "rawptr_ops.anlir"
    lowered_file.write_bytes(lowered.stdout)
    recheck = run([str(ANLANG), "check", str(lowered_file)])
    if recheck.returncode != 0:
        fail("lowered Core output failed check", recheck.stdout, recheck.stderr)

    negative = [
        ("tests/cases/rawptr_bad_unsafe.anl", "E_UNSAFE_CONTEXT"),
        ("tests/cases/rawptr_bad_store_const.anl", "E_TYPE_MISMATCH"),
        ("tests/cases/rawptr_bad_offset_ty.anl", "E_TYPE_MISMATCH"),
        ("tests/cases/rawptr_bad_place.anl", "E_PLACE_INVALID"),
        ("tests/cases/rawptr_bad_weaken.anl", "E_TYPE_MISMATCH"),
        ("tests/cases/rawptr_bad_core_unsafe.anlir", "E_UNSAFE_CONTEXT"),
        ("tests/cases/rawptr_bad_escape.anl", "E_REGION_ESCAPE"),
    ]
    for rel, code in negative:
        r = run([str(ANLANG), "check", str(ROOT / rel)])
        combined = (r.stdout + r.stderr).decode("utf-8", "replace")
        if r.returncode == 0 or code not in combined:
            fail(f"{rel}: expected nonzero check with {code}",
                 "rc: " + str(r.returncode), "combined: " + combined)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("rawptr ops smoke ok")
