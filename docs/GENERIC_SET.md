# 泛型哈希集合 `std.gset<K>` 设计 v0.1

- 状态：v1 已实现（gap plan 第 12 项 12(f2b2) 其余通用容器；实现 A/B/C/D 与 `tests/gset_smoke.py`、`tests/gset_each_smoke.py` 已落地，D 为纯回调 `each`/`fold`）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项 12(f2b2) 其余部分
- 依赖：[编译器设计](COMPILER.md)、[泛型、单态化与最小 trait 设计](GENERICS.md)、[泛型哈希映射 `std.gmap<K, V>` 设计](GENERIC_MAP.md)、[泛型优先队列 `std.gpq<T>` 设计](GENERIC_PQ.md)、[泛型字符串键映射 `std.gstrmap<V>` 设计](GENERIC_STRMAP.md)、[后续泛型容器设计与 `std.gdeque` 冻结规格](GENERIC_CONTAINERS.md)、[泛型回调迭代与借用元素访问设计](GENERIC_CALLBACKS.md)、[标准库文档](STDLIB.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[一等函数值设计](FUNCTION_VALUES.md)
- 实现入口（已落地）：`anlang/lib/std/gset.anl`、`tests/gset_smoke.py`、`tests/gset_each_smoke.py`、`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`README.md`、`README.zh-CN.md`、`docs/GENERICS.md`、`docs/GENERIC_CONTAINERS.md`

本文原为纯设计规格，实现 A/B/C/D 已落地：`std.gset` 作为标准库模块由 `make gset-test`（`tests/gset_smoke.py`）覆盖，实现 D 的纯回调 `each<K>`/`fold<K, A>` 由 `make gmap-each-test`（`tests/gset_each_smoke.py`，raw 标记 `GSET_EACH_OK`）覆盖，`docs/STDLIB.md`/`anlang/docs/STDLIB.md` 已同步且模块计数随当前标准库更新（当前为 64 个模块）。文中下列接口、布局与测试要求保留为冻结规格。

## 1. 状态、范围与术语

本设计对应 12(f2b2) 其余通用容器中的 `std.gset<K>`：在已冻结并完整实现的 `std.gmap<K, V>`（`docs/GENERIC_MAP.md`，实现 A/B/C 完成，见其 §9 状态表）之后，提供“任意步长 1/4/8 的 Copy 标量键 `K` + 显式纯哈希/相等函数值”的线性开放寻址集合。范围为**设计冻结**：定义模块名、结构体与字节头部/槽位布局、哈希/相等函数值契约、`mix64` 与有界线性探测、负载/墓碑/重排策略、API 签名与效果、所有权与失败语义、诊断复用、测试验收、阶段拆分、同步清单与风险；不涉及任何代码落地。

明确约束：
- 不依赖 trait/bounds、类型推断、闭包、动态分派或函数类型区域参数；不使用 `unsafe`/`ptr.*`，不新增 C 原语，不修改编译器/运行时/LLVM 后端；不新增诊断枚举。
- 实现 A 引入 `std.gset` 时模块计数 55→56；当前标准库模块计数为 64（`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 已同步）。
- 不改动 `std.gmap`、`std.strmap`、`std.gstrmap`、`std.gpq`、`std.gvec`、`std.gdeque`、`std.mem` 等既有模块及其测试；不修改 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（两者当前逐字节一致，设计阶段保持未触碰）。
- 已落地依赖（均已存在于当前工作树）：`std.gmap<K, V>` 在 `anlang/lib/std/gmap.anl` 中已实现并验证显式纯函数值 `hash (fn (params K) (ret u64) (effects))` 与 `eq (fn (params K K) (ret bool) (effects))`（`:20-26`、`:580-638`、`:714-984`）、`mix64`/`probe_start`（`:122-135`）、64 字节头部/32 字节槽位与 `valid_header`/`valid`（`:137-204`）、步长 1/4/8 键值读写（`:206-280`）、70% 负载增长与同容量墓碑压缩（`:394-499`、`:801-855`）、线性结构体值 API 与 `*_h` 非消费辅助；`std.gpq<T>` 已验证纯比较器函数值跨模块 `(fnref (inst ...))` 传递与效果检查。`std.gset<K>` 复用同一纯 AnLang 模板路径，零 C 改动。

本文使用以下术语：
- **线性结构体（linear struct）**：`GSet<K>`、`GSetInsert<K>`、`GSetRemove<K>` 均为非 Copy 线性结构体，字段全为 Copy 标量或嵌套线性结构体；每个值在所有路径上恰好移动或丢弃一次。
- **`*_h` 非消费辅助**：以 Copy 标量 `h i64`（`bytes` 缓冲句柄）为参数、只依据字节头部/槽位操作而不消费 `GSet<K>` 的辅助（`len_h`/`capacity_h`/`contains_h`），镜像 `std.gmap`/`std.gpq` 的 `*_h` 风格。
- **哨兵（sentinel）**：`buf = 0, len = 0, cap = 0, stride = 0, flags = 0` 的全零 `GSet<K>`，表示创建失败或键步长不受支持。
- **显式纯哈希/相等函数值**：每次依赖哈希的操作显式传入的纯静态函数值 `hash (fn (params K) (ret u64) (effects))` 与 `eq (fn (params K K) (ret bool) (effects))`；不存入集合或字节头部，不接受闭包/捕获环境/带效果函数。**该契约逐字沿用 [GENERIC_MAP.md](GENERIC_MAP.md) §4 的冻结键契约**。
- **墓碑（tombstone）**：删除条目后槽位状态置为 `2` 的标记；查找跳过墓碑，插入可复用首个墓碑，`rehash`/`clear` 清理墓碑。状态 `0` 为空槽、`1` 为存活条目。
- **探测序列（probe sequence）**：从 `probe_start(mix64(hash(key)), cap)` 开始、按 `(slot + 1) & (cap - 1)` 线性递增的最多 `cap` 个槽位次序；循环有界，不允许无限探测。
- **键步长（key stride）**：单态化后折叠的 `(sizeof K)`，取值 `1`/`4`/`8`；记录在头部偏移 32 的 `stride` 与结构体字段中。

### 1.1 冻结设计决策：独立开放寻址布局（不包装 `GMap<K, u8>`）

**决定：`std.gset<K>` 采用独立、专用的纯 AnLang 开放寻址布局，不把 `GMap<K, u8>` 包装为集合。** 理由与放弃包装方案的原因如下：

- 包装方案（`GSet<K>` 内嵌 `GMap<K, u8>`，或镜像其字段并调用 `std.gmap` 的 `put`/`remove`/`clear`）在堆分配上确实不需要额外分配（集合值本身不新增堆块），也能复用 gmap 已验证的线性结构体、`*_h` 与哨兵语义；但它在语义与成本上都不够干净：（1）gmap 的 32 字节槽位中 `value@16` 与 `reserved@24` 对集合恒为浪费，集合每槽只需 `state@0` + `key@8` 共 16 字节，独立布局把最大容量常驻内存从 `64 + 1048576 * 32 = 33554496` 字节（约 32 MiB）减半到 `48 + 1048576 * 16 = 16777264` 字节（约 16 MiB）；（2）包装会继承 gmap 的魔数 `7452720092032270337`，使同一个句柄按 `GMap<K, u8>` 与 `GSet<K>` 都可判为合法，无法用魔数区分误用，也无法在不改变 gmap 契约的前提下加入集合自己的不变量；（3）包装的模板体将调用导入的 `std.gmap` 泛型模板，使 `std.gset` 的 `.anh` 模板段与实例缓存哈希耦合到 gmap 模板体，gmap 模板体任何变化都会触发 gset 实例缓存失效；（4）`GMapPut<K, u8>` 的 `old u8` 是集合不需要的哨兵载荷，`insert` 的 `inserted`/`ok` 语义需要逐路径翻译并丢弃哑值，且 `rehash`/`clear` 需在嵌套结构体字段间往返解包，线性结构体字段快照一致性检查更易出错。
- 独立布局保留与[GENERIC_MAP.md](GENERIC_MAP.md) §4 完全一致的显式纯 `hash`/`eq` 契约、相同的 `mix64`/`probe_start`/有界线性探测、相同的初始容量 8、最大容量 1048576、2 的幂容量、70% 负载扩容与同容量墓碑压缩策略、相同的哨兵/无效头部逐字节不变规则；同时使用**不同的魔数 `7454413357118914561`（`0x6773657400000001`）**与更紧凑的 48 字节头部、16 字节槽位。除共享冻结契约外，`std.gset` 不导入 `std.gmap`，其 `.anh` 模板与缓存独立确定，gmap 模板体变化不影响 gset 缓存键。这是本次冻结的唯一布局选择。

## 2. 现状与动机

### 2.1 现有容器与已验证契约

- **`std.gmap<K, V>`**（`docs/STDLIB.md:523`，`anlang/lib/std/gmap.anl`，1270 行，实现 A/B/C 完成）：线性结构体 `GMap<K, V>`/`GMapPut<K, V>`/`GMapRemove<K, V>`（`:49-70`）、常量 `max_cap = 1048576`（`:72-75`）、`initial_cap = 8`（`:77-80`）、`header_len = 64`（`:82-85`）、`slot_size = 32`（`:87-90`）、`magic = 7452720092032270337`（`:92-95`）、`slot_off`（`:97-100`）、`supported_k`/`supported_v`（`:102-120`）、`mix64`/`probe_start`（`:122-135`）、`valid_header`/`valid`（`:137-204`）、`load_key`/`store_key`/`load_val`/`store_val`（`:206-280`）、`invalid`（`:282-293`）、私有探测/槽写入 `find_slot`/`find_insert_slot`/`store_slot`（`:295-392`）、私有 `rehash_buf`（`:394-499`）、`new`（`:501-544`）、`len_h`/`capacity_h`/`len`/`capacity`（`:546-578`）、`contains_h`/`contains`（`:580-638`）、`get_or_h`/`get_or`（`:640-712`）、`put`（`:714-984`）、`remove`（`:986-1127`）、`clear`（`:1129-1193`）、`rehash`（`:1195-1258`）、`free`（`:1260-1270`）。其 `put` 在 `(len + tombs) * 10 >= cap * 7` 时按存活比例倍增扩容或同容量重排压缩墓碑（`:801-855`），`remove` 仅置墓碑并饱和维护 `len`/`tombs`（`:1065-1127`），`rehash` 保留不调用的 `eq` 参数（`:1195-1258`）。`docs/GENERIC_MAP.md:141-165` 冻结 `hash`/`eq` 契约，`:183` 冻结线性探测，`:324-331` 记录阶段 A/B/C 全部完成。
- **`std.gpq<T>`**（`docs/STDLIB.md:503`，`anlang/lib/std/gpq.anl`）：线性结构体 + `*_h` 非消费辅助、显式纯函数值比较器、纯调用者效果检查与双后端/`.anh` 测试范本；其只读 `valid<T>`、`load_elem`/`store_elem` 按步长 1/4/8 分支与哨兵语义为 gset 提供同级风格参照。
- **`std.gstrmap<V>`**（`docs/STDLIB.md:486`，`anlang/lib/std/gstrmap.anl`）：固定字符串键 + 泛型 Copy 标量值；其 70% 负载扩容、同容量墓碑压缩与键契约文档风格为同批容器参考。
- **已知缺口**：`docs/GENERIC_CONTAINERS.md:61` 记录 `std.gset<K>` 为“设计后置”，阻塞点为“依赖 `gmap` 先冻结键契约；否则只能退化为位集或固定键特化”；该前置条件已由 gmap 的键契约冻结与实现 A/B/C 满足（`docs/GENERIC_MAP.md:141-165`、`:324-331`）。`docs/GENERIC_MAP.md:344` 明确将 `std.gset<K>` 排除在 gmap 非目标之外，因此 gset 需要自己的冻结规格文档。当前不存在通用的 Copy 标量键集合模块；`std.set` 等专用容器不可按任意步长 1/4/8 键单态化，也没有显式纯哈希/相等契约。

### 2.2 为什么需要 `std.gset<K>`（在 `std.gmap<K, V>` 之后）

`std.gmap<K, V>` 已覆盖任意步长 1/4/8 的 Copy 标量键与值映射，但集合语义（成员判断、插入去重、删除、清空、按需重排）若用 `GMap<K, u8>` 手工模拟，调用者必须：为每个键携带哑值 `u8`、理解 `GMapPut.old`/`had` 到“是否新插入”的翻译、承担每槽 32 字节而非 16 字节的内存开销、并接受与通用映射相同的魔数无法区分集合句柄。`std.gset<K>` 直接冻结集合专用 API：`insert` 返回 `GSetInsert<K>`（`ok`/`inserted`）、`remove` 返回 `GSetRemove<K>`（`ok`/`removed`）、`contains`/`contains_h` 只返回 `bool`，没有值字段、`get_or`/`fallback` 或 `GMapPut.old` 哨兵；底层采用 48 字节头部与 16 字节槽位，最大容量常驻内存约 16 MiB（gmap 约 32 MiB）。它补齐 12(f2b2) 通用容器清单的最后一项设计，且完全复用 `std.gmap`/`std.gpq` 已验证的显式纯函数值传递、`.anh` 模板、实例缓存、效果检查与双后端管线，零 C 改动、无 `unsafe`/`ptr.*`、无闭包/动态分派/新语言能力。

候选契约对比（与 [GENERIC_MAP.md](GENERIC_MAP.md) §2.2 结论一致，冻结为“显式纯函数值 + `eq` 权威、`hash` 必须与 `eq` 一致”）：

| 方案 | 可表达能力 | 当前语言依赖/阻塞 | 结论 |
|---|---|---|---|
| trait/bounds 门禁（如 `K: Eq + Hash`） | 编译期约束与静态解析 | 语言无 trait/impl/bounds，保留语法以 `E_UNSUPPORTED` 拒绝（[GENERICS.md](GENERICS.md) §3.4）；需等待阶段 2 语言扩展 | 不采用（仅作为未来可叠加的约束形式记录） |
| 回调闭包捕获状态 | 用户可捕获自定义哈希/相等环境 | 无闭包/捕获环境；函数类型不能携带区域参数；自定义状态须经全局或显式参数回传，不安全或不支持 | 不采用 |
| **显式纯函数值（本设计，沿用 gmap 契约）** | 每个集合操作显式传 `hash`/`eq` 两个 Copy 函数值；支持任意步长 1/4/8 的 Copy 标量 `K`（自定义相等、弱/强哈希均可） | 只需已落地的 `std.gmap`/`std.gpq` 同款纯函数值与 `(fnref (inst ...))` 机制；调用成本为每操作两个函数值实参；要求调用者保证 `eq` 等价关系与 `hash` 一致 | **采用（冻结）** |
| 固定 FNV-1a 字节哈希 + 内建字节相等 | 无需回调即可对任意标量 `K` 做字节哈希/比较 | 无法表达自定义键相等（如忽略符号位/归一化/不同编码等价）；用户无法替换弱哈希或提供更均匀哈希；与“任意 `K` 语义”契约冲突 | 不采用 |
| 包装 `GMap<K, u8>` 复用 gmap 实现 | 零新哈希/探测实现，自动继承 gmap 契约 | 槽位与内存翻倍（32B/槽、约 32 MiB 上限）、继承 gmap 魔数无法区分句柄、`.anh` 模板体与实例缓存耦合 gmap、哑值/结果字段翻译复杂 | 不采用（见 §1.1） |

冻结规则与 gmap 完全一致：`eq` 是键相等的**权威**判定；`hash` 只用于定位探测起点，调用者必须满足前置条件“`eq(a, b) == true` 蕴含 `hash(a) == hash(b)`”（且 `eq` 为自反、对称、传递的等价关系）。若违反该前置条件，实现不保证能找到已插入条目或可能插入逻辑重复键，但**永不挂起、永不越界**：所有探测循环严格以 `cap` 步为上限；遍历完 `cap` 个槽位仍无空槽/匹配即返回未找到（`contains`/`contains_h` 返回 `false`）、缺失删除（`remove` 返回 `ok=true, removed=false`）或无可用槽的插入失败（`insert` 返回 `ok=false, inserted=false` 且不写入）；槽位状态非 `0/1/2` 的损坏槽在查找/插入中按“不可匹配的占用屏障”跳过，仍受 `cap` 步上限约束。

## 3. 类型、头部布局与有效性

### 3.1 线性结构体（冻结）

```text
(type struct GSet
  (type-params (K))
  (field buf i64)
  (field len u64)
  (field cap u64)
  (field stride u32)
  (field flags u32))

(type struct GSetInsert
  (type-params (K))
  (field set (GSet K))
  (field ok bool)
  (field inserted bool))

(type struct GSetRemove
  (type-params (K))
  (field set (GSet K))
  (field ok bool)
  (field removed bool))
```

`GSet<K>`、`GSetInsert<K>`、`GSetRemove<K>` 均为非 Copy 线性结构体。`GSet<K>` 的 `buf`/`len`/`cap`/`stride`/`flags` 是字节头部对应字段的快照，值 API（`contains`/`insert`/`remove`/`clear`/`rehash`）要求这些字段与字节头部一致；`tombs` 只保存在头部，不在结构体中镜像。`GSetInsert<K>` / `GSetRemove<K>` 分别携带更新后的集合与结果：`ok` 区分“操作正常完成”与“无效/格式不匹配/满容量等失败”，`inserted` 表示本次是否新插入键（已存在键为 `false` 且不新增槽），`removed` 表示是否命中并删除键；失败路径 `inserted`/`removed` 均为 `false`。

### 3.2 48 字节头部与 16 字节槽位（单个 `bytes` 缓冲，冻结）

| 字节偏移 | 内容 | 说明 |
|---|---|---|
| 0 | `magic u64`（小端） | 固定魔数 `7454413357118914561`（`0x6773657400000001`），与 `std.gmap` 的 `7452720092032270337`、`std.strmap`/`std.gstrmap` 魔数区分 |
| 8 | `cap u64`（小端） | 槽位总数；2 的幂，`8 <= cap <= 1048576`，初始为 8 |
| 16 | `len u64`（小端） | 存活条目数，`0 <= len <= cap` |
| 24 | `tombs u64`（小端） | 墓碑数，`0 <= tombs <= cap`，且 `len + tombs <= cap` |
| 32 | `stride u32`（小端） | 键步长，必须等于 `(sizeof K)`（1/4/8） |
| 36 | `flags u32`（小端） | 保留标志，必须为 0 |
| 40 | `reserved u64`（小端） | 保留，必须为 0 |
| 48 起 | `cap` 个 16 字节槽位 | 槽位 `i` 起始偏移 `48 + i * 16`；总字节长度恰为 `48 + cap * 16` |

每个槽位固定 16 字节（相对槽起始）：

| 槽内偏移 | 字段 | 说明 |
|---|---|---|
| 0 | `state u32`（小端） | `0` 空槽、`1` 存活、`2` 墓碑；槽内偏移 `4..7` 保留并始终为 0 |
| 8 | `key` 8 字节字段 | 低 `stride` 字节存键值，其余高位字节始终为 0 |
| 16 | 下一槽起始 | 槽宽 16 字节，无值字段、无额外保留字 |

- **常量**：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 48`、`slot_size() = 16`、`magic() = 7454413357118914561`；`slot_off(i) = 48 + i * 16`（纯算术，`0 <= i < cap`）。最大字节数 `48 + 1048576 * 16 = 16777264`（约 16 MiB），初始分配 `48 + 8 * 16 = 176` 字节。
- **零填充不变量**：`new` 分配 `48 + 8 * 16 = 176` 字节后以 `bytes.set_len(h, 176)` 清零全缓冲；之后所有键写入只经 `store_key` 写低 `stride` 字节，槽位状态只写偏移 0 的 `u32`，槽内偏移 4..7 的保留字节与键字段高位字节保持 0。`rehash` 原样复制槽的 8 字节键字段（高位恒 0），新缓冲由 `set_len` 清零；`clear` 依赖 `set_len(0)` 后 `set_len(total)` 的零填充语义清零全部槽位（`docs/CORE_TEXT.md:337`）。
- **有效性规则（`valid_header(h)`，非泛型，只读头部）**：依次检查 `h > 0`；`blen = bytes.len(h)` 满足 `blen >= 48`；`magic@0 == magic()`；`cap@8` 满足 `8 <= cap <= 1048576` 且 `(cap & (cap - 1)) == 0`；`blen == 48 + cap * 16`；`len@16 <= cap`；`tombs@24 <= cap`；`len + tombs <= cap`；`stride@32 ∈ {1,4,8}`；`flags@36 == 0`；`reserved@40 == 0`。任一条件不满足即无效。
- **泛型有效性 `valid<K>(h)`**：`supported<K>()` 为真（`(sizeof K)` ∈ {1,4,8}；先短路，不调用任何 `bytes.*`），且 `valid_header(h)` 为真，且头部件 `stride == (sizeof K)`。`valid_header` 与 `valid<K>` 均只读取偏移 `0..47` 的头部，**不读写槽位、不修改头部或缓冲、不释放句柄**。
- **哨兵/零句柄**：`buf <= 0`（含 0 与负值）一律无效；`new<K>()` 在步长不受支持或分配/初始化失败时返回全零哨兵 `GSet<K>{buf=0,len=0,cap=0,stride=0,flags=0}`，哨兵不释放、不进入槽位读写路径。
- **字段/头部一致性（值 API 前置检查）**：`contains`/`insert`/`remove`/`clear`/`rehash` 在调用 `valid<K>(buf)` 为真后，还要求头部 `len@16 == v.len`、`cap@8 == v.cap`、`stride@32 == v.stride`、`flags@36 == v.flags`；任一不一致按无效处理，不调用 `hash`/`eq`、不读写槽位、不改写字节。`len`/`capacity` 直接委托 `*_h`（不要求字段一致），`free` 只要求 `valid<K>(buf)` 为真。

### 3.3 步长读写辅助（冻结）

- `load_key<K>(h, off) -> K`：按单态化折叠的 `(sizeof K)` 选择 `bytes.get_u8`（步长 1，缺省 0）、`bytes.load_u32_le`（步长 4，缺省 0）、`bytes.load_u64_le`（步长 8，缺省 0），再把结果 `cast wrap K`；越界或无效句柄由底层返回缺省 0。
- `store_key<K>(h, off, value) -> bool`：按步长选择 `bytes.set_u8(h, off, cast wrap u32 value)`、`bytes.store_u32_le(h, off, cast wrap u32 value)`、`bytes.store_u64_le(h, off, cast wrap u64 value)`；越界/无效返回 `false` 且不写入。键字段始终在偏移 `slot_off(slot) + 8`。
- 所有键读写仅在 `valid<K>` 与字段一致性检查通过、且偏移经 `slot_off` 与 `0 <= slot < cap` 证明位于 `[0, 48 + cap * 16)` 内后调用；不引入新原语。

### 3.4 失败返回约定（按 API 冻结）

| 情形 | 返回值 |
|---|---|
| `new<K>()` 步长不支持或分配/初始化失败 | 全零 `GSet<K>` 哨兵；已分配缓冲按需 `bytes.free`，不留半成品 |
| `len_h`/`capacity_h`/`len`/`capacity` 遇无效/损坏头部或字段不匹配 | `0` |
| `contains`/`contains_h` 遇无效/损坏头部、`K` 步长不支持、字段不匹配或键不存在 | `false`；不调用 `hash`/`eq`（无效/不匹配路径）或仅按 §4 调用 |
| `insert` 遇无效/损坏头部、字段不匹配、步长不支持、`cap == max_cap` 且存活比例达到 70% 或重排/写入失败 | `GSetInsert{set=输入集合原样, ok=false, inserted=false}`；无效/不匹配/最大容量满路径字节逐字节不变；键恰好消费一次 |
| `insert` 命中已存在键 | 不新增槽、不改 `len`/`tombs`/键/状态，返回 `GSetInsert{set=语义不变, ok=true, inserted=false}` |
| `insert` 新插入键 | 写入键与状态 `1`、`len` 加 1（复用墓碑时 `tombs` 减 1），返回 `GSetInsert{set=更新后的集合, ok=true, inserted=true}` |
| `remove` 遇无效/损坏头部、字段不匹配或步长不支持 | `GSetRemove{set=输入集合原样, ok=false, removed=false}`；不写头部/槽位 |
| `remove` 命中缺失键 | `GSetRemove{set=输入集合原样字段, ok=true, removed=false}`；不写头部/槽位 |
| `remove` 命中存在键 | 槽状态置墓碑、`len` 饱和减 1、`tombs` 加 1，返回 `GSetRemove{set=更新后的集合, ok=true, removed=true}`；不缩容 |
| `clear` 遇无效/损坏头部或字段不匹配 | 原样返回输入 `v`，不写头部/槽位 |
| `rehash` 遇无效/损坏头部、字段不匹配、非法 `new_cap` 或重排失败 | 原样返回输入 `v`；旧头部与槽位逐字节不变 |
| `free` 遇无效句柄 | 不调用 `bytes.free`，安全无操作；有效时恰好释放一次 |
| 不支持的 `u16` 等步长 | `new` 返回全零哨兵；其余操作经 `valid<K>` 返回上述 `0`/`false`/原输入语义，不触碰槽位 |

## 4. 哈希/相等函数值契约

### 4.1 冻结类型与语义

哈希与相等参数类型逐字沿用 [GENERIC_MAP.md](GENERIC_MAP.md) §4.1：

```text
hash : (fn (params K) (ret u64) (effects))
eq   : (fn (params K K) (ret bool) (effects))
```

- `hash` 必须是纯的确定性函数：对同一 `K` 值返回相同 `u64`；`hash` 值经 `mix64` 混合后才用于定位（§4.3）。
- `eq` 必须是纯的等价关系：自反、对称、传递；`(eq a b)` 为真表示 `a` 与 `b` 是同一键。查找/插入/删除时调用形式冻结为 `(call.fn eq stored_key query_key)`（先已存键、后查询键），依赖 `eq` 对称。
- **前置条件**：对所有键 `a`、`b`，`eq(a, b)` 为真必须蕴含 `hash(a) == hash(b)`；`eq` 是权威判定，`hash` 允许碰撞（不同键可返回同一哈希，由探测与 `eq` 区分）。违反前置条件时的确定行为见 §2.2：探测严格有界 `cap` 步、不挂起、不越界、不破坏缓冲完整性的前提下可能返回未找到/false/失败。
- 函数值都是 Copy 静态函数引用（`(fnref NAME)` 或 `(fnref (inst NAME T...))`），不是闭包、不捕获环境、不存入集合或字节头部、不跨调用保存；无释放义务，任何路径不得 `drop`/`const`/`cast` 函数值。
- 每个哈希依赖操作（`contains`/`contains_h`/`insert`/`remove`/`rehash`）都显式接收 `hash` 与 `eq`，使签名一致、在调用点完成类型/效果检查；`rehash` 也保留 `eq` 参数但不调用 `eq`（§5.2 说明）。
- **为什么不用 trait/闭包**：当前语言没有 trait/impl/bounds、闭包或动态分派（`docs/GENERICS.md` §3.4；`docs/GENERIC_CONTAINERS.md:55`）。函数类型引用外层类型参数、`(fnref (inst NAME TYPE...))` 单态化与纯效果函数值调用已在 `std.gpq`/`std.gmap` 落地（`anlang/lib/std/gpq.anl:167-180`、`anlang/lib/std/gmap.anl:580-638`）并可验证；显式纯函数值参数无需新语言能力、无运行时分派、无效果多态，也不把函数值放进动态容器。若未来引入 trait/效果扩展，可在不破坏本 API 的前提下追加约束变体。

### 4.2 调用次数与纯净性

- 无效/损坏头部、步长不支持或值 API 字段不一致时：不调用 `hash`、不调用 `eq`、不读取槽位、不写入任何字节。
- `contains`/`contains_h`/`remove`：校验通过后调用 `hash(key)` **恰好一次**；`insert` 在不触发重排时调用 `hash(key)` 恰好一次，触发重排时额外由重排对每个旧存活槽调用一次 `hash`（新表插入自身再调用一次 `hash(new_key)`）；`rehash` 对每个旧存活槽（`state == 1`）调用一次 `hash`，空集合零次。
- `eq` 仅在读到槽位状态 `state == 1` 时调用，参数为 `(load_key 得到的已存键, 查询键)`；`state == 0`（空槽）、`state == 2`（墓碑）与未知状态都不调用 `eq`，也不调用 `hash` 之外的操作。单次操作中展开到槽位后每次最多对 `cap` 个槽位调用 `eq`（线性探测上限）。
- `hash`/`eq` 必须精确匹配 `(effects)` 纯签名；带 `io`/`alloc`/`abort`/`task` 效果、参数个数/类型或返回类型不符的函数值在调用点被类型/效果检查拒绝（诊断见 §7）。因为两者为纯函数，任意提前停止或失败路径都没有未清理副作用。

### 4.3 冻结的位混合与线性探测

所有算术均为 `u64` 回绕模 `2^64`（与 `std.gmap.mix64`/`std.gstrmap.hash_of` 同一组常量与操作，`anlang/lib/std/gmap.anl:122-130`、`anlang/lib/std/gstrmap.anl:247-251`），跨解释器与原生后端必须逐位一致：

```text
mix64(x u64) -> u64:
  x1 = bxor x (shr x 33)
  x2 = mul x1 (const u64 18397679294719823053)   # 0xff51afd7ed558ccd
  x3 = bxor x2 (shr x2 33)
  x4 = mul x3 (const u64 14181476777654086739)   # 0xc4ceb9fe1a85ec53
  x5 = bxor x4 (shr x4 33)
  return x5

probe_start(hv u64, cap u64) -> u64 = band (mix64 hv) (sub cap 1)   # cap 为 2 的幂
probe_step(slot u64, cap u64) -> u64 = band (add slot 1) (sub cap 1)
```

探测冻结为**线性探测**：从 `slot = probe_start(hash(key), cap)` 开始，最多迭代 `cap` 次，每次未命中后 `slot = probe_step(slot, cap)`；循环次数用独立计数器 `i` 计到 `cap`，即使伪造头部下 `slot` 重复也必在 `cap` 步后终止。查找终止规则：`state == 0` 立即未找到；`state == 1` 且 `eq(stored, key)` 为真立即命中；其余（`state == 2`、未知状态、或 `state == 1` 但 `eq` 为假）继续探测；走完 `cap` 步返回未找到（以 `cap` 为哨兵槽下标）。插入搜索规则：记录探测路径上、遇到首个空槽前出现的**首个墓碑槽**；遇到 `state == 0` 时优先返回已记录的首个墓碑，否则返回该空槽；若走完 `cap` 步未遇空槽，则存在墓碑时返回首个墓碑，否则返回 `cap` 表示无空间；未知状态按占用屏障跳过且不调用 `eq`。以上规则保证任意用户 `hash`/`eq`（包括恒等碰撞、恒假 `eq`、不一致哈希）下每次操作都有 `O(cap)` 上界且不会死循环。

## 5. 布局、负载与重排算法

所有下标 0 基，槽位偏移 `slot_off(i) = 48 + i * 16`，键偏移 `slot_off(i) + 8`，状态偏移 `slot_off(i) + 0`；所有 `bytes` 存取仅在 `valid<K>` 与字段一致性检查通过后发生，合法头部下偏移均由 `slot_off` 与 `i < cap` 证明位于缓冲内，`bytes.store_*` 成功。

### 5.1 `insert<K>` 与增长/墓碑策略

前置：取出结构体字段并检查 `valid<K>(h)` 与 §3.2 字段一致性；不满足则丢弃 `key` 一次并返回 `GSetInsert{set=v, ok=false, inserted=false}`，不写任何字节。通过后读取头部 `cap`/`len`/`tombs`，按以下顺序执行（与 gmap `put` 的负载/扩容/墓碑策略一致）：

1. **负载检查**：若 `(len + tombs) * 10 >= cap * 7`：
   - 若 `len * 10 >= cap * 7`（存活条目达到 70%）：当 `cap >= max_cap`（即 `cap == 1048576`）时**不扩容、不重排**，直接失败（丢弃 `key`，返回输入集合原样 `ok=false`）；否则调用内部重排 `rehash_buf<K>(h, cap * 2, hash, eq)`（§5.2）。重排失败返回 0 时原缓冲保持逐字节不变，失败返回输入集合原样 `ok=false`；成功则旧缓冲已释放，后续以新句柄与新 `cap`、`len`、`tombs = 0` 继续（返回集合携带新 `cap`）。
   - 若 `len * 10 < cap * 7`（墓碑或占用率驱动）：调用 `rehash_buf<K>(h, cap, hash, eq)` 以同容量重排压缩墓碑（`cap == max_cap` 时同样走此路径，重排后 `tombs = 0`）；失败返回原集合 `ok=false`；成功以新句柄继续。
   - 重排成功后重新读取头部 `cap`/`len`/`tombs`。由于分支在 `len * 10 >= cap * 7` 且 `cap < max_cap` 时把容量翻倍、在 `len * 10 < cap * 7` 时压缩墓碑，成功后必有 `(len + tombs) * 10 < cap * 7`，不会再次触发阈值。
2. **查找/插入定位**：调用 §4.3 的插入搜索，对查询键调用 `hash(key)` 一次，在 `state == 1` 槽上按 `eq(stored, key)` 判断是否已存在；返回 `cap` 时无可用槽（防御性分支；合法头部下负载检查后不会发生），丢弃 `key` 并返回 `ok=false`（若此前重排成功则 `set` 为已完成重排的合法集合，否则为输入 `v`）。
3. **已有键（幂等插入）**：目标槽 `state == 1` 且 `eq` 命中时，不写槽位、不改 `len`/`tombs`/键/状态，丢弃 `key` 一次并返回 `GSetInsert{set=语义不变, ok=true, inserted=false}`。
4. **新键插入**：目标槽为 `state == 0` 空槽或 `state == 2` 墓碑。写入键字段 `store_key<K>(h, slot_off(slot) + 8, key)`，最后写状态 `bytes.store_u32_le(h, slot_off(slot) + 0, 1)`（状态最后写，半成品槽不可见）。任一写失败（合法头部下不可达）返回 `ok=false` 且不更新头部计数（状态未置 1 时槽仍不可见）。成功后更新头部：`new_len = len + 1`；若目标原状态为 `2` 且 `tombs > 0` 则 `new_tombs = tombs - 1`，否则 `new_tombs = tombs`；写 `tombs@24`（如变化）再写 `len@16`；失败（不可达）返回 `ok=false`。成功返回 `GSetInsert{set={buf, len=new_len, cap, stride, flags}, ok=true, inserted=true}`。成功路径不在槽内保留调用者之外的任何引用（键为 Copy 标量并已复制入槽）。

### 5.2 重排 `rehash_buf` 与公开 `rehash`

内部模板 `rehash_buf<K>(h, new_cap, hash, eq) -> i64`（语义冻结，不导出）：

- 校验 `valid<K>(h)`、`8 <= new_cap <= max_cap`、`new_cap` 为 2 的幂；不满足返回 `0` 且不触碰旧缓冲。分配 `nh = bytes.new(48 + new_cap * 16)`；`nh <= 0` 返回 `0`；`bytes.set_len(nh, total)`（`total = 48 + new_cap * 16`）清零并设长度，失败则 `bytes.free(nh)` 返回 `0`。在 `nh` 头部写入 `magic@0`、`cap@8 = new_cap`、`len@16 = 0`、`tombs@24 = 0`、`stride@32`（来自旧头部）、`flags@36 = 0`、`reserved@40 = 0`；任一写失败释放 `nh` 返回 `0`。
- 按旧槽下标 `0 .. old_cap - 1` 升序遍历（只遍历 `[0, old_cap)`，不越界）：读取旧状态；仅对 `state == 1` 的存活槽处理：用 `load_key<K>` 读取键 `k` 并调用 `hash(k)` 恰好一次，计算 `nslot = probe_start(hv, new_cap)`，在 `nh` 中按线性探测找首个 `state == 0` 的空槽（最多 `new_cap` 步；找不到则释放 `nh` 返回 `0`，旧缓冲保持原样）。以 `bytes.load_u64_le` 读取旧槽 `+8` 的 8 字节键字段，再用 `bytes.store_u64_le` 写入新槽 `+8`，最后写新槽 `state = 1`（`bytes.store_u32_le`）；任一写失败释放 `nh` 返回 `0`。计数 `count` 加 1。墓碑（`state == 2`）、空槽与未知状态不复制，墓碑被压缩为 0；**`rehash` 不调用 `eq`**（新表全空，逐键找空槽无需比较；`eq` 参数保留以维持每个哈希依赖操作一致的显式函数值契约与调用点检查）。
- 全部复制完成后写新头部 `len@16 = count`、`tombs@24 = 0`；失败释放 `nh` 返回 `0`。成功后才调用 `bytes.free(h)` 恰好一次释放旧缓冲并返回新句柄 `nh`。失败路径不修改旧头部/旧槽位（逐字节不变），不释放旧缓冲。

公开 `rehash<K>(v, new_cap, hash, eq) -> (GSet K)`：校验 `valid<K>`、字段一致性与 `new_cap` 为 `[8, max_cap]` 的 2 的幂且 `new_cap >= len`；不满足或 `rehash_buf` 返回 0 时原样返回输入 `v`（旧缓冲逐字节不变）。成功时旧缓冲已被 `rehash_buf` 释放，`drop v` 后从新头部读取 `len`（存活数）并返回 `GSet{buf=newh, len=new_len, cap=new_cap, stride, flags}`。公开 `rehash` 采用线性值 API 形式（与 `insert`/`remove`/`clear` 一致，返回新 `GSet<K>` 以保持线性所有权），而不是 `std.gstrmap` 的裸句柄原地修改形式，因为本模块所有写操作都统一消费并返回线性结构体，只有只读查询提供 `*_h` 非消费辅助。

### 5.3 删除、清空、释放与边界

- **`remove<K>`**：校验 `valid<K>` 与字段一致性，失败则丢弃 `key` 返回 `GSetRemove{set=v, ok=false, removed=false}`（不写任何字节）。按 §4.3 查找（`hash(key)` 一次，`eq` 仅在 `state == 1` 调用）：未命中则丢弃 `key` 返回 `GSetRemove{set=v, ok=true, removed=false}`（集合原样）；命中则写槽状态 `state = 2`（`store_u32_le`），令 `new_len = (len > 0) ? len - 1 : 0`、`new_tombs = (tombs < cap) ? tombs + 1 : cap`，写头部 `len@16` 与 `tombs@24`（先 `tombs` 后 `len`；合法头部下写成功），返回 `GSetRemove{set={buf, len=new_len, cap, stride, flags}, ok=true, removed=true}`。`remove` 从不缩容，墓碑保留到下次同容量 `rehash` 或 `clear`。
- **`clear<K>`**：校验 `valid<K>` 与字段一致性，失败原样返回 `v` 且不写字节。成功时保存头部 64 位字 `w0@0`、`w1@8`、`w4@32`、`w5@40`（`bytes.load_u64_le`），调用 `bytes.set_len(h, 0)` 再调用 `bytes.set_len(h, 48 + cap * 16)`（两者均在既有容量内，`set_len` 增长部分填 0，`docs/CORE_TEXT.md:337`），随后写回 `w0@0`（`magic`）、`w1@8`（`cap`）、`0@16`（`len`）、`0@24`（`tombs`）、`w4@32`（`stride`/`flags`）、`w5@40`（保留）。成功保留 `cap`/步长/`flags`/`magic`，全部槽位与 `len`/`tombs` 归零，返回 `GSet{buf=h, len=0, cap, stride, flags}`，之后可继续复用。
- **`free<K>`**：取出 `buf` 并 `drop v`；`valid<K>(buf)` 为真时调用 `bytes.free(buf)` 恰好一次，否则安全无操作；返回 `unit`。
- **查询边界**：`contains_h` 与 `insert`/`remove` 的探测只访问 `0 <= slot < cap` 对应的 `[48, 48 + cap * 16)` 区域；对 `cap == 1048576` 最多进行 `1048576` 步探测；不读缓冲外字节。
- **对齐与上限**：头部 48 字节为 8 字节对齐起点，槽位 16 字节且 `state@0`、`key@8` 相对槽起点均 8 字节对齐；既有 `bytes.load_*_le`/`store_*_le` 使用 `align 1` 小端读写（`docs/CORE_TEXT.md:352`），正确性不依赖宿主对齐。最大容量缓冲字节数冻结为 `16777264`；重排期间旧缓冲与新缓冲短暂并存，最大容量同容量重排峰值约 32 MiB，成功后立即释放旧缓冲。
- **损坏/伪造头部**：`valid_header`/`valid<K>` 只读头部并拒绝错误长度、非法魔数、越界/非 2 的幂 `cap`、`len`/`tombs` 越界或 `len + tombs > cap`、非法步长、非零 `flags`/保留字段与 `buf <= 0`；所有失败路径不读写槽位、不释放句柄、头部与缓冲保持逐字节不变。槽位状态损坏但头部合法时，按 §4.3 有界探测，不崩溃；`insert`/`remove`/`clear`/`rehash` 在该情况下仍遵守有界与写入顺序约定。`bytes` 句柄不引入世代号，`free` 后旧句柄若恰好形成合法头部属调用者误用（与既有容器现状一致）。

## 6. API 表（精确 `.anl` 签名与效果）

所有公开函数均为泛型模板，类型参数为 `(K)`（`fold` 额外接受累加器类型参数 `A`）；接收 `(GSet K)` 的值 API（含回调迭代 `each`/`fold`）消费该线性结构体，接收 `h i64` 的 `*_h` 非消费辅助只读写字节头部/槽位。所有触碰 `bytes` 的函数声明 `(effects alloc)`；纯算术/布局/步长判定辅助声明 `(effects)`。`K` 仅限步长 1/4/8 的 Copy 标量（`u8`/`u32`/`u64` 等）。

### 6.1 公开 API（冻结签名）

| 函数 | 精确 `.anl` 签名（含效果） | 语义与失败语义 |
|---|---|---|
| `new` | `(fn new (type-params (K)) (params) (ret (GSet K)) (effects alloc))` | 创建初始容量 8 的空集合；分配 `48 + 8*16 = 176` 字节并以 `set_len` 清零，写入头部 `magic`、`cap=8`、`len=0`、`tombs=0`、`stride=sizeof K`、`flags=0` 与零保留字段；`supported<K>` 为假或分配/初始化失败释放已分配缓冲并返回全零哨兵 |
| `len_h` | `(fn len_h (type-params (K)) (params (h i64)) (ret u64) (effects alloc))` | 校验 `valid<K>(h)` 后返回头部 `len`；无效/损坏/步长不支持返回 `0` |
| `capacity_h` | `(fn capacity_h (type-params (K)) (params (h i64)) (ret u64) (effects alloc))` | 校验后返回头部 `cap`；无效返回 `0` |
| `len` | `(fn len (type-params (K)) (params (v (GSet K))) (ret u64) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `len_h`；不要求字段一致；无效返回 `0` |
| `capacity` | `(fn capacity (type-params (K)) (params (v (GSet K))) (ret u64) (effects alloc))` | 取出 `buf`、`drop v` 后委托 `capacity_h`；无效返回 `0` |
| `contains` | `(fn contains (type-params (K)) (params (v (GSet K)) (key K) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret bool) (effects alloc))` | 校验 `valid<K>(buf)` 与字段一致性；通过后按 §4.3 探测并返回是否命中；无效/步长不支持/字段不匹配或未命中返回 `false`；失败/无效路径不调用 `hash`/`eq`、不读槽位；消费 `v` 与 `key` 各一次 |
| `contains_h` | `(fn contains_h (type-params (K)) (params (h i64) (key K) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret bool) (effects alloc))` | 仅校验 `valid<K>(h)` 后按 §4.3 探测；无效/不支持/未命中返回 `false`；不消费结构体、不检查字段快照 |
| `insert` | `(fn insert (type-params (K)) (params (v (GSet K)) (key K) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret (GSetInsert K)) (effects alloc))` | 按 §5.1 校验、负载处理与插入/幂等命中；返回 `GSetInsert{set, ok, inserted}`；已存在键 `ok=true, inserted=false` 不新增槽；新键 `ok=true, inserted=true`；无效/不匹配/最大容量 70% 满/重排失败时集合语义不变、`ok=false`、`inserted=false`；每路径键恰好消费一次 |
| `remove` | `(fn remove (type-params (K)) (params (v (GSet K)) (key K) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret (GSetRemove K)) (effects alloc))` | 按 §5.3 探测键；命中置墓碑、`len` 饱和减 1、`tombs` 加 1，返回 `GSetRemove{set=更新后的集合, ok=true, removed=true}`；未命中返回 `set` 原样、`ok=true`、`removed=false`；无效/不匹配/步长不支持返回 `set` 原样、`ok=false`、`removed=false`；不缩容 |
| `clear` | `(fn clear (type-params (K)) (params (v (GSet K))) (ret (GSet K)) (effects alloc))` | 校验 `valid<K>` 与字段一致性；成功清空全部槽位、`len=0`、`tombs=0`，保留 `cap`/步长/`flags`/`magic` 与 `buf`，返回 `len=0` 的新 `GSet`；无效/不匹配原样返回 `v` |
| `rehash` | `(fn rehash (type-params (K)) (params (v (GSet K)) (new_cap u64) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret (GSet K)) (effects alloc))` | 校验 `valid<K>`、字段一致性、`new_cap ∈ [8, 1048576]` 为 2 的幂且 `new_cap >= len`；按 §5.2 构建新缓冲并原子替换，成功释放旧缓冲并返回 `cap=new_cap`、`len=存活数`、`tombs=0` 的新集合；失败原样返回 `v` 且旧缓冲逐字节不变；不调用 `eq` |
| `free` | `(fn free (type-params (K)) (params (v (GSet K))) (ret unit) (effects alloc))` | 取出 `buf` 并 `drop v`；`valid<K>(buf)` 为真时调用 `bytes.free(buf)` 恰好一次，否则安全无操作；不清除其他值、不重复释放 |
| `each` | `(fn each (type-params (K)) (params (v (GSet K)) (f (fn (params K) (ret unit) (effects)))) (ret unit) (effects alloc))` | 实现 D 纯回调模板：先校验 `valid<K>(buf)` 与 `len`/`cap`/`stride`/`flags` 字段一致性；有效时按槽位索引 `0..cap-1` 升序仅对 `state == 1` 存活条目经 `load_key` 读取键并调用纯回调 `f(k)` 一次，跳过空槽与墓碑，遍历后释放 `bytes` 句柄恰好一次；无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读取槽位、不释放句柄且缓冲逐字节不变；回调效果按函数值精确匹配与 `call.fn` 调用者合并规则检查 |
| `fold` | `(fn fold (type-params (K A)) (params (v (GSet K)) (init A) (f (fn (params A K) (ret A) (effects)))) (ret A) (effects alloc))` | 实现 D 纯回调模板：校验、遍历次序与单次释放规则同 `each`；有效时以 `acc = init` 按槽位升序执行 `acc = f(acc, k)` 并返回最终累加值，空集合返回 `init`；无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读取槽位、不释放句柄并返回 `init`；回调效果按既有规则检查 |

### 6.2 辅助与内部模板函数（冻结签名）

| 函数 | 精确 `.anl` 签名（含效果） | 语义 |
|---|---|---|
| `max_cap` | `(fn max_cap (params) (ret u64) (effects))` | 返回 `1048576` |
| `initial_cap` | `(fn initial_cap (params) (ret u64) (effects))` | 返回 `8` |
| `header_len` | `(fn header_len (params) (ret u64) (effects))` | 返回 `48` |
| `slot_size` | `(fn slot_size (params) (ret u64) (effects))` | 返回 `16` |
| `magic` | `(fn magic (params) (ret u64) (effects))` | 返回 `7454413357118914561`（`0x6773657400000001`） |
| `slot_off` | `(fn slot_off (params (index u64)) (ret u64) (effects))` | 返回 `48 + index * 16` |
| `supported` | `(fn supported (type-params (K)) (params) (ret bool) (effects))` | `(sizeof K) ∈ {1,4,8}` 为真 |
| `mix64` | `(fn mix64 (params (x u64)) (ret u64) (effects))` | 按 §4.3 执行三步 `bxor`/`shr`/`mul` 混合 |
| `probe_start` | `(fn probe_start (params (hv u64) (cap u64)) (ret u64) (effects))` | `(mix64 hv) & (cap - 1)`（`cap` 为 2 的幂） |
| `valid_header` | `(fn valid_header (params (h i64)) (ret bool) (effects alloc))` | 按 §3.2 只读校验 48 字节头部；不读写槽位 |
| `valid` | `(fn valid (type-params (K)) (params (h i64)) (ret bool) (effects alloc))` | `supported<K>` 且 `valid_header(h)` 且 `stride == sizeof K` |
| `load_key` | `(fn load_key (type-params (K)) (params (h i64) (off u64)) (ret K) (effects alloc))` | 按 `sizeof K` 步长 1/4/8 选择既有 `bytes.*` 读取并 `cast wrap K`，缺省 0 |
| `store_key` | `(fn store_key (type-params (K)) (params (h i64) (off u64) (value K)) (ret bool) (effects alloc))` | 按 `sizeof K` 步长 1/4/8 写入；越界/无效返回 `false` 且不写入 |
| `invalid` | `(fn invalid (type-params (K)) (params) (ret (GSet K)) (effects))` | 构造全零哨兵 `GSet<K>` |
| `rehash_buf` | `(fn rehash_buf (type-params (K)) (params (h i64) (new_cap u64) (hash (fn (params K) (ret u64) (effects))) (eq (fn (params K K) (ret bool) (effects)))) (ret i64) (effects alloc))` | 按 §5.2 构建新缓冲，成功释放旧缓冲返回新句柄，失败返回 `0` 且旧缓冲不变（内部辅助，`(private)`，不导出；公开导出以 `rehash` 为准） |
| 探测/写入内部模板 | 风格同 §4.3 与 `anlang/lib/std/gmap.anl:295-392`（线性探测、墓碑记录、槽字段写入） | 按 §4.3/§5 实现；`find_slot`/`find_insert_slot`/`store_slot` 风格辅助为 `(private)`，不在 §6.1 公开契约之外新增未冻结名称 |

### 6.3 所有权、效果与消费规则（冻结）

- **线性 `GSet<K>` 恰好消费一次**：`len`/`capacity`/`contains`/`insert`/`remove`/`clear`/`rehash`/`free`/`each`/`fold` 接收 `(GSet K)` 并消费实参；实现通过 `(get v buf)`/`(get v len)`/`(get v cap)`/`(get v stride)`/`(get v flags)` 复制标量字段后显式 `drop v`（成功重构返回新结构体时），失败原样返回 `v` 时不重复丢弃。与 `std.gvec`/`std.gdeque`/`std.gmap` 一致，`len`/`capacity`/`contains` 消费结构体并只从中取出 `buf` 委托 `*_h`；需要在不放弃集合的情况下查询时使用 `contains_h`/`len_h`/`capacity_h`，或使用返回 `GSet` 的操作（`insert`/`remove`/`clear`/`rehash`）。
- **键消费**：`key` 在每个 API 的每条路径（命中、未命中、新插入、墓碑、满容量、字段不匹配、无效头部、步长不支持、重排失败）恰好消费一次：存入槽位的路径由 `store_key` 消费，查询/删除路径由 `find_slot`/`find_insert_slot` 的 `eq` 调用或显式 `drop key` 消费；其余路径显式 `drop key` 一次。`GSetInsert<K>` / `GSetRemove<K>` 的 `set` 字段与 `ok`/`inserted`/`removed` 由调用者按既有 `get`/`drop` 规则各消费一次。
- **函数值**：`hash` 与 `eq` 是 Copy 静态函数值，无释放义务，任何路径不得 `drop`/`const`/`cast`，不得写入头部或槽位、不得跨调用保存；成功与失败路径均不重复消费，也不改变其调用约定。
- **效果**：所有触碰 `bytes` 的公开函数（`new`、`len_h`、`capacity_h`、`len`、`capacity`、`contains`、`contains_h`、`insert`、`remove`、`clear`、`rehash`、`free`、`each`、`fold`）与内部触碰字节的 `valid_header`、`valid`、`load_key`、`store_key`、`rehash_buf` 及探测/槽读写辅助声明 `(effects alloc)`；纯辅助 `max_cap`、`initial_cap`、`header_len`、`slot_size`、`magic`、`slot_off`、`supported`、`mix64`、`probe_start`、`invalid` 声明 `(effects)`。在仅声明 `(effects)` 的函数中调用任何 `std.gset` 操作按既有 V11 规则报 `E_EFFECT_MISMATCH`。`each`/`fold` 的回调参数类型精确为纯效果 `(fn (params ...) ... (effects))`，带 `io`/`alloc` 等效果的函数值按既有函数值精确匹配规则报 `E_TYPE_INVALID`（或 `E_TYPE_MISMATCH`）；纯回调内调用需要 `alloc` 的 `each`/`fold` 也按 V11 报 `E_EFFECT_MISMATCH`，即回调不可重入容器分配操作。
- **无借用/引用 API**：`std.gset<K>` 不提供 `get_ref`/`get_mut`/`with-gset-ref` 或任何返回 `(ref ... ...)` 的函数，不注册新缓冲贷款，不提供元素引用/迭代器；阶段 D 的回调 `each`/`fold` 仅按值调用纯回调，不传递引用。若调用者在活跃的 `Vec` 元素借用贷款期间把别名/未知来源 `i64` 句柄传给写入/释放函数（`insert`/`remove`/`clear`/`rehash`/`free` 及其内部摘要），验证器按 4e-2 规则报 `E_LOAN_CONFLICT [V5]`；只读 `len_h`/`capacity_h`/`contains_h`/`valid`/`valid_header` 摘要为只读，共享贷款下对别名允许、独占贷款下对别名读取拒绝。本设计不宣称对结构体整体传参的别名提供新保护，也不得把 `std.gset` 建在借用中的 `Vec` 缓冲上。

## 7. 诊断与错误码

不新增诊断枚举；全部错误复用现有代码与规则标签（诊断表见 `docs/GENERICS.md` §7 与 `docs/GENERIC_CONTAINERS.md` §6）：

| 错误情形 | 现有代码与规则 | 期望首行消息形态 |
|---|---|---|
| 调用 gset 泛型函数省略 `(inst NAME ...)`（如 `(call insert ...)`） | `E_TYPE_INVALID` `[TYPE]` | `E_TYPE_INVALID [TYPE] function insert has type parameters; use (call (inst insert K...) ...)`（消息形态见 `src/text/parser.c:1293`、`src/validate/check.c:1302`；gset 实例为计划措辞，与 gmap 同类） |
| 参数类型不匹配（`key` 类型不符、hash/eq 参数个数/参数类型/返回类型不符、带 `io`/`alloc`/`abort`/`task` 效果的 hash/eq） | `E_TYPE_INVALID` `[ANL]` | `E_TYPE_INVALID [ANL] call argument type mismatch`（`src/text/frontend.c:1979`；`tests/gpq_smoke.py:3182-3261` 同类检查） |
| 类型实参个数错误（如 `(inst insert u64 u32)`、`(GSet)`、`(GSet u8 u32)`） | `E_TYPE_MISMATCH` `[TYPE]` | `E_TYPE_MISMATCH [TYPE] function insert expects 1 type argument, got 2`；`type GSet expects 1 type argument, got 2`（`src/text/parser.c:1276`、`:585`；与 gmap 同类，gset 具体措辞为计划冻结） |
| 消费 `GSet<K>` / `GSetInsert<K>` / `GSetRemove<K>` 后再次读取已移动的值或字段 | `E_INIT_READ` `[V1]` | `E_INIT_READ [V1] use of moved local` / `read of uninitialized local`（`src/validate/validate.c:668-670`） |
| 在仅声明 `(effects)` 的调用者中调用 `(effects alloc)` 的 gset 操作 | `E_EFFECT_MISMATCH` `[V11]` | `E_EFFECT_MISMATCH [V11] operation effect is not allowed by function declaration`（`src/validate/validate.c:5222-5223`） |
| 哈希/相等实参为裸泛型函数或闭包（无闭包；裸泛型函数名） | `E_TYPE_INVALID` `[TYPE]` | `E_TYPE_INVALID [TYPE] generic function hash_generic cannot be used as a function value`（`src/text/parser.c:1428`；`tests/gpq_smoke.py:3287` 同类检查） |
| 函数类型自身声明 `(type-params ...)`（如 `(fn (type-params (K)) ...)`） | `E_TYPE_INVALID` `[TYPE]` | `function types cannot declare type parameters`（`docs/GENERICS.md` §7 / 4a 规则） |
| 未知类型名、未绑定类型参数或未知函数 | `E_UNKNOWN_NAME` | `unknown type Nope in type (GSet Nope)` |
| `.anh` 接口缺少公开泛型模板（旧接口/被删/标为私有） | `E_TYPE_INVALID` `[INTERFACE]` | `E_TYPE_INVALID [INTERFACE] generic template for std.gset.insert<u64> is missing from interface`（消息形态见 `src/main.c:3190`；模块/函数名为计划措辞） |
| 篡改 `.anh` 后构建消费方 | `E_TYPE_INVALID` `[INTERFACE]` | `interface mismatch:`（不留下输出与缓存产物） |
| 活跃 `Vec` 元素借用贷款期间经别名/未知 `i64` 句柄调用 gset 写入/释放函数 | `E_LOAN_CONFLICT` `[V5]` | `cannot mutate alias handle while a borrowed element reference is live`（`docs/VALIDATOR.md:140`） |
| 不支持步长 `u16`（`sizeof K` 为 2）、运行时无效/伪造/损坏头部、字段不匹配、键缺失、最大容量 70% 满、重排失败 | 无诊断码（运行时哨兵/失败语义） | `new` 返回全零哨兵；`len_h`/`capacity_h` 返回 `0`；`contains`/`contains_h` 返回 `false`；`insert`/`remove` 返回 `ok=false` 的结构体且集合不变；`clear`/`rehash` 原样返回输入；`free` 无操作；不触碰槽位、不崩溃 |

诊断要求：模板错误同时保留模板声明位置与实例化链（`docs/GENERICS.md` §7）；函数类型不匹配完整打印规范化函数类型（参数、返回、效果集合）；运行时异常输入不使用诊断或陷阱，仅通过上表确定返回值表达，保证解释器与原生后端逐行一致。负例探针表（输入形态 → 期望首行子串）冻结为：省略 `(inst ...)` → `E_TYPE_INVALID [TYPE] function ... has type parameters; use (call (inst ...) ...)`；`u32` 传 `u64` 键/错误 arity 或参数类型的 hash/eq → `E_TYPE_INVALID [ANL] call argument type mismatch`（具体 gset 实例措辞为计划冻结，沿用 gmap/gpq 检查路径）；带效果 hash/eq → `E_TYPE_INVALID [ANL] call argument type mismatch`；`(inst insert u64 u32)` → `E_TYPE_MISMATCH [TYPE] function insert expects 1 type argument, got 2`；消费后读取 → `E_INIT_READ [V1] use of moved local`；纯调用者调用 `insert`/`new` → `E_EFFECT_MISMATCH [V11] operation effect is not allowed by function declaration`；裸泛型 hash 作值 → `E_TYPE_INVALID [TYPE] generic function ... cannot be used as a function value`；`(fn (type-params ...))` → `E_TYPE_INVALID [TYPE] function types cannot declare type parameters`；`(GSet Nope)` → `E_UNKNOWN_NAME`。

## 8. 测试与验收计划

以下测试由后续实现任务执行（本设计阶段不新增/修改测试）。计划测试文件 `tests/gset_smoke.py`，计划 Makefile 目标 `gset-test: all`（运行 `python3 tests/gset_smoke.py`，成功行 `gset smoke ok`），并计划在 CI 新增 `make gset-test` 步骤。测试脚本按既有 `tests/gmap_smoke.py`/`tests/gdeque_smoke.py`/`tests/gstrmap_smoke.py`/`tests/gpq_smoke.py` 模式：在临时目录生成 `.anl` 源文件，导入计划路径 `anlang/lib/std/gset.anl`，解释器（`build/anlangc run`）与原生（`build/anlangc build` + 执行，ASan/LSan 预加载）消费同一单态化具体 Core 并断言 stdout 逐行一致；不删除、不放宽任何既有测试断言；整个 `gset-test` 目标在常规 CI 环境目标 `< 120` 秒完成，最大容量测试限制为一次性约 16 MiB 缓冲并在断言后立即释放。

| 测试类别 | 覆盖内容 | 期望 |
|---|---|---|
| 基本 API 与阶梯矩阵（A/B） | `new` 初始 `len=0,cap=8`；`len_h`/`capacity_h`/`len`/`capacity`；`u8`/`u32`/`u64` 三种键步长的 `insert`/`contains`/`contains_h`/`remove`/`clear`/`rehash`/`free`；`K` 为 `u16` 的哨兵/失败语义；空集合查询；`*_h` 非消费查询；字段快照读取；`GSetInsert`/`GSetRemove` 的 `ok`/`inserted`/`removed` 字段 | 逐行输出与模型一致，`gset smoke ok` |
| 相等哈希/有意碰撞与墓碑（A/B） | 弱哈希函数值（恒返回 0、仅取低位、`hv & 1`）强制长线性探测链与跨空槽查找；`eq` 始终按完整键比较；插入/查询/删除/重插混合；删除后 `contains`/`insert` 对命中键、碰撞键与缺失键的语义；墓碑复用与 `len`/`tombs` 计数；`remove` 之后不缩容 | 探测有界、结果与参考集合一致、无死循环 |
| 幂等插入与失败路径（A/B） | 重复 `insert` 返回 `ok=true, inserted=false` 且不新增槽（`len` 不变、槽与头部不变）；新键返回 `ok=true, inserted=true`；无效头部/字段不匹配/步长不支持返回 `ok=false, inserted=false` 且缓冲逐字节不变；`remove` 缺失键返回 `set` 原样、`ok=true, removed=false` | 字段、长度与缓冲断言全部通过 |
| 增长与阈值（B） | 70% 触发点在 `cap=8`、存活 6 条后的下一次新键 `insert` 扩容至 16（`cap=16`、存活 12 条后下一次扩容至 32，依此类推）；墓碑驱动触发（存活比例 `< 70%` 但 `(len+tombs)*10 >= cap*7`）在同容量 `rehash` 压缩墓碑并重置 `tombs=0`；容量始终为 2 的幂且不超过 1048576；`rehash` 失败回滚与有效/非法 `new_cap`（非 2 的幂、`< 8`、`> max_cap`、`< len`） | 容量、长度与参考模型一致 |
| 最大容量边界（B） | 以合法 `48 + 1048576×16` 伪造/构造头部验证：`cap == 1048576` 且 `len * 10 >= cap * 7` 时 `insert` 不扩容直接返回 `ok=false` 且头部/槽位逐字节不变；`cap == 1048576` 且存活比例低于 70%、墓碑触发时以同容量重排压缩；测试结束立即 `free` 控制内存峰值 | 行为、哨兵与缓冲不变断言通过 |
| 清空与复用（B） | `clear` 后 `len=0, tombs=0`，`cap`/步长/`flags`/`magic` 保持，全部槽位清零；清空后继续 `insert`/`contains`/`remove`/`free`；无效/字段不匹配 `clear` 原样返回且缓冲逐字节不变 | 与模型一致、字节断言通过 |
| 无效/伪造/损坏头部（A/B） | `h <= 0`、零/负句柄、截断长度 `< 48`、错误总长度、错误 `magic`、`cap` 为 0/4/3/1048577、`len > cap`、`tombs > cap`、`len + tombs > cap`、`stride` 非法（0/2/16）或与 `sizeof` 不符、`flags != 0`、`reserved != 0`、`u16` 哨兵；所有 API 返回哨兵且头部与全部槽位逐字节不变；`free` 不释放无效句柄 | 无崩溃、无 sanitizer 报告、字节逐字节相等 |
| 双后端 parity（A/B/C） | 同一 `.anl` 程序分别在解释器与原生（ASan/LSan 预加载）运行；比较 stdout 逐行相等，stderr 无 `LeakSanitizer`/`AddressSanitizer`/`runtime error:`；覆盖 `u8`/`u32`/`u64`、碰撞、增长、清空、重排与释放 | 行级一致、sanitizer 清洁 |
| `.anh` 模板与跨模块（A/B/C） | `anlangc anh` 生成含 `(templates ...)` 的接口；另一模块 `import` 后经 `(inst insert u64)` 等模板实例消费，并以跨模块 `(fnref (inst hash_u64 u64))`、`(fnref (inst eq_u64 u64))` 传递纯 hash/eq；模板体变化使 `anh --check` 报告差异；删除模板条目触发缺失模板 `E_TYPE_INVALID [INTERFACE]`；篡改 `.anh` 后 `build` 报 `interface mismatch` 且不留下输出/缓存产物 | `.anh` 确定且跨模块调用通过 |
| `emit-llvm` 确定性（A/B/C） | 同一程序两次 `anlangc emit-llvm` 输出 SHA-256 一致；输出包含 `anl_mono_` 实例符号（如 gset 的 `new`/`insert`/`contains`/`remove`/`clear`/`rehash` 实例与用户 hash/eq 实例）且不泄漏模板形式；解释器与原生输出一致 | 两次 sha256 相同，符号存在 |
| 负例诊断（A/B） | 按 §7 负例探针表覆盖省略 `(inst ...)`、参数类型错、hash/eq 带效果/错误签名/元数、错误类型实参个数、消费后读取 `E_INIT_READ`、纯调用者 `E_EFFECT_MISMATCH`、裸泛型函数作值、`(fn (type-params ...))` 拒绝、未知类型 `Nope`、活跃 `Vec` 借用贷款下别名写入 `E_LOAN_CONFLICT` | `anlangc check` 退出码 1 且首行包含对应错误码与消息子串 |
| 固定种子操作 fuzz 与 Python 参考模型（B/C） | 固定种子 `0x67736574` 的确定性伪随机操作序列（`insert`/`contains`/`remove`/`clear`/`rehash`，混合 `u8`/`u32`/`u64` 键、弱哈希碰撞键、墓碑累积与阈值触发），逐步对照 Python `set` 参考模型（含 `ok`/`inserted`/`removed`、`len`/`capacity` 与头部 `tombs`）逐行比对；重跑输出完全确定 | 模型与双后端输出逐行一致，无泄漏 |
| 伪造/损坏头部 fuzz（B/C） | 固定种子 `0x67736575` 的确定性伪随机破坏序列（篡改魔数/`cap`/`len`/`tombs`/步长/`flags`/保留字段、截断长度、随机破坏槽状态与键字节），对除 `new` 外的全部 API 断言按 §3.4 返回哨兵/`false`/原输入结构体/无操作且头部与槽位逐字节不变 | 无崩溃、无 sanitizer 报告、字节逐字节相等 |

实现 D 验收：`make gmap-each-test`（同时运行 `tests/gset_each_smoke.py`）→ raw 标记 `GSET_EACH_OK`，覆盖空/单元素/`u8`·`u32`·`u64`/墓碑/扩容/同容量墓碑压缩/回绕布局、回调调用序列与 Python 参考模型对照、回调不重入负例、无效或损坏或伪造头部逐字节不变且不调用回调不读槽位、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号、解释器/原生（ASan/LSan）逐行一致、`E_EFFECT_MISMATCH`/`E_TYPE_INVALID` 负例；并保持 `make gset-test` 全部既有断言通过。

验收命令与期望成功行：设计阶段（本文档）`wc -l docs/GENERIC_SET.md`；`grep -c '^## ' docs/GENERIC_SET.md`（12）；相对链接检查无缺失；禁用词 grep 无命中；`make -j4`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`；`make mcp-test` → `mcp smoke ok`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`git status --short` 与 `git -C anlang status --short`。实现 A/B/C 每阶段运行 `make gset-test` → `gset smoke ok`，并同时通过 `make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）、`make consistency-test`、`make sync-test`（A 之后为 `sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules`）、`make mcp-test`、`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）与 `make sanitize`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）。

## 9. 阶段拆分

设计阶段（本文档）**已完成**，不产生代码/测试/构建改动，模块计数保持 55。实现阶段沿用同一交付模式：每阶段只交付一个可验证增量，额外门禁在 §10 同步清单中逐项核对。

| 阶段 | 交付物（单一可验证产物） | 边界与模块计数 | 验收命令与期望成功行 |
|---|---|---|---|
| 设计（已完成） | `docs/GENERIC_SET.md`；在 `docs/COMPILER.md` 追加索引链接，在 `docs/GENERICS.md` §6.2 追加设计记录并在 §8 状态表记录设计完成指向本文，更新 `docs/GENERIC_CONTAINERS.md` §2 的 `std.gset<K>` 行指向本文 | 纯文档；不新增/修改 `.anl`、C、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 55；`anlang` 子模块无改动 | 链接检查无缺失；`make test`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0） |
| 实现 A：模块骨架与固定容量核心 API（已完成） | 新增 `anlang/lib/std/gset.anl`：`GSet<K>`、`GSetInsert<K>`、48 字节头部、16 字节槽位、辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported`/`mix64`/`probe_start`/`valid_header`/`valid`/`load_key`/`store_key`/`invalid` 与导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`insert`/`free`；`insert` 在固定容量（初始 8）下幂等插入/更新，新键在 `(len + tombs) * 10 >= cap * 7` 或探测无可用槽时返回 `ok=false`、`inserted=false`，不做增长/墓碑/重排；新增 `tests/gset_smoke.py`（基本 API、三种键步长、弱哈希碰撞、幂等插入、无效/伪造/损坏头部字节不变、`u16` 哨兵、负例、双后端 parity、`.anh`/跨模块、`emit-llvm` 确定性） | **仅本阶段显式把模块计数从 55 变为 56**，并一次性完成 §10 全部同步项；不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩与 `GSetRemove<K>`，不实现迭代器/回调/借用访问器或 `GMap` 包装；零 C 改动、无 `unsafe`/`ptr.*`；不修改既有模块与测试断言 | `make gset-test` → `gset smoke ok`；`make test` → `anlangc tests: 24 run, 0 failed, version 0.1.0`；`make consistency-test`（6 行）；`make sync-test` → `sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules`；`make mcp-test` → `mcp smoke ok`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` |
| 实现 B：删除、清空、重排与增长边界（已完成） | 在 `anlang/lib/std/gset.anl` 追加 `GSetRemove<K>` 与 `remove`/`clear`/`rehash`/内部 `rehash_buf`、70% 负载扩容与同容量墓碑压缩、最大容量边界与失败回滚；扩展 `tests/gset_smoke.py`（墓碑/碰撞链、删除后查询、增长阈值、最大容量同容量压缩与满容量失败、清空复用、`rehash` 非法参数与回滚、固定种子 `0x67736574` 与 Python `set` 参考模型逐行比对） | 不新增模块、不改变模块计数（保持 56）；不新增 C 原语、不修改实现 A 公开签名/语义与既有测试断言；不实现迭代器/回调/借用访问器或 `GMap` 包装 | `make gset-test` → `gset smoke ok`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`；`make sync-test`（56 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 实现 C：文档与测试加固（已完成） | 扩展 `tests/gset_smoke.py`（保留既有断言）补齐 `.anh` 模板往返与 `anh --check` 模板体/签名变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无产物/缓存、跨模块 `(fnref (inst ...))` 的 hash/eq 消费、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号、固定种子 `0x67736575` 伪造/损坏头部 fuzz、§7 全部负例诊断与运行时预算核对；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8 与 `docs/GENERIC_CONTAINERS.md` §2 实现记录 | 不新增模块、不改变模块计数（保持 56）；不实现回调/迭代器/借用访问器或其他容器，不新增 C 原语/诊断/导出或放宽检查；不改既有 gset 公开签名/A/B 行为与测试断言 | `make gset-test` → `gset smoke ok`；`make test`；`make consistency-test`；`make sync-test`（56 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 实现 D：纯回调 `each`/`fold`（已完成） | 在 `anlang/lib/std/gset.anl` 追加纯 AnLang 模板 `each<K>` 与 `fold<K, A>`（阶段 D；零 C 改动、无 `unsafe`/`ptr.*`、不改变既有公开签名与 A/B/C 行为、模块计数保持 56、不使用 `hash`/`eq`）：先经 `valid<K>` 与 `len`/`cap`/`stride`/`flags` 字段一致性校验，有效时按槽位索引升序对存活键调用纯回调并单次释放缓冲，空集合不调用回调且 `fold` 返回 `init`，无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读槽位、不释放且缓冲逐字节不变；新增 `tests/gset_each_smoke.py`、`make gmap-each-test`（同时运行 tests/gmap_each_smoke.py）、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖枚举布局与 Python 参考模型对照、回调调用序列、回调重入/效果/类型/消费后读取负例、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` 确定性与 `anl_mono_` 符号、双后端（ASan/LSan）逐行一致；同步两份 `STDLIB.md`、`docs/GENERICS.md`、`docs/GENERIC_MAP.md`、`docs/GENERIC_SET.md`、`docs/AI_TOOLING.md`、`CHANGELOG.md`、`Makefile`、CI 与 `scripts/check_sync.py` | 不新增模块、不改变模块计数（保持 56）；不实现迭代器/借用元素引用访问器或其他容器，不新增 C 原语/诊断/导出或放宽检查；不改既有 gset 公开签名/A/B/C 行为与测试断言 | `make gmap-each-test` → `GMAP_EACH_OK`/`GSET_EACH_OK`；`make gset-test` → `gset smoke ok`；`make gmap-test` → `gmap smoke ok`；`make gvec-each-test`；`make gdeque-each-test`；`make test`；`make consistency-test`；`make docs-drift-test`；`make sync-test`（56 stdlib modules）；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` |

## 10. 同步清单（实现阶段）

设计阶段不执行以下实现项；实现 A 必须一次性完成并在同一变更中提交，模块计数 55→56 仅作为实现 A 的显式独立步骤：

- `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`：新增 `## \`std.gset\`` 章节并保持**逐字节一致**（`diff -q docs/STDLIB.md anlang/docs/STDLIB.md` rc=0）；设计阶段两文件均未修改。
- 模块计数 55→56（仅实现 A）：`mcp/anlang_mcp.py` 的描述与模块列表（当前描述见 `mcp/anlang_mcp.py:122`，写入 56 并列出 `std.gset`）；`.claude/skills/anlang/SKILL.md` 的标准库模块列表（当前列表见 `.claude/skills/anlang/SKILL.md:21`）；`README.md`/`README.zh-CN.md` 的 `make sync-test` 示例输出（55→56，当前见 `README.md:283`/`README.zh-CN.md:252`）；`scripts/check_sync.py` 从 `lib/std/*.anl` 动态派生模块列表，需确认预期计数门禁同步，并在必需 Makefile 目标列表（当前见 `scripts/check_sync.py:39`）加入 `gset-test`。
- 构建与 CI：`Makefile` 新增 `gset-test: all` 目标（`python3 tests/gset_smoke.py`，与 `gmap-test`/`gpq-test` 风格一致，当前 `gmap-test` 见 `Makefile:325`）；`.github/workflows/ci.yml` 在 `gmap-test` 步骤（当前见 `:142`）后新增 `make gset-test` 步骤；`docs/AI_TOOLING.md` 测试列表新增 `make gset-test` 条目（当前同类条目见 `docs/AI_TOOLING.md:73` 之后）。
- 文档记录：`docs/GENERICS.md` §6.2 追加实现 A/B/C 记录、§8 状态表更新对应行（当前 `std.gmap` 设计/A/B/C 行见 `docs/GENERICS.md:701-704`）；`docs/GENERIC_CONTAINERS.md` §2 的 `std.gset<K>` 行（当前见 `docs/GENERIC_CONTAINERS.md:61`）在实现后改为已完成并保留指向 [GENERIC_SET.md](GENERIC_SET.md) 的链接；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*` 与模块计数变化说明同步写入这些记录；更新本文 §9 状态表。
- 新增测试：`tests/gset_smoke.py`（覆盖 §8 全部测试类别与末尾输出 `gset smoke ok`）。
- 回归与门禁：不得修改 `std.gmap`/`std.strmap`/`std.gstrmap`/`std.gpq`/`std.gvec`/`std.gdeque`/`std.mem` 与既有容器及测试断言；运行 `make gset-test`、`make test`、`make consistency-test`、`make sync-test`、`make mcp-test`、`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`、`make sanitize`；`anlang` 子模块除同步 `anlang/docs/STDLIB.md` 外无其他改动（设计阶段保持零改动）。

## 11. 非目标与风险

**非目标**：
- 不引入 trait/impl/bounds、trait 对象、动态分派、约束求解或效果多态；不实现 `std.gmap<K, V>` 之外的其他新容器；不实现 `std.gset` 的 `GMap<K, u8>` 包装变体（见 §1.1）；不替换或改造 `std.strmap`/`std.gstrmap`/`std.gmap`。
- 不支持线性/非 Copy 键、结构体逐字段序列化、堆分配键载荷、任意大小结构体键、元素析构或引用计数；`K` 仅限步长 1/4/8 的 Copy 标量，`u16` 等非支持步长由 `supported<K>` 拒绝。
- 不引入闭包/捕获环境/方法语法，不把 `hash`/`eq` 存入集合或字节头部，不支持带效果或带区域的函数值、函数类型区域参数或高阶多态；阶段 D 已实现纯回调 `each`/`fold`（只接受无捕获纯效果静态函数值），但仍不实现迭代器 API 或借用元素引用访问器。
- 不提供 `insert_h`/`remove_h`/`clear_h`/`rehash_h` 等额外写入辅助，不提供 `get_ref`/`get_mut`/`with-gset-ref` 借用访问器或元素引用返回；不改变 `bytes.borrow_elem.*` 与 4e-2 规则；不提供 SIMD/SwissTable/开放寻址之外的高级探测方案，不宣称性能优于专用容器；不新增 C 原语、诊断枚举或编译器/运行时/LLVM 后端代码；不使用 `unsafe`/`ptr.*`。
- 不提供 `gstack`/`gqueue` 别名模块，不提供世代号句柄、并发/线程安全保证或自动缩容；单线程串行使用，句柄生命周期由调用者维护；`remove` 只标记墓碑并保留槽位直到重排/清空；设计阶段不改变模块计数（保持 55），实现 A 的 55→56 是随模块、测试、文档、MCP、技能、README、Makefile、CI 与同步门禁一起进行的**显式独立步骤**。

**开放问题（均已选定默认值，无待决项）**：
- 独立布局还是包装 `GMap<K, u8>`：**默认冻结为独立布局**（48 字节头部 + 16 字节槽位、独立魔数、不导入 `std.gmap`），理由见 §1.1。
- `insert`/`remove` 的结果结构是否携带 `ok` 与 `inserted`/`removed`：**默认冻结为携带**，以区分操作失败与正常幂等命中/未命中。
- `rehash` 是否保留不调用的 `eq` 参数：**默认冻结为保留**，使所有哈希依赖操作签名一致并在调用点检查函数值类型/效果；重排内部不调用 `eq`。
- 是否在冻结范围提供 `each`/`fold` 或迭代器：**已决议**：阶段 D 已实现纯回调 `each<K>`/`fold<K, A>`（遵循 [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md) 的无捕获纯回调规则），迭代器与借用元素引用访问器仍冻结为不提供。
- 魔数字段是否保留：**默认冻结为保留 `magic u64@0 = 7454413357118914561`**，用于拒绝伪造/误用句柄并与 `std.gmap`（`7452720092032270337`）及其他映射模块区分。

**风险与缓解**：

| 风险 | 影响 | 缓解 |
|---|---|---|
| 对抗性/错误的用户 `hash` 或 `eq`（恒碰撞、恒真/恒假、哈希与相等不一致） | 探测链变长、可能漏找已有键或产生逻辑重复，甚至若无界会挂起 | §4 冻结前置条件与“`eq` 权威、`hash` 必须与 `eq` 一致”；所有探测严格以 `cap` 步为上限并在无空槽/无匹配时返回未找到/false/失败，不挂起不越界；测试用恒零/低位弱哈希、恒假 `eq` 与不一致哈希验证有界与确定性 |
| 墓碑累积 | 长期删除/插入后表被墓碑填满，探测变长、有效容量下降 | 沿用 `(len + tombs) * 10 >= cap * 7` 触发策略：存活比例低于 70% 时同容量 `rehash` 压缩墓碑与清零旧槽；存活达到 70% 且 `cap == max_cap` 时拒绝插入而不静默破坏；`clear` 完全清零；固定种子 fuzz 覆盖长序列删除与压缩 |
| 键步长（1/4/8）与高位字节不变量 | 跨步长误读、未对齐或高位脏字节导致值错误/双后端分歧 | 固定 8 字节键字段 + 新缓冲清零 + 仅低 `stride` 字节写入；`rehash` 原样复制 8 字节字段；`load_key`/`store_key` 按单态化 `(sizeof K)` 分支选择既有 `bytes.*`；测试覆盖三种步长与逐字节高位为 0 断言 |
| 最大容量内存上限 | 单表 16,777,264 字节（约 16 MiB），最大容量同容量重排期间新旧缓冲并存峰值约 32 MiB，可能超测试/运行时预算 | 文档冻结最大字节数 `16777264` 与峰值约 32 MiB；重排成功后立即释放旧缓冲；实现 A 初始容量仅 8、按需倍增；最大容量测试使用单个伪造/构造合法头部并在断言后立即释放，限制常驻内存 |
| 哈希与相等不一致的调用者前置条件 | 调用者误用导致插入重复键、删除/查询漏找，误判代码缺陷 | §2/§4 明确记录前置条件与“不保证语义但永远有界安全”的退化行为；诊断与文档示例把 `hash`/`eq` 成对给出；测试包含不一致哈希的有界负例 |
| 与 `std.gmap` 键契约漂移（两份独立实现） | 独立布局导致 gset 与 gmap 的 `mix64`/探测/墓碑/负载规则若实现不一致，调用者心智负担增加 | 两份设计逐字共享 §4 冻结契约与同一 `mix64`/`probe_start` 常量；gset 测试交叉参照 gmap 的碰撞/增长/墓碑用例与 Python 参考模型；未来若需共享实现须另行设计评审，不得在实现阶段私自改变冻结布局或魔数 |
| 后端回绕算术差异 | `mix64` 的 `mul`/`bxor`/`shr` 若在解释器与原生后端不一致会产生不同探测起点与不同 `.anh`/LLVM 输出 | 仅使用既有纯算术原语与 `std.gmap.mix64`/`std.gstrmap.hash_of` 同款常量（`anlang/lib/std/gmap.anl:122-130`、`anlang/lib/std/gstrmap.anl:247-251`），不依赖宿主位宽/符号扩展；双后端逐行 parity 与 `emit-llvm` 两次 SHA-256 确定性测试硬门禁 |
| `.anh`/实例缓存模板体变化 | 模板体或签名变化若未检测可能复用旧实例或消费旧接口 | 按既有 `.anh` 模板与 `.anlinstcache` 机制测试模板往返、`anh --check` 模板体/签名变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无产物/缓存；独立布局使 gset 模板不依赖 gmap 模板体，降低跨模块缓存耦合 |
| 无闭包带来的调用者易用性 | 每个哈希操作都需重复传入两个函数值，易遗漏 `(inst ...)` 或写错效果签名 | 记录纯顶层函数 + `(fnref ...)`/`(fnref (inst ...))` 的冻结用法；跨模块 `.anh` 与 `(fnref (inst ...))` 测试覆盖；诊断给出精确类型/效果错误；与 `std.gpq`/`std.gmap` 已落地的函数值模式一致，未来 trait/闭包可作为不破坏本 API 的增量扩展 |
| 线性值 API 消费语义 | `len`/`capacity`/`contains` 按既有容器约定消费并 `drop` 结构体，误用会丢失结构体句柄或导致缓冲无人释放 | §6.3 明确非消费查询应使用 `contains_h`/`len_h`/`capacity_h` 或返回 `GSet` 的操作（`insert`/`remove`/`clear`/`rehash`）；测试同时覆盖值 API 与 `*_h` 路径及 `E_INIT_READ` 消费后读取负例 |

## 12. 参考

- [GENERIC_MAP.md](GENERIC_MAP.md)：同批泛型哈希映射 `std.gmap<K, V>` 的冻结规格；本设计的显式纯 `hash`/`eq` 键契约（`:141-165`）、`mix64`/有界线性探测（`:183`）、70% 负载与墓碑压缩（`:194-199`）、诊断复用与双后端测试范本均直接沿用；其 `:344` 明确不含 `std.gset`。
- [GENERICS.md](GENERICS.md)：显式 `(inst ...)`、单态化、`.anh`/实例缓存、§6.2 泛型容器实现记录、§7 诊断表与 §8 阶段状态表（`std.gmap` 设计/A/B/C 记录见 `:604-606`、`:701-704`）。
- [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md)：12(f2b2) 候选容器可行性表（§2，`std.gset<K>` 行见 `:61`）、语言限制（`:55`）与 `std.gdeque<T>` 冻结规格；本设计沿用其纯 AnLang 泛型容器模式、线性结构体、`*_h` 辅助与验收风格。
- [GENERIC_STRMAP.md](GENERIC_STRMAP.md)、[GENERIC_PQ.md](GENERIC_PQ.md)：同批容器 `std.gstrmap<V>`/`std.gpq<T>` 的头部/校验/失败语义/阶段拆分与显式纯函数值契约、诊断复用与双后端测试风格范本。
- [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)：作用域类型参数出现在函数类型中、`(fnref (inst ...))` 单态化、纯回调与 4e-2 缓冲贷款/`i64` 句柄来源规则（阶段 D 可选回调/迭代器须遵循）。
- [STDLIB.md](STDLIB.md)：现有 `std.gmap`、`std.strmap`、`std.gstrmap`、`std.gpq`、`std.gvec`、`std.gdeque` 与 `bytes` 契约；`anlang/docs/STDLIB.md` 为需保持逐字节一致的同步副本。
- [ANL_FORMAT.md](ANL_FORMAT.md)：`.anl` 语法/所有权/效果约束与函数值写法；[CORE_TEXT.md](CORE_TEXT.md)：`bytes.*` 缓冲原语（`new`/`len`/`free`/`get_u8`/`set_u8`/`load_*_le`/`store_*_le`/`reserve`/`set_len`/`truncate`）语义与 `align 1` 小端读写说明。
- [VALIDATOR.md](VALIDATOR.md)：线性/Copy 所有权、效果检查、`sizeof`/`alignof` 与 4e-2 缓冲贷款/句柄来源规则；[FUNCTION_VALUES.md](FUNCTION_VALUES.md)：一等函数值 `(fnref ...)`/`(call.fn ...)`、纯效果集合与非目标边界。
- [COMPILER.md](COMPILER.md)：流水线、`.anh` 模板与增量缓存；[AI_TOOLING.md](AI_TOOLING.md)：测试目标与同步说明位置。
- `anlang/lib/std/gmap.anl`、`anlang/lib/std/gpq.anl`、`anlang/lib/std/gstrmap.anl`、`anlang/lib/std/gvec.anl`、`anlang/lib/std/gdeque.anl`：现状与实现参照；已实现路径 `anlang/lib/std/gset.anl` 与 `tests/gset_smoke.py`。
