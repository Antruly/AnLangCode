# AnLang Backlog Audit

本文件记录语言完成度审计（`docs/LANGUAGE_COMPLETION.md`，2026-12-22）发现并整理的具体 backlog 任务建议；未在本轮修复或未验证的项目不得在能力矩阵中标记为完成。相关 open issues：#1、#2、#3、#4、#109、#16。

## P0 / P1（正式完成前必须闭环）

### BA-001 LLVM 后端补齐完整语义与门禁（#1）
- 现状：`src/backend/llvm.c` 已支持文本 IR、own/shared/region/reborrow/check.cond、rawptr/repr(C)、泛型实例、C ABI、--cpu/--target、DWARF；本轮修复 `mul.sat`、`div.checked`/`rem.checked`、checked cast、`cast bits`、移位计数 poisons（回归见 `tests/language_completion_smoke.py`）。
- 缺口（BA-001b 后）：issue #1 要求的完整 region/own/shared 边界与 alias 假设审查、Core IR 形式 fuzz、编译时间与二进制大小基准门禁尚未闭环；`proven` 模式运行时证明失败语义已统一为解释器/LLVM 确定性 trap（`anl trap: <CODE>: ...`，退出码 70，见 `docs/CORE_IR.md` 与 `tests/proven_trap_smoke.py`）；`i128/u128` 已在解析/检查期明确拒绝（见 BA-002）。
- 建议：在 `src/backend/llvm.c` 增加 IR 级 fuzz 入口（解析→check→validate→emit-llvm→clang）；`proven` 除零/溢出/移位/越界/取负的运行时 trap 与非证明拒绝已由 `make proven-trap-test` 覆盖，后续保持新原语同步；建立 compile-time/binary-size 基准（`tests/bench`）。
- 验收：`make fuzz-test` 覆盖随机 IR 形状；`make llvm-own-region-test`、`make consistency-test`、新基准门禁通过；负例证明不会产生 UB/poison；文档 `docs/LLVM_BACKEND.md` 同步。

### BA-002 128 位整数语义或检查期拒绝（已闭环：选择 b）
- 结论：选择方案 (b)。`src/text/frontend.c`、`src/text/parser.c`、`src/validate/check.c` 对 `i128`/`u128` 类型位置统一报 `E_UNSUPPORTED [TYPE] 128-bit integer types (i128/u128) are not supported`，覆盖常量（含边界字面量）/算术/比较/cast/`sizeof`/字段/数组/参数/返回/泛型实参/FFI/`export c`；`check`/`parse`/`run`/`emit-llvm`/`build`/`native-run` 在进入解释器或 LLVM 后端前一致失败，不再产生 `printf i64` 类型错误的 IR。
- 证据：`tests/i128_smoke.py` + `make i128-test`（正反例、边界、FFI 宽度拒绝、全命令一致性、64 位整数边界解释器/原生/clang 对拍），CI 与 `docs/AI_TOOLING.md`、`docs/ANL_FORMAT.md`、`docs/CORE_TEXT.md`、`docs/CORE_IR.md`、`docs/LLVM_BACKEND.md`、`docs/C_FFI.md`、`docs/LANGUAGE_COMPLETION.md` 同步。

### BA-003 模块独立增量编译与依赖图（已闭环：垂直切片）
- 结论：`src/text/anl_imports.c` 在展开时接入 `src/text/anl_module_graph.c` 的模块依赖图缓存：每个 `.anl` 模块计算规范化源哈希与稳定接口哈希，生成内容寻址的独立缓存对象 `objects/<key>.anlmo`（重写后的声明片段 + 来源映射）并持久化 `anlangc-module-graph 1` manifest（含依赖键、对象哈希与整文件校验和）。`anlangc build` 修改叶子模块时只重建该模块与反向依赖方，未受影响模块复用缓存对象；`--module-graph-json PATH`（`-` 为 stdout）/`--module-graph-log` 输出可验证的 rebuilt/reused 决策，默认 stderr 契约不变。
- 证据：`tests/module_graph_smoke.py` + `make module-graph-test` 覆盖依赖图发现、叶子/接口/注释编辑决策、产物复用与确定性、单模块边界、解释器/原生接口失配与输出对拍、对象/清单篡改与损坏、符号链接/路径穿越、并发同输出/不同输出构建及 CLI 选项负例；既有 `incremental-test`/`incremental-hash-test`/`debug-test`/`anh-test` 保持通过；CI、`docs/AI_TOOLING.md`、`docs/MODULES.md` §4.7、`scripts/check_sync.py` 与 `Makefile` 同步。
- 剩余缺口（issue #2 后续）：原生模块 v1 仍拒绝 import 且 `.anlo` 不是模块图消费单位；`.anla` 无打包 CLI；无独立 `libanlangrt.so`。上述不计入 BA-003 的逐模块增量缓存垂直切片（展开侧 64 模块/32 导入/1024 导出固定上限已移除，并由 `make import-limits-test` 覆盖）。

### BA-004 双 ABI 完整化（#109）
- 现状：`src/abi/dual_abi.c` + `src/main.c` 已实现 `.anh --native`、`.anlo`、`.anla` 打包/校验 CLI 与归档消费、`.anl.so` 动态库、伴随 `.anh`、`DT_NEEDED`/`$ORIGIN`、`.anlmeta`、加载时 ABI 守卫符号、跨 `.so` runtime 状态、独立 `libanlangrt.so.1`、`dlopen` 类型化加载/卸载生命周期、原生模块纯 `.anl` 源码/stdlib import（`make native-module-import-test`）与原生模块 `.anh` 接口依赖/传递链接（ABI-02：`.anh (deps ...)`/`.anlmeta dep=`、静态 `.anlo`/`.anla` 与动态 `.anl.so` 链、消费方无需依赖源码或依赖 `.anh`、缺失/不匹配/篡改/ABI/环拒绝、确定性字节与缓存失效；`make native-module-abi-dep-test`，`tests/native_module_abi_dep_smoke.py`，输出 `NATIVE_MODULE_ABI_DEP_OK`）。测试 `tests/dual_abi_smoke.py`、`tests/dual_abi_dynamic_smoke.py` 保持通过。
- 缺口：跨模块公开泛型/模板导出；Windows `dllexport`/`.dll` 与 macOS Mach-O；签名/供应链信任链（可复现构建清单已由 `build --repro-manifest`/`verify-repro-manifest`、`docs/REPRODUCIBLE_BUILDS.md`、`make repro-manifest-test` 落地）；解释器执行原生导入明确不支持。原生模块依赖切片的明确剩余边界：`.anh`/`.anlmeta` 只记录直接依赖模块/契约/代码生成哈希而非依赖二进制路径或完整链接清单；静态依赖不嵌入 B `.anlo`/`.anl.so`（由最终消费者链接依赖对象/归档，动态依赖经 `DT_NEEDED` + `$ORIGIN`），`lib.open` 独立加载带静态依赖的 B `.anl.so` 需宿主提供符号；依赖环检测覆盖构建/扫描期加载图与直接元数据回指，依赖版本约束/多版本共存与依赖签名未实现。
- 建议：按 `docs/DUAL_ABI.md` §5 顺序继续拆分任务；优先处理公开泛型/模板导出、平台 ABI（Windows/macOS）与签名/供应链验证；依赖切片后续可扩展显式链接清单、静态依赖嵌入与校验和/签名。
- 验收：上述每项有正反例、ASan/LSan 与确定性哈希测试；`docs/DUAL_ABI.md` 状态矩阵更新；`make dual-abi-test dual-abi-dynamic-test native-module-import-test native-module-abi-dep-test` 通过。

### BA-005 trait / impl / 约束系统（阶段 2）
- 现状（已实现垂直切片）：`trait`/`impl`/`bounds`/`where`/`call.trait` 在 `.anl` 前端、Core parser 与导入展开中接受并结构化表示；单态化阶段执行 coherence/孤儿规则、方法集合/签名/效果检查、explicit `(inst ...)` 上的 bounds 求解、`call.trait` 静态改写为 `anl_impl_` 具体 Core 调用、同 trait 多 impl 按具体类型选择；解释器与 LLVM 原生双后端逐行一致，IR 不含 `call.trait`/vtable；新增 `tests/traits_smoke.py` + `make traits-test`（正反例/双后端/ASan）。既有 `tests/traits_spec_smoke.py` 22 项负例从 `E_UNSUPPORTED` 升级为明确语义断言（`E_UNKNOWN_NAME`/`E_DUPLICATE_NAME`/`E_TYPE_INVALID`/`E_TRAIT_BOUND`/`E_ORPHAN_IMPL`/`E_IMPL_CONFLICT`/`E_TRAIT_METHOD`/`E_EFFECT_MISMATCH`），未削弱断言；`docs/TRAITS.md`、`docs/ANL_FORMAT.md`、`docs/LANGUAGE_COMPLETION.md`、`docs/AI_TOOLING.md`、`scripts/check_sync.py`、Makefile、CI、CHANGELOG、技能文档与夹具清单已同步。
- 已完成阶段 3 默认方法切片（`make traits-default-test`/`tests/traits_default_smoke.py`）：trait 方法默认体（仅 `Self`/参数/既有纯函数）、impl 省略/覆盖、单态化按接收者类型替换 `Self` 生成 `anl_impl_` 调用、跨模块 import 展开与 `.anh` 可选 `(traits ...)`/`(impls ...)` 契约保留（无 trait 模块输出不变）。
- 已完成阶段 4 泛型/blanket impl 切片（`make traits-generic-test`/`tests/traits_generic_smoke.py`）：`(impl (type-params (T ...)) (bounds (Eq T)...) Trait (Box T) ...)` 全链路（`.anl`/`.anlir`/import/`.anh`）、impl 级 bounds 传递与递归链、嵌套类型应用与裸类型参数目标、按需实例化与默认方法、方法体内 `call.trait` 改写/泛型函数实例化、coherence 模式统一与孤儿规则、`.anh` 头部保留、双后端对拍与 ASan/LSan。
- 已完成阶段 5 关联类型切片（`make traits-assoc-test`/`tests/traits_assoc_smoke.py`）：trait `(assoc type NAME)` 声明与 impl `(assoc type NAME TYPE)` 绑定（具体类型、既有泛型实例、泛型 impl 类型参数）、trait 方法签名/默认体/`call.trait` 类型替换、泛型函数 `(assoc-type ...)` 投影单态化、缺失/重复/未知/非法绑定/签名不匹配稳定诊断、coherence/孤儿规则保持、`.anl`/`.anlir`/导入展开/`.anh` 可选段支持（无 trait 模块输出逐字节不变）、空 GAT 参数列表以 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝（阶段 7D）、遗留 `(super ...)` 形态明确 `E_UNSUPPORTED` 拒绝、解释器与 LLVM 原生双后端逐行对拍与 ASan/LSan。
- 已完成阶段 6 关联常量切片（`make traits-const-test`/`tests/traits_const_smoke.py`）：trait `(assoc const NAME TYPE VALUE)` 声明（整数标量类型、纯整数字面量/既有 const 形式）与 impl `(assoc const NAME VALUE)` 唯一绑定、`(const.trait (TRAIT TYPE) NAME)` 访问与 `(assoc-const ...)` 投影单态化替换为 `(const TYPE LITERAL)`（trait 默认体/impl 方法/泛型函数/泛型 impl）、缺失/多余/重复/类型/范围/未知/无 impl/缺 bound 稳定诊断、coherence/孤儿规则保持、`.anl`/`.anlir`/导入展开/`.anh` 契约段序列化（无 trait 模块输出逐字节不变）、遗留 `(super ...)` 形态继续 `E_UNSUPPORTED` 拒绝（GAT 后续由阶段 7 支持）、解释器与 LLVM 原生双后端逐行对拍与 ASan/LSan。
- 已完成阶段 6 supertrait 切片（`make traits-super-test`/`tests/traits_super_smoke.py`）：`(supertrait Parent)`/`(supertraits A B)` 在 `.anl`/`.anlir`/导入展开/`.anh` 可选段保留；具体/泛型/blanket `impl Child for T` 必须满足传递 supertrait 闭包上的 `impl Parent for T`（直接或经 bounds 求解，否则 `E_TRAIT_BOUND`）；传递 bounds 允许 `(call.trait Parent ...)`、默认体与关联投影；未知/重复/循环/非 trait/畸形子句稳定诊断；coherence/孤儿规则保持；解释器与 LLVM 原生双后端逐行对拍与 ASan/LSan。
- 已完成阶段 7 GAT 规格设计单（`make traits-gat-spec-test`/`tests/traits_gat_spec_smoke.py`）：新增 `docs/TRAITS_GAT.md`，定义 `(assoc type NAME (type-params (T ...)))` 声明与约束、impl GAT 绑定形态、关联投影与单态化替换规则（泛型 impl/默认体/supertrait 传递/泛型函数投影/`(const.trait ...)` 目标）、coherence 与孤儿规则保持、`.anh` 可选 `(traits ...)`/`(impls ...)` 契约扩展与无 trait 模块字节不变、稳定诊断/错误码表、显式非目标（HRTB/const generics/trait 级类型参数/specialization）、分阶段实现计划与每阶段验收命令、风险与同步清单；`docs/TRAITS.md` 增加阶段 7 状态行与链接；规格门禁校验文档契约、相对链接与同步面，并覆盖 GAT/非 GAT 正例双后端回归；规格切片不修改 `src/` 编译器行为，后续阶段按计划落地并在阶段 7D 完成空参数语义诊断与全量验收。
- 已完成阶段 7A GAT 语法与数据模型切片（`make traits-gat-syntax-test`/`tests/traits_gat_syntax_smoke.py`）：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c` 接受并结构化表示 `(assoc type NAME (type-params (T ...)))`、impl GAT 绑定与 `(assoc-type TRAIT ITEM SELF ARG...)` 投影，保留 `.anl`/`.anlir` 往返与 import 展开，完成名称/元数/畸形/重复/缺失/多余/冲突约束的稳定诊断；投影替换在阶段 7B 起启用；阶段 7D 已将空 `(type-params ())` 列表升级为 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 并移除 GAT 占位拒绝路径；含阶段 2–6 非 GAT 正例双后端回归与 sanitized 编译器检查。
- 已完成 GAT 阶段 7C 泛型 impl、supertrait 与 `.anh` 契约（`make traits-gat-generic-test`/`tests/traits_gat_generic_smoke.py`，输出 `TRAITS_GAT_GENERIC_OK`；`make traits-gat-contract-test`/`tests/traits_gat_contract_smoke.py`，输出 `TRAITS_GAT_CONTRACT_OK`）：泛型 impl 本地 GAT 参数两阶段替换、bounds 传递/递归求解、supertrait 父 GAT 投影解析与传递闭包、coherence/孤儿规则保持、`.anh` 可选 `(traits ...)`/`(impls ...)` GAT 契约序列化与 `anh --check` 变更检测、无 trait/非 GAT 字节兼容；双后端逐行对拍、ASan/LSan 与确定性 IR。
- 已完成 GAT 阶段 7D 空参数语义与全量验收（`make traits-gat-7d-test`/`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`）：`src/text/frontend.c`、`src/text/parser.c` 将空 `(type-params ())` 统一诊断为 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 并移除最后的 GAT `E_UNSUPPORTED` 占位拒绝路径；既有 `traits_assoc`/`traits_const`/`traits_objects_spec`/`traits_gat_*` 负例升级为语义断言并补正例/边界/双后端/ASan/LSan/确定性 IR/`.anh` 契约；遗留 `(super ...)` 保持 `E_UNSUPPORTED`。
- 已完成阶段 2C 接口与缓存切片（`make traits-instcache-test`/`tests/traits_instcache_smoke.py`，输出 `TRAITS_INSTCACHE_OK`）：`.anh` 可选 `(traits ...)`/`(impls ...)` 段发射确定性 `(contract-hash ...)`/`(codegen-hash ...)` 哈希，`anh --check`/导入同目录 `.anh` 契约比较与实例缓存键/`.anlcache` 构建指纹纳入 trait/impl 指纹（impl 方法体变化复用实例缓存与 `.anh`，trait 方法签名/默认体、impl 方法签名与泛型 impl 头部变化触发接口差异与缓存失效，无 trait 模块字节不变）；双后端、确定性 SHA-256、ASan/LSan 与文档同步。
- 剩余缺口（后续阶段）：遗留 `(super ...)` 形态、跨原生 ABI trait/泛型导出继续明确拒绝；标准库容器继续显式单态化，不要求新增模块。
- 已完成阶段 8C 动态分派 `call.dyn` 切片（`make traits-object-dyn-test`/`tests/traits_object_dyn_smoke.py`，输出 `TRAITS_OBJECT_DYN_OK`）：`src/validate/check.c`、`src/validate/validate.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/eval/eval.c`、`src/backend/llvm.c` 解析 `(call.dyn TRAIT METHOD RECEIVER ARG...)` 为内部 `call.dyn.concrete`，实现胖指针 vtable 槽位查表与间接调用（解释器槽表映射、LLVM `(3 + slot) * 8` 槽偏移与 thunk 调用）、方法 thunk 接收者借用/可变借用/owned 消费释放、实参与返回类型及区域替换、效果合并、unsafe 上下文、借用对象/返回借用逃逸与贷款诊断；`(method ...)` 保持 8D 前拒绝文本；双后端逐行对拍、ASan/LSan 无泄漏、emit-llvm 两次 SHA-256 确定、vtable 内部符号不导出与 FFI/公开导出拒绝保持；同步更新 docs、Makefile、CI、check_sync、技能与 CHANGELOG。
- 验收：`make traits-test`、`make traits-spec-test`、`make traits-default-test`、`make traits-generic-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`、`make traits-gat-spec-test`、`make traits-gat-syntax-test`、`make traits-gat-7d-test`、`make test`、`make sync-test`、`make consistency-test`、`make language-completion-test`、`make fixture-discovery-test`、`make docs-drift-test` 全绿；`docs/GENERICS.md`、`docs/ANL_FORMAT.md`、`docs/TRAITS.md` 与矩阵/backlog 状态同步。
- 已完成阶段 8 trait 对象/动态分派/方法值规格设计单（`make traits-object-spec-test`/`tests/traits_objects_spec_smoke.py`）：新增 `docs/TRAITS_OBJECTS.md`，定义 `(dyn Trait)` 表示与胖指针/vtable 布局、对象安全规则、胖指针生命周期/所有权、方法值语法/接收者绑定/效果与所有权、单态化 vs 动态分派取舍、`.anh` 可选 `(trait-objects ...)` 契约与 ABI 版本、当前实跑拒绝契约与目标诊断错误码表（含计划新增 `E_TRAIT_OBJECT`）、显式非目标、分阶段实现计划与每阶段验收命令/改动文件、风险与同步清单；`docs/TRAITS.md` 增加阶段 8 状态行与链接；当前编译器对 trait 名作类型、`(dyn Trait)`、方法值等 6+ 形态实跑断言稳定 `E_UNKNOWN_NAME`/`E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝、退出码 1、无崩溃与非 trait 对象正例双后端回归，输出 `TRAITS_OBJECTS_SPEC_OK`；本切片不修改 `src/` 编译器行为。
- 已完成阶段 8A trait 对象/方法值语法、类型与诊断码切片（`make traits-object-syntax-test`/`tests/traits_object_syntax_smoke.py`）：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c` 结构化解析并保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)` 与三种 `(method ...)` 形态（`.anl`/`.anlir`/import 展开往返一致）；新增 `E_TRAIT_OBJECT` 及畸形/未知 trait/对象安全诊断，统一 `.anlir` dyn 拒绝路径为 `unknown type dyn`；结构合法未实现执行路径由结构后检查统一拒绝（`dyn.make`/`call.dyn` 明确 `E_UNSUPPORTED`，方法值保持既有拒绝文本），静态分派与既有 trait 语义不变；含非 trait 泛型与静态 trait 双后端回归及 sanitized 编译器检查，输出 `TRAITS_OBJECT_SYNTAX_OK`。
- 已完成阶段 8B 对象安全、vtable 布局与静态构造切片（`make traits-object-safety-test`/`tests/traits_object_safety_smoke.py`，输出 `TRAITS_OBJECT_SAFETY_OK`）：`src/validate/check.c`、`src/validate/validate.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c` 实现对象安全规则（trait 级类型参数、泛型 trait/impl 方法形态、关联类型/关联常量/GAT、按值/`own` `Self` 接收者、`Self` 非接收者位置、递归 supertrait 闭包、默认体纯度，稳定 `E_TRAIT_OBJECT`）、`(dyn.make ...)` 静态 impl 解析/`alloc` 效果/胖指针/静态只读 vtable 与 thunk/drop 槽（`VTABLE_ABI_VERSION = 1`、内部确定性符号与槽序）、`(drop ...)` 恰好一次释放、FFI/`(export c)` 拒绝；`call.dyn` 保持明确 `E_UNSUPPORTED`；无 trait 对象模块 IR/`.anh` 字节不变；双后端正反例、ASan/LSan、emit-llvm 确定性已固定。
- 已完成阶段 8D 方法值切片（`make traits-object-method-value-test`/`tests/traits_object_method_value_smoke.py`，输出 `TRAITS_OBJECT_METHOD_VALUE_OK`）：`src/text/frontend.c`、`src/text/parser.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c` 实现 `(method ...)` 解析/类型检查与内部 `method.make.concrete`/`method.make.dyn` 单态化，具体类型共享/可变/按值捕获接收者与 `(dyn Trait)` 接收者方法值的解释器与 LLVM 原生双后端执行、效果合并、函数类型兼容、unsafe/区域目标/对象安全/线性消费/区域逃逸稳定拒绝、`fnref` 回归、ASan/LSan 无泄漏与确定性 IR；同步文档、Makefile、CI、check_sync 与 CHANGELOG。
- 已完成阶段 2C 接口与缓存切片（`make traits-instcache-test`/`tests/traits_instcache_smoke.py`，输出 `TRAITS_INSTCACHE_OK`）：`.anh` 可选 `(traits ...)`/`(impls ...)` 段 `(contract-hash ...)`/`(codegen-hash ...)` 确定性哈希、`anh --check`/导入契约比较与实例缓存键/`.anlcache` 指纹失效（impl 方法体变化复用实例缓存，trait 默认体/impl 签名/泛型 impl 头部变化失效，无 trait 模块字节不变）。
- 剩余缺口（后续阶段）：遗留 `(super ...)` 形态、泛型 trait 方法、特化、跨原生 ABI trait/泛型导出继续明确拒绝；标准库容器继续显式单态化，不要求新增模块。
- 验收：`make traits-test`、`make traits-spec-test`、`make traits-default-test`、`make traits-generic-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`、`make traits-gat-spec-test`、`make traits-gat-syntax-test`、`make traits-gat-test`、`make traits-gat-generic-test`、`make traits-gat-contract-test`、`make traits-gat-7d-test`、`make traits-object-spec-test`、`make traits-object-syntax-test`、`make traits-object-safety-test`、`make traits-object-dyn-test`、`make traits-object-method-value-test`、`make test`、`make sync-test`、`make consistency-test`、`make language-completion-test`、`make fixture-discovery-test`、`make docs-drift-test` 全绿；`docs/GENERICS.md`、`docs/ANL_FORMAT.md`、`docs/TRAITS.md` 与矩阵/backlog 状态同步。

### BA-006 并发补齐：跨线程唤醒、超时取消、raw atomics、平台 provider
- 现状：sync/thread/async 已有双后端与 provider conformance；`thread.spawn` 固定 `u64 -> u64` 工作函数；`std.async` 句柄线程局部；Linux 上 kqueue/IOCP 为 ENOSYS 桩。
- 缺口：`std.async` 跨线程 wakeup/stop API；取消/join 超时、condvar 限时等待；`sync.raw_*` 原子内存操作；kqueue/macOS 与 IOCP/Windows 真实 provider 接入与 runner；回调重入/有状态 provider 并发契约。
- 建议：扩展 `docs/CONCURRENCY.md` 设计，先在 `runtime/anl_async_runtime.c` 增加跨线程唤醒原语与 epoch/handle 校验，再补 `std.sync`/`std.thread` 超时 API；为 Windows/macOS 增加 CI runner 或显式标记未验证。
- 验收：跨线程唤醒/取消/超时正反例、ASan/LSan、provider conformance/security/perf 门禁；`make provider-conformance-test` 扩展；文档同步。

### BA-007 Windows 完整支持与 CI 证据
- 现状：`--target windows emit-llvm`/COFF、dry-run、Wine pre-check、`win_suite` 11 程序宿主双后端通过；`docs/WINDOWS.md` 记录先前 Windows 10 VM 22/22 证据；本机缺 MinGW gcc/`build-win/libanlangrt.a`，`make win-native-test` 输出 `skip: real Windows cross build not run`。
- 缺口/ backlog（对应 `docs/WINDOWS.md` Remaining tasks）：导入展开与前端大表已堆化并移除 16 MiB PE 栈配置（`make import-limits-test` 覆盖 1 MiB 栈；Windows 宿主默认栈复验仍未验证）；Windows 宿主原生构建与 MSVC 明确支持/拒绝；`std.async` IOCP provider、overlapped accept/recv/send/connect 真实路径；Windows TLS 与 regex 实现或明确永久不支持；`read_into`/`write_from`/`recv_into`/`send_from`、IPv6/Unix 域、chmod、symlink 权限等未验证路径；errno 统一与长/Unicode 路径；CI 增加 Linux MinGW 交叉构建 job 与 Windows/VM 运行证据；在当前基线复跑 Windows 10 VM。
- 验收：每项有 Windows VM 原始输出或明确 `unverified`；`make win-native-test win-suite-test win-iocp-test` 在 CI 与本地具备工具链时不再 skip；`docs/WINDOWS.md`/`WINDOWS_TEST_LOG.md` 更新。

## P2（重要，可 v1 后补齐）

### BA-008 协程语言面扩展
- 现状：`(coro ...)` 只在导入模块重写器中展开（入口文件报 unknown top-level），仅 i64 参数/返回/yield，语句集仅 `let`/`set`/`if`/`while`/`yield`/`return`/`break`/`continue`；上限 512 状态/64 局部/32 参数。
- 建议：允许入口模块 `(coro ...)`；将 coro 类型/参数/返回值推广到可 Copy 标量与 `unit`；支持独立调用/`for`/`loop`/`match`/`unsafe` 语句或有明确诊断；评估限制是否动态化；文档补充 `docs/ANL_FORMAT.md`/`docs/CORE_IR.md` 缺失的 coro 章节。
- 验收：正反例双后端，错误诊断行号指向源文件，`tests/coro_*` 扩展。

### BA-009 切片/引用语言面缺口
- 现状（已落地，2026-12-22）：`with-slice`/`with-slice-mut` 支持运行期求值的整数 `START`/`LEN` 表达式（Core `slice.from.*` 临时值），字面量保留检查期校验；运行期越界/负值/溢出在解释器与 LLVM 后端统一确定性 trap（`anl trap: E_CONTROL_FLOW: slice bounds out of range`，退出码 70），零长度与 `START == N` 边界合法且双后端逐行一致；`with-index`/`with-index-mut` 运行期索引越界（含负值与 `u64` 最大值）走 fallback 且 checked GEP 非 `inbounds` 无 UB；非 Copy 元素 `deref` 已升级为可变引用 move 语义垂直切片（`make deref-noncopy-test`/`tests/deref_noncopy_smoke.py`），保留移动后使用/重复移动/贷款冲突/共享引用拒绝诊断。此前修复的 `with-index` `(R)` 语法与 `with-slice-mut` 重复 drop 保持回归覆盖。
- 建议：非 Copy 聚合的引用读取/移动语义若后续需要再单独设计；当前按 `docs/ANL_FORMAT.md` §6.1 明确为不支持诊断。
- 验收（已落地）：`tests/slice_bounds_smoke.py` / `make slice-bounds-test` 覆盖双后端正例、零长度/边界值、越界/负值/溢出 trap 负例、Core `.anlir` 临时边界、ASan/UBSan/LSan 与文档同步。

### BA-010 语言 ergonomics 与模式匹配
- 现状：不支持顶层 `const`/全局变量（unknown top-level）；模式匹配仅 `result`/`enum` 且 enum 必须完整覆盖；无 `defer`/错误传播糖；`fnref` 只支持静态无捕获函数。
- 建议：分项评估并实现或明确拒绝文档：(a) 顶层常量/只读全局（跨模块可见性、`.anh` 格式、区分布局）；(b) 模式匹配扩展（整数字面量/布尔/通配/guard）；(c) `defer` 或错误处理糖；(d) 闭包/捕获（若 v1 目标包含，则需捕获环境、区域、C ABI 边界、泛型函数值设计）。
- 验收：每项语法/检查/验证/双后端/负例/文档完整垂直切片；不破坏现有 E_UNSUPPORTED 诊断约定。

### BA-011 一等函数值扩展
- 现状：`fnref`/`call.fn` 支持静态函数、结构体/枚举/数组字段、返回和泛型实例函数值；`fnref (inst ...)` 对带 regions 或 `(safety unsafe)` 目标报 `E_UNSUPPORTED`；无闭包/方法值/部分应用/与 C fnptr 互转（v1 设计明确不支持）。
- 建议：文档更新 `docs/FUNCTION_VALUES.md` 状态（已实现）并把「尚未实现」改为阶段状态；决定是否实现 regions/unsafe 目标 `fnref` 与跨 C ABI 回调桥接（需保持 `fnptr` 严格分离）。
- 验收：相关诊断/正例双后端；`make fnvalue-test` 扩展；`docs/ANL_FORMAT.md` §2.1/§7 与文档同步。

### BA-012 FFI 参考解释器与复杂 ABI
- 现状：`src/eval/eval.c` 对 >6 参数、float/aggregate 返回、部分全局类型报 `E_UNSUPPORTED`；`docs/C_FFI.md` §9 仍列复杂聚合按值/变参/回调线程模型/动态库搜索/多线程回调重入等待决定事项；本轮 smoke 新增 `ffi-check`/`ffi-run`/`ffi-emit-llvm` libc abs 端到端双后端小切片，但仓库缺独立 `make ffi-test` 全量门禁。
- 建议：新增 `tests/ffi_smoke.py` 与 `make ffi-test` 覆盖绑定解析/布局/effects/unsafe/回调/全局/`.anldep`/`ffi-emit-llvm` 原生编译运行；补齐解释器 float/aggregate 返回与回调参数；确定并实现 `docs/C_FFI.md` §9 决策。
- 验收：`make ffi-test` 正反例 + ASan/LSan；`docs/C_FFI.md` 更新；与 `tests/runner.c` FFI 单元测试互补。
- 进展（2026-12-22）：已新增 `tests/ffi_smoke.py`、`tests/ffi/x86_64-linux.anlabi`、`make ffi-test` 与 CI/docs/AI_TOOLING/check_sync 同步；参考解释器补齐 float/f32 参数与返回、小型标量字段聚合返回（x86-64 System V 八字节分类）、常用标量/浮点/指针/void 回调、全局和库句柄缓存，并对未支持边界以 `E_UNSUPPORTED` 显式拒绝；原生后端补齐小型聚合 ABI coercion 与大聚合 sret/byval；`docs/C_FFI.md` 状态与 §9 决策已更新。聚合/浮点调用边界切片（`tests/ffi_aggregate_smoke.py` + `make ffi-aggregate-test`）进一步支持按值聚合参数（<=16 字节 GP/XMM 八字节 coercion、寄存器不足整对象栈传递、>16 字节栈按值）、小型聚合寄存器返回、>16 字节/数组成员聚合 sret、浮点与聚合返回组合、取消 6 参数/3 浮点限制；按值联合体/嵌套聚合、变参和复杂回调签名保持 `reference interpreter ...` 前缀的 `E_UNSUPPORTED`，拒绝前不调用 C 函数；同步 `.anlbind`/Core 数组元数据与变参识别、原生后端数组成员聚合分类、文档支持矩阵、CI 与 ASan/LSan。 多回调切片（`tests/ffi-multi-callback_smoke.py` + `make ffi-multi-callback-test`，输出 `FFI_MULTI_CALLBACK_OK`）进一步为参考解释器按回调参数分配独立 trampoline 槽（最多 16 个），支持同/混签名、栈传递、同一导出函数重复传入、多次调用、回调内嵌套 FFI 重入与动态 `lib.symbol` 路径，原生与解释器逐行对拍及 ASan/LSan；超过 16 个回调参数仍以 `reference interpreter ...` 前缀 `E_UNSUPPORTED` 在调用前拒绝；文档、`docs/STDLIB.md`/`anlang/docs/STDLIB.md`、AI_TOOLING、skills、CI 与 check_sync 同步。

### BA-013 文档同步与过时说明清理
- 已确认漂移（已修复）：`docs/FUNCTION_VALUES.md` 与 `docs/CONCURRENCY.md` 的状态行/章节已更新为 v1 已实现并补齐测试入口；`docs/ANL_FORMAT.md` §7 已改为浮点/位运算已支持并标注 128 位限制；`docs/DEBUGGING.md` 限制节已说明 DAP/VS Code 适配已接入及剩余限制；`docs/LLVM_BACKEND.md` §4 已补 128 位/新修复/函数值与并发降级；`docs/DUAL_ABI.md`/`docs/WINDOWS.md` 已同步原生 ABI 的 Linux 基线、`--target windows anlo` 元数据限制与 C ABI PE32+ DLL 状态；同时清理 `RAW_MEMORY.md`、`C_FFI.md`、`GENERIC_*`、`STDLIB_MEM.md`、`OS_BACKENDS.md` 与 `docs/STDLIB.md` 中同类过时状态。
- 建议（已落地）：新增 `tests/docs_drift_smoke.py` + `make docs-drift-test` + CI 步骤；在 `docs/AI_TOOLING.md` 与 `scripts/check_sync.py` 登记新门禁与关键文档引用；保持 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 字节一致（MCP 模块计数 63 校验）。
- 验收：`make sync-test`、`make mcp-test`、`make language-completion-test`、`make docs-drift-test` 通过；关键文档无过时状态描述与实现矛盾。

### BA-014 测试门禁与持续审计
- 现状：本轮新增 `tests/language_completion_smoke.py` + `make language-completion-test` + CI 步骤 + `docs/AI_TOOLING.md` 条目；矩阵引用路径/Make target 与关键正反例由 smoke 校验。负例夹具发现门禁已落地：新增 `tests/cases/EXPECTED.json` 清单（92 个诊断负例错误码前缀 + 7 个运行时 trap 期望 + 2 个结构正例覆盖）、`tests/fixture_discovery_smoke.py` 与 `make fixture-discovery-test`，扫描 `tests/cases/**/*.anl|*.anlir` 的测试/清单/传递导入引用，校验负例被 `check` 拒绝及运行时 trap 输出，并对孤立未引用夹具、错误期望、未登记负例做正反例自测；补齐 `tests/cases/eval_add.anlir` 在 `tests/consistency.py` 的引用；CI、`scripts/check_sync.py`、`docs/AI_TOOLING.md` 同步。
- 建议：把 `make language-completion-test` 加入 CI 的 gates shard 并在每次语言特性/诊断/ABI/Windows 变更时更新矩阵与 backlog；为 `tests/cases/` 负例增加自动发现清单（类似 `rawptr_smoke.py` 的 discovery，防止新增 `*_bad_*`/`*_trap_*` 未登记）；将 `make win-native-test` 等平台跳过项在 CI 输出显式环境原因。
- 验收：CI 运行新门禁并输出成功标记；新负例 fixture 不会沉默；矩阵状态与实际测试同步。

### BA-015 打开 issue 的持续关闭条件（#1/#2/#3/#4/#109）
- #1：完成 BA-001 后按 issue 验收标准（完整 region/own/shared、bounds/effects lowering、IR 拒绝、fuzz、compile-time/binary-size benchmark）关闭。
- #2：完成 BA-003 后以“改一个模块只重建依赖方/接口不匹配诊断/确定性输出/篡改缓存拒绝”验收关闭。
- #3：完成本文件/`docs/AI_TOOLING.md`/`scripts/check_sync.py` 同步门禁持续绿灯并覆盖新工具后关闭。
- #4：在 CI 持续运行 sanitize/C17/fuzz/property/provider conformance/benchmark 门禁并把本轮新增算术/边界回归纳入安全测试清单后关闭。
- #109：按 BA-004 完成双 ABI 剩余项与平台/签名边界后关闭；当前 #20（`for` 循环）已 CLOSED，由 `tests/for_smoke.py` 覆盖。

### BA-016 发布就绪 CI 矩阵补全与最新归档证据刷新（AnLang#16）
- 现状：`docs/RELEASE_READINESS.md` 与 `make release-readiness-test` 记录 `CI-CODE-UBUNTU`（188/AnLangCode 最新归档 main run `50870413331` docs/build job 失败）、`CI-ANLANG-UBUNTU`（AnLang 最新归档 main run `50876171491` stdlib job 成功但 docs job 失败）、`CI-CODE-MACOS`、`CI-CODE-WINDOWS`、`CI-ANLANG-MACOS`、`CI-ANLANG-WINDOWS`、`CI-ANLANG-SANITIZERS` 为 `failed`；两个仓库 `.github/workflows/ci.yml` 仍只有 `ubuntu-24.04` runner，AnLang 仓库没有 `make sanitize` job。`docs/evidence/CI_EVIDENCE.md` 已用 blocker 文件如实记录，禁止以本地模拟日志冒充真实 runner。
- 任务：修复并刷新 ubuntu 归档证据（修复 AnLang docs job 相对链接失败与 AnLangCode 归档 run 中旧期望）；为 AnLangCode/AnLang 增加 macOS/Windows job 与 AnLang sanitizer job，或由维护者在 issue 中明确平台支持政策并保留 blocker；推送后在真实 GitHub runner 运行并使用 `scripts/ci_evidence.py collect` / `collect-blocker` 刷新证据；更新 `docs/RELEASE_READINESS.md` 与门禁预期。
- 验收：`CI-*` 行有真实 run 日志/明确 blocker 支撑且状态与事实一致；`make ci-evidence-test`、`make release-readiness-test`、`make sync-test` 通过；不得新增本地模拟日志或虚标 `passed`。

### BA-017 Windows 发布打包产物与当前基线 VM 复验（AnLang#16）
- 现状：`Makefile.win` 已与 POSIX `Makefile` 对齐编译库（含 `src/abi/anla_archive.c`、`src/repro_manifest.c`）、运行时（含 `runtime/anl_module_runtime.c`）与 mbedTLS 源列表并由 `BLD-002` 校验，但仓库尚无 Windows 发布包脚本/产物（zip/installer），`PKG-003` 为 `failed`；`docs/WINDOWS.md`/`docs/WINDOWS_TEST_LOG.md` 仍是历史基线证据，当前 rebase 基线未在 Windows 10 VM 复跑且宿主缺 MinGW-w64，`WIN-VERIFY-001` 为 `unverified`。
- 任务：实现可复现 Windows 打包脚本或 `Makefile.win` 的 `dist` 目标（包含 `anlangc.exe`、`libanlangrt.a`、`lib/std` 与文档，带版本/校验和）；在具备 MinGW-w64 工具链的主机交叉构建并在 Windows 10 VM 运行 `anlangc.exe` 与原生程序，归档原始输出到 `docs/evidence/windows/current-baseline.log`（需含 `Windows 10` 与 `anlangc.exe` 标记）；更新 `docs/WINDOWS.md`、`docs/WINDOWS_TEST_LOG.md`、`docs/RELEASE_READINESS.md`。
- 验收：打包产物脚本正反例与内容校验通过；当前基线 VM 原始日志归档；`make release-readiness-test` 中 `PKG-003` / `WIN-VERIFY-001` 在真实证据齐备后升级为 `passed`，否则保持 `failed`/`unverified`，不得虚标。

## 仍缺证据项（2026-12-22 证据刷新，如实标记「未验证/进行中」）

- **BA-005 已完成 GAT 阶段 7C（已完成/已验证）**：泛型 impl 本地 GAT 参数替换与 bounds 传递、supertrait 父 GAT 投影与传递闭包、coherence/孤儿规则保持、`.anh` `(traits ...)`/`(impls ...)` GAT 序列化与变更检测及无 trait/非 GAT 字节兼容已实现；门禁 `make traits-gat-generic-test`（输出 `TRAITS_GAT_GENERIC_OK`）与 `make traits-gat-contract-test`（输出 `TRAITS_GAT_CONTRACT_OK`）覆盖正反例/边界、双后端与 ASan/LSan，原始日志见 `docs/evidence/logs/`。空 GAT 参数列表在阶段 7D 已统一以 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 拒绝，遗留 `(super ...)` 仍为 `E_UNSUPPORTED`。
- **BA-005 已完成 GAT 阶段 7D（已完成/已验证）**：空 `(type-params ())` GAT 参数列表已统一以 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 稳定拒绝，既有 GAT `E_UNSUPPORTED` 负例升级为语义断言/正例/边界并保持断言数量不减，遗留 `(super ...)` 维持 `E_UNSUPPORTED`；门禁 `make traits-gat-7d-test`（输出 `TRAITS_GAT_7D_OK`），原始日志见 `docs/evidence/logs/`。
- **BA-005 trait objects 阶段 8B–8E（8B/8C/8D 已验证，8E 进行中/未验证）**：8B 对象安全、`(dyn Trait)` 两指针胖指针、`(dyn.make ...)` 静态只读 vtable/thunk/drop 槽与 `(drop ...)` 恰好一次释放，以及 8C `(call.dyn ...)` 动态分派（vtable 槽查表与间接调用、借用/可变借用/owned 接收者、效果合并、unsafe 上下文与区域逃逸诊断）已实现并有门禁证据（`make traits-object-safety-test`/`TRAITS_OBJECT_SAFETY_OK`、`make traits-object-dyn-test`/`TRAITS_OBJECT_DYN_OK`）；阶段 8D 方法值、阶段 8E `.anh` 契约/ABI 版本/全量升级仍为进行中/未验证，`(method ...)` 保持既有 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝文本。
- **Windows VM 与当前基线 MinGW 交叉构建（未验证）**：宿主缺 MinGW gcc 与 `build-win/libanlangrt.a`，`make win-native-test` 输出 `skip: real Windows cross link/VM not verified on this host`；当前基线未在 Windows 10 VM 复跑（BA-007/BA-017，`WIN-VERIFY-001` 仍为 unverified）。
- **kqueue / macOS / BSD 真实路径（未验证）**：Linux 仅有 ENOSYS 桩与 `make kqueue-stub-test`/`kqueue-compile-guard`；`std.async` kqueue/IOCP provider 集成未接入，无 macOS/BSD runner 实跑证据（BA-006）。
- **GitHub Actions 远端证据（未验证）**：分支未推送，`make stdlib-evidence-test` 在 CI gates shard 的运行结果仍待真实 GitHub Actions run URL/结论补充。
