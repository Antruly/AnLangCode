#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <time.h>

long anl_time_format_utc(long unix_s, char *out, long cap) {
  if (!out || cap <= 0) return -1;
  time_t t = (time_t)unix_s;
  struct tm tm;
  if (gmtime_r(&t, &tm) == NULL) return -1;
  int n = snprintf(out, (size_t)cap, "%04d-%02d-%02dT%02d:%02d:%02dZ",
                   tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                   tm.tm_hour, tm.tm_min, tm.tm_sec);
  if (n < 0 || n >= cap) return -1;
  return (long)n;
}

long anl_time_utc_part(long unix_s, long part) {
  time_t t = (time_t)unix_s;
  struct tm tm;
  if (gmtime_r(&t, &tm) == NULL) return -1;
  switch (part) {
    case 0: return (long)tm.tm_year + 1900;
    case 1: return (long)tm.tm_mon + 1;
    case 2: return (long)tm.tm_mday;
    case 3: return (long)tm.tm_hour;
    case 4: return (long)tm.tm_min;
    case 5: return (long)tm.tm_sec;
    case 6: return (long)tm.tm_wday;
    case 7: return (long)tm.tm_yday + 1;
    default: return -1;
  }
}
