#ifndef ANLANG_WIN_COMPAT_H
#define ANLANG_WIN_COMPAT_H

#include <stddef.h>

/* Minimal POSIX-to-Win32 compatibility layer for the compiler host tools.
   Only included on _WIN32 builds; Linux and other POSIX platforms keep using
   the native headers and libc directly. */

#ifdef _WIN32
#ifndef _CRT_SECURE_NO_WARNINGS
#define _CRT_SECURE_NO_WARNINGS
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0600
#endif

#include <windows.h>
#include <io.h>
#include <direct.h>
#include <process.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifndef S_ISLNK
#define S_ISLNK(m) 0
#endif
#ifndef S_IRUSR
#define S_IRUSR 00400
#endif
#ifndef S_IWUSR
#define S_IWUSR 00200
#endif

/* POSIX path helpers ---------------------------------------------------- */

#ifndef ANLANG_PATH_IS_ABSOLUTE_DEFINED
#define ANLANG_PATH_IS_ABSOLUTE_DEFINED
#ifdef _WIN32
static inline int anl_path_is_absolute(const char *path) {
  if (path == NULL || path[0] == '\0') return 0;
  if (path[0] == '/' || path[0] == '\\') return 1;
  return ((path[0] >= 'A' && path[0] <= 'Z') ||
          (path[0] >= 'a' && path[0] <= 'z')) &&
         path[1] == ':';
}
#else
static inline int anl_path_is_absolute(const char *path) {
  return path != NULL && path[0] == '/';
}
#endif
#endif

static inline void anl_win_slashes(char *s) {
  if (s == NULL) return;
  for (; *s != '\0'; ++s) {
    if (*s == '\\') *s = '/';
  }
}

/* realpath(): Windows has no libc realpath. Resolve lexically with
   GetFullPathNameA, normalize separators to '/', and require the path to
   exist. Symlink/junction resolution is not performed. */
static inline char *anl_win_realpath(const char *path, char *resolved) {
  if (path == NULL) {
    errno = EINVAL;
    return NULL;
  }
  DWORD need = GetFullPathNameA(path, 0, NULL, NULL);
  if (need == 0) {
    errno = ENOENT;
    return NULL;
  }
  char *buf = (char *)malloc((size_t)need + 1u);
  if (buf == NULL) {
    errno = ENOMEM;
    return NULL;
  }
  DWORD got = GetFullPathNameA(path, need + 1u, buf, NULL);
  if (got == 0 || got > need) {
    free(buf);
    errno = ENOENT;
    return NULL;
  }
  anl_win_slashes(buf);
  DWORD attrs = GetFileAttributesA(buf);
  if (attrs == INVALID_FILE_ATTRIBUTES) {
    free(buf);
    errno = ENOENT;
    return NULL;
  }
  if (resolved != NULL) {
    strcpy(resolved, buf);
    free(buf);
    return resolved;
  }
  return buf;
}
#define realpath anl_win_realpath

/* lstat(): Windows MinGW has no lstat; follow links like stat. */
static inline int anl_win_lstat(const char *path, struct stat *st) {
  return stat(path, st);
}
#define lstat anl_win_lstat

static inline char *anl_win_getcwd(char *buf, int size) {
  char *r = _getcwd(buf, size);
  if (r != NULL) anl_win_slashes(r);
  return r;
}
#define getcwd anl_win_getcwd

#define mkdir(p, m) _mkdir(p)

/* Temporary paths: templates use the POSIX "/tmp/name-XXXXXX" convention.
   Map them into the Windows temp directory so they work on hosts without a
   root-level /tmp. Callers must provide a buffer of at least 512 bytes. */
static inline int anl_win_temp_template(char *out, size_t cap,
                                        const char *tmpl, int is_dir) {
  const char *base = tmpl;
  const char *slash = NULL;
  for (const char *p = tmpl; *p != '\0'; ++p) {
    if (*p == '/' || *p == '\\') slash = p;
  }
  if (slash != NULL) base = slash + 1;
  char dir[MAX_PATH + 1];
  DWORD n = GetTempPathA(MAX_PATH, dir);
  if (n == 0 || n > MAX_PATH) {
    errno = ENOENT;
    return -1;
  }
  if (n > 0 && dir[n - 1] != '\\' && dir[n - 1] != '/') {
    if (n + 1 < sizeof dir) { dir[n++] = '\\'; dir[n] = '\0'; }
  }
  for (int attempt = 0; attempt < 256; ++attempt) {
    unsigned int v = (unsigned int)GetTickCount() ^
                     ((unsigned int)attempt * 2654435761u) ^
                     (unsigned int)GetCurrentProcessId();
    char suffix[7];
    static const char alphabet[] =
        "abcdefghijklmnopqrstuvwxyz0123456789";
    for (int i = 0; i < 6; ++i) {
      v = v * 1103515245u + 12345u;
      suffix[i] = alphabet[(v >> 16) % 36u];
    }
    suffix[6] = '\0';
    if (snprintf(out, cap, "%s%s%s", dir, base, suffix) >= (int)cap) {
      errno = ENAMETOOLONG;
      return -1;
    }
    anl_win_slashes(out);
    if (is_dir) {
      if (_mkdir(out) == 0) return 0;
      if (errno != EEXIST) return -1;
    } else {
      int fd = _open(out, _O_CREAT | _O_EXCL | _O_RDWR | _O_BINARY,
                     _S_IREAD | _S_IWRITE);
      if (fd >= 0) return fd;
      if (errno != EEXIST) return -1;
    }
  }
  errno = EEXIST;
  return -1;
}

static inline int anl_win_mkstemp(char *tmpl) {
  char buf[1024];
  int fd = anl_win_temp_template(buf, sizeof buf, tmpl, 0);
  if (fd < 0) return -1;
  strcpy(tmpl, buf);
  return fd;
}
#define mkstemp anl_win_mkstemp

static inline char *anl_win_mkdtemp(char *tmpl) {
  char buf[1024];
  if (anl_win_temp_template(buf, sizeof buf, tmpl, 1) != 0) return NULL;
  strcpy(tmpl, buf);
  return tmpl;
}
#define mkdtemp anl_win_mkdtemp

/* Environment ----------------------------------------------------------- */

static inline int anl_win_setenv(const char *name, const char *value,
                                 int overwrite) {
  (void)overwrite;
  return _putenv_s(name, value);
}
static inline int anl_win_unsetenv(const char *name) {
  return _putenv_s(name, "");
}
#define setenv anl_win_setenv
#define unsetenv anl_win_unsetenv

/* Time ------------------------------------------------------------------ */

#ifndef CLOCK_MONOTONIC
#define CLOCK_MONOTONIC 1
#endif

static inline int anl_win_clock_gettime(int clock_id, struct timespec *ts) {
  (void)clock_id;
  LARGE_INTEGER freq;
  LARGE_INTEGER now;
  if (ts == NULL || !QueryPerformanceFrequency(&freq) ||
      !QueryPerformanceCounter(&now) || freq.QuadPart <= 0) {
    errno = EINVAL;
    return -1;
  }
  LONGLONG sec = now.QuadPart / freq.QuadPart;
  LONGLONG rem = now.QuadPart % freq.QuadPart;
  ts->tv_sec = (time_t)sec;
  ts->tv_nsec = (long)((rem * 1000000000LL) / freq.QuadPart);
  return 0;
}
static inline int anl_win_nanosleep(const struct timespec *req,
                                    struct timespec *rem) {
  if (rem != NULL) {
    rem->tv_sec = 0;
    rem->tv_nsec = 0;
  }
  if (req == NULL) return 0;
  long long ms = (long long)req->tv_sec * 1000LL +
                 (long long)(req->tv_nsec + 999999L) / 1000000L;
  if (ms > 0) Sleep((DWORD)ms);
  return 0;
}
#define clock_gettime anl_win_clock_gettime
#define nanosleep anl_win_nanosleep

/* Dynamic loading ------------------------------------------------------- */

#ifndef RTLD_NOW
#define RTLD_NOW 0
#endif
#ifndef RTLD_LOCAL
#define RTLD_LOCAL 0
#endif

static inline void *anl_win_dlopen(const char *name, int flags) {
  (void)flags;
  HMODULE mod = LoadLibraryA(name);
  if (mod == NULL) errno = ENOENT;
  return (void *)mod;
}
static inline void *anl_win_dlsym(void *handle, const char *symbol) {
  if (handle == NULL || symbol == NULL) return NULL;
  FARPROC p = GetProcAddress((HMODULE)handle, symbol);
  return (void *)(uintptr_t)p;
}
static inline int anl_win_dlclose(void *handle) {
  if (handle == NULL) return 0;
  return FreeLibrary((HMODULE)handle) ? 0 : -1;
}
static inline char *anl_win_dlerror(void) {
  static _Thread_local char buf[160];
  DWORD err = GetLastError();
  snprintf(buf, sizeof buf, "win32 error %lu", (unsigned long)err);
  return buf;
}
#define dlopen anl_win_dlopen
#define dlsym anl_win_dlsym
#define dlclose anl_win_dlclose
#define dlerror anl_win_dlerror

/* Process launch -------------------------------------------------------- */

static inline int anl_win_spawnvp(char *const argv[]) {
  if (argv == NULL || argv[0] == NULL) return -1;
  return (int)_spawnvp(_P_WAIT, argv[0], (const char *const *)argv);
}

/* readlink() for /proc/self/exe used to find sibling runtime libraries. */
static inline long anl_win_readlink(const char *path, char *buf,
                                    size_t cap) {
  if (path == NULL || buf == NULL || cap == 0) {
    errno = EINVAL;
    return -1;
  }
  if (strcmp(path, "/proc/self/exe") == 0) {
    DWORD n = GetModuleFileNameA(NULL, buf, (DWORD)cap);
    if (n == 0 || n >= (DWORD)cap) {
      errno = ENAMETOOLONG;
      return -1;
    }
    anl_win_slashes(buf);
    return (long)n;
  }
  errno = ENOENT;
  return -1;
}
#define readlink anl_win_readlink

#else /* !_WIN32 */
#ifndef ANLANG_PATH_IS_ABSOLUTE_DEFINED
#define ANLANG_PATH_IS_ABSOLUTE_DEFINED
static inline int anl_path_is_absolute(const char *path) {
  return path != NULL && path[0] == '/';
}
#endif
#endif /* _WIN32 */
#endif /* ANLANG_WIN_COMPAT_H */
