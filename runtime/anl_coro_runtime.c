#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define ANL_CORO_MAGIC 0x5543524f
#define ANL_CORO_MAX_SLOTS 256

typedef struct anl_coro_handle {
  int magic;
  int64_t state;
  int64_t done;
  int64_t nslots;
  struct anl_coro_handle *next_live;
  int64_t slots[];
} anl_coro_handle;

/* Thread-local liveness list: forged/stale handles are rejected by pointer
   membership before any dereference, so invalid handles are safe (no crash or
   use-after-free). Valid handles are only used from their owning thread. */
static _Thread_local anl_coro_handle *g_coro_live = NULL;

static anl_coro_handle *coro_check(void *h) {
  if (!h) return NULL;
  for (anl_coro_handle *p = g_coro_live; p != NULL; p = p->next_live) {
    if ((void *)p == h) {
      if (p->magic != ANL_CORO_MAGIC || p->nslots < 0 || p->nslots > ANL_CORO_MAX_SLOTS)
        return NULL;
      return p;
    }
  }
  return NULL;
}

void *anl_coro_new(int64_t initial_state, int64_t nslots) {
  if (nslots < 0 || nslots > ANL_CORO_MAX_SLOTS) return NULL;
  anl_coro_handle *c = (anl_coro_handle *)calloc(1u, sizeof(*c) + (size_t)nslots * sizeof(int64_t));
  if (!c) return NULL;
  c->magic = ANL_CORO_MAGIC;
  c->state = initial_state;
  c->done = 0;
  c->nslots = nslots;
  c->next_live = g_coro_live;
  g_coro_live = c;
  return c;
}

void anl_coro_free(void *h) {
  anl_coro_handle *c = coro_check(h);
  if (!c) return;
  anl_coro_handle **pp = &g_coro_live;
  while (*pp != NULL && *pp != c) pp = &(*pp)->next_live;
  if (*pp != c) return;
  *pp = c->next_live;
  c->next_live = NULL;
  c->magic = 0;
  free(c);
}

int64_t anl_coro_get_state(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? c->state : -1;
}

void anl_coro_set_state(void *h, int64_t state) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->state = state;
}

int64_t anl_coro_slot_get(void *h, int64_t idx) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  return c->slots[idx];
}

int64_t anl_coro_slot_set(void *h, int64_t idx, int64_t value) {
  anl_coro_handle *c = coro_check(h);
  if (!c || idx < 0 || idx >= c->nslots) return 0;
  c->slots[idx] = value;
  return 1;
}

int64_t anl_coro_get_done(void *h) {
  anl_coro_handle *c = coro_check(h);
  return c ? (c->done ? 1 : 0) : 1;
}

void anl_coro_set_done(void *h, int64_t flag) {
  anl_coro_handle *c = coro_check(h);
  if (c) c->done = flag ? 1 : 0;
}
