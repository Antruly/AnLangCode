#!/usr/bin/env python3
"""Verify yyjson-backed std.json parse/path APIs on interpreter and native."""
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
if not ANLANG.exists():
    raise SystemExit("anlangc missing; run make first")
tmp = Path(tempfile.mkdtemp(prefix="uvjsonq-"))
src = tmp / "jsonq.anl"
src.write_text(f'''(anl 1 (module jsonquery)
  (import "{ROOT}/lib/std/json.anl" (only parse_result free_handle path_u64 path_i64 path_f64 path_bool path_string valid value_type path_type path_len))
  (import "{ROOT}/lib/std/io.anl" (only println_u64 println_i64 println_f64 println_bool println_u32))
  (import "{ROOT}/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc)
    (let doc (call parse_result "{{\\"a\\":42,\\"b\\":\\"hi\\",\\"c\\":true,\\"d\\":3.5,\\"arr\\":[10,20]}}"))
    (let h (match doc (ok d) d (err o) (const i64 0)))
    (call println_u64 (call path_u64 h "a" (const u64 0)))
    (call println_i64 (call path_i64 h "a" (const i64 0)))
    (call println_f64 (call path_f64 h "d" (const f64 0.0)))
    (call println_bool (call path_bool h "c" (const bool false)))
    (call println_string (call path_string h "b" "none"))
    (call println_u64 (call path_u64 h "arr/1" (const u64 0)))
    (call println_u64 (call path_u64 h "missing" (const u64 9)))
    (call free_handle h)
    (let bad (call parse_result "{{bad"))
    (call println_bool (gt (match bad (ok d2) (const i64 0) (err o2) o2) (const i64 0)))
    (call println_bool (call valid "{{\\"x\\":[1,2,3]}}"))
    (let doc2 (call parse_result "{{\\"a\\":42,\\"arr\\":[10,20]}}"))
    (let h2 (match doc2 (ok d3) d3 (err o3) (const i64 0)))
    (call println_u32 (call value_type h2))
    (call println_u32 (call path_type h2 "a"))
    (call println_u32 (call path_type h2 "arr"))
    (call println_u32 (call path_type h2 "missing"))
    (call println_i64 (call path_len h2 "arr"))
    (call free_handle h2)
    (return (const u32 0))))
''')
expected = b"42\n42\n3.5\ntrue\nhi\n20\n9\ntrue\ntrue\n7\n3\n6\n0\n2\n"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "jsonq"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if ri.returncode != 0 or rb.returncode != 0:
    print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
env = dict(os.environ)
libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                            "/usr/lib/x86_64-linux-gnu/libasan.so.6"] if Path(p).exists()), None)
if libasan:
    env["LD_PRELOAD"] = libasan
    env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode != 0 or out != expected or rn.stdout != expected:
    print("interp:", out); print("native:", rn.stdout); print(rn.stderr.decode()); sys.exit(1)
print("json query smoke ok")
