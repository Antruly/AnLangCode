#!/usr/bin/env python3
"""Verify .anhi interface export JSON structure and file output."""
import json, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
for src, mod in [("lib/std/string.anl", "std.string"), ("lib/std/fs.anl", "std.fs")]:
    r = subprocess.run([str(ANLANG), "anhi", str(ROOT / src)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        print(r.stderr.decode()); sys.exit(1)
    obj = json.loads(r.stdout)
    if obj.get("anhi") != 1 or obj.get("schema") != "anlang.interface/1" or obj.get("module") != mod:
        print("bad anhi header", src, obj.get("anhi"), obj.get("schema"), obj.get("module")); sys.exit(1)
    if not isinstance(obj.get("functions"), list) or not obj["functions"]:
        print("missing functions", src); sys.exit(1)
with tempfile.TemporaryDirectory() as td:
    out = Path(td) / "string.anhi"
    r = subprocess.run([str(ANLANG), "anhi", str(ROOT / "lib/std/string.anl"), str(out)],
                       cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not out.exists():
        print("file output failed"); sys.exit(1)
    obj = json.loads(out.read_text())
    if obj.get("module") != "std.string":
        print("bad file output"); sys.exit(1)
with tempfile.TemporaryDirectory() as td:
    src = Path(td) / "doc.anl"
    src.write_text('(anl 1 (module test.doc) (fn hello (doc "hello docs") (params) (ret u32) (effects) (return (const u32 1))))\n')
    r = subprocess.run([str(ANLANG), "summary", str(src)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        print(r.stderr.decode()); sys.exit(1)
    obj = json.loads(r.stdout)
    fn = obj["functions"][0]
    if fn.get("doc") != "hello docs":
        print("summary doc missing:", fn); sys.exit(1)
print("anhi smoke ok")
