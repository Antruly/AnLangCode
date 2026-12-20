#!/usr/bin/env python3
"""Verify native sync runtime lowering and interpreter/native parity."""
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


tmp = Path(tempfile.mkdtemp(prefix="anlsyncrt-"))
try:
    atomic_ll = run([str(ANLANG), "emit-llvm",
                     str(ROOT / "tests/cases/sync_atomic_u64.anl")])
    if atomic_ll.returncode != 0:
        fail("emit-llvm of sync_atomic_u64 failed", atomic_ll.stderr)
    atomic_text = atomic_ll.stdout.decode("utf-8", "replace")
    for needle in [
        "@anl_sync_atomic_new_u64", "@anl_sync_atomic_load_u64",
        "@anl_sync_atomic_store_u64", "@anl_sync_atomic_add_u64",
        "@anl_sync_atomic_sub_u64", "@anl_sync_atomic_cas_u64",
        "@anl_sync_atomic_new_u32", "@anl_sync_atomic_free",
    ]:
        if needle not in atomic_text:
            fail(f"emit-llvm sync_atomic_u64 missing {needle!r}", atomic_text)

    mutex_ll = run([str(ANLANG), "emit-llvm",
                    str(ROOT / "tests/cases/sync_mutex.anl")])
    if mutex_ll.returncode != 0:
        fail("emit-llvm of sync_mutex failed", mutex_ll.stderr)
    mutex_text = mutex_ll.stdout.decode("utf-8", "replace")
    for needle in [
        "@anl_sync_mutex_new", "@anl_sync_mutex_lock",
        "@anl_sync_condvar_wait", "@anl_sync_thread_id",
        "@anl_sync_tls_get", "@anl_sync_tls_set",
    ]:
        if needle not in mutex_text:
            fail(f"emit-llvm sync_mutex missing {needle!r}", mutex_text)

    fixtures = [
        "tests/cases/sync_atomic_eval.anl",
        "tests/cases/sync_mutex_eval.anl",
        "tests/cases/sync_native_handles.anl",
    ]
    for rel in fixtures:
        path = ROOT / rel
        interp = run([str(ANLANG), "run", str(path)])
        if interp.returncode != 0:
            fail(f"{rel}: interpreter run exited {interp.returncode}",
                 interp.stdout, interp.stderr)
        out = interp.stdout.decode("utf-8", "replace")
        if out != "0\n":
            fail(f"{rel}: interpreter stdout expected '0\\n', got {out!r}",
                 interp.stderr)
        if interp.stderr:
            fail(f"{rel}: interpreter stderr not empty", interp.stderr)

        binpath = tmp / (path.stem + ".bin")
        built = run([str(ANLANG), "build", str(path), "-o", str(binpath)])
        if built.returncode != 0:
            fail(f"{rel}: native build failed", built.stdout, built.stderr)
        native = run([str(binpath)])
        if native.returncode != 0:
            fail(f"{rel}: native binary exited {native.returncode}",
                 native.stdout, native.stderr)
        if native.stdout:
            fail(f"{rel}: native stdout not empty", native.stdout)
        if native.stderr:
            fail(f"{rel}: native stderr not empty", native.stderr)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("sync runtime smoke ok")
