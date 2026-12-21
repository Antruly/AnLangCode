# trait / impl / 约束系统设计 v0.1（BA-005 设计先行）

- 状态：设计冻结（设计先行，2026-12-22，分支 `feat/traits-spec`）
- 范围：`(trait ...)`、`(impl ...)`、`(where ...)`、`(bounds ...)` 的语法与当前解析现状，v1 静态单态化分派语义，coherence 与孤儿规则，与泛型/函数值/区域/FFI 的交互，解释器与 LLVM 双后端实现计划，明确的非目标，错误码表与迁移路径。
- 本阶段不实现 trait 约束求解、`impl` 块或任何动态分派，也不改变现有运行语义；阶段 2 的实现留给后续独立变更。当前已实现且由 `make traits-spec-test`（`tests/traits_spec_smoke.py`）固化的是**保留语法的稳定诊断契约**，以及现有 generics/fnvalues 正例在解释器与原生后端的回归。
- 相关文档：[GENERICS.md](GENERICS.md)（§3.4）、[ANL_FORMAT.md](ANL_FORMAT.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)、[C_FFI.md](C_FFI.md)、[LANGUAGE_COMPLETION.md](LANGUAGE_COMPLETION.md)。

## 1. 状态与范围

当前版本（v1）的语言实现只有**显式泛型与单态化**：模板声明通过结构检查，调用点必须写 `(call (inst NAME TYPE...) ...)` 或 `(fnref (inst NAME TYPE...))`，然后前端按具体类型实参生成闭合实例，再对具体 Core 执行类型/效果/所有权/区域检查、解释执行与 LLVM 代码生成（见 [GENERICS.md](GENERICS.md)）。类型参数没有约束，模板体中对 `T` 的操作只在实例化后检查。

trait/impl/约束系统的设计目标是在**不引入运行时多态**的前提下，为泛型模板补充编译期契约：

1. 在模板签名中声明所需的静态能力（`(bounds (Trait T))` / `(where (Trait T))`），把“该类型必须支持哪些操作”前移到模板结构与实例化检查。
2. 用 `(trait ...)` 声明能力接口，用 `(impl ...)` 为具体类型提供实现；每个 `(call.trait ...)` 在单态化阶段被解析为唯一的 `impl` 方法并改写成普通具体 Core 调用。
3. 用 coherence / 孤儿规则保证一个程序（含导入模块）内每个 `(trait, type)` 只有唯一实现，且实现归属明确。
4. 解释器与 LLVM 后端继续只消费同一份单态化后的具体 Core，因此不需要新的运行时指令、虚表、类型标签或字典参数。

本文件是设计文档，不是已完成能力声明。阶段 2 落地前，任何保留语法都必须继续产生与 §2 一致的 `E_UNSUPPORTED` 诊断；能力矩阵中 generics 行保持 `partial`。

## 2. 保留语法与当前解析现状

### 2.1 保留语法形态

以下形态自 v1 起保留，阶段 2 的实现不得破坏既有 `(type-params ...)`、类型应用 `(Ctor T...)`、`(call (inst ...))`、`(fnref (inst ...))`、`(regions ...)`/`(outlives ...)` 与函数值语法；`(bounds ...)`/`(where ...)` 只作为可选附加子句出现：

```text
(trait Eq
  (fn eq (params (a Self) (b Self)) (ret bool) (effects)))

(impl Eq u64
  (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))

(fn find
  (type-params (T))
  (bounds (Eq T))
  (params (haystack (slice r T)) (needle T))
  (ret (Option u64))
  (effects)
  ...)
```

阶段 2 当前的表面语法决定如下（实现阶段可在不破坏这些约束的前提下细化解析器）：

- **trait 声明**：顶层 `(trait NAME (fn METHOD (params ...) (ret ...) (effects ...))...)`；trait 名为 `[A-Za-z][A-Za-z0-9_]*`，在同一模块内唯一；方法名为 `[a-z][a-z0-9_]*`，在同一 trait 内唯一。v1 阶段 2 的 trait 只包含必需方法签名，允许在参数/返回/函数类型中使用 `Self`；不包含关联类型、关联常量、默认方法体、trait 级类型参数、supertrait 或泛型方法。每个方法可带与普通函数一致的 `(regions ...)`/`(outlives ...)` 子句，但方法本身不得带 `(type-params ...)`、`(bounds ...)`、`(where ...)` 或 `(export c)`。
- **impl 块**：顶层 `(impl TRAIT TYPE (fn METHOD ...)...)`；`TRAIT` 必须引用已声明的 trait，`TYPE` 必须是闭合的具体类型（标量/`bool`/`string`、具体命名的 struct/enum 或带具体实参的类型应用；不可是 `(ref ...)`/`(slice ...)`/`(fn ...)`/`(rawptr ...)`/`(own ...)`/`(shared ...)` 或未绑定类型参数）。v1 阶段 2 只接受具体 impl，不支持 blanket/泛型 impl、negative impl 或 specialization；`impl` 方法名集合必须与 trait 的必需方法集合完全一致，类型、参数顺序、返回类型、`(regions ...)`/`(outlives ...)` 形状、效果集合与安全属性在把 `Self` 替换为 `TYPE` 后必须完全匹配（区域名按 alpha 等价比较）。
- **bounds / where 子句**：函数签名中出现在 `(type-params ...)` 之后、`(regions ...)` 之前的可选子句。`(bounds (TRAIT TYPE)...)` 与 `(where (TRAIT TYPE)...)` 是同一组约束义务的等价写法；同一签名最多写其中一个（同时写两个报 `E_TYPE_INVALID`）。每个义务的 `TRAIT` 必须引用已声明 trait，`TYPE` 是当前作用域内的合法类型表达式（模板中通常包含类型参数，例如 `(Eq T)`）。顶层 `(where ...)` 不属于支持范围，仍按保留语法拒绝。
- **静态方法调用**：模板体通过 `(call.trait TRAIT METHOD ARG...)` 调用约束方法；若 `Self` 无法从实参唯一确定，允许显式类型形式 `(call.trait (TRAIT TYPE) METHOD ARG...)`。方法调用的接收者/参数按普通函数的复制/移动与区域规则处理，不做隐式方法语法糖、自动引用、自动解引用或部分应用。这个形式是阶段 2 新增的显式静态分派入口，不会产生任何运行时查找。
- **可见性与导出**：trait 与 impl 只依赖源码/模板接口跨模块传播；impl 方法生成为内部具体函数（保留前缀 `anl_impl_`，用户不得使用该前缀，冲突报 `E_DUPLICATE_NAME`），不作为 `(export c)` 导出。带 bounds 的函数继续像泛型函数一样禁止 `(export c)`（`E_TYPE_INVALID`）。

### 2.2 当前解析与诊断契约（已实现）

当前编译器在 `.anl` 前端（`src/text/frontend.c`）、Core 文本解析器（`src/text/parser.c`）与导入展开器（`src/text/anl_imports.c`）中把保留语法统一拒绝为 `E_UNSUPPORTED [TYPE]`，在名称解析、类型/效果检查、验证、解释器与 LLVM 后端之前终止：

| 触发形式 | `.anl` / Core 位置 | 稳定消息（`E_UNSUPPORTED [TYPE]`） |
|---|---|---|
| trait 声明 | 顶层 `(trait ...)`；Core `(types (trait ...))` | `trait declarations are not supported in this version` |
| impl 块 | 顶层 `(impl ...)`；Core 顶层或 `(types (impl ...))` | `impl blocks are not supported in this version` |
| bounds 子句 | 函数签名中的 `(bounds ...)`（含空 `(bounds)`、位置错误、未知 trait 名） | `trait bounds are not supported in this version` |
| where 子句 | 顶层 `(where ...)` 与函数签名中的 `(where ...)` | `where clauses are not supported in this version` |

契约细节：

- 诊断格式为 `E_UNSUPPORTED [TYPE] at <line>:<column>: <message>`，`--json` 时输出 `{"code":"E_UNSUPPORTED","rule":"TYPE",...,"message":"<message>"}`。
- `parse`、`check`、`run`、`emit-llvm`、`build`、`native-run`、`ffi-check` 等命令在进入实例化/解释执行/LLVM 之前一致失败；`run` 不产生程序 stdout，`emit-llvm`/`build` 不写出目标文件，也不调用 `clang`。
- 保留语法在带 `import` 的入口与被导入 `.anl` 模块中同样被拒绝（导入展开器先于重写扫描顶层 `trait`/`impl`/`where` 与函数签名 `bounds`/`where`，返回相同错误码与消息；导入诊断位置按既有 `ANL-IMPORT` 约定为 `1:1`）。
- 保留语法优先于语义检查：空的 `(bounds)`、未知 trait `(bounds (NoSuch T))`、写在 `(params ...)` 之后的 `(bounds ...)` 仍报告上表消息，而不是名称/类型诊断。
- 上述契约由 `tests/generics_syntax_smoke.py`、`tests/language_completion_smoke.py` 与 `tests/traits_spec_smoke.py`（`make traits-spec-test`）共同固定；`tests/traits_spec_smoke.py` 同时对 `.anl` 与 `.anlir`、被导入模块、JSON 诊断、全命令一致性与正例双后端回归做检查。
- 现有 generics/fnvalues 正例（`tests/cases/generics_positive*.anl`、`generics_parity_container.anl`、`generics_callbacks_backend_inline.anl`、`generics_interp_*.anl`、`fnvalues_apply.anl`、`fnvalues_fold.anl`）在解释器与原生后端继续通过，不因本设计或保留语法拒绝而改变输出。

## 3. v1 静态单态化分派语义

### 3.1 不变量

阶段 2 保持现有编译管线不变量：**类型/效果/所有权检查、验证器、解释器与 LLVM 后端只处理闭合的具体 Core**。trait 解析、coherence 检查与 bound 求解全部发生在单态化阶段之前或之中；求解完成后，所有 `(call.trait ...)` 都被改写为对具体 impl 方法函数（普通 Core `call`）的直接调用，所有 `(fnref (inst F T...))` 也改写为具体实例符号。运行时不保留 trait 名称、约束字典、vtable、类型标签或动态查找路径。

### 3.2 约束义务与求解

1. 模板声明中的 `(bounds ...)` / `(where ...)` 在结构检查阶段被规范化为一组有序义务 `(Traits, Type)`（去重后按源码顺序保存）。义务中的类型参数对应模板的 `(type-params ...)`；对义务中出现的每个 `Traits` 检查 trait 存在且已导出/可见。
2. 每次显式实例化 `(call (inst F T1...Tn) ...)` 或 `(fnref (inst F T1...Tn))`，以及由递归实例化产生的请求，都把义务中的类型参数替换为具体实参，得到闭合义务集合。每个闭合义务 `(Trait S)` 必须在当前程序合并后的 impl 表中找到**唯一**匹配实现；找不到报 `E_TRAIT_BOUND`（规划码），找到多个（违反 coherence）在声明阶段已报 `E_IMPL_CONFLICT`（规划码）。诊断同时列出模板声明位置、实参替换后的义务、以及完整实例化链（复用现有 `in instance ... (from ...)` 上下文）。
3. 实例体内 `(call.trait TRAIT METHOD args...)` 的检查顺序固定：
   - 若写显式类型 `(call.trait (TRAIT TYPE) METHOD args...)`，先把 `Self` 绑定为 `TYPE`；
   - 否则根据 `METHOD` 在 trait 中的签名，用具体实参类型统一确定 `Self`（`Self` 只出现在返回类型或不存在于参数中时无法唯一确定，报 `E_TYPE_INVALID`，要求显式 `(TRAIT TYPE)` 形式）；
   - 检查 `TRAIT` 是当前作用域内的 trait；对闭合类型 `S` 查找唯一 `impl` 并取方法符号；
   - 检查实参个数、类型、效果并集与区域关系与替换 `Self := S` 后的方法签名一致；
   - 将调用改写为具体 impl 方法调用，并把它视为普通调用参与后续所有权/区域/效果检查。
4. 若模板的方法调用出现在带约束的模板体中，未声明相应 bound 时在模板结构检查阶段报 `E_TRAIT_BOUND`（`METHOD` 不在当前可见 trait 集合/该类型参数的约束集合中），不得等到某个具体实例化才偶然通过。没有 bounds 的既有模板保持现有“实例化后检查”语义。
5. 约束求解只依赖闭合类型与全局 impl 表，不做类型推断、不做隐式转换、不改变 Copy/线性语义；`T` 的 `Self` 只做名义替换。单态化终止性与预算沿用现有规则（深度 32、单模块唯一实例数 1024、实例键与缓存确定性，见 [GENERICS.md](GENERICS.md) §4.5/§5.5），并在实例键/`.anh` 契约哈希中加入 trait 与 impl 的规范化指纹（§5.1）。

### 3.3 改写与命名

- 具体 impl 方法生成为普通 Core 函数，符号使用保留命名空间 `anl_impl_`，编码规则与现有 `anl_mono_` 的模块/名字/类型编码一致且无歧义，例如 `anl_impl_<module>__<trait>__<type>__<method>`；同名冲突报 `E_DUPLICATE_NAME`。
- 实例化后的 `(call.trait ...)` 不保留在 Core/LLVM IR 中；对 `(fnref (inst F T...))` 的求解成功后，其结果与普通具体实例函数值完全相同（仍需遵守函数值的静态性与下方区域限制）。
- 确定性：trait、impl 与义务按源码声明顺序处理；实例发射按符号字典序；同一输入重复 `lower`/`emit-llvm`/`build` 产生逐字节相同的具体 Core 与 IR。冲突、未满足约束与歧义诊断按模板/实例位置稳定排序。
- 阶段 2 不要求修改解释器或 LLVM 后端的指令集：它们只看到 `call`/`fnref` 与普通函数定义。若阶段 2 需要在 Core 中保留 trait 声明用于 `lower` 互操作或接口生成，这些声明只能在单态化前的中间 Core/.anh 模板段存在，不得进入运行时模块。

## 4. Coherence 与孤儿规则

### 4.1 Coherence（全局唯一与重叠检查）

- 一个程序（入口模块与经受控导入合并的全部模块）中，对任意 `(Trait, Type)` 最多存在一个匹配 impl。同一 `(trait, type)` 的两个 impl（无论在同一模块还是不同模块）报 `E_IMPL_CONFLICT`。
- 具体 impl 的 `Type` 不同即不同实现；对具体类型应用 `(Ctor A...)` 按规范化类型结构比较。v1 阶段 2 不接受泛型/blanket impl，因此不存在需要统一（unification）排重的模式重叠；若未来扩展泛型 impl，必须先实现模式统一并继续拒绝任何可重叠的 impl（不得用顺序/优先级静默选择）。
- 检查在结构/接口合并阶段完成，先于任何实例绑定求解；冲突必须指向两个声明位置（跨模块时注明模块 ID）。
- impl 方法集合与签名一致性是 coherence 的前置条件：缺方法、额外方法、参数/返回/区域形状/安全属性不一致报 `E_TRAIT_METHOD`（规划码），仅效果集合不一致报 `E_EFFECT_MISMATCH`。

### 4.2 孤儿规则（归属限制）

- 模块级归属规则：`impl TRAIT TYPE` 只在满足以下至少一项时允许：
  1. `TRAIT` 在当前模块声明；或
  2. `TYPE` 的头部名义类型构造器在当前模块声明（标量、`bool`、`string` 视为外来内建类型，不满足本项；类型应用 `(Ctor A...)` 以 `Ctor` 的声明模块为准）。
- 若 trait 与头部类型都来自其他模块，报 `E_ORPHAN_IMPL`（规划码）。该规则防止下游模块为两个外来实体添加实现而在组合时与上游/其他下游实现冲突。
- 导入模块贡献的 impl 视为该模块接口的一部分；合并时按全局 coherence 检查，不允许调用方再为同一 `(trait, type)` 追加实现。私有 trait/impl 不得进入 `.anh` 或跨模块 impl 表；公开 trait/impl 才随接口传播。
- 阶段 2 的具体 impl 类型已经限制为闭合具体类型，因此孤儿检查只需检查头部声明模块；未来泛型 impl 必须对头部类型模式执行同一规则。

## 5. 与泛型、函数值、区域与 FFI 的交互

### 5.1 与泛型

- 显式实例化是唯一入口：没有类型推断、默认类型实参或隐式 trait 选择；`(inst F T...)` 的实参个数与既有规则一致。每层实例化链都重新检查该层的约束义务；递归实例化只要替换后产生新闭合义务且不满足就报 `E_TRAIT_BOUND`，不会退化为无限展开。
- `(type-params ...)`、`(inst ...)` 与类型应用语法保持逐字节兼容；不带 bounds 的模板行为不变（仍按实例化后具体检查）。带 bounds 的模板在结构检查阶段就拒绝未约束的 trait 方法调用，错误包含模板位置。
- 跨模块导入：`anl_imports.c` 在阶段 2 保留并重写 trait/impl 声明及 `(bounds ...)`/`(where ...)`，公开 trait/impl 进入 `.anh` 的新可选段（非 trait 模块的输出保持逐字节不变）；缺失 trait 或接口不一致沿用现有接口校验错误路径。导入模块的实例化仍走同一求解器与诊断实例链。
- `.anh` 契约哈希纳入 trait 方法签名、bounds 与 impl 表（trait/模块/类型/方法签名规范化文本）；impl 方法体属于代码生成哈希。`.anlinstcache`/`.anlcache` 缓存键相应加入 trait/impl 契约哈希与所用 impl 的身份，使只改某一个 impl 方法体时只失效受影响实例，而增删/修改 impl 或 trait 签名会改变依赖实例的契约并触发重新检查。非 trait 程序的 `.anh`、缓存格式与输出保持兼容。

### 5.2 与函数值

- 函数值保持 v1 的静态、无捕获语义：`fnref`/`call.fn` 只能是具体函数或已满足约束的 `(fnref (inst F T...))`；通过实例化后，带 bounds 模板的函数值就是普通具体函数指针，无隐藏字典参数。
- `call.trait` 只产生直接静态调用；trait 方法不能被当作第一类方法值（没有绑定接收者的方法值、部分应用或方法名 `fnref`）。需要把某个约束操作作为回调传递时，写一个显式的具体包装函数并在其中调用 `(call.trait ...)`，再对包装函数取 `(fnref wrapper)`；包装函数照常受纯效果/参数类型检查。
- trait 方法签名中的函数类型参数按现有 `(fn (params ...) (ret ...) (effects ...))` 精确匹配；不接受闭包、捕获或函数值 ↔ C 函数指针互转。函数值带 `(regions ...)`/`(safety unsafe)` 目标仍报 `E_UNSUPPORTED`，trait 实现不绕过该边界。

### 5.3 与区域

- 阶段 2 的 trait 方法签名可复用现有 `(regions r1 ...)`/`(outlives r1 r2)` 形状，并可在 `(ref r T)`/`(ref-mut r T)`/`(slice ...)` 等位置使用 `Self`；bounds/where 子句位于 `(type-params ...)` 之后、`(regions ...)` 之前。impl 方法必须声明与 trait 方法 alpha 等价的区域形状与 outlives 关系（Substitution `Self := TYPE` 后逐项匹配），否则报 `E_TRAIT_METHOD`。
- 单态化后的 `call.trait` 变普通具体调用，参数中的引用/切片与接收者所有权原样传递；借用贷款、区域逃逸、别名冲突与可变借用规则完全由现有验证器对具体调用检查，trait 不新增隐式生命周期、不延长/缩短贷款、不做隐式复制或克隆。
- trait 声明本身没有 lifetime/region 参数（无 HRTB）；impl 目标类型不能是 `(ref ...)`/`(slice ...)`；对带区域参数的方法取 `fnref` 继续按现有规则报 `E_UNSUPPORTED`。

### 5.4 与 FFI / C ABI

- trait 不改变 `unsafe`/FFI 边界：impl 方法内的 extern 调用仍需 `(unsafe ...)` 与正确效果声明；trait 方法不授予 unsafe 权限，`(safety unsafe)` 实现不满足安全 trait 方法签名，trait 方法与 impl 方法都不得 `(export c)`。
- 带 bounds 的函数与现有泛型函数一样不能 `(export c)`，签名涉及 trait 对象/约束的类型不能跨 C ABI；trait/impl 不参与 `.anlbind` 声明，也不能把 C extern、回调指针或 `fnptr` 当作 trait 实现。C 侧只能看到普通导出函数或既有 ABI 入口。
- 运行时布局没有变化：trait 不引入 vtable、胖指针或类型标签，impl 目标是具体类型时沿用现有布局/对齐；`repr(C)`/FFI 标量与聚合规则不变。`unsafe` trait 签名/原始指针参数继续受现有 rawptr 与 FFI 检查限制。
- `.anh` 文本模板段可记录公开 trait/impl 供 AnLang 源码导入；原生 ABI（`.anlo`/`.anl.so`）继续拒绝公开泛型/trait 声明，直到 BA-004 的原生泛型 ABI 扩展另行设计，不得在 native ABI 中静默导出 trait 分派符号。

## 6. 解释器与 LLVM 双后端实现计划

核心原则：**trait 分派在单态化阶段完全消除**，解释器与 LLVM 后端接收同一份具体 Core；任何未满足约束、孤儿、冲突或方法签名错误都在进入后端前报错。因此双后端不需要各自实现分派逻辑，只需验证具体 impl 函数的普通调用语义一致。

| 阶段 | 改动范围 | 内容与验收 |
|---|---|---|
| 2A 语法/结构检查 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/text/format.c`、`src/text/summary.c` | 接受并结构化表示 `trait`/`impl`/`bounds`/`where`，校验名称、方法集合、位置、具体 impl 类型限制与保留前缀；把保留语法的 `E_UNSUPPORTED` 仅扩展到阶段 2 尚未支持的子形式；导入展开保留/重写 trait/impl/bounds。测试覆盖 `.anl`/`.anlir` 语法正反例与 `parse`/`lower` 保真；本文件 §2 的当前契约测试随实现同步迁移。 |
| 2B 求解/coherence/改写 | `src/validate/check.c`、`src/validate/semantic.h`（及必要的前端单态化辅助） | 建立 trait/impl 表，执行孤儿/重叠/方法签名检查；在现有单态化工作队列中求解约束义务，生成 `anl_impl_` 具体函数并把 `call.trait`/`fnref (inst ...)` 改写为具体调用；诊断包含模板位置与实例链，预算/缓存键确定性。测试覆盖满足/不满足约束、传递实例链、孤儿、冲突、方法签名/效果/区域不匹配。 |
| 2C 接口与缓存 | `.anh` 生成/校验路径、`src/abi/dual_abi.c`（仅文本模板/接口部分）、`src/main.c`、缓存指纹 | 为公开 trait/impl 增加可选版本化段落与规范化契约哈希/代码生成哈希；无 trait 模块输出保持逐字节一致；旧 `.anh`（无该段）继续可读；实例缓存键加入 trait/impl 指纹；原生 ABI 继续明确拒绝公开 trait/impl（`E_TYPE_INVALID`/`E_UNSUPPORTED` 沿用现有边界）。测试覆盖跨模块导入、缺失/篡改接口与缓存失效。 |
| 2D 解释器 | `src/eval/eval.c`（预期无需新增指令） | 只执行单态化后的具体 Core；`call.trait` 不应出现在 eval 输入，若出现属于内部错误；具体 impl 方法按普通函数调用参与效果/所有权/区域执行。测试：约束正例/负例与普通调用在解释器逐行一致，ASan/LSan 无泄漏。 |
| 2E LLVM 后端 | `src/backend/llvm.c`（预期无需新增指令） | 具体 impl 方法作为内部普通函数发射到 LLVM，直接调用；符号确定、不导出、DWARF 名称沿用规范化展示名；IR 中不得出现 trait/constraint 语法或 vtable/间接字典调用。测试：`emit-llvm` 两次 SHA-256 一致、`clang -O2` 编译运行、与解释器逐行 parity、`anl_impl_`/`anl_mono_` 符号确定性。 |

阶段门禁与文档同步要求：

- 每个阶段都必须同时说明并测试解释器与 LLVM 两条路径（若某阶段尚未触及后端，明确记录该后端的当前行为与对齐提交）；不得放宽现有 `make test`、`make consistency-test`、`make generics-*`、`make fnvalue-test`、`make safety-test`、`make sanitize`。
- 每阶段更新本文件、`docs/GENERICS.md`、`docs/ANL_FORMAT.md`、`docs/CORE_TEXT.md`（若中间 Core 表示变化）、`docs/LLVM_BACKEND.md`、`docs/C_FFI.md`（边界变化时）、`docs/AI_TOOLING.md`、`scripts/check_sync.py`、`Makefile`、CI、技能文档与 `docs/LANGUAGE_COMPLETION.md` 矩阵；新增诊断码必须同步 `include/anlangc/diag.h`、`src/diag/diag.c`、`tests/diag_smoke.py` 与 MCP/诊断文档。
- 阶段 2 的第一个可验收切片只实现**非泛型 trait + 具体 impl + 显式 `(inst ...)` 上的 bounds 求解与静态 `call.trait`**；在它通过双后端与负例门禁前不引入泛型 impl、默认方法或任何动态分派。风险缓解：coherence/孤儿检查在实例化前完成；跨模块表只接受公开接口内容；缓存按契约/代码生成双哈希失效；区域签名按 alpha 等价比较，避免名称差异导致误拒。

## 7. 非目标：动态分派与对象安全

以下内容明确不属于 v1 / 阶段 2 第一版，且不得通过静默降级混入现有语义：

- **动态分派、trait 对象与 vtable**：不引入 `(dyn Trait)`/`any` 类型、trait object、胖指针、虚表、运行时分派、字典传递、运行时类型标签或反射；因此也不存在 object safety（对象安全）规则——trait 不具备运行时对象表示，方法不能通过运行时表调用。
- **关联项与高级类型系统特性**：不支持关联类型（GAT）、关联常量、默认方法体、supertrait、trait 级类型参数、HRTB、const generics、negative impl、specialization/blanket 泛型 impl、trait 派生宏或运算符重载。
- **方法 ergonomics**：不支持 `(method receiver ...)` 语法糖、自动引用/解引用、方法值/部分应用、把 trait 方法作为 `fnref` 目标；需要回调时使用显式具体包装函数（§5.2）。
- **跨 ABI / FFI 多态**：不把 trait 对象或单态化字典暴露给 C ABI/`.anlbind`/原生 `.anl.so` 导出；不改变现有 FFI 安全边界；不要求新的标准库模块或运行时指令。
- **运行时与 ABI 稳定性承诺**：本设计不承诺跨编译单元共享同一份 impl 机器码、不承诺 trait 元数据出现在原生二进制 ABI 中、不改变现有 `.anh` 非 trait 模块格式与性能基准；未来若要引入动态分派，必须作为独立设计重新评估内存布局、ABI、对象安全与 FFI 边界。

## 8. 错误码表

### 8.1 当前已实现契约（`make traits-spec-test` 固定）

| 情形 | 错误码 | 规则标签 | 稳定消息 | 状态 |
|---|---|---|---|---|
| 顶层 `(trait ...)`（`.anl`、`.anlir`、导入展开） | `E_UNSUPPORTED` | `TYPE` | `trait declarations are not supported in this version` | 已实现（当前契约） |
| 顶层或 `(types ...)` 中的 `(impl ...)`（`.anl`、`.anlir`、导入展开） | `E_UNSUPPORTED` | `TYPE` | `impl blocks are not supported in this version` | 已实现（当前契约） |
| 函数签名中的 `(bounds ...)`（含空/错位/未知 trait，`.anl`、`.anlir`、导入展开） | `E_UNSUPPORTED` | `TYPE` | `trait bounds are not supported in this version` | 已实现（当前契约） |
| 顶层或函数签名中的 `(where ...)`（`.anl`、`.anlir`、导入展开） | `E_UNSUPPORTED` | `TYPE` | `where clauses are not supported in this version` | 已实现（当前契约） |
| 用户函数名/类型名使用 `anl_mono_`（以及阶段 2 保留的 `anl_impl_`）前缀 | `E_DUPLICATE_NAME` | `NAME` | `name <name> uses reserved prefix anl_mono_`（阶段 2 `anl_impl_` 同理） | 现有规则已实现 |
| 非 trait 保留语法相关的泛型结构错误（空/重复/错位 `type-params`、元数、未绑定类型、非法 `export c` 等） | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` / `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` | `TYPE` / `NAME` | 沿用 [GENERICS.md](GENERICS.md) §7 的稳定消息 | 已实现 |

### 8.2 阶段 2 规划诊断（未实现；实现前不会出现在输出中）

阶段 2 实现时再向 `include/anlangc/diag.h`/`src/diag/diag.c` 加入下列新码（或在不改变语义的前提下复用现有码，但必须同步头文件、诊断表、文档、技能与 MCP 门禁）；在当前保留语法阶段，相关输入仍统一报 §8.1 的 `E_UNSUPPORTED [TYPE]`：

| 情形 | 错误码 | 规则标签 | 稳定消息形态（规划） | 状态 |
|---|---|---|---|---|
| 约束义务无匹配 impl / 未声明约束却调用 trait 方法 | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Eq for type u64`；`trait method Eq.eq requires bound (Eq T)`（附模板位置与实例链） | 规划（阶段 2） |
| 孤儿规则违反（trait 与头部类型均来自其他模块） | `E_ORPHAN_IMPL` | `TYPE` | `orphan impl of trait Eq for foreign type S` | 规划（阶段 2） |
| 重复或重叠 impl | `E_IMPL_CONFLICT` | `TYPE` | `conflicting impl of trait Eq for type u64 (also declared at ...)` | 规划（阶段 2） |
| trait/impl 方法缺失、多余、类型或区域形状/安全属性不匹配 | `E_TRAIT_METHOD` | `TYPE` | `impl Eq u64 is missing method eq`；`method eq has incompatible signature` | 规划（阶段 2） |
| impl 方法仅效果集合与 trait 方法不一致 | `E_EFFECT_MISMATCH` | `EFFECT` | 沿用现有 `operation effect is not allowed by function declaration` 形态 | 现有码，阶段 2 启用 |
| 未知 trait / 未知 trait 方法 / 重复 trait 或方法名 | `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` | `NAME` | `unknown trait Eq`；`duplicate trait method eq` | 现有码，阶段 2 启用 |
| 语法错位、非法 impl 目标类型、trait/bounds 与 `(export c)` 共用、泛型/blanket/关联项等未支持扩展 | `E_TYPE_INVALID` 或 `E_UNSUPPORTED` | `TYPE` | `impl target type must be a concrete non-region type`；`trait-bounded function cannot be exported with (export c)`；`generic impls are not supported in this version` | 规划（阶段 2） |
| trait 方法作为 `fnref`/方法值/部分应用，或带区域参数的 impl 方法取 `fnref` | `E_UNSUPPORTED` | `TYPE` | `trait methods cannot be used as function values in this version`；沿用 `fnref of a function with region parameters ...` | 规划（阶段 2） |
| 原生 ABI 导出公开 trait/impl 或把 trait 类型带入 C ABI 位置 | `E_TYPE_INVALID` / `E_FFI_ABI` | `FFI` / `TYPE` | 沿用现有泛型 `export c`/原生接口拒绝消息 | 规划（阶段 2） |

诊断质量要求沿用 [GENERICS.md](GENERICS.md) §7：错误必须绑定 `.anl` 源位置（经行映射还原）、模板声明位置与实例化链；排序确定；消息使用稳定英文标识 + 人类可读描述；`--json` 含 `code`/`rule`/`file`/`line`/`column`/`message`；未满足约束不得降级为运行时 panic。

## 9. 迁移路径与验收

### 9.1 语法与行为迁移

1. **保持兼容**：阶段 2 不改变现有 `(type-params ...)`、类型应用、`(inst ...)`、`(fnref ...)`、`(regions ...)`/`(outlives ...)`、函数值、区域与 FFI 语法；不使用 trait 语法或保留字面的现有程序输出、诊断与缓存保持原样。
2. **保留语法替换**：阶段 2 落地时，`trait`/`impl`/`bounds`/`where` 从 §8.1 的 `E_UNSUPPORTED` 升级为解析/检查支持；`tests/generics_syntax_smoke.py`、`tests/language_completion_smoke.py`、`tests/traits_spec_smoke.py` 与 `docs/ANL_FORMAT.md` 的当前契约条目必须在同一变更中更新为阶段 2 正反例，不得删除既有泛型/函数值回归断言。
3. **保留未支持扩展的拒绝**：阶段 2 第一版之外的形态（泛型 impl、关联项、默认方法、trait 对象、方法值、跨 ABI trait 导出）继续以明确的 `E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝，不得静默忽略或按错误语义执行；`docs/TRAITS.md` §7 与 §8.2 是这些边界的唯一权威列表。
4. **接口与缓存迁移**：无 trait 模块的 `.anh`/`.anlcache`/`.anlinstcache` 格式保持兼容；引入 trait 可选段后，旧 `.anh` 仍按缺少段视为空表，新增/修改 trait/impl 通过契约哈希使旧缓存失效；缓存键包含代码生成哈希与契约哈希，删除缓存可安全重建。
5. **标准库迁移**：不要求新增标准库模块或改变 `std.g*` 公开 API；未来若为容器添加 trait 约束，必须保留现有显式 `(inst ...)`/函数值签名兼容层，更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 逐字节一致、MCP 标准库模块计数（仅在增删模块时变化）与证据门禁。当前通用容器仍以显式单态化实现，不使用 trait/impl/bounds。
6. **回滚策略**：阶段 2 任一子变更可独立回退；回退后保留语法重新按 §8.1 统一报 `E_UNSUPPORTED [TYPE]`，不改变既有具体 Core 或运行时 ABI。

### 9.2 验收清单

- 当前门禁：`make traits-spec-test` 输出成功标记并覆盖——`docs/TRAITS.md` 必需章节与错误码表存在、`docs/LANGUAGE_COMPLETION.md` 引用本文件、`trait`/`impl`/`where`/`bounds` 在 `.anl`/`.anlir`/导入展开中一致报 `E_UNSUPPORTED [TYPE]` 稳定文本、`--json` 代码/规则/消息正确、全命令在进入解释器/LLVM 前失败且不产出文件、现有 generics/fnvalues 正例在解释器与原生后端回归通过。
- 阶段 2 验收（后续变更执行）：约束满足正例与不满足/未绑定/孤儿/冲突/方法集负例在两种后端都得到预期诊断或一致输出；`emit-llvm` 无 trait/vtable/运行时字典且两次输出一致；`.anh` 跨模块 trait/impl 往返与缓存失效正确；`make test`、`make consistency-test`、`make sync-test`、`make sanitize`、`make generics-*`、`make fnvalue-test`、`make docs-drift-test` 全绿；矩阵与 backlog（`BACKLOG_AUDIT.md` BA-005）状态同步更新。
