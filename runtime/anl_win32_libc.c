/* Windows libc compatibility shims for LLVM-generated native programs.
 *
 * The textual IR backend emits calls to a small POSIX-shaped libc surface
 * (stdio streams, dprintf, getline, memmem, __errno_location, setenv/unsetenv,
 * dlopen family).  MinGW-w64's msvcrt import library does not provide all of
 * those names; clock_gettime/nanosleep come from winpthreads (-lpthread).
 * The Windows runtime archive defines thin wrappers here.  Only compiled into
 * the Windows runtime library; Linux links glibc directly and is unaffected. */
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
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif

#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <windows.h>
#include <io.h>

/* IR references @stdout/@stderr/@stdin as external global pointers.  MinGW
 * headers turn those names into calls to __acrt_iob_func(), so define real
 * pointer objects and populate them from a constructor before main runs. */
#undef stdout
#undef stderr
#undef stdin
FILE *stdout;
FILE *stderr;
FILE *stdin;

__attribute__((constructor)) static void anl_win32_libc_init(void) {
  stdout = __acrt_iob_func(1);
  stderr = __acrt_iob_func(2);
  stdin = __acrt_iob_func(0);
}

int *__errno_location(void) {
  return _errno();
}

int setenv(const char *name, const char *value, int overwrite) {
  if (name == NULL || value == NULL || name[0] == '\0' ||
      strchr(name, '=') != NULL) {
    errno = EINVAL;
    return -1;
  }
  if (!overwrite && getenv(name) != NULL) return 0;
  return _putenv_s(name, value) == 0 ? 0 : -1;
}

int unsetenv(const char *name) {
  if (name == NULL || name[0] == '\0' || strchr(name, '=') != NULL) {
    errno = EINVAL;
    return -1;
  }
  return _putenv_s(name, "") == 0 ? 0 : -1;
}

long long getline(char **lineptr, size_t *n, FILE *stream) {
  if (lineptr == NULL || n == NULL || stream == NULL) {
    errno = EINVAL;
    return -1;
  }
  if (*lineptr == NULL || *n == 0u) {
    size_t cap = 128u;
    char *buf = (char *)malloc(cap);
    if (buf == NULL) {
      errno = ENOMEM;
      return -1;
    }
    *lineptr = buf;
    *n = cap;
  }
  size_t len = 0u;
  int c = EOF;
  while ((c = fgetc(stream)) != EOF) {
    if (len + 1u >= *n) {
      size_t cap = (*n < 64u) ? 128u : (*n * 2u);
      char *grown = (char *)realloc(*lineptr, cap);
      if (grown == NULL) {
        errno = ENOMEM;
        return -1;
      }
      *lineptr = grown;
      *n = cap;
    }
    (*lineptr)[len++] = (char)c;
    if (c == '\n') break;
  }
  if (len == 0u && c == EOF) return -1;
  (*lineptr)[len] = '\0';
  return (long long)len;
}

int dprintf(int fd, const char *fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  FILE *stream = NULL;
  if (fd == 1) stream = __acrt_iob_func(1);
  else if (fd == 2) stream = __acrt_iob_func(2);
  if (stream != NULL) {
    int n = vfprintf(stream, fmt, ap);
    va_end(ap);
    if (n >= 0) fflush(stream);
    return n;
  }
  char stack_buf[512];
  va_list copy;
  va_copy(copy, ap);
  int need = vsnprintf(stack_buf, sizeof stack_buf, fmt, copy);
  va_end(copy);
  if (need < 0) {
    va_end(ap);
    errno = EINVAL;
    return -1;
  }
  if ((size_t)need < sizeof stack_buf) {
    va_end(ap);
    int wrote = _write(fd, stack_buf, (unsigned int)need);
    return wrote;
  }
  char *heap_buf = (char *)malloc((size_t)need + 1u);
  if (heap_buf == NULL) {
    va_end(ap);
    errno = ENOMEM;
    return -1;
  }
  vsnprintf(heap_buf, (size_t)need + 1u, fmt, ap);
  va_end(ap);
  int wrote = _write(fd, heap_buf, (unsigned int)need);
  free(heap_buf);
  return wrote;
}

void *memmem(const void *haystack, size_t hlen, const void *needle,
             size_t nlen) {
  if (needle == NULL || nlen == 0u) return (void *)haystack;
  if (haystack == NULL || hlen < nlen) return NULL;
  const unsigned char *h = (const unsigned char *)haystack;
  const unsigned char *nd = (const unsigned char *)needle;
  for (size_t i = 0u; i + nlen <= hlen; ++i) {
    if (h[i] == nd[0] && memcmp(h + i, nd, nlen) == 0) {
      return (void *)(h + i);
    }
  }
  return NULL;
}

void *dlopen(const char *name, int flags) {
  (void)flags;
  HMODULE mod = LoadLibraryA(name);
  if (mod == NULL) errno = ENOENT;
  return (void *)mod;
}

void *dlsym(void *handle, const char *symbol) {
  if (handle == NULL || symbol == NULL) return NULL;
  FARPROC proc = GetProcAddress((HMODULE)handle, symbol);
  return (void *)(uintptr_t)proc;
}

int dlclose(void *handle) {
  if (handle == NULL) return 0;
  return FreeLibrary((HMODULE)handle) ? 0 : -1;
}

#endif /* _WIN32 */
