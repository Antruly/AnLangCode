#include "anlangc/buf.h"
#include "anlangc/checked.h"

#include <stdlib.h>
#include <string.h>

#define ANL_BUF_INITIAL_CAPACITY ((size_t)64)

void anl_buf_init(anl_buf *buf) {
  if (buf == NULL) {
    return;
  }
  buf->data = NULL;
  buf->len = 0;
  buf->cap = 0;
}

void anl_buf_free(anl_buf *buf) {
  if (buf == NULL) {
    return;
  }
  free(buf->data);
  buf->data = NULL;
  buf->len = 0;
  buf->cap = 0;
}

bool anl_buf_reserve(anl_buf *buf, size_t extra) {
  if (buf == NULL) {
    return false;
  }
  size_t needed = 0;
  if (!anl_size_add(buf->len, extra, &needed)) {
    return false;
  }
  if (needed <= buf->cap) {
    return true;
  }

  size_t new_cap = buf->cap == 0 ? ANL_BUF_INITIAL_CAPACITY : buf->cap;
  while (new_cap < needed) {
    size_t doubled = 0;
    if (!anl_size_mul(new_cap, 2, &doubled)) {
      new_cap = needed;
      break;
    }
    new_cap = doubled;
  }

  unsigned char *data = (unsigned char *)realloc(buf->data, new_cap);
  if (data == NULL) {
    return false;
  }
  buf->data = data;
  buf->cap = new_cap;
  return true;
}

bool anl_buf_append(anl_buf *buf, const void *data, size_t length) {
  if (buf == NULL) {
    return false;
  }
  if (length == 0) {
    return true;
  }
  if (data == NULL || !anl_buf_reserve(buf, length)) {
    return false;
  }
  memcpy(buf->data + buf->len, data, length);
  buf->len += length;
  return true;
}

bool anl_buf_append_byte(anl_buf *buf, unsigned char byte) {
  return anl_buf_append(buf, &byte, 1);
}
