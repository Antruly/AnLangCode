# trait / impl / 约束系统设计 v0.1（BA-005 阶段 2 静态分派、阶段 3 默认方法、阶段 4 泛型 impl、阶段 5 关联类型、阶段 6 supertrait 与关联常量、阶段 7A–7D GAT 已完成）

- 状态：阶段 2 静态单态化垂直切片、阶段 3 trait 默认方法切片、阶段 4 泛型/blanket impl 切片、阶段 5 关联类型（associated type）切片、阶段 6 supertrait 切片与关联常量（associated const）切片均已实现（2026-12-22，分支 `feat/traits-impl` / `feat/traits-default-methods` / `feat/traits-generic-impl` / `feat/traits-assoc` / `feat/traits-super` / `feat/traits-const`）；设计与 v1 语义继续冻结
- 阶段 7 设计单：GAT 泛型关联类型规格与实现已完成（`docs/TRAITS_GAT.md`，[TRAITS_GAT.md](TRAITS_GAT.md)，阶段 7A–7D 分支 `feat/traits-gat-syntax` / `feat/traits-gat-impl` / `feat/traits-gat-7c` / `feat/traits-gat-7d`）；规格切片仅新增规格文档与规格门禁，分阶段实现计划、投影替换规则、`.anh` 契约、诊断表、非目标与同步清单见该文档；规格门禁 `make traits-gat-spec-test`（`tests/traits_gat_spec_smoke.py`）。
- 阶段 7A 语法与数据模型：GAT trait 声明 `(assoc type NAME (type-params (T ...)))`、impl GAT 绑定 `(assoc type NAME (type-params (U ...)) TYPE)` 与带实参投影 `(assoc-type TRAIT ITEM SELF ARG...)` 已在 `.anl`/`.anlir`/import 展开中结构化保留并完成名称/元数/畸形/重复约束诊断（`E_TYPE_INVALID`/`E_DUPLICATE_NAME`/`E_TYPE_MISMATCH`/`E_TRAIT_METHOD`/`E_IMPL_CONFLICT`），`.anl`/`.anlir` 往返与 import 展开保留这些形态；阶段 7B 起投影替换全面启用；阶段门禁 `make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`，输出 `TRAITS_GAT_SYNTAX_OK`），详见 [TRAITS_GAT.md](TRAITS_GAT.md) §8 表 7A。
- 阶段 7B 具体 impl、默认体与泛型函数投影：具体 impl GAT 绑定/投影解析、方法签名匹配替换、trait 默认体 `Self`/GAT 替换、泛型函数 `(assoc-type ... SELF ARGS...)` 单态化求值、`(const.trait (TRAIT PROJECTION) NAME)` 目标归一化、嵌套投影与 32 层递归预算/精确环检测诊断已实现（`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`）；具体绑定支持结构体/枚举/既有泛型实例/具体 `result` 类型与 `array` 类型应用；解释器与 LLVM 原生双后端逐行对拍、确定性无 trait 元数据 IR 与 ASan/LSan；阶段门禁 `make traits-gat-test`（`tests/traits_gat_smoke.py`，输出 `TRAITS_GAT_OK`），详见 [TRAITS_GAT.md](TRAITS_GAT.md) §8 表 7B。
- 阶段 7C 泛型 impl、supertrait 与契约：泛型 impl 本地 GAT 参数按先 impl 类型参数、后本地 GAT 参数顺序替换并替代入绑定类型，impl 级 bounds 传递与递归求解保持阶段 4 规则；supertrait 父 GAT 投影按父 trait 自身 impl 解析（含传递闭包、默认体、`const.trait` 目标、泛型父/子 impl 与声明顺序无关），与子 trait 自身 GAT 共存；coherence 仍只按 `(trait, target pattern)` 判定，孤儿规则保持；`.anh` 可选 `(traits ...)`/`(impls ...)` 段规范化序列化 GAT 声明与绑定并支持 `anh --check` 变更检测，无 trait/非 GAT 模块 `.anh` 与 IR 字节/确定性兼容（`src/validate/check.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/main.c`）；阶段门禁 `make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`，输出 `TRAITS_GAT_GENERIC_OK`）与 `make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`，输出 `TRAITS_GAT_CONTRACT_OK`），详见 [TRAITS_GAT.md](TRAITS_GAT.md) §8 表 7C。
- 阶段 7D 空参数语义与全量验收：`src/text/parser.c`、`src/text/frontend.c` 将空 `(type-params ())` GAT 参数列表统一诊断为 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 并移除最后的 GAT `E_UNSUPPORTED` 占位拒绝路径；遗留 `(super ...)` 形态保持 `E_UNSUPPORTED`；既有 GAT 负例升级为语义断言并补充正例/边界/双后端/ASan/LSan/确定性 IR/`.anh` 契约；新增阶段门禁 `make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`），详见 [TRAITS_GAT.md](TRAITS_GAT.md) §8 表 7D。
- 阶段 8 设计单：trait 对象/动态分派与方法值规格设计已完成（`docs/TRAITS_OBJECTS.md`，[TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)，分支 `feat/traits-object-spec`）；当前 trait 名作类型、`(dyn Trait)`、方法值相关形态仍以既有稳定 `E_UNKNOWN_NAME [NAME]/[ANL]` 文本（`unknown type Eq`、`unknown type dyn`、`function is not visible` 等）与 `E_UNSUPPORTED [TYPE]` 文本（`generic traits are not supported in this version`、`generic trait methods are not supported in this version`、`trait method bounds are not supported in this version` 等）拒绝，不改这些文本；本切片仅新增规格文档与规格门禁，不修改 `src/` 编译器行为；`(dyn Trait)` 表示、胖指针/vtable 布局、对象安全规则、方法值语法/接收者绑定/效果所有权、单态化 vs 动态分派取舍、`.anh` 契约与 ABI 版本、诊断表、非目标、分阶段实现计划与风险同步清单见该文档；规格门禁 `make traits-object-spec-test`（`tests/traits_objects_spec_smoke.py`，输出 `TRAITS_OBJECTS_SPEC_OK`）。
- 阶段 8A 语法/类型/诊断码：`.anl` 前端、`.anlir` Core 解析器、导入展开器与检查器已结构化解析并保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)` 与三种 `(method ...)` 形态（`.anl`/`.anlir`/import 展开往返一致）；新增稳定诊断码 `E_TRAIT_OBJECT`（同步 `include/anlangc/diag.h`、`src/diag/diag.c`、`docs/DIAGNOSTICS.md` 最小负例与 `tests/diagnostics_catalog_smoke.py`）；畸形 dyn 类型报 `E_TYPE_INVALID [TYPE] dyn type must be (dyn TRAIT)`/`dyn type takes exactly one trait in this version`，未知或不可见 trait 报 `E_UNKNOWN_NAME [NAME] unknown trait Trait`，对象安全违规与裸动态未绑定方法值报 `E_TRAIT_OBJECT [TYPE]`；统一 `.anlir` 的 dyn 拒绝路径为 `E_UNKNOWN_NAME [NAME] unknown type dyn`；结构合法但尚未实现的执行路径由结构后检查统一拒绝：`dyn.make`/`call.dyn` 报明确 `E_UNSUPPORTED [TYPE] dyn.make is not supported in this version` / `call.dyn is not supported in this version`，方法值保持既有 `E_TYPE_INVALID [ANL] unknown expression form`，合法 `(dyn Trait)` 类型保持既有 `unknown type dyn`，不改写既有静态分派与 trait 语义；既有 trait 名作类型、`fnref`、泛型 trait/方法/bounds/GAT 拒绝文本保持不变；阶段门禁 `make traits-object-syntax-test`（`tests/traits_object_syntax_smoke.py`，输出 `TRAITS_OBJECT_SYNTAX_OK`），详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §9 表 8A。
- 阶段 8B 对象安全、vtable 布局与静态构造：对象安全规则在 `(dyn Trait)` 类型位置、`(dyn.make ...)` 与 `(call.dyn ...)` 三处一致执行（trait 级类型参数、泛型 trait 方法/impl 方法形态、关联类型/关联常量/GAT、按值/`own` `Self` 接收者、`Self` 非接收者位置、递归 supertrait 闭包、默认体纯函数限制与重复/歧义，稳定 `E_TRAIT_OBJECT [TYPE]`）；`(dyn.make TRAIT EXPR)` 解析唯一静态 impl（缺失 `E_TRAIT_BOUND`）、要求 `alloc` 效果（`E_EFFECT_MISMATCH`）并生成两指针胖指针 `{data, vtable}`（`x86_64` 16 字节/对齐 8）与静态只读 vtable/thunk/drop 槽（`VTABLE_ABI_VERSION = 1`，内部符号 `anl_vtable_<encoded module>__<encoded trait>__<encoded type>`，supertrait 闭包深度优先槽序后接当前 trait 方法声明顺序，槽序/布局确定性、`emit-llvm` 两次 SHA-256 一致）；`(drop ...)` 精确消费一次并经 vtable drop 槽丢弃具体值后释放 data（重复消费 `E_INIT_READ`、未消费 `E_UNCONSUMED_VALUE`）；FFI/`(export c)`/原生公开导出以 `E_TYPE_INVALID [TYPE] trait-object type is not allowed in C ABI signatures` 拒绝；`call.dyn` 在 8B 当时仍以明确 `E_UNSUPPORTED [TYPE] call.dyn is not supported in this version` 拒绝（8C 已实现），`(method ...)` 保持既有拒绝；无 trait 对象模块 `lower`/LLVM IR/`.anh` 字节不变，解释器与 LLVM 原生双后端（ASan/LSan 无泄漏）一致；阶段门禁 `make traits-object-safety-test`（`tests/traits_object_safety_smoke.py`，输出 `TRAITS_OBJECT_SAFETY_OK`），详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §9 表 8B。
- 阶段 8C 动态分派 `call.dyn`：`(call.dyn TRAIT METHOD RECEIVER ARG...)` 在 `.anl`/`.anlir`/import 展开与解释器/LLVM 原生双后端执行；检查/单态化阶段解析为内部 `call.dyn.concrete`（supertrait 闭包槽序固定槽号、接收者模式、效果、unsafe 标记、实参与返回类型及区域替换），解释器按 vtable 槽调用具体 `anl_impl_*` 方法，LLVM 从胖指针 data/vtable 读取槽偏移 `(3 + slot) * 8` 后间接调用 thunk；接收者支持 `(ref r (dyn Trait))`、`(ref-mut r (dyn Trait))` 与拥有 `(dyn Trait)`（owned 接收者精确消费并释放），`(ref-mut r Self)` 方法拒绝共享借用（`E_TYPE_MISMATCH`），接收者/实参数量或类型不匹配报 `E_TYPE_MISMATCH` 稳定消息，方法效果并入调用者（`E_EFFECT_MISMATCH`），`(safety unsafe)` 方法必须在 `(unsafe ...)` 或 `(safety unsafe)` 函数内调用（`E_UNSAFE_CONTEXT` `call to unsafe trait method Trait.foo requires unsafe context`），借用对象/返回借用逃逸沿用 `E_REGION_ESCAPE`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT`；`(method ...)` 保持 8D 前的 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝文本；双后端逐行对拍、ASan/LSan 无泄漏、`emit-llvm` 两次 SHA-256 确定、vtable 内部符号不导出、FFI/`(export c)`/原生公开导出拒绝保持与 `.anh`/静态分派布局不变；阶段门禁 `make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，输出 `TRAITS_OBJECT_DYN_OK`），详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §9 表 8C。
- 范围：`(trait ...)`、`(impl ...)`、`(where ...)`、`(bounds ...)`、`(call.trait ...)` 的语法/结构检查，v1 静态单态化分派语义，coherence 与孤儿规则，与泛型/函数值/区域/FFI 的交互，解释器与 LLVM 双后端实现状态，明确的非目标，错误码表与迁移路径。
- 当前实现：非泛型 trait + 具体 impl + 泛型/blanket impl（`(impl (type-params (T ...)) (bounds ...) Trait (Box T) ...)` 形式，支持嵌套类型应用、裸类型参数 blanket 目标与 impl 级 bounds）+ 显式 `(inst ...)` 模板签名 `(bounds ...)`/`(where ...)` 求解 + `(call.trait ...)` 静态改写为普通具体 Core 调用（`anl_impl_` 前缀）；trait 方法可带默认体（仅使用 `Self`/参数/既有纯函数），impl 可省略带默认体的方法（缺失必需方法仍报既有 `E_TRAIT_METHOD`）或覆盖默认体，默认体在单态化时按接收者类型替换 `Self` 并生成具体 `anl_impl_` 函数；coherence、孤儿规则、方法集合/签名/效果一致性诊断；同 trait 多个不同类型 impl 按类型选择；跨模块 import 展开与 `.anh` 可选 `(traits ...)`/`(impls ...)` 契约保留默认体与泛型 impl 头部（type-params/bounds/目标模式）；泛型 impl 按具体实例类型按需实例化并传递/求解 impl 级 bound 义务（含递归 bound 链、未满足报 `E_TRAIT_BOUND`、递归模板报 `E_TRAIT_BOUND`）；coherence 以模式统一判定模板-模板/模板-具体/blanket 重叠，孤儿规则在模式头部/未覆盖类型参数上判定；解释器与 LLVM 原生双后端逐行一致；ASan/LSan 原生运行检查；阶段 5 关联类型：trait 体内 `(assoc type NAME)` 声明、impl 内 `(assoc type NAME TYPE)` 绑定（具体类型、既有泛型实例类型 `(Box u64)` 或泛型 impl 中引用 impl 类型参数），trait 方法签名/默认体及 `call.trait` 类型检查中可使用关联类型名，单态化/impl 解析时按具体 impl 绑定替换为具体类型（泛型 impl 按匹配类型实参替换绑定中的 impl 类型参数），泛型函数中的关联类型投影以内部 `(assoc-type TRAIT ITEM SELF)` Core 形式在实例化时求值；缺失绑定/额外关联名报 `E_TRAIT_METHOD`、重复绑定报 `E_IMPL_CONFLICT`、非法绑定类型/遗漏关联名报 `E_TYPE_INVALID`/`E_UNKNOWN_NAME`、方法签名与绑定后类型不一致报 `E_TRAIT_METHOD`、无匹配 impl 报 `E_TRAIT_BOUND`；coherence/孤儿规则与泛型 blanket impl 判定保持不变；`.anl`/`.anlir`/导入展开/`.anh` 可选段串联支持，无 trait 模块输出逐字节不变；阶段 6 关联常量：trait 体内 `(assoc const NAME TYPE VALUE)` 声明（名称为整数标量类型且唯一，VALUE 为支持的纯整数字面量或既有 const 形式），impl 内 `(assoc const NAME VALUE)` 为每个声明提供唯一绑定；访问语法冻结为 `(const.trait (TRAIT TYPE) NAME)`（显式 trait 与 Self 类型，等价于 `call.trait` 的 `(TRAIT TYPE)` 形式），前端降级为内部 Core 表达式 `(assoc-const TRAIT ITEM TYPE)`，在单态化/impl 解析时按具体 impl 绑定替换为 Core `(const TYPE LITERAL)`；可在 trait 方法签名之后的默认体、impl 方法体与带 bound 的泛型函数投影中使用，泛型 impl 方法可访问当前 impl 自身的关联常量；缺失绑定/多余关联名报 `E_TRAIT_METHOD`、重复绑定报 `E_IMPL_CONFLICT`、非法类型或值类型不符报 `E_TYPE_INVALID`、重复声明报 `E_DUPLICATE_NAME`、未知关联常量报 `E_UNKNOWN_NAME`、无匹配 impl 或缺 bound 报 `E_TRAIT_BOUND`；`.anl`/`.anlir`/导入展开/`.anh` 可选段保留实现，无 trait 模块输出逐字节不变；GAT 泛型关联类型与遗留 `(super ...)` 形态继续以 `E_UNSUPPORTED` 拒绝；阶段 6 supertrait：trait 声明支持 `(supertrait Parent)` 与 `(supertraits Parent...)`（`.anl`/`.anlir`/导入展开/`.anh` 可选 trait 段保留），任意 `impl Child for T`（具体、泛型与 blanket impl）必须有匹配的 `impl Parent for T`（可直接解析或通过 impl bounds/传递 bounds 求解，否则 `E_TRAIT_BOUND`）；bounds 传递闭包使 `(bounds (Child T))`/`(where (Child T))` 允许 `(call.trait Parent ...)`、关联投影与默认方法体调用；未知 supertrait 报 `E_UNKNOWN_NAME`、重复条目报 `E_DUPLICATE_NAME`、循环报 `E_TRAIT_BOUND`（消息 `cyclic supertrait relationship involving trait ...`）、非 trait 位置声明报 `E_TYPE_INVALID`（消息 `supertrait clause is only allowed in trait declarations`）；coherence/孤儿规则保持；解释器与 LLVM 原生双后端逐行一致与 ASan/LSan。 阶段 7A GAT 语法与数据模型已实现：`.anl`/`.anlir`/导入展开结构化保留 `(assoc type NAME (type-params (T ...)))`、impl GAT 绑定与 `(assoc-type TRAIT ITEM SELF ARG...)` 投影，名称/元数/畸形/重复约束稳定诊断，结构后仍统一以既有稳定 `E_UNSUPPORTED` 文本拒绝，由 `make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`）固定。阶段 7B 具体 impl、默认体与泛型函数投影已实现并由 `make traits-gat-test`（`tests/traits_gat_smoke.py`）固定；阶段 7C 泛型 impl 本地 GAT 参数、bounds 传递、supertrait 父 GAT 投影与 `.anh` GAT 契约已实现并由 `make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`）与 `make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`）固定；空 `(type-params ())` 仍以既有稳定 `E_UNSUPPORTED` 文本拒绝，阶段 7D 收尾。
- 测试入口：`make traits-test`（`tests/traits_smoke.py`，正反例/双后端对拍/确定性/ASan/LSan）；`make traits-spec-test`（`tests/traits_spec_smoke.py`，文档契约 + 22 项既有负例已从 `E_UNSUPPORTED` 升级为明确语义断言，未削弱断言数量与检查力度）；`make traits-default-test`（`tests/traits_default_smoke.py`，阶段 3 默认方法正反例/覆盖/缺失必需方法/签名不匹配/coherence/孤儿/纯函数限制/import 展开/.anh 契约/解释器与 LLVM 双后端逐行对拍/ASan/LSan）；`make traits-generic-test`（`tests/traits_generic_smoke.py`，阶段 4 泛型/blanket impl 正反例/嵌套类型应用/impl 级 bounds 传递/default 方法/跨模块 import/.anlir/.anh 契约/双后端对拍/ASan/LSan）；`make traits-assoc-test`（`tests/traits_assoc_smoke.py`，阶段 5 关联类型正反例/绑定替换/默认体/泛型 impl/通用函数投影/call.trait/coherence/孤儿/`E_TRAIT_BOUND`/`.anlir`/import 展开/`.anh` 契约/解释器与 LLVM 双后端逐行对拍/ASan/LSan）；`make traits-super-test`（`tests/traits_super_smoke.py`，阶段 6 supertrait 正反例/传递 bounds/默认体/泛型与 blanket impl/关联投影/边界/`.anlir`/import 展开/`.anh` 契约/解释器与 LLVM 双后端逐行对拍/ASan/LSan）；`make traits-const-test`（`tests/traits_const_smoke.py`，阶段 6 关联常量声明/绑定/`(const.trait ...)` 访问/trait 默认体/impl 方法/泛型函数投影/泛型 impl/边界整数值/既有 const 表达式/稳定诊断/`.anlir`/import 展开/`.anh` 契约/解释器与 LLVM 双后端逐行对拍/ASan/LSan）；`make traits-gat-spec-test`（`tests/traits_gat_spec_smoke.py`，阶段 7 GAT 规格门禁：文档章节/无禁词与临时路径/相对链接、同步契约、空 GAT 参数列表 `E_TYPE_INVALID` 与畸形形态稳定拒绝、退出码 1、无崩溃及 GAT/非 GAT 正例双后端回归）；`make traits-object-spec-test`（`tests/traits_objects_spec_smoke.py`，阶段 8 trait 对象/动态分派/方法值规格设计门禁：文档章节/无禁词与临时路径/相对链接、同步契约、当前编译器 6+ 拒绝形态稳定 `E_UNKNOWN_NAME`/`E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝、退出码 1、无崩溃及非 trait 对象正例双后端回归，输出 `TRAITS_OBJECTS_SPEC_OK`）；`make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`，阶段 7A GAT 语法与数据模型门禁）；`make traits-gat-test`（`tests/traits_gat_smoke.py`，阶段 7B 具体 GAT 实现门禁）；`make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`，阶段 7C 泛型 impl/bounds 传递/supertrait 父 GAT 投影/coherence/孤儿规则门禁）；`make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`，阶段 7C `.anh` GAT 序列化/变更检测与无 trait/非 GAT 字节兼容门禁）；`make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`，阶段 7D 空参数语义与全量验收门禁，输出 `TRAITS_GAT_7D_OK`）；`make traits-object-syntax-test`（`tests/traits_object_syntax_smoke.py`，阶段 8A trait 对象/方法值语法、类型与诊断码门禁，输出 `TRAITS_OBJECT_SYNTAX_OK`）；`make traits-object-safety-test`（`tests/traits_object_safety_smoke.py`，阶段 8B 对象安全、vtable 布局/槽序/ABI 与静态构造/释放门禁，输出 `TRAITS_OBJECT_SAFETY_OK`）；`make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，阶段 8C `call.dyn` 动态分派/接收者借用与所有权/效果合并/unsafe/区域逃逸门禁，输出 `TRAITS_OBJECT_DYN_OK`）。- 相关文档：[TRAITS_GAT.md](TRAITS_GAT.md)（阶段 7 GAT 规格单）、[TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)（阶段 8 trait 对象/动态分派/方法值规格单）、[GENERICS.md](GENERICS.md)（§3.4）、[ANL_FORMAT.md](ANL_FORMAT.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)、[C_FFI.md](C_FFI.md)、[LANGUAGE_COMPLETION.md](LANGUAGE_COMPLETION.md)、[AI_TOOLING.md](AI_TOOLING.md)。
## 1. 状态与范围

当前版本的语言实现包含**显式泛型与单态化**以及**阶段 2 静态 trait/impl 分派切片**：模板声明通过结构检查，调用点写 `(call (inst NAME TYPE...) ...)` 或 `(fnref (inst NAME TYPE...))`，前端按具体类型实参生成闭合实例；trait 声明、具体 impl、泛型/blanket impl 与 bounds/where 子句在单态化阶段被校验；模板体中的 `(call.trait ...)` 被解析为唯一 `impl` 方法并改写成普通具体 Core 调用。运行时与后端不看到 trait 名称、约束字典、vtable、类型标签或动态查找路径。

当前位置（本切片）已落地：

1. `.anl` 前端、导入展开器、Core 文本解析器接受 `(trait NAME [(supertrait P)|(supertraits P...)] ...)`、具体 `(impl TRAIT TYPE ...)` 与泛型 `(impl (type-params (T ...)) [(bounds|where (TRAIT TYPE)...)] TRAIT TYPE ...)`（顶层或 `(types ...)` 中）、trait 方法默认体（`.anl` 方法体在签名后直接写语句，Core 中规范化为 `(locals ...)`/`(blocks ...)`）、函数签名 `(bounds ...)`/`(where ...)` 与 `(call.trait ...)`，并完成名称/结构/目标模式检查（泛型 impl 目标必须使用所有类型参数，不允许类型参数被再次应用或区域/函数/指针目标）；顶层 `(where ...)` 仍按保留语法报 `E_UNSUPPORTED`。
2. 单态化阶段建立 trait/impl 表，检查重复 trait/method、未知 trait、coherence（同一 `(trait, type)` 重复 impl）、孤儿规则（跨模块导入时 trait 与头部类型均来自其他模块）、方法集合与签名（参数/返回/区域 alpha 等价/安全属性/效果）一致性；带默认体的方法允许 impl 省略，缺失必需方法仍报 `E_TRAIT_METHOD`，impl 覆盖默认体时与 trait 声明逐项匹配。
3. 模板实例化按替换后的 `(Trait S)` 义务查找唯一 impl；缺失报 `E_TRAIT_BOUND`，诊断包含模板位置、替换后的义务与 `in instance ... (from ...)` 实例链；带 bounds 模板缺少对应 bound 的 `call.trait` 在模板结构检查阶段报 `E_TRAIT_BOUND`。
4. `(call.trait ...)` 支持显式 `(TRAIT TYPE)` 与从实参推断 `Self`；无法唯一推断或冲突时报 `E_TYPE_INVALID`；解析成功后改写为对 `anl_impl_<module>__<trait>__<type>__<method>` 的普通 `call`，impl 方法（显式覆盖或由 trait 默认体单态化生成的实例方法）生成为普通具体 Core 函数（内部符号、不导出），默认体只在生成实例方法时按 `Self := TYPE` 替换并做移动/复制调整。
5. 解释器与 LLVM 后端不新增指令，继续消费同一份具体 Core；`emit-llvm` 两次输出逐字节一致，IR 中不含 `call.trait`/约束语法/vtable；原生输出与解释器逐行一致。
6. 阶段 2/3/4/5/6/7 之外的扩展（遗留 `(super ...)` 形态、泛型 trait 方法/泛型 impl 方法、跨 C ABI trait 导出等）仍以明确 `E_UNSUPPORTED`/`E_UNKNOWN_NAME`/`E_TYPE_INVALID` 拒绝（阶段 7 GAT 已实现，空 GAT 参数列表报 `E_TYPE_INVALID` associated type type-params must not be empty；trait 名作类型、`(dyn Trait)`、方法值的实跑拒绝码与稳定消息见阶段 8 规格 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)），不静默忽略；默认体不得调用非纯函数、内建效应操作或 unsafe/FFI，否则报稳定 `E_EFFECT_MISMATCH`。
7. 阶段 4 泛型/blanket impl：impl 级 `(type-params ...)` 与可选 `(bounds ...)`/`(where ...)` 子句被结构化表示并校验；目标类型模式支持嵌套类型应用（如 `(Box (Box T))`）、多类型参数与裸类型参数 blanket 形式；具体 impl 实例按需从模板实例化，方法签名与默认方法体按具体实参与 `Self := 具体类型` 替换并改写其中 `call.trait`，impl 级 bound 义务随实例化传递并递归求解（`(Box (Box u64))` 可沿 `Eq T => Eq (Box T)` 链求解到 `Eq u64`）；coherence 用模式统一判定重叠，孤儿规则对模式头部/未覆盖类型参数判定；`E_TRAIT_BOUND`/`E_IMPL_CONFLICT`/`E_ORPHAN_IMPL`/`E_TRAIT_METHOD`/`E_TYPE_INVALID` 稳定诊断；导入展开与 `.anh` 契约保留泛型 impl 头部，解释器与 LLVM 原生双后端逐行一致。
8. 阶段 5 关联类型：trait 支持 `(assoc type NAME)` 声明（同一 trait 名称唯一，最多 64 个）；impl 通过 `(assoc type NAME TYPE)` 为每个声明的关联类型提供唯一绑定，绑定类型必须是闭合具体类型或既有泛型实例类型（泛型 impl 中可引用 impl 类型参数并随实例化替换）。trait 方法签名、trait 默认体及 `call.trait` 的类型检查/默认体降级可使用当前 trait 的关联类型名；泛型函数中的未解析关联类型以 Core `(assoc-type TRAIT ITEM SELF)` 投影形式保留并在实例化/impl 解析时按绑定替换。缺失绑定/多余关联名报 `E_TRAIT_METHOD`，重复绑定报 `E_IMPL_CONFLICT`，非法绑定类型（区域/函数/原始指针/未知类型/128 位整数）按既有 `E_TYPE_INVALID`/`E_UNKNOWN_NAME`/`E_UNSUPPORTED` 规则拒绝，绑定后的 trait/impl 方法签名不匹配报 `E_TRAIT_METHOD`，无匹配 impl 的关联投影/调用报 `E_TRAIT_BOUND`（附带实例链）。阶段 6 关联常量：trait 支持 `(assoc const NAME TYPE VALUE)` 声明（同一 trait 名称唯一，最多 64 个，TYPE 限定为整数标量类型 `u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`，VALUE 为支持的纯整数字面量、Top-level const 引用/组合或既有 `(const TYPE LITERAL)` 形式），impl 通过 `(assoc const NAME VALUE)` 为每个声明的关联常量提供唯一绑定；访问语法为 `(const.trait (TRAIT TYPE) NAME)`，前端降级为 Core `(assoc-const TRAIT ITEM TYPE)` 并在单态化/impl 解析时替换为具体 Core `(const TYPE LITERAL)`（泛型函数中的类型参数/投影在实例化时求值，trait 默认体按 `Self` 替换，impl 方法可直接访问当前 impl 的关联常量）。缺失绑定/多余关联名报 `E_TRAIT_METHOD`，重复绑定报 `E_IMPL_CONFLICT`，值类型/范围不符或非法类型报 `E_TYPE_INVALID`，重复声明报 `E_DUPLICATE_NAME`，未知关联常量报 `E_UNKNOWN_NAME`，无匹配 impl 或缺 bound 报 `E_TRAIT_BOUND`。GAT 泛型关联类型（`(assoc type NAME (type-params ...))`）与遗留 `(super ...)` 形态继续明确以 `E_UNSUPPORTED` 拒绝；coherence 与孤儿规则仍只由 `(trait, target pattern)` 判定，泛型 blanket impl 上的关联类型/常量绑定沿用既有模式匹配/重叠/孤儿规则。
9. 阶段 6 supertrait：trait 声明可含一个或多个 `(supertrait Parent)`/`(supertraits Parent...)` 子句（按声明顺序去重校验）；每个父 trait 必须是已声明 trait，重复条目报 `E_DUPLICATE_NAME`（`duplicate supertrait ...`），未知父 trait 报 `E_UNKNOWN_NAME`，直接或间接循环报 `E_TRAIT_BOUND`（`cyclic supertrait relationship involving trait ...`），非 trait 声明位置的 supertrait 子句报 `E_TYPE_INVALID`（`supertrait clause is only allowed in trait declarations`），空/非原子条目报 `E_TYPE_INVALID`（`supertrait clause must list trait names`）。任意 `impl Child for T`（具体、泛型或 blanket）在收集后校验其 supertrait 传递闭包上的每个 `impl Parent for T`：具体 impl 直接通过 impl 表解析（必要时实例化泛型父 impl 并检查其 bounds），泛型 impl 要求目标模式上的父义务由 impl 级 bounds（含传递 supertrait 蕴含）覆盖或由可匹配且 bounds 可满足的父 impl 模板覆盖，否则报 `E_TRAIT_BOUND`（`no impl of trait Parent for type ...`）；泛型 Child impl 实例化时还会按具体目标类型重新求解父义务。bounds 传递闭包使 `(bounds (Child T))`/`(where (Child T))` 允许 `(call.trait Parent ...)`、trait 默认体及关联类型投影解析；coherence 与孤儿规则仍按 `(trait, target pattern)` 判定，父 impl 的关联类型绑定/方法集仍按既有规则检查。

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

- **trait 声明**：顶层 `(trait NAME (fn METHOD (params ...) (ret ...) (effects ...) [BODY...])...)`；trait 名为 `[A-Za-z][A-Za-z0-9_]*`，在同一模块内唯一；方法名为 `[a-z][a-z0-9_]*`，在同一 trait 内唯一。方法签名可在参数/返回/函数类型中使用 `Self`，可用 `(regions ...)`/`(outlives ...)`/`(safety safe|unsafe)`；方法可带默认体，例如 `(fn eq (params (a Self) (b Self)) (ret bool) (effects) (return (const bool true)))`，默认体必须仅使用 `Self`、参数（及其局部变量）与既有纯函数（可调用纯函数或纯 `call.trait` 方法）；不得带 `(type-params ...)`、`(bounds ...)`、`(where ...)`、`(export c)`。 关联类型声明写作 `(assoc type NAME)`（`NAME` 为合法类型标识符且不与内建基础类型冲突，同一 trait 内唯一）；关联类型名只在该 trait 的方法签名/默认体与经该 trait 的 `call.trait` 类型检查作用域内可见，可出现在参数/返回/函数类型与嵌套类型应用中（如 `(Box Item)`）。 关联常量声明写作 `(assoc const NAME TYPE VALUE)`（`NAME` 为合法标识符且同一 trait 内唯一，TYPE 为整数标量类型，VALUE 为已支持的纯整数字面量或既有 const 表达式形式），impl 内写作 `(assoc const NAME VALUE)`；访问语法统一为 `(const.trait (TRAIT TYPE) NAME)`（显式 Self 类型可写具体类型 与 `Self`、impl/函数类型参数或关联类型投影），前端降级为 Core `(assoc-const TRAIT ITEM TYPE)`，单态化时替换为 `(const TYPE LITERAL)`。`(assoc type NAME (type-params ...))`（GAT）以稳定 `E_UNSUPPORTED` 拒绝；遗留 `(super ...)` 形态继续以 `E_UNSUPPORTED`（`supertraits are not supported in this version`）拒绝，而 `(supertrait NAME...)` / `(supertraits NAME...)` 为阶段 6 支持的 supertrait 子句；旧的 `(type Item u64)` 形态继续按不支持关联项 `E_UNSUPPORTED` 拒绝。
- **impl 块**：顶层或 Core `(types ...)` 中 `(impl [(type-params (T ...))] [(bounds|where (TRAIT TYPE)...)] TRAIT TYPE [(fn METHOD ...)...])`；`TRAIT` 必须引用已声明 trait。具体 impl 的 `TYPE` 必须是闭合的具体类型（标量/`bool`/`string`、具体命名的 struct/enum 或带具体实参的类型应用；不可是 `(ref ...)`/`(slice ...)`/`(fn ...)`/`(rawptr ...)`/`(own ...)`/`(shared ...)`/`(array ...)`）；泛型/blanket impl 的 `TYPE` 可以引用本 impl 的类型参数（类型应用或裸类型参数），但每个声明的类型参数必须至少出现一次、类型参数不得被应用，且 bounds 子句只能与 type-params 同时出现（bounds/where 二选一，不可重复或同时写）。impl 方法名集合必须覆盖 trait 必需方法；带默认体的方法可省略或覆盖。显式方法 substituting `Self := TYPE` 后参数顺序/类型、返回类型、区域形状（alpha 等价）、outlives 关系、安全属性与效果集合必须逐项匹配，否则报 `E_TRAIT_METHOD`（仅效果集合不一致报 `E_EFFECT_MISMATCH`）；泛型 impl 的方法签名与函数体可直接使用 impl 类型参数，且在泛型 impl 方法体内对含类型参数的类型调用 `call.trait` 必须在 impl 级 bounds 中声明对应义务（否则模板结构检查报 `E_TRAIT_BOUND`）。空 impl 仅在 trait 全部方法都有默认体时合法，缺失必需方法报 `E_TRAIT_METHOD`。 impl 体中可混排关联类型绑定 `(assoc type NAME TYPE)`、关联常量绑定 `(assoc const NAME VALUE)` 与方法声明：每个 trait 声明的关联类型/常量必须在 impl 中恰好绑定一次；缺失报 `E_TRAIT_METHOD`（`impl TRAIT TYPE is missing associated type NAME` / `impl TRAIT TYPE is missing associated const NAME`），重复报 `E_IMPL_CONFLICT`（`conflicting associated type NAME in impl TRAIT TYPE` / `conflicting associated const NAME in impl TRAIT TYPE`），绑定 trait 未声明的关联名报 `E_TRAIT_METHOD`（`impl TRAIT TYPE has extra associated type NAME` / `impl TRAIT TYPE has extra associated const NAME`）。绑定 `TYPE` 必须是无区域/函数/原始指针的具体类型或既有泛型实例类型（`(Box u64)`）；泛型 impl 中还可使用已声明的 impl 类型参数（如 `(assoc type Item T)` 或 `(assoc type Boxed (Box T))`），随实例化按匹配实参替换；非法绑定类型报 `E_TYPE_INVALID`。关联常量绑定 `VALUE` 必须是与 trait 声明 TYPE 匹配的纯整数字面量或既有 `(const TYPE LITERAL)` 形式，类型/取值范围不符报 `E_TYPE_INVALID`（`impl TRAIT TYPE associated const NAME value type mismatch`）；泛型 impl 的常量绑定不依赖类型参数，实例化后沿用同一绑定值。方法签名比较在 `Self := TYPE` 与关联类型名 := impl 绑定（泛型 impl 保留/替换其类型参数）后进行，故 trait 方法参数/返回中的关联类型必须与 impl 方法签名中的具体（或代入后）类型一致，否则报 `E_TRAIT_METHOD`。
- **bounds / where 子句**：函数签名中位于 `(type-params ...)` 之后、`(regions ...)` 之前的可选子句；`(bounds (TRAIT TYPE)...)` 与 `(where (TRAIT TYPE)...)` 是同一组有序义务的等价写法；同时写两者或重复写报 `E_TYPE_INVALID`。每个义务的 `TRAIT` 必须引用已声明 trait，`TYPE` 是当前作用域内合法类型表达式。顶层 `(where ...)` 仍不属于支持范围，按保留语法报 `E_UNSUPPORTED`。
- **静态方法调用**：模板体或具体函数体通过 `(call.trait TRAIT METHOD ARG...)` 调用约束方法；`Self` 无法从实参唯一确定时使用 `(call.trait (TRAIT TYPE) METHOD ARG...)`。前端将其规范化降级为 Core `(call.trait (TRAIT TYPE) METHOD %args...)`，单态化后改写为普通 `(call anl_impl_... %args...)`。调用签名中出现的关联类型名按解析到的 impl 绑定替换后再检查实参/返回类型（具体 impl 直接替换；泛型函数中暂时无法求值的投影以 `(assoc-type TRAIT ITEM SELF)` 形式进入 Core 并在实例化时替换）；trait 默认体中 `call.trait` 的关联类型名在生成具体 `anl_impl_` 函数时一并替换。不做隐式方法语法糖、自动引用/解引用或部分应用；不产生运行时查找。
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
| impl 缺失必需方法、多余方法、参数/返回/区域/安全属性不匹配（带默认体方法可省略） | `E_TRAIT_METHOD` | `TYPE` | `impl Eq u64 is missing method eq`；`impl Eq (Box T) is missing method eq`；`impl Eq u64 has extra method foo`；`method eq has incompatible signature` | 已实现 |
| impl 方法仅效果集合与 trait 方法不一致 | `E_EFFECT_MISMATCH` | `EFFECT` | `operation effect is not allowed by function declaration` | 已实现 |
| `call.trait` 无法推断/冲突 `Self`、实参数量或类型不匹配 | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` | `TYPE` | `cannot infer Self for call.trait; use (call.trait (TRAIT TYPE) METHOD ...)`；`conflicting Self types in call.trait arguments`；`call.trait argument type mismatch` | 已实现 |
| trait 名作为类型使用（无 trait 对象支持） | `E_UNKNOWN_NAME` | `NAME` | `unknown type Eq` | 已实现（边界） |
| 默认体调用非纯函数、效应内建、unsafe/FFI 或声明效应的 trait 方法 | `E_EFFECT_MISMATCH` | `EFFECT` | `trait default method body must only use Self, parameters, and pure functions`；`trait default method body must only call pure functions: <name> declares effects` | 已实现 |
| 关联类型声明/绑定缺失、重复、未知或绑定类型非法 | `E_TRAIT_METHOD` / `E_IMPL_CONFLICT` / `E_TYPE_INVALID` / `E_UNKNOWN_NAME` | `TYPE` / `NAME` | `impl Tr u64 is missing associated type Item`；`conflicting associated type Item in impl Tr u64`；`impl Tr u64 has extra associated type Nope`；`impl associated type binding must be a concrete non-region type`；`unknown type Item` | 已实现 |
| 关联类型绑定后 trait/impl 方法签名不一致 | `E_TRAIT_METHOD` | `TYPE` | `method get has incompatible signature` | 已实现 |
| 关联类型投影/`call.trait` 无匹配 impl | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Tr for type u64`（附模板位置与实例链） | 已实现 |
| 关联常量声明/绑定缺失、多余、重复、类型或范围不符、非法声明 | `E_TRAIT_METHOD` / `E_IMPL_CONFLICT` / `E_TYPE_INVALID` / `E_DUPLICATE_NAME` | `TYPE` / `NAME` | `impl Tr u64 is missing associated const N`；`impl Tr u64 has extra associated const X`；`conflicting associated const N in impl Tr u64`；`impl Tr u64 associated const N value type mismatch`；`associated const N value type mismatch`；`associated constant type must be an integer scalar type`；`duplicate associated const N`；`associated const declaration must be (assoc const NAME TYPE VALUE)` | 已实现 |
| 关联常量访问未知 trait/常量、无匹配 impl、泛型缺 bound | `E_UNKNOWN_NAME` / `E_TRAIT_BOUND` / `E_TYPE_INVALID` | `NAME` / `TYPE` | `unknown associated const Tr.X`；`unknown trait Nope`；`no impl of trait Tr for type u64`；`associated const Tr.N requires bound (Tr T)`；`const.trait target must be (TRAIT TYPE)` | 已实现 |
| GAT 空 `(type-params ())` 参数列表 | `E_TYPE_INVALID` | `TYPE` | `associated type type-params must not be empty` | 已实现（阶段 7D） |
| 遗留 `(super ...)` 形态 | `E_UNSUPPORTED` | `TYPE` | `supertraits are not supported in this version` | 已实现（拒绝） |
| 未知/重复 supertrait 条目、循环、非 trait 位置声明、畸形子句 | `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` / `E_TRAIT_BOUND` / `E_TYPE_INVALID` | `NAME` / `TYPE` | `unknown trait Parent`；`duplicate supertrait Parent`；`cyclic supertrait relationship involving trait Child`；`supertrait clause is only allowed in trait declarations`；`supertrait clause must list trait names` | 已实现 |
| `impl Child for T` 缺少 `impl Parent for T`（具体/泛型/blanket） | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Parent for type u64`；`no impl of trait Parent for type (Box T)` | 已实现 |
| 旧关联项写法、泛型 trait 方法/泛型 impl 方法等未支持扩展 | `E_UNSUPPORTED` | `TYPE` | `trait associated items are not supported in this version`；`generic trait methods are not supported in this version`；`generic impl methods are not supported in this version` | 已实现（拒绝） |
| 泛型 impl 缺少 type-params 的 bounds、同时 bounds+where、未使用类型参数、类型参数被应用 | `E_TYPE_INVALID` | `TYPE` | `impl bounds require type-params`；`impl cannot declare both bounds and where or duplicate clauses`；`impl type parameter T is not used in target type`；`type parameter T cannot be applied to type arguments` | 已实现 |
| 泛型 impl 模式重叠（模板-模板、模板-具体、blanket/具体重叠） | `E_IMPL_CONFLICT` | `TYPE` | `conflicting impl of trait Eq for type (Box T) (also declared earlier)`；`conflicting impl of trait Eq for type (Pair u64 T) (also declared earlier)` | 已实现 |
| 泛型 impl 实例化时 impl 级 bound 不满足 / 递归 impl 义务 | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Eq for type bool`；`recursive impl of trait Eq for type u64` | 已实现 |
| 泛型 impl 孤儿规则（模式头部为外部类型或裸类型参数未覆盖） | `E_ORPHAN_IMPL` | `TYPE` | `orphan impl of trait Eq for foreign type (Box T)`；`orphan impl of trait Eq for foreign type T` | 已实现 |
| 用户函数/类型/trait 名使用 `anl_mono_` 或 `anl_impl_` 保留前缀 | `E_DUPLICATE_NAME` | `NAME` | `name <name> uses reserved prefix anl_impl_` | 已实现 |
| 现有泛型结构错误（空/重复/错位 `type-params`、元数、未绑定类型、非法 `export c` 等） | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` / `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` | `TYPE` / `NAME` | 沿用 [GENERICS.md](GENERICS.md) §7 的稳定消息 | 已实现 |

契约细节：

- 诊断格式为 `E_<CODE> [<RULE>] at <line>:<column>: <message>`；`--json` 输出 `{"code":...,"rule":...,"line":...,"column":...,"message":...}`。
- `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 等命令在进入解释器/LLVM 前一致失败；`run` 不产生程序 stdout，`emit-llvm`/`build` 不写目标文件，也不调用 `clang`。
- 导入展开器接受并重写 trait/impl/bounds/where/call.trait 与 trait 默认体，在展开后的模块上执行同一语义检查；孤儿规则在导入模块归属已知时给出 `E_ORPHAN_IMPL`。`.anh` 契约在模块存在 trait/impl 时追加可选 `(traits ...)`/`(impls ...)` 规范段（保留 trait 默认体、忽略 impl 方法体变化；无 trait 模块输出逐字节不变），`anh --check` 与构建前接口校验比较该段；原生 ABI 仍拒绝公开 trait/impl。
- 上述契约由 `tests/traits_spec_smoke.py`（`make traits-spec-test`）、`tests/traits_smoke.py`（`make traits-test`）与 `tests/traits_generic_smoke.py`（`make traits-generic-test`）共同固定；同时保留 `tests/generics_syntax_smoke.py` 与 `tests/language_completion_smoke.py` 的泛型/函数值正反例回归。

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
7. 泛型 impl 模板在收集阶段保存 `(type-params ...)`、可选 `(bounds ...)`/`(where ...)` 与目标类型模式，按模式统一检查与已有 impl 的重叠（模板-模板、模板-具体、blanket 与任意同 trait 目标重叠即报 `E_IMPL_CONFLICT`）；孤儿规则在模式头部判定（头部为外部类型或目标为裸类型参数且 trait 外来时报 `E_ORPHAN_IMPL`）。
8. 解析具体实现时，先按规范化具体类型查找已实例化 impl；否则按声明顺序匹配泛型模板：把具体类型应用（含嵌套应用）与目标模式做结构化匹配，绑定 impl 类型参数（同一参数多次出现时要求规范化类型键相等），并把 impl 级 bounds 中类型参数替换为具体实参后递归求解（可链式经过更多泛型 impl，如 `Eq (Box (Box u64))` -> `Eq (Box u64)` -> `Eq u64`）；任一义务无唯一 impl 报 `E_TRAIT_BOUND`，同 trait/同具体类型的递归链报 `E_TRAIT_BOUND`（`recursive impl of trait ...`），深度预算沿用 32。
9. 每个 `(trait, 具体类型)` 仅在首次被求解时实例化为具体 impl 项：方法签名/显式方法体按类型参数替换并使用规范具体类型键生成 `anl_impl_` 符号，省略的默认方法把 `Self` 替换为具体目标类型后生成；实例化期间该方法体内残留的 `call.trait` 继续按具体类型求解并静态改写，因此 impl 级 bound 义务会传递到后续实例。
10. 泛型 impl 不生成任何未绑定实例的符号或运行时结构，也不改变运行时布局/ABI；不同具体实参各自生成独立具体函数，按符号字典序发射。
11. 关联类型求解：impl 收集阶段按 trait 声明检查绑定集合（缺失/多余 `E_TRAIT_METHOD`、重复 `E_IMPL_CONFLICT`），方法签名匹配与默认方法实例化时把 trait 方法类型中的关联类型名替换为该 impl 的绑定类型（泛型 impl 的绑定先按模式匹配得到的实参替换 impl 类型参数）；默认体中的 `Self` 与关联类型名同时做名义替换，关联投影 `(assoc-type TRAIT ITEM SELF)` 在实例化 concrete 类型后按 `(TRAIT, concrete SELF)` 解析到唯一 impl 绑定并继续单态化；无匹配 impl 报 `E_TRAIT_BOUND`。关联类型求解仍只依赖闭合类型与全局 impl 表，不引入字典/运行时表示；coherence 与孤儿规则仍仅按 `(trait, target)` 判定，与关联绑定内容无关。
12. 关联常量求解：impl 收集阶段检查每个 trait 声明的关联常量是否恰有一个绑定（缺失/多余 `E_TRAIT_METHOD`、重复 `E_IMPL_CONFLICT`、值类型/范围不符 `E_TYPE_INVALID`），冻结的访问表达式 `(const.trait (TRAIT TYPE) NAME)` 在前端降级为 `(assoc-const TRAIT ITEM TYPE)`；单态化时把 TYPE 中的类型参数/`Self`/投影替换为闭合类型，按 `(TRAIT, concrete SELF)` 解析唯一 impl 并取出其常量绑定（泛型 impl 模板实例化时沿用模板绑定），校验值后改写为普通 Core `(const TYPE LITERAL)`。trait 声明中的 VALUE 同样在声明期做类型/范围检查并保留在接口元数据中，但实际访问以 impl 绑定为准；所有常量在进入解释器/LLVM 前已内联为字面量，不引入运行时存储、符号或 ABI 变化。
12. supertrait 义务：trait 的 supertrait 图在收集阶段校验（未知/重复/循环/畸形），impl 收集完成后对每个 impl 的 supertrait 传递闭包执行义务检查；具体 impl 通过唯一 impl 解析（含泛型父模板按需实例化与 bounds 求解），泛型/blanket impl 以 impl 级 bounds（含 `Child` 继承 `Parent` 的传递蕴含）或可匹配父 impl 模板的 bounds 覆盖判定；实例化泛型 Child impl 时对具体目标类型再次求解父义务；`(bounds (Child T))`/`(where (Child T))` 通过 supertrait 闭包蕴含 `(Parent T)`，因此 `call.trait Parent ...`、默认方法体与关联投影可静态解析。

### 3.3 改写与命名

- 具体 impl 方法（显式实现或默认体实例化）生成为普通 Core 函数，符号使用保留命名空间 `anl_impl_`，编码与现有 `anl_mono_` 一致且无歧义：`anl_impl_<encoded module>__<encoded trait>__<encoded canonical type>__<encoded method>`；用户名称使用该前缀报 `E_DUPLICATE_NAME`。同一 trait 的不同目标类型各自生成独立默认方法实例；泛型 impl 模板不生成符号，具体类型实例按其规范化具体类型键（如 `(Box u64)`、`(Pair u64 bool)`）生成独立 `anl_impl_` 函数，实例方法与符号发射顺序保持确定性。
- 实例化后的 `(call.trait ...)` 不保留在具体 Core/LLVM IR 中；`(fnref (inst F T...))` 求解成功后是普通具体实例函数值（仍遵守静态性与区域限制）。
- 确定性：trait、impl 与义务按源码声明顺序处理；实例与 impl 函数按符号字典序发射；同一输入重复 `lower`/`emit-llvm`/`build` 产生逐字节相同的具体 Core 与 IR；诊断按模板/实例位置稳定排序。
- 阶段 2 不修改解释器或 LLVM 后端的指令集：它们只看到 `call`/`fnref` 与普通函数定义；trait/impl 声明只存在于单态化前的文本 Core 解析输入中，不进入运行时有效模块。

## 4. Coherence 与孤儿规则

### 4.1 Coherence（全局唯一与重叠检查）

- 一个程序（入口模块与经受控导入合并的全部模块）中，对任意 `(Trait, Type)` 最多存在一个匹配 impl。同一 `(trait, type)` 的两个 impl（无论同一模块还是不同模块）报 `E_IMPL_CONFLICT`，诊断指向声明位置。
- 具体 impl 的 `Type` 不同即不同实现；对具体类型应用 `(Ctor A...)` 按规范化类型结构比较。泛型 impl 模板与具体 impl 均按模式统一检查重叠：两个模板目标若存在使结构相等（统一变元后的类型应用）的实例化则冲突；模板目标若能匹配某具体 impl 目标（如 `(Box T)` 与 `(Box u64)`）也冲突；裸类型参数 blanket impl 与任何同 trait 的 impl 重叠。重叠一律报 `E_IMPL_CONFLICT`，不得用顺序/优先级静默选择或特化。
- 检查在结构/接口合并阶段完成，先于任何实例绑定求解。impl 方法集合与签名一致性是 coherence 的前置条件：缺方法、额外方法、参数/返回/区域形状/安全属性不一致报 `E_TRAIT_METHOD`，仅效果集合不一致报 `E_EFFECT_MISMATCH`。supertrait 不改变 coherence 或孤儿规则：仍只按 `(trait, target pattern)` 唯一/重叠判定；父 trait 的 impl 独立检查，子 trait 的 impl 只额外要求父义务可解析（`E_TRAIT_BOUND`）。

### 4.2 孤儿规则（归属限制）

- 模块级归属规则：`impl TRAIT TYPE` 只在满足以下至少一项时允许：
  1. `TRAIT` 在当前模块声明；或
  2. `TYPE` 的头部名义类型构造器在当前模块声明（标量、`bool`、`string` 视为外来内建类型，不满足本项；类型应用 `(Ctor A...)` 以 `Ctor` 的声明模块为准）。
- 若 trait 与头部类型都来自其他模块，报 `E_ORPHAN_IMPL`。导入模块贡献的公开 impl 视为该模块接口的一部分；合并时按全局 coherence 检查，不允许调用方再为同一 `(trait, type)` 追加实现。
- 泛型 impl 同样按目标模式头部判定归属：类型应用以 `Ctor` 的声明模块为准，裸类型参数目标视为未覆盖类型（仅在 trait 来自本模块时合法）；若 trait 与头部均为外来/未覆盖则报 `E_ORPHAN_IMPL`，诊断包含外部类型模式文本（如 `(Box T)` 或 `T`）。跨模块展开后合并的 impl 表按全局规则判定。

## 5. 与泛型、函数值、区域与 FFI 的交互

### 5.1 与泛型

- 显式实例化是唯一入口：没有类型推断、默认类型实参或隐式 trait 选择；`(inst F T...)` 元数保持既有规则。每层实例化链都重新检查该层约束义务；递归实例化产生新闭合义务且不满足时报 `E_TRAIT_BOUND`，不会退化为无限展开。
- `(type-params ...)`、`(inst ...)` 与类型应用语法保持逐字节兼容；不带 bounds 的模板行为不变。带 bounds 的模板在结构检查阶段拒绝未声明 bound 的 trait 方法调用。
- 跨模块导入：`anl_imports.c` 保留并重写 trait/impl 声明（含 trait 默认体与泛型 impl 的 `(type-params ...)`/`(bounds ...)`/嵌套目标模式）、`(bounds ...)`/`(where ...)` 与 `(call.trait ...)`，并在类型参数作用域下解析目标与 bounds 中的类型/trait 名；公开 trait/impl 随展开的声明进入合并模块；缺失 trait 或方法签名不一致沿用统一错误路径。`.anh` 契约新增可选 `(traits ...)`/`(impls ...)` 段保留 trait 默认体、impl 签名与泛型 impl 头部（type-params/bounds/目标模式）；无 trait 模块输出逐字节不变；原生 ABI 仍拒绝公开 trait/impl，当前切片未扩展实例缓存契约哈希（见 §6/§7 与后续阶段计划）。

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
| 4A 泛型/blanket impl | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/main.c` | 解析/结构检查 impl 级 `(type-params ...)`、`(bounds ...)`/`(where ...)`、嵌套类型应用与裸类型参数目标；按需实例化具体 impl（方法签名/方法体/默认方法替换并继续求解方法体内 `call.trait`）；impl 级 bound 义务传递与递归链；模式统一 coherence 与模式头部孤儿规则；`.anl`/`.anlir`/导入展开/`.anh` 头部保留；解释器/LLVM 双后端与 ASan/LSan 对拍。测试 `make traits-generic-test`（`tests/traits_generic_smoke.py`）。 | 已实现（垂直切片） |
| 5A 关联类型 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/main.c` | trait `(assoc type NAME)` 声明与 impl `(assoc type NAME TYPE)` 绑定解析/结构检查/诊断（缺失/重复/未知/非法绑定类型/签名不匹配）；trait 方法签名/默认体与 `call.trait` 关联类型名替换；默认方法与泛型 impl 绑定实例化；泛型函数中的 `(assoc-type ...)` 投影在单态化时求值；coherence/孤儿规则保持；`.anl`/`.anlir`/导入展开/`.anh` 可选段支持；GAT 见阶段 7（空 `(type-params ())` 列表报 `E_TYPE_INVALID` associated type type-params must not be empty），遗留 `(super ...)` 形态以 `E_UNSUPPORTED` 拒绝；解释器/LLVM 双后端与 ASan/LSan 对拍。测试 `make traits-assoc-test`（`tests/traits_assoc_smoke.py`）。 | 已实现（垂直切片） |
| 6A 关联常量 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/main.c` | trait `(assoc const NAME TYPE VALUE)` 声明与 impl `(assoc const NAME VALUE)` 绑定解析/结构/类型/范围检查/诊断；`(const.trait (TRAIT TYPE) NAME)` 访问降级与 `(assoc-const TRAIT ITEM TYPE)` 投影单态化替换为 `(const TYPE LITERAL)`；trait 默认体/impl 方法/泛型函数/泛型 impl 支持；导入展开与 `.anh` traits/impls 段序列化；`.anlir` 往返；GAT 与遗留 `(super ...)` 形态继续拒绝；解释器/LLVM 双后端与 ASan/LSan 对拍。测试 `make traits-const-test`（`tests/traits_const_smoke.py`）。 | 已实现（垂直切片） |
| 6A supertrait | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/main.c` | trait `(supertrait P)`/`(supertraits P...)` 解析/结构检查（未知/重复/循环/非 trait/畸形诊断）；impl 父 trait 义务校验（具体/泛型/blanket + bounds 传递求解）；传递 bounds 与默认体/关联投影解析；coherence/孤儿规则保持；`.anl`/`.anlir`/导入展开/`.anh` 可选段保留；遗留 `(super ...)` 继续 `E_UNSUPPORTED`；解释器/LLVM 双后端与 ASan/LSan 对拍。测试 `make traits-super-test`（`tests/traits_super_smoke.py`）。 | 已实现（垂直切片） |
| 2C 接口与缓存 | `.anh` 生成/校验路径、`src/abi/dual_abi.c`、`src/main.c`、缓存指纹 | 为公开 trait/impl 增加可选版本化段落与规范化契约哈希/代码生成哈希；无 trait 模块输出保持逐字节一致；实例缓存键加入 trait/impl 指纹；原生 ABI 继续明确拒绝公开 trait/impl。 | 部分实现（`.anh` 可选 `(traits ...)`/`(impls ...)` 契约段已落地；实例缓存键/契约哈希扩展为后续阶段） |
| 2D 解释器 | `src/eval/eval.c`（无新增指令） | 只执行单态化后的具体 Core；`call.trait` 不出现在 eval 输入；具体 impl 方法按普通函数调用参与效果/所有权/区域执行；ASan/LSan 无泄漏。 | 已实现（`make traits-test`） |
| 2E LLVM 后端 | `src/backend/llvm.c`（无新增指令） | impl 方法作为内部普通函数发射，直接调用；符号确定、不导出；IR 中不含 trait/constraint 语法或 vtable/间接字典调用；`emit-llvm` 两次 SHA-256 一致、`clang -O2` 编译运行、与解释器逐行 parity。 | 已实现（`make traits-test`） |

阶段门禁与文档同步要求：

- 每个阶段同时说明并测试解释器与 LLVM 两条路径；不得放宽现有 `make test`、`make consistency-test`、`make generics-*`、`make fnvalue-test`、`make safety-test`、`make sanitize`。
- 已同步本文件、`docs/ANL_FORMAT.md`、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`、`scripts/check_sync.py`、`Makefile`、CI、技能文档与 `CHANGELOG.md`；新增诊断码已同步 `include/anlangc/diag.h`、`src/diag/diag.c` 与测试。
- 阶段 2 第一个可验收切片仅实现**非泛型 trait + 具体 impl + 显式 `(inst ...)` 上的 bounds 求解与静态 `call.trait`**；阶段 3 在该基础上加入默认方法体（`Self`/参数/既有纯函数）；阶段 4 在阶段 2/3 基础上加入**泛型/blanket impl**（type-params、impl 级 bounds、嵌套/裸目标模式、按需实例化与方法体内 `call.trait` 改写、模式 coherence/孤儿规则），仍不引入任何动态分派、特化或运行时字典。

## 7. 非目标：动态分派与对象安全

以下内容明确不属于 v1 / 阶段 2 第一版，且不得通过静默降级混入现有语义：

- **动态分派、trait 对象与 vtable**：不引入 `(dyn Trait)`/`any` 类型、trait object、胖指针、虚表、运行时分派、字典传递、运行时类型标签或反射；因此不存在对象安全规则——trait 不具备运行时对象表示，方法不能通过运行时表调用。
- **关联项与高级类型系统特性**：阶段 5/6 支持非泛型关联类型（`(assoc type NAME)` + `(assoc type NAME TYPE)` 绑定）与整数标量关联常量（`(assoc const NAME TYPE VALUE)` + `(assoc const NAME VALUE)` 绑定 + `(const.trait (TRAIT TYPE) NAME)` 访问），阶段 7A–7D 支持 GAT 声明/具体与泛型 impl、supertrait 父 GAT 投影与 `.anh` GAT 契约，空 `(type-params ())` 参数列表以 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝；不支持非整数/复杂类型关联常量、trait 级类型参数、HRTB、const generics、negative impl、specialization（重叠泛型 impl 必须拒绝而非按优先级选择）、trait 派生宏或运算符重载；阶段 6 支持非泛型 supertrait（`(supertrait P)`/`(supertraits ...)`，要求 impl Child 同时具备 impl Parent），但不支持 supertrait 默认关联类型继承、循环、条件/泛型 trait 参数或遗留 `(super ...)` 写法。默认方法体属于已实现的阶段 3 切片，但仍限制为 `Self`/参数/既有纯函数，不扩展默认体调用非纯操作或隐式方法值；泛型/blanket impl 属于已实现的阶段 4 切片，但不支持特化或泛型 trait 方法。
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
| 关联类型绑定缺失/多余/重复/非法绑定类型与签名不匹配 | `E_TRAIT_METHOD` / `E_IMPL_CONFLICT` / `E_TYPE_INVALID` / `E_UNKNOWN_NAME` / `E_TRAIT_BOUND` | `TYPE` / `NAME` | `impl Tr u64 is missing associated type Item`；`impl Tr u64 has extra associated type Nope`；`conflicting associated type Item in impl Tr u64`；`impl associated type binding must be a concrete non-region type`；`method get has incompatible signature`；`no impl of trait Tr for type u64` | 已实现 |
| 关联常量声明/绑定缺失、多余、重复、类型或范围不符、非法声明 | `E_TRAIT_METHOD` / `E_IMPL_CONFLICT` / `E_TYPE_INVALID` / `E_DUPLICATE_NAME` | `TYPE` / `NAME` | `impl Tr u64 is missing associated const N`；`impl Tr u64 has extra associated const X`；`conflicting associated const N in impl Tr u64`；`impl Tr u64 associated const N value type mismatch`；`associated const N value type mismatch`；`associated constant type must be an integer scalar type`；`duplicate associated const N`；`associated const declaration must be (assoc const NAME TYPE VALUE)` | 已实现 |
| 关联常量访问未知 trait/常量、无匹配 impl、泛型缺 bound | `E_UNKNOWN_NAME` / `E_TRAIT_BOUND` / `E_TYPE_INVALID` | `NAME` / `TYPE` | `unknown associated const Tr.X`；`unknown trait Nope`；`no impl of trait Tr for type u64`；`associated const Tr.N requires bound (Tr T)`；`const.trait target must be (TRAIT TYPE)` | 已实现 |
| GAT 空 `(type-params ())` 参数列表 | `E_TYPE_INVALID` | `TYPE` | `associated type type-params must not be empty` | 已实现（阶段 7D） |
| 遗留 `(super ...)` 形态 | `E_UNSUPPORTED` | `TYPE` | `supertraits are not supported in this version` | 已实现（拒绝） |
| supertrait 未知/重复/循环/非 trait/畸形 | `E_UNKNOWN_NAME` / `E_DUPLICATE_NAME` / `E_TRAIT_BOUND` / `E_TYPE_INVALID` | `NAME` / `TYPE` | `unknown trait Parent`；`duplicate supertrait Parent`；`cyclic supertrait relationship involving trait Child`；`supertrait clause is only allowed in trait declarations`；`supertrait clause must list trait names` | 已实现 |
| impl Child 缺少父 trait impl（具体/泛型/blanket） | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Parent for type u64`；`no impl of trait Parent for type (Box T)` | 已实现 |
| 语法错位、旧关联项写法、泛型 trait/impl 方法等未支持扩展 | `E_TYPE_INVALID` / `E_UNSUPPORTED` | `TYPE` | `bounds/where must appear after type-params and before regions`；`trait associated items are not supported in this version`；`generic trait methods are not supported in this version`；`generic impl methods are not supported in this version` | 已实现（拒绝） |
| trait/bounds 与 `(export c)` 共用 | `E_TYPE_INVALID` | `TYPE` | `trait-bounded function f cannot be exported with (export c)`；`trait method eq cannot be exported with (export c)` | 已实现 |
| trait 方法作为 `fnref`/方法值/部分应用，或带区域参数的 impl 方法取 `fnref` | `E_UNKNOWN_NAME` / `E_TYPE_INVALID` / `E_UNSUPPORTED` | `ANL` / `NAME` / `TYPE` | `function is not visible`；`unknown function NAME`；`unknown expression form`；`call target must be a function name or (inst NAME TYPE...)`；`generic traits are not supported in this version`；`generic trait methods are not supported in this version`；`trait method bounds are not supported in this version`；沿用 `fnref of a function with region parameters ...` | 已实现（拒绝；阶段 8 规格固定当前实跑契约） |
| 用户名称使用 `anl_mono_` / `anl_impl_` 保留前缀 | `E_DUPLICATE_NAME` | `NAME` | `name <name> uses reserved prefix anl_mono_` / `anl_impl_` | 已实现 |
| 原生 ABI 导出公开 trait/impl 或把 trait 类型带入 C ABI 位置 | `E_TYPE_INVALID` / `E_FFI_ABI` | `FFI` / `TYPE` | 沿用现有泛型 `export c`/原生接口拒绝消息 | 已实现（拒绝边界） |

诊断质量要求沿用 [GENERICS.md](GENERICS.md) §7：错误绑定 `.anl` 源位置（经行映射还原）、模板位置与实例化链；排序确定；消息使用稳定英文标识 + 人类可读描述；`--json` 含 `code`/`rule`/`file`/`line`/`column`/`message`；未满足约束不得降级为运行时 panic。

### 8.2 后续阶段规划

- 2C：`trait`/`impl` 实例缓存键与契约哈希/代码生成哈希联动、实例缓存失效增强；`.anh` 可选 `(traits ...)`/`(impls ...)` 段已在本阶段落地（仅非原生产出，原生 ABI 仍拒绝公开 trait/impl）。
- 泛型/blanket impl 已按模式统一与重叠拒绝规则实现（无特化、不得静默选择或退化为动态分派）；后续扩展若引入更多默认体能力等，仍需先定义重叠与求解规则。
- [x] 阶段 5 关联类型垂直切片已实现：`(assoc type NAME)` / `(assoc type NAME TYPE)` 声明与绑定、trait 方法签名/默认体/`call.trait` 类型替换、泛型函数 `(assoc-type ...)` 投影单态化、默认方法与泛型 impl 绑定实例化、稳定诊断、导入展开与 `.anh` 可选段（无 trait 模块输出逐字节不变）、双后端对拍与 ASan/LSan 由 `make traits-assoc-test`（`tests/traits_assoc_smoke.py`）固定。
- [x] 阶段 6 关联常量垂直切片已实现：`(assoc const NAME TYPE VALUE)` / `(assoc const NAME VALUE)` 声明与绑定、`(const.trait (TRAIT TYPE) NAME)` 访问与 `(assoc-const ...)` 投影单态化替换（trait 默认体/impl 方法/泛型函数/泛型 impl）、稳定诊断、导入展开与 `.anh` 可选段（无 trait 模块输出逐字节不变）、双后端对拍与 ASan/LSan 由 `make traits-const-test`（`tests/traits_const_smoke.py`）固定；遗留 `(super ...)` 形态继续明确拒绝，GAT 已由阶段 7 支持。
- [x] 阶段 6 supertrait 垂直切片已实现：`(supertrait P)`/`(supertraits P...)` 声明（`.anl`/`.anlir`/import 展开/`.anh` 保留）、impl 父义务（具体/泛型/blanket 与 bounds 传递求解）、传递 bounds 下的 `call.trait Parent`/默认体/关联投影、未知/重复/循环/非 trait/畸形稳定诊断、coherence/孤儿规则保持、解释器与 LLVM 双后端逐行对拍及 ASan/LSan 由 `make traits-super-test`（`tests/traits_super_smoke.py`）固定；遗留 `(super ...)` 继续明确拒绝，GAT 已由阶段 7 支持。后续可选项：关联项投影语法糖与更丰富默认体能力。
- [x] 阶段 7 GAT 泛型关联类型已完成：规格设计单与 7A 语法/数据模型、7B 具体 impl/默认体/泛型函数投影、7C 泛型 impl/bounds 传递/supertrait 父 GAT 投影/`.anh` GAT 契约、7D 空参数语义与负例升级已落地并见 [TRAITS_GAT.md](TRAITS_GAT.md)（`docs/TRAITS_GAT.md`），门禁 `make traits-gat-spec-test`（`tests/traits_gat_spec_smoke.py`）、`make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`）、`make traits-gat-test`（`tests/traits_gat_smoke.py`）、`make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`）、`make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`）与 `make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`）；空 `(type-params ())` 列表以 `E_TYPE_INVALID [TYPE]` 文本 `associated type type-params must not be empty` 拒绝，占位拒绝文本已移除。
- [x] 阶段 8A trait 对象/方法值语法、类型与诊断码已实现：`.anl`/`.anlir`/import 展开结构化保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)` 与三种 `(method ...)` 形态，新增 `E_TRAIT_OBJECT`，补齐畸形/未知 trait 与对象安全诊断并统一 `.anlir` dyn 拒绝路径；尚未实现的执行路径由结构后检查统一拒绝（`dyn.make`/`call.dyn` 明确 `E_UNSUPPORTED`），不改写静态分派；门禁 `make traits-object-syntax-test`（`tests/traits_object_syntax_smoke.py`，成功标记 `TRAITS_OBJECT_SYNTAX_OK`），详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §9 表 8A。
- [x] 阶段 8C 动态分派 `call.dyn` 已实现：`(call.dyn TRAIT METHOD RECEIVER ARG...)` 解析为内部 `call.dyn.concrete`，解释器与 LLVM 原生双后端按 vtable 槽偏移间接调用 thunk；接收者借用/可变借用/owned 消费释放、实参与返回类型及区域替换、效果合并、unsafe 上下文与区域逃逸诊断稳定；`(method ...)` 保持 8D 前拒绝文本；门禁 `make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，成功标记 `TRAITS_OBJECT_DYN_OK`），详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §9 表 8C。
- [ ] 阶段 8D–8E trait 对象/动态分派与方法值实现（8B/8C 已完成）：规格设计单见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)，规格门禁 `make traits-object-spec-test`（`tests/traits_objects_spec_smoke.py`，成功标记 `TRAITS_OBJECTS_SPEC_OK`）；trait 名作类型与既有 `fnref`/泛型 trait 拒绝文本仍按原阶段保持不变，按设计单 8B–8E 推进并在对应阶段升级负例与移除占位拒绝文本。
## 9. 迁移路径与验收

### 9.1 语法与行为迁移

1. **保持兼容**：阶段 2 不改变现有 `(type-params ...)`、类型应用、`(inst ...)`、`(fnref ...)`、`(regions ...)`/`(outlives ...)`、函数值、区域与 FFI 语法；不使用 trait 语法的现有程序输出、诊断与缓存保持原样。
2. **保留语法替换（已完成）**：`trait`/`impl`/`bounds`/`where` 已从设计先行阶段的 `E_UNSUPPORTED` 升级为语义解析/检查（顶层 `where` 仍拒绝），泛型 impl 语法在阶段 4 已从拒绝升级为可实例化检查；`tests/generics_syntax_smoke.py`、`tests/language_completion_smoke.py`、`tests/traits_spec_smoke.py`、`tests/traits_generic_smoke.py`、`tests/traits_assoc_smoke.py`、`tests/traits_super_smoke.py`、`tests/traits_const_smoke.py` 与 `docs/ANL_FORMAT.md` 的契约条目已在同一变更中更新，未删除既有泛型/函数值回归断言。
3. **保留未支持扩展的拒绝**：遗留 `(super ...)` 形态、旧关联项写法、泛型 trait/impl 方法、特化/重叠泛型 impl、trait 对象、方法值、跨 ABI trait 导出继续以明确 `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_IMPL_CONFLICT` 拒绝；空 GAT 参数列表以 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝，不静默忽略；默认方法、泛型/blanket impl、关联类型、关联常量与 supertrait（`(supertrait ...)`/`(supertraits ...)`）已实现，但默认体仅限 `Self`/参数/既有纯函数，关联常量限定整数标量类型与纯整数字面量/既有 const 形式。
4. **接口与缓存迁移**：无 trait 模块的 `.anh`/`.anlcache`/`.anlinstcache` 格式保持兼容（`anh` 输出逐字节不变）；含 trait/impl 的模块在 `.anh` 中新增可选 `(traits ...)`/`(impls ...)` 段并保留默认体与泛型 impl 头部（type-params/bounds/目标模式）；原生 ABI 继续拒绝公开 trait/impl；实例缓存契约哈希属于阶段 2C 后续变更。
5. **标准库迁移**：不要求新增标准库模块或改变 `std.g*` 公开 API；现有通用容器仍以显式单态化实现；`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 保持逐字节一致，MCP 标准库模块计数不变（68）。
6. **回滚策略**：任一子变更可独立回退；回退后保留语法重新按保留诊断拒绝，不改变既有具体 Core 或运行时 ABI。

### 9.2 验收清单

- 当前门禁：`make traits-test` 输出成功标记并覆盖——trait/impl/bounds/where 正例（多 impl 选择、显式/推断 Self、单位/效果、结构体与泛型类型目标、区域 alpha、导入传播）、负例（缺 impl、重复 impl、bounds 不满足、方法集合/签名/效果不匹配、孤儿、trait 作类型、歧义/冲突 Self、非法目标、剩余不支持扩展、保留前缀、顶层 where）、解释器与原生/ASan 双后端对拍、`emit-llvm` 确定性且无 `call.trait`/`vtable`。
- 既有契约：`make traits-spec-test` 输出成功标记并覆盖——`docs/TRAITS.md` 必需章节与错误码表、`docs/LANGUAGE_COMPLETION.md` 引用、22 项升级后的语义负例（`.anl`/`.anlir`/导入展开/全命令/`--json`）、generics/fnvalues 正例双后端回归。
- 默认方法门禁：`make traits-default-test` 输出成功标记并覆盖——trait 默认体调用、impl 省略/覆盖、缺失必需方法/签名不匹配/coherence/孤儿/纯函数稳定诊断、跨模块 import 展开、`.anh` 契约保留与变更检测（无 trait 输出不变）、解释器与 LLVM 原生双后端逐行对拍、ASan/LSan。
- 泛型 impl 门禁：`make traits-generic-test` 输出成功标记并覆盖——impl 级 type-params/bounds、嵌套类型应用、多参数多 bound、裸类型参数 blanket、递归 bound 链、泛型 impl 默认方法、impl 方法体内 `call.trait` 改写与泛型函数实例化、跨模块 import 展开、`.anlir` 往返、coherence（模板/具体/blanket 重叠）、孤儿规则（泛型/blanket）、结构性/签名/效果/递归/缺 bound 稳定诊断（含 `--json` 与命令/产物一致性）、`.anh` 确定性/保留/变更检测、解释器与 LLVM 原生双后端逐行对拍及 ASan/LSan。
- 关联类型门禁：`make traits-assoc-test` 输出成功标记并覆盖——`(assoc type NAME)` 声明与 `(assoc type NAME TYPE)` 绑定（具体类型、嵌套泛型实例类型、泛型 impl 参数绑定）、trait 方法签名/默认体/`call.trait` 替换、泛型函数 `(assoc-type ...)` 投影单态化、impl 省略/覆盖默认方法、coherence/孤儿规则与泛型 blanket impl 判定、缺失/重复/未知/非法绑定类型/签名不匹配/无匹配 impl 稳定诊断（`--json` 与命令一致性）、空 GAT 参数列表 `E_TYPE_INVALID` 拒绝、遗留 `(super ...)` 形态 `E_UNSUPPORTED` 拒绝、`.anlir` 往返、跨模块 import 展开、`.anh` 确定性/保留/变更检测（无 trait 模块输出不变）、解释器与 LLVM 原生双后端逐行对拍及 ASan/LSan。
- 关联常量门禁：`make traits-const-test` 输出成功标记并覆盖——`(assoc const NAME TYPE VALUE)` 声明（整数标量类型、纯整数字面量/既有 const 组合、边界值与有符号负数）与 `(assoc const NAME VALUE)` 绑定、`(const.trait (TRAIT TYPE) NAME)` 访问、trait 默认体/impl 方法/泛型函数投影/泛型 impl 使用、缺失/多余/重复/类型/范围/未知/无 impl/缺 bound 稳定诊断（`--json` 与命令一致性）、coherence/孤儿规则保持、空 GAT 参数列表 `E_TYPE_INVALID` 拒绝、遗留 `(super ...)` 形态 `E_UNSUPPORTED` 拒绝、`.anlir` 往返与手写 Core、跨模块 import 展开、`.anh` 确定性/保留/变更检测（无 trait 模块输出不变）、解释器与 LLVM 原生双后端逐行对拍及 ASan/LSan。
- supertrait 门禁：`make traits-super-test` 输出成功标记并覆盖——`(supertrait P)`/`(supertraits A B)` 声明与 `.anl`/`.anlir`/import 展开/`.anh` 契约、具体/泛型/blanket impl 父义务与 bounds 传递求解（`E_TRAIT_BOUND`）、传递 bounds 的 `call.trait Parent`/默认方法体/关联投影、coherence/孤儿规则保持、未知/重复/循环/非 trait/畸形/遗留 `(super ...)` 稳定诊断（`--json` 与命令一致性）、边界（空 impl/多父/三级链/impl 顺序/泛型 Box bounds）、解释器与 LLVM 原生双后端逐行对拍及 ASan/LSan。
- 阶段 7D 门禁：`make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`）输出 `TRAITS_GAT_7D_OK` 并覆盖——空 `(type-params ())` 在 `.anl`/`.anlir`/import 展开统一报 `E_TYPE_INVALID` `associated type type-params must not be empty`、`--json`/全命令矩阵无输出或产物、空绑定参数 arity/shape 诊断、零元关联类型与 GAT 正例/边界、`.anh` 契约序列化/变更检测/畸形接口拒绝、解释器与 LLVM 原生逐行对拍、emit-llvm 两次 SHA-256 确定与 ASan/LSan。
- 阶段 8 门禁：`make traits-object-spec-test`（`tests/traits_objects_spec_smoke.py`）输出 `TRAITS_OBJECTS_SPEC_OK` 并覆盖——`docs/TRAITS_OBJECTS.md` 必需章节/无禁词与临时路径/相对链接、Makefile/CI/check_sync/AI_TOOLING/CHANGELOG/STDLIB 双副本同步、当前编译器 6+ 拒绝形态（trait 名作类型、`(dyn Trait)`、方法值 `fnref`/`method`/调用、泛型 trait/方法/bounds/GAT 边界）实跑退出码 1 与稳定消息、无崩溃/无产物，以及无 trait 泛型与静态 trait+显式包装回调正例双后端与 ASan/LSan 回归；阶段 8 规格与分阶段实现计划见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)。
- 阶段 2C/后续验收：`.anh` 跨模块 trait/impl 契约哈希与缓存失效、完整 `.anh` 往返；`make test`、`make consistency-test`、`make sync-test`、`make sanitize`、`make generics-*`、`make fnvalue-test`、`make docs-drift-test` 全绿；矩阵与 backlog（`BACKLOG_AUDIT.md` BA-005）状态同步更新。
