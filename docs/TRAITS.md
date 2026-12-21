# trait / impl / 约束系统设计 v0.1（BA-005 阶段 2 静态分派与阶段 3 默认方法已实现）

- 状态：阶段 2 静态单态化垂直切片与阶段 3 trait 默认方法切片已实现（2026-12-22，分支 `feat/traits-impl` / `feat/traits-default-methods`）；设计与 v1 语义继续冻结
- 范围：`(trait ...)`、`(impl ...)`、`(where ...)`、`(bounds ...)`、`(call.trait ...)` 的语法/结构检查，v1 静态单态化分派语义，coherence 与孤儿规则，与泛型/函数值/区域/FFI 的交互，解释器与 LLVM 双后端实现状态，明确的非目标，错误码表与迁移路径。
- 当前实现：非泛型 trait + 具体 impl + 显式 `(inst ...)` 模板签名 `(bounds ...)`/`(where ...)` 求解 + `(call.trait ...)` 静态改写为普通具体 Core 调用（`anl_impl_` 前缀）；trait 方法可带默认体（仅使用 `Self`/参数/既有纯函数），impl 可省略带默认体的方法（缺失必需方法仍报既有 `E_TRAIT_METHOD`）或覆盖默认体，默认体在单态化时按接收者类型替换 `Self` 并生成具体 `anl_impl_` 函数；coherence、孤儿规则、方法集合/签名/效果一致性诊断；同 trait 多个不同类型 impl 按类型选择；跨模块 import 展开与 `.anh` 可选 `(traits ...)`/`(impls ...)` 契约保留默认体；解释器与 LLVM 原生双后端逐行一致；ASan/LSan 原生运行检查。
- 测试入口：`make traits-test`（`tests/traits_smoke.py`，正反例/双后端对拍/确定性/ASan/LSan）；`make traits-spec-test`（`tests/traits_spec_smoke.py`，文档契约 + 22 项既有负例已从 `E_UNSUPPORTED` 升级为明确语义断言，未削弱断言数量与检查力度）；`make traits-default-test`（`tests/traits_default_smoke.py`，阶段 3 默认方法正反例/覆盖/缺失必需方法/签名不匹配/coherence/孤儿/纯函数限制/import 展开/.anh 契约/解释器与 LLVM 双后端逐行对拍/ASan/LSan）。
- 相关文档：[GENERICS.md](GENERICS.md)（§3.4）、[ANL_FORMAT.md](ANL_FORMAT.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)、[C_FFI.md](C_FFI.md)、[LANGUAGE_COMPLETION.md](LANGUAGE_COMPLETION.md)、[AI_TOOLING.md](AI_TOOLING.md)。

## 1. 状态与范围

当前版本的语言实现包含**显式泛型与单态化**以及**阶段 2 静态 trait/impl 分派切片**：模板声明通过结构检查，调用点写 `(call (inst NAME TYPE...) ...)` 或 `(fnref (inst NAME TYPE...))`，前端按具体类型实参生成闭合实例；trait 声明、具体 impl 与 bounds/where 子句在单态化阶段被校验；模板体中的 `(call.trait ...)` 被解析为唯一 `impl` 方法并改写成普通具体 Core 调用。运行时与后端不看到 trait 名称、约束字典、vtable、类型标签或动态查找路径。

当前位置（本切片）已落地：

1. `.anl` 前端、导入展开器、Core 文本解析器接受 `(trait NAME ...)`、`(impl TRAIT TYPE ...)`（顶层或 `(types ...)` 中）、trait 方法默认体（`.anl` 方法体在签名后直接写语句，Core 中规范化为 `(locals ...)`/`(blocks ...)`）、函数签名 `(bounds ...)`/`(where ...)` 与 `(call.trait ...)`，并完成名称/结构/具体 impl 目标检查；顶层 `(where ...)` 仍按保留语法报 `E_UNSUPPORTED`。
2. 单态化阶段建立 trait/impl 表，检查重复 trait/method、未知 trait、coherence（同一 `(trait, type)` 重复 impl）、孤儿规则（跨模块导入时 trait 与头部类型均来自其他模块）、方法集合与签名（参数/返回/区域 alpha 等价/安全属性/效果）一致性；带默认体的方法允许 impl 省略，缺失必需方法仍报 `E_TRAIT_METHOD`，impl 覆盖默认体时与 trait 声明逐项匹配。
3. 模板实例化按替换后的 `(Trait S)` 义务查找唯一 impl；缺失报 `E_TRAIT_BOUND`，诊断包含模板位置、替换后的义务与 `in instance ... (from ...)` 实例链；带 bounds 模板缺少对应 bound 的 `call.trait` 在模板结构检查阶段报 `E_TRAIT_BOUND`。
4. `(call.trait ...)` 支持显式 `(TRAIT TYPE)` 与从实参推断 `Self`；无法唯一推断或冲突时报 `E_TYPE_INVALID`；解析成功后改写为对 `anl_impl_<module>__<trait>__<type>__<method>` 的普通 `call`，impl 方法（显式覆盖或由 trait 默认体单态化生成的实例方法）生成为普通具体 Core 函数（内部符号、不导出），默认体只在生成实例方法时按 `Self := TYPE` 替换并做移动/复制调整。
5. 解释器与 LLVM 后端不新增指令，继续消费同一份具体 Core；`emit-llvm` 两次输出逐字节一致，IR 中不含 `call.trait`/约束语法/vtable；原生输出与解释器逐行一致。
6. 阶段 2/3 之外的扩展（泛型/blanket impl、关联类型/常量、trait 对象/动态分派、方法值、跨 C ABI trait 导出等）仍以明确 `E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝；默认体不得调用非纯函数、内建效应操作或 unsafe/FFI，否则报稳定 `E_EFFECT_MISMATCH`。

## 2. 保留语法与当前解析现状

### 2.1 语法形态

以下形态保持兼容既有 `(type-params ...)`、类型应用 `(Ctor T...)`、`(call (inst ...))`、`(fnref (inst ...))`、`(regions ...)`/`(outlives ...)` 与函数值语法：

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

- **trait 声明**：顶层 `(trait NAME (fn METHOD (params ...) (ret ...) (effects ...) [BODY...])...)`；trait 名为 `[A-Za-z][A-Za-z0-9_]*`，在同一模块内唯一；方法名为 `[a-z][a-z0-9_]*`，在同一 trait 内唯一。方法签名可在参数/返回/函数类型中使用 `Self`，可用 `(regions ...)`/`(outlives ...)`/`(safety safe|unsafe)`；方法可带默认体，例如 `(fn eq (params (a Self) (b Self)) (ret bool) (effects) (return (const bool true)))`，默认体必须仅使用 `Self`、参数（及其局部变量）与既有纯函数（可调用纯函数或纯 `call.trait` 方法）；不得带 `(type-params ...)`、`(bounds ...)`、`(where ...)`、`(export c)`。
- **impl 块**：顶层或 Core `(types ...)` 中 `(impl TRAIT TYPE [(fn METHOD ...)...])`；`TRAIT` 必须引用已声明 trait，`TYPE` 必须是闭合的具体类型（标量/`bool`/`string`、具体命名的 struct/enum 或带具体实参的类型应用；不可是 `(ref ...)`/`(slice ...)`/`(fn ...)`/`(rawptr ...)`/`(own ...)`/`(shared ...)`/`(array ...)` 或未绑定类型参数）。impl 方法名集合必须覆盖 trait 必需方法；带默认体的方法可省略或覆盖。显式方法 substituting `Self := TYPE` 后参数顺序/类型、返回类型、区域形状（alpha 等价）、outlives 关系、安全属性与效果集合必须逐项匹配，否则报 `E_TRAIT_METHOD`（仅效果集合不一致报 `E_EFFECT_MISMATCH`）。空 impl 仅在 trait 全部方法都有默认体时合法，缺失必需方法报 `E_TRAIT_METHOD`。
- **bounds / where 子句**：函数签名中位于 `(type-params ...)` 之后、`(regions ...)` 之前的可选子句；`(bounds (TRAIT TYPE)...)` 与 `(where (TRAIT TYPE)...)` 是同一组有序义务的等价写法；同时写两者或重复写报 `E_TYPE_INVALID`。每个义务的 `TRAIT` 必须引用已声明 trait，`TYPE` 是当前作用域内合法类型表达式。顶层 `(where ...)` 仍不属于支持范围，按保留语法报 `E_UNSUPPORTED`。
- **静态方法调用**：模板体或具体函数体通过 `(call.trait TRAIT METHOD ARG...)` 调用约束方法；`Self` 无法从实参唯一确定时使用 `(call.trait (TRAIT TYPE) METHOD ARG...)`。前端将其规范化降级为 Core `(call.trait (TRAIT TYPE) METHOD %args...)`，单态化后改写为普通 `(call anl_impl_... %args...)`。不做隐式方法语法糖、自动引用/解引用或部分应用；不产生运行时查找。
- **可见性与导出**：trait 与 impl 随公开接口/导入展开传播；impl 方法生成为内部具体函数（保留前缀 `anl_impl_`，用户名称使用 `anl_mono_`/`anl_impl_` 前缀报 `E_DUPLICATE_NAME`），不作为 `(export c)` 导出。带 bounds 的函数禁止 `(export c)`（`E_TYPE_INVALID`）。

### 2.2 已实现的解析与语义诊断契约

阶段 2 落地后，旧的“保留语法统一报 E_UNSUPPORTED”契约已升级为以下稳定语义诊断（`tests/traits_spec_smoke.py` 的 22 项既有负例已逐项升级期望，仍然覆盖 `.anl`、`.anlir`、导入展开、`--json` 与全命令一致性，未减少断言数量）：

| 触发形式 | 错误码 | 规则标签 | 稳定消息形态 | 状态 |
|---|---|---|---|---|
| 重复 trait 或 trait 方法声明 | `E_DUPLICATE_NAME` | `NAME` | `duplicate trait Eq`；`duplicate trait method eq` | 已实现 |
| 未知 trait（impl/bounds/call.trait/where） | `E_UNKNOWN_NAME` | `NAME` | `unknown trait Eq` | 已实现 |
| 空或畸形 bounds/where 义务列表 | `E_TYPE_INVALID` | `TYPE` | `bounds clause must list (TRAIT TYPE) obligations` | 已实现 |
| 顶层 `(where ...)` 仍为保留语法 | `E_UNSUPPORTED` | `TYPE` | `where clauses are not supported in this version` | 已实现（保留边界） |
| 非法 impl 目标类型（区域/函数/原始指针/槽等） | `E_TYPE_INVALID` | `TYPE` | `impl target type must be a concrete non-region type` | 已实现 |
| bounds 未满足 / 无唯一 impl / 未声明 bound 调用 `call.trait` | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Eq for type u64`；`trait method Eq.eq requires bound (Eq T)`（附模板位置与 `in instance ... (from ...)` 实例链） | 已实现 |
| 重复 impl（coherence） | `E_IMPL_CONFLICT` | `TYPE` | `conflicting impl of trait Eq for type u64 (also declared earlier)` | 已实现 |
| 孤儿实现（trait 与头部类型均来自其他模块） | `E_ORPHAN_IMPL` | `TYPE` | `orphan impl of trait Eq for foreign type S` | 已实现 |
| impl 缺失必需方法、多余方法、参数/返回/区域/安全属性不匹配（带默认体方法可省略） | `E_TRAIT_METHOD` | `TYPE` | `impl Eq u64 is missing method eq`；`impl Eq u64 has extra method foo`；`method eq has incompatible signature` | 已实现 |
| impl 方法仅效果集合与 trait 方法不一致 | `E_EFFECT_MISMATCH` | `EFFECT` | `operation effect is not allowed by function declaration` | 已实现 |
| `call.trait` 无法推断/冲突 `Self`、实参数量或类型不匹配 | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` | `TYPE` | `cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)`；`conflicting Self types in call.trait arguments`；`call.trait argument type mismatch` | 已实现 |
| trait 名作为类型使用（无 trait 对象支持） | `E_UNKNOWN_NAME` | `NAME` | `unknown type Eq` | 已实现（边界） |
| 默认体调用非纯函数、效应内建、unsafe/FFI 或声明效应的 trait 方法 | `E_EFFECT_MISMATCH` | `EFFECT` | `trait default method body must only use Self, parameters, and pure functions`；`trait default method body must only call pure functions: <name> declares effects` | 已实现 |
| 泛型 impl、关联项等未支持扩展 | `E_UNSUPPORTED` | `TYPE` | `generic impls are not supported in this version`；`trait associated items are not supported in this version` | 已实现（拒绝） |
| 用户函数/类型/trait 名使用 `anl_mono_` 或 `anl_impl_` 保留前缀 | `E_DUPLICATE_NAME` | `NAME` | `name <name> uses reserved prefix anl_impl_` | 已实现 |
| 现有泛型结构错误（空/重复/错位 `type-params`、元数、未绑定类型、非法 `export c` 等） | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` / `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` | `TYPE` / `NAME` | 沿用 [GENERICS.md](GENERICS.md) §7 的稳定消息 | 已实现 |

契约细节：

- 诊断格式为 `E_<CODE> [<RULE>] at <line>:<column>: <message>`；`--json` 输出 `{"code":...,"rule":...,"line":...,"column":...,"message":...}`。
- `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 等命令在进入解释器/LLVM 前一致失败；`run` 不产生程序 stdout，`emit-llvm`/`build` 不写目标文件，也不调用 `clang`。
- 导入展开器接受并重写 trait/impl/bounds/where/call.trait 与 trait 默认体，在展开后的模块上执行同一语义检查；孤儿规则在导入模块归属已知时给出 `E_ORPHAN_IMPL`。`.anh` 契约在模块存在 trait/impl 时追加可选 `(traits ...)`/`(impls ...)` 规范段（保留 trait 默认体、忽略 impl 方法体变化；无 trait 模块输出逐字节不变），`anh --check` 与构建前接口校验比较该段；原生 ABI 仍拒绝公开 trait/impl。
- 上述契约由 `tests/traits_spec_smoke.py`（`make traits-spec-test`）与 `tests/traits_smoke.py`（`make traits-test`）共同固定；同时保留 `tests/generics_syntax_smoke.py` 与 `tests/language_completion_smoke.py` 的泛型/函数值正反例回归。

## 3. v1 静态单态化分派语义

### 3.1 不变量

阶段 2/3 保持现有编译管线不变量：**类型/效果/所有权检查、验证器、解释器与 LLVM 后端只处理闭合的具体 Core**。trait 解析、coherence 检查、bound 求解与默认体实例化全部发生在单态化阶段；求解完成后所有 `(call.trait ...)` 都改写为对具体 impl 方法函数（普通 Core `call`）的直接调用，默认体已按 `Self := TYPE` 替换并生成具体 `anl_impl_` 函数，所有 `(fnref (inst F T...))` 改写为具体实例符号。运行时不保留 trait 名称、约束字典、vtable、类型标签或动态查找路径。

### 3.2 约束义务与求解

1. 模板声明中的 `(bounds ...)` / `(where ...)` 在结构检查阶段规范化为一组有序义务 `(Traits, Type)`；义务中的 `TRAIT` 必须已声明且可见（未知报 `E_UNKNOWN_NAME`），`TYPE` 必须是当前作用域内合法类型表达式。
2. 每次显式实例化 `(call (inst F T1...Tn) ...)` 或 `(fnref (inst F T1...Tn))` 以及递归实例化请求，都把义务中的类型参数替换为具体实参，得到闭合义务集合。每个闭合义务 `(Trait S)` 必须在合并后的 impl 表中找到唯一匹配实现（按规范化类型文本比较）；找不到报 `E_TRAIT_BOUND`，重复在声明阶段报 `E_IMPL_CONFLICT`。诊断同时给出模板声明位置、实参替换后的义务与 `in instance ... (from ...)` 完整实例化链。
3. 实例体内 `(call.trait TRAIT METHOD args...)`：
   - 显式 `(call.trait (TRAIT TYPE) METHOD args...)` 先把 `Self` 绑定为 `TYPE`；
   - 否则按 `METHOD` 在 trait 中的签名从具体实参类型统一推断 `Self`；无法唯一确定或实参给出冲突 `Self` 报 `E_TYPE_INVALID`，要求显式 `(TRAIT TYPE)` 形式；
   - 检查 `TRAIT` 与方法存在；按被替换的 `Self` 检查实参个数/类型、返回类型；解析为唯一 impl 方法后改写为普通具体调用，由既有检查器继续检查效果、所有权、区域与 unsafe 边界；
   - 若模板体中 `call.trait` 的 `Self` 涉及类型参数而未在模板签名 bounds 中声明对应义务，在模板结构检查阶段报 `E_TRAIT_BOUND`（`trait method Eq.eq requires bound (Eq T)`）。
4. 无 bounds 的既有模板保持“实例化后检查”语义；带 bounds 的模板禁止 `(export c)`。
5. 每个 `(trait, type)` impl 在收集阶段补全方法表：显式覆盖方法按 impl 声明生成；带默认体的 trait 方法若 impl 未提供，则按该 impl 的具体目标类型把默认体中的 `Self` 名义替换为 `TYPE` 并生成 `anl_impl_` 具体函数（与显式方法使用同一符号规则与确定性排序）。默认体只进行类型替换与既有移动/复制调整，不生成隐式 Copy/克隆；缺失必需方法仍在收集阶段报 `E_TRAIT_METHOD`。
6. 约束求解只依赖闭合类型与全局 impl 表，不做类型推断、隐式转换或 Copy/线性语义改变；`Self` 只做名义替换。单态化终止性与预算沿用现有规则（深度 32、单模块唯一实例数 1024、实例键与缓存确定性，见 [GENERICS.md](GENERICS.md) §4.5/§5.5）。

### 3.3 改写与命名

- 具体 impl 方法（显式实现或默认体实例化）生成为普通 Core 函数，符号使用保留命名空间 `anl_impl_`，编码与现有 `anl_mono_` 一致且无歧义：`anl_impl_<encoded module>__<encoded trait>__<encoded canonical type>__<encoded method>`；用户名称使用该前缀报 `E_DUPLICATE_NAME`。同一 trait 的不同目标类型各自生成独立默认方法实例。
- 实例化后的 `(call.trait ...)` 不保留在具体 Core/LLVM IR 中；`(fnref (inst F T...))` 求解成功后是普通具体实例函数值（仍遵守静态性与区域限制）。
- 确定性：trait、impl 与义务按源码声明顺序处理；实例与 impl 函数按符号字典序发射；同一输入重复 `lower`/`emit-llvm`/`build` 产生逐字节相同的具体 Core 与 IR；诊断按模板/实例位置稳定排序。
- 阶段 2 不修改解释器或 LLVM 后端的指令集：它们只看到 `call`/`fnref` 与普通函数定义；trait/impl 声明只存在于单态化前的文本 Core 解析输入中，不进入运行时有效模块。

## 4. Coherence 与孤儿规则

### 4.1 Coherence（全局唯一与重叠检查）

- 一个程序（入口模块与经受控导入合并的全部模块）中，对任意 `(Trait, Type)` 最多存在一个匹配 impl。同一 `(trait, type)` 的两个 impl（无论同一模块还是不同模块）报 `E_IMPL_CONFLICT`，诊断指向声明位置。
- 具体 impl 的 `Type` 不同即不同实现；对具体类型应用 `(Ctor A...)` 按规范化类型结构比较。v1 阶段 2 不接受泛型/blanket impl，因此不存在模式统一需要；不得用顺序/优先级静默选择。
- 检查在结构/接口合并阶段完成，先于任何实例绑定求解。impl 方法集合与签名一致性是 coherence 的前置条件：缺方法、额外方法、参数/返回/区域形状/安全属性不一致报 `E_TRAIT_METHOD`，仅效果集合不一致报 `E_EFFECT_MISMATCH`。

### 4.2 孤儿规则（归属限制）

- 模块级归属规则：`impl TRAIT TYPE` 只在满足以下至少一项时允许：
  1. `TRAIT` 在当前模块声明；或
  2. `TYPE` 的头部名义类型构造器在当前模块声明（标量、`bool`、`string` 视为外来内建类型，不满足本项；类型应用 `(Ctor A...)` 以 `Ctor` 的声明模块为准）。
- 若 trait 与头部类型都来自其他模块，报 `E_ORPHAN_IMPL`。导入模块贡献的公开 impl 视为该模块接口的一部分；合并时按全局 coherence 检查，不允许调用方再为同一 `(trait, type)` 追加实现。
- 阶段 2 的具体 impl 类型限制为闭合具体类型，孤儿检查只需检查头部声明模块；未来泛型 impl 必须对头部类型模式执行同一规则。

## 5. 与泛型、函数值、区域与 FFI 的交互

### 5.1 与泛型

- 显式实例化是唯一入口：没有类型推断、默认类型实参或隐式 trait 选择；`(inst F T...)` 元数保持既有规则。每层实例化链都重新检查该层约束义务；递归实例化产生新闭合义务且不满足时报 `E_TRAIT_BOUND`，不会退化为无限展开。
- `(type-params ...)`、`(inst ...)` 与类型应用语法保持逐字节兼容；不带 bounds 的模板行为不变。带 bounds 的模板在结构检查阶段拒绝未声明 bound 的 trait 方法调用。
- 跨模块导入：`anl_imports.c` 保留并重写 trait/impl 声明（含 trait 默认体）、`(bounds ...)`/`(where ...)` 与 `(call.trait ...)`；公开 trait/impl 随展开的声明进入合并模块；缺失 trait 或方法签名不一致沿用统一错误路径。`.anh` 契约新增可选 `(traits ...)`/`(impls ...)` 段保留 trait 默认体与 impl 签名（无 trait 模块输出逐字节不变）；原生 ABI 仍拒绝公开 trait/impl，当前切片未扩展实例缓存契约哈希（见 §6/§7 与后续阶段计划）。

### 5.2 与函数值

- 函数值保持 v1 的静态、无捕获语义：`fnref`/`call.fn` 只能是具体函数或已满足约束的 `(fnref (inst F T...))`；通过实例化后带 bounds 模板的函数值就是普通具体函数指针，无隐藏字典参数。
- `call.trait` 只产生直接静态调用；trait 方法不能被当作第一类方法值（没有绑定接收者的方法值、部分应用或方法名 `fnref`）。需要回调时写显式具体包装函数并在其中调用 `(call.trait ...)`。
- trait 方法签名中的函数类型参数按现有 `(fn (params ...) (ret ...) (effects ...))` 精确匹配；不接受闭包、捕获或函数值 ↔ C 函数指针互转。函数值带 `(regions ...)`/`(safety unsafe)` 目标仍报 `E_UNSUPPORTED`，trait 实现不绕过该边界。

### 5.3 与区域

- trait 方法签名可复用 `(regions r1 ...)`/`(outlives r1 r2)` 形状，并可在 `(ref r T)`/`(ref-mut r T)`/`(slice ...)` 位置使用 `Self`；bounds/where 位于 `(type-params ...)` 之后、`(regions ...)` 之前。impl 方法必须声明与 trait 方法 alpha 等价的区域形状与 outlives 关系（`Self := TYPE` 后逐项匹配），否则报 `E_TRAIT_METHOD`。
- 单态化后的 `call.trait` 变普通具体调用，参数中的引用/切片与接收者所有权原样传递；借用贷款、区域逃逸、别名冲突与可变借用规则仍由现有验证器对具体调用检查；trait 不新增隐式生命周期、不延长/缩短贷款、不做隐式复制或克隆。
- trait 声明本身没有 lifetime/region 参数；impl 目标不能是 `(ref ...)`/`(slice ...)`；对带区域参数的方法取 `fnref` 继续按既有规则报 `E_UNSUPPORTED`。

### 5.4 与 FFI / C ABI

- trait 不改变 `unsafe`/FFI 边界：impl 方法内 extern 调用仍需 `(unsafe ...)` 与正确效果声明；trait 方法不授予 unsafe 权限；`(safety unsafe)` 实现不满足安全 trait 方法签名，trait 方法与 impl 方法都不得 `(export c)`。
- 带 bounds 的函数与现有泛型函数一样不能 `(export c)`；trait/impl 不参与 `.anlbind` 声明，也不能把 C extern、回调指针或 `fnptr` 当作 trait 实现。
- 运行时布局不变：trait 不引入 vtable、胖指针或类型标签；impl 目标是具体类型时沿用现有布局/对齐；`repr(C)`/FFI 标量与聚合规则不变；`unsafe` trait 签名/原始指针参数继续受现有 rawptr 与 FFI 检查限制。
- 原生 ABI（`.anlo`/`.anl.so`）继续拒绝公开 trait/impl/generic 导出边界，不在 native ABI 中静默导出 trait 分派符号。

## 6. 解释器与 LLVM 双后端实现计划

核心原则：**trait 分派在单态化阶段完全消除**，解释器与 LLVM 后端接收同一份具体 Core；任何未满足约束、孤儿、冲突或方法签名错误都在进入后端前报错。双后端不需要各自实现分派逻辑，只需验证具体 impl 函数的普通调用语义一致。

| 阶段 | 改动范围 | 内容与验收 | 状态 |
|---|---|---|---|
| 2A 语法/结构检查 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c` | 接受并结构化表示 `trait`/`impl`/`bounds`/`where`/`call.trait`，校验名称、方法集合、位置、具体 impl 目标限制与保留前缀；顶层 `where` 仍拒绝；导入展开保留/重写 trait/impl/bounds/where/call.trait。测试覆盖 `.anl`/`.anlir` 语法正反例与 `parse`/`lower` 保真。 | 已实现（垂直切片） |
| 2B 求解/coherence/改写 | `src/validate/check.c`、`src/validate/semantic.h`、`include/anlangc/core.h` | 建立 trait/impl 表，执行孤儿/重叠/方法签名/效果检查；在单态化工作队列中求解约束义务，生成 `anl_impl_` 具体函数并把 `call.trait` 改写为具体调用；诊断包含模板位置与实例链，预算/确定性保留。 | 已实现（垂直切片） |
| 3A 默认方法 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c` | trait 方法默认体解析/结构检查/纯函数限制；impl 省略默认方法或覆盖默认体；单态化按 `Self := TYPE` 生成具体 `anl_impl_` 函数；缺失必需方法/签名不匹配/coherence/孤儿稳定诊断；导入展开与 `.anh` 可选段保留默认体；解释器/LLVM 双后端与 ASan/LSan 对拍。测试 `make traits-default-test`（`tests/traits_default_smoke.py`）。 | 已实现（垂直切片） |
| 2C 接口与缓存 | `.anh` 生成/校验路径、`src/abi/dual_abi.c`、`src/main.c`、缓存指纹 | 为公开 trait/impl 增加可选版本化段落与规范化契约哈希/代码生成哈希；无 trait 模块输出保持逐字节一致；实例缓存键加入 trait/impl 指纹；原生 ABI 继续明确拒绝公开 trait/impl。 | 部分实现（`.anh` 可选 `(traits ...)`/`(impls ...)` 契约段已落地；实例缓存键/契约哈希扩展为后续阶段） |
| 2D 解释器 | `src/eval/eval.c`（无新增指令） | 只执行单态化后的具体 Core；`call.trait` 不出现在 eval 输入；具体 impl 方法按普通函数调用参与效果/所有权/区域执行；ASan/LSan 无泄漏。 | 已实现（`make traits-test`） |
| 2E LLVM 后端 | `src/backend/llvm.c`（无新增指令） | impl 方法作为内部普通函数发射，直接调用；符号确定、不导出；IR 中不含 trait/constraint 语法或 vtable/间接字典调用；`emit-llvm` 两次 SHA-256 一致、`clang -O2` 编译运行、与解释器逐行 parity。 | 已实现（`make traits-test`） |

阶段门禁与文档同步要求：

- 每个阶段同时说明并测试解释器与 LLVM 两条路径；不得放宽现有 `make test`、`make consistency-test`、`make generics-*`、`make fnvalue-test`、`make safety-test`、`make sanitize`。
- 已同步本文件、`docs/ANL_FORMAT.md`、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`、`scripts/check_sync.py`、`Makefile`、CI、技能文档与 `CHANGELOG.md`；新增诊断码已同步 `include/anlangc/diag.h`、`src/diag/diag.c` 与测试。
- 阶段 2 第一个可验收切片仅实现**非泛型 trait + 具体 impl + 显式 `(inst ...)` 上的 bounds 求解与静态 `call.trait`**；阶段 3 在该基础上加入默认方法体（`Self`/参数/既有纯函数），仍不引入泛型 impl 或任何动态分派。

## 7. 非目标：动态分派与对象安全

以下内容明确不属于 v1 / 阶段 2 第一版，且不得通过静默降级混入现有语义：

- **动态分派、trait 对象与 vtable**：不引入 `(dyn Trait)`/`any` 类型、trait object、胖指针、虚表、运行时分派、字典传递、运行时类型标签或反射；因此不存在对象安全规则——trait 不具备运行时对象表示，方法不能通过运行时表调用。
- **关联项与高级类型系统特性**：不支持关联类型（GAT）、关联常量、supertrait、trait 级类型参数、HRTB、const generics、negative impl、specialization/blanket 泛型 impl、trait 派生宏或运算符重载。默认方法体属于已实现的阶段 3 切片，但仍限制为 `Self`/参数/既有纯函数，不扩展默认体调用非纯操作或隐式方法值。
- **方法 ergonomics**：不支持 `(method receiver ...)` 语法糖、自动引用/解引用、方法值/部分应用、把 trait 方法作为 `fnref` 目标；需要回调时使用显式具体包装函数（§5.2）。
- **跨 ABI / FFI 多态**：不把 trait 对象或单态化字典暴露给 C ABI/`.anlbind`/原生 `.anl.so` 导出；不改变现有 FFI 安全边界；不要求新的标准库模块或运行时指令。
- **运行时与 ABI 稳定性承诺**：不承诺跨编译单元共享同一份 impl 机器码、不承诺 trait 元数据出现在原生二进制 ABI 中、不改变现有 `.anh` 非 trait 模块格式与性能基准；未来若要引入动态分派，必须作为独立设计重新评估内存布局、ABI、对象安全与 FFI 边界。

## 8. 错误码表

### 8.1 已实现契约（`make traits-test` / `make traits-spec-test` 固定）

| 情形 | 错误码 | 规则标签 | 稳定消息 | 状态 |
|---|---|---|---|---|
| 重复 trait/method 声明（`.anl`/`.anlir`/导入展开） | `E_DUPLICATE_NAME` | `NAME` | `duplicate trait Eq`；`duplicate trait method eq` | 已实现 |
| 未知 trait（impl/bounds/where/call.trait，`.anl`/`.anlir`/导入展开） | `E_UNKNOWN_NAME` | `NAME` | `unknown trait Eq` | 已实现 |
| 空或畸形 bounds/where 义务 | `E_TYPE_INVALID` | `TYPE` | `bounds clause must list (TRAIT TYPE) obligations` | 已实现 |
| 顶层 `(where ...)` 保留语法 | `E_UNSUPPORTED` | `TYPE` | `where clauses are not supported in this version` | 已实现（保留边界） |
| 非法 impl 目标类型 | `E_TYPE_INVALID` | `TYPE` | `impl target type must be a concrete non-region type` | 已实现 |
| 约束义务无匹配 impl / 未声明约束调用 trait 方法 | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Eq for type u64`；`trait method Eq.eq requires bound (Eq T)`（附模板位置与实例链） | 已实现 |
| 孤儿规则违反（trait 与头部类型均来自其他模块） | `E_ORPHAN_IMPL` | `TYPE` | `orphan impl of trait Eq for foreign type S` | 已实现 |
| 重复或重叠 impl | `E_IMPL_CONFLICT` | `TYPE` | `conflicting impl of trait Eq for type u64 (also declared earlier)` | 已实现 |
| trait/impl 必需方法缺失、多余、类型/区域形状/安全属性不匹配（带默认体方法可省略） | `E_TRAIT_METHOD` | `TYPE` | `impl Eq u64 is missing method eq`；`impl Eq u64 has extra method foo`；`method eq has incompatible signature` | 已实现 |
| impl 方法仅效果集合与 trait 方法不一致 | `E_EFFECT_MISMATCH` | `EFFECT` | `operation effect is not allowed by function declaration` | 已实现 |
| `call.trait` 无法推断/冲突 `Self`、实参数量/类型不匹配 | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` | `TYPE` | `cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)`；`conflicting Self types in call.trait arguments`；`call.trait argument type mismatch` | 已实现 |
| trait 名作为类型使用（trait object 不支持） | `E_UNKNOWN_NAME` | `NAME` | `unknown type Eq` | 已实现 |
| 默认体使用非纯函数/效应内建/unsafe/FFI/声明效应的 trait 方法 | `E_EFFECT_MISMATCH` | `EFFECT` | `trait default method body must only use Self, parameters, and pure functions`；`trait default method body must only call pure functions: <name> declares effects` | 已实现 |
| 语法错位、泛型/blanket impl、关联项等未支持扩展 | `E_TYPE_INVALID` / `E_UNSUPPORTED` | `TYPE` | `bounds/where must appear after type-params and before regions`；`generic impls are not supported in this version`；`trait associated items are not supported in this version` | 已实现（拒绝） |
| trait/bounds 与 `(export c)` 共用 | `E_TYPE_INVALID` | `TYPE` | `trait-bounded function f cannot be exported with (export c)`；`trait method eq cannot be exported with (export c)` | 已实现 |
| trait 方法作为 `fnref`/方法值/部分应用，或带区域参数的 impl 方法取 `fnref` | `E_UNSUPPORTED` | `TYPE` | `trait methods cannot be used as function values in this version`；沿用 `fnref of a function with region parameters ...` | 已实现（边界） |
| 用户名称使用 `anl_mono_` / `anl_impl_` 保留前缀 | `E_DUPLICATE_NAME` | `NAME` | `name <name> uses reserved prefix anl_mono_` / `anl_impl_` | 已实现 |
| 原生 ABI 导出公开 trait/impl 或把 trait 类型带入 C ABI 位置 | `E_TYPE_INVALID` / `E_FFI_ABI` | `FFI` / `TYPE` | 沿用现有泛型 `export c`/原生接口拒绝消息 | 已实现（拒绝边界） |

诊断质量要求沿用 [GENERICS.md](GENERICS.md) §7：错误绑定 `.anl` 源位置（经行映射还原）、模板位置与实例化链；排序确定；消息使用稳定英文标识 + 人类可读描述；`--json` 含 `code`/`rule`/`file`/`line`/`column`/`message`；未满足约束不得降级为运行时 panic。

### 8.2 后续阶段规划

- 2C：`trait`/`impl` 实例缓存键与契约哈希/代码生成哈希联动、实例缓存失效增强；`.anh` 可选 `(traits ...)`/`(impls ...)` 段已在本阶段落地（仅非原生产出，原生 ABI 仍拒绝公开 trait/impl）。
- 后续扩展若引入泛型 impl/blanket impl/关联项/更多默认体能力等，必须先完成模式统一与重叠拒绝规则，不得静默选择或退化为动态分派。

## 9. 迁移路径与验收

### 9.1 语法与行为迁移

1. **保持兼容**：阶段 2 不改变现有 `(type-params ...)`、类型应用、`(inst ...)`、`(fnref ...)`、`(regions ...)`/`(outlives ...)`、函数值、区域与 FFI 语法；不使用 trait 语法的现有程序输出、诊断与缓存保持原样。
2. **保留语法替换（已完成）**：`trait`/`impl`/`bounds`/`where` 已从设计先行阶段的 `E_UNSUPPORTED` 升级为语义解析/检查（顶层 `where` 仍拒绝）；`tests/generics_syntax_smoke.py`、`tests/language_completion_smoke.py`、`tests/traits_spec_smoke.py` 与 `docs/ANL_FORMAT.md` 的契约条目已在同一变更中更新为阶段 2 正反例，未删除既有泛型/函数值回归断言。
3. **保留未支持扩展的拒绝**：泛型 impl、关联项、trait 对象、方法值、跨 ABI trait 导出继续以明确 `E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝，不静默忽略；默认方法已实现，但默认体仅限 `Self`/参数/既有纯函数。
4. **接口与缓存迁移**：无 trait 模块的 `.anh`/`.anlcache`/`.anlinstcache` 格式保持兼容（`anh` 输出逐字节不变）；含 trait/impl 的模块在 `.anh` 中新增可选 `(traits ...)`/`(impls ...)` 段并保留默认体；原生 ABI 继续拒绝公开 trait/impl；实例缓存契约哈希属于阶段 2C 后续变更。
5. **标准库迁移**：不要求新增标准库模块或改变 `std.g*` 公开 API；现有通用容器仍以显式单态化实现；`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 保持逐字节一致，MCP 标准库模块计数不变。
6. **回滚策略**：任一子变更可独立回退；回退后保留语法重新按保留诊断拒绝，不改变既有具体 Core 或运行时 ABI。

### 9.2 验收清单

- 当前门禁：`make traits-test` 输出成功标记并覆盖——trait/impl/bounds/where 正例（多 impl 选择、显式/推断 Self、单位/效果、结构体与泛型类型目标、区域 alpha、导入传播）、负例（缺 impl、重复 impl、bounds 不满足、方法集合/签名/效果不匹配、孤儿、trait 作类型、歧义/冲突 Self、非法目标、剩余不支持扩展、保留前缀、顶层 where）、解释器与原生/ASan 双后端对拍、`emit-llvm` 确定性且无 `call.trait`/`vtable`。
- 既有契约：`make traits-spec-test` 输出成功标记并覆盖——`docs/TRAITS.md` 必需章节与错误码表、`docs/LANGUAGE_COMPLETION.md` 引用、22 项升级后的语义负例（`.anl`/`.anlir`/导入展开/全命令/`--json`）、generics/fnvalues 正例双后端回归。
- 默认方法门禁：`make traits-default-test` 输出成功标记并覆盖——trait 默认体调用、impl 省略/覆盖、缺失必需方法/签名不匹配/coherence/孤儿/纯函数稳定诊断、跨模块 import 展开、`.anh` 契约保留与变更检测（无 trait 输出不变）、解释器与 LLVM 原生双后端逐行对拍、ASan/LSan。
- 阶段 2C/后续验收：`.anh` 跨模块 trait/impl 契约哈希与缓存失效、完整 `.anh` 往返；`make test`、`make consistency-test`、`make sync-test`、`make sanitize`、`make generics-*`、`make fnvalue-test`、`make docs-drift-test` 全绿；矩阵与 backlog（`BACKLOG_AUDIT.md` BA-005）状态同步更新。
