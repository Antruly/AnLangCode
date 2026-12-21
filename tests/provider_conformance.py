#!/usr/bin/env python3
"""Cross-provider conformance gate: runs provider smokes + malformed config/fallback checks."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
_inc = str(ROOT / "lib")
_old = os.environ.get("ANLANG_INCLUDE_PATH", "")
os.environ["ANLANG_INCLUDE_PATH"] = f"{_inc}:{_old}" if _old else _inc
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
tmp = Path(tempfile.mkdtemp(prefix="anlprovconf-"))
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

# 3. async provider selection and Linux io_uring integration
async_src = tmp / "async_provider.anl"
async_src.write_text(f'''(anl 1 (module asyncprov)
  (import "{ROOT}/lib/std/async.anl" (only new (close async_close)))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/errno.anl" (only einval enosys))
  (import "{ROOT}/lib/std/backend.anl" (only selected))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let lp (call new))
    (let e (call errno))
    (call println_string (call selected "async"))
    (call println_bool (gt lp (const i64 0)))
    (call println_i64 e)
    (if (gt lp (const i64 0)) (do (call async_close lp)) (do))
    (return (const u32 0))))
''')

def run_async_provider(extra):
    env = dict(os.environ)
    env.pop("ANLANG_ASYNC_BACKEND", None)
    env.pop("ANLANG_BACKENDS_FILE", None)
    env.update(extra)
    r = subprocess.run([str(ANLANG), "run", str(async_src)], cwd=str(ROOT),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if r.returncode != 0:
        print("async provider run failed", extra, r.stdout.decode(), r.stderr.decode()); sys.exit(1)
    lines = r.stdout.decode().splitlines()
    if len(lines) == 4 and lines[3] == "0":
        lines = lines[:3]
    if len(lines) != 3:
        print("async provider output malformed", extra, r.stdout, r.stderr.decode()); sys.exit(1)
    try:
        err = int(lines[2])
    except ValueError:
        print("async provider errno malformed", extra, r.stdout, r.stderr.decode()); sys.exit(1)
    return lines[0], lines[1] == "true", err

linux_host = sys.platform.startswith("linux")
sel, ok, err = run_async_provider({})
if sel != "epoll":
    print("async default selected mismatch", sel); sys.exit(1)
if linux_host:
    if not ok:
        print("async default epoll new failed errno=", err); sys.exit(1)
else:
    if ok or err != 38:
        print("async non-linux default should fail ENOSYS", ok, err); sys.exit(1)

sel, ok, err = run_async_provider({"ANLANG_ASYNC_BACKEND": "foo"})
if sel != "foo" or ok or err != 22:
    print("async foo provider mismatch", sel, ok, err); sys.exit(1)

for name in ("kqueue", "iocp"):
    sel, ok, err = run_async_provider({"ANLANG_ASYNC_BACKEND": name})
    if sel != name or ok or err != 38:
        print("async reserved provider mismatch", name, sel, ok, err); sys.exit(1)

if linux_host:
    sel, ok, err = run_async_provider({"ANLANG_ASYNC_BACKEND": "io_uring"})
    if sel != "io_uring":
        print("async io_uring selected mismatch", sel); sys.exit(1)
    if not ok:
        if err in (38, 1):
            print(f"provider conformance: io_uring async skipped errno={err}")
        else:
            print("async io_uring failed unexpectedly errno=", err); sys.exit(1)
    else:
        for script, marker in (("async_smoke.py", b"async smoke ok"),
                               ("async_timer_smoke.py", b"async timer smoke ok")):
            env = dict(os.environ)
            env["ANLANG_ASYNC_BACKEND"] = "io_uring"
            r = subprocess.run([sys.executable, str(ROOT / "tests" / script)], cwd=str(ROOT),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            if r.returncode != 0 or marker not in r.stdout:
                print("io_uring async smoke failed", script, r.stdout.decode(), r.stderr.decode()); sys.exit(1)
else:
    sel, ok, err = run_async_provider({"ANLANG_ASYNC_BACKEND": "io_uring"})
    if sel != "io_uring" or ok or err != 38:
        print("async io_uring non-linux mismatch", sel, ok, err); sys.exit(1)

cfg_async_epoll = tmp / "async_epoll.conf"
cfg_async_epoll.write_text("async=epoll\n")
sel, ok, err = run_async_provider({"ANLANG_BACKENDS_FILE": str(cfg_async_epoll),
                                   "ANLANG_ASYNC_BACKEND": "foo"})
if sel != "foo" or ok or err != 22:
    print("async env over config (foo) mismatch", sel, ok, err); sys.exit(1)
cfg_async_foo = tmp / "async_foo.conf"
cfg_async_foo.write_text("async=foo\n")
sel, ok, err = run_async_provider({"ANLANG_BACKENDS_FILE": str(cfg_async_foo),
                                   "ANLANG_ASYNC_BACKEND": "epoll"})
if sel != "epoll":
    print("async env over config (epoll) selected mismatch", sel); sys.exit(1)
if linux_host:
    if not ok:
        print("async env over config (epoll) new failed errno=", err); sys.exit(1)
else:
    if ok or err != 38:
        print("async env over config (epoll) non-linux mismatch", ok, err); sys.exit(1)

print("provider conformance ok")
