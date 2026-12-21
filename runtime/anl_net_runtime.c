#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/types.h>
#include <unistd.h>
typedef int net_sock_t;
typedef socklen_t net_socklen_t;
#define NET_INVALID_SOCK (-1)
#define NET_EAGAIN EAGAIN
#define NET_EINTR EINTR
#define NET_EINPROGRESS EINPROGRESS
#define NET_ECONNREFUSED ECONNREFUSED
static int net_last_errno(void) { return errno; }
static int net_sock_close(net_sock_t fd) { return close(fd); }
static int net_retryable_wouldblock(int e) { return e == EAGAIN || e == EWOULDBLOCK; }
static int net_retryable_inprogress(int e) { return e == EINPROGRESS; }
#else
#include "anl_win32.h"
typedef SOCKET net_sock_t;
typedef int net_socklen_t;
#define NET_INVALID_SOCK INVALID_SOCKET
#define NET_EAGAIN ANL_EAGAIN
#define NET_EINTR ANL_EINTR
#define NET_EINPROGRESS ANL_EINPROGRESS
#define NET_ECONNREFUSED ANL_ECONNREFUSED
static int net_last_errno(void) { return anl_win_map_wsa(WSAGetLastError()); }
static int net_sock_close(net_sock_t fd) { return closesocket(fd); }
static int net_retryable_wouldblock(int e) { return e == ANL_EAGAIN; }
static int net_retryable_inprogress(int e) { return e == ANL_EINPROGRESS; }
#endif

#define NET_MSG_NOSIGNAL 0
#ifdef MSG_NOSIGNAL
#undef NET_MSG_NOSIGNAL
#define NET_MSG_NOSIGNAL MSG_NOSIGNAL
#endif

static int net_ensure_init(void) {
#ifdef _WIN32
  return anl_win_wsa_startup();
#else
  return 0;
#endif
}

typedef struct anl_net_handle {
  net_sock_t fd;
  int magic;
  struct sockaddr_storage peer;
  net_socklen_t peer_len;
  int has_peer;
  struct anl_net_handle *next_live;
} anl_net_handle;

#define ANL_NET_MAGIC 0x554e4554
#define ANL_NET_MAX_RECV 1048576L

/* Thread-local liveness list so closed, stale or forged handles are rejected
   before any dereference (safe event registration on closed sockets). */
static _Thread_local anl_net_handle *g_net_live = NULL;

static anl_net_handle *net_check(void *h) {
  if (!h) return NULL;
  for (anl_net_handle *p = g_net_live; p != NULL; p = p->next_live) {
    if ((void *)p == h) {
      if (p->magic != ANL_NET_MAGIC || p->fd == NET_INVALID_SOCK) return NULL;
      return p;
    }
  }
  return NULL;
}

static void *net_wrap(net_sock_t fd) {
  if (fd == NET_INVALID_SOCK) return NULL;
  anl_net_handle *h = (anl_net_handle *)malloc(sizeof(*h));
  if (!h) { (void)net_sock_close(fd); return NULL; }
  h->fd = fd;
  h->magic = ANL_NET_MAGIC;
  memset(&h->peer, 0, sizeof(h->peer));
  h->peer_len = 0;
  h->has_peer = 0;
  h->next_live = g_net_live;
  g_net_live = h;
  return h;
}

static char *net_dup(const char *s, int64_t len) {
  if (!s || len < 0 || len > 1024) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  if (len > 0) memcpy(p, s, (size_t)len);
  p[len] = '\0';
  return p;
}

static void net_set_timeout(net_sock_t fd, int opt, int64_t ms) {
  if (ms <= 0) return;
#ifdef _WIN32
  DWORD tv = (DWORD)ms;
  (void)setsockopt(fd, SOL_SOCKET, opt, (const char *)&tv, (int)sizeof(tv));
#else
  struct timeval tv;
  tv.tv_sec = ms / 1000;
  tv.tv_usec = (ms % 1000) * 1000;
  (void)setsockopt(fd, SOL_SOCKET, opt, &tv, sizeof(tv));
#endif
}

static void net_set_nonblock(net_sock_t fd, int on) {
#ifdef _WIN32
  u_long mode = on ? 1u : 0u;
  (void)ioctlsocket(fd, FIONBIO, &mode);
#else
  int flags = fcntl(fd, F_GETFL, 0);
  if (flags >= 0) {
    if (on) (void)fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    else (void)fcntl(fd, F_SETFL, flags & ~O_NONBLOCK);
  }
#endif
}

static int net_wait_fd(net_sock_t fd, int64_t timeout_ms, int events) {
  int timeout = timeout_ms < 0 ? -1 : (timeout_ms > 1000000 ? 1000000 : (int)timeout_ms);
#ifdef _WIN32
  WSAPOLLFD pfd;
  memset(&pfd, 0, sizeof pfd);
  pfd.fd = fd;
  pfd.events = 0;
  if ((events & 1) != 0) pfd.events |= POLLRDNORM;
  if ((events & 2) != 0) pfd.events |= POLLWRNORM;
  int rc;
  do { rc = WSAPoll(&pfd, 1, timeout); } while (rc < 0 && WSAGetLastError() == WSAEINTR);
  if (rc <= 0) return rc;
  if ((pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
    return (pfd.revents & pfd.events) ? 1 : -1;
  }
  return (pfd.revents & pfd.events) ? 1 : 0;
#else
  struct pollfd pfd;
  pfd.fd = fd;
  pfd.events = 0;
  if ((events & 1) != 0) pfd.events |= POLLIN;
  if ((events & 2) != 0) pfd.events |= POLLOUT;
  pfd.revents = 0;
  int rc;
  do { rc = poll(&pfd, 1, timeout); } while (rc < 0 && errno == EINTR);
  if (rc <= 0) return rc;
  if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) return (pfd.revents & pfd.events) ? 1 : -1;
  return (pfd.revents & pfd.events) ? 1 : 0;
#endif
}

static int net_setsockopt_reuseaddr(net_sock_t fd) {
  int one = 1;
#ifdef _WIN32
  return setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, (const char *)&one,
                    (int)sizeof(one));
#else
  return setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, (socklen_t)sizeof(one));
#endif
}

static int net_sock_connect(net_sock_t fd, const struct sockaddr *addr,
                            net_socklen_t len) {
#ifdef _WIN32
  return connect(fd, addr, (int)len);
#else
  return connect(fd, addr, len);
#endif
}

static int net_sock_bind(net_sock_t fd, const struct sockaddr *addr,
                         net_socklen_t len) {
#ifdef _WIN32
  return bind(fd, addr, (int)len);
#else
  return bind(fd, addr, len);
#endif
}

static int net_sock_getsockname(net_sock_t fd, struct sockaddr *addr,
                                net_socklen_t *len) {
#ifdef _WIN32
  int l = (int)*len;
  int rc = getsockname(fd, addr, &l);
  *len = l;
  return rc;
#else
  return getsockname(fd, addr, len);
#endif
}

void *anl_net_tcp_connect(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms) {
  char *h = net_dup(host, hlen);
  if (!h || hlen == 0 || port < 0 || port > 65535) { free(h); return NULL; }
  if (net_ensure_init() != 0) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%lld", (long long)port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  struct addrinfo *res = NULL;
  if (getaddrinfo(h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  net_sock_t fd = NET_INVALID_SOCK;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
#ifdef _WIN32
    if (anl_win_wsa_startup() != 0) continue;
#endif
    net_sock_t s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s == NET_INVALID_SOCK) continue;
    net_set_nonblock(s, 1);
    int rc = net_sock_connect(s, ai->ai_addr, (net_socklen_t)ai->ai_addrlen);
    int ok = 0;
    if (rc == 0) ok = 1;
    else if (net_retryable_inprogress(net_last_errno())) {
      int64_t wait_ms = timeout_ms > 0 ? timeout_ms : 5000;
      int wr = net_wait_fd(s, wait_ms, 2);
      if (wr > 0) {
        int err = 0;
#ifdef _WIN32
        int elen = (int)sizeof(err);
        if (getsockopt(s, SOL_SOCKET, SO_ERROR, (char *)&err, &elen) == 0 && err == 0) ok = 1;
#else
        socklen_t elen = sizeof(err);
        if (getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &elen) == 0 && err == 0) ok = 1;
#endif
      }
    } else if (net_retryable_wouldblock(net_last_errno())) {
      int64_t wait_ms = timeout_ms > 0 ? timeout_ms : 5000;
      int wr = net_wait_fd(s, wait_ms, 2);
      if (wr > 0) {
        int err = 0;
#ifdef _WIN32
        int elen = (int)sizeof(err);
        if (getsockopt(s, SOL_SOCKET, SO_ERROR, (char *)&err, &elen) == 0 && err == 0) ok = 1;
#else
        socklen_t elen = sizeof(err);
        if (getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &elen) == 0 && err == 0) ok = 1;
#endif
      }
    }
    if (ok) {
      net_set_nonblock(s, 0);
      fd = s;
      break;
    }
    (void)net_sock_close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

void *anl_net_udp_connect(const char *host, int64_t hlen, int64_t port) {
  char *h = net_dup(host, hlen);
  if (!h || hlen == 0 || port < 0 || port > 65535) { free(h); return NULL; }
  if (net_ensure_init() != 0) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%lld", (long long)port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_DGRAM;
  struct addrinfo *res = NULL;
  if (getaddrinfo(h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  net_sock_t fd = NET_INVALID_SOCK;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
#ifdef _WIN32
    if (anl_win_wsa_startup() != 0) continue;
#endif
    net_sock_t s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s == NET_INVALID_SOCK) continue;
    if (net_sock_connect(s, ai->ai_addr, (net_socklen_t)ai->ai_addrlen) == 0) { fd = s; break; }
    (void)net_sock_close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

void *anl_net_udp_bind(const char *host, int64_t hlen, int64_t port) {
  char *h = net_dup(host, hlen);
  if (!h || port < 0 || port > 65535) { free(h); return NULL; }
  if (net_ensure_init() != 0) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%lld", (long long)port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_DGRAM;
  hints.ai_flags = AI_PASSIVE;
  struct addrinfo *res = NULL;
  if (getaddrinfo(hlen == 0 ? NULL : h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  net_sock_t fd = NET_INVALID_SOCK;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
#ifdef _WIN32
    if (anl_win_wsa_startup() != 0) continue;
#endif
    net_sock_t s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s == NET_INVALID_SOCK) continue;
    (void)net_setsockopt_reuseaddr(s);
    if (net_sock_bind(s, ai->ai_addr, (net_socklen_t)ai->ai_addrlen) == 0) { fd = s; break; }
    (void)net_sock_close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

int64_t anl_net_udp_recvfrom(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !buf || maxlen <= 0 || maxlen > ANL_NET_MAX_RECV) return -1;
  net_set_timeout(h->fd, SO_RCVTIMEO, timeout_ms);
  h->peer_len = (net_socklen_t)sizeof(h->peer);
  int n;
  do {
#ifdef _WIN32
    int plen = (int)sizeof(h->peer);
    h->peer_len = (socklen_t)plen;
    n = recvfrom(h->fd, (char *)buf, (int)maxlen, 0,
                 (struct sockaddr *)&h->peer, &plen);
    h->peer_len = (socklen_t)plen;
#else
    h->peer_len = (net_socklen_t)sizeof(h->peer);
    n = (int)recvfrom(h->fd, buf, (size_t)maxlen, 0,
                      (struct sockaddr *)&h->peer, &h->peer_len);
#endif
  } while (n < 0 && net_last_errno() == NET_EINTR);
  if (n < 0) { errno = net_last_errno(); return -1; }
  h->has_peer = 1;
  return (int64_t)n;
}

int64_t anl_net_udp_send_last(void *handle, const unsigned char *data, int64_t len) {
  anl_net_handle *h = net_check(handle);
  if (!h || !data || len < 0 || !h->has_peer || h->peer_len == 0) return -1;
  int n = (int)sendto(h->fd, (const char *)data, (int)len, NET_MSG_NOSIGNAL,
                      (struct sockaddr *)&h->peer, (net_socklen_t)h->peer_len);
  if (n < 0) { errno = net_last_errno(); return -1; }
  return (int64_t)n;
}

void *anl_net_tcp_listen(const char *host, int64_t hlen, int64_t port, int64_t backlog) {
  char *h = net_dup(host, hlen);
  if (!h || port < 0 || port > 65535) { free(h); return NULL; }
  if (net_ensure_init() != 0) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%lld", (long long)port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  hints.ai_flags = AI_PASSIVE;
  struct addrinfo *res = NULL;
  if (getaddrinfo(hlen == 0 ? NULL : h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  net_sock_t fd = NET_INVALID_SOCK;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
#ifdef _WIN32
    if (anl_win_wsa_startup() != 0) continue;
#endif
    net_sock_t s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s == NET_INVALID_SOCK) continue;
    (void)net_setsockopt_reuseaddr(s);
    if (net_sock_bind(s, ai->ai_addr, (net_socklen_t)ai->ai_addrlen) == 0 &&
        listen(s, backlog > 0 && backlog < 1024 ? (int)backlog : 16) == 0) {
      fd = s;
      break;
    }
    (void)net_sock_close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

int64_t anl_net_local_port(void *handle) {
  anl_net_handle *h = net_check(handle);
  if (!h) return -1;
  struct sockaddr_storage ss;
  net_socklen_t sl = (net_socklen_t)sizeof(ss);
  if (net_sock_getsockname(h->fd, (struct sockaddr *)&ss, &sl) != 0) return -1;
  if (ss.ss_family == AF_INET) return (int64_t)ntohs(((struct sockaddr_in *)&ss)->sin_port);
  if (ss.ss_family == AF_INET6) return (int64_t)ntohs(((struct sockaddr_in6 *)&ss)->sin6_port);
  return -1;
}

void *anl_net_tcp_accept(void *listener, int64_t timeout_ms) {
  anl_net_handle *l = net_check(listener);
  if (!l) return NULL;
  int rc = net_wait_fd(l->fd, timeout_ms, 1);
  if (rc <= 0) return NULL;
  net_sock_t cfd;
  do { cfd = accept(l->fd, NULL, NULL); } while (cfd == NET_INVALID_SOCK && net_last_errno() == NET_EINTR);
  if (cfd == NET_INVALID_SOCK) { errno = net_last_errno(); return NULL; }
  return net_wrap(cfd);
}

int64_t anl_net_send(void *handle, const unsigned char *data, int64_t len, int64_t timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !data || len < 0) return -1;
  if (len == 0) return 0;
  net_set_timeout(h->fd, SO_SNDTIMEO, timeout_ms);
  int64_t done = 0;
  while (done < len) {
    int n = (int)send(h->fd, (const char *)data + done,
                      (int)(len - done), NET_MSG_NOSIGNAL);
    if (n < 0) {
      if (net_last_errno() == NET_EINTR) continue;
      errno = net_last_errno();
      return -1;
    }
    if (n == 0) break;
    done += (int64_t)n;
  }
  return done;
}

int64_t anl_net_recv(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !buf || maxlen < 0 || maxlen > ANL_NET_MAX_RECV) return -1;
  if (maxlen == 0) return 0;
  net_set_timeout(h->fd, SO_RCVTIMEO, timeout_ms);
  int n;
  do { n = (int)recv(h->fd, (char *)buf, (int)maxlen, 0); } while (n < 0 && net_last_errno() == NET_EINTR);
  if (n < 0) { errno = net_last_errno(); return -1; }
  return (int64_t)n;
}

int64_t anl_net_resolve(const char *host, int64_t hlen, char *out, int64_t cap) {
  if (!host || hlen <= 0 || hlen > 1024 || !out || cap <= 0) return -1;
  if (net_ensure_init() != 0) return -1;
  char *h = net_dup(host, hlen);
  if (!h) return -1;
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  struct addrinfo *res = NULL;
  int rc = getaddrinfo(h, NULL, &hints, &res);
  free(h);
  if (rc != 0) return -1;
  char buf[64];
  const char *chosen = NULL;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
    if (ai->ai_family == AF_INET) {
      if (getnameinfo(ai->ai_addr, (net_socklen_t)ai->ai_addrlen, buf,
                      (net_socklen_t)sizeof(buf), NULL, 0,
                      NI_NUMERICHOST) == 0) {
        chosen = buf; break;
      }
    }
  }
  if (!chosen) {
    for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
      if (ai->ai_family == AF_INET6) {
        if (getnameinfo(ai->ai_addr, (net_socklen_t)ai->ai_addrlen, buf,
                        (net_socklen_t)sizeof(buf), NULL, 0,
                        NI_NUMERICHOST) == 0) {
          chosen = buf; break;
        }
      }
    }
  }
  if (!chosen) { freeaddrinfo(res); return -1; }
  size_t len = strlen(chosen);
  if (len >= (size_t)cap) { freeaddrinfo(res); return -1; }
  memcpy(out, chosen, len);
  out[len] = 0;
  freeaddrinfo(res);
  return (int64_t)len;
}

int anl_net_fd(void *handle) {
  anl_net_handle *h = net_check(handle);
#ifdef _WIN32
  return h ? (int)(intptr_t)h->fd : -1;
#else
  return h ? h->fd : -1;
#endif
}

int64_t anl_net_handle_fd(void *handle) {
  anl_net_handle *h = net_check(handle);
  if (!h) {
#ifdef _WIN32
    errno = ANL_EBADF;
#else
    errno = EBADF;
#endif
    return -1;
  }
#ifdef _WIN32
  return (int64_t)(intptr_t)h->fd;
#else
  return (int64_t)h->fd;
#endif
}

int64_t anl_net_wait(void *handle, int64_t timeout_ms, int64_t write_ready) {
  anl_net_handle *h = net_check(handle);
  if (!h) return 0;
  int rc = net_wait_fd(h->fd, timeout_ms, write_ready ? 2 : 1);
  return rc > 0 ? 1 : 0;
}

void anl_net_close(void *handle) {
  anl_net_handle *h = net_check(handle);
  if (!h) return;
  anl_net_handle **pp = &g_net_live;
  while (*pp != NULL && *pp != h) pp = &(*pp)->next_live;
  if (*pp != h) return;
  *pp = h->next_live;
  h->next_live = NULL;
  h->magic = 0;
  if (h->fd != NET_INVALID_SOCK) (void)net_sock_close(h->fd);
  h->fd = NET_INVALID_SOCK;
  free(h);
}
