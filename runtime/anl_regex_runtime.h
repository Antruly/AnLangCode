#ifndef ANLANG_REGEX_RUNTIME_H
#define ANLANG_REGEX_RUNTIME_H
void *anl_regex_compile(const char *pat, long len);
void anl_regex_free(void *handle);
long anl_regex_match(void *handle, const char *text, long len);
#endif
