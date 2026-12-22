#ifndef ANLANG_ASYNC_RUNTIME_H
#define ANLANG_ASYNC_RUNTIME_H
#include <stdint.h>
void *anl_async_new(void);
void anl_async_close(void *handle);
int64_t anl_async_add(void *handle, void *net, int64_t events);
int64_t anl_async_remove(void *handle, void *net);
int64_t anl_async_wait(void *handle, int64_t timeout_ms);
int64_t anl_async_ready_handle(void *handle, int64_t index);
int64_t anl_async_ready_events(void *handle, int64_t index);
/* Cross-thread wake/stop handles bound to a loop. Wake handles live in a
   process-global bounded generation table (256 slots) and are safe to use
   from any thread; loop handles remain thread-local (in the interpreter the
   logical thread scope set by anl_async_set_scope is part of the lookup). */
void *anl_async_wake_new(void *loop_handle);
int64_t anl_async_wake(void *wake_handle);
int64_t anl_async_stop(void *wake_handle);
int64_t anl_async_stopped(void *wake_handle);
int64_t anl_async_wake_close(void *wake_handle);
void anl_async_set_scope(uint64_t scope);
uint64_t anl_async_current_scope(void);
void anl_async_release_scope(uint64_t scope);
void *anl_timer_new(int64_t delay_ms, int64_t interval_ms);
int anl_timer_fd(void *h);
int64_t anl_timer_handle_fd(void *h);
int64_t anl_timer_read(void *h);
void anl_timer_close(void *h);
#endif
