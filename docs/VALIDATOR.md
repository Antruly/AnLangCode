# 验证器设计

- 状态：工作草案 0.1
- 日期：2026-12-19
- 依赖：[Core IR 与验证规则](CORE_IR.md)、[C 互操作与动态库](C_FFI.md)、[原始指针与原始内存](RAW_MEMORY.md)
- 测试覆盖：[验证测试用例](VALIDATION_TESTS.md)

本文把 [Core IR 与验证规则](CORE_IR.md) 中的 V1–V16 落成可实现的分析流程。验证器是编译器的可信计算基：它对每个函数独立检查，输入是 Core 模块和依赖接口的已验证摘要，输出是通过验证的 Core、供后端使用的事实清单和结构化失败。验证器不证明功能正确性，也不验证不安全代码和外部 C 代码的内部行为。

## 1. 输入与输出

输入包括：

- 当前模块的 Core 类型、函数、区域声明和接口约束；
- 当前模块导入的 `.anhi` 中公开类型布局、函数签名、效果、区域关系和安全分类；
- 当前模块使用的 `.anlbind` 绑定摘要和目标 ABI 描述哈希；
- 编译器构建标识和格式版本。

输出只有两种：

- **通过**：每个函数都有验证结果，包含后端可用的已证明事实、被消除的执行时检查、显式保留的检查、不安全边界清单和外部调用清单。
- **拒绝**：按稳定顺序排列的诊断列表。诊断绑定到节点和规则，不用自然语言作为接口。

验证器在任何内部错误、分析预算耗尽或格式不一致时停止并报告编译器内部错误，不能把未完成的分析当成通过。

## 2. 验证范围

- 类型、效果和所有权规则在**单态化后的具体函数**上验证。泛型定义的公开部分先做结构检查；每个具体实例化以“函数 ID + 类型实参 + 区域参数形状 + 目标 ABI 标识”为缓存键验证一次。
- 模块之间只通过 `.anhi` 交换摘要。验证器不读取被调函数体，也不依赖被调模块的内部实现。
- 生命周期和区域关系按函数签名、区域约束和调用点实例化检查，不做跨整个程序的生命周期求解。
- `requires`、`ensures` 和运行期断言不是内存安全前提。验证器不从这些声明推导初始化、边界或别名事实；除非它们对应显式检查及其错误分支，否则不能用于满足证明义务。
- 1.x Core 没有可变全局/静态存储；顶层或函数内 `(var ...)`/`(global ...)`/`(static ...)`/`(mutable ...)` 在结构检查前由 Core parser 以 `E_UNSUPPORTED`（消息 `mutable global declarations are not supported in AnLang 1.x`）拒绝，验证器不为此类形式定义转移规则或放行路径（见 [Core IR](CORE_IR.md) §3.1）。
- 不安全函数内的原始操作按 [Core IR](CORE_IR.md) 的放宽规则处理，但普通类型、效果、调用边界、不安全上下文、位置初始化和帧来源逃逸仍要检查；原始内存的运行时对齐、边界和释放后使用由解释器检测或属于原生 UB，验证器不做边界证明（完整规则见 [RAW_MEMORY.md](RAW_MEMORY.md)）。

## 3. 分析顺序

1. **结构检查**：类型和签名合法；局部槽和临时值唯一；基本块终结正确；跳转目标存在；临时值定义支配所有使用；枚举载荷投影只出现在匹配标签的分支；区域参数和约束引用有效。
2. **类型和效果检查**：每条指令的操作数类型匹配；调用参数与接口匹配；指令和调用的效果并集不超出函数声明；纯函数内没有分配、I/O、中止或任务操作。
3. **流敏感安全分析**：按控制流图计算位置初始化、临时值消费、贷款、引用来源、区域存活、静态事实和当前不安全上下文。规则 V1–V10、V13、V14 在这一阶段检查。
4. **退出和接口检查**：每条正常返回路径满足所有权消费、区域贷款结束、区域令牌关闭和返回值区域约束；调用点的区域和效果满足接口；规则 V11、V12、V15、V16 在这里完成。
5. **产物生成**：把已证明事实、保留的检查和审计清单附在验证后的 Core 上，交给后端。

这些阶段可以合并实现，但错误必须能对应到确定的规则编号和节点。

## 4. 分析状态的组成

每个程序点维护一个状态 `S`：

### 4.1 位置初始化树

局部槽的类型展开成位置树。字段和固定数组元素是子节点；单元类型是叶节点。

每个节点处于以下状态之一：

- `Uninit`：未初始化；
- `Init`：整个子树初始化；
- `Moved`：整个子树已被移走；
- `Partial`：部分子节点初始化，其余为 `Uninit` 或 `Moved`。

读取、复制和建立借用要求根位置为 `Init`。整体移动要求位置为 `Init`。移动字段只改变对应子树，祖先变为 `Partial`。写入未初始化位置把子树设为 `Init`；写入已初始化位置必须先显式消费旧值。动态下标访问不产生可移动位置，只有检查或证明后的引用。

### 4.2 临时的所有权状态

每个临时值记录定义点、类型和是否已消费。Copy 类型可以在定义后不再使用；Droppable 和 Linear 类型必须在离开作用域前被消费；引用和视图记录其来源贷款集合和区域。临时值不能被存储操作重复使用而未经显式复制或移动。
- `u8x16`/`u8x32` 使用独立的语义类型种类（不是整数，以 128/256 位宽度区分），按 Copy 值类型跟踪：可复制、可释放，不要求消费；临时值可被多个 `simd.*` 指令读取。它们只能作为 `simd.splat_u8`/`simd.splat_u8_32`/`simd.load_str16`/`simd.load_str32`/`simd.load_str16_unchecked`/`simd.load_str32_unchecked` 的结果或 `simd.eq/lt/gt/and/or/xor/not/extract/movemask/shuffle_u8/shr_u8/shl_u8` 的输入（二元与移位指令要求操作数同宽，`shr_u8/shl_u8` 的移位量为 `u32`）；普通算术、比较、`const`、`cast`、`print`/`eprint` 消费它时报 `E_TYPE_INVALID` 或 `E_TYPE_MISMATCH`。结构体和枚举字段类型解析遇到向量类型直接拒绝（`E_TYPE_INVALID`，消息分别为 `u8x16 is not allowed as a struct or enum field type` / `u8x32 is not allowed as a struct or enum field type`）。 `bytes.*` 缓冲原语的参数临时值按既有约定消费，且全部要求 `alloc` 效果；`bytes.as_string` 返回的 `string` 是指向缓冲内部的零拷贝视图，验证器不跟踪其别名生命周期，调用者须遵守文档契约（下一次修改该句柄或 `free` 之前有效、不得逃逸）。

### 4.3 贷款表

每个活动贷款记录：

- 贷款 ID、共享或独占；
- 来源位置或所有者（`own`、`shared`、区域槽位或已有引用）；
- 关联区域 `r`；
- 父贷款 ID（重借用时）；
- 路径上的活跃状态：确定活跃或可能活跃；
- 由它派生的引用值集合。

引用临时值和局部槽记录它可能来自的贷款 ID 集合。合并控制流时来源集合取并集。使用引用要求集合中每条可能来源在当前路径都确定有效；否则验证器保守拒绝。验证器不建立跨分支的贷款身份关联，分支局部借用应由前端在分支内结束。

### 4.4 区域环境

记录每个函数参数区域、帧区域、动态区域的存在状态和“长于”关系闭包。动态区域记录令牌是否已打开、是否已关闭、是否由哪个基本块创建。区域状态在分支间不一致时，合并点不能继续；这不是运行时错误，而是 Core 生成必须保证的确定所有权形态。

### 4.5 事实集合

事实是以临时值、常量、切片长度、变量版本或位置为原子的谓词，例如：

```text
i < len(s)
0 <= i
d != 0
not (d == -1 and n == MIN)
disjoint(p, q)
initialized(p)
region-live(r)
```

事实只允许由以下来源产生：

- 常量求值和类型已知长度；
- 支配当前点的 `switch` 分支对比较结果的约束，例如 `cmp.lt i, len` 为真分支引入 `i < len`；
- 已验证的类型和区域关系；
- 结构体不同字段、数组不同常量下标和不相交贷款链的结构性事实；
- 已验证检查的失败或成功分支。

v0.1 不提供用户 `assume` 指令。验证器只接受它自己能推出的有限事实；复杂算术关系由编译器规范化后再推导，不能凭文本或注释假定。位置被移动、写入或借用改变后，依赖旧位置版本的事实必须失效。

## 5. 控制流数据流

采用前向、流敏感的数据流分析，在每个基本块上应用指令转移函数，直到状态不动点：

- 初始化按“所有前驱都初始化”合并；任一前驱为未初始化或已移动时，合并后不能当作确定初始化。
- 贷款按“任一前驱可能活跃”合并，冲突检查对可能活跃的贷款也保守阻止访问；引用来源按并集合并，要求全部可能来源确定有效才允许使用。
- 区域打开和关闭是所有路径都必须一致的所有权形态；令牌已消费而另一路径未消费时，合并点是非法控制流。
- 事实在合并点取交集，只保留所有前驱都成立的事实。
- 循环先计算回边贡献的状态并迭代到不动点；不能因为第一遍到达循环头时状态干净就忽略回边。

不可达基本块不产生安全义务，但仍要通过结构检查。遇到诊断后，验证器可以继续分析其他独立函数；同一函数内可把失败结果标为受污染值并抑制派生错误，但不得据此接受该函数。

## 6. 各指令的转移

以下是影响状态的主要更新；其它计算的转移见 [Core IR](CORE_IR.md)。

- `copy P`：要求 `P` 为 `Init` 且是 Copy 类型；不改变 `P`；检查 `P` 上没有冲突的独占贷款。产生新临时值。
- `move P`：要求 `P` 为 `Init`；没有重叠的活动贷款；不得通过共享载荷、不可变引用/切片或只读原始指针移出；把 `P` 的子树标为 `Moved`，祖先为 `Partial`；临时值继承拥有义务。
- `store P, v`：要求 `P` 为 `Uninit` 或 `Moved` 且无重叠贷款；目标不得位于共享载荷、不可变引用/切片或只读原始指针；消费拥有值 `v`，把 `P` 置为 `Init`。
- `drop v`：要求 `v` 可释放且未被消费；标为已消费，递归清除其拥有内容。
- `borrow.shared P`：要求 `P` 为 `Init`、无重叠独占贷款、区域存活，且被借位置的生命周期（帧/来源引用区域）长于目标贷款区域（帧局部借用进形式/静态等更长区域报 `E_LOAN_OUTLIVES_REGION`）；新增共享贷款和引用值。
- `borrow.mut P`：要求 `P` 为 `Init`、没有任何重叠贷款、区域存活、生命周期覆盖目标区域，且 `P` 不位于共享载荷或不可变引用/切片中；新增独占贷款和独占引用。
- `reborrow`：从已有引用来源派生更短区域的贷款，登记父贷款（源引用带来源贷款时继承父贷款与键；源引用无来源贷款但为临时引用如 `capture.get` 时以 `@handle:` 源引用键登记贷款，使后续 `store`/`deref` 源引用与贷款冲突检查一致）；`reborrow.shared` 接受 `(ref ...)` 或 `(ref-mut ...)` 源、`reborrow.mut` 仅接受 `(ref-mut ...)` 源（否则报 `E_TYPE_MISMATCH` `reborrow source has the wrong reference kind`）；要求原来源有效且满足区域长度关系（源区域必须长于目标区域，否则报 `E_REGION_RELATION`）。
- `loan.end ℓ`：要求 `ℓ` 确定活跃、无活动子贷款、没有将来使用的派生引用；从当前路径状态移除。
- `own.take/drop`：要求句柄无重叠贷款且未消费；句柄指向的载荷存在活动贷款（包括 `shared.borrow` 或对 `(deref %h)` 的借用）时报 `E_LOAN_CONFLICT`；消费句柄并更新其内容。
- `shared.clone`：要求句柄存活且未消费（已消费临时值报 `E_INIT_READ`）；产生新的拥有句柄；不消费原句柄。`shared.drop` 消费句柄，并在载荷存在活动贷款时报 `E_LOAN_CONFLICT`。
- `shared.borrow`：要求共享句柄存活且未消费；新增绑定到句柄的共享贷款和只读引用；句柄在贷款结束前不得消费，载荷只读（`store`/`move`/`borrow.mut`/独占索引/`ptr.addr` 在类型检查阶段以 `E_TYPE_INVALID` 拒绝）。
- 通用 `drop`：临时值/位置的拥有内容递归释放；对句柄临时值同样检查载荷活动贷款并消费已消费临时值的重复使用。
- `region.open`：产生区域和令牌；记录其父区域是当前帧区域或声明的父区域。
- `region.alloc r v`：消费 `v`；要求区域存活且未关闭；登记分配和独占引用；检查区域约束。
- `region.close token`：要求令牌未消费、无活动子区域、无活跃引用或贷款指向该区域、无未消费的 Linear 内容；关闭区域并把令牌标为已消费。
- `index.checked`：不改变所有权；成功分支产生受边界保护的引用，失败分支产生错误值。
- `index.proven`：要求当前事实集合蕴含全部边界条件；产生可使用的引用，记录已满足义务。
- `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut`：按 `borrow.*`/`reborrow.*` 规则检查区域存活与重叠贷款（从 `SRC` 引用的来源贷款继承父贷款与键，或登记 `@ref:` 键），激活贷款并产生受该贷款约束的 `(result (ref ... T))`；`result.take-ok`、引用 `copy`/`move` 以及返回与借用实参同区域引用的 `call` 结果传播贷款来源，使 `loan.end`/`E_LOAN_END_LIVE_REF`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT` 覆盖元素引用；区域为函数形式区域参数（`(regions r)`）的贷款允许在函数返回时保持活跃，由调用方贷款生命周期约束；需要 `alloc` 效果（V11 `E_EFFECT_MISMATCH`）。
- 缓冲贷款与 `i64` 句柄来源（阶段 4e-2）：`bytes.borrow_elem.*` 贷款及对 `Vec`/`Iter` 位置的 `borrow.*` 贷款标记为缓冲贷款；验证器在每条指令的流敏感状态中跟踪 `i64` 句柄来源格 `FRESH`（本函数 `bytes.new`/`bytes.new_from_raw`）、`ALIAS(key)`（`Vec`/`Iter` 的 `buf`/聚合字段投影与经 `copy`/`move`/`store` 传播的可别名句柄）和 `UNKNOWN`（参数、非新鲜调用结果与 `FRESH`/`ALIAS`/`UNKNOWN` 控制流合并），`loan.end` 撤销贷款活跃性。共享缓冲贷款存活时，对匹配 `ALIAS(key)` 的写入/扩容/截断/释放/`take_string`（`bytes.set_*`/`store_*`/`reserve`/`set_len`/`truncate`/`free`/`append*`/`copy_*`/`xor_pattern*`/`append_raw`/`copy_to_raw`）以及消费 `Vec` 的操作报 `E_LOAN_CONFLICT [V5]`（`cannot mutate alias handle while a borrowed element reference is live`），只读 `bytes.*` 访问放行；独占缓冲贷款存活时写入一律拒绝，且对匹配别名的只读访问报 `E_LOAN_CONFLICT [V5]`（`cannot read alias handle while an exclusive element reference is live`）。`UNKNOWN` 句柄在任一活动缓冲贷款下写入/释放保守拒绝（`cannot mutate buffer while a borrowed element reference is live`），只读访问放行；`FRESH` 句柄在贷款作用域内仍可写/释放。存在活动缓冲贷款时，向摘要为“可能写入缓冲”的具体函数（递归跨单态化实例计算）传递匹配 `ALIAS(key)` 或 `UNKNOWN` 的 `i64` 实参同样报 `E_LOAN_CONFLICT [V5]`，只读辅助（`len_h`/`capacity_h`/`get_or_h`/`iter_remaining`/`valid`/`load_elem`）在共享贷款下允许、独占贷款下对别名实参拒绝；缺失摘要的间接/外部/函数指针调用保守视为可能写入。无活动缓冲贷款的函数不产生新诊断。
- `call`：检查接口签名、区域实例化、效果、实参消费和借用前提；返回值按接口类型加入临时值。
- `return`：执行第 8 节的退出检查；返回临时值被消费或复制。
- `abort`：终止当前路径，不要求后续消费义务，但已经发生的非法操作仍然报错。

`call.extern` 和不安全原始操作按第 9 节处理。

### 6.1 同步与线程内建的效果

`sync.*` / `thread.*` 内建没有新的所有权、贷款或区域转移；操作数临时值按普通 Copy 标量消费，结果为普通标量。验证器在效果检查阶段要求调用者声明的效果集合覆盖下表固定需求（内建指令与 `std.sync`/`std.thread` 包装调用均适用，包装调用按普通调用效果规则检查）：

| 内建 | 必需效果 |
|---|---|
| `sync.atomic_new_u64` / `sync.atomic_new_u32` / `sync.atomic_free` | `alloc task` |
| `sync.atomic_load_*` / `store_*` / `add_*` / `sub_*` / `cas_*` | `task` |
| `sync.mutex_new` / `sync.mutex_free` / `sync.condvar_new` / `sync.condvar_free` | `alloc task` |
| `sync.mutex_lock` / `mutex_try_lock` / `mutex_unlock` / `condvar_wait` / `condvar_signal` / `condvar_broadcast` | `task` |
| `sync.thread_id` | 无 |
| `sync.tls_get` / `sync.tls_set` | `task` |
| `thread.spawn` | `task`、`alloc` 以及被调函数值签名的全部效果 |
| `thread.join` | `task` |

- 在 `(effects)` 函数中，只有 `sync.thread_id` 可以直接调用；其余 `sync.*` / `thread.*` 内建均因缺少必需效果触发 V11 `E_EFFECT_MISMATCH`。
- S1/S2/S3a/S3b-a/S3b-b/S3b-c/S3b-d/S3b-e/S3b-f/S3b-g/S3b-h 闭包验证：`ANL_SEM_CLOSURE` 为线性非 Copy 值，`type_is_owned_temp` 要求临时值/局部恰好消费一次（`closure.drop`、`drop` 聚合字段、传参/返回/存储转移），作用域结束仍存活报 `E_UNCONSUMED_VALUE`，消费后使用报 `E_INIT_READ`；对无捕获规范化 `(fn ...)` 值 `drop` 报 `E_LINEAR_DROP`，`copy` 闭包值报 `E_TYPE_MISMATCH` `closure value is not Copy`。`capture.env` 要求 Copy 操作数为已初始化 Copy 位置、`(move P)` 操作数为已初始化位置并标记 moved（移动后使用/释放报 `E_INIT_READ` `use of moved local`），并检查 `alloc` 效果（缺失报 `E_EFFECT_MISMATCH` `closure construction requires alloc`）；`closure.make` 消费 `(capture-env ...)` 临时值；`capture.get` 读取已初始化 lift 环境（`(move T)` 槽结果为拥有值，let 后需消费）；`capture.set` 消费新值临时量并仅接受 `(move T)` 槽（Copy 槽报 `E_TYPE_INVALID` `cannot mutate copy capture`，S3a 共享借用槽报 `cannot mutate shared borrow capture`，S3b-a 可变借用槽报 `cannot mutate borrow-mut capture`）；S3a 共享 `(borrow r P)` 与 S3b-a 可变 `(borrow-mut r P)` 捕获要求 `P` 为已初始化局部位置、无冲突贷款（可变捕获以 `is_mut` 独占方式检查，与任何活跃共享/独占贷款重叠均报 `E_LOAN_CONFLICT`），登记贷款并在 `closure.drop`/聚合 `drop`/同步调用消费闭包时结束，源在贷款期间移动/释放/重绑/冲突重借报 `E_LOAN_CONFLICT` `place conflicts with an active loan`/`new loan conflicts with an active loan`，`capture.get` 对借用槽返回 `(ref r T)`/`(ref-mut r T)`，闭包类型区域声明未知/重复/保留名分别报 `E_UNKNOWN_NAME`/`E_DUPLICATE_NAME`/`E_TYPE_INVALID`，返回或聚合逃逸借用闭包报 `E_REGION_ESCAPE` `closure escapes captured region <r>`；`call.closure` 借用闭包（不消费，可重复调用），对含 move 或 borrow-mut 捕获的闭包按独占访问检查活跃借用冲突（`closure_has_move_captures()` 同时识别 `ANL_CAPTURE_MOVE` 与 `ANL_CAPTURE_BORROW_MUT`），检查闭包位置已初始化/临时值未消费，消费实参临时值，并把闭包类型的 `fn_effects` 并入调用者效果集合（缺失报 `E_EFFECT_MISMATCH` `indirect call requires effect ...`）；S3b-a/S3b-b 允许 Core 跨同步函数边界传递直接可变借用闭包值（`call`/`call.indirect`/`call.closure` 实参结束其携带的捕获贷款、消费闭包值临时量并清理 `cap_loans`，被调方必须消费参数，非直接聚合/容器实参仍按 `passing borrow-mut closures across functions is not supported in this version` 拒绝），（S3b-e 起本地聚合存储解禁，见后）当时仍拒绝聚合存储、嵌套捕获、返回/逃逸与 shared 句柄可变借用，并允许经投影解引用位置的 `store` 字段写入。S3b-c 起 lift 函数内对 `(borrow-mut NAME)` 捕获的重借降低为 `reborrow.shared`/`reborrow.mut` + `loan.end`：临时贷款绑定到捕获引用临时量（`@handle:` 键），重借作用域内通过捕获引用写入/读取（独占贷款）或写入（共享贷款）报 `E_LOAN_CONFLICT` `place conflicts with an active loan`，嵌套冲突重借报 `new loan conflicts with an active loan`，重借绑定在 `loan.end` 后仍被使用/返回报 `E_LOAN_END_LIVE_REF` `loan ends while a derived reference is still live`，对共享视图写入在检查阶段以 `E_TYPE_INVALID` 拒绝，非 Copy move-out/drop/capture-as-value 仍由前端稳定拒绝。S3b-d 外层闭包嵌套 move 捕获：`capture.env (move P)` 允许直接闭包值（`ANL_SEM_CLOSURE`）操作数，并把被移动闭包携带的 `cap_loans` 与原捕获贷款一起挂接到环境临时量（经 `closure.make`/`store` 归属外层闭包，`closure.drop`/消费调用/`drop` 结束并清理临时 `cap_loans`），源位置在外层闭包存活期保持 `E_LOAN_CONFLICT` 保护、释放/消费后可复用；`type_first_borrow_region` 与 `type_escapes_rec` 递归闭包捕获类型，使返回/逃逸外层嵌套闭包报 `E_REGION_ESCAPE` `closure escapes captured region <r>`；非闭包操作数或 `(borrow r P)`/`(borrow-mut r P)` 捕获嵌套闭包仍按 `nested closure captures of borrow-mut closures are not supported in this version` 拒绝，按值或借用捕获/内层 lift 捕获保持既有稳定诊断。S3b-e 聚合存储：`cap_loans` 改为按状态保存的 `local_caps`/`temp_caps`（复制与并集合并），`make.struct`/`make.enum`/`make.array` 汇集字段/元素操作数的捕获贷款，`store` 并入聚合局部，`move` 整值/投影/`deref` 在移动值持有聚合全部捕获闭包时把贷款集合转移到结果临时量并清空源局部（部分提取多个闭包之一时稳定 `E_UNSUPPORTED` `moving a borrow-mut closure out of an aggregate holding multiple borrow-mut closures is not supported in this version`），`drop`（局部与临时）与 `closure.drop`/消费调用结束时停用并清空；`type_contains_borrow_mut_closure`/聚合闭包计数递归 named struct/enum 字段，`expr_sem_type` 覆盖 `variant`/`result.ok-place` 投影，`type_first_borrow_region` 递归 named 类型使聚合返回逃逸报 `E_REGION_ESCAPE` `closure escapes captured region <r>`；聚合跨函数实参仍按 `passing borrow-mut closures across functions is not supported in this version` 拒绝，聚合返回/多闭包提取/match 与 slice 结果闭包保持稳定拒绝。S3b-f 内层嵌套可变借用捕获：`capture.env (borrow-mut r (deref %ref))` 贷款位置允许 `(deref %TEMP)`，validator 用 `expr_sem_type` 解析位置类型并登记 `@handle:%ref` 独占贷款；内层闭包 `closure.make`/`store`/聚合 `make.*` 把贷款经 `cap_loans`/`local_caps`/`temp_caps` 传播，`closure.drop`/消费调用/聚合 `drop` 结束贷款后外层捕获引用可再次使用；内层存活期外层 `(deref %ref)` 读取/写入/字段访问/重借/移动/释放按重叠键报 `E_LOAN_CONFLICT`，内层返回/逃逸按 `type_escapes_rec`/`type_first_borrow_region` 报 `E_REGION_ESCAPE`，重复 drop/使用已移动/未消费内层闭包沿用 `E_INIT_READ`/`E_UNCONSUMED_VALUE`；checker 对 `capture.env` borrow-mut 位置执行 `check_place_writable`（共享引用/共享载荷报 `E_TYPE_INVALID` `cannot mutate through an immutable reference`），并拒绝共享/非 borrow-mut 源构造内层闭包。S3b-g 扩展 `capture.env (move P)`：除直接 `ANL_SEM_CLOSURE` 操作数外，放行携带非空 `cap_loans` 集合的聚合位置（结构体/枚举/数组持有 borrow-mut 闭包），贷款集合并入外层环境 temp 并随 `closure.make`→`store` 继承到外层闭包局部，外层闭包存活期源访问冲突报 `E_LOAN_CONFLICT`，`closure.drop`/被调方消费调用/`drop` 恰好一次结束贷款并清空捕获集合；无贷款集合的此类聚合 move 捕获仍按 nested-capture 稳定拒绝。S3b-h 句柄载荷借用捕获：checker `check_capture_env_op` 对 `(borrow r P)`/`(borrow-mut r P)` 的 `(own T)`/`(shared T)` 句柄操作数取载荷 `T` 作为 `capture-env` 槽类型（`capture.get` 相应返回 `(ref r T)`/`(ref-mut r T)`，`(borrow-mut ...)` 对 `shared` 句柄含 `(deref %h)` 形式均报 `E_TYPE_INVALID` `cannot mutably borrow shared handle`）；验证器 `capture.env` 以源句柄位置（`$h` 或 `@handle:%h`）登记 `cap_sites` 贷款，句柄消费/移动按重叠键报 `E_LOAN_CONFLICT`（`own.take`/`own.drop`/`shared.drop` 对句柄临时量报 `handle cannot be consumed while its payload is borrowed`，`$h` 移动/释放报 `place conflicts with an active loan`），`closure.drop`/跨函数消费调用结束贷款后句柄可复用；第二冲突捕获报 `new loan conflicts with an active loan`。S3b-i 聚合实参跨同步函数：`call`/`call.indirect`/`call.closure` 的 `validator_reject_borrow_mut_container` 放行 `ANL_SEM_ARRAY` 与非 opaque `ANL_SEM_NAMED` 聚合实参（closure 临时量仍按 S3b-b 处理，其他非直接容器、`call.trait`/`call.dyn` 实参保持 `passing borrow-mut closures across functions is not supported in this version` 拒绝）；实参临时量消费并停用/清理其 `cap_loans` 临时捕获集合，调用方源贷款在调用指令前保持活跃（中间访问报 `E_LOAN_CONFLICT`）、调用后结束并可复用源，移动后的聚合实参/参数使用报 `E_INIT_READ`；被调方聚合参数须消费否则 `E_UNCONSUMED_VALUE`，返回或逃逸聚合报 `E_REGION_ESCAPE`；`transfer_move_cap_loans` 对无 `cap_loans` 的聚合参数也按类型闭包计数拒绝多闭包单提取（`moving a borrow-mut closure out of an aggregate holding multiple borrow-mut closures is not supported in this version`），`drop`/聚合 `drop`/`closure.drop` 与消费调用结束贷款。lift 函数是普通已检查函数，闭包体效果相对闭包声明在 lift 函数内以 V11 检查；`closure.drop` 将局部位置标记为已移动或消费临时值，拥有捕获槽由运行时逆序释放。
- S3b-j `match` 结果闭包验证：沿用 `store`/`move`/分支 `local_caps` 并集与 `transfer_move_cap_loans` 把 match 隐藏结果槽和 joined 临时量/接收局部的独占捕获贷款（`(borrow-mut r P)`）跨分支转移并在 `closure.drop`/消费调用/聚合 `drop` 时恰好一次结束，`result.make-ok` 传递载荷 `cap_loans`，源在结果存活期访问/释放/重借/第二独占捕获报 `E_LOAN_CONFLICT`（V5），结果 double drop/use-after-move 报 `E_INIT_READ`，未消费报 `E_UNCONSUMED_VALUE`，返回/聚合逃逸报 `E_REGION_ESCAPE`，多闭包单提取保持 `E_UNSUPPORTED`。
- `(effects task)` 函数可以调用仅需 `task` 的内建，但不能调用 `*_new`/`*_free` 或 `thread.spawn`（缺少 `alloc`）；这些操作要求 `(effects alloc task)` 或超集。
- `thread.spawn` 的效果并集为 `{task, alloc} ∪ E`，其中 `E` 取 `%f` 的函数值类型效果集合；调用者未覆盖 `E`（例如 `io` 工作函数）同样报 `E_EFFECT_MISMATCH`。工作函数签名/参数类型错误属于类型检查阶段的 `E_TYPE_MISMATCH`，不在效果阶段报告。
- 安全句柄 API（`sync.atomic_*`、`mutex_*`、`condvar_*`、`tls_*`、`thread.*`、`sync.thread_id`）不要求不安全上下文；当前版本未开放 `sync.raw_*` 原始内存原子操作。

## 7. 事实和证明义务

每条已证明形式的指令生成一个义务。验证器在指令点检查义务是否由支配该点的事实集合和结构关系蕴含：

- `index.proven` 需要 `0 <= i < len(P)`；`len(P)` 来自固定数组长度或已验证切片长度。
- `div.proven`、`rem.proven` 需要除数非零，并在有符号最小值和 -1 的组合上证明不溢出。
- 指针运算、未检查访问和外部调用不是“已证明形式”，它们属于不安全操作，只能在不安全上下文出现。

如果事实不能由允许的来源推出，必须报告缺失证明，不能凭若分支或“通常成立”接受。被证明的指令生成一条 `fact` 记录，说明使用了哪些事实、证明消除了哪个运行时检查。后续后端删除对应检查时只能引用这条记录。

证明义务和运行期契约是两件事：`check.cond` 在失败分支中止或进入错误路径，它不会为后续的 `index.proven` 自动提供事实，除非控制流明确沿成功分支继续并让验证器推导出该事实。失败路径按显式分支检查。

## 8. 函数边界和退出规则

函数入口状态：

- 参数位置全部为 `Init`；
- 引用参数按其声明区域有效，并携带由调用方保证的区域关系；
- 拥有参数尚未消费；区域参数和帧区域存活；贷款集合为空。

函数出口检查每条正常 `return` 路径：

- 返回值只消费一次；返回值中的引用区域只能是参数区域或静态区域，且满足接口声明的约束。
- 当前帧内的局部 Droppable、Linear 值和拥有临时值全部已消费、移动、存储或随返回值离开。
- 帧内和动态区域内没有仍活跃的贷款或存活的引用；动态区域令牌已消费。声明在函数 `(regions r...)` 中的形式区域参数上的贷款（例如 `get_ref`/`get_mut` 内部由 `bytes.borrow_elem.*` 建立、且结果引用区域映射到调用者区域的贷款）不属于帧/动态区域，允许在返回时保持活跃。
- 帧区域没有引用逃逸到返回值。
- 返回类型与接口一致，效果集合未超限。
- 指向当前函数帧局部/参数的原始指针不得作为返回值逃出调用帧（`E_REGION_ESCAPE`）；把帧来源指针写入静态/更长生存储同样拒绝。指针经 `ptr.to_u64` 转成整数后的逃逸无法静态追踪，由不安全契约负责。

`abort` 路径不要求完成这些消费义务；运行时回收任务拥有的区域，未关闭的 Linear 外部资源由进程退出或任务清理策略处理，不属于语言内存安全。验证器仍要检查中止前指令本身的规则。

## 9. 不安全上下文和外部调用

- 不安全函数体和 `unsafe` 块内的原始内存操作不做边界、别名、初始化和生命周期证明；普通类型和效果仍检查。验证器只保证 `ptr.*` 指令位于不安全上下文，不证明地址有效、对齐或位于活动分配内，也不证明 `ptr.load`/`ptr.store` 不违反有效类型规则。
- 原始指针上下文规则：`ptr.addr`、`ptr.load`、`ptr.store`、`ptr.offset`、`ptr.to_u64`、`ptr.from_u64`、`ptr.null`、`ptr.is_null`、`ptr.eq` 以及含指针聚合的字段读取/构造/写入必须位于 `(unsafe ...)` 或 `(safety unsafe)` 函数内，否则报 `E_UNSAFE_CONTEXT`。`.anl` 中的 `(addr PLACE)`、`(eq ...)`/`(ne ...)` 与布局内建在降级时遵循同一规则；`sizeof`/`alignof`/`offsetof` 是安全无效果的编译期常量，不需要 `unsafe`。
- `ptr.addr` 的位置限制：`PLACE` 必须是可寻址位置（局部/参数 `$name`，可带字段或固定数组下标投影），基位置不能是 `(deref ...)`；常量、调用结果、临时值和 `ptr.load` 结果报 `E_PLACE_INVALID`；目标位置未初始化或已移动/部分移动报 `E_INIT_READ`/`E_PARTIAL_MOVE`。取地址不读取也不移动目标值。
- 单向弱化：`(ptr-mut T)` 可在赋值、初始化、调用实参、`make` 字段初始化和 FFI 实参位置匹配 `(ptr T)`；反向或将目标类型不同的指针（即使宽度相同）互相匹配报 `E_TYPE_MISMATCH`。`ptr.store` 要求 `(ptr-mut T)` 目标；`ptr.from_u64`/`ptr.null` 产生 `(ptr-mut T)`。
- 原始指针是 Copy、无释放义务；显式 `drop` 报 `E_LINEAR_DROP`。`ptr.addr` 结果带帧来源标记：直接作为返回值逃逸报 `E_REGION_ESCAPE`；写入静态存储或更长生命周期分配保守拒绝；传给 `call.extern`/`call.fnptr` 视为调用期借用，不报错但记录到不安全边界审计清单。含指针聚合的普通局部读写、构造和字段投影同样受不安全上下文限制，`shared` 载荷递归拒绝原始指针，`own` 私有载荷允许。
- 运行时原始内存陷阱（空解引用、越界、未对齐、读取未初始化内存、释放后使用、未知外部分配）不是静态诊断码，不进入 `ANL_DIAG`；参考解释器以稳定的 `raw memory error: ...` 分类消息失败退出，原生后端对应未定义行为。验证器不得因为某条路径在解释器中会陷阱而接受或拒绝代码，正例也不得依赖这些陷阱。
- 构造或恢复安全类型的边界操作必须带有不安全标记，并记录其所在函数、块和接口断言。验证器从此位置开始把结果当作安全值，不追溯内部证明。
- `call.extern` 要求调用点位于不安全上下文，实参和返回值满足绑定声明，调用效果属于当前函数允许的效果集合。外部函数指针的区域必须当前有效。
- 绑定声明的效果不重新推导；`unknown` 按保守集合处理。验证器检查包装函数是否遵守声明，但对绑定断言的真实性不作证明。`lib.close` 必须满足 V16 的存活函数指针和调用检查。
- 不安全块不能绕过所有权和类型规则去操作普通安全值；需要原始操作时显式转换，且该转换为被审计边界。

## 10. 诊断和恢复

每个诊断至少包含：

- 稳定错误码、违反的规则编号（V1–V16）和规则类别；
- 源版本哈希、模块、函数、基本块和主节点；
- 未满足的义务：期望条件、实际状态、来源位置或临时值；
- 相关节点和因果信息：哪条指令移动、借用或关闭导致了冲突；
- 可选的未验证修复候选。

错误输出按函数、基本块、节点和错误码确定性排序，不受并行分析顺序影响。同一根因导致的派生错误必须合并或抑制。分析遇到错误后可以采用污染状态继续查找独立错误，但该函数必须保持拒绝。

## 11. 输出给后端的事实

验证通过后，后端只能假设验证结果中显式列出的内容：

- 每个被证明的边界、除法和区域约束及其依赖事实；
- 哪些检查已由证明消除，哪些检查仍以显式指令保留；
- 函数入口已经成立的类型、区域和所有权前提；
- 每个不安全边界、外部调用和签名断言的位置。

后端不能根据名称、注释、运行期契约或“这个分支看起来不可能”推断额外事实。新增优化若需要新事实，必须扩展验证器并产生新的显式记录。

## 12. 复杂度和实现注意

- 每个函数独立分析，控制流迭代使用标准工作表；具体复杂度取决于状态大小和循环回边数量，不对最坏情况作线性保证。
- 局部数组的初始化状态按固定元素跟踪；元素很多时可用区间压缩，但不得放弃正确性。动态下标不能用于移动或写入位置，只产生受检查的引用。
- 贷款和事实集合必须有上限；达到实现上限时报告编译器资源错误，不能静默降级为接受。
- 验证器不得因为输入畸形而崩溃；所有数组访问、整数运算和反序列化都按不可信输入处理。
