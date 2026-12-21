#ifndef ANLANG_REGEX_RUNTIME_H
#define ANLANG_REGEX_RUNTIME_H
#include <stdint.h>
void *anl_regex_compile(const char *pat, int64_t len);
void anl_regex_free(void *handle);
int64_t anl_regex_match(void *handle, const char *text, int64_t len);
#endif
