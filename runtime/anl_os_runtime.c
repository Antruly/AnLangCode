#include "anl_os_runtime.h"

#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0600
#endif
/* Windows CI note: link ws2_32.lib (Winsock error codes) in addition to the
   default kernel32 library. winsock2.h must precede windows.h. */
#include "anl_win32.h"
#include <mswsock.h>
#include <stdlib.h>
#include <string.h>
#define OS_ENOSYS ANL_ENOSYS
#else
#define OS_ENOSYS ENOSYS
#define ANL_EBADF EBADF
#define ANL_EINVAL EINVAL
#define ANL_EMFILE EMFILE
#define ANL_EFAULT EFAULT
#endif
#ifdef __linux__
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>
#endif
#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || \
    defined(__NetBSD__) || defined(__DragonFly__)
#include <fcntl.h>
#include <sys/event.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>
#endif

#define ANL_OS_MAX_READY 64
#define ANL_OS_MAX_IO 16777216L
#define ANL_OS_PATH_MAX 4096L
#define ANL_OS_IP_MAX 63L

static pthread_mutex_t g_os_table_lock = PTHREAD_MUTEX_INITIALIZER;

typedef struct anl_os_ready_event {
  uint32_t events;
  uint64_t token;
} anl_os_ready_event;

static _Thread_local anl_os_ready_event anl_os_ready[ANL_OS_MAX_READY];
static _Thread_local uint64_t anl_os_ready_count = 0;
static _Thread_local int64_t anl_pipe_write_fd = -1;
static _Thread_local char anl_os_recvfrom_ip[16];
static _Thread_local int64_t anl_os_recvfrom_port = -1;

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

static int os_epoll_ctl(int64_t epfd, int64_t fd, int op, uint32_t events,
                        uint64_t token) {
  if (epfd < 0 || fd < 0) {
    errno = ANL_EBADF;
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

int64_t anl_os_epoll_create(void) {
#ifdef __linux__
  int fd = epoll_create1(EPOLL_CLOEXEC);
  return (int64_t)fd;
#else
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_epoll_add(int64_t epfd, int64_t fd, uint32_t events, uint64_t token) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_ADD, events, token);
#else
  (void)epfd;
  (void)fd;
  (void)events;
  (void)token;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_epoll_mod(int64_t epfd, int64_t fd, uint32_t events, uint64_t token) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_MOD, events, token);
#else
  (void)epfd;
  (void)fd;
  (void)events;
  (void)token;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_epoll_del(int64_t epfd, int64_t fd) {
#ifdef __linux__
  return os_epoll_ctl(epfd, fd, EPOLL_CTL_DEL, 0u, 0u);
#else
  (void)epfd;
  (void)fd;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_epoll_wait(int64_t epfd, int64_t timeout_ms) {
#ifdef __linux__
  if (epfd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_os_ready_count = 0;
  int timeout;
  if (timeout_ms < 0) {
    timeout = -1;
  } else if (timeout_ms > (int64_t)INT_MAX) {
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
  return (int64_t)n;
#else
  (void)epfd;
  (void)timeout_ms;
  anl_os_ready_count = 0;
  errno = OS_ENOSYS;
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

#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || \
    defined(__NetBSD__) || defined(__DragonFly__)
#define ANL_KQUEUE_MAX_HANDLES 64
#define ANL_KQUEUE_MAX_READY 64

typedef struct anl_kqueue_slot {
  int fd;
  uint32_t gen;
  int in_use;
} anl_kqueue_slot;

typedef struct anl_kqueue_ready_event {
  uint64_t token;
  int32_t filter;
  uint32_t flags;
  int64_t data;
} anl_kqueue_ready_event;

static anl_kqueue_slot anl_kqueue_slots[ANL_KQUEUE_MAX_HANDLES];
static _Thread_local anl_kqueue_ready_event
    anl_kqueue_ready[ANL_KQUEUE_MAX_READY];
static _Thread_local uint64_t anl_kqueue_ready_count = 0;

static int64_t os_kqueue_encode(const anl_kqueue_slot *slot, size_t index) {
  uint32_t gen = slot->gen != 0u ? slot->gen : 1u;
  uint64_t h = ((uint64_t)gen << 32) | (uint64_t)(index + 1u);
  return (int64_t)h;
}

static anl_kqueue_slot *os_kqueue_get(int64_t handle) {
  if (handle <= 0) {
    errno = ANL_EBADF;
    return NULL;
  }
  uint64_t u = (uint64_t)handle;
  uint32_t low = (uint32_t)(u & 0xffffffffu);
  uint32_t gen = (uint32_t)(u >> 32);
  if (low == 0u || low > (uint32_t)ANL_KQUEUE_MAX_HANDLES) {
    errno = ANL_EBADF;
    return NULL;
  }
  size_t index = (size_t)(low - 1u);
  anl_kqueue_slot *slot = &anl_kqueue_slots[index];
  if (slot->in_use == 0 || slot->gen != gen) {
    errno = ANL_EBADF;
    return NULL;
  }
  return slot;
}

static int os_kqueue_filter_ok(int32_t filter) {
  return filter == (int32_t)EVFILT_READ ||
         filter == (int32_t)EVFILT_WRITE ||
         filter == (int32_t)EVFILT_TIMER ||
         filter == (int32_t)EVFILT_USER;
}

static int64_t os_kqueue_monotonic_ns(void) {
  struct timespec ts;
  ts.tv_sec = 0;
  ts.tv_nsec = 0;
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
  return (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
}

static int os_kqueue_change(int kq, struct kevent *ch) {
  struct timespec zero_ts;
  zero_ts.tv_sec = 0;
  zero_ts.tv_nsec = 0;
  int r = kevent(kq, ch, 1, NULL, 0, &zero_ts);
  return r == 0 ? 1 : 0;
}

int64_t anl_os_kqueue_create(void) {
  size_t slot_index = 0u;
  int found = 0;
  for (size_t i = 0; i < (size_t)ANL_KQUEUE_MAX_HANDLES; ++i) {
    if (anl_kqueue_slots[i].in_use == 0) {
      slot_index = i;
      found = 1;
      break;
    }
  }
  if (!found) {
    errno = ANL_EMFILE;
    return -1;
  }
  int fd = kqueue();
  if (fd < 0) return -1;
  if (fcntl(fd, F_SETFD, FD_CLOEXEC) < 0) {
    int saved = errno;
    (void)close(fd);
    errno = saved;
    return -1;
  }
  anl_kqueue_slot *slot = &anl_kqueue_slots[slot_index];
  if (slot->gen == 0u || slot->gen >= 0x7fffu) slot->gen = 1u;
  slot->fd = fd;
  slot->in_use = 1;
  return (int64_t)os_kqueue_encode(slot, slot_index);
}

int anl_os_kqueue_close(int64_t handle) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return 0;
  int fd = slot->fd;
  int rc = fd >= 0 ? close(fd) : 0;
  int saved = errno;
  slot->fd = -1;
  slot->in_use = 0;
  uint32_t gen = slot->gen;
  ++gen;
  if (gen == 0u || gen >= 0x7fffu) gen = 1u;
  slot->gen = gen;
  if (rc < 0) {
    errno = saved;
    return 0;
  }
  return 1;
}

int anl_os_kqueue_add(int64_t handle, int64_t fd, int32_t filter, uint32_t flags,
                      uint32_t fflags, int64_t data, uint64_t token) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return 0;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (!os_kqueue_filter_ok(filter)) {
    errno = ANL_EINVAL;
    return 0;
  }
  uint32_t allowed = (uint32_t)(EV_ADD | EV_ENABLE | EV_DISABLE |
                                EV_ONESHOT | EV_CLEAR | EV_RECEIPT);
  if (flags == 0u || (flags & ~allowed) != 0u) {
    errno = ANL_EINVAL;
    return 0;
  }
  struct kevent ch;
  EV_SET(&ch, (uintptr_t)fd, (int16_t)filter, (uint16_t)flags, fflags,
         (intptr_t)data, (void *)(uintptr_t)token);
  if ((flags & (uint32_t)EV_RECEIPT) != 0u) {
    struct kevent receipt;
    struct timespec zero_ts;
    zero_ts.tv_sec = 0;
    zero_ts.tv_nsec = 0;
    int n = kevent(slot->fd, &ch, 1, &receipt, 1, &zero_ts);
    if (n < 0) return 0;
    if (n == 1 && (receipt.flags & EV_ERROR) != 0) {
      int err = (int)receipt.data;
      if (err != 0) {
        errno = err;
        return 0;
      }
    }
    return 1;
  }
  return os_kqueue_change(slot->fd, &ch);
}

int anl_os_kqueue_remove(int64_t handle, int64_t fd, int32_t filter) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return 0;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (!os_kqueue_filter_ok(filter)) {
    errno = ANL_EINVAL;
    return 0;
  }
  struct kevent ch;
  EV_SET(&ch, (uintptr_t)fd, (int16_t)filter, (uint16_t)EV_DELETE, 0u, 0,
         NULL);
  return os_kqueue_change(slot->fd, &ch);
}

int64_t anl_os_kqueue_wait(int64_t handle, uint32_t cap, int64_t timeout_ms) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return -1;
  if (timeout_ms < -1) {
    errno = ANL_EINVAL;
    return -1;
  }
  anl_kqueue_ready_count = 0u;
  uint32_t want = cap > (uint32_t)ANL_KQUEUE_MAX_READY
                      ? (uint32_t)ANL_KQUEUE_MAX_READY
                      : cap;
  if (want == 0u) return 0;
  struct timespec ts;
  ts.tv_sec = 0;
  ts.tv_nsec = 0;
  struct timespec *tsp = NULL;
  int bounded = 0;
  int64_t deadline_ns = 0;
  if (timeout_ms == 0) {
    tsp = &ts;
  } else if (timeout_ms > 0) {
    int64_t add_ns =
        timeout_ms > (INT64_MAX / 1000000LL)
            ? INT64_MAX
            : (int64_t)timeout_ms * 1000000LL;
    deadline_ns = os_kqueue_monotonic_ns() + add_ns;
    bounded = 1;
    tsp = &ts;
  }
  struct kevent evs[ANL_KQUEUE_MAX_READY];
  int n;
  for (;;) {
    if (bounded) {
      int64_t rem = deadline_ns - os_kqueue_monotonic_ns();
      if (rem < 0) rem = 0;
      ts.tv_sec = (time_t)(rem / 1000000000LL);
      ts.tv_nsec = (int64_t)(rem % 1000000000LL);
    }
    n = kevent(slot->fd, NULL, 0, evs, (int)want, tsp);
    if (n >= 0) break;
    if (errno != EINTR) return -1;
  }
  if (n > (int)want) n = (int)want;
  anl_kqueue_ready_count = (uint64_t)n;
  for (int i = 0; i < n; ++i) {
    anl_kqueue_ready[i].token = (uint64_t)(uintptr_t)evs[i].udata;
    anl_kqueue_ready[i].filter = (int32_t)evs[i].filter;
    anl_kqueue_ready[i].flags = (uint32_t)evs[i].flags;
    anl_kqueue_ready[i].data = (int64_t)evs[i].data;
  }
  return (int64_t)n;
}

uint64_t anl_os_kqueue_event_token(uint64_t index) {
  if (index >= anl_kqueue_ready_count) return 0u;
  return anl_kqueue_ready[(size_t)index].token;
}

int32_t anl_os_kqueue_event_filter(uint64_t index) {
  if (index >= anl_kqueue_ready_count) return 0;
  return anl_kqueue_ready[(size_t)index].filter;
}

uint32_t anl_os_kqueue_event_flags(uint64_t index) {
  if (index >= anl_kqueue_ready_count) return 0u;
  return anl_kqueue_ready[(size_t)index].flags;
}

int64_t anl_os_kqueue_event_data(uint64_t index) {
  if (index >= anl_kqueue_ready_count) return 0;
  return anl_kqueue_ready[(size_t)index].data;
}

int anl_os_kqueue_timer_set(int64_t handle, uint64_t token, int64_t timeout_ms,
                            int64_t interval_ms) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return 0;
  if (timeout_ms < 0 || interval_ms < 0) {
    errno = ANL_EINVAL;
    return 0;
  }
  uint32_t fflags = (uint32_t)NOTE_MSECONDS;
  fflags |= (uint32_t)(interval_ms == 0 ? NOTE_ONESHOT : NOTE_PERIODIC);
  struct kevent ch;
  EV_SET(&ch, (uintptr_t)token, (int16_t)EVFILT_TIMER, (uint16_t)EV_ADD,
         fflags, (intptr_t)timeout_ms, (void *)(uintptr_t)token);
  return os_kqueue_change(slot->fd, &ch);
}

int anl_os_kqueue_user_trigger(int64_t handle, uint64_t token) {
  anl_kqueue_slot *slot = os_kqueue_get(handle);
  if (slot == NULL) return 0;
  struct kevent ch;
  EV_SET(&ch, (uintptr_t)token, (int16_t)EVFILT_USER, (uint16_t)EV_ADD,
         (uint32_t)NOTE_TRIGGER, 0, (void *)(uintptr_t)token);
  return os_kqueue_change(slot->fd, &ch);
}
#else
int64_t anl_os_kqueue_create(void) {
  errno = OS_ENOSYS;
  return -1;
}

int anl_os_kqueue_close(int64_t handle) {
  (void)handle;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_kqueue_add(int64_t handle, int64_t fd, int32_t filter, uint32_t flags,
                      uint32_t fflags, int64_t data, uint64_t token) {
  (void)handle;
  (void)fd;
  (void)filter;
  (void)flags;
  (void)fflags;
  (void)data;
  (void)token;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_kqueue_remove(int64_t handle, int64_t fd, int32_t filter) {
  (void)handle;
  (void)fd;
  (void)filter;
  errno = OS_ENOSYS;
  return 0;
}

int64_t anl_os_kqueue_wait(int64_t handle, uint32_t cap, int64_t timeout_ms) {
  (void)handle;
  (void)cap;
  (void)timeout_ms;
  errno = OS_ENOSYS;
  return -1;
}

uint64_t anl_os_kqueue_event_token(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

int32_t anl_os_kqueue_event_filter(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0;
}

uint32_t anl_os_kqueue_event_flags(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

int64_t anl_os_kqueue_event_data(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_kqueue_timer_set(int64_t handle, uint64_t token, int64_t timeout_ms,
                            int64_t interval_ms) {
  (void)handle;
  (void)token;
  (void)timeout_ms;
  (void)interval_ms;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_kqueue_user_trigger(int64_t handle, uint64_t token) {
  (void)handle;
  (void)token;
  errno = OS_ENOSYS;
  return 0;
}
#endif

#ifdef _WIN32
/* IOCP completion-port primitive surface (Windows only; the real path is not
   verified on Linux hosts). All Windows headers and calls stay inside this
   guard; other platforms compile the ENOSYS stubs below. */

#define ANL_OS_IOCP_MAX_HANDLES 64
#define ANL_OS_IOCP_MAX_READY 64
#define ANL_OS_IOCP_MAX_REQUESTS 256
#define ANL_OS_IOCP_REQ_RECV 1u
#define ANL_OS_IOCP_REQ_SEND 2u
#define ANL_OS_IOCP_REQ_ACCEPT 3u
#define ANL_OS_IOCP_REQ_CONNECT 4u
#define ANL_OS_WIN_MAX_HANDLES 64
#define ANL_OS_WIN_HANDLE_FILE 1u
#define ANL_OS_WIN_HANDLE_SOCKET 2u

typedef struct anl_win_handle_slot {
  HANDLE sys;
  uint32_t gen;
  uint32_t kind;
  uint32_t fdflags; /* bit0 = close-on-exec, bit1 = non-blocking */
  int in_use;
} anl_win_handle_slot;

typedef struct anl_iocp_slot {
  HANDLE port;
  uint32_t gen;
  int in_use;
} anl_iocp_slot;

typedef struct anl_iocp_ready_event {
  uint64_t key;
  uint64_t bytes;
  uint64_t status;
  uint64_t token;
  int64_t fd;
  char *data;
  size_t data_len;
} anl_iocp_ready_event;

typedef struct anl_iocp_request {
  OVERLAPPED ov;
  WSABUF wsabuf;
  char *data;
  size_t data_len;
  uint32_t kind;
  uint32_t gen;
  uint64_t token;
  SOCKET sock;
  SOCKET listen_sock;
  struct sockaddr_in addr;
  int in_use;
} anl_iocp_request;

static anl_win_handle_slot anl_win_handle_slots[ANL_OS_WIN_MAX_HANDLES];
static anl_iocp_slot anl_iocp_slots[ANL_OS_IOCP_MAX_HANDLES];
static anl_iocp_request anl_iocp_requests[ANL_OS_IOCP_MAX_REQUESTS];
static LPFN_ACCEPTEX anl_iocp_acceptex_fn = NULL;
static LPFN_CONNECTEX anl_iocp_connectex_fn = NULL;
static _Thread_local anl_iocp_ready_event
    anl_iocp_ready[ANL_OS_IOCP_MAX_READY];
static _Thread_local uint64_t anl_iocp_ready_count = 0;

/* Map GetLastError()/WSAGetLastError()/completion status to AnLang errno
   following docs/OS_BACKENDS.md section 6; unknown codes map to EIO. */
static int os_iocp_map_error(uint64_t code) {
  switch (code) {
    case (uint64_t)WSAEWOULDBLOCK:
      return ANL_EAGAIN;
    case (uint64_t)WSAEINTR:
      return ANL_EINTR;
    case (uint64_t)WSAECONNRESET:
      return ANL_ECONNRESET;
    case (uint64_t)WSAECONNREFUSED:
      return ANL_ECONNREFUSED;
    case (uint64_t)WSAETIMEDOUT:
      return ANL_ETIMEDOUT;
    case (uint64_t)WSAEADDRINUSE:
      return ANL_EADDRINUSE;
    case (uint64_t)WSAEADDRNOTAVAIL:
      return ANL_EADDRNOTAVAIL;
    case (uint64_t)WSAENOTSOCK:
    case (uint64_t)WSAEBADF:
      return ANL_EBADF;
    case (uint64_t)WSAEINVAL:
      return ANL_EINVAL;
    case (uint64_t)WSAENOBUFS:
      return ANL_ENOBUFS;
    case (uint64_t)WSAEMSGSIZE:
      return ANL_EMSGSIZE;
    case (uint64_t)WSAESHUTDOWN:
      return ANL_EPIPE;
    case (uint64_t)WSAECONNABORTED:
      return ANL_ECONNABORTED;
    case (uint64_t)ERROR_OPERATION_ABORTED:
      return ANL_ECANCELED;
    case (uint64_t)ERROR_INVALID_HANDLE:
      return ANL_EBADF;
    case (uint64_t)ERROR_INVALID_PARAMETER:
      return ANL_EINVAL;
    case (uint64_t)ERROR_ACCESS_DENIED:
      return ANL_EACCES;
    case (uint64_t)ERROR_FILE_NOT_FOUND:
    case (uint64_t)ERROR_PATH_NOT_FOUND:
      return ANL_ENOENT;
    case (uint64_t)ERROR_SHARING_VIOLATION:
      return ANL_EBUSY;
    case (uint64_t)ERROR_FILE_EXISTS:
    case (uint64_t)ERROR_ALREADY_EXISTS:
      return ANL_EEXIST;
    case (uint64_t)ERROR_NOT_ENOUGH_MEMORY:
    case (uint64_t)ERROR_OUTOFMEMORY:
      return ANL_ENOMEM;
    case (uint64_t)ERROR_NOT_FOUND:
      return ANL_ENOENT;
    case (uint64_t)ERROR_NOT_SUPPORTED:
      return ANL_EOPNOTSUPP;
    case (uint64_t)ERROR_BROKEN_PIPE:
    case (uint64_t)ERROR_NO_DATA:
      return ANL_EPIPE;
    /* OVERLAPPED_ENTRY.Internal from GetQueuedCompletionStatusEx carries the
       NTSTATUS form of the same completion errors. */
    case 0xC0000120ul: /* STATUS_CANCELLED */
      return ANL_ECANCELED;
    case 0xC0000008ul: /* STATUS_INVALID_HANDLE */
      return ANL_EBADF;
    case 0xC0000017ul: /* STATUS_NO_MEMORY */
      return ANL_ENOMEM;
    default:
      return ANL_EIO;
  }
}

static int64_t os_win_handle_encode(const anl_win_handle_slot *slot,
                                    size_t index) {
  uint32_t gen = slot->gen != 0u ? slot->gen : 1u;
  gen &= 0x7fffu;
  if (gen == 0u) gen = 1u;
  uint64_t h = ((uint64_t)gen << 16) | (uint64_t)(index + 1u);
  return (int64_t)h;
}

static anl_win_handle_slot *os_win_handle_get(int64_t handle) {
  if (handle <= 0) {
    errno = ANL_EBADF;
    return NULL;
  }
  uint64_t u = (uint64_t)handle;
  /* Raw small fd values are accepted as table slot aliases. This keeps
     POSIX-style dup2(old, N) targets addressable; encoded handles always
     have generation bits in the upper half and never collide. */
  if (u <= (uint64_t)ANL_OS_WIN_MAX_HANDLES) {
    size_t raw_index = (size_t)(u - 1u);
    anl_win_handle_slot *slot = &anl_win_handle_slots[raw_index];
    if (slot->in_use == 0) {
      errno = ANL_EBADF;
      return NULL;
    }
    return slot;
  }
  uint32_t low = (uint32_t)(u & 0x7fffu);
  uint32_t gen = (uint32_t)((u >> 16) & 0x7fffu);
  if (low == 0u || low > (uint32_t)ANL_OS_WIN_MAX_HANDLES) {
    errno = ANL_EBADF;
    return NULL;
  }
  size_t index = (size_t)(low - 1u);
  anl_win_handle_slot *slot = &anl_win_handle_slots[index];
  if (slot->in_use == 0 || slot->gen != gen) {
    errno = ANL_EBADF;
    return NULL;
  }
  return slot;
}

static int64_t os_win_handle_register_impl(uintptr_t system_handle,
                                           uint32_t kind) {
  if (system_handle == 0u ||
      (kind != ANL_OS_WIN_HANDLE_FILE && kind != ANL_OS_WIN_HANDLE_SOCKET)) {
    errno = ANL_EINVAL;
    return -1;
  }
  size_t slot_index = 0u;
  int found = 0;
  for (size_t i = 0; i < (size_t)ANL_OS_WIN_MAX_HANDLES; ++i) {
    if (anl_win_handle_slots[i].in_use == 0) {
      slot_index = i;
      found = 1;
      break;
    }
  }
  if (!found) {
    errno = ANL_EMFILE;
    return -1;
  }
  anl_win_handle_slot *slot = &anl_win_handle_slots[slot_index];
  if (slot->gen == 0u || slot->gen >= 0x7fffu) slot->gen = 1u;
  slot->sys = (HANDLE)system_handle;
  slot->kind = kind;
  slot->fdflags = 0u;
  slot->in_use = 1;
  return os_win_handle_encode(slot, slot_index);
}

int64_t anl_os_win_handle_register(uintptr_t system_handle, uint32_t kind) {
  return (int64_t)os_win_handle_register_impl(system_handle, kind);
}

int anl_os_win_handle_unregister(int64_t handle) {
  anl_win_handle_slot *slot = os_win_handle_get(handle);
  if (slot == NULL) return 0;
  slot->sys = NULL;
  slot->kind = 0u;
  slot->in_use = 0;
  uint32_t gen = slot->gen;
  ++gen;
  if (gen == 0u || gen >= 0x7fffu) gen = 1u;
  slot->gen = gen;
  return 1;
}

static int64_t os_iocp_encode(const anl_iocp_slot *slot, size_t index) {
  uint32_t gen = slot->gen != 0u ? slot->gen : 1u;
  gen &= 0x7fffu;
  if (gen == 0u) gen = 1u;
  uint64_t h = ((uint64_t)gen << 16) | (uint64_t)(index + 1u);
  return (int64_t)h;
}

static anl_iocp_slot *os_iocp_get(int64_t handle) {
  if (handle <= 0) {
    errno = ANL_EBADF;
    return NULL;
  }
  uint64_t u = (uint64_t)handle;
  uint32_t low = (uint32_t)(u & 0x7fffu);
  uint32_t gen = (uint32_t)((u >> 16) & 0x7fffu);
  if (low == 0u || low > (uint32_t)ANL_OS_IOCP_MAX_HANDLES) {
    errno = ANL_EBADF;
    return NULL;
  }
  size_t index = (size_t)(low - 1u);
  anl_iocp_slot *slot = &anl_iocp_slots[index];
  if (slot->in_use == 0 || slot->gen != gen) {
    errno = ANL_EBADF;
    return NULL;
  }
  return slot;
}

static HANDLE os_iocp_resolve_handle(int64_t handle) {
  anl_win_handle_slot *slot = os_win_handle_get(handle);
  if (slot == NULL) return NULL;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE &&
      slot->kind != ANL_OS_WIN_HANDLE_SOCKET) {
    errno = ANL_EBADF;
    return NULL;
  }
  return slot->sys;
}

static int os_win_socket_get(int64_t handle, SOCKET *out) {
  anl_win_handle_slot *slot = os_win_handle_get(handle);
  if (slot == NULL) return 0;
  if (slot->kind != ANL_OS_WIN_HANDLE_SOCKET) {
    errno = ANL_EBADF;
    return 0;
  }
  *out = (SOCKET)(uintptr_t)slot->sys;
  return 1;
}

static int os_win_copy_cstr(const char *src, int64_t len, char *dst, size_t cap,
                            int too_long_errno) {
  if (len < 0 || (size_t)len >= cap) {
    errno = too_long_errno;
    return 0;
  }
  if (src == NULL) {
    if (len != 0) {
      errno = ANL_EINVAL;
      return 0;
    }
    dst[0] = '\0';
    return 1;
  }
  for (int64_t i = 0; i < len; ++i) {
    if (src[i] == '\0') {
      errno = ANL_EINVAL;
      return 0;
    }
    dst[i] = src[i];
  }
  dst[len] = '\0';
  return 1;
}

static int64_t os_win_register_slot_at(size_t index, uintptr_t system_handle,
                                    uint32_t kind, uint32_t flags) {
  if (index >= (size_t)ANL_OS_WIN_MAX_HANDLES) {
    errno = ANL_EMFILE;
    return -1;
  }
  anl_win_handle_slot *slot = &anl_win_handle_slots[index];
  if (slot->gen == 0u || slot->gen >= 0x7fffu) slot->gen = 1u;
  slot->sys = (HANDLE)system_handle;
  slot->kind = kind;
  slot->fdflags = flags;
  slot->in_use = 1;
  return (int64_t)(index + 1u);
}

static void os_win_slot_close_underlying(anl_win_handle_slot *slot) {
  if (slot == NULL || slot->in_use == 0) return;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    closesocket((SOCKET)(uintptr_t)slot->sys);
  } else if (slot->kind == ANL_OS_WIN_HANDLE_FILE) {
    CloseHandle(slot->sys);
  }
  slot->sys = NULL;
  slot->kind = 0u;
  slot->fdflags = 0u;
  slot->in_use = 0;
  slot->gen++;
  if (slot->gen == 0u || slot->gen >= 0x7fffu) slot->gen = 1u;
}

static int os_win_parse_v4(const char *ip, int64_t len, uint32_t port,
                           struct sockaddr_in *out) {
  char buf[ANL_OS_IP_MAX + 1];
  if (!os_win_copy_cstr(ip, len, buf, sizeof(buf), ANL_EINVAL)) return 0;
  if (port > 65535u) {
    errno = ANL_EINVAL;
    return 0;
  }
  unsigned int octets[4] = {0, 0, 0, 0};
  int part = 0;
  int digits = 0;
  for (const char *p = buf; ; ++p) {
    if (*p >= '0' && *p <= '9') {
      if (digits >= 3) { errno = ANL_EINVAL; return 0; }
      octets[part] = octets[part] * 10u + (unsigned int)(*p - '0');
      if (octets[part] > 255u) { errno = ANL_EINVAL; return 0; }
      ++digits;
    } else if (*p == '.' || *p == '\0') {
      if (digits == 0) { errno = ANL_EINVAL; return 0; }
      if (*p == '\0') break;
      if (part >= 3) { errno = ANL_EINVAL; return 0; }
      ++part;
      digits = 0;
    } else {
      errno = ANL_EINVAL;
      return 0;
    }
  }
  if (part != 3 || digits == 0) {
    errno = ANL_EINVAL;
    return 0;
  }
  memset(out, 0, sizeof(*out));
  out->sin_family = AF_INET;
  out->sin_port = htons((uint16_t)port);
  out->sin_addr.s_addr = htonl(((uint32_t)octets[0] << 24) |
                               ((uint32_t)octets[1] << 16) |
                               ((uint32_t)octets[2] << 8) |
                               (uint32_t)octets[3]);
  return 1;
}

typedef struct os_win_file_info {
  DWORD attrs;
  unsigned long long size;
  long long mtime;
} os_win_file_info;

static int os_win_path_backslash_copy(const char *path, int64_t len,
                                      char *out, size_t cap) {
  if (!os_win_copy_cstr(path, len, out, cap, ANL_ENAMETOOLONG)) return 0;
  for (char *p = out; *p != '\0'; ++p) {
    if (*p == '/') *p = '\\';
  }
  return 1;
}

static long long os_win_filetime_secs(FILETIME ft) {
  unsigned long long v = ((unsigned long long)ft.dwHighDateTime << 32) |
                         (unsigned long long)ft.dwLowDateTime;
  if (v < 116444736000000000ULL) return 0;
  return (long long)((v - 116444736000000000ULL) / 10000000ULL);
}

static int os_win_file_info_path(const char *path, int64_t len,
                                 os_win_file_info *out) {
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  WIN32_FILE_ATTRIBUTE_DATA data;
  if (!GetFileAttributesExA(buf, GetFileExInfoStandard, &data)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  out->attrs = data.dwFileAttributes;
  out->size = ((unsigned long long)data.nFileSizeHigh << 32) |
              (unsigned long long)data.nFileSizeLow;
  out->mtime = os_win_filetime_secs(data.ftLastWriteTime);
  return 1;
}

static int os_win_file_info_handle(anl_win_handle_slot *slot,
                                   os_win_file_info *out) {
  if (slot == NULL) return 0;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_EINVAL;
    return 0;
  }
  BY_HANDLE_FILE_INFORMATION info;
  if (!GetFileInformationByHandle(slot->sys, &info)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  out->attrs = info.dwFileAttributes;
  out->size = ((unsigned long long)info.nFileSizeHigh << 32) |
              (unsigned long long)info.nFileSizeLow;
  out->mtime = os_win_filetime_secs(info.ftLastWriteTime);
  return 1;
}

static int64_t os_win_attrs_kind(DWORD attrs) {
  if ((attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0u) return 3;
  if ((attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u) return 2;
  return 1;
}

static int64_t os_win_attrs_mode(DWORD attrs) {
  int is_dir = (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u;
  int ro = (attrs & FILE_ATTRIBUTE_READONLY) != 0u;
  if (is_dir) return ro ? 0555 : 0755;
  return ro ? 0444 : 0644;
}

static int64_t os_win_kind_path(const char *path, int64_t len) {
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  WIN32_FIND_DATAA fd;
  HANDLE h = FindFirstFileA(buf, &fd);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  DWORD attrs = fd.dwFileAttributes;
  FindClose(h);
  return os_win_attrs_kind(attrs);
}

static int os_win_sock_from_fd(int64_t fd, anl_win_handle_slot **slot_out,
                               SOCKET *sock_out) {
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return 0;
  if (slot->kind != ANL_OS_WIN_HANDLE_SOCKET) {
    errno = ANL_ENOTSOCK;
    return 0;
  }
  *slot_out = slot;
  *sock_out = (SOCKET)(uintptr_t)slot->sys;
  return 1;
}

static int os_win_dup_underlying(anl_win_handle_slot *slot,
                                 uintptr_t *out_handle, uint32_t *out_kind) {
  if (slot == NULL || slot->in_use == 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (slot->kind == ANL_OS_WIN_HANDLE_FILE) {
    HANDLE dup = NULL;
    if (!DuplicateHandle(GetCurrentProcess(), slot->sys,
                         GetCurrentProcess(), &dup, 0, FALSE,
                         DUPLICATE_SAME_ACCESS)) {
      errno = anl_win_map_winerror(GetLastError());
      return 0;
    }
    *out_handle = (uintptr_t)dup;
    *out_kind = ANL_OS_WIN_HANDLE_FILE;
    return 1;
  }
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    if (anl_win_wsa_startup() != 0) return 0;
    WSAPROTOCOL_INFOA info;
    memset(&info, 0, sizeof(info));
    if (WSADuplicateSocketA((SOCKET)(uintptr_t)slot->sys,
                            GetCurrentProcessId(), &info) != 0) {
      errno = anl_win_map_wsa(WSAGetLastError());
      return 0;
    }
    SOCKET dup = WSASocketA(FROM_PROTOCOL_INFO, FROM_PROTOCOL_INFO,
                            FROM_PROTOCOL_INFO, &info, 0, 0);
    if (dup == INVALID_SOCKET) {
      errno = anl_win_map_wsa(WSAGetLastError());
      return 0;
    }
    *out_handle = (uintptr_t)dup;
    *out_kind = ANL_OS_WIN_HANDLE_SOCKET;
    return 1;
  }
  errno = ANL_EBADF;
  return 0;
}



static uint64_t os_iocp_req_token(const anl_iocp_request *req, size_t index) {
  return ((uint64_t)req->gen << 32) | (uint64_t)(index + 1u);
}

static anl_iocp_request *os_iocp_req_alloc(uint32_t kind) {
  for (size_t i = 0; i < (size_t)ANL_OS_IOCP_MAX_REQUESTS; ++i) {
    anl_iocp_request *req = &anl_iocp_requests[i];
    if (req->in_use != 0) continue;
    if (req->gen == 0u || req->gen >= 0x7fffu) req->gen = 1u;
    memset(&req->ov, 0, sizeof req->ov);
    req->wsabuf.buf = NULL;
    req->wsabuf.len = 0;
    req->data = NULL;
    req->data_len = 0u;
    req->kind = kind;
    req->token = os_iocp_req_token(req, i);
    req->sock = INVALID_SOCKET;
    req->listen_sock = INVALID_SOCKET;
    memset(&req->addr, 0, sizeof req->addr);
    req->in_use = 1;
    return req;
  }
  errno = ANL_EMFILE;
  return NULL;
}

static void os_iocp_req_release(anl_iocp_request *req) {
  if (req == NULL) return;
  free(req->data);
  req->data = NULL;
  req->data_len = 0u;
  req->wsabuf.buf = NULL;
  req->wsabuf.len = 0;
  req->sock = INVALID_SOCKET;
  req->listen_sock = INVALID_SOCKET;
  req->kind = 0u;
  req->token = 0u;
  req->in_use = 0;
  uint32_t gen = req->gen + 1u;
  if (gen == 0u || gen >= 0x7fffu) gen = 1u;
  req->gen = gen;
}

static void os_iocp_ready_clear(void) {
  for (size_t i = 0; i < (size_t)anl_iocp_ready_count; ++i) {
    free(anl_iocp_ready[i].data);
    anl_iocp_ready[i].data = NULL;
    anl_iocp_ready[i].data_len = 0u;
  }
  anl_iocp_ready_count = 0u;
}

static void os_iocp_ready_set_recv_data(anl_iocp_ready_event *ev,
                                        const char *src, size_t len) {
  ev->data = NULL;
  ev->data_len = 0u;
  if (src == NULL || len == 0u) return;
  char *copy = (char *)malloc(len);
  if (copy == NULL) {
    ev->status = (uint64_t)ENOMEM;
    return;
  }
  memcpy(copy, src, len);
  ev->data = copy;
  ev->data_len = len;
}

static int os_win_parse_ipv4(const char *ip, int64_t len, uint32_t port,
                             struct sockaddr_in *out) {
  if (ip == NULL || len <= 0 || len > (int64_t)ANL_OS_IP_MAX ||
      port > 65535u) {
    errno = ANL_EINVAL;
    return 0;
  }
  uint32_t addr = 0u;
  int64_t pos = 0;
  for (int part = 0; part < 4; ++part) {
    if (pos >= len) {
      errno = ANL_EINVAL;
      return 0;
    }
    uint32_t value = 0u;
    int digits = 0;
    while (pos < len && ip[pos] != '.') {
      unsigned char c = (unsigned char)ip[pos];
      if (c < '0' || c > '9') {
        errno = ANL_EINVAL;
        return 0;
      }
      if (digits > 0 && value == 0u) {
        errno = ANL_EINVAL;
        return 0;
      }
      value = value * 10u + (uint32_t)(c - '0');
      if (value > 255u) {
        errno = ANL_EINVAL;
        return 0;
      }
      ++digits;
      ++pos;
    }
    if (digits == 0) {
      errno = ANL_EINVAL;
      return 0;
    }
    if (part < 3) {
      if (pos >= len || ip[pos] != '.') {
        errno = ANL_EINVAL;
        return 0;
      }
      ++pos;
      if (pos >= len) {
        errno = ANL_EINVAL;
        return 0;
      }
    } else if (pos != len) {
      errno = ANL_EINVAL;
      return 0;
    }
    addr = (addr << 8) | value;
  }
  memset(out, 0, sizeof(*out));
  out->sin_family = AF_INET;
  out->sin_port = htons((u_short)port);
  out->sin_addr.s_addr = htonl((u_long)addr);
  return 1;
}

static LPFN_ACCEPTEX os_iocp_get_acceptex(SOCKET sock) {
  if (anl_iocp_acceptex_fn != NULL) return anl_iocp_acceptex_fn;
  LPFN_ACCEPTEX fn = NULL;
  GUID guid = WSAID_ACCEPTEX;
  DWORD bytes = 0;
  if (WSAIoctl(sock, SIO_GET_EXTENSION_FUNCTION_POINTER, &guid,
               (DWORD)sizeof(guid), &fn, (DWORD)sizeof(fn), &bytes, NULL,
               NULL) == SOCKET_ERROR) {
    errno = os_iocp_map_error((uint64_t)WSAGetLastError());
    return NULL;
  }
  if (fn == NULL) {
    errno = EIO;
    return NULL;
  }
  anl_iocp_acceptex_fn = fn;
  return fn;
}

static LPFN_CONNECTEX os_iocp_get_connectex(SOCKET sock) {
  if (anl_iocp_connectex_fn != NULL) return anl_iocp_connectex_fn;
  LPFN_CONNECTEX fn = NULL;
  GUID guid = WSAID_CONNECTEX;
  DWORD bytes = 0;
  if (WSAIoctl(sock, SIO_GET_EXTENSION_FUNCTION_POINTER, &guid,
               (DWORD)sizeof(guid), &fn, (DWORD)sizeof(fn), &bytes, NULL,
               NULL) == SOCKET_ERROR) {
    errno = os_iocp_map_error((uint64_t)WSAGetLastError());
    return NULL;
  }
  if (fn == NULL) {
    errno = EIO;
    return NULL;
  }
  anl_iocp_connectex_fn = fn;
  return fn;
}

int64_t anl_os_iocp_create(uint32_t concurrency) {
  size_t slot_index = 0u;
  int found = 0;
  for (size_t i = 0; i < (size_t)ANL_OS_IOCP_MAX_HANDLES; ++i) {
    if (anl_iocp_slots[i].in_use == 0) {
      slot_index = i;
      found = 1;
      break;
    }
  }
  if (!found) {
    errno = ANL_EMFILE;
    return -1;
  }
  HANDLE port = CreateIoCompletionPort(INVALID_HANDLE_VALUE, NULL, 0,
                                       (DWORD)concurrency);
  if (port == NULL) {
    errno = os_iocp_map_error((uint64_t)GetLastError());
    return -1;
  }
  anl_iocp_slot *slot = &anl_iocp_slots[slot_index];
  if (slot->gen == 0u || slot->gen >= 0x7fffu) slot->gen = 1u;
  slot->port = port;
  slot->in_use = 1;
  return (int64_t)os_iocp_encode(slot, slot_index);
}

int anl_os_iocp_associate(int64_t iocp, int64_t handle, uint64_t key) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  HANDLE sys = os_iocp_resolve_handle(handle);
  if (sys == NULL) return 0;
  HANDLE r = CreateIoCompletionPort(sys, slot->port, (ULONG_PTR)key, 0);
  if (r == NULL) {
    errno = os_iocp_map_error((uint64_t)GetLastError());
    return 0;
  }
  return 1;
}

int64_t anl_os_iocp_wait(int64_t iocp, int64_t timeout_ms) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return -1;
  if (timeout_ms < -1) {
    errno = ANL_EINVAL;
    return -1;
  }
  os_iocp_ready_clear();
  DWORD timeout;
  if (timeout_ms < 0) {
    timeout = INFINITE;
  } else if ((uint64_t)timeout_ms >= (uint64_t)0xFFFFFFFEu) {
    timeout = 0xFFFFFFFEu;
  } else {
    timeout = (DWORD)timeout_ms;
  }
  OVERLAPPED_ENTRY entries[ANL_OS_IOCP_MAX_READY];
  memset(entries, 0, sizeof entries);
  ULONG count = 0;
  BOOL ok = GetQueuedCompletionStatusEx(slot->port, entries,
                                        (ULONG)ANL_OS_IOCP_MAX_READY, &count,
                                        timeout, FALSE);
  if (!ok) {
    DWORD err = GetLastError();
    if (err == WAIT_TIMEOUT) return 0;
    errno = os_iocp_map_error((uint64_t)err);
    return -1;
  }
  if (count > (ULONG)ANL_OS_IOCP_MAX_READY) {
    count = (ULONG)ANL_OS_IOCP_MAX_READY;
  }
  anl_iocp_ready_count = (uint64_t)count;
  for (ULONG i = 0; i < count; ++i) {
    anl_iocp_ready_event *ev = &anl_iocp_ready[i];
    memset(ev, 0, sizeof *ev);
    ev->key = (uint64_t)entries[i].lpCompletionKey;
    ev->bytes = (uint64_t)entries[i].dwNumberOfBytesTransferred;
    uint64_t st =
        (uint64_t)(entries[i].Internal & (ULONG_PTR)0xFFFFFFFFu);
    ev->status = st == 0ul ? 0u : (uint64_t)os_iocp_map_error(st);
    OVERLAPPED *pov = entries[i].lpOverlapped;
    if (pov == NULL) continue;
    uintptr_t base = (uintptr_t)&anl_iocp_requests[0];
    uintptr_t addr = (uintptr_t)pov;
    size_t span = sizeof(anl_iocp_requests);
    if (addr < base || addr >= base + span) continue;
    size_t off = (size_t)(addr - base);
    if ((off % sizeof(anl_iocp_request)) != 0u) {
      ev->status = (uint64_t)EIO;
      continue;
    }
    size_t ridx = off / sizeof(anl_iocp_request);
    anl_iocp_request *req = &anl_iocp_requests[ridx];
    if (req->in_use == 0 || req->token == 0u ||
        req->token != os_iocp_req_token(req, ridx)) {
      ev->status = (uint64_t)EIO;
      continue;
    }
    ev->token = req->token;
    switch (req->kind) {
      case ANL_OS_IOCP_REQ_RECV: {
        if (ev->status == 0u && ev->bytes > 0u && req->data != NULL) {
          size_t take = (size_t)ev->bytes;
          if (take > req->data_len) take = req->data_len;
          os_iocp_ready_set_recv_data(ev, req->data, take);
        }
        break;
      }
      case ANL_OS_IOCP_REQ_SEND:
        break;
      case ANL_OS_IOCP_REQ_ACCEPT: {
        if (req->sock != INVALID_SOCKET) {
          if (ev->status == 0u) {
            SOCKET ls = req->listen_sock;
            if (setsockopt(req->sock, SOL_SOCKET, SO_UPDATE_ACCEPT_CONTEXT,
                           (const char *)&ls, (int)sizeof(ls)) != 0) {
              ev->status =
                  (uint64_t)os_iocp_map_error((uint64_t)WSAGetLastError());
              closesocket(req->sock);
            } else {
              int64_t newfd = os_win_handle_register_impl(
                  (uintptr_t)req->sock, ANL_OS_WIN_HANDLE_SOCKET);
              if (newfd <= 0) {
                int saved = errno;
                ev->status = (uint64_t)(saved > 0 ? saved : EMFILE);
                closesocket(req->sock);
              } else {
                ev->fd = newfd;
              }
            }
          } else {
            closesocket(req->sock);
          }
          req->sock = INVALID_SOCKET;
        }
        break;
      }
      case ANL_OS_IOCP_REQ_CONNECT: {
        if (ev->status == 0u) {
          if (setsockopt(req->sock, SOL_SOCKET, SO_UPDATE_CONNECT_CONTEXT,
                         NULL, 0) != 0) {
            ev->status =
                (uint64_t)os_iocp_map_error((uint64_t)WSAGetLastError());
          }
        }
        break;
      }
      default:
        ev->status = (uint64_t)EIO;
        break;
    }
    os_iocp_req_release(req);
  }
  return (int64_t)count;
}

uint64_t anl_os_iocp_event_key(uint64_t index) {
  if (index >= anl_iocp_ready_count) return 0u;
  return anl_iocp_ready[(size_t)index].key;
}

uint64_t anl_os_iocp_event_bytes(uint64_t index) {
  if (index >= anl_iocp_ready_count) return 0u;
  return anl_iocp_ready[(size_t)index].bytes;
}

uint64_t anl_os_iocp_event_status(uint64_t index) {
  if (index >= anl_iocp_ready_count) return 0u;
  return anl_iocp_ready[(size_t)index].status;
}

uint64_t anl_os_iocp_event_token(uint64_t index) {
  if (index >= anl_iocp_ready_count) return 0u;
  return anl_iocp_ready[(size_t)index].token;
}

int anl_os_iocp_post(int64_t iocp, uint64_t key, uint64_t bytes) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  if (bytes > (uint64_t)0xFFFFFFFFu) {
    errno = ANL_EINVAL;
    return 0;
  }
  if (!PostQueuedCompletionStatus(slot->port, (DWORD)bytes, (ULONG_PTR)key,
                                  NULL)) {
    errno = os_iocp_map_error((uint64_t)GetLastError());
    return 0;
  }
  return 1;
}

int anl_os_iocp_cancel(int64_t handle) {
  HANDLE sys = os_iocp_resolve_handle(handle);
  if (sys == NULL) return 0;
  if (!CancelIoEx(sys, NULL)) {
    errno = os_iocp_map_error((uint64_t)GetLastError());
    return 0;
  }
  return 1;
}

int anl_os_iocp_close(int64_t iocp) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  HANDLE port = slot->port;
  BOOL ok = CloseHandle(port);
  int saved = ok ? 0 : os_iocp_map_error((uint64_t)GetLastError());
  slot->port = NULL;
  slot->in_use = 0;
  uint32_t gen = slot->gen;
  ++gen;
  if (gen == 0u || gen >= 0x7fffu) gen = 1u;
  slot->gen = gen;
  if (!ok) {
    errno = saved;
    return 0;
  }
  return 1;
}

int64_t anl_os_iocp_event_fd(uint64_t index) {
  if (index >= anl_iocp_ready_count) return 0;
  return anl_iocp_ready[(size_t)index].fd;
}

int64_t anl_os_iocp_recv_data(uint64_t index, char *buf, int64_t cap) {
  if (index >= anl_iocp_ready_count) return 0;
  const anl_iocp_ready_event *ev = &anl_iocp_ready[(size_t)index];
  if (ev->data == NULL || ev->data_len == 0u) return 0;
  int64_t need = (int64_t)ev->data_len;
  if (buf != NULL && cap > 0) {
    size_t n = (size_t)need;
    if ((int64_t)n > cap) n = (size_t)cap;
    memcpy(buf, ev->data, n);
  }
  return need;
}

int anl_os_iocp_overlapped_recv(int64_t iocp, int64_t fd, uint64_t max_len) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  SOCKET sock;
  if (!os_win_socket_get(fd, &sock)) return 0;
  if (max_len == 0u || max_len > (uint64_t)ANL_OS_MAX_IO) {
    errno = ANL_EINVAL;
    return 0;
  }
  anl_iocp_request *req = os_iocp_req_alloc(ANL_OS_IOCP_REQ_RECV);
  if (req == NULL) return 0;
  char *buf = (char *)malloc((size_t)max_len);
  if (buf == NULL) {
    os_iocp_req_release(req);
    errno = ENOMEM;
    return 0;
  }
  req->data = buf;
  req->data_len = (size_t)max_len;
  req->wsabuf.buf = buf;
  req->wsabuf.len = (ULONG)max_len;
  req->sock = sock;
  DWORD bytes = 0;
  DWORD flags = 0;
  int rc = WSARecv(sock, &req->wsabuf, 1, &bytes, &flags, &req->ov, NULL);
  if (rc == 0) return 1;
  uint64_t last = (uint64_t)WSAGetLastError();
  if (last == (uint64_t)WSA_IO_PENDING) return 1;
  os_iocp_req_release(req);
  errno = os_iocp_map_error(last);
  return 0;
}

int anl_os_iocp_overlapped_send(int64_t iocp, int64_t fd, const char *data,
                                 int64_t len) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  SOCKET sock;
  if (!os_win_socket_get(fd, &sock)) return 0;
  if (data == NULL || len <= 0 || (uint64_t)len > (uint64_t)ULONG_MAX) {
    errno = ANL_EINVAL;
    return 0;
  }
  anl_iocp_request *req = os_iocp_req_alloc(ANL_OS_IOCP_REQ_SEND);
  if (req == NULL) return 0;
  char *buf = (char *)malloc((size_t)len);
  if (buf == NULL) {
    os_iocp_req_release(req);
    errno = ENOMEM;
    return 0;
  }
  memcpy(buf, data, (size_t)len);
  req->data = buf;
  req->data_len = (size_t)len;
  req->wsabuf.buf = buf;
  req->wsabuf.len = (ULONG)len;
  req->sock = sock;
  DWORD bytes = 0;
  int rc = WSASend(sock, &req->wsabuf, 1, &bytes, 0, &req->ov, NULL);
  if (rc == 0) return 1;
  uint64_t last = (uint64_t)WSAGetLastError();
  if (last == (uint64_t)WSA_IO_PENDING) return 1;
  os_iocp_req_release(req);
  errno = os_iocp_map_error(last);
  return 0;
}

int anl_os_iocp_overlapped_accept(int64_t iocp, int64_t listen_fd) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  SOCKET listen_sock;
  if (!os_win_socket_get(listen_fd, &listen_sock)) return 0;
  LPFN_ACCEPTEX fn = os_iocp_get_acceptex(listen_sock);
  if (fn == NULL) return 0;
  SOCKET newsock = WSASocketW(AF_INET, SOCK_STREAM, IPPROTO_TCP, NULL, 0,
                              WSA_FLAG_OVERLAPPED);
  if (newsock == INVALID_SOCKET) {
    errno = os_iocp_map_error((uint64_t)WSAGetLastError());
    return 0;
  }
  anl_iocp_request *req = os_iocp_req_alloc(ANL_OS_IOCP_REQ_ACCEPT);
  if (req == NULL) {
    closesocket(newsock);
    return 0;
  }
  size_t addr_cap = (size_t)sizeof(struct sockaddr_storage) + 16u;
  size_t buf_size = 2u * addr_cap;
  char *buf = (char *)malloc(buf_size);
  if (buf == NULL) {
    closesocket(newsock);
    os_iocp_req_release(req);
    errno = ENOMEM;
    return 0;
  }
  req->data = buf;
  req->data_len = buf_size;
  req->sock = newsock;
  req->listen_sock = listen_sock;
  DWORD bytes = 0;
  BOOL ok = fn(listen_sock, newsock, buf, 0, (DWORD)addr_cap,
               (DWORD)addr_cap, &bytes, &req->ov);
  if (ok) return 1;
  uint64_t last = (uint64_t)WSAGetLastError();
  if (last == (uint64_t)WSA_IO_PENDING) return 1;
  closesocket(newsock);
  os_iocp_req_release(req);
  errno = os_iocp_map_error(last);
  return 0;
}

int anl_os_iocp_overlapped_connect(int64_t iocp, int64_t fd, const char *ip,
                                   int64_t ip_len, uint32_t port) {
  anl_iocp_slot *slot = os_iocp_get(iocp);
  if (slot == NULL) return 0;
  SOCKET sock;
  if (!os_win_socket_get(fd, &sock)) return 0;
  struct sockaddr_in addr;
  if (!os_win_parse_ipv4(ip, ip_len, port, &addr)) return 0;
  LPFN_CONNECTEX fn = os_iocp_get_connectex(sock);
  if (fn == NULL) return 0;
  anl_iocp_request *req = os_iocp_req_alloc(ANL_OS_IOCP_REQ_CONNECT);
  if (req == NULL) return 0;
  req->sock = sock;
  req->addr = addr;
  DWORD bytes = 0;
  BOOL ok = fn(sock, (struct sockaddr *)&req->addr, (int)sizeof(req->addr),
               NULL, 0, &bytes, &req->ov);
  if (ok) return 1;
  uint64_t last = (uint64_t)WSAGetLastError();
  if (last == (uint64_t)WSA_IO_PENDING) return 1;
  os_iocp_req_release(req);
  errno = os_iocp_map_error(last);
  return 0;
}
#else
int64_t anl_os_iocp_create(uint32_t concurrency) {
  (void)concurrency;
  errno = OS_ENOSYS;
  return -1;
}

int anl_os_iocp_associate(int64_t iocp, int64_t handle, uint64_t key) {
  (void)iocp;
  (void)handle;
  (void)key;
  errno = OS_ENOSYS;
  return 0;
}

int64_t anl_os_iocp_wait(int64_t iocp, int64_t timeout_ms) {
  (void)iocp;
  (void)timeout_ms;
  errno = OS_ENOSYS;
  return -1;
}

uint64_t anl_os_iocp_event_key(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

uint64_t anl_os_iocp_event_bytes(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

uint64_t anl_os_iocp_event_status(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

uint64_t anl_os_iocp_event_token(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
}

int anl_os_iocp_post(int64_t iocp, uint64_t key, uint64_t bytes) {
  (void)iocp;
  (void)key;
  (void)bytes;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_cancel(int64_t handle) {
  (void)handle;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_close(int64_t iocp) {
  (void)iocp;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_overlapped_recv(int64_t iocp, int64_t fd, uint64_t max_len) {
  (void)iocp;
  (void)fd;
  (void)max_len;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_overlapped_send(int64_t iocp, int64_t fd, const char *data,
                                int64_t len) {
  (void)iocp;
  (void)fd;
  (void)data;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_overlapped_accept(int64_t iocp, int64_t listen_fd) {
  (void)iocp;
  (void)listen_fd;
  errno = OS_ENOSYS;
  return 0;
}

int anl_os_iocp_overlapped_connect(int64_t iocp, int64_t fd, const char *ip,
                                   int64_t ip_len, uint32_t port) {
  (void)iocp;
  (void)fd;
  (void)ip;
  (void)ip_len;
  (void)port;
  errno = OS_ENOSYS;
  return 0;
}

int64_t anl_os_iocp_event_fd(uint64_t index) {
  (void)index;
  errno = OS_ENOSYS;
  return 0;
}

int64_t anl_os_iocp_recv_data(uint64_t index, char *buf, int64_t cap) {
  (void)index;
  (void)buf;
  (void)cap;
  errno = OS_ENOSYS;
  return 0;
}
#endif

int64_t anl_os_eventfd_create(void) {
#ifdef __linux__
  int fd = eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC);
  return (int64_t)fd;
#else
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_eventfd_signal(int64_t fd, uint64_t value) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (value == 0) {
    errno = ANL_EINVAL;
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
  errno = OS_ENOSYS;
  return 0;
#endif
}

uint64_t anl_os_eventfd_drain(int64_t fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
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
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fd_close(int64_t fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  return close((int)fd) == 0 ? 1 : 0;
#elif defined(_WIN32)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return 0;
  os_win_slot_close_underlying(slot);
  return 1;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fd_set_nonblock(int64_t fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  int flags = fcntl((int)fd, F_GETFL, 0);
  if (flags < 0) return 0;
  return fcntl((int)fd, F_SETFL, flags | O_NONBLOCK) == 0 ? 1 : 0;
#elif defined(_WIN32)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return 0;
  slot->fdflags |= 2u;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    u_long mode = 1u;
    if (ioctlsocket((SOCKET)(uintptr_t)slot->sys, FIONBIO, &mode) != 0) {
      errno = anl_win_map_wsa(WSAGetLastError());
      return 0;
    }
  }
  return 1;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_errno(void) {
  return (int64_t)errno;
}

int64_t anl_os_set_errno(int64_t value) {
  int old = errno;
  errno = (int)value;
  return (int64_t)old;
}

int64_t anl_os_fail_einval(void) {
  errno = ANL_EINVAL;
  return -1;
}

#ifdef __linux__
static int os_copy_cstr(const char *src, int64_t len, char *dst, size_t cap,
                        int too_long_errno) {
  if (len < 0 || (size_t)len >= cap) {
    errno = too_long_errno;
    return 0;
  }
  if (src == NULL) {
    if (len != 0) {
      errno = ANL_EINVAL;
      return 0;
    }
    dst[0] = '\0';
    return 1;
  }
  for (int64_t i = 0; i < len; ++i) {
    if (src[i] == '\0') {
      errno = ANL_EINVAL;
      return 0;
    }
    dst[i] = src[i];
  }
  dst[len] = '\0';
  return 1;
}

static int os_parse_v4(const char *ip, int64_t len, uint32_t port,
                       struct sockaddr_in *out) {
  char buf[ANL_OS_IP_MAX + 1];
  if (!os_copy_cstr(ip, len, buf, sizeof(buf), EINVAL)) return 0;
  if (port > 65535u) {
    errno = ANL_EINVAL;
    return 0;
  }
  struct in_addr addr;
  if (inet_pton(AF_INET, buf, &addr) != 1) {
    errno = ANL_EINVAL;
    return 0;
  }
  memset(out, 0, sizeof(*out));
  out->sin_family = AF_INET;
  out->sin_port = htons((uint16_t)port);
  out->sin_addr = addr;
  return 1;
}
#endif

int64_t anl_os_read(int64_t fd, void *buf, int64_t max_len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return 0;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    int n = recv((SOCKET)(uintptr_t)slot->sys, (char *)buf, (int)max_len, 0);
    if (n == SOCKET_ERROR) {
      errno = anl_win_map_wsa(WSAGetLastError());
      return 0;
    }
    return (int64_t)n;
  }
  DWORD got = 0;
  if (!ReadFile(slot->sys, buf, (DWORD)max_len, &got, NULL)) {
    DWORD err = GetLastError();
    if (err == ERROR_BROKEN_PIPE || err == ERROR_HANDLE_EOF) return 0;
    errno = anl_win_map_winerror(err);
    return 0;
  }
  return (int64_t)got;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = read((int)fd, buf, (size_t)max_len);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return 0;
  return (int64_t)n;
#else
  (void)fd;
  (void)buf;
  (void)max_len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_read_into(int64_t fd, void *buf, int64_t len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (buf == NULL || len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    int n = recv((SOCKET)(uintptr_t)slot->sys, (char *)buf, (int)len, 0);
    if (n == SOCKET_ERROR) {
      errno = anl_win_map_wsa(WSAGetLastError());
      return -1;
    }
    return (int64_t)n;
  }
  DWORD got = 0;
  if (!ReadFile(slot->sys, buf, (DWORD)len, &got, NULL)) {
    DWORD err = GetLastError();
    if (err == ERROR_BROKEN_PIPE || err == ERROR_HANDLE_EOF) return 0;
    errno = anl_win_map_winerror(err);
    return -1;
  }
  return (int64_t)got;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (buf == NULL || len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = read((int)fd, buf, (size_t)len);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  return (int64_t)n;
#else
  (void)fd;
  (void)buf;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_write(int64_t fd, const void *data, int64_t len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = ANL_EFAULT;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
    while (total < len) {
      int n = send((SOCKET)(uintptr_t)slot->sys,
                   (const char *)p + total, (int)(len - total), 0);
      if (n == SOCKET_ERROR) {
        int e = anl_win_map_wsa(WSAGetLastError());
        errno = e;
        if (e == ANL_EAGAIN) return total;
        return total > 0 ? total : -1;
      }
      if (n == 0) break;
      total += (int64_t)n;
    }
    return total;
  }
  while (total < len) {
    DWORD wrote = 0;
    if (!WriteFile(slot->sys, p + total, (DWORD)(len - total), &wrote, NULL)) {
      DWORD err = GetLastError();
      errno = err == ERROR_BROKEN_PIPE ? ANL_EPIPE
                                       : anl_win_map_winerror(err);
      return total > 0 ? total : -1;
    }
    if (wrote == 0) break;
    total += (int64_t)wrote;
  }
  return total;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = EFAULT;
    return -1;
  }
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  while (total < len) {
    ssize_t n;
    do {
      n = write((int)fd, p + total, (size_t)(len - total));
    } while (n < 0 && errno == EINTR);
    if (n < 0) {
      if (errno == EAGAIN || errno == EWOULDBLOCK) return total;
      return total > 0 ? total : -1;
    }
    if (n == 0) {
      if (total > 0) return total;
      errno = EIO;
      return -1;
    }
    total += (int64_t)n;
  }
  return total;
#else
  (void)fd;
  (void)data;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_read(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_READ,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return (int64_t)fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_RDONLY | O_CLOEXEC);
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_write(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return (int64_t)fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_append(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  LARGE_INTEGER zero;
  zero.QuadPart = 0;
  (void)SetFilePointerEx(h, zero, NULL, FILE_END);
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return (int64_t)fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_seek(int64_t fd, int64_t offset, uint32_t whence) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_ESPIPE;
    return -1;
  }
  if (whence > 2u) {
    errno = ANL_EINVAL;
    return -1;
  }
  DWORD method = whence == 0u ? FILE_BEGIN
               : whence == 1u ? FILE_CURRENT : FILE_END;
  LARGE_INTEGER dist;
  dist.QuadPart = (LONGLONG)offset;
  LARGE_INTEGER pos;
  if (!SetFilePointerEx(slot->sys, dist, &pos, method)) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  return (int64_t)pos.QuadPart;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (whence > (uint32_t)INT_MAX) {
    errno = ANL_EINVAL;
    return -1;
  }
  off_t rc = lseek((int)fd, (off_t)offset, (int)whence);
  return (int64_t)rc;
#else
  (void)fd;
  (void)offset;
  (void)whence;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_rw(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_READ | GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_RDWR | O_CREAT | O_CLOEXEC, 0644);
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_exclusive(const char *path, int64_t len, uint32_t mode) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  if ((mode & 0222u) == 0u) {
    DWORD attrs = GetFileAttributesA(buf);
    if (attrs != INVALID_FILE_ATTRIBUTES)
      (void)SetFileAttributesA(buf, attrs | FILE_ATTRIBUTE_READONLY);
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC,
              (mode_t)(mode & 07777u));
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  (void)mode;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_file_open_dir(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return -1;
  HANDLE h = CreateFileA(buf, GENERIC_READ,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, OPEN_EXISTING,
                         FILE_ATTRIBUTE_NORMAL | FILE_FLAG_BACKUP_SEMANTICS,
                         NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)h,
                                           ANL_OS_WIN_HANDLE_FILE);
  if (fd < 0) {
    int e = errno;
    CloseHandle(h);
    errno = e;
    return -1;
  }
  return fd;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  } while (fd < 0 && errno == EINTR);
  return (int64_t)fd;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_pread(int64_t fd, void *buf, int64_t len, int64_t offset) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0 || offset < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
#ifdef _WIN32
  if (buf == NULL) {
    errno = ANL_EFAULT;
    return -1;
  }
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot == NULL) return -1;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_ESPIPE;
    return -1;
  }
  OVERLAPPED ov;
  memset(&ov, 0, sizeof ov);
  ov.Offset = (DWORD)((uint64_t)offset & 0xffffffffu);
  ov.OffsetHigh = (DWORD)(((uint64_t)offset >> 32) & 0xffffffffu);
  DWORD got = 0;
  if (!ReadFile(slot->sys, buf, (DWORD)len, &got, &ov)) {
    DWORD err = GetLastError();
    if (err == ERROR_HANDLE_EOF) return 0;
    errno = anl_win_map_winerror(err);
    return -1;
  }
  return (int64_t)got;
#elif defined(__linux__)
  if (buf == NULL) {
    errno = EFAULT;
    return -1;
  }
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = pread((int)fd, buf, (size_t)len, (off_t)offset);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  return (int64_t)n;
#else
  (void)buf;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_pwrite(int64_t fd, const void *data, int64_t len, int64_t offset) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0 || offset < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = ANL_EFAULT;
    return -1;
  }
#ifdef _WIN32
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot == NULL) return -1;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_ESPIPE;
    return -1;
  }
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  while (total < len) {
    OVERLAPPED ov;
    memset(&ov, 0, sizeof ov);
    uint64_t pos = (uint64_t)(offset + total);
    ov.Offset = (DWORD)(pos & 0xffffffffu);
    ov.OffsetHigh = (DWORD)((pos >> 32) & 0xffffffffu);
    DWORD wrote = 0;
    if (!WriteFile(slot->sys, p + total, (DWORD)(len - total), &wrote, &ov)) {
      errno = anl_win_map_winerror(GetLastError());
      return total > 0 ? total : -1;
    }
    if (wrote == 0) break;
    total += (int64_t)wrote;
  }
  return total;
#elif defined(__linux__)
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  while (total < len) {
    ssize_t n;
    do {
      n = pwrite((int)fd, p + total, (size_t)(len - total),
                 (off_t)(offset + total));
    } while (n < 0 && errno == EINTR);
    if (n < 0) return total > 0 ? total : -1;
    if (n == 0) {
      if (total > 0) return total;
      errno = EIO;
      return -1;
    }
    total += (int64_t)n;
  }
  return total;
#else
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_ftruncate(int64_t fd, int64_t length) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (length < 0) {
    errno = ANL_EINVAL;
    return 0;
  }
#ifdef _WIN32
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot == NULL) return 0;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_ESPIPE;
    return 0;
  }
  LARGE_INTEGER pos;
  pos.QuadPart = (LONGLONG)length;
  if (!SetFilePointerEx(slot->sys, pos, NULL, FILE_BEGIN)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  if (!SetEndOfFile(slot->sys)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  int r;
  do {
    r = ftruncate((int)fd, (off_t)length);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_truncate(const char *path, int64_t len, int64_t length) {
  if (length < 0) {
    errno = ANL_EINVAL;
    return 0;
  }
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  HANDLE h = CreateFileA(buf, GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
  if (h == INVALID_HANDLE_VALUE) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  LARGE_INTEGER pos;
  pos.QuadPart = (LONGLONG)length;
  BOOL ok = SetFilePointerEx(h, pos, NULL, FILE_BEGIN) && SetEndOfFile(h);
  if (!ok) errno = anl_win_map_winerror(GetLastError());
  CloseHandle(h);
  return ok ? 1 : 0;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  int r;
  do {
    r = truncate(buf, (off_t)length);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fsync(int64_t fd) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
#ifdef _WIN32
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot == NULL) return 0;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_EBADF;
    return 0;
  }
  if (!FlushFileBuffers(slot->sys)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  int r;
  do {
    r = fsync((int)fd);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fdatasync(int64_t fd) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
#ifdef _WIN32
  return anl_os_fsync(fd);
#elif defined(__linux__)
  int r;
  do {
    r = fdatasync((int)fd);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_chmod(const char *path, int64_t len, uint32_t mode) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  DWORD attrs = GetFileAttributesA(buf);
  if (attrs == INVALID_FILE_ATTRIBUTES) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  if ((mode & 0222u) != 0u) attrs &= ~(DWORD)FILE_ATTRIBUTE_READONLY;
  else attrs |= (DWORD)FILE_ATTRIBUTE_READONLY;
  if (!SetFileAttributesA(buf, attrs)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  int r;
  do {
    r = chmod(buf, (mode_t)(mode & 07777u));
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  (void)mode;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fchmod(int64_t fd, uint32_t mode) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
#ifdef _WIN32
  (void)mode;
  errno = OS_ENOSYS;
  return 0;
#elif defined(__linux__)
  int r;
  do {
    r = fchmod((int)fd, (mode_t)(mode & 07777u));
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  (void)mode;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_chown(const char *path, int64_t len, int64_t uid, int64_t gid) {
  if (uid < -1 || gid < -1) {
    errno = ANL_EINVAL;
    return 0;
  }
#ifdef _WIN32
  (void)path;
  (void)len;
  (void)uid;
  (void)gid;
  errno = OS_ENOSYS;
  return 0;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  int r;
  do {
    r = chown(buf, (uid_t)uid, (gid_t)gid);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  (void)uid;
  (void)gid;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_fchown(int64_t fd, int64_t uid, int64_t gid) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (uid < -1 || gid < -1) {
    errno = ANL_EINVAL;
    return 0;
  }
#ifdef _WIN32
  (void)uid;
  (void)gid;
  errno = OS_ENOSYS;
  return 0;
#elif defined(__linux__)
  int r;
  do {
    r = fchown((int)fd, (uid_t)uid, (gid_t)gid);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 1 : 0;
#else
  (void)uid;
  (void)gid;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_flock(int64_t fd, uint32_t op) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if ((op & ~15u) != 0u) {
    errno = ANL_EINVAL;
    return -1;
  }
#ifdef _WIN32
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot == NULL) return -1;
  if (slot->kind != ANL_OS_WIN_HANDLE_FILE) {
    errno = ANL_EBADF;
    return -1;
  }
  DWORD lo = 0u, hi = 0xffffffffu;
  if ((op & 8u) != 0u) {
    if (!UnlockFile(slot->sys, lo, hi, lo, hi)) {
      errno = anl_win_map_winerror(GetLastError());
      return -1;
    }
    return 0;
  }
  DWORD flags = 0u;
  if ((op & 2u) != 0u) flags |= LOCKFILE_EXCLUSIVE_LOCK;
  if ((op & 4u) != 0u) flags |= LOCKFILE_FAIL_IMMEDIATELY;
  OVERLAPPED ov;
  memset(&ov, 0, sizeof ov);
  if (!LockFileEx(slot->sys, flags, 0u, lo, hi, &ov)) {
    DWORD err = GetLastError();
    errno = err == ERROR_LOCK_VIOLATION ? ANL_EAGAIN
             : anl_win_map_winerror(err);
    return -1;
  }
  return 0;
#elif defined(__linux__)
  int r;
  do {
    r = flock((int)fd, (int)op);
  } while (r < 0 && errno == EINTR);
  return r == 0 ? 0 : -1;
#else
  (void)op;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_fcntl_lock(int64_t fd, uint32_t cmd, uint32_t type,
                          uint32_t whence, int64_t start, int64_t len) {
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (whence > 2u || type > 2u) {
    errno = ANL_EINVAL;
    return -1;
  }
#ifdef _WIN32
  (void)cmd;
  (void)type;
  (void)whence;
  (void)start;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#elif defined(__linux__)
  if (cmd != (uint32_t)F_GETLK && cmd != (uint32_t)F_SETLK &&
      cmd != (uint32_t)F_SETLKW) {
    errno = ANL_EINVAL;
    return -1;
  }
  struct flock fl;
  memset(&fl, 0, sizeof fl);
  fl.l_type = (short)type;
  fl.l_whence = (short)whence;
  fl.l_start = (off_t)start;
  fl.l_len = (off_t)len;
  int r;
  do {
    r = fcntl((int)fd, (int)cmd, &fl);
  } while (r < 0 && errno == EINTR);
  if (r < 0) return -1;
  if (cmd == (uint32_t)F_GETLK) {
    if (fl.l_type == F_RDLCK) return 1;
    if (fl.l_type == F_WRLCK) return 2;
    return 0;
  }
  return 0;
#else
  (void)cmd;
  (void)type;
  (void)whence;
  (void)start;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

#ifdef _WIN32
static int os_win_socket_domain(uint32_t domain, int *out) {
  if (domain == 2u) { *out = AF_INET; return 1; }
  if (domain == 10u) { *out = AF_INET6; return 1; }
#ifdef AF_UNIX
  if (domain == 1u) { *out = AF_UNIX; return 1; }
#endif
  errno = ANL_EAFNOSUPPORT;
  return 0;
}

static int64_t os_win_make_socket(uint32_t domain, int type) {
  int af = 0;
  if (!os_win_socket_domain(domain, &af)) return -1;
  if (anl_win_wsa_startup() != 0) return -1;
  SOCKET s = socket(af, type, 0);
  if (s == INVALID_SOCKET) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return -1;
  }
  u_long nonblock = 1u;
  if (ioctlsocket(s, FIONBIO, &nonblock) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    closesocket(s);
    return -1;
  }
  int64_t fd = os_win_handle_register_impl((uintptr_t)s,
                                           ANL_OS_WIN_HANDLE_SOCKET);
  if (fd < 0) {
    int e = errno;
    closesocket(s);
    errno = e;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get(fd);
  if (slot != NULL) slot->fdflags |= 2u;
  return (int64_t)fd;
}

#endif

int64_t anl_os_socket_stream(uint32_t domain) {
#ifdef _WIN32
  return os_win_make_socket(domain, SOCK_STREAM);
#elif defined(__linux__)
  if (domain > (uint32_t)INT_MAX) {
    errno = ANL_EINVAL;
    return -1;
  }
  int fd = socket((int)domain, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  return (int64_t)fd;
#else
  (void)domain;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_socket_dgram(uint32_t domain) {
#ifdef _WIN32
  return os_win_make_socket(domain, SOCK_DGRAM);
#elif defined(__linux__)
  if (domain > (uint32_t)INT_MAX) {
    errno = ANL_EINVAL;
    return -1;
  }
  int fd = socket((int)domain, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  return (int64_t)fd;
#else
  (void)domain;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_bind_v4(int64_t fd, const char *ip, int64_t len, uint32_t port) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return 0;
  (void)slot;
  struct sockaddr_in addr;
  if (!os_win_parse_v4(ip, len, port, &addr)) return 0;
  if (bind(sock, (struct sockaddr *)&addr, (int)sizeof(addr)) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  struct sockaddr_in addr;
  if (!os_parse_v4(ip, len, port, &addr)) return 0;
  return bind((int)fd, (struct sockaddr *)&addr, (socklen_t)sizeof(addr)) == 0
             ? 1
             : 0;
#else
  (void)fd;
  (void)ip;
  (void)len;
  (void)port;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_listen(int64_t fd, uint32_t backlog) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return 0;
  (void)slot;
  if (backlog > 4096u) backlog = 4096u;
  if (listen(sock, (int)backlog) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (backlog > 4096u) backlog = 4096u;
  return listen((int)fd, (int)backlog) == 0 ? 1 : 0;
#else
  (void)fd;
  (void)backlog;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_accept(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  SOCKET cfd;
  do {
    cfd = accept(sock, NULL, NULL);
  } while (cfd == INVALID_SOCKET && WSAGetLastError() == WSAEINTR);
  if (cfd == INVALID_SOCKET) {
    int e = anl_win_map_wsa(WSAGetLastError());
    errno = e;
    return -1;
  }
  u_long nonblock = 1u;
  (void)ioctlsocket(cfd, FIONBIO, &nonblock);
  int64_t nfd = os_win_handle_register_impl((uintptr_t)cfd,
                                            ANL_OS_WIN_HANDLE_SOCKET);
  if (nfd < 0) {
    int e = errno;
    closesocket(cfd);
    errno = e;
    return -1;
  }
  anl_win_handle_slot *nslot = os_win_handle_get(nfd);
  if (nslot != NULL) nslot->fdflags |= 2u;
  return (int64_t)nfd;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  int cfd;
  do {
    cfd = accept4((int)fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
  } while (cfd < 0 && errno == EINTR);
  return (int64_t)cfd;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_connect_v4(int64_t fd, const char *ip, int64_t len, uint32_t port) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  struct sockaddr_in addr;
  if (!os_win_parse_v4(ip, len, port, &addr)) return -1;
  if (connect(sock, (struct sockaddr *)&addr, (int)sizeof(addr)) == 0) {
    return 0;
  }
  int werr = WSAGetLastError();
  if (werr == WSAEWOULDBLOCK || werr == WSAEINPROGRESS) {
    errno = ANL_EINPROGRESS;
    return -1;
  }
  errno = anl_win_map_wsa(werr);
  return -1;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  struct sockaddr_in addr;
  if (!os_parse_v4(ip, len, port, &addr)) return -1;
  return connect((int)fd, (struct sockaddr *)&addr,
                 (socklen_t)sizeof(addr)) == 0
             ? 0
             : -1;
#else
  (void)fd;
  (void)ip;
  (void)len;
  (void)port;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_sendto_v4(int64_t fd, const void *data, int64_t len,
                         const char *ip, int64_t ip_len, uint32_t port) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  struct sockaddr_in addr;
  if (!os_parse_v4(ip, ip_len, port, &addr)) return -1;
  static const unsigned char empty = 0;
  const void *buf = data != NULL ? data : (const void *)&empty;
  if (len > 0 && data == NULL) {
    errno = ANL_EINVAL;
    return -1;
  }
  ssize_t n;
  do {
    n = sendto((int)fd, buf, (size_t)len, MSG_NOSIGNAL | MSG_DONTWAIT,
               (const struct sockaddr *)&addr, (socklen_t)sizeof(addr));
  } while (n < 0 && errno == EINTR);
  return (int64_t)n;
#else
  (void)fd;
  (void)data;
  (void)len;
  (void)ip;
  (void)ip_len;
  (void)port;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_recvfrom_v4(int64_t fd, void *buf, int64_t max_len) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (max_len < 0 || (buf == NULL && max_len > 0)) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  static unsigned char empty = 0;
  void *rbuf = buf != NULL ? buf : (void *)&empty;
  struct sockaddr_in peer;
  socklen_t plen;
  ssize_t n;
  do {
    plen = (socklen_t)sizeof(peer);
    memset(&peer, 0, sizeof(peer));
    n = recvfrom((int)fd, rbuf, (size_t)max_len, MSG_DONTWAIT,
                 (struct sockaddr *)&peer, &plen);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  if (peer.sin_family == AF_INET &&
      inet_ntop(AF_INET, &peer.sin_addr, anl_os_recvfrom_ip,
                sizeof(anl_os_recvfrom_ip)) != NULL) {
    anl_os_recvfrom_port = (int64_t)ntohs(peer.sin_port);
  } else {
    anl_os_recvfrom_ip[0] = '\0';
    anl_os_recvfrom_port = -1;
  }
  return (int64_t)n;
#else
  (void)fd;
  (void)buf;
  (void)max_len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_recvfrom_v4_peer_ip(char *buf, int64_t cap) {
#ifdef __linux__
  if (buf == NULL || cap <= 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  size_t n = strlen(anl_os_recvfrom_ip);
  if ((int64_t)n >= cap) {
    errno = ANL_EINVAL;
    return -1;
  }
  memcpy(buf, anl_os_recvfrom_ip, n + 1u);
  return (int64_t)n;
#else
  (void)buf;
  (void)cap;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_recvfrom_v4_peer_port(void) {
#ifdef __linux__
  return anl_os_recvfrom_port;
#else
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_send(int64_t fd, const void *data, int64_t len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = ANL_EFAULT;
    return -1;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  while (total < len) {
    int n = send(sock, (const char *)p + total, (int)(len - total), 0);
    if (n == SOCKET_ERROR) {
      int e = anl_win_map_wsa(WSAGetLastError());
      errno = e;
      if (e == ANL_EINTR) continue;
      if (e == ANL_EAGAIN) return total;
      return total > 0 ? total : -1;
    }
    if (n == 0) break;
    total += (int64_t)n;
  }
  return total;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = EFAULT;
    return -1;
  }
  const unsigned char *p = (const unsigned char *)data;
  int64_t total = 0;
  while (total < len) {
    ssize_t n;
    do {
      n = send((int)fd, p + total, (size_t)(len - total), MSG_NOSIGNAL);
    } while (n < 0 && errno == EINTR);
    if (n < 0) {
      if (errno == EAGAIN || errno == EWOULDBLOCK) return total;
      return total > 0 ? total : -1;
    }
    if (n == 0) {
      if (total > 0) return total;
      errno = EIO;
      return -1;
    }
    total += (int64_t)n;
  }
  return total;
#else
  (void)fd;
  (void)data;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_recv(int64_t fd, void *buf, int64_t max_len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return 0;
  (void)slot;
  int n;
  do {
    n = recv(sock, (char *)buf, (int)max_len, 0);
  } while (n == SOCKET_ERROR && WSAGetLastError() == WSAEINTR);
  if (n == SOCKET_ERROR) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return 0;
  }
  return (int64_t)n;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = recv((int)fd, buf, (size_t)max_len, 0);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return 0;
  return (int64_t)n;
#else
  (void)fd;
  (void)buf;
  (void)max_len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_recv_into(int64_t fd, void *buf, int64_t len) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (buf == NULL || len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  int n;
  do {
    n = recv(sock, (char *)buf, (int)len, 0);
  } while (n == SOCKET_ERROR && WSAGetLastError() == WSAEINTR);
  if (n == SOCKET_ERROR) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return -1;
  }
  return (int64_t)n;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  if (buf == NULL || len < 0) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (len > ANL_OS_MAX_IO) len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = recv((int)fd, buf, (size_t)len, 0);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  return (int64_t)n;
#else
  (void)fd;
  (void)buf;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_local_port(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  struct sockaddr_in addr;
  int alen = (int)sizeof(addr);
  memset(&addr, 0, sizeof(addr));
  if (getsockname(sock, (struct sockaddr *)&addr, &alen) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return -1;
  }
  if (addr.sin_family != AF_INET) {
    errno = ANL_EAFNOSUPPORT;
    return -1;
  }
  return (int64_t)ntohs(addr.sin_port);
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  struct sockaddr_in addr;
  socklen_t len = (socklen_t)sizeof(addr);
  memset(&addr, 0, sizeof(addr));
  if (getsockname((int)fd, (struct sockaddr *)&addr, &len) != 0) return -1;
  if (addr.sin_family != AF_INET) {
    errno = EAFNOSUPPORT;
    return -1;
  }
  return (int64_t)ntohs(addr.sin_port);
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_set_reuseaddr(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return 0;
  (void)slot;
  int one = 1;
  if (setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, (const char *)&one,
                 (int)sizeof(one)) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  int one = 1;
  return setsockopt((int)fd, SOL_SOCKET, SO_REUSEADDR, &one,
                    (socklen_t)sizeof(one)) == 0
             ? 1
             : 0;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_setsockopt(int64_t fd, uint32_t level, uint32_t optname,
                          uint32_t optval) {
#ifdef __linux__
  if (fd < 0 || fd > (int64_t)INT_MAX) {
    errno = ANL_EBADF;
    return -1;
  }
  if (level != (uint32_t)SOL_SOCKET) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (optname != (uint32_t)SO_REUSEADDR &&
      optname != (uint32_t)SO_REUSEPORT &&
      optname != (uint32_t)SO_KEEPALIVE) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (optval > 1u) {
    errno = ANL_EINVAL;
    return -1;
  }
  int value = (int)optval;
  return setsockopt((int)fd, (int)level, (int)optname, &value,
                    (socklen_t)sizeof(value)) == 0
             ? 0
             : -1;
#else
  (void)fd;
  (void)level;
  (void)optname;
  (void)optval;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_setsockopt_ip_mreq(int64_t fd, uint32_t option,
                                  const char *group_ip, int64_t group_len,
                                  const char *iface_ip, int64_t iface_len) {
#ifdef __linux__
  if (fd < 0 || fd > (int64_t)INT_MAX) {
    errno = ANL_EBADF;
    return -1;
  }
  if (option != (uint32_t)IP_ADD_MEMBERSHIP &&
      option != (uint32_t)IP_DROP_MEMBERSHIP) {
    errno = ANL_EINVAL;
    return -1;
  }
  struct sockaddr_in group;
  struct sockaddr_in iface;
  if (!os_parse_v4(group_ip, group_len, 0u, &group)) return -1;
  if (!os_parse_v4(iface_ip, iface_len, 0u, &iface)) return -1;
  struct ip_mreq req;
  memset(&req, 0, sizeof(req));
  req.imr_multiaddr = group.sin_addr;
  req.imr_interface = iface.sin_addr;
  return setsockopt((int)fd, IPPROTO_IP, (int)option, &req,
                    (socklen_t)sizeof(req)) == 0
             ? 0
             : -1;
#else
  (void)fd;
  (void)option;
  (void)group_ip;
  (void)group_len;
  (void)iface_ip;
  (void)iface_len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_setsockopt_ip_u8(int64_t fd, uint32_t option, uint32_t value) {
#ifdef __linux__
  if (fd < 0 || fd > (int64_t)INT_MAX) {
    errno = ANL_EBADF;
    return -1;
  }
  if (option != (uint32_t)IP_MULTICAST_TTL &&
      option != (uint32_t)IP_MULTICAST_LOOP) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (value > 255u) {
    errno = ANL_EINVAL;
    return -1;
  }
  unsigned char optval = (unsigned char)value;
  return setsockopt((int)fd, IPPROTO_IP, (int)option, &optval,
                    (socklen_t)sizeof(optval)) == 0
             ? 0
             : -1;
#else
  (void)fd;
  (void)option;
  (void)value;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_getsockopt_ip_u8(int64_t fd, uint32_t option) {
#ifdef __linux__
  if (fd < 0 || fd > (int64_t)INT_MAX) {
    errno = ANL_EBADF;
    return -1;
  }
  if (option != (uint32_t)IP_MULTICAST_TTL &&
      option != (uint32_t)IP_MULTICAST_LOOP) {
    errno = ANL_EINVAL;
    return -1;
  }
  unsigned char optval = 0;
  socklen_t optlen = (socklen_t)sizeof(optval);
  if (getsockopt((int)fd, IPPROTO_IP, (int)option, &optval, &optlen) != 0)
    return -1;
  if (optlen != (socklen_t)sizeof(optval)) {
    errno = ANL_EINVAL;
    return -1;
  }
  return (int64_t)optval;
#else
  (void)fd;
  (void)option;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_socket_error(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return -1;
  (void)slot;
  int err = 0;
  int len = (int)sizeof(err);
  if (getsockopt(sock, SOL_SOCKET, SO_ERROR, (char *)&err, &len) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return -1;
  }
  return (int64_t)(err == 0 ? 0 : anl_win_map_wsa(err));
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  int err = 0;
  socklen_t len = (socklen_t)sizeof(err);
  if (getsockopt((int)fd, SOL_SOCKET, SO_ERROR, &err, &len) != 0) return -1;
  return (int64_t)err;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int anl_os_shutdown(int64_t fd, uint32_t how) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (how > 2u) {
    errno = ANL_EINVAL;
    return 0;
  }
  anl_win_handle_slot *slot = NULL;
  SOCKET sock = INVALID_SOCKET;
  if (!os_win_sock_from_fd(fd, &slot, &sock)) return 0;
  (void)slot;
  if (shutdown(sock, (int)how) != 0) {
    errno = anl_win_map_wsa(WSAGetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  if (how > 2u) {
    errno = ANL_EINVAL;
    return 0;
  }
  return shutdown((int)fd, (int)how) == 0 ? 1 : 0;
#else
  (void)fd;
  (void)how;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_pipe(void) {
#ifdef _WIN32
  HANDLE r = NULL, w = NULL;
  if (!CreatePipe(&r, &w, NULL, 0)) {
    errno = anl_win_map_winerror(GetLastError());
    return -1;
  }
  int64_t rfd = os_win_handle_register_impl((uintptr_t)r,
                                            ANL_OS_WIN_HANDLE_FILE);
  if (rfd < 0) {
    int e = errno;
    CloseHandle(r); CloseHandle(w);
    errno = e;
    return -1;
  }
  int64_t wfd = os_win_handle_register_impl((uintptr_t)w,
                                            ANL_OS_WIN_HANDLE_FILE);
  if (wfd < 0) {
    int e = errno;
    CloseHandle(r); CloseHandle(w);
    errno = e;
    return -1;
  }
  anl_win_handle_slot *rslot = os_win_handle_get(rfd);
  anl_win_handle_slot *wslot = os_win_handle_get(wfd);
  if (rslot != NULL) rslot->fdflags |= 1u;
  if (wslot != NULL) wslot->fdflags |= 1u;
  anl_pipe_write_fd = (int64_t)wfd;
  return (int64_t)rfd;
#elif defined(__linux__)
  int fds[2];
  if (pipe2(fds, O_CLOEXEC) != 0) return -1;
  anl_pipe_write_fd = (int64_t)fds[1];
  return (int64_t)fds[0];
#else
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_pipe_write(void) {
  return anl_pipe_write_fd;
}

int64_t anl_os_dup(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  uintptr_t dup = 0;
  uint32_t kind = 0;
  if (!os_win_dup_underlying(slot, &dup, &kind)) return -1;
  uint32_t flags = slot->fdflags & 2u;
  int64_t nfd = os_win_handle_register_impl(dup, kind);
  if (nfd < 0) {
    int e = errno;
    if (kind == ANL_OS_WIN_HANDLE_SOCKET) closesocket((SOCKET)dup);
    else CloseHandle((HANDLE)dup);
    errno = e;
    return -1;
  }
  anl_win_handle_slot *nslot = os_win_handle_get(nfd);
  if (nslot != NULL) nslot->fdflags = flags;
  return (int64_t)nfd;
#elif defined(__linux__)
  int r;
  do {
    r = fcntl((int)fd, F_DUPFD_CLOEXEC, 0);
  } while (r < 0 && errno == EINTR);
  return (int64_t)r;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_dup2(int64_t oldfd, int64_t newfd) {
#ifdef _WIN32
  if (oldfd == newfd) {
    errno = ANL_EINVAL;
    return -1;
  }
  if (oldfd < 0 || newfd <= 0 ||
      (uint64_t)newfd > (uint64_t)ANL_OS_WIN_MAX_HANDLES) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)oldfd);
  if (slot == NULL) return -1;
  uint32_t flags = (slot->fdflags & 2u) | 1u;
  uintptr_t dup = 0;
  uint32_t kind = 0;
  if (!os_win_dup_underlying(slot, &dup, &kind)) return -1;
  size_t index = (size_t)(newfd - 1);
  anl_win_handle_slot *target = &anl_win_handle_slots[index];
  if (target->in_use != 0) {
    os_win_slot_close_underlying(target);
  }
  int64_t out = os_win_register_slot_at(index, dup, kind, flags);
  if (out < 0) {
    int e = errno;
    if (kind == ANL_OS_WIN_HANDLE_SOCKET) closesocket((SOCKET)dup);
    else CloseHandle((HANDLE)dup);
    errno = e;
    return -1;
  }
  return newfd;
#elif defined(__linux__)
  if (oldfd == newfd) {
    errno = ANL_EINVAL;
    return -1;
  }
  int r;
  do {
    r = dup3((int)oldfd, (int)newfd, O_CLOEXEC);
  } while (r < 0 && errno == EINTR);
  if (r < 0) return -1;
  return newfd;
#else
  (void)oldfd;
  (void)newfd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_fcntl(int64_t fd, uint32_t cmd, int64_t arg) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  switch (cmd) {
    case 1u: /* F_GETFD */
      return (slot->fdflags & 1u) != 0u ? 1 : 0;
    case 2u: /* F_SETFD */
      if ((arg & 1) != 0) slot->fdflags |= 1u;
      else slot->fdflags &= ~1u;
      return 0;
    case 3u: /* F_GETFL */
      return (slot->fdflags & 2u) != 0u ? 2048 : 0;
    case 4u: /* F_SETFL */
      if ((arg & 2048) != 0) slot->fdflags |= 2u;
      else slot->fdflags &= ~2u;
      if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) {
        u_long mode = (slot->fdflags & 2u) != 0u ? 1u : 0u;
        (void)ioctlsocket((SOCKET)(uintptr_t)slot->sys, FIONBIO, &mode);
      }
      return 0;
    case 1030u: { /* F_DUPFD_CLOEXEC */
      int64_t nfd = anl_os_dup(fd);
      if (nfd < 0) return -1;
      anl_win_handle_slot *nslot = os_win_handle_get((int64_t)nfd);
      if (nslot != NULL) nslot->fdflags |= 1u;
      return nfd;
    }
    default:
      errno = ANL_ENOSYS;
      return -1;
  }
#elif defined(__linux__)
  int r;
  do {
    r = fcntl((int)fd, (int)cmd, arg);
  } while (r < 0 && errno == EINTR);
  return (int64_t)r;
#else
  (void)fd;
  (void)cmd;
  (void)arg;
  errno = OS_ENOSYS;
  return -1;
#endif
}

#ifdef __linux__
static int64_t anl_os_kind_from_mode(mode_t mode) {
  if (S_ISREG(mode)) return 1;
  if (S_ISDIR(mode)) return 2;
  if (S_ISLNK(mode)) return 3;
  return 4;
}
#endif

int64_t anl_os_stat_size(const char *path, int64_t len) {
#ifdef _WIN32
  os_win_file_info info;
  if (!os_win_file_info_path(path, len, &info)) return -1;
  return (int64_t)info.size;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (int64_t)st.st_size;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_stat_mode(const char *path, int64_t len) {
#ifdef _WIN32
  os_win_file_info info;
  if (!os_win_file_info_path(path, len, &info)) return -1;
  return os_win_attrs_mode(info.attrs);
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (int64_t)(st.st_mode & 07777);
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_stat_mtime(const char *path, int64_t len) {
#ifdef _WIN32
  os_win_file_info info;
  if (!os_win_file_info_path(path, len, &info)) return -1;
  return (int64_t)info.mtime;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (int64_t)st.st_mtime;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_stat_kind(const char *path, int64_t len) {
#ifdef _WIN32
  return os_win_kind_path(path, len);
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  struct stat st;
  if (lstat(buf, &st) != 0) return 0;
  return anl_os_kind_from_mode(st.st_mode);
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_fstat_size(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  os_win_file_info info;
  if (!os_win_file_info_handle(slot, &info)) return -1;
  return (int64_t)info.size;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (int64_t)st.st_size;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_fstat_mode(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  os_win_file_info info;
  if (!os_win_file_info_handle(slot, &info)) return -1;
  return os_win_attrs_mode(info.attrs);
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (int64_t)(st.st_mode & 07777);
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_fstat_mtime(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return -1;
  os_win_file_info info;
  if (!os_win_file_info_handle(slot, &info)) return -1;
  return (int64_t)info.mtime;
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (int64_t)st.st_mtime;
#else
  (void)fd;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_fstat_kind(int64_t fd) {
#ifdef _WIN32
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  anl_win_handle_slot *slot = os_win_handle_get((int64_t)fd);
  if (slot == NULL) return 0;
  if (slot->kind == ANL_OS_WIN_HANDLE_SOCKET) return 4;
  os_win_file_info info;
  if (!os_win_file_info_handle(slot, &info)) return 0;
  return os_win_attrs_kind(info.attrs);
#elif defined(__linux__)
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return 0;
  return anl_os_kind_from_mode(st.st_mode);
#else
  (void)fd;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_rename(const char *oldp, int64_t oldlen, const char *newp, int64_t newlen) {
#ifdef _WIN32
  char oldbuf[ANL_OS_PATH_MAX + 1];
  char newbuf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(oldp, oldlen, oldbuf, sizeof(oldbuf))) return 0;
  if (!os_win_path_backslash_copy(newp, newlen, newbuf, sizeof(newbuf))) return 0;
  if (!MoveFileExA(oldbuf, newbuf, MOVEFILE_REPLACE_EXISTING)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  char oldbuf[ANL_OS_PATH_MAX + 1];
  char newbuf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(oldp, oldlen, oldbuf, sizeof(oldbuf), ENAMETOOLONG)) return 0;
  if (!os_copy_cstr(newp, newlen, newbuf, sizeof(newbuf), ENAMETOOLONG)) return 0;
  return rename(oldbuf, newbuf) == 0 ? 1 : 0;
#else
  (void)oldp;
  (void)oldlen;
  (void)newp;
  (void)newlen;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_unlink(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  if (DeleteFileA(buf)) return 1;
  DWORD err = GetLastError();
  DWORD attrs = GetFileAttributesA(buf);
  if (attrs != INVALID_FILE_ATTRIBUTES &&
      (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0u &&
      (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0u) {
    if (RemoveDirectoryA(buf)) return 1;
    err = GetLastError();
  }
  errno = anl_win_map_winerror(err);
  return 0;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return unlink(buf) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_mkdir(const char *path, int64_t len, uint32_t mode) {
#ifdef _WIN32
  (void)mode;
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  if (!CreateDirectoryA(buf, NULL)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return mkdir(buf, (mode_t)(mode & 07777u)) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  (void)mode;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_rmdir(const char *path, int64_t len) {
#ifdef _WIN32
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(path, len, buf, sizeof(buf))) return 0;
  if (!RemoveDirectoryA(buf)) {
    errno = anl_win_map_winerror(GetLastError());
    return 0;
  }
  return 1;
#elif defined(__linux__)
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return rmdir(buf) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_symlink(const char *target, int64_t tlen, const char *path, int64_t plen) {
#ifdef _WIN32
  char targetbuf[ANL_OS_PATH_MAX + 1];
  char pathbuf[ANL_OS_PATH_MAX + 1];
  if (!os_win_path_backslash_copy(target, tlen, targetbuf, sizeof(targetbuf))) return 0;
  if (!os_win_path_backslash_copy(path, plen, pathbuf, sizeof(pathbuf))) return 0;
  DWORD flags = 0;
  DWORD tattr = GetFileAttributesA(targetbuf);
  if (tattr != INVALID_FILE_ATTRIBUTES &&
      (tattr & FILE_ATTRIBUTE_DIRECTORY) != 0u) {
    flags = SYMBOLIC_LINK_FLAG_DIRECTORY;
  }
  if (!CreateSymbolicLinkA(pathbuf, targetbuf, flags)) {
    DWORD err = GetLastError();
    errno = err == ERROR_PRIVILEGE_NOT_HELD ? ANL_EACCES
                                             : anl_win_map_winerror(err);
    return 0;
  }
  return 1;
#elif defined(__linux__)
  char targetbuf[ANL_OS_PATH_MAX + 1];
  char pathbuf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(target, tlen, targetbuf, sizeof(targetbuf), ENAMETOOLONG)) return 0;
  if (!os_copy_cstr(path, plen, pathbuf, sizeof(pathbuf), ENAMETOOLONG)) return 0;
  return symlink(targetbuf, pathbuf) == 0 ? 1 : 0;
#else
  (void)target;
  (void)tlen;
  (void)path;
  (void)plen;
  errno = OS_ENOSYS;
  return 0;
#endif
}

#define ANL_IO_URING_MAX_RINGS 64
#define ANL_IO_URING_MAX_REQUESTS 128
#define ANL_IO_URING_MAX_PEEK 64

#ifdef __linux__
#include <stdlib.h>

#define ANL_IO_URING_OFF_SQ_RING 0ULL
#define ANL_IO_URING_OFF_CQ_RING 0x8000000ULL
#define ANL_IO_URING_OFF_SQES 0x10000000ULL
#define ANL_IO_URING_FEAT_SINGLE_MMAP (1U << 0)
#define ANL_IO_URING_ENTER_GETEVENTS 1U
#define ANL_IO_URING_OP_NOP 0
#define ANL_IO_URING_OP_POLL_ADD 6
#define ANL_IO_URING_OP_ACCEPT 13
#define ANL_IO_URING_OP_CONNECT 16
#define ANL_IO_URING_OP_TIMEOUT 11
#define ANL_IO_URING_OP_CLOSE 19
#define ANL_IO_URING_OP_READ 22
#define ANL_IO_URING_OP_WRITE 23

struct anl_io_sqring_offsets {
  uint32_t head;
  uint32_t tail;
  uint32_t ring_mask;
  uint32_t ring_entries;
  uint32_t flags;
  uint32_t dropped;
  uint32_t array;
  uint32_t resv1;
  uint64_t resv2;
};

struct anl_io_cqring_offsets {
  uint32_t head;
  uint32_t tail;
  uint32_t ring_mask;
  uint32_t ring_entries;
  uint32_t overflow;
  uint32_t cqes;
  uint32_t flags;
  uint32_t resv1;
  uint64_t resv2;
};

struct anl_io_uring_params {
  uint32_t sq_entries;
  uint32_t cq_entries;
  uint32_t flags;
  uint32_t sq_thread_cpu;
  uint32_t sq_thread_idle;
  uint32_t features;
  uint32_t wq_fd;
  uint32_t resv[3];
  struct anl_io_sqring_offsets sq_off;
  struct anl_io_cqring_offsets cq_off;
};

struct anl_io_uring_sqe {
  uint8_t opcode;
  uint8_t flags;
  uint16_t ioprio;
  int32_t fd;
  uint64_t off;
  uint64_t addr;
  uint32_t len;
  uint32_t op_flags;
  uint64_t user_data;
  uint16_t buf_index;
  uint16_t personality;
  int32_t splice_fd_in;
  uint64_t addr3;
  uint64_t pad2;
};

struct anl_io_uring_cqe {
  uint64_t user_data;
  int32_t res;
  uint32_t flags;
};

struct anl_kernel_timespec {
  int64_t tv_sec;
  int64_t tv_nsec;
};

_Static_assert(sizeof(struct anl_io_uring_params) == 120,
               "io_uring_params layout");
_Static_assert(sizeof(struct anl_io_uring_sqe) == 64,
               "io_uring_sqe layout");
_Static_assert(sizeof(struct anl_io_uring_cqe) == 16,
               "io_uring_cqe layout");

struct anl_io_ring_req {
  int in_use;
  uint64_t user_data;
  struct anl_kernel_timespec ts;
  struct sockaddr_in addr;
};

struct anl_io_ring {
  int in_use;
  uint32_t gen;
  int fd;
  void *sq_ptr;
  size_t sq_len;
  void *cq_ptr;
  size_t cq_len;
  void *sqes_ptr;
  size_t sqes_len;
  uint32_t *sq_head;
  uint32_t *sq_tail;
  uint32_t *sq_mask;
  uint32_t *sq_array;
  uint32_t *cq_head;
  uint32_t *cq_tail;
  uint32_t *cq_mask;
  uint32_t *cq_overflow;
  struct anl_io_uring_sqe *sqes;
  struct anl_io_uring_cqe *cqes;
  uint32_t sq_entries;
  uint32_t cq_entries;
  uint64_t next_user_data;
  struct anl_io_ring_req reqs[ANL_IO_URING_MAX_REQUESTS];
};

typedef struct anl_io_cqe_snapshot {
  uint64_t user_data;
  int32_t res;
  uint32_t flags;
} anl_io_cqe_snapshot;

/* One fixed 64-entry completion snapshot per thread for the most recent
 * io_uring_peek call, matching the os.epoll_wait ready-buffer model. */
static _Thread_local anl_io_cqe_snapshot anl_io_peek[ANL_IO_URING_MAX_PEEK];
static _Thread_local uint64_t anl_io_peek_count = 0;

static struct anl_io_ring anl_io_rings[ANL_IO_URING_MAX_RINGS];

static size_t os_io_page_align(size_t n) {
  int64_t ps = sysconf(_SC_PAGESIZE);
  size_t page = (ps > 0) ? (size_t)ps : (size_t)4096;
  if (page == 0u || (page & (page - 1u)) != 0u) page = (size_t)4096;
  size_t rem = n % page;
  if (rem == 0u) return n;
  return n + (page - rem);
}

static int os_io_off_in_bounds(uint32_t off, size_t width, size_t len) {
  size_t o = (size_t)off;
  return o <= len && len - o >= width;
}

static int64_t os_io_monotonic_ns(void) {
  struct timespec ts;
  memset(&ts, 0, sizeof ts);
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
  return (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
}

static int64_t os_io_ring_encode(const struct anl_io_ring *r, size_t slot) {
  uint32_t gen = r->gen != 0u ? r->gen : 1u;
  uint64_t h = ((uint64_t)gen << 32) | (uint64_t)(slot + 1u);
  return (int64_t)h;
}

static struct anl_io_ring *os_io_ring_get_unlocked(int64_t handle,
                                                    size_t *slot_out) {
  if (handle <= 0) {
    errno = ANL_EBADF;
    return NULL;
  }
  uint64_t u = (uint64_t)handle;
  uint32_t low = (uint32_t)(u & 0xffffffffu);
  uint32_t gen = (uint32_t)(u >> 32);
  if (low == 0u || low > (uint32_t)ANL_IO_URING_MAX_RINGS) {
    errno = ANL_EBADF;
    return NULL;
  }
  size_t slot = (size_t)(low - 1u);
  struct anl_io_ring *r = &anl_io_rings[slot];
  if (r->in_use != 1 || r->gen != gen) {
    errno = ANL_EBADF;
    return NULL;
  }
  if (slot_out != NULL) *slot_out = slot;
  return r;
}

static struct anl_io_ring *os_io_ring_get(int64_t handle, size_t *slot_out) {
  pthread_mutex_lock(&g_os_table_lock);
  struct anl_io_ring *r = os_io_ring_get_unlocked(handle, slot_out);
  pthread_mutex_unlock(&g_os_table_lock);
  return r;
}

static void os_io_ring_release_reserved(size_t slot) {
  pthread_mutex_lock(&g_os_table_lock);
  anl_io_rings[slot].in_use = 0;
  pthread_mutex_unlock(&g_os_table_lock);
}

static uint64_t os_io_ring_next_user_data(struct anl_io_ring *r) {
  uint64_t ud = r->next_user_data;
  if (ud == 0u) ud = 1u;
  r->next_user_data = ud + 1u;
  if (r->next_user_data == 0u) r->next_user_data = 1u;
  return ud;
}

static int os_io_ring_reserve_sqe(struct anl_io_ring *r, uint32_t *out_tail,
                                  uint32_t *out_idx) {
  uint32_t head = __atomic_load_n(r->sq_head, __ATOMIC_ACQUIRE);
  uint32_t tail = __atomic_load_n(r->sq_tail, __ATOMIC_ACQUIRE);
  if ((uint32_t)(tail - head) >= r->sq_entries) {
#if defined(SYS_io_uring_enter)
    uint32_t pending = tail - head;
    int64_t rr;
    do {
      rr = syscall(SYS_io_uring_enter, (int)r->fd, (unsigned)pending,
                   0u, 0u, (void *)0, 0);
    } while (rr < 0 && errno == EINTR);
#else
    errno = OS_ENOSYS;
#endif
    head = __atomic_load_n(r->sq_head, __ATOMIC_ACQUIRE);
    tail = __atomic_load_n(r->sq_tail, __ATOMIC_ACQUIRE);
    if ((uint32_t)(tail - head) >= r->sq_entries) {
      errno = EAGAIN;
      return 0;
    }
  }
  uint32_t mask = __atomic_load_n(r->sq_mask, __ATOMIC_RELAXED);
  *out_tail = tail;
  *out_idx = tail & mask;
  return 1;
}

static void os_io_ring_fill_timeout_sqe(struct anl_io_uring_sqe *sqe,
                                        struct anl_kernel_timespec *ts,
                                        uint64_t ud) {
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_TIMEOUT;
  sqe->fd = -1;
  sqe->addr = (uint64_t)(uintptr_t)ts;
  sqe->len = 1u;
  sqe->off = 0u;
  sqe->user_data = ud;
}

static uint64_t os_io_ring_alloc_req(struct anl_io_ring *r,
                                     struct anl_io_ring_req **slot_out) {
  for (size_t i = 0; i < (size_t)ANL_IO_URING_MAX_REQUESTS; ++i) {
    if (r->reqs[i].in_use == 0) {
      uint64_t ud = os_io_ring_next_user_data(r);
      memset(&r->reqs[i], 0, sizeof r->reqs[i]);
      r->reqs[i].in_use = 1;
      r->reqs[i].user_data = ud;
      if (slot_out != NULL) *slot_out = &r->reqs[i];
      return ud;
    }
  }
  errno = EAGAIN;
  return 0u;
}

static uint64_t os_io_ring_alloc_user_data(struct anl_io_ring *r) {
  return os_io_ring_alloc_req(r, NULL);
}
#endif

int64_t anl_os_io_uring_init(uint32_t entries) {
#ifdef __linux__
#if defined(SYS_io_uring_setup)
  if (entries == 0u || entries > 4096u) {
    errno = ANL_EINVAL;
    return -1;
  }
  pthread_mutex_lock(&g_os_table_lock);
  size_t slot = (size_t)ANL_IO_URING_MAX_RINGS;
  for (size_t i = 0; i < (size_t)ANL_IO_URING_MAX_RINGS; ++i) {
    if (anl_io_rings[i].in_use == 0) {
      slot = i;
      anl_io_rings[i].in_use = 2;
      break;
    }
  }
  pthread_mutex_unlock(&g_os_table_lock);
  if (slot == (size_t)ANL_IO_URING_MAX_RINGS) {
    errno = ANL_EMFILE;
    return -1;
  }
  uint32_t want = 1u;
  while (want < entries) want <<= 1;
  _Alignas(8) unsigned char params_raw[256];
  memset(params_raw, 0, sizeof params_raw);
  struct anl_io_uring_params *p =
      (struct anl_io_uring_params *)(void *)params_raw;
  int64_t fd = syscall(SYS_io_uring_setup, (unsigned)want, p);
  if (fd < 0) {
    os_io_ring_release_reserved(slot);
    return -1;
  }
  int fail = 0;
  if (p->sq_entries != want ||
      (p->sq_entries & (p->sq_entries - 1u)) != 0u ||
      p->cq_entries < p->sq_entries ||
      (p->cq_entries & (p->cq_entries - 1u)) != 0u) {
    fail = 1;
  }
  size_t raw_sq_len = (size_t)p->sq_off.array +
                      (size_t)p->sq_entries * (size_t)4u;
  size_t raw_cq_len = (size_t)p->cq_off.cqes +
                      (size_t)p->cq_entries * (size_t)16u;
  size_t raw_sqes_len = (size_t)p->sq_entries * (size_t)64u;
  if (!fail) {
    if (!os_io_off_in_bounds(p->sq_off.head, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.tail, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.ring_mask, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.ring_entries, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.flags, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.dropped, 4u, raw_sq_len) ||
        !os_io_off_in_bounds(p->sq_off.array, 4u, raw_sq_len) ||
        (p->sq_off.head % 4u) != 0u || (p->sq_off.tail % 4u) != 0u ||
        (p->sq_off.ring_mask % 4u) != 0u ||
        (p->sq_off.array % 4u) != 0u ||
        !os_io_off_in_bounds(p->cq_off.head, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.tail, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.ring_mask, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.ring_entries, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.overflow, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.flags, 4u, raw_cq_len) ||
        !os_io_off_in_bounds(p->cq_off.cqes, 16u, raw_cq_len) ||
        (p->cq_off.head % 4u) != 0u || (p->cq_off.tail % 4u) != 0u ||
        (p->cq_off.ring_mask % 4u) != 0u ||
        (p->cq_off.overflow % 4u) != 0u ||
        (p->cq_off.cqes % 8u) != 0u) {
      fail = 1;
    }
  }
  if (fail) {
    close((int)fd);
    os_io_ring_release_reserved(slot);
    errno = ANL_EINVAL;
    return -1;
  }
  size_t sq_len = os_io_page_align(raw_sq_len);
  size_t cq_len = os_io_page_align(raw_cq_len);
  size_t sqes_len = os_io_page_align(raw_sqes_len);
  void *sq_ptr = NULL;
  void *cq_ptr = NULL;
  void *sqes_ptr = NULL;
  int single = (p->features & ANL_IO_URING_FEAT_SINGLE_MMAP) != 0u;
  if (single) {
    size_t ring_len = sq_len > cq_len ? sq_len : cq_len;
    void *m = mmap(NULL, ring_len, PROT_READ | PROT_WRITE, MAP_SHARED,
                   (int)fd, (off_t)ANL_IO_URING_OFF_SQ_RING);
    if (m == MAP_FAILED) {
      int e = errno != 0 ? errno : ENOMEM;
      close((int)fd);
      os_io_ring_release_reserved(slot);
      errno = e;
      return -1;
    }
    sq_ptr = m;
    cq_ptr = m;
    sq_len = ring_len;
    cq_len = ring_len;
  } else {
    sq_ptr = mmap(NULL, sq_len, PROT_READ | PROT_WRITE, MAP_SHARED, (int)fd,
                  (off_t)ANL_IO_URING_OFF_SQ_RING);
    if (sq_ptr == MAP_FAILED) {
      int e = errno != 0 ? errno : ENOMEM;
      close((int)fd);
      os_io_ring_release_reserved(slot);
      errno = e;
      return -1;
    }
    cq_ptr = mmap(NULL, cq_len, PROT_READ | PROT_WRITE, MAP_SHARED, (int)fd,
                  (off_t)ANL_IO_URING_OFF_CQ_RING);
    if (cq_ptr == MAP_FAILED) {
      int e = errno != 0 ? errno : ENOMEM;
      munmap(sq_ptr, sq_len);
      close((int)fd);
      os_io_ring_release_reserved(slot);
      errno = e;
      return -1;
    }
  }
  sqes_ptr = mmap(NULL, sqes_len, PROT_READ | PROT_WRITE, MAP_SHARED, (int)fd,
                  (off_t)ANL_IO_URING_OFF_SQES);
  if (sqes_ptr == MAP_FAILED) {
    int e = errno != 0 ? errno : ENOMEM;
    if (sq_ptr != NULL && sq_ptr == cq_ptr) {
      munmap(sq_ptr, sq_len);
    } else {
      if (cq_ptr != NULL) munmap(cq_ptr, cq_len);
      if (sq_ptr != NULL) munmap(sq_ptr, sq_len);
    }
    close((int)fd);
    os_io_ring_release_reserved(slot);
    errno = e;
    return -1;
  }
  struct anl_io_ring *r = &anl_io_rings[slot];
  unsigned char *sq_base = (unsigned char *)sq_ptr;
  unsigned char *cq_base = (unsigned char *)cq_ptr;
  uint32_t *sq_ring_mask = (uint32_t *)(void *)(sq_base + p->sq_off.ring_mask);
  uint32_t *sq_ring_entries =
      (uint32_t *)(void *)(sq_base + p->sq_off.ring_entries);
  uint32_t *cq_ring_mask = (uint32_t *)(void *)(cq_base + p->cq_off.ring_mask);
  uint32_t *cq_ring_entries =
      (uint32_t *)(void *)(cq_base + p->cq_off.ring_entries);
  uint32_t sq_mask_val = *sq_ring_mask;
  uint32_t sq_entries_val = *sq_ring_entries;
  uint32_t cq_mask_val = *cq_ring_mask;
  uint32_t cq_entries_val = *cq_ring_entries;
  if (sq_entries_val != p->sq_entries ||
      sq_mask_val + 1u != sq_entries_val ||
      cq_entries_val != p->cq_entries ||
      cq_mask_val + 1u != cq_entries_val) {
    if (sq_ptr != NULL && sq_ptr == cq_ptr) {
      munmap(sq_ptr, sq_len);
    } else {
      if (cq_ptr != NULL) munmap(cq_ptr, cq_len);
      if (sq_ptr != NULL) munmap(sq_ptr, sq_len);
    }
    munmap(sqes_ptr, sqes_len);
    close((int)fd);
    os_io_ring_release_reserved(slot);
    errno = ANL_EINVAL;
    return -1;
  }
  pthread_mutex_lock(&g_os_table_lock);
  if (r->gen == 0u || r->gen >= 0x7fffu) r->gen = 1u;
  memset(r->reqs, 0, sizeof r->reqs);
  r->fd = (int)fd;
  r->sq_ptr = sq_ptr;
  r->sq_len = sq_len;
  r->cq_ptr = cq_ptr;
  r->cq_len = cq_len;
  r->sqes_ptr = sqes_ptr;
  r->sqes_len = sqes_len;
  r->sq_head = (uint32_t *)(void *)(sq_base + p->sq_off.head);
  r->sq_tail = (uint32_t *)(void *)(sq_base + p->sq_off.tail);
  r->sq_mask = (uint32_t *)(void *)(sq_base + p->sq_off.ring_mask);
  r->sq_array = (uint32_t *)(void *)(sq_base + p->sq_off.array);
  r->cq_head = (uint32_t *)(void *)(cq_base + p->cq_off.head);
  r->cq_tail = (uint32_t *)(void *)(cq_base + p->cq_off.tail);
  r->cq_mask = (uint32_t *)(void *)(cq_base + p->cq_off.ring_mask);
  r->cq_overflow = (uint32_t *)(void *)(cq_base + p->cq_off.overflow);
  r->sqes = (struct anl_io_uring_sqe *)(void *)sqes_ptr;
  r->cqes = (struct anl_io_uring_cqe *)(void *)(cq_base + p->cq_off.cqes);
  r->sq_entries = p->sq_entries;
  r->cq_entries = p->cq_entries;
  r->next_user_data = 1u;
  r->in_use = 1;
  int64_t handle = (int64_t)os_io_ring_encode(r, slot);
  pthread_mutex_unlock(&g_os_table_lock);
  return handle;
#else
  (void)entries;
  errno = OS_ENOSYS;
  return -1;
#endif
#else
  (void)entries;
  errno = OS_ENOSYS;
  return -1;
#endif
}

uint64_t anl_os_io_uring_prep_nop(int64_t handle) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_next_user_data(r);
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_NOP;
  sqe->fd = -1;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_timeout(int64_t handle, uint64_t timeout_ms) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (timeout_ms == 0u) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  struct anl_io_ring_req *slot = NULL;
  for (size_t i = 0; i < (size_t)ANL_IO_URING_MAX_REQUESTS; ++i) {
    if (r->reqs[i].in_use == 0) {
      slot = &r->reqs[i];
      break;
    }
  }
  if (slot == NULL) {
    errno = EAGAIN;
    return 0u;
  }
  uint64_t ud = os_io_ring_next_user_data(r);
  slot->in_use = 1;
  slot->user_data = ud;
  slot->ts.tv_sec = (int64_t)(timeout_ms / 1000u);
  slot->ts.tv_nsec = (int64_t)((timeout_ms % 1000u) * 1000000u);
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  os_io_ring_fill_timeout_sqe(sqe, &slot->ts, ud);
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)timeout_ms;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_read(int64_t handle, int64_t fd,
                                   uint64_t buf_addr, uint32_t len,
                                   uint64_t offset) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  if (buf_addr == 0u || len == 0u || len > 16u * 1024u * 1024u) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_alloc_user_data(r);
  if (ud == 0u) return 0u;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_READ;
  sqe->fd = (int32_t)fd;
  sqe->off = offset;
  sqe->addr = buf_addr;
  sqe->len = len;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  (void)buf_addr;
  (void)len;
  (void)offset;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_write(int64_t handle, int64_t fd,
                                    uint64_t buf_addr, uint32_t len,
                                    uint64_t offset) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  if (buf_addr == 0u || len == 0u || len > 16u * 1024u * 1024u) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_alloc_user_data(r);
  if (ud == 0u) return 0u;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_WRITE;
  sqe->fd = (int32_t)fd;
  sqe->off = offset;
  sqe->addr = buf_addr;
  sqe->len = len;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  (void)buf_addr;
  (void)len;
  (void)offset;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_poll(int64_t handle, int64_t fd,
                                   uint32_t events) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  if (events == 0u || events > 7u) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint32_t mask = 0u;
  if ((events & 1u) != 0u) mask |= 0x001u; /* POLLIN */
  if ((events & 2u) != 0u) mask |= 0x004u; /* POLLOUT */
  if ((events & 4u) != 0u) mask |= 0x018u; /* POLLERR | POLLHUP */
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_alloc_user_data(r);
  if (ud == 0u) return 0u;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_POLL_ADD;
  sqe->fd = (int32_t)fd;
  sqe->addr = 0u;
  sqe->len = 0u;
  sqe->off = 0u;
  sqe->op_flags = mask;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  (void)events;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_close(int64_t handle, int64_t fd) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_alloc_user_data(r);
  if (ud == 0u) return 0u;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_CLOSE;
  sqe->fd = (int32_t)fd;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_accept(int64_t handle, int64_t fd,
                                     uint32_t flags) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  if ((flags & ~(0x800u | 0x80000u)) != 0u) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  uint64_t ud = os_io_ring_alloc_user_data(r);
  if (ud == 0u) return 0u;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_ACCEPT;
  sqe->fd = (int32_t)fd;
  sqe->off = 0u;
  sqe->addr = 0u;
  sqe->len = 0u;
  sqe->op_flags = flags;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  (void)flags;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

uint64_t anl_os_io_uring_prep_connect(int64_t handle, int64_t fd,
                                      const char *ip, int64_t ip_len,
                                      uint32_t port) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (fd < 0) {
    errno = ANL_EBADF;
    return 0u;
  }
  struct sockaddr_in addr;
  if (!os_parse_v4(ip, ip_len, port, &addr)) return 0u;
  uint32_t tail = 0u;
  uint32_t idx = 0u;
  if (!os_io_ring_reserve_sqe(r, &tail, &idx)) return 0u;
  if (idx >= r->sq_entries) {
    errno = ANL_EINVAL;
    return 0u;
  }
  struct anl_io_ring_req *slot = NULL;
  uint64_t ud = os_io_ring_alloc_req(r, &slot);
  if (ud == 0u) return 0u;
  slot->addr = addr;
  struct anl_io_uring_sqe *sqe = &r->sqes[idx];
  memset(sqe, 0, sizeof *sqe);
  sqe->opcode = (uint8_t)ANL_IO_URING_OP_CONNECT;
  sqe->fd = (int32_t)fd;
  sqe->off = (uint64_t)sizeof(struct sockaddr_in);
  sqe->addr = (uint64_t)(uintptr_t)&slot->addr;
  sqe->len = 0u;
  sqe->op_flags = 0u;
  sqe->user_data = ud;
  __atomic_store_n(&r->sq_array[idx], idx, __ATOMIC_RELEASE);
  __atomic_store_n(r->sq_tail, tail + 1u, __ATOMIC_RELEASE);
  return ud;
#else
  (void)handle;
  (void)fd;
  (void)ip;
  (void)ip_len;
  (void)port;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

int64_t anl_os_io_uring_submit(int64_t handle, int64_t min_complete,
                            int64_t timeout_ms) {
#ifdef __linux__
#if defined(SYS_io_uring_enter)
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return -1;
  if (min_complete < 0 || min_complete > (int64_t)0xffffffffLL) {
    errno = ANL_EINVAL;
    return -1;
  }
  uint32_t flags =
      (min_complete > 0 || timeout_ms != 0) ? ANL_IO_URING_ENTER_GETEVENTS : 0u;
  int64_t start_ns = timeout_ms > 0 ? os_io_monotonic_ns() : 0;
  for (;;) {
    uint32_t tail = __atomic_load_n(r->sq_tail, __ATOMIC_ACQUIRE);
    uint32_t head = __atomic_load_n(r->sq_head, __ATOMIC_ACQUIRE);
    uint32_t pending = tail - head;
    uint32_t cq_tail = __atomic_load_n(r->cq_tail, __ATOMIC_ACQUIRE);
    uint32_t cq_head = __atomic_load_n(r->cq_head, __ATOMIC_ACQUIRE);
    uint32_t avail = cq_tail - cq_head;
    uint32_t want = (uint32_t)min_complete;
    uint32_t wait_nr = want > avail ? want - avail : 0u;
    int64_t res = syscall(SYS_io_uring_enter, (int)r->fd, (unsigned)pending,
                       (unsigned)wait_nr, (unsigned)flags, (void *)0, 0);
    if (res >= 0) return res;
    if (errno != EINTR) return -1;
    if (timeout_ms == 0) return -1;
    if (timeout_ms > 0) {
      int64_t now_ns = os_io_monotonic_ns();
      int64_t elapsed_ns = now_ns - start_ns;
      int64_t elapsed_ms =
          elapsed_ns > 0 ? elapsed_ns / 1000000LL : 0;
      if (elapsed_ms >= timeout_ms) return -1;
    }
  }
#else
  (void)handle;
  (void)min_complete;
  (void)timeout_ms;
  errno = OS_ENOSYS;
  return -1;
#endif
#else
  (void)handle;
  (void)min_complete;
  (void)timeout_ms;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_io_uring_peek(int64_t handle, uint32_t max_events) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return -1;
  if (max_events == 0u) {
    anl_io_peek_count = 0u;
    return 0;
  }
  uint32_t overflow = __atomic_load_n(r->cq_overflow, __ATOMIC_ACQUIRE);
  if (overflow != 0u) {
    errno = EOVERFLOW;
    return -1;
  }
  uint32_t limit = max_events > (uint32_t)ANL_IO_URING_MAX_PEEK
                       ? (uint32_t)ANL_IO_URING_MAX_PEEK
                       : max_events;
  uint32_t head = __atomic_load_n(r->cq_head, __ATOMIC_ACQUIRE);
  uint32_t tail = __atomic_load_n(r->cq_tail, __ATOMIC_ACQUIRE);
  uint32_t avail = tail - head;
  uint32_t count = avail < limit ? avail : limit;
  uint32_t mask = __atomic_load_n(r->cq_mask, __ATOMIC_RELAXED);
  for (uint32_t i = 0; i < count; ++i) {
    uint32_t pos = (head + i) & mask;
    struct anl_io_uring_cqe *cqe = &r->cqes[pos];
    uint64_t ud = cqe->user_data;
    int32_t res = cqe->res;
    uint32_t cflags = cqe->flags;
    anl_io_peek[i].user_data = ud;
    anl_io_peek[i].res = res;
    anl_io_peek[i].flags = cflags;
    for (size_t k = 0; k < (size_t)ANL_IO_URING_MAX_REQUESTS; ++k) {
      if (r->reqs[k].in_use != 0 && r->reqs[k].user_data == ud) {
        r->reqs[k].in_use = 0;
        break;
      }
    }
  }
  if (count > 0u) {
    __atomic_store_n(r->cq_head, head + count, __ATOMIC_RELEASE);
  }
  anl_io_peek_count = (uint64_t)count;
  return (int64_t)count;
#else
  (void)handle;
  (void)max_events;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_io_uring_result(int64_t handle, uint64_t index) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return -1;
  if (index >= anl_io_peek_count) {
    errno = ANL_EINVAL;
    return -1;
  }
  return (int64_t)anl_io_peek[index].res;
#else
  (void)handle;
  (void)index;
  errno = OS_ENOSYS;
  return -1;
#endif
}

uint64_t anl_os_io_uring_user_data(int64_t handle, uint64_t index) {
#ifdef __linux__
  struct anl_io_ring *r = os_io_ring_get(handle, NULL);
  if (r == NULL) return 0u;
  if (index >= anl_io_peek_count) return 0u;
  return anl_io_peek[index].user_data;
#else
  (void)handle;
  (void)index;
  errno = OS_ENOSYS;
  return 0u;
#endif
}

int anl_os_io_uring_destroy(int64_t handle) {
#ifdef __linux__
  pthread_mutex_lock(&g_os_table_lock);
  size_t slot = 0u;
  struct anl_io_ring *r = os_io_ring_get_unlocked(handle, &slot);
  if (r == NULL) {
    pthread_mutex_unlock(&g_os_table_lock);
    return 0;
  }
  int fd = r->fd;
  void *sq_ptr = r->sq_ptr;
  void *cq_ptr = r->cq_ptr;
  void *sqes_ptr = r->sqes_ptr;
  size_t sq_len = r->sq_len;
  size_t cq_len = r->cq_len;
  size_t sqes_len = r->sqes_len;
  uint32_t gen = r->gen;
  memset(r, 0, sizeof *r);
  ++gen;
  if (gen == 0u || gen >= 0x7fffu) gen = 1u;
  r->gen = gen;
  r->in_use = 0;
  pthread_mutex_unlock(&g_os_table_lock);
  if (sq_ptr != NULL && sq_ptr == cq_ptr) {
    (void)munmap(sq_ptr, sq_len);
  } else {
    if (cq_ptr != NULL) (void)munmap(cq_ptr, cq_len);
    if (sq_ptr != NULL) (void)munmap(sq_ptr, sq_len);
  }
  if (sqes_ptr != NULL) (void)munmap(sqes_ptr, sqes_len);
  if (fd >= 0) (void)close(fd);
  return 1;
#else
  (void)handle;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int64_t anl_os_io_uring_setup(uint32_t entries, uint64_t params_addr) {
#ifdef __linux__
  if (params_addr == 0) {
    errno = ANL_EINVAL;
    return -1;
  }
#if defined(SYS_io_uring_setup)
  return syscall(SYS_io_uring_setup, (unsigned)entries,
                 (void *)(uintptr_t)params_addr);
#else
  (void)entries;
  errno = OS_ENOSYS;
  return -1;
#endif
#else
  (void)entries;
  (void)params_addr;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_io_uring_enter(int64_t fd, uint32_t to_submit,
                           uint32_t min_complete, uint32_t flags) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
#if defined(SYS_io_uring_enter)
  return syscall(SYS_io_uring_enter, (int)fd, (unsigned)to_submit,
                 (unsigned)min_complete, (unsigned)flags, (void *)0, 0);
#else
  (void)to_submit;
  (void)min_complete;
  (void)flags;
  errno = OS_ENOSYS;
  return -1;
#endif
#else
  (void)fd;
  (void)to_submit;
  (void)min_complete;
  (void)flags;
  errno = OS_ENOSYS;
  return -1;
#endif
}

int64_t anl_os_io_uring_register(int64_t fd, uint32_t opcode, uint64_t arg_addr,
                              uint32_t nr_args) {
#ifdef __linux__
  if (fd < 0) {
    errno = ANL_EBADF;
    return -1;
  }
#if defined(SYS_io_uring_register)
  return syscall(SYS_io_uring_register, (int)fd, (unsigned)opcode,
                 (void *)(uintptr_t)arg_addr, (unsigned)nr_args);
#else
  (void)opcode;
  (void)arg_addr;
  (void)nr_args;
  errno = OS_ENOSYS;
  return -1;
#endif
#else
  (void)fd;
  (void)opcode;
  (void)arg_addr;
  (void)nr_args;
  errno = OS_ENOSYS;
  return -1;
#endif
}

uint64_t anl_os_mmap_shared(int64_t fd, uint64_t offset,
                                 uint64_t len) {
#ifdef __linux__
  if (len == 0) {
    errno = ANL_EINVAL;
    return 0;
  }
  void *p = mmap(NULL, (size_t)len, PROT_READ | PROT_WRITE, MAP_SHARED,
                 (int)fd, (off_t)offset);
  if (p == MAP_FAILED) return 0;
  return (uint64_t)(uintptr_t)p;
#else
  (void)fd;
  (void)offset;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}

int anl_os_munmap(uint64_t addr, uint64_t len) {
#ifdef __linux__
  if (addr == 0) {
    errno = ANL_EINVAL;
    return 0;
  }
  return munmap((void *)(uintptr_t)addr, (size_t)len) == 0 ? 1 : 0;
#else
  (void)addr;
  (void)len;
  errno = OS_ENOSYS;
  return 0;
#endif
}
