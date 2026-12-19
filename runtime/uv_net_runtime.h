#ifndef ANLANG_NET_RUNTIME_H
#define ANLANG_NET_RUNTIME_H
void *uv_net_tcp_connect(const char *host, long hlen, long port, long timeout_ms);
void *uv_net_tcp_listen(const char *host, long hlen, long port, long backlog);
void *uv_net_udp_connect(const char *host, long hlen, long port);
void *uv_net_udp_bind(const char *host, long hlen, long port);
long uv_net_udp_recvfrom(void *handle, unsigned char *buf, long maxlen, long timeout_ms);
long uv_net_udp_send_last(void *handle, const unsigned char *data, long len);
long uv_net_local_port(void *handle);
void *uv_net_tcp_accept(void *listener, long timeout_ms);
long uv_net_send(void *handle, const unsigned char *data, long len, long timeout_ms);
long uv_net_recv(void *handle, unsigned char *buf, long maxlen, long timeout_ms);
long uv_net_resolve(const char *host, long hlen, char *out, long cap);
int uv_net_fd(void *handle);
long uv_net_wait(void *handle, long timeout_ms, long write_ready);
void uv_net_close(void *handle);
#endif
