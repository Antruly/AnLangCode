#ifndef ANLANG_CORO_RUNTIME_H
#define ANLANG_CORO_RUNTIME_H
void *uv_coro_new(long initial_state, long nslots);
void uv_coro_free(void *h);
long uv_coro_get_state(void *h);
void uv_coro_set_state(void *h, long state);
long uv_coro_slot_get(void *h, long idx);
long uv_coro_slot_set(void *h, long idx, long value);
long uv_coro_get_done(void *h);
void uv_coro_set_done(void *h, long flag);
#endif
