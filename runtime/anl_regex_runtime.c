/* std.regex relies on POSIX regcomp/regexec; MinGW does not provide
   <regex.h>, so the first Windows slice reports the operation as
   unsupported instead of failing to compile. */
#include "anl_backends.h"
#include <stdint.h>
#include <string.h>

#ifdef _WIN32
#include "anl_win32.h"
#include "anl_regex_runtime.h"

static int regex_provider_errno(void) {
  char buf[64];
  long n = anl_backend_name_copy("regex", 5, buf, (long)sizeof(buf));
  if (n <= 0) return ANL_EINVAL;
  if (strcmp(buf, "posix") == 0 || strcmp(buf, "pcre2") == 0 ||
      strcmp(buf, "native") == 0)
    return ANL_ENOSYS;
  return ANL_EINVAL;
}

void *anl_regex_compile(const char *pat, int64_t len) {
  (void)pat;
  (void)len;
  errno = regex_provider_errno();
  return NULL;
}

void anl_regex_free(void *handle) { (void)handle; }

int64_t anl_regex_match(void *handle, const char *text, int64_t len) {
  (void)handle;
  (void)text;
  (void)len;
  errno = regex_provider_errno();
  return 0;
}

int64_t anl_regex_match_span(void *handle, const char *text, int64_t len,
                             int64_t part) {
  (void)handle;
  (void)text;
  (void)len;
  (void)part;
  errno = regex_provider_errno();
  return -2;
}
#else
#include <errno.h>
#include <regex.h>
#include <stdlib.h>
#include <string.h>

typedef struct anl_regex_handle {
  regex_t re;
  int magic;
} anl_regex_handle;

static int regex_provider_errno(void) {
  char buf[64];
  long n = anl_backend_name_copy("regex", 5, buf, (long)sizeof(buf));
  if (n <= 0) return EINVAL;
  if (strcmp(buf, "posix") == 0) return 0;
  if (strcmp(buf, "pcre2") == 0 || strcmp(buf, "native") == 0) return ENOSYS;
  return EINVAL;
}

void *anl_regex_compile(const char *pat, int64_t len) {
  int pe = regex_provider_errno();
  if (pe != 0) { errno = pe; return NULL; }
  if (!pat || len < 0) { errno = EINVAL; return NULL; }
  errno = 0;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) { errno = ENOMEM; return NULL; }
  memcpy(p, pat, (size_t)len);
  p[len] = '\0';
  regex_t re;
  int rc = regcomp(&re, p, REG_EXTENDED);
  free(p);
  if (rc != 0) {
#ifdef REG_ESPACE
    errno = (rc == REG_ESPACE) ? ENOMEM : EINVAL;
#else
    errno = EINVAL;
#endif
    return NULL;
  }
  anl_regex_handle *h = (anl_regex_handle *)malloc(sizeof(*h));
  if (!h) { regfree(&re); errno = ENOMEM; return NULL; }
  h->re = re;
  h->magic = 0x55565258;
  errno = 0;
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
  int pe = regex_provider_errno();
  if (pe != 0) { errno = pe; return 0; }
  anl_regex_handle *h = (anl_regex_handle *)handle;
  if (!h || h->magic != 0x55565258) { errno = EBADF; return 0; }
  if (!text || len < 0) { errno = EINVAL; return 0; }
  errno = 0;
  char *t = (char *)malloc((size_t)len + 1u);
  if (!t) { errno = ENOMEM; return 0; }
  memcpy(t, text, (size_t)len);
  t[len] = '\0';
  int rc = regexec(&h->re, t, 0, NULL, 0);
  free(t);
  if (rc == 0) { errno = 0; return 1; }
  if (rc == REG_NOMATCH) { errno = 0; return 0; }
  errno = EIO;
  return 0;
}

int64_t anl_regex_match_span(void *handle, const char *text, int64_t len,
                             int64_t part) {
  int pe = regex_provider_errno();
  if (pe != 0) { errno = pe; return -2; }
  anl_regex_handle *h = (anl_regex_handle *)handle;
  if (!h || h->magic != 0x55565258) { errno = EBADF; return -2; }
  if (!text || len < 0 || (part != 0 && part != 1)) {
    errno = EINVAL;
    return -2;
  }
  errno = 0;
  char *t = (char *)malloc((size_t)len + 1u);
  if (!t) { errno = ENOMEM; return -2; }
  memcpy(t, text, (size_t)len);
  t[len] = '\0';
  regmatch_t pm;
  memset(&pm, 0, sizeof(pm));
  int rc = regexec(&h->re, t, 1, &pm, 0);
  free(t);
  if (rc == 0) {
    if (pm.rm_so < 0 || pm.rm_eo < 0 || pm.rm_so > pm.rm_eo) {
      errno = EIO;
      return -2;
    }
    errno = 0;
    return part == 0 ? (int64_t)pm.rm_so : (int64_t)pm.rm_eo;
  }
  if (rc == REG_NOMATCH) { errno = 0; return -1; }
  errno = EIO;
  return -2;
}

#endif /* _WIN32 */
