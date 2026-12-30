# 线程与同步原语设计 v0.1

- 状态：v1 已实现（`std.sync` / `std.thread` 与 `sync.*`/`thread.*` 内建；解释器与原生后端双后端覆盖）
- 日期：2026-12-21
- 依赖：[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[一等函数值设计](FUNCTION_VALUES.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[C 互操作与动态库](C_FFI.md)
- 实现入口：`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`runtime/anl_sync_runtime.c`、`runtime/anl_thread_runtime.c`、`anlang/lib/std/sync.anl`、`anlang/lib/std/thread.anl`

相关文档：[String 与运行时内存策略](MEMORY.md)、[一等函数值设计](FUNCTION_VALUES.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[C 互操作与动态库](C_FFI.md)

当前代码库已经实现 `std.sync`（原子操作、互斥锁、条件变量、线程标识与线程局部存储钩子）和 `std.thread`（基于静态函数值的 `spawn`/`join`）：效果集合在 `io`、`alloc`、`abort`、`task` 中包含 `task`，Core IR 提供 `sync.*`/`thread.*` 内建，参考解释器采用同步确定性模型，原生后端调用 `runtime/anl_sync_runtime.c`、`runtime/anl_thread_runtime.c`（pthread / MinGW winpthreads）。本文保留 v1 冻结语义与安全边界作为规范，标记为**本设计新增**的语法、内建原语、Core 指令和运行时辅助现为现行实现范围；不在 v1 范围的扩展见第 12 节。所有错误码复用 `include/anlangc/diag.h` 现有枚举，本设计不新增错误码。

本文使用以下术语：

- **句柄**：公开 API 中表示原子对象、互斥锁、条件变量或线程的 `i64` 值。有效句柄为正整数，0 表示创建失败或无效；底层由有界句柄表管理并带世代校验。
- **工作函数值**：传给 `thread.spawn` 的语言函数值，类型为 `(fn (params u64) (ret u64) (effects E...))`，由 `(fnref NAME)` 产生，无捕获。
- **Ordering**：内存序常量，取值 `0..4`，依次对应 relaxed、acquire、release、acq_rel、seq_cst。
- **同步内建**：Core IR 中 `sync.*` 与 `thread.*` 命名空间的编译器原语，由 `std.sync`/`std.thread` 的纯 AnLang 包装函数调用。

## 1. 范围

v1 提供以下并发原语：

1. 基于不透明句柄的 `u32`/`u64` 原子操作：新建/释放、load、store、add、sub、cas，支持五种内存序。
2. 基于不透明句柄的非递归互斥锁：`lock`、`try_lock`、`unlock`、`free`，记录锁拥有者线程。
3. 基于不透明句柄的条件变量：`wait`（要求持有对应互斥锁）、`signal`、`broadcast`、`free`。
4. 线程标识 `thread_id()` 与 64 槽线程局部存储钩子 `tls_get`/`tls_set`。
5. `std.thread` 的 `spawn`/`join`：把一个静态函数值在新线程上执行，参数和返回值均为 `u64`；配套四个按工作函数效果集合区分的 `spawn` 包装名。
6. 不安全边界上的原始内存原子操作（可选启用，依赖 [RAW_MEMORY.md](RAW_MEMORY.md) 第 5 项），用于对 `(rawptr u64)`/`(rawptr u32)` 做原子读写。

v1 **不支持**以下内容：

- `async`/`await` 语法、协程调度器与抢占式运行时。
- 工作窃取线程池、动态任务队列、通道/队列（channel/queue）、actor 模型、取消令牌、作用域线程（structured concurrency）语法。
- 超越本文内存模型的“数据竞争自由”静态证明；语言不自动把普通变量变成原子变量，也不检测所有数据竞争。
- 在安全代码中提供隐藏 `unsafe` 语义的同步原语：安全句柄 API 不要求 `unsafe`，但其正确性契约（例如锁配对、条件变量属性）由运行时和文档明确，原始内存原子操作必须显式 `unsafe`。
- 动态线程创建中的闭包捕获：工作函数只能通过唯一 `u64` 实参接收数据（函数值无捕获，见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)）。
- 跨平台线程实现：原生后端使用 pthread API（Linux glibc 与 Windows MinGW winpthreads 均可用；Windows 平台无关套件 `win_suite` 的 `threads` 程序已在 Windows 10 VM 验证，见 [WINDOWS.md](WINDOWS.md)），参考解释器保持确定性同步执行模型；macOS 等其它平台尚未在本仓库 CI 验证。

## 2. 内存模型与共享规则

### 2.1 可以跨线程的值

- **Copy 标量**：`bool`、整数和浮点标量可以按值复制到新线程。`thread.spawn` 只提供单个 `u64` 实参，其他标量需由调用者打包或通过共享句柄间接传递。
- **函数值**：`(fn (params u64) (ret u64) (effects E...))` 是指向静态代码的 Copy 值，可安全跨线程传递；它是 `spawn` 的目标。
- **不透明同步句柄**：`std.sync`/`std.thread` 的 `i64` 句柄是 Copy 值，可在任意线程间传递并作为工作函数的 `u64` 实参经 `(cast wrap u64 h)` / `(cast wrap i64 arg)` 往返。句柄指向的对象由进程级句柄表拥有，跨线程使用同一句柄访问同一对象。
- **`(shared T)`**：可以跨线程共享，但共享本身不提供原子性。读取不可变载荷可以在线程间同时进行；任何可变访问仍必须通过 `std.sync` 的原子句柄或由互斥锁保护的原始内存完成。`(shared T)` 中不允许包含原始指针（沿用 [RAW_MEMORY.md](RAW_MEMORY.md) 的共享字段限制）。
- **原始指针**：来自 [RAW_MEMORY.md](RAW_MEMORY.md) 的 `(rawptr T)`/`(rawptr-mut T)` 可跨线程传递，但仅表示一个地址；其指向内存必须存活且并发访问必须无数据竞争（使用原子操作或互斥锁）。原始指针不携带线程所有权或生命周期检查，属于不安全契约。
- **`string`**：不可变 `string` 是 Copy 值，底层缓冲区位于进程生命周期字符串 arena（见 [MEMORY.md](MEMORY.md)），可在多线程间只读共享。原生后端生成的字符串 arena 分配路径（`anl_alloc_or_abort` / `anl_str_free_tracked`）、`bytes` 活跃句柄链表和字符串 pin 空闲链表已用内部原子自旋锁（`@anl_str_lock`）保护，保证工作函数调用字符串构造/连接、`bytes`/`vec`/`strbuf` 分配释放以及 `str.pin`/`str.unpin` 时线程安全；`malloc`/`free` 在锁外执行。`str.pin` 返回的 `i64` 引用 id 可在 join 前经 `(cast wrap u64 ...)` / `(cast wrap i64 ...)` 传给工作线程只读 `str.pinned`，`unpin` 后不得再使用；非正 id 的 `pinned` 返回空串、`unpin` 为安全无操作，解释器与原生后端一致。模块使用 `thread.spawn`/`thread.join` 时，原生生成的 `main` 在返回前先调用内部运行时 `anl_thread_drain()` 阻塞 join 所有残留工作线程，再按 [MEMORY.md](MEMORY.md) 执行 `anl_str_cleanup()`；清理会在锁内摘链再在锁外释放，因此不会在仍有线程使用 arena 字符串时提前释放。C ABI `--shared`/`--static` 库与 `--anl-shared` `.anl.so` 没有生成的 `main`，因此字符串 arena 保持进程生命周期语义，宿主需在退出/卸载前自行 join 或停止所有并发线程且不要在仍有 arena 分配时卸载库。
- **运行时共享状态（Issue #21 审计）**：除字符串 arena 外，`runtime/anl_backends.c` 的 provider 配置缓存、`runtime/anl_crypto_runtime.c` 与 `runtime/anl_tls_runtime.c` 的 OpenSSL 懒加载使用 `pthread_once`；`runtime/anl_process_runtime.c` 的进程结果/子进程句柄表与 `runtime/anl_os_runtime.c` 的 Linux io_uring 环表使用 `pthread_mutex_t`；`runtime/anl_async_runtime.c` 的 loop/timer 存活表为 `_Thread_local`（解释器附加逻辑线程作用域校验），而跨线程 wake 句柄表为进程级有界 256 槽表并使用内部 `pthread_mutex_t`（`g_async_wake_lock`）保护；`runtime/anl_coro_runtime.c` 的活动句柄链表为 `_Thread_local`，进程级 owned coroutine string 缓冲链表及一次性 `atexit` 注册分别由内部 `pthread_mutex_t` 与 `pthread_once` 保护；`runtime/anl_net_runtime.c` 与 `runtime/anl_tls_runtime.c` 的活动句柄链表为 `_Thread_local`；`runtime/anl_sync_runtime.c`、`runtime/anl_thread_runtime.c` 与 `runtime/anl_module_runtime.c` 句柄表已有内部锁；`runtime/anl_parse_runtime.c`、`runtime/anl_regex_runtime.c`、`runtime/anl_zlib_runtime.c`、`runtime/anl_fs_runtime.c` 与 `runtime/anl_time_runtime.c` 无进程级可变全局状态。同一有状态句柄（`bytes`、容器、io_uring/kqueue/IOCP 等）仍由调用方独占或外部同步；Windows/BSD 编译守卫的平台句柄表保持平台事件循环/外部同步契约。

### 2.2 禁止跨线程的值

- **唯一所有权 `own T`**：`own` 值不可复制、不可共享；不能作为工作函数参数或返回值，也不能放入另一个线程可见的共享位置。需要跨线程移交资源时，把资源包装为不透明 `i64` 句柄并显式规定所有权的线程归属。
- **区域引用/借用**：`(ref r T)`、`(ref-mut r T)`、切片和任何绑定到区域 `r` 的贷款不得跨线程；`thread.spawn` 只接受 `u64`，推动不了区域引用的逃逸检查。需要在线程间共享数据时使用堆上句柄或原始指针共享契约。
- **栈位置与帧来源原始指针**：局部变量地址、参数地址以及 `addr` 产生的帧来源原始指针不能传入新线程；被调线程可能在父帧返回后访问它。RAW_MEMORY 的逃逸规则继续适用，跨线程保存帧来源指针属于未定义行为。
- **非 Copy 聚合/句柄载荷**：含 `own`、引用或区域标记的聚合不可作为 `u64` 实参传递；编译器检查 `spawn` 的实参类型必须精确为 `u64`。

### 2.3 线程生命周期与约束

- 新线程在 `spawn` 成功返回后即拥有独立帧；语言不捕获调用者的局部变量，唯一输入是值传递的 `u64` 实参。
- 调用者应对每个成功 `spawn` 得到的句柄调用一次 `join`；`join` 等待线程结束、取得其 `u64` 返回值并释放线程句柄槽位。即使调用者忘记 join，模块使用 `thread.spawn`/`thread.join` 时原生生成的 `main` 在所有返回路径也会先调用内部运行时 `anl_thread_drain()`：阻塞 join 表内所有残留 `ACTIVE` worker（包括 worker 派生且未 join 的子线程，并等待并发中的 `spawn` 完成后继续），跳过调用线程自身，幂等且不暴露为公开语言 API；drain 完成后才执行 `anl_str_cleanup()`，随后进程 `atexit` 执行协程 owned-string 清理。线程运行时析构函数同样调用 `anl_thread_drain()` 作为 C ABI 库/动态库宿主进程退出的兜底；解释器 `thread.spawn` 仍同步执行。未 join 句柄的 worker 返回值仍不可取回；C ABI 库没有生成 `main`，宿主应在卸载/退出前停止线程。
- **1.0 线程私有可变状态与退出顺序契约**：除 `std.sync` 原子/锁/条件变量/TLS 句柄、跨线程只读不可变 `string` 与 `std.async` wake 句柄外，运行时/标准库的有状态句柄（`coro.*`、`std.sched`、async loop/timer、`bytes`/容器/文件/网络/进程句柄等）按线程私有或调用方独占解释；跨线程共享必须由调用方外部同步，1.0 不提供通用线程安全承诺，也不检测所有数据竞争。退出顺序固定为：生成 `main` 返回 -> `anl_thread_drain()` -> `anl_str_cleanup()` -> 进程 `atexit` 协程字符串清理 -> 运行时析构；`--shared`/`--static`/`.anl.so` 无生成 `main`，仍由宿主保证停止所有并发调用。`make thread-exit-test`（`tests/thread_exit_smoke.py`，输出 `THREAD_EXIT_OK`）覆盖该退出顺序、并发协程字符串、重复清理/`atexit`、嵌套与自跳过 drain、析构兜底及 ASan/UBSan/LSan；TSan 仅在工具链探针成功时运行。
- 线程句柄表有界（默认 256 个存活句柄）；耗尽时 `spawn` 返回 0，不创建线程。
- 工作函数中的 `abort`/运行时陷阱只终止该线程进程（pthread 进程范围内）还是仅线程取决于运行时策略：v1 规定工作函数内触发运行时陷阱或 `abort` 直接以非零状态终止整个进程，不尝试展开或隔离，保证不会留下半销毁状态。

### 2.4 线程标识与线程局部存储

- `thread_id() -> u64`：返回当前线程标识。主线程恒为 1；每次成功 `spawn` 按调用顺序分配从 2 开始单调递增的标识，进程内不复用。解释器和原生后端使用相同分配规则，便于确定性测试。
- `std.sync` 提供 64 个固定槽位（0..63）的线程局部 `u64` 存储：`tls_get(slot u32) -> u64`、`tls_set(slot u32, value u64) -> bool`。每个线程（含主线程）独立初始化槽位为 0；新线程不继承创建者的槽值。槽位越界时 `tls_get` 返回 0，`tls_set` 返回 `false`。线程局部存储在原生后端用 `_Thread_local u64 slots[64]` 实现（附加于运行时线程控制块），解释器在主/伪线程上下文结构体中维护独立数组。

### 2.5 内存模型

- 原子句柄操作遵循 C11/LLVM 原子语义；五种内存序与 `memory_order_relaxed/acquire/release/acq_rel/seq_cst` 一一对应。非原子内存并发读写同一位置且至少一个写是数据竞争，属于未定义行为，由调用者负责。
- 互斥锁的 `lock`/`unlock` 自带 acquire/release 同步语义；条件变量的 `wait` 解除互斥锁并阻塞、被唤醒后重新获取互斥锁；`signal`/`broadcast` 不要求调用者持有互斥锁，但推荐在锁内调用以避免丢失唤醒。
- 原始内存原子操作（`sync.raw_*`）在 [RAW_MEMORY.md](RAW_MEMORY.md) 的平坦地址模型上工作，要求地址非空且按操作宽度对齐（`u64` 对齐 8，`u32` 对齐 4）；解释器对空/未对齐/越界访问按 RAW_MEMORY 的运行时陷阱分类报错，原生后端为 UB。
- 句柄表查找本身在内部互斥保护下完成，保证并发调用同一个句柄执行原子/锁操作不会因表结构访问产生数据竞争。

## 3. 类型与语法

### 3.1 句柄表示选择

v1 的所有公共句柄统一使用 `i64`，与 `std.async`（loop/timer 句柄）、`std.coro`、`std.strmap` 的约定一致：

- 句柄是 Copy 值，因此可以存入局部变量、传给工作函数（经 `u64` 实参）并在多线程间共享同一个对象。
- `0` 保留为无效/创建失败；正句柄编码表下标和世代号，`free`/`join` 后旧句柄的所有副本立即失效，后续操作返回文档规定的失败值而不是访问已释放内存（防 use-after-free 和 ABA）。
- 不使用命名字符串或结构体包装句柄，避免标准库函数签名与既有 `std.os`/`std.async`/`std.coro` 风格分裂；非 Copy 语义在逻辑层由句柄表和释放规则约束（见 3.4），而不改变类型系统的 Copy 分类。
- 编译器新增的语言类型只有既有类型：`i64`、`u64`、`u32`、`bool`、函数值类型 `(fn ...)` 以及依赖 RAW_MEMORY 的 `(rawptr T)`；不引入新的顶层语法或新类型构造器。

### 3.2 `std.sync` 接口（纯 AnLang 包装）

每个函数都是 `anlang/lib/std/sync.anl` 中的薄包装，直接调用同签名的 `sync.*` 内建原语。下列签名使用当前 `.anl` 语法，效果按 `io alloc abort task` 规范顺序书写。

| 函数 | 签名（参数 / 返回 / 效果） | 语义 |
|---|---|---|
| `order_relaxed` | `() -> u32` / `(effects)` | 返回 0 |
| `order_acquire` | `() -> u32` / `(effects)` | 返回 1 |
| `order_release` | `() -> u32` / `(effects)` | 返回 2 |
| `order_acq_rel` | `() -> u32` / `(effects)` | 返回 3 |
| `order_seq_cst` | `() -> u32` / `(effects)` | 返回 4 |
| `atomic_new_u64` | `(v u64) -> i64` / `(effects alloc task)` | 创建初值为 `v` 的原子，失败返回 0 |
| `atomic_new_u32` | `(v u32) -> i64` / `(effects alloc task)` | 创建初值为 `v` 的原子，失败返回 0 |
| `atomic_free` | `(h i64) -> bool` / `(effects alloc task)` | 释放句柄；无效/已释放返回 `false` |
| `atomic_load_u64` | `(h i64, order u32) -> u64` / `(effects task)` | 原子读取 |
| `atomic_store_u64` | `(h i64, v u64, order u32) -> bool` / `(effects task)` | 原子写入；失败返回 `false` |
| `atomic_add_u64` | `(h i64, delta u64, order u32) -> u64` / `(effects task)` | 原子加，返回旧值；失败返回 0 |
| `atomic_sub_u64` | `(h i64, delta u64, order u32) -> u64` / `(effects task)` | 原子减，返回旧值；失败返回 0 |
| `atomic_cas_u64` | `(h i64, expected u64, desired u64, order u32) -> bool` / `(effects task)` | 相等则交换，返回是否成功；需要旧值的重试循环可先 load 后 cas |
| `atomic_load_u32` / `atomic_store_u32` / `atomic_add_u32` / `atomic_sub_u32` / `atomic_cas_u32` | 同 u64 形式，值宽为 `u32` | `u32` 原子操作，add/sub 按 `u32` 回绕 |
| `mutex_new` | `() -> i64` / `(effects alloc task)` | 创建未解锁互斥锁，失败返回 0 |
| `mutex_lock` | `(h i64) -> bool` / `(effects task)` | 阻塞加锁；失败或同线程重入返回 `false` |
| `mutex_try_lock` | `(h i64) -> bool` / `(effects task)` | 非阻塞加锁；已持有返回 `false` |
| `mutex_unlock` | `(h i64) -> bool` / `(effects task)` | 仅锁拥有者线程可解锁；否则 `false` |
| `mutex_free` | `(h i64) -> bool` / `(effects alloc task)` | 解锁状态下释放；加锁中/无效返回 `false` |
| `condvar_new` | `() -> i64` / `(effects alloc task)` | 创建条件变量，失败返回 0 |
| `condvar_wait` | `(cv i64, m i64) -> bool` / `(effects task)` | 调用者必须持有 `m`；释放 `m` 并阻塞，唤醒后重新加锁 |
| `condvar_signal` | `(cv i64) -> bool` / `(effects task)` | 唤醒至少一个等待者；无效句柄返回 `false` |
| `condvar_broadcast` | `(cv i64) -> bool` / `(effects task)` | 唤醒全部等待者；无效句柄返回 `false` |
| `condvar_free` | `(cv i64) -> bool` / `(effects alloc task)` | 无等待者时释放；仍有等待者/无效返回 `false` |
| `thread_id` | `() -> u64` / `(effects)` | 当前线程标识；主线程为 1 |
| `tls_get` | `(slot u32) -> u64` / `(effects task)` | 读当前线程槽位；越界返回 0 |
| `tls_set` | `(slot u32, value u64) -> bool` / `(effects task)` | 写当前线程槽位；越界返回 `false` |

可选的原始内存原子操作同样放在 `std.sync`，但全部要求 `unsafe`，并依赖 RAW_MEMORY（第 5 项）落地：

| 函数 | 签名 | 说明 |
|---|---|---|
| `raw_load_u64` / `raw_load_u32` | `(p (rawptr u64), order u32) -> u64` 等 | 对原始指针指向的对齐位置原子读；`(rawptr-mut T)` 可单向弱化 |
| `raw_store_u64` / `raw_store_u32` | `(p (rawptr-mut u64), v u64, order u32) -> unit` | 原子写 |
| `raw_add_u64` / `raw_sub_u64` | `(p (rawptr-mut u64), delta u64, order u32) -> u64` | 原子加减，返回旧值 |
| `raw_cas_u64` / `raw_cas_u32` | `(p (rawptr-mut T), expected T, desired T, order u32) -> bool` | 相等则交换 |

`Ordering` 取值必须是编译期常量 `0..4` 或运行时 `u32` 值。作为字面常量 `(const u32 N)` 且 `N > 4` 时在检查期报 `E_TYPE_INVALID`；非常量值时在运行时按第 8 节校验，越界不执行内存操作并返回失败值。标准库推荐用 `order_*` 函数组合常量。

### 3.3 `std.thread` 接口（纯 AnLang 包装）

工作函数值类型固定为 `(fn (params u64) (ret u64) (effects E...))`，其中 `E` 必须包含 `task`。由于函数值类型按效果集合精确匹配且没有隐式效果提升（见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)），`std.thread` 提供四个按效果组合区分的包装名，均调用同一个 `thread.spawn` 内建：

| 函数 | 工作函数类型 | 包装效果 |
|---|---|---|
| `spawn` | `(fn (params u64) (ret u64) (effects task))` | `(effects alloc task)` |
| `spawn_alloc` | `(fn (params u64) (ret u64) (effects alloc task))` | `(effects alloc task)` |
| `spawn_io` | `(fn (params u64) (ret u64) (effects io task))` | `(effects io alloc task)` |
| `spawn_io_alloc` | `(fn (params u64) (ret u64) (effects io alloc task))` | `(effects io alloc task)` |

- `spawn*(f, arg u64) -> i64`：创建线程执行 `f(arg)`，成功返回正整数线程句柄，表满或创建失败返回 0。包装效果同时覆盖工作函数的效果集合：调用者必须声明工作函数的全部效果加上 `task` 和 `alloc`（例如调用 `spawn_io` 的调用者需要 `io alloc task`）。
- `join(h i64) -> u64` / `(effects task)`：等待线程结束并返回工作函数的 `u64` 结果；消耗并释放句柄。未知句柄、已 join 句柄或 `h <= 0` 返回 0。
- v1 不提供 `detach`；不 join 的句柄在线程结束后仍占表项，直到进程退出或后续扩展 detach。`join` 返回 0 与工作函数真实返回 0 不可区分，需要区分的调用者自行记录句柄状态（本文不引入新的结果类型）。

### 3.4 句柄生命周期与非 Copy 语义

- **原子/互斥锁/条件变量句柄**是拥有资源的逻辑句柄：创建后只能通过对应 `*_free` 释放；显式 `(drop h)` 被拒绝，报 `E_LINEAR_DROP`（沿用不可释放值诊断）。句柄变量复制出的整数副本是共享引用，不拥有资源。
- **互斥锁句柄**在安全 API 层表现为共享能力（可传给其他线程），不是可自由复制的独占值：`mutex_free` 在锁仍被持有时返回 `false` 并保留句柄有效；锁只能由其拥有者线程 `mutex_unlock`；同一线程对非递归锁重入 `mutex_lock` 返回 `false`（不挂起），`mutex_try_lock` 返回 `false`。
- **泄漏锁**：若线程加锁后未解锁就返回，锁保持加锁状态且 `mutex_free` 拒绝释放；后续线程可能阻塞或 get `false`。运行时句柄表在该线程退出时不自动解锁，诊断由用户负责；测试可在结束时检查 `mutex_free` 成功作为泄漏守卫。
- **条件变量调用前置条件**：`condvar_wait` 要求调用线程持有 `m` 且 `cv` 有效；不满足时返回 `false` 且不阻塞。`condvar_free` 在有等待者时返回 `false`。
- **线程句柄**只能被 `join` 消耗一次；join 后旧句柄副本全部失效。

## 4. 效果与安全检查规则

### 4.1 效果归属

| 操作族 | `task` | `alloc` | `io` | `unsafe` |
|---|---|---|---|---|
| 原子新建/释放 | 必需 | 必需 | 否 | 否 |
| 原子 load/store/add/sub/cas（句柄） | 必需 | 否 | 否 | 否 |
| 互斥锁/条件变量全部操作 | 必需 | 仅 `*_new`/`*_free` | 否 | 否 |
| `thread_id` | 否 | 否 | 否 | 否 |
| `tls_get`/`tls_set` | 必需 | 否 | 否 | 否 |
| `thread.spawn` / `std.thread.spawn*` | 必需 | 必需 | 随工作函数效果 | 否 |
| `thread.join` | 必需 | 否 | 否 | 否 |
| `sync.raw_*` 原始内存原子 | 必需 | 否 | 否 | 必需 |

- 所有包装函数按上表在签名中声明效果；内建原语的原生效果由检查器固定，调用者必须声明必要效果，否则报 `E_EFFECT_MISMATCH`（沿用 V11/V12 规则）。
- `unsafe` 边界：句柄 API 不需要 `unsafe`；`sync.raw_*` 只接受 RAW_MEMORY 的原始指针，必须位于 `(unsafe ...)` 或 `(safety unsafe)` 函数内，否则报 `E_UNSAFE_CONTEXT`；`raw_*` 的指针操作仍遵循 RAW_MEMORY 的逃逸和有效类型规则。
- 同步操作不需要 `io`；代码若同时做输出/文件操作，自行声明 `io`。

### 4.2 `thread.spawn` 的类型检查

- 第一个实参必须是静态类型为 `(fn (params u64) (ret u64) (effects E...))` 的函数值；非函数值、参数个数/类型不匹配（含 `own`、引用、聚合、多参数）或返回非 `u64` 报 `E_TYPE_MISMATCH`。由于唯一参数类型是 Copy 的 `u64`，不存在把非 Copy 值传入新线程的签名。
- 工作函数的效果集合必须包含 `task`（工作函数需要使用同步原语或至少被标记为任务）；缺少 `task` 报 `E_TYPE_MISMATCH`。`fnref` 目标不得是 `(safety unsafe)` 函数或带区域参数的 Core 函数，否则按 FUNCTION_VALUES 规则报 `E_UNSUPPORTED`。
- 直接调用 `thread.spawn` 内建（Core 层）时，调用者的效果集合必须包含 `{task, alloc} ∪ E`；通过 `std.thread.spawn*` 包装调用时，包装函数声明了 `(effects ... task alloc)`，调用者按普通调用效果规则覆盖包装函数效果即可。两种路径最终都满足 V11 效果检查。
- 第二个实参必须精确为 `u64`；`i64` 句柄需显式 `(cast wrap u64 h)`，反向在工作者中用 `(cast wrap i64 arg)`。
- 互斥锁句柄不是独立的新类型，其非 Copy 逻辑约束由上述句柄表规则与 `mutex_free` 检查实现；v1 不新增类型层面的线性/仿射类型检查。

### 4.3 检查规则与诊断

- 前端 `src/text/frontend.c` 解析 `sync.*`/`thread.*` 内建调用并映射到包装函数；Core 文本解析器 `src/text/parser.c` 接受同名内建指令；检查器 `src/validate/check.c` 校验操作数类型、函数值签名、常量 Ordering 范围和结果类型；验证器 `src/validate/validate.c` 校验效果、unsafe 上下文与句柄类型规则。
- 包装函数的调用按普通 AnLang 函数调用走现有检查路径，不豁免效果或类型规则。
- 错误消息沿用 `ANL_DIAG`，包含稳定错误码、规则编号（类型 `TYPE`、效果 `V11`、unsafe `UNSAFE`）、源位置和期望/实际类型；示例：

```text
E_EFFECT_MISMATCH [V11] at 14:5: call requires effect task not allowed by function declaration (effects io)
E_TYPE_MISMATCH [TYPE] at 9:20: thread.spawn worker must be (fn (params u64) (ret u64) (effects ... task)), got (fn (params u32) (ret u64) (effects task))
E_TYPE_INVALID [TYPE] at 11:29: memory ordering constant must be in 0..4, got 5
E_UNSAFE_CONTEXT [UNSAFE] at 7:5: raw atomic operation requires unsafe context: sync.raw_load_u64
```

| 情形 | 错误码 | 阶段 |
|---|---|---|
| 调用方效果集合缺少 `task`/`alloc`/工作函数效果 | `E_EFFECT_MISMATCH` | 效果检查 V11 |
| `thread.spawn` 实参不是函数值、签名参数/返回不匹配、工作函数缺少 `task`；原子/锁操作数宽度不对（如把 u32 值传给 u64 原子） | `E_TYPE_MISMATCH` | 类型检查 |
| Ordering 字面量越出 `0..4`；内建指令形状错误（参数个数、结果使用方式）；不支持的目标平台或非法原子类型（`u8`/`i64` 等） | `E_TYPE_INVALID` / `E_UNSUPPORTED` | 类型/语法检查 |
| `sync.raw_*` 不在不安全上下文；工作函数自身为不安全函数被 `fnref` 拒绝 | `E_UNSAFE_CONTEXT` / `E_UNSUPPORTED` | 验证/检查 |
| 未知 `sync.*`/`thread.*` 内建名 | `E_UNKNOWN_NAME` | 名称解析 |
| 对句柄变量显式 `(drop h)` | `E_LINEAR_DROP` | 所有权验证（不可释放值） |

## 5. Core IR 与内建原语

### 5.1 内建原语表（本设计新增）

所有原语位于 `sync.*` / `thread.*` 命名空间，与现有 `os.*`、`coro.*`、`async.*` 内建一致；操作数均为 Core 临时值或位置读取结果，非 `unit` 结果写成 `(let %N ...)`。句柄操作数为 `i64`，Ordering 为 `u32`，值类型按名字中的宽度。

| Core 形式 | 结果类型 | 固定效果 |
|---|---|---|
| `(sync.atomic_new_u64 %v)` / `(sync.atomic_new_u32 %v)` | `i64` | `alloc task` |
| `(sync.atomic_free %h)` | `bool` | `alloc task` |
| `(sync.atomic_load_u64 %h %ord)` / `(sync.atomic_load_u32 %h %ord)` | `u64` / `u32` | `task` |
| `(sync.atomic_store_u64 %h %v %ord)` / `..._u32` | `bool` | `task` |
| `(sync.atomic_add_u64 %h %d %ord)` / `...sub...` / `...u32` | 值的宽度 | `task` |
| `(sync.atomic_cas_u64 %h %exp %des %ord)` / `...u32` | `bool` | `task` |
| `(sync.mutex_new)` / `(sync.mutex_free %h)` | `i64` / `bool` | `alloc task` |
| `(sync.mutex_lock %h)` / `try_lock` / `unlock` | `bool` | `task` |
| `(sync.condvar_new)` / `(sync.condvar_free %cv)` | `i64` / `bool` | `alloc task` |
| `(sync.condvar_wait %cv %m)` / `signal` / `broadcast` | `bool` | `task` |
| `(sync.thread_id)` | `u64` | 无 |
| `(sync.tls_get %slot)` / `(sync.tls_set %slot %v)` | `u64` / `bool` | `task` |
| `(sync.raw_load_u64 %p %ord)` / `raw_store` / `raw_add` / `raw_sub` / `raw_cas`（及 u32 对应） | 值宽度 / `unit` / 值宽度 / `bool` | `task`，且需 unsafe 上下文 |
| `(thread.spawn %f %arg)` | `i64` | `task alloc` 加 `%f` 签名的效果集合 |
| `(thread.join %h)` | `u64` | `task` |

### 5.2 验证规则

- `sync.*`/`thread.*` 是封闭内建名集合；未知名字按 `E_UNKNOWN_NAME` 处理；指令操作数数量或结果形态（把 `unit`/无结果原语写成 `let`，或把有结果原语丢弃）错误报 `E_TYPE_INVALID`。
- 句柄原语要求参数静态类型为 `i64`；Ordering 为 `u32`、值参数宽度必须与内建名的 `u64`/`u32` 一致，否则 `E_TYPE_MISMATCH`。
- `thread.spawn` 的 `%f` 必须是函数值类型 `(fn (params u64) (ret u64) (effects E...))` 且 `task ∈ E`；`%arg` 为 `u64`；调用者效果必须覆盖 `{task, alloc} ∪ E`。`%f` 不消费（Copy），`%arg` 为 Copy 不消费。
- `sync.raw_*` 的第一个操作数类型必须是 `(ptr u64)`/`(ptr-mut u64)` 或 `(ptr u32)`/`(ptr-mut u32)`，宽度不匹配报 `E_TYPE_MISMATCH`；`sync.raw_store_*` 要求可写 `%p`；不安全上下文规则与 RAW_MEMORY 第 6 节一致（`E_UNSAFE_CONTEXT`）。
- 内建结果均为普通标量（`i64`/`u64`/`u32`/`bool`），`copy`/`store`/`move` 规则不变；没有新的所有权或区域行为。内建不会生成隐藏的线程区域，参数与返回不携带区域。

### 5.3 包装层

- `anlang/lib/std/sync.anl` 与 `anlang/lib/std/thread.anl` 是纯 AnLang 薄包装，只做 `return (sync.xxx ...)` / `return (thread.spawn ...)`，并附 `(doc "...")`；不包含状态或算法。
- 编译器/解释器/后端需要实现的是第 5.1 节的 `sync.*`、`thread.*` 原语与运行时句柄表；`std` 包装模块由标准库同步流程（stdlib copy/sync）纳入 `anlang/lib/std/`，不增加新的编译器语法。

## 6. 解释器与 LLVM 后端

### 6.1 参考解释器：单线程确定性模型

- 解释器不创建宿主线程。`thread.spawn(f, arg)` 同步调用函数值 `f(arg)` 直到完成，把返回值存入线程句柄表并返回句柄；调用期间 `thread_id()` 返回按分配顺序得到的新 id，线程局部槽初始化为 0，结束后丢弃槽数组。`thread.join(h)` 直接返回已存结果并释放句柄；对无效或已 join 句柄返回 0。这样双线程“各加 N 次”的计数器结果在解释器中确定为 `2N`。
- 原子句柄表示宿主可变整数槽；`atomic_load/store/add/sub/cas` 按普通读改写执行，忽略内存序；CAS 精确比较并更新。解释器不模拟线程交错，因此结果与原生无竞争正例一致。
- 互斥锁解释器记录“是否加锁 + 拥有者线程 id”：未持有则加锁成功；同一线程重入 `mutex_lock` 返回 `false`；其他线程持有导致本次 `lock` 无法推进（因为解释器内不存在可并发解锁的线程）时视为**would block**，抛出稳定分类运行时诊断 `sync error: would block on mutex lock` 并以失败退出，不挂起。`mutex_try_lock` 遇到已持有返回 `false` 而非诊断；非拥有者 `unlock` 返回 `false`；加锁中 `mutex_free` 返回 `false`。
- 条件变量解释器不模拟跨线程等待：`condvar_wait` 在未持锁/无效句柄时返回 `false`；满足持锁前提时必然 would block，抛出 `sync error: would block on condvar wait` 并以失败退出；`signal`/`broadcast` 对有效句柄返回 `true`（无等待者即丢失）。解释器因此永不因并发原语死锁，涉及真实并发等待的用例只要求原生后端（第 10 节）。
- Ordering 越界、无效句柄、TLS 越界等按第 8 节返回确定性值；解释器不把它们当作编译错误或陷阱，只有原始内存原子操作的 RAW_MEMORY 陷阱和上述 would_block 诊断是运行时按失败退出。

### 6.2 LLVM 原生后端与运行时

- 运行时新增 `runtime/anl_sync_runtime.c`（互斥锁/条件变量/原子句柄表与原子操作辅助）和 `runtime/anl_thread_runtime.c`（线程句柄表、`pthread_create/join`、线程 id、TLS 槽、线程安全句柄引用计数），并纳入 `build/libanlangrt.a` 与 `Makefile` 的 `JSON_OBJ`/`LDLIBS += -lpthread`；`src/main.c` 的原生构建 clang 命令行补 `-lpthread`（现代 glibc 已并入 libc，显式链接保证旧系统可移植）。
- 后端为每个内建发射 runtime helper 声明与调用，例如 `anl_sync_atomic_load_u64(h, order)`、`anl_sync_mutex_lock(h)`、`anl_sync_condvar_wait(cv, m)`、`anl_thread_spawn(fn_ptr, arg)`、`anl_thread_join(h)`；函数值参数 `%f` 按 FUNCTION_VALUES 的 `ptr` 表示直接传 `@F` 作为 trampoline 回调指针（LLVM 侧使用统一 ABI 的静态函数指针包装）。
- 原子实现使用 C11 `_Atomic`/`__atomic_*` 或 LLVM `load atomic`/`store atomic`/`atomicrmw`/`cmpxchg`，内存序映射固定如下：

| Ordering 值 | 名称 | C11 | LLVM `AtomicOrdering` |
|---|---|---|---|
| 0 | relaxed | `memory_order_relaxed` | `monotonic` |
| 1 | acquire | `memory_order_acquire` | `acquire` |
| 2 | release | `memory_order_release` | `release` |
| 3 | acq_rel | `memory_order_acq_rel` | `acq_rel` |
| 4 | seq_cst | `memory_order_seq_cst` | `seq_cst` |

- 互斥锁/条件变量用 `pthread_mutex_init`（非递归 `PTHREAD_MUTEX_ERRORCHECK` 或普通互斥锁加拥有者记录）和 `pthread_cond_init`；运行时维护拥有者线程 id 和等待者计数以支持第 8 节的确定性返回值。`condvar_wait` 必须在持锁时调用，运行时在调用前校验拥有者。
- 线程创建：`thread.spawn` 在堆上分配 trampoline 记录 `{fn_ptr, arg, result, runtime_state}`，调用 `pthread_create`；入口 trampoline 调用 `fn_ptr(arg)`，保存结果和线程 id，然后线程退出。`thread.join` 对句柄表项调用 `pthread_join`，取回结果、释放记录和表项。线程句柄表容量 256；线程栈使用 pthread 默认栈大小，v1 不提供自定义栈配置。
- 后端不对同步句柄做栈假设：句柄均为整数索引，所有对象由运行时段表在堆上分配并带引用计数，`free` 先从表中摘除再等未完成查找/操作释放引用后销毁对象，保证并发 `free` 不产生 UAF。
- ASan/UBSan：正例在 `make sanitize` 下须无泄漏和越界报告；线程句柄、互斥锁、条件变量对象在 `free`/`join` 后必须释放，进程退出时运行时清理残留表项。TSan：原生并发测试可在独立脚本中用 clang `-fsanitize=thread` 链接同一运行时进行可选验证（需运行时对象同样以 TSan 插桩编译）；解释器路径不需要 TSan。字符串 arena 锁（`@anl_str_lock`，保护 `@anl_str_head`、`@anl_bytes_live_head`、`@anl_str_pin_freelist`）与运行时/provider 初始化锁是正例无竞态的前提；`make thread-arena-test`（`tests/thread_string_arena_smoke.py`）用 8 个 `std.thread` 工作线程重复执行字符串连接/格式化/pin/bytes/strbuf 压测，并在 C pthread 宿主中并发调用 `--shared` / `--static` 导出的 C ABI 函数；`make string-thread-test`（`tests/string_thread_safety_smoke.py`）进一步覆盖并发拼接/比较/slice/替换/释放压力、跨线程 pinned 句柄、`std.thread` 与 C ABI `--shared` `.so` 以及 `--anl-shared` `.anl.so` 动态库的并发宿主调用，并在解释器与原生（含 sanitized interpreter、ASan/UBSan/LSan IR 构建与 sanitized C 宿主）上逐项验证正反例；`make thread-exit-test`（`tests/thread_exit_smoke.py`，输出 `THREAD_EXIT_OK`）覆盖残留 worker 的 drain-before-cleanup、并发协程 owned-string 槽位、重复清理/`atexit`、嵌套/自跳过 drain、析构兜底、ASan/UBSan/LSan 与工具链支持时的 TSan。

## 7. 只保证什么（安全边界）

- **句柄安全**：句柄 0 与失效/过期句柄永不访问已释放对象；原子/锁/条件变量/线程操作在无效句柄上返回第 8 节的确定值，不崩溃、不 UB。`mutex_free` 拒绝加锁句柄，`condvar_free` 拒绝有等待者的条件变量，`join` 拒绝重复连接。
- **无隐式内存释放**：安全句柄 API 不暴露指针或内存，100% 由运行时表管理；`std.sync` 句柄生命周期规则不会把 `unsafe` 语义藏进看似安全的函数（原始内存原子操作显式要求 `unsafe` 和 RAW_MEMORY 指针）。
- **数据竞争由调用者负责**：在原始原子/原始指针层，非原子共享数据的并发读写、错误内存序导致的同步缺失、使用已释放的共享内存都是未定义行为（非原子访问）或调用者契约违反（原始指针）；语言和运行时只保证原子操作自身的原子性/顺序语义以及不透明句柄的结构完整性。
- **线程安全包装契约**：`condvar_wait` 必须持有对应互斥锁；每个成功 `spawn` 的句柄应恰好 `join` 一次；释放共享互斥锁/条件变量/原子句柄前须保证其他线程不再使用（或接受失效句柄返回失败而不访问对象）；工作函数不得返回指向自身帧或局部数据的原始指针；字符串 arena 等进程级资源的内部链表访问已同步，但清理仍须在所有线程 `join` 之后执行。
- **panic/abort 语义**：工作函数内调用 `abort`、触发运行时陷阱或未捕获错误会终止整个进程（非零退出），不进行线程局部恢复或锁清理；这是 v1 明确的失败边界。
- **审计**：`sync.raw_*` 属于不安全原始操作，需列入现有不安全操作审计清单；安全的 `std.sync`/`std.thread` 包装函数不列为 unsafe 调用，但 `thread.spawn`/`join` 可作为并发使用清单记录（不改变 `make sync-test` 的文档同步校验语义）。

## 8. 错误语义表

运行时失败按如下确定性行为处理（不新增诊断错误码；`would block` 是解释器运行时陷阱分类，类似 RAW_MEMORY 的 `raw memory error:`，以非零退出）：

| 情形 | 行为与返回值 |
|---|---|
| 句柄为 0、越界、已释放或世代不匹配 | 原子 load/add/sub/cas 返回 0，store 返回 `false`；mutex `lock`/`try_lock`/`unlock`/`free` 返回 `false`；condvar `wait`/`signal`/`broadcast`/`free` 返回 `false`；`join` 返回 0 |
| 原子/锁句柄表满 | `atomic_new_*`/`mutex_new`/`condvar_new` 返回 0（不崩溃） |
| Ordering 为非常量且大于 4 | 不执行内存操作：load/add/sub/cas 返回 0，store 返回 `false`，raw 操作解释器返回 0/`false`、原生按未执行处理；常量字面量越界在检查期 `E_TYPE_INVALID` |
| 互斥锁非递归重入（同线程已持有） | `mutex_lock` 返回 `false`；`mutex_try_lock` 返回 `false`；不阻塞 |
| 互斥锁被其他线程持有 | `mutex_try_lock` 返回 `false`；`mutex_lock` 原生阻塞等待，解释器报 `sync error: would block on mutex lock` 并失败退出 |
| 非拥有者线程 `mutex_unlock`，或解锁未加锁的锁 | 返回 `false`，锁状态不变 |
| 对加锁中的互斥锁 `mutex_free` | 返回 `false`，句柄保持有效；须先解锁 |
| `condvar_wait` 时未持有互斥锁或句柄无效 | 返回 `false`，不阻塞；有效且持锁时阻塞等待；解释器报 `sync error: would block on condvar wait` |
| `condvar_free` 时有等待者 | 返回 `false`，句柄保持有效 |
| TLS 槽位 `>= 64` | `tls_get` 返回 0，`tls_set` 返回 `false` |
| `thread.spawn` 线程表满或 `pthread_create` 失败 | 返回 0 |
| `thread.join` 未知/已 join/0 句柄 | 返回 0，不等待 |
| 对已 join 的线程句柄再次 join | 返回 0 |
| 工作函数直接退出（正常返回） | 返回其 `u64` 返回值；`join` 取得结果后释放表项 |
| 工作函数 `abort`/陷阱 | 整个进程以非零状态终止，不返回给 join |

## 9. 完整示例

### 9.1 双线程原子计数（双后端可运行）

以下程序放在 `tests/cases/` 时，`../anlang/lib/std/` 指向标准库子模块；`worker` 为静态无捕获函数值，两个线程通过 `u64` 实参接收同一原子句柄地址编码，`main` 等待两者完成后读取总计数。解释器同步执行两个工作函数，原生后端并发执行，二者都输出 `2000`。

```text
(anl 1
  (module example.thread_atomic)
  (import "../anlang/lib/std/sync.anl"
    (only atomic_new_u64 atomic_add_u64 atomic_load_u64 atomic_free
          order_relaxed order_seq_cst))
  (import "../anlang/lib/std/thread.anl" (only spawn join))
  (import "../anlang/lib/std/io.anl" (only println_u64))

  (fn worker
    (params (arg u64))
    (ret u64)
    (effects task)
    (let h (cast wrap i64 arg))
    (for i (const u32 0) (const u32 1000)
      (do
        (let old (call atomic_add_u64 h (const u64 1)
                   (call order_relaxed)))))
    (return (const u64 0)))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let a (call atomic_new_u64 (const u64 0)))
    (let h1 (call spawn (fnref worker) (cast wrap u64 a)))
    (let h2 (call spawn (fnref worker) (cast wrap u64 a)))
    (let r1 (call join h1))
    (let r2 (call join h2))
    (let total (call atomic_load_u64 a (call order_seq_cst)))
    (call println_u64 total)
    (let freed (call atomic_free a))
    (return (const u32 0))))
```

注意：`atomic_add_u64` 返回旧值 `u64`（非 `unit`），不能裸当作语句丢弃，示例将其绑定到局部变量 `old`。

### 9.2 互斥锁 + 条件变量生产者/消费者（原生后端示意）

以下协议函数演示锁配对、计数更新与条件变量唤醒；由于解释器对条件变量等待采用 would_block 诊断，依赖等待的完整生产/消费程序属于 native-only 用例（`anlangc build` 后运行）。工作函数只能接收一个 `u64` 实参，真实多线程程序应把 `m`/`cv`/`count` 句柄存放在应用层共享状态表（或用 RAW_MEMORY 的 `repr(C)` 状态结构经原始指针传递）后以索引/指针作为实参；这里直接列出协议函数与主流程示意。

```text
(anl 1
  (module example.thread_producer_consumer)
  (import "../anlang/lib/std/sync.anl"
    (only mutex_new mutex_lock mutex_unlock mutex_free
          condvar_new condvar_wait condvar_signal condvar_free
          atomic_new_u64 atomic_load_u64 atomic_store_u64 atomic_free
          order_acquire order_release))
  (import "../anlang/lib/std/io.anl" (only println_u64))

  ; count == 0 表示无数据；> 0 表示可用数据。调用者须持有 m 再 wait。
  (fn put
    (params (m i64) (cv i64) (count i64) (v u64))
    (ret bool)
    (effects task)
    (if (call mutex_lock m)
        (do
          (let stored (call atomic_store_u64 count v (call order_release)))
          (let woke (call condvar_signal cv))
          (let unlocked (call mutex_unlock m))
          (return (const bool true)))
        (do
          (return (const bool false)))))

  (fn get
    (params (m i64) (cv i64) (count i64))
    (ret u64)
    (effects task)
    (call mutex_lock m)
    (while (eq (call atomic_load_u64 count (call order_acquire))
               (const u64 0))
      (do
        (let waited (call condvar_wait cv m))))
    (let v (call atomic_load_u64 count (call order_acquire)))
    (let cleared (call atomic_store_u64 count (const u64 0)
                     (call order_release)))
    (let unlocked (call mutex_unlock m))
    (return v))

  (fn main
    (params)
    (ret u32)
    (effects io alloc task)
    (let m (call mutex_new))
    (let cv (call condvar_new))
    (let count (call atomic_new_u64 (const u64 0)))
    ; 原生线程中：producer 循环 put，consumer 循环 get；二者须通过共享状态
    ; 取得 m/cv/count 句柄，并保证退出前 unlock、释放句柄、join 全部线程。
    (let freed_count (call atomic_load_u64 count (call order_acquire)))
    (call println_u64 freed_count)
    (let f0 (call atomic_free count))
    (let f1 (call condvar_free cv))
    (let f2 (call mutex_free m))
    (return (const u32 0))))
```

真实生产者/消费者线程应始终遵循“wait 必须持锁、wait 返回后重新持锁、signal/broadcast 后 unlock”的协议；`put` 在 `mutex_lock` 失败时返回 `false`，`get` 在解释器下进入 `condvar_wait` 会得到 `sync error: would block on condvar wait` 以便确定性失败而非挂起。

## 10. 测试入口与覆盖

- 当前夹具与测试入口：`tests/cases/sync_*.anl`（原子、互斥锁、条件变量、线程 id/TLS、原始原子）与 `tests/cases/thread_*.anl`（spawn/join、句柄表耗尽、重复 join、效果/函数值负例）；生效的 Makefile 目标包括 `sync-atomic-test`（`tests/sync_atomic_smoke.py`）、`sync-mutex-test`（`tests/sync_mutex_smoke.py`）、`sync-eval-test`（`tests/sync_eval_smoke.py`）、`sync-runtime-test`（`tests/sync_runtime_smoke.py`）、`sync-prim-test`（`tests/sync_smoke.py`）、`thread-eval-test`（`tests/thread_eval_smoke.py`）、`thread-test`（`tests/thread_smoke.py`）、`thread-arena-test`（`tests/thread_string_arena_smoke.py`）与 `string-thread-test`（`tests/string_thread_safety_smoke.py`，正例夹具 `tests/cases/string_thread_safety.anl`）。
- 双后端断言：正例要求 `anlangc run`（解释器）与 `anlangc native-run`/`anlangc build` 产物 stdout、返回码一致；原生并发的无竞争用例在解释器同步模型下结果必须相同（例如计数 `2N`、sum 结果与线程执行顺序无关）。依赖真实等待/唤醒或线程交错顺序的用例（条件变量 wait、并发打印顺序、线程 id 交错输出）标记为 native-only，不进入双后端等价断言；native-only 夹具用注释 `; native-only` 及独立预期说明。
- 负例：检查阶段用 `anlangc check --json` 断言错误码——缺少 `task` 效果调用原子/锁/spawn（`E_EFFECT_MISMATCH`）；向 spawn 传非函数值、参数非 `u64`、返回非 `u64`、缺少 `task` 效果的工作函数（`E_TYPE_MISMATCH`）；Ordering 常量越界、非法内建形状（`E_TYPE_INVALID`）；原始原子操作未包 `unsafe`（`E_UNSAFE_CONTEXT`）；显式 `drop` 句柄（`E_LINEAR_DROP`）；未知 `sync.*` 名称（`E_UNKNOWN_NAME`）。
- 运行时负例（解释器确定性）：无效/已释放句柄返回 0/false；加锁中 `mutex_free` 返回 `false`；重复 `join` 返回 0；TLS 越界；Ordering 非常量越界不执行操作；原始原子空指针对齐陷阱按 RAW_MEMORY 分类；would_block 诊断（互斥锁重入不同线程、condvar_wait）断言退出码非零且消息含 `sync error: would block`。
- Makefile 目标：文档同步检查为 `make sync-test`（`sync check ok: ...`），不能复用该名字；并发测试目标为 `sync-atomic-test`、`sync-mutex-test`、`sync-eval-test`、`sync-runtime-test`、`sync-prim-test`、`thread-eval-test`、`thread-test`、`thread-arena-test` 与 `string-thread-test`，均由 `all` 构建依赖并按 `anlangc run` + `anlangc build` + 运行二进制对比的 smoke 模式执行，负例走 `check`；字符串 arena / C ABI 并发压测目标为 `thread-arena-test`（运行 `tests/thread_string_arena_smoke.py`）与 `string-thread-test`（运行 `tests/string_thread_safety_smoke.py`，会构建 `build-san/anlangc` 做 sanitized 解释器与原生 IR 检查）。
- ASan/泄漏守卫：`make sanitize` 下并发生命周期正例（创建/释放原子、锁、条件变量、join 线程）必须通过 ASan+LSan，无泄漏与越界报告；若增加 TSan 目标，仅对原生构建运行，解释器测试不依赖 TSan。

## 11. 实现位置与阶段

前置条件：一等函数值（[FUNCTION_VALUES.md](FUNCTION_VALUES.md)，已完成并落地）提供 `(fnref ...)`/`(call.fn ...)` 与 `(fn ...)` 类型；[RAW_MEMORY.md](RAW_MEMORY.md) 的 `(rawptr T)`、unsafe 上下文与解释器模拟地址空间也已落地，但 `sync.raw_*` 原始内存原子在 v1 中仍未开放（见 [STDLIB.md](STDLIB.md) 与第 12 节），安全句柄路径不受阻塞。

以下阶段均已完成并落地，每项都有可验证交付物：

1. **(a) 原子内建前端/检查/Core 降级（已完成）**：在 `src/text/parser.c` 注册 `sync.atomic_*` 内建名与 Core 指令形状；`src/text/frontend.c` 解析并降级；`src/validate/check.c`/`src/validate/validate.c` 检查句柄/宽度/Ordering/效果。验收：`build/anlangc lower tests/cases/sync_atomic_u64.anl` 输出 `sync.atomic_new_u64`/`sync.atomic_load_u64` 等 Core 指令；`sync_bad_order.anl` 报 `E_TYPE_INVALID`；`sync_bad_effect.anl` 报 `E_EFFECT_MISMATCH`。
2. **(b) 互斥锁/条件变量内建与解释器模型（已完成）**：实现 `sync.mutex_*`/`sync.condvar_*` 检查、Core 指令与 `src/eval/eval.c` 句柄表/拥有者/would_block 诊断；同时实现 `sync.thread_id`/`tls_get`/`tls_set` 解释器上下文。验收：`anlangc run tests/cases/sync_mutex.anl` 通过；`sync_mutex_deadlock.anl` 输出 `sync error: would block on mutex lock` 且进程干净失败。
3. **(c) 原子/锁/条件变量 LLVM 运行时与降级（已完成）**：新增 `runtime/anl_sync_runtime.c/.h`，在 `src/backend/llvm.c` 发射 helper 声明与调用，`Makefile` 加入对象与 `-lpthread`。验收：`anlangc emit-llvm tests/cases/sync_atomic_u64.anl` 含 `anl_sync_atomic_*` 调用；`anlangc build` 后原生运行与解释器输出一致；`make sanitize` 无泄漏。
4. **(d) `std.sync` 包装与测试（已完成）**：新增 `anlang/lib/std/sync.anl`，纯 AnLang 实现第 3.2 节接口；新增 `tests/cases/sync_*.anl`、`tests/sync_smoke.py` 与 Makefile `sync-prim-test`。验收：`make sync-prim-test` 通过且 `make test` 保持 `anlangc tests: 24 run, 0 failed`。
5. **(e) `thread.spawn`/`join` 内建与解释器确定性执行（已完成）**：实现 `thread.spawn`/`thread.join` 的解析、检查（函数值签名、效果并集）、Core 指令，以及解释器同步执行、线程 id 分配和结果表。验收：`anlangc run tests/cases/thread_spawn_sync.anl` 输出 `2000`（第 9.1 节程序），`thread_bad_worker.anl` 报 `E_TYPE_MISMATCH`，`thread_bad_effect.anl` 报 `E_EFFECT_MISMATCH`。
6. **(f) pthread 原生实现与 `std.thread` 包装（已完成）**：新增 `runtime/anl_thread_runtime.c/.h`，`src/backend/llvm.c` 发射 trampoline 与 helper 调用；在 `src/main.c` 原生构建命令与 `Makefile` 辅助构建行加 `-lpthread`；新增 `anlang/lib/std/thread.anl`（`spawn`/`spawn_alloc`/`spawn_io`/`spawn_io_alloc`/`join`）、`tests/cases/thread_*.anl`、`tests/thread_smoke.py` 与 Makefile `thread-test`。验收：原生运行第 9.1 节输出 `2000`；重复 join/表满/无效句柄用例返回确定值；`make sanitize` 无泄漏与数据竞争导致的崩溃。
7. **(g) 文档与同步更新（已完成）**：更新 [ANL_FORMAT.md](ANL_FORMAT.md)（新增内建调用与效果说明）、[CORE_TEXT.md](CORE_TEXT.md)（`sync.*`/`thread.*` 指令与验证规则）、[STDLIB.md](STDLIB.md)（两份副本：仓库与 `anlang/` 子模块，记录 `std.sync`/`std.thread` 模块与函数）、[VALIDATOR.md](VALIDATOR.md)（内建效果/unsafe 规则）以及 `.claude/skills/`/`mcp/anlang_mcp.py`/`scripts/check_sync.py` 中同步的标准库列表（按仓库同步门禁要求），并保持 `make sync-test` 输出 `sync check ok: 18 MCP tools, 7 resources, 64 stdlib modules`（新增两个模块后按实际数量更新预期）。

每个阶段完成后运行 `make test`、`make consistency-test`、`make sync-test`；任何阶段不得削弱所有权、效果或验证器检查来让测试通过。

## 12. 非目标与后续扩展

以下内容不在 v1 范围内，留待后续设计与实现：

- **通道与消息队列**：`std.sync` 不提供 channel/queue；后续可在现有 `mutex`/`condvar` 或高效 MPSC 队列上构建 `std.channel`。
- **线程池与工作窃取运行时**：v1 只有一对一 `spawn`/`join`，没有任务提交队列、线程池、调度器或工作窃取；后续可在 `std.thread` 之上增加池化 API，并保持同样的 `task` 效果边界。
- **与 `std.async` 集成**：单线程 epoll 事件循环与多线程互斥锁/条件变量相互独立；v1.1 已新增显式跨线程唤醒/停止句柄（`std.async.wake_new`/`wake`/`stop`/`stopped`/`wake_close` 与 `async.*` 内建，eventfd 驱动，详见第 14 节），不改变既有 `std.async` 语义；跨线程回调投递仍不在范围内。
- **取消与超时**：不支持取消运行中的线程、`join` 超时、条件变量限时等待（`wait_timeout`）；后续需定义取消点、资源清理和锁释放规则。
- **异步/等待语法与 actor**：不引入 `async`/`await`、生成器线程、actor 邮箱或结构化并发语法；v1 的同步原语仅作为普通库函数存在。
- **更丰富的原子宽度与操作**：`u8`/`i64`/`i32` 原子、exchange、fetch-and、浮点原子和自定义内存序组合留待后续；v1 固定 `u32`/`u64` 的 load/store/add/sub/cas，以及可选的原始内存 `u64`/`u32` 原子。
- **语言级 Send/Sync 与线性句柄类型**：v1 保持现有类型系统和 `i64` 句柄风格，不引入新的所有权分类或线程安全 trait；非 Copy 句柄约束依靠运行时表与文档契约。后续若引入 `own`/`shared` 的线程安全分类和线性句柄包装，可在此 API 上叠加，而不改变底层内建。

## 13. 协程语言面（`coro` / `yield`）

语言级无栈协程语法 `(coro NAME (params ...) (ret SCALAR) (yield SCALAR) (effects ...) BODY...)` 已作为 `std.coro` 状态机 ABI 之上的展开语法糖落地，位于 `src/text/anl_imports.c` 的展开阶段，入口文件与导入模块均可声明；生成的 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 均为普通函数，解释器与 LLVM 后端逐行一致。

- 语法范围：参数/返回/`yield`/局部变量支持全部 Copy 标量宽度 `u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`/`bool` 与浮点标量 `f32`/`f64`（`ret` 与 `yield` 类型必须一致），按类型分槽（槽宽/对齐 1/2/4/8 字节，f32=4/4、f64=8/8 按 IEEE-754 位模式往返，运行时句柄头/描述符布局与 LLVM `%anl.coro.state`/`%anl.coro.slot` 结构体一致，详见 `docs/COROUTINES.md`）；语句支持 `let`、`set`、`if`/`while`、`for`（`u32`/`u64` 循环变量）、`loop`（嵌套/`break`/`continue`/`yield`）、独立 `call`/`call.trait`/`call.fn`/`print`/`println`、`match` 语句（bool/整数/通配/绑定/const 字面量模式与 result/enum/struct 模式，含标量载荷/字段绑定、嵌套/通配与普通函数 match 一致的穷尽/重复/不可达/类型诊断）、`yield`/`return`/`break`/`continue`；支持 `if`/`for`/`loop`/`match` 分支内独立作用域与局部变量/循环变量/模式绑定跨 `yield` 类型化槽位保持。协程可声明 `(ret (result T))` 并配合 `(yield T)` 使用错误传播：`(result.ok EXPR)`/`(result.err (result T))` 构造 `(result T)`，`(try EXPR)` 在协程体内求出 `(result T)`，`ok` 载荷绑定为 `T` 标量槽位继续执行，`err` 时置协程完成标记并通过 `(return (result.err (result T)))` 终止且返回错误值，不破坏调度器状态；每个 `yield` 通过 `(result.ok T)` 返回，`return` 自动包装为 `(result.ok T)`（直接返回 `(result T)` 时原样返回）。`(try ...)`/`(result.ok ...)`/`(result.err ...)` 与协程 `match`（`coro_match_plan`/result/enum/struct 模式）同一函数体内可共存。
- 诊断与安全边界：`yield` 于 `coro` 外、`unsafe`/嵌套 `coro`/其他不支持语句、非支持模式（非 Copy 标量绑定、顶层字符串 scrutinee、嵌套可反驳载荷）报稳定 `E_UNSUPPORTED`；协程内 `defer`（含分支/循环与字符串协程）统一报 `E_UNSUPPORTED [TYPE] defer is not supported inside coro`（check/run/emit-llvm/build/native-run 一致拒绝）；生成函数名与用户函数/另一协程冲突报 `FORMAT [SYNTAX] duplicate function name`（签名表不静默覆盖），参数重名/绑定与顶层常量冲突/内部前缀耗尽报 `E_TYPE_INVALID [ANL] duplicate variable`/`E_DUPLICATE_NAME [NAME] local name <name> collides with top-level const`/`E_UNSUPPORTED [TYPE] too many coro internal name clashes`；非 Copy 标量签名/局部类型报 `E_UNSUPPORTED`，`ret`/`yield` 类型不一致与 `yield`/`return`/`set` 值类型不匹配、非法 `for` 变量类型、非穷尽 `match` 报类型诊断；伪造/已释放协程句柄在运行时返回 `-1`/`true`/`0`/安全 `free` 空操作，不触发 use-after-free（`runtime/anl_coro_runtime.c` 线程局部存活表），类型化槽位 get/set 校验类型编码，不匹配返回 `0`/`false`。
- 限制：固定实现上限 512 状态/256 槽位/32 参数（源码 `src/text/anl_imports.c` `CORO_MAX_STATES`/`CORO_MAX_SLOTS`/`CORO_MAX_PARAMS`；另 1024 环境项、64 match 分支、320 线性 move 检查变量、64 模式绑定，超限稳定 `E_UNSUPPORTED`，测试证据见 `tests/syntax_sugar_contract_smoke.py`）；标量协程无字符串/结构体/引用/指针槽位（`(ret (result string))`+`(yield string)` 协程支持线性 owned `string` 槽位，仍无聚合/引用/指针槽位，因此协程 `match` 模式绑定仅限 Copy 标量）；不支持协程 `unsafe` 或嵌套 `coro`、协程内 `defer`（专用 `defer is not supported inside coro` 拒绝，清理语义属 post-1.0）、async/await 或原生栈协程；`unit` 协程签名以 `E_UNSUPPORTED` 拒绝，生成名与用户函数冲突报 `FORMAT [SYNTAX] duplicate function name`。
- 1.0 契约状态与待决策：`(coro ...)`/`yield` 的 Copy 标量 + `(ret (result T))` 子集、协程内 `try`、命名冲突与协程内 `defer` 专用拒绝诊断已由 `make syntax-sugar-contract-test`（`tests/syntax_sugar_contract_smoke.py`，`SYNTAX_SUGAR_CONTRACT_OK`）锁定；1.0 明确拒绝项与 post-1.0 项（含协程内 `defer` 清理语义）见 [`COROUTINES.md`](COROUTINES.md) §6；字符串协程、`result.err` 错误载荷/错误模型、协程语句/表达式 `match` 统一与 `coro.*` 公共 Core 内建身份仍为 1.0 待决策项（另见 [`CORE_TEXT.md`](CORE_TEXT.md) §4.14）。
- 测试：`make coro-string-test`（`tests/coro_string_slots_smoke.py`，owned string 槽位、`'s'`/类型 12/16 对齐 8、move 语义/清理、运行时与编译期负例、LLVM 字符串运行时调用、导入模块、解释器/原生/ASan/LSan）；`make coro-float-test`（`tests/coro_float_smoke.py`，f32/f64 参数/返回/yield/局部、分支局部跨 yield、IEEE-754 位模式往返 NaN/Inf/-0.0、描述符/类型编码/布局、导入模块、LLVM bitcast 与结构体、稳定负例与解释器/原生/ASan/LSan）；`make coro-typed-test`（`tests/coro_typed_smoke.py`，全部整数/bool Copy 标量宽度/边界值、类型化槽位布局、`loop`、导入模块、LLVM 结构体/签名检查、伪造/已释放句柄、稳定负例与解释器/原生/ASan/LSan）；`make coro-entry-test`（`tests/coro_entry_smoke.py`，入口文件正例、`for`/`match`/调用语句、`yield` 值传递、分支作用域、伪造/已释放句柄、负例与解释器/原生/ASan）；`make coro-match-test`（`tests/coro_match_smoke.py`，协程 `match` result/enum/struct 模式、嵌套/绑定/通配、跨 `yield` 槽位、导入模块/泛型实例、稳定负例与解释器/原生/ASan/LSan）；`make coro-try-result-test`（`tests/coro_try_result_smoke.py`，协程 Result/`(try ...)` 传播、`(result.ok ...)`/`(result.err ...)`、跨 `yield` 错误终止、match 共存、`std.sched` 任务隔离、稳定负例与解释器/原生/ASan/LSan）；`make coro-test`、`make coro-yield-test`、`make coro-sched-test` 覆盖手工状态机、导入模块语法糖与 `std.sched` 调度。

## 14. 异步循环跨线程唤醒/停止（`std.async` wake/stop）

`std.async` 的 loop 句柄仍为每线程（解释器为每逻辑线程）有界世代表，不跨线程共享；为支持一个工作线程在 loop 线程阻塞于 `wait` 时安全地唤醒或停止它，v1.1 增加了进程级有界 256 槽世代唤醒句柄表与封闭内建原语 `async.wake_new` / `async.wake` / `async.stop` / `async.stopped` / `async.wake_close`，由 `lib/std/async.anl` 的 `wake_new` / `wake` / `stop` / `stopped` / `wake_close` 薄包装逐函数转发。

| 内建 | 参数 | 返回 | 效果 | 语义 |
| --- | --- | --- | --- | --- |
| `(async.wake_new loop)` | `loop i64`（当前线程存活 loop） | `i64` wake 句柄（失败为 `0`，`errno=EBADF`/`ENOMEM`） | `io alloc task` | 创建绑定到该 loop 的跨线程 wake 句柄（Linux 由 `eventfd` 驱动）；同一 loop 可有多个 wake 句柄。 |
| `(async.wake wh)` | 任意线程持有 `wh i64` | `bool` | `task` | 触发绑定 loop 的 `eventfd`，使阻塞中的 `wait` 返回 `0`；停止后调用仍返回 `true`；无效/已关闭句柄返回 `false` + `errno=EBADF`。 |
| `(async.stop wh)` | 任意线程持有 `wh i64` | `bool` | `task` | 幂等设置 loop 的原子停止标志并唤醒 `wait`；重复 `stop` 返回 `true`；停止后 `wait` 立即返回 `0` 且后续 `stopped` 为 `true`。 |
| `(async.stopped wh)` | 任意线程持有 `wh i64` | `bool` | `task` | 读取绑定 loop 的停止标志；无效/已关闭句柄返回 `false` + `errno=EBADF`。 |
| `(async.wake_close wh)` | 任意线程持有 `wh i64` | `bool` | `io alloc task` | 关闭并失效 wake 句柄、释放其 `eventfd`；重复关闭或伪造句柄返回 `false` + `errno=EBADF`；loop `close` 会统一摘除并递增世代使绑定 wake 句柄全部失效。 |

- **跨线程规则**：loop 句柄本身仍保持线程局部/逻辑线程作用域，工作线程直接对主线程 loop 调用 `add`/`remove`/`wait`/`wake_new` 返回失败（`wait=-1`/`wake_new=0`，`errno=EBADF`）；只有通过 `wake_new` 创建并返回的 wake 句柄允许从任意线程调用 `wake`/`stop`/`stopped`/`wake_close`，所有操作在内部互斥锁保护下完成，`stop` 标志为原子发布，`wake` 的 `eventfd` 在 `wait` 观察到唤醒事件时排空，预触发唤醒只消费一次。
- **provider 行为**：`epoll`（默认）与 `io_uring` 支持上述唤醒/停止；`anio` provider 保持既有 loop/timer/ready 行为并对新包装层返回失败 `errno=ENOSYS`（不静默回退）；`kqueue`/`iocp` 仍未接入。
- **provider 选择与失败契约（1.0 冻结）**：进程级选择遵循 `env > .anlode/backends.conf > 默认`；未知 provider 返回 `EINVAL`，已知但未实现/平台不支持返回 `ENOSYS`，任何 provider 不得静默回退。`std.async` 保持单线程 loop、水平触发、事件位 `1=read`/`2=write`；在 `epoll`/`io_uring`/`anio` 上重复 `add` 同一存活句柄统一返回 `false` + `errno=EEXIST` 并保留原注册（调用方须先 `remove`），未注册/重复 `remove` 返回 `false` + `errno=ENOENT`，关闭已注册句柄在下一次 loop `add`/`wait` 丢弃其注册（`io_uring` 不残留陈旧 poll）；跨线程仅 `wake_*`/`stop` 句柄可共享。`std.tls` 1.0 仅承诺 OpenSSL provider：`ANLANG_TLS_BACKEND=mbedtls` 等未接入后端显式失败（`last_error()==2` `runtime_unavailable`，`errno=ENOSYS`；未知名字 `errno=EINVAL`），不得回退 OpenSSL。明确拒绝/post-1.0：`async/await`、跨线程 coroutine resume、抢占取消、跨线程 I/O 句柄、mbedTLS TLS、TLS-over-loop、OCSP/CRL/CT、`kqueue`/IOCP `std.async` provider、io_uring async file、zero-copy async span/iov、per-instance provider 注入。完整矩阵见 [OS_BACKENDS.md](OS_BACKENDS.md) 与 [CONFORMANCE.md](CONFORMANCE.md)。
- **测试与证据**：`make async-wakeup-test`（`tests/async_wakeup_smoke.py`，成功标记 `ASYNC_WAKEUP_OK`）覆盖跨线程有界唤醒、超时/双 `stop`/`stop` 后 `wake`、loop 关闭释放、foreign-thread `EBADF`、`anio` `ENOSYS`、负例诊断以及解释器/原生/ASan/UBSan/LSan 逐行一致性；`make provider-conformance-test`（`tests/provider_conformance_smoke.py`）在 `epoll`/`io_uring`/`anio` 上覆盖 `std.sched` 任务取消、`err_timeout()==110` 截止超时、关闭/重复/失效句柄生命周期边界；`docs/ANL_FORMAT.md` §6.4.1 定义内建类型/效果与诊断契约。
