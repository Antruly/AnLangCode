#ifndef ANLANG_CORO_RUNTIME_H
#define ANLANG_CORO_RUNTIME_H
#include <stdint.h>
void *anl_coro_new(int64_t initial_state, int64_t nslots);
void anl_coro_free(void *h);
int64_t anl_coro_get_state(void *h);
void anl_coro_set_state(void *h, int64_t state);
int64_t anl_coro_slot_get(void *h, int64_t idx);
int64_t anl_coro_slot_set(void *h, int64_t idx, int64_t value);
int64_t anl_coro_get_done(void *h);
void anl_coro_set_done(void *h, int64_t flag);
#endif
