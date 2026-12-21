#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdint.h>
#include "anl_time_runtime.h"
#include <stdio.h>
#include <time.h>
#include <errno.h>

static int anl_time_gmtime_utc(int64_t unix_s, struct tm *out) {
  time_t t = (time_t)unix_s;
#ifdef _WIN32
  return gmtime_s(out, &t) == 0;
#else
  return gmtime_r(&t, out) != NULL;
#endif
}

int64_t anl_time_format_utc(int64_t unix_s, char *out, int64_t cap) {
  if (!out || cap <= 0) return -1;
  struct tm tm;
  if (!anl_time_gmtime_utc(unix_s, &tm)) return -1;
  int n = snprintf(out, (size_t)cap, "%04d-%02d-%02dT%02d:%02d:%02dZ",
                   tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                   tm.tm_hour, tm.tm_min, tm.tm_sec);
  if (n < 0 || n >= cap) return -1;
  return (int64_t)n;
}

int64_t anl_time_utc_part(int64_t unix_s, int64_t part) {
  struct tm tm;
  if (!anl_time_gmtime_utc(unix_s, &tm)) return -1;
  switch (part) {
    case 0: return (int64_t)tm.tm_year + 1900;
    case 1: return (int64_t)tm.tm_mon + 1;
    case 2: return (int64_t)tm.tm_mday;
    case 3: return (int64_t)tm.tm_hour;
    case 4: return (int64_t)tm.tm_min;
    case 5: return (int64_t)tm.tm_sec;
    case 6: return (int64_t)tm.tm_wday;
    case 7: return (int64_t)tm.tm_yday + 1;
    default: return -1;
  }
}

int64_t anl_time_local_offset_minutes(int64_t unix_s, int64_t fallback) {
  time_t t = (time_t)unix_s;
  struct tm local_tm;
#ifdef _WIN32
  _tzset();
  if (localtime_s(&local_tm, &t) != 0) return fallback;
  struct tm as_utc = local_tm;
  time_t local_as_epoch = _mkgmtime(&as_utc);
  if (local_as_epoch == (time_t)-1 && t != (time_t)-1) return fallback;
#else
  tzset();
  if (localtime_r(&t, &local_tm) == NULL) return fallback;
  struct tm as_utc = local_tm;
  errno = 0;
  time_t local_as_epoch = timegm(&as_utc);
  if (local_as_epoch == (time_t)-1 && t != (time_t)-1) return fallback;
#endif
  long long diff = (long long)local_as_epoch - (long long)t;
  return (int64_t)(diff / 60);
}
