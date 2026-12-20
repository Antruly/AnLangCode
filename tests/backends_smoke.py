#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlbackends-"))
src = tmp / "backends.anl"
src.write_text(f'''(anl 1 (module backends)
  (import "{ROOT}/lib/std/backend.anl" (only selected is))
  (import "{ROOT}/lib/std/json.anl" (only valid))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "json"))
    (call println_string (call selected "map"))
    (call println_bool (call is "json" "native"))
    (call println_bool (call valid "[1,2,3]"))
    (call println_bool (call valid "[1,"))
    (call println_bool (call is "map" "native"))
    (return (const u32 0))))
''')
def run_both(env_extra, expected):
    env = dict(os.environ); env.update(env_extra)
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    out = ri.stdout
    if out == expected + b"0\n": out = expected
    if ri.returncode or out != expected:
        print("interp:", out, ri.stderr.decode()); sys.exit(1)
    # build once with base env; binary reads runtime env
    exe = tmp / "backendsbin"
    if not exe.exists():
        rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if rb.returncode: print(rb.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if rn.returncode or rn.stdout != expected:
        print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
# Test env override selects native JSON backend
run_both({"ANLANG_JSON_BACKEND": "native"}, b"native\nnative\ntrue\ntrue\nfalse\ntrue\n")
# Test project config file
cfg = tmp / "backends.conf"
cfg.write_text("json=compat\nmap=hash\n")
run_both({"ANLANG_BACKENDS_FILE": str(cfg)}, b"compat\nhash\nfalse\ntrue\nfalse\nfalse\n")
# Environment overrides config file
run_both({"ANLANG_BACKENDS_FILE": str(cfg), "ANLANG_MAP_BACKEND": "native"}, b"compat\nnative\nfalse\ntrue\nfalse\ntrue\n")
print("backends smoke ok")
