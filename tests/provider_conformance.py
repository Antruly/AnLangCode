#!/usr/bin/env python3
"""Cross-provider conformance gate: runs provider smokes + malformed config/fallback checks."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
# 1. Existing provider smokes
for script in ["json_smoke.py", "json_corpus.py", "json_query_smoke.py", "regex_smoke.py",
               "zlib_smoke.py", "crypto_smoke.py", "aead_smoke.py", "tls_smoke.py", "tls_server_smoke.py", "backends_smoke.py", "net_smoke.py",
               "net_resolve_smoke.py", "async_smoke.py", "coro_smoke.py", "coro_yield_smoke.py",
               "fs_list_smoke.py", "fs_stat_smoke.py", "utf8_smoke.py"]:
    r = subprocess.run([sys.executable, str(ROOT / "tests" / script)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=os.environ)
    if r.returncode != 0:
        print("FAILED", script, r.stdout.decode(), r.stderr.decode()); sys.exit(1)
# 2. Malformed config robustness + unknown provider fail-safe
tmp = Path(tempfile.mkdtemp(prefix="uvprovconf-"))
cfg = tmp / "bad.conf"
cfg.write_text("# comment\n" + "x" * 300 + "\nno_equals_line\nduplicate=first\nduplicate=second\n"
               "json=native # inline comment\nmap=hash\n")
src = tmp / "conf.anl"
src.write_text(f'''(anl 1 (module provconf)
  (import "{ROOT}/lib/std/backend.anl" (only selected is))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_string (call selected "json"))
    (call println_string (call selected "map"))
    (call println_string (call selected "unknown"))
    (call println_bool (call is "unknown" "x"))
    (call println_bool (call equals (call selected "json") "native"))
    (return (const u32 0))))
''')
expected = b"native\nhash\n\nfalse\ntrue\n"
for extra in [{}, {"ANLANG_JSON_BACKEND": "compat"}]:
    env = dict(os.environ); env["ANLANG_BACKENDS_FILE"] = str(cfg); env.update(extra)
    r = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    out = r.stdout
    exp = expected if not extra else b"compat\nhash\n\nfalse\nfalse\n"
    if exp != out:
        # anlangc run prints main return? main u32 returns 0 line typically
        if out != exp + b"0\n":
            print("config test failed", extra, out, r.stderr.decode()); sys.exit(1)
print("provider conformance ok")
