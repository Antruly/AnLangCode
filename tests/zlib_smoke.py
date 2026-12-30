#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlzlib-"))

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

src = tmp / "zlib.anl"
src.write_text(f'''(anl 1 (module zlibtest)
  (import "{ROOT}/lib/std/zlib.anl" (only compress decompress decompress_or gzip_compress gzip_decompress gzip_decompress_or compress_result decompress_result gzip_compress_result gzip_decompress_result))
  (import "{ROOT}/lib/std/string.anl" (only equals length println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64 println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let orig "hello hello hello anlang zlib runtime hello!")
    (let comp (call compress orig (const i64 6)))
    (call println_bool (gt (call length comp) (const u64 0)))
    (let back (call decompress comp (const u64 1024)))
    (call println_bool (call equals back orig))
    (call println_bool (call equals (call decompress_or "bad data" (const u64 1024) "fb") "fb"))
    (call println_bool (call equals (call decompress_or comp (const u64 4) "small") "small"))
    (let gz (call gzip_compress orig (const i64 6)))
    (call println_bool (eq (str.byte_at gz (const u64 0)) (const u8 31)))
    (call println_bool (eq (str.byte_at gz (const u64 1)) (const u8 139)))
    (call println_bool (call equals (call gzip_decompress gz (const u64 1024)) orig))
    (call println_bool (call equals (call gzip_decompress_or "bad" (const u64 1024) "fb") "fb"))
    (call println_bool (call equals (call gzip_decompress_or gz (const u64 4) "small") "small"))
    (call println_bool (match (call compress_result orig (const i64 6))
      (ok c) (match (call decompress_result c (const u64 1024))
        (ok d) (call equals d orig)
        (err e) (const bool false))
      (err e) (const bool false)))
    (call println_bool (match (call compress_result orig (const i64 6))
      (ok c) (match (call decompress_result c (call length orig))
        (ok d) (call equals d orig)
        (err e) (const bool false))
      (err e) (const bool false)))
    (call println_bool (match (call compress_result "" (const i64 -1))
      (ok c) (match (call decompress_result c (const u64 1024))
        (ok d) (eq (call length d) (const u64 0))
        (err e) (const bool false))
      (err e) (const bool false)))
    (call println_i64 (match (call decompress_result "bad data" (const u64 1024))
      (ok d) (const i64 -99)
      (err e) e))
    (call println_i64 (match (call compress_result orig (const i64 6))
      (ok c) (match (call decompress_result c (const u64 4))
        (ok d) (const i64 -99)
        (err e) e)
      (err e) (const i64 -98)))
    (call println_i64 (match (call decompress_result "" (const u64 1024))
      (ok d) (const i64 -99)
      (err e) e))
    (call println_i64 (match (call decompress_result comp (const u64 0))
      (ok d) (const i64 -99)
      (err e) e))
    (call println_bool (match (call gzip_compress_result orig (const i64 6))
      (ok c) (match (call gzip_decompress_result c (const u64 1024))
        (ok d) (call equals d orig)
        (err e) (const bool false))
      (err e) (const bool false)))
    (call println_bool (match (call gzip_compress_result "" (const i64 6))
      (ok c) (match (call gzip_decompress_result c (const u64 1024))
        (ok d) (eq (call length d) (const u64 0))
        (err e) (const bool false))
      (err e) (const bool false)))
    (call println_i64 (match (call gzip_decompress_result "bad" (const u64 1024))
      (ok d) (const i64 -99)
      (err e) e))
    (call println_i64 (match (call gzip_compress_result orig (const i64 6))
      (ok c) (match (call gzip_decompress_result c (const u64 4))
        (ok d) (const i64 -99)
        (err e) e)
      (err e) (const i64 -98)))
    (return (const u32 0))))
''')
expected = (b"true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n"
            b"true\ntrue\ntrue\n22\n27\n22\n22\ntrue\ntrue\n22\n27\n")
run_pair("zlib", src, expected)

prov = tmp / "zlib_provider.anl"
prov.write_text(f'''(anl 1 (module zlibprovider)
  (import "{ROOT}/lib/std/zlib.anl" (only compress compress_result decompress_result gzip_compress_result gzip_decompress_result))
  (import "{ROOT}/lib/std/os.anl" (only errno))
  (import "{ROOT}/lib/std/string.anl" (only length))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_i64))
  (fn main (params) (ret u32) (effects io alloc)
    (let legacy (call compress "abc" (const i64 6)))
    (let pe (call errno))
    (call println_bool (eq (call length legacy) (const u64 0)))
    (call println_i64 pe)
    (call println_i64 (match (call compress_result "abc" (const i64 6))
      (ok c) (const i64 -99)
      (err code) code))
    (call println_i64 (match (call decompress_result "abc" (const u64 1024))
      (ok d) (const i64 -99)
      (err code) code))
    (call println_i64 (match (call gzip_compress_result "abc" (const i64 6))
      (ok c) (const i64 -99)
      (err code) code))
    (call println_i64 (match (call gzip_decompress_result "abc" (const u64 1024))
      (ok d) (const i64 -99)
      (err code) code))
    (return (const u32 0))))
''')
for provider, code in (("bogus", 22), ("miniz", 38)):
    exp = b"true\n" + f"{code}\n{code}\n{code}\n{code}\n{code}\n".encode()
    run_pair("zlib_provider_" + provider, prov, exp,
             {"ANLANG_ZLIB_BACKEND": provider})
print("zlib smoke ok")
