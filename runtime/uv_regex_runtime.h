#ifndef ANLANG_REGEX_RUNTIME_H
#define ANLANG_REGEX_RUNTIME_H
void *uv_regex_compile(const char *pat, long len);
void uv_regex_free(void *handle);
long uv_regex_match(void *handle, const char *text, long len);
#endif
