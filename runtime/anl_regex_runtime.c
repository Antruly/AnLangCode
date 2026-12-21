/* std.regex relies on POSIX regcomp/regexec; MinGW does not provide
   <regex.h>, so the first Windows slice reports the operation as
   unsupported instead of failing to compile. */
#ifdef _WIN32
#include "anl_win32.h"
#include "anl_regex_runtime.h"

void *anl_regex_compile(const char *pat, int64_t len) {
  (void)pat;
  (void)len;
  errno = ANL_ENOSYS;
  return NULL;
}

void anl_regex_free(void *handle) { (void)handle; }

int64_t anl_regex_match(void *handle, const char *text, int64_t len) {
  (void)handle;
  (void)text;
  (void)len;
  errno = ANL_ENOSYS;
  return 0;
}
#else
#include <regex.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

typedef struct anl_regex_handle {
  regex_t re;
  int magic;
} anl_regex_handle;

void *anl_regex_compile(const char *pat, int64_t len) {
  if (!pat || len < 0) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  memcpy(p, pat, (size_t)len);
  p[len] = '\0';
  regex_t re;
  int rc = regcomp(&re, p, REG_EXTENDED | REG_NOSUB);
  free(p);
  if (rc != 0) return NULL;
  anl_regex_handle *h = (anl_regex_handle *)malloc(sizeof(*h));
  if (!h) { regfree(&re); return NULL; }
  h->re = re;
  h->magic = 0x55565258;
  return h;
}

void anl_regex_free(void *handle) {
  anl_regex_handle *h = (anl_regex_handle *)handle;
  if (!h) return;
  if (h->magic != 0x55565258) return;
  h->magic = 0;
  regfree(&h->re);
  free(h);
}

int64_t anl_regex_match(void *handle, const char *text, int64_t len) {
  anl_regex_handle *h = (anl_regex_handle *)handle;
  if (!h || h->magic != 0x55565258 || !text || len < 0) return 0;
  char *t = (char *)malloc((size_t)len + 1u);
  if (!t) return 0;
  memcpy(t, text, (size_t)len);
  t[len] = '\0';
  int rc = regexec(&h->re, t, 0, NULL, 0);
  free(t);
  return rc == 0 ? 1 : 0;
}

#endif /* _WIN32 */
