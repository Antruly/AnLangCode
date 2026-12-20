#!/usr/bin/env python3
"""Verify interpreter execution of monomorphized generic instances (12(c))."""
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


def run(*args):
    return subprocess.run([str(ANLANG), *map(str, args)], cwd=str(ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def expect_stdout(label, path, expected):
    r = run("run", path)
    if r.returncode != 0:
        fail(f"{label}: run failed", repr(r.stdout),
             r.stderr.decode("utf-8", "replace"))
    if r.stdout != expected:
        fail(f"{label}: expected stdout {expected!r}, got {r.stdout!r}",
             r.stderr.decode("utf-8", "replace"))
    if r.stderr:
        fail(f"{label}: unexpected stderr",
             r.stderr.decode("utf-8", "replace"))
    print(f"positive {label}: {expected.decode('utf-8').strip()}")


expect_stdout("generic fn + struct program",
              ROOT / "tests/cases/generics_run_fn.anl", b"42\n")
expect_stdout("generic fn copy specialization",
              ROOT / "tests/cases/generics_check_fn.anl", b"7\n")

bad = ROOT / "tests/cases/generics_run_bad_effect.anl"
r = run("run", bad)
out = r.stderr.decode("utf-8", "replace")
if r.returncode == 0:
    fail("negative instance error: expected nonzero exit", repr(r.stdout))
first = out.splitlines()[0].split(" ", 1)[0] if out else ""
if first != "E_EFFECT_MISMATCH":
    fail(f"negative instance error: expected E_EFFECT_MISMATCH, got {first!r}",
         out)
for needle in ["in instance example.generics_run_bad_effect.bad<u64>",
               "operation effect is not allowed by function declaration"]:
    if needle not in out:
        fail(f"negative instance error: missing {needle!r}", out)
print("negative instance error: E_EFFECT_MISMATCH (in instance ...bad<u64>)")

print("generics run ok")
