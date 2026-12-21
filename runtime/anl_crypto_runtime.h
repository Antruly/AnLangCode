#ifndef ANLANG_CRYPTO_RUNTIME_H
#define ANLANG_CRYPTO_RUNTIME_H
long anl_crypto_sha256_hex(const unsigned char *in, long len, char *out65);
long anl_crypto_hmac_sha256_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out65);
long anl_crypto_sha1_hex(const unsigned char *in, long len, char *out41);
long anl_crypto_hmac_sha1_hex(const unsigned char *key, long keylen,
                              const unsigned char *msg, long msglen, char *out41);
long anl_crypto_sha512_hex(const unsigned char *in, long len, char *out129);
long anl_crypto_sha384_hex(const unsigned char *in, long len, char *out97);
long anl_crypto_hmac_sha512_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out129);
long anl_crypto_random(unsigned char *out, long len);
unsigned char *anl_crypto_aes_gcm_encrypt(const unsigned char *key, long keylen,
                                          const unsigned char *nonce, long noncelen,
                                          const unsigned char *pt, long ptlen,
                                          const unsigned char *aad, long aadlen,
                                          long *outlen);
unsigned char *anl_crypto_aes_gcm_decrypt(const unsigned char *key, long keylen,
                                          const unsigned char *nonce, long noncelen,
                                          const unsigned char *ct, long ctlen,
                                          const unsigned char *aad, long aadlen,
                                          long *outlen);
unsigned char *anl_crypto_chacha20_poly1305_encrypt(const unsigned char *key, long keylen,
                                                    const unsigned char *nonce, long noncelen,
                                                    const unsigned char *pt, long ptlen,
                                                    const unsigned char *aad, long aadlen,
                                                    long *outlen);
unsigned char *anl_crypto_chacha20_poly1305_decrypt(const unsigned char *key, long keylen,
                                                    const unsigned char *nonce, long noncelen,
                                                    const unsigned char *ct, long ctlen,
                                                    const unsigned char *aad, long aadlen,
                                                    long *outlen);
unsigned char *anl_crypto_aes256_gcm_encrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *pt, long ptlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen);
unsigned char *anl_crypto_aes256_gcm_decrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *ct, long ctlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen);
long anl_crypto_pbkdf2_sha256_hex(const unsigned char *password, long plen,
                                 const unsigned char *salt, long slen,
                                 long iterations, long out_len, char *out129);
unsigned char *anl_crypto_hkdf_sha256(const unsigned char *ikm, long ikmlen,
                                      const unsigned char *salt, long saltlen,
                                      const unsigned char *info, long infolen,
                                      long outlen);
unsigned char *anl_crypto_hkdf_sha512(const unsigned char *ikm, long ikmlen,
                                      const unsigned char *salt, long saltlen,
                                      const unsigned char *info, long infolen,
                                      long outlen);
long anl_crypto_ct_equal(const unsigned char *a, long alen,
                         const unsigned char *b, long blen);
void anl_crypto_zeroize(void *p, long len);
void anl_crypto_free(void *p);
#endif
