# `std.os` 平台后端设计 v0.1

- 状态：阶段 0–5 已按第 11 节实施完成；Linux `io_uring`（原始系统调用、环生命周期、操作子集、`std.async` provider）已验证；`kqueue`（BSD/macOS 编译守卫）与 IOCP（Windows 编译守卫）运行时原语已实现，但仅在 Linux 上通过 `ENOSYS` 桩与 `make kqueue-compile-guard` 验证；macOS/BSD/Windows 真实路径尚未验证（未接入对应 runner），其中 Windows 首阶段已额外交叉构建 `anlangc.exe` 并在 win10 VM 运行 `std.os` 文件/套接字基础路径（详见 [WINDOWS.md](WINDOWS.md)），IOCP/overlapped 与 `std.async` 真实路径仍未验证；Linux 上 `std.async` 的 `kqueue`/`iocp` provider 仍返回 `ENOSYS`
- 日期：2026-12-21
- 依赖：[后端 provider 选择](BACKENDS.md)、[标准库文档](STDLIB.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[C 互操作与动态库](C_FFI.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端](LLVM_BACKEND.md)、[线程与同步原语设计](CONCURRENCY.md)
- 实现入口（已落地）：`runtime/anl_os_runtime.c`、`runtime/anl_async_runtime.c`、`runtime/anl_backends.c`、`include/anlangc/diag.h`、`anlang/lib/std/os.anl`、`anlang/lib/std/async.anl`、`anlang/lib/std/backend.anl`

相关文档：[后端 provider 选择](BACKENDS.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[C 互操作与动态库](C_FFI.md)、[线程与同步原语设计](CONCURRENCY.md)、[标准库文档](STDLIB.md)、[验证器设计](VALIDATOR.md)

当前 `std.os` 是编译期降低到运行时的内建原语集合：Linux 上由 `runtime/anl_os_runtime.c` 实现 epoll/eventfd/fd/socket/pipe/dup/fcntl/stat 等封装，其他平台统一返回 `-1`/`false`/`0`/空串并把 `errno` 设为 `ENOSYS`；`std.async` 是建立在 epoll 之上的平台事件循环，句柄带 magic 校验、不暴露 fd，provider 键为 `async`（默认 `epoll`）。本文冻结 `std.os` 系统调用封装与异步就绪 provider 的平台原生后端设计：Linux 上保留 `epoll` 默认并新增可选的 `io_uring` provider，macOS/BSD 采用 `kqueue`，Windows 采用 IOCP + Winsock。阶段 0–5 已完成（状态见第 11 节）：Linux `io_uring` 已实现并验证；`kqueue`/IOCP 运行时原语已实现但仅在 Linux 上经 `ENOSYS` 桩与 `make kqueue-compile-guard` 验证，目标平台真实路径未验证；`std.async` 的 `kqueue`/`iocp` provider 仍未接入。设计不新增错误码枚举，所有失败沿用 [`std.os`](STDLIB.md) 现有的 `-1`/`false`/`0`/`errno` 约定与 `include/anlangc/diag.h` 现有诊断码。

本文使用以下术语：

- **后端（backend）**：某平台上承载 `std.os` 低层原语与 `std.async` 就绪事件的具体系统机制，取值为 `epoll`、`io_uring`、`kqueue`、`iocp`。
- **provider**：`std.backend` 与 `.anlode/backends.conf` 中的配置键，异步就绪使用的键是 `async`（见 [BACKENDS.md](BACKENDS.md)）。
- **不透明句柄**：公开 API 中表示 loop、ring、kqueue、完成端口或注册对象的 `i64` 值；`0` 保留为无效/创建失败，正句柄带下标和世代号，由有界句柄表管理，不暴露任何 fd/指针。
- **系统调用封装原语**：`std.os` 中直接调用平台系统调用或 libc/winsock 的薄内建函数，例如 `os.epoll_*`、`os.eventfd_*`、`os.fd_*`、`os.socket_*`、`os.io_uring_*`（计划）。
- **安全包装**：`anlang/lib/std/*.anl` 中的纯 AnLang 包装函数，负责参数校验、错误归一、句柄生命周期与 API 语义承诺。

## 1. 范围与目标

本设计覆盖两类表面：

1. **`std.os` 系统调用封装**：在保持现有 Linux epoll 内建完全兼容的前提下，为 `io_uring`（Linux）、`kqueue`（macOS/BSD）、IOCP + Winsock（Windows）增加平台原生封装与可编译桩，统一返回值、`errno` 语义、句柄与边界检查规则。
2. **异步就绪 provider**：让 `std.async` 通过 `async` provider 键在 `epoll`、`io_uring`、`kqueue`、`iocp` 之间选择，定义选择优先级、未知/不可用 provider 的显式失败行为与 `std.backend.selected`/`is` 可观测性。

目标：

- 平台原生机制位于运行时而非用户代码；AnLang 侧只看到不透明句柄、值类型和 `errno`，符合 [BACKENDS.md](BACKENDS.md) 的安全 provider 契约。
- 每个平台后端有清晰的编译期守卫、明确的“不支持”返回路径和可验证的分阶段实施计划。
- Linux 上现有 `epoll` 用户的行为、返回值和性能不发生静默变化。
- 原始环/结构体访问只在显式不安全边界内出现，布局规则服从 [RAW_MEMORY.md](RAW_MEMORY.md) 的 `repr(C)` 与 `(ptr ...)` 模型。

## 2. 与既有文档和 `std.os` 内建的关系

既有 `docs/BACKENDS.md` 的 provider 表已保留 `async` 键：默认 `epoll`（Linux），未来替换为 `kqueue` / IOCP / `io_uring`；此外还提供位于 AnLang 标准库层的可选 `anio` provider（复用 vendored `std.anio` loop/op 表面，见 [ASYNC_ANIO_MIGRATION.md](ASYNC_ANIO_MIGRATION.md)），不改变既有平台原生 provider 语义。本文是该行与“Platform-native loop”架构条目的展开设计，不改变其他 provider 键（`json`、`crypto`、`regex`、`zlib`、`tls`、`map`、`set`、`vec`、`net`、`coro`）。

现有 `std.os` 内建按语义分为以下组，本文只在其上增加平台原生封装，不重命名或删除任何现有内建：

| 组 | 现有内建（Linux 实现） | 本设计中的角色 |
|---|---|---|
| epoll | `epoll_create`/`epoll_add`/`epoll_mod`/`epoll_del`/`epoll_wait`/`epoll_event_token`/`epoll_event_events` | Linux 原生 epoll 原语，保持不变；`async` 的 `epoll` provider 继续使用 |
| eventfd/timerfd | `eventfd_create`/`eventfd_signal`/`eventfd_drain`，以及 `std.async` 的 `timer_new`/`timer_read`/`timer_close` | Linux 唤醒与定时原语；其他平台对应 kqueue `EVFILT_USER`/`EVFILT_TIMER` 或 IOCP 定时器封装 |
| fd 与权限 | `fd_close`/`fd_set_nonblock`/`fd_set_cloexec`/`fd_get_cloexec`/`errno` | 跨平台基础操作；Windows 映射到 `closesocket`/`CloseHandle`/`ioctlsocket` |
| 文件与 I/O | `read`/`write`/`file_open_read`/`file_open_write`/`file_open_append`/`seek` | 文件同步路径；异步文件操作由 `io_uring`/IOCP 新原语承载 |
| 管道/复制/fcntl | `pipe`/`pipe_write`/`dup`/`dup2`/`fcntl` | Linux 专用；Windows 用句柄复制/继承封装等价语义，BSD 走 POSIX 兼容实现 |
| stat/路径 | `stat_size`/`stat_mode`/`stat_mtime`/`stat_kind`、`fstat_*`、`rename`/`unlink`/`mkdir`/`rmdir`/`symlink` | 复用：Linux/POSIX 走 libc，Windows 走 `GetFileAttributesEx`/`SetFileInformationByHandle` 等封装并保持同签名 |
| socket | `socket_stream`/`socket_dgram`/`bind_v4`/`listen`/`accept`/`connect_v4`/`send`/`recv`/`sendto_v4`/`recvfrom_v4`/`recvfrom_v4_into`/`recvfrom_v4_peer_ip`/`recvfrom_v4_peer_port`/`local_port`/`set_reuseaddr`/`setsockopt`/`setsockopt_ip_mreq`/`setsockopt_ip_u8`/`getsockopt_ip_u8`/`socket_error`/`shutdown` | Linux/POSIX 保持 POSIX sockets；Windows 后端映射到 Winsock 并保持相同数值错误语义（`setsockopt` 与 IPv4 组播选项原语、未连接 IPv4 UDP `sendto_v4`/`recvfrom_v4*` 仅 Linux 真实现，非 Linux 返回 `ENOSYS`） |

关键边界决策：

- `os.epoll_*` 与 `os.eventfd_*` 始终是 Linux epoll/eventfd 原语，**不**随 `async` provider 切换；只有 `std.async` 的高层 loop 按 provider 分派。这样现有直接使用 `std.os` epoll 内建的程序在任何配置下行为不变。
- 计划新增的 `os.io_uring_*`、`os.kqueue_*`、`os.iocp_*`/winsock 扩展各自有独立命名空间，互不覆盖。
- `std.async` 对外 API（`new`/`add`/`remove`/`wait`/`ready_handle`/`ready_events`/`timer_*`/`close`）与事件掩码 `1=read`、`2=write`、`4=error` 保持不变；provider 差异被限制在运行时内部。
- 套接字选项：`std.os.setsockopt(fd i64, level u32, optname u32, optval u32) -> i64` 在 Linux 调用真实 `setsockopt(2)`（`level` 为 `sol_socket()`，`optname` 支持 `so_reuseaddr()`/`so_reuseport()`/`so_keepalive()`，`optval` 仅接受 0/1）；成功返回 `0`，失败返回 `-1` 并保留 `errno`（`fd < 0`/已关闭返回 `EBADF`，非法 level/optname/optval 返回 `EINVAL`）；非 Linux 平台返回 `-1` 并设置 `ENOSYS`。`make reuseport-test` 覆盖真实 loopback TCP 双 `SO_REUSEPORT` 同端口监听并均 accept、`SO_REUSEADDR` 正例与上述边界负例的解释器/原生 ASan 一致行为。
- 非连接 IPv4 UDP：`std.os.sendto_v4(fd i64, data string, ip string, port u32) -> i64` 在 Linux 对 `struct sockaddr_in` 调用 `sendto(2)`（`MSG_NOSIGNAL | MSG_DONTWAIT`）并重试 `EINTR`，零长度字符串发送空数据报返回 `0`；`recvfrom_v4(fd i64, max_len u64) -> string` 与零拷贝 `recvfrom_v4_into(fd i64, h i64, off u64, len u64) -> i64` 调用 `recvfrom(2)`（`MSG_DONTWAIT`，接收上限 16 MiB，超长数据报截断到 `max_len`），成功时记录源地址与主机字节序端口，供当前线程 `recvfrom_v4_peer_ip()` / `recvfrom_v4_peer_port()` 读回（未成功接收前分别为 `""` / `-1`）；`fd < 0` 或已关闭返回 `EBADF`，非法点分十进制 IPv4 或 `port > 65535` 返回 `EINVAL`，空队列非阻塞返回 `EAGAIN` 并保留 `errno`（`recvfrom_v4` 返回空串，`recvfrom_v4_into` 返回 `-1`），非 Linux 平台全部返回 `ENOSYS` 桩；既有连接式 UDP `send`/`recv`/`setsockopt` 语义不变。`make os-udp-sendto-test`（`tests/os_udp_sendto_smoke.py`，raw 标记 `OS_UDP_SENDTO_OK`）覆盖双 socket 往返与源地址/端口正确性、零长度/截断/16 MiB 上限、空队列 `EAGAIN`、非法 ip/port/fd 与零拷贝句柄/范围负例，以及解释器/原生 ASan 逐行一致和 fd 泄漏检查。
- IPv4 组播选项：`std.os.setsockopt_ip_mreq(fd i64, option u32, group_ip string, iface_ip string) -> i64` 在 Linux 仅接受 `option` 为 `ip_add_membership()`（`IP_ADD_MEMBERSHIP=35`）或 `ip_drop_membership()`（`IP_DROP_MEMBERSHIP=36`），复用既有 `os_parse_v4`/`inet_pton` 解析点分十进制 `group_ip`（组地址）与 `iface_ip`（接口地址，`0.0.0.0` 表示 `INADDR_ANY`）构造 `struct ip_mreq` 并调用 `setsockopt(fd, IPPROTO_IP, option, &req, sizeof req)`；`std.os.setsockopt_ip_u8(fd i64, option u32, value u32) -> i64` 仅接受 `ip_multicast_ttl()`（`IP_MULTICAST_TTL=33`）或 `ip_multicast_loop()`（`IP_MULTICAST_LOOP=34`），`value` 必须在 `0..255`，以单字节 `unsigned char` 调用 `setsockopt`；`std.os.getsockopt_ip_u8(fd i64, option u32) -> i64` 用 `getsockopt` 读回上述单字节选项（`0..255`，Linux 对非零 `IP_MULTICAST_LOOP` 归一化为 `1`）；三者成功返回 `0` / 选项值，失败返回 `-1` 并保留 `errno`：`fd < 0` 或已关闭返回 `EBADF`，非法 option、非法/内嵌 NUL/超长地址或 `value > 255` 返回 `EINVAL`，重复加入/未加入即离开等内核错误（`EADDRINUSE`/`EADDRNOTAVAIL`/`ENODEV`）原样保留；非 Linux 平台全部返回 `-1` 并设置 `ENOSYS`；常量函数 `ipproto_ip()`/`ip_add_membership()`/`ip_drop_membership()`/`ip_multicast_ttl()`/`ip_multicast_loop()` 无副作用返回 Linux ABI 数值。`make os-udp-multicast-test`（`tests/os_udp_multicast_smoke.py`，raw 标记 `OS_UDP_MULTICAST_OK`）覆盖常量、真实本地组播加入/离开与发送接收、TTL/LOOP 设置与读回、重复加入/未加入离开、非法参数/关闭 fd 负例、静态 effect/type/arity 诊断以及解释器/原生 ASan 逐行一致和 fd 泄漏检查。
- 现有 `std.os` 的线程局部就绪缓冲（64 项）、`pipe_write` 线程局部槽位、`recvfrom_v4` 源地址/端口线程局部槽位、16 MiB `read` 上限、4096 字节路径检查继续作为安全契约的一部分。

## 3. 平台后端矩阵

| 平台 | `async` 默认 provider | 可选 provider | 就绪/事件循环原语 | socket/文件异步操作 | 编译期守卫 | 不支持时行为 |
|---|---|---|---|---|---|---|
| Linux | `epoll` | `io_uring`（显式选择） | `epoll_create1`/`epoll_ctl`/`epoll_wait`、`eventfd`、`timerfd`；`io_uring_setup`/`io_uring_enter`/`io_uring_register` 共享环 | epoll 为就绪通知（非异步文件）；`io_uring` 直接提交 read/write/accept/connect/timeout/poll/close | `#ifdef __linux__`；`io_uring` 内建另加 `ANLANG_HAS_IO_URING` 或运行时能力探测 | 内核不支持 `io_uring` 时 `io_uring` 创建返回 `-1`/句柄 `0` 并设 `errno = ENOSYS`，不静默回退 |
| macOS / BSD | `kqueue` 运行时原语已实现；`std.async` provider 尚未接入（当前代码默认字符串仍为 `epoll`，见第 7 节） | —（无 epoll/io_uring） | `kqueue`/`kevent`，`EVFILT_READ`/`EVFILT_WRITE`/`EVFILT_TIMER`/`EVFILT_USER` | sockets 与普通 fd 经 `kevent` 就绪驱动；文件读写仍为同步 libc 调用 | `#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__) || defined(__DragonFly__)` | 在非 BSD 编译时 `os.kqueue_*` 为桩，返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`；`os.epoll_*` 在 BSD 上同样返回 `ENOSYS`；macOS/BSD 真实路径目标平台未验证 |
| Windows | `iocp` 运行时原语已实现；`std.async` provider 尚未接入（当前代码默认字符串仍为 `epoll`） | 无 Winsock 就绪选择（IOCP 内建于 Winsock overlapped I/O） | `CreateIoCompletionPort`/`GetQueuedCompletionStatus(Ex)` | `WSARecv`/`WSASend`/`AcceptEx`/`ConnectEx` + `OVERLAPPED`；文件可用 `ReadFile`/`WriteFile` overlapped 扩展 | `#ifdef _WIN32`（`WIN32_LEAN_AND_MEAN`，避免宏污染）；其他平台进入桩分支 | 非 Windows 构建中 IOCP/Winsock 入口为桩，返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`；Linux 上 `ANLANG_ASYNC_BACKEND=iocp` 创建 loop 失败（返回 `0`，`errno = ENOSYS`）；Windows 真实路径目标平台未验证 |

统一约定：

- 非目标平台上的桩必须可编译、无未定义符号、不引入平台头文件，并保持与真实实现相同的 C 原型与 `std.os` 签名；这是 Linux CI 能对 mac/Windows 代码做“编译守卫检查”的前提。
- “CI 无法运行该平台”时，测试必须显式区分“通过”与“平台/内核不可用而跳过”，输出包含原因（如 `io_uring unavailable: ENOSYS`），不得伪装为成功；目前 Linux CI 对 `kqueue`/`iocp` 只验证桩行为与守卫编译，真实 smoke 由后续 macOS/Windows runner 执行。
- Windows 上 `WSAStartup(MAKEWORD(2,2))` 每进程初始化一次（首次创建 loop 或 socket 时惰性调用），`WSACleanup` 只在进程退出路径调用；loop 关闭不调用 `WSACleanup`，避免影响同进程其他 socket。

### 3.1 跨后端的公共事件语义映射

`std.async` 与 `std.os` 对上层只暴露统一事件掩码，后端内部负责双向转换。下表冻结四个后端的映射关系，作为实现与双后端一致性测试的共同依据：

| 统一概念 | `epoll` | `io_uring` | `kqueue` | `iocp` |
|---|---|---|---|---|
| 可读（掩码 `1`） | `EPOLLIN` | `IORING_OP_POLL_ADD` 的 `POLLIN`；读完成 `res > 0` | `EVFILT_READ`（含 `data == 0` 的 EOF） | `WSARecv`/`ReadFile` 完成或 `FD_ACCEPT` 就绪 |
| 可写（掩码 `2`） | `EPOLLOUT` | `IORING_OP_POLL_ADD` 的 `POLLOUT`；写完成 | `EVFILT_WRITE` | `WSASend`/`WriteFile` 完成或连接完成 |
| 错误/挂断（掩码 `4`） | `EPOLLERR`/`EPOLLHUP`/`EPOLLRDHUP` | CQE `res < 0` 或 `POLLERR`/`POLLHUP` | `EV_EOF`/`EV_ERROR` | 完成状态为非零错误或 `EV_CONNECT` 失败 |
| 超时（毫秒） | `epoll_wait` 超时参数 | `IORING_OP_TIMEOUT` 或 `enter` 等待超时 | `kevent` 的 `timespec` 或 `EVFILT_TIMER` | `GetQueuedCompletionStatus` 超时参数 |
| 定时器 | `timerfd` | `IORING_OP_TIMEOUT`（一次性）/后续 timerfd 封装 | `EVFILT_TIMER`（`NOTE_MSECONDS`/`NOTE_ONESHOT`） | 等待超时或 `CreateWaitableTimerEx` 关联（后续） |
| 跨线程/自唤醒 | `eventfd` | `eventfd` 注册或 `io_uring_enter` `SQ_WAKEUP` | `EVFILT_USER`（`NOTE_TRIGGER`） | `PostQueuedCompletionStatus` |
| 返回计数含义 | 就绪事件数，`0` 超时，`-1` 错误 | 完成事件数或 `EAGAIN` 背压 | 就绪事件数，`0` 超时，`-1` 错误 | 完成事件数，`0` 超时，`-1` 错误 |

`token`（epoll `data.u64`、`io_uring` `user_data`、kqueue `udata`、IOCP `lpCompletionKey` 与请求标识组合）在四个后端中都映射为 `u64`，`0` 保留为“无 token/无效”，由运行时保证非零分配，避免与越界查询返回值混淆。

## 4. `io_uring` 设计（Linux）

### 4.1 系统调用入口与不透明句柄

底层只依赖三个系统调用，不链接 `liburing`（保持运行时零外部依赖）：

| 调用 | x86-64 / aarch64 编号 | 参数要点 |
|---|---|---|
| `io_uring_setup` | 425 | `entries`（SQ 深度，向上取 2 的幂）、`params` 指针；返回 ring fd 或负 errno |
| `io_uring_enter` | 426 | `fd`, `to_submit`, `min_complete`, `flags`（`GETEVENTS`、`SQ_WAKEUP`）, `sig`/`sigsz`（v1 传 NULL/0） |
| `io_uring_register` | 427 | `fd`, `opcode`, `arg`, `nr_args`；v1 仅预留给 `REGISTER_FILES`/`REGISTER_EVENTFD` 后续阶段 |

其他体系结构通过运行时 syscall 编号表或 `<sys/syscall.h>` 的 `SYS_io_uring_*` 获取；缺失定义时整体编译为桩。旧内核（未启用 `CONFIG_IO_URING` 或版本过旧）返回 `-1` 且 `errno = ENOSYS`，包装层如实向上传播，不尝试降级到 epoll。

公开 API 只使用不透明 `i64` 句柄：

- 运行时维护有界 ring 句柄表（默认 64 项，跨进程全局；容量可在实现阶段固定），每项包含 `fd`、映射地址与长度、SQ/CQ 指针、提交队列下标缓存、注册对象计数、magic 与 generation。
- 句柄编码 `(generation << 主位宽) | (index + 1)`，`0` 表示失败；每次操作先校验下标范围、magic 和 generation，陈旧句柄返回 `-1` 并设 `errno = EBADF`（或 bool 接口返回 `false`），绝不访问已释放内存。
- 销毁时按顺序：等待或取消在途操作（设计上要求调用者在销毁前已收取全部完成或显式关闭）、`munmap` SQ/CQ/SQE 映射、`close(ring_fd)`、清空表项并递增 generation。重复销毁返回 `false`，不泄漏 fd 或映射。

### 4.2 环形内存布局与对齐

结构布局以 Linux UAPI `include/uapi/linux/io_uring.h` 为准，在 `.anl` 侧通过 `repr(C)` 声明（见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 8 节），不引入 packed 结构：

- `io_uring_params`：内核填充 `sq_entries`、`cq_entries`、`features`、`sq_off`、`cq_off` 等字段；用户侧清零 `resv`/`sq_thread_*` 等保留字段。包装层必须在使用前校验：`sq_entries` 与请求深度一致且为 2 的幂，`cq_entries >= sq_entries`，`ring_mask + 1 == ring_entries`，所有 `*_off` 字段加上对应字段宽度不超过映射长度。
- 环映射：`mmap` 长度由 `sq_off.array + sq_entries * sizeof(u32)` 与 `cq_off.cqes + cq_entries * sizeof(cqe)` 计算，按页向上取整；支持 `IORING_FEAT_SINGLE_MMAP` 时 SQ/CQ 环共享一次映射，否则分别映射 `IORING_OFF_SQ_RING`（0）与 `IORING_OFF_CQ_RING`（0x8000000）。SQE 数组单独映射 `IORING_OFF_SQES`（0x10000000），长度 `sq_entries * sizeof(sqe)`，同样页对齐。
- 结构尺寸与对齐（64 位平台）：`sqe` 64 字节、自然对齐 8；`cqe` 16 字节（`user_data u64`、`res i32`、`flags u32`）自然对齐 8；`u32` 环形下标（`head`/`tail`/`mask`/`array`）自然对齐 4。`mmap` 返回页对齐地址，满足所有结构对齐要求；AnLang 的裸指针读写必须按 [RAW_MEMORY.md](RAW_MEMORY.md) 要求对齐访问，不允许对环内存做未对齐强转。
- 并发访问仅限单提交线程模型（v1 不启用 `IORING_SETUP_SQPOLL`/多提交者）：提交线程先读取 SQ `tail`（acquire），写入 SQE 与 `array[index]`，再以 release 写回 `tail`；完成侧读取 CQ `tail`（acquire）并在消费后以 release 更新 `head`。由于目前 `std.async` 单线程调用，v1 进一步规定同一 ring 句柄不允许并发 `submit`/`wait`；跨线程共享需后续加锁或按线程分环。
- 生命周期由运行时拥有内存，AnLang 安全 API 不返回环内指针；只有显式 unsafe 的原始布局查看接口（若后续开放）才可返回 `(rawptr ...)`，且其有效期绑定句柄生命周期。

### 4.3 计划操作子集与提交/完成流程

SQE 字段布局按 [RAW_MEMORY.md](RAW_MEMORY.md) 8.2 节的 `repr(C)` 布局规则声明为 64 字节：`opcode u8`、`flags u8`、`ioprio u16`、`fd i32`、`off u64`、`addr u64`、`len u32`、联合字段 `op_flags u32`（各 opcode 共用 32 位标志位：读写 flags、poll events 等）、`user_data u64`、`buf_index u16`、`personality u16`、`splice_fd_in i32`、`addr3 u64`、`__pad2 u64`；`io_uring_params` 中 `sq_off`/`cq_off` 指向的每个 `u32` 字段偏移在解引用前都必须通过与映射长度的边界检查。首批不设置 `IOSQE_FIXED_FILE`、`IOSQE_IO_LINK` 与 `IOSQE_IO_DRAIN`，保持每个请求相互独立、完成顺序不保证与提交顺序一致的语义；安全包装若需要顺序，由调用者在用户态串行等待。

首批封装以下 opcode（括号内为 UAPI 名称）：

| 计划 API | opcode | 语义与返回 |
|---|---|---|
| `os.io_uring_prep_nop` | `IORING_OP_NOP` | 提交空操作，用于环健康检查与冒烟 |
| `os.io_uring_prep_read` | `IORING_OP_READ` | 读取 fd 到调用者提供的缓冲；完成值 `res` 为字节数或负 errno |
| `os.io_uring_prep_write` | `IORING_OP_WRITE` | 写入字符串/缓冲，长度上限 16 MiB（与 `os.read` 一致） |
| `os.io_uring_prep_accept` | `IORING_OP_ACCEPT` | 接受连接，输出新 fd 或负 errno |
| `os.io_uring_prep_connect` | `IORING_OP_CONNECT` | 发起 IPv4/IPv6 连接 |
| `os.io_uring_prep_timeout` | `IORING_OP_TIMEOUT` | 相对超时；完成值 `-ETIME` 表示超时 |
| `os.io_uring_prep_poll` | `IORING_OP_POLL_ADD` | 就绪轮询，映射到统一事件掩码 `1`/`2`/`4` |
| `os.io_uring_prep_close` | `IORING_OP_CLOSE` | 异步关闭 fd，完成值 `0` 或负 errno |

提交/完成流程（已实现原语）：

- `io_uring_init(entries u32) -> i64`：校验 `entries` 在 `1..4096` 且规范化到 2 的幂，调用 `io_uring_setup(entries, &params)`，完成校验与映射后返回句柄；任何步骤失败回滚已分配资源，返回 `-1` 并设 `errno`（`ENOSYS`、`EINVAL`、`ENOMEM`、`EPERM` 等原值）。
- `io_uring_prep_*` 向 SQ 写一条 SQE，分配并记录唯一 `user_data` 请求标识，返回该 `user_data` 或 `0`（失败）。若 SQ 已满则先触发一次内部提交；提交后仍满返回 `0` 并设 `errno = EAGAIN`（背压显式暴露，不无限阻塞）。
- `io_uring_submit(h, min_complete i64, timeout_ms i64) -> i64`：调用 `io_uring_enter(fd, to_submit, min_complete, IORING_ENTER_GETEVENTS, NULL, 0)`；不传 `sig` 掩码。返回完成的提交/完成数量或 `-1`。
- `io_uring_peek(h, index u64) -> i64`：从本线程就绪缓冲或 CQ 导出第 `index` 个完成事件；`io_uring_result(h, index)` 返回 CQE 的 `res`，`io_uring_user_data(h, index)` 返回请求标识，越界返回 `0`/`-1`。完成缓冲采用与 `os.epoll_wait` 一致的每线程固定 64 项上限，溢出显式报错。
- `io_uring_cancel(h, user_data u64) -> bool`：可选、后续阶段；v1 先要求调用者跟踪在途请求，销毁前显式收完或关闭 ring。
- `io_uring_destroy(h) -> bool`：见 4.1。

### 4.4 完成与错误传播、EINTR/EAGAIN、队列满

- **错误传播**：CQE 的 `res` 原样保留 Linux 负 errno（如 `-EAGAIN`、`-EBADF`、`-ECONNREFUSED`）；安全包装把负值归一为 `-1` 并令 `errno = -res`，或在 bool 接口返回 `false` 同时保留 `errno`，与现有 `std.os` 完全一致。CQE `flags` 中 `IORING_CQE_F_MORE` 表示 multishot 仍有后续，v1 不使用 multishot，遇到时作为协议错误记录并停止该请求。
- **EINTR**：`io_uring_enter` 被信号打断返回 `-1`/`EINTR` 时，若没有任何超时参数则重试；带 `timeout_ms` 的等待按单调时钟计算剩余时间重试，已提交但未完成的请求不重复提交（重试前先读 CQ 确认是否已完成）。设置 `GETEVENTS` 且 `min_complete` 较大时最多重试到超时/完成满足。
- **完成队列满**：若内核未提供 `IORING_FEAT_NODROP`，CQ 溢出事件会被丢弃并记入 `cq_off.overflow`；包装层每次提交前先排空 CQ，若检测到 overflow 非零则标记环状态异常，后续 `peek` 返回错误而非返回不完整结果。提供 `NODROP` 时按内核保证不丢完成，但仍需及时消费。
- **队列满/背压**：SQ 满分三级处理——(1) 尝试 `enter(to_submit=n)` 刷新待提交项；(2) 刷新后 CQ 可回收空间（读取完成）再重试一次；(3) 仍满返回 `0`/`false` 并设 `errno = EAGAIN`。`io_uring_submit` 在 `timeout_ms == 0` 时非阻塞，返回本次实际完成数（可能为 0）；`timeout_ms < 0` 表示阻塞等待至少 `min_complete` 个完成。`EAGAIN` 直接暴露给安全包装和调用者，不内部自旋。
- **stale/已关闭 fd**：提交前不探测 fd 有效性（避免 TOCTOU），由内核在完成时返回 `-EBADF`；包装层在完成导出时把负 errno 正确映射给调用者。

### 4.5 安全边界与检查

`io_uring` 内建属于系统调用封装层，必须遵守 [RAW_MEMORY.md](RAW_MEMORY.md) 第 9 节与 [C_FFI.md](C_FFI.md) 的安全包装规则：

- 所有入口校验句柄有效性（表范围、magic、generation）；校验参数：`entries` 上下界、长度上界（16 MiB）、字符串/路径内嵌 NUL 与长度上限（沿用 4096 字节路径规则）、fd 非负、`index` 与缓冲容量匹配。
- 内核返回的所有偏移、掩码、条目数在第一次解引用前做边界检查：`offset + size <= mapped_len`、`index < ring_entries`；拒绝含未知 `features` 位或非法 `flags` 的 params（未知标志位直接失败，不静默忽略）。
- 调用者缓冲（读/写目标）在提交与完成期间必须保持存活且不可被并发修改；v1 的安全包装采用同步等待模式（提交后立即等待完成并复制结果）以保证生命周期安全；纯异步接口若后续开放，需要调用者提供显式缓冲句柄，这部分不在首批范围。
- `user_data` 只由运行时分配，完成导出通过请求表校验，防止把内核返回的任意 `user_data` 当作有效句柄；请求表同样有界并带 generation。
- 内存与 fd 所有权：环自身持有 ring fd 与三个映射；请求不拥有调用者的 fd（`close` 操作显式转移 fd 所有权，需在 API 文档标注）；安全包装提供显式 destroy，测试必须验证重复创建/销毁无 fd 与映射泄漏。
- 不暴露任何 fd、环地址或内核指针给安全代码；`std.os` 只返回整数句柄与值类型。
- 其他平台守卫：`#ifdef __linux__` 且（可选）`#if defined(__linux__) && defined(ANLANG_HAS_IO_URING)`；非 Linux 或禁用时所有入口返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`。

## 5. `kqueue` 设计（macOS / BSD）

- **创建与句柄**：`os.kqueue_create() -> i64` 调用 `kqueue()`（macOS/FreeBSD 提供 `kqueue()`，必要时用 `fcntl(fd, F_SETFD, FD_CLOEXEC)` 补 close-on-exec；若平台提供 `kqueuex(KQUEUE_CLOEXEC)` 优先使用）。返回不透明 `i64` 句柄（有界句柄表、magic + generation），`0` 无效；不暴露 kq fd。`os.kqueue_close(h) -> bool` 释放表项并 `close` fd。
- **变更与等待**：`kevent(kq, changelist, nchanges, eventlist, nevents, timespec)` 一个调用同时完成注册和等待。设计拆成两个原语：
  - `os.kqueue_submit(h, changes i64, nchanges u32) -> i64`（计划）：只提交变更（`eventlist = NULL`、`nevents = 0`、超时零），需要把变更数组从不安全缓冲/描述符表写入 `struct kevent` 数组；首批通过 `kqueue_add(h, fd i64, filter i32, flags u32, fflags u32, data i64, token u64)` 与 `kqueue_remove(h, fd i64, filter i32)` 安全单条封装实现，内部构造单元素 `kevent`。返回成功返回变更数或 `-1` 并设 `errno`；若向 changelist 传入 `EV_RECEIPT`，内核把每条变更的错误作为带 `EV_ERROR` 的事件返回，包装层逐条检查并返回首个错误。
  - `os.kqueue_wait(h, out_cap u32, timeout_ms i64) -> i64`：`eventlist` 填入运行时每线程固定 64 项就绪缓冲（`out_cap` 上限 64），`timeout_ms = -1` 阻塞、`0` 轮询、`>0` 毫秒（转换为 `timespec`）；`EINTR` 自动重试（带超时时按剩余时间重试）。返回就绪事件数或 `-1`。`kqueue_event_token(i u64)`、`kqueue_event_filter(i u64)`、`kqueue_event_flags(i u64)`、`kqueue_event_data(i u64)`（计划）按索引读取，越界返回 `0`。
- **过滤器**：首批映射 `EVFILT_READ`（→ 事件掩码 1 或 4 错误）、`EVFILT_WRITE`（→ 2 或 4）、`EVFILT_TIMER`（`ident` 为 timer 句柄/token，`data` 为毫秒间隔，`fflags` 支持 `NOTE_MSECONDS`、`NOTE_ONESHOT`、`NOTE_PERIODIC`，对应 `std.async` 的 `timer_new`/`timer_read`/`timer_close`）、`EVFILT_USER`（`ident` 为用户事件 id，`NOTE_TRIGGER` 触发、`NOTE_FFNOP` 清零，对应 eventfd 的唤醒语义）。`udata` 存 64 位 `token`，与 epoll `token` 语义一致。常用 flags：`EV_ADD`、`EV_DELETE`、`EV_ENABLE`、`EV_DISABLE`、`EV_ONESHOT`、`EV_CLEAR`、`EV_RECEIPT`。
- **结构布局**：`struct kevent` 在 64 位 BSD/macOS 上为 32 字节：`ident uintptr_t`(8)、`filter int16`(2)、`flags uint16`(2)、`fflags uint32`(4)、`data int64`(8)、`udata void *`(8)，自然对齐 8；`timespec` 为 16 字节（两个 64 位字段，macOS 上 `time_t`/`long` 宽度按目标 ABI 用 `TARGET_ABI` 约定靠 `.anlbind`/条件定义处理）。布局通过 `.anlbind`/`repr(C)` 安全包装定义，不在 AnLang 安全层暴露裸指针或可变数组。
- **struct kevent 与 C 绑定**：首批实现放在运行时 C 包装中；后续按 [RAW_MEMORY.md](RAW_MEMORY.md) 第 572 行迁移候选，可用 `.anlbind` + `.anl` 安全包装替换，行为与句柄语义不变。

接口一览（已实现；macOS/BSD 真实路径目标平台未验证，其他平台为返回 `ENOSYS` 的桩）：

| 计划接口 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `os.kqueue_create` | 无 | `i64` | 创建 kqueue 句柄，失败 `-1` 并设 `errno` |
| `os.kqueue_close` | `h i64` | `bool` | 关闭 kqueue 并释放句柄 |
| `os.kqueue_add` | `h i64, fd i64, filter i32, flags u32, fflags u32, data i64, token u64` | `bool` | 注册/更新一个 filter（`EV_ADD` 或 `EV_ADD | EV_ENABLE`） |
| `os.kqueue_remove` | `h i64, fd i64, filter i32` | `bool` | `EV_DELETE` 注销 filter |
| `os.kqueue_wait` | `h i64, cap u32, timeout_ms i64` | `i64` | 等待就绪事件到线程局部 64 项缓冲，返回数量 |
| `os.kqueue_event_token` / `_filter` / `_flags` / `_data` | `i u64` | `u64`/`i32`/`u32`/`i64` | 读取最近一次 `kqueue_wait` 第 `i` 项，越界返回 `0` |
| `os.kqueue_timer_set` | `h i64, token u64, timeout_ms i64, interval_ms i64` | `bool` | 封装 `EVFILT_TIMER`，`interval_ms == 0` 用 `NOTE_ONESHOT` |
| `os.kqueue_user_trigger` | `h i64, token u64` | `bool` | 封装 `EVFILT_USER` 的 `NOTE_TRIGGER` 自唤醒 |
- **不支持与回退**：编译守卫为 `#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__) || defined(__DragonFly__)`；在其他平台（含 Linux、Windows）整组入口编译为桩，返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`。在 BSD/macOS 上 `os.epoll_*` 保持现有 `ENOSYS` 桩行为；原语虽已实现，但 `std.async` 的 `kqueue` provider 尚未接入（设计目标是由 `EVFILT_USER`/`EVFILT_TIMER` 等价实现 `eventfd`/`timerfd` 语义）。Linux 上 `make kqueue-stub-test` 验证桩契约（断言 `ENOSYS`），`make kqueue-compile-guard` 验证守卫关闭时的桩分支编译；macOS/BSD 真实 smoke 需要对应平台 runner，目前尚未接入，标记为“目标平台未验证”。`std.os` 的 socket/stat/pipe/dup/fcntl 等 POSIX 原语在 BSD/macOS 走相同的 POSIX 实现，需要把 Linux 专用 `O_CLOEXEC` 差异点（如缺少 `pipe2`/`dup3` 时用 `pipe`+`fcntl`、`dup`+`fcntl` 回退）纳入编译守卫，但保持相同返回语义。

## 6. IOCP 与 Winsock 设计（Windows）

- **初始化和完成端口**：`os.iocp_create(concurrency u32) -> i64`（计划）调用 `CreateIoCompletionPort(INVALID_HANDLE_VALUE, NULL, 0, concurrency)`，`concurrency == 0` 表示使用默认值；返回不透明 `i64` 句柄（有界句柄表、magic + generation），`0` 失败。`os.iocp_associate(iocp i64, handle i64, key u64) -> bool` 把 socket/文件句柄经 `CreateIoCompletionPort(handle, port, key, 0)` 关联；`handle` 是 AnLang 句柄而非裸 HANDLE。`os.iocp_post(iocp i64, key u64, bytes u64) -> bool` 调用 `PostQueuedCompletionStatus(port, bytes, key, NULL)` 投递 `lpOverlapped = NULL` 的完成包（用于唤醒/跨线程 post，`iocp_wait` 收获时 `token = 0`、`status = 0`、`fd = 0`；`bytes` 超过 32 位设 `EINVAL`）。`os.iocp_cancel(handle i64) -> bool` 经句柄表解析 socket/文件句柄后调用 `CancelIoEx(handle, NULL)` 取消全部在途 overlapped 请求（被取消请求以 `status = ECANCELED` 收获；无在途请求时 `ERROR_NOT_FOUND` 映射为 `ENOENT`）。`os.iocp_wait(iocp i64, timeout_ms i64) -> i64` 调用 `GetQueuedCompletionStatus`（必要时用 `GetQueuedCompletionStatusEx` 批量 64 项，与现有就绪缓冲上限一致），返回完成事件数、`0` 超时、`-1` 错误；`iocp_event_key`/`iocp_event_bytes`/`iocp_event_status`/`iocp_event_token`（计划）按索引读取，越界返回 `0`/`-1`。`os.iocp_close(h) -> bool` 关闭完成端口句柄，不隐式关闭已关联的 socket/文件句柄（所有权分离，调用者显式关闭每个句柄）。
- **Overlapped I/O**：`struct OVERLAPPED` 在 64 位 Windows 上包含 `Internal`、`InternalHigh`（各 8 字节）、`Offset`/`OffsetHigh` 联合（各 4 字节）、`hEvent`（8 字节），共 32 字节，自然对齐 8；运行时在堆上为每个在途请求分配扩展结构（`OVERLAPPED` + 请求标识 + 缓冲信息），不能放在 AnLang 栈上跨越异步完成。Winsock 初始版本仅支持流式 socket 的 `WSARecv`/`WSASend`；接受/连接用扩展函数 `AcceptEx`/`ConnectEx`（通过 `WSAIoctl(SIO_GET_EXTENSION_FUNCTION_POINTER)` 获取，不能直接链接符号）。`AcceptEx` 返回后必须对新 socket 设置 `SO_UPDATE_ACCEPT_CONTEXT`；`ConnectEx` 要求 socket 已绑定且成功后设置 `SO_UPDATE_CONNECT_CONTEXT`。
- **完成与错误语义**：发起 `WSARecv`/`WSASend`/`AcceptEx`/`ConnectEx`/`ReadFile`/`WriteFile` 时，返回 0 表示立即完成（仍需从完成端口取 CQE 或按 API 语义处理——统一规定所有关联操作都以完成端口事件为准，避免双计数）；返回 `SOCKET_ERROR`/0 且 `WSAGetLastError()`/`GetLastError()` 为 `ERROR_IO_PENDING`（Winsock 为 `WSA_IO_PENDING`）表示已排队等待完成，不是错误；其余错误立即映射并返回失败。`GetQueuedCompletionStatus` 返回超时（`GetLastError() == WAIT_TIMEOUT`）映射为 `0` 事件；返回 FALSE 且 `lpOverlapped == NULL` 表示端口本身失效，包装层置错误状态并返回 `-1`；返回 FALSE 且带 `lpOverlapped` 表示该 I/O 失败，错误码从 `GetLastError()`/`WSAGetLastError()` 取并作为该完成事件的状态记录。
- **Winsock 错误映射到 AnLang `errno`**（计划固定表，未知错误映射为 `EIO`）：`WSAEWOULDBLOCK` → `EAGAIN`；`WSAEINTR` → `EINTR`；`WSAECONNRESET` → `ECONNRESET`；`WSAECONNREFUSED` → `ECONNREFUSED`；`WSAETIMEDOUT` → `ETIMEDOUT`；`WSAEADDRINUSE` → `EADDRINUSE`；`WSAEADDRNOTAVAIL` → `EADDRNOTAVAIL`；`WSAENOTSOCK`/`WSAEBADF` → `EBADF`；`WSAEINVAL` → `EINVAL`；`WSAENOBUFS` → `ENOBUFS`；`WSAEMSGSIZE` → `EMSGSIZE`；`WSAEPIPE`/`WSAESHUTDOWN` → `EPIPE`；`WSAECONNABORTED` → `ECONNABORTED`；`ERROR_OPERATION_ABORTED` → `ECANCELED`；`ERROR_INVALID_HANDLE` → `EBADF`；`ERROR_NOT_FOUND` → `ENOENT`；`ERROR_NOT_ENOUGH_MEMORY` → `ENOMEM`。`os.socket_error(fd)` 在 Windows 上用 `getsockopt(SO_ERROR)` 取 Winsock 错误码后走同一映射表，保持返回 AnLang 风格 errno 整数。
- **句柄所有权/关闭规则**：AnLang 句柄表项记录底层 `SOCKET`/`HANDLE` 类型（socket、文件、端口）、关联端口、在途请求计数与 generation。`os.fd_close`/socket 关闭接口只对表项中的底层句柄调用一次 `closesocket`/`CloseHandle`；存在在途 overlapped 操作时先 `CancelIoEx(h, NULL)` 并等待该请求的完成事件被收取或明确标记放弃后再关闭，避免内核访问已释放缓冲；关闭后句柄表项失效，generation 递增，任何陈旧句柄返回失败而不是关闭复用值。内核完成事件可能带 `ERROR_OPERATION_ABORTED`，完成导出时正常交付给已取消请求再释放其缓冲。
- **非 Windows 编译桩**：所有 IOCP/Winsock 实现与头文件包含都放在 `#ifdef _WIN32` 内；`runtime/anl_os_runtime.c`（或计划的独立 `runtime/anl_os_win_runtime.c` 仅在 `_WIN32` 参与编译）与非 Windows 桩共享头文件声明同一组 C 函数原型。非 Windows 分支直接设置 `errno = ENOSYS` 并返回 `-1`/`false`/`0`，与现有非 Linux 桩风格一致；由此 Linux 构建可完整编译并测试桩，不会引用 `windows.h`/`winsock2.h` 符号。UNIX 下的 `errno` 在 Windows 侧不依赖真实 `errno.h` 变量，映射值以运行时统一错误码表返回并通过 `os.errno()` 读取（`errno()` 在 Windows 实现为运行时线程局部错误值）。

接口一览（已实现；Windows 真实路径目标平台未验证，非 Windows 平台为返回 `ENOSYS` 的桩）：

| 计划接口 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `os.iocp_create` | `concurrency u32` | `i64` | 创建完成端口句柄，失败 `-1` 并设 `errno` |
| `os.iocp_associate` | `iocp i64, handle i64, key u64` | `bool` | 关联 socket/文件句柄到完成端口，记录完成键 |
| `os.iocp_post` | `iocp i64, key u64, bytes u64` | `bool` | 经 `PostQueuedCompletionStatus(port, bytes, key, NULL)` 投递完成包（唤醒/跨线程 post）；`bytes` 超过 32 位设 `EINVAL`（Linux 桩/负例由 `make win-iocp-test` 验证；Windows 真实路径目标平台未验证） |
| `os.iocp_cancel` | `handle i64` | `bool` | 经句柄表对 socket/文件句柄调用 `CancelIoEx(handle, NULL)` 取消在途 overlapped 请求；无待取消请求时 `ERROR_NOT_FOUND` 映射 `ENOENT`（Linux 桩/负例由 `make win-iocp-test` 验证；Windows 真实路径目标平台未验证） |
| `os.iocp_wait` | `iocp i64, timeout_ms i64` | `i64` | 等待完成事件到线程局部 64 项缓冲 |
| `os.iocp_event_key` / `_bytes` / `_status` / `_token` | `i u64` | `u64` | 读取最近一次等待的第 `i` 项完成信息，越界返回 `0` |
| `os.iocp_close` | `iocp i64` | `bool` | 关闭完成端口，不关闭已关联的底层句柄 |
| `os.iocp_overlapped_recv` | `iocp i64, fd i64, max_len u64` | `bool` | 发起 `WSARecv`，缓冲与 `OVERLAPPED` 由运行时分配并登记（已实现；Windows 真实路径目标平台未验证；非 Windows 为 `ENOSYS` 桩） |
| `os.iocp_overlapped_send` | `iocp i64, fd i64, data string` | `bool` | 发起 `WSASend`，数据复制到请求缓冲直到完成（已实现；Windows 真实路径目标平台未验证；非 Windows 为 `ENOSYS` 桩） |
| `os.iocp_overlapped_accept` | `iocp i64, listen_fd i64` | `bool` | 经 `AcceptEx` 发起异步接受，完成时返回新连接 fd 句柄（已实现；Windows 真实路径目标平台未验证；非 Windows 为 `ENOSYS` 桩） |
| `os.iocp_overlapped_connect` | `iocp i64, fd i64, ip string, port u32` | `bool` | 经 `ConnectEx` 发起异步连接（已实现；Windows 真实路径目标平台未验证；非 Windows 为 `ENOSYS` 桩） |
| `os.iocp_event_fd` | `i u64` | `i64` | 读取最近一次等待第 `i` 项完成收获的新连接 fd（仅成功 accept 非零，其余/越界返回 `0`；已实现；Windows 真实路径目标平台未验证） |
| `os.iocp_recv_data` | `i u64` | `string` | 读取第 `i` 项 recv 完成数据（长度 `iocp_event_bytes(i)`；下次 `iocp_wait` 释放；已实现；Windows 真实路径目标平台未验证） |

## 7. Provider 选择与回退契约

配置文件格式示例（计划保持现有解析器行为，不新增语法）：

```ini
# .anlode/backends.conf
# 未列出的 provider 使用默认值；环境变量优先于本文件
async = epoll
# 在支持 io_uring 的 Linux 上可选：
# async = io_uring
```

- **配置优先级**：保持 [BACKENDS.md](BACKENDS.md) 与 `runtime/anl_backends.c` 现有规则：环境变量（`ANLANG_ASYNC_BACKEND`）> 配置文件 > 内置默认；配置文件查找顺序为 `ANLANG_BACKENDS_FILE`、`.anlode/backends.conf`、`anlang.backends.conf`，按行解析 `key = value`，`#` 起注释，未知键忽略，重复键后值覆盖前值，超长行截断不崩溃。配置在首次查询时惰性加载一次。
- **`async` 合法取值**：`epoll`、`io_uring`、`kqueue`、`iocp`。内置默认在 Linux 上为 `epoll`（与当前代码一致）；Linux 上可选 `io_uring` provider。`kqueue`（BSD/macOS）与 `iocp`（Windows）运行时原语已实现并有编译守卫，但 `std.async` 的 `kqueue`/`iocp` provider 尚未接入：在 Linux 或不支持平台上选择 `kqueue`/`iocp` 时 `std.async.new` 返回 `0` 并设 `errno = ENOSYS`，不得静默成功，也不自动回退到 `epoll`。非 Linux 平台的默认解析在对应 provider 接入前同样不得让 `std.async.new` 静默成功——它返回 `0` 并设 `errno = ENOSYS`。
- **强制约束：Linux 现有 epoll 用户零变化**：未设置 `ANLANG_ASYNC_BACKEND` 且配置文件未指定 `async` 时，Linux 上选中 `epoll`，走与当前完全相同的 `epoll_create1`/`epoll_ctl`/`epoll_wait` 与 timerfd 代码路径；`os.epoll_*` 内建永远不受 `async` 配置影响。
- **未知/不可用 provider 显式失败，不静默回退**：
  - 配置值不在合法集合（例如 `async = foo`）时，`std.async.new()` 返回 `0` 且 `errno = EINVAL`；底层如 `os.async_loop_create` 返回 `-1` 并设 `errno = EINVAL`。
  - 配置合法但当前平台/内核不可用（Linux 选 `io_uring` 但内核返回 `ENOSYS`/`EPERM`；Linux 或任何未接入平台选 `kqueue`/`iocp`，目前 `std.async` 仅接入了 `epoll` 与 Linux `io_uring` provider；BSD 选 `epoll` 等）时，`std.async.new()` 返回 `0` 且 `errno` 为对应底层错误（非平台实现或尚未接入的 provider 为 `ENOSYS`）。
  - 设计上不自动回退到 `epoll`，因为静默回退会掩盖配置错误并改变性能/语义预期；如未来需要 fallback，必须作为显式可选配置或独立 API 引入并单独立项、同步文档与测试。
  - 配置加载本身遵循现有 fail-safe：格式错误行忽略，未知 provider 键在 `std.backend.selected` 返回空串（由 `tests/provider_conformance.py` 约束）。
- **可观测性**：`std.backend.selected("async")` 原样返回配置解析后的字符串（即使是不支持的名字），`std.backend.is("async", name)` 对四个合法名做精确字符串比较；因此用户可区分“配置为 io_uring 但当前平台不支持”与“未配置”。现有 `std.backend` 文档注释中列出 provider 名称的列表在实现阶段同步补充 `async`（注意与 `anlang/docs/STDLIB.md` 的同步门禁）。
- **测试契约**：`tests/provider_conformance.py` 后续阶段增加 `async` 配置用例：默认 Linux 为 `epoll`；`ANLANG_ASYNC_BACKEND=io_uring` 在 Linux 内核不支持时返回 `0` 且 `errno=ENOSYS`（或成功创建并执行冒烟）；`kqueue`/`iocp` 在 Linux 返回 `0` 且 `errno=ENOSYS`；未知值 `foo` 返回 `0` 且 `errno=EINVAL`；环境变量覆盖配置文件。

### 7.1 Provider × 能力冻结矩阵（1.0）

进程级 provider 选择保持 `env > .anlode/backends.conf > 默认`；未知名字显式 `EINVAL`，已知但未实现/平台不支持显式 `ENOSYS`，禁止静默回退。下表冻结 1.0 已验证子集、明确拒绝项与 post-1.0 项：

| Provider 键 | 1.0 已验证子集 | 明确拒绝 / 失败契约 | post-1.0 或非目标 | 测试门禁 |
|---|---|---|---|---|
| `json` | `native` 纯 AnLang SIMD DOM/校验 | 未知名字不影响显式 API 失败返回 | 社区 provider | `make provider-test` |
| `crypto` | `openssl`（Linux dlopen）与 `mbedtls` vendored 子集：SHA/HMAC/PBKDF2/CSPRNG/AES-GCM/ChaCha20-Poly1305/Ed25519/X25519 | 缺符号/未知后端显式失败（未知名字 `errno=EINVAL`，provider 相关 API 返回 fallback/空串/`0`/`false`，不得静默回退 OpenSSL；纯 `ct_equal`/PEM 不受 provider 影响）；不声明 FIPS/侧信道认证 | RSA/ECDSA、私钥/X.509 签发、密钥生命周期、硬件密钥 | `make crypto-safe-test`、`make crypto-sign-test`、`make provider-conformance-test` |
| `regex` / `zlib` | `posix` POSIX ERE（`compile_result`/`match_span`/`matches_span` 显式 errno 结果与字节区间）；`zlib` system libz（`*_result` 显式 errno 结果，合法空输出与失败可区分）；legacy 哨兵保留并设置 errno | 保留未实现 provider（regex `pcre2`/`native`、zlib `miniz`）返回 `ENOSYS`，未知名字返回 `EINVAL`，不回退；Windows `regex` 返回 `ENOSYS`；压缩流/参数 `EINVAL`、超 `max_out` `EFBIG`、分配 `ENOMEM` | pcre2、miniz | `make regex-test`、`make zlib-test`、`make provider-conformance-test` |
| `tls` | Linux `openssl` 阻塞与 caller-driven memory-BIO 逐步子集（X.509 解析/校验、SNI/ALPN/mTLS/session） | `mbedtls` 为保留名：TLS/X.509 显式失败 `errno=ENOSYS`、`tls.last_error()==2`（`runtime_unavailable`）；未知名字 `errno=EINVAL` 且 `last_error()==2`；不得回退 OpenSSL；Windows 全部 TLS/X.509 `ENOSYS` | mbedTLS TLS、TLS-over-loop 自动驱动、OCSP/CRL/CT、跨线程 TLS 句柄 | `make tls-test`、`make tls-next-test`、`make tls-server-suite-test`、`make provider-conformance-test` |
| `map`/`set`/`vec` | `native` 开放寻址容器 | 越界/伪造句柄按 API 哨兵失败 | 第三方容器 provider | `make map-test`、`make set-test`、`make vec-test` |
| `net` | `posix` TCP/UDP/Unix 阻塞与 `anio` TCP 委托（`anio_tcp`/`anio_op_tcp`，IPv4） | 未知 `net`/`async` 使 TCP 显式失败（`EINVAL`，保留名 `ENOSYS`，`net=anio` 时仍校验 `async`）；UDP/Unix 仅 `posix` | async UDP/Unix、async DNS、全 provider 化 | `make provider-test`、`make net-anio-test`、`make provider-conformance-test` |
| `async` | Linux `epoll`（默认）、Linux `io_uring`（显式选择，内核不可用显式 skip/`ENOSYS`）、`anio` 纯 AnLang epoll loop；单线程 loop、水平触发、事件位 `1=read`/`2=write`、跨线程仅 `wake`/`stop` 句柄 | `kqueue`/`iocp` 保留名返回 `ENOSYS`；未知名字 `EINVAL`；无静默回退；同一存活句柄重复 `add` 在 `epoll`/`io_uring`/`anio` 统一 `false`+`errno=EEXIST` 且保留原注册；未注册/重复 `remove` 返回 `false`+`ENOENT`；关闭已注册句柄在下一次 loop `add`/`wait` 时丢弃其注册（`io_uring` 不残留陈旧 poll 或误报 `EEXIST`） | `kqueue`/IOCP `std.async` provider、跨线程 I/O 与 loop 共享、抢占取消、`async/await`、io_uring async file、zero-copy async span/iov | `make provider-conformance-test`、`make async-provider-test`、`make async-anio-test` |
| `coro` | `native` 无栈状态机与编译期协程 lower | 非 Copy 标量/不支持模式稳定 `E_UNSUPPORTED` | 编译器 lowering 替代 provider、`async/await`、跨线程 resume | `make coro-test`、`make coro-typed-test`、`make coro-sched-test` |

**1.0 明确拒绝 / post-1.0 清单**：`async/await`、跨线程 coroutine resume、聚合/指针槽位、抢占取消运行中的阻塞 syscall、跨线程共享 I/O 句柄、`std.tls` 的 mbedTLS/自动事件循环驱动/OCSP/CRL/CT、`kqueue`/IOCP `std.async` provider 与非 Linux 真实平台路径、`io_uring` async file、zero-copy async span/iov、async DNS/UDP/Unix 全 provider 化、per-instance provider 注入。


## 8. 解释器与原生后端策略、Sanitizer 期望

- **解释器（确定性模型）**：
  - `std.async` 的高层 API 在解释器中继续由确定性事件模型实现：时间推进由虚拟时钟驱动，`timer_*` 到期顺序确定，就绪事件按注册/触发顺序返回，`ready_handle`/`ready_events` 结果与原生 epoll 路径一致（现有 `tests/async_timer_smoke.py` 已是双后端比对模式）。
  - `async` provider 选择在解释器中同样读取 `ANLANG_ASYNC_BACKEND`/配置文件：合法名字（含 `io_uring`/`kqueue`/`iocp`）在解释器中使用同一确定性事件模型模拟其逻辑语义（至少支持 loop 创建、注册、timer、wait 与超时语义），使跨平台 provider 的 `std.async` 逻辑可在 Linux 解释器上测试；未知名字与原生后端一样显式失败（`EINVAL`），不可用的平台组合是否失败取决于目标平台模拟信息（解释器沿用宿主平台能力，例如 Linux 上 `epoll`/`io_uring` 可用，`kqueue`/`iocp` 返回 `ENOSYS` 失败）。这是设计取舍：逻辑语义用确定性模型测试，平台底层原语不可模拟。
  - 原始平台内建（`os.io_uring_*`、`os.kqueue_*`、`os.iocp_*`）是原生层薄封装，解释器不模拟真实内核环形缓冲或句柄语义：调用返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`，与当前非 Linux 平台桩一致；仅纯常量函数（事件掩码、filter 常量等）与编译期布局内建（`sizeof`/`alignof`/`offsetof`）返回确定值。文档与测试明确标注这类函数只在原生后端可用。
- **原生后端测试**：
  - Linux 上 `epoll` 路径做完整运行测试（解释器与原生双后端比对）。
  - `io_uring` 测试（计划 `tests/io_uring_smoke.py`）先探测运行时支持（尝试 `io_uring_setup` 后立即关闭），探测成功则执行 ring 创建、nop、timeout、read/write、poll 等真实操作并断言；返回 `ENOSYS`/`EPERM` 时打印明确的跳过原因并返回成功但记录 skip（CI 日志可见），不得静默通过。原生与解释器在 `std.async` 层做双后端一致性比对；原始 ring 内建只做原生测试。
  - `kqueue`/`iocp` 在 Linux CI 上验证：非目标分支桩返回 `ENOSYS`（`make kqueue-stub-test`、`make iocp-stub-test`、`make iocp-overlapped-stub-test`、`make win-iocp-test`），`make kqueue-compile-guard` 用 `clang -fsyntax-only` 对守卫关闭时的桩分支做编译检查（纯本地宏定义组合，不交叉编译完整二进制）。macOS/BSD/Windows 真实运行测试与真实路径 CI runner 仍为待办/未验证：当前 CI 未接入 `runs-on: macos-*`/`windows-*` job，不声称目标平台真实路径已验证。
- **Sanitizer / ASan / UBSan 期望**：
  - `make sanitize`（ASan + UBSan）必须覆盖 Linux 上新增的 `io_uring` 运行时 C 代码与桩路径；测试必须零泄漏、零越界、零未定义行为。
  - 内核 `mmap` 的环内存不受 ASan 插桩保护，因此边界安全完全依赖包装层显式校验（4.2/4.5），不能把 ASan 当作环访问的防线。
  - 结构体字段访问统一使用对齐的自然访问或 `repr(C)` 字段偏移；禁止对未对齐/可变长度数据做严格别名违规的裸指针强转，避免 UBSan 对齐/别名报错。
  - 失败路径（`io_uring_setup` 成功但后续 `mmap` 失败、句柄表满、`munmap` 等）必须释放所有已分配资源；测试通过重复 create/destroy 循环和 `/proc/self/fd` 数量检查（Linux）验证无 fd 泄漏。
  - macOS 上 `kqueue` 代码在实现阶段要求通过 clang ASan；Windows 上 IOCP 代码要求通过 MSVC `/fsanitize=address` 或等价工具（若 CI 具备），不具备时在文档中明确标记未验证，不得声称已验证。

## 9. 错误与诊断语义、安全契约

- **不新增诊断码**：本设计所有静态错误继续复用 `include/anlangc/diag.h` 现有枚举（如 `E_UNSUPPORTED`）；阶段 1-5 不引入新的 `E_*`。若后续需要静态阶段拒绝（例如在非 Linux 目标上对 `os.io_uring_*` 报编译期错误而非运行时 `ENOSYS`），必须单独立项并同步更新 [VALIDATOR.md](VALIDATOR.md)、[STDLIB.md](STDLIB.md) 与同步门禁，不在本计划内。
- **运行时错误约定**（与现有 `std.os` 一致）：
  - 返回整数 fd/句柄/计数的接口失败返回 `-1`（或 `0` 表示无效句柄，如 loop/ring 创建），并设置当前线程错误值为系统/映射 errno，供 `os.errno()` 读取。
  - 返回 `bool` 的接口失败返回 `false` 并保留 `errno`；除明确文档说明不修改 `errno` 的接口（如 `pipe_write`）外，失败不吞掉 `errno`。
  - 返回字符串的接口失败返回 `""`；返回 `u32` 类型/掩码的接口失败返回 `0`。
  - 非目标平台/内核不支持统一 `ENOSYS`；非法参数 `EINVAL`；无效或陈旧句柄 `EBADF`；队列满/非阻塞资源暂不可用 `EAGAIN`；内存不足 `ENOMEM`；权限不足保留内核 `EPERM`/`EACCES`。
  - 错误码数值在 Linux/POSIX/Windows 上通过运行时映射表保持一致（Windows 映射见第 6 节）；测试断言错误值而非仅断言失败。
- **句柄有效性/世代**：所有新句柄（ring、kqueue、IOCP 端口、异步请求表项、注册对象）使用与 [CONCURRENCY.md](CONCURRENCY.md) 一致的有界句柄表 + 下标 + generation 编码，`0` 永不作为有效句柄；释放后旧句柄立即失效，重复释放返回 `false`；表满时创建返回 `0`/`-1` 并设 `errno = ENOMEM` 或 `EMFILE`，不扩容无界内存。
- **边界检查**：每次读取/写入的 `max_len` 上限 16 MiB；路径按 ptr+len 复制，拒绝内嵌 NUL（`EINVAL`）和超过 4096 字节（`ENAMETOOLONG`）；环/数组偏移、长度、索引全部做上界检查；就绪/完成缓冲固定每线程 64 项，超出时返回错误或丢弃并显式记录，不越界写入。
- **无泄漏**：每个拥有系统资源的句柄（ring 的 fd + 映射、kqueue fd、IOCP 句柄、在途请求的堆缓冲与 OVERLAPPED/kevent 内存）都有唯一显式销毁动作，销毁清理全部内部资源；测试和示例在正常与失败路径都调用销毁/关闭。
- **不暴露裸值**：安全 API 不出现 fd、指针、`OVERLAPPED*`、`kevent*` 或 mmap 地址；确需原始布局的接口必须显式处于 unsafe/FFI 边界（按 [RAW_MEMORY.md](RAW_MEMORY.md) 与 [C_FFI.md](C_FFI.md)），并单独评审，不在首批安全 API 中。

### 9.1 错误返回值约定表

| 接口返回类型 | 成功 | 失败 | 失败时 `errno`/错误值 |
|---|---|---|---|
| 句柄/loop/ring 创建（`new`、`io_uring_init`、`kqueue_create`、`iocp_create`） | 正 `i64` 句柄 | `0`（`std.async.new`）或 `-1`（原始创建内建） | 底层系统错误；不支持为 `ENOSYS`，非法配置为 `EINVAL` |
| 资源释放/注册/注销（`close`、`add`、`remove`、`destroy`） | `true` | `false` | 无效/陈旧句柄 `EBADF`，重复注册同一存活句柄 `EEXIST`，未注册/重复注销（`std.async.remove`）`ENOENT`，重复释放不改成功语义；关闭已注册 net/timer 句柄后下一次 loop `add`/`wait` 丢弃其注册 |
| 计数/字节数接口（`wait`、`read`、`write`、`submit`） | `>= 0` | `-1` | 对应内核/映射错误；超时返回 `0` |
| 查询接口（`ready_handle`、`event_*`、`errno`） | 有效值 | 约定默认值（`0`） | 越界索引返回 `0`，不修改 `errno` |
| 字符串接口（`read` 的字符串形式、`recv`） | 非空或空串（EOF） | `""` | 保留 `errno`，调用者用 `errno()` 区分 EOF 与错误 |
- **线程约定**：现有 `std.os` 就绪缓冲与 `pipe_write` 槽位为 `_Thread_local`；新后端的就绪缓冲同样线程局部。v1 规定单个 loop/ring 句柄由单线程串行使用（调用者约定，不强加隐藏锁）；句柄表本身受内部锁保护或仅在单线程路径访问，跨线程传递句柄的并发使用为未定义行为，除非后续文档明确说明。

## 10. 计划中的 `.anl` 使用示例（伪 API）

以下示例说明已实现原语的 API 形态（伪代码；实际签名以 [STDLIB.md](STDLIB.md) `std.os`/`std.async` 小节为准），语法保持现有 `.anl` 风格：

```anl
(anl 1 (module io_uring_example)
  (import "lib/std/os.anl" (only io_uring_init io_uring_prep_nop
                                 io_uring_prep_write io_uring_submit
                                 io_uring_peek io_uring_result io_uring_destroy
                                 errno))
  (import "lib/std/io.anl" (only println_i64 println_bool))

  (fn main (params) (ret u32) (effects io)
    ;; 计划：创建 64 项深的 ring 句柄
    (let ring (call io_uring_init (const u32 64)))
    (call println_bool (gt ring (const i64 0)))
    ;; 计划：提交 nop 和一次写；user_data 由运行时分配
    (let nop (call io_uring_prep_nop ring))
    (let wr (call io_uring_prep_write ring fd (const u64 1)))
    (call println_i64 (call io_uring_submit ring (const i64 2) (const i64 1000)))
    (call println_i64 (call io_uring_result ring (const u64 0)))
    (call println_i64 (call io_uring_result ring (const u64 1)))
    (call println_bool (call io_uring_destroy ring))
    (return (const u32 0))))
```

```anl
(anl 1 (module async_provider_example)
  (import "lib/std/backend.anl" (only selected is))
  (import "lib/std/async.anl" (only new add wait ready_handle ready_events
                                    timer_new timer_read timer_close close))
  (import "lib/std/io.anl" (only println_string println_bool))
  (import "lib/std/string.anl" (only println_string))

  (fn main (params) (ret u32) (effects io alloc)
    ;; 计划：配置 ANLANG_ASYNC_BACKEND=io_uring 时 selected 返回 "io_uring"
    (call println_string (call selected "async"))
    (call println_bool (call is "async" "io_uring"))
    (let lp (call new))
    (let tm (call timer_new (const i64 20) (const i64 0)))
    (call add lp tm (call read_event))
    (call println_i64 (call wait lp (const i64 1000)))
    (call println_bool (eq (call ready_handle lp (const i64 0)) tm))
    (call timer_close tm)
    (call close lp)
    (return (const u32 0))))
```

```anl
;; 计划：BSD/macOS kqueue 与 Windows IOCP 同样经 std.async 选择，
;; 直接使用原始内建时为平台专用伪 API：
;;   (call kqueue_create) / (call kqueue_add h fd filter flags fflags data token)
;;   / (call kqueue_wait h cap timeout_ms) / (call kqueue_close h)
;;   (call iocp_create concurrency) / (call iocp_associate port handle key)
;;   / (call iocp_wait port timeout_ms) / (call iocp_close port)
;; 非目标平台上这些调用返回 -1/false/0 且 (call errno) 得到 ENOSYS。
```

## 11. 分阶段实施计划

每个阶段产出可独立验收的交付物，不删除或替换现有内建，不弱化测试。

| 阶段 | 交付物 | 验收命令（在仓库根目录运行） | 状态 |
|---|---|---|---|
| 0 | 本文档与 [BACKENDS.md](BACKENDS.md) 的 `async` 行/架构条目链接 | `python3` 链接检查脚本对 `docs/OS_BACKENDS.md` 全部相对链接通过；`wc -l docs/OS_BACKENDS.md`；`grep -c '^## ' docs/OS_BACKENDS.md`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make test`；`make consistency-test`；`make sync-test` | DONE：文档链接检查通过，`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` 为 0，`make test`/`make consistency-test`/`make sync-test` 通过 |
| 1 | Linux `io_uring` 原始 ring 封装（`io_uring_init`/`prep_nop`/`prep_timeout`/`submit`/`peek`/`result`/`destroy`）与 `tests/io_uring_smoke.py`（含支持探测、显式 skip、失败路径与 fd 泄漏检查） | `make -j4`；`make test`；`make sanitize`；`python3 tests/io_uring_smoke.py`；`make sync-test` | DONE：`make io-uring-test`、`make io-uring-ring-test` 验证（Linux 主机已运行，宿主内核不支持时按测试输出显式 skip）；`make sanitize` 覆盖 |
| 2 | 补齐 `io_uring` 操作子集（read/write/accept/connect/poll/close）与 `std.async` `io_uring` provider 集成；provider 选择/未知/不可用失败用例加入 `tests/provider_conformance.py`；双后端一致性 smoke | `make -j4`；`make test`；`make sanitize`；`python3 tests/io_uring_smoke.py`；`python3 tests/async_smoke.py`；`python3 tests/async_timer_smoke.py`；`make provider-test`；`make consistency-test`；`make sync-test` | DONE：`make io-uring-ops-test`、`make io-uring-sock-test`、`make async-provider-test`、`make provider-test`、`make consistency-test` 通过 |
| 3 | `kqueue` 运行时实现（非 BSD 为 `ENOSYS` 桩）与编译守卫检查；Windows 头文件隔离不变；Linux 上跑桩测试，macOS/BSD runner 上跑真实 kqueue loop/timer/readiness smoke | `make -j4`；`make test`；`make sanitize`；`make kqueue-compile-guard`（计划新增目标，Linux 守卫桩编译）；`python3 tests/kqueue_stub_smoke.py`（计划）；macOS/BSD runner：`python3 tests/kqueue_smoke.py`（计划）；`make sync-test` | DONE（Linux 桩/编译守卫）：`make kqueue-stub-test`、`make kqueue-compile-guard` 通过；macOS/BSD 真实 loop/timer/readiness smoke 未验证（目标平台 runner 未接入） |
| 4 | IOCP + Winsock 运行时实现与非 Windows 编译桩；Windows 错误映射表测试；Windows runner 上执行 loop/socket smoke | `make -j4`（Linux 桩编译）；`make test`；`make sanitize`；`make kqueue-compile-guard`；`python3 tests/iocp_stub_smoke.py`（计划，Linux）；`make win-iocp-test`；Windows runner：`python3 tests/iocp_smoke.py`（计划）；`make sync-test` | DONE（Linux 桩/编译守卫）：`make iocp-stub-test`、`make iocp-overlapped-stub-test`、`make win-iocp-test`、`make kqueue-compile-guard` 通过；Windows 真实 loop/socket smoke 未验证（目标平台 runner 未接入） |
| 5 | 文档与 CI 集成：更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持字节一致）的 `std.os`/`std.async` 章节、[BACKENDS.md](BACKENDS.md) 的 provider 表状态列、`scripts/check_sync.py` 期望、MCP 资源/技能描述与 CI 平台矩阵 | `diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make test`；`make sanitize`；`make debug-test`；`make mcp-test`；`make sync-test`；`make provider-test`；`make consistency-test`；`node editors/vscode/test/extension_smoke.js`；`node editors/vscode/test/dap_smoke.js`；`make bench` | DONE（本次变更）：`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` 为 0，`make test`/`make sanitize`/`make debug-test`/`make mcp-test`/`make sync-test`/`make provider-test`/`make consistency-test`/`make async-provider-test`/`make os-zero-copy-test`/`make kqueue-compile-guard` 与扩展/DAP smoke 通过；CI 仅新增 Linux `make kqueue-compile-guard` 步骤，macOS/Windows 真实路径 runner 仍待办/未验证 |

状态说明：阶段 0–5 均已交付；macOS/BSD/Windows 真实路径 CI runner（`runs-on: macos-*`/`runs-on: windows-*`）仍未接入，相关真实 smoke 标记为“未验证”（见第 8 节与第 11 节）。当前 CI 只在 Linux 上运行桩测试与 `make kqueue-compile-guard`，不声称 macOS/BSD/Windows 真实路径已验证。

每阶段遵守仓库规则：新增测试不得放宽既有断言；同步门禁在每个触及文档/契约的阶段保持绿色；平台无法执行的检查在报告中标记 `not verified` 并给出原因。

阶段间依赖与风险控制：

- 阶段 1 先只做 nop/timeout 与环生命周期，检验 `io_uring_setup` 校验、映射、句柄表、背压与销毁路径，避免把网络/文件语义混入底层调试。
- 阶段 2 的 `std.async` provider 集成必须在与 `epoll` 相同的 `tests/async_smoke.py`、`tests/async_timer_smoke.py` 场景下双后端输出一致后才能扩大 API 面。
- 阶段 3/4 的平台代码在 Linux 上以守卫关闭的桩形式编译和测试；任何需要 `windows.h`/`kqueue` 头文件才能真正编译验证的改动，在目标平台 runner 接入前都标记为“仅桩验证，目标平台未验证”，不声称已通过平台测试。
- 阶段 5 触及 `docs/STDLIB.md` 时必须同步修改 `anlang/docs/STDLIB.md` 并保持字节一致；触及 MCP 工具/资源或技能描述时同步更新 `mcp/anlang_mcp.py`、`.claude/skills/` 与 `scripts/check_sync.py` 期望，遵循仓库同步规则。

## 12. 非目标与开放问题

非目标（v1 不做）：

- 不在运行时链接 `liburing`、`libkqueue` 或第三方异步库；不引入新外部依赖。
- 不把现有 `os.epoll_*`、`os.eventfd_*` 等内建替换为 FFI 实现，也不改变其签名、返回值和 `errno` 语义。
- 不实现跨平台的统一高级异步任务运行时、线程池或 `async`/`await` 语法（见 [CONCURRENCY.md](CONCURRENCY.md) 与 [STDLIB.md](STDLIB.md) 的协程/线程范围）。
- 不启用 `io_uring` SQPOLL、registered buffers/files 或 multishot 操作（预留 `io_uring_register` 入口给后续阶段）。
- 不在安全 API 中暴露 fd、`struct kevent`、`OVERLAPPED` 或 mmap 环内存指针；不安全布局表面若需要，必须另行通过 [RAW_MEMORY.md](RAW_MEMORY.md) 的 unsafe/FFI 设计评审。
- 不新增诊断码枚举，不在编译期按目标平台拒绝新内建（统一运行时 `ENOSYS`，除非后续单独立项）。

开放设计问题（需维护者确认，不阻塞本设计文档提交）：

1. 非 Linux 默认 `async` 值：当前 `runtime/anl_backends.c` 所有平台默认字符串都是 `epoll`。是否在实现 kqueue/IOCP 时把默认值改为按编译目标平台解析，还是要求用户在非 Linux 上显式设置 `ANLANG_ASYNC_BACKEND`？本文倾向平台化默认，但需同步 `std.backend.selected("async")` 文档与 provider 一致性测试期望。
2. `std.backend.selected("async")` 对非法配置值是否应原样返回（本文选择原样返回以便观测）还是规范化为空串？现有 `provider_conformance.py` 对未知 provider 键期望空串，但 `async` 是已知键、非法值属于不同情形。
3. `os.io_uring_prep_write` 等涉及调用者缓冲区生命周期的首个安全 API：首批是否只提供同步提交并等待完成的阻塞风格包装，纯异步接口延后到有显式缓冲句柄设计之后？本文默认采用同步等待包装。
4. 解释器是否应模拟 `kqueue`/`iocp` provider 的 loop 逻辑（本文建议模拟 `std.async` 逻辑语义但不对原始内建返回成功），还是仅允许宿主平台原生可用的 provider？
5. Windows 上 `std.os` 现有 `errno` 返回值如何与 Windows CI 测试断言兼容：是否新增一组跨平台稳定错误常量函数（如 `e_again()` 等），还是继续依赖 `errno.h` 值在 POSIX/Windows 的映射表？本文暂按映射表，新增常量函数需同步 `STDLIB.md` 与 sync 门禁。
6. `kqueue`/IOCP 真实 CI runner 的平台矩阵与可用性：Windows runner 是否允许运行网络 loopback smoke，macOS runner 是否允许 kqueue timer/readiness smoke；不可用时如何在报告中区分“未验证”和“通过”。
