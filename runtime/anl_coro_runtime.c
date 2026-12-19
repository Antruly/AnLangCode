#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define ANL_CORO_MAGIC 0x5543524f
#define ANL_CORO_MAX_SLOTS 256

typedef struct anl_coro_handle {
  int magic;
  long state;
  long done;
  long nslots;
  long slots[];
} anl_coro_handle;

static anl_coro_handle *coro_check(void *h) {
  anl_coro_handle *c = (anl_coro_handle *)h;
  if (!c || c->magic != ANL_CORO_MAGIC || c->nslots < 0 || c->nslots > ANL_CORO_MAX_SLOTS) return NULL;
  return c;
}

void *anl_coro_new(long initial_state, long nslots) {
  if (nslots < 0 || nslots > ANL_CORO_MAX_SLOTS) return NULL;
  anl_coro_handle *c = (anl_coro_handle *)calloc(1u, sizeof(*c) + (size_t)nslots * sizeof(long));
  if (!c) return NULL;
  c->magic = ANL_CORO_MAGIC;
  c->state = initial_state;
  c->done = 0;
  c->nslots = nslots;
  return c;
}

void anl_coro_free(void *h) {
  anl_coro_handle *c = (anl_coro_handle *)h;
  if (!c || c->magic != ANL_CORO_MAGIC) return;
  c->magic = 0;
  free(c);
}

long anl_coro_get_state(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? c->state : -1;
}

void anl_coro_set_state(void *h, long state) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->state = state;
}

long anl_coro_slot_get(void *h, long idx) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  return c->slots[idx];
}

long anl_coro_slot_set(void *h, long idx, long value) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  c->slots[idx] = value;
  return 1;
}

long anl_coro_get_done(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? (c->done ? 1 : 0) : 1;
}

void anl_coro_set_done(void *h, long flag) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->done = flag ? 1 : 0;
}
