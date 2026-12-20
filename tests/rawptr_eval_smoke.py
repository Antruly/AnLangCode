#!/usr/bin/env python3
"""Verify interpreter simulated raw pointer address space and traps."""
import re
import subprocess
import sys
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


def run_file(rel):
    return subprocess.run([str(ANLANG), "run", str(ROOT / rel)],
                          cwd=str(ROOT), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def check_stderr_clean(path, stderr):
    text = stderr.decode("utf-8", "replace")
    if "0x" in text.lower():
        fail(f"{path}: stderr contains host-address-like 0x data", stderr)
    if str(ROOT) in text or str(ANLANG) in text:
        fail(f"{path}: stderr contains an absolute path", stderr)
    if re.search(r"(^|\s)/", text):
        fail(f"{path}: stderr contains an absolute path", stderr)
    return text


positives = [
    ("tests/cases/rawptr_ops.anl", "11\n"),
    ("tests/cases/rawptr_eval_pos.anl", "0\n"),
]
for rel, expected_stdout in positives:
    checked = subprocess.run([str(ANLANG), "check", str(ROOT / rel)],
                             cwd=str(ROOT), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    if checked.returncode != 0:
        fail(f"{rel}: check failed", checked.stdout, checked.stderr)
    result = run_file(rel)
    if result.returncode != 0:
        fail(f"{rel}: expected exit 0, got {result.returncode}",
             result.stdout, result.stderr)
    out = result.stdout.decode("utf-8", "replace")
    if out != expected_stdout:
        fail(f"{rel}: expected stdout {expected_stdout!r}, got {out!r}",
             result.stderr)
    if result.stderr:
        fail(f"{rel}: expected empty stderr", result.stderr)

traps = [
    ("tests/cases/rawptr_trap_oob.anl",
     "raw memory error: out-of-bounds access", True),
    ("tests/cases/rawptr_trap_misaligned.anl",
     "raw memory error: misaligned access", True),
    ("tests/cases/rawptr_trap_null.anl",
     "raw memory error: null dereference", False),
    ("tests/cases/rawptr_trap_uninit.anl",
     "raw memory error: read of uninitialized memory", False),
    ("tests/cases/rawptr_trap_external.anl",
     "raw memory error: unknown external allocation", False),
    ("tests/cases/rawptr_trap_uaf.anlir",
     "raw memory error: use after free", True),
]
for rel, category, prefix in traps:
    result = run_file(rel)
    if result.returncode != 1:
        fail(f"{rel}: expected exit 1, got {result.returncode}",
             result.stdout, result.stderr)
    text = check_stderr_clean(rel, result.stderr)
    expected = category + "\n"
    matched = text.startswith(category) if prefix else text == expected
    if not matched:
        fail(f"{rel}: expected stderr {category!r}", result.stderr)
    if result.stdout:
        fail(f"{rel}: trap should not write stdout", result.stdout)

print("rawptr eval smoke ok")
