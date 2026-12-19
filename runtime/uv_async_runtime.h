#ifndef ANLANG_ASYNC_RUNTIME_H
#define ANLANG_ASYNC_RUNTIME_H
void *uv_async_new(void);
void uv_async_close(void *handle);
long uv_async_add(void *handle, void *net, long events);
long uv_async_remove(void *handle, void *net);
long uv_async_wait(void *handle, long timeout_ms);
long uv_async_ready_handle(void *handle, long index);
long uv_async_ready_events(void *handle, long index);
void *uv_timer_new(long delay_ms, long interval_ms);
int uv_timer_fd(void *h);
long uv_timer_read(void *h);
void uv_timer_close(void *h);
#endif
