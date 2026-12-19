#ifndef ANLANG_BUF_H
#define ANLANG_BUF_H

#include <stdbool.h>
#include <stddef.h>

/* Contiguous byte buffer used by future lexer, parser, and serializer code. */
typedef struct anl_buf {
  unsigned char *data;
  size_t len;
  size_t cap;
} anl_buf;

void anl_buf_init(anl_buf *buf);
void anl_buf_free(anl_buf *buf);

/* Ensure space for len + extra bytes. False means overflow or allocation failure. */
bool anl_buf_reserve(anl_buf *buf, size_t extra);
bool anl_buf_append(anl_buf *buf, const void *data, size_t length);
bool anl_buf_append_byte(anl_buf *buf, unsigned char byte);

#endif
