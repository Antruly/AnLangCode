#!/usr/bin/env python3
"""Verify interpreter and native backend produce identical program output."""
import os, re, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
programs = [
    "examples/hello/hello.anl",
    "examples/stdlib/demo.anl",
    "examples/stdlib/coverage.anl",
    "examples/advanced/demo.anl",
    "tests/cases/fnvalues_apply.anl",
    "tests/cases/fnvalues_fold.anl",
    "tests/cases/dual_abi_parity.anl",
    "tests/cases/eval_add.anlir",
]
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
env = dict(os.environ)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"

def normalize(interp: bytes, native: bytes):
    if interp == native:
        return interp
    if interp.startswith(native):
        tail = interp[len(native):].decode("utf-8", "replace").strip()
        # run_file prints the returned value after program output
        if re.fullmatch(r"-?\d+|true|false|unit", tail):
            return interp[:len(native)]
    return None

for rel in programs:
    src = ROOT / rel
    exe = Path(tempfile.mkdtemp(prefix="anlonsist-")) / "prog"
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if ri.returncode != 0 or rb.returncode != 0:
        print("compile/run failed:", rel)
        print(ri.stderr.decode("utf-8", "replace")); print(rb.stderr.decode("utf-8", "replace"))
        sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=env)
    # main's returned u32 becomes the native exit status; a negative status
    # still means the process died from a signal.
    if rn.returncode < 0:
        print("native failed:", rel, rn.returncode); sys.exit(1)
    if "LeakSanitizer" in rn.stderr.decode("utf-8", "replace") or "ERROR: AddressSanitizer" in rn.stderr.decode("utf-8", "replace"):
        print("native memory error:", rel); print(rn.stderr.decode("utf-8", "replace")); sys.exit(1)
    norm = normalize(ri.stdout, rn.stdout)
    if norm is None:
        print("output mismatch:", rel)
        print("interpreter:", ri.stdout[-200:]); print("native:", rn.stdout[-200:]); sys.exit(1)
    print("consistency ok:", rel)
