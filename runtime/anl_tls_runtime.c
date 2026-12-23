#ifdef _WIN32
#include <stdlib.h>
#include "anl_win32.h"
#include "anl_tls_runtime.h"
#include "anl_backends.h"

/* TLS and X.509 code dynamically loads OpenSSL and passes its int fd handle
   to SSL_set_fd; the Windows socket handle type and OpenSSL DLL layout are
   not adapted in this slice, so report unsupported explicitly. Unknown
   provider names keep the EINVAL contract instead of reporting ENOSYS. */
static int tls_win_backend_errno(void) {
  return (anl_backend_is("tls", 3, "openssl", 7) ||
          anl_backend_is("tls", 3, "mbedtls", 7)) ? ANL_ENOSYS : ANL_EINVAL;
}
static _Thread_local int64_t g_win_last_error = 2;

void *anl_tls_connect(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                     const char *ca_file, int64_t calen, int64_t verify) {
  (void)host; (void)hlen; (void)port; (void)timeout_ms;
  (void)ca_file; (void)calen; (void)verify;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
void *anl_tls_connect_alpn(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                          const char *ca_file, int64_t calen, int64_t verify,
                          const char *alpn, int64_t alen) {
  (void)alpn; (void)alen;
  return anl_tls_connect(host, hlen, port, timeout_ms, ca_file, calen, verify);
}
void *anl_tls_connect_session(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                              const char *ca_file, int64_t calen, int64_t verify,
                              const char *alpn, int64_t alen,
                              const unsigned char *ticket, int64_t ticketlen) {
  (void)ticket; (void)ticketlen;
  return anl_tls_connect_alpn(host, hlen, port, timeout_ms, ca_file, calen,
                              verify, alpn, alen);
}
int64_t anl_tls_send(void *handle, const unsigned char *data, int64_t len, int64_t timeout_ms) {
  (void)handle; (void)data; (void)len; (void)timeout_ms;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return -1;
}
int64_t anl_tls_recv(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms) {
  (void)handle; (void)buf; (void)maxlen; (void)timeout_ms;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return -1;
}
void *anl_tls_listen(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                    const char *cert, int64_t certlen, const char *key, int64_t keylen) {
  (void)host; (void)hlen; (void)port; (void)backlog;
  (void)cert; (void)certlen; (void)key; (void)keylen;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
void *anl_tls_listen_alpn(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                         const char *cert, int64_t certlen, const char *key, int64_t keylen,
                         const char *alpn, int64_t alen) {
  (void)alpn; (void)alen;
  return anl_tls_listen(host, hlen, port, backlog, cert, certlen, key, keylen);
}
void *anl_tls_accept(void *listener, int64_t timeout_ms) {
  (void)listener; (void)timeout_ms;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
int64_t anl_tls_listen_add_sni(void *listener, const char *host, int64_t hlen,
                               const char *cert, int64_t certlen,
                               const char *key, int64_t keylen) {
  (void)listener; (void)host; (void)hlen; (void)cert; (void)certlen;
  (void)key; (void)keylen;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return 0;
}
int64_t anl_tls_listen_set_client_ca(void *listener, const char *ca, int64_t calen,
                                     int64_t require) {
  (void)listener; (void)ca; (void)calen; (void)require;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return 0;
}
void anl_tls_close(void *handle) { (void)handle; }
int64_t anl_tls_query_string(void *handle, int64_t kind, int64_t field, char *out, int64_t cap) {
  (void)handle; (void)kind; (void)field; (void)out; (void)cap;
  g_win_last_error = 2;
  return -1;
}
int64_t anl_tls_query_int(void *handle, int64_t kind, int64_t field, long long *out) {
  (void)handle; (void)kind; (void)field; (void)out;
  g_win_last_error = 2;
  return 0;
}
int64_t anl_tls_last_error(void) { return g_win_last_error; }
void *anl_tls_x509_parse(const unsigned char *data, int64_t len, int64_t format) {
  (void)data; (void)len; (void)format;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
void anl_tls_x509_free(void *handle) { (void)handle; }
int64_t anl_tls_x509_verify(const unsigned char *leaf, int64_t leaflen, int64_t leaffmt,
                        const unsigned char *ca, int64_t calen, int64_t cafmt,
                        const char *host, int64_t hostlen, int64_t unix_time) {
  (void)leaf; (void)leaflen; (void)leaffmt; (void)ca; (void)calen; (void)cafmt;
  (void)host; (void)hostlen; (void)unix_time;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return 8;
}
void *anl_tls_mem_client_new(const char *host, int64_t hlen,
                             const char *ca_file, int64_t calen, int64_t verify,
                             const char *alpn, int64_t alen) {
  (void)host; (void)hlen; (void)ca_file; (void)calen; (void)verify;
  (void)alpn; (void)alen;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
void *anl_tls_mem_server_ctx_new(const char *cert, int64_t certlen,
                                 const char *key, int64_t keylen,
                                 const char *alpn, int64_t alen) {
  (void)cert; (void)certlen; (void)key; (void)keylen; (void)alpn; (void)alen;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
void anl_tls_mem_server_ctx_free(void *ctx_handle) { (void)ctx_handle; }
int64_t anl_tls_mem_server_ctx_add_sni(void *ctx_handle, const char *host, int64_t hlen,
                                       const char *cert, int64_t certlen,
                                       const char *key, int64_t keylen) {
  (void)ctx_handle; (void)host; (void)hlen; (void)cert; (void)certlen;
  (void)key; (void)keylen;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return 0;
}
int64_t anl_tls_mem_server_ctx_set_client_ca(void *ctx_handle, const char *ca,
                                             int64_t calen, int64_t require) {
  (void)ctx_handle; (void)ca; (void)calen; (void)require;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return 0;
}
void *anl_tls_mem_server_new(void *ctx_handle) {
  (void)ctx_handle;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
unsigned char *anl_tls_mem_step(void *handle, const unsigned char *in, int64_t inlen,
                                int64_t *outlen) {
  (void)handle; (void)in; (void)inlen;
  if (outlen) *outlen = 0;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
unsigned char *anl_tls_mem_read_step(void *handle, const unsigned char *in,
                                     int64_t inlen, int64_t *outlen) {
  (void)handle; (void)in; (void)inlen;
  if (outlen) *outlen = 0;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
unsigned char *anl_tls_mem_write_step(void *handle, const unsigned char *in,
                                      int64_t inlen, int64_t *outlen) {
  (void)handle; (void)in; (void)inlen;
  if (outlen) *outlen = 0;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
unsigned char *anl_tls_mem_take_out(void *handle, int64_t *outlen) {
  (void)handle;
  if (outlen) *outlen = 0;
  g_win_last_error = 2;
  errno = tls_win_backend_errno();
  return NULL;
}
int64_t anl_tls_mem_handshake_done(void *handle) {
  (void)handle;
  g_win_last_error = 2;
  return 0;
}
int64_t anl_tls_mem_set_deadline(void *handle, int64_t timeout_ms) {
  (void)handle; (void)timeout_ms;
  g_win_last_error = 2;
  return 0;
}
int64_t anl_tls_mem_deadline_remaining(void *handle) {
  (void)handle;
  g_win_last_error = 2;
  return -1;
}
unsigned char *anl_tls_session_ticket(void *handle, int64_t *outlen) {
  (void)handle;
  if (outlen) *outlen = 0;
  g_win_last_error = 2;
  return NULL;
}
int64_t anl_tls_session_set(void *handle, const unsigned char *data, int64_t len) {
  (void)handle; (void)data; (void)len;
  g_win_last_error = 2;
  return 0;
}
void anl_tls_free_buf(void *p, int64_t len) {
  (void)len;
  free(p);
}
#else
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#include "anl_tls_runtime.h"
#include "anl_net_runtime.h"
#include "anl_crypto_runtime.h"
#include "anl_backends.h"

/* TLS/X.509 is implemented only by the OpenSSL provider on this platform.
   Reject other configured providers instead of silently loading OpenSSL:
   reserved mbedtls and unknown names both fail closed (ENOSYS / EINVAL). */
static int tls_backend_available(void) {
  if (anl_backend_is("tls", 3, "openssl", 7)) return 1;
  errno = anl_backend_is("tls", 3, "mbedtls", 7) ? ENOSYS : EINVAL;
  return 0;
}

#define ANL_TLS_MAGIC 0x55544c53u
#define ANL_TLS_LISTEN_MAGIC 0x55544c52u
#define ANL_TLS_MEM_MAGIC 0x55544c4du
#define ANL_TLS_MEM_CTX_MAGIC 0x55544c43u
#define ANL_X509_MAGIC 0x58353039u
#define ANL_TLS_MAX_FIELD 16384L
#define ANL_TLS_MEM_MAX_STEP 1048576L
#define ANL_TLS_MEM_MAX_OUT 16777216L
#define ANL_TLS_TICKET_MAX 131072L
#define ANL_TLS_SESS_CACHE_CLIENT 0x0001L
#define ANL_TLS_SESS_CACHE_SERVER 0x0002L
#define ANL_TLS_CTRL_SET_SESS_CACHE_MODE 44L
#define ANL_TLS_CTRL_SET_TLSEXT_HOSTNAME 55L
#define ANL_TLS_TLSEXT_NAMETYPE_HOST_NAME 0L
#define ANL_TLS_BIO_CTRL_PENDING 10
#define ANL_TLS_BIO_C_SET_BUF_MEM_EOF_RETURN 130

typedef struct anl_tls_sni_cert {
  char *hostname;
  char *cert;
  char *key;
} anl_tls_sni_cert;

typedef struct anl_tls_ctx {
  void *ctx;
  unsigned char *alpn;
  unsigned int alpn_len;
  int refs;
  int verify_peer;
  int mtls_require;
  anl_tls_sni_cert *sni;
  size_t sni_count;
  size_t sni_cap;
} anl_tls_ctx;

typedef struct anl_tls_handle anl_tls_handle;
typedef struct anl_tls_listener anl_tls_listener;
typedef struct anl_tls_mem_handle anl_tls_mem_handle;
typedef struct anl_tls_mem_ctx_handle anl_tls_mem_ctx_handle;
typedef struct anl_x509_handle anl_x509_handle;
typedef struct tls_buf {
  unsigned char *p;
  int64_t len;
  int64_t cap;
} tls_buf;

struct anl_tls_handle {
  void *ssl;
  anl_tls_ctx *ctxw;
  void *net;
  int magic;
  anl_tls_handle *next_live;
};

struct anl_tls_listener {
  anl_tls_ctx *ctxw;
  void *net;
  int magic;
  anl_tls_listener *next_live;
};

struct anl_tls_mem_handle {
  void *ssl;
  void *rbio;
  void *wbio;
  anl_tls_ctx *ctxw;
  tls_buf pending;
  int magic;
  int is_server;
  int verify;
  int started;
  int state; /* 0 handshaking, 1 established, 2 failed */
  int fail_code;
  int has_deadline;
  long long deadline_ms;
  anl_tls_mem_handle *next_live;
};

struct anl_tls_mem_ctx_handle {
  anl_tls_ctx *ctxw;
  int magic;
  anl_tls_mem_ctx_handle *next_live;
};

struct anl_x509_handle {
  void *cert;
  int magic;
  anl_x509_handle *next_live;
};

static _Thread_local int64_t g_last_error = 0;
static _Thread_local anl_tls_handle *g_tls_live = NULL;
static _Thread_local anl_tls_listener *g_tls_listeners = NULL;
static _Thread_local anl_tls_mem_handle *g_tls_mem_live = NULL;
static _Thread_local anl_tls_mem_ctx_handle *g_tls_mem_ctx_live = NULL;
static _Thread_local anl_x509_handle *g_x509_live = NULL;

typedef struct anl_tls_api {
  void *lib;
  void *(*client_method)(void);
  void *(*server_method)(void);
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
  int64_t (*ctrl)(void *, int, int64_t, void *);
  int (*set1_host)(void *, const char *);
  int (*do_connect)(void *);
  int (*read_fn)(void *, void *, int);
  int (*write_fn)(void *, const void *, int);
  int (*get_error)(void *, int);
  int64_t (*get_verify_result)(const void *);
  int (*shutdown_fn)(void *);
  void (*ssl_free)(void *);
  int (*set_alpn_protos)(void *, const unsigned char *, unsigned int);
  void (*set_alpn_select_cb)(void *, int (*)(void *, const unsigned char **,
                                             unsigned char *, const unsigned char *,
                                             unsigned int, void *), void *);
  void (*get0_alpn_selected)(const void *, const unsigned char **, unsigned int *);
  const char *(*get_version)(const void *);
  const void *(*get_current_cipher)(const void *);
  const char *(*cipher_get_name)(const void *);
  int (*session_reused)(const void *);
  /* memory BIO / stepwise handshake + session ticket hooks */
  void *(*bio_new)(const void *);
  const void *(*bio_s_mem)(void);
  int (*bio_read)(void *, void *, int);
  int (*bio_write)(void *, const void *, int);
  int64_t (*bio_ctrl)(void *, int, int64_t, void *);
  int (*bio_free)(void *);
  void (*openssl_cleanse)(void *, size_t);
  void (*set_bio)(void *, void *, void *);
  void (*set_connect_state)(void *);
  void (*set_accept_state)(void *);
  int (*do_handshake)(void *);
  int64_t (*ctx_ctrl)(void *, int, int64_t, void *);
  void *(*get1_session)(void *);
  int (*set_session)(void *, void *);
  int (*i2d_session)(const void *, unsigned char **);
  void *(*d2i_session)(void *, const unsigned char **, int64_t);
  void (*session_free)(void *);
  int (*session_has_ticket)(const void *);
  int (*set_num_tickets)(void *, size_t);
  const char *(*get_servername)(const void *, int);
  void (*set_cert_cb_ssl)(void *, int (*)(void *, void *), void *);
  int (*use_cert_file_ssl)(void *, const char *, int);
  int (*use_key_file_ssl)(void *, const char *, int);
  int (*check_private_key_ssl)(const void *);
  void *(*get1_peer_certificate)(void *);
  void *(*get_peer_certificate)(void *);
  int (*set_session_id_context)(void *, const unsigned char *, unsigned int);
  int loaded;
  int available;
} anl_tls_api;

static anl_tls_api g_tls;
static pthread_once_t g_tls_once = PTHREAD_ONCE_INIT;

static void tls_load_impl(void) {
  g_tls.loaded = 1;
  const char *names[] = {"libssl.so.3", "libssl.so.4", "libssl.so"};
  for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i) {
    void *lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL);
    if (!lib) continue;
    g_tls.lib = lib;
    g_tls.client_method = (void *(*)(void))dlsym(lib, "TLS_client_method");
    g_tls.server_method = (void *(*)(void))dlsym(lib, "TLS_server_method");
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
    g_tls.ctrl = (int64_t (*)(void *, int, int64_t, void *))dlsym(lib, "SSL_ctrl");
    g_tls.set1_host = (int (*)(void *, const char *))dlsym(lib, "SSL_set1_host");
    g_tls.do_connect = (int (*)(void *))dlsym(lib, "SSL_connect");
    g_tls.read_fn = (int (*)(void *, void *, int))dlsym(lib, "SSL_read");
    g_tls.write_fn = (int (*)(void *, const void *, int))dlsym(lib, "SSL_write");
    g_tls.get_error = (int (*)(void *, int))dlsym(lib, "SSL_get_error");
    g_tls.get_verify_result = (int64_t (*)(const void *))dlsym(lib, "SSL_get_verify_result");
    g_tls.shutdown_fn = (int (*)(void *))dlsym(lib, "SSL_shutdown");
    g_tls.ssl_free = (void (*)(void *))dlsym(lib, "SSL_free");
    g_tls.set_alpn_protos = (int (*)(void *, const unsigned char *, unsigned int))dlsym(lib, "SSL_CTX_set_alpn_protos");
    g_tls.set_alpn_select_cb = (void (*)(void *, int (*)(void *, const unsigned char **,
                                                         unsigned char *, const unsigned char *,
                                                         unsigned int, void *), void *))dlsym(lib, "SSL_CTX_set_alpn_select_cb");
    g_tls.get0_alpn_selected = (void (*)(const void *, const unsigned char **, unsigned int *))dlsym(lib, "SSL_get0_alpn_selected");
    g_tls.get_version = (const char *(*)(const void *))dlsym(lib, "SSL_get_version");
    g_tls.get_current_cipher = (const void *(*)(const void *))dlsym(lib, "SSL_get_current_cipher");
    g_tls.cipher_get_name = (const char *(*)(const void *))dlsym(lib, "SSL_CIPHER_get_name");
    g_tls.session_reused = (int (*)(const void *))dlsym(lib, "SSL_session_reused");
    g_tls.bio_new = (void *(*)(const void *))dlsym(lib, "BIO_new");
    g_tls.bio_s_mem = (const void *(*)(void))dlsym(lib, "BIO_s_mem");
    g_tls.bio_read = (int (*)(void *, void *, int))dlsym(lib, "BIO_read");
    g_tls.bio_write = (int (*)(void *, const void *, int))dlsym(lib, "BIO_write");
    g_tls.bio_ctrl = (int64_t (*)(void *, int, int64_t, void *))dlsym(lib, "BIO_ctrl");
    g_tls.bio_free = (int (*)(void *))dlsym(lib, "BIO_free");
    g_tls.openssl_cleanse = (void (*)(void *, size_t))dlsym(lib, "OPENSSL_cleanse");
    g_tls.set_bio = (void (*)(void *, void *, void *))dlsym(lib, "SSL_set_bio");
    g_tls.set_connect_state = (void (*)(void *))dlsym(lib, "SSL_set_connect_state");
    g_tls.set_accept_state = (void (*)(void *))dlsym(lib, "SSL_set_accept_state");
    g_tls.do_handshake = (int (*)(void *))dlsym(lib, "SSL_do_handshake");
    g_tls.ctx_ctrl = (int64_t (*)(void *, int, int64_t, void *))dlsym(lib, "SSL_CTX_ctrl");
    g_tls.get1_session = (void *(*)(void *))dlsym(lib, "SSL_get1_session");
    g_tls.set_session = (int (*)(void *, void *))dlsym(lib, "SSL_set_session");
    g_tls.i2d_session = (int (*)(const void *, unsigned char **))dlsym(lib, "i2d_SSL_SESSION");
    g_tls.d2i_session = (void *(*)(void *, const unsigned char **, int64_t))dlsym(lib, "d2i_SSL_SESSION");
    g_tls.session_free = (void (*)(void *))dlsym(lib, "SSL_SESSION_free");
    g_tls.session_has_ticket = (int (*)(const void *))dlsym(lib, "SSL_SESSION_has_ticket");
    g_tls.set_num_tickets = (int (*)(void *, size_t))dlsym(lib, "SSL_CTX_set_num_tickets");
    g_tls.get_servername = (const char *(*)(const void *, int))dlsym(lib, "SSL_get_servername");
    g_tls.set_cert_cb_ssl = (void (*)(void *, int (*)(void *, void *), void *))dlsym(lib, "SSL_set_cert_cb");
    g_tls.use_cert_file_ssl = (int (*)(void *, const char *, int))dlsym(lib, "SSL_use_certificate_file");
    g_tls.use_key_file_ssl = (int (*)(void *, const char *, int))dlsym(lib, "SSL_use_PrivateKey_file");
    g_tls.check_private_key_ssl = (int (*)(const void *))dlsym(lib, "SSL_check_private_key");
    g_tls.get1_peer_certificate = (void *(*)(void *))dlsym(lib, "SSL_get1_peer_certificate");
    g_tls.get_peer_certificate = (void *(*)(void *))dlsym(lib, "SSL_get_peer_certificate");
    g_tls.set_session_id_context = (int (*)(void *, const unsigned char *, unsigned int))dlsym(lib, "SSL_CTX_set_session_id_context");
    if (g_tls.client_method && g_tls.server_method &&
        g_tls.use_cert_file && g_tls.use_key_file && g_tls.check_key && g_tls.do_accept &&
        g_tls.ctx_new && g_tls.ctx_free && g_tls.set_verify &&
        g_tls.default_paths && g_tls.load_ca && g_tls.ssl_new && g_tls.set_fd &&
        g_tls.ctrl && g_tls.set1_host && g_tls.do_connect && g_tls.read_fn &&
        g_tls.write_fn && g_tls.get_error && g_tls.get_verify_result &&
        g_tls.shutdown_fn && g_tls.ssl_free &&
        g_tls.set_alpn_protos && g_tls.set_alpn_select_cb && g_tls.get0_alpn_selected &&
        g_tls.get_version && g_tls.get_current_cipher && g_tls.cipher_get_name &&
        g_tls.session_reused &&
        g_tls.bio_new && g_tls.bio_s_mem && g_tls.bio_read && g_tls.bio_write &&
        g_tls.bio_ctrl && g_tls.bio_free && g_tls.set_bio &&
        g_tls.set_connect_state && g_tls.set_accept_state && g_tls.do_handshake &&
        g_tls.ctx_ctrl && g_tls.get1_session && g_tls.set_session &&
        g_tls.i2d_session && g_tls.d2i_session && g_tls.session_free &&
        g_tls.get_servername) {
      g_tls.available = 1;
      return;
    }
    dlclose(lib);
    g_tls.lib = NULL;
  }
  g_tls.available = 0;
}

static int tls_load(void) {
  if (!tls_backend_available()) return 0;
  (void)pthread_once(&g_tls_once, tls_load_impl);
  return g_tls.available;
}

typedef struct anl_x509_api {
  void *lib;
  void *(*bio_new_mem_buf)(const void *, int);
  int (*bio_free)(void *);
  void *(*pem_read_bio_x509)(void *, void *, void *, void *);
  void *(*d2i_x509)(void *, const unsigned char **, int64_t);
  void (*x509_free)(void *);
  const void *(*x509_get_subject_name)(const void *);
  const void *(*x509_get_issuer_name)(const void *);
  char *(*name_oneline)(const void *, char *, int);
  int (*name_get_text_by_nid)(const void *, int, char *, int);
  const void *(*x509_get0_serial)(const void *);
  const unsigned char *(*asn1_string_get0_data)(const void *);
  int (*asn1_string_length)(const void *);
  void *(*x509_get_ext_d2i)(const void *, int, int *, int *);
  int (*sk_num)(const void *);
  void *(*sk_value)(const void *, int);
  void (*general_names_free)(void *);
  void *(*general_name_get0_value)(void *, int *);
  const void *(*x509_get0_notbefore)(const void *);
  const void *(*x509_get0_notafter)(const void *);
  int (*asn1_time_to_tm)(const void *, struct tm *);
  uint64_t (*x509_get_extension_flags)(const void *);
  int64_t (*x509_get_pathlen)(const void *);
  void *(*x509_get0_pubkey)(const void *);
  int (*evp_pkey_get_base_id)(const void *);
  int (*evp_pkey_get_bits)(const void *);
  const char *(*obj_nid2sn)(int);
  int (*x509_get_signature_nid)(const void *);
  int (*x509_digest)(const void *, const void *, unsigned char *, unsigned int *);
  void *(*x509_get_x509_pubkey)(const void *);
  int (*i2d_x509_pubkey)(const void *, unsigned char **);
  const void *(*evp_sha256)(void);
  int (*x509_check_host)(const void *, const char *, size_t, unsigned int, char **);
  int (*x509_check_ip_asc)(const void *, const char *, unsigned int);
  int64_t (*x509_get_version)(const void *);
  void *(*store_new)(void);
  void (*store_free)(void *);
  int (*store_add_cert)(void *, const void *);
  void *(*store_ctx_new)(void);
  void (*store_ctx_free)(void *);
  int (*store_ctx_init)(void *, void *, void *, void *);
  int (*verify_cert)(void *);
  int (*store_ctx_get_error)(const void *);
  const char *(*verify_cert_error_string)(int64_t);
  void *(*store_ctx_get0_param)(void *);
  void (*verify_param_set_time)(void *, int64_t);
  void *(*sk_new_null)(void);
  int (*sk_push)(void *, const void *);
  void (*sk_free)(void *);
  void (*err_clear_error)(void);
  unsigned long (*err_peek_last_error)(void);
  void (*err_error_string_n)(unsigned long, char *, size_t);
  int loaded;
  int available;
} anl_x509_api;

static anl_x509_api g_x509;
static pthread_once_t g_x509_once = PTHREAD_ONCE_INIT;

static void x509_load_impl(void) {
  g_x509.loaded = 1;
  const char *names[] = {"libcrypto.so.3", "libcrypto.so.4", "libcrypto.so"};
  for (size_t i = 0; i < sizeof(names)/sizeof(names[0]); ++i) {
    void *lib = dlopen(names[i], RTLD_NOW | RTLD_LOCAL);
    if (!lib) continue;
    g_x509.lib = lib;
    g_x509.bio_new_mem_buf = (void *(*)(const void *, int))dlsym(lib, "BIO_new_mem_buf");
    g_x509.bio_free = (int (*)(void *))dlsym(lib, "BIO_free");
    g_x509.pem_read_bio_x509 = (void *(*)(void *, void *, void *, void *))dlsym(lib, "PEM_read_bio_X509");
    g_x509.d2i_x509 = (void *(*)(void *, const unsigned char **, int64_t))dlsym(lib, "d2i_X509");
    g_x509.x509_free = (void (*)(void *))dlsym(lib, "X509_free");
    g_x509.x509_get_subject_name = (const void *(*)(const void *))dlsym(lib, "X509_get_subject_name");
    g_x509.x509_get_issuer_name = (const void *(*)(const void *))dlsym(lib, "X509_get_issuer_name");
    g_x509.name_oneline = (char *(*)(const void *, char *, int))dlsym(lib, "X509_NAME_oneline");
    g_x509.name_get_text_by_nid = (int (*)(const void *, int, char *, int))dlsym(lib, "X509_NAME_get_text_by_NID");
    g_x509.x509_get0_serial = (const void *(*)(const void *))dlsym(lib, "X509_get0_serialNumber");
    g_x509.asn1_string_get0_data = (const unsigned char *(*)(const void *))dlsym(lib, "ASN1_STRING_get0_data");
    g_x509.asn1_string_length = (int (*)(const void *))dlsym(lib, "ASN1_STRING_length");
    g_x509.x509_get_ext_d2i = (void *(*)(const void *, int, int *, int *))dlsym(lib, "X509_get_ext_d2i");
    g_x509.sk_num = (int (*)(const void *))dlsym(lib, "OPENSSL_sk_num");
    g_x509.sk_value = (void *(*)(const void *, int))dlsym(lib, "OPENSSL_sk_value");
    g_x509.general_names_free = (void (*)(void *))dlsym(lib, "GENERAL_NAMES_free");
    g_x509.general_name_get0_value = (void *(*)(void *, int *))dlsym(lib, "GENERAL_NAME_get0_value");
    g_x509.x509_get0_notbefore = (const void *(*)(const void *))dlsym(lib, "X509_get0_notBefore");
    g_x509.x509_get0_notafter = (const void *(*)(const void *))dlsym(lib, "X509_get0_notAfter");
    g_x509.asn1_time_to_tm = (int (*)(const void *, struct tm *))dlsym(lib, "ASN1_TIME_to_tm");
    g_x509.x509_get_extension_flags = (uint64_t (*)(const void *))dlsym(lib, "X509_get_extension_flags");
    g_x509.x509_get_pathlen = (int64_t (*)(const void *))dlsym(lib, "X509_get_pathlen");
    g_x509.x509_get0_pubkey = (void *(*)(const void *))dlsym(lib, "X509_get0_pubkey");
    g_x509.evp_pkey_get_base_id = (int (*)(const void *))dlsym(lib, "EVP_PKEY_get_base_id");
    g_x509.evp_pkey_get_bits = (int (*)(const void *))dlsym(lib, "EVP_PKEY_get_bits");
    g_x509.obj_nid2sn = (const char *(*)(int))dlsym(lib, "OBJ_nid2sn");
    g_x509.x509_get_signature_nid = (int (*)(const void *))dlsym(lib, "X509_get_signature_nid");
    g_x509.x509_digest = (int (*)(const void *, const void *, unsigned char *, unsigned int *))dlsym(lib, "X509_digest");
    g_x509.x509_get_x509_pubkey = (void *(*)(const void *))dlsym(lib, "X509_get_X509_PUBKEY");
    g_x509.i2d_x509_pubkey = (int (*)(const void *, unsigned char **))dlsym(lib, "i2d_X509_PUBKEY");
    g_x509.evp_sha256 = (const void *(*)(void))dlsym(lib, "EVP_sha256");
    g_x509.x509_check_host = (int (*)(const void *, const char *, size_t, unsigned int, char **))dlsym(lib, "X509_check_host");
    g_x509.x509_check_ip_asc = (int (*)(const void *, const char *, unsigned int))dlsym(lib, "X509_check_ip_asc");
    g_x509.x509_get_version = (int64_t (*)(const void *))dlsym(lib, "X509_get_version");
    g_x509.store_new = (void *(*)(void))dlsym(lib, "X509_STORE_new");
    g_x509.store_free = (void (*)(void *))dlsym(lib, "X509_STORE_free");
    g_x509.store_add_cert = (int (*)(void *, const void *))dlsym(lib, "X509_STORE_add_cert");
    g_x509.store_ctx_new = (void *(*)(void))dlsym(lib, "X509_STORE_CTX_new");
    g_x509.store_ctx_free = (void (*)(void *))dlsym(lib, "X509_STORE_CTX_free");
    g_x509.store_ctx_init = (int (*)(void *, void *, void *, void *))dlsym(lib, "X509_STORE_CTX_init");
    g_x509.verify_cert = (int (*)(void *))dlsym(lib, "X509_verify_cert");
    g_x509.store_ctx_get_error = (int (*)(const void *))dlsym(lib, "X509_STORE_CTX_get_error");
    g_x509.verify_cert_error_string = (const char *(*)(int64_t))dlsym(lib, "X509_verify_cert_error_string");
    g_x509.store_ctx_get0_param = (void *(*)(void *))dlsym(lib, "X509_STORE_CTX_get0_param");
    g_x509.verify_param_set_time = (void (*)(void *, int64_t))dlsym(lib, "X509_VERIFY_PARAM_set_time");
    g_x509.sk_new_null = (void *(*)(void))dlsym(lib, "OPENSSL_sk_new_null");
    g_x509.sk_push = (int (*)(void *, const void *))dlsym(lib, "OPENSSL_sk_push");
    g_x509.sk_free = (void (*)(void *))dlsym(lib, "OPENSSL_sk_free");
    g_x509.err_clear_error = (void (*)(void))dlsym(lib, "ERR_clear_error");
    g_x509.err_peek_last_error = (unsigned long (*)(void))dlsym(lib, "ERR_peek_last_error");
    g_x509.err_error_string_n = (void (*)(unsigned long, char *, size_t))dlsym(lib, "ERR_error_string_n");
    if (g_x509.bio_new_mem_buf && g_x509.bio_free && g_x509.pem_read_bio_x509 &&
        g_x509.d2i_x509 && g_x509.x509_free &&
        g_x509.x509_get_subject_name && g_x509.x509_get_issuer_name &&
        g_x509.name_oneline &&
        g_x509.name_get_text_by_nid && g_x509.x509_get0_serial &&
        g_x509.asn1_string_get0_data && g_x509.asn1_string_length &&
        g_x509.x509_get_ext_d2i && g_x509.sk_num && g_x509.sk_value &&
        g_x509.general_names_free && g_x509.general_name_get0_value &&
        g_x509.x509_get0_notbefore && g_x509.x509_get0_notafter &&
        g_x509.asn1_time_to_tm && g_x509.x509_get_extension_flags &&
        g_x509.x509_get_pathlen && g_x509.x509_get0_pubkey &&
        g_x509.evp_pkey_get_base_id && g_x509.evp_pkey_get_bits &&
        g_x509.obj_nid2sn && g_x509.x509_get_signature_nid &&
        g_x509.x509_digest && g_x509.evp_sha256 && g_x509.x509_check_host &&
        g_x509.x509_check_ip_asc && g_x509.x509_get_version &&
        g_x509.store_new && g_x509.store_free && g_x509.store_add_cert &&
        g_x509.store_ctx_new && g_x509.store_ctx_free && g_x509.store_ctx_init &&
        g_x509.verify_cert && g_x509.store_ctx_get_error &&
        g_x509.verify_cert_error_string &&
        g_x509.store_ctx_get0_param && g_x509.verify_param_set_time &&
        g_x509.sk_new_null && g_x509.sk_push && g_x509.sk_free &&
        g_x509.err_clear_error) {
      g_x509.available = 1;
      return;
    }
    dlclose(lib);
    g_x509.lib = NULL;
  }
  g_x509.available = 0;
}

static int x509_load(void) {
  if (!tls_backend_available()) return 0;
  (void)pthread_once(&g_x509_once, x509_load_impl);
  return g_x509.available;
}

static char *tls_dup(const char *s, int64_t len, int64_t max) {
  if (!s || len < 0 || len > max) return NULL;
  char *p = (char *)malloc((size_t)len + 1u);
  if (!p) return NULL;
  if (len > 0) memcpy(p, s, (size_t)len);
  p[len] = '\0';
  return p;
}

static int tls_errno_is_timeout(int e) {
  return e == EAGAIN || e == EWOULDBLOCK || e == ETIMEDOUT;
}

/* Classify a failed server handshake: true when a peer-certificate
   verification problem caused it (missing/untrusted/bad client
   certificate) rather than a protocol/ALPN failure. Consumes the current
   OpenSSL error queue entry to keep later handshakes clean. */
static int tls_failure_is_verify(const void *ssl, int mtls_require) {
  int64_t vres = g_tls.get_verify_result(ssl);
  char ebuf[256];
  ebuf[0] = '\0';
  if (x509_load() && g_x509.err_peek_last_error && g_x509.err_error_string_n) {
    unsigned long e = g_x509.err_peek_last_error();
    if (e != 0) g_x509.err_error_string_n(e, ebuf, sizeof(ebuf));
    if (g_x509.err_clear_error) g_x509.err_clear_error();
  }
  if (vres != 0) return 1;
  if (!mtls_require) return 0;
  if (ebuf[0] == '\0') return 0;
  if (strstr(ebuf, "certificate required") != NULL ||
      strstr(ebuf, "did not return a certificate") != NULL ||
      strstr(ebuf, "no suitable certificate") != NULL ||
      strstr(ebuf, "unknown ca") != NULL ||
      strstr(ebuf, "certificate verify failed") != NULL ||
      strstr(ebuf, "bad certificate") != NULL ||
      strstr(ebuf, "unknown certificate") != NULL ||
      strstr(ebuf, "unsupported certificate") != NULL ||
      strstr(ebuf, "certificate expired") != NULL ||
      strstr(ebuf, "certificate revoked") != NULL ||
      strstr(ebuf, "access denied") != NULL)
    return 1;
  return 0;
}

static void tls_set_socket_timeout(int fd, int64_t timeout_ms) {
  if (fd < 0 || timeout_ms <= 0) return;
  struct timeval tv;
  tv.tv_sec = timeout_ms / 1000;
  tv.tv_usec = (timeout_ms % 1000) * 1000;
  (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
  (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
}

static int tls_build_alpn_wire(const char *s, int64_t len, unsigned char **out,
                               unsigned int *outlen) {
  *out = NULL;
  *outlen = 0;
  if (len < 0 || len > 4096) return 0;
  if (len == 0) return 1;
  if (!s) return 0;
  unsigned char *wire = (unsigned char *)malloc((size_t)len + 2u);
  if (!wire) return 0;
  unsigned int total = 0;
  int64_t i = 0;
  for (;;) {
    int64_t start = i;
    while (i < len && s[i] != ',') i++;
    int64_t plen = i - start;
    if (plen <= 0 || plen > 255) { free(wire); return 0; }
    for (int64_t k = 0; k < plen; ++k) {
      unsigned char ch = (unsigned char)s[start + k];
      if (ch < 0x21u || ch > 0x7eu || ch == ',') { free(wire); return 0; }
    }
    wire[total++] = (unsigned char)plen;
    memcpy(wire + total, s + start, (size_t)plen);
    total += (unsigned int)plen;
    if (i >= len) break;
    i++;
    if (i >= len) { free(wire); return 0; }
  }
  *out = wire;
  *outlen = total;
  return 1;
}

static int tls_ascii_tolower(int c) {
  return (c >= 'A' && c <= 'Z') ? c - 'A' + 'a' : c;
}

static int tls_ascii_casecmp(const char *a, const char *b) {
  while (*a && *b) {
    int ca = tls_ascii_tolower((unsigned char)*a);
    int cb = tls_ascii_tolower((unsigned char)*b);
    if (ca != cb) return ca - cb;
    a++;
    b++;
  }
  return tls_ascii_tolower((unsigned char)*a) -
         tls_ascii_tolower((unsigned char)*b);
}

/* Validate an SNI certificate pattern: lowercase-able DNS labels or a single
   leading wildcard label ("*.example.com" with at least two suffix labels). */
static int tls_sni_pattern_valid(const char *h) {
  if (!h) return 0;
  size_t n = strlen(h);
  if (n == 0 || n > 253 || h[n - 1] == '.') return 0;
  size_t start = 0;
  int labels = 0;
  int wildcard = 0;
  while (start < n) {
    size_t end = start;
    while (end < n && h[end] != '.') end++;
    size_t len = end - start;
    if (len == 0 || len > 63) return 0;
    if (h[start] == '*') {
      if (labels != 0 || len != 1 || wildcard) return 0;
      wildcard = 1;
    } else {
      for (size_t i = start; i < end; ++i) {
        unsigned char c = (unsigned char)h[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '-' || c == '_'))
          return 0;
      }
    }
    labels++;
    if (end == n) break;
    start = end + 1;
    if (start == n) return 0;
  }
  if (wildcard && labels < 3) return 0;
  return labels >= 1;
}

static int tls_sni_match(const char *pattern, const char *host) {
  if (pattern[0] == '*' && pattern[1] == '.') {
    const char *dot = strchr(host, '.');
    if (!dot || dot == host) return 0;
    return tls_ascii_casecmp(dot, pattern + 1) == 0;
  }
  return tls_ascii_casecmp(pattern, host) == 0;
}

/* Per-connection SNI certificate selection callback (SSL_set_cert_cb). */
static int tls_server_cert_cb(void *ssl, void *arg) {
  anl_tls_ctx *cw = (anl_tls_ctx *)arg;
  if (!ssl || !cw || cw->sni_count == 0) return 1;
  if (!g_tls.get_servername || !g_tls.use_cert_file_ssl ||
      !g_tls.use_key_file_ssl || !g_tls.check_private_key_ssl)
    return 0;
  const char *host = g_tls.get_servername(ssl, (int)ANL_TLS_TLSEXT_NAMETYPE_HOST_NAME);
  if (!host || host[0] == '\0') return 1;
  for (size_t i = 0; i < cw->sni_count; ++i) {
    if (tls_sni_match(cw->sni[i].hostname, host)) {
      if (g_tls.use_cert_file_ssl(ssl, cw->sni[i].cert, 1) != 1) return 0;
      if (g_tls.use_key_file_ssl(ssl, cw->sni[i].key, 1) != 1) return 0;
      if (g_tls.check_private_key_ssl(ssl) != 1) return 0;
      return 1;
    }
  }
  return 1;
}

static int tls_attach_cert_cb(void *ssl, anl_tls_ctx *cw) {
  if (!ssl || !cw || cw->sni_count == 0) return 1;
  if (!g_tls.set_cert_cb_ssl) return 0;
  g_tls.set_cert_cb_ssl(ssl, tls_server_cert_cb, cw);
  return 1;
}

static int tls_validate_cert_key_pair(const char *cert, const char *key) {
  void *tctx = g_tls.ctx_new(g_tls.server_method());
  if (!tctx) return 0;
  int ok = g_tls.use_cert_file(tctx, cert, 1) == 1 &&
           g_tls.use_key_file(tctx, key, 1) == 1 &&
           g_tls.check_key(tctx) == 1;
  g_tls.ctx_free(tctx);
  return ok;
}

static int64_t tls_ctx_add_sni(anl_tls_ctx *cw, const char *host, int64_t hlen,
                               const char *cert, int64_t certlen,
                               const char *key, int64_t keylen) {
  g_last_error = 0;
  if (!cw || !cw->ctx) { g_last_error = 1; return 0; }
  if (!host || hlen <= 0 || hlen > 253 ||
      memchr(host, '\0', (size_t)hlen) != NULL ||
      !cert || certlen <= 0 || certlen > 4096 ||
      memchr(cert, '\0', (size_t)certlen) != NULL ||
      !key || keylen <= 0 || keylen > 4096 ||
      memchr(key, '\0', (size_t)keylen) != NULL) {
    g_last_error = 1;
    return 0;
  }
  if (!tls_load()) { g_last_error = 2; return 0; }
  if (!g_tls.set_cert_cb_ssl || !g_tls.use_cert_file_ssl ||
      !g_tls.use_key_file_ssl || !g_tls.check_private_key_ssl) {
    g_last_error = 2;
    return 0;
  }
  char *hc = tls_dup(host, hlen, 253);
  char *cc = tls_dup(cert, certlen, 4096);
  char *kc = tls_dup(key, keylen, 4096);
  if (!hc || !cc || !kc) {
    free(hc); free(cc); free(kc);
    g_last_error = 1;
    return 0;
  }
  if (!tls_sni_pattern_valid(hc)) {
    free(hc); free(cc); free(kc);
    g_last_error = 1;
    return 0;
  }
  for (size_t i = 0; i < cw->sni_count; ++i) {
    if (tls_ascii_casecmp(cw->sni[i].hostname, hc) == 0) {
      free(hc); free(cc); free(kc);
      g_last_error = 1;
      return 0;
    }
  }
  if (!tls_validate_cert_key_pair(cc, kc)) {
    free(hc); free(cc); free(kc);
    g_last_error = 1;
    return 0;
  }
  if (cw->sni_count == cw->sni_cap) {
    size_t ncap = cw->sni_cap ? cw->sni_cap * 2 : 4;
    anl_tls_sni_cert *ns =
        (anl_tls_sni_cert *)realloc(cw->sni, ncap * sizeof(*ns));
    if (!ns) {
      free(hc); free(cc); free(kc);
      g_last_error = 1;
      return 0;
    }
    cw->sni = ns;
    cw->sni_cap = ncap;
  }
  for (size_t i = 0; hc[i]; ++i) {
    int c = tls_ascii_tolower((unsigned char)hc[i]);
    hc[i] = (char)c;
  }
  cw->sni[cw->sni_count].hostname = hc;
  cw->sni[cw->sni_count].cert = cc;
  cw->sni[cw->sni_count].key = kc;
  cw->sni_count++;
  g_last_error = 0;
  return 1;
}

static int64_t tls_ctx_set_client_ca(anl_tls_ctx *cw, const char *ca,
                                     int64_t calen, int64_t require) {
  g_last_error = 0;
  if (!cw || !cw->ctx || !ca || calen <= 0 || calen > 4096 ||
      memchr(ca, '\0', (size_t)calen) != NULL) {
    g_last_error = 1;
    return 0;
  }
  if (!tls_load()) { g_last_error = 2; return 0; }
  char *cc = tls_dup(ca, calen, 4096);
  if (!cc) { g_last_error = 1; return 0; }
  if (g_tls.load_ca(cw->ctx, cc, NULL) != 1) {
    free(cc);
    g_last_error = 1;
    return 0;
  }
  free(cc);
  g_tls.set_verify(cw->ctx, require ? 3 : 1, NULL);
  cw->verify_peer = 1;
  cw->mtls_require = require ? 1 : 0;
  g_last_error = 0;
  return 1;
}

/* Server ALPN callback: choose the first server-preferred protocol also
   offered by the client; fail the handshake when there is no overlap. */
static int tls_alpn_select_cb(void *ssl, const unsigned char **out,
                              unsigned char *outlen, const unsigned char *in,
                              unsigned int inlen, void *arg) {
  (void)ssl;
  anl_tls_ctx *c = (anl_tls_ctx *)arg;
  if (!c || !c->alpn || c->alpn_len == 0) return 3;
  unsigned int si = 0;
  while (si < c->alpn_len) {
    unsigned int slen = c->alpn[si++];
    if (si + slen > c->alpn_len) return 2;
    const unsigned char *sp = c->alpn + si;
    si += slen;
    unsigned int ci = 0;
    while (ci < inlen) {
      unsigned int clen = in[ci++];
      if (ci + clen > inlen) return 2;
      if (clen == slen && memcmp(in + ci, sp, slen) == 0) {
        *out = in + ci;
        *outlen = (unsigned char)clen;
        return 0;
      }
      ci += clen;
    }
  }
  return 2;
}

static void tls_ctx_destroy(anl_tls_ctx *cw) {
  if (!cw) return;
  if (cw->ctx && g_tls.available) g_tls.ctx_free(cw->ctx);
  if (cw->alpn) {
    memset(cw->alpn, 0, cw->alpn_len);
    free(cw->alpn);
  }
  if (cw->sni) {
    for (size_t i = 0; i < cw->sni_count; ++i) {
      free(cw->sni[i].hostname);
      free(cw->sni[i].cert);
      free(cw->sni[i].key);
    }
    free(cw->sni);
  }
  free(cw);
}

static void tls_ctx_release(anl_tls_ctx *cw) {
  if (!cw) return;
  if (cw->refs > 1) {
    cw->refs--;
    return;
  }
  tls_ctx_destroy(cw);
}

static anl_tls_handle *tls_handle_check(void *h) {
  if (!h) return NULL;
  for (anl_tls_handle *p = g_tls_live; p != NULL; p = p->next_live) {
    if ((void *)p == h && p->magic == (int)ANL_TLS_MAGIC) return p;
  }
  return NULL;
}

static anl_tls_listener *tls_listener_check(void *h) {
  if (!h) return NULL;
  for (anl_tls_listener *p = g_tls_listeners; p != NULL; p = p->next_live) {
    if ((void *)p == h && p->magic == (int)ANL_TLS_LISTEN_MAGIC) return p;
  }
  return NULL;
}

static anl_x509_handle *x509_handle_check(void *h) {
  if (!h) return NULL;
  for (anl_x509_handle *p = g_x509_live; p != NULL; p = p->next_live) {
    if ((void *)p == h && p->magic == (int)ANL_X509_MAGIC) return p;
  }
  return NULL;
}

static int64_t copy_cstr_bounded(char *out, int64_t cap, const char *s) {
  if (!out || cap <= 0 || !s) return -1;
  size_t n = strlen(s);
  if (n > (size_t)cap) return -1;
  if (n > 0) memcpy(out, s, n);
  return (int64_t)n;
}

static void tls_secure_zero(void *p, size_t n) {
  if (!p || n == 0) return;
  if (g_tls.available && g_tls.openssl_cleanse) {
    g_tls.openssl_cleanse(p, n);
    return;
  }
  volatile unsigned char *v = (volatile unsigned char *)p;
  while (n > 0) {
    *v++ = 0;
    n--;
  }
}

static void tls_secure_free_buf(void *p, int64_t len) {
  if (!p) return;
  if (len > 0) tls_secure_zero(p, (size_t)len);
  free(p);
}

static long long tls_now_ms(void) {
  struct timespec ts;
  if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
  return (long long)ts.tv_sec * 1000LL + (long long)(ts.tv_nsec / 1000000LL);
}

static void tls_buf_clear(tls_buf *b) {
  if (!b) return;
  if (b->p) {
    if (b->cap > 0) tls_secure_zero(b->p, (size_t)b->cap);
    free(b->p);
  }
  b->p = NULL;
  b->len = 0;
  b->cap = 0;
}

static int tls_buf_reserve(tls_buf *b, int64_t extra) {
  if (!b || extra < 0) return 0;
  if (b->len > ANL_TLS_MEM_MAX_OUT - extra) return 0;
  int64_t need = b->len + extra;
  if (need <= b->cap) return 1;
  int64_t cap = b->cap > 0 ? b->cap : 256;
  while (cap < need) {
    if (cap > ANL_TLS_MEM_MAX_OUT / 2) { cap = ANL_TLS_MEM_MAX_OUT; break; }
    cap *= 2;
  }
  if (cap < need) return 0;
  unsigned char *np = (unsigned char *)realloc(b->p, (size_t)cap);
  if (!np) return 0;
  b->p = np;
  b->cap = cap;
  return 1;
}

static int tls_buf_append(tls_buf *b, const void *data, int64_t len) {
  if (!b || len < 0) return 0;
  if (len == 0) return 1;
  if (!data) return 0;
  if (!tls_buf_reserve(b, len)) return 0;
  memcpy(b->p + b->len, data, (size_t)len);
  b->len += len;
  return 1;
}

static unsigned char *tls_buf_finish(tls_buf *b, int64_t *outlen) {
  if (outlen) *outlen = 0;
  if (!b) return NULL;
  unsigned char *out = b->p;
  if (!out) {
    out = (unsigned char *)malloc(1);
    if (!out) return NULL;
  }
  if (outlen) *outlen = b->len;
  b->p = NULL;
  b->len = 0;
  b->cap = 0;
  return out;
}

static unsigned char *tls_empty_buf(int64_t *outlen) {
  if (outlen) *outlen = 0;
  return (unsigned char *)malloc(1);
}

static anl_tls_mem_handle *tls_mem_check(void *h) {
  if (!h) return NULL;
  for (anl_tls_mem_handle *p = g_tls_mem_live; p != NULL; p = p->next_live) {
    if ((void *)p == h && p->magic == (int)ANL_TLS_MEM_MAGIC) return p;
  }
  return NULL;
}

static anl_tls_mem_ctx_handle *tls_mem_ctx_check(void *h) {
  if (!h) return NULL;
  for (anl_tls_mem_ctx_handle *p = g_tls_mem_ctx_live; p != NULL; p = p->next_live) {
    if ((void *)p == h && p->magic == (int)ANL_TLS_MEM_CTX_MAGIC) return p;
  }
  return NULL;
}

static void tls_ctx_set_cache_mode(void *ctx, int64_t mode) {
  if (ctx && g_tls.available && g_tls.ctx_ctrl) {
    (void)g_tls.ctx_ctrl(ctx, ANL_TLS_CTRL_SET_SESS_CACHE_MODE, mode, NULL);
  }
}

static int tls_ticket_valid(const unsigned char *ticket, int64_t ticketlen) {
  if (!ticket || ticketlen <= 0 || ticketlen > ANL_TLS_TICKET_MAX) return 0;
  const unsigned char *p = ticket;
  void *sess = g_tls.d2i_session(NULL, &p, ticketlen);
  if (!sess) {
    if (g_x509.err_clear_error) g_x509.err_clear_error();
    return 0;
  }
  int ok = p == ticket + ticketlen;
  g_tls.session_free(sess);
  return ok;
}

static int tls_session_deserialize_set(void *ssl, const unsigned char *ticket,
                                       int64_t ticketlen) {
  if (!ssl || !ticket || ticketlen <= 0 || ticketlen > ANL_TLS_TICKET_MAX) return 0;
  const unsigned char *p = ticket;
  void *sess = g_tls.d2i_session(NULL, &p, ticketlen);
  if (!sess) {
    if (g_x509.err_clear_error) g_x509.err_clear_error();
    return 0;
  }
  if (p != ticket + ticketlen) {
    g_tls.session_free(sess);
    return 0;
  }
  int ok = g_tls.set_session(ssl, sess) == 1;
  g_tls.session_free(sess);
  return ok;
}

static unsigned char *tls_session_serialize(void *ssl, int64_t *outlen) {
  if (outlen) *outlen = 0;
  void *sess = g_tls.get1_session(ssl);
  if (!sess) return tls_empty_buf(outlen);
  int len = g_tls.i2d_session(sess, NULL);
  if (len <= 0 || len > ANL_TLS_TICKET_MAX) {
    g_tls.session_free(sess);
    return tls_empty_buf(outlen);
  }
  unsigned char *buf = (unsigned char *)malloc((size_t)len);
  if (!buf) {
    g_tls.session_free(sess);
    g_last_error = 1;
    return NULL;
  }
  unsigned char *p = buf;
  int n = g_tls.i2d_session(sess, &p);
  g_tls.session_free(sess);
  if (n != len) {
    tls_secure_free_buf(buf, len);
    return tls_empty_buf(outlen);
  }
  if (outlen) *outlen = (int64_t)len;
  return buf;
}

static int tls_mem_deadline_expired(anl_tls_mem_handle *h) {
  return h->has_deadline && tls_now_ms() >= h->deadline_ms;
}

static int tls_mem_check_state(anl_tls_mem_handle *h) {
  if (tls_mem_deadline_expired(h)) {
    if (h->state != 2) {
      h->state = 2;
      h->fail_code = 6;
    }
    g_last_error = 6;
    return 0;
  }
  if (h->state == 2) {
    g_last_error = h->fail_code;
    return 0;
  }
  return 1;
}

/* Drain all currently pending bytes from the SSL write BIO, appending them to b. */
static int tls_drain_wbio(anl_tls_mem_handle *h, tls_buf *b) {
  if (!h || !h->wbio || !b) return 0;
  for (int guard = 0; guard < 64; ++guard) {
    int64_t pend = g_tls.bio_ctrl(h->wbio, ANL_TLS_BIO_CTRL_PENDING, 0, NULL);
    if (pend <= 0) return 1;
    if (pend > ANL_TLS_MEM_MAX_OUT || b->len > ANL_TLS_MEM_MAX_OUT - pend) {
      g_last_error = 8;
      return 0;
    }
    if (!tls_buf_reserve(b, pend)) {
      g_last_error = 1;
      return 0;
    }
    int take = pend > 1048576L ? 1048576 : (int)pend;
    int got = g_tls.bio_read(h->wbio, b->p + b->len, take);
    if (got <= 0) break;
    b->len += (int64_t)got;
  }
  return 1;
}

/* Feed caller-provided peer bytes into the SSL read BIO. */
static int tls_feed_rbio(anl_tls_mem_handle *h, const unsigned char *in, int64_t inlen) {
  if (!h || !h->rbio) return 0;
  if (inlen < 0 || inlen > ANL_TLS_MEM_MAX_STEP) {
    g_last_error = 1;
    return 0;
  }
  if (inlen == 0) return 1;
  if (!in) {
    g_last_error = 1;
    return 0;
  }
  long long pending = (long long)g_tls.bio_ctrl(h->rbio, ANL_TLS_BIO_CTRL_PENDING, 0, NULL);
  if (pending < 0 || pending + inlen > 4LL * ANL_TLS_MEM_MAX_STEP) {
    g_last_error = 8;
    return 0;
  }
  int w = g_tls.bio_write(h->rbio, in, (int)inlen);
  if (w != (int)inlen) {
    g_last_error = 8;
    return 0;
  }
  return 1;
}

static int64_t x509_build_sans(void *cert, int only_dns, char *out, int64_t cap) {
  void *names = g_x509.x509_get_ext_d2i(cert, 85 /* NID_subject_alt_name */, NULL, NULL);
  if (!names) return 0;
  char *tmp = (char *)malloc((size_t)ANL_TLS_MAX_FIELD);
  if (!tmp) { g_x509.general_names_free(names); return -1; }
  int64_t pos = 0;
  int n = g_x509.sk_num(names);
  for (int i = 0; i < n; ++i) {
    void *gn = g_x509.sk_value(names, i);
    if (!gn) continue;
    int type = 0;
    void *val = g_x509.general_name_get0_value(gn, &type);
    if (!val) continue;
    if (only_dns && type != 2) continue;
    const char *prefix = NULL;
    const char *bytes = NULL;
    int64_t blen = 0;
    char ipbuf[64];
    if (type == 1) prefix = "EMAIL:";
    else if (type == 2) prefix = only_dns ? "" : "DNS:";
    else if (type == 6) prefix = only_dns ? NULL : "URI:";
    else if (type == 7) {
      if (only_dns) continue;
      const unsigned char *d = g_x509.asn1_string_get0_data(val);
      int dl = g_x509.asn1_string_length(val);
      if (!d || (dl != 4 && dl != 16)) continue;
      if (!inet_ntop(dl == 4 ? AF_INET : AF_INET6, d, ipbuf, sizeof(ipbuf))) continue;
      prefix = "IP:";
      bytes = ipbuf;
      blen = (int64_t)strlen(ipbuf);
    } else continue;
    if (!bytes) {
      bytes = (const char *)g_x509.asn1_string_get0_data(val);
      blen = (int64_t)g_x509.asn1_string_length(val);
      if (!bytes || blen < 0) continue;
    }
    int64_t plen = prefix ? (int64_t)strlen(prefix) : 0;
    char sep = only_dns ? ',' : ';';
    int64_t need = (pos > 0 ? 1 : 0) + plen + blen;
    if (pos + need >= ANL_TLS_MAX_FIELD) {
      free(tmp);
      g_x509.general_names_free(names);
      return -1;
    }
    if (pos > 0) tmp[pos++] = sep;
    if (plen > 0) {
      memcpy(tmp + pos, prefix, (size_t)plen);
      pos += plen;
    }
    if (blen > 0) {
      memcpy(tmp + pos, bytes, (size_t)blen);
      pos += blen;
    }
  }
  g_x509.general_names_free(names);
  if (pos > cap) { free(tmp); return -1; }
  if (pos > 0) memcpy(out, tmp, (size_t)pos);
  free(tmp);
  return pos;
}

static int64_t x509_query_string(void *cert, int64_t field, char *out, int64_t cap) {
  if (!cert || !out || cap <= 0) return -1;
  switch (field) {
    case 0:
    case 1: {
      const void *name = field == 0 ? g_x509.x509_get_subject_name(cert)
                                    : g_x509.x509_get_issuer_name(cert);
      if (!name) return -1;
      char tmp[2048];
      tmp[0] = '\0';
      if (!g_x509.name_oneline(name, tmp, (int)sizeof(tmp))) return -1;
      return copy_cstr_bounded(out, cap, tmp);
    }
    case 2:
    case 3: {
      const void *name = field == 2 ? g_x509.x509_get_subject_name(cert)
                                    : g_x509.x509_get_issuer_name(cert);
      if (!name) return -1;
      char tmp[1024];
      tmp[0] = '\0';
      int n = g_x509.name_get_text_by_nid(name, 13 /* NID_commonName */, tmp,
                                          (int)sizeof(tmp));
      if (n < 0) return -1;
      if ((int64_t)n > cap) return -1;
      if (n > 0) memcpy(out, tmp, (size_t)n);
      return (int64_t)n;
    }
    case 4: {
      const void *sn = g_x509.x509_get0_serial(cert);
      if (!sn) return -1;
      const unsigned char *d = g_x509.asn1_string_get0_data(sn);
      int dl = g_x509.asn1_string_length(sn);
      if (!d || dl <= 0) return -1;
      if ((int64_t)dl * 2 > cap) return -1;
      static const char hex[] = "0123456789abcdef";
      for (int i = 0; i < dl; ++i) {
        out[i * 2] = hex[(d[i] >> 4) & 15u];
        out[i * 2 + 1] = hex[d[i] & 15u];
      }
      return (int64_t)dl * 2;
    }
    case 5: return x509_build_sans(cert, 0, out, cap);
    case 6: return x509_build_sans(cert, 1, out, cap);
    case 7: {
      unsigned char md[32];
      unsigned int mdlen = 0;
      const void *sha = g_x509.evp_sha256();
      if (!sha || g_x509.x509_digest(cert, sha, md, &mdlen) != 1 || mdlen != 32) return -1;
      if (cap < 64) return -1;
      static const char hex[] = "0123456789abcdef";
      for (unsigned int i = 0; i < 32; ++i) {
        out[i * 2] = hex[(md[i] >> 4) & 15u];
        out[i * 2 + 1] = hex[md[i] & 15u];
      }
      return 64;
    }
    case 8: {
      void *pub = g_x509.x509_get0_pubkey(cert);
      if (!pub) return -1;
      int nid = g_x509.evp_pkey_get_base_id(pub);
      const char *sn = g_x509.obj_nid2sn(nid);
      return copy_cstr_bounded(out, cap, sn ? sn : "unknown");
    }
    case 9: {
      int nid = g_x509.x509_get_signature_nid(cert);
      const char *sn = g_x509.obj_nid2sn(nid);
      return copy_cstr_bounded(out, cap, sn ? sn : "unknown");
    }
    case 10:
    case 11: {
      void *pubkey = g_x509.x509_get_x509_pubkey
          ? g_x509.x509_get_x509_pubkey(cert) : NULL;
      if (!pubkey || !g_x509.i2d_x509_pubkey) return -1;
      int derlen = g_x509.i2d_x509_pubkey(pubkey, NULL);
      if (derlen <= 0 || derlen > 65536) return -1;
      unsigned char *der = (unsigned char *)malloc((size_t)derlen);
      if (!der) return -1;
      unsigned char *p = der;
      if (g_x509.i2d_x509_pubkey(pubkey, &p) != derlen) {
        free(der);
        return -1;
      }
      char hex[129];
      int64_t want = field == 10 ? 64 : 128;
      int ok;
      if (field == 10)
        ok = anl_crypto_sha256_hex(der, (int64_t)derlen, hex) != 0;
      else
        ok = anl_crypto_sha512_hex(der, (int64_t)derlen, hex) != 0;
      free(der);
      if (!ok || cap < want) return -1;
      memcpy(out, hex, (size_t)want);
      return want;
    }
    default:
      return -1;
  }
}

static int64_t x509_time_to_seconds(const void *t) {
  if (!t) return -1;
  struct tm tm;
  memset(&tm, 0, sizeof(tm));
  if (g_x509.asn1_time_to_tm(t, &tm) != 1) return -1;
  long long y = (long long)tm.tm_year + 1900LL;
  long long m = (long long)tm.tm_mon + 1LL;
  long long d = (long long)tm.tm_mday;
  y -= (m <= 2) ? 1 : 0;
  long long era = (y >= 0 ? y : y - 399LL) / 400LL;
  unsigned yoe = (unsigned)(y - era * 400LL);
  unsigned doy = (unsigned)((153LL * (m + (m > 2 ? -3LL : 9LL)) + 2LL) / 5LL + d - 1LL);
  unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
  long long days = era * 146097LL + (long long)doe - 719468LL;
  long long secs = days * 86400LL + (long long)tm.tm_hour * 3600LL +
                   (long long)tm.tm_min * 60LL + (long long)tm.tm_sec;
  return (int64_t)secs;
}

static int64_t x509_query_int(void *cert, int64_t field, long long *out) {
  if (!cert || !out) return 0;
  switch (field) {
    case 0: {
      int64_t secs = x509_time_to_seconds(g_x509.x509_get0_notbefore(cert));
      if (secs < 0) return 0;
      *out = (long long)secs;
      return 1;
    }
    case 1: {
      int64_t secs = x509_time_to_seconds(g_x509.x509_get0_notafter(cert));
      if (secs < 0) return 0;
      *out = (long long)secs;
      return 1;
    }
    case 2:
      *out = (g_x509.x509_get_extension_flags(cert) & 0x10u /* EXFLAG_CA */) ? 1 : 0;
      return 1;
    case 3:
      *out = (long long)g_x509.x509_get_pathlen(cert);
      return 1;
    case 4: {
      void *pub = g_x509.x509_get0_pubkey(cert);
      if (!pub) return 0;
      int bits = g_x509.evp_pkey_get_bits(pub);
      if (bits <= 0) return 0;
      *out = (long long)bits;
      return 1;
    }
    case 5:
      *out = (long long)(g_x509.x509_get_version(cert) + 1);
      return 1;
    case 6: {
      void *names = g_x509.x509_get_ext_d2i(cert, 85, NULL, NULL);
      int64_t count = 0;
      if (names) {
        int n = g_x509.sk_num(names);
        if (n > 0) count = (int64_t)n;
        g_x509.general_names_free(names);
      }
      *out = (long long)count;
      return 1;
    }
    default:
      return 0;
  }
}

int64_t anl_tls_last_error(void) { return g_last_error; }

void *anl_tls_connect(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                     const char *ca_file, int64_t calen, int64_t verify) {
  return anl_tls_connect_alpn(host, hlen, port, timeout_ms, ca_file, calen,
                              verify, NULL, 0);
}

static void *tls_connect_impl(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                              const char *ca_file, int64_t calen, int64_t verify,
                              const char *alpn, int64_t alen,
                              const unsigned char *ticket, int64_t ticketlen) {
  g_last_error = 0;
  if (!host || hlen <= 0 || hlen > 1024 || port < 0 || port > 65535 ||
      calen < 0 || calen > 4096 || (!alpn && alen != 0) || alen < 0 || alen > 4096 ||
      (!ticket && ticketlen != 0) || ticketlen < 0 || ticketlen > ANL_TLS_TICKET_MAX) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_load()) { g_last_error = 2; return NULL; }
  if (ticketlen > 0 && !tls_ticket_valid(ticket, ticketlen)) {
    g_last_error = 1;
    return NULL;
  }
  unsigned char *alpn_wire = NULL;
  unsigned int alpn_wire_len = 0;
  if (!tls_build_alpn_wire(alpn, alen, &alpn_wire, &alpn_wire_len)) {
    g_last_error = 1;
    return NULL;
  }
  char *hc = tls_dup(host, hlen, 1024);
  char *cc = calen > 0 ? tls_dup(ca_file, calen, 4096) : NULL;
  if (!hc || (calen > 0 && !cc)) {
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  void *net = anl_net_tcp_connect(host, hlen, port, timeout_ms);
  if (!net) {
    int64_t err = tls_errno_is_timeout(errno) ? 6 : 3;
    free(hc); free(cc); free(alpn_wire);
    g_last_error = err;
    return NULL;
  }
  int fd = anl_net_fd(net);
  if (fd < 0) {
    anl_net_close(net);
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 3;
    return NULL;
  }
  tls_set_socket_timeout(fd, timeout_ms);
  anl_tls_ctx *cw = (anl_tls_ctx *)calloc(1, sizeof(*cw));
  if (!cw) {
    anl_net_close(net);
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  cw->ctx = g_tls.ctx_new(g_tls.client_method());
  if (!cw->ctx) {
    free(cw);
    anl_net_close(net);
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 2;
    return NULL;
  }
  cw->alpn = alpn_wire;
  cw->alpn_len = alpn_wire_len;
  cw->refs = 1;
  cw->verify_peer = verify ? 1 : 0;
  alpn_wire = NULL;
  void *ssl = NULL;
  int64_t err = 4;
  tls_ctx_set_cache_mode(cw->ctx, ANL_TLS_SESS_CACHE_CLIENT);
  g_tls.set_verify(cw->ctx, verify ? 1 : 0, NULL);
  if (verify) {
    int ca_ok;
    if (calen > 0) ca_ok = cc ? (g_tls.load_ca(cw->ctx, cc, NULL) == 1) : 0;
    else ca_ok = g_tls.default_paths(cw->ctx) == 1;
    if (!ca_ok) { err = 5; goto fail; }
  }
  if (cw->alpn_len > 0) {
    if (g_tls.set_alpn_protos(cw->ctx, cw->alpn, cw->alpn_len) != 0) {
      err = 4;
      goto fail;
    }
  }
  ssl = g_tls.ssl_new(cw->ctx);
  if (!ssl) { err = 4; goto fail; }
  if (g_tls.set_fd(ssl, fd) != 1) { err = 4; goto fail; }
  (void)g_tls.ctrl(ssl, ANL_TLS_CTRL_SET_TLSEXT_HOSTNAME,
                   ANL_TLS_TLSEXT_NAMETYPE_HOST_NAME, hc);
  if (verify) {
    if (g_tls.set1_host(ssl, hc) != 1) { err = 5; goto fail; }
  }
  if (ticketlen > 0) {
    if (!tls_session_deserialize_set(ssl, ticket, ticketlen)) { err = 1; goto fail; }
  }
  if (g_tls.do_connect(ssl) != 1) {
    int saved_errno = errno;
    if (verify && g_tls.get_verify_result(ssl) != 0) err = 5;
    else if (tls_errno_is_timeout(saved_errno)) err = 6;
    else err = 4;
    goto fail;
  }
  if (cw->alpn_len > 0) {
    const unsigned char *sel = NULL;
    unsigned int sellen = 0;
    g_tls.get0_alpn_selected(ssl, &sel, &sellen);
    if (!sel || sellen == 0) { err = 4; goto fail; }
  }
  anl_tls_handle *h = (anl_tls_handle *)malloc(sizeof(*h));
  if (!h) { err = 1; goto fail; }
  h->ctxw = cw;
  h->ssl = ssl;
  h->net = net;
  h->magic = (int)ANL_TLS_MAGIC;
  h->next_live = g_tls_live;
  g_tls_live = h;
  free(hc);
  free(cc);
  g_last_error = 0;
  return h;
fail:
  free(alpn_wire);
  if (ssl) g_tls.ssl_free(ssl);
  tls_ctx_destroy(cw);
  anl_net_close(net);
  free(hc);
  free(cc);
  g_last_error = err;
  return NULL;
}

void *anl_tls_connect_alpn(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                          const char *ca_file, int64_t calen, int64_t verify,
                          const char *alpn, int64_t alen) {
  return tls_connect_impl(host, hlen, port, timeout_ms, ca_file, calen, verify,
                          alpn, alen, NULL, 0);
}

void *anl_tls_connect_session(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                              const char *ca_file, int64_t calen, int64_t verify,
                              const char *alpn, int64_t alen,
                              const unsigned char *ticket, int64_t ticketlen) {
  return tls_connect_impl(host, hlen, port, timeout_ms, ca_file, calen, verify,
                          alpn, alen, ticket, ticketlen);
}

void *anl_tls_listen(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                    const char *cert, int64_t certlen, const char *key, int64_t keylen) {
  return anl_tls_listen_alpn(host, hlen, port, backlog, cert, certlen, key,
                             keylen, NULL, 0);
}

void *anl_tls_listen_alpn(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                         const char *cert, int64_t certlen, const char *key, int64_t keylen,
                         const char *alpn, int64_t alen) {
  g_last_error = 0;
  if (!host || hlen < 0 || hlen > 1024 || port < 0 || port > 65535 || port == 0 ||
      certlen <= 0 || certlen > 4096 || keylen <= 0 || keylen > 4096 ||
      (!alpn && alen != 0) || alen < 0 || alen > 4096) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_load()) { g_last_error = 2; return NULL; }
  unsigned char *alpn_wire = NULL;
  unsigned int alpn_wire_len = 0;
  if (!tls_build_alpn_wire(alpn, alen, &alpn_wire, &alpn_wire_len)) {
    g_last_error = 1;
    return NULL;
  }
  char *cc = tls_dup(cert, certlen, 4096);
  char *kc = tls_dup(key, keylen, 4096);
  if (!cc || !kc) {
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  void *net = anl_net_tcp_listen(host, hlen, port, backlog);
  if (!net) {
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 3;
    return NULL;
  }
  anl_tls_ctx *cw = (anl_tls_ctx *)calloc(1, sizeof(*cw));
  if (!cw) {
    anl_net_close(net);
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  cw->ctx = g_tls.ctx_new(g_tls.server_method());
  if (!cw->ctx) {
    free(cw);
    anl_net_close(net);
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 2;
    return NULL;
  }
  cw->alpn = alpn_wire;
  cw->alpn_len = alpn_wire_len;
  cw->refs = 1;
  alpn_wire = NULL;
  tls_ctx_set_cache_mode(cw->ctx, ANL_TLS_SESS_CACHE_SERVER);
  if (g_tls.set_session_id_context)
    (void)g_tls.set_session_id_context(cw->ctx,
                                       (const unsigned char *)"anlangsrv", 9);
  if (g_tls.set_num_tickets) (void)g_tls.set_num_tickets(cw->ctx, 2);
  if (cw->alpn_len > 0) {
    g_tls.set_alpn_select_cb(cw->ctx, tls_alpn_select_cb, cw);
  }
  if (g_tls.use_cert_file(cw->ctx, cc, 1) != 1 ||
      g_tls.use_key_file(cw->ctx, kc, 1) != 1 ||
      g_tls.check_key(cw->ctx) != 1) {
    tls_ctx_destroy(cw);
    anl_net_close(net);
    free(cc); free(kc);
    g_last_error = 1;
    return NULL;
  }
  free(cc);
  free(kc);
  anl_tls_listener *l = (anl_tls_listener *)malloc(sizeof(*l));
  if (!l) {
    tls_ctx_destroy(cw);
    anl_net_close(net);
    g_last_error = 1;
    return NULL;
  }
  l->ctxw = cw;
  l->net = net;
  l->magic = (int)ANL_TLS_LISTEN_MAGIC;
  l->next_live = g_tls_listeners;
  g_tls_listeners = l;
  g_last_error = 0;
  return l;
}

void *anl_tls_accept(void *listener, int64_t timeout_ms) {
  g_last_error = 0;
  anl_tls_listener *l = tls_listener_check(listener);
  if (!l) { g_last_error = 1; return NULL; }
  if (!g_tls.available) { g_last_error = 2; return NULL; }
  void *net = anl_net_tcp_accept(l->net, timeout_ms);
  if (!net) {
    int e = errno;
    g_last_error = (timeout_ms >= 0 || tls_errno_is_timeout(e)) ? 6 : 3;
    return NULL;
  }
  int fd = anl_net_fd(net);
  if (fd < 0) {
    anl_net_close(net);
    g_last_error = 3;
    return NULL;
  }
  tls_set_socket_timeout(fd, timeout_ms);
  void *ssl = g_tls.ssl_new(l->ctxw->ctx);
  if (!ssl) {
    anl_net_close(net);
    g_last_error = 4;
    return NULL;
  }
  if (l->ctxw->sni_count > 0 && !tls_attach_cert_cb(ssl, l->ctxw)) {
    g_tls.ssl_free(ssl);
    anl_net_close(net);
    g_last_error = 4;
    return NULL;
  }
  if (g_tls.set_fd(ssl, fd) != 1) {
    g_tls.ssl_free(ssl);
    anl_net_close(net);
    g_last_error = 4;
    return NULL;
  }
  if (g_tls.do_accept(ssl) != 1) {
    int saved_errno = errno;
    int verify_fail = l->ctxw->verify_peer &&
                      tls_failure_is_verify(ssl, l->ctxw->mtls_require);
    g_tls.ssl_free(ssl);
    anl_net_close(net);
    g_last_error = verify_fail ? 5
                               : (tls_errno_is_timeout(saved_errno) ? 6 : 4);
    return NULL;
  }
  anl_tls_handle *h = (anl_tls_handle *)malloc(sizeof(*h));
  if (!h) {
    g_tls.ssl_free(ssl);
    anl_net_close(net);
    g_last_error = 1;
    return NULL;
  }
  l->ctxw->refs++;
  h->ctxw = l->ctxw;
  h->ssl = ssl;
  h->net = net;
  h->magic = (int)ANL_TLS_MAGIC;
  h->next_live = g_tls_live;
  g_tls_live = h;
  g_last_error = 0;
  return h;
}

int64_t anl_tls_listen_add_sni(void *listener, const char *host, int64_t hlen,
                               const char *cert, int64_t certlen,
                               const char *key, int64_t keylen) {
  g_last_error = 0;
  anl_tls_listener *l = tls_listener_check(listener);
  if (!l) { g_last_error = 1; return 0; }
  if (!tls_load()) { g_last_error = 2; return 0; }
  return tls_ctx_add_sni(l->ctxw, host, hlen, cert, certlen, key, keylen);
}

int64_t anl_tls_listen_set_client_ca(void *listener, const char *ca, int64_t calen,
                                     int64_t require) {
  g_last_error = 0;
  anl_tls_listener *l = tls_listener_check(listener);
  if (!l) { g_last_error = 1; return 0; }
  if (!tls_load()) { g_last_error = 2; return 0; }
  return tls_ctx_set_client_ca(l->ctxw, ca, calen, require);
}

int64_t anl_tls_send(void *handle, const unsigned char *data, int64_t len, int64_t timeout_ms) {
  g_last_error = 0;
  anl_tls_handle *h = tls_handle_check(handle);
  if (!h || !data || len < 0 || len > 1048576L || !g_tls.available) {
    g_last_error = 1;
    return -1;
  }
  if (len == 0) return 0;
  int fd = anl_net_fd(h->net);
  tls_set_socket_timeout(fd, timeout_ms);
  int n = g_tls.write_fn(h->ssl, data, (int)len);
  if (n > 0) return (int64_t)n;
  int verr = g_tls.get_error(h->ssl, n);
  int saved_errno = errno;
  if (verr == 6 /* SSL_ERROR_ZERO_RETURN */) g_last_error = 7;
  else if (tls_errno_is_timeout(saved_errno)) g_last_error = 6;
  else g_last_error = 8;
  return -1;
}

int64_t anl_tls_recv(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms) {
  g_last_error = 0;
  anl_tls_handle *h = tls_handle_check(handle);
  if (!h || !buf || maxlen <= 0 || maxlen > 1048576L || !g_tls.available) {
    g_last_error = 1;
    return -1;
  }
  int fd = anl_net_fd(h->net);
  tls_set_socket_timeout(fd, timeout_ms);
  int n = g_tls.read_fn(h->ssl, buf, (int)maxlen);
  if (n > 0) return (int64_t)n;
  if (n == 0) return 0;
  int verr = g_tls.get_error(h->ssl, n);
  int saved_errno = errno;
  if (verr == 6 /* SSL_ERROR_ZERO_RETURN */) return 0;
  if (tls_errno_is_timeout(saved_errno)) { g_last_error = 6; return -1; }
  g_last_error = 7;
  return -1;
}

void anl_tls_close(void *handle) {
  if (!handle) return;
  anl_tls_handle *h = tls_handle_check(handle);
  if (h) {
    anl_tls_handle **pp = &g_tls_live;
    while (*pp != NULL && *pp != h) pp = &(*pp)->next_live;
    if (*pp == h) *pp = h->next_live;
    h->next_live = NULL;
    h->magic = 0;
    if (h->ssl && g_tls.available) {
      (void)g_tls.shutdown_fn(h->ssl);
      g_tls.ssl_free(h->ssl);
    }
    tls_ctx_release(h->ctxw);
    if (h->net) anl_net_close(h->net);
    free(h);
    return;
  }
  anl_tls_listener *l = tls_listener_check(handle);
  if (l) {
    anl_tls_listener **pp = &g_tls_listeners;
    while (*pp != NULL && *pp != l) pp = &(*pp)->next_live;
    if (*pp == l) *pp = l->next_live;
    l->next_live = NULL;
    l->magic = 0;
    tls_ctx_release(l->ctxw);
    if (l->net) anl_net_close(l->net);
    free(l);
    return;
  }
  anl_tls_mem_handle *m = tls_mem_check(handle);
  if (m) {
    anl_tls_mem_handle **pp = &g_tls_mem_live;
    while (*pp != NULL && *pp != m) pp = &(*pp)->next_live;
    if (*pp == m) *pp = m->next_live;
    m->next_live = NULL;
    m->magic = 0;
    if (m->ssl && g_tls.available) g_tls.ssl_free(m->ssl);
    tls_ctx_release(m->ctxw);
    tls_buf_clear(&m->pending);
    free(m);
  }
}

static void *tls_resolve_ssl_ex(void *handle, int *verify_peer) {
  if (verify_peer) *verify_peer = 0;
  anl_tls_handle *h = tls_handle_check(handle);
  if (h) {
    if (verify_peer && h->ctxw) *verify_peer = h->ctxw->verify_peer;
    return h->ssl;
  }
  anl_tls_mem_handle *m = tls_mem_check(handle);
  if (m) {
    if (verify_peer && m->ctxw) *verify_peer = m->ctxw->verify_peer;
    return m->ssl;
  }
  return NULL;
}

static void *tls_resolve_ssl(void *handle) {
  return tls_resolve_ssl_ex(handle, NULL);
}

static void *tls_peer_cert_get(void *ssl) {
  if (!ssl || !g_tls.available || !x509_load()) return NULL;
  if (g_tls.get1_peer_certificate) return g_tls.get1_peer_certificate(ssl);
  if (g_tls.get_peer_certificate) return g_tls.get_peer_certificate(ssl);
  return NULL;
}

int64_t anl_tls_query_string(void *handle, int64_t kind, int64_t field, char *out, int64_t cap) {
  g_last_error = 0;
  if (!out || cap <= 0) { g_last_error = 1; return -1; }
  if (kind == 0) {
    anl_x509_handle *x = x509_handle_check(handle);
    if (!x || !x->cert || !g_x509.available) { g_last_error = 1; return -1; }
    return x509_query_string(x->cert, field, out, cap);
  }
  if (kind == 1) {
    int verify_peer = 0;
    void *ssl = tls_resolve_ssl_ex(handle, &verify_peer);
    (void)verify_peer;
    if (!ssl || !g_tls.available) { g_last_error = 1; return -1; }
    if (field == 0) {
      return copy_cstr_bounded(out, cap, g_tls.get_version(ssl));
    }
    if (field == 1) {
      const void *cipher = g_tls.get_current_cipher(ssl);
      return copy_cstr_bounded(out, cap, cipher ? g_tls.cipher_get_name(cipher) : NULL);
    }
    if (field == 2) {
      const unsigned char *sel = NULL;
      unsigned int sellen = 0;
      g_tls.get0_alpn_selected(ssl, &sel, &sellen);
      if (!sel || sellen == 0) return 0;
      if ((int64_t)sellen > cap) return -1;
      memcpy(out, sel, (size_t)sellen);
      return (int64_t)sellen;
    }
    if (field == 3) {
      const char *sni = g_tls.get_servername(ssl, (int)ANL_TLS_TLSEXT_NAMETYPE_HOST_NAME);
      if (!sni) return 0;
      return copy_cstr_bounded(out, cap, sni);
    }
    if (field == 4 || field == 5) {
      void *peer = tls_peer_cert_get(ssl);
      if (!peer) return 0;
      int64_t n = x509_query_string(peer, field == 4 ? 0 : 2, out, cap);
      if (g_x509.x509_free) g_x509.x509_free(peer);
      return n;
    }
    g_last_error = 1;
    return -1;
  }
  g_last_error = 1;
  return -1;
}

int64_t anl_tls_query_int(void *handle, int64_t kind, int64_t field, long long *out) {
  g_last_error = 0;
  if (!out) { g_last_error = 1; return 0; }
  if (kind == 0) {
    anl_x509_handle *x = x509_handle_check(handle);
    if (!x || !x->cert || !g_x509.available) { g_last_error = 1; return 0; }
    if (!x509_query_int(x->cert, field, out)) { g_last_error = 1; return 0; }
    return 1;
  }
  if (kind == 1) {
    int verify_peer = 0;
    void *ssl = tls_resolve_ssl_ex(handle, &verify_peer);
    if (!ssl || !g_tls.available) { g_last_error = 1; return 0; }
    if (field == 0) {
      *out = g_tls.session_reused(ssl) ? 1LL : 0LL;
      return 1;
    }
    if (field == 1) {
      void *peer = tls_peer_cert_get(ssl);
      if (!peer) {
        *out = 0LL;
        return 1;
      }
      int64_t vres = g_tls.get_verify_result(ssl);
      if (g_x509.x509_free) g_x509.x509_free(peer);
      *out = (verify_peer && vres == 0) ? 1LL : 0LL;
      return 1;
    }
    g_last_error = 1;
    return 0;
  }
  g_last_error = 1;
  return 0;
}

void anl_tls_free_buf(void *p, int64_t len) { tls_secure_free_buf(p, len); }

static void *tls_mem_attach_bios(void *ssl, void **out_rbio, void **out_wbio) {
  void *rbio = g_tls.bio_new(g_tls.bio_s_mem());
  void *wbio = rbio ? g_tls.bio_new(g_tls.bio_s_mem()) : NULL;
  if (!rbio || !wbio) {
    if (rbio) (void)g_tls.bio_free(rbio);
    if (wbio) (void)g_tls.bio_free(wbio);
    return NULL;
  }
  (void)g_tls.bio_ctrl(rbio, ANL_TLS_BIO_C_SET_BUF_MEM_EOF_RETURN, -1, NULL);
  g_tls.set_bio(ssl, rbio, wbio);
  *out_rbio = rbio;
  *out_wbio = wbio;
  return ssl;
}

void *anl_tls_mem_client_new(const char *host, int64_t hlen,
                             const char *ca_file, int64_t calen, int64_t verify,
                             const char *alpn, int64_t alen) {
  g_last_error = 0;
  if (!host || hlen <= 0 || hlen > 1024 || memchr(host, '\0', (size_t)hlen) != NULL ||
      calen < 0 || calen > 4096 || (calen > 0 && !ca_file) ||
      (!alpn && alen != 0) || alen < 0 || alen > 4096) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_load()) { g_last_error = 2; return NULL; }
  unsigned char *alpn_wire = NULL;
  unsigned int alpn_wire_len = 0;
  if (!tls_build_alpn_wire(alpn, alen, &alpn_wire, &alpn_wire_len)) {
    g_last_error = 1;
    return NULL;
  }
  char *hc = tls_dup(host, hlen, 1024);
  char *cc = calen > 0 ? tls_dup(ca_file, calen, 4096) : NULL;
  if (!hc || (calen > 0 && !cc)) {
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  anl_tls_ctx *cw = (anl_tls_ctx *)calloc(1, sizeof(*cw));
  if (!cw) {
    free(hc); free(cc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  cw->ctx = g_tls.ctx_new(g_tls.client_method());
  if (!cw->ctx) {
    free(cw); free(hc); free(cc); free(alpn_wire);
    g_last_error = 2;
    return NULL;
  }
  cw->alpn = alpn_wire;
  cw->alpn_len = alpn_wire_len;
  cw->refs = 1;
  cw->verify_peer = verify ? 1 : 0;
  alpn_wire = NULL;
  tls_ctx_set_cache_mode(cw->ctx, ANL_TLS_SESS_CACHE_CLIENT);
  g_tls.set_verify(cw->ctx, verify ? 1 : 0, NULL);
  int64_t err = 4;
  if (verify) {
    int ca_ok;
    if (calen > 0) ca_ok = cc ? (g_tls.load_ca(cw->ctx, cc, NULL) == 1) : 0;
    else ca_ok = g_tls.default_paths(cw->ctx) == 1;
    if (!ca_ok) { err = 5; goto fail; }
  }
  if (cw->alpn_len > 0) {
    if (g_tls.set_alpn_protos(cw->ctx, cw->alpn, cw->alpn_len) != 0) {
      err = 4;
      goto fail;
    }
  }
  void *ssl = g_tls.ssl_new(cw->ctx);
  if (!ssl) { err = 4; goto fail; }
  g_tls.set_connect_state(ssl);
  void *rbio = NULL, *wbio = NULL;
  if (!tls_mem_attach_bios(ssl, &rbio, &wbio)) {
    g_tls.ssl_free(ssl);
    err = 1;
    goto fail;
  }
  (void)g_tls.ctrl(ssl, ANL_TLS_CTRL_SET_TLSEXT_HOSTNAME,
                   ANL_TLS_TLSEXT_NAMETYPE_HOST_NAME, hc);
  if (verify) {
    if (g_tls.set1_host(ssl, hc) != 1) {
      g_tls.ssl_free(ssl);
      err = 5;
      goto fail;
    }
  }
  anl_tls_mem_handle *h = (anl_tls_mem_handle *)calloc(1, sizeof(*h));
  if (!h) {
    g_tls.ssl_free(ssl);
    err = 1;
    goto fail;
  }
  h->ssl = ssl;
  h->rbio = rbio;
  h->wbio = wbio;
  h->ctxw = cw;
  h->magic = (int)ANL_TLS_MEM_MAGIC;
  h->is_server = 0;
  h->verify = verify ? 1 : 0;
  h->next_live = g_tls_mem_live;
  g_tls_mem_live = h;
  free(hc);
  free(cc);
  g_last_error = 0;
  return h;
fail:
  free(alpn_wire);
  tls_ctx_destroy(cw);
  free(hc);
  free(cc);
  g_last_error = err;
  return NULL;
}

void *anl_tls_mem_server_ctx_new(const char *cert, int64_t certlen,
                                 const char *key, int64_t keylen,
                                 const char *alpn, int64_t alen) {
  g_last_error = 0;
  if (!cert || certlen <= 0 || certlen > 4096 ||
      memchr(cert, '\0', (size_t)certlen) != NULL ||
      !key || keylen <= 0 || keylen > 4096 ||
      memchr(key, '\0', (size_t)keylen) != NULL ||
      (!alpn && alen != 0) || alen < 0 || alen > 4096) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_load()) { g_last_error = 2; return NULL; }
  unsigned char *alpn_wire = NULL;
  unsigned int alpn_wire_len = 0;
  if (!tls_build_alpn_wire(alpn, alen, &alpn_wire, &alpn_wire_len)) {
    g_last_error = 1;
    return NULL;
  }
  char *cc = tls_dup(cert, certlen, 4096);
  char *kc = tls_dup(key, keylen, 4096);
  if (!cc || !kc) {
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  anl_tls_ctx *cw = (anl_tls_ctx *)calloc(1, sizeof(*cw));
  if (!cw) {
    free(cc); free(kc); free(alpn_wire);
    g_last_error = 1;
    return NULL;
  }
  cw->ctx = g_tls.ctx_new(g_tls.server_method());
  if (!cw->ctx) {
    free(cw); free(cc); free(kc); free(alpn_wire);
    g_last_error = 2;
    return NULL;
  }
  cw->alpn = alpn_wire;
  cw->alpn_len = alpn_wire_len;
  cw->refs = 1;
  alpn_wire = NULL;
  tls_ctx_set_cache_mode(cw->ctx, ANL_TLS_SESS_CACHE_SERVER);
  if (g_tls.set_session_id_context)
    (void)g_tls.set_session_id_context(cw->ctx,
                                       (const unsigned char *)"anlangsrv", 9);
  if (g_tls.set_num_tickets) (void)g_tls.set_num_tickets(cw->ctx, 2);
  if (cw->alpn_len > 0) {
    g_tls.set_alpn_select_cb(cw->ctx, tls_alpn_select_cb, cw);
  }
  if (g_tls.use_cert_file(cw->ctx, cc, 1) != 1 ||
      g_tls.use_key_file(cw->ctx, kc, 1) != 1 ||
      g_tls.check_key(cw->ctx) != 1) {
    tls_ctx_destroy(cw);
    free(cc); free(kc);
    g_last_error = 1;
    return NULL;
  }
  free(cc);
  free(kc);
  anl_tls_mem_ctx_handle *ch = (anl_tls_mem_ctx_handle *)malloc(sizeof(*ch));
  if (!ch) {
    tls_ctx_destroy(cw);
    g_last_error = 1;
    return NULL;
  }
  ch->ctxw = cw;
  ch->magic = (int)ANL_TLS_MEM_CTX_MAGIC;
  ch->next_live = g_tls_mem_ctx_live;
  g_tls_mem_ctx_live = ch;
  g_last_error = 0;
  return ch;
}

int64_t anl_tls_mem_server_ctx_add_sni(void *ctx_handle, const char *host, int64_t hlen,
                                       const char *cert, int64_t certlen,
                                       const char *key, int64_t keylen) {
  g_last_error = 0;
  anl_tls_mem_ctx_handle *ch = tls_mem_ctx_check(ctx_handle);
  if (!ch) { g_last_error = 1; return 0; }
  if (!tls_load()) { g_last_error = 2; return 0; }
  return tls_ctx_add_sni(ch->ctxw, host, hlen, cert, certlen, key, keylen);
}

int64_t anl_tls_mem_server_ctx_set_client_ca(void *ctx_handle, const char *ca,
                                             int64_t calen, int64_t require) {
  g_last_error = 0;
  anl_tls_mem_ctx_handle *ch = tls_mem_ctx_check(ctx_handle);
  if (!ch) { g_last_error = 1; return 0; }
  if (!tls_load()) { g_last_error = 2; return 0; }
  return tls_ctx_set_client_ca(ch->ctxw, ca, calen, require);
}

void anl_tls_mem_server_ctx_free(void *ctx_handle) {
  anl_tls_mem_ctx_handle *ch = tls_mem_ctx_check(ctx_handle);
  if (!ch) return;
  anl_tls_mem_ctx_handle **pp = &g_tls_mem_ctx_live;
  while (*pp != NULL && *pp != ch) pp = &(*pp)->next_live;
  if (*pp == ch) *pp = ch->next_live;
  ch->next_live = NULL;
  ch->magic = 0;
  tls_ctx_release(ch->ctxw);
  free(ch);
}

void *anl_tls_mem_server_new(void *ctx_handle) {
  g_last_error = 0;
  anl_tls_mem_ctx_handle *ch = tls_mem_ctx_check(ctx_handle);
  if (!ch) { g_last_error = 1; return NULL; }
  if (!tls_load()) { g_last_error = 2; return NULL; }
  void *ssl = g_tls.ssl_new(ch->ctxw->ctx);
  if (!ssl) { g_last_error = 4; return NULL; }
  if (ch->ctxw->sni_count > 0 && !tls_attach_cert_cb(ssl, ch->ctxw)) {
    g_tls.ssl_free(ssl);
    g_last_error = 4;
    return NULL;
  }
  g_tls.set_accept_state(ssl);
  void *rbio = NULL, *wbio = NULL;
  if (!tls_mem_attach_bios(ssl, &rbio, &wbio)) {
    g_tls.ssl_free(ssl);
    g_last_error = 1;
    return NULL;
  }
  anl_tls_mem_handle *h = (anl_tls_mem_handle *)calloc(1, sizeof(*h));
  if (!h) {
    g_tls.ssl_free(ssl);
    g_last_error = 1;
    return NULL;
  }
  ch->ctxw->refs++;
  h->ssl = ssl;
  h->rbio = rbio;
  h->wbio = wbio;
  h->ctxw = ch->ctxw;
  h->magic = (int)ANL_TLS_MEM_MAGIC;
  h->is_server = 1;
  h->verify = ch->ctxw->verify_peer;
  h->next_live = g_tls_mem_live;
  g_tls_mem_live = h;
  g_last_error = 0;
  return h;
}

unsigned char *anl_tls_mem_step(void *handle, const unsigned char *in, int64_t inlen,
                                int64_t *outlen) {
  if (outlen) *outlen = 0;
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available || inlen < 0 || inlen > ANL_TLS_MEM_MAX_STEP ||
      (inlen > 0 && !in)) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_mem_check_state(h)) return tls_empty_buf(outlen);
  if (h->state == 1) return tls_empty_buf(outlen);
  tls_buf out;
  memset(&out, 0, sizeof(out));
  if (h->pending.len > 0) {
    if (!tls_buf_append(&out, h->pending.p, h->pending.len)) {
      tls_buf_clear(&out);
      g_last_error = 1;
      return NULL;
    }
    tls_buf_clear(&h->pending);
  }
  if (!tls_feed_rbio(h, in, inlen)) {
    unsigned char *res = tls_buf_finish(&out, outlen);
    if (!res) g_last_error = 1;
    return res;
  }
  h->started = 1;
  int ret = g_tls.do_handshake(h->ssl);
  if (ret == 1) {
    if (!h->is_server && h->ctxw->alpn_len > 0) {
      const unsigned char *sel = NULL;
      unsigned int sellen = 0;
      g_tls.get0_alpn_selected(h->ssl, &sel, &sellen);
      if (!sel || sellen == 0) {
        h->state = 2;
        h->fail_code = 4;
        g_last_error = 4;
      }
    }
    if (h->state != 2) {
      h->state = 1;
      g_last_error = 0;
    }
  } else {
    int verr = g_tls.get_error(h->ssl, ret);
    if (verr == 2 || verr == 3) {
      g_last_error = 0;
    } else {
      int verify_fail = h->verify && h->ctxw &&
                        tls_failure_is_verify(h->ssl, h->ctxw->mtls_require);
      int code = verify_fail ? 5 : 4;
      h->state = 2;
      h->fail_code = code;
      g_last_error = code;
    }
  }
  if (!tls_drain_wbio(h, &out)) {
    if (g_last_error == 0) g_last_error = 8;
  }
  unsigned char *res = tls_buf_finish(&out, outlen);
  if (!res) {
    g_last_error = 1;
    return NULL;
  }
  return res;
}

unsigned char *anl_tls_mem_read_step(void *handle, const unsigned char *in,
                                     int64_t inlen, int64_t *outlen) {
  if (outlen) *outlen = 0;
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available || inlen < 0 || inlen > ANL_TLS_MEM_MAX_STEP ||
      (inlen > 0 && !in)) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_mem_check_state(h)) return tls_empty_buf(outlen);
  if (h->state != 1) {
    g_last_error = 4;
    return tls_empty_buf(outlen);
  }
  if (!tls_feed_rbio(h, in, inlen)) return tls_empty_buf(outlen);
  tls_buf plain;
  memset(&plain, 0, sizeof(plain));
  unsigned char tmp[16384];
  for (int guard = 0; guard < 1024; ++guard) {
    int n = g_tls.read_fn(h->ssl, tmp, (int)sizeof(tmp));
    if (n > 0) {
      if (!tls_buf_append(&plain, tmp, (int64_t)n)) {
        tls_secure_zero(tmp, sizeof(tmp));
        tls_buf_clear(&plain);
        g_last_error = 1;
        return NULL;
      }
      continue;
    }
    int verr = g_tls.get_error(h->ssl, n);
    if (verr == 2 || verr == 3) break;
    if (verr == 6) {
      g_last_error = 7;
      break;
    }
    h->state = 2;
    h->fail_code = 8;
    g_last_error = 8;
    break;
  }
  tls_secure_zero(tmp, sizeof(tmp));
  if (!tls_drain_wbio(h, &h->pending)) {
    if (g_last_error == 0) g_last_error = 8;
  }
  unsigned char *res = tls_buf_finish(&plain, outlen);
  if (!res) {
    g_last_error = 1;
    return NULL;
  }
  return res;
}

unsigned char *anl_tls_mem_write_step(void *handle, const unsigned char *in,
                                      int64_t inlen, int64_t *outlen) {
  if (outlen) *outlen = 0;
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available || inlen < 0 || inlen > ANL_TLS_MEM_MAX_STEP ||
      (inlen > 0 && !in)) {
    g_last_error = 1;
    return NULL;
  }
  if (!tls_mem_check_state(h)) return tls_empty_buf(outlen);
  if (h->state != 1) {
    g_last_error = 4;
    return tls_empty_buf(outlen);
  }
  tls_buf out;
  memset(&out, 0, sizeof(out));
  if (h->pending.len > 0) {
    if (!tls_buf_append(&out, h->pending.p, h->pending.len)) {
      tls_buf_clear(&out);
      g_last_error = 1;
      return NULL;
    }
    tls_buf_clear(&h->pending);
  }
  int64_t off = 0;
  while (off < inlen) {
    int64_t remain = inlen - off;
    int chunk = remain > 1048576L ? 1048576 : (int)remain;
    int n = g_tls.write_fn(h->ssl, in + off, chunk);
    if (n <= 0) {
      h->state = 2;
      h->fail_code = 8;
      g_last_error = 8;
      break;
    }
    off += n;
  }
  if (!tls_drain_wbio(h, &out)) {
    if (g_last_error == 0) g_last_error = 8;
  }
  unsigned char *res = tls_buf_finish(&out, outlen);
  if (!res) {
    g_last_error = 1;
    return NULL;
  }
  return res;
}

unsigned char *anl_tls_mem_take_out(void *handle, int64_t *outlen) {
  if (outlen) *outlen = 0;
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available) {
    g_last_error = 1;
    return NULL;
  }
  tls_buf out;
  memset(&out, 0, sizeof(out));
  if (h->pending.len > 0) {
    if (!tls_buf_append(&out, h->pending.p, h->pending.len)) {
      tls_buf_clear(&out);
      g_last_error = 1;
      return NULL;
    }
    tls_buf_clear(&h->pending);
  }
  if (!tls_drain_wbio(h, &out)) {
    if (g_last_error == 0) g_last_error = 8;
  }
  unsigned char *res = tls_buf_finish(&out, outlen);
  if (!res) {
    g_last_error = 1;
    return NULL;
  }
  return res;
}

int64_t anl_tls_mem_handshake_done(void *handle) {
  g_last_error = 0;
  if (!handle || !g_tls.available) { g_last_error = 1; return 0; }
  if (tls_handle_check(handle)) return 1;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h) { g_last_error = 1; return 0; }
  return h->state == 1 ? 1 : 0;
}

int64_t anl_tls_mem_set_deadline(void *handle, int64_t timeout_ms) {
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available) { g_last_error = 1; return 0; }
  if (timeout_ms < 0) {
    h->has_deadline = 0;
    h->deadline_ms = 0;
    return 1;
  }
  if (timeout_ms > 31536000000L) timeout_ms = 31536000000L;
  long long now = tls_now_ms();
  if (now > LLONG_MAX - (long long)timeout_ms) {
    h->deadline_ms = LLONG_MAX;
  } else {
    h->deadline_ms = now + (long long)timeout_ms;
  }
  h->has_deadline = 1;
  return 1;
}

int64_t anl_tls_mem_deadline_remaining(void *handle) {
  g_last_error = 0;
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available) { g_last_error = 1; return -1; }
  if (!h->has_deadline) return -1;
  long long diff = h->deadline_ms - tls_now_ms();
  if (diff <= 0) return 0;
  if (diff > (long long)LLONG_MAX) return (int64_t)LLONG_MAX;
  return (int64_t)diff;
}

unsigned char *anl_tls_session_ticket(void *handle, int64_t *outlen) {
  if (outlen) *outlen = 0;
  g_last_error = 0;
  void *ssl = tls_resolve_ssl(handle);
  if (!ssl || !g_tls.available) {
    g_last_error = 1;
    return NULL;
  }
  return tls_session_serialize(ssl, outlen);
}

int64_t anl_tls_session_set(void *handle, const unsigned char *data, int64_t len) {
  g_last_error = 0;
  if (!data || len <= 0 || len > ANL_TLS_TICKET_MAX) {
    g_last_error = 1;
    return 0;
  }
  anl_tls_mem_handle *h = tls_mem_check(handle);
  if (!h || !g_tls.available) { g_last_error = 1; return 0; }
  if (h->state != 0 || h->started) {
    g_last_error = 1;
    return 0;
  }
  if (!tls_session_deserialize_set(h->ssl, data, len)) {
    g_last_error = 1;
    return 0;
  }
  return 1;
}

void *anl_tls_x509_parse(const unsigned char *data, int64_t len, int64_t format) {
  g_last_error = 0;
  if (!data || len <= 0 || len > 2097152L || (format != 0 && format != 1)) {
    g_last_error = 1;
    return NULL;
  }
  if (!x509_load()) { g_last_error = 2; return NULL; }
  void *cert = NULL;
  if (format == 1) {
    const unsigned char *p = data;
    const unsigned char *end = data + len;
    cert = g_x509.d2i_x509(NULL, &p, len);
    if (!cert || p != end) {
      if (cert) g_x509.x509_free(cert);
      g_x509.err_clear_error();
      g_last_error = 1;
      return NULL;
    }
  } else {
    void *bio = g_x509.bio_new_mem_buf(data, (int)len);
    if (!bio) { g_last_error = 1; return NULL; }
    cert = g_x509.pem_read_bio_x509(bio, NULL, NULL, NULL);
    g_x509.bio_free(bio);
    if (!cert) {
      g_x509.err_clear_error();
      g_last_error = 1;
      return NULL;
    }
  }
  anl_x509_handle *h = (anl_x509_handle *)malloc(sizeof(*h));
  if (!h) {
    g_x509.x509_free(cert);
    g_last_error = 1;
    return NULL;
  }
  h->cert = cert;
  h->magic = (int)ANL_X509_MAGIC;
  h->next_live = g_x509_live;
  g_x509_live = h;
  g_last_error = 0;
  return h;
}

void anl_tls_x509_free(void *handle) {
  anl_x509_handle *h = x509_handle_check(handle);
  if (!h) return;
  anl_x509_handle **pp = &g_x509_live;
  while (*pp != NULL && *pp != h) pp = &(*pp)->next_live;
  if (*pp == h) *pp = h->next_live;
  h->next_live = NULL;
  h->magic = 0;
  if (h->cert && g_x509.available) g_x509.x509_free(h->cert);
  free(h);
}

int64_t anl_tls_x509_verify(const unsigned char *leaf, int64_t leaflen, int64_t leaffmt,
                        const unsigned char *ca, int64_t calen, int64_t cafmt,
                        const char *host, int64_t hostlen, int64_t unix_time) {
  g_last_error = 0;
  if (!leaf || leaflen <= 0 || leaflen > 2097152L || (leaffmt != 0 && leaffmt != 1) ||
      !ca || calen <= 0 || calen > 4194304L || (cafmt != 0 && cafmt != 1) ||
      hostlen < 0 || hostlen > 1024 || (hostlen > 0 && !host)) {
    return 1;
  }
  if (!x509_load()) return 8;
  char *hostz = NULL;
  if (hostlen > 0) {
    if (memchr(host, '\0', (size_t)hostlen) != NULL) return 1;
    hostz = tls_dup(host, hostlen, 1024);
    if (!hostz) return 1;
  }
  void *leaf_cert = NULL;
  void *untrusted = NULL;
  void *store = NULL;
  void *ctx = NULL;
  int64_t result = 1;
  if (leaffmt == 1) {
    const unsigned char *p = leaf;
    const unsigned char *end = leaf + leaflen;
    leaf_cert = g_x509.d2i_x509(NULL, &p, leaflen);
    if (!leaf_cert || p != end) {
      g_x509.err_clear_error();
      if (leaf_cert) { g_x509.x509_free(leaf_cert); leaf_cert = NULL; }
      goto done;
    }
  } else {
    void *bio = g_x509.bio_new_mem_buf(leaf, (int)leaflen);
    if (!bio) goto done;
    leaf_cert = g_x509.pem_read_bio_x509(bio, NULL, NULL, NULL);
    if (!leaf_cert) {
      g_x509.err_clear_error();
      g_x509.bio_free(bio);
      goto done;
    }
    for (;;) {
      void *extra = g_x509.pem_read_bio_x509(bio, NULL, NULL, NULL);
      if (!extra) break;
      if (!untrusted) untrusted = g_x509.sk_new_null();
      if (!untrusted || g_x509.sk_push(untrusted, extra) < 1) {
        g_x509.x509_free(extra);
        g_x509.err_clear_error();
        g_x509.bio_free(bio);
        goto done;
      }
    }
    g_x509.err_clear_error();
    g_x509.bio_free(bio);
  }
  store = g_x509.store_new();
  if (!store) { result = 8; goto done; }
  if (cafmt == 1) {
    const unsigned char *p = ca;
    const unsigned char *end = ca + calen;
    void *c = g_x509.d2i_x509(NULL, &p, calen);
    if (!c || p != end) {
      g_x509.err_clear_error();
      if (c) g_x509.x509_free(c);
      goto done;
    }
    if (g_x509.store_add_cert(store, c) != 1) {
      g_x509.err_clear_error();
      g_x509.x509_free(c);
      goto done;
    }
    g_x509.x509_free(c);
  } else {
    void *bio = g_x509.bio_new_mem_buf(ca, (int)calen);
    if (!bio) goto done;
    int added = 0;
    for (;;) {
      void *c = g_x509.pem_read_bio_x509(bio, NULL, NULL, NULL);
      if (!c) break;
      if (g_x509.store_add_cert(store, c) != 1) {
        g_x509.x509_free(c);
        g_x509.err_clear_error();
        g_x509.bio_free(bio);
        goto done;
      }
      g_x509.x509_free(c);
      added++;
    }
    g_x509.err_clear_error();
    g_x509.bio_free(bio);
    if (added == 0) goto done;
  }
  ctx = g_x509.store_ctx_new();
  if (!ctx) { result = 8; goto done; }
  if (g_x509.store_ctx_init(ctx, store, leaf_cert, untrusted) != 1) {
    g_x509.err_clear_error();
    goto done;
  }
  if (unix_time >= 0) {
    void *param = g_x509.store_ctx_get0_param(ctx);
    if (param) g_x509.verify_param_set_time(param, (int64_t)unix_time);
  }
  int vok = g_x509.verify_cert(ctx);
  if (vok != 1) {
    if (vok < 0) {
      result = 1;
    } else {
      int verr = g_x509.store_ctx_get_error(ctx);
      const char *msg = g_x509.verify_cert_error_string
                            ? g_x509.verify_cert_error_string((int64_t)verr)
                            : NULL;
      if (verr == 9 || (msg && strstr(msg, "not yet valid"))) result = 3;
      else if (verr == 10 || (msg && strstr(msg, "expired"))) result = 2;
      else if (verr == 7 || (msg && (strstr(msg, "signature failure") ||
                                     strstr(msg, "bad signature")))) result = 7;
      else if (verr == 24 || verr == 25 || verr == 55 || verr == 79 ||
               (msg && (strstr(msg, "invalid CA") || strstr(msg, "path length")))) result = 6;
      else if (verr == 15 || verr == 16) result = 1;
      else result = 5;
    }
  } else {
    result = 0;
    if (hostlen > 0) {
      if (g_x509.x509_check_host(leaf_cert, hostz, (size_t)hostlen, 0, NULL) != 1 &&
          g_x509.x509_check_ip_asc(leaf_cert, hostz, 0) != 1) {
        result = 4;
      }
    }
  }
done:
  if (ctx) g_x509.store_ctx_free(ctx);
  if (untrusted) {
    int n = g_x509.sk_num(untrusted);
    for (int i = 0; i < n; ++i) {
      void *c = g_x509.sk_value(untrusted, i);
      if (c) g_x509.x509_free(c);
    }
    g_x509.sk_free(untrusted);
  }
  if (store) g_x509.store_free(store);
  if (leaf_cert) g_x509.x509_free(leaf_cert);
  free(hostz);
  return result;
}

#endif /* _WIN32 */
