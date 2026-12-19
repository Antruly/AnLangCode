#ifndef ANLANG_ZLIB_RUNTIME_H
#define ANLANG_ZLIB_RUNTIME_H
unsigned char *anl_zlib_compress(const unsigned char *in, long len, long level, long *outlen);
unsigned char *anl_zlib_decompress(const unsigned char *in, long len, long max_out, long *outlen);
unsigned char *anl_gzip_compress(const unsigned char *in, long len, long level, long *outlen);
unsigned char *anl_gzip_decompress(const unsigned char *in, long len, long max_out, long *outlen);
void anl_zlib_free(void *p);
#endif
