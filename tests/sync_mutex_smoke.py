#!/usr/bin/env python3
"""Verify sync mutex, condvar and thread context builtin lowering/checking."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlsyncmutex-"))
try:
    fixture = ROOT / "tests/cases/sync_mutex.anl"
    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0:
        fail("check of sync_mutex failed", checked.stdout, checked.stderr)

    lowered = run([str(ANLANG), "lower", str(fixture)])
    if lowered.returncode != 0:
        fail("lower failed", lowered.stderr)
    lowtext = lowered.stdout.decode("utf-8", "replace")
    for needle in [
        "sync.mutex_new", "sync.mutex_free", "sync.mutex_lock",
        "sync.mutex_try_lock", "sync.mutex_unlock",
        "sync.condvar_new", "sync.condvar_free", "sync.condvar_wait",
        "sync.condvar_signal", "sync.condvar_broadcast",
        "sync.thread_id", "sync.tls_get", "sync.tls_set",
    ]:
        if needle not in lowtext:
            fail(f"lower output missing {needle!r}", lowtext)

    lowered_file = tmp / "sync_mutex.anlir"
    lowered_file.write_bytes(lowered.stdout)
    recheck = run([str(ANLANG), "check", str(lowered_file)])
    if recheck.returncode != 0:
        fail("lowered Core output failed check", recheck.stdout, recheck.stderr)

    bad = run([str(ANLANG), "check",
               str(ROOT / "tests/cases/sync_bad_mutex.anl")])
    if bad.returncode == 0 or b"E_TYPE_MISMATCH" not in bad.stderr:
        fail("sync_bad_mutex: expected nonzero check with E_TYPE_MISMATCH",
             "rc: " + str(bad.returncode),
             "stdout: " + bad.stdout.decode("utf-8", "replace"),
             "stderr: " + bad.stderr.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("sync mutex smoke ok")
