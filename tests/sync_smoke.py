#!/usr/bin/env python3
"""Verify std.sync wrapper module on interpreter and native backends."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")

SYNC_OPS = [
    "sync.atomic_new_u64", "sync.atomic_new_u32", "sync.atomic_free",
    "sync.atomic_load_u64", "sync.atomic_load_u32",
    "sync.atomic_store_u64", "sync.atomic_store_u32",
    "sync.atomic_add_u64", "sync.atomic_add_u32",
    "sync.atomic_sub_u64", "sync.atomic_sub_u32",
    "sync.atomic_cas_u64", "sync.atomic_cas_u32",
    "sync.mutex_new", "sync.mutex_lock", "sync.mutex_try_lock",
    "sync.mutex_unlock", "sync.mutex_free",
    "sync.condvar_new", "sync.condvar_wait", "sync.condvar_signal",
    "sync.condvar_broadcast", "sync.condvar_free",
    "sync.thread_id", "sync.tls_get", "sync.tls_set",
]

tmp = Path(tempfile.mkdtemp(prefix="anlsynclib-"))
try:
    fixture = ROOT / "tests" / "cases" / "sync_lib.anl"

    rc = subprocess.run([str(ANLANG), "check", str(fixture)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rc.returncode != 0 or rc.stderr:
        print("check stderr:", rc.stderr.decode("utf-8", "replace"))
        sys.exit(1)

    ri = subprocess.run([str(ANLANG), "run", str(fixture)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0 or ri.stdout != b"0\n" or ri.stderr:
        print("interp rc:", ri.returncode)
        print("interp stdout:", ri.stdout)
        print("interp stderr:", ri.stderr.decode("utf-8", "replace"))
        sys.exit(1)

    rl = subprocess.run([str(ANLANG), "lower", str(fixture)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rl.returncode != 0 or rl.stderr:
        print("lower stderr:", rl.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    lowtext = rl.stdout.decode("utf-8", "replace")
    for op in SYNC_OPS:
        if op not in lowtext:
            print(f"lower output missing {op!r}")
            sys.exit(1)

    exe = tmp / "sync_lib"
    rb = subprocess.run([str(ANLANG), "build", str(fixture), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if rb.returncode != 0 or rb.stderr:
        print("build rc:", rb.returncode)
        print("build stdout:", rb.stdout.decode("utf-8", "replace"))
        print("build stderr:", rb.stderr.decode("utf-8", "replace"))
        sys.exit(1)

    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env)
    nerr = rn.stderr.decode("utf-8", "replace")
    if (rn.returncode != 0 or rn.stdout != b"" or rn.stderr
            or "LeakSanitizer" in nerr or "ERROR: AddressSanitizer" in nerr):
        print("native rc:", rn.returncode)
        print("native stdout:", rn.stdout)
        print("native stderr:", nerr)
        sys.exit(1)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("sync smoke ok")
