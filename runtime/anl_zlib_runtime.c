#include "anl_backends.h"
#include <zlib.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include "anl_win32.h"
#ifndef ANL_EFBIG
#define ANL_EFBIG 27
#endif
#else
#include <errno.h>
#define ANL_EIO EIO
#define ANL_ENOMEM ENOMEM
#define ANL_EINVAL EINVAL
#define ANL_ENOSYS ENOSYS
#define ANL_EFBIG EFBIG
#endif

static int zlib_provider_errno(void) {
  char buf[64];
  long n = anl_backend_name_copy("zlib", 4, buf, (long)sizeof(buf));
  if (n <= 0) return ANL_EINVAL;
  if (strcmp(buf, "zlib") == 0) return 0;
  if (strcmp(buf, "miniz") == 0) return ANL_ENOSYS;
  return ANL_EINVAL;
}

static int zlib_errno_for_rc(int rc) {
  switch (rc) {
    case Z_MEM_ERROR: return ANL_ENOMEM;
    case Z_DATA_ERROR: return ANL_EINVAL;
    default: return ANL_EIO;
  }
}

unsigned char *anl_zlib_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen) {
  if (outlen) *outlen = -1;
  int pe = zlib_provider_errno();
  if (pe != 0) { errno = pe; return NULL; }
  if ((!in && len > 0) || len < 0 || !outlen) { errno = ANL_EINVAL; return NULL; }
  errno = 0;
  const unsigned char *src = in ? in : (const unsigned char *)"";
  int lvl = (int)level;
  if (lvl < 0) lvl = -1;
  if (lvl > 9) lvl = 9;
  uLong bound = compressBound((uLong)len);
  unsigned char *dst = (unsigned char *)malloc((size_t)bound > 0u ? (size_t)bound : 1u);
  if (!dst) { errno = ANL_ENOMEM; return NULL; }
  uLongf dl = bound;
  int rc = compress2(dst, &dl, src, (uLong)len, lvl);
  if (rc != Z_OK) { free(dst); errno = zlib_errno_for_rc(rc); return NULL; }
  *outlen = (int64_t)dl;
  errno = 0;
  return dst;
}

unsigned char *anl_zlib_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen) {
  if (outlen) *outlen = -1;
  int pe = zlib_provider_errno();
  if (pe != 0) { errno = pe; return NULL; }
  if (!in || len <= 0 || max_out <= 0 || !outlen) { errno = ANL_EINVAL; return NULL; }
  errno = 0;
  z_stream s;
  memset(&s, 0, sizeof(s));
  int irc = inflateInit(&s);
  if (irc != Z_OK) { errno = zlib_errno_for_rc(irc); return NULL; }
  size_t cap = (size_t)len * 4u;
  if (cap < 256u) cap = 256u;
  if (cap > (size_t)max_out) cap = (size_t)max_out;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { inflateEnd(&s); errno = ANL_ENOMEM; return NULL; }
  s.next_in = (Bytef *)in;
  s.avail_in = (uInt)len;
  for (;;) {
    if ((size_t)s.total_out > cap) { free(dst); inflateEnd(&s); errno = ANL_EIO; return NULL; }
    size_t pos = (size_t)s.total_out;
    s.next_out = dst + pos;
    size_t room = cap - pos;
    s.avail_out = (uInt)(room > 0xffffffffu ? 0xffffffffu : room);
    int rc = inflate(&s, Z_NO_FLUSH);
    if (rc == Z_STREAM_END) {
      *outlen = (int64_t)s.total_out;
      inflateEnd(&s);
      errno = 0;
      return dst;
    }
    if (rc != Z_OK && rc != Z_BUF_ERROR) {
      free(dst); inflateEnd(&s); errno = zlib_errno_for_rc(rc); return NULL;
    }
    if (s.avail_out == 0) {
      if (cap >= (size_t)max_out) { free(dst); inflateEnd(&s); errno = ANL_EFBIG; return NULL; }
      size_t ncap = cap * 2u;
      if (ncap < cap || ncap > (size_t)max_out) ncap = (size_t)max_out;
      unsigned char *nd = (unsigned char *)realloc(dst, ncap);
      if (!nd) { free(dst); inflateEnd(&s); errno = ANL_ENOMEM; return NULL; }
      dst = nd; cap = ncap;
      continue;
    }
    if (s.avail_in == 0) { free(dst); inflateEnd(&s); errno = ANL_EINVAL; return NULL; }
  }
}

void anl_zlib_free(void *p) { free(p); }

unsigned char *anl_gzip_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen) {
  if (outlen) *outlen = -1;
  int pe = zlib_provider_errno();
  if (pe != 0) { errno = pe; return NULL; }
  if ((!in && len > 0) || len < 0 || !outlen) { errno = ANL_EINVAL; return NULL; }
  errno = 0;
  const unsigned char *src = in ? in : (const unsigned char *)"";
  int lvl = (int)level;
  if (lvl < 0) lvl = Z_DEFAULT_COMPRESSION;
  if (lvl > 9) lvl = 9;
  z_stream s;
  memset(&s, 0, sizeof(s));
  int irc = deflateInit2(&s, lvl, Z_DEFLATED, 15 + 16, 8, Z_DEFAULT_STRATEGY);
  if (irc != Z_OK) { errno = zlib_errno_for_rc(irc); return NULL; }
  uLong bound = deflateBound(&s, (uLong)len);
  size_t cap = (size_t)bound > 64u ? (size_t)bound : 64u;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { deflateEnd(&s); errno = ANL_ENOMEM; return NULL; }
  s.next_in = (Bytef *)src;
  s.avail_in = (uInt)len;
  s.next_out = dst;
  s.avail_out = (uInt)(cap > 0xffffffffu ? 0xffffffffu : cap);
  int rc = deflate(&s, Z_FINISH);
  if (rc != Z_STREAM_END) { free(dst); deflateEnd(&s); errno = zlib_errno_for_rc(rc); return NULL; }
  *outlen = (int64_t)s.total_out;
  deflateEnd(&s);
  errno = 0;
  return dst;
}

unsigned char *anl_gzip_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen) {
  if (outlen) *outlen = -1;
  int pe = zlib_provider_errno();
  if (pe != 0) { errno = pe; return NULL; }
  if (!in || len <= 0 || max_out <= 0 || !outlen) { errno = ANL_EINVAL; return NULL; }
  errno = 0;
  z_stream s;
  memset(&s, 0, sizeof(s));
  int irc = inflateInit2(&s, 15 + 16);
  if (irc != Z_OK) { errno = zlib_errno_for_rc(irc); return NULL; }
  size_t cap = (size_t)len * 4u;
  if (cap < 256u) cap = 256u;
  if (cap > (size_t)max_out) cap = (size_t)max_out;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { inflateEnd(&s); errno = ANL_ENOMEM; return NULL; }
  s.next_in = (Bytef *)in;
  s.avail_in = (uInt)len;
  for (;;) {
    if ((size_t)s.total_out > cap) { free(dst); inflateEnd(&s); errno = ANL_EIO; return NULL; }
    size_t pos = (size_t)s.total_out;
    s.next_out = dst + pos;
    size_t room = cap - pos;
    s.avail_out = (uInt)(room > 0xffffffffu ? 0xffffffffu : room);
    int rc = inflate(&s, Z_NO_FLUSH);
    if (rc == Z_STREAM_END) {
      *outlen = (int64_t)s.total_out;
      inflateEnd(&s);
      errno = 0;
      return dst;
    }
    if (rc != Z_OK && rc != Z_BUF_ERROR) {
      free(dst); inflateEnd(&s); errno = zlib_errno_for_rc(rc); return NULL;
    }
    if (s.avail_out == 0) {
      if (cap >= (size_t)max_out) { free(dst); inflateEnd(&s); errno = ANL_EFBIG; return NULL; }
      size_t ncap = cap * 2u;
      if (ncap < cap || ncap > (size_t)max_out) ncap = (size_t)max_out;
      unsigned char *nd = (unsigned char *)realloc(dst, ncap);
      if (!nd) { free(dst); inflateEnd(&s); errno = ANL_ENOMEM; return NULL; }
      dst = nd; cap = ncap;
      continue;
    }
    if (s.avail_in == 0) { free(dst); inflateEnd(&s); errno = ANL_EINVAL; return NULL; }
  }
}
