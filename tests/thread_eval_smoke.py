#!/usr/bin/env python3
"""Verify interpreter model and checks for thread.spawn / thread.join."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlthreadeval-"))
try:
    positives = [
        ("tests/cases/thread_spawn_sync.anl", "2000\n0\n"),
        ("tests/cases/thread_spawn_ids.anl", "0\n"),
    ]
    for rel, expected_out in positives:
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
        if out != expected_out:
            fail(f"{rel}: expected stdout {expected_out!r}, got {out!r}",
                 result.stderr)
        if result.stderr:
            fail(f"{rel}: expected empty stderr", result.stderr)
        check_stderr_clean(rel, result.stderr)

    negative = [
        ("tests/cases/thread_bad_worker.anl", "E_TYPE_MISMATCH"),
        ("tests/cases/thread_bad_effect.anl", "E_EFFECT_MISMATCH"),
        ("tests/cases/thread_bad_join.anl", "E_TYPE_MISMATCH"),
        ("tests/cases/thread_bad_arity.anl", "E_TYPE_INVALID"),
    ]
    for rel, code in negative:
        result = subprocess.run([str(ANLANG), "check", str(ROOT / rel)],
                                cwd=str(tmp), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        combined = (result.stdout + result.stderr).decode("utf-8", "replace")
        if result.returncode == 0 or code not in combined:
            fail(f"{rel}: expected non-zero check with {code}",
                 "rc: " + str(result.returncode),
                 "stdout: " + result.stdout.decode("utf-8", "replace"),
                 "stderr: " + result.stderr.decode("utf-8", "replace"))

    lowered = subprocess.run(
        [str(ANLANG), "lower", str(ROOT / "tests/cases/thread_spawn_sync.anl")],
        cwd=str(tmp), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if lowered.returncode != 0:
        fail("thread_spawn_sync.anl: lower failed",
             lowered.stdout, lowered.stderr)
    lowered_text = lowered.stdout.decode("utf-8", "replace")
    if "thread.spawn" not in lowered_text or "thread.join" not in lowered_text:
        fail("thread_spawn_sync.anl: lowered core missing thread builtins",
             lowered_text)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("thread eval smoke ok")
