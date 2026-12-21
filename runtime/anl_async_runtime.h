#ifndef ANLANG_ASYNC_RUNTIME_H
#define ANLANG_ASYNC_RUNTIME_H
void *anl_async_new(void);
void anl_async_close(void *handle);
long anl_async_add(void *handle, void *net, long events);
long anl_async_remove(void *handle, void *net);
long anl_async_wait(void *handle, long timeout_ms);
long anl_async_ready_handle(void *handle, long index);
long anl_async_ready_events(void *handle, long index);
void *anl_timer_new(long delay_ms, long interval_ms);
int anl_timer_fd(void *h);
long anl_timer_handle_fd(void *h);
long anl_timer_read(void *h);
void anl_timer_close(void *h);
#endif
