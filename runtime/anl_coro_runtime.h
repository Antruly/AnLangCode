#ifndef ANLANG_CORO_RUNTIME_H
#define ANLANG_CORO_RUNTIME_H
void *anl_coro_new(long initial_state, long nslots);
void anl_coro_free(void *h);
long anl_coro_get_state(void *h);
void anl_coro_set_state(void *h, long state);
long anl_coro_slot_get(void *h, long idx);
long anl_coro_slot_set(void *h, long idx, long value);
long anl_coro_get_done(void *h);
void anl_coro_set_done(void *h, long flag);
#endif
