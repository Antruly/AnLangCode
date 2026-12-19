#!/usr/bin/env python3
"""Verify module dependency JSON output."""
import json, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
r = subprocess.run([str(ANLANG), "deps", str(ROOT / "examples/stdlib/coverage.anl")],
                   cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if r.returncode != 0:
    print(r.stderr.decode()); sys.exit(1)
d = json.loads(r.stdout)
if d.get("module") != "example.stdlib_coverage" or not d.get("imports") or "../../lib/std/io.anl" not in d["imports"]:
    print("bad deps output:", d); sys.exit(1)
r = subprocess.run([str(ANLANG), "deps", str(ROOT / "lib/std/vec.anl")],
                   cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
d = json.loads(r.stdout)
if d.get("module") != "std.vec" or d.get("imports") != []:
    print("bad deps output:", d); sys.exit(1)
print("deps smoke ok")
