#!/usr/bin/env python3
"""Verify JSON diagnostics include actionable suggestions."""
import json, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
with tempfile.TemporaryDirectory(prefix="anldiag-") as td:
    td = Path(td)
    mod = td / "mod.anl"
    mod.write_text('(anl 1 (module d.mod) (fn secret (private) (params) (ret u32) (effects) (return (const u32 1))))\n')
    bad = td / "bad.anl"
    bad.write_text(f'(anl 1 (module d.bad) (import "{mod}" (only secret)) (fn main (params) (ret u32) (effects) (return (call secret))))\n')
    r = subprocess.run([str(ANLANG), "--json", "check", str(bad)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode == 0:
        print("expected check failure"); sys.exit(1)
    found = False
    for line in (r.stdout + r.stderr).decode("utf-8", "replace").splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("code") and d.get("suggestion"):
            found = True
            break
    if not found:
        print("no suggestion in JSON diagnostics:", r.stdout, r.stderr); sys.exit(1)
print("diag smoke ok")
