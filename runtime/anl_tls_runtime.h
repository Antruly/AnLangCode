#ifndef ANLANG_TLS_RUNTIME_H
#define ANLANG_TLS_RUNTIME_H
void *anl_tls_connect(const char *host, long hlen, long port, long timeout_ms,
                     const char *ca_file, long calen, long verify);
long anl_tls_send(void *handle, const unsigned char *data, long len);
long anl_tls_recv(void *handle, unsigned char *buf, long maxlen);
void *anl_tls_listen(const char *host, long hlen, long port, long backlog,
                    const char *cert, long certlen, const char *key, long keylen);
void *anl_tls_accept(void *listener, long timeout_ms);
void anl_tls_close(void *handle);
#endif
