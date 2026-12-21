# 泛型优先队列 `std.gpq<T>` 设计 v0.1

- 状态：设计草案 v0.1（gap plan 第 12 项 12(f2b2) 其余通用容器；**仅设计文档，尚未实现**）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项 12(f2b2) 其余部分
- 依赖：[编译器设计](COMPILER.md)、[泛型、单态化与最小 trait 设计](GENERICS.md)、[泛型回调迭代与借用元素访问设计](GENERIC_CALLBACKS.md)、[后续泛型容器设计与 `std.gdeque` 冻结规格](GENERIC_CONTAINERS.md)、[泛型字符串键映射 `std.gstrmap<V>` 设计](GENERIC_STRMAP.md)、[标准库文档](STDLIB.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[一等函数值设计](FUNCTION_VALUES.md)
- 实现入口（计划）：`anlang/lib/std/gpq.anl`、`tests/gpq_smoke.py`、`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`README.md`、`README.zh-CN.md`、`docs/GENERICS.md`、`docs/GENERIC_CONTAINERS.md`

本文是纯设计文档：不新增或修改任何 `.c`/`.h`、标准库 `.anl`、测试、`Makefile`、CI、MCP、技能、README、同步脚本或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；标准库模块计数保持 53，`anlang` 子模块保持干净。文中所有新模块、API、测试、阶段与同步变更均为**提案**或**计划**，现状以当前工作树为准。

本文使用以下术语：

- **泛型 Copy 标量元素 `T`**：仅支持可按字节整数往返的 Copy 标量（步长 `sizeof T ∈ {1,4,8}`，如 `u8`/`u32`/`u64`）；不含线性/非 Copy 载荷、结构体逐字段序列化或析构路径。
- **比较器（comparator）**：显式传入的纯静态函数值 `(fn (params T T) (ret bool) (effects))`，`(cmp a b)` 为真表示 `a` 应先于 `b` 被弹出。
- **记录（record）**：堆槽位中的一项，由元素值 `T` 与插入序号 `seq u64` 组成；`seq` 用于相等比较时的稳定 FIFO 次序。
- **哨兵 GPQ**：`buf = 0, len = 0, cap = 0, stride = 0, flags = 0` 的全零 `GPQ<T>`，表示创建失败或元素步长不受支持。
- **步长（stride）**：单态化后折叠的 `(sizeof T)`，取值 `1`/`4`/`8`；头部偏移 24 记录该值。

## 1. 状态、范围与术语

本设计对应 12(f2b2) 其余通用容器中的 `std.gpq<T>`：在现有专用 `std.pq`（固定 `(priority u64, value u64)` 最小堆）经验之上，提供“任意 Copy 标量元素 `T` + 显式纯比较器函数值”的泛型二叉堆优先队列。范围为**设计冻结**：定义模块名、结构体与字节头部/槽位布局、比较器契约、堆算法与稳定性、API 签名与效果、所有权规则、失败语义、诊断复用、测试验收、阶段拆分、同步清单与风险；不涉及任何代码落地。

明确约束：

- 不依赖 trait/bounds、类型推断、闭包、动态分派或函数类型区域参数；不使用 `unsafe`/`ptr.*`，不新增 C 原语，不修改编译器/运行时/LLVM 后端；不新增诊断枚举。
- 设计阶段不新增模块，标准库模块计数保持 53；实现阶段 A 引入 `std.gpq` 时作为单一显式步骤从 53 变为 54（见 §9、§10）。本文不宣称 `std.gpq` 已存在。
- 不改动 `std.pq`、`std.gvec`、`std.gdeque`、`std.gstrmap` 等既有模块及其测试；不修改 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（两者当前逐字节一致，设计阶段保持未触碰）。
- 已落地依赖：函数类型可引用外层 `(type-params ...)`、`(fnref (inst NAME TYPE...))` 单态化、`std.gvec`/`std.gdeque` 的纯回调 `each`/`fold` 与效果精确匹配均已实现；`std.gpq<T>` 复用同一纯 AnLang 模板、`bytes.*` 与 `(inst NAME TYPE...)` 路径，零 C 改动。

## 2. 现状与动机

### 2.1 现有 `std.pq`（已实现，固定 `u64` 优先级与值）

`docs/STDLIB.md` 的 `std.pq` 章节与 `anlang/lib/std/pq.anl`（219 行）约定：

- **头部与记录**：32 字节头部依次为 `cap@0`、`len@8`、`seq@16`（下一个插入序号）与保留字段 `@24`（`anlang/lib/std/pq.anl:4-27`）；元素记录从偏移 32 开始每项固定 32 字节，存放 `priority@0`、`value@8`、`seq@16`、保留 `@24`（`:27-35`）。
- **排序与稳定性**：`less(pa, sa, pb, sb)` 为 `pa < pb || (pa == pb && sa < sb)`（`:23-25`），因此按 `(priority, seq)` 排序，相等优先级按插入序号 FIFO 出队；`push` 记录当前 `seq` 并把头部 `seq` 加 1（`:96-136`）。
- **增长与容量**：`new(cap)` 把容量夹取到 `[8, 1048576]`，失败返回 `0`（`:57-79`）；满时 `grow` 把 `cap` 翻倍并夹取到 1048576，通过追加零字节与写回头部实现（`:37-55`）。
- **操作语义**：`push` 用上滤空位法（`:109-136`）；`pop` 用末尾元素补根后下滤（`:155-212`）；`top_priority`/`top_value` 读取根记录，空或无效返回 `fallback`（`:138-153`）；`clear` 清零长度与插入序号（`:87-94`）；`free` 对无效句柄安全无操作（`:214-218`）。
- **限制**：元素固定为 `(u64, u64)`，优先级固定为 `u64` 最小堆；无法表达 `u8`/`u32`/`u64` 值或自定义序（如最大堆、按高位键/复合比较）。

### 2.2 为什么需要 `std.gpq<T>`

`std.gpq<T>` 把 `std.pq` 的二叉堆语义泛型化：元素 `T` 可任意选择步长 1/4/8 的 Copy 标量，排序由调用者显式传入的纯比较器函数值决定，从而支持最小堆/最大堆、按位宽/字段键排序等用途；相等比较按插入序号保持稳定 FIFO。它复用现有 `std.gvec`/`std.gdeque` 已验证的单态化、`.anh` 模板、实例缓存、效果/所有权检查与双后端管线，不新增 C 原语，也不改变既有 `std.pq`。`std.gdeque` 已先行验证线性容器结构体 + `*_h` 非消费辅助 + 纯回调函数值的组合，本设计沿用同一模式。

### 2.3 明确不支持的能力

- 不支持线性/非 Copy 载荷、结构体逐字段序列化、元素析构或引用计数；`T` 仅限步长 1/4/8 的 Copy 标量，`u16` 等步长由 `supported<T>` 拒绝并表现为哨兵/失败语义。
- 不支持 trait/bounds 约束（如 `T: Ord`）、`trait` 对象、动态分派或效果多态；不把比较器存入队列或字节头部。
- 不支持闭包/捕获环境、方法语法或部分应用；比较器只能是 `(fnref NAME)` 或 `(fnref (inst NAME T...))` 构造的静态函数引用。
- 不支持带效果（`io`/`alloc`/`abort`/`task`）或带 `(regions ...)`/`(safety unsafe)` 的比较器；函数类型自身不能携带区域参数。
- 不提供迭代器、`each`/`fold`、借用元素引用（`get_ref`/`get_mut`）或除 §6 所列函数外的 `*_h` 修改辅助。

## 3. 类型、头部布局与有效性

### 3.1 线性结构体

```text
(type struct GPQ
  (type-params (T))
  (field buf i64)
  (field len u64)
  (field cap u64)
  (field stride u32)
  (field flags u32))

(type struct GPQPop
  (type-params (T))
  (field queue (GPQ T))
  (field value T))

(type struct GPQPeek
  (type-params (T))
  (field queue (GPQ T))
  (field value T))
```

`GPQ<T>`、`GPQPop<T>`、`GPQPeek<T>` 均为非 Copy 线性结构体，字段均为 Copy 标量或嵌套线性结构体。`GPQ<T>` 中 `len`/`cap`/`stride`/`flags` 是字节头部对应字段的快照，值 API（`push`/`pop`/`peek_or`/`clear`）要求二者一致；`seq` 仅保存在字节头部，不在结构体中镜像。`GPQPop<T>` 与 `GPQPeek<T>` 分别返回“更新后的队列 + 弹出/查看值”，保持线性所有权不丢失缓冲句柄。

### 3.2 32 字节头部与 16 字节槽位（单个 `bytes` 缓冲）

| 字节偏移 | 内容 | 说明 |
|---|---|---|
| 0 | `cap u64`（小端） | 槽位总数；2 的幂，`1 <= cap <= 1048576`，初始为 8 |
| 8 | `len u64`（小端） | 当前元素数，`0 <= len <= cap` |
| 16 | `seq u64`（小端） | 下一个插入序号，初始 0；`push` 饱和递增，`clear` 重置为 0 |
| 24 | `stride u32`（小端） | 元素步长，必须等于 `(sizeof T)`（1/4/8） |
| 28 | `flags u32`（小端） | 保留字段，必须为 0；`valid<T>` 拒绝非 0 值 |
| 32 起 | `cap` 个 16 字节槽位 | 槽位 `i` 起始偏移 `32 + i * 16`；总字节长度恰为 `32 + cap * 16` |

每个槽位固定 16 字节（头部起点 32 与槽位起点均 8 字节对齐）：槽内偏移 0 存放元素值（按 `sizeof T` 仅写入/读取低 `stride` 字节，高字节由初始零填充保持 0，不参与解释）；槽内偏移 8 存放插入序号 `seq u64`（小端）。固定 16 字节槽位避免步长 1/4 的未对齐打包与跨槽越界，最大容量字节数为 `32 + 1048576 * 16 = 16777248`。

- **常量**：`header_len() = 32`、`slot_size() = 16`、`initial_cap() = 8`、`max_cap() = 1048576`；`slot_off(i) = 32 + i * 16`（纯算术，`0 <= i < cap`）。
- **有效性规则（`valid<T>(h)`）**：`supported<T>` 为真（`sizeof T ∈ {1,4,8}`）；`h > 0`；`blen = bytes.len(h)` 且 `blen >= 32`；`cap = load_u64_le(0)` 满足 `1 <= cap <= 1048576` 且 `(cap & (cap - 1)) == 0`；`len = load_u64_le(8)` 满足 `len <= cap`；`stride = load_u32_le(24)` 等于 `(sizeof T)`；`flags = load_u32_le(28)` 等于 0；`blen == 32 + cap * 16`。任一条件不满足即无效。
- **只读校验与失败行为**：`valid<T>` 在 `supported<T>` 为假或 `h <= 0` 时短路，不调用任何 `bytes.*`；对 `h > 0` 且 `blen >= 32` 只读取头部区域（偏移 0..31），不读写槽位、不修改头部或缓冲、不释放句柄。无效/伪造/损坏头部与不支持的 `u16` 步长使各操作按 §3.3 返回 `0`/`fallback`/原输入值/无操作，缓冲逐字节不变。
- **哨兵/零句柄**：`buf <= 0` 一律无效；`new<T>()` 在 `supported<T>` 为假或分配/初始化失败时返回全零哨兵 `GPQ<T>{buf=0,len=0,cap=0,stride=0,flags=0}`，哨兵不释放、不进入元素读写路径。
- **步长读写**：内部模板 `load_elem<T>(h, off) -> T` 按单态化折叠的 `(sizeof T)` 选择 `bytes.get_u8`（缺省 0）、`bytes.load_u32_le`（缺省 0）或 `bytes.load_u64_le`（缺省 0），再把结果 `cast wrap T`；`store_elem<T>(h, off, value) -> bool` 选择 `bytes.set_u8`、`bytes.store_u32_le` 或 `bytes.store_u64_le` 并 `cast wrap u32/u64 value`。读写仅在 `valid<T>` 与字段一致检查通过后、且偏移经 §5 公式证明位于 `[0, len)` 内时调用；不引入新原语。

### 3.3 失败返回约定

| 情形 | 返回值 |
|---|---|
| `new<T>()` 不支持步长或分配/初始化失败 | 全零 `GPQ<T>` 哨兵，已分配缓冲按需释放，不留半成品 |
| `len_h`/`capacity_h` 或值 API `len`/`capacity` 遇无效/损坏头部 | `0` |
| `push` 遇无效/损坏头部、字段不一致、满且 `cap == max_cap` 或扩容失败 | 原样返回输入 `GPQ<T>`（字段不变），丢弃 `x` 一次；扩容半途失败按 §5 回滚 |
| `pop` 遇无效/损坏头部、字段不一致或空队列 | `GPQPop<T>{queue = 输入 v 原样, value = fallback}`；不写头部/缓冲 |
| `peek_or` 遇无效/损坏头部、字段不一致或空队列 | `GPQPeek<T>{queue = 输入 v 原样, value = fallback}`；不写头部/缓冲 |
| `clear` 遇无效/损坏头部或字段不一致 | 原样返回输入 `v`，不写头部/缓冲 |
| `free` 遇无效句柄 | 不调用 `bytes.free`，安全无操作；成功时释放一次 |
| 不支持的 `u16` 等步长 | `new` 返回全零哨兵；其余操作经 `valid<T>` 返回上述 `0`/原值/`fallback` 语义，不触碰槽位 |

## 4. 比较器契约

### 4.1 冻结类型与方向

比较器参数类型冻结为：

```text
(fn (params T T) (ret bool) (effects))
```

方向冻结为：`(cmp a b)` 返回 `true` **当且仅当 `a` 应先于 `b` 被弹出**（即 `a` 在所用序下“更优先/更小”）。因此传入 `lt` 得最小堆，传入 `gt` 得最大堆。`cmp` 必须是严格弱序：`cmp(a,a) == false`、非对称、传递，且等价关系传递；若调用者传入不一致的比较器，实现仍保证内存安全与有限循环，但堆序与稳定性语义不再有保证。

比较器是 Copy 函数值、无释放义务、不写入头部也不跨调用保存；所有可能改变或依赖堆序的值操作（`push`/`pop`/`peek_or`）都显式接收 `cmp`，调用者必须对同一队列始终使用相容的比较器。`peek_or` 接受 `cmp` 以保持每个操作签名一致并在编译期校验回调类型（根节点已由此前 `push`/`pop` 维护为序首，`peek_or` 本身不调用 `cmp`）。队列为空或句柄无效/字段不一致时，不调用 `cmp`、不读取槽位、不写入缓冲。

### 4.2 相等与稳定 FIFO

两条记录 `x=(vx,sx)`、`y=(vy,sy)` 的先后由内部模板 `before` 决定：

```text
before(x, y) = cmp(vx, vy)
            || (not cmp(vy, vx) && sx < sy)
```

即先按比较器判序；若 `cmp(vx,vy)` 与 `cmp(vy,vx)` 均为假（两元素在比较器下相等），则插入序号较小者先弹出。因此相等比较的元素按插入顺序 FIFO 出队，且 `push`/`pop` 中每次比较最多调用两次纯比较器。`seq` 在 `push` 时取头部 `seq` 并写回饱和递增后的 `seq + 1`；`clear` 重置 `seq = 0`。当头部 `seq` 达到 `u64::MAX` 后继续 `push` 会饱和写入 `u64::MAX`（不再递增），此后多个相等比较且 `seq == u64::MAX` 的元素之间不再保证严格 FIFO，次序由堆槽位决定但保持确定性；`clear` 后序号空间恢复，文档明确记录该退化。

### 4.3 纯净性与为什么不用 trait

- **纯净性要求**：比较器必须精确匹配 `(effects)`；带 `io`/`alloc`/`abort`/`task` 等效果、参数个数/类型或返回类型不符的回调在调用点按既有函数值类型/效果检查拒绝（诊断见 §7）。因为比较器是纯函数，`push`/`pop` 可在任意中间比较失败或提前停止而不存在未清理副作用。
- **为什么不用 trait/bounds**：当前语言没有 trait/impl/bounds（保留语法仍以 `E_UNSUPPORTED` 拒绝，见 `docs/GENERICS.md` §3.4），也没有闭包或动态分派。函数类型引用外层类型参数、`(fnref (inst NAME T...))` 单态化与纯效果回调已由 12(f2b2)-4a～4d（`std.gvec`/`std.gdeque` 的 `each`/`fold`）落地并可验证；以显式纯函数值参数表达顺序契约无需新语言能力、无运行时分派、无效果多态，且比较器不进入动态容器（沿用 `docs/FUNCTION_VALUES.md` 的非目标边界）。因此冻结为当前语言的正式契约；若未来引入 trait/效果扩展，可在不破坏本 API 的前提下追加约束变体。

## 5. 堆算法与稳定性

所有下标为 0 基，`n = 头部 len`，根槽位为 0；所有槽位偏移使用 `slot_off(i) = 32 + i * 16`、值偏移 `slot_off(i)`、序号偏移 `slot_off(i) + 8`。算法中所有 `bytes` 存取仅在 `valid<T>` 与字段一致检查通过后发生；合法头部下偏移均由下述边界证明落在 `bytes.len(h)` 内，`bytes.store_*` 返回 `true`，防御性写失败分支不可达。

1. **上滤 `push`**：校验句柄与字段；若 `len == cap` 先 `grow_h<T>`（失败则丢弃 `x` 并原样返回 `v`）。令 `s = 头部 seq`，`i = len`，新记录 `(x, s)`：
   - 当 `i > 0`：父下标 `p = (i - 1) >> 1`（等价于 `floor((i-1)/2)`；`1 <= i <= len < cap` 时 `0 <= p < i`）；读取父记录 `(pv, ps)`；若 `before((x,s),(pv,ps))` 为真，把 `(pv, ps)` 写入槽位 `i` 并令 `i = p`，否则停止；
   - 循环至多 `floor(log2(len+1))` 次，每次写入槽位下标在 `[0, len]` 内、`len < cap`；结束时把 `(x, s)` 写入槽位 `i`；随后写头部 `seq = saturating(s + 1)` 与 `len = old_len + 1`（`len` 最后写回；若其写失败尝试恢复旧 `seq` 并返回输入 `v`/丢弃 `x`，合法头部下不可达）。返回重构后的 `GPQ<T>{buf, len=old_len+1, cap, stride, flags}`。
2. **下滤 `pop`**：校验句柄与字段；若 `len == 0` 返回原队列与 `fallback`。否则读根槽位 0 的值 `rv` 作为弹出值；令 `old_n = len`、`m = old_n - 1`。若 `m == 0`，仅写头部 `len = 0`（容量/`seq`/槽位不变）并返回 `GPQPop{queue(len=0), value=rv}`。若 `m > 0`，读取末尾槽位 `old_n - 1` 的记录 `(lv, ls)`，置空位 `i = 0`：
   - 当 `left = 2*i + 1` 满足 `left < m`：先在左孩子 `(lv2, ls2) = load(slot_off(left))` 与右孩子（仅当 `right = left + 1 < m` 时读取 `(rv2, rs2)`）中选 `before` 更小者为 `best`/`(bv, bs)`（下标比较使用 `before(rv2,rs2,lv2,ls2)`）；若 `before((bv,bs),(lv,ls))` 为真，把 `(bv, bs)` 写入槽位 `i` 并令 `i = best`，否则停止；
   - 边界：`0 <= i < m`，`left`/`best`/`right` 均 `< m <= old_n - 1 < cap`，槽位 `i` 写入不越界；循环深度不超过树高；结束后把 `(lv, ls)` 写入槽位 `i`，写头部 `len = m`。返回 `GPQPop{queue(buf,len=m,cap,stride,flags), value=rv}`；成功路径显式丢弃 `fallback` 一次，空/无效路径把 `fallback` 移入 `value` 字段一次。
3. **查看 `peek_or`**：校验句柄与字段；`len == 0` 或无效/不一致时返回原队列与 `fallback`（不调用 `cmp`、不读槽位）；非空时从槽位 0 读取根值并返回 `GPQPeek{queue=v 原字段, value=根值}`，成功路径丢弃 `fallback` 一次。不调用 `cmp`，不修改头部/缓冲。
4. **增长 `grow_h<T>(h) -> bool`**：要求 `valid<T>(h)`；若 `cap >= max_cap` 返回 `false`（无修改）。`ncap = cap * 2` 并夹取到 `max_cap`（因 `cap` 为 2 的幂且 `< 1048576`，结果仍为 2 的幂）；`old_total = 32 + cap * 16`，`total = 32 + ncap * 16`。依次调用 `bytes.reserve(h, total)`（失败返回 `false`，头部/长度不变）与 `bytes.set_len(h, total)`（失败返回 `false`，长度不变；成功时新增槽位由 `set_len` 填 0）；随后写头部 `cap = ncap`。若头部写失败，尝试 `bytes.truncate(h, old_total)` 回滚长度并返回 `false`，头部 `cap` 保持旧值；成功返回 `true`。`len`/`seq`/`stride`/`flags` 与现有槽位不变。
5. **清空 `clear`**：校验句柄与字段；成功时写回头部 `seq = 0`、`len = 0`，保留 `cap`、`stride`、`flags` 与槽位字节（旧槽位不可达）；若任一头部写失败则尝试恢复旧 `seq`/`len` 并原样返回输入 `v`（合法头部下不可达）。返回 `GPQ<T>{buf, len=0, cap, stride, flags}`。
6. **释放 `free`**：取出 `buf` 并 `drop v`；若 `valid<T>(buf)` 为真调用 `bytes.free(buf)` 恰好一次，否则安全无操作；返回 `unit`。
7. **损坏/伪造头部**：`valid<T>` 只读头部，拒绝错误长度、非 2 的幂或越界 `cap`、`len > cap`、`stride != sizeof T`、`flags != 0` 与 `buf <= 0`；所有失败路径不读写槽位、不释放句柄，头部与缓冲保持逐字节不变。`bytes` 句柄不引入世代号，`free` 后旧句柄若被复用并偶然构成合法头部仍属调用者误用（与既有容器现状一致）。

## 6. API 表（精确 `.anl` 签名与效果）

所有公开函数均为 `(type-params (T))` 泛型模板；接收 `(GPQ T)` 的值 API 消费该线性结构体，接收 `h i64` 的非消费辅助只读写字节头部/缓冲。所有触碰 `bytes` 的函数声明 `(effects alloc)`；纯算术/布局辅助声明 `(effects)`。

### 6.1 公开 API

| 函数 | 精确 `.anl` 签名（含效果） | 语义与失败语义 |
|---|---|---|
| `new` | `(fn new (type-params (T)) (params) (ret (GPQ T)) (effects alloc))` | 创建初始容量 8、空队列；分配 `32 + 8*16` 字节并 `set_len` 清零，写入头部 `cap=8,len=0,seq=0,stride=sizeof T,flags=0`；步长不受支持（如 `u16`）或分配/初始化失败返回全零哨兵并释放已分配缓冲 |
| `len_h` | `(fn len_h (type-params (T)) (params (h i64)) (ret u64) (effects alloc))` | 校验 `valid<T>(h)` 后返回头部 `len`；无效/伪造/损坏头部返回 `0` |
| `capacity_h` | `(fn capacity_h (type-params (T)) (params (h i64)) (ret u64) (effects alloc))` | 校验后返回头部 `cap`；无效返回 `0` |
| `len` | `(fn len (type-params (T)) (params (v (GPQ T))) (ret u64) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `len_h`；与 `std.gvec`/`std.gdeque` 一致不要求字段与头部一致；无效返回 `0` |
| `capacity` | `(fn capacity (type-params (T)) (params (v (GPQ T))) (ret u64) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `capacity_h`；无效返回 `0` |
| `push` | `(fn push (type-params (T)) (params (v (GPQ T)) (x T) (cmp (fn (params T T) (ret bool) (effects)))) (ret (GPQ T)) (effects alloc))` | 校验 `valid<T>(buf)` 且 `GPQ` 字段 `len`/`cap`/`stride`/`flags` 与头部一致；满时 `grow_h<T>`；按 §5.1 上滤插入并更新头部 `seq`/`len`；成功返回更新后的队列（消耗 `x`）；无效/字段不一致/达到最大容量/扩容或写失败时丢弃 `x` 一次并原样返回 `v`，不修改头部/缓冲（扩容按 §5.4 回滚） |
| `pop` | `(fn pop (type-params (T)) (params (v (GPQ T)) (fallback T) (cmp (fn (params T T) (ret bool) (effects)))) (ret (GPQPop T)) (effects alloc))` | 校验同 `push`；非空时读取并弹出根值，按 §5.2 用末尾记录补根下滤并写回 `len - 1`（容量/`seq` 不变），返回 `GPQPop{queue=更新后的队列, value=根值}`；成功路径丢弃 `fallback` 一次；无效、字段不一致或空队列时返回 `GPQPop{queue=输入 v 原样, value=fallback}`，不调用 `cmp`、不读/写槽位 |
| `peek_or` | `(fn peek_or (type-params (T)) (params (v (GPQ T)) (fallback T) (cmp (fn (params T T) (ret bool) (effects)))) (ret (GPQPeek T)) (effects alloc))` | 校验同 `push`；非空时读取根槽位值并返回 `GPQPeek{queue=输入 v 原样, value=根值}`，成功路径丢弃 `fallback` 一次；无效、字段不一致或空队列时返回 `GPQPeek{queue=输入 v 原样, value=fallback}`；两种路径均不调用 `cmp`、不写头部/缓冲 |
| `clear` | `(fn clear (type-params (T)) (params (v (GPQ T))) (ret (GPQ T)) (effects alloc))` | 校验同 `push`；成功时写头部 `seq=0,len=0` 并保留 `cap`/`stride`/`flags`，返回 `GPQ<T>{buf,len=0,cap,stride,flags}`；无效、字段不一致或写失败时原样返回 `v` 且不写缓冲 |
| `free` | `(fn free (type-params (T)) (params (v (GPQ T))) (ret unit) (effects alloc))` | 取出 `buf` 并 `drop v`；`valid<T>(buf)` 为真时调用 `bytes.free(buf)` 恰好一次，否则安全无操作；不清除其他值、不重复释放 |

### 6.2 辅助与内部模板函数

| 函数 | 精确 `.anl` 签名（含效果） | 语义 |
|---|---|---|
| `max_cap` | `(fn max_cap (params) (ret u64) (effects))` | 返回 `1048576` |
| `initial_cap` | `(fn initial_cap (params) (ret u64) (effects))` | 返回 `8` |
| `header_len` | `(fn header_len (params) (ret u64) (effects))` | 返回 `32` |
| `slot_size` | `(fn slot_size (params) (ret u64) (effects))` | 返回 `16` |
| `slot_off` | `(fn slot_off (params (index u64)) (ret u64) (effects))` | 返回 `32 + index * 16` |
| `supported` | `(fn supported (type-params (T)) (params) (ret bool) (effects))` | `(sizeof T)` 为 1/4/8 时为真，否则为假 |
| `valid` | `(fn valid (type-params (T)) (params (h i64)) (ret bool) (effects alloc))` | 按 §3.2 只读校验头部；无效返回 `false` 且不修改 |
| `load_elem` | `(fn load_elem (type-params (T)) (params (h i64) (off u64)) (ret T) (effects alloc))` | 按步长 1/4/8 选择 `bytes.get_u8`/`load_u32_le`/`load_u64_le`（缺省 0）并 `cast wrap T`；仅在 `valid<T>` 与边界证明后调用 |
| `store_elem` | `(fn store_elem (type-params (T)) (params (h i64) (off u64) (value T)) (ret bool) (effects alloc))` | 按步长 1/4/8 选择 `bytes.set_u8`/`store_u32_le`/`store_u64_le` 写入；越界/无效返回 `false` 不写入 |
| `before` | `(fn before (type-params (T)) (params (a T) (sa u64) (b T) (sb u64) (cmp (fn (params T T) (ret bool) (effects)))) (ret bool) (effects))` | 按 §4.2 定义比较记录；每次最多调用两次纯比较器 |
| `grow_h` | `(fn grow_h (type-params (T)) (params (h i64)) (ret bool) (effects alloc))` | 按 §5.4 倍增容量并夹取到 `max_cap`；失败回滚不更新头部 |
| `invalid` | `(fn invalid (type-params (T)) (params) (ret (GPQ T)) (effects))` | 构造全零哨兵 `GPQ<T>` |

### 6.3 所有权、效果与消费规则

- **消费与归还**：`push`/`pop`/`peek_or`/`clear` 接收并消费 `(GPQ T)`：成功时返回重构后的队列（或包在 `GPQPop<T>`/`GPQPeek<T>` 中），失败时原样返回输入 `v`（调用者继续拥有）。函数内部通过 `(get v buf)`/`(get v len)`/`(get v cap)`/`(get v stride)`/`(get v flags)` 复制标量字段后显式 `drop v`，保证每个线性值恰好移动或丢弃一次。线性元素类型不在支持范围；模板体仍按所有权规则显式 `drop x`/`drop fallback`。
- **元素与 `fallback`**：`push` 成功经 `store_elem` 消费 `x` 一次；无效/失败路径显式 `drop x` 一次。`pop` 成功能读取根值并显式 `drop fallback` 一次，空/无效路径把 `fallback` 移入 `GPQPop.value` 一次。`peek_or` 同理：命中时 `drop fallback` 一次，空/无效时 `fallback` 成为 `GPQPeek.value`。函数值 `cmp` 是 Copy、无释放义务、不得 `drop`/`const`/`cast`，成功与失败路径均不重复消费。`GPQPop<T>`/`GPQPeek<T>` 的 `queue` 与 `value` 字段由调用者按既有 `get`/`drop` 规则各消费一次。
- **效果**：所有触碰 `bytes` 的公开函数（`new`、`len_h`、`capacity_h`、`len`、`capacity`、`push`、`pop`、`peek_or`、`clear`、`free`）及内部触碰字节的 `valid`/`load_elem`/`store_elem`/`grow_h` 声明 `(effects alloc)`；纯辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`before`/`invalid` 声明 `(effects)`。在仅声明 `(effects)` 的函数中调用任何 gpq 操作按既有 V11 规则报 `E_EFFECT_MISMATCH`。
- **无借用/引用 API（范围外）**：`std.gpq<T>` 不提供 `get_ref`/`get_mut`/`with-gpq-ref` 或任何返回 `(ref ... T)` 的函数，不注册新缓冲贷款；正常句柄与 `Vec` 借用无关。若调用者在活跃的 `Vec` 元素借用贷款期间把别名/未知来源 `i64` 句柄传给 gpq 写入/释放函数（`push`/`pop`/`clear`/`free` 及其内部摘要），验证器按 4e-2 规则报 `E_LOAN_CONFLICT [V5]`；只读 `len_h`/`capacity_h`/`len`/`capacity`/`peek_or`/`valid` 摘要为只读，共享贷款下允许别名、独占贷款下拒绝别名读取。本设计不宣称对结构体整体传参的别名提供新保护，也不得把 gpq 建在借用中的 `Vec` 缓冲上。

## 7. 诊断与错误码

不新增诊断枚举；全部错误复用现有代码（现有诊断表见 `docs/GENERICS.md` §7 与 `docs/GENERIC_CONTAINERS.md` §6）：

| 错误情形 | 现有代码 | 期望消息形态 |
|---|---|---|
| 调用 gpq 泛型函数省略 `(inst NAME TYPE...)`（如 `(call push v x cmp)`） | `E_TYPE_INVALID` | `function push has type parameters; use (call (inst push T...) ...)`（同类消息见 `docs/GENERIC_CONTAINERS.md` 诊断表） |
| 传入带 `io`/`alloc`/`abort`/`task` 效果的比较器，或比较器参数/返回类型不匹配（如 1 参、3 参、返回 `u64`/`unit`、参数为 `u32` 而 `T = u64`） | `E_TYPE_INVALID` 或 `E_TYPE_MISMATCH`（按实际调用点检查路径；效果也可表现为 `E_EFFECT_MISMATCH`） | `call argument type mismatch`；或 `function value signature mismatch: expected (fn (params u64 u64) (ret bool) (effects)), got (fn (params u64 u64) (ret bool) (effects io))` |
| 比较器实参不是函数值（如整数/常量/裸泛型函数名） | `E_TYPE_INVALID` 或 `E_TYPE_MISMATCH` | `call argument type mismatch`；`generic function ... cannot be used as a function value` |
| `(inst push)` / `(inst pop u64 u32)` 类型实参个数错误，或 `(GPQ)`/`(GPQ u8 u64)` 类型应用元数错误 | `E_TYPE_MISMATCH` | `function push expects 1 type argument, got 0`；`type GPQ expects 1 type argument, got 2` |
| 消费 `GPQ<T>` / `GPQPop<T>` / `GPQPeek<T>`，或在 `pop` 后再次读取已移动的队列/`fallback`/`x` | `E_INIT_READ` | `use of moved local`；`read of uninitialized local` |
| `pop`/`peek_or` 的 `fallback` 类型与实例 `T` 不符（如 `(inst pop u64)` 传 `(const u32 0)`），或 `push` 的 `x` 类型不符 | `E_TYPE_INVALID` 或 `E_TYPE_MISMATCH` | `call argument type mismatch` |
| 类型位置未知类型名或未绑定类型参数（如 `(GPQ Nope)`） | `E_UNKNOWN_NAME` | `unknown type Nope in type (GPQ Nope)` |
| 在仅声明 `(effects)` 的调用者中调用 `(effects alloc)` 的 gpq 操作 | `E_EFFECT_MISMATCH` | `operation effect is not allowed by function declaration`（V11） |
| `.anh` 接口缺少公开泛型模板（旧接口/被删/标为私有） | `E_TYPE_INVALID` `[INTERFACE]` | `E_TYPE_INVALID [INTERFACE] generic template for std.gpq.push<u64> is missing from interface` |
| 不支持步长 `u16`（`sizeof T == 2`）与运行时无效/伪造/损坏头部、空弹出、最大容量满 | 无诊断码（运行时哨兵/失败语义） | `new` 返回全零哨兵；`len_h`/`capacity_h` 返回 `0`；`push`/`clear` 原样返回输入；`pop`/`peek_or` 返回 `GPQPop`/`GPQPeek` 且 `value = fallback`；不触碰槽位、不崩溃 |

诊断要求：模板错误同时保留模板声明位置与实例化链（`docs/GENERICS.md` §7）；函数类型不匹配完整打印规范化函数类型（参数、返回、效果集合）；运行时异常输入不使用诊断或陷阱，仅通过上表确定返回值表达，保证解释器与原生后端逐行一致。

## 8. 测试与验收计划

以下测试由后续实现任务执行（本设计阶段不新增/修改测试）。测试脚本按既有 `tests/gdeque_smoke.py`/`tests/gvec_smoke.py`/`tests/gstrmap_smoke.py` 模式：在临时目录生成 `.anl` 源文件，导入计划路径 `anlang/lib/std/gpq.anl`，解释器（`build/anlangc run`）与原生（`build/anlangc build` + 执行，ASan/LSan 预加载）消费同一单态化具体 Core 并断言 stdout 逐行一致；不得删除或放宽任何既有测试断言。计划测试文件 `tests/gpq_smoke.py`，计划 Makefile 目标 `gpq-test: all`（运行 `python3 tests/gpq_smoke.py`，成功行 `gpq smoke ok`），并计划在 CI 新增 `make gpq-test` 步骤。

| 测试类别 | 覆盖内容 | 期望 |
|---|---|---|
| 基本 API（A） | `new` 初始 `len=0,cap=8`；`len_h`/`capacity_h`/`len`/`capacity`；`u8`/`u32`/`u64` 的 `push`/`free`；`u16` 哨兵；空队列 `len=0`；字段读取；`emit-llvm` 不泄漏模板 | 逐行输出与模型一致，`gpq smoke ok` |
| 空/单元素/重复优先级与稳定性 FIFO（B） | 空队列 `pop`/`peek_or` 返回原队列与 `fallback`；单元素推入/弹出/查看；比较器下相等键的多个元素按插入序号 FIFO 弹出（`u8`/`u32`/`u64`，键/值编码）；`clear` 重置 `len=0`/`seq=0` 并保留容量与 `stride`；上升序与下降序比较器分别得到最小堆/最大堆 | 顺序、长度、容量与参考模型一致 |
| 增长与边界（A/B） | 初始容量 8 满后 `push` 触发倍增（8→16→…），容量始终为 2 的幂且不超过 1048576；`grow_h` 失败回滚；达到 `max_cap` 的满队列 `push` 返回原值、丢弃 `x` 且头部/缓冲逐字节不变（用伪造合法头部构造边界以控制测试规模）；`u8`/`u32`/`u64` 各步长槽位对齐与高字节保持 0 | 逐行一致、缓冲/容量断言通过、无越界 |
| 无效/伪造/损坏头部（A/B） | `h <= 0`、零句柄、头部截断（`bytes.len < 32`）、错误总长度、`cap` 为 0/3/1048577、`len > cap`、`stride` 不匹配或非法、`flags != 0`、伪造 `u16` 哨兵；所有 API 返回 `0`/`fallback`/原输入/无操作，对头部与全部槽位逐字节不变；`free` 不释放无效句柄 | 无崩溃、无 sanitizer 报告、字节逐字节相等 |
| 比较器契约负例（A/B） | 缺失 `(inst ...)`；带 `io`/`alloc` 效果的比较器；比较器参数个数（1/3）或参数类型错误；返回 `u64`/`unit`；非函数值实参；错误 `fallback` 类型；消费后读取（`E_INIT_READ`）；`(inst ...)` 元数与未知类型；`.anh` 缺失模板 | `anlangc check` 退出码 1 且包含对应错误码与消息子串（按 §7） |
| 双后端 parity（A/B/C） | 同一 `.anl` 程序分别在解释器与 ASan/LSan 下的原生可执行文件运行；比较 stdout 逐行相等，stderr 无 `LeakSanitizer`/`AddressSanitizer`/`runtime error:` | 行级一致、sanitizer 清洁 |
| `.anh` 模板与跨模块（A/B/C） | `anlangc anh` 生成含 `(templates ...)` 的接口（函数类型内含 `T`）；另一模块 `import` 后经 `(inst push u64)`/`(inst pop u64)` 与跨模块比较器 `(fnref (inst cmp u64))` 消费；模板体变化使 `anh --check` 报告差异；缺失模板报 `E_TYPE_INVALID [INTERFACE]` | `.anh` 确定且跨模块调用通过 |
| `emit-llvm` 确定性（A/B/C） | 同一程序两次 `anlangc emit-llvm` 输出 SHA-256 一致；输出包含 `anl_mono_` 实例符号（如 gpq 的 `push`/`pop`/`before` 实例）且不泄漏模板形式；解释器与原生输出一致 | 两次 sha256 相同，符号存在 |
| 固定种子 fuzz（B/C） | 固定种子 `0x67707101` 的确定性伪随机操作序列（`push`/`pop`/`peek_or`/`clear`，混合 `u8`/`u32`/`u64` 与相等键），对 Python `heapq` 参考模型（键 `(key, seq)`、FIFO 平局）逐步比对弹出顺序、查看值、长度与容量；另含伪造/损坏头部 fuzz 断言所有 API 哨兵返回且缓冲逐字节不变 | 模型与双后端输出逐行一致，无泄漏 |

设计阶段（本文档）的可验证证据：`wc -l docs/GENERIC_PQ.md`；`grep -c '^## ' docs/GENERIC_PQ.md`（≥8）；相对链接检查无缺失；禁用词 grep 无命中；`make -j4`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 53 stdlib modules`）；`make mcp-test`（`mcp smoke ok`）；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`git status --short` 与 `git -C anlang status --short`。

## 9. 阶段拆分

设计阶段（本文档）**已完成**，不产生代码/测试/构建改动，模块计数保持 53。实现阶段沿用同一交付模式：每阶段只交付一个可验证增量，额外门禁在 §10 同步清单中逐项核对。

| 阶段 | 交付物（单一可验证产物） | 边界与模块计数 | 验收命令与期望成功行 |
|---|---|---|---|
| 设计（已完成） | `docs/GENERIC_PQ.md`；在 `docs/COMPILER.md` 追加索引链接，在 `docs/GENERICS.md` §6.2 末与 §8 状态表记录设计完成并指向本文，在 `docs/GENERIC_CONTAINERS.md` 状态行与 `std.gpq<T>` 行添加指针 | 纯文档；不新增/修改 `.anl`、C、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 53；`anlang` 子模块无改动 | 链接检查无缺失；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 53 stdlib modules` |
| 实现 A：模块骨架与核心值 API | 新增 `anlang/lib/std/gpq.anl`：`GPQ<T>`、头部 32 字节与 16 字节槽位、辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`valid`/`load_elem`/`store_elem`/`before`/`grow_h`/`invalid` 与导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`free`；新增 `tests/gpq_smoke.py`（基本 API、增长、无效/伪造/损坏头部字节不变、`u8`/`u32`/`u64`、比较器负例、双后端 parity、`.anh`/跨模块、`emit-llvm` 确定性） | **仅本阶段显式把模块计数从 53 变为 54**，并一次性完成 §10 全部同步项；不实现 `pop`/`peek_or`/`clear` 与 `GPQPop<T>`/`GPQPeek<T>`，不实现迭代器/回调/借用访问器；零 C 改动、无 `unsafe`/`ptr.*`；不修改既有模块与测试断言 | `make gpq-test` → `gpq smoke ok`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 54 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` |
| 实现 B：弹出/查看/清空与稳定性 | 在 `anlang/lib/std/gpq.anl` 追加 `GPQPop<T>`/`GPQPeek<T>` 与 `pop`/`peek_or`/`clear`、下滤与 `seq` 平局稳定 FIFO、`seq` 饱和与 `clear` 重置、增长回滚与最大容量边界；扩展 `tests/gpq_smoke.py`（空/单元素/重复优先级与稳定性、`clear` 保留容量、增长回滚、无效头部逐字节不变、固定种子 fuzz 与 Python `heapq` 参考模型逐行比对） | 不新增模块、不改变模块计数（保持 54）；不新增 C 原语、不修改实现 A 公开签名/语义与既有测试断言；不实现迭代器/回调/借用访问器 | `make gpq-test` → `gpq smoke ok`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`；`make sync-test`（54 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 实现 C：测试与文档加固 | 扩展 `tests/gpq_smoke.py`（保留既有断言）补齐 `.anh` 模板往返与 `anh --check` 模板体/签名变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]`、通过已校验 `.anh` 的跨模块 `(inst ...)` 与泛型比较器消费、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号、伪造/损坏头部与 `seq` 饱和 fuzz；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8 与 `docs/GENERIC_CONTAINERS.md` 实现记录 | 不新增模块、不改变模块计数（保持 54）；不实现回调/迭代器/借用访问器或其他容器，不新增 C 原语/诊断/导出或放宽检查；不改既有 gpq 公开签名/A/B 行为与测试断言 | `make gpq-test` → `gpq smoke ok`；`make test`；`make consistency-test`；`make sync-test`（54 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |

## 10. 同步清单（实现阶段）

设计阶段不执行以下实现项；实现 A 必须一次性完成并在同一变更中提交，模块计数 53→54 仅作为实现 A 的显式独立步骤：

- `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`：新增 `## \`std.gpq\`` 章节并保持**逐字节一致**（`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` rc=0）；设计阶段两文件均未修改。
- 模块计数 53→54（仅实现 A）：`mcp/anlang_mcp.py` 的描述与模块列表（当前描述见 `mcp/anlang_mcp.py:122`，写入 54 并列出 `std.gpq`）；`.claude/skills/anlang/SKILL.md` 的标准库模块列表（当前列表见该文件第 21 行）；`README.md`/`README.zh-CN.md` 的 `make sync-test` 示例输出（53→54，当前见 `README.md:283`/`README.zh-CN.md:252`）；`scripts/check_sync.py` 从 `lib/std/*.anl` 动态派生模块列表，需确认预期计数门禁同步，并在必需 Makefile 目标列表（当前见 `scripts/check_sync.py:39`）加入 `gpq-test`。
- 构建与 CI：`Makefile` 新增 `gpq-test: all` 目标（`python3 tests/gpq_smoke.py`，与 `gdeque-test`/`gstrmap-test` 风格一致）；`.github/workflows/ci.yml` 在 `gstrmap-test` 步骤后新增 `make gpq-test` 步骤；`docs/AI_TOOLING.md` 测试列表新增 `make gpq-test` 条目（当前同类条目见 `docs/AI_TOOLING.md:69` 附近）。
- 文档记录：`docs/GENERICS.md` §6.2 追加实现 A/B/C 记录、§8 状态表更新对应行；`docs/GENERIC_CONTAINERS.md` §2 的 `std.gpq<T>` 行在实现后改为已完成并保留指向 [GENERIC_PQ.md](GENERIC_PQ.md) 的链接；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*` 与模块计数变化说明同步写入这些记录。
- 回归与门禁：不得修改 `std.pq`/`std.gvec`/`std.gdeque`/`std.gstrmap`/既有容器与测试断言；运行 `make gpq-test`、`make test`、`make consistency-test`、`make sync-test`、`make mcp-test`、`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`、`make sanitize`；`anlang` 子模块除同步 `anlang/docs/STDLIB.md` 外无其他改动（设计阶段保持零改动）。

## 11. 非目标与风险

**非目标**：

- 不引入 trait/impl/bounds、trait 对象、动态分派、约束求解或效果多态；不实现 `std.gmap<K,V>`/`std.gset<K>` 或其他容器。
- 不支持线性/非 Copy 元素、结构体逐字段序列化、元素析构或引用计数；`T` 仅限步长 1/4/8 的 Copy 标量，`u16` 等非支持步长由 `supported<T>` 拒绝。
- 不引入闭包/捕获环境/方法语法，不把比较器存入队列或字节头部，不支持带效果或带区域的比较器、函数类型区域参数或高阶多态。
- 不提供迭代器、`each`/`fold`、`get_ref`/`get_mut`/`with-gpq-ref`、元素引用返回、`push_h`/`pop_h`/`peek_or_h` 等额外辅助，不修改 `std.pq` 或任何既有容器。
- 不新增 C 原语、诊断枚举或编译器/运行时/LLVM 后端代码；不使用 `unsafe`/`ptr.*`；不改变 `bytes.borrow_elem.*` 与 4e-2 规则。
- 不提供世代号句柄或并发/线程安全保证；单线程串行使用，句柄生命周期由调用者维护。
- 设计阶段不改变模块计数（保持 53）；实现 A 的 53→54 是随模块、测试、文档、MCP、技能、README、Makefile、CI 与同步门禁一起进行的**显式独立步骤**。

**风险与缓解**：

1. **比较器方向/一致性误解**：把 `(cmp a b)` 误解为 `b` 优先会反转堆序；非严格弱序或非纯比较器会造成不稳定结果或被文档遗漏。缓解：§4 冻结方向与 `before` 公式、给出最小/最大堆示例与严格弱序前置条件；负例覆盖带效果/错误元数/错误返回类型的比较器；固定种子 fuzz 与 Python `heapq` 模型逐项比对，比较器只接受 `(effects)` 静态函数引用。
2. **稳定性与序号饱和**：`seq` 跨 `push`/`pop`/`clear` 的更新、相等比较时 FIFO、以及 `u64::MAX` 饱和后的退化容易被误述。缓解：冻结头部 `seq` 语义（`push` 饱和递增、`pop` 不变、`clear` 重置 0）；文档明确饱和后相等且同 `seq` 元素不再保证严格 FIFO；测试用重复键验证 FIFO，并用伪造合法头部 `seq` 接近/等于 `u64::MAX` 验证确定性与退化说明。
3. **上滤/下滤边界与槽位公式错误**：0 基父/子下标、`len == cap` 增长与末尾记录补根在空/单元素/满容量边界容易出错。缓解：§5 显式给出 `p=(i-1)>>1`、`left=2*i+1`、`right=left+1` 与所有 `< m`/`< cap` 边界；固定 16 字节槽位与 8 字节对齐消除打包偏移歧义；测试覆盖空/单/多元素、跨多个容量阈值与固定种子随机操作对照参考堆。
4. **增长/写入失败留下中间状态**：`reserve`/`set_len`/头部写失败或多步上滤写失败可能破坏头部与缓冲一致。缓解：`valid<T>` 与字段一致检查先行，无效/损坏输入不触碰槽位；`reserve`/`set_len` 失败保持头部与长度不变，头部写失败 `bytes.truncate` 回滚；合法头部下所有槽位偏移由边界证明在范围内、`store_*` 必成功，防御性失败分支不改变对外契约；测试断言无效/最大容量/失败路径缓冲逐字节不变。
5. **函数值与 `.anh`/缓存集成**：模板签名与模板体引入 `(fn (params T T) (ret bool) (effects))` 与比较器调用，跨模块 `.anh` 模板段、`anh --check`、实例缓存键与 `emit-llvm` 符号需与既有 4a～4d 机制一致。缓解：不改变 `.anh` 格式版本或缓存键字段，仅新增公开模板；测试覆盖 `.anh` 往返、跨模块 `(inst ...)` 与跨模块比较器实例、`anh --check` 变更检测、缺失模板诊断、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号。
6. **所有权与 `fallback` 消费**：`GPQ`/`GPQPop`/`GPQPeek` 为线性值，`fallback`/`x` 在成功/空/无效路径必须恰好消费一次，函数值 `cmp` 无 drop 义务。缓解：§6.3 逐路径冻结所有权；测试覆盖消费后读取 `E_INIT_READ`、`fallback` 类型错误、`u16` 哨兵路径；解释器与原生（ASan/LSan）逐行一致验证无泄漏/双重释放。
7. **模块计数与文档同步遗漏**：新增模块须同步 53→54 及全部文档/MCP/技能/README/CI/脚本门禁。缓解：实现 A 作为单一完整变更执行 §10；以 `make gpq-test`、`make sync-test`、`make mcp-test`、`diff -q` 与既有测试为硬门禁；设计阶段不触碰任何计数与 STDLIB 模块清单。
8. **双后端分歧**：`bytes.get_u8`/`load_u32_le`/`load_u64_le`、`store_*`、`reserve`/`set_len`/`truncate` 在解释器与 LLVM 后端的边界/零填充语义必须一致。缓解：仅使用 `docs/CORE_TEXT.md` 已记录的既有原语，不针对单一后端写特例；测试固定解释器与原生（ASan/LSan）输出逐行一致并断言 `emit-llvm` 确定性与实例符号。

## 12. 参考

- [COMPILER.md](COMPILER.md)：流水线、`.anh` 模板与增量缓存。
- [GENERICS.md](GENERICS.md)：显式 `(inst ...)`、单态化、`.anh`/实例缓存、§6.2 泛型容器实现记录与 §8 阶段状态表。
- [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)：作用域类型参数出现在函数类型中、`(fnref (inst ...))` 单态化、`std.gvec` `each`/`fold` 纯回调与 4e-2 缓冲贷款/`i64` 句柄来源规则。
- [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md)：12(f2b2) 候选容器可行性表（§2）与 `std.gdeque<T>` 冻结规格；本设计沿用其纯 AnLang 泛型容器模式、线性结构体、`*_h` 辅助与验收风格。
- [GENERIC_STRMAP.md](GENERIC_STRMAP.md)：同批容器 `std.gstrmap<V>` 的头部/校验/失败语义/阶段拆分与同步清单范本。
- [STDLIB.md](STDLIB.md)：现有 `std.pq`、`std.gvec`、`std.gdeque`、`std.gstrmap` 与 `bytes` 契约；`anlang/docs/STDLIB.md` 为需保持逐字节一致的同步副本。
- [CORE_TEXT.md](CORE_TEXT.md)：`bytes.*` 缓冲原语（`new`/`len`/`free`/`get_u8`/`set_u8`/`load_*_le`/`store_*_le`/`reserve`/`set_len`/`truncate`）语义。
- [VALIDATOR.md](VALIDATOR.md)：线性/Copy 所有权、效果检查、`sizeof`/`alignof` 与 4e-2 缓冲贷款/句柄来源规则。
- [ANL_FORMAT.md](ANL_FORMAT.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)：`.anl` 语法/所有权/效果约束与一等函数值 `(fnref ...)`/`(call.fn ...)` 契约。
- [AI_TOOLING.md](AI_TOOLING.md)、[STDLIB_MEM.md](STDLIB_MEM.md)：测试目标与同步说明位置；`std.mem` 纯 AnLang 内存模块风格参照。
- `anlang/lib/std/pq.anl`、`anlang/lib/std/gvec.anl`、`anlang/lib/std/gdeque.anl`、`anlang/lib/std/gstrmap.anl`：现状与实现参照；计划新增路径 `anlang/lib/std/gpq.anl` 与 `tests/gpq_smoke.py`（尚未存在）。
