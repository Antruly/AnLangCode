#ifndef ANLANG_TIME_RUNTIME_H
#define ANLANG_TIME_RUNTIME_H
#include <stdint.h>
int64_t anl_time_format_utc(int64_t unix_s, char *out, int64_t cap);
int64_t anl_time_utc_part(int64_t unix_s, int64_t part);
int64_t anl_time_local_offset_minutes(int64_t unix_s, int64_t fallback);
#endif
