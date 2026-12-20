#include "anl_os_runtime.h"

#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __linux__
#include <fcntl.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <unistd.h>
#endif

#define ANL_OS_MAX_READY 64

typedef struct anl_os_ready_event {
  uint32_t events;
  uint64_t token;
} anl_os_ready_event;

static _Thread_local anl_os_ready_event anl_os_ready[ANL_OS_MAX_READY];
static _Thread_local uint64_t anl_os_ready_count = 0;

#ifdef __linux__
static uint32_t os_events_to_epoll(uint32_t events) {
  uint32_t out = 0;
  if ((events & 1u) != 0u) out |= (uint32_t)EPOLLIN;
  if ((events & 2u) != 0u) out |= (uint32_t)EPOLLOUT;
  return out;
}

static uint32_t os_events_from_epoll(uint32_t events) {
  uint32_t out = 0;
  if ((events & (uint32_t)EPOLLIN) != 0u) out |= 1u;
  if ((events & (uint32_t)EPOLLOUT) != 0u) out |= 2u;
  if ((events & ((uint32_t)EPOLLERR | (uint32_t)EPOLLHUP |
                 (uint32_t)EPOLLRDHUP)) != 0u) out |= 4u;
  return out;
}

static int os_epoll_ctl(long epfd, long fd, int op, uint32_t events,
                        uint64_t token) {
  if (epfd < 0 || fd < 0) {
    errno = EBADF;
    return 0;
  }
  struct epoll_event ev;
  memset(&ev, 0, sizeof(ev));
  ev.events = os_events_to_epoll(events);
  ev.data.u64 = token;
  if (op == EPOLL_CTL_DEL) {
    return epoll_ctl((int)epfd, op, (int)fd, NULL) == 0 ? 1 : 0;
  }
  return epoll_ctl((int)epfd, op, (int)fd, &ev) == 0 ? 1 : 0;
}
#endif

long anl_os_epoll_create(void) {
#ifdef __linux__
  int fd = epoll_create1(EPOLL_CLOEXEC);
  return (long)fd;
#else
  errno = ENOSYS;
  return -1;
#endif
}

int anl_os_epoll_add(long epfd, long fd, uint32_t events, uint64_t token) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_ADD, events, token);
#else
  (void)epfd;
  (void)fd;
  (void)events;
  (void)token;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_epoll_mod(long epfd, long fd, uint32_t events, uint64_t token) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_MOD, events, token);
#else
  (void)epfd;
  (void)fd;
  (void)events;
  (void)token;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_epoll_del(long epfd, long fd) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_DEL, 0u, 0u);
#else
  (void)epfd;
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_epoll_wait(long epfd, long timeout_ms) {
#ifdef __linux__
  if (epfd < 0) {
    errno = EBADF;
    return -1;
  }
  anl_os_ready_count = 0;
  int timeout;
  if (timeout_ms < 0) {
    timeout = -1;
  } else if (timeout_ms > (long)INT_MAX) {
    timeout = INT_MAX;
  } else {
    timeout = (int)timeout_ms;
  }
  struct epoll_event evs[ANL_OS_MAX_READY];
  int n;
  do {
    n = epoll_wait((int)epfd, evs, ANL_OS_MAX_READY, timeout);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  if (n > ANL_OS_MAX_READY) n = ANL_OS_MAX_READY;
  anl_os_ready_count = (uint64_t)n;
  for (int i = 0; i < n; ++i) {
    anl_os_ready[i].token = evs[i].data.u64;
    anl_os_ready[i].events = os_events_from_epoll(evs[i].events);
  }
  return (long)n;
#else
  (void)epfd;
  (void)timeout_ms;
  anl_os_ready_count = 0;
  errno = ENOSYS;
  return -1;
#endif
}

uint64_t anl_os_epoll_event_token(uint64_t index) {
  if (index >= anl_os_ready_count) return 0;
  return anl_os_ready[(size_t)index].token;
}

uint32_t anl_os_epoll_event_events(uint64_t index) {
  if (index >= anl_os_ready_count) return 0;
  return anl_os_ready[(size_t)index].events;
}

long anl_os_eventfd_create(void) {
#ifdef __linux__
  int fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
  return (long)fd;
#else
  errno = ENOSYS;
  return -1;
#endif
}

int anl_os_eventfd_signal(long fd, uint64_t value) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  if (value == 0) {
    errno = EINVAL;
    return 0;
  }
  uint64_t v = value;
  ssize_t n;
  do {
    n = write((int)fd, &v, sizeof(v));
  } while (n < 0 && errno == EINTR);
  return n == (ssize_t)sizeof(v) ? 1 : 0;
#else
  (void)fd;
  (void)value;
  errno = ENOSYS;
  return 0;
#endif
}

uint64_t anl_os_eventfd_drain(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  uint64_t v = 0;
  ssize_t n;
  do {
    n = read((int)fd, &v, sizeof(v));
  } while (n < 0 && errno == EINTR);
  if (n != (ssize_t)sizeof(v)) return 0;
  return v;
#else
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_fd_close(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  return close((int)fd) == 0 ? 1 : 0;
#else
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_fd_set_nonblock(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  int flags = fcntl((int)fd, F_GETFL, 0);
  if (flags < 0) return 0;
  return fcntl((int)fd, F_SETFL, flags | O_NONBLOCK) == 0 ? 1 : 0;
#else
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_errno(void) {
  return (long)errno;
}
