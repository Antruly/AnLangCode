#ifndef ANLANG_ZLIB_RUNTIME_H
#define ANLANG_ZLIB_RUNTIME_H
#include <stdint.h>
unsigned char *anl_zlib_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen);
unsigned char *anl_zlib_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen);
unsigned char *anl_gzip_compress(const unsigned char *in, int64_t len, int64_t level, int64_t *outlen);
unsigned char *anl_gzip_decompress(const unsigned char *in, int64_t len, int64_t max_out, int64_t *outlen);
void anl_zlib_free(void *p);
#endif
