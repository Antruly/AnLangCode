#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <limits.h>
#ifdef __linux__
#include <sys/epoll.h>
#include <poll.h>
#include <time.h>
#include <unistd.h>
#include <sys/timerfd.h>
#endif
#include "anl_net_runtime.h"
#include "anl_os_runtime.h"
#include "anl_backends.h"

#ifdef _WIN32
#include "anl_win32.h"
#define ANL_ASYNC_ENOSYS ANL_ENOSYS
#define ANL_ASYNC_EBADF ANL_EBADF
#else
#define ANL_ASYNC_ENOSYS ENOSYS
#define ANL_ASYNC_EBADF EBADF
#endif

#define ANL_ASYNC_MAGIC 0x55415359
#define ANL_ASYNC_MAX_READY 64
#define ANL_ASYNC_MAX_SLOTS 64
#define ANL_ASYNC_MAX_TIMEOUTS 64
#define ANL_ASYNC_PROVIDER_EPOLL 0
#define ANL_ASYNC_PROVIDER_IO_URING 1

typedef struct anl_async_event { void *net; unsigned events; } anl_async_event;
typedef struct anl_timer_handle {
  int fd;
  int magic;
  struct anl_timer_handle *next_live;
} anl_timer_handle;
#define ANL_TIMER_MAGIC 0x5554494d

/* Thread-local liveness list: closed, stale or forged timer handles are
   rejected before any dereference. */
static _Thread_local anl_timer_handle *g_timer_live = NULL;

static anl_timer_handle *timer_check(void *h) {
  if (!h) return NULL;
  for (anl_timer_handle *p = g_timer_live; p != NULL; p = p->next_live) {
    if ((void *)p == h) {
      if (p->magic != ANL_TIMER_MAGIC || p->fd < 0) return NULL;
      return p;
    }
  }
  return NULL;
}

int anl_timer_fd(void *h) {
  anl_timer_handle *t = timer_check(h);
  return t ? t->fd : -1;
}

int64_t anl_timer_handle_fd(void *h) {
  anl_timer_handle *t = timer_check(h);
  if (!t) {
    errno = ANL_ASYNC_EBADF;
    return -1;
  }
  return (int64_t)t->fd;
}

void *anl_timer_new(int64_t delay_ms, int64_t interval_ms) {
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
  t->next_live = g_timer_live;
  g_timer_live = t;
  return t;
#else
  (void)delay_ms;
  (void)interval_ms;
  errno = ANL_ASYNC_ENOSYS;
  return NULL;
#endif
}

int64_t anl_timer_read(void *h) {
  anl_timer_handle *t = timer_check(h);
  if (!t) return -1;
#ifdef __linux__
  uint64_t v = 0;
  ssize_t n;
  do { n = read(t->fd, &v, sizeof(v)); } while (n < 0 && errno == EINTR);
  if (n != (ssize_t)sizeof(v)) return 0;
  return v > (uint64_t)LONG_MAX ? LONG_MAX : (int64_t)v;
#else
  errno = ANL_ASYNC_ENOSYS;
  return -1;
#endif
}

void anl_timer_close(void *h) {
  anl_timer_handle *t = timer_check(h);
  if (!t) return;
  anl_timer_handle **pp = &g_timer_live;
  while (*pp != NULL && *pp != t) pp = &(*pp)->next_live;
  if (*pp != t) return;
  *pp = t->next_live;
  t->next_live = NULL;
  t->magic = 0;
#ifdef __linux__
  if (t->fd >= 0) close(t->fd);
#endif
  t->fd = -1;
  free(t);
}

typedef struct anl_async_slot {
  void *net;
  int fd;
  unsigned events;
  uint64_t poll_ud;
  int active;
} anl_async_slot;

typedef struct anl_async_loop {
  int epfd;
  int magic;
  int provider;
  int count;
  int64_t ring;
  int timeout_count;
  anl_async_slot slots[ANL_ASYNC_MAX_SLOTS];
  uint64_t timeouts[ANL_ASYNC_MAX_TIMEOUTS];
  anl_async_event ready[ANL_ASYNC_MAX_READY];
} anl_async_loop;

/* Bounded per-thread loop handle table. Handles are encoded as
   (generation << 32) | (slot + 1); 0 is never valid. Forged, stale and
   closed loop handles are rejected before any dereference, and a slot reuse
   bumps the generation so old values stay invalid. Loops are single-thread
   objects (see docs/OS_BACKENDS.md). */
typedef struct anl_async_loop_slot {
  anl_async_loop *loop;
  uint32_t gen;
  int in_use;
} anl_async_loop_slot;

static _Thread_local anl_async_loop_slot
    g_async_loops[ANL_ASYNC_MAX_SLOTS];

static int async_slot_index(void *h, size_t *idx_out, uint32_t *gen_out) {
  if (!h) return 0;
  uintptr_t raw = (uintptr_t)h;
  uint64_t u = (uint64_t)raw;
  uint32_t low = (uint32_t)(u & 0xffffffffu);
  uint32_t gen = (uint32_t)(u >> 32);
  if (low == 0u || low > (uint32_t)ANL_ASYNC_MAX_SLOTS || gen == 0u) return 0;
  size_t idx = (size_t)(low - 1u);
  if (!g_async_loops[idx].in_use || g_async_loops[idx].gen != gen ||
      g_async_loops[idx].loop == NULL)
    return 0;
  *idx_out = idx;
  if (gen_out != NULL) *gen_out = gen;
  return 1;
}

static anl_async_loop *async_check(void *h) {
  size_t idx = 0;
  if (!async_slot_index(h, &idx, NULL)) return NULL;
  anl_async_loop *l = g_async_loops[idx].loop;
  if (!l || l->magic != ANL_ASYNC_MAGIC) return NULL;
  if (l->provider == ANL_ASYNC_PROVIDER_EPOLL)
    return l->epfd >= 0 ? l : NULL;
  if (l->provider == ANL_ASYNC_PROVIDER_IO_URING)
    return l->ring > 0 ? l : NULL;
  return NULL;
}

static void *async_handle_alloc(anl_async_loop *l) {
  for (size_t i = 0; i < (size_t)ANL_ASYNC_MAX_SLOTS; ++i) {
    if (g_async_loops[i].in_use) continue;
    uint32_t gen = g_async_loops[i].gen;
    if (gen == 0u || gen >= 0x7fffffffu) gen = 1u;
    g_async_loops[i].gen = gen;
    g_async_loops[i].loop = l;
    g_async_loops[i].in_use = 1;
    uint64_t h = ((uint64_t)gen << 32) | (uint64_t)(i + 1u);
    return (void *)(uintptr_t)h;
  }
  return NULL;
}

void *anl_async_new(void) {
  char provider[64];
  int64_t plen = anl_backend_name_copy("async", 5, provider, (int64_t)sizeof provider);
  if (plen < 0) {
    errno = EINVAL;
    return NULL;
  }
  if (strcmp(provider, "epoll") == 0) {
#ifdef __linux__
    int ep = epoll_create1(EPOLL_CLOEXEC);
    if (ep < 0) return NULL;
    anl_async_loop *l = (anl_async_loop *)calloc(1u, sizeof(*l));
    if (!l) { close(ep); return NULL; }
    l->epfd = ep; l->magic = ANL_ASYNC_MAGIC; l->count = 0;
    l->provider = ANL_ASYNC_PROVIDER_EPOLL;
    l->ring = 0;
    l->timeout_count = 0;
    void *h = async_handle_alloc(l);
    if (!h) {
      close(ep);
      free(l);
      errno = EMFILE;
      return NULL;
    }
    return h;
#else
    errno = ANL_ASYNC_ENOSYS;
    return NULL;
#endif
  }
  if (strcmp(provider, "io_uring") == 0) {
#ifdef __linux__
    int64_t ring = anl_os_io_uring_init(64u);
    if (ring <= 0) {
      int e = errno;
      if (e == 0) e = ENOSYS;
      errno = e;
      return NULL;
    }
    anl_async_loop *l = (anl_async_loop *)calloc(1u, sizeof(*l));
    if (!l) {
      int e = errno != 0 ? errno : ENOMEM;
      (void)anl_os_io_uring_destroy(ring);
      errno = e;
      return NULL;
    }
    l->epfd = -1;
    l->magic = ANL_ASYNC_MAGIC;
    l->provider = ANL_ASYNC_PROVIDER_IO_URING;
    l->count = 0;
    l->ring = (int64_t)ring;
    l->timeout_count = 0;
    void *h = async_handle_alloc(l);
    if (!h) {
      (void)anl_os_io_uring_destroy(ring);
      free(l);
      errno = EMFILE;
      return NULL;
    }
    return h;
#else
    errno = ANL_ASYNC_ENOSYS;
    return NULL;
#endif
  }
  if (strcmp(provider, "kqueue") == 0 || strcmp(provider, "iocp") == 0) {
    errno = ANL_ASYNC_ENOSYS;
    return NULL;
  }
  errno = EINVAL;
  return NULL;
}

void anl_async_close(void *handle) {
  size_t idx = 0;
  if (!async_slot_index(handle, &idx, NULL)) return;
  anl_async_loop *l = g_async_loops[idx].loop;
  g_async_loops[idx].loop = NULL;
  g_async_loops[idx].in_use = 0;
  uint32_t gen = g_async_loops[idx].gen + 1u;
  if (gen == 0u || gen >= 0x7fffffffu) gen = 1u;
  g_async_loops[idx].gen = gen;
  if (!l || l->magic != ANL_ASYNC_MAGIC) return;
  l->magic = 0;
#ifdef __linux__
  if (l->provider == ANL_ASYNC_PROVIDER_IO_URING) {
    if (l->ring > 0) (void)anl_os_io_uring_destroy(l->ring);
  } else if (l->epfd >= 0) {
    close(l->epfd);
  }
#endif
  l->epfd = -1;
  l->ring = 0;
  free(l);
}

#ifdef __linux__
static unsigned async_uring_map_revents(int64_t res) {
  if (res < 0) return 1u;
  unsigned out = 0;
  unsigned err_bits = (unsigned)(POLLIN | POLLERR | POLLHUP | POLLNVAL);
#ifdef POLLRDHUP
  err_bits |= (unsigned)POLLRDHUP;
#endif
  if (((uint64_t)res & (uint64_t)err_bits) != 0u) out |= 1u;
  if (((uint64_t)res & (uint64_t)POLLOUT) != 0u) out |= 2u;
  return out;
}

static int64_t async_monotonic_ns(void) {
  struct timespec ts;
  memset(&ts, 0, sizeof ts);
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
  return (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
}

static int async_uring_flush(anl_async_loop *l) {
  int64_t r;
  do { r = anl_os_io_uring_submit(l->ring, 0, 0); } while (r < 0 && errno == EINTR);
  return r < 0 ? 0 : 1;
}

static int async_uring_is_timeout(const anl_async_loop *l, uint64_t ud) {
  for (int i = 0; i < l->timeout_count; ++i)
    if (l->timeouts[i] == ud) return 1;
  return 0;
}

static void async_uring_remove_timeout(anl_async_loop *l, uint64_t ud) {
  for (int i = 0; i < l->timeout_count; ++i) {
    if (l->timeouts[i] == ud) {
      l->timeouts[i] = l->timeouts[l->timeout_count - 1];
      l->timeout_count--;
      return;
    }
  }
}

static void async_uring_deactivate(anl_async_loop *l, int idx) {
  l->slots[idx].active = 0;
  l->slots[idx].net = NULL;
  l->slots[idx].fd = -1;
  l->slots[idx].events = 0u;
  l->slots[idx].poll_ud = 0u;
}

static int async_uring_find_net(const anl_async_loop *l, void *net) {
  for (int i = 0; i < ANL_ASYNC_MAX_SLOTS; ++i)
    if (l->slots[i].active && l->slots[i].net == net) return i;
  return -1;
}

static int async_uring_find_poll_ud(const anl_async_loop *l, uint64_t ud) {
  if (ud == 0u) return -1;
  for (int i = 0; i < ANL_ASYNC_MAX_SLOTS; ++i)
    if (l->slots[i].active && l->slots[i].poll_ud == ud) return i;
  return -1;
}

static int async_uring_free_slot(const anl_async_loop *l) {
  for (int i = 0; i < ANL_ASYNC_MAX_SLOTS; ++i)
    if (!l->slots[i].active) return i;
  return -1;
}

static int64_t async_uring_add(anl_async_loop *l, void *net, int fd, int64_t events) {
  if (events < 1 || events > 3) {
    errno = EINVAL;
    return 0;
  }
  int old = async_uring_find_net(l, net);
  if (old >= 0) async_uring_deactivate(l, old);
  int idx = async_uring_free_slot(l);
  if (idx < 0) {
    errno = EAGAIN;
    return 0;
  }
  uint64_t ud = anl_os_io_uring_prep_poll(l->ring, (int64_t)fd,
                                          (uint32_t)(events & 3));
  if (ud == 0u) {
    int e = errno;
    if (e == 0) e = EINVAL;
    errno = e;
    return 0;
  }
  l->slots[idx].net = net;
  l->slots[idx].fd = fd;
  l->slots[idx].events = (unsigned)(events & 3);
  l->slots[idx].poll_ud = ud;
  l->slots[idx].active = 1;
  if (!async_uring_flush(l)) {
    int e = errno;
    async_uring_deactivate(l, idx);
    errno = e;
    return 0;
  }
  return 1;
}

static int64_t async_uring_remove(anl_async_loop *l, void *net) {
  int idx = async_uring_find_net(l, net);
  if (idx < 0) {
    errno = ENOENT;
    return 0;
  }
  async_uring_deactivate(l, idx);
  return 1;
}

/* Poll requests are one-shot. Re-arm slots at the start of wait rather than
   immediately after delivering events so readiness stays level-triggered: if
   the caller drained the descriptor between two waits, the next wait must
   observe the drained state just like epoll. Also drop slots whose net/timer
   handle has been closed while registered. */
static int async_uring_rearm(anl_async_loop *l) {
  for (int i = 0; i < ANL_ASYNC_MAX_SLOTS; ++i) {
    anl_async_slot *s = &l->slots[i];
    if (!s->active || s->poll_ud != 0u) continue;
    int fd = anl_net_fd(s->net);
    if (fd < 0) fd = anl_timer_fd(s->net);
    if (fd < 0) {
      async_uring_deactivate(l, i);
      continue;
    }
    s->fd = fd;
    uint64_t ud = anl_os_io_uring_prep_poll(
        l->ring, (int64_t)fd, (uint32_t)s->events);
    if (ud == 0u) {
      int e = errno;
      if (e == 0) e = EINVAL;
      errno = e;
      return 0;
    }
    s->poll_ud = ud;
  }
  return 1;
}

static int64_t async_uring_wait(anl_async_loop *l, int64_t timeout_ms) {
  int has_budget = 0;
  int64_t start_ns = 0;
  int64_t budget_ns = 0;
  if (timeout_ms > 0) {
    has_budget = 1;
    start_ns = async_monotonic_ns();
    const int64_t max_ms = (int64_t)((INT64_MAX / 2) / 1000000LL);
    if (timeout_ms > max_ms) budget_ns = INT64_MAX / 2;
    else budget_ns = (int64_t)timeout_ms * 1000000LL;
  }
  l->count = 0;
  for (;;) {
    if (!async_uring_rearm(l)) return -1;
    if (!async_uring_flush(l)) return -1;
    int64_t n = anl_os_io_uring_peek(l->ring, (uint32_t)ANL_ASYNC_MAX_READY);
    if (n < 0) return -1;
    int ready = 0;
    for (int64_t i = 0; i < n; ++i) {
      uint64_t ud = anl_os_io_uring_user_data(l->ring, (uint64_t)i);
      int64_t res = anl_os_io_uring_result(l->ring, (uint64_t)i);
      if (ud == 0u) continue;
      if (async_uring_is_timeout(l, ud)) {
        async_uring_remove_timeout(l, ud);
        continue;
      }
      int idx = async_uring_find_poll_ud(l, ud);
      if (idx < 0) continue;
      int live_fd = anl_net_fd(l->slots[idx].net);
      if (live_fd < 0) live_fd = anl_timer_fd(l->slots[idx].net);
      if (live_fd < 0) {
        async_uring_deactivate(l, idx);
        continue;
      }
      l->slots[idx].fd = live_fd;
      unsigned out = async_uring_map_revents(res);
      int dup = 0;
      for (int k = 0; k < ready; ++k) {
        if (l->ready[k].net == l->slots[idx].net) {
          l->ready[k].events |= out;
          dup = 1;
          break;
        }
      }
      if (!dup && ready < ANL_ASYNC_MAX_READY) {
        l->ready[ready].net = l->slots[idx].net;
        l->ready[ready].events = out;
        ready++;
      }
      l->slots[idx].poll_ud = 0u;
    }
    if (ready > 0) {
      l->count = ready;
      return (int64_t)ready;
    }
    if (timeout_ms == 0) return 0;
    if (has_budget) {
      int64_t elapsed_ns = async_monotonic_ns() - start_ns;
      if (elapsed_ns < 0) elapsed_ns = 0;
      int64_t remaining_ns = budget_ns - elapsed_ns;
      if (remaining_ns <= 0) return 0;
      if (l->timeout_count >= ANL_ASYNC_MAX_TIMEOUTS) {
        memmove(&l->timeouts[0], &l->timeouts[1],
                (size_t)(ANL_ASYNC_MAX_TIMEOUTS - 1) * sizeof(uint64_t));
        l->timeout_count = ANL_ASYNC_MAX_TIMEOUTS - 1;
      }
      {
        uint64_t ms = (uint64_t)((remaining_ns + 999999LL) / 1000000LL);
        if (ms == 0u) ms = 1u;
        uint64_t tud = anl_os_io_uring_prep_timeout(l->ring, ms);
        if (tud == 0u) {
          int e = errno;
          if (e == 0) e = EINVAL;
          errno = e;
          return -1;
        }
        l->timeouts[l->timeout_count++] = tud;
      }
    }
    int64_t r = anl_os_io_uring_submit(l->ring, 1, -1);
    if (r < 0) return -1;
  }
}
#endif

int64_t anl_async_add(void *handle, void *net, int64_t events) {
  anl_async_loop *l = async_check(handle);
  if (!l) {
    errno = EBADF;
    return 0;
  }
  if (events < 1 || events > 3) {
    errno = EINVAL;
    return 0;
  }
  int fd = anl_net_fd(net);
  if (fd < 0) fd = anl_timer_fd(net);
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
#ifdef __linux__
  if (l->provider == ANL_ASYNC_PROVIDER_IO_URING)
    return async_uring_add(l, net, fd, events);
  struct epoll_event ev;
  memset(&ev, 0, sizeof(ev));
  if ((events & 1) != 0) ev.events |= EPOLLIN;
  if ((events & 2) != 0) ev.events |= EPOLLOUT;
  ev.events |= EPOLLRDHUP;
  ev.data.ptr = net;
  return epoll_ctl(l->epfd, EPOLL_CTL_ADD, fd, &ev) == 0 ? 1 : 0;
#else
  (void)events; return 0;
#endif
}

int64_t anl_async_remove(void *handle, void *net) {
  anl_async_loop *l = async_check(handle);
  if (!l) {
    errno = EBADF;
    return 0;
  }
  int fd = anl_net_fd(net);
  if (fd < 0) fd = anl_timer_fd(net);
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
#ifdef __linux__
  if (l->provider == ANL_ASYNC_PROVIDER_IO_URING)
    return async_uring_remove(l, net);
  return epoll_ctl(l->epfd, EPOLL_CTL_DEL, fd, NULL) == 0 ? 1 : 0;
#else
  return 0;
#endif
}

int64_t anl_async_wait(void *handle, int64_t timeout_ms) {
  anl_async_loop *l = async_check(handle);
  if (!l) {
    errno = EBADF;
    return -1;
  }
#ifdef __linux__
  if (l->provider == ANL_ASYNC_PROVIDER_IO_URING)
    return async_uring_wait(l, timeout_ms);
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
  return (int64_t)n;
#else
  (void)timeout_ms; return -1;
#endif
}

int64_t anl_async_ready_handle(void *handle, int64_t index) {
  anl_async_loop *l = async_check(handle);
  if (!l || index < 0 || index >= l->count) return 0;
  return (int64_t)(intptr_t)l->ready[index].net;
}

int64_t anl_async_ready_events(void *handle, int64_t index) {
  anl_async_loop *l = async_check(handle);
  if (!l || index < 0 || index >= l->count) return 0;
  return (int64_t)l->ready[index].events;
}
