#!/usr/bin/env python3
"""Crypto asymmetric signing/key-exchange smoke gate.

Covers the std.crypto Ed25519/X25519 slice:
  * Ed25519 RFC 8032 sign/verify vectors (1, 2, 3) plus a 1024-byte message
    vector, keygen, seed import, public key export
  * X25519 RFC 7748 shared-secret vectors, Alice/Bob key agreement and public
    key derivation from fixed scalars
  * Negative/error cases: tampered signatures/messages/public keys, malformed
    lengths, non-canonical public key encodings, low-order/all-zero peer keys,
    wrong-type handles, forged handles and freed/use-after-free handles
  * Key lifecycle cleanup: free makes the handle unusable, double-free and
    forged free are ignored safely

Runs both the interpreter and a native build under both OpenSSL and bundled
mbedTLS crypto providers. Prints `crypto sign smoke ok` on success.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANLANG = ROOT / "build" / "anlangc"
TMP = Path(tempfile.mkdtemp(prefix="anlcryptosign-"))


def fail(msg):
    print("FAILED:", msg)
    sys.exit(1)


def hexs(data: bytes) -> str:
    return data.hex()


def flip_hex_byte(h: str, idx: int, mask: int = 1) -> str:
    b = bytearray.fromhex(h)
    b[idx] ^= mask
    return bytes(b).hex()


# ---------------------------------------------------------------------------
# Standard vectors (RFC 8032 / RFC 7748) and fixed extra vectors.
# ---------------------------------------------------------------------------
ED_SEED1 = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
ED_PUB1 = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
ED_SIG1 = ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8"
           "821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
ED_SEED2 = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"
ED_MSG2 = "72"
ED_PUB2 = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c"
ED_SIG2 = ("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e"
           "43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
ED_SEED3 = "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7"
ED_MSG3 = "af82"
ED_PUB3 = "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025"
ED_SIG3 = ("6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b"
           "538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a")

ED_LONG_SEED = hexs(bytes(range(32)))
ED_LONG_MSG = bytes((i * 7) % 256 for i in range(1024))
ED_LONG_MSG_HEX = hexs(ED_LONG_MSG)
ED_LONG_PUB = "03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8"
ED_LONG_SIG = ("afb88609a11c5fed28fc86cc44815827011f2fab28b56afd5f90b6952cd0f4a7"
               "80bec4cf2201dd9b284dc74bc8105bae8519dbff2f9811a4bcae261aec7f490d")

X_SCALAR1 = "a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4"
X_U1 = "e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c"
X_SHARED1 = "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552"
X_SCALAR2 = "4b66e9d4d1b4673c5ad22691957d6af5c11b6421e0ea01d42ca4169e7918ba0d"
X_U2 = "e5210f12786811d3f4b7959d0538ae2c31dbe7106fc03c3efc4cd549c715a493"
X_SHARED2 = "95cbde9476e8907d7aade45cb4b873f88b595a68799fa152e6f8f7647aac7957"
X_ALICE_SEC = "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a"
X_BOB_SEC = "5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb"
X_ALICE_PUB = "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a"
X_BOB_PUB = "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f"
X_AB_SHARED = "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"
X_ZERO = "00" * 32
X_LOW_ORDER = "01" + "00" * 31

ED_SIG1_TAMPER = flip_hex_byte(ED_SIG1, 0)
ED_SIG1_TAMPER_S = flip_hex_byte(ED_SIG1, 63)
ED_PUB_WRONG = ED_PUB2
ED_PUB_NONCANON = "ff" * 32
ED_SIG_SHORT = ED_SIG1[:-2]
ED_SIG_LONG = ED_SIG1 + "00"
ED_PUB_SHORT = ED_PUB1[:-2]
ED_PUB_LONG = ED_PUB1 + "00"

# ---------------------------------------------------------------------------
# Build the AnLang test program (split into small functions: the frontend has
# a fixed per-function variable limit).
# ---------------------------------------------------------------------------
expected = []
functions = []
order = []
current = None
current_name = None


def emit(line):
    current.append("    " + line + "\n")


def start_fn(name):
    global current, current_name
    current = []
    current_name = name


def end_fn():
    functions.append(
        "(fn %s\n    (params) (ret unit) (effects io alloc)\n%s"
        "    (return (const unit)))\n" % (current_name, "".join(current)))
    order.append(current_name)


def print_string(expr):
    emit(f"(call println_string {expr})")


def print_bool(expr):
    emit(f"(call println_bool {expr})")


def check_string(expr, value):
    print_string(expr)
    expected.append(value)


def check_bool(expr, value):
    print_bool(expr)
    expected.append("true" if value else "false")


def let(name, expr):
    emit(f"(let {name} {expr})")


def hexarg(h):
    return f'(call hex_decode_or "{h}" "")'


# --- Ed25519 sections ---
start_fn("ed_vector1")
let("seed", hexarg(ED_SEED1))
let("k", "(call ed25519_key_from_seed seed)")
check_bool("(gt k (const i64 0))", True)
let("pk", "(call ed25519_public_key k)")
check_string("(call hex_encode pk)", ED_PUB1)
let("sig", '(call ed25519_sign k "")')
check_string("(call hex_encode sig)", ED_SIG1)
let("pub", hexarg(ED_PUB1))
let("s", hexarg(ED_SIG1))
check_bool('(call ed25519_verify pub "" s)', True)
emit("(call ed25519_free k)")
end_fn()

start_fn("ed_vector2")
let("seed", hexarg(ED_SEED2))
let("k", "(call ed25519_key_from_seed seed)")
check_bool("(gt k (const i64 0))", True)
check_string("(call hex_encode (call ed25519_public_key k))", ED_PUB2)
let("msg", hexarg(ED_MSG2))
check_string("(call hex_encode (call ed25519_sign k msg))", ED_SIG2)
let("pub", hexarg(ED_PUB2))
let("s", hexarg(ED_SIG2))
check_bool("(call ed25519_verify pub msg s)", True)
emit("(call ed25519_free k)")
end_fn()

start_fn("ed_vector3")
let("seed", hexarg(ED_SEED3))
let("k", "(call ed25519_key_from_seed seed)")
check_bool("(gt k (const i64 0))", True)
check_string("(call hex_encode (call ed25519_public_key k))", ED_PUB3)
let("msg", hexarg(ED_MSG3))
check_string("(call hex_encode (call ed25519_sign k msg))", ED_SIG3)
let("pub", hexarg(ED_PUB3))
let("s", hexarg(ED_SIG3))
check_bool("(call ed25519_verify pub msg s)", True)
emit("(call ed25519_free k)")
end_fn()

start_fn("ed_long")
let("seed", hexarg(ED_LONG_SEED))
let("msg", hexarg(ED_LONG_MSG_HEX))
let("k", "(call ed25519_key_from_seed seed)")
check_bool("(gt k (const i64 0))", True)
let("pk", "(call ed25519_public_key k)")
check_string("(call hex_encode pk)", ED_LONG_PUB)
check_string("(call hex_encode (call ed25519_sign k msg))", ED_LONG_SIG)
let("s", hexarg(ED_LONG_SIG))
check_bool("(call ed25519_verify pk msg s)", True)
let("one", hexarg("00"))
check_bool("(call ed25519_verify pk one s)", False)
emit("(call ed25519_free k)")
end_fn()

start_fn("ed_negative_a")
let("pub", hexarg(ED_PUB1))
let("s", hexarg(ED_SIG1))
let("sigbad", hexarg(ED_SIG1_TAMPER))
let("sigbad_s", hexarg(ED_SIG1_TAMPER_S))
let("pub2", hexarg(ED_PUB_WRONG))
let("pubnc", hexarg(ED_PUB_NONCANON))
check_bool('(call ed25519_verify pub "" sigbad)', False)
check_bool('(call ed25519_verify pub "" sigbad_s)', False)
check_bool('(call ed25519_verify pub "tampered" s)', False)
check_bool('(call ed25519_verify pub2 "" s)', False)
check_bool('(call ed25519_verify pubnc "" s)', False)
end_fn()

start_fn("ed_negative_b")
let("pub", hexarg(ED_PUB1))
let("s", hexarg(ED_SIG1))
let("sigshort", hexarg(ED_SIG_SHORT))
let("siglong", hexarg(ED_SIG_LONG))
let("pubshort", hexarg(ED_PUB_SHORT))
let("publong", hexarg(ED_PUB_LONG))
let("seed31", hexarg("11" * 31))
let("seed33", hexarg("11" * 33))
check_bool('(call ed25519_verify pub "" sigshort)', False)
check_bool('(call ed25519_verify pub "" siglong)', False)
check_bool('(call ed25519_verify pubshort "" s)', False)
check_bool('(call ed25519_verify publong "" s)', False)
check_bool('(call ed25519_verify "" "" s)', False)
check_bool('(eq (call ed25519_key_from_seed "") (const i64 0))', True)
check_bool("(eq (call ed25519_key_from_seed seed31) (const i64 0))", True)
check_bool("(eq (call ed25519_key_from_seed seed33) (const i64 0))", True)
end_fn()

start_fn("ed_lifecycle")
let("k", "(call ed25519_keygen)")
let("k2", "(call ed25519_keygen)")
check_bool("(gt k (const i64 0))", True)
check_bool("(gt k2 (const i64 0))", True)
let("pk", "(call ed25519_public_key k)")
let("pk2", "(call ed25519_public_key k2)")
check_bool("(eq (str.len pk) (const u64 32))", True)
check_bool("(not (call ct_equal pk pk2))", True)
let("sig", '(call ed25519_sign k "hello ed25519")')
check_bool("(eq (str.len sig) (const u64 64))", True)
check_bool('(call ed25519_verify pk "hello ed25519" sig)', True)
check_bool('(call ed25519_verify pk "hello ed25520" sig)', False)
check_bool('(call equals (call ed25519_sign k "deterministic") (call ed25519_sign k "deterministic"))', True)
let("xk", "(call x25519_keygen)")
check_string('(call ed25519_public_key_or xk "fb")', "fb")
check_string('(call ed25519_sign_or xk "m" "fb")', "fb")
emit("(call ed25519_free k)")
check_string('(call ed25519_public_key_or k "fb")', "fb")
check_string("(call ed25519_public_key k)", "")
check_string('(call ed25519_sign_or k "hello ed25519" "fb")', "fb")
check_string('(call ed25519_sign k "hello ed25519")', "")
emit("(call ed25519_free k)")
check_bool('(call ed25519_verify pk "hello ed25519" sig)', True)
check_string('(call ed25519_public_key_or (const i64 12345) "fb")', "fb")
check_string('(call ed25519_sign_or (const i64 12345) "m" "fb")', "fb")
check_string('(call ed25519_public_key_or (const i64 0) "fb")', "fb")
emit("(call ed25519_free (const i64 12345))")
emit("(call ed25519_free (const i64 0))")
emit("(call ed25519_free k2)")
emit("(call x25519_free xk)")
end_fn()

# --- X25519 sections ---
start_fn("x_vector1")
let("sc", hexarg(X_SCALAR1))
let("u", hexarg(X_U1))
let("k", "(call x25519_key_from_secret sc)")
check_bool("(gt k (const i64 0))", True)
let("sh", "(call x25519_shared_secret k u)")
check_string("(call hex_encode sh)", X_SHARED1)
check_bool('(call equals (call x25519_shared_secret_or k u "") sh)', True)
emit("(call x25519_free k)")
end_fn()

start_fn("x_vector2")
let("sc", hexarg(X_SCALAR2))
let("u", hexarg(X_U2))
let("k", "(call x25519_key_from_secret sc)")
check_bool("(gt k (const i64 0))", True)
check_string("(call hex_encode (call x25519_shared_secret k u))", X_SHARED2)
emit("(call x25519_free k)")
end_fn()

start_fn("x_alice_bob")
let("asec", hexarg(X_ALICE_SEC))
let("bsec", hexarg(X_BOB_SEC))
let("a", "(call x25519_key_from_secret asec)")
let("b", "(call x25519_key_from_secret bsec)")
let("apub", "(call x25519_public_key a)")
let("bpub", "(call x25519_public_key b)")
check_string("(call hex_encode apub)", X_ALICE_PUB)
check_string("(call hex_encode bpub)", X_BOB_PUB)
let("sa", "(call x25519_shared_secret a bpub)")
let("sb", "(call x25519_shared_secret b apub)")
check_string("(call hex_encode sa)", X_AB_SHARED)
check_string("(call hex_encode sb)", X_AB_SHARED)
check_bool("(call ct_equal sa sb)", True)
emit("(call x25519_free a)")
emit("(call x25519_free b)")
end_fn()

start_fn("x_keygen")
let("a", "(call x25519_keygen)")
let("b", "(call x25519_keygen)")
check_bool("(and (gt a (const i64 0)) (gt b (const i64 0)))", True)
let("apub", "(call x25519_public_key a)")
let("bpub", "(call x25519_public_key b)")
check_bool("(eq (str.len apub) (const u64 32))", True)
check_bool("(eq (str.len bpub) (const u64 32))", True)
check_bool("(not (call ct_equal apub bpub))", True)
let("sh1", "(call x25519_shared_secret a bpub)")
let("sh2", "(call x25519_shared_secret b apub)")
let("sh3", '(call x25519_shared_secret_or a bpub "fb")')
check_bool("(eq (str.len sh1) (const u64 32))", True)
check_bool("(call ct_equal sh1 sh2)", True)
check_bool("(call ct_equal sh1 sh3)", True)
emit("(call x25519_free a)")
emit("(call x25519_free b)")
end_fn()

start_fn("x_negative")
let("asec", hexarg(X_ALICE_SEC))
let("a", "(call x25519_key_from_secret asec)")
let("bpub", hexarg(X_BOB_PUB))
let("sa", "(call x25519_shared_secret a bpub)")
let("zero", hexarg(X_ZERO))
let("low", hexarg(X_LOW_ORDER))
let("tampeer", hexarg(flip_hex_byte(X_BOB_PUB, 0)))
let("peer33", hexarg("22" * 33))
let("sec31", hexarg("33" * 31))
let("sec33", hexarg("33" * 33))
let("tam", '(call x25519_shared_secret_or a tampeer "")')
check_bool("(eq (str.len tam) (const u64 32))", True)
check_bool("(not (call ct_equal tam sa))", True)
check_string('(call x25519_shared_secret_or a "short" "fb")', "fb")
check_string('(call x25519_shared_secret_or a "" "fb")', "fb")
check_string('(call x25519_shared_secret_or a peer33 "fb")', "fb")
check_string('(call x25519_shared_secret a "short")', "")
check_string('(call x25519_shared_secret_or a zero "fb")', "fb")
check_string("(call x25519_shared_secret a zero)", "")
check_string('(call x25519_shared_secret_or a low "fb")', "fb")
check_string("(call x25519_shared_secret a low)", "")
check_string('(call x25519_shared_secret_or (const i64 12345) bpub "fb")', "fb")
check_string("(call x25519_shared_secret (const i64 12345) bpub)", "")
check_bool('(eq (call x25519_key_from_secret "") (const i64 0))', True)
check_bool("(eq (call x25519_key_from_secret sec31) (const i64 0))", True)
check_bool("(eq (call x25519_key_from_secret sec33) (const i64 0))", True)
let("ek", "(call ed25519_keygen)")
check_string('(call x25519_public_key_or ek "fb")', "fb")
check_string('(call x25519_shared_secret_or ek bpub "fb")', "fb")
emit("(call ed25519_free ek)")
emit("(call x25519_free a)")
end_fn()

start_fn("x_lifecycle")
let("asec", hexarg(X_ALICE_SEC))
let("bsec", hexarg(X_BOB_SEC))
let("a", "(call x25519_key_from_secret asec)")
let("b", "(call x25519_key_from_secret bsec)")
let("apub", "(call x25519_public_key a)")
let("bpub", "(call x25519_public_key b)")
emit("(call x25519_free a)")
check_string('(call x25519_public_key_or a "fb")', "fb")
check_string("(call x25519_public_key a)", "")
check_string('(call x25519_shared_secret_or a bpub "fb")', "fb")
check_string("(call x25519_shared_secret a bpub)", "")
emit("(call x25519_free a)")
check_string('(call hex_encode (call x25519_shared_secret_or b apub ""))', X_AB_SHARED)
check_bool("(eq (str.len (call x25519_public_key b)) (const u64 32))", True)
emit("(call x25519_free b)")
check_string('(call x25519_public_key_or b "fb")', "fb")
check_string("(call x25519_shared_secret b apub)", "")
end_fn()

src_lines = []
src_lines.append(f'''(anl 1 (module cryptosign)
  (import "{ROOT}/lib/std/crypto.anl"
    (only ed25519_keygen ed25519_key_from_seed ed25519_public_key
          ed25519_public_key_or ed25519_sign ed25519_sign_or ed25519_verify
          ed25519_free x25519_keygen x25519_key_from_secret x25519_public_key
          x25519_public_key_or x25519_shared_secret x25519_shared_secret_or
          x25519_free ct_equal))
  (import "{ROOT}/lib/std/codec.anl" (only hex_encode hex_decode_or))
  (import "{ROOT}/lib/std/io.anl" (only println_bool))
  (import "{ROOT}/lib/std/string.anl" (only println_string equals))
''')
src_lines.extend(functions)
src_lines.append("  (fn main (params) (ret u32) (effects io alloc)\n")
for name in order:
    src_lines.append(f"    (call {name})\n")
src_lines.append("    (return (const u32 0)))\n)\n")

src = TMP / "crypto_sign.anl"
src.write_text("".join(src_lines))
expected_out = ("\n".join(expected) + "\n").encode()

# ---------------------------------------------------------------------------
# Build once, then run interpreter + native under both providers.
# ---------------------------------------------------------------------------
exe = TMP / "crypto_sign_bin"
rb = subprocess.run([str(ANLANG), "build", str(src), "-o", str(exe)],
                    cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=180)
if rb.returncode != 0:
    fail("native build failed: " + rb.stderr.decode("utf-8", "replace"))

for backend in ["openssl", "mbedtls"]:
    env = dict(os.environ)
    env["ANLANG_CRYPTO_BACKEND"] = backend
    ri = subprocess.run([str(ANLANG), "run", str(src)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180, env=env)
    out = ri.stdout
    if out == expected_out + b"0\n":
        out = expected_out
    if ri.returncode != 0 or out != expected_out:
        fail("interpreter %s rc=%s out=%r err=%s" %
             (backend, ri.returncode, out, ri.stderr.decode("utf-8", "replace")))
    rn = subprocess.run([str(exe)], cwd=str(ROOT),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        timeout=180, env=env)
    if rn.returncode != 0 or rn.stdout != expected_out:
        fail("native %s rc=%s out=%r err=%s" %
             (backend, rn.returncode, rn.stdout, rn.stderr.decode("utf-8", "replace")))

print("crypto sign smoke ok")
