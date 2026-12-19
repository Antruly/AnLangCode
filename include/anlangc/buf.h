#ifndef ANLANG_BUF_H
#define ANLANG_BUF_H

#include <stdbool.h>
#include <stddef.h>

/* Contiguous byte buffer used by future lexer, parser, and serializer code. */
typedef struct uv_buf {
  unsigned char *data;
  size_t len;
  size_t cap;
} uv_buf;

void uv_buf_init(uv_buf *buf);
void uv_buf_free(uv_buf *buf);

/* Ensure space for len + extra bytes. False means overflow or allocation failure. */
bool uv_buf_reserve(uv_buf *buf, size_t extra);
bool uv_buf_append(uv_buf *buf, const void *data, size_t length);
bool uv_buf_append_byte(uv_buf *buf, unsigned char byte);

#endif
