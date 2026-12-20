#!/usr/bin/env python3
"""Verify ANL function visibility (pub/private) across module imports."""
import subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
with tempfile.TemporaryDirectory(prefix="anlvis-") as td:
    td = Path(td)
    mod = td / "mod.anl"
    mod.write_text('''(anl 1 (module example.vis)
  (fn secret
    (private)
    (doc "module-private helper")
    (params) (ret u32) (effects)
    (return (const u32 7)))
  (fn open_fn
    (pub)
    (params) (ret u32) (effects)
    (return (const u32 9)))
  (type struct secret_t (private) (field x u32))
  (type struct pub_t (pub) (field y u32)))
''')
    bad = td / "bad.anl"
    bad.write_text(f'''(anl 1 (module example.bad)
  (import "{mod}" (only secret))
  (fn main (params) (ret u32) (effects) (return (call secret))))
''')
    good = td / "good.anl"
    good.write_text(f'''(anl 1 (module example.good)
  (import "{mod}" (only open_fn))
  (fn main (params) (ret u32) (effects) (return (call open_fn))))
''')
    r = subprocess.run([str(ANLANG), "check", str(bad)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode == 0:
        print("private function import should fail"); sys.exit(1)
    badtype = td / "badtype.anl"
    badtype.write_text(f'''(anl 1 (module example.badtype)
  (import "{mod}" (only secret_t))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
''')
    r = subprocess.run([str(ANLANG), "check", str(badtype)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode == 0:
        print("private type import should fail"); sys.exit(1)
    r = subprocess.run([str(ANLANG), "check", str(good)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        print(r.stdout.decode()); print(r.stderr.decode()); sys.exit(1)
    r = subprocess.run([str(ANLANG), "run", str(good)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0 or not r.stdout.startswith(b"9"):
        print("public function run failed:", r.stdout, r.stderr); sys.exit(1)
print("visibility smoke ok")
