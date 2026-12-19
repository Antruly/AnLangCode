#ifndef ANLANG_TLS_RUNTIME_H
#define ANLANG_TLS_RUNTIME_H
void *uv_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify);
long uv_tls_send(void *handle, const unsigned char *data, long len);
long uv_tls_recv(void *handle, unsigned char *buf, long maxlen);
void *uv_tls_listen(const char *host, long hlen, long port, long backlog,
                    const char *cert, long certlen, const char *key, long keylen);
void *uv_tls_accept(void *listener, long timeout_ms);
void uv_tls_close(void *handle);
#endif
