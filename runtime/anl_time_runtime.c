#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdint.h>
#include "anl_time_runtime.h"
#include <stdio.h>
#include <time.h>
#include <errno.h>
#include <limits.h>
#include <string.h>

static void anl_time_civil_from_days(int64_t z, int64_t *out_y,
                                     unsigned *out_m, unsigned *out_d) {
  z += 719468;
  int64_t era = (z >= 0 ? z : z - 146096) / 146097;
  unsigned doe = (unsigned)(z - era * 146097);
  unsigned yoe = (doe - doe / 1460u + doe / 36524u - doe / 146096u) / 365u;
  int64_t y = (int64_t)yoe + era * 400;
  unsigned doy = doe - (365u * yoe + yoe / 4u - yoe / 100u);
  unsigned mp = (5u * doy + 2u) / 153u;
  unsigned d = doy - (153u * mp + 2u) / 5u + 1u;
  unsigned m = (mp < 10u) ? mp + 3u : mp - 9u;
  *out_y = y + (m <= 2u ? 1 : 0);
  *out_m = m;
  *out_d = d;
}

static int64_t anl_time_days_from_civil(int64_t y, unsigned m, unsigned d) {
  y -= (m <= 2u) ? 1 : 0;
  int64_t era = (y >= 0 ? y : y - 399) / 400;
  unsigned yoe = (unsigned)(y - era * 400);
  unsigned doy = (153u * (m + (m > 2u ? (unsigned)-3 : 9u)) + 2u) / 5u + d - 1u;
  unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
  return era * 146097 + (int64_t)doe - 719468;
}

static int anl_time_gmtime_utc(int64_t unix_s, struct tm *out) {
  if (out == NULL) return 0;
  int64_t days = unix_s / 86400;
  int64_t sec_of_day = unix_s % 86400;
  if (sec_of_day < 0) {
    sec_of_day += 86400;
    days -= 1;
  }
  int64_t year = 0;
  unsigned month = 0;
  unsigned day = 0;
  anl_time_civil_from_days(days, &year, &month, &day);
  /* Keep expanded civil years representable in the int tm_year field. */
  int64_t tm_year64 = year - 1900;
  if (tm_year64 < (int64_t)INT_MIN || tm_year64 > (int64_t)INT_MAX) return 0;
  int64_t wday = (days + 4) % 7;
  if (wday < 0) wday += 7;
  int64_t yday = days - anl_time_days_from_civil(year, 1, 1);
  memset(out, 0, sizeof(*out));
  out->tm_year = (int)tm_year64;
  out->tm_mon = (int)month - 1;
  out->tm_mday = (int)day;
  out->tm_hour = (int)(sec_of_day / 3600);
  out->tm_min = (int)((sec_of_day % 3600) / 60);
  out->tm_sec = (int)(sec_of_day % 60);
  out->tm_wday = (int)wday;
  out->tm_yday = (int)yday;
  out->tm_isdst = 0;
  return 1;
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
