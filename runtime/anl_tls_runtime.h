#ifndef ANLANG_TLS_RUNTIME_H
#define ANLANG_TLS_RUNTIME_H
void *anl_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify);
void *anl_tls_connect_alpn(const char *host, long hlen, long port, long timeout_ms,
                          const char *ca_file, long calen, long verify,
                          const char *alpn, long alen);
void *anl_tls_connect_session(const char *host, long hlen, long port, long timeout_ms,
                              const char *ca_file, long calen, long verify,
                              const char *alpn, long alen,
                              const unsigned char *ticket, long ticketlen);
long anl_tls_send(void *handle, const unsigned char *data, long len, long timeout_ms);
long anl_tls_recv(void *handle, unsigned char *buf, long maxlen, long timeout_ms);
void *anl_tls_listen(const char *host, long hlen, long port, long backlog,
                    const char *cert, long certlen, const char *key, long keylen);
void *anl_tls_listen_alpn(const char *host, long hlen, long port, long backlog,
                         const char *cert, long certlen, const char *key, long keylen,
                         const char *alpn, long alen);
void *anl_tls_accept(void *listener, long timeout_ms);
void anl_tls_close(void *handle);
long anl_tls_query_string(void *handle, long kind, long field, char *out, long cap);
long anl_tls_query_int(void *handle, long kind, long field, long long *out);
long anl_tls_last_error(void);
void *anl_tls_x509_parse(const unsigned char *data, long len, long format);
void anl_tls_x509_free(void *handle);
long anl_tls_x509_verify(const unsigned char *leaf, long leaflen, long leaffmt,
                        const unsigned char *ca, long calen, long cafmt,
                        const char *host, long hostlen, long unix_time);

/* Stepwise TLS over caller-owned transport using OpenSSL memory BIOs.
   Runtime-returned buffers are allocated with malloc and must be released
   with anl_tls_free_buf, which zeroes the buffer before free. */
void *anl_tls_mem_client_new(const char *host, long hlen,
                             const char *ca_file, long calen, long verify,
                             const char *alpn, long alen);
void *anl_tls_mem_server_ctx_new(const char *cert, long certlen,
                                 const char *key, long keylen,
                                 const char *alpn, long alen);
void anl_tls_mem_server_ctx_free(void *ctx_handle);
void *anl_tls_mem_server_new(void *ctx_handle);
unsigned char *anl_tls_mem_step(void *handle, const unsigned char *in, long inlen,
                                long *outlen);
unsigned char *anl_tls_mem_read_step(void *handle, const unsigned char *in,
                                     long inlen, long *outlen);
unsigned char *anl_tls_mem_write_step(void *handle, const unsigned char *in,
                                      long inlen, long *outlen);
unsigned char *anl_tls_mem_take_out(void *handle, long *outlen);
long anl_tls_mem_handshake_done(void *handle);
long anl_tls_mem_set_deadline(void *handle, long timeout_ms);
long anl_tls_mem_deadline_remaining(void *handle);
unsigned char *anl_tls_session_ticket(void *handle, long *outlen);
long anl_tls_session_set(void *handle, const unsigned char *data, long len);
void anl_tls_free_buf(void *p, long len);
#endif
