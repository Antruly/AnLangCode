#ifndef ANLANG_OS_RUNTIME_H
#define ANLANG_OS_RUNTIME_H
#include <stdint.h>

long anl_os_epoll_create(void);
int anl_os_epoll_add(long epfd, long fd, uint32_t events, uint64_t token);
int anl_os_epoll_mod(long epfd, long fd, uint32_t events, uint64_t token);
int anl_os_epoll_del(long epfd, long fd);
long anl_os_epoll_wait(long epfd, long timeout_ms);
uint64_t anl_os_epoll_event_token(uint64_t index);
uint32_t anl_os_epoll_event_events(uint64_t index);
long anl_os_eventfd_create(void);
int anl_os_eventfd_signal(long fd, uint64_t value);
uint64_t anl_os_eventfd_drain(long fd);
int anl_os_fd_close(long fd);
int anl_os_fd_set_nonblock(long fd);
long anl_os_errno(void);
#endif
