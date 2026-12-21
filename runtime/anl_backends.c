#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <pthread.h>

#define ANL_BACKEND_MAX 64
typedef struct anl_backend_slot { const char *provider; const char *env; const char *fallback; char value[ANL_BACKEND_MAX]; } anl_backend_slot;
static anl_backend_slot g_slots[] = {
  {"json", "ANLANG_JSON_BACKEND", "native", {0}},
#ifdef _WIN32
  {"crypto", "ANLANG_CRYPTO_BACKEND", "mbedtls", {0}},
#else
  {"crypto", "ANLANG_CRYPTO_BACKEND", "openssl", {0}},
#endif
  {"regex", "ANLANG_REGEX_BACKEND", "posix", {0}},
  {"zlib", "ANLANG_ZLIB_BACKEND", "zlib", {0}},
  {"tls", "ANLANG_TLS_BACKEND", "openssl", {0}},
  {"map", "ANLANG_MAP_BACKEND", "native", {0}},
  {"set", "ANLANG_SET_BACKEND", "native", {0}},
  {"vec", "ANLANG_VEC_BACKEND", "native", {0}},
  {"net", "ANLANG_NET_BACKEND", "posix", {0}},
  {"async", "ANLANG_ASYNC_BACKEND", "epoll", {0}},
  {"coro", "ANLANG_CORO_BACKEND", "native", {0}},
};
static pthread_once_t g_backends_once = PTHREAD_ONCE_INIT;

static void trim(char *s) {
  char *p = s;
  while (*p && isspace((unsigned char)*p)) p++;
  if (p != s) memmove(s, p, strlen(p) + 1u);
  size_t n = strlen(s);
  while (n > 0 && isspace((unsigned char)s[n - 1])) s[--n] = '\0';
}

static void set_value(const char *provider, const char *value) {
  if (!value) return;
  for (size_t i = 0; i < sizeof(g_slots)/sizeof(g_slots[0]); ++i) {
    if (strcmp(g_slots[i].provider, provider) == 0) {
      snprintf(g_slots[i].value, sizeof(g_slots[i].value), "%s", value);
      return;
    }
  }
}

static void load_backends_impl(void) {
  for (size_t i = 0; i < sizeof(g_slots)/sizeof(g_slots[0]); ++i)
    snprintf(g_slots[i].value, sizeof(g_slots[i].value), "%s", g_slots[i].fallback);
  const char *path = getenv("ANLANG_BACKENDS_FILE");
  const char *candidates[3] = { path, ".anlode/backends.conf", "anlang.backends.conf" };
  for (size_t c = 0; c < 3; ++c) {
    const char *f = candidates[c];
    if (!f || !*f) continue;
    FILE *fp = fopen(f, "r");
    if (!fp) continue;
    char line[256];
    while (fgets(line, sizeof(line), fp)) {
      char *hash = strchr(line, '#'); if (hash) *hash = '\0';
      char *eq = strchr(line, '='); if (!eq) continue;
      *eq = '\0';
      char *key = line; char *val = eq + 1;
      trim(key); trim(val);
      if (*key && *val) set_value(key, val);
    }
    fclose(fp);
    break;
  }
  for (size_t i = 0; i < sizeof(g_slots)/sizeof(g_slots[0]); ++i) {
    const char *env = getenv(g_slots[i].env);
    if (env && *env) snprintf(g_slots[i].value, sizeof(g_slots[i].value), "%s", env);
  }
}

static void load_backends(void) {
  (void)pthread_once(&g_backends_once, load_backends_impl);
}

int64_t anl_backend_name_copy(const char *provider, int64_t plen, char *out, int64_t cap) {
  if (!provider || plen < 0 || !out || cap <= 0) return -1;
  load_backends();
  for (size_t i = 0; i < sizeof(g_slots)/sizeof(g_slots[0]); ++i) {
    if (strlen(g_slots[i].provider) == (size_t)plen && memcmp(g_slots[i].provider, provider, (size_t)plen) == 0) {
      size_t n = strlen(g_slots[i].value);
      if (n >= (size_t)cap) n = (size_t)cap - 1u;
      memcpy(out, g_slots[i].value, n);
      out[n] = '\0';
      return (int64_t)n;
    }
  }
  return -1;
}

int64_t anl_backend_is(const char *provider, int64_t plen, const char *name, int64_t nlen) {
  if (!provider || !name || plen < 0 || nlen < 0) return 0;
  load_backends();
  for (size_t i = 0; i < sizeof(g_slots)/sizeof(g_slots[0]); ++i) {
    if (strlen(g_slots[i].provider) == (size_t)plen && memcmp(g_slots[i].provider, provider, (size_t)plen) == 0)
      return strlen(g_slots[i].value) == (size_t)nlen && memcmp(g_slots[i].value, name, (size_t)nlen) == 0;
  }
  return 0;
}
