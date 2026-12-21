#ifndef ANLANG_TLS_RUNTIME_H
#define ANLANG_TLS_RUNTIME_H
void *anl_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify);
void *anl_tls_connect_alpn(const char *host, long hlen, long port, long timeout_ms,
                          const char *ca_file, long calen, long verify,
                          const char *alpn, long alen);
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
#endif
