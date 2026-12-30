#ifndef ANLANG_REGEX_RUNTIME_H
#define ANLANG_REGEX_RUNTIME_H
#include <stdint.h>
void *anl_regex_compile(const char *pat, int64_t len);
void anl_regex_free(void *handle);
int64_t anl_regex_match(void *handle, const char *text, int64_t len);
/* Returns match start/end offset for part 0/1, -1 on no match, -2 on error
   (errno holds EINVAL/EBADF/ENOMEM/EIO/ENOSYS). */
int64_t anl_regex_match_span(void *handle, const char *text, int64_t len,
                             int64_t part);
#endif
