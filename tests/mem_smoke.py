#!/usr/bin/env python3
"""Build native programs and run them under ASan leak detection."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
# locate libasan
candidates = [
    "/usr/lib/x86_64-linux-gnu/libasan.so.8",
    "/usr/lib/x86_64-linux-gnu/libasan.so.6",
    "/usr/lib/x86_64-linux-gnu/libasan.so.5",
]
libasan = next((p for p in candidates if Path(p).exists()), None)
if libasan is None:
    print("mem smoke skipped: libasan not found")
    sys.exit(0)
env = dict(os.environ)
env["LD_PRELOAD"] = libasan
env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
for src in ["examples/stdlib/coverage.anl", "examples/advanced/demo.anl"]:
    exe = Path(tempfile.mkdtemp(prefix="anlmem-")) / "prog"
    r = subprocess.run([str(ANLANG), "build", str(ROOT / src), "-o", str(exe)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        print(r.stderr.decode("utf-8", "replace")); sys.exit(1)
    r = subprocess.run([str(exe)], cwd=str(ROOT), env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode != 0 or "LeakSanitizer" in err or "ERROR: AddressSanitizer" in err:
        print(f"mem smoke failed for {src}:\n{err}"); sys.exit(1)
    print(f"mem smoke ok: {src}")
