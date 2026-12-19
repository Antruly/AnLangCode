#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlinc-"))
lib = tmp / "vendor"; lib.mkdir()
(lib / "mathx.anl").write_text('''(anl 1 (module mathx) (fn double_it (params (x u32)) (ret u32) (effects) (return (add x x))))\n''')
src = tmp / "main.anl"
src.write_text(f'''(anl 1 (module app.main)
  (import "mathx.anl" (only double_it))
  (fn main (params) (ret u32) (effects io)
    (println (call double_it (const u32 21)))
    (return (const u32 0))))\n''')
env = dict(os.environ); env["ANLANG_INCLUDE_PATH"] = str(lib)
exe = tmp / "app"
r = subprocess.run([str(CLI), "build", str(src), "-o", str(exe), "--debug"], cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if r.returncode:
    print(r.stderr.decode()); sys.exit(1)
run = subprocess.run([str(exe)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if run.stdout != b"42\n":
    print("output:", run.stdout, run.stderr.decode()); sys.exit(1)
print("include path smoke ok")
