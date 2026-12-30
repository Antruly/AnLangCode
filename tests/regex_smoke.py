#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlregex-"))

def asan_env():
    env = dict(os.environ)
    libasan = next((p for p in ["/usr/lib/x86_64-linux-gnu/libasan.so.8",
                                "/usr/lib/x86_64-linux-gnu/libasan.so.6"]
                    if Path(p).exists()), None)
    if libasan:
        env["LD_PRELOAD"] = libasan
        env["ASAN_OPTIONS"] = "detect_leaks=1:halt_on_error=0"
    return env

def check_san(label, stderr):
    text = stderr.decode("utf-8", "replace")
    for needle in ("LeakSanitizer", "ERROR: AddressSanitizer",
                   "SUMMARY: AddressSanitizer", "runtime error:"):
        if needle in text:
            print(f"{label}: sanitizer report: {needle}")
            print(text)
            sys.exit(1)

def run_pair(name, src_path, expected, extra_env=None):
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    ri = subprocess.run([str(ANLANG), "run", str(src_path)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    out = ri.stdout
    if out == expected + b"0\n":
        out = expected
    exe = tmp / (name + "bin")
    rb = subprocess.run([str(ANLANG), "build", str(src_path), "-o", str(exe)],
                        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        env=env)
    if ri.returncode or rb.returncode:
        print(ri.stderr.decode()); print(rb.stderr.decode()); sys.exit(1)
    nenv = asan_env()
    if extra_env:
        nenv.update(extra_env)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, env=nenv)
    check_san(name + " native", rn.stderr)
    if out != expected or rn.returncode != 0 or rn.stdout != expected:
        print("interp:", out)
        print("native:", rn.stdout, "rc=", rn.returncode)
        print(rn.stderr.decode())
        sys.exit(1)

src = tmp / "regex.anl"
src.write_text(f'''(anl 1 (module regextest)
  (import "{ROOT}/lib/std/regex.anl" (only compile compile_result match match_span matches matches_span free))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call compile "^[a-z]+[0-9]+$"))
    (call println_bool (call match h "abc123"))
    (call println_bool (call match h "ABC123"))
    (call free h)
    (call println_bool (call matches "[0-9]+" "x42y"))
    (call println_bool (eq (call compile "[") (const i64 0)))
    (call println_bool (match (call compile_result "^[a-z]+$")
      (ok h2) (do (call free h2) (const bool true))
      (err e) (const bool false)))
    (call println_i64 (match (call compile_result "[")
      (ok h3) (do (call free h3) (const i64 -99))
      (err e) e))
    (let h5 (call compile "[0-9]+"))
    (call println_bool (match (call match_span h5 "x42y")
      (found s e) (and (eq s (const u64 1)) (eq e (const u64 3)))
      (no_match) (const bool false)
      (err e) (const bool false)))
    (call println_bool (match (call match_span h5 "xyz")
      (found s e) (const bool false)
      (no_match) (const bool true)
      (err e) (const bool false)))
    (call println_i64 (match (call match_span (const i64 0) "x42y")
      (found s e) (const i64 -99)
      (no_match) (const i64 -98)
      (err e) e))
    (call free h5)
    (call println_bool (match (call matches_span "[a-z]+[0-9]+" "!!abc123yy")
      (found s e) (and (eq s (const u64 2)) (eq e (const u64 8)))
      (no_match) (const bool false)
      (err e) (const bool false)))
    (call println_bool (match (call matches_span "[0-9]+" "xyz")
      (found s e) (const bool false)
      (no_match) (const bool true)
      (err e) (const bool false)))
    (call println_i64 (match (call matches_span "[" "xyz")
      (found s e) (const i64 -99)
      (no_match) (const i64 -98)
      (err e) e))
    (call println_bool (match (call matches_span "a*" "bbb")
      (found s e) (and (eq s (const u64 0)) (eq e (const u64 0)))
      (no_match) (const bool false)
      (err e) (const bool false)))
    (return (const u32 0))))
''')
expected = (b"true\nfalse\ntrue\ntrue\ntrue\n22\ntrue\ntrue\n9\ntrue\n"
            b"true\n22\ntrue\n")
run_pair("regex", src, expected)

prov = tmp / "regex_provider.anl"
prov.write_text(f'''(anl 1 (module regexprovider)
  (import "{ROOT}/lib/std/regex.anl" (only compile compile_result match_span matches_span))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let h (call compile "[0-9]+"))
    (let pe (call errno))
    (call println_bool (eq h (const i64 0)))
    (call println_i64 pe)
    (call println_i64 (match (call compile_result "[0-9]+")
      (ok h2) (const i64 -99)
      (err code) code))
    (call println_i64 (match (call match_span (const i64 0) "x")
      (found s en) (const i64 -99)
      (no_match) (const i64 -98)
      (err code) code))
    (call println_i64 (match (call matches_span "[0-9]+" "x")
      (found s en) (const i64 -99)
      (no_match) (const i64 -98)
      (err code) code))
    (return (const u32 0))))
''')
for provider, code in (("bogus", 22), ("pcre2", 38), ("native", 38)):
    exp = b"true\n" + f"{code}\n{code}\n{code}\n{code}\n".encode()
    run_pair("regex_provider_" + provider, prov, exp,
             {"ANLANG_REGEX_BACKEND": provider})
print("regex smoke ok")
