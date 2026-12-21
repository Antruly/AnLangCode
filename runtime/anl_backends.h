#ifndef ANLANG_BACKENDS_H
#define ANLANG_BACKENDS_H
#include <stdint.h>
int64_t anl_backend_name_copy(const char *provider, int64_t plen, char *out, int64_t cap);
int64_t anl_backend_is(const char *provider, int64_t plen, const char *name, int64_t nlen);
#endif
