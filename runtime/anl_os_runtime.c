#include "anl_os_runtime.h"

#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __linux__
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>
#endif

#define ANL_OS_MAX_READY 64
#define ANL_OS_MAX_IO 16777216L
#define ANL_OS_PATH_MAX 4096L
#define ANL_OS_IP_MAX 63L

typedef struct anl_os_ready_event {
  uint32_t events;
  uint64_t token;
} anl_os_ready_event;

static _Thread_local anl_os_ready_event anl_os_ready[ANL_OS_MAX_READY];
static _Thread_local uint64_t anl_os_ready_count = 0;
static _Thread_local long anl_pipe_write_fd = -1;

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

#ifdef __linux__
static int os_copy_cstr(const char *src, long len, char *dst, size_t cap,
                        int too_long_errno) {
  if (len < 0 || (size_t)len >= cap) {
    errno = too_long_errno;
    return 0;
  }
  if (src == NULL) {
    if (len != 0) {
      errno = EINVAL;
      return 0;
    }
    dst[0] = '\0';
    return 1;
  }
  for (long i = 0; i < len; ++i) {
    if (src[i] == '\0') {
      errno = EINVAL;
      return 0;
    }
    dst[i] = src[i];
  }
  dst[len] = '\0';
  return 1;
}

static int os_parse_v4(const char *ip, long len, uint32_t port,
                       struct sockaddr_in *out) {
  char buf[ANL_OS_IP_MAX + 1];
  if (!os_copy_cstr(ip, len, buf, sizeof(buf), EINVAL)) return 0;
  if (port > 65535u) {
    errno = EINVAL;
    return 0;
  }
  struct in_addr addr;
  if (inet_pton(AF_INET, buf, &addr) != 1) {
    errno = EINVAL;
    return 0;
  }
  memset(out, 0, sizeof(*out));
  out->sin_family = AF_INET;
  out->sin_port = htons((uint16_t)port);
  out->sin_addr = addr;
  return 1;
}
#endif

long anl_os_read(long fd, void *buf, long max_len) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = read((int)fd, buf, (size_t)max_len);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return 0;
  return (long)n;
#else
  (void)fd;
  (void)buf;
  (void)max_len;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_write(long fd, const void *data, long len) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  if (len < 0) {
    errno = EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = EFAULT;
    return -1;
  }
  const unsigned char *p = (const unsigned char *)data;
  long total = 0;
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
    total += (long)n;
  }
  return total;
#else
  (void)fd;
  (void)data;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_file_open_read(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_RDONLY | O_CLOEXEC);
  } while (fd < 0 && errno == EINTR);
  return (long)fd;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_file_open_write(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
  } while (fd < 0 && errno == EINTR);
  return (long)fd;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_file_open_append(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  int fd;
  do {
    fd = open(buf, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
  } while (fd < 0 && errno == EINTR);
  return (long)fd;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_seek(long fd, long offset, uint32_t whence) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  if (whence > (uint32_t)INT_MAX) {
    errno = EINVAL;
    return -1;
  }
  off_t rc = lseek((int)fd, (off_t)offset, (int)whence);
  return (long)rc;
#else
  (void)fd;
  (void)offset;
  (void)whence;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_socket_stream(uint32_t domain) {
#ifdef __linux__
  if (domain > (uint32_t)INT_MAX) {
    errno = EINVAL;
    return -1;
  }
  int fd = socket((int)domain, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  return (long)fd;
#else
  (void)domain;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_socket_dgram(uint32_t domain) {
#ifdef __linux__
  if (domain > (uint32_t)INT_MAX) {
    errno = EINVAL;
    return -1;
  }
  int fd = socket((int)domain, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  return (long)fd;
#else
  (void)domain;
  errno = ENOSYS;
  return -1;
#endif
}

int anl_os_bind_v4(long fd, const char *ip, long len, uint32_t port) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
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
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_listen(long fd, uint32_t backlog) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  if (backlog > 4096u) backlog = 4096u;
  return listen((int)fd, (int)backlog) == 0 ? 1 : 0;
#else
  (void)fd;
  (void)backlog;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_accept(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  int cfd;
  do {
    cfd = accept4((int)fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
  } while (cfd < 0 && errno == EINTR);
  return (long)cfd;
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_connect_v4(long fd, const char *ip, long len, uint32_t port) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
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
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_send(long fd, const void *data, long len) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  if (len < 0) {
    errno = EINVAL;
    return -1;
  }
  if (len == 0) return 0;
  if (data == NULL) {
    errno = EFAULT;
    return -1;
  }
  const unsigned char *p = (const unsigned char *)data;
  long total = 0;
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
    total += (long)n;
  }
  return total;
#else
  (void)fd;
  (void)data;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_recv(long fd, void *buf, long max_len) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  if (buf == NULL || max_len <= 0) return 0;
  if (max_len > ANL_OS_MAX_IO) max_len = ANL_OS_MAX_IO;
  ssize_t n;
  do {
    n = recv((int)fd, buf, (size_t)max_len, 0);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return 0;
  return (long)n;
#else
  (void)fd;
  (void)buf;
  (void)max_len;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_local_port(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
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
  return (long)ntohs(addr.sin_port);
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

int anl_os_set_reuseaddr(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  int one = 1;
  return setsockopt((int)fd, SOL_SOCKET, SO_REUSEADDR, &one,
                    (socklen_t)sizeof(one)) == 0
             ? 1
             : 0;
#else
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_socket_error(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  int err = 0;
  socklen_t len = (socklen_t)sizeof(err);
  if (getsockopt((int)fd, SOL_SOCKET, SO_ERROR, &err, &len) != 0) return -1;
  return (long)err;
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

int anl_os_shutdown(long fd, uint32_t how) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  if (how > 2u) {
    errno = EINVAL;
    return 0;
  }
  return shutdown((int)fd, (int)how) == 0 ? 1 : 0;
#else
  (void)fd;
  (void)how;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_pipe(void) {
#ifdef __linux__
  int fds[2];
  if (pipe2(fds, O_CLOEXEC) != 0) return -1;
  anl_pipe_write_fd = (long)fds[1];
  return (long)fds[0];
#else
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_pipe_write(void) {
  return anl_pipe_write_fd;
}

long anl_os_dup(long fd) {
#ifdef __linux__
  int r;
  do {
    r = fcntl((int)fd, F_DUPFD_CLOEXEC, 0);
  } while (r < 0 && errno == EINTR);
  return (long)r;
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_dup2(long oldfd, long newfd) {
#ifdef __linux__
  if (oldfd == newfd) {
    errno = EINVAL;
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
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_fcntl(long fd, uint32_t cmd, long arg) {
#ifdef __linux__
  int r;
  do {
    r = fcntl((int)fd, (int)cmd, arg);
  } while (r < 0 && errno == EINTR);
  return (long)r;
#else
  (void)fd;
  (void)cmd;
  (void)arg;
  errno = ENOSYS;
  return -1;
#endif
}

#ifdef __linux__
static long anl_os_kind_from_mode(mode_t mode) {
  if (S_ISREG(mode)) return 1;
  if (S_ISDIR(mode)) return 2;
  if (S_ISLNK(mode)) return 3;
  return 4;
}
#endif

long anl_os_stat_size(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (long)st.st_size;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_stat_mode(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (long)(st.st_mode & 07777);
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_stat_mtime(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return -1;
  struct stat st;
  if (stat(buf, &st) != 0) return -1;
  return (long)st.st_mtime;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_stat_kind(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  struct stat st;
  if (lstat(buf, &st) != 0) return 0;
  return anl_os_kind_from_mode(st.st_mode);
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_fstat_size(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (long)st.st_size;
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_fstat_mode(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (long)(st.st_mode & 07777);
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_fstat_mtime(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return -1;
  return (long)st.st_mtime;
#else
  (void)fd;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_fstat_kind(long fd) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return 0;
  }
  struct stat st;
  if (fstat((int)fd, &st) != 0) return 0;
  return anl_os_kind_from_mode(st.st_mode);
#else
  (void)fd;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_rename(const char *oldp, long oldlen, const char *newp, long newlen) {
#ifdef __linux__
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
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_unlink(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return unlink(buf) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_mkdir(const char *path, long len, uint32_t mode) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return mkdir(buf, (mode_t)(mode & 07777u)) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  (void)mode;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_rmdir(const char *path, long len) {
#ifdef __linux__
  char buf[ANL_OS_PATH_MAX + 1];
  if (!os_copy_cstr(path, len, buf, sizeof(buf), ENAMETOOLONG)) return 0;
  return rmdir(buf) == 0 ? 1 : 0;
#else
  (void)path;
  (void)len;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_symlink(const char *target, long tlen, const char *path, long plen) {
#ifdef __linux__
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
  errno = ENOSYS;
  return 0;
#endif
}

long anl_os_io_uring_setup(uint32_t entries, uint64_t params_addr) {
#ifdef __linux__
  if (params_addr == 0) {
    errno = EINVAL;
    return -1;
  }
#if defined(SYS_io_uring_setup)
  return syscall(SYS_io_uring_setup, (unsigned)entries,
                 (void *)(uintptr_t)params_addr);
#else
  (void)entries;
  errno = ENOSYS;
  return -1;
#endif
#else
  (void)entries;
  (void)params_addr;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_io_uring_enter(long fd, uint32_t to_submit,
                           uint32_t min_complete, uint32_t flags) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
#if defined(SYS_io_uring_enter)
  return syscall(SYS_io_uring_enter, (int)fd, (unsigned)to_submit,
                 (unsigned)min_complete, (unsigned)flags, (void *)0, 0);
#else
  (void)to_submit;
  (void)min_complete;
  (void)flags;
  errno = ENOSYS;
  return -1;
#endif
#else
  (void)fd;
  (void)to_submit;
  (void)min_complete;
  (void)flags;
  errno = ENOSYS;
  return -1;
#endif
}

long anl_os_io_uring_register(long fd, uint32_t opcode, uint64_t arg_addr,
                              uint32_t nr_args) {
#ifdef __linux__
  if (fd < 0) {
    errno = EBADF;
    return -1;
  }
#if defined(SYS_io_uring_register)
  return syscall(SYS_io_uring_register, (int)fd, (unsigned)opcode,
                 (void *)(uintptr_t)arg_addr, (unsigned)nr_args);
#else
  (void)opcode;
  (void)arg_addr;
  (void)nr_args;
  errno = ENOSYS;
  return -1;
#endif
#else
  (void)fd;
  (void)opcode;
  (void)arg_addr;
  (void)nr_args;
  errno = ENOSYS;
  return -1;
#endif
}

unsigned long anl_os_mmap_shared(long fd, unsigned long offset,
                                 unsigned long len) {
#ifdef __linux__
  if (len == 0) {
    errno = EINVAL;
    return 0;
  }
  void *p = mmap(NULL, (size_t)len, PROT_READ | PROT_WRITE, MAP_SHARED,
                 (int)fd, (off_t)offset);
  if (p == MAP_FAILED) return 0;
  return (unsigned long)(uintptr_t)p;
#else
  (void)fd;
  (void)offset;
  (void)len;
  errno = ENOSYS;
  return 0;
#endif
}

int anl_os_munmap(uint64_t addr, unsigned long len) {
#ifdef __linux__
  if (addr == 0) {
    errno = EINVAL;
    return 0;
  }
  return munmap((void *)(uintptr_t)addr, (size_t)len) == 0 ? 1 : 0;
#else
  (void)addr;
  (void)len;
  errno = ENOSYS;
  return 0;
#endif
}
