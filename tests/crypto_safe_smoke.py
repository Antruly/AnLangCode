#!/usr/bin/env python3
"""Crypto safe wrappers smoke/vector gate.

Covers the std.crypto/std.tls safe wrapper slice:
  * SHA-1 / HMAC-SHA1 (legacy compatibility; FIPS 180-4, RFC 2202)
  * AES-128/192/256-GCM (NIST SP 800-38D / GCM test vectors)
  * ChaCha20-Poly1305 (RFC 8439 section 2.8.2)
  * HKDF-SHA256 (RFC 5869 appendix A) and HKDF-SHA512
  * ct_equal constant-time comparison
  * zeroize_bytes (including invalid/freed handles)
  * certificate SPKI SHA-256/SHA-512 pinning helpers (std.tls)

Runs both the interpreter and a native build under both OpenSSL and bundled
mbedTLS crypto providers. Prints `crypto safe smoke ok` on success.
"""
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TMP = Path(tempfile.mkdtemp(prefix="anlcryptosafe-"))


def fail(msg):
    print("FAILED:", msg)
    sys.exit(1)


def hexs(data: bytes) -> str:
    return data.hex()


# ---------------------------------------------------------------------------
# Generate a throwaway self-signed certificate for SPKI pinning helpers.
# ---------------------------------------------------------------------------
cert = TMP / "pin.pem"
key = TMP / "pin.key"
r = subprocess.run(
    ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
     "-keyout", str(key), "-out", str(cert), "-days", "1",
     "-subj", "/CN=anlang-spki-test"],
    cwd=str(TMP), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
if r.returncode != 0:
    fail("certificate generation failed: " + r.stderr.decode())
pub_pem = subprocess.check_output(
    ["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"],
    cwd=str(TMP))
spki_der = subprocess.check_output(
    ["openssl", "pkey", "-pubin", "-outform", "DER"],
    input=pub_pem, cwd=str(TMP))
spki_sha256 = hashlib.sha256(spki_der).hexdigest()
spki_sha512 = hashlib.sha512(spki_der).hexdigest()
wrong_pin = "00" * 32

# ---------------------------------------------------------------------------
# Standard vectors.
# ---------------------------------------------------------------------------
SHA1_ABC = "a9993e364706816aba3e25717850c26c9cd0d89d"
SHA1_EMPTY = "da39a3ee5e6b4b0d3255bfef95601890afd80709"
SHA1_LONG = "84983e441c3bd26ebaae4aa1f95129e5e54670f1"
assert hashlib.sha1(b"abc").hexdigest() == SHA1_ABC
assert hashlib.sha1(b"").hexdigest() == SHA1_EMPTY
assert hashlib.sha1(
    b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"
).hexdigest() == SHA1_LONG

HMAC1_HI = "b617318655057264e28bc0b6fb378c8ef146be00"
HMAC1_JEFE = "effcdf6ae5eb2fa2d27416d5f184df9c259a7c79"
HMAC1_LONG_KEY = "aa4ae5e15272d00e95705637ce8a3b55ed402112"
HMAC1_LONG_KEY_DATA = "e8e99d0f45237d786d6bbaa7965c7808bbff1a91"

AES128_TC1 = "58e2fccefa7e3061367f1d57a4e7455a"
AES128_TC2 = ("0388dace60b6a392f328c2b971b2fe78"
              "ab6e47d42cec13bdf53a67b21257bddf")
AES192_TC1 = "cd33b28ac773f74ba00ed1f312572435"
AES192_TC2 = ("98e7247c07f0fe411c267e4384b0f600"
              "2ff58d80033927ab8ef4d4587514f0fb")
AES256_TC1 = "530f8afbc74536b9a963b4f1c4cb738b"
AES256_TC2 = ("cea7403d4d606b6e074ec5d3baf39d18"
              "d0d1c8a799996bf0265b98b5d48ab919")

CHACHA_KEY = "808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f"
CHACHA_NONCE = "070000004041424344454647"
CHACHA_AAD = "50515253c0c1c2c3c4c5c6c7"
CHACHA_PT = ("Ladies and Gentlemen of the class of '99: If I could offer you "
             "only one tip for the future, sunscreen would be it.")
CHACHA_CT = ("d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
             "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
             "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
             "3ff4def08e4b7a9de576d26586cec64b6116")
CHACHA_TAG = "1ae10b594f09e26a7e902ecbd0600691"
CHACHA_CT_TAG = CHACHA_CT + CHACHA_TAG

HKDF_IKM1 = "0b" * 22
HKDF_SALT1 = "000102030405060708090a0b0c"
HKDF_INFO1 = "f0f1f2f3f4f5f6f7f8f9"
HKDF_IKM2 = hexs(bytes(range(0x50)))
HKDF_SALT2 = hexs(bytes(range(0x60, 0xB0)))
HKDF_INFO2 = hexs(bytes(range(0xB0, 0x100)))
HKDF_SHA256_1 = ("3cb25f25faacd57a90434f64d0362f2a"
                 "2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
                 "34007208d5b887185865")
HKDF_SHA256_2 = ("b11e398dc80327a1c8e7f78c596a4934"
                 "4f012eda2d4efad8a050cc4c19afa97c"
                 "59045a99cac7827271cb41c65e590e09"
                 "da3275600c2f09b8367793a9aca3db71"
                 "cc30c58179ec3e87c14c01d5c1f3434f"
                 "1d87")
HKDF_SHA256_3 = ("8da4e775a563c18f715f802a063c5a31"
                 "b8a11f5c5ee1879ec3454e5f3c738d2d"
                 "9d201395faa4b61a96c8")
HKDF_SHA512_1 = ("832390086cda71fb47625bb5ceb168e4"
                 "c8e26a1a16ed34d9fc7fe92c14815793"
                 "38da362cb8d9f925d7cb")
HKDF_SHA512_2 = ("ce6c97192805b346e6161e821ed16567"
                 "3b84f400a2b514b2fe23d84cd189ddf1"
                 "b695b48cbd1c8388441137b3ce28f16a"
                 "a64ba33ba466b24df6cfcb021ecff235"
                 "f6a2056ce3af1de44d572097a8505d9e"
                 "7a93")
HKDF_SHA512_3 = ("f5fa02b18298a72a8c23898a8703472c"
                 "6eb179dc204c03425c970e3b164bf90f"
                 "ff22d04836d0e2343bac")
for name, hx, nbytes in [("sha256-1", HKDF_SHA256_1, 42),
                         ("sha256-2", HKDF_SHA256_2, 82),
                         ("sha256-3", HKDF_SHA256_3, 42),
                         ("sha512-1", HKDF_SHA512_1, 42),
                         ("sha512-2", HKDF_SHA512_2, 82),
                         ("sha512-3", HKDF_SHA512_3, 42)]:
    if len(hx) != nbytes * 2:
        fail("bad hardcoded HKDF vector %s length %d" % (name, len(hx)))

# ---------------------------------------------------------------------------
# Build the AnLang test program.
# ---------------------------------------------------------------------------
expected = []

def emit(line):
    return "    " + line + "\n"

src_lines = []
src_lines.append(f'''(anl 1 (module cryptosafe)
  (import "{ROOT}/lib/std/crypto.anl"
    (only sha1_hex sha1_hex_or hmac_sha1_hex hmac_sha1_hex_or
          aes128_gcm_encrypt aes128_gcm_encrypt_or aes128_gcm_decrypt aes128_gcm_decrypt_or
          aes192_gcm_encrypt aes192_gcm_encrypt_or aes192_gcm_decrypt aes192_gcm_decrypt_or
          aes256_gcm_encrypt aes256_gcm_encrypt_or aes256_gcm_decrypt aes256_gcm_decrypt_or
          chacha20_poly1305_encrypt chacha20_poly1305_encrypt_or
          chacha20_poly1305_decrypt chacha20_poly1305_decrypt_or
          hkdf_sha256 hkdf_sha256_or hkdf_sha512 hkdf_sha512_or
          ct_equal zeroize_bytes))
  (import "{ROOT}/lib/std/tls.anl"
    (only cert_parse_pem cert_free cert_spki_sha256_hex cert_spki_sha256_hex_or
          cert_spki_sha512_hex cert_spki_sha512_hex_or cert_spki_sha256_matches
          cert_spki_sha512_matches))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/fs.anl" (only read_file_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool println_u64))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals length))
  (fn main (params) (ret u32) (effects io alloc)
''')

def add_print_string(expr):
    src_lines.append(emit(f"(call println_string {expr})"))

def add_print_bool(expr):
    src_lines.append(emit(f"(call println_bool {expr})"))

def add_print_u64(expr):
    src_lines.append(emit(f"(call println_u64 {expr})"))

def add_equals_check(expr, expected_value):
    add_print_bool(f"(call equals {expr} \"{expected_value}\")")
    expected.append("true")

# --- SHA-1 / HMAC-SHA1 (legacy) ---
src_lines.append('    (let k20 (call hex_decode_or "' + "0b" * 20 + '" ""))\n')
src_lines.append('    (let k80 (call hex_decode_or "' + "aa" * 80 + '" ""))\n')
add_print_string('(call sha1_hex "abc")'); expected.append(SHA1_ABC)
add_print_string('(call sha1_hex "")'); expected.append(SHA1_EMPTY)
add_print_string('(call sha1_hex "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq")')
expected.append(SHA1_LONG)
add_equals_check('(call sha1_hex_or "abc" "fb")', SHA1_ABC)
add_print_string('(call hmac_sha1_hex k20 "Hi There")'); expected.append(HMAC1_HI)
add_print_string('(call hmac_sha1_hex "Jefe" "what do ya want for nothing?")')
expected.append(HMAC1_JEFE)
add_print_string('(call hmac_sha1_hex k80 "Test Using Larger Than Block-Size Key - Hash Key First")')
expected.append(HMAC1_LONG_KEY)
add_print_string('(call hmac_sha1_hex k80 "Test Using Larger Than Block-Size Key and Larger Than One Block-Size Data")')
expected.append(HMAC1_LONG_KEY_DATA)
add_equals_check('(call hmac_sha1_hex_or "Jefe" "what do ya want for nothing?" "fb")', HMAC1_JEFE)

# --- AES-GCM standard vectors ---
src_lines.append('    (let k16 (call hex_decode_or "00000000000000000000000000000000" ""))\n')
src_lines.append('    (let n12 (call hex_decode_or "000000000000000000000000" ""))\n')
src_lines.append('    (let z16 (call hex_decode_or "' + "00" * 16 + '" ""))\n')
src_lines.append('    (let k24 (call hex_decode_or "' + "00" * 24 + '" ""))\n')
src_lines.append('    (let k32z (call hex_decode_or "' + "00" * 32 + '" ""))\n')
add_print_string('(call hex_encode (call aes128_gcm_encrypt k16 n12 "" ""))')
expected.append(AES128_TC1)
add_print_string('(call hex_encode (call aes128_gcm_encrypt k16 n12 z16 ""))')
expected.append(AES128_TC2)
add_print_string('(call hex_encode (call aes192_gcm_encrypt k24 n12 "" ""))')
expected.append(AES192_TC1)
add_print_string('(call hex_encode (call aes192_gcm_encrypt k24 n12 z16 ""))')
expected.append(AES192_TC2)
add_print_string('(call hex_encode (call aes256_gcm_encrypt k32z n12 "" ""))')
expected.append(AES256_TC1)
add_print_string('(call hex_encode (call aes256_gcm_encrypt k32z n12 z16 ""))')
expected.append(AES256_TC2)

# Round-trips with non-empty data/AAD for all three AES key sizes.
src_lines.append('    (let a16 (call hex_decode_or "000102030405060708090a0b0c0d0e0f" ""))\n')
src_lines.append('    (let a24 (call hex_decode_or "000102030405060708090a0b0c0d0e0f1011121314151617" ""))\n')
src_lines.append('    (let a32 (call hex_decode_or "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f" ""))\n')
src_lines.append('    (let n2 (call hex_decode_or "a0a1a2a3a4a5a6a7a8a9aaab" ""))\n')
src_lines.append('    (let msg "hello anlang aead")\n')
src_lines.append('    (let hdr "header")\n')
for bits, kname, enc, dec in [
        ("128", "a16", "aes128_gcm_encrypt", "aes128_gcm_decrypt"),
        ("192", "a24", "aes192_gcm_encrypt", "aes192_gcm_decrypt"),
        ("256", "a32", "aes256_gcm_encrypt", "aes256_gcm_decrypt")]:
    src_lines.append(f'    (let ct{bits} (call {enc} {kname} n2 msg hdr))\n')
    add_print_bool(f'(call equals (call {dec} {kname} n2 ct{bits} hdr) msg)')
    expected.append("true")

# Empty plaintext succeeds with empty result even with a non-empty fallback sentinel.
src_lines.append('    (let tag128 (call hex_decode_or "' + AES128_TC1 + '" ""))\n')
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 tag128 "" "FB")', "")
# Valid TC2 ciphertext/tag.
src_lines.append('    (let c128 (call hex_decode_or "' + AES128_TC2 + '" ""))\n')
add_equals_check('(call hex_encode (call aes128_gcm_decrypt k16 n12 c128 ""))', "00" * 16)

# Negative AES-GCM cases.
add_equals_check('(call aes256_gcm_encrypt_or k16 n12 msg hdr "fb")', "fb")
add_equals_check('(call aes128_gcm_encrypt_or a32 n2 msg hdr "fb")', "fb")
add_equals_check('(call aes192_gcm_encrypt_or a24 "short" msg hdr "fb")', "fb")
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 "tiny" "" "fb")', "fb")
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 "" "" "fb")', "fb")
# Short buffer (ciphertext only, no 16-byte tag).
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 (call hex_decode_or "0388dace60b6a392f328c2b971b2fe78" "") "" "fb")', "fb")
# Tampered ciphertext byte.
src_lines.append('    (let ctam (call hex_decode_or "' + "02" + AES128_TC2[2:] + '" ""))\n')
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 ctam "" "fb")', "fb")
# Tampered tag byte.
src_lines.append('    (let ttam (call hex_decode_or "' + AES128_TC2[:-2] + "de" + '" ""))\n')
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 ttam "" "fb")', "fb")
# Wrong AAD and wrong key.
add_equals_check('(call aes128_gcm_decrypt_or k16 n12 c128 "wrong" "fb")', "fb")
src_lines.append('    (let wk16 (call hex_decode_or "00000000000000000000000000000001" ""))\n')
add_equals_check('(call aes128_gcm_decrypt_or wk16 n12 c128 "" "fb")', "fb")
add_equals_check('(call aes128_gcm_decrypt k16 n12 "tiny" "")', "")

# --- ChaCha20-Poly1305 RFC 8439 ---
src_lines.append(f'    (let ck (call hex_decode_or "{CHACHA_KEY}" ""))\n')
src_lines.append(f'    (let cn (call hex_decode_or "{CHACHA_NONCE}" ""))\n')
src_lines.append(f'    (let ca (call hex_decode_or "{CHACHA_AAD}" ""))\n')
add_equals_check('(call hex_encode (call chacha20_poly1305_encrypt ck cn "' + CHACHA_PT + '" ca))',
                 CHACHA_CT_TAG)
src_lines.append('    (let cch (call hex_decode_or "' + CHACHA_CT_TAG + '" ""))\n')
add_print_bool(f'(call equals (call chacha20_poly1305_decrypt ck cn cch ca) "{CHACHA_PT}")')
expected.append("true")
# Empty plaintext success with fallback sentinel.
src_lines.append('    (let cempty (call chacha20_poly1305_encrypt ck cn "" ""))\n')
add_print_bool('(call equals (call chacha20_poly1305_decrypt_or ck cn cempty "" "FB") "")')
expected.append("true")
add_print_u64('(call length cempty)'); expected.append("16")
# Negative cases.
add_equals_check('(call chacha20_poly1305_encrypt_or k16 n12 msg hdr "fb")', "fb")
add_equals_check('(call chacha20_poly1305_encrypt_or ck (call hex_decode_or "' + CHACHA_NONCE[:-2] + '" "") msg hdr "fb")', "fb")
add_equals_check('(call chacha20_poly1305_decrypt_or ck cn "tiny" "" "fb")', "fb")
add_equals_check('(call chacha20_poly1305_decrypt_or ck cn "" "" "fb")', "fb")
src_lines.append('    (let cctam (call hex_decode_or "c' + CHACHA_CT_TAG[1:] + '" ""))\n')
add_equals_check('(call chacha20_poly1305_decrypt_or ck cn cctam ca "fb")', "fb")
src_lines.append('    (let cttam (call hex_decode_or "' + CHACHA_CT_TAG[:-1] + '0" ""))\n')
add_equals_check('(call chacha20_poly1305_decrypt_or ck cn cttam ca "fb")', "fb")
add_equals_check('(call chacha20_poly1305_decrypt_or ck cn cch "wrong" "fb")', "fb")
src_lines.append('    (let cwk (call hex_decode_or "' + CHACHA_KEY[:-2] + '9e" ""))\n')
add_equals_check('(call chacha20_poly1305_decrypt_or cwk cn cch ca "fb")', "fb")
add_equals_check('(call chacha20_poly1305_decrypt ck cn "tiny" "")', "")

# --- HKDF RFC 5869 + HKDF-SHA512 ---
src_lines.append(f'    (let hikm1 (call hex_decode_or "{HKDF_IKM1}" ""))\n')
src_lines.append(f'    (let hsalt1 (call hex_decode_or "{HKDF_SALT1}" ""))\n')
src_lines.append(f'    (let hinfo1 (call hex_decode_or "{HKDF_INFO1}" ""))\n')
src_lines.append(f'    (let hikm2 (call hex_decode_or "{HKDF_IKM2}" ""))\n')
src_lines.append(f'    (let hsalt2 (call hex_decode_or "{HKDF_SALT2}" ""))\n')
src_lines.append(f'    (let hinfo2 (call hex_decode_or "{HKDF_INFO2}" ""))\n')
add_print_string('(call hex_encode (call hkdf_sha256 hikm1 hsalt1 hinfo1 (const u32 42)))')
expected.append(HKDF_SHA256_1)
add_print_string('(call hex_encode (call hkdf_sha256 hikm2 hsalt2 hinfo2 (const u32 82)))')
expected.append(HKDF_SHA256_2)
add_print_string('(call hex_encode (call hkdf_sha256 hikm1 "" "" (const u32 42)))')
expected.append(HKDF_SHA256_3)
add_print_string('(call hex_encode (call hkdf_sha512 hikm1 hsalt1 hinfo1 (const u32 42)))')
expected.append(HKDF_SHA512_1)
add_print_string('(call hex_encode (call hkdf_sha512 hikm2 hsalt2 hinfo2 (const u32 82)))')
expected.append(HKDF_SHA512_2)
add_print_string('(call hex_encode (call hkdf_sha512 hikm1 "" "" (const u32 42)))')
expected.append(HKDF_SHA512_3)
# Bounds and fallback cases.
add_equals_check('(call hkdf_sha256_or hikm1 hsalt1 hinfo1 (const u32 0) "fb")', "fb")
add_equals_check('(call hkdf_sha256_or hikm1 hsalt1 hinfo1 (const u32 8161) "fb")', "fb")
add_equals_check('(call hkdf_sha512_or hikm1 hsalt1 hinfo1 (const u32 0) "fb")', "fb")
add_equals_check('(call hkdf_sha512_or hikm1 hsalt1 hinfo1 (const u32 16321) "fb")', "fb")
add_equals_check('(call hkdf_sha256 hikm1 hsalt1 hinfo1 (const u32 0))', "")

# --- Constant-time equality ---
for a, b, exp in [("abc", "abc", "true"), ("", "", "true"),
                  ("abc", "abd", "false"), ("abc", "ab", "false"),
                  ("abc", "xbc", "false"), ("abc", "abX", "false"),
                  ("secret", "secret", "true")]:
    add_print_bool(f'(call ct_equal "{a}" "{b}")')
    expected.append(exp)

# --- Secure zeroization for bytes buffers ---
src_lines.append('    (let zb (bytes.new (const u64 8)))\n')
add_print_bool('(bytes.append_str zb "secret!!")'); expected.append("true")
add_print_bool('(call zeroize_bytes zb)'); expected.append("true")
add_print_string('(call hex_encode (bytes.to_string zb))'); expected.append("00" * 8)
add_print_u64('(bytes.len zb)'); expected.append("8")
add_print_bool('(call zeroize_bytes (const i64 0))'); expected.append("false")
add_print_bool('(call zeroize_bytes (const i64 -1))'); expected.append("false")
add_print_bool('(call zeroize_bytes (const i64 12345))'); expected.append("false")
src_lines.append('    (let zb2 (bytes.new (const u64 4)))\n')
add_print_bool('(bytes.append_str zb2 "abcd")'); expected.append("true")
src_lines.append('    (bytes.free zb2)\n')
add_print_bool('(call zeroize_bytes zb2)'); expected.append("false")
src_lines.append('    (bytes.free zb)\n')

# --- Certificate SPKI/key pinning hashes ---
src_lines.append(f'    (let cpem (call read_file_or "{cert}" ""))\n')
src_lines.append('    (let ch (call cert_parse_pem cpem))\n')
add_print_bool('(gt ch (const i64 0))'); expected.append("true")
add_equals_check('(call cert_spki_sha256_hex ch)', spki_sha256)
add_equals_check('(call cert_spki_sha512_hex ch)', spki_sha512)
add_equals_check('(call cert_spki_sha256_hex_or ch "fb")', spki_sha256)
add_equals_check('(call cert_spki_sha512_hex_or ch "fb")', spki_sha512)
add_equals_check('(call cert_spki_sha256_hex_or (const i64 0) "fb")', "fb")
add_equals_check('(call cert_spki_sha512_hex_or (const i64 999) "fb")', "fb")
add_equals_check('(call cert_spki_sha256_hex (const i64 0))', "")
add_print_bool(f'(call cert_spki_sha256_matches ch "{spki_sha256}")'); expected.append("true")
add_print_bool(f'(call cert_spki_sha256_matches ch "{wrong_pin}")'); expected.append("false")
add_print_bool(f'(call cert_spki_sha512_matches ch "{spki_sha512}")'); expected.append("true")
add_print_bool(f'(call cert_spki_sha512_matches (const i64 0) "{spki_sha512}")'); expected.append("false")
src_lines.append('    (call cert_free ch)\n')
src_lines.append('    (return (const u32 0))))\n')

src = TMP / "crypto_safe.anl"
src.write_text("".join(src_lines))
expected_out = ("\n".join(expected) + "\n").encode()

# ---------------------------------------------------------------------------
# Build once, then run interpreter + native under both providers.
# ---------------------------------------------------------------------------
exe = TMP / "crypto_safe_bin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=120)
if rb.returncode != 0:
    fail("native build failed: " + rb.stderr.decode())

for backend in ["openssl", "mbedtls"]:
    env = dict(os.environ)
    env["ANLANG_CRYPTO_BACKEND"] = backend
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120, env=env)
    out = ri.stdout
    if out == expected_out + b"0\n":
        out = expected_out
    if ri.returncode != 0 or out != expected_out:
        fail("interpreter %s rc=%s out=%r err=%s" %
             (backend, ri.returncode, out, ri.stderr.decode("utf-8", "replace")))
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=120, env=env)
    if rn.returncode != 0 or rn.stdout != expected_out:
        fail("native %s rc=%s out=%r err=%s" %
             (backend, rn.returncode, rn.stdout, rn.stderr.decode("utf-8", "replace")))

print("crypto safe smoke ok")
