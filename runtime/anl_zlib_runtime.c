#include <zlib.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

unsigned char *anl_zlib_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!in || len < 0 || !outlen) return NULL;
  int lvl = (int)level;
  if (lvl < 0) lvl = -1;
  if (lvl > 9) lvl = 9;
  uLong bound = compressBound((uLong)len);
  unsigned char *dst = (unsigned char *)malloc((size_t)bound > 0u ? (size_t)bound : 1u);
  if (!dst) return NULL;
  uLongf dl = bound;
  int rc = compress2(dst, &dl, in, (uLong)len, lvl);
  if (rc != Z_OK) { free(dst); return NULL; }
  *outlen = (int64_t)dl;
  return dst;
}

unsigned char *anl_zlib_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!in || len <= 0 || max_out <= 0 || !outlen) return NULL;
  z_stream s;
  memset(&s, 0, sizeof(s));
  if (inflateInit(&s) != Z_OK) return NULL;
  size_t cap = (size_t)len * 4u;
  if (cap < 256u) cap = 256u;
  if (cap > (size_t)max_out) cap = (size_t)max_out;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { inflateEnd(&s); return NULL; }
  s.next_in = (Bytef *)in;
  s.avail_in = (uInt)len;
  for (;;) {
    if ((size_t)s.total_out > cap) { free(dst); inflateEnd(&s); return NULL; }
    size_t pos = (size_t)s.total_out;
    s.next_out = dst + pos;
    size_t room = cap - pos;
    s.avail_out = (uInt)(room > 0xffffffffu ? 0xffffffffu : room);
    int rc = inflate(&s, Z_NO_FLUSH);
    if (rc == Z_STREAM_END) {
      *outlen = (int64_t)s.total_out;
      inflateEnd(&s);
      return dst;
    }
    if (rc != Z_OK && rc != Z_BUF_ERROR) { free(dst); inflateEnd(&s); return NULL; }
    if (s.avail_out == 0) {
      if (cap >= (size_t)max_out) { free(dst); inflateEnd(&s); return NULL; }
      size_t ncap = cap * 2u;
      if (ncap < cap || ncap > (size_t)max_out) ncap = (size_t)max_out;
      unsigned char *nd = (unsigned char *)realloc(dst, ncap);
      if (!nd) { free(dst); inflateEnd(&s); return NULL; }
      dst = nd; cap = ncap;
      continue;
    }
    if (s.avail_in == 0) { free(dst); inflateEnd(&s); return NULL; }
  }
}

void anl_zlib_free(void *p) { free(p); }

unsigned char *anl_gzip_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!in || len < 0 || !outlen) return NULL;
  int lvl = (int)level;
  if (lvl < 0) lvl = Z_DEFAULT_COMPRESSION;
  if (lvl > 9) lvl = 9;
  z_stream s;
  memset(&s, 0, sizeof(s));
  if (deflateInit2(&s, lvl, Z_DEFLATED, 15 + 16, 8, Z_DEFAULT_STRATEGY) != Z_OK) return NULL;
  uLong bound = deflateBound(&s, (uLong)len);
  size_t cap = (size_t)bound > 64u ? (size_t)bound : 64u;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { deflateEnd(&s); return NULL; }
  s.next_in = (Bytef *)in;
  s.avail_in = (uInt)len;
  s.next_out = dst;
  s.avail_out = (uInt)(cap > 0xffffffffu ? 0xffffffffu : cap);
  int rc = deflate(&s, Z_FINISH);
  if (rc != Z_STREAM_END) { free(dst); deflateEnd(&s); return NULL; }
  *outlen = (int64_t)s.total_out;
  deflateEnd(&s);
  return dst;
}

unsigned char *anl_gzip_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen) {
  if (outlen) *outlen = -1;
  if (!in || len <= 0 || max_out <= 0 || !outlen) return NULL;
  z_stream s;
  memset(&s, 0, sizeof(s));
  if (inflateInit2(&s, 15 + 16) != Z_OK) return NULL;
  size_t cap = (size_t)len * 4u;
  if (cap < 256u) cap = 256u;
  if (cap > (size_t)max_out) cap = (size_t)max_out;
  unsigned char *dst = (unsigned char *)malloc(cap);
  if (!dst) { inflateEnd(&s); return NULL; }
  s.next_in = (Bytef *)in;
  s.avail_in = (uInt)len;
  for (;;) {
    if ((size_t)s.total_out > cap) { free(dst); inflateEnd(&s); return NULL; }
    size_t pos = (size_t)s.total_out;
    s.next_out = dst + pos;
    size_t room = cap - pos;
    s.avail_out = (uInt)(room > 0xffffffffu ? 0xffffffffu : room);
    int rc = inflate(&s, Z_NO_FLUSH);
    if (rc == Z_STREAM_END) { *outlen = (int64_t)s.total_out; inflateEnd(&s); return dst; }
    if (rc != Z_OK && rc != Z_BUF_ERROR) { free(dst); inflateEnd(&s); return NULL; }
    if (s.avail_out == 0) {
      if (cap >= (size_t)max_out) { free(dst); inflateEnd(&s); return NULL; }
      size_t ncap = cap * 2u;
      if (ncap < cap || ncap > (size_t)max_out) ncap = (size_t)max_out;
      unsigned char *nd = (unsigned char *)realloc(dst, ncap);
      if (!nd) { free(dst); inflateEnd(&s); return NULL; }
      dst = nd; cap = ncap;
      continue;
    }
    if (s.avail_in == 0) { free(dst); inflateEnd(&s); return NULL; }
  }
}
