#include <stdint.h>
#include <ctype.h>
#include <errno.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

int64_t anl_parse_f64(const char *s, int64_t len, double *out) {
  if (!s || len <= 0 || len > 4096 || !out) return 0;
  char buf[4097];
  memcpy(buf, s, (size_t)len);
  buf[len] = '\0';
  char *p = buf;
  while (*p && isspace((unsigned char)*p)) p++;
  if (!*p) return 0;
  errno = 0;
  char *end = NULL;
  double v = strtod(p, &end);
  if (end == p) return 0;
  while (*end && isspace((unsigned char)*end)) end++;
  if (*end != '\0') return 0;
  /* Accept underflow/subnormals (strtod may set ERANGE with a finite
     result); reject overflow and NaN/Inf. */
  if (!isfinite(v)) return 0;
  *out = v;
  return 1;
}
