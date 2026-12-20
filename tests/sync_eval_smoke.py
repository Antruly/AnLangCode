#!/usr/bin/env python3
"""Verify interpreter execution of sync atomics, mutexes, condvars and TLS."""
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


def run_file(rel, entry=None, cwd=None):
    cmd = [str(ANLANG), "run", str(ROOT / rel)]
    if entry is not None:
        cmd.append(entry)
    return subprocess.run(cmd, cwd=str(cwd or ROOT), stdout=subprocess.PIPE,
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


tmp = Path(tempfile.mkdtemp(prefix="anlsynceval-"))
try:
    positives = [
        "tests/cases/sync_atomic_eval.anl",
        "tests/cases/sync_mutex_eval.anl",
    ]
    for rel in positives:
        checked = subprocess.run([str(ANLANG), "check", str(ROOT / rel)],
                                 cwd=str(tmp), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        if checked.returncode != 0:
            fail(f"{rel}: check failed", checked.stdout, checked.stderr)
        result = run_file(rel, cwd=tmp)
        if result.returncode != 0:
            fail(f"{rel}: expected exit 0, got {result.returncode}",
                 result.stdout, result.stderr)
        out = result.stdout.decode("utf-8", "replace")
        if out != "0\n":
            fail(f"{rel}: expected stdout '0\\n', got {out!r}",
                 result.stderr)
        if result.stderr:
            fail(f"{rel}: expected empty stderr", result.stderr)

    blocked = "tests/cases/sync_condvar_wouldblock.anl"
    result = run_file(blocked, cwd=tmp)
    if result.returncode != 1:
        fail(f"{blocked}: expected exit 1, got {result.returncode}",
             result.stdout, result.stderr)
    if result.stdout:
        fail(f"{blocked}: trap should not write stdout", result.stdout)
    text = check_stderr_clean(blocked, result.stderr)
    expected = "sync error: would block on condvar wait"
    if expected not in text.splitlines():
        fail(f"{blocked}: expected stderr line {expected!r}", result.stderr)

    stage_a = "tests/cases/sync_atomic_u64.anl"
    result = run_file(stage_a, entry="atomic_u64", cwd=tmp)
    if result.returncode != 0:
        fail(f"{stage_a}: expected exit 0, got {result.returncode}",
             result.stdout, result.stderr)
    out = result.stdout.decode("utf-8", "replace")
    if out != "8\n":
        fail(f"{stage_a}: expected stdout '8\\n', got {out!r}",
             result.stderr)
    if result.stderr:
        fail(f"{stage_a}: expected empty stderr", result.stderr)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("sync eval smoke ok")
