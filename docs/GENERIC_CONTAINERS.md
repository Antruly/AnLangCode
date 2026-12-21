# 后续泛型容器设计与 `std.gdeque` 冻结规格 v0.1

- 状态：工作草案 0.1（gap plan 第 12 项 12(f2b2) 其余部分设计文档；`std.gdeque<T>` 冻结规格保持；实现 A/B/C 与回调实现 D（12(f2b2)-4f）已完成，见 §5 注记；下一容器 `std.gpq<T>` 设计草案 v0.1 见 [GENERIC_PQ.md](GENERIC_PQ.md)；`std.gmap<K, V>` 设计草案 v0.1 见 [GENERIC_MAP.md](GENERIC_MAP.md)）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项 12(f2b2) 其余部分
- 依赖：[编译器设计](COMPILER.md)、[泛型、单态化与最小 trait 设计](GENERICS.md)、[泛型回调迭代与借用元素访问设计](GENERIC_CALLBACKS.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[标准库文档](STDLIB.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[一等函数值设计](FUNCTION_VALUES.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[LLVM 后端设计](LLVM_BACKEND.md)
- 实现入口（已落地）：`anlang/lib/std/gdeque.anl`、`tests/gdeque_smoke.py`、`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`mcp/anlang_mcp.py`、仓库技能文档（`skills/anlang/SKILL.md`）、`docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`README.md`、`README.zh-CN.md`

本文原为设计规格，`std.gdeque<T>` 实现 A/B/C 与回调实现 D 已落地（见 §5 注记）；`std.gpq`、`std.gmap`、`std.gset` 等后续容器也已落地并由各自 smoke 测试覆盖。文中冻结 API 与测试要求保留，模块计数以当前 `docs/STDLIB.md` 为准（当前 64 个模块）。

本文使用以下术语：

- **环形双端队列（ring deque）**：把逻辑队列元素存放在定长 `bytes` 槽位数组中的双端队列；槽位 `0..cap-1` 循环使用，逻辑下标 `i` 对应的物理槽位为 `(head + i) mod cap`。
- **线性化（linearization）**：容量倍增时把环内逻辑顺序 `0..len-1` 重排回槽位 `0..len-1` 并令 `head = 0` 的步骤。
- **非消费句柄辅助（`*_h`）**：以 Copy 标量 `h i64`（`bytes` 缓冲句柄）为参数、只依据字节头部而不消费 `Deque<T>` 结构体值的辅助函数，镜像 `std.gvec` 的 `len_h`/`get_or_h` 风格。
- **哨兵 Deque**：`buf = 0, len = 0, cap = 0, head = 0` 的全零 `Deque<T>`，表示创建失败或元素步长不受支持。

## 1. 现状与动机

### 1.1 已实现的泛型容器（纯 AnLang 模板，零 C 改动）

当前已落地的泛型容器全部使用同一条纯 AnLang 单态化路径，不新增 C 原语、不使用 `unsafe`/`ptr.*`，模块计数保持 51：

- `anlang/lib/std/gvec.anl`（675 行）：泛型动态向量 `Vec<T>`，字段 `buf i64`/`len u64`/`cap u64`（`anlang/lib/std/gvec.anl:80-84`）；底层沿用 `std.vec64` 的 16 字节小端头部 `cap@0`/`len@8`，元素区从偏移 16 开始（`:7-20`、`:114-148`）。支持步长 1/4/8 的元素（`u8`/`u32`/`u64`，`supported<T>` 见 `:119-127`），按单态化折叠后的 `(sizeof T)` 选择 `bytes.get_u8`/`set_u8`、`bytes.load_u32_le`/`store_u32_le`、`bytes.load_u64_le`/`store_u64_le`（`load_elem`/`store_elem` 见 `:168-204`）；初始容量 4、倍增夹取到 1048576（`max_cap`/`initial_cap` 见 `:104-112`，`grow` 见 `:150-166`）。API 覆盖 `new`（`:216-241`）、`len_h`/`capacity_h`/`get_or_h`（`:243-271`）、`pop_h`/`set_h`（`:273-301`）、`len`/`capacity`/`get_or`（`:303-325`）、`push`（`:327-358`）、`Pop<T>` 与 `pop`（`:86-89`、`:360-413`）、`set`（`:415-438`）、`clear`（`:440-462`）、`free`（`:464-471`）、`Iter<T>`/`IterStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`（`:91-102`、`:473-567`）、纯回调 `each`/`fold`（`:569-655`）以及借用访问器 `get_ref`/`get_mut`（`:657-673`）。所有触碰 `bytes` 的函数声明 `(effects alloc)`（`anlang/lib/std/gvec.anl:78`）。
- `anlang/lib/std/gopt.anl`（73 行）：泛型枚举 `Option<T>`（`anlang/lib/std/gopt.anl:19-22`）与 `opt_none`/`opt_some`/`is_some`/`is_none`/`unwrap_or`/`flatten`（`:24-72`），全部 `(effects)`。
- `anlang/lib/std/gpair.anl`（72 行）：泛型结构体 `Pair<T, U>`（`anlang/lib/std/gpair.anl:19-22`）与 `pair_make`/`pair_first`/`pair_second`/`pair_swap`（`:24-71`），全部 `(effects)`。
- `anlang/lib/std/gres.anl`（85 行）：泛型枚举 `Res<T, E>`（`anlang/lib/std/gres.anl:20-23`）与 `res_ok`/`res_err`/`is_ok`/`is_err`/`unwrap_or`/`unwrap_err_or`/`res_swap`（`:25-84`），全部 `(effects)`。

模块计数 51 的记录见 `mcp/anlang_mcp.py:122`、`README.md:283`、`README.zh-CN.md:252` 与 `scripts/check_sync.py:52` 的输出格式。

### 1.2 现有非泛型容器与形态缺口

`docs/STDLIB.md` 已记录以下专用容器（均只作用于固定标量类型，源码为纯 AnLang + `bytes`）：

- `std.deque`（`docs/STDLIB.md:323-338`、`anlang/lib/std/deque.anl`）：`u64` 环形双端队列。32 字节头部为 `cap@0`、`len@8`、`head@16`、保留字段 `@24`，元素区从偏移 32 开始、步长固定 8（`anlang/lib/std/deque.anl:4-10`）；`valid` 校验长度 `32 + cap*8`、`1 <= cap <= 1048576`、`len <= cap`、`head < cap`（`:12-27`）；`new(cap)` 把容量夹取到 `[8, 1048576]`（`:67-89`）；`push_back`/`push_front` 满时调用 `grow` 翻倍并重排环内元素（`:29-65`、`:112-159`）；`pop_front`/`pop_back`/`get`/`set`/`clear`/`free` 齐全（`:91-221`）。当前错误语义为 `new` 失败返回 0、`len`/`capacity` 无效返回 0、`get`/`pop_*` 无效或空返回显式 `fallback`、`push_*`/`set`/`clear` 失败返回 `false`。
- `std.vec64`（`docs/STDLIB.md:385-399`、`anlang/lib/std/vec64.anl`）：`u64` 动态向量，16 字节头部 + `cap` 个 8 字节槽位。
- `std.pq`（`docs/STDLIB.md:357-369`、`anlang/lib/std/pq.anl`）：`(priority u64, value u64)` 最小二叉堆，32 字节头部 + 每项 32 字节，按 `(priority, seq)` 排序（`anlang/lib/std/pq.anl:4-27`）。
- `std.strmap`（`docs/STDLIB.md:371-383`、`anlang/lib/std/strmap.anl`）：`string -> i64` 开放寻址哈希表，固定 64 字节头部、槽位/键双缓冲与本地 FNV-1a 哈希（`anlang/lib/std/strmap.anl:4-60`）。
- `std.bitset`（`docs/STDLIB.md:340-355`、`anlang/lib/std/bitset.anl`）：动态位集，位 `i` 位于字节 `i / 8` 的 `1 << (i % 8)`（`anlang/lib/std/bitset.anl:4-26`）。

与上述专用容器相比，缺口有三类：其一，双端队列只有 `u64` 专用版本，没有按元素类型单态化的泛型版本；其二，通用映射/集合需要键相等与哈希契约，通用优先队列需要全序比较契约，而当前语言没有 trait/bounds（见 §2）；其三，元素存储仍是按步长 1/4/8 的 Copy 标量读写，没有任意结构体序列化或线性元素析构路径。

### 1.3 为什么 `std.gdeque<T>` 是下一目标

冻结 `std.gdeque<T>` 为下一个实现目标，理由如下：

1. **不依赖缺失的语言能力**：环形双端队列只需要元素复制/按字节保存、比较索引与定量算术，不需要 trait/bounds、键哈希、全序比较、闭包或动态分派；元素步长仍限定为 1/4/8 的 Copy 标量，直接复用 `std.gvec` 已验证的 `load_elem`/`store_elem` 分支。
2. **语义有现成参照**：`std.deque` 的环形头部、`head` 回绕、满时倍增并线性化、显式 `fallback`/`false` 失败语义已经在 `anlang/lib/std/deque.anl` 与 `tests/containers_smoke.py` 中固定；`std.gdeque<T>` 只是在同一语义上泛型化并使用 `Deque<T>` 线性结构体包装与 `(effects alloc)`。
3. **验证已有管线而非引入新边界**：纯值 API（`push_back`/`push_front`/`pop_back`/`pop_front`/`get_or`/`set`/`clear`/`free`）+ 非消费 `*_h` 辅助覆盖单态化、`.anh` 模板持久化、实例缓存键、效果检查、所有权/移动检查、`bytes.*` 双后端一致性与 ASan/LSan；不需要新的 C 原语，也不触及 `bytes.borrow_elem.*` 与借用/区域返回路径。
4. **补齐实用容器空档**：`std.gvec` 提供尾部摊销 O(1) 的动态数组，但头部插入/删除是 O(n)；`std.gdeque<T>` 同时提供 O(1) 的两端插入/删除与按逻辑下标的 O(1) 访问，且不需要 `std.deque` 的固定 `u64` 元素限制。
5. **边界清晰**：第一阶段不提供元素引用/借用遍历/回调迭代，也不修改任何旧容器或模块计数；实现阶段只需新增 `anlang/lib/std/gdeque.anl` 与对应测试和同步门禁，失败可定位、风险可收敛。

## 2. 候选容器可行性表

当前语言限制（均以现有源码与文档为准）：无 trait/bounds（保留语法在 `src/text/parser.c:773-779`、`:1639-1641`、`:1868-1874` 以 `E_UNSUPPORTED` 拒绝；设计见 `docs/GENERICS.md:313-340`、`:349`）；函数类型不能携带区域参数（`docs/FUNCTION_VALUES.md:50`，带 `(regions ...)`/`(safety unsafe)` 的函数不能作为 `fnref` 目标，见 `docs/FUNCTION_VALUES.md:230`）；只支持显式 `(inst NAME TYPE...)`，不做类型推断（`docs/GENERICS.md:161-170`；省略 `(inst ...)` 在 `src/text/parser.c:1293`、`src/text/frontend.c:1925`、`src/validate/check.c:1302` 等处报 `E_TYPE_INVALID`）；元素存储仅支持步长 1/4/8 的 `u8`/`u32`/`u64`（`anlang/lib/std/gvec.anl:119-127`、`:168-204`）；标准库不使用 `unsafe`/`ptr.*` 或新 C 原语（`anlang/lib/std/gvec.anl:16`、`anlang/lib/std/gopt.anl:14`、`anlang/lib/std/gpair.anl:13-14`、`anlang/lib/std/gres.anl:15`）；触碰 `bytes` 的函数必须声明 `(effects alloc)`；线性值必须恰好移动或丢弃一次（`docs/VALIDATOR.md:63`、`docs/GENERICS.md:676`）；4e-2 验证器规则跟踪缓冲贷款及 `i64` 句柄来源 `FRESH`/`ALIAS(key)`/`UNKNOWN`（`docs/VALIDATOR.md:140`、`docs/GENERIC_CALLBACKS.md:370-384`）。

| 候选 | API 草案 | 当前限制下的阻塞点 | 结论 | 理由 |
|---|---|---|---|---|
| `std.gdeque<T>` | `Deque<T>` + `DequePop<T>`；`new`/`len`/`capacity`/`push_back`/`push_front`/`pop_back`/`pop_front`/`get_or`/`set`/`clear`/`free` + `*_h` 辅助，全部 `(effects alloc)`（见 §3） | 仅受 Copy 元素步长 1/4/8 与模板按宽度读写限制；无 trait/哈希/全序/闭包需求；元素线性载荷暂不支持 | **实现（下一目标，规格冻结）** | 复用现有单态化、`bytes.*`、线性所有权与效果检查；语义有 `std.deque` 参照；不新增 C 原语 |
| `std.gmap<K, V>` | `GMap<K, V>`；`new`/`len`/`put`/`get_or`/`contains`/`remove`/`clear`/`rehash`/`free`，键比较/哈希需要类型类或回调 | 无 trait/bounds，模板无法对任意 `K` 要求 `Eq + Hash`；无闭包，用户不能捕获自定义哈希；`K`/`V` 的字节序列化与线性值析构未定义；`V` 仅步长 1/4/8 且无析构路径 | **实现 A/B/C（阶段 A、B、C 已完成，见 [GENERIC_MAP.md](GENERIC_MAP.md)）** | 冻结规格见 [GENERIC_MAP.md](GENERIC_MAP.md)：显式纯哈希/相等函数值（`hash (fn (params K) (ret u64) (effects))`、`eq (fn (params K K) (ret bool) (effects))`）+ 步长 1/4/8 Copy 标量键/值，单 `bytes` 缓冲 64 字节头部 + 32 字节槽位与有界线性探测，阶段 A 将模块计数 54→55；实现 B 已追加 `GMapRemove<K, V>`、`remove`/`clear`/`rehash`/内部 `rehash_buf`、70% 负载增长与同容量墓碑压缩及最大容量边界与回滚；实现 C 完成测试与文档加固（`.anh` 模板往返与 `anh --check` 模板体/签名/导入模板变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]` 与篡改 `.anh` 消费方 `interface mismatch` 且无产物/缓存、跨模块 `(inst ...)` 与 `(fnref (inst hash_any u64))`/`(fnref (inst eq_any u64))` 覆盖 `put`/`remove`/`clear`/`rehash`、私有 `rehash_buf` 不作为公开模板输出、§7 全部负例含 `(fn (type-params ...))`、未知类型 `Nope` 与 `E_LOAN_CONFLICT [V5]`、运行时预算核对；公开签名与 A/B 行为不变、模块计数保持 55）；`docs/GENERICS.md:620` 已明确通用映射需单独设计，且 `std.strmap` 有独立 arena/键缓冲契约 |
| `std.gset<K>` | `GSet<K>`；`new`/`len_h`/`capacity_h`/`len`/`capacity`/`insert`/`contains`/`contains_h`/`remove`/`clear`/`rehash`/`free` + `GSetInsert<K>`/`GSetRemove<K>` | 与 `gmap<K,V>` 同样依赖键相等/哈希契约（已由 gmap 冻结）；无 trait/bounds；无闭包；线性元素/集合析构未定义 | **实现 A/B/C（阶段 A/B/C 已完成，见 [GENERIC_SET.md](GENERIC_SET.md)）** | 冻结规格见 [GENERIC_SET.md](GENERIC_SET.md)：沿用 [GENERIC_MAP.md](GENERIC_MAP.md) §4 的显式纯 `hash`/`eq` 函数值键契约与步长 1/4/8 Copy 标量键，采用独立 48 字节头部/16 字节槽位布局（魔数 `7454413357118914561`，不包装 `GMap<K, u8>`）；实现 A 已落地 `anlang/lib/std/gset.anl`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数 55→56）：`GSet<K>`/`GSetInsert<K>` 线性结构体、只读头部校验、显式纯 `hash`/`eq` 函数值、固定容量 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`insert`/`free` 核心 API；实现 B 追加 `GSetRemove<K>` 与 `remove`/`clear`/`rehash`/内部 `rehash_buf`、70% 负载扩容与同容量墓碑压缩、最大容量边界与失败回滚，`remove` 仅置墓碑不缩容，`clear` 保留 `cap`/步长/`flags`/`magic`，`rehash` 不调用 `eq` 并在失败时保持旧缓冲逐字节不变；阶段 C 扩展 `tests/gset_smoke.py`（保留既有断言）补齐 `.anh` 模板条目与 `anh --check` 模板体/签名/依赖模板变更检测、缺失 `std__gset__*` 模板 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无产物/缓存、跨模块 `(inst ...)`/`(fnref (inst hash_any/eq_any u64))` 覆盖 `insert`/`contains_h`/`remove`/`clear`/`rehash` 双后端 parity、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号、固定种子 `0x67736575` 伪造/损坏头部（含 `u16` 哨兵与 `rehash` 非法参数回滚）fuzz 与补充负例诊断探针，并同步文档（模块计数保持 56） |
| `std.gpq<T>` | `GPQ<T>`；`new`/`push`/`pop`/`peek_or`/`len`/`clear`/`free`，比较器可作显式纯函数值参数 `(fn (params T T) (ret bool) (effects))` | 无 trait/bounds，无法静态要求 `T: Ord`；纯函数值比较器虽已在 4a–4d 可用，但每个操作都需传比较器，且无闭包、函数类型不能带区域；元素仍需 Copy 步长 1/4/8；同优先级稳定序需额外序号槽位 | **实现 A/B/C（已完成）** | 冻结规格见 [GENERIC_PQ.md](GENERIC_PQ.md)；实现 A 已落地 `anlang/lib/std/gpq.anl`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、模块计数 53→54）：`GPQ<T>` 线性结构体、32 字节头部、16 字节槽位、`valid<T>` 只读校验、显式纯比较器与稳定 FIFO `before`，导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`free` 及 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`valid`/`load_elem`/`store_elem`/`before`/`grow_h`/`invalid`，含上滤插入、饱和 `seq`、增长回滚与失败哨兵；实现 B 追加线性结构体 `GPQPop<T>`/`GPQPeek<T>` 与导出 `pop`/`peek_or`/`clear`（下滤、`before` 稳定 FIFO、`seq` 饱和与 `clear` 重置、最大容量满队列与无效/伪造/损坏头部逐字节不变、固定种子 `0x67707101` fuzz 与 Python `heapq` 模型、跨模块与负例）；实现 C 完成测试与文档加固（泛型库 `.anh` 模板往返与 `anh --check` 模板体/签名/导入模板变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]`、跨模块 `(inst ...)` 与 `(fnref (inst cmp u64))` 消费、篡改 `.anh` 构建 `interface mismatch` 且无产物/缓存、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号、`seq` 饱和退化与固定种子 `0x67707102` 伪造/损坏头部 fuzz 含 `u16` 哨兵、纯调用者效果负例；公开签名与 A/B 行为不变、模块计数保持 54；迭代器/回调/借用访问器不在范围内）；`tests/gpq_smoke.py` 与 `make gpq-test` 覆盖双后端/ASan-LSan、堆序模型、增长、无效头部与负例、`.anh` 与 `emit-llvm` |
| `std.gbitset` | 无类型参数的位集；语义等同现有 `std.bitset` 的 `new(bits)`/`len`/`set`/`clear`/`toggle`/`test`/`count`/`first_set`/`last_set`/`clear_all`/`free` | 没有元素类型参数；“generic” 此时只是重命名；现有 `std.bitset` 已覆盖 `u64` 位下标与字节存储 | **范围外** | 不新增泛型抽象；若未来需要更大索引宽度或 SIMD 扫描，应直接演进 `std.bitset` 并保持兼容，而不是新增别名模块 |
| `std.gstrmap` 风格（如 `std.gstrmap<V>`） | 字符串键 + 泛型值 `V`；`new`/`len`/`capacity`/`contains`/`get_or`/`put`/`remove`/`clear`/`free` | 键哈希/相等固定为本地 FNV-1a + 字节比较（无需 trait），值支持 Copy 步长 1/4/8；无线性值析构；槽位/墓碑/键缓冲布局与 `std.strmap` 协调 | **实现 A/B/C（已完成）** | 冻结规格见 [GENERIC_STRMAP.md](GENERIC_STRMAP.md)；实现 A/B 已落地 `anlang/lib/std/gstrmap.anl` 并提供 `new`/`len`/`capacity`/`contains`/`get_or`/`put`/`remove`/`clear`/`free` 与 `rehash`（70% 负载扩容、同容量墓碑压缩与键缓冲回收、最大容量边界与失败回滚）；实现 C 完成文档收尾与测试加固（`.anh` 模板往返与 `anh --check` 变更检测、跨模块模板消费、固定种子墓碑/伪造头部 fuzz） |
| `std.gstack<T>` / `std.gqueue<T>` | 仅把 `std.gvec<T>` 的 `push`/`pop` 或 `std.gdeque<T>` 的 `push_back`/`pop_front` 包装成新名字 | 无独立数据结构；会产生重复模块与模块计数膨胀 | **范围外** | 明确视为 `std.gvec`/`std.gdeque` 的薄别名：栈直接使用 `std.gvec`（尾部 O(1) 压入/弹出），队列直接使用 `std.gdeque`（`push_back`/`pop_front`）；不新增模块 |
| 12(f2b2) 其余实现状态：`std.gstrmap<V>` | 固定 `string` 键 + 泛型 Copy 标量值 `V`（步长 1/4/8）映射；实现 A/B 导出 `new`/`len`/`capacity`/`contains`/`get_or`/`put`/`remove`/`clear`/`free` 与 `rehash`（实现 C 无新增导出） | 实现 A/B 已落地（`anlang/lib/std/gstrmap.anl`）：删除/清空/重排、70% 负载扩容、同容量墓碑压缩与键缓冲回收、最大容量边界与失败回滚；实现 C 完成文档收尾与测试加固（`.anh` 模板往返与 `anh --check` 变更检测、跨模块模板消费、固定种子墓碑/伪造头部 fuzz）；迭代器/回调/借用访问器不在范围内；无 trait/bounds/闭包依赖 | **实现 A/B/C（已完成）** | 冻结规格见 [GENERIC_STRMAP.md](GENERIC_STRMAP.md)；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`；模块计数 52→53（阶段 B/C 保持 53） |

## 3. `std.gdeque<T>` 设计（冻结）

模块名冻结为 `std.gdeque`，计划文件 `anlang/lib/std/gdeque.anl`。所有导出函数为纯 AnLang 泛型模板，零 C 改动、无 `unsafe`/`ptr.*`/新 C 原语。

### 3.1 结构体、头部布局与有效性

```text
(type struct Deque
  (type-params (T))
  (field buf i64)
  (field len u64)
  (field cap u64)
  (field head u64))

(type struct DequePop
  (type-params (T))
  (field deque (Deque T))
  (field value T))
```

`Deque<T>` 为线性（非 Copy）结构体，字段全为 Copy 标量；`DequePop<T>` 为线性结构体，持有更新后的队列与弹出值。底层单个 `bytes` 缓冲的头部与元素区冻结如下：

| 字节偏移 | 内容 | 说明 |
|---|---|---|
| 0 | `cap u64`（小端） | 槽位总数；必须是 2 的幂，`1 <= cap <= 1048576` |
| 8 | `len u64`（小端） | 当前逻辑元素数，`0 <= len <= cap` |
| 16 | `head u64`（小端） | 逻辑首元素所在物理槽位，`0 <= head < cap`；空队列规范化为 `0` |
| 24 起 | `cap` 个元素槽位 | 槽位 `s` 的字节偏移为 `24 + s * (sizeof T)`；总字节长度恰为 `24 + cap * (sizeof T)` |

- **初始容量与上限**：`initial_cap() = 8`（与 `std.deque` 的最小容量 8 对齐），`max_cap() = 1048576`，`header_len() = 24`。`new<T>()` 分配 `24 + 8 * (sizeof T)` 字节，头部写入 `cap = 8, len = 0, head = 0`。
- **元素偏移公式**：逻辑下标 `i`（`0 <= i < len`）对应物理槽位 `slot = head + i`；若 `slot >= cap` 则 `slot = slot - cap`（因 `head < cap` 且 `i < len <= cap`，一次条件减法足够，无需取模指令）。字节偏移为 `24 + slot * (sizeof T)`。`head = 16` 后头部保持 8 字节对齐，兼容步长 1/4/8。
- **有效性规则（`valid<T>(h)`）**：`supported<T>` 为真（`sizeof T ∈ {1, 4, 8}`）；`h > 0`；`bytes.len(h) >= 24`；`bytes.len(h) == 24 + cap * (sizeof T)`；`1 <= cap <= 1048576` 且 `cap` 为 2 的幂（`(cap & (cap - 1)) == 0`）；`len <= cap`；`head < cap`。任一条件不满足即无效。
- **哨兵/零句柄规则**：`buf <= 0` 一律无效；`new<T>()` 在元素步长不受支持（如 `u16`，`sizeof = 2`）或分配/初始化失败时返回全零哨兵 `Deque<T>{buf=0, len=0, cap=0, head=0}`。零句柄或伪造句柄不会进入元素读写路径。
- **无效/伪造/损坏头部行为**：`valid<T>` 在 `h <= 0` 时先短路，不调用任何 `bytes.*`；对 `h > 0` 仅进行只读检查（`bytes.len` 与 `bytes.load_u64_le` 读取头部），在失败时**不读写元素区、不修改头部或缓冲、不释放句柄**。各操作随后按 §3.2 的确定返回值返回 `0`/`fallback`/`false`/原输入值/无操作；不崩溃、不越界访问。
- **元素读写**：沿用 `std.gvec` 的 `load_elem<T>(h, off, fallback)` 与 `store_elem<T>(h, off, value)` 风格，按单态化折叠后的 `(sizeof T)` 选择现有 `bytes.get_u8`/`set_u8`（步长 1）、`bytes.load_u32_le`/`store_u32_le`（步长 4）、`bytes.load_u64_le`/`store_u64_le`（步长 8）。`load_elem`/`store_elem` 仅在 `valid<T>` 或 `supported<T>` 成功后调用，因此 `u16` 等步长不会进入读写分支。支持的类型范围为 `u8`/`u32`/`u64` 等可整数往返的 Copy 标量；不支持线性/非 Copy 载荷或结构体逐字段序列化（见 §7）。

### 3.2 容量增长、波动回绕与精确 Core 操作

`grow_h<T>(h i64) -> bool` 仅在 `valid<T>` 为真且 `cap < max_cap` 时执行；由于 `cap` 为 2 的幂，`ncap = cap * 2`（最大到 `1048576`），新总长度 `total = 24 + ncap * (sizeof T)`。扩展出的空闲槽位从旧槽位 `cap` 开始，至少有 `cap >= len` 个槽位可用作重排暂存。步骤冻结如下：

1. `bytes.reserve(h, total)`；失败返回 `false`（头部与长度不变）；
2. `bytes.set_len(h, total)`（新增部分由 `set_len` 填 0）；失败返回 `false`；
3. 按 `head` 与 `len` 线性化：
   - 若 `head == 0`：无需移动；
   - 若 `head + len <= cap`（未跨尾但起点偏移）：调用一次 `bytes.copy_within(h, 24, 24 + head * stride, len * stride)`，把逻辑元素移到槽位 `0..len-1`，其中 `stride = sizeof T`；
   - 若 `head + len > cap`（已回绕）：令 `A = cap - head`（尾部段槽位数）、`B = len - A`（头部段槽位数）。依次调用：
     1. `bytes.copy_within(h, 24 + cap * stride, 24 + head * stride, A * stride)`（把尾段 `A` 复制到空闲区起点槽位 `cap`）；
     2. `bytes.copy_within(h, 24 + (cap + A) * stride, 24, B * stride)`（把头段 `B` 复制到 `cap + A` 起，与 `A` 拼成连续段）；
     3. `bytes.copy_within(h, 24, 24 + cap * stride, len * stride)`（把连续段整体搬回槽位 `0..len-1`）。
     三段的目标/源区间分别位于 `< cap`、`>= cap` 与 `>= cap`，互不重叠且均满足 `bytes.copy_within` 的范围前提；重叠场景由 `bytes.copy_within` 的 `memmove` 语义保证安全。
4. 上述任一步 `bytes.*` 返回 `false` 时，若此前已执行 `set_len`，尝试 `bytes.truncate(h, 24 + cap * stride)` 回滚长度并返回 `false`，不更新头部 `cap`/`head`；在有效句柄前提下，范围已由 `valid<T>` 与上述公式保证，这些失败分支在正常分配成功后不可达，仅作为防御性处理；
5. 成功后写入头部 `cap = ncap`、`head = 0`（`len` 不变），返回 `true`。若头部写入失败，同样尝试 `bytes.truncate` 回滚并返回 `false`。

冻结使用的 Core/内建操作及文档依据：`bytes.new`、`bytes.len`、`bytes.free`（语义见 `docs/CORE_TEXT.md:358` 与 `docs/STDLIB.md` 的 `bytes.*`）、`bytes.get_u8`/`set_u8`、`bytes.load_u32_le`/`store_u32_le`、`bytes.load_u64_le`/`store_u64_le`（`docs/CORE_TEXT.md:328-329`、`:340-344`）、`bytes.copy_within`（`docs/CORE_TEXT.md:330`，`memmove` 语义，允许重叠）、`bytes.truncate`（`docs/CORE_TEXT.md:333`）、`bytes.reserve`（`docs/CORE_TEXT.md:334`）、`bytes.set_len`（`docs/CORE_TEXT.md:337`），以及 `add`/`sub`/`mul`/`eq`/`ne`/`lt`/`gt`/`ge`/`band`/`sizeof`/`cast wrap` 等既有纯操作/内建（`sizeof`/`alignof` 为安全编译期常量，见 `docs/VALIDATOR.md:199`）。不调用 `bytes.borrow_elem.*`，不引入新原语。

### 3.3 API 表（精确 `.anl` 签名与效果）

所有函数均为 `(type-params (T))` 泛型模板；接收 `(Deque T)` 的**值 API** 消费该线性值，接收 `h i64` 的 **非消费辅助** 仅读写字节头部与缓冲。

| 函数 | 精确 `.anl` 签名（含效果） | 语义与失败语义 |
|---|---|---|
| `new` | `(fn new (type-params (T)) (params) (ret (Deque T)) (effects alloc))` | 创建初始容量 8、空队列；步长不受支持（如 `u16`）或分配/初始化失败返回全零哨兵；不读取未初始化槽位 |
| `len_h` | `(fn len_h (type-params (T)) (params (h i64)) (ret u64) (effects alloc))` | 校验 `valid<T>(h)` 后返回头部 `len`；无效/伪造/损坏头部返回 `0` |
| `capacity_h` | `(fn capacity_h (type-params (T)) (params (h i64)) (ret u64) (effects alloc))` | 校验后返回头部 `cap`；无效返回 `0` |
| `get_or_h` | `(fn get_or_h (type-params (T)) (params (h i64) (index u64) (fallback T)) (ret T) (effects alloc))` | 校验后若 `index < len` 按 `slot = head + index`（必要时减 `cap`）经 `load_elem<T>` 读取并返回元素；无效、损坏头部、不支持步长或 `index >= len` 返回 `fallback`，不读取元素区 |
| `pop_front_h` | `(fn pop_front_h (type-params (T)) (params (h i64) (fallback T)) (ret T) (effects alloc))` | 仅校验字节头部（不依赖过期 `Deque` 字段）；非空时读取 `head` 槽位元素，令 `new_len = len - 1`；若 `new_len == 0` 则 `new_head = 0`，否则 `new_head = (head + 1 == cap) ? 0 : head + 1`；写回头部 `head` 与 `len`（容量不变）并返回元素；无效、损坏头部、不支持步长或空队列返回 `fallback`，不写入 |
| `pop_back_h` | `(fn pop_back_h (type-params (T)) (params (h i64) (fallback T)) (ret T) (effects alloc))` | 仅校验字节头部；非空时读取物理槽位 `(head + (len - 1)) mod cap` 元素，令 `new_len = len - 1`，`new_head = (new_len == 0) ? 0 : head`；写回头部 `len`/`head`（容量不变）并返回元素；无效、损坏头部、不支持步长或空队列返回 `fallback`，不写入 |
| `set_h` | `(fn set_h (type-params (T)) (params (h i64) (index u64) (x T)) (ret bool) (effects alloc))` | 仅校验字节头部；`index < len` 时按逻辑下标写入元素并返回 `true`，不修改头部；无效、损坏头部、不支持步长或 `index >= len` 时丢弃 `x`（`drop x`）并返回 `false`，不写入且不改变缓冲 |
| `len` | `(fn len (type-params (T)) (params (v (Deque T))) (ret u64) (effects alloc))` | 取出 `(get v buf)`、`drop v` 后委托 `len_h`；与 `std.gvec` 一致，不要求 `Deque` 字段与头部一致；无效/损坏返回 `0` |
| `capacity` | `(fn capacity (type-params (T)) (params (v (Deque T))) (ret u64) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `capacity_h`；无效/损坏返回 `0` |
| `get_or` | `(fn get_or (type-params (T)) (params (v (Deque T)) (index u64) (fallback T)) (ret T) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `get_or_h`；越界/无效/损坏返回 `fallback`；`fallback` 恰好消费一次 |
| `push_back` | `(fn push_back (type-params (T)) (params (v (Deque T)) (x T)) (ret (Deque T)) (effects alloc))` | 先校验 `valid<T>(buf)` 且 `Deque` 的 `cap`/`len`/`head` 与字节头部一致；`len == cap` 时调用 `grow_h<T>`（满且 `cap == max_cap` 时扩容失败）；随后把 `x` 写入逻辑位置 `len` 的物理槽位 `(head + len) mod cap`，头部 `len` 加 1，返回更新后的 `Deque`（容量/头部按扩张后值）；无效、头部/字段不一致、不支持步长、达最大容量、扩容或写入失败时丢弃 `x` 并原样返回输入 `v`，不修改头部与缓冲（扩容半途失败按 §3.2 回滚） |
| `push_front` | `(fn push_front (type-params (T)) (params (v (Deque T)) (x T)) (ret (Deque T)) (effects alloc))` | 校验同 `push_back`；`len == cap` 时先 `grow_h<T>` 并刷新 `cap`/`len`/`head`；新头部 `new_head = (head == 0) ? cap - 1 : head - 1`，把 `x` 写入物理槽位 `new_head`，头部写入 `head = new_head`、`len = len + 1`，返回更新后的 `Deque`；失败路径同 `push_back`（丢弃 `x`、原样返回 `v`、不修改） |
| `pop_front` | `(fn pop_front (type-params (T)) (params (v (Deque T)) (fallback T)) (ret (DequePop T)) (effects alloc))` | 校验 `valid<T>(buf)` 且 `cap`/`len`/`head` 与头部一致；非空时读取 `head` 槽位元素，令 `new_len = len - 1`，`new_head = (new_len == 0) ? 0 : ((head + 1 == cap) ? 0 : head + 1)`，写回头部 `head`/`len`（容量不变），返回 `DequePop`（新 `Deque` 字段 `buf/len=new_len/cap/head=new_head` 与弹出值）；无效、头部/字段不一致、不支持步长或空队列时原样返回输入 `v` 且 `value = fallback`，不写入、不改头部 |
| `pop_back` | `(fn pop_back (type-params (T)) (params (v (Deque T)) (fallback T)) (ret (DequePop T)) (effects alloc))` | 校验同 `pop_front`；非空时读取物理槽位 `(head + (len - 1)) mod cap` 元素，令 `new_len = len - 1`，`new_head = (new_len == 0) ? 0 : head`，写回头部 `len`/`head`（容量不变），返回 `DequePop`（更新后的 `Deque` 与弹出值）；失败语义同 `pop_front`（输入 `v` 原样、`value = fallback`、不写入、不改头部） |
| `set` | `(fn set (type-params (T)) (params (v (Deque T)) (index u64) (x T)) (ret (Deque T)) (effects alloc))` | 校验 `valid<T>(buf)` 且 `cap`/`len`/`head` 与头部一致；`index < len` 时写入逻辑下标 `index` 对应槽位（头部不变）并原样返回字段；无效、头部/字段不一致、不支持步长、`index >= len` 或写入失败时丢弃 `x` 并原样返回输入 `v`，不写入缓冲 |
| `clear` | `(fn clear (type-params (T)) (params (v (Deque T))) (ret (Deque T)) (effects alloc))` | 校验 `valid<T>(buf)` 且 `cap`/`len`/`head` 与头部一致；成功时写回头部 `len = 0`、`head = 0`（容量不变），返回更新后的 `Deque`（`len=0, head=0, cap` 不变）；无效、头部/字段不一致或不支持步长时原样返回输入 `v`，不写入 |
| `free` | `(fn free (type-params (T)) (params (v (Deque T))) (ret unit) (effects alloc))` | 取出 `buf`；`valid<T>(h)` 为真时调用一次 `bytes.free(h)`，否则安全无操作；`drop v` 后返回 `unit`；不清除其他值、不重复释放 |

辅助/内部函数（同样以 `.anl` 模板定义）：

| 函数 | 精确 `.anl` 签名（含效果） | 语义 |
|---|---|---|
| `max_cap` | `(fn max_cap (params) (ret u64) (effects))` | 返回 `1048576` |
| `initial_cap` | `(fn initial_cap (params) (ret u64) (effects))` | 返回 `8` |
| `header_len` | `(fn header_len (params) (ret u64) (effects))` | 返回 `24` |
| `supported` | `(fn supported (type-params (T)) (params) (ret bool) (effects))` | `(sizeof T)` 为 1/4/8 时返回 `true`，否则 `false` |
| `slot_of` | `(fn slot_of (params (cap u64) (head u64) (index u64)) (ret u64) (effects))` | `head + index`，若 `>= cap` 则减 `cap`（调用前提 `head < cap`、`index <= cap`） |
| `elem_offset` | `(fn elem_offset (type-params (T)) (params (slot u64)) (ret u64) (effects))` | 返回 `24 + slot * (sizeof T)` |
| `valid` | `(fn valid (type-params (T)) (params (h i64)) (ret bool) (effects alloc))` | 按 §3.1 有效性规则校验；无效返回 `false` 且不修改 |
| `grow_h` | `(fn grow_h (type-params (T)) (params (h i64)) (ret bool) (effects alloc))` | 按 §3.2 扩容并线性化；成功更新头部 `cap`/`head` 返回 `true`，失败回滚返回 `false` |
| `load_elem` | `(fn load_elem (type-params (T)) (params (h i64) (off u64) (fallback T)) (ret T) (effects alloc))` | 按步长 1/4/8 选择 `bytes.*` 读取偏移 `off` 元素，越界/无效返回 `fallback` |
| `store_elem` | `(fn store_elem (type-params (T)) (params (h i64) (off u64) (value T)) (ret bool) (effects alloc))` | 按步长 1/4/8 选择 `bytes.*` 写入偏移 `off`；越界/无效返回 `false` 且不写入 |
| `invalid` | `(fn invalid (type-params (T)) (params) (ret (Deque T)) (effects))` | 构造全零哨兵 `Deque<T>` |

补充冻结规则：值 API 的字段/头部一致性要求覆盖 `cap`、`len`、`head` 三项（`push_*`/`pop_*`/`set`/`clear`）；`*_h` 辅助只依赖字节头部，镜像 `std.gvec` 的 `pop_h`/`set_h` 语义。成功路径上 `pop_*`/`push_*` 不缩容；`clear` 保留容量并把空队列规范化为 `head = 0`。任何 `u16` 等非支持步长在 `new` 得到零哨兵，其余操作均按上述 `fallback`/`0`/`false`/原样返回语义处理，不触碰元素区。

## 4. 所有权、效果与借用规则

- **消费与归还**：`Deque<T>` 与 `DequePop<T>` 是非 Copy 线性结构体。`len`/`capacity`/`get_or`/`push_back`/`push_front`/`pop_back`/`pop_front`/`set`/`clear` 接收 `(Deque T)` 并消费实参：成功时返回重构后的 `Deque<T>`，失败时原样返回输入 `v`（调用者继续拥有）；函数内部通过 `(get v buf)`/`(get v len)`/`(get v cap)`/`(get v head)` 复制标量字段后显式 `drop v`，保证每个线性值恰好移动或丢弃一次。`free` 消费 `v` 并释放有效缓冲后 `drop v`。`DequePop<T>` 的 `deque` 与 `value` 字段由调用者通过既有 `get`/`drop` 规则消费，每个字段恰好处理一次。
- **元素与 `fallback`**：`push_back`/`push_front`/`set`/`set_h` 在失败路径显式 `drop x`（支持类型为 Copy，但模板体仍按所有权规则写全）；`pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`get_or`/`get_or_h` 的 `fallback` 在失败时作为返回值消费一次，在成功时作为 `load_elem` 的默认值消费一次，不得重复使用；`pop_front`/`pop_back` 成功时 `fallback` 被 `load_elem` 消费，失败时写入 `DequePop.value`。线性元素类型不在本阶段支持范围内（见 §7），若用户以不满足步长/转换要求的类型实例化，模板体在单态化后的类型检查中按既有 `E_TYPE_INVALID` 拒绝，不会产生未消费或重复消费的合法程序。
- **效果**：所有触碰 `bytes` 的函数（`new`、全部 `*_h`、`len`、`capacity`、`get_or`、`push_back`、`push_front`、`pop_back`、`pop_front`、`set`、`clear`、`free`、`valid`、`grow_h`、`load_elem`、`store_elem`）声明 `(effects alloc)`；纯常量/算术/布局辅助（`max_cap`、`initial_cap`、`header_len`、`supported`、`slot_of`、`elem_offset`、`invalid`）声明 `(effects)`。在仅声明 `(effects)` 的函数中调用任何 gdeque 操作都应按既有 V11 规则报 `E_EFFECT_MISMATCH`。
- **无借用/引用 API（第一阶段明确范围外）**：`std.gdeque<T>` **不提供** `get_ref`/`get_mut`、`with-deque-ref` 或任何返回 `(ref ... T)` 的函数；也不提供 `each`/`fold`/回调迭代。原因：现有最小借用原语 `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut` 的布局契约固定为 `Vec` 的 16 字节头部（`cap@0`/`len@8`，元素偏移 `16 + idx*sizeof T`）且要求结构体字段为 `buf i64`/`len u64`/`cap u64`（`docs/CORE_TEXT.md:348`），而 `Deque` 使用 24 字节头部（多出 `head`）且逻辑下标可能回绕；直接复用会在 `valid` 等价检查处失败或指向错误偏移。第一阶段通过按值 `get_or`/`get_or_h` 读取、`set`/`set_h` 写入；未来若需要借用元素访问，必须作为独立设计评审（可能需要扩展 `bytes.borrow_elem.*` 的布局参数或新增最小原语），不得在本阶段偷偷放宽检查或借用不匹配布局。
- **与 4e-2 缓冲贷款/句柄别名规则的交互**：gdeque 不注册任何新的缓冲贷款，也不改变验证器对 `std.gvec` 元素引用的现有规则。正常情况下（通过 `new`/`push_*` 创建并管理自有缓冲）不存在活动贷款。若调用者从外部把 `(get d buf)` 复制出的 `i64` 句柄在活跃的 `with-vec-ref`/`get_ref`/`get_mut` 缓冲贷款期间传给 gdeque 的 `*_h` 写入辅助（`pop_front_h`/`pop_back_h`/`set_h`）或 `free` 等可能写入缓冲的函数，验证器按 4e-2 的函数级写入摘要与 `FRESH`/`ALIAS(key)`/`UNKNOWN` 来源规则继续拒绝：共享贷款下对匹配别名或未知来源句柄的写入/释放报 `E_LOAN_CONFLICT [V5]`（如 `cannot mutate alias handle while a borrowed element reference is live` / `cannot mutate buffer while a borrowed element reference is live`），独占贷款下写入一律拒绝；只读辅助 `len_h`/`capacity_h`/`get_or_h` 的摘要为只读，在共享贷款下对别名允许、在独占贷款下对别名读取拒绝（`docs/VALIDATOR.md:140`、`docs/GENERIC_CALLBACKS.md:370-384`）。本设计**不宣称**对通过结构体整体传入（而非 `i64` 实参）的别名提供新的跨结构体贷款保护；将 gdeque 建立在借用中的 `Vec` 缓冲之上不是受支持用法。`with-vec-ref` 等现有 `.anl` 形式仍只作用于 `(Vec T)`，向 `Deque<T>` 使用会按类型检查拒绝。

## 5. 阶段拆分与验收

设计阶段（本文档）**已完成**，不产生 `.anl`/C 改动，模块计数保持 51。实现阶段沿用同一验收模式：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 smoke 测试）消费同一单态化具体 Core，输出逐行一致；`emit-llvm` 输出确定且不泄漏模板形式或 `anl_mono_` 缺失；不削弱、删除或放宽任何既有测试与断言。

> 注（回调实现 D，12(f2b2)-4f，已完成）：§3 冻结规格与实现 A/B/C 行为不变；本节后续的“不提供 `each`/`fold`/回调迭代”等表述描述设计冻结时的初始范围，回调 API 随后按 [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md) §4.4 镜像已在 `std.gvec` 落地的纯回调方案追加到 `std.gdeque`：`anlang/lib/std/gdeque.anl` 追加纯 AnLang 模板 `each<T>(v (Deque T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit` 与 `fold<T, U>(v (Deque T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`（均 `(effects alloc)`、零 C 改动、无新原语、无 `unsafe`/`ptr.*`），先经 `valid<T>` 校验 `buf` 且 `Deque` 的 `cap`/`len`/`head` 与字节头部 `cap@0`/`len@8`/`head@16` 一致，有效队列按逻辑下标升序经 `slot_of`/`elem_offset<T>`/`load_elem<T>` 调用纯回调并在遍历后释放 `bytes` 句柄恰好一次（有效空队列不调用回调、`fold` 返回 `init` 并释放一次；无效/字段不一致/损坏头部/`u16` 哨兵不调用回调、不读取元素、不释放句柄、`fold` 原样返回 `init`，`fallback` 消费一次；回调必须精确匹配纯效果签名）。新增 `tests/gdeque_each_smoke.py`、`make gdeque-each-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 `u8`/`u32`/`u64` 顺序与取值、回绕/非零 `head` 队列、空/无效/字段不一致/损坏头部/伪造头部/`u16` 哨兵、回调签名/效果/返回/元数/`fallback` 类型/缺失 `(inst ...)`/消费后读取负例、`.anh` 模板往返与跨模块消费、`emit-llvm` 确定性与 `anl_mono_` 实例符号、双后端（ASan/LSan）逐行一致；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md`。模块计数保持 53；借用/引用访问器仍不在范围内。

| 阶段 | 交付物 | 边界 | 验收命令与期望成功行 |
|---|---|---|---|
| 设计（已完成） | `docs/GENERIC_CONTAINERS.md`；在 `docs/COMPILER.md` 追加链接，更新 `docs/GENERICS.md` §8 状态表“12(f2b2) 其余（设计中）”行指向本文并记录下一目标 `std.gdeque<T>` | 纯文档；不新增/修改 `.anl`、C 源码、测试、`docs/STDLIB.md` 模块列表、MCP、技能、README、Makefile 或 CI；模块计数保持 51；`anlang` 子模块无改动 | `wc -l docs/GENERIC_CONTAINERS.md`；`grep -c '^## ' docs/GENERIC_CONTAINERS.md`（≥8）；链接检查无缺失；`make -j4`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行 `consistency ok: ...`）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 51 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`git status --short` 与 `git -C anlang status --short` |
| 实现 A：模块骨架与核心值 API | 新增 `anlang/lib/std/gdeque.anl`：`Deque<T>`、辅助函数（含 `slot_of`/`elem_offset`/`valid`/`grow_h`/`load_elem`/`store_elem`/`invalid`）与 `new`/`len_h`/`capacity_h`/`get_or_h`/`len`/`capacity`/`get_or`/`push_back`/`push_front`/`free`；同步新增 `tests/gdeque_smoke.py`（覆盖 `u8`/`u32`/`u64` 的创建、初始容量/倍增与回绕、前后插入、`get_or` 命中/未命中、`*_h` 读取、无效/伪造/损坏头部与 `u16` 哨兵、`emit-llvm` 确定性与解释器/原生逐行一致）；在同一变更中完成新增模块所需的全套同步：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 新增 `## \`std.gdeque\`` 章节并保持逐字节一致、模块计数 51→52（`mcp/anlang_mcp.py` 描述与列表、仓库技能文档（`skills/anlang/SKILL.md`）、`README.md`/`README.zh-CN.md` 的 `make sync-test` 示例输出）、`Makefile` 新增 `gdeque-test: all`、`.github/workflows/ci.yml` 新增一个步骤、`scripts/check_sync.py` 必需目标加入 `gdeque-test`、`docs/AI_TOOLING.md` 新增测试说明 | 不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.gres`/旧容器 API 与既有测试断言；零 C 改动、无 `unsafe`/`ptr.*`、无新原语；仅这一步显式把模块计数从 51 变更为 52；不实现 `pop_*`/`set`/`clear`/`DequePop<T>`、迭代器或借用 API | `make -j4`；`make gdeque-test` → `gdeque smoke ok`；`make gvec-test`；`make gres-test`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` → `anlangc tests: 24 run, 0 failed, version 0.1.0` |
| 实现 B：弹出/写入/清空与非消费写入辅助 | 在 `anlang/lib/std/gdeque.anl` 追加 `DequePop<T>` 与 `pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`set`/`set_h`/`clear`；扩展 `tests/gdeque_smoke.py` 覆盖前后弹出与回绕、空/单元素弹出后 `head=0` 归零、容量边界弹出后继续插入、`set`/`set_h` 越界与类型误用负例（`E_TYPE_INVALID`）、头部/字段不一致、损坏头部与伪造句柄不改写缓冲逐字节、`clear` 保留容量且重置 `head`、`u16` 非支持步长、`emit-llvm` 确定性与双后端逐行一致；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 测试说明与 `docs/GENERICS.md` §6.2/§8 实现记录（模块计数保持 52） | 不新增模块、不改变模块计数、不新增 C 原语、不修改既有 gdeque 导出行为；不实现迭代器、回调或借用元素引用 | `make -j4`；`make gdeque-test` → `gdeque smoke ok`；`make gvec-test`；`make gres-test`；`make generics-parity-test`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` → `anlangc tests: 24 run, 0 failed, version 0.1.0` |
| 实现 C（可选，仅在后续明确批准时）：只读迭代器或收尾文档 | 若批准迭代器：在 `std.gdeque` 追加 `DequeIter<T>`（`buf/len/cap/head/idx`）与 `DequeStep<T>`（`done/value/iter`）及 `iter`/`iter_next`/`iter_remaining`/`iter_free`，按逻辑下标 `idx` 通过槽位回绕读取、消费语义与 `std.gvec` 迭代器一致，扩展 `tests/gdeque_smoke.py` 与同步文档；若不批准迭代器，本阶段合并为文档/诊断收尾（补齐 `.anh` 模板往返与跨模块 `(inst ...)` 消费断言、负例与接线核对），不新增 API | 不实现回调 `each`/`fold`、不实现借用/引用访问器、不新增 C 原语或放宽检查；模块计数保持 52 | `make -j4`；`make gdeque-test` → `gdeque smoke ok`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` → `anlangc tests: 24 run, 0 failed, version 0.1.0` |

同步清单（实现 A/B 适用，设计与实现阶段均需核对）：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 必须逐字节一致（`diff -q` rc=0）；模块计数出现在 `mcp/anlang_mcp.py:122`（51→52 的描述及 `std.gdeque` 列出）、仓库技能文档（`skills/anlang/SKILL.md`，标准库模块列表）、`README.md`/`README.zh-CN.md` 的 `make sync-test` 示例输出；`scripts/check_sync.py:39` 必需 Makefile 目标加入 `gdeque-test`；`Makefile` 新增 `gdeque-test: all`；`.github/workflows/ci.yml` 在 `gres-test` 后新增一个 `make gdeque-test` 步骤；`docs/AI_TOOLING.md:68` 附近新增 `make gdeque-test` 条目；`docs/GENERICS.md` §6.2 末条与 §8 状态表在实现后记录 `std.gdeque` 已完成（设计阶段仅更新 §8 行指向本文，不宣称实现）。`anlang` 子模块无需改动（不新增同步说明文件）；若维护者要求，可在 `anlang/docs/STDLIB.md` 章节内说明契约，仍由父仓库与子模块同步门禁保证一致。

## 6. 诊断与错误码

不新增诊断枚举（现有枚举见 `include/anlangc/diag.h:7-43`）；全部错误复用现有代码，诊断消息形态沿用现有检查/验证器输出：

| 错误情形 | 现有代码 | 期望消息形态 |
|---|---|---|
| 调用 gdeque 泛型函数省略 `(inst NAME TYPE...)` | `E_TYPE_INVALID` | `function push_back has type parameters; use (call (inst push_back T...) ...)`（`src/text/parser.c:1293`、`src/validate/check.c:1302` 等） |
| `(inst ...)` 出现在非 `call`/`fnref` 目标、裸 `(fnref ...)` 引用泛型 gdeque 函数 | `E_TYPE_INVALID` | `(inst ...) is only allowed as a call target`；`generic function ... cannot be used as a function value` |
| 类型应用元数不符（如 `(Deque)`、`(Deque u8 u64)`）或 `(inst push_back u64 u32)` 类型实参个数错误 | `E_TYPE_MISMATCH` | `type Deque expects 1 type argument, got 2`；`function push_back expects 1 type argument, got 2` |
| 实参类型与实例化不匹配（如向 `Deque<u64>` 传 `u32`，`pop` 的 `fallback` 类型错误，或向 `with-vec-ref` 使用 `Deque<T>`） | `E_TYPE_INVALID` | `call argument type mismatch`（与 `tests/gvec_smoke.py:1150-1152`、`tests/gres_smoke.py:672-674` 一致） |
| 未知类型名、未知函数名或未绑定类型参数 | `E_UNKNOWN_NAME` | `unknown type Nope in type (Deque Nope)`；`unknown function ...` |
| 在仅声明 `(effects)` 的调用者中调用 `(effects alloc)` 的 gdeque 操作 | `E_EFFECT_MISMATCH` | `operation effect is not allowed by function declaration`（V11；`src/validate/validate.c:5221-5224`） |
| 读取已移动/已消费的 `Deque`、`DequePop` 或 `fallback`/`x`（含消费后再次 `(get v buf)`） | `E_INIT_READ` | `use of moved local`；`read of uninitialized local`（`src/validate/validate.c:668-669`） |
| 存在活跃 `with-vec-ref`/`get_ref`/`get_mut` 缓冲贷款时，经别名或未知来源 `i64` 句柄调用 gdeque 写入/释放辅助（`pop_front_h`/`pop_back_h`/`set_h`/`free` 等） | `E_LOAN_CONFLICT`（`[V5]`） | `cannot mutate alias handle while a borrowed element reference is live`；`cannot mutate buffer while a borrowed element reference is live`；独占贷款下 `cannot read alias handle while an exclusive element reference is live` |
| 未来若新增 gdeque 元素引用访问器并返回帧/动态区域引用（当前冻结 API 无引用返回路径，仅预留） | `E_REGION_ESCAPE`（`[V8]`） | `reference to frame or dynamic region escapes by return`（`src/validate/validate.c:2090-2092`） |
| 运行时无效/伪造/损坏头部、`u16` 等非支持步长、越界下标、空弹出、最大容量满 | 无诊断码（正常返回值语义） | `new` 返回全零哨兵；`len_h`/`capacity_h` 返回 `0`；`get_or`/`get_or_h`/`pop_*`/`pop_*_h` 返回显式 `fallback`；`set`/`set_h`/`push_*`/`clear`/`free` 按 §3.3 返回原值/`false`/无操作；不触碰元素区、不崩溃 |

诊断要求：模板错误同时保留模板声明位置与实例化链（沿用现有泛型诊断约定，见 `docs/GENERICS.md` §7）；运行时异常输入不使用诊断或陷阱，而是通过确定返回值与哨兵表达，保持解释器与原生后端一致。

## 7. 非目标与风险

**非目标（本设计及下一实现冻结范围）**：

- 不引入 trait/impl/bounds、trait 对象、动态分派或约束求解；不改变保留语法仍以 `E_UNSUPPORTED` 拒绝的现状。
- 不引入闭包/捕获环境或方法语法；不实现 `each`/`fold` 回调迭代（gdeque 不定义回调 API）。
- 不引入隐式类型推断；保持显式 `(call (inst NAME TYPE...) ...)` 与 `.anh` 模板段契约。
- 不支持线性/非 Copy 元素、结构体逐字段序列化或除步长 1/4/8（`u8`/`u32`/`u64` 等可整数往返 Copy 标量）之外的任意 `T`；`u16` 等步长返回零哨兵/`fallback`。
- 不提供元素借用/引用访问器（无 `get_ref`/`get_mut`/`with-deque-ref`），不改变 `bytes.borrow_elem.*` 的 16 字节 `Vec` 布局契约；不提供 `iter`/回调 API（可选迭代器为单独批准的可选阶段）。
- 不新增 C 原语、不修改编译器/运行时/LLVM 后端；不使用 `unsafe`/`ptr.*`；不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.gres` 或任何旧容器 API、测试与哨兵语义。
- 不修改 `std.deque` 等旧容器，也不把旧容器改为泛型包装。
- 设计阶段不改变模块计数（保持 51）；实现阶段模块计数 51→52 是随新增 `std.gdeque` 模块、测试、文档、MCP、技能、README、Makefile、CI 与同步门禁一起进行的**显式独立步骤**，不得在其他阶段或无关变更中静默变更。
- 不把 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 的现有模块列表在设计中改动；实现新增章节后必须保持两文件逐字节一致。

**风险与缓解**：

1. **回绕/线性化偏移错误**：头部 24 字节、`head` 回绕与三段 `copy_within` 的源/目标区间容易在满容量、单元素、`head = 0`/`head = cap - 1` 等边界出错。缓解：冻结槽位公式与 `cap` 为 2 的幂的有效性规则，`grow_h` 三次 `copy_within` 使用互不重叠区间并在失败时 `truncate` 回滚；测试覆盖 `u8`/`u32`/`u64`、跨多个容量阈值、前后交替插入/弹出与缓冲逐字节断言，解释器与原生 ASan/LSan 逐行对照。
2. **与现有 4e-2 借用/别名规则的交互**：gdeque 不提供元素引用，但伪造/别名句柄传给 `*_h` 写入辅助仍可能触发贷款冲突；反之，结构体整体传参的别名不在现有跨调用摘要覆盖范围内。缓解：明确不支持在活跃 `Vec` 元素借用上构造 gdeque；只读辅助保持摘要只读，写入辅助如实由摘要标记；文档不宣称不存在的保护；负例覆盖 `E_LOAN_CONFLICT`。
3. **元素类型边界误解**：仅检查 `sizeof T ∈ {1,4,8}` 并不意味着任意 8 字节结构体都可用（`load_elem`/`store_elem` 使用整数转换分支），可能产生“看似支持但实例化被类型检查拒绝”的困惑。缓解：文档冻结 Copy 标量范围；负例覆盖 `u16` 哨兵与错误实例化类型（`E_TYPE_INVALID`）；不引入 trait 前不宣称任意 `T`。
4. **失败路径部分修改**：扩容涉及 `reserve`/`set_len`/多次 `copy_within` 与头部写入，OOM 或写入失败可能留下中间状态。缓解：`valid<T>` 前置校验拒绝无效/损坏输入且不写入；`reserve`/`set_len` 失败时头部不变；后续失败按 §3.2 尝试 `truncate` 回滚；成功路径更新头部最后执行；测试断言失败路径缓冲逐字节不变（对无效/越界/空输入）。
5. **模块计数与文档同步遗漏**：新增模块必须同步 51→52 及全部文档/MCP/技能/README/CI/scripts 门禁，遗漏会导致 `make sync-test`、`make mcp-test` 或 `diff -q docs/STDLIB.md anlang/docs/STDLIB.md` 失败。缓解：实现 A 作为单一完整变更执行 §5 同步清单；以 `make consistency-test`、`make sync-test`、`make mcp-test`、`diff -q` 与全量测试作为硬门禁；`anlang` 子模块保持零改动并在提交说明中明确。
6. **双后端分歧**：`bytes.copy_within`/`set_len`/`load_*`/`store_*` 在解释器与 LLVM 后端的边界/填充语义必须一致。缓解：仅使用 `docs/CORE_TEXT.md` 已记录的既有原语；`tests/gdeque_smoke.py` 固定解释器与原生输出逐行一致并运行 ASan/LSan；`emit-llvm` 断言确定性与实例符号存在；不针对某一后端写特例。

## 8. 参考

- [GENERICS.md](GENERICS.md)：阶段 12(a) 设计、显式 `(inst ...)`、单态化与 `.anh`/缓存、§6.2 第一批泛型容器、§8 状态表与剩余 12(f2b2) 计划。
- [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)：12(f2b2) 第 4 部分 `each`/`fold`、函数类型中的类型参数、`get_ref`/`get_mut` 与 4e-2 缓冲贷款/`i64` 句柄来源与别名规则（§4.5.3）。
- [CORE_TEXT.md](CORE_TEXT.md)：`bytes.*` 缓冲原语（`get_u8`/`set_u8`、`load_*_le`/`store_*_le`、`copy_within`、`truncate`、`reserve`、`set_len` 与 `bytes.new`/`len`/`free` 语义）及 `bytes.borrow_elem.*` 布局限制。
- [STDLIB.md](STDLIB.md)：现有 `std.deque`、`std.bitset`、`std.pq`、`std.strmap`、`std.vec64`、`std.gvec`、`std.gopt`、`std.gpair`、`std.gres` 契约；`anlang/docs/STDLIB.md` 为需保持逐字节一致的同步副本。
- [AI_TOOLING.md](AI_TOOLING.md)：测试目标与 `make gdeque-test` 的文档同步位置。
- [VALIDATOR.md](VALIDATOR.md)：线性/Copy 所有权、效果检查、`sizeof`/`alignof` 与 4e-2 缓冲贷款/句柄来源规则。
- [COMPILER.md](COMPILER.md)：流水线、泛型模板 `.anh` 与增量缓存。
- `anlang/lib/std/gvec.anl`、`anlang/lib/std/deque.anl`、`anlang/lib/std/gopt.anl`、`anlang/lib/std/gpair.anl`、`anlang/lib/std/gres.anl`：现有实现参照；已实现路径 `anlang/lib/std/gdeque.anl`、`tests/gdeque_smoke.py` 与同步目标 `anlang/docs/STDLIB.md`。
