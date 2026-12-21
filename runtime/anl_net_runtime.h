#ifndef ANLANG_NET_RUNTIME_H
#define ANLANG_NET_RUNTIME_H
#include <stdint.h>
void *anl_net_tcp_connect(const char *host, int64_t hlen, int64_t port, int64_t timeout_ms);
void *anl_net_tcp_listen(const char *host, int64_t hlen, int64_t port, int64_t backlog);
void *anl_net_wrap_fd(int64_t fd);
void *anl_net_udp_connect(const char *host, int64_t hlen, int64_t port);
void *anl_net_udp_bind(const char *host, int64_t hlen, int64_t port);
int64_t anl_net_udp_recvfrom(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms);
int64_t anl_net_udp_send_last(void *handle, const unsigned char *data, int64_t len);
int64_t anl_net_local_port(void *handle);
void *anl_net_tcp_accept(void *listener, int64_t timeout_ms);
int64_t anl_net_send(void *handle, const unsigned char *data, int64_t len, int64_t timeout_ms);
int64_t anl_net_recv(void *handle, unsigned char *buf, int64_t maxlen, int64_t timeout_ms);
int64_t anl_net_resolve(const char *host, int64_t hlen, char *out, int64_t cap);
int anl_net_fd(void *handle);
int64_t anl_net_handle_fd(void *handle);
int64_t anl_net_wait(void *handle, int64_t timeout_ms, int64_t write_ready);
void *anl_net_unix_listen(const char *path, int64_t hlen, int64_t backlog);
void *anl_net_unix_connect(const char *path, int64_t hlen, int64_t timeout_ms);
void *anl_net_unix_accept(void *listener, int64_t timeout_ms);
void *anl_net_unix_dgram_bind(const char *path, int64_t hlen);
void *anl_net_unix_dgram_connect(const char *path, int64_t hlen);
int64_t anl_net_unix_dgram_send_to(void *handle, const char *path, int64_t plen,
                                   const unsigned char *data, int64_t len,
                                   int64_t timeout_ms);
void anl_net_close(void *handle);
#endif
