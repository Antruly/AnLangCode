#!/usr/bin/env python3
"""Verify sync atomic builtin lowering, checking and diagnostics."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlsyncatomic-"))
try:
    fixture = ROOT / "tests/cases/sync_atomic_u64.anl"
    checked = run([str(ANLANG), "check", str(fixture)])
    if checked.returncode != 0:
        fail("check of sync_atomic_u64 failed", checked.stdout, checked.stderr)

    lowered = run([str(ANLANG), "lower", str(fixture)])
    if lowered.returncode != 0:
        fail("lower failed", lowered.stderr)
    lowtext = lowered.stdout.decode("utf-8", "replace")
    for needle in [
        "sync.atomic_new_u64", "sync.atomic_new_u32", "sync.atomic_free",
        "sync.atomic_load_u64", "sync.atomic_load_u32",
        "sync.atomic_store_u64", "sync.atomic_store_u32",
        "sync.atomic_add_u64", "sync.atomic_add_u32",
        "sync.atomic_sub_u64", "sync.atomic_sub_u32",
        "sync.atomic_cas_u64", "sync.atomic_cas_u32",
    ]:
        if needle not in lowtext:
            fail(f"lower output missing {needle!r}", lowtext)

    lowered_file = tmp / "sync_atomic_u64.anlir"
    lowered_file.write_bytes(lowered.stdout)
    recheck = run([str(ANLANG), "check", str(lowered_file)])
    if recheck.returncode != 0:
        fail("lowered Core output failed check", recheck.stdout, recheck.stderr)

    order = run([str(ANLANG), "check",
                 str(ROOT / "tests/cases/sync_bad_order.anl")])
    if order.returncode == 0 or b"E_TYPE_INVALID" not in order.stderr:
        fail("sync_bad_order: expected nonzero check with E_TYPE_INVALID",
             "rc: " + str(order.returncode),
             "stdout: " + order.stdout.decode("utf-8", "replace"),
             "stderr: " + order.stderr.decode("utf-8", "replace"))

    effect = run([str(ANLANG), "check",
                  str(ROOT / "tests/cases/sync_bad_effect.anl")])
    if effect.returncode == 0 or b"E_EFFECT_MISMATCH" not in effect.stderr:
        fail("sync_bad_effect: expected nonzero check with E_EFFECT_MISMATCH",
             "rc: " + str(effect.returncode),
             "stdout: " + effect.stdout.decode("utf-8", "replace"),
             "stderr: " + effect.stderr.decode("utf-8", "replace"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("sync atomic smoke ok")
