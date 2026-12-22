#ifndef ANLANG_OS_RUNTIME_H
#define ANLANG_OS_RUNTIME_H
#include <stdint.h>

int64_t anl_os_epoll_create(void);
int anl_os_epoll_add(int64_t epfd, int64_t fd, uint32_t events, uint64_t token);
int anl_os_epoll_mod(int64_t epfd, int64_t fd, uint32_t events, uint64_t token);
int anl_os_epoll_del(int64_t epfd, int64_t fd);
int64_t anl_os_epoll_wait(int64_t epfd, int64_t timeout_ms);
uint64_t anl_os_epoll_event_token(uint64_t index);
uint32_t anl_os_epoll_event_events(uint64_t index);
int64_t anl_os_eventfd_create(void);
int anl_os_eventfd_signal(int64_t fd, uint64_t value);
uint64_t anl_os_eventfd_drain(int64_t fd);
int anl_os_fd_close(int64_t fd);
int anl_os_fd_set_nonblock(int64_t fd);
int64_t anl_os_errno(void);
int64_t anl_os_set_errno(int64_t value);

int64_t anl_os_read(int64_t fd, void *buf, int64_t max_len);
int64_t anl_os_read_into(int64_t fd, void *buf, int64_t len);
int64_t anl_os_write(int64_t fd, const void *data, int64_t len);
int64_t anl_os_recv_into(int64_t fd, void *buf, int64_t len);
int64_t anl_os_fail_einval(void);
int64_t anl_os_file_open_read(const char *path, int64_t len);
int64_t anl_os_file_open_write(const char *path, int64_t len);
int64_t anl_os_file_open_append(const char *path, int64_t len);
int64_t anl_os_seek(int64_t fd, int64_t offset, uint32_t whence);
int64_t anl_os_file_open_rw(const char *path, int64_t len);
int64_t anl_os_file_open_exclusive(const char *path, int64_t len, uint32_t mode);
int64_t anl_os_file_open_dir(const char *path, int64_t len);
int64_t anl_os_pread(int64_t fd, void *buf, int64_t len, int64_t offset);
int64_t anl_os_pwrite(int64_t fd, const void *data, int64_t len, int64_t offset);
int anl_os_ftruncate(int64_t fd, int64_t length);
int anl_os_truncate(const char *path, int64_t len, int64_t length);
int anl_os_fsync(int64_t fd);
int anl_os_fdatasync(int64_t fd);
int anl_os_chmod(const char *path, int64_t len, uint32_t mode);
int anl_os_fchmod(int64_t fd, uint32_t mode);
int anl_os_chown(const char *path, int64_t len, int64_t uid, int64_t gid);
int anl_os_fchown(int64_t fd, int64_t uid, int64_t gid);
int64_t anl_os_flock(int64_t fd, uint32_t op);
int64_t anl_os_fcntl_lock(int64_t fd, uint32_t cmd, uint32_t type,
                          uint32_t whence, int64_t start, int64_t len);
int64_t anl_os_socket_stream(uint32_t domain);
int64_t anl_os_socket_dgram(uint32_t domain);
int anl_os_bind_v4(int64_t fd, const char *ip, int64_t len, uint32_t port);
int anl_os_listen(int64_t fd, uint32_t backlog);
int64_t anl_os_accept(int64_t fd);
int64_t anl_os_connect_v4(int64_t fd, const char *ip, int64_t len, uint32_t port);
int64_t anl_os_sendto_v4(int64_t fd, const void *data, int64_t len,
                         const char *ip, int64_t ip_len, uint32_t port);
int64_t anl_os_recvfrom_v4(int64_t fd, void *buf, int64_t max_len);
int64_t anl_os_recvfrom_v4_peer_ip(char *buf, int64_t cap);
int64_t anl_os_recvfrom_v4_peer_port(void);
int64_t anl_os_send(int64_t fd, const void *data, int64_t len);
int64_t anl_os_recv(int64_t fd, void *buf, int64_t max_len);
int64_t anl_os_local_port(int64_t fd);
int anl_os_set_reuseaddr(int64_t fd);
int64_t anl_os_setsockopt(int64_t fd, uint32_t level, uint32_t optname,
                          uint32_t optval);
int64_t anl_os_setsockopt_ip_mreq(int64_t fd, uint32_t option,
                                  const char *group_ip, int64_t group_len,
                                  const char *iface_ip, int64_t iface_len);
int64_t anl_os_setsockopt_ip_u8(int64_t fd, uint32_t option, uint32_t value);
int64_t anl_os_getsockopt_ip_u8(int64_t fd, uint32_t option);
int64_t anl_os_socket_error(int64_t fd);
int anl_os_shutdown(int64_t fd, uint32_t how);
int64_t anl_os_pipe(void);
int64_t anl_os_pipe_write(void);
int64_t anl_os_dup(int64_t fd);
int64_t anl_os_dup2(int64_t oldfd, int64_t newfd);
int64_t anl_os_fcntl(int64_t fd, uint32_t cmd, int64_t arg);
int64_t anl_os_stat_size(const char *path, int64_t len);
int64_t anl_os_stat_mode(const char *path, int64_t len);
int64_t anl_os_stat_mtime(const char *path, int64_t len);
int64_t anl_os_stat_kind(const char *path, int64_t len);
int64_t anl_os_fstat_size(int64_t fd);
int64_t anl_os_fstat_mode(int64_t fd);
int64_t anl_os_fstat_mtime(int64_t fd);
int64_t anl_os_fstat_kind(int64_t fd);
int anl_os_rename(const char *oldp, int64_t oldlen, const char *newp, int64_t newlen);
int anl_os_unlink(const char *path, int64_t len);
int anl_os_mkdir(const char *path, int64_t len, uint32_t mode);
int anl_os_rmdir(const char *path, int64_t len);
int anl_os_symlink(const char *target, int64_t tlen, const char *path, int64_t plen);
int64_t anl_os_io_uring_init(uint32_t entries);
uint64_t anl_os_io_uring_prep_nop(int64_t handle);
uint64_t anl_os_io_uring_prep_timeout(int64_t handle, uint64_t timeout_ms);
uint64_t anl_os_io_uring_prep_read(int64_t handle, int64_t fd,
                                   uint64_t buf_addr, uint32_t len,
                                   uint64_t offset);
uint64_t anl_os_io_uring_prep_write(int64_t handle, int64_t fd,
                                    uint64_t buf_addr, uint32_t len,
                                    uint64_t offset);
uint64_t anl_os_io_uring_prep_poll(int64_t handle, int64_t fd,
                                   uint32_t events);
uint64_t anl_os_io_uring_prep_close(int64_t handle, int64_t fd);
uint64_t anl_os_io_uring_prep_accept(int64_t handle, int64_t fd,
                                     uint32_t flags);
uint64_t anl_os_io_uring_prep_connect(int64_t handle, int64_t fd,
                                      const char *ip, int64_t ip_len,
                                      uint32_t port);
int64_t anl_os_io_uring_submit(int64_t handle, int64_t min_complete,
                            int64_t timeout_ms);
int64_t anl_os_io_uring_peek(int64_t handle, uint32_t max_events);
int64_t anl_os_io_uring_result(int64_t handle, uint64_t index);
uint64_t anl_os_io_uring_user_data(int64_t handle, uint64_t index);
int anl_os_io_uring_destroy(int64_t handle);
int64_t anl_os_io_uring_setup(uint32_t entries, uint64_t params_addr);
int64_t anl_os_io_uring_enter(int64_t fd, uint32_t to_submit,
                           uint32_t min_complete, uint32_t flags);
int64_t anl_os_io_uring_register(int64_t fd, uint32_t opcode, uint64_t arg_addr,
                              uint32_t nr_args);
uint64_t anl_os_mmap_shared(int64_t fd, uint64_t offset,
                                 uint64_t len);
int anl_os_munmap(uint64_t addr, uint64_t len);

int64_t anl_os_kqueue_create(void);
int anl_os_kqueue_close(int64_t handle);
int anl_os_kqueue_add(int64_t handle, int64_t fd, int32_t filter, uint32_t flags,
                      uint32_t fflags, int64_t data, uint64_t token);
int anl_os_kqueue_remove(int64_t handle, int64_t fd, int32_t filter);
int64_t anl_os_kqueue_wait(int64_t handle, uint32_t cap, int64_t timeout_ms);
uint64_t anl_os_kqueue_event_token(uint64_t index);
int32_t anl_os_kqueue_event_filter(uint64_t index);
uint32_t anl_os_kqueue_event_flags(uint64_t index);
int64_t anl_os_kqueue_event_data(uint64_t index);
int anl_os_kqueue_timer_set(int64_t handle, uint64_t token, int64_t timeout_ms,
                            int64_t interval_ms);
int anl_os_kqueue_user_trigger(int64_t handle, uint64_t token);

int64_t anl_os_iocp_create(uint32_t concurrency);
int anl_os_iocp_associate(int64_t iocp, int64_t handle, uint64_t key);
int anl_os_iocp_post(int64_t iocp, uint64_t key, uint64_t bytes);
int anl_os_iocp_cancel(int64_t handle);
int64_t anl_os_iocp_wait(int64_t iocp, int64_t timeout_ms);
uint64_t anl_os_iocp_event_key(uint64_t index);
uint64_t anl_os_iocp_event_bytes(uint64_t index);
uint64_t anl_os_iocp_event_status(uint64_t index);
uint64_t anl_os_iocp_event_token(uint64_t index);
int anl_os_iocp_close(int64_t handle);
int anl_os_iocp_overlapped_recv(int64_t iocp, int64_t fd, uint64_t max_len);
int anl_os_iocp_overlapped_send(int64_t iocp, int64_t fd, const char *data,
                                 int64_t len);
int anl_os_iocp_overlapped_accept(int64_t iocp, int64_t listen_fd);
int anl_os_iocp_overlapped_connect(int64_t iocp, int64_t fd, const char *ip,
                                   int64_t ip_len, uint32_t port);
int64_t anl_os_iocp_event_fd(uint64_t index);
int64_t anl_os_iocp_recv_data(uint64_t index, char *buf, int64_t cap);
#ifdef _WIN32
/* Windows AnLang handle table hooks. The current tree keeps std.os file and
   socket primitives as ENOSYS stubs on Windows; the future Windows std.os
   implementation registers our handles here so os.iocp_associate resolves
   AnLang handle values instead of accepting raw HANDLE/SOCKET values.
   kind: 1 = file HANDLE, 2 = socket SOCKET (stored as uintptr_t). */
int64_t anl_os_win_handle_register(uintptr_t system_handle, uint32_t kind);
int anl_os_win_handle_unregister(int64_t handle);
#endif
#endif
