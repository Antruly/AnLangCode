# 泛型字符串键映射 `std.gstrmap<V>` 设计 v0.1

- 状态：设计草案 v0.1（gap plan 第 12 项 12(f2b2) 其余通用容器；**仅设计文档，尚未实现**）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项 12(f2b2) 其余部分
- 依赖：[编译器设计](COMPILER.md)、[泛型、单态化与最小 trait 设计](GENERICS.md)、[后续泛型容器设计](GENERIC_CONTAINERS.md)、[泛型回调迭代与借用元素访问设计](GENERIC_CALLBACKS.md)、[验证器设计](VALIDATOR.md)、[标准库文档](STDLIB.md)、[`std.mem` 设计](STDLIB_MEM.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[标准库设计原则](STDLIB_DESIGN.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[AI 工具集成](AI_TOOLING.md)
- 实现入口（计划）：`anlang/lib/std/gstrmap.anl`、`tests/gstrmap_smoke.py`、`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`README.md`、`README.zh-CN.md`、`docs/GENERICS.md`、`docs/GENERIC_CONTAINERS.md`

本文是纯设计文档：**不新增或修改任何 `.c`/`.h`、标准库 `.anl`、测试、`Makefile`、CI、MCP、技能、README、同步脚本或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`**；标准库模块计数保持 52，`anlang` 子模块保持干净。文中所有新模块、API、测试、阶段与同步变更均为**提案**或**计划**，现状以当前工作树为准。

本文使用以下术语：

- **固定键字符串映射（fixed string-key map）**：键类型冻结为内置 Copy 类型 `string`，不通过 trait/bounds 或用户哈希/相等回调抽象键；哈希与相等在模块内本地实现。
- **泛型 Copy 标量值 `V`**：值只支持可整数往返的 Copy 标量（步长 1/4/8 的 `u8`/`u32`/`u64` 等），不含线性值、结构体序列化或析构路径。
- **步长（stride）**：单态化后折叠的 `(sizeof T)`，取值 `1`/`4`/`8`；头部偏移 32 记录已绑定的步长，`0` 表示尚未绑定。
- **槽段（slot segment）**：`std.mem` arena 段，每段带 32 字节 arena 头，载荷为 2 的幂字节数；每槽固定 32 字节。容量超过 524288 时使用两个槽段。
- **墓碑（tombstone）**：开放寻址删除后保留的槽标记 `1`，插入时可复用，`rehash` 或 `clear` 时压缩/清零。
- **哨兵/失败返回**：纯 AnLang 无异常；失败通过 `0`/`false`/`fallback`/原输入/无操作表达，不产生运行时诊断。

## 1. 状态、范围与术语

本设计对应 12(f2b2) 其余通用容器中的 `std.gstrmap<V>`：在现有专用 `std.strmap`（`string -> i64`）经验之上，提供“固定 `string` 键 + 泛型 Copy 标量值 `V`”的开放寻址映射。范围为**设计冻结**：定义模块名、头部与槽布局、API 签名与效果、所有权/借用规则、失败语义、诊断复用、测试验收、阶段拆分、实现同步清单与风险；不涉及任何代码落地。

明确约束：

- 不依赖 trait/bounds、类型推断、闭包、动态分派或函数类型区域参数；不使用 `unsafe`/`ptr.*`，不新增 C 原语，不修改编译器/运行时/LLVM 后端。
- 设计阶段不新增模块，标准库模块计数保持 52；实现阶段 A 引入 `std.gstrmap` 时作为单一显式步骤从 52 变为 53（见 §9、§10）。
- 不改动 `std.strmap`、`std.mem`、`std.gvec`、`std.gdeque` 等既有模块及其测试；不修改 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（两者当前逐字节一致，设计阶段保持未触碰）。
- 实现方式复用既有泛型容器模式：纯 AnLang 模板、显式 `(inst NAME TYPE...)`、`bytes.*` 原语与 `std.mem` arena，零 C 改动。

## 2. 现状与动机

### 2.1 现有 `std.strmap`（已实现，固定 `string -> i64`）

`std.strmap` 是纯 AnLang 开放寻址哈希表（`docs/STDLIB.md:371-383`、`anlang/lib/std/strmap.anl`）：

- **常量与槽宽**：`max_cap()` 返回 `1048576`（`anlang/lib/std/strmap.anl:6-8`）；每段最多 `seg_slots()` = `524288` 槽（`:10-12`）；槽大小 `slot_size()` = `32` 字节（`:18-20`）；`seg_payload(cap)` 在 `cap == max_cap` 时为 `524288*32`，否则为 `cap*32`（`:22-25`）。
- **头部**：64 字节 `bytes` 句柄；`valid` 依次检查 `magic@0`（`anlang/lib/std/strmap.anl:14-16`、`:53`）、`cap@8`（`:56`）、`cnt@16`（`:62`）、`tomb@24`（`:64`）、第一槽段句柄 `su@32`（`:67`）、键缓冲句柄 `ku@40`（`:73`）、键缓冲逻辑长度 `keylen@48`（`:104-105`）、第二槽段句柄 `s2@56`（`:80`、`:87-102`）；句柄通过 `std.mem` 的 `mem_valid`（导入别名，`anlang/lib/std/strmap.anl:4`）校验，并要求 `cap` 为 `[8, 1048576]` 的 2 的幂、`cnt + tomb <= cap`（`:57-66`）。
- **槽段**：槽位存储按 `docs/STDLIB_MEM.md` §13 迁移到 1–2 个 `std.mem` arena 段（`docs/STDLIB_MEM.md:419-482`；决策见 `:440-459`）。段内槽偏移为 `slot_off(slot) = 32 + local*32`，`local` 在 `slot >= 524288` 时减 `524288`（`anlang/lib/std/strmap.anl:108-113`）；每槽字段为 `tag@0`、`key_off@8`、`key_len@16`、`value@24`，均以 `bytes.load_u64_le`/`store_u64_le` 访问（`:115-124`、`:259-269`）。
- **哈希与比较**：本地 FNV-1a 64 位 + 位混合（`anlang/lib/std/strmap.anl:27-41`），`tag_of` 把 0/1 映射到 2/3 以避免与空槽/墓碑冲突（`:43-47`）；键比较逐字节校验长度与内容（`key_equals`，`:163-178`）；查找线性探测到空槽、插入优先记录首个墓碑（`:180-257`）。
- **插入/删除/清空**：`put` 在 `(len + tombs) * 10 >= cap * 7` 时扩容或同容量重排（`anlang/lib/std/strmap.anl:469-479`）；命中已有键只更新值（`:491-496`）；新键向独立键缓冲 `append_range` 复制字节（`:497-505`）；`remove` 置墓碑并维护计数（`:548-568`）；`rehash` 新建槽段与紧凑键缓冲、复制存活项后释放旧缓冲（`:271-381`）；`clear` 清零槽段、截断键缓冲并保留容量（`:570-588`）；`free` 释放两段、键缓冲与头部（`:590-601`）。
- **容量与失败语义**：`new(cap)` 取不小于 `max(cap, 8)` 的最小 2 的幂，超过 `1048576` 或分配失败返回 `0`（`anlang/lib/std/strmap.anl:383-386`、`:418-453`）；无效/伪造/损坏头部返回 `0`/`false`/`fallback`/无操作；键字节复制到映射自有缓冲，支持空串、内嵌 NUL 与任意字节。

### 2.2 为什么需要泛型值映射

现有 `std.strmap` 的值固定为 `i64`；任何 `u8`/`u32` 值或非整数宽度语义只能由调用者手工截断/转换，或复制整套哈希表实现。`std.gstrmap<V>` 在保持 `std.strmap` 已冻结的键契约、槽段布局与失败语义的同时，把值字段改为按单态化步长 1/4/8 读写的泛型槽；典型用途包括配置项表（`string -> u8/u32`）、名字到计数/索引/标志的映射、以及未来在无 trait 条件下对字符串键容器的统一复用。键哈希/相等固定为本地 FNV-1a + 字节比较，不需要任何 trait/bounds、闭包或新 C 原语，正好复用 `std.gdeque`/`std.gvec` 已验证的单态化、`.anh` 模板、缓存与双后端管线。

## 3. 冻结设计决策

1. **模块与文件名**：模块名冻结为 `std.gstrmap`，计划文件 `anlang/lib/std/gstrmap.anl`；设计阶段不创建该文件，模块计数保持 52。
2. **键冻结为 `string`**：不引入 trait/bounds、哈希/相等回调、闭包或 `std.gmap<K,V>` 风格泛型键；模块本地复制 `std.strmap` 的 FNV-1a 位混合哈希、`tag_of` 与逐字节 `key_equals`（`anlang/lib/std/strmap.anl:27-47`、`:163-178`），不导入 `std.strmap` 模块本身。
3. **值泛型且仅 Copy 标量**：显式类型参数 `V`（模板中写作 `T`）只出现在 `put<T>`/`get_or<T>`；步长限制为 `sizeof T ∈ {1,4,8}`（`u8`/`u32`/`u64` 等可整数往返 Copy 标量）。线性值、结构体逐字段序列化与析构不在范围内。
4. **显式实例化、无推断**：调用写法为 `(call (inst put u32) h key value)`、`(call (inst get_or u64) h key fallback)`；这与任务描述中的 `(call (inst gstrmap_put u32) ...)` 风格一致（显式给出类型实参，不推断；模块限定展示名可写作 `std.gstrmap.put<u32>` 或 `gstrmap_put`，实际导出函数名为 `put`/`get_or`，与 `std.strmap`/`std.gdeque` 命名一致）。
5. **仅句柄 API**：与 `std.strmap` 一致，所有函数接收原始 Copy `i64` 句柄 `h`，`new` 返回 `i64`；不定义线性包装结构体，也不重复提供 `*_h` 后缀辅助（`std.gvec`/`std.gdeque` 的 `*_h` 是绕开线性结构体消费的设计，本模块无此问题）。`get_or_copy`/`get_or_h` 等冗余名不提供。
6. **`new` 非泛型、步长延迟绑定**：`new(cap u64) -> i64` 不知道也不接收 `V`，头部偏移 32 的 `stride` 初始为 `0`（未绑定）；第一次成功的 `put<T>` 把 `stride` 绑定为 `sizeof T`。之后 `put<T>`/`get_or<T>` 校验步长一致，不匹配返回 `false`/`fallback`，不发生跨步长误读。`clear` 保留已绑定步长。
7. **存储布局复用 `std.strmap` 槽段**：槽段使用 `std.mem` arena（1–2 段、每槽 32 字节、偏移 `32 + local*32`），键缓冲仍为独立 `bytes` 句柄；头部扩展为 72 字节以容纳显式 `stride` 字段（见 §4）。`new`/`rehash`/`clear`/`free` 与 `std.mem` 的 `arena_new`/`arena_free`/`valid` 交互方式镜像 `std.strmap`（`anlang/lib/std/strmap.anl:4`、`:383-453`）。
8. **零 C 改动**：全部实现为纯 AnLang 模板 + 既有 `bytes.*` 原语（`get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le`、`append_range`、`truncate`、`free` 等），不使用 `unsafe`/`ptr.*`，不新增诊断枚举或 Core 原语。

## 4. 布局、校验与失败语义

### 4.1 72 字节头部（外层 `bytes` 句柄）

`header_len() = 72`。相对 `std.strmap` 的 64 字节头部，本设计在偏移 32 增加 `stride` 字段，其余字段语义沿用；全部为小端 `u64`：

| 偏移 | 字段 | 说明 |
|---|---|---|
| 0 | `magic` | 固定魔数 `7454429843038498817`（`0x677374726d617001`），与 `std.strmap` 的魔数区分 |
| 8 | `cap` | 槽位总数，2 的幂，`8 <= cap <= 1048576` |
| 16 | `len` | 存活条目数，`0 <= len <= cap` |
| 24 | `tombs` | 墓碑数，`0 <= tombs <= cap`，且 `len + tombs <= cap` |
| 32 | `stride` | `0`（未绑定）或 `1`/`4`/`8`；`0` 时必有 `len == 0 && tombs == 0` |
| 40 | `seg1` | 第一槽段 `std.mem` arena 句柄（`i64` 的 `u64` 转换值） |
| 48 | `keys` | 键缓冲 `bytes` 句柄，初始容量 16 字节，存放复制的键字节 |
| 56 | `keylen` | 键缓冲当前有效长度；必须等于 `bytes.len(keys)` |
| 64 | `seg2` | 第二槽段 arena 句柄；仅当 `cap == 1048576` 时非 0，否则必须为 0 |

初始状态：`magic` 写入魔数，`cap` 为不小于 `max(cap, 8)` 的最小 2 的幂，`len = tombs = stride = keylen = 0`，`seg2 = 0`（除最大容量）；`keys` 为 `bytes.new(16)` 的新句柄（初始逻辑长度 0）。`new(cap)` 在 `cap > 1048576` 或任一步分配/初始化失败时返回 `0`，并释放已分配的段/键/头部缓冲（镜像 `anlang/lib/std/strmap.anl:383-453`）。`cap` 输入 `0` 按最小容量 8 处理。

### 4.2 槽段与槽布局

- 常量：`max_cap() = 1048576`、`seg_slots() = 524288`、`slot_size() = 32`、`initial_cap() = 8`、`header_len() = 72`。
- `seg_payload(cap)`：`cap == max_cap` 时为 `524288 * 32 = 16777216`（恰为 `std.mem` 的 `ANL_MEM_MAX_CAP`），否则为 `cap * 32`（`anlang/lib/std/mem.anl:4-6` 的最大容量；`arena_new` 见 `:51-71`）。
- `cap <= 524288` 使用一个槽段 `seg1`，`seg2 = 0`；`cap == 1048576` 使用两个槽段，各承载 524288 槽、载荷均为 16777216 字节。段句柄经 `mem_valid` 校验且 `bytes.len(seg) == 32 + seg_payload(cap)`（arena 头 32 字节，镜像 `anlang/lib/std/strmap.anl:83-102`）。
- 槽位全局下标 `slot`（`0 <= slot < cap`）映射到段内局部下标 `local = (slot < 524288) ? slot : slot - 524288`；对应段句柄 `sh = (slot < 524288) ? seg1 : seg2`；槽起始偏移 `slot_off = 32 + local * 32`（沿用 `anlang/lib/std/strmap.anl:108-113` 的偏移公式）。最后一个槽的末字节恰为段的总长度。
- 每槽 32 字节固定字段（偏移相对槽起始）：

| 槽内偏移 | 字段 | 说明 |
|---|---|---|
| 0 | `tag` | `0` 空槽、`1` 墓碑、其余为混合哈希标记（`tag_of` 保证非 0/1） |
| 8 | `key_off` | 键字节在 `keys` 缓冲中的偏移 |
| 16 | `key_len` | 键字节长度（支持空串与 NUL） |
| 24 | `value` | 8 字节值字段；仅按 `sizeof T`（1/4/8）读写的低 `stride` 字节有效，其余字节始终为 0 |

值读写通过模块内泛型辅助 `load_elem<T>(h, off, fallback)` 与 `store_elem<T>(h, off, value)` 完成，按单态化折叠的 `(sizeof T)` 选择 `bytes.get_u8`/`set_u8`（步长 1）、`bytes.load_u32_le`/`store_u32_le`（步长 4）、`bytes.load_u64_le`/`store_u64_le`（步长 8），与 `anlang/lib/std/gvec.anl:168-204` 的分支一致；这里的 `h` 是所选槽段的 arena 句柄，`off = slot_off + 24`。槽段创建与清零时由 `std.mem` arena 初始化全部字节为 0（`anlang/lib/std/mem.anl:51-71`、`anlang/lib/std/strmap.anl:126-143`），因此更宽步长读到的上界字节始终为 0。`rehash` 复制值字段时无需知道 `T`：把槽内偏移 24 的 8 字节整体按 `load_u64_le`/`store_u64_le` 原样搬运即可（对步长 1/4，高字节恒为 0）。

### 4.3 键存储

键缓冲是映射自有的独立 `bytes` 句柄（头部偏移 48），初始 `bytes.new(16)`，不假设 NUL 结尾：

- `put` 插入新键时把调用者传入的 `string` 字节经 `bytes.append_range` 复制到缓冲尾部，记 `koff = keylen`、`klen = str.len key`，并更新 `keylen = keylen + klen`；调用结束后映射不保留调用者的字符串或任何 `bytes.as_string` 视图，调用者可安全修改源缓冲或释放其句柄。
- 更新已存在键只覆盖槽内 `value` 字段，不追加、不复制键字节。
- 失败路径：若 `append_range` 成功而随后的槽字段/值写入失败，调用 `bytes.truncate(keys, koff)` 回滚键缓冲长度并返回 `false`。
- `remove` 只把槽标记置为墓碑，不回收该键的字节；被删键的字节成为孤儿，直到下一次 `rehash`（重建紧凑键缓冲）或 `clear`（截断为 0）。
- 键偏移与长度在查找、`valid` 与 `rehash` 中均校验 `key_off <= keylen` 且 `key_len <= keylen - key_off`；`keylen` 始终等于 `bytes.len(keys)`。

### 4.4 有效性、增长、墓碑与失败返回

`valid_header(h)`（非泛型）先拒绝 `h <= 0`，随后只读检查：`bytes.len(h) == 72`；`magic` 匹配；`8 <= cap <= 1048576` 且 `cap` 为 2 的幂；`len <= cap`；`tombs <= cap`；`len + tombs <= cap`；`stride ∈ {0,1,4,8}`，且 `stride == 0` 时 `len == 0 && tombs == 0`；`seg1` 非 0、不等于 `h`、位于正 `i64` 范围、通过 `mem_valid` 且 `bytes.len(seg1) == 32 + seg_payload(cap)`；`seg2` 在 `cap == 1048576` 时非 0、通过 `mem_valid`、`bytes.len(seg2) == 32 + seg_payload(cap)` 且与 `h`/`seg1`/`keys` 互不相同，否则必须为 `0`；`keys` 非 0、位于正 `i64` 范围且与 `h`/`seg1`/`seg2` 互不相同；`keylen == bytes.len(keys)`。任一条件不满足即无效，**不读写槽载荷、不修改头部或缓冲、不释放任何句柄**。

`valid<T>(h)`：`supported<T>` 为真（`(sizeof T)` 为 1/4/8）且 `valid_header(h)` 为真，且 `stride == sizeof T` 或（`stride == 0` 且 `len == 0 && tombs == 0`）。`put<T>` 另允许在 `stride == 0 && len == 0 && tombs == 0` 时绑定步长；`get_or<T>` 在 `stride == 0` 的空映射上直接返回 `fallback`。`len`/`capacity`/`contains`/`remove`/`clear`/`free` 只依赖 `valid_header(h)`，不感知 `T`。

增长/重排策略冻结如下（镜像 `anlang/lib/std/strmap.anl:469-479`）：

1. `put<T>` 在插入前若 `(len + tombs) * 10 >= cap * 7`：若 `len * 10 >= cap * 7`，要求 `cap < max_cap`，以 `cap * 2` 调用 `rehash`，否则返回 `false`（达到 1048576 且存活比例不低于 70%）；若 `len * 10 < cap * 7`，以同一 `cap` 调用 `rehash` 压缩墓碑与孤儿键字节。
2. `rehash(newcap)` 新建 1–2 个 `std.mem` arena 段（载荷按 `seg_payload(newcap)`，`newcap` 必须为 `[8, 1048576]` 的 2 的幂）与新的键缓冲（初始容量 `max(keylen, 16)`），遍历旧槽：跳过 `tag == 0/1`，校验旧键偏移/长度在旧 `keylen` 内，用 `find_empty_slot` 放置到新槽，复制键字节并暂存值字段的 8 字节原值。任一步失败释放本次新建的段与键缓冲并返回 `false`，旧头部、旧槽段与旧键缓冲保持不变。成功后一次性写回新头部各字段（保留 `magic` 与 `stride`，`tombs` 置 0、`keylen` 置新键缓冲长度、`seg1`/`seg2`/`keys` 更新），再释放旧段与旧键缓冲。槽内 `tag` 最后写入，确保半成品槽不呈现为存活项。
3. `find_insert_slot` 在探测到空槽或走完一圈时优先返回首个墓碑槽；新键落入墓碑槽且 `tombs > 0` 时 `tombs` 减 1、`len` 加 1。`remove` 命中时把 `tag` 置 `1`、`len` 饱和减 1、`tombs` 加 1。
4. `clear(h)` 在 `valid_header(h)` 成功后清零 1–2 个槽段的载荷（保留 arena 自身的 32 字节头）、把 `keys` 截断到 0，写回 `len = 0`、`tombs = 0`、`keylen = 0`；`cap` 与 `stride` 保持不变。
5. `free(h)` 在 `valid_header(h)` 成功后依次释放 `seg2`（若非 0）、`seg1`、`keys` 与头部 `h`；无效句柄为安全无操作。

各 API 的精确失败返回：

| 函数 | 无效/伪造/损坏头部 | 其他失败条件 | 返回值 |
|---|---|---|---|
| `new` | 不适用（创建句柄） | `cap > 1048576`、分配/初始化失败 | `0`，不留半成品句柄 |
| `len` | 返回 `0` | — | `0` 或头部 `len` |
| `capacity` | 返回 `0` | — | `0` 或头部 `cap` |
| `contains` | 返回 `false` | 键不存在 | `false`；命中返回 `true` |
| `get_or<T>` | 返回 `fallback` | 步长未绑定（空映射）/不匹配、`supported<T>` 为假、键不存在 | `fallback`；命中返回槽值 |
| `put<T>` | 返回 `false` | `supported<T>` 为假、步长不匹配、`cap == max_cap` 且需扩容、重排或键追加失败 | `false`，值按 Copy 规则消费一次 |
| `remove` | 返回 `false` | 键不存在 | `false`；命中置墓碑返回 `true` |
| `clear` | 返回 `false` | 底层清零/截断失败 | `false`；成功返回 `true` |
| `free` | 无操作 | — | `unit` |

### 4.5 核心操作精确步骤（实现参照）

以下步骤冻结各 API 的算法顺序与写回时机，作为实现 A/B 与测试断言的共同依据；所有 `bytes.*` 调用在 `valid_header`/`valid<T>` 校验之后才发生。

1. **`get_or<T>(h, key, fallback)`**：
   - 若 `supported<T>` 为假或 `valid_header(h)` 为假，直接返回 `fallback`。
   - 读取头部 `cap`、`stride`、`seg1`、`seg2`、`keys`、`keylen`；若 `stride == 0`（未绑定空映射）或 `stride != (sizeof T)`，返回 `fallback`。
   - 计算 `hv = hash_of(key)` 与 `tag = tag_of(hv)`，以 `slot = hv & (cap - 1)` 开始线性探测：读取槽 `tag`；为 0 则未命中返回 `fallback`；等于 `tag` 时读取 `key_off`/`key_len`，若 `key_equals(keys, key_off, key_len, key, str.len key)` 命中，则用 `seg_for`/`slot_off` 计算槽段句柄与 `off = slot_off + 24`，调用 `load_elem<T>(sh, off, fallback)` 返回；否则 `slot = (slot + 1) & (cap - 1)` 继续，最多探测 `cap` 步。
   - 探测过程只读 `bytes.load_u64_le`/`bytes.get_u8`/`str.byte_at`，不修改头部、槽段或键缓冲。

2. **`put<T>(h, key, value)`**：
   - 若 `supported<T>` 为假、`valid_header(h)` 为假，或 `stride != 0 && stride != (sizeof T)`，返回 `false`（值按 Copy 规则处理）。
   - 读取 `cap`、`len`、`tombs`；若 `(len + tombs) * 10 >= cap * 7`：当 `len * 10 >= cap * 7` 时要求 `cap < max_cap` 并以 `cap * 2` 调用 `rehash`，否则以 `cap` 调用 `rehash`；`rehash` 返回 `false` 时直接返回 `false`，不修改原状态。重排后重新读取 `cap`/`len`/`tombs`/`seg1`/`seg2`/`keys`/`keylen`/`stride`。
   - 以 `hash_of`/`tag_of` 调用 `find_insert_slot` 得到槽位；返回 `cap`（表满且无墓碑）时返回 `false`。
   - 读取槽 `tag`：若已存在且非 0/1，用 `seg_for`/`slot_off` 定位 `off = slot_off + 24`，调用 `store_elem<T>(sh, off, value)` 覆盖值字段；成功返回 `true`，失败返回 `false`（不修改头部计数与键缓冲）。更新已有键时不追加键字节。
   - 若为新键：调用 `bytes.append_range(keys, key, 0, str.len key)`（失败返回 `false`）；以 `koff = keylen` 写入槽字段 `key_off`/`key_len`/`value`，最后写入槽 `tag`（`store_entry` 风格，`tag` 最后写）；若槽字段/值写入失败，调用 `bytes.truncate(keys, koff)` 回滚并返回 `false`。
   - 头部写回：`len` 加 1；若插入覆盖的是墓碑槽且 `tombs > 0` 则 `tombs` 减 1；`keylen` 更新为 `koff + str.len key`；若原 `stride == 0` 则同时绑定 `stride = (sizeof T)`。所有头部字段均写成功返回 `true`；否则返回 `false`（合法头部上偏移固定且在范围内，属于防御性分支）。

3. **`remove(h, key)`**：`valid_header(h)` 失败返回 `false`；哈希探测到命中槽（`tag == tag_of` 且 `key_equals`）后写槽 `tag = 1`，`len = (len > 0 ? len - 1 : 0)`，`tombs = tombs + 1`，三项写成功返回 `true`；未命中返回 `false`，不改写头部或槽位。

4. **`clear(h)`**：`valid_header(h)` 失败返回 `false`；对 `seg1`（及 `cap == max_cap` 时的 `seg2`）执行 `zero_arena`（保存并恢复 arena 32 字节头，载荷清零），对 `keys` 执行 `bytes.truncate(keys, 0)`，写回 `len = 0`、`tombs = 0`、`keylen = 0`；保留 `cap`、`stride`、槽段句柄与键缓冲句柄不变；任一步失败返回 `false`。

5. **`free(h)`**：`valid_header(h)` 失败时直接返回 `unit`（不触碰任何句柄）；否则按 `seg2`（非 0 时）、`seg1`、`keys`、`h` 的顺序各释放一次，返回 `unit`。

补充：`find_slot` 与 `find_insert_slot` 均最多探测 `cap` 步并在 `slot` 回到起点时终止，避免伪造头部下的无限循环；`find_insert_slot` 记录首个墓碑槽并在遇到空槽时优先返回该墓碑（若从未遇到墓碑则返回空槽），与 `anlang/lib/std/strmap.anl:180-257` 的探测规则一致。键长度 `str.len key` 使用 `string` Copy 值传入，模块不修改调用者字符串。

### 4.6 使用示例（计划写法，当前不可编译）

```lisp
(import "anlang/lib/std/gstrmap.anl"
  (only new len capacity contains get_or put remove clear free))

(let m (call new (const u64 16)))
(call (inst put u32) m "alpha" (const u32 7))
(call (inst put u32) m "beta" (const u32 9))
(let n (call len m))                              ; 2
(let v (call (inst get_or u32) m "alpha" (const u32 0))) ; 7
(call remove m "beta")
(call clear m)
(call free m)
```

以上示例中的 `(inst put u32)`/`(inst get_or u32)` 必须显式书写类型实参，省略会按 §7 报 `E_TYPE_INVALID`；通过 `.anh` 跨模块导入时形态不变。

## 5. API 表（冻结 `.anl` 签名与效果）

所有函数均为纯 AnLang 模板/普通函数，零 C 改动、无 `unsafe`/`ptr.*`。接收 `h i64` 的函数只读写该字节头与缓冲，不消费结构体值；除常量/布局辅助外全部声明 `(effects alloc)`。

### 5.1 公开 API

| 函数 | 精确 `.anl` 签名（含效果） | 语义与失败语义 |
|---|---|---|
| `new` | `(fn new (params (cap u64)) (ret i64) (effects alloc))` | 容量取不小于 `max(cap, 8)` 的最小 2 的幂，最大 1048576；`cap > 1048576` 或分配失败返回 0；头部 `stride = 0`、`len = tombs = keylen = 0` |
| `len` | `(fn len (params (h i64)) (ret u64) (effects alloc))` | 校验 `valid_header` 后返回存活条目数；无效/损坏头部返回 0 |
| `capacity` | `(fn capacity (params (h i64)) (ret u64) (effects alloc))` | 校验后返回槽位容量；无效返回 0 |
| `contains` | `(fn contains (params (h i64) (key string)) (ret bool) (effects alloc))` | 校验后本地哈希并探测；无效或不存在返回 false |
| `get_or` | `(fn get_or (type-params (T)) (params (h i64) (key string) (fallback T)) (ret T) (effects alloc))` | 校验 `supported<T>`、`valid_header` 与步长；未绑定空映射、步长不匹配、键不存在或无效返回 `fallback`（恰好消费一次）；命中时经 `load_elem<T>` 从槽偏移 `slot_off + 24` 读取并返回 |
| `put` | `(fn put (type-params (T)) (params (h i64) (key string) (value T)) (ret bool) (effects alloc))` | 校验 `supported<T>`、`valid_header`；`stride == 0` 时要求 `len == tombs == 0` 并绑定为 `sizeof T`；不匹配返回 false；按 §4.4 增长/压缩后插入或更新；成功返回 true，失败返回 false 且不修改无效头部/缓冲（合法头部路径的键追加失败按 §4.3 回滚） |
| `remove` | `(fn remove (params (h i64) (key string)) (ret bool) (effects alloc))` | 校验后定位键；命中置墓碑、`len` 饱和减 1、`tombs` 加 1 并返回 true；缺失或无效返回 false |
| `clear` | `(fn clear (params (h i64)) (ret bool) (effects alloc))` | 校验后清零槽段、截断键缓冲、重置 `len`/`tombs`/`keylen`，保留 `cap` 与 `stride`；无效或失败返回 false |
| `free` | `(fn free (params (h i64)) (ret unit) (effects alloc))` | 校验后释放 `seg2`/`seg1`/`keys`/头部各一次；无效句柄安全无操作 |

### 5.2 辅助与内部模板函数（同样冻结签名）

| 函数 | 精确 `.anl` 签名（含效果） | 语义 |
|---|---|---|
| `max_cap` | `(fn max_cap (params) (ret u64) (effects))` | 返回 `1048576` |
| `initial_cap` | `(fn initial_cap (params) (ret u64) (effects))` | 返回 `8` |
| `header_len` | `(fn header_len (params) (ret u64) (effects))` | 返回 `72` |
| `slot_size` | `(fn slot_size (params) (ret u64) (effects))` | 返回 `32` |
| `seg_slots` | `(fn seg_slots (params) (ret u64) (effects))` | 返回 `524288` |
| `magic` | `(fn magic (params) (ret u64) (effects))` | 返回 `7454429843038498817` |
| `seg_payload` | `(fn seg_payload (params (cap u64)) (ret u64) (effects))` | `cap == max_cap ? seg_slots * 32 : cap * 32` |
| `supported` | `(fn supported (type-params (T)) (params) (ret bool) (effects))` | `(sizeof T)` 为 1/4/8 时返回 true |
| `valid_header` | `(fn valid_header (params (h i64)) (ret bool) (effects alloc))` | 按 §4.4 只读校验 72 字节头部与槽段/键句柄；无效返回 false 且不修改 |
| `valid` | `(fn valid (type-params (T)) (params (h i64)) (ret bool) (effects alloc))` | `supported<T>` 且 `valid_header` 且步长匹配（或未绑定空映射） |
| `load_elem` | `(fn load_elem (type-params (T)) (params (h i64) (off u64) (fallback T)) (ret T) (effects alloc))` | 对槽段句柄 `h` 在偏移 `off` 按步长 1/4/8 读取，越界/无效返回 `fallback` |
| `store_elem` | `(fn store_elem (type-params (T)) (params (h i64) (off u64) (value T)) (ret bool) (effects alloc))` | 对槽段句柄 `h` 在偏移 `off` 按步长 1/4/8 写入，越界/无效返回 false 且不写入 |
| `seg_for` | `(fn seg_for (params (seg1 i64) (seg2 i64) (slot u64)) (ret i64) (effects))` | `slot < 524288` 返回 `seg1`，否则返回 `seg2` |
| `slot_off` | `(fn slot_off (params (slot u64)) (ret u64) (effects))` | `32 + local * 32`，`local = slot < 524288 ? slot : slot - 524288` |
| `hash_of` | `(fn hash_of (params (s string)) (ret u64) (effects alloc))` | 本地 FNV-1a 64 位 + 位混合，与 `std.strmap` 相同算法 |
| `tag_of` | `(fn tag_of (params (hv u64)) (ret u64) (effects alloc))` | 把 0/1 映射到 2/3，其余返回 `hv` |
| `key_equals` | `(fn key_equals (params (keys i64) (off u64) (klen u64) (key string) (keylen u64)) (ret bool) (effects alloc))` | 长度 + 逐字节比较键缓冲与查询键 |
| `find_slot` / `find_insert_slot` / `find_empty_slot` / `store_entry` | 内部签名同 `anlang/lib/std/strmap.anl:180-269` 风格，槽字段偏移升级为 `slot_off` 与 8 字节值字段 | 探测、墓碑复用与槽字段写入；不导出为公开 API |
| `rehash` | `(fn rehash (params (h i64) (newcap u64)) (ret bool) (effects alloc))` | 按 §4.4 新建并交换槽段/键缓冲；失败回滚不留半成品 |
| `zero_arena` / `zero_segments` / `seg_free` | `(params ...) (ret bool/unit) (effects alloc)` | 保留 arena 32 字节头并清零载荷；释放段句柄（镜像 `anlang/lib/std/strmap.anl:126-161`） |

不提供 `get_or_copy`、`get_or_h`、`len_h`、`capacity_h`：本模块全部公开函数直接接收裸 `i64` 句柄，无线性结构体需要绕开；所有值读写都经 `load_elem`/`store_elem` 的步长分支。

## 6. 所有权、效果与借用规则

- **键借用与复制**：`key string` 在执行调用期间被借用读取，映射内部通过 `bytes.append_range` 复制字节到自有键缓冲；调用返回后不再引用调用者的 `string` 或任何 `bytes.as_string`/`bytes.slice_to_string` 零拷贝视图，调用者可立即修改或释放源缓冲。`string` 是 Copy 内置类型（`docs/ANL_FORMAT.md:55`），调用者无需转移所有权。
- **值所有权**：仅支持 Copy 标量值；`put<T>` 的成功路径经 `store_elem<T>` 消费 `value` 一次，失败路径显式 `drop value`（模板体按线性所有权规则写全，镜像 `std.gdeque`/`std.gvec`）；`get_or<T>` 的 `fallback` 在缺失/无效路径作为返回值消费一次，在命中路径作为 `load_elem` 的默认值消费一次，不得重复使用。线性值载荷不支持（§11）。
- **句柄生命周期**：句柄是 Copy `i64` 的 `bytes` 句柄，调用者单所有者约定并负责调用一次 `free`；`free` 后继续使用旧句柄时，`valid_header` 因 `bytes.len(h)`/`magic` 不匹配返回失败哨兵（无效/已释放句柄不被重复释放）。本设计不引入世代号；若底层 `bytes` 句柄被回收复用且恰好形成合法头部，存在 ABA 风险（与 `std.strmap` 现状相同，见 `docs/STDLIB_MEM.md:62-65`、`:419-459`）。
- **效果**：所有触碰 `bytes.*`、`str.*` 或 `std.mem` 的函数（`new`、`len`、`capacity`、`contains`、`get_or`、`put`、`remove`、`clear`、`free`、`valid_header`、`valid`、`load_elem`、`store_elem`、`hash_of`、`tag_of`、`key_equals`、`rehash`、段/清零/释放辅助）声明 `(effects alloc)`；纯常量/布局辅助（`max_cap`、`initial_cap`、`header_len`、`slot_size`、`seg_slots`、`magic`、`seg_payload`、`supported`、`seg_for`、`slot_off`）声明 `(effects)`。在仅声明 `(effects)` 的函数中调用本模块任何操作都按 V11 规则报 `E_EFFECT_MISMATCH`。
- **与借用/贷款规则的交互**：本模块不返回元素引用，不提供 `get_ref`/`get_mut`/`with-*` 形式，也不注册缓冲贷款。验证器 4e-2 仍跟踪 `i64` 句柄来源 `FRESH`/`ALIAS(key)`/`UNKNOWN`（`docs/VALIDATOR.md:140`、`docs/GENERIC_CALLBACKS.md` §4.5.3）：若调用者在活跃的 `std.gvec` 元素借用贷款期间把别名或未知来源的 `i64` 句柄传给本模块的写入函数（`put`/`remove`/`clear`/`free`），验证器按函数级写入摘要拒绝并报 `E_LOAN_CONFLICT [V5]`；只读函数（`len`/`capacity`/`contains`/`get_or`/`valid_header`/`valid`）摘要为只读，共享贷款下对别名允许、独占贷款下对别名读取拒绝。正常用法中 `std.gstrmap` 句柄由 `new` 新建，与 `Vec` 缓冲无关；不宣称对结构体整体传参或伪造句柄别名提供额外保护，也不得把 `std.gstrmap` 建在借用中的 `Vec` 缓冲上。

## 7. 错误与诊断

不新增诊断枚举；全部错误复用现有代码（现有诊断表见 `docs/GENERICS.md:625-639`、`docs/GENERIC_CONTAINERS.md:189-200`）：

| 错误情形 | 现有代码 | 期望消息形态 |
|---|---|---|
| 调用 `put`/`get_or` 省略 `(inst NAME TYPE...)` | `E_TYPE_INVALID` | `function put has type parameters; use (call (inst put T...) ...)`（同类消息见 `docs/GENERIC_CONTAINERS.md:191`） |
| `(inst ...)` 用于非法位置，或把泛型函数当函数值引用 | `E_TYPE_INVALID` | `(inst ...) is only allowed as a call target`；`generic function ... cannot be used as a function value`（`docs/GENERIC_CONTAINERS.md:192`） |
| `(inst put)` / `(inst get_or u32 u64)` 类型实参个数错误 | `E_TYPE_MISMATCH` | `function put expects 1 type argument, got 2`（`docs/GENERIC_CONTAINERS.md:193`、`docs/GENERICS.md:351`） |
| 类型位置未知类型/未绑定类型参数，或键/值实参类型与实例化不符 | `E_UNKNOWN_NAME` / `E_TYPE_INVALID` | `unknown type Nope`；`call argument type mismatch`（`docs/GENERIC_CONTAINERS.md:194-195`） |
| 在仅声明 `(effects)` 的调用者中调用本模块 `(effects alloc)` 函数 | `E_EFFECT_MISMATCH` | `operation effect is not allowed by function declaration`（V11；`docs/VALIDATOR.md:164` 同类说明） |
| 读取已移动/已消费的局部线性值（例如测试中把句柄放入线性结构体后消费该结构体再读取；句柄本身是 Copy `i64`，不产生句柄移动错误） | `E_INIT_READ` | `use of moved local` / `read of uninitialized local`（与 `docs/GENERIC_CONTAINERS.md:197` 一致） |
| 活跃 `with-vec-ref`/`get_ref`/`get_mut` 贷款期间经别名或未知来源 `i64` 句柄调用写入/释放函数 | `E_LOAN_CONFLICT`（`[V5]`） | `cannot mutate alias handle while a borrowed element reference is live`；`cannot mutate buffer while a borrowed element reference is live`；独占贷款下 `cannot read alias handle while an exclusive element reference is live`（`docs/VALIDATOR.md:140`） |
| 运行时无效/伪造/损坏头部、步长不匹配、`supported<T>` 为假、键缺失、容量上限 | 无诊断码（正常返回值语义） | `new` 返回 `0`；`len`/`capacity` 返回 `0`；`contains`/`put`/`remove`/`clear` 返回 `false`；`get_or` 返回 `fallback`；`free` 无操作；无效/损坏头部不读写槽载荷、不修改缓冲 |

诊断要求：模板错误同时保留模板声明位置与实例化链（`docs/GENERICS.md` §7）；运行时异常输入不使用诊断或陷阱，仅通过上表确定返回值表达，保证解释器与原生后端逐行一致。

## 8. 测试与验收计划

所有测试脚本按既有 `tests/gdeque_smoke.py`/`tests/strmap_smoke.py` 模式：在临时目录生成 `.anl` 源文件，导入计划路径 `anlang/lib/std/gstrmap.anl`，解释器（`build/anlangc run`）与原生（`build/anlangc build` + 执行，ASan/LSan 预加载）消费同一单态化具体 Core 并断言输出逐行一致；不得删除或放宽任何既有测试断言。

| 测试类别 | 覆盖内容 | 期望 |
|---|---|---|
| 基本 API（A） | `new` 容量 0/8/非 2 的幂/`1048577`/`u64::MAX` 失败；`u8`/`u32`/`u64` 的 `put`/`get_or`/`contains`/`len`/`capacity`/`free`；空串、含 NUL 二进制键、UTF-8；更新已有键不重复追加键字节；步长绑定与不匹配（先 `put u32`，再 `put u64` 返回 false，`get_or u64` 返回 fallback；`put u16` 返回 false 且头部不变）；键复制语义（从 `bytes` 切片生成的字符串在 `put` 后修改/释放源缓冲仍可查询） | 逐行输出与模型一致，`gstrmap smoke ok` |
| 无效/伪造/损坏头部（A/B） | `h <= 0`、零句柄、错误 `magic`、错误 `header_len`、非法 `cap`/`len`/`tombs`/`stride`、伪造/重复段句柄、段长度不符、`keylen != bytes.len(keys)`、越界键偏移；全部 API 返回哨兵且对头部/槽段/键缓冲逐字节不变；`free` 不释放无效句柄 | 无崩溃、无 sanitizer 报告、缓冲逐字节相等 |
| 删除/清空/重排（B） | 负载因子 70% 触发扩容与同容量墓碑压缩；`remove` 后 `contains`/`get_or` 语义、墓碑复用、`clear` 保留 `cap` 与 `stride` 并清空 `len`/`tombs`/`keys`；`cap == 1048576` 且存活比例达到 70% 时 `put` 返回 false；最大容量两段布局验证（仅当测试资源允许时构造，或通过低层辅助/伪造合法头部验证段选择分支） | 逐行一致，缓冲/计数断言通过 |
| 双后端 parity（A/B/C） | 同一 `.anl` 程序分别在解释器与 ASan/LSan 下的原生可执行文件运行；比较 stdout 逐行相等，stderr 无 `LeakSanitizer`/`AddressSanitizer`/`runtime error:` | 行级一致、sanitizer 清洁 |
| `.anh` 模板与跨模块（A/B/C） | `anlangc anh` 生成含 `(templates ...)` 的接口；另一模块 `import` 后通过 `(inst put u32)`/`(inst get_or u32)` 消费；模板体变化使 `.anh --check` 报告差异；缺失模板被拒绝 | `.anh` 确定且跨模块调用通过 |
| `emit-llvm` 确定性（A/B/C） | 同一程序两次 `anlangc emit-llvm` 输出的 SHA-256 一致；输出包含 `anl_mono_` 实例符号（如 `gstrmap` 的 `put`/`get_or` 实例）且不泄漏模板形式；解释器与原生输出一致 | 两次 sha256 相同，符号存在 |
| 负例探针（A/B） | 缺失 `(inst ...)` → `E_TYPE_INVALID`；类型实参个数错误 → `E_TYPE_MISMATCH`；键/值/fallback 实参类型不符 → `E_TYPE_INVALID`；`(effects)` 调用者调用 → `E_EFFECT_MISMATCH`；消费线性局部后读取 → `E_INIT_READ`；活跃 `Vec` 借用贷款下把别名/未知句柄传给 `put`/`free` → `E_LOAN_CONFLICT` | `anlangc check` 退出码 1 且包含对应错误码与消息子串 |
| 固定种子 fuzz 模型（B/C） | 固定种子（如 `0x67737472`）的确定性伪随机操作序列：`put`/`get_or`/`contains`/`remove`/`clear`/重新插入，对 `u8`/`u32`/`u64` 与 Python/AnLang 参考字典逐键比对；重点覆盖墓碑累积、同容量重排、键缓冲压缩与重复键更新；固定种子使输出与重跑完全确定 | 模型与双后端输出逐行一致，无泄漏 |

阶段验收命令与精确成功行：

- 设计阶段（本文件）：`wc -l docs/GENERIC_STRMAP.md`；`grep -c '^## ' docs/GENERIC_STRMAP.md`（≥8）；相对链接检查全部通过；`make -j4`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行 `consistency ok: ...`）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`；`make mcp-test` → `mcp smoke ok`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`git status --short` 与 `git -C anlang status --short`。
- 实现 A/B/C：`make gstrmap-test` → `gstrmap smoke ok`（每次实现阶段运行）；并同时通过 `make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）、`make consistency-test`、`make sync-test`（A 之后为 `sync check ok: 18 MCP tools, 7 resources, 53 stdlib modules`）、`make mcp-test`、`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）与 `make sanitize`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）。

## 9. 阶段拆分

设计阶段（本文档）**已完成**，不产生代码/测试/构建改动，模块计数保持 52。实现阶段沿用 `std.gdeque` 的交付模式：每阶段只交付一个可验证增量，额外门禁在 §10 同步清单中逐项核对。

| 阶段 | 交付物 | 约束与模块计数 | 单一验收命令与期望成功行 |
|---|---|---|---|
| 设计（已完成） | `docs/GENERIC_STRMAP.md`；在 `docs/COMPILER.md` 与 `docs/GENERICS.md` §8 添加链接；在 `docs/GENERIC_CONTAINERS.md` §2 添加设计状态行指向本文 | 纯文档；不新增/修改 `.anl`、C、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 52；`anlang` 子模块无改动 | `make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules` |
| 实现 A：模块骨架与核心值 API | 新增 `anlang/lib/std/gstrmap.anl`：72 字节头部、1–2 个 `std.mem` arena 槽段、键缓冲、本地 FNV-1a/byte compare、`supported`/`valid_header`/`valid`/`load_elem`/`store_elem`/`seg_for`/`slot_off`/`hash_of`/`tag_of`/`key_equals`/探测辅助、`new`/`len`/`capacity`/`contains`/`get_or`/`put`/`free`；新增 `tests/gstrmap_smoke.py`（基本 API、步长绑定、无效/伪造/损坏头部字节不变、双后端 parity、`.anh`/跨模块、`emit-llvm` 确定性、负例） | **仅本阶段显式把模块计数从 52 变为 53**，并一次性完成 §10 全部同步项；不实现 `remove`/`clear`/`rehash` 完整墓碑压缩或迭代器/回调；零 C 改动、无 `unsafe`/`ptr.*`；不修改既有模块与测试断言 | `make gstrmap-test` → `gstrmap smoke ok` |
| 实现 B：删除、清空与重排/墓碑边界 | 在 `anlang/lib/std/gstrmap.anl` 追加/完善 `remove`/`clear`/`rehash`/墓碑复用与增长边界（70% 负载、同容量重排、键缓冲压缩、失败回滚）；扩展 `tests/gstrmap_smoke.py`（`u8`/`u32`/`u64` 删除/清空/容量增长/最大容量/键缓冲回收/固定种子 fuzz 模型/缓冲逐字节不变） | 不新增模块、不改变模块计数（保持 53）；不新增 C 原语、不修改既有导出语义或既有测试断言 | `make gstrmap-test` → `gstrmap smoke ok` |
| 实现 C（可选，仅在后续明确批准时）：文档与加固 | 补齐 `.anh` 模板往返与 `anh --check` 变更检测断言、跨模块接口消费示例、`emit-llvm` 两次 SHA-256 确定性、固定种子墓碑/伪造头部 fuzz 与文档收尾（§6.2/§8、`docs/AI_TOOLING.md`、`docs/STDLIB.md` 同步说明） | 不新增模块、不改变模块计数（保持 53）；不实现回调、借用引用访问器或其他容器，不新增 C 原语或放宽检查 | `make gstrmap-test` → `gstrmap smoke ok` |

## 10. 同步清单（实现阶段）

设计阶段不执行以下实现项；实现 A 必须一次性完成并在同一变更中提交：

- `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`：新增 `## \`std.gstrmap\`` 章节并保持**逐字节一致**（`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` rc=0）；设计阶段两文件均未修改。
- 模块计数 52→53（仅实现 A）：`mcp/anlang_mcp.py` 的描述与模块列表（当前描述见 `mcp/anlang_mcp.py:122`）；`.claude/skills/anlang/SKILL.md` 的标准库模块列表（当前列表见该文件第 21 行）；`README.md`/`README.zh-CN.md` 的 `make sync-test` 示例输出（52→53）；`scripts/check_sync.py` 从 `lib/std/*.anl` 动态派生模块列表，需确认预期计数门禁同步，并在必需 Makefile 目标列表（当前见 `scripts/check_sync.py:39`）加入 `gstrmap-test`。
- 构建与 CI：`Makefile` 新增 `gstrmap-test: all` 目标（`python3 tests/gstrmap_smoke.py`，与 `gdeque-test` 风格一致）；`.github/workflows/ci.yml` 在 `gdeque-test` 步骤后新增 `make gstrmap-test` 步骤；`docs/AI_TOOLING.md` 测试列表新增 `make gstrmap-test` 条目（当前同类条目见 `docs/AI_TOOLING.md:69` 附近）。
- 文档记录：`docs/GENERICS.md` §6.2 追加实现 A/B/C 记录、§8 状态表更新对应行；`docs/GENERIC_CONTAINERS.md` §2 的 `std.gstrmap` 设计状态行在实现后改为已完成并保留指向 [GENERIC_STRMAP.md](GENERIC_STRMAP.md) 的链接；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*` 与模块计数变化说明同步写入这些记录。
- 回归与门禁：不得修改 `std.strmap`/`std.mem`/`std.gvec`/`std.gdeque`/既有容器与测试断言；运行 `make gstrmap-test`、`make test`、`make consistency-test`、`make sync-test`、`make mcp-test`、`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`、`make sanitize`；`anlang` 子模块除同步 `anlang/docs/STDLIB.md` 外无其他改动。

## 11. 非目标与风险

**非目标**：

- 不引入 trait/impl/bounds、trait 对象、动态分派或约束求解；不实现 `std.gmap<K,V>`/`std.gset<K>`/`std.gpq<T>` 或 `gstack`/`gqueue` 别名；键类型不泛化。
- 不支持和线性/非 Copy 值、结构体逐字段序列化、值析构或引用计数；值仅限步长 1/4/8 的 Copy 标量；`u16` 等非支持步长由 `supported<T>` 拒绝。
- 不提供闭包、`each`/`fold` 回调迭代、`get_ref`/`get_mut`/`with-gstrmap-ref` 借用访问器、元素引用返回或迭代器 API；不引入函数类型区域参数。
- 不修改 `std.strmap`、`std.mem` 或任何既有容器，不改变 `bytes.borrow_elem.*` 与 4e-2 验证器规则；不新增 C 原语、编译器/运行时/LLVM 后端代码、诊断枚举或隐式类型推断。
- 不提供世代号句柄或并发/线程安全保证；单线程串行使用，句柄生命周期由调用者维护。
- 设计阶段不改变模块计数（保持 52）；实现 A 的 52→53 是随模块、测试、文档、MCP、技能、README、Makefile、CI 与同步门禁一起进行的**显式独立步骤**。

**风险与缓解**：

1. **重排（rehash）正确性**：键偏移重写、槽段切换、值字段 8 字节原样搬运与失败回滚容易在 `cap == 1048576` 两段布局、墓碑压缩和重复键更新时出错。缓解：冻结槽/段偏移公式与 `stride` 不变量；`rehash` 只在新段/新键缓冲完全构建并校验成功后交换头部，失败释放新建资源且不修改旧头部；测试覆盖 `u8`/`u32`/`u64`、跨 70% 阈值与两段边界、固定种子 fuzz 模型和解释器/原生逐行对照。
2. **墓碑风暴与孤儿键字节**：大量 `remove` 后同插入会让 `tombs` 累积或键缓冲保留已删键字节。缓解：沿用 `std.strmap` 的 `(len + tombs) * 10 >= cap * 7` 检查，存活比例低于 70% 时同容量 `rehash` 压缩墓碑并重建紧凑键缓冲；`max_cap` 且存活比例达到 70% 时 `put` 返回 `false`；文档明确孤儿字节直到重排/清空才回收，固定种子测试覆盖长序列删除与压缩计数。
3. **键缓冲复制与泄漏**：每次新键复制字节，失败路径或重排/释放路径若漏释放会造成泄漏；`bytes.as_string` 零拷贝视图若被误保留会悬空。缓解：键在调用内同步复制、不保存调用者视图；`put` 追加失败 `truncate` 回滚；`rehash`/`new`/`free` 的每个失败分支显式释放本次新建的段、键缓冲与头部；ASan/LSan 双后端测试覆盖插入/失败/重排/释放。
4. **实例缓存与 `.anh` 失效**：新增公开泛型模板会改变 `std.gstrmap` 的 `.anh` 模板段与实例缓存键；若文档/同步遗漏或缓存判定错误，可能复用错误实例。缓解：按既有 `.anh` 模板与 `.anlinstcache` 机制测试模板往返、跨模块 `(inst ...)`、模板体修改检测与 `emit-llvm` 两次输出 SHA-256 一致；不改变缓存格式，仅新增模块模板；实现 A 在同步清单中一次性更新预期计数与门禁。
5. **头部伪造/损坏与跨步长误读**：攻击性或误用输入可能构造错误魔数、非法容量/计数、伪造段句柄、重复句柄、越界键偏移或错误步长。缓解：`valid_header`/`valid<T>` 只读校验全部字段、段长度（`mem_valid` 与 `bytes.len == 32 + seg_payload`）、`keylen == bytes.len(keys)` 与 `stride ∈ {0,1,4,8}`；无效/伪造/损坏头部一律返回哨兵且不读写槽载荷、不修改缓冲/不释放句柄；首次 `put<T>` 绑定步长，后续不匹配返回 `false`/`fallback`；测试逐字节断言缓冲不变并覆盖负例。
6. **无世代号句柄的 ABA/误用**：`i64` 句柄被 `free` 后若底层缓冲被复用且恰好构成合法头部，旧句柄可能指向新映射。缓解：沿用 `std.strmap` 现状并在文档明确单所有者与不得复用已释放句柄；`valid_header` 魔数/长度/句柄互异检查降低误判概率；不声称提供世代保护，测试覆盖重复 `free` 安全无操作与失效句柄哨兵返回。
7. **模块计数与同步遗漏**：新增模块须同步 52→53 及全部文档/MCP/技能/README/CI/脚本门禁。缓解：实现 A 为单一完整变更执行 §10；以 `make gstrmap-test`、`make sync-test`、`make mcp-test`、`diff -q` 与既有测试为硬门禁；设计阶段不触碰任何计数与 STDLIB 模块清单。

## 12. 参考

- [GENERICS.md](GENERICS.md)：显式 `(inst ...)`、单态化、`.anh`/实例缓存、§6.2 泛型容器实现记录与 §8 状态表。
- [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md)：12(f2b2) 候选容器可行性表（§2）与 `std.gdeque<T>` 冻结规格；本设计沿用其纯 AnLang 泛型容器模式与验收风格。
- [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)：4e-2 缓冲贷款与 `i64` 句柄来源/别名规则。
- [STDLIB.md](STDLIB.md)：`std.strmap`、`std.mem` 与既有容器契约；`anlang/docs/STDLIB.md` 为需保持逐字节一致的同步副本。
- [STDLIB_MEM.md](STDLIB_MEM.md)：`std.mem` arena/句柄表布局与 §13 `std.strmap` 槽段迁移决策。
- [CORE_TEXT.md](CORE_TEXT.md)、[ANL_FORMAT.md](ANL_FORMAT.md)：`bytes.*` 原语与 `.anl` 语法/所有权/效果约束。
- [VALIDATOR.md](VALIDATOR.md)：线性/Copy 所有权、效果检查、`sizeof`/`alignof` 与 4e-2 贷款规则。
- [COMPILER.md](COMPILER.md)：流水线、`.anh` 模板与增量缓存；[AI_TOOLING.md](AI_TOOLING.md)：测试目标与同步说明位置。
- `anlang/lib/std/strmap.anl`、`anlang/lib/std/mem.anl`、`anlang/lib/std/gvec.anl`、`anlang/lib/std/gdeque.anl`：现状与实现参照；计划新增路径 `anlang/lib/std/gstrmap.anl` 与 `tests/gstrmap_smoke.py`（尚未存在）。
