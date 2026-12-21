#ifndef ANLANG_CRYPTO_RUNTIME_H
#define ANLANG_CRYPTO_RUNTIME_H
#include <stdint.h>
int64_t anl_crypto_sha256_hex(const unsigned char *in, int64_t len, char *out65);
int64_t anl_crypto_hmac_sha256_hex(const unsigned char *key, int64_t keylen,
                               const unsigned char *msg, int64_t msglen, char *out65);
int64_t anl_crypto_sha1_hex(const unsigned char *in, int64_t len, char *out41);
int64_t anl_crypto_hmac_sha1_hex(const unsigned char *key, int64_t keylen,
                              const unsigned char *msg, int64_t msglen, char *out41);
int64_t anl_crypto_sha512_hex(const unsigned char *in, int64_t len, char *out129);
int64_t anl_crypto_sha384_hex(const unsigned char *in, int64_t len, char *out97);
int64_t anl_crypto_hmac_sha512_hex(const unsigned char *key, int64_t keylen,
                               const unsigned char *msg, int64_t msglen, char *out129);
int64_t anl_crypto_random(unsigned char *out, int64_t len);
unsigned char *anl_crypto_aes_gcm_encrypt(const unsigned char *key, int64_t keylen,
                                          const unsigned char *nonce, int64_t noncelen,
                                          const unsigned char *pt, int64_t ptlen,
                                          const unsigned char *aad, int64_t aadlen,
                                          int64_t *outlen);
unsigned char *anl_crypto_aes_gcm_decrypt(const unsigned char *key, int64_t keylen,
                                          const unsigned char *nonce, int64_t noncelen,
                                          const unsigned char *ct, int64_t ctlen,
                                          const unsigned char *aad, int64_t aadlen,
                                          int64_t *outlen);
unsigned char *anl_crypto_chacha20_poly1305_encrypt(const unsigned char *key, int64_t keylen,
                                                    const unsigned char *nonce, int64_t noncelen,
                                                    const unsigned char *pt, int64_t ptlen,
                                                    const unsigned char *aad, int64_t aadlen,
                                                    int64_t *outlen);
unsigned char *anl_crypto_chacha20_poly1305_decrypt(const unsigned char *key, int64_t keylen,
                                                    const unsigned char *nonce, int64_t noncelen,
                                                    const unsigned char *ct, int64_t ctlen,
                                                    const unsigned char *aad, int64_t aadlen,
                                                    int64_t *outlen);
unsigned char *anl_crypto_aes256_gcm_encrypt(const unsigned char *key, int64_t keylen,
                                            const unsigned char *nonce, int64_t noncelen,
                                            const unsigned char *pt, int64_t ptlen,
                                            const unsigned char *aad, int64_t aadlen,
                                            int64_t *outlen);
unsigned char *anl_crypto_aes256_gcm_decrypt(const unsigned char *key, int64_t keylen,
                                            const unsigned char *nonce, int64_t noncelen,
                                            const unsigned char *ct, int64_t ctlen,
                                            const unsigned char *aad, int64_t aadlen,
                                            int64_t *outlen);
int64_t anl_crypto_pbkdf2_sha256_hex(const unsigned char *password, int64_t plen,
                                 const unsigned char *salt, int64_t slen,
                                 int64_t iterations, int64_t out_len, char *out129);
unsigned char *anl_crypto_hkdf_sha256(const unsigned char *ikm, int64_t ikmlen,
                                      const unsigned char *salt, int64_t saltlen,
                                      const unsigned char *info, int64_t infolen,
                                      int64_t outlen);
unsigned char *anl_crypto_hkdf_sha512(const unsigned char *ikm, int64_t ikmlen,
                                      const unsigned char *salt, int64_t saltlen,
                                      const unsigned char *info, int64_t infolen,
                                      int64_t outlen);
int64_t anl_crypto_ct_equal(const unsigned char *a, int64_t alen,
                         const unsigned char *b, int64_t blen);
void anl_crypto_zeroize(void *p, int64_t len);
void anl_crypto_free(void *p);

/* Asymmetric key handles (opaque i64 values; private material is zeroized on
   free and stale/forged handles are rejected through a live-handle list). */
int64_t anl_crypto_ed25519_keygen(void);
int64_t anl_crypto_ed25519_key_from_seed(const unsigned char *seed, int64_t seedlen);
int64_t anl_crypto_ed25519_public_key(int64_t handle, unsigned char out[32]);
int64_t anl_crypto_ed25519_sign(int64_t handle, const unsigned char *msg, int64_t msglen,
                                unsigned char out[64]);
int64_t anl_crypto_ed25519_verify(const unsigned char *pk, int64_t pklen,
                                  const unsigned char *msg, int64_t msglen,
                                  const unsigned char *sig, int64_t siglen);
void anl_crypto_ed25519_free(int64_t handle);
int64_t anl_crypto_x25519_keygen(void);
int64_t anl_crypto_x25519_key_from_secret(const unsigned char *secret, int64_t secretlen);
int64_t anl_crypto_x25519_public_key(int64_t handle, unsigned char out[32]);
int64_t anl_crypto_x25519_shared_secret(int64_t handle, const unsigned char *peer,
                                        int64_t peerlen, unsigned char out[32]);
void anl_crypto_x25519_free(int64_t handle);
#endif
