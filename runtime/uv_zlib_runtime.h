#ifndef ANLANG_ZLIB_RUNTIME_H
#define ANLANG_ZLIB_RUNTIME_H
unsigned char *uv_zlib_compress(const unsigned char *in, long len, long level, long *outlen);
unsigned char *uv_zlib_decompress(const unsigned char *in, long len, long max_out, long *outlen);
void uv_zlib_free(void *p);
#endif
