# 泛型关联类型（GAT）设计 v0.1（BA-005 阶段 7 规格单）

- 状态：阶段 7 规格与实现已完成（2026-12-22，分支 `feat/traits-gat-spec` / `feat/traits-gat-syntax` / `feat/traits-gat-impl` / `feat/traits-gat-7c` / `feat/traits-gat-7d`）；阶段 7-0 规格切片只新增规格文档与规格门禁测试、不修改 `src/` 编译器行为；阶段 7A/7B/7C/7D 已全部落地，空 `(type-params ())` 参数列表按最终契约以 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 拒绝，旧 GAT 占位拒绝文本已移除。
- 阶段 7A 进度：语法与数据模型已完成（2026-12-22，分支 `feat/traits-gat-syntax`）；`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c` 接受并结构化表示 GAT trait 声明 `(assoc type NAME (type-params (T ...)))`、impl GAT 绑定 `(assoc type NAME (type-params (U ...)) TYPE)` 与带实参投影 `(assoc-type TRAIT ITEM SELF ARG...)`，完成名称/元数/畸形/重复约束诊断，保留 `.anl`/`.anlir` 往返与 import 展开；投影替换在阶段 7B 起全面启用；阶段门禁 `make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`，输出 `TRAITS_GAT_SYNTAX_OK`）。
- 阶段 7B 进度：具体 impl、默认体与泛型函数投影已完成（2026-12-22，分支 `feat/traits-gat-impl`）；`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c` 与 `src/backend/llvm.c` 实现具体 impl GAT 绑定与投影解析、方法签名匹配替换、默认体 `Self`/GAT 替换、泛型函数 `(assoc-type ... SELF ARGS...)` 单态化求值、`(const.trait (TRAIT PROJECTION) NAME)` 目标归一化、嵌套投影/递归预算（32 层及精确投影环检测）与稳定诊断；具体 GAT 绑定支持具体类型、既有泛型实例、枚举/结构体与 `(result T)`/`(array T N)` 具体类型；解释器与 LLVM 原生双后端逐行对拍、确定性无 trait 元数据 IR 与 ASan/LSan；阶段新增 `tests/traits_gat_smoke.py`（输出 `TRAITS_GAT_OK`）与 `make traits-gat-test`。
- 阶段 7C 进度：泛型 impl、supertrait 父 GAT 投影与 `.anh` 契约已完成（2026-12-22，分支 `feat/traits-gat-7c`）；`src/validate/check.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c` 与 `src/main.c` 实现泛型 impl 本地 GAT 参数按“先 impl 目标模式代入 impl 类型参数、再按投影实参替换本地 GAT 参数”的顺序解析、impl 级 bounds 传递与递归求解、supertrait 父 GAT 投影解析与传递闭包（含 trait 同时声明自身 GAT 与 supertrait、父 trait 默认体与 `const.trait` 投影目标、父 impl 声明顺序无关）、coherence/孤儿规则保持及 `.anh` 可选 `(traits ...)`/`(impls ...)` 段 GAT 声明/绑定规范化序列化与 `anh --check` 变更检测；无 trait/非 GAT 模块的 `.anh` 与 LLVM IR 输出保持字节/确定性兼容；阶段新增 `tests/traits_gat_generic_smoke.py`（输出 `TRAITS_GAT_GENERIC_OK`，`make traits-gat-generic-test`）与 `tests/traits_gat_contract_smoke.py`（输出 `TRAITS_GAT_CONTRACT_OK`，`make traits-gat-contract-test`）。
- 阶段 7D 进度：空参数语义、负例升级与全量验收已完成（2026-12-22，分支 `feat/traits-gat-7d`）；`src/text/frontend.c`、`src/text/parser.c` 将空 GAT 参数列表 `(assoc type NAME (type-params ()))` 统一升级为 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty`，移除 `src/text/parser.c` 中最后的 GAT `E_UNSUPPORTED` 占位拒绝路径；既有 `tests/traits_assoc_smoke.py`、`tests/traits_const_smoke.py`、`tests/traits_objects_spec_smoke.py`、`tests/traits_gat_*_smoke.py` 的 GAT 负例升级为语义断言并补正例/边界/双后端/ASan/LSan/确定性 IR/`.anh` 契约；新增 `tests/traits_gat_7d_smoke.py`（输出 `TRAITS_GAT_7D_OK`，`make traits-gat-7d-test`）并同步全部文档/CI/同步清单；遗留 `(super ...)` 等真正未支持路径仍按既有稳定诊断拒绝。
- 范围：trait 内 `(assoc type NAME (type-params (T ...)))` 声明语法与约束、impl GAT 绑定形态、关联投影与单态化替换规则（含泛型 impl、trait 默认体、supertrait 传递、泛型函数投影与 `(const.trait ...)` 目标）、coherence 与孤儿规则保持、`.anh` 可选 `(traits ...)`/`(impls ...)` 契约扩展与无 trait 模块字节不变、稳定诊断与错误码表、明确非目标、分阶段实现计划与每阶段验收命令、风险与同步清单。
- 相关文档：[TRAITS.md](TRAITS.md)、[GENERICS.md](GENERICS.md)、[ANL_FORMAT.md](ANL_FORMAT.md)、[AI_TOOLING.md](AI_TOOLING.md)、[LANGUAGE_COMPLETION.md](LANGUAGE_COMPLETION.md)、[GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)、[C_FFI.md](C_FFI.md)。
- 测试入口：`make traits-gat-spec-test`（`tests/traits_gat_spec_smoke.py`）、`make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`）、`make traits-gat-test`（`tests/traits_gat_smoke.py`）、`make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`）、`make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`）、`make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`）。

## 1. 背景与当前状态

BA-005 阶段 2 至阶段 6 已分别落地静态 trait/impl 分派、默认方法体、泛型/blanket impl、非泛型关联类型、supertrait 与整数标量关联常量。阶段 5 只支持零参数关联类型 `(assoc type NAME)`；带类型参数的泛型关联类型（generic associated types，GAT）在阶段 7A–7D 中完成了语法/数据模型、具体与泛型 impl 绑定/投影、默认体、supertrait 传递、泛型函数投影、`.anh` 契约与空参数诊断升级，单态化后不进入解释器或 LLVM 后端的运行时表示。

当前编译器（阶段 7D 最终行为，由 `make traits-gat-spec-test` 与 `make traits-gat-7d-test` 固定）：

1. `.anl` 与 `.anlir` 中 trait 声明非空 `(assoc type Item (type-params (T ...)))`（单项、多项）按阶段 7A–7D 语义接受并解析投影；空参数列表 `(assoc type Item (type-params ()))` 在 `.anl`、`.anlir` 与跨模块 import 展开中统一报 `E_TYPE_INVALID [TYPE] at <line>:<column>: associated type type-params must not be empty`。
2. 非泛型关联类型被当作 GAT 应用（如方法签名/默认体/`(const.trait ...)` 目标中写 `(Item u64)`）报 `E_TYPE_INVALID [TYPE] at <line>:<column>: associated type Item cannot be applied to type arguments`。
3. impl 内写 GAT 形态绑定 `(assoc type Item (type-params (T)) u64)` 报 `E_TYPE_INVALID [TYPE] at <line>:<column>: impl associated type binding must be (assoc type NAME TYPE)`。
4. 手写 Core 投影 `(assoc-type Tr Item u64 u64)` 报 `E_TYPE_INVALID [TYPE] at <line>:<column>: assoc-type must be (assoc-type TRAIT ITEM TYPE)`。
5. `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 与 `--json` 对上述输入一致失败，退出码为 1，不产生程序 stdout、LLVM IR 或原生目标文件，不发生崩溃。

阶段 7A 起，`.anl`/`.anlir`/导入展开把 GAT 声明、impl 绑定与带实参投影结构化保留（`lower` 可输出包含这些形态的 Core），并在结构阶段完成名称/元数/畸形/重复等约束诊断；阶段 7B 起启用具体 impl 投影解析、方法签名/默认体替换、泛型函数投影单态化与 `const.trait` 目标归一化；阶段 7C 起启用泛型 impl 本地参数、bounds 传递、supertrait 父 GAT 投影与 `.anh` GAT 契约；阶段 7D 启用空参数稳定诊断并移除占位拒绝。投影替换在进入解释器/LLVM 前完全消除，不新增运行时指令。

阶段 7 全部实现已完成：静态分派语义与阶段 2–6 行为保持不变，空 `(type-params ())` 等畸形声明以稳定 `E_TYPE_INVALID` 诊断拒绝，遗留 `(super ...)`、泛型 trait、泛型 trait 方法等真正未支持特性继续以既有 `E_UNSUPPORTED` 拒绝。

## 2. 语法与约束

### 2.1 trait 声明

非泛型关联类型保持现有语法不变：

```text
(assoc type NAME)
```

GAT 声明扩展为：

```text
(assoc type NAME (type-params (T ...)))
```

示例：

```text
(trait Container
  (assoc type Item (type-params (T)))
  (fn wrap (params (x u64)) (ret (Item u64)) (effects))
  (fn unwrap (params (x (Item bool))) (ret bool) (effects)))
```

约束：

1. `NAME` 必须是合法关联类型标识符（`[A-Za-z][A-Za-z0-9_]*`），不得是内建原始类型名，不得使用保留前缀 `anl_mono_`/`anl_impl_`；同一 trait 内关联类型与关联常量共享唯一名称空间，重复声明报 `E_DUPLICATE_NAME`；每个 trait 最多 64 个关联类型声明（沿用现有上限）。
2. 只有 `(assoc type NAME (type-params (T ...)))` 这一种 GAT 声明形态；`(type-params ...)` 必须是 `type-params` 头和单个参数列表，列表非空，参数名为合法类型参数标识符且互不重复，不得是原始类型原子，不得使用保留前缀，不得命名为 `Self`。
3. GAT 参数是位置化的类型参数，不支持参数默认值、参数级 bounds、const 参数、区域/生命周期参数或嵌套 `(type-params ...)`；GAT 参数不得再被应用为类型构造器（`(T u64)` 报既有 `E_TYPE_INVALID`“type parameter ... cannot be applied to type arguments”）。
4. trait 级类型参数仍不支持：`(trait NAME (type-params ...) ...)` 继续报 `E_UNSUPPORTED [TYPE] generic traits are not supported in this version`。
5. 每个 trait 的关联类型声明有确定元数 `arity`：`(assoc type NAME)` 为 0，`(assoc type NAME (type-params (T ...)))` 为参数列表长度。元数与参数名顺序属于 trait 契约的一部分。
6. trait 方法签名与默认体只能在当前 trait 作用域内使用该 trait 的关联类型名：零元关联类型写作裸 `Item`；GAT 必须写作 `(Item ARG1 ... ARGn)`，实参个数必须等于声明元数。裸写非零元 GAT 名属于类型元数错误；对零元关联类型写 `(Item ARG...)` 报 `E_TYPE_INVALID`（当前稳定消息 `associated type Item cannot be applied to type arguments`）。方法本身仍不支持 `(type-params ...)`（既有 `E_UNSUPPORTED`“generic trait methods are not supported in this version”）。
7. 畸形声明统一报 `E_TYPE_INVALID`：`(assoc type)`、`(assoc type NAME (type-params))`、`(assoc type NAME (type-params ()))`（报 `E_TYPE_INVALID` `associated type type-params must not be empty`）、参数列表含非原子、多余字段等。参数重名报 `E_DUPLICATE_NAME`。

### 2.2 impl 绑定形态

零元关联类型绑定保持现有语法：

```text
(assoc type NAME TYPE)
```

GAT 绑定扩展为：

```text
(assoc type NAME (type-params (U ...)) TYPE)
```

示例（具体 impl 与泛型 impl）：

```text
(type struct Box (type-params (T)) (field value T))
(type struct Pair (type-params (A B)) (field first A) (field second B))

(impl Container (Box u64)
  (assoc type Item (type-params (U)) (Box U))
  ...)

(impl (type-params (T)) Container (Box T)
  (assoc type Item (type-params (U)) (Pair T U))
  ...)
```

约束：

1. 绑定元数必须与 trait 声明的关联类型元数一致；零元关联类型不得写 `(type-params ...)`，GAT 不得省略 `(type-params ...)`，否则报 `E_TYPE_INVALID`（稳定消息 `impl associated type binding must be (assoc type NAME (type-params (T ...)) TYPE)` 或元数不匹配消息 `impl associated type binding for NAME must declare N type parameter(s)`）。
2. 绑定内 `(type-params (U ...))` 的本地参数名可以按位置与 trait 声明参数重命名（alpha 等价），但必须非空、合法、互不重复且不得遮蔽 impl 级类型参数或使用原始类型名；绑定类型 `TYPE` 同时处于 impl 级类型参数与这些本地 GAT 参数的词法作用域内。
3. 每个本地 GAT 参数必须至少出现在 `TYPE` 一次（禁止未使用参数造成契约歧义），否则报 `E_TYPE_INVALID`（`impl associated type binding type parameter U is not used`）。
4. `TYPE` 可以是具体类型、既有泛型实例类型、嵌套类型应用、impl 类型参数或 GAT 本地参数；不得是区域、函数、原始指针、槽类型或 128 位整数类型（沿用既有 `E_TYPE_INVALID`/`E_UNSUPPORTED` 约束，消息 `impl associated type binding must be a concrete non-region type`）。在具体 impl 中，代入后不得残留自由类型参数。
5. 每个 trait 声明的关联类型必须在 impl 中恰好绑定一次：缺失报 `E_TRAIT_METHOD`（`impl TRAIT TYPE is missing associated type NAME`），多余报 `E_TRAIT_METHOD`（`impl TRAIT TYPE has extra associated type NAME`），重复绑定报 `E_IMPL_CONFLICT`（`conflicting associated type NAME in impl TRAIT TYPE`）；同一 impl 中同名关联类型/常量冲突沿用现有规则。
6. 泛型 impl 的 type-params/bounds/目标模式匹配规则与阶段 4 完全相同；GAT 绑定额外的本地参数只在实例化该 impl 时按投影实参替换，不参与 impl 目标模式匹配、coherence 或孤儿规则判定。
7. 方法签名匹配在 `Self := impl 目标类型`、impl 类型参数代入、以及把 trait 方法类型中的 `(Item A1 ... An)` 按该 impl 绑定替换为 `TYPE[U_i := A_i]` 之后逐项比较；不一致报 `E_TRAIT_METHOD`（`method ... has incompatible signature`），仅效果集合不一致仍报 `E_EFFECT_MISMATCH`。

### 2.3 关联投影写法

- `.anl` trait 方法签名、trait 默认体与相关类型检查中，GAT 应用写作 `(Item ARG1 ... ARGn)`；零元关联类型保持裸 `Item`。
- 泛型函数/泛型 impl 中尚未闭合的投影在内部 Core 中统一写作：

```text
(assoc-type TRAIT ITEM SELF ARG1 ... ARGn)
```

其中 `SELF` 是实现类型，`ARG1 ... ARGn` 是 GAT 形参对应的类型实参；`n = 0` 时退化为现有 `(assoc-type TRAIT ITEM SELF)`，与阶段 5 字节兼容。`.anlir` 解析器按 trait 声明元数校验该形式的参数个数。
- `(const.trait (TRAIT SELF) NAME)` 的 `SELF` 位置允许出现 GAT 投影（如 `(const.trait (Tr (Item u64)) N)`）；其自类型先按本 §4 的规则归一化为闭合类型，再查找唯一 impl 的关联常量绑定。关联常量本身仍不支持类型参数（const generics 为非目标）。
- `call.trait` 的参数/返回类型推断与检查在比较前先归一化其中的 GAT 投影；无法推断/冲突 `Self` 或参数数量不匹配沿用既有 `E_TYPE_INVALID`/`E_TRAIT_BOUND`。

## 3. 关联投影与单态化替换规则

不变量与阶段 2–6 一致：解释器与 LLVM 后端只看到闭合的具体 Core；所有 GAT 声明、绑定与投影必须在单态化阶段完全消除，不引入运行时字典、vtable、类型标签或 ABI 变化。

1. **具体 impl 投影解析**：对 `(assoc-type Tr Item S A1 ... An)`，按现有规则在 impl 表中为 `(Tr, S)` 查找唯一具体 impl（若命中泛型 impl，先按目标模式统一得到 impl 类型参数替换）。取出该 impl 的关联类型绑定 `(assoc type Item (type-params (U1 ... Un)) B)`，用 `U1 := A1 ... Un := An` 与 impl 类型参数替换代入 `B`，得到具体类型。若替换结果仍含投影，递归归一化；递归深度沿用统一预算 32，超过预算或检测到循环报 `E_TRAIT_BOUND`（`recursive impl of trait ...` 或预算诊断），不无限展开。
2. **泛型 impl**：泛型 impl 模板本身不生成任何符号；每个具体目标实例化时，先由模式统一得到 `T_j := 具体实参`，再按投影实参 `A_i` 替换绑定中的本地 GAT 参数，最终得到闭合类型。代入后残留自由参数、非法类型或元数错误报 `E_TYPE_INVALID`；impl 级 bound 义务的传递与递归求解保持阶段 4 规则。
3. **trait 默认体**：为具体接收者类型 `S` 实例化带默认体的方法时，先把默认体中的 `Self := S`，把类型位置的 `(Item A1 ... An)` 改写为 `(assoc-type Tr Item S A1 ... An)` 并按当前 impl 的 GAT 绑定解析；默认体内 `call.trait` 与 `const.trait` 的参数/返回/目标类型先完成同一归一化再检查与改写。默认体仍只允许 `Self`、参数、局部变量与既有纯函数（非纯/unsafe/FFI 继续报 `E_EFFECT_MISMATCH`）。
4. **supertrait 传递**：supertrait 闭包仍由阶段 6 规则传播：`(bounds (Child T))`/`(where (Child T))` 蕴含父 trait 义务 `(Parent T)`，因此允许解析 `(call.trait Parent ...)`、父 trait 默认体与父 trait 的 GAT 投影 `(assoc-type Parent Item T A1 ... An)`。父 trait 的 GAT 绑定只在父 trait 的 impl 中查找，不从子 trait 继承或覆盖；每个 trait 的 GAT 声明元数与其 impl 绑定分别校验。`impl Child for T` 缺少父 impl 仍报 `E_TRAIT_BOUND`，与 GAT 无关。
5. **泛型函数投影**：带 `(bounds (Tr T))` 的泛型函数可保留符号投影 `(assoc-type Tr Item T A1 ... An)`（其中 `A_i` 可含其他类型参数或嵌套投影）。每次显式 `(call (inst F S...))`/`(fnref (inst F S...))` 实例化时，先用 `T := 具体实参` 替换所有类型参数与投影实参，再对每个闭合投影按第 1/2 条解析为具体类型并替换到函数签名/函数体中；`const.trait` 的 `SELF` 位置包含投影时同样先归一化。无对应 bound 的投影或闭合后无唯一 impl 报 `E_TRAIT_BOUND`（携带模板位置、义务/投影与 `in instance ... (from ...)` 实例链）；元数不符报 `E_TYPE_MISMATCH`（`associated type Tr.Item expects N type arguments, got M`）；超预算/递归沿用既有规则。
6. **替换语义**：所有替换均为名义结构化替换并对类型参数进行 alpha 等价处理；类型实参顺序固定，规范化类型文本与实例缓存键包含 GAT 实参且保持确定性。不发生隐式 Copy/Clone、隐式转换或生命周期推导；移动/复制、区域、效果与 unsafe 检查在投影替换后的具体类型上由既有检查器执行。
7. **后端与运行时**：GAT 解析只发生在单态化/检查阶段；生成的 `anl_impl_` 具体方法符号、函数布局与阶段 6 一致，不新增 Core 运行时指令，解释器与 LLVM 后端接收同一份具体 Core，`emit-llvm` 不包含 `assoc-type`、GAT 声明或绑定文本且两次输出逐字节一致。

## 4. Coherence 与孤儿规则保持不变

- coherence 唯一键仍是 `(Trait, target pattern)`：同一 `(Trait, Type)` 最多一个 impl，模板-模板、模板-具体、blanket 与具体重叠一律报 `E_IMPL_CONFLICT`。GAT 声明的元数、参数名、绑定类型内容都不参与重叠判定，不得借 GAT 绑定区分两个同目标 impl。
- 孤儿规则仍按模块归属判定：`TRAIT` 在当前模块声明，或目标头部名义类型构造器在当前模块声明；裸类型参数目标视为未覆盖类型。GAT 不改变归属与跨模块合并规则；外部 trait/类型组合仍报 `E_ORPHAN_IMPL`。
- supertrait 父义务检查与阶段 6 相同：`impl Child for T` 必须能解析父 impl，否则 `E_TRAIT_BOUND`；GAT 投影不得作为绕过父义务或 coherence 的手段。
- 不引入 specialization、negative impl、关联类型默认绑定或基于 GAT 重叠的特化选择；重叠必须显式拒绝。

## 5. `.anh` 可选 `(traits ...)`/`(impls ...)` 契约扩展

- 无 trait 模块的 `.anh` 输出继续逐字节不变；实例缓存、`.anlir` 往返与增量构建契约不受影响。
- 非 GAT trait/impl 的规范化声明/绑定形态保持阶段 2–6 的形式；阶段 2C 在存在的 `(traits ...)`/`(impls ...)` 段开头追加确定性 `(contract-hash ...)`/`(codegen-hash ...)`（trait 默认体计入 codegen、impl 方法体不计入，详见 `docs/TRAITS.md` 与 `docs/ANL_FORMAT.md`）；GAT 声明/绑定字段仍只在存在 GAT 时出现；无 trait 模块 `.anh` 继续逐字节不变。
- `(traits ...)` 可选段中，GAT 声明规范化序列化为 `(assoc type NAME (type-params (T ...)))`，保持声明顺序、元数、参数名及其顺序；规范化前后空白与字段顺序确定。
- `(impls ...)` 可选段中，GAT 绑定规范化序列化为 `(assoc type NAME (type-params (U ...)) TYPE)`，保持参数元数与绑定类型规范化文本；impl 方法体变化仍被忽略，绑定类型或元数变化必须被契约比较检测。
- `anh --check` 与构建前接口校验继续比较上述可选段；导入展开器在展开模块中保留相同 GAT 声明/绑定形态，使跨模块投影解析与直接模块内解析一致。
- 原生 ABI（`.anlo`/`.anl.so`/公开导出）继续明确拒绝公开 trait/impl/GAT 导出，不把 GAT 或 trait 元数据写入原生 ABI；GAT 不新增 `.anh` 顶层段名或版本字段。

## 6. 稳定诊断与错误码表

### 6.1 当前实现诊断契约（阶段 7D 最终行为，`make traits-gat-spec-test` 与 `make traits-gat-7d-test` 实跑断言）

| 触发形式 | 错误码 | 规则标签 | 稳定消息 | 退出码/行为 |
|---|---|---|---|---|
| trait 内 `(assoc type Item (type-params ()))`（空参数列表；`.anl`/`.anlir`/import 展开，含泛型 impl/supertrait 组合） | `E_TYPE_INVALID` | `TYPE` | `associated type type-params must not be empty` | 退出码 1；无 stdout、无 IR/目标文件、无崩溃 |
| 非泛型关联类型被应用为 GAT（方法签名/`(const.trait ...)` 目标中的 `(Item u64)`） | `E_TYPE_INVALID` | `TYPE` | `associated type Item cannot be applied to type arguments` | 退出码 1；同上 |
| impl 中 GAT 形态绑定 `(assoc type Item (type-params (T)) u64)`（`.anl`/`.anlir`） | `E_TYPE_INVALID` | `TYPE` | `impl associated type binding must be (assoc type NAME TYPE)` | 退出码 1；同上 |
| 手写 Core GAT 投影多参数 `(assoc-type Tr Item u64 u64)` | `E_TYPE_INVALID` | `TYPE` | `assoc-type must be (assoc-type TRAIT ITEM TYPE)` | 退出码 1；同上 |
| 非泛型 trait 显式拒绝保持既有错误文本 | `E_UNSUPPORTED` | `TYPE` | `generic traits are not supported in this version` | 既有契约不变 |
| 遗留 `(super ...)` 形态 | `E_UNSUPPORTED` | `TYPE` | `supertraits are not supported in this version` | 退出码 1；同上 |
| 非 GAT 关联类型/关联常量与 GAT 正例 | — | — | 阶段 5/6 与阶段 7 行为双后端正例不受影响 | 解释器与 LLVM 原生逐行一致 |

结构阶段稳定诊断（阶段 7A 起，阶段 7D 已启用空参数诊断）：

- `E_TYPE_INVALID [TYPE]`：`associated type type-params must be (type-params (T ...))`、`associated type declaration must be (assoc type NAME) or (assoc type NAME (type-params (T ...)))`、`associated type type parameter NAME collides with a primitive type`、`associated type type parameter cannot be named Self`、`invalid associated type type parameter name`、`impl associated type binding must be (assoc type NAME (type-params (T ...)) TYPE)`、`impl associated type binding for NAME must declare N type parameter(s)`（实现按单复数输出 `type parameter`/`type parameters`）、`impl associated type binding type parameter NAME shadows impl type parameter`、`impl associated type binding must be a concrete non-region type`。
- `E_DUPLICATE_NAME [NAME]`：`duplicate associated type type parameter NAME`、`duplicate associated type NAME`、`name NAME uses reserved prefix PREFIX`。
- `E_TYPE_MISMATCH [TYPE]`：`associated type TRAIT.ITEM expects N type argument(s), got M`（实现按单复数输出 `type argument`/`type arguments`）。
- `E_TRAIT_METHOD [TYPE]` / `E_IMPL_CONFLICT [TYPE]`：缺失/多余/重复关联类型与绑定沿用既有消息。
- 既有非 GAT `(Item ARG...)`、impl GAT 形态绑定在非 GAT trait 上、以及非 GAT 手写投影多实参的负例文本保持不变。

阶段 7D 已完成空参数语义升级：`(type-params ())` 不再由占位 `E_UNSUPPORTED` 门禁拒绝，而是以 `E_TYPE_INVALID` `associated type type-params must not be empty` 在 `.anl`/`.anlir`/import 展开统一报告；既有 `traits_assoc_smoke.py`、`traits_const_smoke.py`、`traits_objects_spec_smoke.py` 与 `traits_gat_*_smoke.py` 负例均已升级为语义断言并补充正例、边界、双后端、ASan/LSan、确定性 IR 与 `.anh` 契约检查。

### 6.2 最终诊断契约（阶段 7A–7D 已生效）

| 情形 | 错误码 | 规则标签 | 稳定消息 |
|---|---|---|---|
| GAT 声明畸形（空/非列表 `type-params`、非原子参数、多余字段） | `E_TYPE_INVALID` | `TYPE` | `associated type type-params must be (type-params (T ...))`；`associated type type-params must not be empty` |
| GAT 参数重名/关联名重复/保留前缀 | `E_DUPLICATE_NAME` | `NAME` | `duplicate associated type type parameter T`；`duplicate associated type Item`；`name ... uses reserved prefix ...` |
| 原始类型名/`Self`/保留名冲突、非法名称 | `E_TYPE_INVALID` | `TYPE` | `associated type name ... collides with a primitive type`；`invalid associated type name` |
| impl GAT 绑定形态错误或元数不匹配 | `E_TYPE_INVALID` | `TYPE` | `impl associated type binding must be (assoc type NAME (type-params (T ...)) TYPE)`；`impl associated type binding for Item must declare N type parameter(s)` |
| impl GAT 本地参数未使用或绑定含非法类型 | `E_TYPE_INVALID` | `TYPE` | `impl associated type binding type parameter U is not used`；`impl associated type binding must be a concrete non-region type` |
| 绑定缺失/多余/重复 | `E_TRAIT_METHOD` / `E_IMPL_CONFLICT` | `TYPE` | `impl TRAIT TYPE is missing associated type NAME`；`impl TRAIT TYPE has extra associated type NAME`；`conflicting associated type NAME in impl TRAIT TYPE` |
| GAT 投影实参元数不符（方法签名/默认体/泛型函数/`const.trait` 目标） | `E_TYPE_MISMATCH` | `TYPE` | `associated type TRAIT.ITEM expects N type arguments, got M` |
| 投影无匹配 impl、泛型缺 bound、递归/超预算 | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait TRAIT for type ...`；`associated type TRAIT.ITEM requires bound (TRAIT T)`；`recursive impl of trait ...` |
| 未知 trait/关联类型名 | `E_UNKNOWN_NAME` | `NAME` | `unknown trait TRAIT`；`unknown associated type TRAIT.ITEM`；`unknown type ...` |
| 绑定替换后方法签名不一致 / 默认体效果不符 | `E_TRAIT_METHOD` / `E_EFFECT_MISMATCH` | `TYPE` / `EFFECT` | `method NAME has incompatible signature`；沿用既有默认体纯函数诊断 |
| trait 级类型参数或其他未支持扩展 | `E_UNSUPPORTED` | `TYPE` | `generic traits are not supported in this version`；`generic trait methods are not supported in this version` |
| coherence/孤儿规则违背 | `E_IMPL_CONFLICT` / `E_ORPHAN_IMPL` | `TYPE` | 沿用阶段 2–6 既有稳定消息，不因 GAT 改变 |

诊断质量继续沿用 [GENERICS.md](GENERICS.md) §7 与 [TRAITS.md](TRAITS.md) §8：统一格式 `E_<CODE> [<RULE>] at <line>:<column>: <message>`；`--json` 含 `code`/`rule`/`file`/`line`/`column`/`message`；所有 CLI 命令在进入解释器/LLVM 前一致失败；未满足约束不得降级为运行时 panic。

## 7. 非目标

以下内容明确不属于阶段 7，且不得通过静默降级或语法糖混入现有语义：

- **HRTB（higher-ranked trait bounds / `for<...>`）与高阶类型量化**：不支持在函数签名、trait 方法或 GAT 参数上声明高阶生命周期/类型量化，也不支持 `for<T>` 形式的约束。
- **const generics**：不支持 const 类型参数、const 泛型关联项、数组长度类型参数化或让 GAT 参数携带常量值；关联常量仍限定阶段 6 的整数标量无参形式。
- **trait 级类型参数**：`(trait Tr (type-params (T ...)) ...)` 继续以 `E_UNSUPPORTED` 拒绝；GAT 只参数化单个关联类型，不把 trait 本身变成泛型模板。
- **specialization**：不引入特化、实例优先级或重叠选择；任意 `(Trait, target pattern)` 重叠继续报 `E_IMPL_CONFLICT`。
- **动态分派与 trait 对象**：不引入 vtable、胖指针、运行时字典、类型标签或 `(dyn Trait)`；GAT 仍完全在单态化阶段擦除。
- **其他高级 trait 特性**：不支持泛型 trait 方法、方法值/部分应用、关联类型默认绑定/关联类型 bounds/关联类型等式约束、negative impl、trait 别名、trait 派生宏、运算符重载、GAT 跨 C ABI/FFI 边界、原生 `.anl.so` 公开 GAT 导出，以及自动修改标准库容器迁移到 GAT（标准库模块计数与公开 API 不变）。
- **运行时/ABI 承诺**：不承诺跨编译单元共享 GAT 实例机器码，不改变现有 `.anh` 非 trait 模块格式、核心指令集、运行时布局或性能基线。

## 8. 分阶段实现计划与验收命令

核心原则：每个阶段都保持“GAT 在进入解释器/LLVM 前完全消除”，不得弱化既有 trait 回归、文档门禁与双后端对拍；阶段 7D 已完成全部正反例与接缝测试升级并移除旧 GAT 占位拒绝文本。

| 阶段 | 改动范围 | 内容与验收 | 验收命令 | 状态 |
|---|---|---|---|---|
| 7-0 规格与拒绝契约 | `docs/TRAITS_GAT.md`、`docs/TRAITS.md`、`tests/traits_gat_spec_smoke.py`、`Makefile`、CI、`scripts/check_sync.py`、`docs/AI_TOOLING.md`、`CHANGELOG.md`、`docs/STDLIB.md`（及镜像） | 固化 GAT 规格、当前稳定拒绝文本与 6+ 形态实跑断言；校验文档必需章节、无禁词/临时路径、相对链接可解析与同步清单；不修改 `src/` 行为 | `make -j4 && make traits-gat-spec-test && make traits-assoc-test && make traits-super-test && make traits-const-test && make test && make sync-test && make consistency-test` | 已完成（本切片） |
| 7A 语法与数据模型 | `src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c` | 接受并结构化表示 GAT trait 声明、impl GAT 绑定与 `(assoc-type ... ARGS)`，完成名称/元数/畸形/重复约束诊断、`.anl`/`.anlir` 往返与 import 展开保留；暂由结构后检查统一报 `E_UNSUPPORTED`，不启用投影替换；新增 `tests/traits_gat_syntax_smoke.py` 覆盖声明/绑定/投影往返、import 展开、全部结构负例、6+ 门禁形态与阶段 2–6 非 GAT 双后端回归 | `make -j4 && make traits-gat-syntax-test`（新增）、`make traits-gat-spec-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`、`make traits-test`、`make test`、`make sync-test`、`make consistency-test` | 已完成（本切片：结构表示与约束诊断落地；投影替换仍禁用，结构后统一 `E_UNSUPPORTED`） |
| 7B 具体 impl、默认体与泛型函数投影 | `src/validate/check.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c` | 实现具体 impl 投影解析、方法签名匹配替换、默认体 `Self` 与 GAT 替换、泛型函数 `(assoc-type ... SELF ARGS...)` 单态化求值、`const.trait` 目标归一化、嵌套/递归预算（32 层）与稳定诊断；解释器/LLVM 双后端逐行对拍与 ASan/LSan；新增 `tests/traits_gat_smoke.py` 覆盖正例（结构/枚举/result 绑定、默认体、泛型投影、const.trait 归一化、import 与 `.anlir` 往返）、负例（缺绑定/歧义/递归预算/未知关联类型/重复绑定/类型不符/7C 门禁）与边界 | `make -j4 && make traits-gat-test`（新增）、`make traits-gat-spec-test`、`make traits-gat-syntax-test`、`make traits-test`、`make traits-assoc-test`、`make traits-const-test`、`make consistency-test` | 已完成（本切片） |
| 7C 泛型 impl、supertrait 与契约 | `src/validate/check.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/main.c` | 泛型 impl 本地 GAT 参数替换与 bounds 传递、supertrait 父 GAT 投影解析与传递闭包、coherence/孤儿规则回归保持、`.anh` `(traits ...)`/`(impls ...)` GAT 序列化与变更检测、无 trait/非 GAT 模块字节不变 | `make -j4 && make traits-gat-generic-test`（新增）、`make traits-gat-contract-test`（新增）、`make traits-generic-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`、`make traits-default-test`、`make sync-test` | 已完成（本切片） |
| 7D 文档、升级负例与全量验收 | `docs/TRAITS_GAT.md`、`docs/TRAITS.md`、`docs/ANL_FORMAT.md`、`docs/LANGUAGE_COMPLETION.md`、`docs/AI_TOOLING.md`、`docs/STDLIB.md` 双副本、`CHANGELOG.md`、`BACKLOG_AUDIT.md`、技能文档、`scripts/check_sync.py`、`Makefile`、CI | 将 `tests/traits_assoc_smoke.py`/`tests/traits_const_smoke.py`/`tests/traits_objects_spec_smoke.py` 等既有 GAT 负例升级为 `E_TYPE_INVALID associated type type-params must not be empty` 语义断言并补正例/边界/双后端/ASan/LSan/确定性 IR/`.anh` 契约；新增 `tests/traits_gat_7d_smoke.py`（`TRAITS_GAT_7D_OK`）与 `make traits-gat-7d-test`；同步文档与技能并移除旧 GAT 拒绝文本 | `make -j4 && make traits-gat-7d-test && make traits-gat-test && make traits-gat-generic-test && make traits-gat-contract-test && make traits-gat-spec-test && make traits-gat-syntax-test && make traits-test && make traits-spec-test && make traits-default-test && make traits-generic-test && make traits-assoc-test && make traits-super-test && make traits-const-test && make test && make sync-test && make consistency-test && make docs-drift-test && make language-completion-test` | 已完成（本切片） |

每阶段合入前都必须保证 `make test`、`make sync-test`、`make consistency-test` 与全部既有 `traits-*` 门禁保持通过；阶段 7D 验收还应包含 `make sanitize`（或等价 ASan/LSan 子集）与 `emit-llvm` 两次输出哈希一致。

## 9. 风险与同步清单

### 9.1 风险

1. **多解析路径漂移**：`.anl` 前端、`.anlir` Core 解析器、导入展开器、接口序列化（`.anh`）与检查器各自有 trait/关联类型解析分支；GAT 元数与名称必须五处一致，否则易出现模块内通过、跨模块失败或 `.anlir` 往返不一致。缓解：共享元数规则与同一组负例覆盖所有入口。
2. **`.anh` 字节稳定与契约哈希**：任何无条件新增字段都会破坏无 trait 模块的逐字节兼容；GAT 字段必须仅在出现 GAT 时输出，并保持声明顺序与规范化文本。阶段 2C 的 `contract-hash`/`codegen-hash` 仅出现在存在的 `(traits ...)`/`(impls ...)` 段且覆盖 GAT 声明/绑定规范化文本，已与 GAT 契约字段同步并纳入实例缓存键与构建指纹，避免增量构建误复用。
3. **诊断升级协调**：阶段 7D 已同步升级 `tests/traits_assoc_smoke.py`、`tests/traits_const_smoke.py`、`tests/traits_objects_spec_smoke.py`、`tests/traits_gat_*_smoke.py` 与规格门禁中的空参数负例，保留等量或更强的断言并补充正例/边界/双后端覆盖，未静默删除断言。
4. **替换递归与规范化歧义**：GAT 投影可嵌套（绑定类型或投影实参含其他投影），必须用统一深度/实例预算和确定性类型键防无限展开；元数必须在归一化前校验，避免把 `(Item A B)` 误匹配为元数 1 的投影。
5. **泛型 impl 与本地参数混淆**：impl 目标模式统一得到的类型参数替换与 GAT 本地参数替换处于不同命名空间，实现时需明确阶段顺序（先模式匹配 impl 参数，再按投影实参替换本地 GAT 参数），避免变量捕获或错误 free-parameter 残留。
6. **supertrait 与默认体交互**：`(bounds (Child T))` 传递闭包可解析父 trait 投影与默认体，但父 GAT 绑定只能来自父 impl；默认体替换需同时处理 `Self`、GAT 投影和嵌套 `call.trait`/`const.trait`，否则双后端可能出现语义分歧。
7. **coherence/孤儿回归**：GAT 绑定内容不得参与 impl 重叠判定；若在模式统一中误纳入 GAT 参数，会破坏阶段 4 blanket/嵌套模式重叠拒绝与孤儿检查。
8. **工具与同步面较多**：文档、AI 工具链、技能、CI、Makefile、同步脚本与多个既有测试引用需要同批更新；漏改会导致 `make sync-test`/`make docs-drift-test` 失败。

### 9.2 同步清单

实现任一阶段时按以下清单同步（阶段 7A–7D 已同步全部文档/门禁/编译器项）：

- 编译器与接口：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/main.c`（`.anh` 契约）、`include/anlangc/diag.h`/`src/diag/diag.c`（仅在新增诊断码时）、`src/eval/eval.c` 与 `src/backend/llvm.c`（保持无新增 GAT 运行时指令，仅验证具体 Core 消费）。
- 文档：`docs/TRAITS_GAT.md`、`docs/TRAITS.md`、`docs/ANL_FORMAT.md`、`docs/GENERICS.md`、`docs/LANGUAGE_COMPLETION.md`、`docs/AI_TOOLING.md`、`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（字节一致）、`CHANGELOG.md`（父仓库与需要时的 `anlang/CHANGELOG.md`）、`BACKLOG_AUDIT.md`（BA-005 状态）；不改变标准库模块列表与 MCP 模块计数，除非独立变更引入新模块。
- 测试与门禁：`tests/traits_gat_spec_smoke.py`、`tests/traits_gat_*_smoke.py`（已包含 `tests/traits_gat_syntax_smoke.py`、`tests/traits_gat_smoke.py`、`tests/traits_gat_generic_smoke.py`、`tests/traits_gat_contract_smoke.py` 与 `tests/traits_gat_7d_smoke.py`）、既有 `tests/traits_assoc_smoke.py`/`tests/traits_const_smoke.py`/`tests/traits_super_smoke.py` 的 GAT 负例升级、`tests/traits_spec_smoke.py`、`tests/docs_drift_smoke.py`、`tests/language_completion_smoke.py`。
- 工具与流程：`Makefile`（`traits-gat-spec-test`、`traits-gat-syntax-test`、`traits-gat-test`、`traits-gat-generic-test`、`traits-gat-contract-test`、`traits-gat-7d-test`）、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`anlang` 与 `anlang-dev` 技能文档；如调整 MCP 工具说明或标准库摘要才更新 `mcp/anlang_mcp.py`。
- 提交与验收：遵循仓库提交规范；每阶段验证解释器与 LLVM 原生双后端逐行一致、ASan/LSan 无泄漏、既有 `traits-*` 与 `make test`/`make sync-test`/`make consistency-test` 全绿，不声称未运行的检查。
