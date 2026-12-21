#ifndef ANLANG_TLS_RUNTIME_H
#define ANLANG_TLS_RUNTIME_H
#include <stdint.h>
void *anl_tls_connect(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                     const char *ca_file, int64_t calen, int64_t verify);
void *anl_tls_connect_alpn(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                          const char *ca_file, int64_t calen, int64_t verify,
                          const char *alpn, int64_t alen);
void *anl_tls_connect_session(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms,
                              const char *ca_file, int64_t calen, int64_t verify,
                              const char *alpn, int64_t alen,
                              const unsigned char *ticket, int64_t ticketlen);
int64_t anl_tls_send(void *handle, const unsigned char *data, int64_t len, int64_t timeout_ms);
int64_t anl_tls_recv(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms);
void *anl_tls_listen(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                    const char *cert, int64_t certlen, const char *key, int64_t keylen);
void *anl_tls_listen_alpn(const char *host, int64_t hlen, int64_t port, int64_t backlog,
                         const char *cert, int64_t certlen, const char *key, int64_t keylen,
                         const char *alpn, int64_t alen);
void *anl_tls_accept(void *listener, int64_t timeout_ms);
int64_t anl_tls_listen_add_sni(void *listener, const char *host, int64_t hlen,
                               const char *cert, int64_t certlen,
                               const char *key, int64_t keylen);
int64_t anl_tls_listen_set_client_ca(void *listener, const char *ca, int64_t calen,
                                     int64_t require);
void anl_tls_close(void *handle);
int64_t anl_tls_query_string(void *handle, int64_t kind, int64_t field, char *out, int64_t cap);
int64_t anl_tls_query_int(void *handle, int64_t kind, int64_t field, long long *out);
int64_t anl_tls_last_error(void);
void *anl_tls_x509_parse(const unsigned char *data, int64_t len, int64_t format);
void anl_tls_x509_free(void *handle);
int64_t anl_tls_x509_verify(const unsigned char *leaf, int64_t leaflen, int64_t leaffmt,
                        const unsigned char *ca, int64_t calen, int64_t cafmt,
                        const char *host, int64_t hostlen, int64_t unix_time);

/* Stepwise TLS over caller-owned transport using OpenSSL memory BIOs.
   Runtime-returned buffers are allocated with malloc and must be released
   with anl_tls_free_buf, which zeroes the buffer before free. */
void *anl_tls_mem_client_new(const char *host, int64_t hlen,
                             const char *ca_file, int64_t calen, int64_t verify,
                             const char *alpn, int64_t alen);
void *anl_tls_mem_server_ctx_new(const char *cert, int64_t certlen,
                                 const char *key, int64_t keylen,
                                 const char *alpn, int64_t alen);
void anl_tls_mem_server_ctx_free(void *ctx_handle);
int64_t anl_tls_mem_server_ctx_add_sni(void *ctx_handle, const char *host, int64_t hlen,
                                       const char *cert, int64_t certlen,
                                       const char *key, int64_t keylen);
int64_t anl_tls_mem_server_ctx_set_client_ca(void *ctx_handle, const char *ca,
                                             int64_t calen, int64_t require);
void *anl_tls_mem_server_new(void *ctx_handle);
unsigned char *anl_tls_mem_step(void *handle, const unsigned char *in, int64_t inlen,
                                int64_t *outlen);
unsigned char *anl_tls_mem_read_step(void *handle, const unsigned char *in,
                                     int64_t inlen, int64_t *outlen);
unsigned char *anl_tls_mem_write_step(void *handle, const unsigned char *in,
                                      int64_t inlen, int64_t *outlen);
unsigned char *anl_tls_mem_take_out(void *handle, int64_t *outlen);
int64_t anl_tls_mem_handshake_done(void *handle);
int64_t anl_tls_mem_set_deadline(void *handle, int64_t timeout_ms);
int64_t anl_tls_mem_deadline_remaining(void *handle);
unsigned char *anl_tls_session_ticket(void *handle, int64_t *outlen);
int64_t anl_tls_session_set(void *handle, const unsigned char *data, int64_t len);
void anl_tls_free_buf(void *p, int64_t len);
#endif
