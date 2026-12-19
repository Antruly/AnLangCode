#ifndef ANLANG_CRYPTO_RUNTIME_H
#define ANLANG_CRYPTO_RUNTIME_H
long uv_crypto_sha256_hex(const unsigned char *in, long len, char *out65);
long uv_crypto_hmac_sha256_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out65);
long uv_crypto_sha512_hex(const unsigned char *in, long len, char *out129);
long uv_crypto_sha384_hex(const unsigned char *in, long len, char *out97);
long uv_crypto_hmac_sha512_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out129);
long uv_crypto_random(unsigned char *out, long len);
unsigned char *uv_crypto_aes256_gcm_encrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *pt, long ptlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen);
unsigned char *uv_crypto_aes256_gcm_decrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *ct, long ctlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen);
long uv_crypto_pbkdf2_sha256_hex(const unsigned char *password, long plen,
                                 const unsigned char *salt, long slen,
                                 long iterations, long out_len, char *out129);
void uv_crypto_free(void *p);
#endif
