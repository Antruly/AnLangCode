# `std.mem` 纯 AnLang 内存管理模块设计 v0.1

- 状态：设计草案 0.1（阶段 10(b) arena 子面与 10(c) 句柄表子面已实现；10(d1) 迁移评估已完成，见 §13；10(d2) `std.strmap` arena 槽段迁移已实现并有验收证据，见 §13.4/§13.6；10(d3..) 仍为计划）
- 日期：2026-12-21
- 依赖：[标准库文档](STDLIB.md)、[标准库设计原则](STDLIB_DESIGN.md)、[字符串与运行时内存策略](MEMORY.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[线程与同步原语设计](CONCURRENCY.md)、[`std.os` 平台后端设计](OS_BACKENDS.md)
- 实现入口（已落地）：`anlang/lib/std/mem.anl`、`tests/mem_arena_smoke.py`、`tests/mem_handles_smoke.py`

相关文档：[标准库文档](STDLIB.md)、[标准库设计原则](STDLIB_DESIGN.md)、[字符串与运行时内存策略](MEMORY.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[线程与同步原语设计](CONCURRENCY.md)、[`std.os` 平台后端设计](OS_BACKENDS.md)

本文记录一个纯 AnLang 的 `std.mem` 模块设计，提供两类可复用内存设施：建立在 `bytes` 句柄之上的 **bump/arena 分配器**（子面 A）与 **generational 句柄表**（子面 B）。两者均已实现并由 `make mem-arena-test`、`make mem-handles-test` 与 `make mem-test` 覆盖；`std.strmap` 的 10(d2) arena 槽段迁移已实现并由 `make strmap-test`（含 `tests/strmap_arena_smoke.py`，标记 `STRMAP_ARENA_OK`）与 `make strmap-arena-test` 覆盖；后续迁移阶段（10(d3..)）仍按 §9/§13 的计划推进。`std.mem` 只使用现有 `bytes.*` 安全原语和纯 AnLang 函数，不新增任何 Core 内建、编译器降低、运行时 C 代码、诊断码或裸指针边界。

本文使用以下术语：

- **arena**：单个 `bytes` 句柄内维护的线性 bump 分配区，支持一次性分配、`reset` 与按检查点 LIFO 回滚。
- **句柄表（handle table / hslot）**：单个 `bytes` 句柄内维护的定长槽位数组 + 嵌入式自由链表 + payload 区，对外只返回带世代号的 `u64` 句柄。
- **槽（slot）**：句柄表中的一个定长表项，保存状态、世代号、payload 偏移/长度与自由链表后继。
- **世代（generation）**：每个槽的 `u32` 版本号，释放时递增，用于使旧句柄立即失效并防止 use-after-free / ABA。
- **tombstone（墓碑槽）**：已释放但仍保留槽位内存、等待自由链表复用的槽；其 payload 在 `hslot_destroy` 前不回收。
- **失败哨兵（sentinel）**：纯 AnLang 没有 `errno`，所有接口统一以 `0`、`false` 或约定默认值表示失败，不抛错、不 abort。

## 1. 范围与目标

范围：

1. 定义 `std.mem` 的 arena 子面（计划）：`arena_new`、`arena_alloc`、`arena_reset`、`arena_used`、`arena_checkpoint`、`arena_restore`、`arena_free`。
2. 定义 `std.mem` 的 generational 句柄表子面（计划）：`hslot_new`、`hslot_alloc`、`hslot_resolve`、`hslot_free`、`hslot_live_count`、`hslot_destroy`。
3. 冻结两者的 `bytes` 缓冲布局、常量、对齐规则、增长与溢出语义、世代递增/回绕规则、自由链表规则、失败哨兵与安全不变量。
4. 给出把 `std.vec64`/`std.deque`/`std.strmap`/`std.json` 的重复句柄布局与 `anio` 的 tombstone 泄漏逐步迁移到 `std.mem` 的分阶段计划与验收命令。

目标：

- 为纯 AnLang 容器和上层库（包括 `anio`）提供唯一、可复用、文档化的内存分配与句柄生命周期基础设施，消除每模块各自实现的头部校验、增长和槽位管理副本。
- 通过显式 arena/bump 生命周期让长循环中的临时分配可以按作用域回收，而不依赖进程级字符串 arena 的退出清理。
- 通过 slot + generation 句柄使陈旧句柄在解析和释放时确定性返回失败哨兵，避免访问已释放槽位。
- 全部接口保持纯 AnLang、无 `unsafe`、无 `ptr.*`、解释器与原生后端语义一致，符合 [STDLIB_DESIGN.md](STDLIB_DESIGN.md) 的显式生命周期与失败归一原则。
- 不改变现有模块的行为：`std.mem` 是新增模块，迁移阶段独立推进。

## 2. 非目标

- 不做编译器 GC、引用计数、逃逸分析或自动内存管理；`std.mem` 只提供显式生命周期原语。
- 不替换 [MEMORY.md](MEMORY.md) 中不可变 `string` 的进程生命周期 `anl_str_head` 分配策略，也不修改字符串内建的清理边界（其链表访问已由 `@anl_str_lock` 同步，见 [MEMORY.md](MEMORY.md)）。
- 不引入 C runtime、`malloc`/`free` 封装、新内建原语或编译器/后端代码；底层只用现有 `bytes.new`、`bytes.reserve`、`bytes.set_len`、`bytes.len`、`bytes.load_u64_le`、`bytes.store_u64_le`、`bytes.free`（以及测试中可用的 `bytes.get_u8`/`bytes.set_u8`）。
- 不做线程安全容器或内部锁；不改变 [CONCURRENCY.md](CONCURRENCY.md) 的跨线程规则。
- 不改变 [RAW_MEMORY.md](RAW_MEMORY.md) 的裸指针/`unsafe` 安全边界；`std.mem` 内部不出现裸指针，不要求调用者使用 `unsafe`。
- 不新增诊断码或错误码枚举；失败一律用文档规定的哨兵值。
- 不承诺分配出的内存零初始化（`bytes.set_len` 扩容新区域为 0，但 `reset`/`restore` 后复用区域保留旧内容）；调用者必须自行初始化。
- 不在本次变更中创建 `anlang/lib/std/mem.anl`、不改 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`（当前仍为 42 个 stdlib 模块）、不改任何测试或 Makefile。

## 3. 现状与问题

当前标准库中每个基于 `bytes` 的纯 AnLang 容器都自行实现了一套句柄头、校验与增长逻辑，彼此相似但字段布局和语义不统一：

| 模块 | 存储句柄 | 头部布局 | 元素/节点区 | 校验与上限 |
|---|---|---|---|---|
| `std.vec64` | 单个 `bytes` 句柄 `i64` | 16 字节：`cap`（u64@0）、`len`（u64@8） | 偏移 16 起每槽 8 字节 `u64` | `max_cap()` = 1048576；`valid` 检查 `h > 0`、`bytes.len` 等于 `16 + cap*8`、`1 <= cap <= max_cap`、`len <= cap` |
| `std.deque` | 单个 `bytes` 句柄 `i64` | 32 字节：`cap`（u64@0）、`len`（u64@8）、`head`（u64@16）、保留（@24） | 偏移 32 起每槽 8 字节 `u64`，环形索引 | 上限硬编码 1048576；`valid` 检查 `cap` 范围、`len <= cap`、`head < cap` |
| `std.strmap` | 4 个 `bytes` 句柄：主表 `h`、槽数组 `slots`、键区 `keys`、字符串表 `si` | 64 字节：`magic`（u64@0=6004514694953447473）、`cap`（@8）、`cnt`（@16）、`tomb`（@24）、槽句柄 `su`（@32）、键句柄 `ku`（@40）、键区长度（@48） | 槽数组每槽 32 字节：tag/key_off/key_len/value；开放寻址 + 显式 tombstone 计数 | `max_cap()` = 1048576，cap 为 2 的幂且 `>= 8`，`cnt + tomb <= cap` |
| `std.json`（vendored `anjson`） | 节点 vec 句柄 `nh` + 源字符串 vec 句柄 `sh` + 临时 pin 区 | 节点 vec 头部 12 个 `u32`：`magic`、`sh_lo`、`sh_hi`、`source_len`、`root_idx`、`node_count`、`pin_lo`、`pin_hi`、`cache_lo`、`cache_hi`、`path_cache_lo`、`path_cache_hi` | 节点从 `u32` 下标 12 起每节点 stride 4（`kf`、`key_off`、`a`、`b`）；源字符串按字节存 `u32` 向量 | 直接检查 `bytes.len`、magic 与各区域长度；节点下标只是位置，无世代号 |

问题归纳：

1. **重复实现**：`valid`/`grow`/头部 magic/容量夹取在 `vec64`、`deque`、`strmap`、`anjson` 中各自复制一份，常量 1048576 在 `vec64`/`deque`/`strmap` 中分别硬编码或返回，修改安全校验需要逐模块同步。
2. **缺 arena**：目前唯一的可分配区域是 [MEMORY.md](MEMORY.md) 描述的进程生命周期字符串 arena（`anl_alloc_or_abort` 链接到全局 `anl_str_head`，仅在进程退出时 `anl_str_cleanup`）；字符串与 `bytes` 缓冲不能逐项或按作用域回收，长循环创建临时字符串/缓冲会持续累积到进程退出。
3. **无世代号句柄**：`vec64`/`deque`/`strmap` 的容器句柄就是 `bytes` 句柄本身，销毁后调用者变量中的旧值可能被后续 `bytes.new` 复用而指向新缓冲，只靠 magic/长度字段降低误用概率；`anjson` 的节点下标不含世代号，节点表复用位置后无法区分新旧引用。
4. **tombstone 泄漏**：`strmap` 只记录 `tomb` 计数并在扩容时重建槽数组；`anio`（独立仓库，依赖方向为 `std.os <- anio <- std.anio`，保持无环）的对象/句柄表在对象释放后留下无法复用的墓碑槽位，长期运行会持续增长，需要可复用的 slot + generation 句柄表。
5. **临时区域无回滚**：解析、格式化等流程中途失败时，已经分配的纯 AnLang 辅助缓冲只能等待容器销毁或进程退出；缺少 `checkpoint`/`restore` 这类按调用层级回滚的机制。

## 4. 计划 API

`std.mem` 将位于 `anlang/lib/std/mem.anl`（阶段 10(b) 创建，当前不存在），模块头为 `(anl 1 (module std.mem) ...)`。所有公共函数使用现有 `.anl` 语法，参数与返回只使用 `i64`、`u64`、`bool`，全部声明 `(effects alloc)`（与 `std.vec64` 一致，因为内部调用 `bytes.*`），不声明 `io`/`abort`；失败不 abort、不修改 `errno`（纯 AnLang 无 `errno`）。每个公共函数带 `(doc "...")`，复杂度与分配行为写入文档。

句柄约定：

- arena 句柄 `a i64` 与句柄表句柄 `t i64` 都是底层 `bytes` 句柄值；`0` 保留为无效/创建失败，正值才可能有效。调用者可以把它们传给 `bytes.load_u64_le`/`bytes.store_u64_le` 读写由 `arena_alloc`/`hslot_resolve` 返回的偏移，但不得把 arena 句柄传给 `hslot_*` 或把句柄表句柄传给 `arena_*`（magic/version 校验会拒绝并返回失败哨兵）。
- 所有偏移都是对应 `bytes` 缓冲内的绝对字节偏移（从 0 起），`0` 永不被返回为有效偏移；字节序为小端，与现有 `bytes.load_u64_le`/`store_u64_le` 一致。
- 所有查询类接口（`arena_used`、`arena_checkpoint`、`hslot_resolve`、`hslot_live_count`）无副作用；所有失败路径不部分修改已提交的头部/槽状态。

### 4.1 arena 子面（计划）

| 函数 | 参数 | 返回 | 效果与语义 | 失败返回 |
|---|---|---|---|---|
| `arena_new` | `initial_cap u64` | `i64` | 创建 arena；`initial_cap == 0` 取默认 256，否则向上取 2 的幂并夹取下限 256；超过 `ANL_MEM_MAX_CAP` 失败；分配 `32 + cap` 字节 `bytes` 缓冲并写入头部 | `0`（无副作用） |
| `arena_alloc` | `a i64`, `size u64`, `align u64` | `u64` | 在 arena 内对齐分配 `size` 字节；`align ∈ {1,2,4,8,16}`；返回 `bytes` 缓冲内绝对偏移（`>= 32`）；必要时倍增容量（上限 16 MiB）并扩展 `bytes`；成功时 `used` 增加对齐后 `size` | `0`：无效 `a`、`size == 0`、非法 `align`、容量/算术溢出、超上限、`bytes` 扩容失败；失败不改 `used`/头部 |
| `arena_reset` | `a i64` | `bool` | 校验头部后将 `used` 置 0，保留 `cap` 与底层缓冲；不清零旧字节 | `false`：无效 `a` |
| `arena_used` | `a i64` | `u64` | 返回当前已用字节数（相对数据区起点，范围 `[0, cap]`）；无副作用 | `0`：无效 `a`（空 arena 也是 0） |
| `arena_checkpoint` | `a i64` | `u64` | 返回当前回滚标记 `32 + used`（空 arena 为 `32`，永不返回 0）；无副作用，无栈分配 | `0`：无效 `a` |
| `arena_restore` | `a i64`, `mark u64` | `bool` | 将 `used` 回滚到 `mark - 32`；要求 `32 <= mark <= 32 + used`；不清零旧字节，不要求 `mark` 来自 `arena_checkpoint`（调用者保证 LIFO 语义） | `false`：无效 `a`、`mark < 32`、`mark > 32 + used` |
| `arena_free` | `a i64` | `bool` | 校验 arena 头部后调用 `bytes.free(a)` 释放底层缓冲；不修改调用者变量 | `false`：无效/伪造句柄、已释放句柄；此时不调用 `bytes.free` |

### 4.2 generation 句柄子面（计划）

| 函数 | 参数 | 返回 | 效果与语义 | 失败返回 |
|---|---|---|---|---|
| `hslot_new` | `cap u64` | `i64` | 创建有界句柄表；`cap == 0` 取默认 8，否则向上取 2 的幂并夹取下限 8；`cap > 1048576` 失败；槽数固定不扩容；初始 payload 区容量为 0（首次分配时按需增长） | `0`（无副作用） |
| `hslot_alloc` | `t i64`, `payload_size u64` | `u64` | 从自由链表弹出 tombstone 槽，否则从高水位 `next_unused` 取新槽；表满失败；在 payload 区按 8 字节对齐分配 `payload_size` 字节并记录偏移/长度；返回句柄 `(generation << 32) | (slot + 1)` | `0`：无效 `t`、`payload_size == 0`、表满（`next_unused >= cap` 且无 tombstone）、payload 超 `ANL_MEM_MAX_CAP` 或算术溢出、`bytes` 扩容失败 |
| `hslot_resolve` | `t i64`, `h u64` | `u64` | 校验表头、句柄高位世代与低位槽位；要求槽为 live 且世代匹配；返回该槽 payload 的绝对偏移（可在 `t` 上用 `bytes.load_u64_le`/`store_u64_le` 访问）；无副作用 | `0`：无效 `t`、`h == 0`、槽位越界、陈旧世代、槽已释放/tombstone、内部偏移不一致 |
| `hslot_free` | `t i64`, `h u64` | `bool` | 校验句柄指向 live 槽且世代匹配后，将槽标为 tombstone、递增世代（回绕跳过 0）、压入自由链表、`live_count` 减 1；不回收 payload 内存 | `false`：无效 `t`、`h == 0`、越界、陈旧句柄、重复释放、空槽 |
| `hslot_live_count` | `t i64` | `u64` | 返回当前 live 槽数量；无副作用 | `0`：无效 `t`（空表也是 0） |
| `hslot_destroy` | `t i64` | `bool` | 校验表头后调用 `bytes.free(t)` 一次性释放槽数组与 payload 区；不修改调用者变量 | `false`：无效/伪造句柄、已销毁句柄；此时不调用 `bytes.free` |

### 4.3 接口一览表

| 名称 | 参数 | 返回 | 说明 | 失败值 |
|---|---|---|---|---|
| `arena_new` | `initial_cap u64` | `i64` | 创建 arena，容量取 2 的幂，最小 256，最大 16 MiB | `0` |
| `arena_alloc` | `a i64`, `size u64`, `align u64` | `u64` | bump 分配并返回缓冲内绝对偏移（`>= 32`） | `0` |
| `arena_reset` | `a i64` | `bool` | 归还全部已用空间，保留容量 | `false` |
| `arena_used` | `a i64` | `u64` | 已用字节数 | `0` |
| `arena_checkpoint` | `a i64` | `u64` | 返回 `32 + used` 回滚标记 | `0` |
| `arena_restore` | `a i64`, `mark u64` | `bool` | 回滚 `used` 到 `mark - 32` | `false` |
| `arena_free` | `a i64` | `bool` | 释放底层 `bytes` 句柄 | `false` |
| `hslot_new` | `cap u64` | `i64` | 创建定长槽位表（cap ∈ [8, 1048576]，2 的幂） | `0` |
| `hslot_alloc` | `t i64`, `payload_size u64` | `u64` | 分配槽位与 payload，返回世代编码句柄 | `0` |
| `hslot_resolve` | `t i64`, `h u64` | `u64` | 解析 live 句柄为 payload 绝对偏移 | `0` |
| `hslot_free` | `t i64`, `h u64` | `bool` | 写 tombstone、递增世代并推入自由链表 | `false` |
| `hslot_live_count` | `t i64` | `u64` | 当前 live 槽数量 | `0` |
| `hslot_destroy` | `t i64` | `bool` | 销毁整张表（槽与 payload 一并释放） | `false` |

## 5. 布局与算法细节

### 5.1 常量（计划）

| 常量 | 值 | 说明 |
|---|---|---|
| `ANL_MEM_MAGIC` | `4705782555407626289`（`0x414E4C4D454D3031`，ASCII 字节 `ANLMEM01`） | arena 头部偏移 0 的 magic |
| `ANL_HSLOT_MAGIC` | `4705782534050630740`（`0x414E4C484C534C54`，ASCII 字节 `ANLHLSLT`） | 句柄表头部偏移 0 的 magic |
| `ANL_MEM_VERSION` | `1`（u64） | 两种头部的布局版本，写入偏移 8 |
| `ANL_MEM_HEADER` | `32`（u64） | arena 头部字节数，也是数据区起始偏移 |
| `ANL_MEM_MIN_CAP` | `256`（u64） | arena payload 容量下限 |
| `ANL_MEM_DEFAULT_CAP` | `256`（u64） | `arena_new(0)` 的初始容量 |
| `ANL_MEM_MAX_CAP` | `16777216`（u64，16 MiB = 2^24） | 单个 arena payload 容量上限；也是句柄表 payload 区上限 |
| `ANL_MEM_ALIGN_MAX` | `16`（u64） | 允许的最大对齐值 |
| `ANL_HSLOT_HEADER` | `64`（u64） | 句柄表头部字节数 |
| `ANL_HSLOT_SLOT` | `32`（u64） | 每个槽位字节数 |
| `ANL_HSLOT_MIN_CAP` | `8`（u64） | 句柄表槽数下限 |
| `ANL_HSLOT_DEFAULT_CAP` | `8`（u64） | `hslot_new(0)` 的初始槽数 |
| `ANL_HSLOT_MAX_CAP` | `1048576`（u64） | 句柄表槽数上限，与 `std.vec64.max_cap` 数值一致 |
| `ANL_HSLOT_STATE_FREE` | `0`（u32） | 从未使用的空槽 |
| `ANL_HSLOT_STATE_LIVE` | `1`（u32） | live 槽 |
| `ANL_HSLOT_STATE_TOMBSTONE` | `2`（u32） | 已释放、在自由链表中的墓碑槽 |
| `ANL_HSLOT_INITIAL_GEN` | `1`（u32） | 新槽首次分配使用的世代号（0 永不作为世代） |

`ANL_MEM_MAX_CAP` 与 `std.vec64.max_cap` 的关系：`std.vec64.max_cap` 是 1048576 个 `u64` 槽位，载荷 8 MiB 加 16 字节头部共 `8388624` 字节，可以完整放入一个 16 MiB arena 中并保留头部；`std.deque` 的最大载荷同样是 8 MiB 加 32 字节头部 `8388640` 字节。`std.strmap` 的 1048576 个 32 字节槽位需要 32 MiB，超过单个 16 MiB arena 上限，因此迁移评估阶段（10(d)）必须决定：要么把 `strmap` 的最大槽数降为 524288（16 MiB 槽数组），要么把 arena 上限提升为可配置/32 MiB 常量并在文档与测试中同步。句柄表最大总占用为 `64 + 1048576*32 + 16777216 = 50331712` 字节（约 48 MiB，含 32 MiB 槽数组与 16 MiB payload）。

### 5.2 arena 布局与算法

单个 arena 是一个 `bytes` 句柄，总逻辑长度恒等于 `32 + cap`，小端字段如下：

| 偏移 | 字段 | 类型 | 初始值/约束 |
|---|---|---|---|
| 0 | `magic` | u64 | `ANL_MEM_MAGIC` |
| 8 | `version` | u64 | `ANL_MEM_VERSION`（=1） |
| 16 | `cap` | u64 | payload 容量（不含 32 字节头部），2 的幂，`[256, 16777216]` |
| 24 | `used` | u64 | 已用字节数（相对偏移 32），约束 `used <= cap` |
| 32.. | 数据区 | 字节 | bump 分配区，总长 `cap` |

**检查点方案（替代独立栈）**：头部固定 32 字节，不存储检查点栈。`arena_checkpoint(a)` 直接返回 `32 + used`，`arena_restore(a, mark)` 校验 `32 <= mark <= 32 + used` 后令 `used = mark - 32`。嵌套检查点天然支持（每个 mark 只是当时的偏移值），LIFO 由调用者按后进先出顺序使用 mark 保证；回滚到比当前 `used` 更大的 mark 或小于 32 的值返回 `false`。该方案避免了在头部放置固定深度栈或额外 `bytes` 句柄。

**对齐规则**：`align` 必须属于 `{1, 2, 4, 8, 16}`；判定条件为 `align >= 1 && align <= 16 && (align & (align - 1)) == 0`，`align == 0`、`3`、`7`、`32` 等均为非法并返回 `0`。对齐计算在 payload 相对坐标 `used` 上进行：`aligned = (used + align - 1) & ~(align - 1)`，需做加法溢出检查（`used > U64_MAX - (align - 1)` 时失败，虽然 `used <= 16 MiB` 使其实际不可达，仍显式检查）。返回偏移为 `32 + aligned`。

**分配算法**（`arena_alloc`，计划）：

1. 用头部校验函数验证 `a > 0`、`bytes.len(a) == 32 + cap`、`magic`/`version` 匹配、`cap` 为 `[256, 16 MiB]` 内 2 的幂、`used <= cap`；失败返回 `0`。
2. 校验 `size != 0` 与 `align ∈ {1,2,4,8,16}`；否则返回 `0`。
3. 计算 `aligned` 与 `end = aligned + size`（checked 加法，溢出返回 `0`）。
4. 若 `end > ANL_MEM_MAX_CAP` 返回 `0`。若 `end > cap`，按 `new_cap = min(cap * 2, ANL_MEM_MAX_CAP)` 倍增直到 `new_cap >= end`；若 `new_cap < end` 返回 `0`；调用 `bytes.reserve(a, 32 + new_cap)` 与 `bytes.set_len(a, 32 + new_cap)`，任一失败返回 `0` 且不修改头部 `used`/`cap`；成功后写入新 `cap`。
5. 新分配区域内容不保证清零（扩容产生的新字节由 `bytes.set_len` 置 0，`reset`/`restore` 复用旧区域保留旧内容）；写入 `used = end` 并返回偏移 `32 + aligned`。
6. 所有偏移加法、`32 + cap`、`cap * 2` 使用显式上界或 checked 运算，禁止回绕。

### 5.3 句柄表布局

句柄表同样是一个 `bytes` 句柄，逻辑长度恒等于 `64 + cap*32 + payload_cap`，分为 64 字节头部、固定 `cap * 32` 字节槽位数组和 `payload_cap` 字节 payload 区。头部字段：

64 字节头部固定为 8 个 `u64` 小端字段（不保留额外字段）：

| 偏移 | 字段 | 类型 | 初始值/约束 |
|---|---|---|---|
| 0 | `magic` | u64 | `ANL_HSLOT_MAGIC` |
| 8 | `version` | u64 | `ANL_MEM_VERSION`（=1） |
| 16 | `cap` | u64 | 槽位数量，2 的幂，`[8, 1048576]` |
| 24 | `live_count` | u64 | 当前 live 槽数，`<= cap` |
| 32 | `free_head` | u64 | 自由链表头编码为 `slot + 1`，`0` 表示空链表，非 0 时满足 `free_head <= cap` |
| 40 | `next_unused` | u64 | 已初始化槽位高水位，`0 <= next_unused <= cap` |
| 48 | `payload_cap` | u64 | payload 区容量（字节），为 0 或 2 的幂且 `<= ANL_MEM_MAX_CAP` |
| 56 | `payload_used` | u64 | payload 区已用字节数，`<= payload_cap` |

payload 区起始偏移 `payload_base = 64 + cap * 32`（`cap` 为 2 的幂且 `>= 8`，故 `payload_base >= 320` 且 8 字节对齐）。槽位区起始偏移 64，每槽 32 字节（4 个 `u64` 槽宽字段）：

| 槽内偏移 | 字段 | 类型 | 语义 |
|---|---|---|---|
| 0 | `state` | u32 | 0=free（从未使用）、1=live、2=tombstone |
| 4 | `generation` | u32 | 当前世代号，取值 `[1, 4294967295]`；新槽初始化为 1 |
| 8 | `payload_off` | u64 | payload 绝对偏移（`>= payload_base`）；free/tombstone 时置 0 |
| 16 | `payload_size` | u64 | 请求的 payload 字节数（`> 0`）；free/tombstone 时置 0 |
| 24 | `next_free` | u64 | 自由链表后继，编码为 `slot + 1`，`0` 表示链表尾；仅 free/tombstone 有意义 |

槽位 `i` 的起始偏移为 `64 + i * 32`，`slot_offset` 乘法在 `i < cap <= 1048576` 范围内（最大偏移 `64 + 1048575*32 < 33554496`）不溢出；仍做边界检查。

### 5.4 句柄编码、世代回绕与自由链表

- **句柄编码**：与 [CONCURRENCY.md](CONCURRENCY.md) 3.1 的约定一致，`0` 永不有效；正句柄为 `(generation << 32) | (slot + 1)`，其中 `slot ∈ [0, cap - 1]`，`slot + 1 ∈ [1, cap]` 占低 32 位，`generation ∈ [1, 0xFFFFFFFF]` 占高 32 位。由于 `generation` 非 0，任何有效句柄非 0；世代与槽位均可用 `shr`/`and` 128 位无关的普通 `u64` 位运算解析。`cap <= 1048576 < 2^32` 保证低 32 位不溢出。
- **分配**：`hslot_alloc(t, payload_size)` 校验表允许分配后，若 `free_head != 0`，取 `slot = free_head - 1`，从槽的 `next_free` 更新 `free_head`；否则若 `next_unused < cap`，取 `slot = next_unused`，`next_unused += 1`，将该槽 `generation` 初始化为 1；否则表满返回 `0`。随后在 payload 区按 8 字节对齐（`payload_base + align_up(payload_used, 8)`）为其分配 `payload_size`；若超出 `ANL_MEM_MAX_CAP` 或 `bytes.reserve`/`set_len` 失败则返回 `0` 并恢复槽位状态（复用的 tombstone 槽按原样放回自由链表，新槽不推进 `next_unused`，不修改 `live_count`）。成功后槽 `state = LIVE`、记录 `payload_off`/`payload_size`、`live_count += 1`，返回 `(generation << 32) | (slot + 1)`。payload 区倍增策略与 arena 相同（2 的幂、上限 16 MiB、初始 0 首次分配按所需最小 2 的幂且不低于 256）。
- **释放与 tombstone**：`hslot_free(t, h)` 解析 `slot = (h & 0xFFFFFFFF) - 1`、`gen = h >> 32`；校验 `h != 0`、`slot < cap`、槽 `state == LIVE`、槽 `generation == gen`、`payload_off` 在合法范围内。成功后：`state = TOMBSTONE`、`payload_off = 0`、`payload_size = 0`、`generation = next_generation(gen)`、`next_free = free_head`、`free_head = slot + 1`、`live_count -= 1`。payload 字节**不回收**，直到 `hslot_destroy`；槽位内存也保留在同一 `bytes` 缓冲内等待复用，从而消除 `anio` 当前无法复用墓碑槽的增长问题。
- **世代递增与回绕**：`next_generation(g u32) -> u32`（模块内部辅助函数，不作为公共 API 承诺）：若 `g == 0xFFFFFFFF` 则返回 `1`（跳过 0 代），否则返回 `g + 1`。`0` 永不写入槽的 `generation`。语义后果：同一槽经过 2^32 - 1 次释放后世代回绕，可能与极旧的句柄发生 ABA 碰撞；在单线程有限运行中视为可接受上限，文档明确记录该限制。单元测试通过直接调用内部辅助 `next_generation` 验证 `0xFFFFFFFF -> 1`、`0 -> 1`、`7 -> 8` 三条规则，并断言所有新分配句柄高 32 位非 0。
- **解析**：`hslot_resolve(t, h)` 校验表头，再校验 `h != 0`、`slot < cap`、槽 `state == LIVE`、`generation == (h >> 32)`，并校验 `payload_base <= payload_off`、`payload_off + payload_size <= payload_base + payload_used <= bytes.len(t)`（checked 加法）；任一不满足返回 `0`，否则返回 `payload_off`。查询无副作用，不修改槽或表头。
- **表头校验**：供所有 `hslot_*` 共用的内部 `valid(t)` 检查：`t > 0`；`bytes.len(t) >= 64`；`magic`/`version` 匹配；`cap` 为 2 的幂且 `[8, 1048576]`；`live_count <= cap`；`free_head == 0 || free_head <= cap`；`next_unused <= cap`；`payload_cap <= ANL_MEM_MAX_CAP`（为 0 或 2 的幂）；`payload_used <= payload_cap`；`bytes.len(t) == 64 + cap*32 + payload_cap`（乘法与加法 checked）。任一不满足返回失败哨兵，不信任外部输入。
- **与 CONCURRENCY 句柄编码的一致性**：`std.mem` 对上层公开的 `hslot_*` 句柄采用与 [CONCURRENCY.md](CONCURRENCY.md) §3.1 相同的 `i64`/`u64` 不透明正句柄 + 世代模型（0 无效、槽下标 + 世代、释放后旧副本立即失效）；`std.mem` 自身返回 `u64` 句柄（因为位编码可能使用最高位），在需要传给接受 `i64` 句柄的 API 时由上层显式 `cast wrap i64`，不改变现有句柄表示选择。句柄表本身不加锁，遵循 [OS_BACKENDS.md](OS_BACKENDS.md) §9 的单线程串行使用约定。

## 6. 安全与不变量

1. **仅 `bytes` 安全原语**：`std.mem` 不使用 `unsafe`、`ptr.*`、`ptr.from_u64`，不产生裸指针，不跨调用保存地址；所有缓冲访问通过 `bytes.len`/`bytes.load_u64_le`/`bytes.store_u64_le`/`bytes.get_u8`/`bytes.set_u8`/`bytes.reserve`/`bytes.set_len`/`bytes.free` 完成，越界或无效句柄由这些原语自身返回默认值/`false`。
2. **句柄头部校验**：每次操作先验证 `h > 0`、`bytes.len` 与头部声明一致、magic 与 version 匹配、cap 范围与 2 的幂、`used <= cap`（arena）或全部计数约束（句柄表）；任何伪造/损坏的 `bytes` 句柄或跨类型（arena 句柄传入 hslot、反之）调用都返回 `0`/`false`，不会读写任意偏移。
3. **checked 算术**：所有偏移、长度、容量计算（`32 + cap`、`cap * 32`、`aligned + size`、`cap * 2`、`payload_base + payload_off + payload_size`、`offset + 8`）在提交状态前做溢出/上界检查，使用 `u64` 无回绕假设；任何检查失败立即返回哨兵且不修改头部。
4. **生命周期绑定**：arena 与句柄表的生命周期绑定到其 `bytes` 句柄；销毁后底层 `bytes` 句柄被释放，调用者继续使用旧 `a`/`t` 时 `bytes.len` 为 0（或句柄已失效）导致 `valid` 失败，所有接口返回失败哨兵；不得把销毁后的句柄传给 `bytes.free` 以外的方法。陈旧 `hslot` 句柄在槽释放后因世代不匹配在 `resolve` 返回 `0`、`free` 返回 `false`；槽被复用后旧句柄仍因世代不同失败。
5. **无状态泄漏（失败路径）**：`arena_alloc` 扩容失败不改 `used`/`cap`；`hslot_alloc` payload 分配失败不消耗槽位或自由链表头；`hslot_free` 仅在完整校验通过后修改槽；`arena_free`/`hslot_destroy` 对校验失败的句柄不调用 `bytes.free`，避免误释放无关 `bytes` 缓冲。
6. **内容不保证清零**：`arena_alloc` 与 `hslot_resolve` 返回的内存可能含旧数据；安全边界由 `bytes` 长度检查保证，不依赖内容清零来防止信息泄露（上层若需要零初始化必须显式写入）。
7. **线程边界**：不引入 `sync`/原子内建，同一 arena/句柄表只允许单线程串行访问；跨线程传递句柄的并发使用遵循 [CONCURRENCY.md](CONCURRENCY.md) 与 [OS_BACKENDS.md](OS_BACKENDS.md) 的未定义行为约定，需由调用者外部同步。

## 7. 失败与错误语义表

`std.mem` 是纯 AnLang 模块，不设置也不读取 `errno`，不新增诊断码；所有失败统一以哨兵返回，调用者不需要也不应检查 `os.errno()`。失败条件逐条如下（对齐 [OS_BACKENDS.md](OS_BACKENDS.md) §9.1 的表格风格）：

| 接口 | 成功 | 失败条件 | 失败值 | 失败时状态 |
|---|---|---|---|---|
| `arena_new` | 正 `i64` 句柄 | `initial_cap > ANL_MEM_MAX_CAP`；`bytes.new` 分配失败；头部写入失败 | `0` | 不留下句柄；已分配缓冲立即 `bytes.free` |
| `arena_alloc` | `u64` 偏移 `>= 32` | `a` 无效/伪造；`size == 0`；`align ∉ {1,2,4,8,16}`；`aligned + size` 溢出；`end > ANL_MEM_MAX_CAP`；`bytes.reserve`/`set_len` 失败 | `0` | `used` 与 `cap` 不变；`bytes.reserve`/`set_len` 失败时底层缓冲保持不变 |
| `arena_reset` | `true` | `a` 无效/伪造/已释放 | `false` | 不修改任何字节 |
| `arena_used` | `u64`（可为 0） | `a` 无效/伪造/已释放 | `0` | 无副作用 |
| `arena_checkpoint` | `u64`（`32 + used`，空 arena 为 32） | `a` 无效/伪造/已释放 | `0` | 无副作用 |
| `arena_restore` | `true` | `a` 无效/伪造/已释放；`mark < 32`；`mark > 32 + used` | `false` | `used` 不变 |
| `arena_free` | `true` | `a` 无效/伪造/已释放 | `false` | 不调用 `bytes.free` |
| `hslot_new` | 正 `i64` 句柄 | `cap > ANL_HSLOT_MAX_CAP`；`bytes.new` 分配失败；头部写入失败 | `0` | 已分配缓冲立即释放 |
| `hslot_alloc` | 非 0 `u64` 句柄 | `t` 无效/伪造/已销毁；`payload_size == 0`；表满；payload 超 `ANL_MEM_MAX_CAP` 或 offset 溢出；`bytes.reserve`/`set_len` 失败 | `0` | 槽位状态、自由链表、`next_unused`、`live_count`、`payload_used` 均不变 |
| `hslot_resolve` | payload 绝对偏移 `>= payload_base` | `t` 无效/伪造；`h == 0`；低 32 位解码越界；槽非 LIVE；世代不匹配；内部偏移/长度越界 | `0` | 无副作用 |
| `hslot_free` | `true` | `t` 无效/伪造；`h == 0`；越界槽；槽非 LIVE（已释放/空槽）；世代不匹配（陈旧/重复释放） | `false` | 槽与表头不变 |
| `hslot_live_count` | `u64`（可为 0） | `t` 无效/伪造/已销毁 | `0` | 无副作用 |
| `hslot_destroy` | `true` | `t` 无效/伪造/已销毁 | `false` | 不调用 `bytes.free` |

补充约定：

- 无静态诊断码变更；类型错误、效果错误继续由现有验证器按 [VALIDATOR.md](VALIDATOR.md) 现有规则报告，本设计不触及验证器。
- 失败哨兵存在语义重合（例如空 arena 的 `arena_used` 为 0、空表 `hslot_live_count` 为 0、空 arena 的 `arena_checkpoint` 为 32 而非 0），调用者需按接口文档区分为“有效 0 值”还是“失败”；`arena_checkpoint` 特意返回 `32 + used` 以消除“空 arena 检查点 0”与失败 0 的冲突。
- 测试只断言哨兵值与具体输出行，不依赖 `errno`。

## 8. 使用示例

以下示例示意已实现的 `std.mem` 公开 API（模块位于 `anlang/lib/std/mem.anl`，完整签名与语义见 [STDLIB.md](STDLIB.md) `std.mem` 小节），测试按现有 smoke 测试做法使用运行时绝对路径。

### 8.1 arena 批量分配与 checkpoint/restore

```anl
(anl 1
  (module mem_arena_example)
  (import "anlang/lib/std/mem.anl"
    (only arena_new arena_alloc arena_used arena_checkpoint arena_restore arena_free))
  (import "anlang/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    (let a (call arena_new (const u64 1024)))
    (if (eq a (const i64 0)) (do (return (const u32 1))) (do))
    (let p1 (call arena_alloc a (const u64 24) (const u64 8)))  ; 偏移 32
    (let p2 (call arena_alloc a (const u64 5) (const u64 1)))   ; 偏移 56
    (let mark (call arena_checkpoint a))                          ; 32 + 29 = 61
    (let p3 (call arena_alloc a (const u64 16) (const u64 16))) ; 对齐到 32，偏移 64
    ; 失败时回滚到 mark，后续分配重新复用偏移 64 起的区域
    (let ok (call arena_restore a mark))
    (let p4 (call arena_alloc a (const u64 1) (const u64 8)))   ; 再次得到偏移 64
    (if (and ok (eq p1 (const u64 32)) (eq p2 (const u64 56)) (eq p3 (const u64 64)) (eq p4 (const u64 64)))
      (do (call println_string "arena_example ok"))
      (do (call println_string "arena_example fail")))
    (let freed (call arena_free a))
    (if freed (do (return (const u32 0))) (do (return (const u32 1)))))
```

### 8.2 句柄表创建、分配、解析、释放与陈旧句柄验证

```anl
(anl 1
  (module mem_handles_example)
  (import "anlang/lib/std/mem.anl"
    (only hslot_new hslot_alloc hslot_resolve hslot_free hslot_live_count hslot_destroy))
  (import "anlang/lib/std/string.anl" (only println_string))
  (fn main (params) (ret u32) (effects io alloc abort)
    (let t (call hslot_new (const u64 8)))
    (if (eq t (const i64 0)) (do (return (const u32 1))) (do))
    (let h1 (call hslot_alloc t (const u64 16)))     ; 非 0；payload 偏移 >= 64 + 8*32 = 320
    (let off (call hslot_resolve t h1))
    (let st (bytes.store_u64_le t off (const u64 42)))
    (let freed (call hslot_free t h1))               ; true
    (let stale_off (call hslot_resolve t h1))        ; 0（世代不匹配）
    (let double_free (call hslot_free t h1))         ; false
    (let h2 (call hslot_alloc t (const u64 16)))     ; 复用槽，高 32 位世代递增
    (let off2 (call hslot_resolve t h2))
    (if (and st freed (eq stale_off (const u64 0)) (not double_free)
             (ne h1 h2) (eq (call hslot_live_count t) (const u64 1))
             (ge off2 (const u64 320)))
      (do (call println_string "handles_example ok"))
      (do (call println_string "handles_example fail")))
    (let gone (call hslot_destroy t))
    (if gone (do (return (const u32 0))) (do (return (const u32 1)))))
```

### 8.3 把 `strmap` 式节点迁移到 arena 的示意

```anl
(anl 1
  (module mem_strmap_sketch)
  (import "anlang/lib/std/mem.anl"
    (only arena_new arena_alloc arena_checkpoint arena_restore arena_free))
  ; 计划中的节点布局（32 字节）：tag@0、key_off@8、key_len@16、value@24
  (fn alloc_node (params (a i64) (tag u64) (key_off u64) (key_len u64) (value u64))
    (ret u64) (effects alloc)
    (let off (call arena_alloc a (const u64 32) (const u64 8)))
    (if (eq off (const u64 0)) (do (return (const u64 0))) (do))
    (let ok1 (bytes.store_u64_le a off tag))
    (let ok2 (bytes.store_u64_le a (add off (const u64 8)) key_off))
    (let ok3 (bytes.store_u64_le a (add off (const u64 16)) key_len))
    (let ok4 (bytes.store_u64_le a (add off (const u64 24)) value))
    (if (and ok1 (and ok2 (and ok3 ok4))) (do (return off)) (do (return (const u64 0)))))

  (fn main (params) (ret u32) (effects io alloc abort)
    (let a (call arena_new (const u64 4096)))
    (if (eq a (const i64 0)) (do (return (const u32 1))) (do))
    (let mark (call arena_checkpoint a))
    (let n1 (call alloc_node a (const u64 2) (const u64 0) (const u64 3) (const u64 7)))
    (let n2 (call alloc_node a (const u64 2) (const u64 4) (const u64 2) (const u64 9)))
    ; 插入失败路径：回滚到 mark，节点区域可整体重新使用
    (let rollback (call arena_restore a mark))
    (let after (call alloc_node a (const u64 2) (const u64 8) (const u64 1) (const u64 1)))
    (let freed (call arena_free a))
    (if (and (ne n1 (const u64 0)) (ne n2 (const u64 0)) rollback freed
             (eq after mark))
      (do (return (const u32 0))) (do (return (const u32 1)))))
```

节点与键区迁入 arena 后，单个映射只需保存 arena 句柄加根节点偏移和可选的 arena 自由链表头；`strmap` 当前的 `tomb` 计数可保留用于负载因子判断，但不再需要为每个节点单独释放。

## 9. 与现有模块及 anio 的迁移计划

分阶段推进，每阶段独立可验收，不删除现有内建、不放宽测试，文档同步与子模块提交顺序遵守仓库约定（`anlang` 子模块内文件先提交并更新指针，再在父仓库同步文档/同步门禁期望）。

| 阶段 | 交付物 | 验收命令（在仓库根目录运行） |
|---|---|---|
| 10(a) | 本文档 `docs/STDLIB_MEM.md`（设计草案，不创建模块、不改代码） | `wc -l docs/STDLIB_MEM.md`；`grep -c '^## ' docs/STDLIB_MEM.md`；相对链接检查脚本对 `docs/STDLIB_MEM.md` 全部链接通过；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make -j4`；`make test`；`make consistency-test`；`make sync-test` |
| 10(b) | **已实现**：创建 `anlang/lib/std/mem.anl` 的 arena 子面（`arena_new`/`arena_alloc`/`arena_reset`/`arena_used`/`arena_checkpoint`/`arena_restore`/`arena_free`）；新增 `tests/mem_arena_smoke.py`（双后端 + 负例 + 精确输出断言）；在 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 增加 `std.mem` 章节并保持字节一致，`scripts/check_sync.py` 模块计数更新为 43（子模块先提交，父仓库更新指针与文档） | `make -j4`；`make test`；`python3 tests/mem_arena_smoke.py`（计划）；`make mem-test`（既有运行时内存门禁保持通过）；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 10(c) | **已实现**：在 `mem.anl` 增加句柄表子面（`hslot_new`/`hslot_alloc`/`hslot_resolve`/`hslot_free`/`hslot_live_count`/`hslot_destroy`）与内部 `next_generation`；新增 `tests/mem_handles_smoke.py`（双后端、陈旧/重复释放、表满、payload 增长、世代回绕辅助函数、精确输出行）；同步 `docs/STDLIB.md`/`anlang/docs/STDLIB.md` 与同步门禁（仍为 43 个模块） | `make -j4`；`make test`；`python3 tests/mem_arena_smoke.py`；`python3 tests/mem_handles_smoke.py`（计划）；`make sanitize`；`make mem-test`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 10(d1) | **已完成**：在本文档新增 §13 迁移评估（逐模块现状/最坏占用/收益/风险/决策、`std.strmap` 容量冲突决策、推荐顺序与验收命令、非目标）；不修改任何 `.anl` 模块、测试、构建或同步脚本 | `wc -l docs/STDLIB_MEM.md`；`grep -n '^## ' docs/STDLIB_MEM.md`；相对链接检查对 `docs/STDLIB_MEM.md` 全部通过；`make -j4`；`make test`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 10(d2) | **已实现**：`std.strmap` 槽位存储迁移到 1–2 个 `std.mem` arena 段（按 §13.3；外层 64 字节头、独立 `keys` 缓冲、公开 API 与既有测试输出不变）；`valid` 通过 `std.mem.valid` 校验 1–2 个 arena 的 magic/version/容量/长度并拒绝伪造/重复句柄，同时要求键句柄存活且 `keylen == bytes.len(keys)`；`rehash` 提交失败回滚头部、`clear`/`zero_segments` 修改前预校验容量与键句柄存活以保证失败路径不部分修改；新增 `tests/strmap_arena_smoke.py`（`make strmap-test` 运行既有 `tests/strmap_smoke.py` + 新测试，`make strmap-arena-test` 单独运行，标记 `STRMAP_ARENA_OK`）；同步 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`Makefile`、CI、`scripts/check_sync.py`、`CHANGELOG.md` 与证据仪表盘；详细记录见 §13.6（`anlang` 子模块提交 `e0ffcfb`） | `make -j4`；`make strmap-test`（输出含 `strmap smoke ok` 与 `STRMAP_ARENA_OK`，原生 ASan/LSan clean）；`make test`；`make sanitize`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 10(d3..) | **计划**：按 §13.4 的决策与顺序实施的剩余迁移子阶段（`10(d3)` `std.vec64`、`10(d4)` `std.deque`、`10(d5)` `std.json`/`anjson` 节点区为条件触发/暂缓；`anio` 在独立仓库实施并只在本文记录契约与提交指针）；每个子阶段保持公开 API 与既有测试输出不变；涉及模块文档/同步规则时更新 `docs/STDLIB.md`、`scripts/check_sync.py` 期望、README/MCP/技能描述 | 各子阶段验收命令见 §13.4；整体门禁沿用原 10(d) 全量清单：`make -j4`；`make test`；`make sanitize`；`make debug-test`；`make mcp-test`；`make sync-test`；`make provider-test`；`make consistency-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`node editors/vscode/test/extension_smoke.js`；`node editors/vscode/test/dap_smoke.js`；`make bench`（基线不得随意更新） |

阶段依赖与风险控制：

- 10(b) 先交付 arena 并让 `tests/mem_arena_smoke.py` 通过，验证头部校验、对齐、增长上限与 checkpoint/restore，再在 10(c) 复用同一校验风格实现句柄表。
- 10(c) 的 `hslot_free` 只递增世代并复用槽位，不回收 payload；是否引入 payload 回收留待 10(d) 评估，不在本设计内隐性改变语义。
- 10(d) 的每个模块迁移都保持原模块公开 API 与既有测试输出不变（`tests/vec64_smoke.py`、`tests/strmap_smoke.py`、`tests/json_*.py` 不得放宽断言）；无法同步的模块保持原实现，不在未评估前强行迁移。
- `anio` 的 tombstone 泄漏修复是独立仓库工作，仅作为 `std.mem` 句柄子面的复用方；本文只记录契约与一行引用，不复制其实现细节。

## 10. 测试计划

现有 `tests/vec64_smoke.py`/`tests/strmap_smoke.py` 的模式作为模板：Python 测试脚本在临时目录写入 `.anl` 源文件，以运行时绝对路径导入 `anlang/lib/std/mem.anl` 与 `anlang/lib/std/testing.anl`，先后用 `build/anlangc run`（解释器）和 `build/anlangc build` + 执行原生二进制（原生后端）运行，断言两者输出一致。

断言要求：

- 每个测试程序向 stdout 打印明确的结果行（如 `arena_basic ok`、`arena_used=48`、`handles_stale ok`、`live=1`），Python 侧逐行精确断言这些行与返回码，不仅检查 rc；失败时打印原始 stdout/stderr。
- 测试覆盖成功与失败路径，且所有成功创建的 arena/句柄表在正常与失败分支都调用 `arena_free`/`hslot_destroy`；配合 `make sanitize`（ASan/UBSan）与现有 `make mem-test` 运行时内存门禁，保证无泄漏、无未定义行为。

负例与边界清单（计划）：

| 类别 | 用例 | 期望 |
|---|---|---|
| arena 参数 | `align` 取 `0`、`3`、`7`、`32`、`64`；`size == 0`；无效/伪造 `a`（包括 `0`、负数、普通 `bytes.new` 句柄） | `arena_alloc`/`arena_reset`/`arena_restore`/`arena_free` 返回 `0`/`false`，且不修改原缓冲 |
| arena 对齐 | 依次以 `align = 1,2,4,8,16` 与奇数 `size` 分配（如 24、5、1、16） | 返回偏移满足对齐且与示例一致：`32`、`56`、`64` 等 |
| arena 检查点 | 空 arena checkpoint 应为 `32`；`restore(0)`、`restore(31)`、`restore(used + 33)` 失败；嵌套 checkpoint 逆序恢复；恢复后 `used` 正确且再次分配复用偏移 | 返回 `false`/预期 `used`，不得越界 |
| arena 上限/溢出 | `arena_new(16777217)` 失败；在 arena 中反复分配直到超过 `ANL_MEM_MAX_CAP`；用大 `size`（如 `18446744073709551615`）测试 checked 加法 | 返回 `0`/`false`，`used` 不变，不崩溃 |
| arena 复用内容 | `reset`/`restore` 后读取旧偏移区域 | 反映旧字节未被清零（文档语义），测试不依赖清零 |
| 句柄表参数 | `hslot_new(1048577)` 失败；`hslot_new(0)` 得到 8 槽；普通 `bytes.new` 句柄传给 `hslot_*`；`t == 0`；`hslot_alloc(t, 0)` 失败 | 返回 `0`/`false`，不破坏其他缓冲 |
| 句柄表满 | `cap = 8` 的表中分配 8 个句柄后第 9 个失败；释放 1 个后再分配成功且复用原槽；`hslot_live_count` 依次为 8→7→8 | 第 9 次返回 `0`，复用后 `live_count` 精确匹配 |
| 句柄表陈旧/重复 | 分配 `h1`、释放、`resolve(h1)` 返回 0、再次 `free(h1)` 返回 false；分配 `h2` 复用槽后 `resolve(h1)` 仍返回 0、`resolve(h2)` 非 0；篡改句柄高位世代、低位槽位为 0/`cap`/`cap+99` | `resolve` 返回 `0`，`free` 返回 `false` |
| 句柄表 payload | 分配 16 字节写入并读回；多次分配触发 payload 区倍增；单次 `payload_size = 16777217` 失败；累计 payload 超过 16 MiB 失败且已分配槽与计数不变 | 数据可读回、失败哨兵正确、状态不部分修改 |
| 句柄表世代回绕 | 直接测试内部辅助 `next_generation`：`4294967295 -> 1`、`0 -> 1`、`7 -> 8`；断言所有分配句柄高 32 位非 0 | 按规则返回且 0 永不出现为世代 |
| 句柄表销毁 | `hslot_destroy(t)` 返回 true；再次销毁与销毁后 `resolve`/`free`/`live_count` 均返回失败哨兵/0 | 不崩溃、不重复 `bytes.free` |
| 双后端一致性 | 以上所有 `.anl` 测试输出在 `build/anlangc run` 与原生二进制下逐行一致 | 两后端 stdout 完全相同，Python 断言精确行 |
| 既有门禁 | `make test`、`make sanitize`、`make mem-test`、`make consistency-test`、`make sync-test` 与 `diff -q docs/STDLIB.md anlang/docs/STDLIB.md` | 全部通过且现有测试零修改 |

## 11. 开放问题

1. **与 GC/引用计数路线的关系**：[MEMORY.md](MEMORY.md) 的 Limits 提到未来可能是引用计数字符串或显式 builder/arena API。`std.mem` 只承诺显式 arena 与句柄表，不实现自动回收；若未来引入引用计数或 GC，`arena` 与 `hslot` 是否成为其底层存储、还是保持独立供 FFI/长生命周期对象使用，需要单独设计与文档同步。
2. **arena 与句柄表是否应共享统一句柄空间**：当前两者都用 `bytes` 句柄，靠头部 `magic`/`version` 区分，调用者可能误传类型而获得失败哨兵；是否需要 `std.mem` 自己维护类似 `std.async` 的有界对象句柄表来分配 `arena`/`hslot` 句柄（与 [CONCURRENCY.md](CONCURRENCY.md) 的单一编码一致），以及是否值得为此引入额外间接层，尚未决定。
3. **跨线程约束与未来同步**：本设计明确不提供原子操作或锁，单线程串行使用；若 `std.thread` 需要共享 arena/句柄表，采用每线程独立 arena、外部 `std.sync` 包装，还是在 `std.mem` 内加锁定版本，留待并发需求明确后再定。
4. **`align` 上限与向量化需求**：当前只允许 `{1,2,4,8,16}`，不覆盖 32/64 字节（如 AVX2 32 字节对齐）；是否扩展 `align` 集合或在 32 字节对齐需求出现时新增专用接口，需要结合 `std.simd`/后端性能测试决定。
5. **容量常量取值依据**：`ANL_MEM_MAX_CAP = 16 MiB`、`ANL_HSLOT_MAX_CAP = 1048576` 与 `std.vec64.max_cap` 对齐并限制单表最坏占用约 48 MiB；`std.strmap` 满槽（1 MiB × 32 字节 = 32 MiB）无法放入单个 16 MiB arena，10(d) 迁移前需要决定是降低模块上限、提高 arena 上限，还是允许 `strmap` 使用多个 arena 段。
6. **tombstone payload 回收**：句柄表在 `hslot_destroy` 前不回收已释放槽的 payload，长期频繁 alloc/free 仍会累积 payload；是否需要 per-slot payload 自由链表或压缩/重建接口，取决于 `anio` 迁移后的实测行为与复杂度收益。
7. **失败哨兵与 result 风格**：接口沿用现有 `std.vec64` 的 `0`/`false` 哨兵以保持风格一致；[STDLIB_DESIGN.md](STDLIB_DESIGN.md) 允许在 ABI 合适处采用 result 风格错误，未来是否新增 `*_result` 风格包装而不破坏现有函数，需要与同步门禁一并评估。

## 12. 参考与术语表

参考资料：

- [STDLIB.md](STDLIB.md)：现有 42 个标准库模块的公开 API 与 `bytes.*` 原语约定（`bytes.new`、`bytes.reserve`、`bytes.set_len`、`bytes.load_u64_le`、`bytes.store_u64_le`、`bytes.free` 等）。
- [STDLIB_DESIGN.md](STDLIB_DESIGN.md)：AnLang 原生风格、显式生命周期、性能原则与规划中的 `std.mem` 条目。
- [MEMORY.md](MEMORY.md)：当前字符串与运行时内存策略（`anl_str_head` 进程生命周期 arena）及其不逐项回收的上限。
- [RAW_MEMORY.md](RAW_MEMORY.md)：裸指针安全边界；`std.mem` 不进入该边界。
- [CORE_TEXT.md](CORE_TEXT.md)：Core IR 文本格式；本设计不新增 Core 指令或文本语法。
- [CONCURRENCY.md](CONCURRENCY.md)：§3.1 句柄表示选择（`i64` 不透明句柄、0 无效、下标 + 世代、释放后旧句柄立即失效）与非 Copy 语义的句柄表约束。
- [`std.os` 平台后端设计](OS_BACKENDS.md)：§9.1 错误返回值约定表与 §11 分阶段计划表格风格，以及单线程串行使用句柄的约定；本文的失败语义表与迁移计划表沿用其格式。
- `std.vec64`/`std.deque`/`std.strmap`/`std.json`（`anlang/lib/std/` 与 `anlang/lib/vendor/anjson/anjson.anl` 现状）及 `anio` 独立仓库（仅作 `std.mem` 句柄子面的复用方引用）。

术语表：

| 术语 | 定义 |
|---|---|
| arena | 基于单个 `bytes` 句柄的 bump 分配区，支持 `reset` 与 LIFO `checkpoint`/`restore` |
| 检查点标记（mark） | `arena_checkpoint` 返回的 `32 + used`，供 `arena_restore` 回滚 |
| 世代（generation） | 每槽 `u32` 版本号，初始 1，释放时递增并在 `0xFFFFFFFF` 后跳过 0 回绕到 1 |
| 句柄（handle） | `u64` 值 `(generation << 32) | (slot + 1)`，0 保留为无效/失败 |
| tombstone（墓碑槽） | 已释放但保留槽位并挂在自由链表上的槽，payload 内存直到销毁前不回收 |
| 自由链表 | 通过槽内 `next_free`（`slot + 1` 编码）与头部 `free_head` 串联的槽位复用链 |
| 失败哨兵 | 纯 AnLang 无 `errno` 时统一使用的 `0`/`false` 返回约定 |
| 有界句柄表 | 槽数固定为 `[8, 1048576]` 内 2 的幂、表满时分配返回 0 而不无界扩容的句柄表 |

## 13. 迁移评估（10(d1)）

本节是阶段 10(d1) 的迁移评估与决策记录。本阶段只新增文档，不修改任何 `.anl` 模块、测试、Makefile 或同步脚本。以下字节数与源码行号均按 10(d1) 时点工作树核对；`std.mem` 的容量常量与布局以 `anlang/lib/std/mem.anl` 为准（模块最大 payload 容量 `16777216` 字节、arena 头 `32` 字节，见 `anlang/lib/std/mem.anl:4-14`；句柄表头 `64` 字节、每槽 `32` 字节、最大 `1048576` 槽、总长校验上限 `50331712` 字节，见 `anlang/lib/std/mem.anl:155-173,192-200`）。

### 13.1 评估口径

- 迁移子阶段的统一契约：**公开 API 签名、返回值/失败哨兵语义与既有测试输出保持不变；只替换内部存储与校验实现**。不得修改 `tests/vec64_smoke.py`、`tests/containers_smoke.py`、`tests/strmap_smoke.py`、`tests/json_*.py` 的断言或期望输出。
- `std.mem` arena 是单个 `bytes` 句柄内的 bump 区（`anlang/lib/std/mem.anl:51-113`）：容量为 2 的幂且位于 `[256, 16777216]` 字节，**不支持已分配块原地扩容**，也没有单块释放；`checkpoint`/`restore` 只按整区回退。
- `hslot_*` 是带世代号的有界槽表（`anlang/lib/std/mem.anl:155-173,196-200`），适用于拥有共享对象表的调用方；`vec64`/`deque`/`strmap`/`json` 的句柄都是每个容器独立创建，没有模块级共享句柄表，因此本评估不把“容器句柄世代化”作为可无 API 变化实现的收益。
- “最坏字节”按模块声明上限与固定头部计算；键缓冲或 DOM 节点数没有硬上限的模块单独注明。

### 13.2 逐模块评估表

| 模块（优先级序） | 当前存储/布局（源码行） | 最坏字节 | 能否放入 16 MiB arena | 预期收益 | 风险/阻塞 | 结论与建议阶段 |
|---|---|---|---|---|---|---|
| `std.vec64` | 单个 `bytes` 缓冲：16 B 头（偏移 0 容量、偏移 8 长度）+ `cap*8` 元素槽，槽偏移 `16+idx*8`（`anlang/lib/std/vec64.anl:4-10,13-26`）；`new` 把容量夹取到 `[8,1048576]` 后一次 `bytes.new`（`:60-77`）；`grow`/`grow_to` 用 `bytes.reserve` 原地倍增（`:27-58`） | 逻辑上界 `16 + 1048576*8 = 8,388,624` 字节；若头与槽整块放入单 arena，超过 2^23 仅 16 字节，arena 容量需取 16,777,216 字节；若只把槽放入 arena 且头留在外层，槽区 8,388,608 字节 + 16 字节头。最小实例 8 槽目前 80 字节，arena 最小 payload 为 256 字节（加 32 字节 arena 头即 288 字节，外层头方案约 304 字节） | 是（逻辑上界小于 16 MiB；整块方案需 16 MiB 容量，槽区单放可恰好 8 MiB） | 复用 arena 头部校验/长度校验，减少 `valid`/`grow` 重复代码；无 tombstone/泄漏可消除；分配次数不降（外层头方案 +1 次分配与一层间接访问）；缓存局部性不改善 | arena 不能原地扩容：同 arena 中倍增追加会保留旧块，从 8 槽到上限的累计槽块 `2,097,144*8 = 16,777,152` 字节加 16 字节头为 `16,777,168` 字节，距上限仅剩 48 字节；当前 `new` 允许任意非 2 的幂初始容量（`vec64.anl:63-65`），例如 `new(100000)` 的倍增序列累计 `2,548,576*8 = 20,388,608` 字节，超过 16 MiB 会提前失败；改为外层头+每次新建/释放 arena 会增加分配和间接访问；独立容器无共享表，无法获得世代号收益 | 暂不迁移；建议阶段 `10(d3)`（暂缓，仅在出现共享校验实现或测量证明收益大于开销时再评估） |
| `std.deque` | 单个 `bytes` 缓冲：32 B 头（偏移 0 容量、8 长度、16 环头、24 保留，`anlang/lib/std/deque.anl:8-27`）+ `cap*8` 元素槽，槽偏移 `32+slot*8`；`new` 夹取 `[8,1048576]` 后 `bytes.new` 并清零（`:67-89`）；`grow` 用 `bytes.reserve` 扩容、补零并按模重排环元素（`:29-65`） | 逻辑上界 `32 + 1048576*8 = 8,388,640` 字节；整块单 arena 因超过 2^23 仅 32 字节需 16,777,216 字节容量；仅槽 arena 8,388,608 字节 + 32 字节头。最小实例 8 槽 96 字节 -> arena 最小 288 字节或外层头 320 字节 | 是（逻辑上界小于 16 MiB；整块方案需 16 MiB 容量，槽区单放可恰好 8 MiB） | 与 `vec64` 相同：共享头部/长度校验，无 tombstone/泄漏，分配次数不降，缓存局部性无改善 | 与 `vec64` 相同的 arena 不可原地扩容与非 2 的幂初始容量累计超限风险；此外 `grow` 还需把环形重排（`:44-60`）改写到新块偏移并处理失败回滚；外层头+arena 替换方案增加一次分配/间接访问；无世代号收益 | 暂不迁移；建议阶段 `10(d4)`（暂缓，依赖 `10(d3)` 的设计结论；若 `10(d3)` 放弃则本项同样不启动） |
| `std.strmap` | 64 B 头 `bytes` 句柄（偏移 0 magic、8 cap、16 cnt、24 tomb、32 slots 句柄、40 keys 句柄、48 keylen、56 保留；`anlang/lib/std/strmap.anl:38-76,276-320`）+ 独立 `slots` `bytes` 缓冲（32 B/槽，`:12-14`，`cap*32` 字节，`:282-283`）+ 独立 `keys` `bytes` 缓冲（初始 16 字节，随键字节 `append_range` 增长，`:289,365`）；`rehash` 新建 slots/keys 并释放旧缓冲（`:192-274`） | 槽数组上界 `1048576*32 = 33,554,432` 字节（32 MiB）+ 64 B 头 = `33,554,496` 字节；`keys` 缓冲无硬上限，最坏随全部键字节增长（总占用因此无固定上界） | 单 arena 否（32 MiB 超过 16 MiB）；按 §13.3 拆成两段后每段 `524288*32 = 16,777,216` 字节，恰等于上限，可行 | 槽数组统一使用 arena magic/长度校验；`rehash` 本来就是整块替换 slots，与 bump 分配模型相容；不消除 tombstone（墓碑是槽内逻辑标记，已有插入复用与 rehash 压缩），分配次数基本不变（两段时多 1 个 arena 头），缓存局部性基本不变；主要收益是基础设施统一与后续演进，性能需测量确认不回退 | 双段访问需增加段选择分支与固定偏移 +32；`valid` 必须用 arena 校验验证 1–2 个段句柄并拒绝伪造/重复句柄；头偏移 56 目前为保留字段（`strmap.anl:313`，`valid` 未解释它 `:38-76`）需承载第二段句柄；`keys` 仍为无上限 `bytes`；最大占用比现状多两个 32 字节 arena 头（+64 字节）；rehash/清空失败路径须保持不部分修改 | 可迁移；建议阶段 `10(d2)`（首个实施子阶段），按 §13.3 决策执行 |
| `std.json` / `anjson` 节点区 | `std.json` 是 vendored `anjson` 的薄适配层（`anlang/lib/std/json.anl:2-12`；`anlang/lib/vendor/anjson/anjson.anl:1` 记录 vendored 提交）。DOM 句柄是 `vec<u32>`：12 个 u32（48 B）头（magic、源句柄、源长度、根节点、节点数、pin、数组缓存、路径缓存；`anjson.anl:770-773`）+ 从下标 12 起每节点 4 个 u32（16 B，`:774-779`），节点经 `vec.append_u32_4` 追加（`:1001-1006`）；解析按输入长度估算初始容量（`:1491-1503`）；转义字符串另建 u32-per-byte 源缓冲（`:780,893`）；数组缓存初值 32 个 u32（128 B，`:1612-1620`），路径缓存固定 224 个 u32（896 B，`:1702-1712`） | 节点区 `48 + 16*N` 字节且 `N` 无模块级上限（输入长度上限 `2147483000` 字节，`:1340`），最坏远超 16 MiB；16 MiB arena payload 最多容纳 `floor((16777216-48)/16) = 1,048,573` 个节点，紧凑 JSON（约 2 输入字节/节点）约 2 MiB 输入即可超过；源缓冲另占最多 4 B/解码字节，解析期间还 `str.pin` 固定输入串（`:1508`） | 否（小输入可放下，大输入无保证，且节点区+源缓冲合计更早触顶） | 仅统一分配器；现有节点 `vec` 已有单缓冲紧凑布局、倍增与批量追加原语；无 tombstone/泄漏/世代收益（`free_handle` 整块释放各 vec，`:1959-1976`）；改为 arena bump 需逐节点偏移管理，可能丢失批量写入收益 | 16 MiB 上限会引入当前模块不存在的输入规模限制，大 JSON/大转义字符串提前失败；源缓冲与节点区叠加；文件由 `scripts/vendor_anjson.sh` 从外部仓库同步，需要上游协调；`std.json` 导出面与 `json_*.py` parity 测试覆盖广；`vec.append_u32_4` 热路径性能风险 | 暂不迁移；建议阶段 `10(d5)`（条件触发：先确定输入规模上限或多段/可扩展存储方案并完成基准测量，且上游接受；当前不排期） |
| `anio`（外部仓库） | 独立仓库 `Antruly/anio`；本仓库契约：依赖方向 `std.os <- anio <- std.anio` 保持无环，使用 `std.mem` `hslot_*` 替换其对象/句柄表以消除墓碑槽无法复用导致的持续增长（见 §3 第 4 条与 §9）；本仓库只记录契约，不复制其内部实现 | 外部现状未在本仓库测量；替换后单表上限由 `hslot` 常量决定：64 B 头 + 最多 `1048576*32 = 33,554,432` 字节槽 + 最多 `16,777,216` 字节 payload = `50,331,712` 字节（`anlang/lib/std/mem.anl:155-173,192-200`） | 不适用：句柄表是独立句柄而非单个 arena；payload 区上限 16 MiB，但含槽数组的单表最坏约 48 MiB | 真正消除的 tombstone 泄漏：释放后槽位进入自由链表复用；世代号使旧句柄立即失效，避免 ABA/use-after-free | `hslot_free` 不回收 payload，直到 `hslot_destroy`，长期频繁 alloc/free 仍会推高 payload 高水位（§11 第 6 条留待实测）；世代号 2^32-1 次释放后回绕的理论 ABA；u64 句柄传 i64 API 需显式 `cast wrap i64`；修改必须在外部仓库单独提交并记录指针 | 在外部仓库实施，本仓库不改代码、不排本地阶段号；仅保留契约与一行引用 |

### 13.3 `std.strmap` 容量冲突决策

**决策**：保留 `ANL_MEM_MAX_CAP = 16 MiB` 不变，采用“**把 `strmap` 槽位存储拆分到 1–2 个 arena 段**”的方案（不降低 `strmap` 最大槽数，也不提高 arena 上限）：

- 当 `cap <= 524288` 时，槽数组放在一个 arena 段中，载荷 `cap*32 <= 16,777,216` 字节，且 `cap` 为 2 的幂、槽宽 32 字节，因此每段载荷也是不低于 256 字节的 2 的幂，恰好满足 arena 容量约束（`anlang/lib/std/strmap.anl:4-14,196-198,280-283`；`anlang/lib/std/mem.anl:4-14,51-71`）。
- 当 `cap = 1048576` 时，拆为两个各 `524288` 槽的段，每段槽载荷 `524288*32 = 16,777,216` 字节，恰等于 `ANL_MEM_MAX_CAP`；每段的 `bytes` 句柄还包含独立的 32 字节 arena 头（不占用 payload 配额）。
- `strmap` 的 64 字节外层头仍是 `bytes` 句柄，保持 `magic`/`cap`/`cnt`/`tomb`/`keys`/`keylen` 字段语义；偏移 32 指向第一段 arena，偏移 56（10(d1) 时的保留字段；10(d2) 已实施为第二段 arena 句柄，仅 `cap == 1048576` 时非 0，`valid` 校验其非 0 且与 `h`/`seg1`/`keys` 互异；见 §13.6）用于第二段 arena 句柄；`keys` 缓冲仍保留为独立 `bytes`（键总字节无上限）。
- 槽访问偏移从槽数组缓冲偏移 0 改为对应 arena 段的 `32 + slot*32`（或按段内槽号计算），单段时不增加分支；两段时按 `slot < 524288` 选择段。

**理由**：

1. 保持公开容量契约：`max_cap = 1048576` 与 `new(1048577) == 0` 的既有行为不变（`anlang/lib/std/strmap.anl:4-6,276-279`；`tests/strmap_smoke.py:28`），不需要把最大的公开容量降为 `524288`，也不需要改写 `docs/STDLIB.md` 中的 `std.strmap` 契约。
2. 不需要提高 `ANL_MEM_MAX_CAP`：其余模块最大单块需求是 `vec64` 8,388,624 字节与 `deque` 8,388,640 字节，均不超过 16 MiB；目前没有测量数据证明需要 32 MiB 单 arena。提高上限还会扩大 `mem.anl` 校验边界、句柄表总占用及测试面，超出 10(d1) 文档范围。
3. 与 bump 模型相容：`strmap` 的 `rehash` 本来就在扩容时创建全新 slots 缓冲并释放旧缓冲（`anlang/lib/std/strmap.anl:192-274`）；改用 arena 段后，每次重排创建新段、复制条目后释放旧段，不依赖 arena 原地扩容。

**对公开 API 与逐字节测试输出的影响**：

- 公开 API 不变：`new`/`len`/`put`/`get_or`/`contains`/`remove`/`clear`/`free` 的名称、参数、返回类型、失败哨兵与容量上限（1,048,576 槽）全部保持；句柄仍是 `i64`（外层 64 字节 `bytes` 句柄），不引入世代号（独立容器没有模块级共享句柄表，无法在不改 API 的前提下获得世代语义）。
- 既有测试输出保持逐字节一致：`tests/strmap_smoke.py` 的全部断言与期望输出 `strmap smoke ok` 不变（尤其 `tests/strmap_smoke.py:28` 的 `new(1048577) == 0` 仍成立）；测试使用小容量映射，不会触发两段分支。实施阶段不得修改该测试文件，`make strmap-test` 必须继续在解释器与原生后端、ASan 下通过。
- 语义边界：`keys` 仍为无上限 `bytes`，`remove` 仍只置墓碑计数、`rehash`/`clear` 仍压缩/重置，`free` 仍释放全部缓冲；仅内部槽存储容器变化。两段模式最大占用比现状多两个 32 字节 arena 头（+64 字节），访问多一次段选择分支；若后续基准显示该分支开销不可接受，再以实测数据重新评估“提高 `ANL_MEM_MAX_CAP`”选项，而不是在没有测量依据时提前改动常量。

### 13.4 推荐迁移顺序与验收命令

每个实施子阶段的定义均为：**公开 API 与既有测试输出不变；只替换内部存储与校验实现**；不得修改 `tests/vec64_smoke.py`、`tests/containers_smoke.py`、`tests/strmap_smoke.py`、`tests/json_*.py` 的断言，不得放宽容量/失败哨兵语义；若某子阶段无法满足该契约，则放弃该子阶段并保留原实现。以下验收命令在仓库根目录运行，均为单条命令。

| 顺序 | 阶段 | 内容与前置条件 | 验收命令（单条） |
|---|---|---|---|
| 1 | `10(d2)` | **已完成**：`std.strmap` 槽位存储改为 1–2 个 `std.mem` arena 段（按 §13.3）；外层头、`keys`、公开 API 与测试输出不变；`tests/strmap_arena_smoke.py` 与 `make strmap-test` / `make strmap-arena-test` 覆盖正例/边界/负例双后端与 ASan/LSan；实施记录与证据见 §13.6 | `make strmap-test && make test && make sanitize && make consistency-test && make sync-test && diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 2 | `10(d3)` | **暂缓**：`std.vec64` 仅在出现共享校验需求或测量证明外层头+arena 替换方案的收益高于额外分配/间接访问开销时启动；实施须同时覆盖非 2 的幂初始容量与上限增长 | `make vec64-test && make test && make sanitize && make consistency-test && make sync-test && diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 3 | `10(d4)` | **暂缓**：`std.deque` 复用 `10(d3)` 的设计，并额外覆盖环形重排与失败回滚；依赖 `10(d3)` 结论 | `make containers-test && make test && make sanitize && make consistency-test && make sync-test && diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| 4 | `10(d5)` | **暂缓（条件触发）**：`std.json`/`anjson` 节点区仅在解决 >16 MiB 节点/源缓冲的存储上限（多段或显式输入上限）、完成基准测量且上游接受 vendored 改动后启动 | `make json-test && make json-query-test && make json-pointer-test && make json-unescape-test && python3 tests/json_native_parity.py && make test && make sanitize` |
| 外部 | `anio`（独立仓库） | 不占本仓库阶段号：在 `Antruly/anio` 用 `hslot_*` 替换对象/句柄表，保持 `std.os <- anio <- std.anio` 无环，独立提交后在本节记录提交指针 | 验收在外部仓库执行；本仓库无实现改动 |

补充门槛：`10(d2)` 完成后必须仍满足 `make strmap-test` 输出 `strmap smoke ok` 与 `STRMAP_ARENA_OK`、`make test` 保持 `anlangc tests: 24 run, 0 failed`、`make sync-test` 保持当前模块计数（68）；`10(d3)`–`10(d5)` 在触发前不修改任何对应模块，保持原实现与测试。

### 13.5 非目标（不在 10(d) / 10(d1) 内）

- 不实现 payload GC、单对象 payload 回收、arena 压缩或 `hslot_free` 回收 payload（保持 §5.4 语义；是否增加 payload 回收留待 §11 第 6 条单独评估）。
- 不新增或修改 Core 内建、编译器降低、运行时 C 代码、诊断码、裸指针边界或 `unsafe` 规则。
- 不新增或修改 `std.mem` 公开 API，不改变任何现有模块的公开函数签名、返回类型或失败哨兵；不改变 `ANL_MEM_MAX_CAP`、`ANL_HSLOT_MAX_CAP` 等 §5.1 常量。
- 不在 10(d1) 内迁移任何模块实现，也不在 10(d) 内自动启动 `10(d3)`–`10(d5)`（仅按 13.4 的触发条件另行决定）。
- 不在本仓库实现、修改或 vendoring `anio`，不改变 `std.os <- anio <- std.anio` 依赖方向；不把 `anio` 的句柄表复制进本仓库。
- 不修改 `tests/*`、`Makefile`、CI、`scripts/check_sync.py` 期望或性能基线；不修改 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（10(d1) 模块表未变，保持两份字节一致）。

### 13.6 10(d2) 实施记录与证据

- 状态：**已实现**（`anlang/lib/std/strmap.anl`；`anlang` 子模块提交 `e0ffcfb`，父仓库同步文档、测试、构建与同步门禁）。
- 实现要点：
  - 外层 64 字节 `bytes` 头保持 `magic@0`、`cap@8`、`cnt@16`、`tomb@24`、`seg1@32`、`keys@40`、`keylen@48`、`seg2@56`；`cap <= 524288` 为单段（`seg2 == 0`），`cap == 1048576` 为双段（`seg2 != 0`），每段 payload = `seg_slots * slot_size = 524288 * 32 = 16777216` 字节（`std.mem.arena_new`，另含 32 字节 arena 头）；槽偏移为 `32 + local * 32`，`slot < 524288` 时 `local = slot` 且使用 `seg1`，否则 `local = slot - 524288` 且使用 `seg2`。
  - `valid` 通过 `std.mem.valid` 校验 1–2 个 arena 的 magic/version/容量/长度，要求 arena `cap@16 == seg_payload(cap)`，拒绝 `seg1`/`seg2`/`keys`/`h` 之间的重复或伪造句柄，并要求键句柄存活且 `keylen == bytes.len(keys)`；所有无效/伪造/损坏头部路径不修改头部与缓冲。
  - `rehash` 先分配新段与新键缓冲并复制条目，全部成功后才写头部（写入失败通过内部 `restore_header` 回滚旧头部），随后释放旧段与旧键缓冲；非法参数、无效句柄或分配/构建失败不修改旧头部/旧缓冲。`clear` 在清零前校验键句柄存活，`zero_segments`/`zero_arena` 在清零前校验参与段容量，失败路径不部分修改。
  - `keys` 仍为独立 `bytes` 缓冲（`bytes.new(16)` 起步、`append_range` 增长、`clear` 截断、`rehash` 重建紧凑缓冲），行为与公开 API（`new`/`len`/`put`/`get_or`/`contains`/`remove`/`clear`/`free`）保持不变；不加世代号、不改变 `ANL_MEM_MAX_CAP` 等常量。
  - 测试：`tests/strmap_arena_smoke.py`（标记 `STRMAP_ARENA_OK`）覆盖单/双段边界（8/524288/524289/1048576 槽）、arena 头部 magic/version/cap/len 与 `32 + local*32` 槽偏移、跨段写入/墓碑/清空、键缓冲长度与二进制/UTF-8 键行为不变、单段→双段 `rehash` 与非法 `rehash` 原子性、外层头与 arena 字段逐项损坏、伪造/重复/跨类型句柄拒绝、`clear`/`free` 失败不部分修改、解释器与原生输出逐行一致及原生 ASan/LSan clean；`make strmap-test` 继续运行既有 `tests/strmap_smoke.py`（输出 `strmap smoke ok`）并追加新测试，`make strmap-arena-test` 单独运行新测试。
- 本地验证证据（2026-12-22，仓库根目录）：
  - `make -j4`：成功构建 `build/anlangc`
  - `make strmap-test`：`strmap smoke ok`、`STRMAP_ARENA_OK`、`native ASan/LSan: clean`
  - `make test`：`anlangc tests: 24 run, 0 failed`
  - `make sanitize`：`anlangc tests: 24 run, 0 failed`（ASan/UBSan）
  - `make consistency-test`：`consistency ok: ...`（全部案例）
  - `make sync-test`：`sync check ok: 18 MCP tools, 7 resources, 68 stdlib modules`
  - `diff -q docs/STDLIB.md anlang/docs/STDLIB.md`：无输出（rc=0，两份字节一致）
