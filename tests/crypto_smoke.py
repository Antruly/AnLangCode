#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlrypto-"))
src = tmp / "crypto.anl"
src.write_text(f'''(anl 1 (module cryptotest)
  (import "{ROOT}/lib/std/crypto.anl" (only sha256_hex hmac_sha256_hex sha512_hex sha384_hex hmac_sha512_hex pbkdf2_sha256_hex pbkdf2_sha256_hex_or random_bytes random_bytes_or))
  (import "{ROOT}/lib/std/string.anl" (only equals length))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (call println_bool (call equals (call sha256_hex "abc") "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"))
    (call println_bool (call equals (call sha256_hex "") "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"))
    (call println_bool (call equals (call hmac_sha256_hex "key" "The quick brown fox jumps over the lazy dog") "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8"))
    (call println_bool (call equals (call sha512_hex "abc") "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f"))
    (call println_bool (call equals (call sha384_hex "abc") "cb00753f45a35e8bb5a03d699ac65007272c32ab0eded1631a8b605a43ff5bed8086072ba1e7cc2358baeca134c825a7"))
    (call println_bool (call equals (call hmac_sha512_hex "key" "The quick brown fox jumps over the lazy dog") "b42af09057bac1e2d41708e48a902e09b5ff7f12ab428a4fe86653c73dd248fb82f948a549f7b791a5b41915ee4d1ec3935357e4e2317250d0372afa2ebeeb3a"))
    (call println_bool (call equals (call pbkdf2_sha256_hex "password" "salt" (const u32 1) (const u32 32)) "120fb6cffcf8b32c43e7225256c4f837a86548c92ccc35480805987cb70be17b"))
    (call println_bool (call equals (call pbkdf2_sha256_hex "password" "salt" (const u32 2) (const u32 32)) "ae4d0c95af6b46d32d0adff928f06dd02a303f8ef3c251dfd6e2d85a95474c43"))
    (call println_bool (call equals (call pbkdf2_sha256_hex_or "password" "salt" (const u32 0) (const u32 32) "fb") "fb"))
    (call println_bool (eq (call length (call random_bytes (const u64 16))) (const u64 16)))
    (call println_bool (call equals (call random_bytes_or (const u64 20000000) "fb") "fb"))
    (return (const u32 0))))
''')
expected = b"true\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\ntrue\n"
exe = tmp / "cryptobin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if rb.returncode:
    print(rb.stderr.decode()); sys.exit(1)
for backend in ["openssl", "mbedtls"]:
    env = dict(os.environ)
    env["ANLANG_CRYPTO_BACKEND"] = backend
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    out = ri.stdout
    if out == expected + b"0\n": out = expected
    if ri.returncode or out != expected:
        print(f"interpreter {backend}:", out, ri.stderr.decode()); sys.exit(1)
    rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if rn.returncode or rn.stdout != expected:
        print(f"native {backend}:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("crypto smoke ok (openssl+mbedtls)")
