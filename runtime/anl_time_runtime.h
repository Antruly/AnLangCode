#ifndef ANLANG_TIME_RUNTIME_H
#define ANLANG_TIME_RUNTIME_H
long anl_time_format_utc(long unix_s, char *out, long cap);
long anl_time_utc_part(long unix_s, long part);
#endif
