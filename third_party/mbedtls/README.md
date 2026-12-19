# mbedTLS (vendored subset)

Source: https://github.com/Mbed-TLS/mbedtls (v2.28.8)
License: Apache-2.0 (see LICENSE in this directory).

Only the crypto primitives needed by uvcode's safe crypto provider are vendored:
SHA-256/SHA-512/SHA-1/MD5/MD2/MD4/RIPEMD-160 (MD dispatch), platform_util,
entropy and entropy_poll. This supports `std.crypto` with
`UVCODE_CRYPTO_BACKEND=mbedtls` without external build dependencies.
