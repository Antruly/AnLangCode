#!/usr/bin/env python3
import os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
tmp = Path(tempfile.mkdtemp(prefix="anlaead-"))
src = tmp / "aead.anl"
src.write_text(f'''(anl 1 (module aeadtest)
  (import "{ROOT}/lib/std/crypto.anl" (only aes256_gcm_encrypt aes256_gcm_decrypt aes256_gcm_decrypt_or aes256_gcm_encrypt_or))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode))
  (import "{ROOT}/lib/std/string.anl" (only equals concat println_string))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (fn main (params) (ret u32) (effects io alloc)
    (let key "0123456789abcdef0123456789abcdef")
    (let nonce "123456789012")
    (let msg "hello anlang gcm!")
    (let aad "header")
    (let ct (call aes256_gcm_encrypt key nonce msg aad))
    (call println_string (call hex_encode ct))
    (call println_bool (call equals (call aes256_gcm_decrypt key nonce ct aad) msg))
    (call println_string (call aes256_gcm_decrypt_or "0123456789abcdef0123456789abcdeX" nonce ct aad "fb"))
    (call println_string (call aes256_gcm_decrypt_or key "12345678901X" ct aad "fb"))
    (let tampered (call concat ct "x"))
    (call println_string (call aes256_gcm_decrypt_or key nonce tampered aad "fb"))
    (call println_string (call aes256_gcm_encrypt_or "short" nonce msg aad "fb2"))
    (call println_string (call aes256_gcm_decrypt_or key nonce "tiny" aad "fb3"))
    (return (const u32 0))))
''')
expected = b"e13fa59fc95851303ffe6f82268860feb7a9d0ec13c44ca29d26a3fadecacf8976\ntrue\nfb\nfb\nfb\nfb2\nfb3\n"
env = dict(os.environ); env["ANLANG_CRYPTO_BACKEND"] = "openssl"
ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
out = ri.stdout
if out == expected + b"0\n": out = expected
exe = tmp / "aeadbin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if ri.returncode or rb.returncode or out != expected:
    print("interp:", out, ri.stderr.decode(), rb.stderr.decode()); sys.exit(1)
rn = subprocess.run([str(exe)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
if rn.returncode or rn.stdout != expected:
    print("native:", rn.stdout, rn.stderr.decode()); sys.exit(1)
print("aead smoke ok")
