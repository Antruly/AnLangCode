#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define UV_CORO_MAGIC 0x5543524f
#define UV_CORO_MAX_SLOTS 256

typedef struct uv_coro_handle {
  int magic;
  long state;
  long done;
  long nslots;
  long slots[];
} uv_coro_handle;

static uv_coro_handle *coro_check(void *h) {
  uv_coro_handle *c = (uv_coro_handle *)h;
  if (!c || c->magic != UV_CORO_MAGIC || c->nslots < 0 || c->nslots > UV_CORO_MAX_SLOTS) return NULL;
  return c;
}

void *uv_coro_new(long initial_state, long nslots) {
  if (nslots < 0 || nslots > UV_CORO_MAX_SLOTS) return NULL;
  uv_coro_handle *c = (uv_coro_handle *)calloc(1u, sizeof(*c) + (size_t)nslots * sizeof(long));
  if (!c) return NULL;
  c->magic = UV_CORO_MAGIC;
  c->state = initial_state;
  c->done = 0;
  c->nslots = nslots;
  return c;
}

void uv_coro_free(void *h) {
  uv_coro_handle *c = (uv_coro_handle *)h;
  if (!c || c->magic != UV_CORO_MAGIC) return;
  c->magic = 0;
  free(c);
}

long uv_coro_get_state(void *h) {
  uv_coro_handle *c = coro_check(h);
  return c ? c->state : -1;
}

void uv_coro_set_state(void *h, long state) {
  uv_coro_handle *c = coro_check(h);
  if (c) c->state = state;
}

long uv_coro_slot_get(void *h, long idx) {
  uv_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  return c->slots[idx];
}

long uv_coro_slot_set(void *h, long idx, long value) {
  uv_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  c->slots[idx] = value;
  return 1;
}

long uv_coro_get_done(void *h) {
  uv_coro_handle *c = coro_check(h);
  return c ? (c->done ? 1 : 0) : 1;
}

void uv_coro_set_done(void *h, long flag) {
  uv_coro_handle *c = coro_check(h);
  if (c) c->done = flag ? 1 : 0;
}
