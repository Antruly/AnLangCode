#ifndef ANLANG_OS_RUNTIME_H
#define ANLANG_OS_RUNTIME_H
#include <stdint.h>

long anl_os_epoll_create(void);
int anl_os_epoll_add(long epfd, long fd, uint32_t events, uint64_t token);
int anl_os_epoll_mod(long epfd, long fd, uint32_t events, uint64_t token);
int anl_os_epoll_del(long epfd, long fd);
long anl_os_epoll_wait(long epfd, long timeout_ms);
uint64_t anl_os_epoll_event_token(uint64_t index);
uint32_t anl_os_epoll_event_events(uint64_t index);
long anl_os_eventfd_create(void);
int anl_os_eventfd_signal(long fd, uint64_t value);
uint64_t anl_os_eventfd_drain(long fd);
int anl_os_fd_close(long fd);
int anl_os_fd_set_nonblock(long fd);
long anl_os_errno(void);
long anl_os_set_errno(long value);

long anl_os_read(long fd, void *buf, long max_len);
long anl_os_read_into(long fd, void *buf, long len);
long anl_os_write(long fd, const void *data, long len);
long anl_os_recv_into(long fd, void *buf, long len);
long anl_os_fail_einval(void);
long anl_os_file_open_read(const char *path, long len);
long anl_os_file_open_write(const char *path, long len);
long anl_os_file_open_append(const char *path, long len);
long anl_os_seek(long fd, long offset, uint32_t whence);
long anl_os_socket_stream(uint32_t domain);
long anl_os_socket_dgram(uint32_t domain);
int anl_os_bind_v4(long fd, const char *ip, long len, uint32_t port);
int anl_os_listen(long fd, uint32_t backlog);
long anl_os_accept(long fd);
long anl_os_connect_v4(long fd, const char *ip, long len, uint32_t port);
long anl_os_send(long fd, const void *data, long len);
long anl_os_recv(long fd, void *buf, long max_len);
long anl_os_local_port(long fd);
int anl_os_set_reuseaddr(long fd);
long anl_os_socket_error(long fd);
int anl_os_shutdown(long fd, uint32_t how);
long anl_os_pipe(void);
long anl_os_pipe_write(void);
long anl_os_dup(long fd);
long anl_os_dup2(long oldfd, long newfd);
long anl_os_fcntl(long fd, uint32_t cmd, long arg);
long anl_os_stat_size(const char *path, long len);
long anl_os_stat_mode(const char *path, long len);
long anl_os_stat_mtime(const char *path, long len);
long anl_os_stat_kind(const char *path, long len);
long anl_os_fstat_size(long fd);
long anl_os_fstat_mode(long fd);
long anl_os_fstat_mtime(long fd);
long anl_os_fstat_kind(long fd);
int anl_os_rename(const char *oldp, long oldlen, const char *newp, long newlen);
int anl_os_unlink(const char *path, long len);
int anl_os_mkdir(const char *path, long len, uint32_t mode);
int anl_os_rmdir(const char *path, long len);
int anl_os_symlink(const char *target, long tlen, const char *path, long plen);
long anl_os_io_uring_init(uint32_t entries);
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
                                      const char *ip, long ip_len,
                                      uint32_t port);
long anl_os_io_uring_submit(int64_t handle, int64_t min_complete,
                            int64_t timeout_ms);
long anl_os_io_uring_peek(int64_t handle, uint32_t max_events);
long anl_os_io_uring_result(int64_t handle, uint64_t index);
uint64_t anl_os_io_uring_user_data(int64_t handle, uint64_t index);
int anl_os_io_uring_destroy(int64_t handle);
long anl_os_io_uring_setup(uint32_t entries, uint64_t params_addr);
long anl_os_io_uring_enter(long fd, uint32_t to_submit,
                           uint32_t min_complete, uint32_t flags);
long anl_os_io_uring_register(long fd, uint32_t opcode, uint64_t arg_addr,
                              uint32_t nr_args);
unsigned long anl_os_mmap_shared(long fd, unsigned long offset,
                                 unsigned long len);
int anl_os_munmap(uint64_t addr, unsigned long len);

long anl_os_kqueue_create(void);
int anl_os_kqueue_close(long handle);
int anl_os_kqueue_add(long handle, long fd, int32_t filter, uint32_t flags,
                      uint32_t fflags, int64_t data, uint64_t token);
int anl_os_kqueue_remove(long handle, long fd, int32_t filter);
long anl_os_kqueue_wait(long handle, uint32_t cap, long timeout_ms);
uint64_t anl_os_kqueue_event_token(uint64_t index);
int32_t anl_os_kqueue_event_filter(uint64_t index);
uint32_t anl_os_kqueue_event_flags(uint64_t index);
int64_t anl_os_kqueue_event_data(uint64_t index);
int anl_os_kqueue_timer_set(long handle, uint64_t token, int64_t timeout_ms,
                            int64_t interval_ms);
int anl_os_kqueue_user_trigger(long handle, uint64_t token);

long anl_os_iocp_create(uint32_t concurrency);
int anl_os_iocp_associate(long iocp, long handle, uint64_t key);
int anl_os_iocp_post(long iocp, uint64_t key, uint64_t bytes);
int anl_os_iocp_cancel(long handle);
long anl_os_iocp_wait(long iocp, long timeout_ms);
uint64_t anl_os_iocp_event_key(uint64_t index);
uint64_t anl_os_iocp_event_bytes(uint64_t index);
uint64_t anl_os_iocp_event_status(uint64_t index);
uint64_t anl_os_iocp_event_token(uint64_t index);
int anl_os_iocp_close(long handle);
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
long anl_os_win_handle_register(uintptr_t system_handle, uint32_t kind);
int anl_os_win_handle_unregister(long handle);
#endif
#endif
