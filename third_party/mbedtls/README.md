# mbedTLS (vendored subset)

Source: https://github.com/Mbed-TLS/mbedtls (v2.28.8)
License: Apache-2.0 (see LICENSE in this directory).

Only the crypto primitives needed by AnLang's safe crypto provider are vendored:
SHA-256/SHA-512/SHA-1/MD5/MD2/MD4/RIPEMD-160 (MD dispatch), AES (pure C),
GCM/cipher wrapper, ChaCha20/Poly1305/ChaCha20-Poly1305, constant-time helpers,
PBKDF2, platform_util, entropy/entropy_poll and timing. The vendored
`include/mbedtls/config.h` enables only these modules (plus the platform/FS
support they need). This supports `std.crypto` with
`ANLANG_CRYPTO_BACKEND=mbedtls` without external build dependencies.

`std.crypto` Ed25519/X25519 on the mbedTLS provider uses AnLang's
bundled `runtime/anl_curve25519.c` implementation (mbedTLS 2.28.8 does
not implement Ed25519) with this subset's SHA-512 for Ed25519 hashing.
