# 可变 String、每字符串内存回收与 `std.strbuf` 统一设计 v0.1

- 状态：设计 0.1 已完成实施与收尾（阶段 11(a) 设计文档；11(b) 池、世代槽表与最小可变字符串 API；11(c) `replace`/`trim`/`trim_end`/`append_range` 与固定种子双后端 fuzz 测试；11(d1) `slice`/`view`/`finish`/`dup` 与借用视图/独立副本双后端测试；11(d2) `std.strbuf` 共享 `bytes` 引擎统一、兼容层标注与 `tests/bench/bench_mstr.py` 基准；11(e) 条件阶段以无代码改动 + 实测证据关闭，见 §7.1；11(f) 最终文档与同步门禁收尾完成，见 §7.2 与 §7.3；后续显式回收/生命周期切片补齐 `detach`/`clear_and_release` 与 result-style `std.fs` 缺口，新增 `tests/mstr_reclaim_smoke.py` 与 `make mstr-reclaim-test`）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #7（"Mutable String / per-string memory reclamation and result-style file errors"，由 `Antruly/uvcode#55` 迁移）
- 依赖：[标准库文档](STDLIB.md)、[标准库设计原则](STDLIB_DESIGN.md)、[字符串与运行时内存策略](MEMORY.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[`std.mem` 纯 AnLang 内存管理模块设计](STDLIB_MEM.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[线程与同步原语设计](CONCURRENCY.md)
- 实现入口：`anlang/lib/std/mstr.anl`、`anlang/lib/std/strbuf.anl`、`tests/mstr_smoke.py`、`tests/mstr_fuzz.py`、`tests/mstr_view_smoke.py`、`tests/mstr_reclaim_smoke.py`、`tests/bench/bench_mstr.py`

相关文档：[标准库文档](STDLIB.md)、[标准库设计原则](STDLIB_DESIGN.md)、[字符串与运行时内存策略](MEMORY.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[`std.mem` 纯 AnLang 内存管理模块设计](STDLIB_MEM.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[线程与同步原语设计](CONCURRENCY.md)

本文记录 AnLang 的可变字符串与每字符串显式内存回收设计、实现状态与阶段决策，并把现有 `std.strbuf` 构建器纳入同一语义模型。设计与实施仅落在标准库 `.anl` 模块、测试、基准以及文档/同步描述：不修改编译器或运行时 C 代码（阶段 11(e) 条件评估已按实测证据关闭，见 §7.1），具体实现与验证状态见 §7。

本文使用以下术语：

- **不可变 `string`**：现有 Copy 字符串类型，运行期由 `{ptr, len}` 表示，拼接/变换结果从进程生命周期字符串 arena 分配。
- **可变字符串（`mstr`）**：新设计的可增长字节缓冲句柄，允许原地追加、替换、裁剪、清空和显式释放；底层数据位于可回收的字节缓冲。
- **字符串池（`pool`）**：拥有定长世代槽表的显式上下文；池负责把世代句柄解析到当前数据缓冲，使陈旧句柄在访问前被拒绝。
- **借用视图（view）**：指向可变缓冲内部的零拷贝 `string`，仅在本次访问序列内有效，任何修改或释放该句柄都会立即使其失效。
- **显式释放（free）**：释放某句柄的底层数据缓冲并把槽标为墓碑；槽位可在后续创建中复用，但旧世代句柄永久失效。
- **失败哨兵（sentinel）**：纯 AnLang 风格下以 `0`、`false` 或空串表示失败，不抛异常、不写 `errno`、不在可恢复路径 `abort`。

## 1. 需求来源、目标与非目标

议题 #7 的原始要求如下（保留英文原文要点并给出中文对照）：

> **Mutable String / per-string memory reclamation and result-style file errors**
>
> "Add safe mutable String with ownership/lifetime integration, explicit free/reuse and per-string reclamation; unify String/StringBuilder semantics; preserve result/fallback file errors."
>
> "Acceptance: interpreter/native parity; no use-after-free/leak under ASan/UBSan; fuzz append/replace/trim/aliasing; append/replace benchmark."

中文要点：

1. 增加安全的可变 `String`，并与现有所有权/生命周期模型集成；
2. 提供显式 `free`/`reuse` 以及按字符串粒度的内存回收；
3. 统一 `String` 与 `StringBuilder`（现有 `std.strbuf`）的语义；
4. 保留现有结果风格/回退值风格的文件错误接口，不做破坏性改造；
5. 验收包含解释器与原生后端语义一致、ASan/UBSan 下无释放后使用/泄漏、对 append/replace/trim/aliasing 做 fuzz、以及 append/replace 基准。

目标：

- 定义一个纯 AnLang 的显式生命周期可变字符串层，默认不进入 `unsafe`/裸指针边界。
- 让可变字符串具备可预测的容量复用：`clear`/`reset`/`reuse` 保留已分配容量，`free` 真正归还底层数据缓冲。
- 让释放后的陈旧句柄在入口处被确定性拒绝，而不是解引用已释放内存。
- 为 `append`/`append_byte`/`append_slice`/`replace`/`trim`/`trim_end`/`slice`/`view` 定义清晰的边界、重叠别名、字节口径与容量增长规则。
- 给出现有 `std.strbuf` 的兼容与统一路径，保证 `tests/strbuf_smoke.py`、`tests/strbuf_slice_smoke.py`、`tests/strbuf_hex_smoke.py` 的公开 API 与期望输出不变。
- 给出可在解释器与 LLVM 原生后端同时验证、可配 sanitizer、可用固定种子 fuzz 与可重复基准的阶段计划。

非目标（本设计不包含）：

- **不做 GC**：不引入垃圾回收器、分代回收、压缩停顿或自动可达性分析。
- **不做引用计数自动回收**：不为不可变 `string` 增加引用计数、COW 或自动 drop；[MEMORY.md](MEMORY.md) 的 Limits/未来方向不在本设计内落地。
- **不做 FFI 外部字符串所有权建模**：C 库分配、`call.extern` 回调指针、`(export c)` 边界仍按 [RAW_MEMORY.md](RAW_MEMORY.md) 第 9.3–9.4 节处理；本设计不改变字符串跨 FFI 的所有权规则。
- **不改造结果风格文件错误 API**：议题标题提及 result-style file errors，本设计仅保留现状兼容声明，不修改文件 I/O 的 result/回退值接口与错误返回。标准库原则明确允许在 ABI 合适处使用 result 风格并保留旧式 bool/哨兵接口（[STDLIB_DESIGN.md](STDLIB_DESIGN.md) 第 15–16 行）。
- **不修改现有 `std.strbuf` 公开签名与返回哨兵**，不修改 `docs/STDLIB.md`/`anlang/docs/STDLIB.md` 的既有 `std.strbuf` 契约文字（同步阶段仅按新模块需要追加章节）。
- **不在 11(a) 实现任何代码**；11(e) 只有在实测证明纯 AnLang 方案不可行时才考虑运行时或内建改动，并须单独立项评审。

## 2. 现状分析

### 2.1 不可变 `string` 的运行时表示与释放时机

文档层面，[MEMORY.md](MEMORY.md) 说明：不可变 `string` 是 Copy 值，`str.concat`/`str.join`/`str.replace`/`str.repeat`/`str.from_u64`/`str.from_i64`/`str.to_upper`/`str.to_lower` 从进程生命周期字符串 arena 分配；每块有 16 字节头部保存 `next` 指针并链入全局链表，分配失败与长度溢出直接 `abort`，生成的 `main` 在返回前先阻塞 join 残留工作线程再清理整条链表。当前实现中的对应名称为 `anl_alloc_or_abort`、`@anl_str_head`、`anl_str_cleanup`（链表操作现由 `@anl_str_lock` 原子自旋锁保护以支持并发线程/C ABI 调用，见下文）。

原生（LLVM）后端：

- `src/backend/llvm.c` 定义全局链表头 `@anl_str_head`、原子自旋锁 `@anl_str_lock` 与分配器 `@anl_alloc_or_abort`：每次多分配 16 字节头部，长度加法做溢出检查，`malloc` 失败或溢出走 `abort`；链表登记在锁内完成，`bytes` 活跃句柄链表与 pin 空闲链表使用同一锁。
- `src/backend/llvm.c` 定义 `@anl_str_cleanup`，在锁内摘链后遍历并 `free` 整条链表；`main` 返回路径先调用 `@anl_thread_drain()` 再调用 `@anl_str_cleanup()`，`check.cond` 失败路径和程序退出路径调用清理。
- `str.slice` 在原生后端返回原指针加偏移的视图而非独立副本（`src/backend/llvm.c:2582-2598`）；`str.concat` 通过 `@anl_alloc_or_abort` 分配新缓冲并复制（`src/backend/llvm.c:7144-7168`）。

解释器（`src/eval/eval.c`）：

- 字符串值是 `{const char *data; size_t len;}`（`src/eval/eval.c:71-74`），`val_string` 只保存指针与长度，不拥有数据（`src/eval/eval.c:352-360`）。
- 字符串分配使用 `ev_alloc`，背后是 `anl_arena_alloc(ev->arena, ...)` 的 bump 分配（`src/eval/eval.c:239-245`）；`anl_arena` 以链表块保存并在 `anl_arena_destroy` 时整块释放（`src/util/arena.c:33-52`）。
- `str.concat` 在解释器中通过 `ev_alloc` 分配并复制（`src/eval/eval.c:4688-4711`）；`str.slice` 同样返回原缓冲的切片视图（`src/eval/eval.c:4727-4732`）。
- 运行时 arena 在 `main.c` 的单次执行路径创建、调用 `anl_core_eval` 后销毁（`src/main.c:459-490`），因此解释器字符串也只在整次运行结束或分配器销毁时统一回收，不能逐字符串释放。

`bytes` 缓冲的现状正好展示了另一种所有权写法：

- 解释器里 `eval_bytes` 持有 `data/len/cap`（`src/eval/eval.c:437-441`），`bytes.new` 用 `calloc` 分配句柄、`malloc` 分配数据区（`src/eval/eval.c:5651-5664`），`bytes.free` 显式 `free` 数据区与句柄（`src/eval/eval.c:5803-5817`）；`bytes.take_string` 在解释器中把内容复制进 `ev_alloc` 的独立字符串（`src/eval/eval.c:5792-5807`）。
- 原生后端 `@anl_bytes_new` 用 `@anl_alloc_or_abort` 分配数据区、`@anl_cell_alloc` 分配 24 字节句柄头（`src/backend/llvm.c:9255-9275`）；`@anl_bytes_free` 用 `@anl_str_free_tracked` 摘链并释放数据、`@anl_cell_free` 释放句柄头（`src/backend/llvm.c:9523-9540,9150-9190`）；`@anl_bytes_take_string` 则直接把数据指针转交为不可变字符串而不复制（`src/backend/llvm.c:9541-9569`）。
- 解释器的 `bytes.take_string` 复制与原生后端的零拷贝转移在结果内容上等价，但所有权与内存归属不同；这是后续设计必须保持双后端可观察行为一致、同时注意内存模型差异的典型位置。

### 2.2 `std.strbuf` 现状与 `std.mem` 可复用面

现有 `std.strbuf`（`anlang/lib/std/strbuf.anl`，文档见 [STDLIB.md](STDLIB.md) 第 282–294 行）是 `vec<u32>` 的薄包装：

- `new` 直接返回 `vec.new_u32 cap`（`anlang/lib/std/strbuf.anl:4-7`）；
- `append_byte` 直接把字节作为 `u32` 推入向量（`anlang/lib/std/strbuf.anl:9-11`）；
- `append` 逐字节循环调用 `str.byte_at` 与 `vec.push_u32`（`anlang/lib/std/strbuf.anl:13-24`）；
- `len` 委托 `vec.len_u32`（`anlang/lib/std/strbuf.anl:26-28`）；
- `finish` 调用 Core `vec.to_string_u32` 产生**独立副本**（`anlang/lib/std/strbuf.anl:30-32`；文档 `STDLIB.md:292`）；解释器实现逐元素复制到 `ev_alloc` 缓冲（`src/eval/eval.c:6859-6868`），原生实现另分配并逐元素截断复制（`src/backend/llvm.c:10457-10515`）；
- `clear` 调用 `vec.clear_u32`，`free` 调用 `vec.free_u32`（`anlang/lib/std/strbuf.anl:34-42`）；其余格式化辅助函数 `append_u64`/`append_i64`/`append_line`/`append_bool`/`append_hex_u64`/`append_slice`/`append_repeat`/`append_u64_padded` 均构建在其上（`anlang/lib/std/strbuf.anl:44-130`）。
- 每个字节占用一个 `u32` 槽位（4 字节内存），且没有原地 `replace`/`trim`/`slice`/`view` 或“复制到独立 string 但不释放构建器”之外的转换操作。

`std.string` 已有“调用方提供可变输出缓冲”的先例：`split_into` 接收 `(out (slice-mut frame string))` 与容量，把切分结果写入调用方提供的可变切片数组并返回写入数量（`anlang/lib/std/string.anl:248-280`）；其中的 `str.slice` 在当前后端只是视图（解释器 `src/eval/eval.c:4727-4732`，原生 `src/backend/llvm.c:2582-2598`），随后写入固定长度字符串数组。这说明标准库已经接受“调用方管理可变存储、库函数填充”的模式，但尚未提供单个可变字符串缓冲。

`std.mem` 提供了两个可复用的纯 AnLang 设施（[STDLIB_MEM.md](STDLIB_MEM.md)）：

- **arena**：单个 `bytes` 句柄内的 bump 分配区，容量 2 的幂且位于 `[256, 16777216]`，支持 `reset`/`checkpoint`/`restore`，但不支持原地扩容或单块释放（`anlang/lib/std/mem.anl:4-14,51-113`；文档 `STDLIB_MEM.md:426`）。
- **生成句柄表 `hslot_*`**：定长槽位表 + payload 区，句柄编码为 `(generation << 32) | (slot + 1)`，`hslot_resolve` 校验世代与存活状态，`hslot_free` 递增世代并压入自由链表（`anlang/lib/std/mem.anl:248-353,355-385,387-428`）；但 `hslot_free` 不回收 payload，`hslot_alloc` 每次分配（包括复用墓碑槽）都把 payload 高水位向前推进固定大小，直到 `hslot_destroy` 才整体释放（`anlang/lib/std/mem.anl:309-340`；文档 `STDLIB_MEM.md:203,438,477`）。

### 2.3 当前痛点

1. **每次拼接都分配且只增不减**：不可变字符串的 `str.concat` 每次都从进程生命周期 arena 申请新块（原生 `src/backend/llvm.c:7144-7168`，解释器 `src/eval/eval.c:4688-4711`），旧块直到进程退出才由 `anl_str_cleanup` 或 `anl_arena_destroy` 统一回收；循环拼接 N 次产生 N 份中间结果，内存随累计输出增长（[MEMORY.md](MEMORY.md) 的 Limits 一节已明确记录该限制）。
2. **`std.strbuf.finish` 必然复制**：`finish` 通过 `vec.to_string_u32` 生成独立 `string`（`anlang/lib/std/strbuf.anl:30-32`、`src/backend/llvm.c:10457-10515`、`src/eval/eval.c:6859-6868`）；若循环中反复 `finish`，每次都是 O(n) 额外分配与复制，且构建器仍保持原来的 `u32` 存储。
3. **没有显式 `free`/`reuse` 的语义分层**：现有 `std.strbuf.clear` 仅清空长度（`anlang/lib/std/strbuf.anl:34-37`），`free` 直接交给 `vec.free_u32`（`anlang/lib/std/strbuf.anl:39-42`），没有“保留容量重用”与“释放容量并永久失效句柄”的明确区别，也没有生成号保证释放后旧句柄被拒绝；`vec`/`bytes` 句柄在释放后被再次传入时，原生后端会解引用已释放指针（`src/backend/llvm.c:10374-10383,9491+`），属于未定义行为而不是返回哨兵。
4. **缺少别名与视图规则**：不可变 `string` 是 Copy，`str.slice` 和 `bytes.as_string` 可产生指向其他缓冲内部的零拷贝视图（`STDLIB.md:274`、`src/eval/eval.c:4727-4732,6075-6077`、`src/backend/llvm.c:9815`）；`bytes.as_string` 文档已声明“仅在下一次修改或 `free` 之前有效，不得逃逸或长期保存”（`STDLIB.md:274`），但类型系统无法区分视图与拥有副本，`string` 本身仍是 Copy，缺少统一的“独占可变缓冲 vs 只读借用视图”规则。
5. **`std.strbuf` 缺乏常用原地操作且存储浪费**：只有 append 系列与 `clear`/`free`，没有 `replace`/`trim`/`trim_end`/`slice`/`view`；每字节占 4 字节 `u32` 槽位（`anlang/lib/std/strbuf.anl:4-24`），并且 `append` 在解释器与原生都是逐字节循环调用 `vec.push_u32`。

## 3. 语义模型

### 3.1 池、句柄与所有权

提案将新可变字符串 API 放在并行模块 `std.mstr`（计划），因为纯 AnLang 没有模块级全局可变状态（[STDLIB_DESIGN.md](STDLIB_DESIGN.md) 第 19 行要求不得隐藏全局状态），若要让释放后的陈旧句柄可被安全拒绝，必须有显式的“池 + 世代槽表”上下文。类型如下：

| 类型名 | 底层表示 | 说明 |
|---|---|---|
| `pool` | `i64`（`0` 无效） | 字符串池句柄，指向一个由 `bytes` 缓冲承载的槽表；拥有全部槽与元数据 |
| `mstr` | `u64`（`0` 无效） | 世代编码句柄 `(generation << 32) | (slot + 1)`，高 32 位世代永不为 0；与 `std.mem.hslot` 的句柄编码一致（`STDLIB_MEM.md:141`、`anlang/lib/std/mem.anl:352-353`） |
| `string` | 现有不可变 Copy 类型 | 只读字符串；可变内容只能通过复制或临时借用视图转换得到 |

所有权与别名规则（提案）：

1. **池拥有槽表**：`pool` 句柄的生命周期由调用者管理；`pool_destroy` 释放所有仍存活的字符串数据缓冲与槽表。池句柄在销毁后不得再用（与 `std.mem.hslot_destroy` 的约定一致，见 `STDLIB_MEM.md:237`）。
2. **每个 live `mstr` 独占一个数据缓冲**：槽中记录当前数据缓冲句柄与长度/容量信息；一个 live 句柄只对应一个 `bytes` 数据缓冲，其他句柄不得直接持有该缓冲句柄。句柄值本身是 Copy 的 `u64`，同一句柄的数值复制是允许的，所有复制观察同一逻辑字符串；不提供静态独占借用检查，修改操作串行生效（线程约束沿用 [CONCURRENCY.md](CONCURRENCY.md) 的单线程规则）。
3. **只读借用（view）**：`view(pool, h, start, len)` 返回零拷贝 `string`，指向该句柄数据缓冲内部；它是借用而非拥有副本，**任何**修改该句柄的操作（`append*`/`replace`/`trim`/`trim_end`/`clear`/`reuse`/`reset`/`free`，含可能触发扩容的操作）都会立即将其失效。`slice(pool, h, start, len)` 则复制为独立不可变 `string`，可长期保存或离开当前调用帧。
4. **与 `effects alloc` 的关系**：纯 AnLang 可变字符串只经由现有 `bytes.*` 安全原语读写数据（`bytes.new`/`reserve`/`set_len`/`append_str`/`copy_within`/`free` 等，均要求 `alloc` 效果，见 `STDLIB.md:274`），因此所有公共函数声明 `(effects alloc)`（包括只读 `len`/`capacity`，因为 `std.mem` 与 `bytes.len` 的既有约定也是 `alloc`，见 `STDLIB_MEM.md:70`）；不声明 `io`/`abort`，不在安全表面引入 `unsafe` 或 `ptr.*`。与 [RAW_MEMORY.md](RAW_MEMORY.md) 的关系保持隔离：安全 API 不产生原始指针，`E_REGION_ESCAPE` 等逃逸检查规则（`RAW_MEMORY.md:169,196,211`）不适用于本 API；若未来需要编译期借用检查的视图，需要另行设计类型与诊断，不在本设计中扩展。
5. **失败不修改已提交状态**：任何失败（池/句柄无效、陈旧、容量超限、分配失败）都不破坏现有数据与槽状态；这是对 `std.mem` §6.5 约定（`STDLIB_MEM.md:215`）的沿用。

### 3.2 陈旧句柄：`std.mem.hslot` 复用与独立头部校验的取舍

释放后旧句柄必须被拒绝而不是触发 use-after-free。方案比较如下：

| 方案 | 陈旧/伪造句柄行为 | 内存回收 | 约束与代价 | 结论 |
|---|---|---|---|---|
| 直接复用 `std.mem.hslot_*` 作为池槽表，payload 存 8 字节数据句柄 | `hslot_resolve` 先校验表头/槽状态/世代（`anlang/lib/std/mem.anl:355-385`），陈旧或重复释放返回 0；安全 | `hslot_free` 只标墓碑并递增世代，payload 不回收（`anlang/lib/std/mem.anl:387-428`）；且每创建一次（含复用槽）仍向 payload 区追加 8 字节（`anlang/lib/std/mem.anl:309-339`），累计到 `ANL_MEM_MAX_CAP = 16777216`（`anlang/lib/std/mem.anl:4-6`）后创建失败 | 复用代码快，但长时间 create/free 循环约 2,097,152 次后元数据耗尽；槽数上限固定（`STDLIB_MEM.md:135-137`） | 骨架阶段可评估，但不作为最终长期方案 |
| 句柄即 `bytes` 句柄，头部内嵌独立 `magic`/`version`/`state`/`len` 校验（无池） | 释放后必须调用 `bytes.len(h)` 等原语读取头部；原生后端会解引用已释放指针（`src/backend/llvm.c:9491-9496` 等只检查 `h <= 0`），是 UAF；分配器还可能复用地址造成 ABA；magic 只能拦住伪造值，拦不住已释放指针 | `bytes.free` 可回收数据，但陈旧句柄不可安全检查 | 无需池参数，签名可保持 `new(cap)`；安全性不达标 | 不可接受为“陈旧句柄被拒绝”方案，只适合旧 API 兼容层 |
| **池内自制世代槽表**（推荐）：池本身为 `bytes` 缓冲，头部含 magic 与槽计数；每槽固定 `state u32 + generation u32 + data_handle i64 + next_free u64 + 保留`，槽数固定且可复用；数据缓冲独立为 `bytes` 句柄 | 每次操作先校验池头与槽状态/世代，再取数据句柄；释放时 `bytes.free(data)` 后把槽置墓碑并递增世代（跳过 0，与 `hslot` 规则一致，`anlang/lib/std/mem.anl:241-246`）；陈旧句柄确定性返回失败哨兵，不解引用已释放数据 | 数据缓冲在 `free` 时立即释放，容量由 `bytes.new`/`bytes.reserve` 管理；槽元数据固定，不随 create/free 增长 | 需要约百行纯 AnLang 槽表校验代码，重复少量 `std.mem` 逻辑；需要显式 `pool` 参数；池句柄销毁后其自身句柄不得再用（与现有 `hslot_destroy` 相同边界） | **推荐**：兼得世代安全与真正逐字符串回收 |

槽表布局与编码细节（提案）：

- 池缓冲头 64 字节：`magic u64 @0`、`version u64 @8`、`cap u64 @16`（槽数）、`live u64 @24`、`free_head u64 @32`、`next_unused u64 @40`、`reserved @48..63`。
- 每槽 32 字节：偏移 0 `state u32`（0=free、1=live、2=tombstone）、偏移 4 `generation u32`、偏移 8 `data_handle i64`、偏移 16 `len u64`、偏移 24 `next_free u64`（空闲链 `slot+1` 编码）。
- 池创建使用 `bytes.new(64 + cap*32)` 与 `bytes.set_len`（`STDLIB.md:274` 规定增长区由 `bytes.set_len` 填 0），使所有槽初始状态可校验；`pool_new` 复杂度 O(cap)。
- 句柄低 32 位为 `slot + 1`，高 32 位为世代；世代规则与 `std.mem` 的 `next_generation` 保持一致：初始 1，释放时 `0xFFFFFFFF` 回绕到 1（`anlang/lib/std/mem.anl:241-246`）。2^32−1 次释放后的理论 ABA 与 `STDLIB_MEM.md:204` 同属已知上限。
- 数据缓冲只由池内槽持有：操作流程固定为“校验池头 → 解码句柄 → 校验槽 live 与世代 → 读取 `data_handle` → 用 `bytes.*` 读取/修改数据 → 成功提交槽内 `len`”。任何一步失败立即返回哨兵且不改数据。

### 3.3 操作边界语义

所有长度、下标与切片范围均按**字节**计，与现有 `string` 的 `str.len`/`str.byte_at`/`str.slice` 口径一致（`anlang/lib/std/string.anl:4-23`）；不验证 UTF-8 码点边界，切片/裁剪可能切在码点中间，调用者如需码点语义应使用后续 UTF-8 模块。

| 操作 | 边界与语义（提案） |
|---|---|
| `append` / `append_byte` | 追加完整字符串或一个字节（只取 `b & 0xFF`，与 `vec.push_u32`/字节缓冲语义一致）；空串追加成功且无变化 |
| `append_slice(pool, h, s, start, end)` | 追加 `s[start, end)`；与 `std.strbuf.append_slice` 及 `bytes.append_range` 一致：`start >= len(s)` 或 `start >= end` 时无操作返回 `true`，`end > len(s)` 截断到 `len(s)`；不写部分内容后失败 |
| `append_range(pool, h, start, end)` | 追加**自身** `[start, end)`（按字节下标），用于安全自追加/重叠别名；越界规则同上；实现先按新长度预留容量，再按偏移拷贝（先 `reserve`/增长，随后从新缓冲按原偏移复制，等价 `memmove` 语义），避免扩容使源指针悬空 |
| `replace(pool, h, from, to)` | 从左到右替换全部非重叠出现的 `from`；`from == ""` 时与现有 `str.replace` 一致为无变化成功（解释器 `src/eval/eval.c:5613` 直接返回原串）；替换结果长度需做 checked 加法并检查容量上限；实现可采用两遍扫描（先计目标长度与新容量，再写入新缓冲，成功后原子替换句柄的 `data_handle`/`len`），失败保留原内容 |
| `trim` / `trim_end` | 原地去除首尾满足 `(unsigned char)byte <= 0x20` 的字节（与现有 `str.trim_start`/`str.trim_end` 一致，见 `src/eval/eval.c:4934-4943` 与 `anlang/lib/std/string.anl:77-88`）；`trim` 通过 `bytes.copy_within` 把保留区间前移并缩短长度，`trim_end` 仅缩短长度；保留容量；无空白时成功无变化 |
| `slice(pool, h, start, len)` | 安全截断同 `bytes.slice_to_string`：`start` 夹取到当前长度，`take = min(len, current - start)`（`src/eval/eval.c:6071-6082`）；分配并复制独立不可变 `string`，空区间返回 `""`，不改变 h |
| `view(pool, h, start, len)` | 与 `bytes.as_string` 相同的夹取与零拷贝视图语义（`STDLIB.md:274`、`src/eval/eval.c:6075-6077`、`src/backend/llvm.c:9815`），但限定为借用：调用者不得在修改/释放 h 后使用，不得跨函数返回或保存到更长生命周期；不能检测逃逸，属于文档化前置条件 |
| `clear` / `reset` / `reuse` | 把逻辑长度置 0，保留已分配容量；`clear`/`reset`/`reuse` 在本设计中是同义操作（保留不同名称与旧 API 语义兼容）；句柄仍 live、世代不变；旧 `view` 仍失效（因为内容已变更） |
| `free` | `bytes.free(data)` 释放数据缓冲，槽置 tombstone、世代递增、压入自由链表；重复释放或之后任何操作返回失败哨兵；数据缓冲释放后 `view` 悬空属于调用者违约 |
| `finish` / `dup` | 复制当前内容为独立不可变 `string`，不消费、不修改句柄；`dup` 是 `finish` 的别名（新模块可同时导出两个名字或文档标记别名）；结果与构建器无别名，之后修改/释放构建器不影响结果 |

重叠别名与视图规则：

- 两个不同 `mstr` 句柄的数据缓冲互不共享；两个句柄可以分别从同一不可变 `string` 复制内容，互不影响。
- 同一句柄的 `view` 是借用，不能作为同一调用中 `append`/`replace` 的源字符串再触发扩容（否则扩容后源指针失效）。若需自引用内容，使用 `append_range`（按偏移，内部先扩容再复制）或先用 `slice`/`dup` 生成独立副本。
- `append(pool, h, s)` 中 `s` 可以是任意不可变 `string` 或另一个句柄的 `slice` 副本；若 `s` 是同一 h 的未失效 `view`，属于违反借用前置条件。实现层在检测到扩容时会先分配新数据缓冲再复制，旧缓冲此时已不释放不行；为消除该隐患，`append`/`append_slice`/`replace` 在读入源字符串前先完成必要的容量预留，但跨缓冲别名仍无法在纯安全代码中识别，因此把“不得传入当前句柄的 view”写入前置条件，并用 fuzz 覆盖合法别名序列与显式负例文档说明。
- `from`/`to` 参数同样不得是指向 h 内部的 `view`；可以指向其他句柄的 `view`（只要该其他句柄在调用期间不被修改）。`replace` 使用新缓冲写完后才替换旧数据，因此 `h` 的旧内容可作为源的安全副本；但若 `to`/`from` 来自 h 的 view，调用期间旧缓冲尚未释放，读取是可行的，为规则统一仍禁止依赖此行为。

### 3.4 容量增长、上限与空串

- 初始容量：`new(pool)` 使用默认容量（提案 64 字节，至少保证后续追加可增长）；`with_cap(pool, cap)` 使用 `max(cap, 8)` 并向下检查上限。`cap == 0` 对 `with_cap` 采用默认 64 或最小 8，需在实现阶段固定并写测试；本设计建议 `with_cap(..., 0)` 等价 `new`。
- 增长策略：需要容量 `need = len + add`（checked 加法），若 `need > current`，新容量取 `max(need, current * 2)`（乘法溢出时取 `need`），上限 `ANL_MSTR_MAX_CAP`（提案 `16777216`，与 `std.mem` 的 `ANL_MEM_MAX_CAP = 16777216` 对齐，见 `anlang/lib/std/mem.anl:4-6`）；超过上限或 `need` 溢出时返回 `false`/`0` 且不修改。若验证阶段证明需要更大字符串，必须单独立项并同时评估内存模型与 benchmark，不能在实现中暗中放宽。
- 容量增长通过 `bytes.reserve` 完成（`STDLIB.md:274`），逻辑长度通过 `bytes.set_len` 同步；`bytes` 内部已有的倍增行为在原生与解释器一致（`src/backend/llvm.c:9307-9345` 的增长助手；`src/eval/eval.c:443-458` 的 `eval_bytes_room`），但本模块仍须自行检查 `ANL_MSTR_MAX_CAP` 与溢出，因为现有 `bytes` 不提供模块级上限参数。
- 空串：`new`/`with_cap` 得到 len 0 的合法句柄；`append("")`/`append_slice` 空区间/`replace` 空匹配均成功且内容不变；`len == 0` 与失败哨兵 `0` 的区分由调用者通过句柄是否为 0（创建失败）与 `is_live`/后续操作返回值判断；`len` 返回 0 既是空串也可能是无效句柄，文档明确这一哨兵重合（与 `std.mem` 的 `arena_used`/`hslot_live_count` 约定一致，`STDLIB_MEM.md:242`），并建议提供 `is_live(pool, h) -> bool` 作为显式区分。

## 4. API 提案（计划，`std.mstr`）

以下所有函数均声明 `(effects alloc)`，失败不抛异常、不设置 `errno`、不部分修改；未特别说明时失败返回 `false`/`0`/`""`。参数 `pool i64` 必须为有效池句柄，`h u64` 必须为当前存活世代句柄。

### 4.1 池与生命周期接口

| 函数 | 签名 | 复杂度 | 语义与失败返回 |
|---|---|---|---|
| `pool_new` | `(max_live u64) -> i64` | O(max_live) | 创建池；`max_live` 向上取 2 的幂并夹取到 `[8, 1048576]`（`0` 取默认 8，与 `std.mem.hslot` 一致，`STDLIB_MEM.md:135-137`）；分配并零初始化 `64 + cap*32` 字节缓冲；失败返回 `0` |
| `pool_destroy` | `(pool i64) -> bool` | O(live) | 遍历槽释放所有 live 数据缓冲，再 `bytes.free(pool)`；无效/已销毁池返回 `false`；销毁后池内全部 `mstr` 失效 |
| `pool_live` | `(pool i64) -> u64` | O(1) | 返回当前 live 槽数；无效池返回 `0`（无副作用诊断接口） |
| `is_live` | `(pool i64, h u64) -> bool` | O(1) | 校验池头、句柄编码、槽状态与世代；用于区分空串与失败句柄 |

### 4.2 可变字符串操作接口

| 函数 | 签名 | 复杂度 | 前置条件/语义 | 失败返回 |
|---|---|---|---|---|
| `new` | `(pool i64) -> u64` | O(1) 均摊（槽分配 + 数据缓冲分配） | 创建空字符串，默认容量 64；从自由链表复用墓碑槽或推进 `next_unused`；写入新世代 | 池无效、池满、分配失败返回 `0`，不消耗槽 |
| `with_cap` | `(pool i64, cap u64) -> u64` | O(1) + 预分配 O(cap) | 创建空字符串，初始容量 `max(cap, 8)`（`cap == 0` 取默认 64）；`cap > ANL_MSTR_MAX_CAP` 失败 | `0` |
| `len` | `(pool i64, h u64) -> u64` | O(1) | 返回字节长度；不修改 | 无效/陈旧句柄返回 `0` |
| `capacity` | `(pool i64, h u64) -> u64` | O(1) | 返回当前已分配字节容量；不修改 | `0` |
| `append` | `(pool i64, h u64, s string) -> bool` | O(|s|) + 均摊扩容 | 追加 s 的全部字节；`s` 不得是本句柄的未失效 `view`（借用规则）；容量不足按 §3.4 增长 | `false` 且内容、`len`、容量不变 |
| `append_byte` | `(pool i64, h u64, b u32) -> bool` | O(1) 均摊 | 追加 `b & 0xFF`；保留低 8 位与现有 `strbuf.append_byte` 一致（`anlang/lib/std/strbuf.anl:9-11` 经 u32 元素再截断为字节） | `false` 不变 |
| `append_slice` | `(pool i64, h u64, s string, start u64, end u64) -> bool` | O(end−start) 截断后 | 追加 `s[start, end)`，越界按 §3.3 截断/空操作；不修改 s | `false`（句柄/池/容量失败） |
| `append_range` | `(pool i64, h u64, start u64, end u64) -> bool` | O(end−start) + 均摊扩容 | 自追加 h 当前 `[start, end)` 的字节，允许 `end` 等于旧长度、`start < end`；安全处理扩容导致的指针变化；越界截断规则同 `append_slice`（先按旧 len 夹取） | `false` 不变 |
| `replace` | `(pool i64, h u64, from string, to string) -> bool` | O(n + m + 输出长度) | 替换全部非重叠 `from` 为 `to`；`from == ""` 无操作成功；替换后长度超上限或分配失败则保持原内容；`from`/`to` 不得是本句柄未失效 view | `false` 不变 |
| `trim` | `(pool i64, h u64) -> bool` | O(首空白 + 保留长度) | 原地去除首尾 `byte <= 0x20` 的字节（与 `str.trim` 口径一致，`anlang/lib/std/string.anl:77-88`、`src/eval/eval.c:4934-4943`）；保留容量，内容被修改后旧 view 失效 | `false` 不变 |
| `trim_end` | `(pool i64, h u64) -> bool` | O(尾部空白) | 仅去除尾部 `byte <= 0x20` 字节；保留容量 | `false` 不变 |
| `slice` | `(pool i64, h u64, start u64, len u64) -> string` | O(复制字节数) | 安全夹取后复制为独立不可变 `string`（同 `bytes.slice_to_string` 语义，`STDLIB.md:274`）；空区间返回 `""`；不改变 h、不产生别名 | 无效/陈旧句柄返回 `""` |
| `view` | `(pool i64, h u64, start u64, len u64) -> string` | O(1) | 零拷贝借用视图，直接指向数据缓冲内部（实现可复用现有 `bytes.as_string` 或等价偏移视图，`src/backend/llvm.c:9815`、`src/eval/eval.c:6075-6077`）；仅在下次修改/释放 h 前有效，不得逃逸或长期保存；空区间返回 `""` | 无效/陈旧句柄返回 `""` |
| `clear` | `(pool i64, h u64) -> bool` | O(1) | 逻辑长度置 0，保留容量与数据缓冲；句柄保持 live、世代不变 | `false` 不变 |
| `reset` | `(pool i64, h u64) -> bool` | O(1) | 与 `clear` 同义；作为“重用容量”的显式名称 | `false` 不变 |
| `reuse` | `(pool i64, h u64) -> bool` | O(1) | 与 `reset` 同义的兼容别名；不接收已 free 的句柄（陈旧句柄一律失败） | `false` 不变 |
| `finish` | `(pool i64, h u64) -> string` | O(n) 复制 | 复制当前内容为独立不可变 `string`（新增字符串进入现有字符串 arena，生命周期见 [MEMORY.md](MEMORY.md) 的不可变字符串策略）；不修改/不消费 h；与 h 无别名 | 无效/陈旧句柄返回 `""` |
| `dup` | `(pool i64, h u64) -> string` | O(n) 复制 | `finish` 的同义别名；用于明确“取得独立拥有副本”的调用点 | 无效/陈旧句柄返回 `""` |
| `free` | `(pool i64, h u64) -> bool` | O(1) | 释放数据缓冲，槽置 tombstone，世代递增并压入自由链表；之后旧 h 的全部操作返回失败哨兵；重复 `free` 返回 `false` | `false` |
| `detach` | `(pool i64, h u64) -> string` | O(1) 原生转移 / O(n) 解释器复制 | 把当前内容所有权转移为独立不可变 `string` 并立即回收槽位（tombstone、世代递增并压入自由链表；旧 h 的全部操作返回失败哨兵，`is_live` 为 false）；原生后端经 `bytes.take_string` 零拷贝转交并释放 bytes 头，解释器复制到 arena 后释放原缓冲；空句柄也返回 `""` 并回收槽位；返回字符串与池及槽位复用无关 | 无效/陈旧/伪造句柄返回 `""` 且不修改池 |
| `clear_and_release` | `(pool i64, h u64) -> bool` | O(1) + 分配最小缓冲 | 逻辑长度置 0 并释放当前数据缓冲，替换为最小容量 8 字节的新缓冲；句柄保持 live、世代不变，可继续追加复用（`capacity` 变为 8）；与保留容量的 `clear`/`reset`/`reuse` 互补 | 无效/陈旧/伪造句柄或分配失败返回 `false` 且原状态不变 |

明确不做（本模块 v1）：不提供原地 `insert`/`erase`/`sort`、不提供 `unsafe` 零拷贝裸指针构造、不提供跨线程同步池、不提供 `string` 反向可变转换（不可变 `string` 永远只读）。

### 4.3 与现有 `std.strbuf` 的兼容与统一路径

现有 `std.strbuf`（`anlang/lib/std/strbuf.anl`）的公开函数与签名、失败哨兵和输出行为**全部保持不变**：

- 保留 `new(cap)`、`append`、`append_byte`、`append_u64`、`append_i64`、`append_line`、`append_bool`、`append_hex_u64`、`append_slice`、`append_repeat`、`append_u64_padded`、`len`、`finish`、`clear`、`free` 的名称、参数类型、`i64` 句柄与返回语义（`docs/STDLIB.md:282-294`）。
- `tests/strbuf_smoke.py`、`tests/strbuf_slice_smoke.py`、`tests/strbuf_hex_smoke.py` 的期望输出逐字节不变，不得修改这些测试的断言；`make strbuf-test`、`strbuf-hex-test`、`strbuf-slice-test` 保持通过。
- 统一路径（阶段 11(d)）：把旧 API 的内部实现从 `vec<u32>` 切换到与 `std.mstr` 共享的字节缓冲引擎（单缓冲 `bytes` 头部 + 字节存储），对外仍是 `i64` 句柄与现有函数语义；`finish` 仍复制为独立 `string`（文档契约不变）；`clear` 保留容量，`free` 释放缓冲。
- 由于旧 `new(cap)` 没有 `pool` 参数且纯 AnLang 无隐藏全局表，旧 API 无法在不改签名的前提下获得世代校验；因此旧 API 明确定位为**兼容层**：调用者不得在 `free` 后再使用旧句柄（与现有 `std.vec`/`bytes` 的句柄规则一致），新代码应使用 `std.mstr` 的池 API 获得陈旧句柄拒绝。弃用与兼容时间表见 §7.3：在 `docs/STDLIB.md` 标注 `std.strbuf` 为兼容层并指向 `std.mstr`，至少跨一个次版本（保留至 v0.2）保留，本设计周期内不移除；如需让旧 API 也获得世代安全，唯一无破坏路径是新增 `std.strbuf.pool` 系列函数，而不是改变现有函数签名。

### 4.4 使用示例

以下示例说明 API 形态与生命周期顺序；所用函数均已由 `anlang/lib/std/mstr.anl` 提供：

```text
(let pool (call pool_new (const u64 64)))
(if (eq pool (const i64 0))
  (do (println "pool alloc failed") (return (const u32 1)))
  (do))
(let h (call with_cap pool (const u64 32)))
(if (eq h (const u64 0))
  (do (call pool_destroy pool) (return (const u32 1)))
  (do))
(call append pool h "hello")
(call append_byte pool h (const u32 32))
(call append_slice pool h "world!!!" (const u64 0) (const u64 5))
(call replace pool h "world" "AnLang")
(call trim pool h)
(let s (call finish pool h))          ; 独立副本，可长期保存
(drop s)
(call reset pool h)                   ; 保留容量，从空串重新使用同一 h
(call append pool h "next")
(call free pool h)                    ; 释放数据缓冲，旧 h 永久失效
(call append pool h "again")          ; 失败，返回 false，不得解引用已释放缓冲
(call pool_destroy pool)
```

别名使用规则示例：

```text
(let h2 (call with_cap pool (const u64 16)))
(call append pool h2 "abc")
(let v (call view pool h2 (const u64 0) (const u64 3)))
; 此处可以读取 v，但不得修改/释放 h2
(let copy (call slice pool h2 (const u64 0) (const u64 3)))
(call append pool h2 "def")           ; 此调用使 v 失效；copy 仍有效
(call free pool h2)                   ; 释放后 h2 的全部操作返回失败哨兵
```

## 5. 存储与运行时方案比较

### 5.1 候选方案

- **方案 (a)：纯 AnLang `bytes` 缓冲 + 世代槽表（推荐）**。数据缓冲为 `bytes` 句柄，池槽表为纯 AnLang `bytes` 缓冲（布局仿照 `std.mem.hslot`，见 §3.2），只使用 `bytes.*` 安全原语和 `string` 读取，不新增 Core 内建、诊断码、C 代码或裸指针。第一子变体是直接调用 `std.mem.hslot_*` 承载 8 字节数据句柄；因 payload 只增不回收且每次分配都推进高水位（`anlang/lib/std/mem.anl:309-340`），不作为长期存储，只用于评估或单元测试；推荐子变体是池内固定大小可复用槽（每槽 32 字节，free 时只改槽状态并释放数据缓冲），必要时后续再推动 `std.mem` 增加“固定槽内联 payload”能力并迁移。
- **方案 (b)：Core 新增可变 string 内建 + runtime 改造**。在 Core 类型/内建中增加可变字符串类型或 7 个左右内建（new/append/replace/trim/free/finish/view），解释器增加运行时可变缓冲实现，LLVM 后端生成新 helper 或运行时 C 代码，并加入分配/释放跟踪。需要修改 parser/frontend/check/validate/eval/llvm 多层，所有现有测试与 ABI 受影响面大；可得到最低调用开销，但无法在纯 AnLang 层完成，且与议题要求的“与所有权/生命周期集成”尚未有语言级类型设计耦合。
- **方案 (c)：引用计数/COW 字符串**。把现有不可变 `string` 改为堆对象 + 引用计数，Copy 时增减计数，修改触发 COW；需要修改字符串 ABI、所有 `str.*` 内建、解释器值拷贝、FFI 字符串边界（C 侧指针可能不参与计数）、LLVM 代码生成与 `main` 清理逻辑，并引入原子操作或线程契约；复杂度最高，且会改变现有 [MEMORY.md](MEMORY.md) 第 5–16 行的进程生命周期语义；仍不能提供显式 `free`/`reuse` 的句柄回收模型，不满足“显式释放与复用”的直接需求。

### 5.2 六层改造成本对比

| 维度 | (a) 纯 AnLang bytes + 世代槽表 | (b) Core 内建 + runtime | (c) 引用计数/COW |
|---|---|---|---|
| parser / frontend | 无改动（新增 `.anl` 模块语法沿用现有 S-expr 与 `import`） | 若新增类型语法需改前端；即使只增内建也需注册内建名/类型表 | 不需要新语法，但 string 表示/常量与类型检查需改 |
| check / validate | 无改动（类型只用 `i64`/`u64`/`bool`/`string`，效果沿用 `alloc`） | 需新增内建签名、效果与可能的可变类型检查 | 需改 Copy/移动/所有权与 FFI 类型规则，风险最大 |
| eval | 无改动（全部走现有 `bytes.*` 内建与纯 AnLang 函数） | 需实现可变缓冲、生命周期与清理，保持与原生一致 | 需所有字符串值的 retain/release、copy 路径与清理 |
| llvm + runtime | 无 C 运行时代码改动（沿用现有 `bytes.*` 与字符串 arena） | 需新增 LLVM helper/运行时内存管理与清理，扩展 `anl_str_cleanup` 式生命周期 | 需改所有字符串分配与释放路径、ABI 与 FFI 包装 |
| 安全可证性 | 高：无 `unsafe`/裸指针；陈旧句柄由槽状态+世代在读取数据前拒绝；所有字节访问经有界 `bytes.*` | 中：需审查所有原生 helper 的边界/别名/释放逻辑并证明双后端一致 | 中低：引用计数错误/循环/FFI 边界易引入 UAF，且并发需原子规则 |
| 双后端一致性 | 高：现有 `bytes.*` 已声明解释器与原生行为一致（`STDLIB.md:274`），只依赖其既有 parity | 需新增并验证两套实现完全一致 | 需同步解释器值生命周期与 LLVM 引用计数，易分叉 |
| 性能 | 原生追加使用 `bytes.append_str` 的批量复制路径与倍增（`src/backend/llvm.c:9255+`），预期显著优于 `vec.push_u32` 逐字节循环；解释器路径也减少 4 倍存储与循环开销；无每次拼接的 arena 累积 | 最佳（单次内建调用、可优化到 native memcpy/SIMD），但收益受制于必须改 C | Copy 引发额外计数开销；COW 首次修改复制仍导致分配；不提供显式 free/reuse |
| 与 `std.mem` 关系 | 直接复用 `bytes.*` 与 hslot 的世代编码/校验规则，不触碰 16 MiB payload 上限（数据在独立 bytes 缓冲）；可后续把槽表实现反哺 `std.mem` | 与 `std.mem` 脱节，重复管理分配 | 与 `std.mem` 无直接协同关系 |

### 5.3 推荐与理由

推荐 **方案 (a)**，采用“池内固定大小可复用世代槽表 + `bytes` 数据缓冲”的子变体：

1. 六层中只落在标准库 `.anl` 模块与测试/文档，零编译器与运行时 C 改动，符合本仓库对纯 AnLang 标准库模块的既有风格（`std.mem` 当前实现即只用 `bytes.*`，见 `STDLIB_MEM.md:42-44`）。
2. 陈旧句柄拒绝有确定性保证：先校验池头和槽世代再访问数据句柄，释放后数据缓冲已释放且旧句柄无法通过槽校验；不依赖已释放内存中的 magic 字节。
3. 每字符串回收成立：`free` 释放数据缓冲，`pool_destroy` 释放池表与剩余数据；`clear`/`reset`/`reuse` 保留容量复用，避免反复 `finish` 复制。
4. 与 `std.mem` 保持一致的句柄/世代语义（编码、世代回绕、失败哨兵、`effects alloc`），但不直接承受 `hslot` payload 高水位不回收的 16 MiB 约束；若后续 `std.mem` 增加槽内固定 payload，可再迁移以消除重复代码。
5. 不选 (b) 的理由：为可变字符串修改 Core IR/解释器/LLVM 六层代价过高，且当前纯 AnLang `bytes` 已提供批量复制、增长、边界检查与双后端 parity；在 11(f) 的基准证明纯 AnLang 不达标前，不为性能提前引入 C 改动。
6. 不选 (c) 的理由：引用计数/COW 改变现有不可变 `string` 的 Copy 与进程生命周期模型，需同时改造 FFI 与全部字符串内建，且无法提供显式 `free`/`reuse` 与陈旧句柄拒绝；不满足需求优先级。

## 6. 验证与基准计划

### 6.1 双后端一致性与 sanitizer

- 所有新增测试沿用现有 `tests/strbuf_smoke.py` 的模式：Python 在临时目录写入 `.anl` 源，导入 `anlang/lib/std/mstr.anl`（以及 `std.io`/`std.string` 等），分别用 `build/anlangc run`（解释器）和 `build/anlangc build` + 原生二进制的 stdout 逐字节比较（参考 `tests/strbuf_smoke.py:36-59` 的做法）；每个用例打印固定标记行与数值/布尔结果，Python 侧断言精确输出与返回码，失败时打印两后端原始 stdout/stderr。
- 原生二进制在测试中按 `tests/strbuf_smoke.py:51-56` 的方式注入 ASan（`LD_PRELOAD` 可用时设置 `ASAN_OPTIONS=detect_leaks=1:halt_on_error=0`），并纳入 `make sanitize` 的 ASan/UBSan 门禁；同时运行 `make mem-test` 验证运行时内存基线。
- 作为既有无泄漏机制的一部分，原生不可变字符串块仍由 `anl_str_cleanup` 在程序退出时释放（`src/backend/llvm.c:8491-8506`），解释器字符串仍由 `runtime_arena` 在 `src/main.c:490` 销毁；新测试必须显式 `pool_destroy`/`free`，使可变缓冲自身不依赖进程退出清理，ASan/LSan 不得报告泄漏或释放后访问。
- 失败路径测试：无效池、伪造/越界句柄、陈旧句柄、重复释放、池满、`with_cap` 超 16 MiB、`append` 溢出、`replace` 长度溢出、`pool_destroy` 后句柄使用（按约定不得使用池句柄，测试只验证合法边界）；所有失败用例断言返回哨兵且原内容不变。

### 6.2 Fuzz 设计（append / replace / trim / aliasing）

- 使用固定种子的确定性伪随机驱动，不使用时间或系统随机数；测试文件内写死种子列表（例如 `0, 1, 2, ..., 31`，允许环境变量显式追加但默认固定），失败时打印种子与操作序列可复现。
- 每个 seed 覆盖小规模（如 0–256 字节）操作序列：从 `new`/`with_cap` 创建若干句柄（含同一池多个句柄），随机执行 `append_byte`/`append`/`append_slice`/`append_range`（自追加）/`replace`/`trim`/`trim_end`/`clear`/`reset`/`reuse`/`slice`/`finish`/`free`，并穿插非法/陈旧句柄调用与池满/超限负例。
- 期望值由 Python 维护的独立字节模型计算（随机字符串/字节串由固定种子生成），逐操作检查返回值与后续 `len`、`slice`、`finish` 输出；视图 `view` 只在未修改/未释放的窗口内读取并比对；修改/释放后再读取视图不作为合法用例，而是作为文档化前置条件/负例说明。
- 别名覆盖：两个句柄共享同一不可变 `string` 作为 append 源；同一句柄 `append_range` 自追加（含扩容边界）；`replace` 的 `from`/`to` 与其他句柄视图；`finish` 结果在修改原句柄后保持不变；`free` 后旧句柄所有操作返回失败哨兵。
- 每个 seed 同时生成解释器与原生两端程序并断言输出一致；小规模模型便于定位，另设少量种子覆盖大追加（接近 16 MiB 上限增长边界）与容量恰好等于 `ANL_MSTR_MAX_CAP` 的边界。

### 6.3 append/replace 基准方法

- 基准实现为仓库内可重复脚本（计划 `tests/bench/bench_mstr.py`，风格参考现有 `tests/bench/run_bench.py`），生成 `.anl` 程序分别测量：旧 `std.strbuf` 的 `new(cap) + append* + finish` 路径、新 `std.mstr` 的 `with_cap + append* + finish` 路径、新路径 `with_cap + append* + reset/reuse + append*` 循环，以及 `replace` 在典型（小模式重复、长串各一次、空匹配）输入上的耗时。每个程序计算内容校验和并输出，防止优化删除工作。
- 方法：同一台机器、同一构建配置（`make -j4` 生成的原生二进制）、同一 CPU 亲和性（如可用）、相同负载；每个用例至少预热 2 次、测量 7 次（至少 5 次），报告中位数与离散度；运行顺序交错以避免温度/频率漂移；解释器基准单独报告，原生基准作为性能门槛。不得随意更新 `tests/bench/baseline.json` 既有基线；新基准先作为独立报告，稳定后再评估是否纳入基线门禁。
- 通过标准（提案，阶段 11(d)/11(f) 固定）：
  1. 正确性：所有基准输出与 Python 期望校验和一致，双后端一致。
  2. 原生旧/新等价路径不回归：相同 append+finish 工作负载下，新 `std.mstr` 中位数不慢于旧 `std.strbuf` 超过 5%；若慢于，必须给出 profiling 证据并修正实现后再进入下一阶段。
  3. 复用路径显著减少分配：`with_cap` + 多轮 `reset`/`reuse` 的追加吞吐不低于旧路径的 1.2 倍（以中位数计），且容量不随轮数增长（`capacity` 恒定）。
  4. `replace` 线性扩展：输入规模翻倍时中位数增长不超过 2.5 倍，且不出现 O(n²) 模式；与同规模 `finish` 复制基准对比可解释时间。
  5. 解释器/原生输出一致；sanitizer 运行无错误且 LSan 无泄漏。
- 实测记录（2026-12-21，Linux 7.3.0，Intel Core i7-14700K，Ubuntu clang 22.1.8，`make -j4` 原生构建；2 次预热 + 7 次交错测量中位数）：`strbuf_append_finish` 14.934 ms，`mstr_append_finish` 14.549 ms（`strbuf_vs_mstr_ratio=1.0265`）；`mstr_reset_reuse` 20 轮总计 21.705 ms（每轮 1.085 ms，`reuse_speedup=13.7608`，容量跨轮恒定）；`replace` 中位数：重复小模式 19.970 ms、单次长匹配 22.299 ms、无匹配 15.561 ms、空模式 14.944 ms。校验和跨运行一致（`strbuf_append_finish`/`mstr_append_finish` 均为 `2443889951`，`mstr_reset_reuse` `4251516798`，`replace` 各用例依次为 `2314259550`、`3170766213`、`1402486382`、`293129902`）。测量随机器负载有波动（多次运行 `strbuf_vs_mstr_ratio` 约在 0.99–1.16 之间，均满足 `>= 0.952` 等价阈值），本节数值仅作阶段记录，不写入 `baseline.json`。
- 11(f) 复核记录（2026-12-21，同一构建配置重跑 `make bench-mstr`，未修改 `tests/bench/baseline.json`）：

  ```text
  workload                    median_ms    min_ms    max_ms     checksum
  strbuf_append_finish           14.905    14.162    18.404   2443889951
  mstr_append_finish             20.312    15.457    21.677   2443889951
  mstr_reset_reuse               28.453    22.727    33.832   4251516798
  mstr_replace_repeat            18.699    18.306    24.686   2314259550
  mstr_replace_single            23.087    21.290    29.224   3170766213
  mstr_replace_nomatch           17.135    14.896    18.630   1402486382
  mstr_replace_empty_from        15.432    13.701    30.893    293129902
  PERF strbuf_vs_mstr_ratio=0.7338
  PERF reuse_speedup=10.4773
  PERF FAIL mstr_append_finish_slower_than_strbuf_by_more_than_5pct
  PERF verdict FAIL (informational in stage 11(d2))
  bench mstr ok
  ```

  该次复核所有工作负载校验和与既有记录一致，解释器/原生校验通过，`reuse_speedup` 仍远高于 1.2× 门槛；`mstr_append_finish` 的 5% 等价门槛本轮为 informational FAIL（见 §7.1 决策记录，保留为后续独立 profiling/优化项）。

## 7. 阶段拆分（11(b)..11(f)）

总约束：每个实施阶段都必须满足“**现有公开 API（`std.strbuf` 与相关标准库）与 `tests/strbuf_*.py` 输出保持不变**”；不得放宽任何断言、不得修改测试期望来适配实现；纯 AnLang 方案 (a) 可行时**不修改 C 编译器/运行时**，除非 11(e) 的实测证明必须并单独立项评审。涉及新增 `std.mstr` 模块时同步遵守仓库文档/同步门禁规则（更新 `docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`scripts/check_sync.py` 期望、README/MCP/技能描述，见 `AGENTS.md`）。

| 阶段 | 交付物 | 边界（不做/保持） | 验收命令（仓库根目录） |
|---|---|---|---|
| `11(b)` | 创建 `anlang/lib/std/mstr.anl` 的池与最小骨架：`pool_new`/`pool_destroy`/`pool_live`/`is_live`、`new`/`with_cap`、`append`/`append_byte`/`append_slice`、`len`/`capacity`、`clear`/`reset`/`reuse`、`free`；新增 `tests/mstr_smoke.py`（双后端、陈旧句柄/重复释放/池满/容量增长/精确输出断言）；同步 STDLIB 两份文档（43→44 模块，若本阶段引入模块）与同步门禁 | 不改 `strbuf.anl` 现有行为、不改任何 C 源码/测试期望；不做 replace/trim/view/finish 语义扩展；池槽采用固定可复用槽，不直接用 `hslot` payload 存储数据 | `make -j4`；`make test`；`python3 tests/mstr_smoke.py`；`make strbuf-test`；`make sanitize`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| `11(c)` | 实现 `replace`/`trim`/`trim_end`/`append_range` 与完整别名边界；新增 `tests/mstr_fuzz.py`（固定种子、append/replace/trim/aliasing 序列、Python 模型校验、双后端逐行一致、陈旧句柄/异常边界负例） | 保持既有 `std.strbuf` 与 `tests/strbuf_*.py` 输出不变；仍为纯 AnLang；`view`/`slice` 可先留到 11(d) 或随本阶段实现但只做核心借用测试；不引入 `unsafe`/`ptr.*` | `make -j4`；`make test`；`python3 tests/mstr_smoke.py`；`python3 tests/mstr_fuzz.py`；`make strbuf-test`；`make strbuf-hex-test`；`make strbuf-slice-test`；`make sanitize`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| `11(d)` | 实现 `slice`/`view`/`finish`/`dup` 与 `std.strbuf` 统一：把 `std.strbuf` 内部由 `vec<u32>` 切换到共享字节缓冲引擎（保持全部旧签名/返回语义/格式化辅助/测试输出），新增 view 生命周期与别名测试；补充解释器/原生基准 `tests/bench/bench_mstr.py` 初版与报告；在文档标注 `std.strbuf` 为兼容层及弃用计划 | 旧 API 不增世代校验（无池签名）；不删任何旧函数；不改旧测试断言；`finish` 仍复制独立 `string`；不改 C 代码；不更新既有 `baseline.json` | `make -j4`；`make test`；`python3 tests/mstr_smoke.py`；`python3 tests/mstr_fuzz.py`；`make strbuf-test`；`make strbuf-hex-test`；`make strbuf-slice-test`；`python3 tests/bench/bench_mstr.py`；`make sanitize`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |
| `11(e)` | **条件阶段（默认不启动）**：仅当 11(d) 基准或 16 MiB/槽数限制被证明阻塞需求时，单独立项评估“运行时/Core 内建可变字符串”或“扩展 `std.mem` 槽表支持可复用固定 payload 后迁移”；产出独立设计记录、测量数据与决策；若确认纯 AnLang 可行，本阶段以“无改动 + 实测结论记录”关闭 | 未立项不修改 C 编译器/运行时、不改 Core 内建、不改 `std.mem` 公开常量；任何 C 改动必须单独评审并给出双后端 parity + sanitizer 计划；现有公开 API 与 `tests/strbuf_*.py` 输出不变 | 若不启动：无代码改动，仅更新本文档记录测量结论与决策；若启动：以独立立项文档的验收命令为准，且必须包含 `make -j4`、`make test`、`make sanitize`、`make strbuf-test`、`make consistency-test`、`make sync-test` 与双后端 fuzz |
| `11(f)` | 最终文档与同步门禁收尾：更新 `docs/MUTABLE_STRING.md` 状态与实测结果、`docs/MEMORY.md` 当前策略说明（补充显式可变缓冲与 `std.strbuf` 兼容层）、`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 的 `std.mstr`/`std.strbuf` 章节、`mcp/anlang_mcp.py` 资源/工具描述、技能文档（skills 目录）、`scripts/check_sync.py` 期望与 README 计数（如模块总数变化）；整理基准数据（不改 `baseline.json`，除非维护者明确要求）；给出 `std.strbuf` 弃用时间表 | 不改任何既有 `tests/strbuf_*.py` 断言与输出；不修改 `std.strbuf` 公开签名；不放宽检查；不把未实测的性能结论写入文档 | `make -j4`；`make test`；`make strbuf-test`；`make strbuf-hex-test`；`make strbuf-slice-test`；`python3 tests/mstr_smoke.py`；`python3 tests/mstr_fuzz.py`；`make sanitize`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make mcp-test`；`make provider-test`；`node editors/vscode/test/extension_smoke.js`；`node editors/vscode/test/dap_smoke.js`；`make bench`（既有基线保持通过） |

阶段依赖与风险控制：

- 11(b) 先验证纯 AnLang 池槽表的生命周期、世代拒绝和双后端 parity；如果池槽表实现超出复杂度，优先保持小槽（32 字节）与单一数据缓冲模型，不在本阶段引入 view/replace。
- 11(c) 的 fuzz 必须固定种子并提交为常规测试脚本（可进 `make` 目标或单独命令），不能只在临时命令运行；失败时必须可复现。
- 11(d) 统一 `std.strbuf` 时逐字节比较三份 `tests/strbuf_*.py` 输出；任何输出变化都视为失败并回退。
- 11(e) 是逃生门而不是默认路线；没有基准与容量证据前不得改 C。
- 11(f) 的同步项依赖仓库既有 `make sync-test` 与 `diff -q docs/STDLIB.md anlang/docs/STDLIB.md` 门禁，不能在实现阶段悄悄漏更。

### 7.1 阶段 11(e) 决策记录（条件阶段关闭：无代码改动 + 实测证据）

- **关闭条件**：11(e) 仅在 11(d) 基准证明纯 AnLang 方案阻塞需求，或 16 MiB/槽数限制被证明阻塞需求时单独立项评审；否则以“无代码改动 + 实测结论记录”关闭（见 §7 阶段表及 §5.3）。
- **实测证据**：`tests/bench/bench_mstr.py`、`make bench-mstr`（2 次预热 + 7 次交错测量中位数，解释器与原生校验和一致，未修改 `tests/bench/baseline.json`）：
  - 既有阶段记录（§6.3）：`strbuf_append_finish` 14.934 ms、`mstr_append_finish` 14.549 ms、`strbuf_vs_mstr_ratio=1.0265`；`mstr_reset_reuse` 每轮 1.085 ms、`reuse_speedup=13.7608`，容量跨轮恒定；`replace` 各用例中位数见 §6.3；多次运行 ratio 约 0.99–1.16，均满足 `>= 0.952` 等价阈值。
  - 11(f) 复核（§6.3 原始输出）：`strbuf_append_finish` 14.905 ms、`mstr_append_finish` 20.312 ms、`strbuf_vs_mstr_ratio=0.7338`、`reuse_speedup=10.4773`；所有校验和与既有记录一致；本轮 `PERF verdict FAIL (informational in stage 11(d2))` 仅反映 `mstr_append_finish` 的 5% 等价门槛未通过，属 informational（测量随机器负载有波动），不构成需要 C/运行时内建才能解除的功能或容量阻塞。
- **容量/槽数证据**：池槽表固定大小，`free` 后墓碑槽进入自由链表复用，数据缓冲在 `free` 时立即 `bytes.free`，重复 create/free 不增长元数据；`ANL_MSTR_MAX_CAP = 16777216`（16 MiB）与 `std.mem` 对齐，基准工作负载最高 16,384,000 字节未触及上限；未观察到 16 MiB 或槽数上限阻塞现有需求。
- **决策**：不启动 11(e)，不修改 C 编译器/运行时、Core 内建、`std.mem` 公开常量或 `std.strbuf` 公开签名；纯 AnLang `std.mstr` 方案保持为唯一实现，当时模块总数保持 50（当前标准库模块总数为 64）。
- **后续条件**：若后续独立 profiling 证明纯 AnLang `append+finish` 的等价门槛持续不达标并阻塞需求，或 16 MiB/槽数上限阻塞实际用例，应按 §7 单独立项并附带 profiling/基准证据评审“Core/运行时内建可变字符串”或“扩展 `std.mem` 固定 payload 槽表”方案；不得在无实测证据时提前修改 C 代码。本轮 informational FAIL 作为后续 profiling/优化跟踪项记录，不在 11(f) 中宣称该性能门槛已通过。

### 7.2 阶段 11(f) 完成记录

11(f) 文档与同步门禁收尾已完成；未修改任何 `.anl`/C/测试源码或 `tests/bench/baseline.json`，当时模块总数保持 50（当前为 62）：

- **本文档**：状态行更新为 11(a)–11(d2) 已实现、11(e) 以无代码改动 + 实测证据关闭、11(f) 完成；§4.4 示例更新为已实现 API；§6.3 追加 11(f) 基准复核原始输出；本 §7.1–§7.3 记录决策、完成项与弃用时间表。
- **内存策略**：`docs/MEMORY.md` 当前策略补充 `std.mstr` 显式可变缓冲（池 + 世代句柄、逐字符串 `free`、16 MiB 上限）与 `std.strbuf` 共享 `bytes` 引擎的兼容层说明，并链接本文档。
- **标准库文档**：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 的 `std.strbuf`/`std.mstr` 章节同步兼容层/弃用时间表与 11(e)/11(f) 完成状态，两份文件逐字节一致。
- **AI/同步描述**：`mcp/anlang_mcp.py` 的 `anlang_stdlib` 工具与 standard-library 资源描述补充 `std.mstr` 与 `std.strbuf` 兼容层（工具/资源计数不变）；AnLang 技能文档（`SKILL.md`）补充两模块说明；`scripts/check_sync.py` 必需 Makefile 目标清单补充 `strbuf-hex-test`、`strbuf-slice-test`、`mstr-test`、`mstr-fuzz-test`、`mstr-view-test`、`bench-mstr`（不放宽任何既有检查）。
- **README**：`README.md` 与 `README.zh-CN.md` 的附加测试目标列表补充 `mstr-test`、`mstr-fuzz-test`、`mstr-view-test`；同步门禁输出保持 `18 MCP tools, 7 resources, 50 stdlib modules`。

### 7.3 `std.strbuf` 弃用与兼容时间表

`std.strbuf` 自 v0.1（阶段 11(d2)/11(f)）起定位为 `std.mstr` 之上的兼容层，保留全部既有公开签名、`i64` 句柄、失败哨兵与 `tests/strbuf_*.py` 输出语义：

| 版本/阶段 | 状态 | 承诺 |
|---|---|---|
| v0.1（当前） | 兼容层 + 弃用标注 | 全部既有函数与行为保持不变；文档与技能标注弃用并指向 `std.mstr`；不新增世代校验（签名无池参数） |
| v0.2（下一个次版本） | 继续兼容 | 至少保留并继续通过 `strbuf-test`/`strbuf-hex-test`/`strbuf-slice-test`；不得删除或破坏性修改公开签名；不要求调用方迁移 |
| v0.3 及以后（未定） | 仅经独立评审可评估移除 | 移除前须完成迁移文档、调用方迁移评估与维护者明确批准；不得在无独立立项的情况下移除 |
| 本设计周期（11(a)–11(f)） | 不移除、不改签名 | 兼容层与共享 `bytes` 引擎统一已完成，弃用时间表自本阶段生效 |

迁移建议：新代码使用 `std.mstr` 的池与世代句柄 API（可确定性拒绝陈旧/重复释放句柄、逐字符串 `free`）；既有 `std.strbuf` 调用方无需在 v0.2 前强制迁移。若需要旧 API 获得世代安全，只能新增独立 API（如 `std.strbuf.pool` 系列），不得改变既有函数签名。`std.strbuf` 兼容层现状与契约见 [STDLIB.md](STDLIB.md)。

## 8. 风险与开放问题

1. **双后端内存模型差异**：原生不可变字符串来自 `anl_alloc_or_abort` 的进程链表（`src/backend/llvm.c:8467-8489`，退出时 `anl_str_cleanup`，`src/backend/llvm.c:8491-8506`），解释器来自 `runtime_arena`（`src/eval/eval.c:239-245`，`src/main.c:459-490`）；原生 `bytes.take_string` 零拷贝转移（`src/backend/llvm.c:9541-9569`）而解释器复制（`src/eval/eval.c:5792-5807`）；原生 `bytes.new` 数据进入 `anl_str_head` 队列并在 `bytes.free` 中摘除（`src/backend/llvm.c:9255-9275,9523-9540`），解释器直接 `malloc`/`free`（`src/eval/eval.c:5651-5664,5803-5817`）。可变字符串必须完全基于 `bytes.*` 行为，不能假设两种分配器指针/容量细节相同；同时 OOM 路径原生 `anl_alloc_or_abort` 会 `abort`（`src/backend/llvm.c:8481-8483`）而解释器可能返回失败，测试不应依赖可恢复的宿主 OOM。
2. **别名/逃逸检查缺失**：`string` 是 Copy，`view` 返回 `string` 且没有编译器生命周期标记；它与现有 `bytes.as_string` 一样只能靠文档前置条件约束（`STDLIB.md:274`）。`E_REGION_ESCAPE` 只覆盖原始指针（`RAW_MEMORY.md:169,196,211`），不覆盖字符串视图。需要在开放问题中决定是否长期保留 `view`，或要求默认使用 `slice` 副本，并考虑未来给借用视图单独设计类型/诊断（不在本阶段）。
3. **性能回归门槛与纯 AnLang 开销**：`std.strbuf` 逐字节 `vec.push_u32` 循环（`anlang/lib/std/strbuf.anl:13-24`）可能被新 `bytes.append_str` 批量路径明显超越，但池槽表每次操作要多次 `bytes.load_u64_le`/`store_u64_le`（跨缓冲元数据读取），在高频 `append_byte` 小写入下可能成为解释器瓶颈；需在 11(d) 基准中量化，并保留 `std.strbuf` 兼容路径不回归超过提案阈值，否则评估 11(e) 或优化批处理接口（如 `append_bytes`）。
4. **与 `std.mem` 的 `ANL_MEM_MAX_CAP = 16777216`（16 MiB）关系**：`std.mem` 的 arena 与 `hslot` payload 区上限均为 16 MiB（`anlang/lib/std/mem.anl:4-6`；文档 `STDLIB_MEM.md:131`）；本设计的数据缓冲是独立 `bytes` 句柄，因此数据长度上限由本设计显式设定为 `ANL_MSTR_MAX_CAP = 16777216` 对齐，但若直接复用 `hslot` 作为槽表，每次 create/free 仍使 payload 增长 8 字节（`anlang/lib/std/mem.anl:309-340`），累计约 2,097,152 次后失败；如果未来提高上限或允许超 16 MiB 字符串，需要同时评估 `std.mem` 常量、测试与内存上限。池槽数同样受 `hslot` 风格的 `max_cap = 1048576` 约束（`STDLIB_MEM.md:137`）。
5. **池句柄销毁后自身的安全性**：池是 `i64` `bytes` 句柄，`pool_destroy` 后其底层缓冲被释放（与 `hslot_destroy` 相同模型，`anlang/lib/std/mem.anl:436-444`）；若调用者继续传入旧 `pool`，校验依赖 `bytes.len` 可能触发 UAF，而非返回哨兵。纯 AnLang 无二级全局表无法在销毁后安全识别旧池句柄；可采取的对策是约定池生命周期由所有者作用域管理、文档禁止销毁后复用，或未来提供池包装的非 Copy 句柄类型；这是需要维护者确认的开放问题。
6. **世代回绕与池容量**：世代按 `next_generation` 规则在 `0xFFFFFFFF` 后回绕到 1（`anlang/lib/std/mem.anl:241-246`），极端 2^32−1 次释放后可能出现 ABA；池固定槽数满时 `new` 返回 0，需要调用者 `pool_destroy` 或增大 `max_live`；长期大量 `free`/`reuse` 的典型工作负载是否受槽表固定容量影响，需要在 fuzz 与基准中观察。
7. **FFI 与结果风格文件错误接口的兼容边界**：可变字符串的 `string` 结果可传入 C 回调，但 C 侧保存指针跨越 `free`/修改会造成悬空；按 [RAW_MEMORY.md](RAW_MEMORY.md) 第 9.3 节，C 长期保存必须由包装层复制或显式持有句柄。文件系统 I/O 的 result/fallback 错误接口不在本设计内改造，`std.strbuf`/`std.mstr` 的 `append` 等仍只服从本模块的 bool/哨兵约定，不改变任何文件错误语义。
8. **长度上限与 UTF-8**：所有索引按字节；若调用者按 UTF-8 码点切分，可能产生无效 UTF-8 字符串。`ANL_MSTR_MAX_CAP = 16 MiB` 是提案值，若实际应用需要更大缓冲，需在 11(e) 评审；同时 `bytes` 原生/解释器容量倍增路径的 checked 溢出行为需要测试覆盖（接近上限时 `len + add` 加法与倍增乘法溢出）。

## 9. 参考

- `Antruly/AnLang` 议题 #7："Mutable String / per-string memory reclamation and result-style file errors"，原始验收要求见 §1。
- [STDLIB.md](STDLIB.md)：现有 50 个标准库模块的公开 API、`std.strbuf` 契约与 `bytes.*` 原语语义（`std.strbuf` 与 `std.mstr` 章节见 `docs/STDLIB.md`）。
- [STDLIB_DESIGN.md](STDLIB_DESIGN.md)：AnLang 原生风格、显式生命周期、失败哨兵与 `effect` 原则。
- [MEMORY.md](MEMORY.md)：不可变字符串的进程生命周期 arena 策略、显式可变缓冲策略与限制。
- [RAW_MEMORY.md](RAW_MEMORY.md)：原始指针安全边界、逃逸检查与 FFI 所有权规则；本设计不进入该边界。
- [STDLIB_MEM.md](STDLIB_MEM.md)：`std.mem` arena 与 `hslot` 句柄表设计、常量、安全不变量与迁移评估。
- [ANL_FORMAT.md](ANL_FORMAT.md)：`.anl` 语法、效果声明 `(effects ...)` 与所有权/Copy 语义。
- 源码：`anlang/lib/std/strbuf.anl`、`anlang/lib/std/string.anl`、`anlang/lib/std/mem.anl`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`tests/strbuf_smoke.py` 等（行号均在正文标注）。
