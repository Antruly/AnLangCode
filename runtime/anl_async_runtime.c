#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <limits.h>
#ifdef __linux__
#include <sys/epoll.h>
#include <unistd.h>
#include <sys/timerfd.h>
#endif
#include "anl_net_runtime.h"

#define ANL_ASYNC_MAGIC 0x55415359
#define ANL_ASYNC_MAX_READY 64

typedef struct anl_async_event { void *net; unsigned events; } anl_async_event;
typedef struct anl_timer_handle {
  int fd;
  int magic;
} anl_timer_handle;
#define ANL_TIMER_MAGIC 0x5554494d

static anl_timer_handle *timer_check(void *h) {
  anl_timer_handle *t = (anl_timer_handle *)h;
  if (!t || t->magic != ANL_TIMER_MAGIC || t->fd < 0) return NULL;
  return t;
}

int anl_timer_fd(void *h) {
  anl_timer_handle *t = timer_check(h);
  return t ? t->fd : -1;
}

void *anl_timer_new(long delay_ms, long interval_ms) {
#ifdef __linux__
  if (delay_ms < 0) delay_ms = 0;
  if (interval_ms < 0) interval_ms = 0;
  int fd = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK | TFD_CLOEXEC);
  if (fd < 0) return NULL;
  struct itimerspec its;
  memset(&its, 0, sizeof(its));
  its.it_value.tv_sec = delay_ms / 1000;
  its.it_value.tv_nsec = (delay_ms % 1000) * 1000000L;
  if (delay_ms == 0) its.it_value.tv_nsec = 1000000L;
  if (interval_ms > 0) {
    its.it_interval.tv_sec = interval_ms / 1000;
    its.it_interval.tv_nsec = (interval_ms % 1000) * 1000000L;
  }
  if (timerfd_settime(fd, 0, &its, NULL) != 0) { close(fd); return NULL; }
  anl_timer_handle *t = (anl_timer_handle *)malloc(sizeof(*t));
  if (!t) { close(fd); return NULL; }
  t->fd = fd; t->magic = ANL_TIMER_MAGIC;
  return t;
#else
  (void)delay_ms; (void)interval_ms; return NULL;
#endif
}

long anl_timer_read(void *h) {
  anl_timer_handle *t = timer_check(h);
  if (!t) return -1;
#ifdef __linux__
  uint64_t v = 0;
  ssize_t n;
  do { n = read(t->fd, &v, sizeof(v)); } while (n < 0 && errno == EINTR);
  if (n != (ssize_t)sizeof(v)) return 0;
  return v > (uint64_t)LONG_MAX ? LONG_MAX : (long)v;
#else
  return -1;
#endif
}

void anl_timer_close(void *h) {
  anl_timer_handle *t = (anl_timer_handle *)h;
  if (!t || t->magic != ANL_TIMER_MAGIC) return;
  t->magic = 0;
  if (t->fd >= 0) close(t->fd);
  t->fd = -1;
  free(t);
}

typedef struct anl_async_loop {
  int epfd;
  int magic;
  int count;
  anl_async_event ready[ANL_ASYNC_MAX_READY];
} anl_async_loop;

static anl_async_loop *async_check(void *h) {
  anl_async_loop *l = (anl_async_loop *)h;
  if (!l || l->magic != ANL_ASYNC_MAGIC || l->epfd < 0) return NULL;
  return l;
}

void *anl_async_new(void) {
#ifdef __linux__
  int ep = epoll_create1(EPOLL_CLOEXEC);
  if (ep < 0) return NULL;
  anl_async_loop *l = (anl_async_loop *)malloc(sizeof(*l));
  if (!l) { close(ep); return NULL; }
  l->epfd = ep; l->magic = ANL_ASYNC_MAGIC; l->count = 0;
  return l;
#else
  return NULL;
#endif
}

void anl_async_close(void *handle) {
  anl_async_loop *l = (anl_async_loop *)handle;
  if (!l || l->magic != ANL_ASYNC_MAGIC) return;
  l->magic = 0;
#ifdef __linux__
  if (l->epfd >= 0) close(l->epfd);
#endif
  l->epfd = -1;
  free(l);
}

long anl_async_add(void *handle, void *net, long events) {
  anl_async_loop *l = async_check(handle);
  int fd = anl_net_fd(net);
  if (fd < 0) fd = anl_timer_fd(net);
  if (!l || fd < 0) return 0;
#ifdef __linux__
  struct epoll_event ev;
  memset(&ev, 0, sizeof(ev));
  if (events & 1) ev.events |= EPOLLIN;
  if (events & 2) ev.events |= EPOLLOUT;
  ev.events |= EPOLLRDHUP;
  ev.data.ptr = net;
  return epoll_ctl(l->epfd, EPOLL_CTL_ADD, fd, &ev) == 0 ? 1 : 0;
#else
  (void)events; return 0;
#endif
}

long anl_async_remove(void *handle, void *net) {
  anl_async_loop *l = async_check(handle);
  int fd = anl_net_fd(net);
  if (fd < 0) fd = anl_timer_fd(net);
  if (!l || fd < 0) return 0;
#ifdef __linux__
  return epoll_ctl(l->epfd, EPOLL_CTL_DEL, fd, NULL) == 0 ? 1 : 0;
#else
  return 0;
#endif
}

long anl_async_wait(void *handle, long timeout_ms) {
  anl_async_loop *l = async_check(handle);
  if (!l) return -1;
#ifdef __linux__
  struct epoll_event evs[ANL_ASYNC_MAX_READY];
  int timeout = timeout_ms < 0 ? -1 : (timeout_ms > 1000000 ? 1000000 : (int)timeout_ms);
  int n;
  do { n = epoll_wait(l->epfd, evs, ANL_ASYNC_MAX_READY, timeout); } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  l->count = n;
  for (int i = 0; i < n; ++i) {
    l->ready[i].net = evs[i].data.ptr;
    unsigned out = 0;
    if (evs[i].events & (EPOLLIN | EPOLLHUP | EPOLLRDHUP | EPOLLERR)) out |= 1u;
    if (evs[i].events & EPOLLOUT) out |= 2u;
    l->ready[i].events = out;
  }
  return (long)n;
#else
  (void)timeout_ms; return -1;
#endif
}

long anl_async_ready_handle(void *handle, long index) {
  anl_async_loop *l = async_check(handle);
  if (!l || index < 0 || index >= l->count) return 0;
  return (long)(intptr_t)l->ready[index].net;
}

long anl_async_ready_events(void *handle, long index) {
  anl_async_loop *l = async_check(handle);
  if (!l || index < 0 || index >= l->count) return 0;
  return (long)l->ready[index].events;
}
