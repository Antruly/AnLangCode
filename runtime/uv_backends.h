#ifndef ANLANG_BACKENDS_H
#define ANLANG_BACKENDS_H
long uv_backend_name_copy(const char *provider, long plen, char *out, long cap);
long uv_backend_is(const char *provider, long plen, const char *name, long nlen);
#endif
