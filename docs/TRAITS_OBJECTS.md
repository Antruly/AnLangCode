# trait 对象、动态分派与方法值设计 v0.1（BA-005 阶段 8 规格单）

- 状态：阶段 8 规格设计已完成（2026-12-22，分支 `feat/traits-object-spec`），阶段 8A 语法、类型与诊断码已落地（2026-12-22，分支 `feat/traits-object-syntax`），阶段 8B 对象安全、vtable 布局与静态构造已落地（2026-12-22，分支 `feat/traits-object-safety`）。8B 在 `.anl`/`.anlir`/import 展开与检查器中实现对象安全规则（trait 级类型参数、泛型 trait 方法/impl 方法形态、关联类型/关联常量/GAT、按值或 `own` 接收者、`Self` 出现在非借用接收者位置、非对象安全 supertrait 递归闭包、默认体纯度与空/重复/歧义检查；违反时稳定报 `E_TRAIT_OBJECT [TYPE]`），为 `(dyn Trait)` 类型提供 16 字节/对齐 8 的两指针胖指针表示，并实现 `(dyn.make TRAIT EXPR)` 的静态 impl 解析、`alloc` 效果检查、堆上具体值移动与静态只读 vtable/thunk/drop 槽生成（`VTABLE_ABI_VERSION = 1`、内部符号 `anl_vtable_<encoded module>__<encoded trait>__<encoded type>`、supertrait 闭包深度优先槽序与当前 trait 方法顺序、规范确定性 IR）；`(drop ...)` 精确消费一次并经 vtable drop 槽执行业务丢弃后释放 data（重复消费报 `E_INIT_READ`/`E_UNCONSUMED_VALUE`）；FFI/`(export c)`/原生公开导出以 `E_TYPE_INVALID [TYPE] trait-object type is not allowed in C ABI signatures` 拒绝；8B 当时 `call.dyn` 仍以明确 `E_UNSUPPORTED [TYPE] call.dyn is not supported in this version` 拒绝且不进入解释器/LLVM（8C 已实现，当前见下方 8C 状态），`(method ...)` 保持 `E_TYPE_INVALID [ANL] unknown expression form`；阶段 8A 的历史拒绝路径（`unknown type dyn`/`dyn.make is not supported in this version`）已由 8B 取代；解释器/LLVM 原生双后端（含 ASan/LSan 无泄漏）与 `make traits-object-safety-test`（`tests/traits_object_safety_smoke.py`，输出 `TRAITS_OBJECT_SAFETY_OK`）覆盖正反例、对象安全矩阵、vtable 布局/槽序/ABI 断言与确定性 IR；静态分派与既有 trait 语义未改写。阶段 8C 动态分派 `call.dyn` 已落地（2026-12-22，分支 `feat/traits-object-dyn`）：在检查/单态化阶段解析 `(call.dyn TRAIT METHOD RECEIVER ARG...)` 为内部 `call.dyn.concrete`（trait 方法固定槽号、接收者模式、效果、unsafe 标记、实参/返回类型与区域替换），解释器按 vtable 槽调用具体 `anl_impl_*` 方法、LLVM 后端加载胖指针的 data/vtable 两个字并从 vtable 槽偏移 `(3 + slot) * 8` 间接调用 thunk；接收者支持 `(ref r (dyn Trait))`、`(ref-mut r (dyn Trait))` 与拥有 `(dyn Trait)`（owned 接收者被精确消费并释放），`(ref-mut r Self)` 方法拒绝共享借用（`E_TYPE_MISMATCH`），实参/返回类型与 trait 方法签名检查（`call.dyn argument type mismatch` / 数量不符稳定诊断），方法效果并入调用者（缺失报 `E_EFFECT_MISMATCH`），`(safety unsafe)` 方法必须在 `(unsafe ...)` 或 `(safety unsafe)` 函数内调用（`E_UNSAFE_CONTEXT` `call to unsafe trait method Trait.foo requires unsafe context`），借用对象/返回借用逃逸沿用 `E_REGION_ESCAPE`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT` 稳定诊断；`(method ...)` 保持 8D 前的 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝文本；解释器/LLVM 原生双后端逐行对拍、ASan/LSan 无泄漏、`emit-llvm` 两次 SHA-256 确定、vtable 内部符号不导出、FFI/`(export c)`/原生公开导出拒绝与 `.anh`/静态分派布局不变，阶段门禁 `make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，输出 `TRAITS_OBJECT_DYN_OK`）。阶段 8D 方法值已落地（2026-12-22，分支 `feat/traits-object-method-value`）：在解析/检查/单态化阶段将 `(method (TRAIT TYPE) METHOD RECEIVER)`、`(method TRAIT METHOD RECEIVER)` 与 `(method (TRAIT TYPE) METHOD)` 解析为内部 `method.make.concrete` / `method.make.dyn`，函数值类型携带内部 `(fn ... (method shared|linear [REGION]))` 标记（函数类型相等忽略该标记以保持与既有 `(fn ...)` 兼容）；支持具体类型共享借用/可变借用/按值捕获接收者（按值捕获为线性值，堆描述符在调用/`drop` 时精确释放；非内联具体类型捕获要求 `alloc` 效果）、静态未绑定具体方法值、`(dyn Trait)` 借用视图接收者的 vtable 槽 thunk 调用、接收者区域替换、效果并入调用者、`call.fn`/高阶函数参数调用；unsafe 方法方法值以 `E_UNSUPPORTED [TYPE] method values for unsafe methods are not supported in this version` 拒绝、带区域参数的未绑定目标以 `E_UNSUPPORTED [TYPE] method values for methods with region parameters are not supported in this version` 拒绝，接收者/实参/数量不匹配、线性重复调用/移动后使用（`E_INIT_READ`）、借用方法值返回逃逸（`E_REGION_ESCAPE`）、非对象安全/裸动态绑定（`E_TRAIT_OBJECT`）沿用稳定诊断；`fnref` 既有静态函数值语义、无 trait 对象模块 IR/`.anh` 字节、静态分派与 vtable ABI 布局不变；解释器/LLVM 原生双后端逐行对拍、ASan/LSan 无泄漏、`emit-llvm` 两次 SHA-256 确定、内部 method thunk/drop/fnval 符号不导出；阶段门禁 `make traits-object-method-value-test`（`tests/traits_object_method_value_smoke.py`，输出 `TRAITS_OBJECT_METHOD_VALUE_OK`）。
- 状态（阶段 8E）：`.anh` trait 对象契约、ABI 版本门禁与缓存失效已完成（2026-12-22）：公开接口或实现中出现 `(dyn Trait)`/`(dyn.make ...)`/`(call.dyn ...)`/`(method ...)` 的模块在 `.anh` 末尾发射规范可选段 `(trait-objects (abi-version 1) (vtables (vtable TRAIT (slot INDEX TRAIT.METHOD RECEIVER (effects ...) RET DIGEST) ...) ...))`，槽序按 supertrait 闭包深度优先后接本 trait 方法声明顺序，槽索引从 0 连续编号，`DIGEST` 为方法接收者/参数类型/效果/返回类型/安全性规范化文本的 SHA-256 前 16 位小写十六进制摘要，不记录 impl 方法体或私有符号；无 trait 对象模块与仅静态 trait 模块的 `.anh` 逐字节不变，两次输出逐字节确定；`anh --check`、同目录 `.anh` 构建校验与 `.anh` 导入在检查阶段严格校验 `(abi-version 1)`、字段完整性、槽索引/接收者/效果/返回/摘要格式，版本不兼容报 `E_FFI_ABI [FFI] unsupported trait object ABI version N (expected 1)`，畸形段报 `E_TYPE_INVALID [INTERFACE] malformed trait-objects section: ...`，契约差异报 `trait object contract mismatch for Trait`，退出码 1 且不写产物/缓存；trait 对象契约变化同时触发 `anh --check` 差异与增量构建缓存指纹失效；新增 `tests/traits_object_abi_smoke.py`（输出 `TRAITS_OBJECT_ABI_OK`）与 `make traits-object-abi-test` 门禁。
- 范围：`(dyn Trait)` 类型表示、胖指针与 vtable 布局、对象安全规则、生命周期/区域与所有权约束；方法值（method value）语法、接收者绑定、效果与所有权；单态化与动态分派取舍；`.anh` 可选契约与 ABI 版本；当前实跑拒绝契约与实现后目标诊断错误码表；明确非目标；分阶段实现计划（每阶段验收命令与改动文件）与风险同步清单。
- 相关文档：[TRAITS.md](TRAITS.md)、[TRAITS_GAT.md](TRAITS_GAT.md)、[GENERICS.md](GENERICS.md)、[FUNCTION_VALUES.md](FUNCTION_VALUES.md)、[ANL_FORMAT.md](ANL_FORMAT.md)、[TARGET_ABI.md](TARGET_ABI.md)、[DUAL_ABI.md](DUAL_ABI.md)、[C_FFI.md](C_FFI.md)、[DIAGNOSTICS.md](DIAGNOSTICS.md)、[LANGUAGE_COMPLETION.md](LANGUAGE_COMPLETION.md)、[AI_TOOLING.md](AI_TOOLING.md)。
- 测试入口：`make traits-object-spec-test`（`tests/traits_objects_spec_smoke.py`，成功标记 `TRAITS_OBJECTS_SPEC_OK`）、`make traits-object-safety-test`（`tests/traits_object_safety_smoke.py`，成功标记 `TRAITS_OBJECT_SAFETY_OK`）、`make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，成功标记 `TRAITS_OBJECT_DYN_OK`）、`make traits-object-method-value-test`（`tests/traits_object_method_value_smoke.py`，成功标记 `TRAITS_OBJECT_METHOD_VALUE_OK`）、`make traits-object-abi-test`（`tests/traits_object_abi_smoke.py`，成功标记 `TRAITS_OBJECT_ABI_OK`）、`make traits-object-syntax-test`（`tests/traits_object_syntax_smoke.py`，成功标记 `TRAITS_OBJECTS_SYNTAX_OK`）。

## 1. 背景与当前状态

BA-005 阶段 2 至阶段 6 已落地静态单态化 trait/impl 分派、默认方法体、泛型/blanket impl、非泛型关联类型、supertrait 与整数标量关联常量；阶段 7 已完成 GAT 泛型关联类型规格设计与具体实现（[TRAITS_GAT.md](TRAITS_GAT.md)）。阶段 8A 已完成句法/类型/诊断码；阶段 8B 已实现对象安全、胖指针类型、`(dyn.make ...)` 构造与静态 vtable/thunk/drop 槽生成、`(drop ...)` 释放与 FFI/公开导出拒绝；`call.dyn` 动态分派与方法值留待 8C/8D。当前编译器已具有显式 `(dyn Trait)` 运行时表示（两指针胖指针、静态只读 vtable），不会在静态求解失败时自动降级。

当前编译器（阶段 8C 后的真实行为，由 `make traits-object-dyn-test`、`make traits-object-safety-test`、`make traits-object-syntax-test` 与 `make traits-object-spec-test` 固定）：

1. `.anl` 中 trait 名作为普通类型使用（参数、返回类型、结构体字段、泛型类型实参、函数类型参数、`(const Trait ...)` 构造类型等）仍报 `E_UNKNOWN_NAME [NAME] at <line>:<column>: unknown type TR`（如 `unknown type Eq`）；`.anlir` Core 函数参数中 trait 名同样报 `unknown type TR`；必须写 `(dyn Trait)`。
2. `(dyn Trait)` 类型在参数、返回类型、结构体字段、泛型实参、函数类型参数与 `(ref r (dyn Trait))` 中合法；裸 `dyn`/空 `(dyn)`/非原子参数报 `E_TYPE_INVALID [TYPE] dyn type must be (dyn TRAIT)`，多 trait 报 `dyn type takes exactly one trait in this version`，未知/不可见 trait 报 `E_UNKNOWN_NAME [NAME] unknown trait Trait`；`(any Trait)`/`(trait-object Trait)` 别名形态仍报 `unknown type any`/`unknown type trait-object`，不产生 trait 对象。非法或非对象安全 trait 出现在 `(dyn Trait)` 中报 `E_TRAIT_OBJECT [TYPE]`（消息形态见 §7.2）。阶段 8A 历史契约中合法 `(dyn Trait)` 曾报 `unknown type dyn`，该拒绝路径已由 8B 取代；畸形/未知 trait 与 `.anlir` 路径保持同一诊断。
3. 方法值形态（阶段 8A–8C 历史拒绝路径；8D 已实现正例见第 10 条，畸形形态仍保留 `E_TYPE_INVALID [ANL] unknown expression form`）：对 trait 方法名取 `(fnref METHOD)`（没有同名顶层函数）报 `E_UNKNOWN_NAME [ANL] at <line>:<column>: function is not visible`；`(fnref (inst Trait TYPE METHOD))` 报 `E_UNKNOWN_NAME [NAME] at <line>:<column>: unknown function Trait`；`(fnref (inst METHOD TYPE))` 报 `E_UNKNOWN_NAME [NAME] at <line>:<column>: unknown function METHOD`。
4. 8D 前历史拒绝：`(method RECEIVER METHOD)` 与合法方法值表达式曾报 `E_TYPE_INVALID [ANL] at <line>:<column>: unknown expression form`（当前仅畸形形态保留该文本）；`(call (Trait.method RECEIVER))` 报 `E_TYPE_INVALID [ANL] at <line>:<column>: call target must be a function name or (inst NAME TYPE...)`；`(method (TRAIT (dyn Trait)) METHOD)` 无接收者报 `E_TRAIT_OBJECT [TYPE] dyn method value requires a receiver`。
5. 泛型 trait 声明与泛型 trait 方法/bounds 仍以既有稳定诊断拒绝：泛型 trait 声明报 `E_UNSUPPORTED [TYPE] at <line>:<column>: generic traits are not supported in this version`；泛型 trait 方法报 `generic trait methods are not supported in this version`；trait 方法级 bounds 报 `trait method bounds are not supported in this version`。GAT 声明阶段 7A–7D 已实现（非空 `(type-params (T ...))` 按 GAT 语义处理，空 `(type-params ())` 报 `E_TYPE_INVALID` `associated type type-params must not be empty`，见 [TRAITS_GAT.md](TRAITS_GAT.md)）。当这些 trait 被显式用于 `(dyn Trait)`、`(dyn.make ...)` 或 `(call.dyn ...)` 时，类型/构造检查优先报 `E_TRAIT_OBJECT [TYPE]`（`trait Trait is not object-safe: generic method foo` / `trait type parameters`）。
6. `(dyn.make TRAIT EXPR)` 在 `.anl`/`.anlir`/import 展开与双后端执行：要求唯一静态 `impl TRAIT S`（缺失 `E_TRAIT_BOUND`）、`alloc` 效果（缺失 `E_EFFECT_MISMATCH`），生成 `{data, vtable}` 胖指针并移动 `EXPR` 到堆上；`(drop ...)` 通过 vtable drop 槽丢弃具体值后释放 data，静态保证恰好一次消费（重复消费 `E_INIT_READ`，未消费 `E_UNCONSUMED_VALUE`）；`call.dyn` 已在阶段 8C 实现（见第 9 条）。
7. 上述拒绝输入在 `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 与 `--json` 下一致失败，退出码为 1，不产生程序 stdout、LLVM IR 或原生目标文件，不发生崩溃。
8. 非 trait 对象、非方法值正例（无 trait 泛型、既有 static trait/impl 静态分派、显式具体包装函数配合 `fnref` 回调）与 8B 正例（dyn.make/drop、返回/传参、字段、supertrait 闭包、默认体、泛型/blanket impl、import）在解释器与 LLVM 原生双后端上输出逐行一致；无 trait 对象模块的 `.anlir`/LLVM IR/`.anh` 字节不变，IR 中不出现动态查找文本。
9. `(call.dyn TRAIT METHOD RECEIVER ARG...)` 在 `.anl`/`.anlir`/import 展开与解释器/LLVM 原生双后端执行：trait 方法槽号按 supertrait 闭包深度优先槽序解析（与 `dyn.make` 的 vtable 槽序一致），LLVM 从胖指针加载 data/vtable 并读取 vtable 槽 `(3 + slot) * 8` 后间接调用 thunk，解释器按 vtable 槽表调用对应 `anl_impl_*` 函数；接收者须为 `(ref r (dyn Trait))`、`(ref-mut r (dyn Trait))` 或拥有 `(dyn Trait)`，`(ref-mut r Self)` 方法拒绝共享借用（`E_TYPE_MISMATCH` `call.dyn mutable method requires a mutable trait object borrow`），不匹配的接收者/实参类型/数量稳定报 `E_TYPE_MISMATCH`（`call.dyn receiver type mismatch`、`call.dyn argument type mismatch`、`call.dyn argument count does not match trait method signature`）；拥有接收者被精确消费并释放（先执行方法后释放 data，重复使用或再 `drop` 报 `E_INIT_READ`），借用接收者保持贷款有效与区域绑定；方法效果并入调用者（缺失 `E_EFFECT_MISMATCH`），`(safety unsafe)` 方法必须在 `(unsafe ...)` 或 `(safety unsafe)` 函数中调用（缺失 `E_UNSAFE_CONTEXT` `call to unsafe trait method Trait.foo requires unsafe context`）；返回借用/借用视图逃逸沿用 `E_REGION_ESCAPE`、`E_LOAN_AFTER_END`、`E_LOAN_CONFLICT` 等既有所有权/区域规则；`(method ...)` 仍保持 8D 前 `E_TYPE_INVALID [ANL] unknown expression form` 拒绝。

10. `(method (TRAIT TYPE) METHOD RECEIVER)`、`(method TRAIT METHOD RECEIVER)` 与 `(method (TRAIT TYPE) METHOD)` 在 `.anl`/`.anlir`/import 展开与解释器/LLVM 原生双后端执行：具体类型接收者支持 `(ref r Self)`/`(ref-mut r Self)` 借用（局部变量可直接自动借用或使用 `with-borrow`/`with-borrow-mut` 绑定）与按值 `Self` 捕获（线性值，调用或 `drop` 时经内部描述符精确释放；非内联具体类型捕获要求调用者声明 `alloc` 效果），`(dyn Trait)` 接收者保存胖指针借用视图与 vtable 槽号并在调用时经槽 thunk 间接调用；静态未绑定具体方法值指向具体 impl 方法；方法值类型是去掉接收者参数后的 `(fn (params ...) (ret ...) (effects ...))` 且效果集合并入调用者（缺失报 `E_EFFECT_MISMATCH`），可经 `call.fn` 或高阶函数 `(fn ...)` 参数调用；unsafe 方法报 `E_UNSUPPORTED [TYPE] method values for unsafe methods are not supported in this version`，带区域参数的未绑定目标报 `E_UNSUPPORTED [TYPE] method values for methods with region parameters are not supported in this version`，接收者不匹配报 `E_TYPE_MISMATCH [TYPE] method value receiver does not match Self`，线性捕获重复使用/移动后使用报 `E_INIT_READ`，借用方法值返回逃逸报 `E_REGION_ESCAPE`，非对象安全 trait/裸动态未绑定形式报 `E_TRAIT_OBJECT`；`fnref` 静态函数值语义、无 trait 对象模块 IR/`.anh` 字节、静态分派与 vtable 布局保持不变。
11. 上述拒绝输入在 `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 与 `--json` 下一致失败，退出码为 1，不产生程序 stdout、LLVM IR 或原生目标文件，不发生崩溃。

`(dyn Trait)` 与方法值是**显式选择**的能力，不会隐式改变既有 `call.trait` 的静态分派语义。

## 2. `(dyn Trait)` 表示、胖指针与 vtable 布局

### 2.1 类型语法与位置

v1 只引入单一形态：

```text
(dyn Trait)
```

约束：

1. `Trait` 必须是当前作用域内可见的已声明 trait 名（含跨模块导入后可见的 trait）；未知 trait 报 `E_UNKNOWN_NAME`（`unknown trait Trait`）。
2. 只允许一个 trait，不支持 `(dyn Trait1 Trait2)`、`(dyn Trait + Parent)` 或 `any Trait` 别名；多 trait 列表或畸形 `(dyn)`/`dyn` 裸原子报 `E_TYPE_INVALID`。
3. `(dyn Trait)` 不得出现在 `(export c)`、extern 声明、`.anlbind` 绑定签名或原生 ABI 公开接口中；出现时报 `E_TYPE_INVALID`/`E_FFI_ABI`（沿用既有 C ABI 拒绝文本）。
4. 智能构造与销毁语法冻结为：

```text
(dyn.make TRAIT EXPR)                 ; 将具体值移动并无损包装为 (dyn Trait)，效果含 alloc
(call.dyn TRAIT METHOD RECEIVER ARG...) ; 通过 vtable 动态调用对象安全方法
(drop DYN_OBJ)                        ; 精确消费一次，经 vtable drop 槽释放
```

`(dyn.make TRAIT EXPR)` 中 `EXPR` 的静态类型 `S` 必须在编译期唯一匹配 `impl TRAIT S`（泛型/blanket impl 可解析则实例化），否则报 `E_TRAIT_BOUND`；不支持隐式强制转换、`dyn` 强制转换语法或 trait 名直接作为构造器。
5. `(dyn Trait)` 是拥有其具体值的线性胖指针；不支持无所有权的悬空构造。

### 2.2 胖指针布局

`(dyn Trait)` 的运行时值由两个指针宽度字段组成，按目标 ABI 的指针宽度与对齐排列（`x86_64-pc-linux-gnu` 为 16 字节、对齐 8）：

```text
FatPtr<dyn Trait> {
  data:   ptr-mut u8,      // 指向具体类型 S 的堆上值；非空
  vtable: ptr-const VTable // 指向静态只读 vtable；非空
}
```

- `(dyn Trait)` 本身是非 Copy 线性值：移动时复制两个字；必须由 `(drop ...)`、返回或移动精确消费一次，沿用既有线性值规则（`E_UNCONSUMED_VALUE`/`E_LINEAR_DROP`）。不允许隐式 Copy/Clone。
- `(ref r (dyn Trait))` 与 `(ref-mut r (dyn Trait))` 是借用视图：同样以两个字传递（不新增间接层），分别携带只读/可写借用，生命周期绑定区域 `r`；不会复制底层具体值。
- `(dyn.make TRAIT EXPR)` 以 `alloc` 效果分配并移动 `EXPR` 的具体值到 `data` 所指存储，同时静态选择唯一的 `(Trait, S)` vtable；分配大小/对齐来自 `S`。`(drop DYN_OBJ)` 先调用 `vtable.drop` 丢弃具体值，再释放 `data` 存储，全程恰好一次。
- 空指针、伪造 vtable 或未通过 `dyn.make` 构造的胖指针不是合法语言值；安全代码无法构造。

### 2.3 vtable 布局与调用约定

vtable 是按 `(Trait, ConcreteType)` 生成并缓存在 `rodata` 的静态常量，内部符号名确定（`anl_vtable_<module>__<trait>__<type>`），使用内部可见性，不导出到原生 ABI。布局冻结如下（`P` 为指针宽度，`VTABLE_ABI_VERSION = 1`）：

```text
VTable {
  offset 0 * P:   size:    u64      // size_of::<ConcreteType>()
  offset 1 * P:   align:   u64      // align_of::<ConcreteType>()
  offset 2 * P:   drop:    fnptr (params (ptr-mut u8)) (ret unit) (effects)
  offset 3 * P:   method[0]: fnptr  // 按 §2.4 确定性槽序
  offset 4 * P:   method[1]: fnptr
  ...
}
```

- 每个方法槽是具体实现的 thunk 函数指针：第一个参数固定为 `data` 指针（`(ref r Self)` 接收者为 `ptr-const u8`，`(ref-mut r Self)` 接收者为 `ptr-mut u8`），其余参数与返回类型按 trait 方法签名中 `Self` 之外的静态类型展开；thunk 内部把 `data` 重新解释为 `ConcreteType` 并调用既有单态化 `anl_impl_*` 方法。效果集合与 trait 方法声明一致；thunk 不引入新效果。
- `drop` 槽：对需要丢弃的具体值执行业务 drop（无资源类型生成空操作 thunk）；释放 `data` 存储由对象 drop 例程依据 `size`/`align` 完成。`drop` 槽必须为纯操作（`(effects)`），不得调用非纯函数、unsafe 或 FFI。
- 调用约定复用目标 ABI 的函数指针约定（Linux x86-64 SysV、Windows x64 按 [TARGET_ABI.md](TARGET_ABI.md)）；vtable 指针本身不传给 thunk，thunk 地址从槽读取后按普通 fnptr 调用。所有 vtable 字段与槽位固定宽度/对齐，无填充歧义。
- 不引入运行时类型标签、RTTI、动态强制转换、`typeid` 或反射；vtable 只含布局与函数指针。

### 2.4 vtable 槽序与确定性

1. 先按 supertrait 闭包深度优先前序展开（按 trait 声明中的 `(supertrait ...)`/`(supertraits ...)` 顺序），再放入当前 trait 自身方法。
2. 同一 trait 内方法按声明顺序分配槽位；同名 `(trait, method)` 对只分配一个槽并与 `call.dyn` 限定的 trait 对应；不同 supertrait 的同名方法各自保留限定槽位，不隐式消歧。
3. 槽序属于 ABI 的一部分：修改 trait 方法顺序、增删 supertrait 或方法、改变接收者/效果签名都会改变 vtable 布局，必须同步升级 ABI 版本/`.anh` 契约摘要并触发缓存失效。
4. 相同 `(Trait, ConcreteType)` 的 vtable 内容逐字节确定；`emit-llvm` 两次输出一致，IR 中不出现 trait 声明语法或动态查找文本。

### 2.5 胖指针生命周期、区域与所有权

- `(dyn Trait)` 拥有其 `data` 存储，生命周期等于该值的所有权生命周期；移动/返回合法，`(drop ...)` 消费后不可再用（`E_INIT_READ`）。
- `(ref r (dyn Trait))`/`(ref-mut r (dyn Trait))` 的动态调用使用借用视图：必须处于区域 `r` 的贷款有效期内；不能从函数返回、写入结构体/枚举/固定数组或逃逸其创建区域，否则沿用既有 `E_REGION_ESCAPE`/`E_LOAN_OUTLIVES_REGION`/`E_LOAN_CONFLICT` 稳定诊断。
- 方法接收者 `(ref r Self)` 借用 `data` 指向的具体值，返回类型不得含 `Self` 或绑定到比 `r` 更长生命周期的 `Self`；`(ref-mut r Self)` 需要 `data` 的唯一可变借用，与共享借用/别名冲突按既有贷款规则拒绝。
- 所有权与区域检查仍在具体化后的调用边界完成：不隐式复制具体值、不延长贷款、不做生命周期推导或 `Clone`。

## 3. 对象安全规则（object safety）

只有对象安全的 trait 才能出现在 `(dyn Trait)` 中；`(dyn.make TRAIT ...)`、`(dyn Trait)` 类型检查与 `call.dyn` 都执行同一组规则，违反时在进入单态化/后端前报稳定诊断（实现后新增 `E_TRAIT_OBJECT`，见 §7.2）。v1 规则冻结如下：

1. **trait 自身**：不得有 trait 级 `(type-params ...)`、generic trait 方法或泛型 impl 方法形态；trait 的 supertrait 闭包中每个父 trait 也必须对象安全（递归检查，循环 supertrait 继续报既有 `E_TRAIT_BOUND`）。
2. **方法级泛型与约束**：对象安全 trait 的所有方法（包括默认体方法）不得声明 `(type-params ...)`、`(bounds ...)`、`(where ...)`；方法级 bounds 仍先按既有 `E_UNSUPPORTED` 拒绝。
3. **关联项**：v1 中声明 `(assoc type ...)`、GAT 关联类型或 `(assoc const ...)` 的 trait 不是对象安全的（无法在固定 vtable 槽中表达关联投影/常量）；报 `E_TRAIT_OBJECT`（`trait Tr is not object-safe: associated type/const ...`）。`Self` 投影或关联项默认绑定同样不在 v1 范围。
4. **`Self` 出现位置**：方法签名中 `Self` 只能作为接收者 `Self` 的借用形式出现。接收者必须是 `(ref r Self)` 或 `(ref-mut r Self)`；按值 `(c Self)` 接收者、`(own Self)` 接收者、`Self` 作为其他参数/返回类型/嵌套类型实参（如 `(Box Self)`、`(ref r Self)` 返回）均不对象安全。方法可带 `(regions r ...)`/`(outlives ...)` 并返回借用区域 `r` 上的具体类型（如 `(ref r u64)`），但返回借用不得绑定 `Self` 内部布局。
5. **方法集合与效果**：方法签名必须可按 trait 声明顺序生成固定槽位；效果集合显式写出，动态调用继承方法效果并合并到调用者；默认体仍遵守既有纯函数限制（`Self`/参数/既有纯函数），默认体不能被对象安全规则绕过；带 `(safety unsafe)` 的方法只能在不安全上下文调用，槽位仍固定。
6. **FFI / 原生 ABI**：对象安全规则不授予 FFI 能力；`(export c)` 或原生公开接口仍拒绝含 `(dyn Trait)` 的签名。
7. **重复/歧义**：多 trait、未知 trait、重复 supertrait、方法名冲突按既有 trait 规则报 `E_UNKNOWN_NAME`/`E_DUPLICATE_NAME`/`E_IMPL_CONFLICT`，不得通过 vtable 隐式选择。

## 4. 方法值（method value）

### 4.1 语法与类型

v1 冻结方法值构造为显式形式（不提供 `receiver.method` 语法糖、不提供隐式自动引用/解引用）：

```text
(method (TRAIT TYPE) METHOD RECEIVER)    ; 显式 trait 与 Self 类型
(method TRAIT METHOD RECEIVER)           ; 从 RECEIVER 推断 Self（等价于 call.trait 推断）
(method (TRAIT TYPE) METHOD)             ; 仅对具体 TYPE：无捕获静态未绑定方法值
```

约束：

1. `TRAIT` 必须是可见 trait；`METHOD` 必须是该 trait 声明的方法；未知 trait/方法报 `E_UNKNOWN_NAME`（`unknown trait ...`/`unknown trait method TRAIT.METHOD`）。
2. 有 `RECEIVER` 时，`RECEIVER` 求值一次并绑定为该方法的接收者；若显式给出 `TYPE`，接收者必须匹配 `Self := TYPE` 的接收者绑定规则；未给出 `TYPE` 时按与 `call.trait` 相同的规则从接收者推断 `Self`，无法推断或冲突报 `E_TYPE_INVALID`（稳定消息沿用 `cannot infer Self ...` / `conflicting Self types ...` 风格）或 `E_TYPE_MISMATCH`（接收者不匹配）。
3. 方法值的类型是去掉已绑定接收者参数后的函数类型 `(fn (params ...) (ret ...) (effects ...))`，效果集合取 trait 方法声明的效果集合；绑定接收者不引入额外效果（仅当需要把按值接收者装箱时引入 `alloc` 并显式反映在构造点效果检查中）。
4. `(method (TRAIT TYPE) METHOD)` 无接收者形式只允许 `TYPE` 为具体闭合类型（静态具体方法引用，语义等价于指向具体 impl 方法包装函数的 `fnref`）；`TYPE` 为 `(dyn Trait)` 时必须绑定接收者，裸未绑定动态方法值报 `E_TRAIT_OBJECT`/`E_TYPE_INVALID`。
5. 不支持任意参数的部分应用/柯里化、闭包语法、捕获局部变量（除接收者外）、可变参数或把方法值当作泛型类型实参；`(method ...)` 带多余已绑定参数报 `E_TYPE_INVALID`（`method value takes only a receiver; partial application is not supported in this version`）。

### 4.2 接收者绑定、所有权与生存期

- **借用接收者 `(ref r Self)`**：构造方法值只借用接收者，不复制/移动具体值；方法值携带接收者指针与静态/动态调用信息，生命周期绑定区域 `r`。共享借用下可多次调用；方法值不得逃逸区域 `r`，否则报 `E_REGION_ESCAPE`/`E_LOAN_OUTLIVES_REGION`。不引入 `alloc` 效果。
- **可变借用接收者 `(ref-mut r Self)`**：构造时建立唯一可变贷款，方法值持有该可变借用；同一作用域内不得再共享/移动接收者，贷款冲突沿用 `E_LOAN_CONFLICT`；调用期间按 `call.fn` 规则重新借用或消耗方法值，不隐式复制。
- **按值接收者 `(c Self)`（仅具体类型方法值，不用于 trait 对象）**：`RECEIVER` 被移动进方法值所有权的捕获存储；若具体值大小无法内联则分配存储并带 `alloc` 效果；方法值成为非 Copy 线性值，调用时把接收者传入方法并消耗捕获，未使用即 `drop` 时丢弃捕获（轻量具体类型的 drop glue 或空操作），不得泄漏。`(c (own Self))` 形式沿用 `own` 移动/drop 规则，不额外复制。
- **`(dyn Trait)` 接收者**：绑定借用视图 `(ref r (dyn Trait))`/`(ref-mut r (dyn Trait))`；方法值保存胖指针对与 vtable 槽号，调用时读取 `data` 并间接调用槽位，不复制 `(dyn Trait)` 所有权值，生命周期受区域 `r` 约束。对象安全方法接收者须为借用形式（§3）；按值 `Self` 接收者的 trait 不对象安全，不能用 `(dyn Trait)` 构造方法值。
- 方法值的可调用目标必须是可见且唯一解析的 impl 或对象安全 vtable 槽；缺失 impl 报 `E_TRAIT_BOUND`，歧义/冲突报 `E_IMPL_CONFLICT`/`E_TYPE_INVALID`。`unsafe` 方法或带区域参数的函数值目标按既有边界明确拒绝（`E_UNSUPPORTED` 稳定消息，如 `method values for unsafe methods are not supported in this version`；带区域目标的 `fnref`/方法值沿用既有 `E_UNSUPPORTED` 规则）。

### 4.3 效果与调用

- 构造方法值本身不调用方法、不产生方法的 IO/alloc/abort/task 效果（按值装箱的 `alloc`、对象创建的显式 `alloc` 除外）；调用 `(call.fn MV ARGS...)` 时把方法声明的效果并入调用者效果集合，缺失声明报 `E_EFFECT_MISMATCH`。
- 调用方法值按“先求值方法值，再从左到右求值剩余实参”的固定顺序；动态方法值调用经 vtable 槽间接调用，具体方法值经静态 thunk 直接调用。
- 方法值不能转成 C 函数指针、`extern_fn`、`(fnptr ...)` 或 FFI 参数；不能跨 `.anh` 公开接口导出为非函数类型（见 §6）；同一方法值重复调用只在借用接收者且共享借用时允许，线性捕获/独占借用按消费规则拒绝重复使用（`E_INIT_READ`）。

## 5. 单态化 vs 动态分派取舍

默认路径仍是**静态单态化**：调用点 `(call.trait ...)` 与带 bounds 的泛型实例化继续在编译期解析唯一 impl 并改写为具体 `anl_impl_*` 调用，不引入 vtable、胖指针或运行时查找。只有显式写 `(dyn Trait)`/`(dyn.make ...)`/`(call.dyn ...)` 或方法值时才走运行时表示。

| 维度 | 单态化静态分派（现有默认） | 显式 `(dyn Trait)` 动态分派 |
|---|---|---|
| 触发方式 | `call.trait`、bounds 实例化、具体方法值 | 显式 `(dyn Trait)` 类型/构造/调用 |
| 代码与二进制 | 每具体类型生成一份实例，可内联/常量折叠 | 一份调用点 + 每 `(Trait, Type)` vtable + thunk，运行时间接跳转 |
| 编译时间 | 实例组合多时增长 | 与具体实现数量大致线性 |
| 运行时开销 | 静态直接调用、无额外分配 | fat pointer 两字传递、一次间接调用；拥有对象需 `alloc`/`drop` |
| 所有权/移动 | 可对具体值做专门 move/copy/部分移动分析 | 具体值被擦除在 vtable 后，只能通过对象安全借用接口访问 |
| 对象安全 | 无运行时约束 | 强制 §3 对象安全子集 |
| 错误发现 | 编译期精确（`E_TRAIT_BOUND` 等） | 编译期检查对象安全/构造/签名，调用点按 vtable 槽 |
| 适用场景 | 泛型容器、算子/回调热路径、需要内联 | 异质集合、运行时选择、接口擦除且不追求内联 |

原则：

1. 编译器不得在静态求解失败时静默降级为动态分派；缺失 impl、未满足 bounds 仍报 `E_TRAIT_BOUND`，用户必须显式使用 `(dyn Trait)`。
2. 不因引入 vtable 改变 `call.trait` 现有代码生成、`.anh`（无 trait 对象时逐字节不变）或性能基线。
3. 需要跨具体类型统一存储/传递时优先考虑 `(dyn Trait)`；性能敏感路径保持单态化，并在基准与 IR 检查中确认无意外间接调用或分配。

## 6. `.anh` 契约与 ABI 版本

- **无 trait 对象/方法值模块**：无 trait 对象/方法值模块的 `.anh` 逐字节不变；仅含阶段 2–7 静态 trait/impl 的模块输出继续保持现有 `(traits ...)`/`(impls ...)` 形态，不因本设计产生任何字节变化。
- 仅当模块公开接口或实现中出现 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)` 或方法值时，`.anh` 才附加可选段（规范名冻结为 `(trait-objects ...)`，顺序固定、空白规范化、去重排序确定）：
  - 实际实现固定为 `(trait-objects (abi-version 1) (vtables (vtable TRAIT ...) ...))`；每个被擦除 trait 按名字字典序输出 vtable，按 supertrait 闭包深度优先 + 本 trait 方法声明顺序输出 `(slot INDEX TRAIT.METHOD RECEIVER (effects ...) RET DIGEST)`，`RECEIVER` 为 `shared`/`mut`/`static`，`DIGEST` 为接收者/参数类型/效果/返回类型/安全性规范化摘要的 SHA-256 前 16 位小写十六进制；不记录具体 impl 方法体、impl 符号或私有符号。
  - 可选段只在存在 trait 对象/方法值语义时出现；普通 trait 声明/绑定仍沿用现有 `(traits ...)`/`(impls ...)` 序列化，不新增字段。
  - `anh --check`、导入展开与增量构建契约比较纳入该段：vtable 槽序、对象安全结论或方法值签名变化必须触发接口变更检测与实例缓存失效；方法体变化仍被忽略。
- **ABI 版本**：引入显式 `VTABLE_ABI_VERSION = 1` 与 `(abi-version 1)`；胖指针布局（两指针）、vtable 头（`size`/`align`/`drop`）、槽序规则、thunk 调用约定与目标 ABI 绑定。任何破坏性布局/槽序变化必须递增主版本；`.anh` 读取到不支持版本时在检查阶段失败（稳定消息 `unsupported trait object ABI version N (expected 1)`，错误码 `E_FFI_ABI` 或后续版本化接口诊断），不得静默降级或错位读取；畸形/缺字段/多字段段以 `E_TYPE_INVALID [INTERFACE] malformed trait-objects section: ...` 拒绝。
- **原生 ABI / FFI**：`.anlo`/`.anl.so`/`(export c)`/`.anlbind` 继续明确拒绝公开 trait、impl、`(dyn Trait)` 与方法值的导出/导入；不把 vtable、胖指针或方法值元数据写入原生 ABI（沿用 `E_TYPE_INVALID`/`E_FFI_ABI` 拒绝消息）。
- 跨模块导入展开：`anl_imports.c` 保留 `(dyn Trait)`/`(dyn.make ...)`/`(call.dyn ...)`/`(method ...)` 的规范形式，并用被导入模块公开的 trait 对象契约校验槽序与对象安全；vtable 符号保持内部私有、确定性命名，不跨编译单元合并或导出。

## 7. 稳定诊断与错误码表

所有诊断沿用统一格式 `E_<CODE> [<RULE>] at <line>:<column>: <message>`；`--json` 含 `code`/`rule`/`file`/`line`/`column`/`message`；所有 CLI 命令在进入解释器/LLVM 前一致失败；任何拒绝都不得降级为运行时 panic/段错误。

### 7.1 当前实现拒绝路径（本规格单固定，`make traits-object-spec-test` 实跑断言）

| 触发形式 | 错误码 | 规则标签 | 稳定消息 | 退出码/行为 |
|---|---|---|---|---|
| `.anl` trait 名作参数/返回/字段/泛型实参/函数类型参数/`(const Trait ...)` 类型 | `E_UNKNOWN_NAME` | `NAME` | `unknown type TR` | 退出码 1；无 stdout、无 IR/目标文件、无崩溃 |
| `.anlir` 函数参数类型使用 trait 名 | `E_UNKNOWN_NAME` | `NAME` | `unknown type TR` | 退出码 1；同上 |
| 合法 `(dyn Trait)`（参数/返回/字段/泛型实参/函数类型参数/`(ref r (dyn Trait))`）且 trait 对象安全 | — | — | 类型检查通过；`(dyn.make ...)`/`(drop ...)` 在双后端执行 | 阶段 8B 已实现 |
| `(dyn Trait)` 中 trait 非对象安全（关联项/泛型方法/按值 Self/非对象安全 supertrait 等） | `E_TRAIT_OBJECT` | `TYPE` | `trait Trait is not object-safe: ...`（见 §7.2） | 退出码 1；无 stdout、无 IR/目标文件、无崩溃 |
| `(dyn.make TRAIT EXPR)` 结构合法但无唯一 impl | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Trait for type S` | 退出码 1；同上 |
| `(dyn.make ...)` 缺少 `alloc` 效果 | `E_EFFECT_MISMATCH` | `V11` | `operation effect is not allowed by function declaration` | 退出码 1；同上 |
| `(dyn Trait)` 出现在 `(export c)`/原生公开导出签名 | `E_TYPE_INVALID` | `TYPE` | `trait-object type is not allowed in C ABI signatures` | 退出码 1；同上 |
| 阶段 8A 历史拒绝路径（8B 已移除）：合法 `(dyn Trait)` 曾报 `unknown type dyn`；`dyn.make` 曾报 `E_UNSUPPORTED dyn.make is not supported in this version` | `E_UNKNOWN_NAME` / `E_UNSUPPORTED` | `NAME` / `TYPE` | `unknown type dyn` / `dyn.make is not supported in this version` | 仅作历史记录，不再由当前编译器产生 |
| `(fnref METHOD)` 指向 trait 方法名（无同名顶层函数） | `E_UNKNOWN_NAME` | `ANL` | `function is not visible` | 退出码 1；同上 |
| `(fnref (inst Trait TYPE METHOD))` | `E_UNKNOWN_NAME` | `NAME` | `unknown function Trait` | 退出码 1；同上 |
| `(fnref (inst METHOD TYPE))` | `E_UNKNOWN_NAME` | `NAME` | `unknown function METHOD` | 退出码 1；同上 |
| `(method RECEIVER METHOD)` / `(method TRAIT METHOD RECEIVER)` 表达式 | `E_TYPE_INVALID` | `ANL` | `unknown expression form` | 退出码 1；同上 |
| `(call (Trait.method RECEIVER))` | `E_TYPE_INVALID` | `ANL` | `call target must be a function name or (inst NAME TYPE...)` | 退出码 1；同上 |
| 泛型 trait 声明 `(trait Tr (type-params (T)) ...)` | `E_UNSUPPORTED` | `TYPE` | `generic traits are not supported in this version` | 退出码 1；同上 |
| 泛型 trait 方法或方法级 type-params | `E_UNSUPPORTED` | `TYPE` | `generic trait methods are not supported in this version` | 退出码 1；同上 |
| trait 方法级 bounds | `E_UNSUPPORTED` | `TYPE` | `trait method bounds are not supported in this version` | 退出码 1；同上 |
| GAT 空参数声明边界（见 [TRAITS_GAT.md](TRAITS_GAT.md)） | `E_TYPE_INVALID` | `TYPE` | `associated type type-params must not be empty` | 阶段 7D 语义诊断 |
| 非 trait 对象/非方法值静态 trait 与泛型正例 | — | — | 既有阶段 2–7 行为与双后端输出不受影响 | 解释器与 LLVM 原生逐行一致 |

说明：阶段 8B 已将合法 `(dyn Trait)` 与 `(dyn.make ...)` 从“结构后统一拒绝”升级为静态构造/执行路径：`(dyn Trait)` 类型参数/返回/字段/泛型实参/函数类型参数/借用视图通过检查；`(dyn.make ...)` 在单态化阶段唯一解析 impl、生成静态 vtable/thunk/drop 槽并改写为内部具体构造（`alloc` 效果必填），`(drop ...)` 调用 vtable drop 槽并释放 data；对象安全在 `(dyn Trait)` 类型位置、`dyn.make` 与 `call.dyn` 三处一致执行。阶段 8A 已将畸形 dyn 类型统一为 `E_TYPE_INVALID [TYPE] dyn type must be (dyn TRAIT)` / `dyn type takes exactly one trait in this version`，未知或不可见 trait 统一为 `E_UNKNOWN_NAME [NAME] unknown trait Trait`；阶段 8C 已实现 `(call.dyn ...)` 动态分派（不再使用 `E_UNSUPPORTED [TYPE] call.dyn is not supported in this version`），`(method ...)` 仍保持 `E_TYPE_INVALID [ANL] unknown expression form`（无接收者动态方法值仍报 `E_TRAIT_OBJECT [TYPE] dyn method value requires a receiver`）。`build` 路径对部分前端诊断经 `ANL-IMPORT` 展开包装为 `FORMAT [ANL-IMPORT] ...`（如泛型 trait 方法/方法 bounds 报 `incomplete trait/impl method signature`，`(call (Tr.get x))` 报前缀 `FORMAT [ANL-IMPORT]` 加同一消息），退出码仍为 1 且不产生目标文件；`parse`/`check`/`run`/`emit-llvm`/`native-run` 保持表中诊断。FFI/`(export c)` 拒绝文本 `trait-object type is not allowed in C ABI signatures` 在 `.anl`/`.anlir` 与检查器统一执行。

### 7.2 实现后目标契约（阶段 8A–8E 落地时生效）

| 情形 | 错误码 | 规则标签 | 稳定消息 |
|---|---|---|---|
| 未知 trait 出现在 `(dyn ...)`、`(dyn.make ...)` 或 `call.dyn` | `E_UNKNOWN_NAME` | `NAME` | `unknown trait Trait` |
| 畸形或多 trait 的 dyn 类型 | `E_TYPE_INVALID` | `TYPE` | `dyn type must be (dyn TRAIT)`；`dyn type takes exactly one trait in this version` |
| trait 名直接作为类型/值而非 `(dyn Trait)` | `E_TYPE_INVALID` / `E_UNKNOWN_NAME` | `TYPE` / `NAME` | `trait Trait is not a value type; use (dyn Trait)`（实现后；当前保持 `unknown type Trait`） |
| trait 不对象安全（泛型方法/泛型 trait/方法 bounds） | `E_TRAIT_OBJECT` | `TYPE` | `trait Trait is not object-safe: generic method foo`；`trait Trait is not object-safe: trait type parameters` |
| trait 不对象安全（关联项/GAT/关联常量） | `E_TRAIT_OBJECT` | `TYPE` | `trait Trait is not object-safe: associated type Item`；`trait Trait is not object-safe: associated const N` |
| trait 不对象安全（接收者/`Self` 位置） | `E_TRAIT_OBJECT` | `TYPE` | `trait Trait is not object-safe: method foo takes Self by value`；`trait Trait is not object-safe: method foo returns Self`；`trait Trait is not object-safe: method foo mentions Self outside receiver`；`trait Trait is not object-safe: supertrait Parent is not object-safe` |
| `(dyn.make ...)` 无唯一 impl、bounds 未满足或递归 | `E_TRAIT_BOUND` | `TYPE` | `no impl of trait Trait for type S`；`recursive impl of trait ...` |
| `call.dyn` 未知方法/实参或接收者不匹配/丢弃结果违规 | `E_UNKNOWN_NAME` / `E_TYPE_MISMATCH` / `E_TYPE_INVALID` | `NAME` / `TYPE` | `unknown trait method Trait.foo`；`call.dyn argument type mismatch`；沿用非 unit 结果丢弃/unit 当值诊断 |
| `call.dyn` 接收者形态/可变借用不匹配或实参数量/类型不匹配 | `E_TYPE_MISMATCH` | `TYPE` | `call.dyn receiver type mismatch`；`call.dyn mutable method requires a mutable trait object borrow`；`call.dyn argument count does not match trait method signature`；`call.dyn argument type mismatch` |
| `call.dyn` 缺少效果声明 / 调用 unsafe 方法缺少 unsafe 上下文 | `E_EFFECT_MISMATCH` / `E_UNSAFE_CONTEXT` | `EFFECT` / `UNSAFE` | `operation effect is not allowed by function declaration`；`call to unsafe trait method Trait.foo requires unsafe context` |
| 方法值未知 trait/方法、推断/接收者不匹配、部分应用 | `E_UNKNOWN_NAME` / `E_TYPE_INVALID` / `E_TYPE_MISMATCH` | `NAME` / `TYPE` | `unknown trait Trait`；`unknown trait method Trait.foo`；`cannot infer Self for method value; use (method (TRAIT TYPE) METHOD RECEIVER)`；`method value receiver does not match Self`；`method value takes only a receiver; partial application is not supported in this version` |
| 方法值用于非对象安全 trait/方法或裸动态未绑定形式 | `E_TRAIT_OBJECT` | `TYPE` | `trait Trait is not object-safe: method foo cannot be used as method value`；`dyn method value requires a receiver` |
| 方法值的 unsafe/区域参数目标、FFI/公开原生导出 | `E_UNSUPPORTED` / `E_TYPE_INVALID` / `E_FFI_ABI` | `TYPE` / `FFI` | `method values for unsafe methods are not supported in this version`；沿用 `fnref of a function with region parameters is not supported`；`trait-object type is not allowed in C ABI signatures` |
| 借用 trait 对象/方法值逃逸区域、贷款冲突、重复消费 | `E_REGION_ESCAPE` / `E_LOAN_OUTLIVES_REGION` / `E_LOAN_CONFLICT` / `E_INIT_READ` / `E_UNCONSUMED_VALUE` / `E_LINEAR_DROP` | 既有所有权/区域规则 | 沿用既有稳定消息与具体位置/实例链 |
| `.anh` vtable/方法值契约版本不支持或布局不一致 | `E_FFI_ABI`（或版本化接口诊断） | `FFI` / `TYPE` | `unsupported trait object ABI version N (expected 1)`；`trait object contract mismatch for Trait` |
| impl 缺少必需方法或方法签名与 trait 声明不匹配 | `E_TRAIT_METHOD` | `TYPE` | 沿用既有 `impl TRAIT TYPE is missing method NAME`；`method NAME has incompatible signature` |
| coherence/孤儿规则违背 | `E_IMPL_CONFLICT` / `E_ORPHAN_IMPL` | `TYPE` | 沿用阶段 2–7 既有稳定消息，不因 trait 对象改变 |

说明：`E_TRAIT_OBJECT` 已在阶段 8A 加入 `include/anlangc/diag.h`、`src/diag/diag.c` 与 `docs/DIAGNOSTICS.md`（含 `dyn.make` 对象安全最小负例），并由 `tests/diagnostics_catalog_smoke.py`、`tests/traits_object_syntax_smoke.py` 与阶段 8B 的 `tests/traits_object_safety_smoke.py` 固定；阶段 8D 将继续扩展方法值边界。

## 8. 非目标

以下内容明确不属于阶段 8，且不得通过静默降级、语法糖或隐式转换混入现有语义：

- **隐式动态分派**：不在静态求解失败时自动装箱为 `(dyn Trait)`；不引入 `any`/`dyn` 隐式类型转换、自动引用/解引用、`receiver.method` 语法糖或运行时方法查找。
- **多 trait 对象与高级动态类型**：不支持 `(dyn Trait1 + Trait2)` 多 trait 对象、`dyn` 向上转型、运行时 downcast/typeid、反射、RTTI 或动态 trait 切换；不支持 `(dyn Trait)` 作为泛型类型实参的内部类型擦除优化。
- **对象安全之外的高级 trait 特性**：不支持 trait 级类型参数、泛型 trait 方法、方法级 bounds/where、关联类型/关联常量/GAT 出现在 `(dyn Trait)` 中、specialization、negative impl、trait 别名、trait 派生宏、运算符重载或默认体调用非纯/unsafe/FFI。
- **方法值的闭包化扩展**：不支持单态化之外的闭包捕获（除接收者外）、部分应用/柯里化、可变参数方法值、把方法值当泛型类型实参、方法值与 C 函数指针/`extern_fn`/`fnptr` 互转；不支持共享/线程安全语义扩展（无 `Send`/`Sync` 自动 trait）。
- **跨 ABI 多态与 FFI**：不把 vtable、胖指针、方法值或对象安全元数据暴露到 C ABI、`.anlbind`、`.anlo`/`.anl.so` 公开导出或原生模块接口；不改变既有 `unsafe`/FFI 边界。
- **ABI 与标准库承诺**：不承诺跨编译单元合并 vtable/方法值 thunk、不改变无 trait 对象模块的 `.anh`/缓存格式、不要求新增标准库模块或迁移现有 `std.g*` 容器、不改变现有单态化性能基线与核心运行时指令布局（仅在阶段 8B–8C 经评审后加入必要的最小运行时辅助）。
- **其他内存模型特性**：不引入 `dyn` 对象的自动 `Drop` 语义扩展（仍显式消费/`drop`）、不引入隐式 Copy/Clone、不引入生命周期推导或区域多态新语法。

## 9. 分阶段实现计划与验收命令

核心原则：维持显式静态分派默认路径与全部既有 trait 回归；每个阶段都把动态表示、对象安全、方法值拒绝/接受边界放在进入解释器/LLVM 前检查完毕；不得弱化现有 `traits-*`、`traits_gat_spec`、文档与双后端断言；当前 `E_UNKNOWN_NAME`/`E_UNSUPPORTED` 拒绝文本只有在对应阶段全部正反例与接缝测试升级完成后才可替换。

| 阶段 | 改动文件/范围 | 内容与验收 | 验收命令 | 状态 |
|---|---|---|---|---|
| 8-0 规格与拒绝契约 | `docs/TRAITS_OBJECTS.md`、`docs/TRAITS.md`、`tests/traits_objects_spec_smoke.py`、`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`docs/AI_TOOLING.md`、`CHANGELOG.md`、`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` | 固化 `(dyn Trait)`/vtable/对象安全/方法值/单态化取舍/`.anh` ABI 版本规格、当前稳定拒绝文本与 6+ 形态实跑断言；校验文档必需章节、无禁词/临时路径、相对链接可解析与同步清单；不修改 `src/` 行为 | `make -j4 && make traits-object-spec-test && make traits-gat-spec-test && make traits-spec-test && make traits-assoc-test && make traits-const-test && make test && make sync-test && make consistency-test && make docs-drift-test` | 已完成（本切片） |
| 8A 语法、类型与诊断码 | `src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`include/anlangc/diag.h`、`src/diag/diag.c`、`docs/DIAGNOSTICS.md` | 解析/结构表示 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)`、`(method ...)`（`.anl`/`.anlir`/import 展开往返一致），新增 `E_TRAIT_OBJECT` 与畸形/未知 trait 诊断，统一 `.anlir` 的 dyn 拒绝路径为 `unknown type dyn`；结构合法但尚未实现的执行路径由结构后检查统一拒绝（`dyn.make`/`call.dyn` 明确 `E_UNSUPPORTED`，方法值保持既有拒绝文本），不改写静态分派；新增 `tests/traits_object_syntax_smoke.py`（`TRAITS_OBJECT_SYNTAX_OK`）覆盖正例往返、畸形/未知 trait 负例、`.anlir` 往返、import 展开、非 trait 泛型回归、解释器/原生双后端既有 trait 回归与 ASan/LSan | `make -j4 && make traits-object-syntax-test`（新增）、`make traits-object-spec-test`、`make traits-gat-spec-test`、`make diagnostics-catalog-test`、`make traits-spec-test`、`make sync-test` | 已完成（本切片） |
| 8B 对象安全、vtable 布局与静态构造 | `src/validate/check.c`、`src/validate/validate.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`tests/traits_object_safety_smoke.py` | 实现对象安全规则（trait 级类型参数/泛型 trait 方法/impl 方法形态、关联类型/关联常量/GAT、按值或 own `Self` 接收者、`Self` 非接收者位置、supertrait 递归闭包、默认体纯度与重复/歧义检查，稳定 `E_TRAIT_OBJECT`）；`(dyn.make ...)` 静态 impl 解析、`alloc` 效果、胖指针 `{ptr,ptr}` 与静态只读 vtable 布局/thunk/drop 槽生成（`VTABLE_ABI_VERSION = 1`、内部确定性符号 `anl_vtable_<module>__<trait>__<type>`、supertrait 闭包槽序 + 当前 trait 方法顺序）；`(drop ...)` 经 vtable drop 槽丢弃具体值后释放 data 并保证恰好一次消费；`call.dyn` 暂以明确 `E_UNSUPPORTED` 拒绝；FFI/`(export c)`/公开导出拒绝；无 trait 对象模块 IR/`.anh` 字节不变；新增 `tests/traits_object_safety_smoke.py`（`TRAITS_OBJECT_SAFETY_OK`）覆盖正反例、对象安全矩阵、vtable 布局/槽序/ABI、emit-llvm 两次 SHA-256 确定、解释器/原生 ASan/LSan 无泄漏与既有回归 | `make -j4 && make traits-object-safety-test`（新增）、`make traits-object-spec-test`、`make traits-object-syntax-test`、`make traits-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`、`make consistency-test` | 已完成（本切片） |
| 8C 动态分派解释器与 LLVM 双后端 | `src/validate/check.c`、`src/validate/validate.c`、`src/text/frontend.c`、`src/text/parser.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`tests/traits_object_dyn_smoke.py`、同步文档/Makefile/CI/check_sync/AI_TOOLING/CHANGELOG | 实现 `(call.dyn ...)` 解析为内部 `call.dyn.concrete`、vtable 槽位查表与间接调用（解释器槽表映射与 LLVM `(3 + slot) * 8` 偏移加载）、方法 thunk 接收者借用/可变借用与 owned 接收者精确消费释放、实参/返回类型与区域替换、效果合并、`unsafe` 上下文、借用对象/返回借用逃逸与贷款诊断；`(method ...)` 保持 8D 前拒绝文本；双后端逐行对拍、ASan/LSan 无泄漏、`emit-llvm` 两次 SHA-256 确定、vtable 内部符号不导出、FFI/公开导出拒绝保持；新增 `tests/traits_object_dyn_smoke.py`（输出 `TRAITS_OBJECT_DYN_OK`）覆盖正例双后端、接收者/效果/unsafe/逃逸负例诊断码、8A/8B 回归与确定性 IR | `make -j4 && make traits-object-dyn-test`（新增）、`make traits-object-spec-test`、`make traits-test`、`make traits-spec-test`、`make consistency-test`、`make sanitize` | 已完成（本切片） |
| 8D 方法值 | `src/text/frontend.c`、`src/text/parser.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`tests/traits_object_method_value_smoke.py`、同步文档/Makefile/CI/check_sync/AI_TOOLING/CHANGELOG | 实现具体类型方法值与 `(dyn Trait)` 接收者方法值的解析、接收者绑定/借用/按值捕获与线性消费、效果合并、函数类型兼容、`call.fn` 调用、unsafe/区域目标拒绝；`fnref` 既有静态函数值语义不变；解释器与 LLVM 原生双后端逐行对拍（含 ASan/LSan 无泄漏）、`emit-llvm` 两次 SHA-256 确定、无 trait 对象模块 IR/`.anh` 字节不变；新增 `tests/traits_object_method_value_smoke.py`（输出 `TRAITS_OBJECT_METHOD_VALUE_OK`）覆盖正例双后端、接收者借用/消费负例、效果与类型负例、8A–8C 回归与确定性 IR | `make -j4 && make traits-object-method-value-test`（新增）、`make traits-object-spec-test`、`make traits-object-syntax-test`、`make traits-object-safety-test`、`make traits-object-dyn-test`、`make fnvalue-test`、`make traits-test`、`make consistency-test` | 已完成（本切片） |
| 8E `.anh` 契约、ABI 版本与全量升级 | `src/text/anl_imports.c`、`src/main.c`、`src/abi/dual_abi.c`、`docs/TRAITS_OBJECTS.md`、`docs/TRAITS.md`、`docs/ANL_FORMAT.md`、`docs/FUNCTION_VALUES.md`、`docs/TARGET_ABI.md`、`docs/DIAGNOSTICS.md`、`docs/AI_TOOLING.md`、`docs/STDLIB.md` 双副本、`CHANGELOG.md`、`BACKLOG_AUDIT.md`、`tests/traits_objects_spec_smoke.py`、`tests/traits_spec_smoke.py`、`tests/language_completion_smoke.py`、`Makefile`、CI、`scripts/check_sync.py`、技能文档 | 实现 `(trait-objects ...)` 可选契约段、ABI 版本检查与缓存失效；无 trait 对象模块 `.anh` 逐字节不变；升级当前拒绝负例为语义/对象安全/方法值正反例并保留等量或更强断言；更新文档、技能、同步与诊断目录；移除对应占位拒绝文本 | `make -j4 && make traits-object-syntax-test && make traits-object-safety-test && make traits-object-dyn-test && make traits-object-method-value-test && make traits-object-spec-test && make traits-gat-spec-test && make traits-test && make traits-spec-test && make traits-default-test && make traits-generic-test && make traits-assoc-test && make traits-super-test && make traits-const-test && make test && make sync-test && make consistency-test && make docs-drift-test && make diagnostics-catalog-test` | 已完成（本切片） |

每阶段合入前都必须保证 `make test`、`make sync-test`、`make consistency-test` 与全部既有 `traits-*`、`traits-gat-spec-test` 门禁保持通过；阶段 8C/8D 验收还应包含 `make sanitize`（或等价 ASan/LSan 子集）、`emit-llvm` 两次输出哈希一致与原生二进制 ASan/LSan 无泄漏。

## 10. 风险与同步清单

### 10.1 风险

1. **多解析路径漂移**：`.anl` 前端、`.anlir` Core 解析器、导入展开器、`.anh` 序列化与检查器各自处理类型/表达式；`(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)`、`(method ...)` 必须在所有入口保持一致，否则易出现模块内通过、跨模块失败或 `.anlir` 往返不一致。缓解：共享类型/表达式规范化与同一组正反例覆盖所有入口（注意当前 `.anlir` dyn 路径为 `FORMAT [SYNTAX]`，阶段 8A 需先统一）。
2. **ABI/layout 稳定性**：胖指针两字布局、vtable 头字段顺序、槽序、thunk 调用约定、目标 ABI（Linux x86-64/Windows x64）必须版本化；任何字段/槽序变化都要升级 `VTABLE_ABI_VERSION` 与 `.anh` 契约并触发缓存失效，避免增量构建复用旧 vtable。
3. **`.anh` 字节稳定**：无条件新增段或字段会破坏无 trait 对象/普通 trait 模块的逐字节兼容；`(trait-objects ...)` 必须仅在出现动态分派/方法值语义时输出，并保持规范化顺序与确定性摘要，避免误触发 `.anh` 变更与缓存抖动。
4. **对象安全与既有 trait 特性交互**：supertrait 闭包、默认体、关联类型/关联常量/GAT、泛型方法/impl 方法交叉判定顺序会影响稳定错误码；对象安全必须在构造、类型检查和 `call.dyn` 三处一致，不能把关联项或按值 `Self` 接收者静默放入 vtable。
5. **所有权、区域与释放语义**：拥有 `(dyn Trait)` 的 `alloc`/`drop` 必须恰好一次，借用视图与方法值不得逃逸区域或隐式复制；按值接收者方法值/装箱需明确效果与 drop glue，否则解释器/原生易出现泄漏或双重释放（ASan/LSan 必须覆盖）。
6. **方法值与函数值 v1 契约冲突**：现有 `fnref` 是 Copy 静态无捕获值，方法值带接收者捕获/借用与效果；不得破坏 `tests/fnvalue_smoke.py`、`tests/cases/fnvalues_*.anl` 或 `call.fn` 语义；不能把方法值错误暴露为 C 函数指针或跨 `.anh` 导出。
7. **诊断升级协调**：现有 `tests/traits_spec_smoke.py`、`tests/traits_smoke.py`、`tests/traits_gat_spec_smoke.py`、`tests/language_completion_smoke.py` 的 gap 探针与规格门禁固定当前 `E_UNKNOWN_NAME`/`E_UNSUPPORTED` 文本；实现阶段必须同步更新预期并保留等量或更强的负例断言，不得静默删除或弱化。
8. **同步面较多**：文档、AI 工具链、技能、CI、Makefile、同步脚本与多个既有测试引用需同批更新；`E_TRAIT_OBJECT` 加入 `diag.h` 时必须同步 `docs/DIAGNOSTICS.md` 与 `diagnostics-catalog-test`，否则会导致 `sync-test`/`docs-drift-test`/`diagnostics-catalog-test` 失败。

### 10.2 同步清单

实现任一阶段时按以下清单同步（本规格单已同步文档/门禁项，不改 `src/`）：

- 编译器与接口：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`src/abi/dual_abi.c`、`include/anlangc/diag.h`/`src/diag/diag.c`（新增 `E_TRAIT_OBJECT` 时）、`runtime/`（仅必要的最小辅助）。
- 文档：`docs/TRAITS_OBJECTS.md`、`docs/TRAITS.md`、`docs/TRAITS_GAT.md`（交叉引用）、`docs/ANL_FORMAT.md`、`docs/FUNCTION_VALUES.md`、`docs/GENERICS.md`、`docs/TARGET_ABI.md`、`docs/DUAL_ABI.md`、`docs/C_FFI.md`、`docs/DIAGNOSTICS.md`、`docs/LANGUAGE_COMPLETION.md`、`docs/AI_TOOLING.md`、`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（字节一致）、`CHANGELOG.md`（父仓库与需要时的 `anlang/CHANGELOG.md`）、`BACKLOG_AUDIT.md`（BA-005 状态）；不改标准库模块列表与 MCP 模块计数，除非独立变更引入新模块。
- 测试与门禁：`tests/traits_objects_spec_smoke.py`、后续新增 `tests/traits_object_*_smoke.py`、既有 `tests/traits_spec_smoke.py`/`tests/traits_smoke.py`/`tests/traits_gat_spec_smoke.py`/`tests/language_completion_smoke.py` 的拒绝升级、`tests/fnvalue_smoke.py`、`tests/consistency.py`、`tests/docs_drift_smoke.py`、`tests/diagnostics_catalog_smoke.py`。
- 工具与流程：`Makefile`（`traits-object-spec-test` 及后续阶段目标）、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`anlang` 与 `anlang-dev` 技能文档；如调整 MCP 工具说明或标准库摘要才更新 `mcp/anlang_mcp.py`。
- 提交与验收：遵循仓库提交规范；每阶段验证解释器与 LLVM 原生双后端逐行一致、ASan/LSan 无泄漏、既有 `traits-*` 与 `make test`/`make sync-test`/`make consistency-test`/`make docs-drift-test` 全绿，不声称未运行的检查。
