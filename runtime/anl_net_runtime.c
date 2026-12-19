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

typedef struct anl_net_handle {
  int fd;
  int magic;
  struct sockaddr_storage peer;
  socklen_t peer_len;
  int has_peer;
} anl_net_handle;

#define ANL_NET_MAGIC 0x554e4554
#define ANL_NET_MAX_RECV 1048576L

static anl_net_handle *net_check(void *h) {
  anl_net_handle *n = (anl_net_handle *)h;
  if (!n || n->magic != ANL_NET_MAGIC || n->fd < 0) return NULL;
  return n;
}

static void *net_wrap(int fd) {
  if (fd < 0) return NULL;
  anl_net_handle *h = (anl_net_handle *)malloc(sizeof(*h));
  if (!h) { close(fd); return NULL; }
  h->fd = fd;
  h->magic = ANL_NET_MAGIC;
  memset(&h->peer, 0, sizeof(h->peer));
  h->peer_len = 0;
  h->has_peer = 0;
  return h;
}

static char *net_dup(const char *s, long len) {
  if (!s || len < 0 || len > 1024) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  if (len > 0) memcpy(p, s, (size_t)len);
  p[len] = '\0';
  return p;
}

static void net_set_timeout(int fd, int opt, long ms) {
  if (ms <= 0) return;
  struct timeval tv;
  tv.tv_sec = ms / 1000;
  tv.tv_usec = (ms % 1000) * 1000;
  (void)setsockopt(fd, SOL_SOCKET, opt, &tv, sizeof(tv));
}

static int net_wait_fd(int fd, long timeout_ms, short events) {
  struct pollfd pfd;
  pfd.fd = fd;
  pfd.events = events;
  pfd.revents = 0;
  int timeout = timeout_ms < 0 ? -1 : (timeout_ms > 1000000 ? 1000000 : (int)timeout_ms);
  int rc;
  do { rc = poll(&pfd, 1, timeout); } while (rc < 0 && errno == EINTR);
  if (rc <= 0) return rc;
  if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) return (pfd.revents & events) ? 1 : -1;
  return (pfd.revents & events) ? 1 : 0;
}

void *anl_net_tcp_connect(const char *host, long hlen, long port, long timeout_ms) {
  char *h = net_dup(host, hlen);
  if (!h || hlen == 0 || port < 0 || port > 65535) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%ld", port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  struct addrinfo *res = NULL;
  if (getaddrinfo(h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  int fd = -1;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
    int s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s < 0) continue;
    int flags = fcntl(s, F_GETFL, 0);
    if (flags >= 0) (void)fcntl(s, F_SETFL, flags | O_NONBLOCK);
    int rc = connect(s, ai->ai_addr, ai->ai_addrlen);
    int ok = 0;
    if (rc == 0) ok = 1;
    else if (errno == EINPROGRESS) {
      long wait_ms = timeout_ms > 0 ? timeout_ms : 5000;
      int wr = net_wait_fd(s, wait_ms, POLLOUT);
      if (wr > 0) {
        int err = 0; socklen_t elen = sizeof(err);
        if (getsockopt(s, SOL_SOCKET, SO_ERROR, &err, &elen) == 0 && err == 0) ok = 1;
      }
    }
    if (ok) {
      if (flags >= 0) (void)fcntl(s, F_SETFL, flags & ~O_NONBLOCK);
      fd = s;
      break;
    }
    close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

void *anl_net_udp_connect(const char *host, long hlen, long port) {
  char *h = net_dup(host, hlen);
  if (!h || hlen == 0 || port < 0 || port > 65535) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%ld", port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_DGRAM;
  struct addrinfo *res = NULL;
  if (getaddrinfo(h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  int fd = -1;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
    int s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s < 0) continue;
    if (connect(s, ai->ai_addr, ai->ai_addrlen) == 0) { fd = s; break; }
    close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

void *anl_net_udp_bind(const char *host, long hlen, long port) {
  char *h = net_dup(host, hlen);
  if (!h || port < 0 || port > 65535) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%ld", port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_DGRAM;
  hints.ai_flags = AI_PASSIVE;
  struct addrinfo *res = NULL;
  if (getaddrinfo(hlen == 0 ? NULL : h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  int fd = -1;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
    int s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s < 0) continue;
    int one = 1;
    (void)setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    if (bind(s, ai->ai_addr, ai->ai_addrlen) == 0) { fd = s; break; }
    close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

long anl_net_udp_recvfrom(void *handle, unsigned char *buf, long maxlen, long timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !buf || maxlen <= 0 || maxlen > ANL_NET_MAX_RECV) return -1;
  net_set_timeout(h->fd, SO_RCVTIMEO, timeout_ms);
  h->peer_len = sizeof(h->peer);
  ssize_t n;
  do {
    h->peer_len = sizeof(h->peer);
    n = recvfrom(h->fd, buf, (size_t)maxlen, 0, (struct sockaddr *)&h->peer, &h->peer_len);
  } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  h->has_peer = 1;
  return (long)n;
}

long anl_net_udp_send_last(void *handle, const unsigned char *data, long len) {
  anl_net_handle *h = net_check(handle);
  if (!h || !data || len < 0 || !h->has_peer || h->peer_len == 0) return -1;
  ssize_t n = sendto(h->fd, data, (size_t)len, MSG_NOSIGNAL, (struct sockaddr *)&h->peer, h->peer_len);
  if (n < 0) return -1;
  return (long)n;
}

void *anl_net_tcp_listen(const char *host, long hlen, long port, long backlog) {
  char *h = net_dup(host, hlen);
  if (!h || port < 0 || port > 65535) { free(h); return NULL; }
  char portbuf[32];
  snprintf(portbuf, sizeof(portbuf), "%ld", port);
  struct addrinfo hints;
  memset(&hints, 0, sizeof(hints));
  hints.ai_family = AF_UNSPEC;
  hints.ai_socktype = SOCK_STREAM;
  hints.ai_flags = AI_PASSIVE;
  struct addrinfo *res = NULL;
  if (getaddrinfo(hlen == 0 ? NULL : h, portbuf, &hints, &res) != 0) { free(h); return NULL; }
  int fd = -1;
  for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
    int s = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
    if (s < 0) continue;
    int one = 1;
    (void)setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    if (bind(s, ai->ai_addr, ai->ai_addrlen) == 0 &&
        listen(s, backlog > 0 && backlog < 1024 ? (int)backlog : 16) == 0) {
      fd = s;
      break;
    }
    close(s);
  }
  freeaddrinfo(res);
  free(h);
  return net_wrap(fd);
}

long anl_net_local_port(void *handle) {
  anl_net_handle *h = net_check(handle);
  if (!h) return -1;
  struct sockaddr_storage ss;
  socklen_t sl = sizeof(ss);
  if (getsockname(h->fd, (struct sockaddr *)&ss, &sl) != 0) return -1;
  if (ss.ss_family == AF_INET) return (long)ntohs(((struct sockaddr_in *)&ss)->sin_port);
  if (ss.ss_family == AF_INET6) return (long)ntohs(((struct sockaddr_in6 *)&ss)->sin6_port);
  return -1;
}

void *anl_net_tcp_accept(void *listener, long timeout_ms) {
  anl_net_handle *l = net_check(listener);
  if (!l) return NULL;
  int rc = net_wait_fd(l->fd, timeout_ms, POLLIN);
  if (rc <= 0) return NULL;
  int cfd;
  do { cfd = accept(l->fd, NULL, NULL); } while (cfd < 0 && errno == EINTR);
  if (cfd < 0) return NULL;
  return net_wrap(cfd);
}

long anl_net_send(void *handle, const unsigned char *data, long len, long timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !data || len < 0) return -1;
  if (len == 0) return 0;
  net_set_timeout(h->fd, SO_SNDTIMEO, timeout_ms);
  long done = 0;
  while (done < len) {
    ssize_t n = send(h->fd, data + done, (size_t)(len - done), MSG_NOSIGNAL);
    if (n < 0) {
      if (errno == EINTR) continue;
      return -1;
    }
    if (n == 0) break;
    done += (long)n;
  }
  return done;
}

long anl_net_recv(void *handle, unsigned char *buf, long maxlen, long timeout_ms) {
  anl_net_handle *h = net_check(handle);
  if (!h || !buf || maxlen < 0 || maxlen > ANL_NET_MAX_RECV) return -1;
  if (maxlen == 0) return 0;
  net_set_timeout(h->fd, SO_RCVTIMEO, timeout_ms);
  ssize_t n;
  do { n = recv(h->fd, buf, (size_t)maxlen, 0); } while (n < 0 && errno == EINTR);
  if (n < 0) return -1;
  return (long)n;
}

long anl_net_resolve(const char *host, long hlen, char *out, long cap) {
  if (!host || hlen <= 0 || hlen > 1024 || !out || cap <= 0) return -1;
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
      if (inet_ntop(AF_INET, &((struct sockaddr_in *)ai->ai_addr)->sin_addr, buf, sizeof(buf))) {
        chosen = buf; break;
      }
    }
  }
  if (!chosen) {
    for (struct addrinfo *ai = res; ai; ai = ai->ai_next) {
      if (ai->ai_family == AF_INET6) {
        if (inet_ntop(AF_INET6, &((struct sockaddr_in6 *)ai->ai_addr)->sin6_addr, buf, sizeof(buf))) {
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
  return (long)len;
}

int anl_net_fd(void *handle) {
  anl_net_handle *h = net_check(handle);
  return h ? h->fd : -1;
}

long anl_net_wait(void *handle, long timeout_ms, long write_ready) {
  anl_net_handle *h = net_check(handle);
  if (!h) return 0;
  int rc = net_wait_fd(h->fd, timeout_ms, write_ready ? POLLOUT : POLLIN);
  return rc > 0 ? 1 : 0;
}

void anl_net_close(void *handle) {
  anl_net_handle *h = (anl_net_handle *)handle;
  if (!h || h->magic != ANL_NET_MAGIC) return;
  h->magic = 0;
  if (h->fd >= 0) close(h->fd);
  h->fd = -1;
  free(h);
}
