#ifdef _WIN32
#include "anl_win32.h"
#include "anlangc/win_compat.h"
#else
#include <dlfcn.h>
#include <errno.h>
#define ANL_EINVAL EINVAL
#endif
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include "anl_backends.h"
#include "anl_crypto_runtime.h"
#include "anl_curve25519.h"
#include "mbedtls/sha1.h"
#include "mbedtls/sha256.h"
#include "mbedtls/md.h"
#include "mbedtls/entropy.h"
#include "mbedtls/pkcs5.h"
#include "mbedtls/gcm.h"
#include "mbedtls/chachapoly.h"

typedef struct anl_crypto_api {
  void *lib;
  void *(*md_ctx_new)(void);
  void (*md_ctx_free)(void *);
  void *(*evp_sha256)(void);
  void *(*evp_sha512)(void);
  void *(*evp_sha384)(void);
  void *(*evp_sha1)(void);
  int (*digest_init_ex)(void *, void *, void *);
  int (*digest_update)(void *, const void *, size_t);
  int (*digest_final_ex)(void *, unsigned char *, unsigned int *);
  unsigned char *(*hmac)(const void *, const void *, int, const unsigned char *, size_t, unsigned char *, unsigned int *);
  void *(*cipher_ctx_new)(void);
  void (*cipher_ctx_free)(void *);
  void *(*evp_aes_256_gcm)(void);
  void *(*evp_aes_128_gcm)(void);
  void *(*evp_aes_192_gcm)(void);
  void *(*evp_chacha20_poly1305)(void);
  int (*enc_init_ex)(void *, void *, void *, const void *, const void *);
  int (*enc_update)(void *, unsigned char *, int *, const unsigned char *, int);
  int (*enc_final_ex)(void *, unsigned char *, int *);
  int (*cipher_ctx_ctrl)(void *, int, int, void *);
  int (*dec_init_ex)(void *, void *, void *, const void *, const void *);
  int (*dec_update)(void *, unsigned char *, int *, const unsigned char *, int);
  int (*dec_final_ex)(void *, unsigned char *, int *);
  int (*rand_bytes)(unsigned char *, int);
  int (*pbkdf2)(const char *, int, const unsigned char *, int, int, const void *, int, unsigned char *);
  void *(*pkey_new_raw_private_key)(int, void *, const unsigned char *, size_t);
  void *(*pkey_new_raw_public_key)(int, void *, const unsigned char *, size_t);
  int (*pkey_get_raw_public_key)(const void *, unsigned char *, size_t *);
  void (*pkey_free)(void *);
  void *(*pkey_ctx_new)(void *, void *);
  void (*pkey_ctx_free)(void *);
  int (*digest_sign_init)(void *, void *, const void *, void *, void *);
  int (*digest_sign)(void *, unsigned char *, size_t *, const unsigned char *, size_t);
  int (*digest_verify_init)(void *, void *, const void *, void *, void *);
  int (*digest_verify)(void *, const unsigned char *, size_t, const unsigned char *, size_t);
  int (*pkey_derive_init)(void *);
  int (*pkey_derive_set_peer)(void *, void *);
  int (*pkey_derive)(void *, unsigned char *, size_t *);
  int loaded;
  int available;
} anl_crypto_api;

static anl_crypto_api g_api;

static int use_mbedtls(void) {
  return anl_backend_is("crypto", 6, "mbedtls", 7) != 0;
}

/* Only the two implemented providers are valid. Unknown names fail closed
   with EINVAL instead of silently loading OpenSSL. */
static int crypto_provider_ok(void) {
  if (anl_backend_is("crypto", 6, "openssl", 7) ||
      anl_backend_is("crypto", 6, "mbedtls", 7)) return 1;
  errno = ANL_EINVAL;
  return 0;
}

static pthread_once_t g_api_once = PTHREAD_ONCE_INIT;

static void crypto_load_impl(void) {
  g_api.loaded = 1;
#ifdef _WIN32
  const char *names[] = {"libcrypto-3-x64.dll", "libcrypto-3.dll",
                         "libcrypto-1_1-x64.dll", "libeay32.dll"};
#else
  const char *names[] = {"libcrypto.so.3", "libcrypto.so", "libcrypto.so.4"};
#endif
  for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i) {
    void *lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL);
    if (!lib) continue;
    g_api.lib = lib;
    g_api.md_ctx_new = (void *(*)(void))dlsym(lib, "EVP_MD_CTX_new");
    g_api.md_ctx_free = (void (*)(void *))dlsym(lib, "EVP_MD_CTX_free");
    g_api.evp_sha256 = (void *(*)(void))dlsym(lib, "EVP_sha256");
    g_api.evp_sha512 = (void *(*)(void))dlsym(lib, "EVP_sha512");
    g_api.evp_sha384 = (void *(*)(void))dlsym(lib, "EVP_sha384");
    g_api.evp_sha1 = (void *(*)(void))dlsym(lib, "EVP_sha1");
    g_api.digest_init_ex = (int (*)(void *, void *, void *))dlsym(lib, "EVP_DigestInit_ex");
    g_api.digest_update = (int (*)(void *, const void *, size_t))dlsym(lib, "EVP_DigestUpdate");
    g_api.digest_final_ex = (int (*)(void *, unsigned char *, unsigned int *))dlsym(lib, "EVP_DigestFinal_ex");
    g_api.hmac = (unsigned char *(*)(const void *, const void *, int, const unsigned char *, size_t, unsigned char *, unsigned int *))dlsym(lib, "HMAC");
    g_api.rand_bytes = (int (*)(unsigned char *, int))dlsym(lib, "RAND_bytes");
    g_api.pbkdf2 = (int (*)(const char *, int, const unsigned char *, int, int, const void *, int, unsigned char *))dlsym(lib, "PKCS5_PBKDF2_HMAC");
    g_api.cipher_ctx_new = (void *(*)(void))dlsym(lib, "EVP_CIPHER_CTX_new");
    g_api.cipher_ctx_free = (void (*)(void *))dlsym(lib, "EVP_CIPHER_CTX_free");
    g_api.evp_aes_256_gcm = (void *(*)(void))dlsym(lib, "EVP_aes_256_gcm");
    g_api.evp_aes_128_gcm = (void *(*)(void))dlsym(lib, "EVP_aes_128_gcm");
    g_api.evp_aes_192_gcm = (void *(*)(void))dlsym(lib, "EVP_aes_192_gcm");
    g_api.evp_chacha20_poly1305 = (void *(*)(void))dlsym(lib, "EVP_chacha20_poly1305");
    g_api.enc_init_ex = (int (*)(void *, void *, void *, const void *, const void *))dlsym(lib, "EVP_EncryptInit_ex");
    g_api.enc_update = (int (*)(void *, unsigned char *, int *, const unsigned char *, int))dlsym(lib, "EVP_EncryptUpdate");
    g_api.enc_final_ex = (int (*)(void *, unsigned char *, int *))dlsym(lib, "EVP_EncryptFinal_ex");
    g_api.cipher_ctx_ctrl = (int (*)(void *, int, int, void *))dlsym(lib, "EVP_CIPHER_CTX_ctrl");
    g_api.dec_init_ex = (int (*)(void *, void *, void *, const void *, const void *))dlsym(lib, "EVP_DecryptInit_ex");
    g_api.dec_update = (int (*)(void *, unsigned char *, int *, const unsigned char *, int))dlsym(lib, "EVP_DecryptUpdate");
    g_api.dec_final_ex = (int (*)(void *, unsigned char *, int *))dlsym(lib, "EVP_DecryptFinal_ex");
    g_api.pkey_new_raw_private_key = (void *(*)(int, void *, const unsigned char *, size_t))dlsym(lib, "EVP_PKEY_new_raw_private_key");
    g_api.pkey_new_raw_public_key = (void *(*)(int, void *, const unsigned char *, size_t))dlsym(lib, "EVP_PKEY_new_raw_public_key");
    g_api.pkey_get_raw_public_key = (int (*)(const void *, unsigned char *, size_t *))dlsym(lib, "EVP_PKEY_get_raw_public_key");
    g_api.pkey_free = (void (*)(void *))dlsym(lib, "EVP_PKEY_free");
    g_api.pkey_ctx_new = (void *(*)(void *, void *))dlsym(lib, "EVP_PKEY_CTX_new");
    g_api.pkey_ctx_free = (void (*)(void *))dlsym(lib, "EVP_PKEY_CTX_free");
    g_api.digest_sign_init = (int (*)(void *, void *, const void *, void *, void *))dlsym(lib, "EVP_DigestSignInit");
    g_api.digest_sign = (int (*)(void *, unsigned char *, size_t *, const unsigned char *, size_t))dlsym(lib, "EVP_DigestSign");
    g_api.digest_verify_init = (int (*)(void *, void *, const void *, void *, void *))dlsym(lib, "EVP_DigestVerifyInit");
    g_api.digest_verify = (int (*)(void *, const unsigned char *, size_t, const unsigned char *, size_t))dlsym(lib, "EVP_DigestVerify");
    g_api.pkey_derive_init = (int (*)(void *))dlsym(lib, "EVP_PKEY_derive_init");
    g_api.pkey_derive_set_peer = (int (*)(void *, void *))dlsym(lib, "EVP_PKEY_derive_set_peer");
    g_api.pkey_derive = (int (*)(void *, unsigned char *, size_t *))dlsym(lib, "EVP_PKEY_derive");
    if (g_api.md_ctx_new && g_api.md_ctx_free && g_api.evp_sha256 && g_api.evp_sha512 && g_api.evp_sha384 &&
        g_api.digest_init_ex && g_api.digest_update && g_api.digest_final_ex &&
        g_api.hmac && g_api.rand_bytes && g_api.pbkdf2 &&
        g_api.cipher_ctx_new && g_api.cipher_ctx_free && g_api.evp_aes_256_gcm &&
        g_api.enc_init_ex && g_api.enc_update && g_api.enc_final_ex && g_api.cipher_ctx_ctrl &&
        g_api.dec_init_ex && g_api.dec_update && g_api.dec_final_ex) {
      g_api.available = 1;
      return;
    }
    dlclose(lib);
    g_api.lib = NULL;
  }
  g_api.available = 0;
}

static int crypto_load(void) {
  if (!crypto_provider_ok()) return 0;
  (void)pthread_once(&g_api_once, crypto_load_impl);
  return g_api.available;
}

static void to_hex(const unsigned char *in, size_t n, char *out) {
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    out[i * 2] = hex[(in[i] >> 4) & 15u];
    out[i * 2 + 1] = hex[in[i] & 15u];
  }
  out[n * 2] = '\0';
}

int64_t anl_crypto_sha1_hex(const unsigned char *in, int64_t len, char *out41) {
  if (!in || len < 0 || !out41) return 0;
  if (use_mbedtls()) {
    unsigned char digest[20];
    if (mbedtls_sha1_ret(in, (size_t)len, digest) != 0) return 0;
    to_hex(digest, 20, out41);
    return 1;
  }
  if (!crypto_load()) return 0;
  void *md = g_api.evp_sha1 ? g_api.evp_sha1() : NULL;
  if (!md) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) return 0;
  unsigned char digest[20];
  unsigned int dlen = 0;
  int ok = 0;
  if (g_api.digest_init_ex(ctx, md, NULL) == 1 &&
      g_api.digest_update(ctx, in, (size_t)len) == 1 &&
      g_api.digest_final_ex(ctx, digest, &dlen) == 1 && dlen == 20) {
    to_hex(digest, 20, out41);
    ok = 1;
  }
  g_api.md_ctx_free(ctx);
  return ok;
}

int64_t anl_crypto_hmac_sha1_hex(const unsigned char *key, int64_t keylen,
                              const unsigned char *msg, int64_t msglen, char *out41) {
  if (!key || !msg || keylen < 0 || msglen < 0 || !out41) return 0;
  if (use_mbedtls()) {
    const mbedtls_md_info_t *info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA1);
    if (!info) return 0;
    unsigned char digest[20];
    if (mbedtls_md_hmac(info, key, (size_t)keylen, msg, (size_t)msglen, digest) != 0) return 0;
    to_hex(digest, 20, out41);
    return 1;
  }
  if (keylen > INT_MAX || !crypto_load()) return 0;
  void *md = g_api.evp_sha1 ? g_api.evp_sha1() : NULL;
  if (!md) return 0;
  unsigned char digest[20];
  unsigned int dlen = 0;
  unsigned char *hm = g_api.hmac(md, key, (int)keylen, msg, (size_t)msglen, digest, &dlen);
  if (!hm || dlen != 20) return 0;
  to_hex(digest, 20, out41);
  return 1;
}

int64_t anl_crypto_sha256_hex(const unsigned char *in, int64_t len, char *out65) {
  if (!in || len < 0 || !out65) return 0;
  if (use_mbedtls()) {
    unsigned char digest[32];
    if (mbedtls_sha256_ret(in, (size_t)len, digest, 0) != 0) return 0;
    to_hex(digest, 32, out65);
    return 1;
  }
  if (!crypto_load()) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) return 0;
  unsigned char digest[32];
  unsigned int dlen = 0;
  int ok = 0;
  void *md = g_api.evp_sha256();
  if (md && g_api.digest_init_ex(ctx, md, NULL) == 1 &&
      g_api.digest_update(ctx, in, (size_t)len) == 1 &&
      g_api.digest_final_ex(ctx, digest, &dlen) == 1 && dlen == 32) {
    to_hex(digest, 32, out65);
    ok = 1;
  }
  g_api.md_ctx_free(ctx);
  return ok;
}

int64_t anl_crypto_hmac_sha256_hex(const unsigned char *key, int64_t keylen,
                               const unsigned char *msg, int64_t msglen, char *out65) {
  if (!key || !msg || keylen < 0 || msglen < 0 || !out65) return 0;
  if (use_mbedtls()) {
    const mbedtls_md_info_t *info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    if (!info) return 0;
    unsigned char digest[32];
    if (mbedtls_md_hmac(info, key, (size_t)keylen, msg, (size_t)msglen, digest) != 0) return 0;
    to_hex(digest, 32, out65);
    return 1;
  }
  if (keylen > INT_MAX || !crypto_load()) return 0;
  void *md = g_api.evp_sha256();
  if (!md) return 0;
  unsigned char digest[32];
  unsigned int dlen = 0;
  unsigned char *hm = g_api.hmac(md, key, (int)keylen, msg, (size_t)msglen, digest, &dlen);
  if (!hm || dlen != 32) return 0;
  to_hex(digest, 32, out65);
  return 1;
}

int64_t anl_crypto_random(unsigned char *out, int64_t len) {
  if (!out || len < 0 || len > 16L * 1024L * 1024L) return 0;
  if (use_mbedtls()) {
    mbedtls_entropy_context ent;
    mbedtls_entropy_init(&ent);
    int64_t done = 0;
    while (done < len) {
      size_t chunk = (size_t)(len - done);
      if (chunk > 64u) chunk = 64u;
      if (mbedtls_entropy_func(&ent, out + done, chunk) != 0) {
        mbedtls_entropy_free(&ent);
        return 0;
      }
      done += (int64_t)chunk;
    }
    mbedtls_entropy_free(&ent);
    return 1;
  }
  if (!crypto_load()) return 0;
  int64_t done = 0;
  while (done < len) {
    int64_t chunk = len - done;
    if (chunk > INT_MAX) chunk = INT_MAX;
    if (g_api.rand_bytes(out + done, (int)chunk) != 1) return 0;
    done += chunk;
  }
  return 1;
}

int64_t anl_crypto_sha512_hex(const unsigned char *in, int64_t len, char *out129) {
  if (!in || len < 0 || !out129) return 0;
  if (use_mbedtls()) {
    unsigned char digest[64];
    if (mbedtls_sha512_ret(in, (size_t)len, digest, 0) != 0) return 0;
    to_hex(digest, 64, out129);
    return 1;
  }
  if (!crypto_load()) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) return 0;
  unsigned char digest[64];
  unsigned int dlen = 0;
  int ok = 0;
  void *md = g_api.evp_sha512();
  if (md && g_api.digest_init_ex(ctx, md, NULL) == 1 &&
      g_api.digest_update(ctx, in, (size_t)len) == 1 &&
      g_api.digest_final_ex(ctx, digest, &dlen) == 1 && dlen == 64) {
    to_hex(digest, 64, out129);
    ok = 1;
  }
  g_api.md_ctx_free(ctx);
  return ok;
}

int64_t anl_crypto_sha384_hex(const unsigned char *in, int64_t len, char *out97) {
  if (!in || len < 0 || !out97) return 0;
  if (use_mbedtls()) {
    unsigned char digest[64];
    if (mbedtls_sha512_ret(in, (size_t)len, digest, 1) != 0) return 0;
    to_hex(digest, 48, out97);
    return 1;
  }
  if (!crypto_load()) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) return 0;
  unsigned char digest[64];
  unsigned int dlen = 0;
  int ok = 0;
  void *md = g_api.evp_sha384();
  if (md && g_api.digest_init_ex(ctx, md, NULL) == 1 &&
      g_api.digest_update(ctx, in, (size_t)len) == 1 &&
      g_api.digest_final_ex(ctx, digest, &dlen) == 1 && dlen == 48) {
    to_hex(digest, 48, out97);
    ok = 1;
  }
  g_api.md_ctx_free(ctx);
  return ok;
}

int64_t anl_crypto_hmac_sha512_hex(const unsigned char *key, int64_t keylen,
                               const unsigned char *msg, int64_t msglen, char *out129) {
  if (!key || !msg || keylen < 0 || msglen < 0 || !out129) return 0;
  if (use_mbedtls()) {
    const mbedtls_md_info_t *info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA512);
    if (!info) return 0;
    unsigned char digest[64];
    if (mbedtls_md_hmac(info, key, (size_t)keylen, msg, (size_t)msglen, digest) != 0) return 0;
    to_hex(digest, 64, out129);
    return 1;
  }
  if (keylen > INT_MAX || !crypto_load()) return 0;
  void *md = g_api.evp_sha512();
  if (!md) return 0;
  unsigned char digest[64];
  unsigned int dlen = 0;
  unsigned char *hm = g_api.hmac(md, key, (int)keylen, msg, (size_t)msglen, digest, &dlen);
  if (!hm || dlen != 64) return 0;
  to_hex(digest, 64, out129);
  return 1;
}

#define ANL_CRYPTO_MAX_DATA (16L * 1024L * 1024L)
#define ANL_CRYPTO_MAX_KDF_IN (1024L * 1024L)
#define ANL_EVP_CTRL_GCM_SET_IVLEN 0x9
#define ANL_EVP_CTRL_GCM_GET_TAG 0x10
#define ANL_EVP_CTRL_GCM_SET_TAG 0x11

static void *aes_gcm_evp_for_keylen(int64_t keylen) {
  if (keylen == 16) return g_api.evp_aes_128_gcm ? g_api.evp_aes_128_gcm() : NULL;
  if (keylen == 24) return g_api.evp_aes_192_gcm ? g_api.evp_aes_192_gcm() : NULL;
  if (keylen == 32) return g_api.evp_aes_256_gcm ? g_api.evp_aes_256_gcm() : NULL;
  return NULL;
}

unsigned char *anl_crypto_aes_gcm_encrypt(const unsigned char *key, int64_t keylen,
                                          const unsigned char *nonce, int64_t noncelen,
                                          const unsigned char *pt, int64_t ptlen,
                                          const unsigned char *aad, int64_t aadlen,
                                          int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || (keylen != 16 && keylen != 24 && keylen != 32) ||
      noncelen != 12 || !outlen || (ptlen > 0 && !pt) ||
      ptlen < 0 || ptlen > ANL_CRYPTO_MAX_DATA ||
      aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA ||
      (aadlen > 0 && !aad)) return NULL;
  unsigned char *out = (unsigned char *)malloc((size_t)ptlen + 16u);
  if (!out) return NULL;
  if (use_mbedtls()) {
    mbedtls_gcm_context ctx;
    mbedtls_gcm_init(&ctx);
    int rc = mbedtls_gcm_setkey(&ctx, MBEDTLS_CIPHER_ID_AES, key,
                                (unsigned int)(keylen * 8));
    if (rc == 0) {
      const unsigned char *in = ptlen > 0 ? pt : (const unsigned char *)"";
      const unsigned char *ad = aadlen > 0 ? aad : (const unsigned char *)"";
      rc = mbedtls_gcm_crypt_and_tag(&ctx, MBEDTLS_GCM_ENCRYPT, (size_t)ptlen,
                                     nonce, 12, ad, (size_t)aadlen, in, out,
                                     16, out + ptlen);
    }
    mbedtls_gcm_free(&ctx);
    if (rc != 0) {
      memset(out, 0, (size_t)ptlen + 16u);
      free(out);
      return NULL;
    }
    *outlen = ptlen + 16;
    return out;
  }
  if (!crypto_load()) { free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  void *cipher = aes_gcm_evp_for_keylen(keylen);
  if (cipher &&
      g_api.enc_init_ex(ctx, cipher, NULL, NULL, NULL) == 1 &&
      g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_SET_IVLEN, 12, NULL) == 1 &&
      g_api.enc_init_ex(ctx, NULL, NULL, key, nonce) == 1 &&
      (aadlen == 0 || g_api.enc_update(ctx, NULL, &l, aad, (int)aadlen) == 1) &&
      (ptlen == 0 || g_api.enc_update(ctx, out, &l, pt, (int)ptlen) == 1)) {
    if (ptlen > 0) total = l;
    if (g_api.enc_final_ex(ctx, out + total, &l) == 1) {
      total += l;
      if (g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_GET_TAG, 16, out + ptlen) == 1 &&
          total == (int)ptlen) {
        *outlen = ptlen + 16;
        ok = 1;
      }
    }
  }
  g_api.cipher_ctx_free(ctx);
  if (!ok) { memset(out, 0, (size_t)ptlen + 16u); free(out); return NULL; }
  return out;
}

unsigned char *anl_crypto_aes_gcm_decrypt(const unsigned char *key, int64_t keylen,
                                          const unsigned char *nonce, int64_t noncelen,
                                          const unsigned char *ct, int64_t ctlen,
                                          const unsigned char *aad, int64_t aadlen,
                                          int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || (keylen != 16 && keylen != 24 && keylen != 32) ||
      noncelen != 12 || !ct || !outlen ||
      ctlen < 16 || ctlen - 16 > ANL_CRYPTO_MAX_DATA ||
      aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA ||
      (aadlen > 0 && !aad)) return NULL;
  int64_t plen = ctlen - 16;
  unsigned char *out = (unsigned char *)malloc(plen > 0 ? (size_t)plen : 1u);
  if (!out) return NULL;
  unsigned char tag[16];
  memcpy(tag, ct + plen, 16);
  if (use_mbedtls()) {
    mbedtls_gcm_context ctx;
    mbedtls_gcm_init(&ctx);
    int rc = mbedtls_gcm_setkey(&ctx, MBEDTLS_CIPHER_ID_AES, key,
                                (unsigned int)(keylen * 8));
    if (rc == 0) {
      const unsigned char *ad = aadlen > 0 ? aad : (const unsigned char *)"";
      rc = mbedtls_gcm_auth_decrypt(&ctx, (size_t)plen, nonce, 12,
                                    ad, (size_t)aadlen, tag, 16, ct, out);
    }
    mbedtls_gcm_free(&ctx);
    if (rc != 0) {
      memset(out, 0, plen > 0 ? (size_t)plen : 1u);
      free(out);
      return NULL;
    }
    *outlen = plen;
    return out;
  }
  if (!crypto_load()) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  void *cipher = aes_gcm_evp_for_keylen(keylen);
  if (cipher &&
      g_api.dec_init_ex(ctx, cipher, NULL, NULL, NULL) == 1 &&
      g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_SET_IVLEN, 12, NULL) == 1 &&
      g_api.dec_init_ex(ctx, NULL, NULL, key, nonce) == 1 &&
      (aadlen == 0 || g_api.dec_update(ctx, NULL, &l, aad, (int)aadlen) == 1) &&
      (plen == 0 || g_api.dec_update(ctx, out, &l, ct, (int)plen) == 1)) {
    if (plen > 0) total = l;
    if (g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_SET_TAG, 16, tag) == 1 &&
        g_api.dec_final_ex(ctx, out + total, &l) == 1 && total == (int)plen) {
      *outlen = plen;
      ok = 1;
    }
  }
  g_api.cipher_ctx_free(ctx);
  if (!ok) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  return out;
}

unsigned char *anl_crypto_aes256_gcm_encrypt(const unsigned char *key, int64_t keylen,
                                            const unsigned char *nonce, int64_t noncelen,
                                            const unsigned char *pt, int64_t ptlen,
                                            const unsigned char *aad, int64_t aadlen,
                                            int64_t *outlen) {
  if (keylen != 32) { if (outlen) *outlen = -1; return NULL; }
  return anl_crypto_aes_gcm_encrypt(key, keylen, nonce, noncelen, pt, ptlen,
                                    aad, aadlen, outlen);
}

unsigned char *anl_crypto_aes256_gcm_decrypt(const unsigned char *key, int64_t keylen,
                                            const unsigned char *nonce, int64_t noncelen,
                                            const unsigned char *ct, int64_t ctlen,
                                            const unsigned char *aad, int64_t aadlen,
                                            int64_t *outlen) {
  if (keylen != 32) { if (outlen) *outlen = -1; return NULL; }
  return anl_crypto_aes_gcm_decrypt(key, keylen, nonce, noncelen, ct, ctlen,
                                    aad, aadlen, outlen);
}

unsigned char *anl_crypto_chacha20_poly1305_encrypt(const unsigned char *key, int64_t keylen,
                                                   const unsigned char *nonce, int64_t noncelen,
                                                   const unsigned char *pt, int64_t ptlen,
                                                   const unsigned char *aad, int64_t aadlen,
                                                   int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || keylen != 32 || noncelen != 12 || !outlen ||
      (ptlen > 0 && !pt) || ptlen < 0 || ptlen > ANL_CRYPTO_MAX_DATA ||
      aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA ||
      (aadlen > 0 && !aad)) return NULL;
  unsigned char *out = (unsigned char *)malloc((size_t)ptlen + 16u);
  if (!out) return NULL;
  if (use_mbedtls()) {
    mbedtls_chachapoly_context ctx;
    mbedtls_chachapoly_init(&ctx);
    int rc = mbedtls_chachapoly_setkey(&ctx, key);
    if (rc == 0) {
      const unsigned char *in = ptlen > 0 ? pt : (const unsigned char *)"";
      const unsigned char *ad = aadlen > 0 ? aad : (const unsigned char *)"";
      rc = mbedtls_chachapoly_encrypt_and_tag(&ctx, (size_t)ptlen, nonce,
                                              ad, (size_t)aadlen, in, out,
                                              out + ptlen);
    }
    mbedtls_chachapoly_free(&ctx);
    if (rc != 0) {
      memset(out, 0, (size_t)ptlen + 16u);
      free(out);
      return NULL;
    }
    *outlen = ptlen + 16;
    return out;
  }
  if (!crypto_load()) { free(out); return NULL; }
  void *cipher = g_api.evp_chacha20_poly1305 ? g_api.evp_chacha20_poly1305() : NULL;
  if (!cipher) { free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  if (g_api.enc_init_ex(ctx, cipher, NULL, NULL, NULL) == 1 &&
      g_api.enc_init_ex(ctx, NULL, NULL, key, nonce) == 1 &&
      (aadlen == 0 || g_api.enc_update(ctx, NULL, &l, aad, (int)aadlen) == 1) &&
      (ptlen == 0 || g_api.enc_update(ctx, out, &l, pt, (int)ptlen) == 1)) {
    if (ptlen > 0) total = l;
    if (g_api.enc_final_ex(ctx, out + total, &l) == 1) {
      total += l;
      if (g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_GET_TAG, 16, out + ptlen) == 1 &&
          total == (int)ptlen) {
        *outlen = ptlen + 16;
        ok = 1;
      }
    }
  }
  g_api.cipher_ctx_free(ctx);
  if (!ok) { memset(out, 0, (size_t)ptlen + 16u); free(out); return NULL; }
  return out;
}

unsigned char *anl_crypto_chacha20_poly1305_decrypt(const unsigned char *key, int64_t keylen,
                                                   const unsigned char *nonce, int64_t noncelen,
                                                   const unsigned char *ct, int64_t ctlen,
                                                   const unsigned char *aad, int64_t aadlen,
                                                   int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || keylen != 32 || noncelen != 12 || !ct || !outlen ||
      ctlen < 16 || ctlen - 16 > ANL_CRYPTO_MAX_DATA ||
      aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA ||
      (aadlen > 0 && !aad)) return NULL;
  int64_t plen = ctlen - 16;
  unsigned char *out = (unsigned char *)malloc(plen > 0 ? (size_t)plen : 1u);
  if (!out) return NULL;
  unsigned char tag[16];
  memcpy(tag, ct + plen, 16);
  if (use_mbedtls()) {
    mbedtls_chachapoly_context ctx;
    mbedtls_chachapoly_init(&ctx);
    int rc = mbedtls_chachapoly_setkey(&ctx, key);
    if (rc == 0) {
      const unsigned char *ad = aadlen > 0 ? aad : (const unsigned char *)"";
      const unsigned char *in = plen > 0 ? ct : (const unsigned char *)"";
      rc = mbedtls_chachapoly_auth_decrypt(&ctx, (size_t)plen, nonce,
                                           ad, (size_t)aadlen, tag, in, out);
    }
    mbedtls_chachapoly_free(&ctx);
    if (rc != 0) {
      memset(out, 0, plen > 0 ? (size_t)plen : 1u);
      free(out);
      return NULL;
    }
    *outlen = plen;
    return out;
  }
  if (!crypto_load()) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  void *cipher = g_api.evp_chacha20_poly1305 ? g_api.evp_chacha20_poly1305() : NULL;
  if (!cipher) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  if (g_api.dec_init_ex(ctx, cipher, NULL, NULL, NULL) == 1 &&
      g_api.dec_init_ex(ctx, NULL, NULL, key, nonce) == 1 &&
      (aadlen == 0 || g_api.dec_update(ctx, NULL, &l, aad, (int)aadlen) == 1) &&
      (plen == 0 || g_api.dec_update(ctx, out, &l, ct, (int)plen) == 1)) {
    if (plen > 0) total = l;
    if (g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_SET_TAG, 16, tag) == 1 &&
        g_api.dec_final_ex(ctx, out + total, &l) == 1 && total == (int)plen) {
      *outlen = plen;
      ok = 1;
    }
  }
  g_api.cipher_ctx_free(ctx);
  if (!ok) { memset(out, 0, plen > 0 ? (size_t)plen : 1u); free(out); return NULL; }
  return out;
}

void anl_crypto_free(void *p) { free(p); }

int64_t anl_crypto_pbkdf2_sha256_hex(const unsigned char *password, int64_t plen,
                                 const unsigned char *salt, int64_t slen,
                                 int64_t iterations, int64_t out_len, char *out129) {
  if (!password || !salt || !out129 || plen < 0 || slen < 0 ||
      plen > 1048576L || slen > 1048576L || iterations < 1 || iterations > 10000000L ||
      out_len < 1 || out_len > 64) return 0;
  unsigned char raw[64];
  if (use_mbedtls()) {
    mbedtls_md_context_t ctx;
    mbedtls_md_init(&ctx);
    const mbedtls_md_info_t *info = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    int rc = info ? mbedtls_md_setup(&ctx, info, 1) : -1;
    if (rc == 0)
      rc = mbedtls_pkcs5_pbkdf2_hmac(&ctx, password, (size_t)plen, salt, (size_t)slen,
                                     (unsigned int)iterations, (uint32_t)out_len, raw);
    mbedtls_md_free(&ctx);
    if (rc != 0) return 0;
    to_hex(raw, (size_t)out_len, out129);
    return 1;
  }
  if (plen > INT_MAX || slen > INT_MAX || iterations > INT_MAX || !crypto_load()) return 0;
  void *md = g_api.evp_sha256();
  if (!md) return 0;
  if (g_api.pbkdf2((const char *)password, (int)plen, salt, (int)slen, (int)iterations,
                   md, (int)out_len, raw) != 1) return 0;
  to_hex(raw, (size_t)out_len, out129);
  return 1;
}

static int hmac_raw_digest(int is_sha512, const unsigned char *key, size_t keylen,
                           const unsigned char *msg, size_t msglen,
                           unsigned char *out, size_t outlen) {
  if (use_mbedtls()) {
    const mbedtls_md_info_t *info = mbedtls_md_info_from_type(
        is_sha512 ? MBEDTLS_MD_SHA512 : MBEDTLS_MD_SHA256);
    if (!info || !out || outlen != (size_t)mbedtls_md_get_size(info)) return 0;
    return mbedtls_md_hmac(info, key, keylen, msg, msglen, out) == 0;
  }
  if (keylen > (size_t)INT_MAX || !crypto_load()) return 0;
  void *md = is_sha512
      ? (g_api.evp_sha512 ? g_api.evp_sha512() : NULL)
      : (g_api.evp_sha256 ? g_api.evp_sha256() : NULL);
  if (!md) return 0;
  unsigned int dlen = 0;
  unsigned char *hm = g_api.hmac(md, key, (int)keylen, msg, msglen, out, &dlen);
  return hm != NULL && (size_t)dlen == outlen;
}

static unsigned char *hkdf_impl(int is_sha512,
                                const unsigned char *ikm, int64_t ikmlen,
                                const unsigned char *salt, int64_t saltlen,
                                const unsigned char *info, int64_t infolen,
                                int64_t outlen) {
  size_t hlen = is_sha512 ? 64u : 32u;
  int64_t maxout = 255L * (int64_t)hlen;
  if (ikmlen < 0 || ikmlen > ANL_CRYPTO_MAX_KDF_IN ||
      saltlen < 0 || saltlen > ANL_CRYPTO_MAX_KDF_IN ||
      infolen < 0 || infolen > ANL_CRYPTO_MAX_KDF_IN ||
      outlen < 1 || outlen > maxout ||
      (ikmlen > 0 && !ikm) || (saltlen > 0 && !salt) || (infolen > 0 && !info))
    return NULL;
  if (!use_mbedtls() && !crypto_load()) return NULL;
  unsigned char zeros[64];
  memset(zeros, 0, sizeof(zeros));
  const unsigned char *ikmp = ikmlen > 0 ? ikm : (const unsigned char *)"";
  const unsigned char *saltp = saltlen > 0 ? salt : zeros;
  size_t salt_len = saltlen > 0 ? (size_t)saltlen : hlen;
  const unsigned char *infop = infolen > 0 ? info : (const unsigned char *)"";
  unsigned char prk[64];
  if (!hmac_raw_digest(is_sha512, saltp, salt_len, ikmp, (size_t)ikmlen, prk, hlen))
    return NULL;
  unsigned char *out = (unsigned char *)malloc((size_t)outlen);
  size_t msgcap = hlen + (size_t)infolen + 1u;
  unsigned char *msg = (unsigned char *)malloc(msgcap);
  if (!out || !msg) {
    memset(prk, 0, sizeof(prk));
    free(out);
    free(msg);
    return NULL;
  }
  unsigned char t[64];
  size_t tlen = 0;
  size_t done = 0;
  unsigned int ctr = 1;
  int ok = 1;
  memset(t, 0, sizeof(t));
  while (done < (size_t)outlen) {
    size_t mlen = 0;
    if (tlen > 0) {
      memcpy(msg, t, tlen);
      mlen += tlen;
    }
    if (infolen > 0) {
      memcpy(msg + mlen, infop, (size_t)infolen);
      mlen += (size_t)infolen;
    }
    msg[mlen++] = (unsigned char)ctr;
    if (!hmac_raw_digest(is_sha512, prk, hlen, msg, mlen, t, hlen)) {
      ok = 0;
      break;
    }
    tlen = hlen;
    size_t take = (size_t)outlen - done;
    if (take > hlen) take = hlen;
    memcpy(out + done, t, take);
    done += take;
    ctr++;
  }
  memset(prk, 0, sizeof(prk));
  memset(t, 0, sizeof(t));
  memset(msg, 0, msgcap);
  free(msg);
  if (!ok) {
    memset(out, 0, (size_t)outlen);
    free(out);
    return NULL;
  }
  return out;
}

unsigned char *anl_crypto_hkdf_sha256(const unsigned char *ikm, int64_t ikmlen,
                                      const unsigned char *salt, int64_t saltlen,
                                      const unsigned char *info, int64_t infolen,
                                      int64_t outlen) {
  return hkdf_impl(0, ikm, ikmlen, salt, saltlen, info, infolen, outlen);
}

unsigned char *anl_crypto_hkdf_sha512(const unsigned char *ikm, int64_t ikmlen,
                                      const unsigned char *salt, int64_t saltlen,
                                      const unsigned char *info, int64_t infolen,
                                      int64_t outlen) {
  return hkdf_impl(1, ikm, ikmlen, salt, saltlen, info, infolen, outlen);
}

int64_t anl_crypto_ct_equal(const unsigned char *a, int64_t alen,
                         const unsigned char *b, int64_t blen) {
  if (alen < 0 || blen < 0 || alen != blen) return 0;
  if (alen == 0) return 1;
  if (!a || !b) return 0;
  const volatile unsigned char *va = a;
  const volatile unsigned char *vb = b;
  volatile unsigned char diff = 0;
  for (int64_t i = 0; i < alen; ++i) {
    diff = (unsigned char)(diff | (va[i] ^ vb[i]));
  }
  return diff == 0;
}

void anl_crypto_zeroize(void *p, int64_t len) {
  if (!p || len <= 0) return;
  volatile unsigned char *v = (volatile unsigned char *)p;
  while (len > 0) {
    *v++ = 0;
    --len;
  }
}


/* ------------------------------------------------------------------ */
/* Ed25519 / X25519 key handles.                                       */
/* ------------------------------------------------------------------ */

#define ANL_CRYPTO_KEY_MAGIC 0x414E4C4B /* "ANLK" */
#define ANL_KEY_ED25519 1
#define ANL_KEY_X25519 2
#define ANL_EVP_PKEY_X25519 1034
#define ANL_EVP_PKEY_ED25519 1087

typedef struct anl_crypto_key {
  int type;
  int magic;
  unsigned char secret[32];
  unsigned char pub[32];
  struct anl_crypto_key *next_live;
} anl_crypto_key;

static _Thread_local anl_crypto_key *g_key_live = NULL;

static anl_crypto_key *key_find(int64_t handle) {
  if (handle <= 0) return NULL;
  for (anl_crypto_key *p = g_key_live; p != NULL; p = p->next_live) {
    if ((int64_t)(intptr_t)p == handle && p->magic == ANL_CRYPTO_KEY_MAGIC)
      return p;
  }
  return NULL;
}

static anl_crypto_key *key_register(int type, const unsigned char secret[32],
                                    const unsigned char pub[32]) {
  anl_crypto_key *k = (anl_crypto_key *)calloc(1, sizeof(*k));
  if (!k) return NULL;
  k->type = type;
  k->magic = ANL_CRYPTO_KEY_MAGIC;
  memcpy(k->secret, secret, 32);
  memcpy(k->pub, pub, 32);
  k->next_live = g_key_live;
  g_key_live = k;
  return k;
}

static void key_release(int64_t handle, int type) {
  anl_crypto_key *k = key_find(handle);
  if (!k || k->type != type) return;
  anl_crypto_key **pp = &g_key_live;
  while (*pp != NULL && *pp != k) pp = &(*pp)->next_live;
  if (*pp == k) *pp = k->next_live;
  k->next_live = NULL;
  k->magic = 0;
  memset(k->secret, 0, sizeof(k->secret));
  memset(k->pub, 0, sizeof(k->pub));
  free(k);
}

static int crypto_pkey_available(void) {
  if (use_mbedtls()) return 1;
  if (!crypto_load()) return 0;
  return g_api.pkey_new_raw_private_key != NULL &&
         g_api.pkey_new_raw_public_key != NULL &&
         g_api.pkey_get_raw_public_key != NULL &&
         g_api.pkey_free != NULL &&
         g_api.pkey_ctx_new != NULL &&
         g_api.pkey_ctx_free != NULL &&
         g_api.md_ctx_new != NULL && g_api.md_ctx_free != NULL &&
         g_api.digest_sign_init != NULL && g_api.digest_sign != NULL &&
         g_api.digest_verify_init != NULL && g_api.digest_verify != NULL &&
         g_api.pkey_derive_init != NULL && g_api.pkey_derive_set_peer != NULL &&
         g_api.pkey_derive != NULL;
}

static int openssl_public_from_raw(int pkey_type, const unsigned char secret[32],
                                   unsigned char pub[32]) {
  if (!crypto_pkey_available()) return 0;
  void *pkey = g_api.pkey_new_raw_private_key(pkey_type, NULL, secret, 32);
  if (!pkey) return 0;
  size_t len = 32;
  int ok = g_api.pkey_get_raw_public_key(pkey, pub, &len) == 1 && len == 32;
  g_api.pkey_free(pkey);
  return ok;
}

static int bytes_all_zero(const unsigned char *p, size_t n) {
  unsigned char acc = 0;
  for (size_t i = 0; i < n; ++i) acc |= p[i];
  return acc == 0;
}

int64_t anl_crypto_ed25519_keygen(void) {
  unsigned char seed[32];
  if (!anl_crypto_random(seed, 32)) return 0;
  int64_t h = anl_crypto_ed25519_key_from_seed(seed, 32);
  anl_crypto_zeroize(seed, 32);
  return h;
}

int64_t anl_crypto_ed25519_key_from_seed(const unsigned char *seed, int64_t seedlen) {
  if (!seed || seedlen != 32) return 0;
  if (!crypto_pkey_available()) return 0;
  unsigned char pub[32];
  int ok = use_mbedtls() ? anl_curve25519_ed25519_public(seed, pub)
                         : openssl_public_from_raw(ANL_EVP_PKEY_ED25519, seed, pub);
  if (!ok) return 0;
  anl_crypto_key *k = key_register(ANL_KEY_ED25519, seed, pub);
  return k ? (int64_t)(intptr_t)k : 0;
}

int64_t anl_crypto_ed25519_public_key(int64_t handle, unsigned char out[32]) {
  if (!out) return 0;
  anl_crypto_key *k = key_find(handle);
  if (!k || k->type != ANL_KEY_ED25519) return 0;
  memcpy(out, k->pub, 32);
  return 1;
}

int64_t anl_crypto_ed25519_sign(int64_t handle, const unsigned char *msg, int64_t msglen,
                                unsigned char out[64]) {
  if (!out || msglen < 0 || (msglen > 0 && !msg)) return 0;
  anl_crypto_key *k = key_find(handle);
  if (!k || k->type != ANL_KEY_ED25519) return 0;
  if (use_mbedtls()) {
    return anl_curve25519_ed25519_sign(k->secret, k->pub, msg, msglen, out);
  }
  if (!crypto_pkey_available()) return 0;
  void *pkey = g_api.pkey_new_raw_private_key(ANL_EVP_PKEY_ED25519, NULL, k->secret, 32);
  if (!pkey) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) { g_api.pkey_free(pkey); return 0; }
  int ok = 0;
  const unsigned char *m = msglen > 0 ? msg : (const unsigned char *)"";
  size_t siglen = 64;
  if (g_api.digest_sign_init(ctx, NULL, NULL, NULL, pkey) == 1 &&
      g_api.digest_sign(ctx, out, &siglen, m, (size_t)msglen) == 1 &&
      siglen == 64) {
    ok = 1;
  }
  g_api.md_ctx_free(ctx);
  g_api.pkey_free(pkey);
  if (!ok) memset(out, 0, 64);
  return ok;
}

int64_t anl_crypto_ed25519_verify(const unsigned char *pk, int64_t pklen,
                                  const unsigned char *msg, int64_t msglen,
                                  const unsigned char *sig, int64_t siglen) {
  if (!pk || !sig || pklen != 32 || siglen != 64 || msglen < 0 ||
      (msglen > 0 && !msg)) return 0;
  if (use_mbedtls()) {
    return anl_curve25519_ed25519_verify(pk, msg, msglen, sig);
  }
  if (!crypto_pkey_available()) return 0;
  void *pkey = g_api.pkey_new_raw_public_key(ANL_EVP_PKEY_ED25519, NULL, pk, 32);
  if (!pkey) return 0;
  void *ctx = g_api.md_ctx_new();
  if (!ctx) { g_api.pkey_free(pkey); return 0; }
  const unsigned char *m = msglen > 0 ? msg : (const unsigned char *)"";
  int ok = g_api.digest_verify_init(ctx, NULL, NULL, NULL, pkey) == 1 &&
           g_api.digest_verify(ctx, sig, 64, m, (size_t)msglen) == 1;
  g_api.md_ctx_free(ctx);
  g_api.pkey_free(pkey);
  return ok ? 1 : 0;
}

void anl_crypto_ed25519_free(int64_t handle) { key_release(handle, ANL_KEY_ED25519); }

int64_t anl_crypto_x25519_keygen(void) {
  unsigned char secret[32];
  if (!anl_crypto_random(secret, 32)) return 0;
  int64_t h = anl_crypto_x25519_key_from_secret(secret, 32);
  anl_crypto_zeroize(secret, 32);
  return h;
}

int64_t anl_crypto_x25519_key_from_secret(const unsigned char *secret, int64_t secretlen) {
  if (!secret || secretlen != 32) return 0;
  if (!crypto_pkey_available()) return 0;
  unsigned char pub[32];
  int ok = use_mbedtls() ? anl_curve25519_x25519_public(secret, pub)
                         : openssl_public_from_raw(ANL_EVP_PKEY_X25519, secret, pub);
  if (!ok) return 0;
  anl_crypto_key *k = key_register(ANL_KEY_X25519, secret, pub);
  return k ? (int64_t)(intptr_t)k : 0;
}

int64_t anl_crypto_x25519_public_key(int64_t handle, unsigned char out[32]) {
  if (!out) return 0;
  anl_crypto_key *k = key_find(handle);
  if (!k || k->type != ANL_KEY_X25519) return 0;
  memcpy(out, k->pub, 32);
  return 1;
}

int64_t anl_crypto_x25519_shared_secret(int64_t handle, const unsigned char *peer,
                                        int64_t peerlen, unsigned char out[32]) {
  if (!out || !peer || peerlen != 32) return 0;
  anl_crypto_key *k = key_find(handle);
  if (!k || k->type != ANL_KEY_X25519) return 0;
  memset(out, 0, 32);
  int ok = 0;
  if (use_mbedtls()) {
    ok = anl_curve25519_x25519(k->secret, peer, out);
  } else {
    if (!crypto_pkey_available()) return 0;
    void *priv = g_api.pkey_new_raw_private_key(ANL_EVP_PKEY_X25519, NULL, k->secret, 32);
    void *pub = priv ? g_api.pkey_new_raw_public_key(ANL_EVP_PKEY_X25519, NULL, peer, 32) : NULL;
    void *ctx = priv ? g_api.pkey_ctx_new(priv, NULL) : NULL;
    if (ctx && pub && g_api.pkey_derive_init(ctx) == 1 &&
        g_api.pkey_derive_set_peer(ctx, pub) == 1) {
      size_t len = 32;
      if (g_api.pkey_derive(ctx, out, &len) == 1 && len == 32) ok = 1;
    }
    if (ctx) g_api.pkey_ctx_free(ctx);
    if (pub) g_api.pkey_free(pub);
    if (priv) g_api.pkey_free(priv);
  }
  if (!ok || bytes_all_zero(out, 32)) {
    memset(out, 0, 32);
    return 0;
  }
  return 1;
}

void anl_crypto_x25519_free(int64_t handle) { key_release(handle, ANL_KEY_X25519); }
