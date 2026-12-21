#ifdef _WIN32
#include "anl_win32.h"
#include "anlangc/win_compat.h"
#else
#include <dlfcn.h>
#endif
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include "anl_backends.h"
#include "mbedtls/sha256.h"
#include "mbedtls/md.h"
#include "mbedtls/entropy.h"
#include "mbedtls/pkcs5.h"

typedef struct anl_crypto_api {
  void *lib;
  void *(*md_ctx_new)(void);
  void (*md_ctx_free)(void *);
  void *(*evp_sha256)(void);
  void *(*evp_sha512)(void);
  void *(*evp_sha384)(void);
  int (*digest_init_ex)(void *, void *, void *);
  int (*digest_update)(void *, const void *, size_t);
  int (*digest_final_ex)(void *, unsigned char *, unsigned int *);
  unsigned char *(*hmac)(const void *, const void *, int, const unsigned char *, size_t, unsigned char *, unsigned int *);
  void *(*cipher_ctx_new)(void);
  void (*cipher_ctx_free)(void *);
  void *(*evp_aes_256_gcm)(void);
  int (*enc_init_ex)(void *, void *, void *, const void *, const void *);
  int (*enc_update)(void *, unsigned char *, int *, const unsigned char *, int);
  int (*enc_final_ex)(void *, unsigned char *, int *);
  int (*cipher_ctx_ctrl)(void *, int, int, void *);
  int (*dec_init_ex)(void *, void *, void *, const void *, const void *);
  int (*dec_update)(void *, unsigned char *, int *, const unsigned char *, int);
  int (*dec_final_ex)(void *, unsigned char *, int *);
  int (*rand_bytes)(unsigned char *, int);
  int (*pbkdf2)(const char *, int, const unsigned char *, int, int, const void *, int, unsigned char *);
  int loaded;
  int available;
} anl_crypto_api;

static anl_crypto_api g_api;

static int use_mbedtls(void) {
  return anl_backend_is("crypto", 6, "mbedtls", 7) != 0;
}

static int crypto_load(void) {
  if (g_api.loaded) return g_api.available;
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
    g_api.digest_init_ex = (int (*)(void *, void *, void *))dlsym(lib, "EVP_DigestInit_ex");
    g_api.digest_update = (int (*)(void *, const void *, size_t))dlsym(lib, "EVP_DigestUpdate");
    g_api.digest_final_ex = (int (*)(void *, unsigned char *, unsigned int *))dlsym(lib, "EVP_DigestFinal_ex");
    g_api.hmac = (unsigned char *(*)(const void *, const void *, int, const unsigned char *, size_t, unsigned char *, unsigned int *))dlsym(lib, "HMAC");
    g_api.rand_bytes = (int (*)(unsigned char *, int))dlsym(lib, "RAND_bytes");
    g_api.pbkdf2 = (int (*)(const char *, int, const unsigned char *, int, int, const void *, int, unsigned char *))dlsym(lib, "PKCS5_PBKDF2_HMAC");
    g_api.cipher_ctx_new = (void *(*)(void))dlsym(lib, "EVP_CIPHER_CTX_new");
    g_api.cipher_ctx_free = (void (*)(void *))dlsym(lib, "EVP_CIPHER_CTX_free");
    g_api.evp_aes_256_gcm = (void *(*)(void))dlsym(lib, "EVP_aes_256_gcm");
    g_api.enc_init_ex = (int (*)(void *, void *, void *, const void *, const void *))dlsym(lib, "EVP_EncryptInit_ex");
    g_api.enc_update = (int (*)(void *, unsigned char *, int *, const unsigned char *, int))dlsym(lib, "EVP_EncryptUpdate");
    g_api.enc_final_ex = (int (*)(void *, unsigned char *, int *))dlsym(lib, "EVP_EncryptFinal_ex");
    g_api.cipher_ctx_ctrl = (int (*)(void *, int, int, void *))dlsym(lib, "EVP_CIPHER_CTX_ctrl");
    g_api.dec_init_ex = (int (*)(void *, void *, void *, const void *, const void *))dlsym(lib, "EVP_DecryptInit_ex");
    g_api.dec_update = (int (*)(void *, unsigned char *, int *, const unsigned char *, int))dlsym(lib, "EVP_DecryptUpdate");
    g_api.dec_final_ex = (int (*)(void *, unsigned char *, int *))dlsym(lib, "EVP_DecryptFinal_ex");
    if (g_api.md_ctx_new && g_api.md_ctx_free && g_api.evp_sha256 && g_api.evp_sha512 && g_api.evp_sha384 &&
        g_api.digest_init_ex && g_api.digest_update && g_api.digest_final_ex &&
        g_api.hmac && g_api.rand_bytes && g_api.pbkdf2 &&
        g_api.cipher_ctx_new && g_api.cipher_ctx_free && g_api.evp_aes_256_gcm &&
        g_api.enc_init_ex && g_api.enc_update && g_api.enc_final_ex && g_api.cipher_ctx_ctrl &&
        g_api.dec_init_ex && g_api.dec_update && g_api.dec_final_ex) {
      g_api.available = 1;
      return 1;
    }
    dlclose(lib);
    g_api.lib = NULL;
  }
  g_api.available = 0;
  return 0;
}

static void to_hex(const unsigned char *in, size_t n, char *out) {
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    out[i * 2] = hex[(in[i] >> 4) & 15u];
    out[i * 2 + 1] = hex[in[i] & 15u];
  }
  out[n * 2] = '\0';
}

long anl_crypto_sha256_hex(const unsigned char *in, long len, char *out65) {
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

long anl_crypto_hmac_sha256_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out65) {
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

long anl_crypto_random(unsigned char *out, long len) {
  if (!out || len < 0 || len > 16L * 1024L * 1024L) return 0;
  if (use_mbedtls()) {
    mbedtls_entropy_context ent;
    mbedtls_entropy_init(&ent);
    long done = 0;
    while (done < len) {
      size_t chunk = (size_t)(len - done);
      if (chunk > 64u) chunk = 64u;
      if (mbedtls_entropy_func(&ent, out + done, chunk) != 0) {
        mbedtls_entropy_free(&ent);
        return 0;
      }
      done += (long)chunk;
    }
    mbedtls_entropy_free(&ent);
    return 1;
  }
  if (!crypto_load()) return 0;
  long done = 0;
  while (done < len) {
    long chunk = len - done;
    if (chunk > INT_MAX) chunk = INT_MAX;
    if (g_api.rand_bytes(out + done, (int)chunk) != 1) return 0;
    done += chunk;
  }
  return 1;
}

long anl_crypto_sha512_hex(const unsigned char *in, long len, char *out129) {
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

long anl_crypto_sha384_hex(const unsigned char *in, long len, char *out97) {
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

long anl_crypto_hmac_sha512_hex(const unsigned char *key, long keylen,
                               const unsigned char *msg, long msglen, char *out129) {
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
#define ANL_EVP_CTRL_GCM_SET_IVLEN 0x9
#define ANL_EVP_CTRL_GCM_GET_TAG 0x10
#define ANL_EVP_CTRL_GCM_SET_TAG 0x11

unsigned char *anl_crypto_aes256_gcm_encrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *pt, long ptlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || keylen != 32 || noncelen != 12 || !outlen ||
      ptlen < 0 || ptlen > ANL_CRYPTO_MAX_DATA || aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA) return NULL;
  unsigned char *out = (unsigned char *)malloc((size_t)ptlen + 16u);
  if (!out) return NULL;
  if (use_mbedtls()) return NULL;
  if (!crypto_load()) { free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  void *cipher = g_api.evp_aes_256_gcm();
  if (cipher &&
      g_api.enc_init_ex(ctx, cipher, NULL, NULL, NULL) == 1 &&
      g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_SET_IVLEN, 12, NULL) == 1 &&
      g_api.enc_init_ex(ctx, NULL, NULL, key, nonce) == 1 &&
      (aadlen == 0 || g_api.enc_update(ctx, NULL, &l, aad, (int)aadlen) == 1) &&
      (ptlen == 0 || g_api.enc_update(ctx, out, &l, pt, (int)ptlen) == 1)) {
    if (ptlen > 0) total = l;
    if (g_api.enc_final_ex(ctx, out + total, &l) == 1) {
      total += l;
      if (g_api.cipher_ctx_ctrl(ctx, ANL_EVP_CTRL_GCM_GET_TAG, 16, out + ptlen) == 1 && total == (int)ptlen) {
        *outlen = ptlen + 16;
        ok = 1;
      }
    }
  }
  g_api.cipher_ctx_free(ctx);
  if (!ok) { free(out); return NULL; }
  return out;
}

unsigned char *anl_crypto_aes256_gcm_decrypt(const unsigned char *key, long keylen,
                                            const unsigned char *nonce, long noncelen,
                                            const unsigned char *ct, long ctlen,
                                            const unsigned char *aad, long aadlen,
                                            long *outlen) {
  if (outlen) *outlen = -1;
  if (!key || !nonce || keylen != 32 || noncelen != 12 || !ct || !outlen ||
      ctlen < 16 || ctlen - 16 > ANL_CRYPTO_MAX_DATA || aadlen < 0 || aadlen > ANL_CRYPTO_MAX_DATA) return NULL;
  long plen = ctlen - 16;
  unsigned char *out = (unsigned char *)malloc(plen > 0 ? (size_t)plen : 1u);
  if (!out) return NULL;
  if (use_mbedtls()) return NULL;
  if (!crypto_load()) { free(out); return NULL; }
  void *ctx = g_api.cipher_ctx_new();
  if (!ctx) { free(out); return NULL; }
  int ok = 0, l = 0, total = 0;
  unsigned char tag[16];
  memcpy(tag, ct + plen, 16);
  void *cipher = g_api.evp_aes_256_gcm();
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

void anl_crypto_free(void *p) { free(p); }

long anl_crypto_pbkdf2_sha256_hex(const unsigned char *password, long plen,
                                 const unsigned char *salt, long slen,
                                 long iterations, long out_len, char *out129) {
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
