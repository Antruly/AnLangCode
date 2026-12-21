#ifdef _WIN32
#include "anl_win32.h"
#include "anl_tls_runtime.h"

/* TLS code dynamically loads OpenSSL and passes its int fd handle to
   SSL_set_fd; the Windows socket handle type and OpenSSL DLL layout are not
   adapted in this slice, so report unsupported explicitly. */
void *anl_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify) {
  (void)host; (void)hlen; (void)port; (void)timeout_ms;
  (void)ca_file; (void)calen; (void)verify;
  errno = ANL_ENOSYS;
  return NULL;
}
long anl_tls_send(void *handle, const unsigned char *data, long len) {
  (void)handle; (void)data; (void)len;
  errno = ANL_ENOSYS;
  return -1;
}
long anl_tls_recv(void *handle, unsigned char *buf, long maxlen) {
  (void)handle; (void)buf; (void)maxlen;
  errno = ANL_ENOSYS;
  return -1;
}
void *anl_tls_listen(const char *host, long hlen, long port, long backlog,
                    const char *cert, long certlen, const char *key, long keylen) {
  (void)host; (void)hlen; (void)port; (void)backlog;
  (void)cert; (void)certlen; (void)key; (void)keylen;
  errno = ANL_ENOSYS;
  return NULL;
}
void *anl_tls_accept(void *listener, long timeout_ms) {
  (void)listener; (void)timeout_ms;
  errno = ANL_ENOSYS;
  return NULL;
}
void anl_tls_close(void *handle) { (void)handle; }
#else
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include "anl_net_runtime.h"

#define ANL_TLS_MAGIC 0x55544c53u

typedef struct anl_tls_api {
  void *lib;
  void *(*client_method)(void);
  void *(*server_method)(void);
  int (*ctx_up_ref)(void *);
  int (*use_cert_file)(void *, const char *, int);
  int (*use_key_file)(void *, const char *, int);
  int (*check_key)(const void *);
  int (*do_accept)(void *);
  void *(*ctx_new)(void *);
  void (*ctx_free)(void *);
  void (*set_verify)(void *, int, void *);
  int (*default_paths)(void *);
  int (*load_ca)(void *, const char *, const char *);
  void *(*ssl_new)(void *);
  int (*set_fd)(void *, int);
  long (*ctrl)(void *, int, long, void *);
  int (*set1_host)(void *, const char *);
  int (*do_connect)(void *);
  int (*read_fn)(void *, void *, int);
  int (*write_fn)(void *, const void *, int);
  int (*get_error)(void *, int);
  int (*shutdown_fn)(void *);
  void (*ssl_free)(void *);
  int loaded;
  int available;
} anl_tls_api;

static anl_tls_api g_tls;

static int tls_load(void) {
  if (g_tls.loaded) return g_tls.available;
  g_tls.loaded = 1;
  const char *names[] = {"libssl.so.3", "libssl.so"};
  for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i) {
    void *lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL);
    if (!lib) continue;
    g_tls.lib = lib;
    g_tls.client_method = (void *(*)(void))dlsym(lib, "TLS_client_method");
    g_tls.server_method = (void *(*)(void))dlsym(lib, "TLS_server_method");
    g_tls.ctx_up_ref = (int (*)(void *))dlsym(lib, "SSL_CTX_up_ref");
    g_tls.use_cert_file = (int (*)(void *, const char *, int))dlsym(lib, "SSL_CTX_use_certificate_file");
    g_tls.use_key_file = (int (*)(void *, const char *, int))dlsym(lib, "SSL_CTX_use_PrivateKey_file");
    g_tls.check_key = (int (*)(const void *))dlsym(lib, "SSL_CTX_check_private_key");
    g_tls.do_accept = (int (*)(void *))dlsym(lib, "SSL_accept");
    g_tls.ctx_new = (void *(*)(void *))dlsym(lib, "SSL_CTX_new");
    g_tls.ctx_free = (void (*)(void *))dlsym(lib, "SSL_CTX_free");
    g_tls.set_verify = (void (*)(void *, int, void *))dlsym(lib, "SSL_CTX_set_verify");
    g_tls.default_paths = (int (*)(void *))dlsym(lib, "SSL_CTX_set_default_verify_paths");
    g_tls.load_ca = (int (*)(void *, const char *, const char *))dlsym(lib, "SSL_CTX_load_verify_locations");
    g_tls.ssl_new = (void *(*)(void *))dlsym(lib, "SSL_new");
    g_tls.set_fd = (int (*)(void *, int))dlsym(lib, "SSL_set_fd");
    g_tls.ctrl = (long (*)(void *, int, long, void *))dlsym(lib, "SSL_ctrl");
    g_tls.set1_host = (int (*)(void *, const char *))dlsym(lib, "SSL_set1_host");
    g_tls.do_connect = (int (*)(void *))dlsym(lib, "SSL_connect");
    g_tls.read_fn = (int (*)(void *, void *, int))dlsym(lib, "SSL_read");
    g_tls.write_fn = (int (*)(void *, const void *, int))dlsym(lib, "SSL_write");
    g_tls.get_error = (int (*)(void *, int))dlsym(lib, "SSL_get_error");
    g_tls.shutdown_fn = (int (*)(void *))dlsym(lib, "SSL_shutdown");
    g_tls.ssl_free = (void (*)(void *))dlsym(lib, "SSL_free");
    if (g_tls.client_method && g_tls.server_method && g_tls.ctx_up_ref &&
        g_tls.use_cert_file && g_tls.use_key_file && g_tls.check_key && g_tls.do_accept &&
        g_tls.ctx_new && g_tls.ctx_free && g_tls.set_verify &&
        g_tls.default_paths && g_tls.load_ca && g_tls.ssl_new && g_tls.set_fd &&
        g_tls.ctrl && g_tls.set1_host && g_tls.do_connect && g_tls.read_fn &&
        g_tls.write_fn && g_tls.get_error && g_tls.shutdown_fn && g_tls.ssl_free) {
      g_tls.available = 1;
      return 1;
    }
    dlclose(lib);
    g_tls.lib = NULL;
  }
  g_tls.available = 0;
  return 0;
}

static char *tls_dup(const char *s, long len, long max) {
  if (!s || len < 0 || len > max) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  if (len > 0) memcpy(p, s, (size_t)len);
  p[len] = '\0';
  return p;
}

typedef struct anl_tls_handle {
  void *ctx;
  void *ssl;
  void *net;
  int magic;
} anl_tls_handle;

static anl_tls_handle *tls_check(void *h) {
  anl_tls_handle *t = (anl_tls_handle *)h;
  if (!t || t->magic != (int)ANL_TLS_MAGIC) return NULL;
  return t;
}

void *anl_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify) {
  if (!host || hlen <= 0 || hlen > 1024 || port < 0 || port > 65535 || calen < 0 || calen > 4096) return NULL;
  if (!tls_load()) return NULL;
  char *hc = tls_dup(host, hlen, 1024);
  char *cc = calen > 0 ? tls_dup(ca_file, calen, 4096) : NULL;
  if (!hc) { free(cc); return NULL; }
  void *net = anl_net_tcp_connect(host, hlen, port, timeout_ms);
  if (!net) { free(hc); free(cc); return NULL; }
  int fd = anl_net_fd(net);
  if (fd < 0) { anl_net_close(net); free(hc); free(cc); return NULL; }
  if (timeout_ms > 0) {
    struct timeval tv;
    tv.tv_sec = timeout_ms / 1000;
    tv.tv_usec = (timeout_ms % 1000) * 1000;
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  }
  void *ctx = g_tls.ctx_new(g_tls.client_method());
  if (!ctx) { anl_net_close(net); free(hc); free(cc); return NULL; }
  g_tls.set_verify(ctx, verify ? 1 : 0, NULL);
  if (verify) {
    int ca_ok;
    if (calen > 0) ca_ok = cc ? (g_tls.load_ca(ctx, cc, NULL) == 1) : 0;
    else ca_ok = g_tls.default_paths(ctx) == 1;
    if (!ca_ok) { g_tls.ctx_free(ctx); anl_net_close(net); free(hc); free(cc); return NULL; }
  }
  void *ssl = g_tls.ssl_new(ctx);
  if (!ssl) { g_tls.ctx_free(ctx); anl_net_close(net); free(hc); free(cc); return NULL; }
  if (g_tls.set_fd(ssl, fd) != 1) { g_tls.ssl_free(ssl); g_tls.ctx_free(ctx); anl_net_close(net); free(hc); free(cc); return NULL; }
  (void)g_tls.ctrl(ssl, 55 /* SSL_CTRL_SET_TLSEXT_HOSTNAME */, 0, hc);
  if (verify) {
    if (g_tls.set1_host(ssl, hc) != 1) { g_tls.ssl_free(ssl); g_tls.ctx_free(ctx); anl_net_close(net); free(hc); free(cc); return NULL; }
  }
  if (g_tls.do_connect(ssl) != 1) {
    g_tls.ssl_free(ssl); g_tls.ctx_free(ctx); anl_net_close(net); free(hc); free(cc); return NULL;
  }
  free(hc); free(cc);
  anl_tls_handle *h = (anl_tls_handle *)malloc(sizeof(*h));
  if (!h) { g_tls.ssl_free(ssl); g_tls.ctx_free(ctx); anl_net_close(net); return NULL; }
  h->ctx = ctx; h->ssl = ssl; h->net = net; h->magic = (int)ANL_TLS_MAGIC;
  return h;
}

long anl_tls_send(void *handle, const unsigned char *data, long len) {
  anl_tls_handle *h = tls_check(handle);
  if (!h || !data || len < 0 || len > 1048576L || !g_tls.available) return -1;
  if (len == 0) return 0;
  int n = g_tls.write_fn(h->ssl, data, (int)len);
  return n > 0 ? (long)n : -1;
}

long anl_tls_recv(void *handle, unsigned char *buf, long maxlen) {
  anl_tls_handle *h = tls_check(handle);
  if (!h || !buf || maxlen <= 0 || maxlen > 1048576L || !g_tls.available) return -1;
  int n = g_tls.read_fn(h->ssl, buf, (int)maxlen);
  if (n > 0) return (long)n;
  if (n == 0) return 0;
  int err = g_tls.get_error(h->ssl, n);
  return err == 6 /* SSL_ERROR_ZERO_RETURN */ ? 0 : -1;
}

#define ANL_TLS_LISTEN_MAGIC 0x55544c52
typedef struct anl_tls_listener {
  void *ctx;
  void *net;
  int magic;
} anl_tls_listener;

void *anl_tls_listen(const char *host, long hlen, long port, long backlog,
                    const char *cert, long certlen, const char *key, long keylen) {
  if (!host || hlen < 0 || hlen > 1024 || port < 0 || port > 65535 || port == 0 ||
      certlen <= 0 || certlen > 4096 || keylen <= 0 || keylen > 4096 || !tls_load()) return NULL;
  char *cc = tls_dup(cert, certlen, 4096);
  char *kc = tls_dup(key, keylen, 4096);
  if (!cc || !kc) { free(cc); free(kc); return NULL; }
  void *net = anl_net_tcp_listen(host, hlen, port, backlog);
  if (!net) { free(cc); free(kc); return NULL; }
  void *ctx = g_tls.ctx_new(g_tls.server_method());
  if (!ctx) { anl_net_close(net); free(cc); free(kc); return NULL; }
  if (g_tls.use_cert_file(ctx, cc, 1) != 1 || g_tls.use_key_file(ctx, kc, 1) != 1 ||
      g_tls.check_key(ctx) != 1) {
    g_tls.ctx_free(ctx); anl_net_close(net); free(cc); free(kc); return NULL;
  }
  free(cc); free(kc);
  anl_tls_listener *l = (anl_tls_listener *)malloc(sizeof(*l));
  if (!l) { g_tls.ctx_free(ctx); anl_net_close(net); return NULL; }
  l->ctx = ctx; l->net = net; l->magic = (int)ANL_TLS_LISTEN_MAGIC;
  return l;
}

void *anl_tls_accept(void *listener, long timeout_ms) {
  anl_tls_listener *l = (anl_tls_listener *)listener;
  if (!l || l->magic != (int)ANL_TLS_LISTEN_MAGIC || !g_tls.available) return NULL;
  void *net = anl_net_tcp_accept(l->net, timeout_ms);
  if (!net) return NULL;
  int fd = anl_net_fd(net);
  if (fd < 0) { anl_net_close(net); return NULL; }
  if (timeout_ms > 0) {
    struct timeval tv;
    tv.tv_sec = timeout_ms / 1000;
    tv.tv_usec = (timeout_ms % 1000) * 1000;
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
  }
  void *ssl = g_tls.ssl_new(l->ctx);
  if (!ssl) { anl_net_close(net); return NULL; }
  if (g_tls.set_fd(ssl, fd) != 1) { g_tls.ssl_free(ssl); anl_net_close(net); return NULL; }
  if (g_tls.do_accept(ssl) != 1) { g_tls.ssl_free(ssl); anl_net_close(net); return NULL; }
  (void)g_tls.ctx_up_ref(l->ctx);
  anl_tls_handle *h = (anl_tls_handle *)malloc(sizeof(*h));
  if (!h) { g_tls.ssl_free(ssl); g_tls.ctx_free(l->ctx); anl_net_close(net); return NULL; }
  h->ctx = l->ctx; h->ssl = ssl; h->net = net; h->magic = (int)ANL_TLS_MAGIC;
  return h;
}

void anl_tls_close(void *handle) {
  if (!handle) return;
  anl_tls_handle *h = tls_check(handle);
  if (h) {
    h->magic = 0;
    if (h->ssl && g_tls.available) {
      (void)g_tls.shutdown_fn(h->ssl);
      g_tls.ssl_free(h->ssl);
    }
    if (h->ctx && g_tls.available) g_tls.ctx_free(h->ctx);
    if (h->net) anl_net_close(h->net);
    free(h);
    return;
  }
  anl_tls_listener *l = (anl_tls_listener *)handle;
  if (l->magic == (int)ANL_TLS_LISTEN_MAGIC) {
    l->magic = 0;
    if (l->ctx && g_tls.available) g_tls.ctx_free(l->ctx);
    if (l->net) anl_net_close(l->net);
    free(l);
  }
}

#endif /* _WIN32 */
