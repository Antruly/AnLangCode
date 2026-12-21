#ifndef ANLANG_CURVE25519_H
#define ANLANG_CURVE25519_H
#include <stdint.h>

/* Bundled RFC 8032 Ed25519 and RFC 7748 X25519 primitives used by the
   mbedTLS crypto provider (mbedTLS 2.28.8 has no Ed25519 support).
   SHA-512 comes from the vendored mbedTLS subset.  All inputs/outputs are
   fixed-size byte buffers; callers own them. */
int anl_curve25519_ed25519_public(const unsigned char seed[32], unsigned char pk[32]);
int anl_curve25519_ed25519_sign(const unsigned char seed[32], const unsigned char pk[32],
                                const unsigned char *msg, int64_t msglen,
                                unsigned char sig[64]);
int anl_curve25519_ed25519_verify(const unsigned char pk[32],
                                  const unsigned char *msg, int64_t msglen,
                                  const unsigned char sig[64]);
int anl_curve25519_x25519(const unsigned char scalar[32], const unsigned char u[32],
                          unsigned char out[32]);
int anl_curve25519_x25519_public(const unsigned char scalar[32], unsigned char pub[32]);
#endif
