#ifndef ANLANG_BACKENDS_H
#define ANLANG_BACKENDS_H
long anl_backend_name_copy(const char *provider, long plen, char *out, long cap);
long anl_backend_is(const char *provider, long plen, const char *name, long nlen);
#endif
