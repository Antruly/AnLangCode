#ifndef ANLANG_SHA256_H
#define ANLANG_SHA256_H

#include <stddef.h>
#include <stdint.h>

typedef struct anl_sha256_ctx {
  uint32_t state[8];
  uint64_t bitlen;
  uint8_t data[64];
  size_t datalen;
} anl_sha256_ctx;

void anl_sha256_init(anl_sha256_ctx *ctx);
void anl_sha256_update(anl_sha256_ctx *ctx, const void *data, size_t len);
void anl_sha256_final_hex(anl_sha256_ctx *ctx, char out[65]);

#endif
