# 泛型回调迭代与借用元素访问设计 v0.1

- 状态：v1 已实现（gap plan 第 12 项 12(f2b2) 第 4 部分；函数类型外层参数、`(fnref (inst ...))`、`each`/`fold` 与借用元素访问均已落地）
- 日期：2026-12-21
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项 12(f2b2) 第 4 部分
- 依赖：[编译器设计](COMPILER.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 与验证规则](CORE_IR.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[一等函数值设计](FUNCTION_VALUES.md)、[泛型、单态化与最小 trait 设计](GENERICS.md)、[标准库文档](STDLIB.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[LLVM 后端设计](LLVM_BACKEND.md)、[线程与同步原语设计](CONCURRENCY.md)
- 实现入口（已落地）：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`anlang/lib/std/gvec.anl`

本文原为设计文档，所列 12(f2b2) 第 4 部分能力已在工作树落地：函数类型外层类型参数、`(fnref (inst ...))` 单态函数值、`std.gvec` `each`/`fold`、`with-vec-ref`/`with-vec-ref-mut` 与缓冲贷款别名检查由 `tests/generics_callbacks_*.py`、`tests/gvec_each_smoke.py`、`tests/generics_borrow_smoke.py`、`tests/generics_borrow_alias_smoke.py` 覆盖。以下规格保留为冻结语义，现状描述以当前工作树源码与文档为准。

本文使用以下术语：

- **回调式迭代（callback iteration）**：把函数值作为参数传入 `std.gvec` 的泛型模板，由模板按顺序对每个元素调用该函数值，而不是由调用者在外层手写 `iter`/`iter_next` 循环。
- **作用域类型参数（scoped type parameter）**：由外层泛型声明 `(type-params (T...))` 绑定、并允许出现在该声明内部函数值类型 `(fn ...)` 中的类型参数；它不是函数值类型自身声明的全称量词。
- **单态函数值（monomorphic function value）**：编译期把函数类型中的类型参数替换为闭合具体类型后得到的普通函数值，类型仍是现有 `(fn (params T...) (ret T) (effects E...))`。
- **显式实例化函数引用**：提案新增的 `(fnref (inst NAME TYPE...))`，指向某个泛型函数的确定单态实例；结果仍是普通函数值。
- **借用元素访问（borrowed element access）**：在不消费 `Vec<T>`、不释放其缓冲的前提下，通过 `(ref REGION (Vec T))` / `(ref-mut REGION (Vec T))` 或元素引用 `(ref REGION T)` / `(ref-mut REGION T)` 访问元素。
- **缓冲贷款（buffer loan）**：验证器为“元素引用指向 `Vec` 底层 `bytes` 缓冲”登记的逻辑贷款；它约束别名字节句柄的修改/释放与 `Vec` 的消费，生命周期结束后所有派生元素引用同时失效。

## 1. 背景与需求

### 1.1 需求来源

本设计对应 `Antruly/AnLang` 议题 #2（工具链与标准库缺口）与议题 #4（语言表面能力）中的 GAP_PLAN 第 12 项，是 `docs/GENERICS.md` 第 3 行状态所记“剩余 12(f2b2) 工作”的收尾设计：

- 第 2a 部分已经交付 `std.gvec` 只读迭代器 API（`Iter<T>`/`IterStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`，见 `docs/GENERICS.md:584`）；
- 第 1 部分、第 3 部分分别交付 `std.gpair` 与 `std.gres`；
- `docs/GENERICS.md:586` 与 `docs/GENERICS.md:657` 仍列出“`std.gvec` 的 `each`/回调式迭代、借用/引用（`(ref ...)`）元素访问与后续通用容器”为待实现项。

### 1.2 已有迭代器为何不够

当前 `std.gvec` 已能用 `iter` + `iter_next` + `iter_free` 完成只读遍历（`tests/gvec_smoke.py` 已覆盖），但仍有三个具体缺口：

1. **缺少可传入的泛型回调**：`each` 或 `fold` 需要把“对单个元素做什么”作为函数值传入。当前 `docs/GENERICS.md` §3.5 明文规定函数类型 `(fn ...)` 内不能出现类型参数（`docs/GENERICS.md:352`，源码三处拒绝点见 §2.1），并且 `(fnref (inst F T...))` 被明确拒绝为“generic function cannot be used as a function value”（`docs/GENERICS.md:424`）。因此用户无法写 `each<T>` 模板的 `f (fn (params T) (ret unit) (effects))` 参数，也无法引用泛型回调函数的单态实例。
2. **缺少借用访问**：`Vec<T>` 是非 Copy 线性结构体，现有 `len`/`capacity`/`get_or`/`push`/`pop`/`set`/`clear`/`free`/`iter` 全部按值消费 `Vec<T>`（`anlang/lib/std/gvec.anl:42-45`、`:285-551`）；想在多次读写下保留同一个向量，只能复制裸露句柄调用 `*_h` 辅助函数，或反复构造新的 `Vec` 值。没有“借用一个 `Vec` 并取得元素引用”的 API。
3. **缺少区域的元素引用**：函数值类型不能携带区域（`docs/FUNCTION_VALUES.md:50`），因此不能把返回 `(ref ... T)` 的借用访问器包装成回调；元素引用必须由独立访问器或作用域形式表达，并接入现有借用/区域验证器。

### 1.3 明确的非目标

以下内容不在本设计或 12(f2b2) 第 4 部分范围内：

- **闭包与捕获环境**：函数值不携带环境指针；不实现捕获局部变量的函数值、逃逸闭包与闭包生命周期/释放规则（沿用 `docs/FUNCTION_VALUES.md:27`、`:608`、`:611` 的 v1 非目标）。
- **方法语法与部分应用**：不引入 `v.each(...)` 或接收者绑定方法值，继续使用显式 `(call F ...)`、`(call (inst F T...) ...)`、`(fnref ...)` 与 `(call.fn ...)`。
- **动态分派、trait 对象、虚表与 trait 约束**：不变更现有 `(bounds ...)`/`trait`/`impl` 保留语法（仍报 `E_UNSUPPORTED`，`docs/GENERICS.md:349`），不引入字典传递、运行时类型标签或 `any`/`dyn`。
- **效果多态**：函数类型的效果集合仍作为精确集合参与类型相等（`docs/FUNCTION_VALUES.md:48`、`:254-257`）；不新增效果变量或效果上下界。
- **高阶类型、类型推断与隐式实例化**：继续要求显式 `(inst ...)`；不推断类型实参。
- **函数值与 C ABI / FFI 函数指针互通**：`(fn ...)` 与 `(fnptr ...)`/`(extern_fn ...)` 继续严格隔离（`docs/FUNCTION_VALUES.md:442-464`）。
- **函数类型中的区域参数**：函数值类型仍不包含 `(ref r T)` 中的区域约束，也不支持高阶 rank-2 函数类型。
- **修改既有 `std.gvec` 的 27 个导出签名/行为、修改旧容器或改变模块计数（保持 51）**。

## 2. 现状（带源码事实与行号）

### 2.1 函数类型中的类型参数当前被拒绝

`docs/GENERICS.md` §3.5（`docs/GENERICS.md:342-355`）把以下规则列为 12(b) 固定行为：

- `docs/GENERICS.md:352`：`(fn ...)` 函数类型中的类型参数 → `E_TYPE_INVALID`。
- `docs/GENERICS.md:424`：`(fnref (inst F T))` 与把泛型函数转成函数值均报 `E_TYPE_INVALID`；泛型函数与函数值组合留待后续阶段。

当前工作树三处执行点完全一致地传递 `forbid_type_params=true` / `forbid_params=true`：

| 位置 | 事实 | 行号 |
|---|---|---|
| `src/text/parser.c` | `validate_type_flags` 在 `forbid_type_params` 时以 `E_TYPE_INVALID [TYPE]` 报错 `type parameter %.*s is not allowed in function types` | `src/text/parser.c:406-410`；`(fn ...)` 分支 `src/text/parser.c:505-566` |
| `src/text/frontend.c` | `validate_type_expr_flags` 同一消息；`(fn ...)` 分支对 params/ret 传 `true` | `src/text/frontend.c:392-396`；`src/text/frontend.c:492-541` |
| `src/validate/check.c` | `check_template_type` 在 `forbid_params` 时同一消息；`(fn ...)` 分支对参数与返回类型传 `true` | `src/validate/check.c:1046-1050`；`src/validate/check.c:1126-1160` |

同时 `(fnref ...)` 的解析、降级、结构检查与单态化四处都把 `(inst ...)` 当成错误：

- Core 文本解析：`src/text/parser.c:1343-1360`（`generic function cannot be used as a function value`）；
- `.anl` 降级：`src/text/frontend.c:7353-7375`；
- 类型/语义检查：`src/validate/check.c:2938-2976`（其中 `check_fnref` 对 `(fnref (inst ...))`、泛型函数名、带 `(regions ...)` 或 `(safety unsafe)` 的目标分别报 `E_TYPE_INVALID`/`E_UNSUPPORTED`）；
- 模板检查与单态化：`src/validate/check.c:1274-1278`、`src/validate/check.c:10361-10374`。

既有负例测试 `tests/generics_syntax_smoke.py:130-133`、`tests/cases/generics_bad_inst_fnref.anl`、`tests/cases/generics_bad_generic_fnref.anl` 固定了这些诊断文本。

### 2.2 一等函数值 v1 契约与当前实现

`docs/FUNCTION_VALUES.md` 定义了函数值表面：

- 类型语法 `fn-type := (fn (params TYPE...) (ret TYPE) (effects EFFECT...))`（`docs/FUNCTION_VALUES.md:40`）；效果集合属于类型且精确相等（`:48`）；可嵌套（`:49`）；**函数类型不包含区域参数、区域约束、`safety` 或 `export c` 标记**（`:50`）。
- v1 唯一构造形式是 `函数值 ::= (fnref NAME)`（`:22`）；不携带环境、不捕获局部变量（`:26`）；不支持闭包、方法值、部分应用、函数值作为泛型参数（`:27`）。
- `(fnref NAME)` 目标须是本模块或导入可见的非 `(private)` 函数（`:228`）；对带 `(regions ...)` 或 `(safety unsafe)` 的 Core 函数取引用报 `E_UNSUPPORTED`（`:230`）；函数值是 Copy、无所有权/释放/区域约束（`:31`、`:227`）；`(call.fn FVAL ARG...)` 静态检查参数数量、类型与效果并集（`:240-257`）。
- 非目标：闭包与捕获环境（`:608`）、函数值存入动态容器（`:610`）、trait 与泛型函数值（`:611`）、与 C 函数指针互通（`:612`）；因为无闭包，C 回调包装层不能携带捕获环境（`:462`）。

现状说明：`docs/FUNCTION_VALUES.md` 已同步标注 v1 已实现；`fnref`/`call.fn` 的源码入口与测试（`tests/fnvalue_smoke.py`）以及本设计的回调/借用测试均已落地。本设计继续遵循该文档冻结的类型、效果与安全边界，不回退或放宽任何函数值规则。

### 2.3 `std.gvec` 当前 API、布局与所有权

`anlang/lib/std/gvec.anl` 共 551 行；文件头注释在 `:57-58` 明确写着 `each/callbacks, borrow/ref element accessors and further containers are intentionally left for later 12(f2b)`，`:60` 写着“Every function that touches bytes declares `(effects alloc)`”。

类型（`anlang/lib/std/gvec.anl:62-84`）：

- `Vec<T>`：`buf i64`、`len u64`、`cap u64`；
- `Pop<T>`：`vec (Vec T)`、`value T`；
- `Iter<T>`：`buf i64`、`len u64`、`cap u64`、`idx u64`；
- `IterStep<T>`：`done bool`、`value T`、`iter (Iter T)`。

布局与元素访问（`:1-31` 注释、`:101-186`）：

- 16 字节小端头部：`cap@0`、`len@8`，元素区从偏移 16 开始，元素 `idx` 位于 `16 + idx * (sizeof T)`；
- `(sizeof T)` 在单态化后折叠，支持步长 1/4/8（`u8`/`u32`/`u64`，`supported` `:101-108`）；`load_elem` `:150-169` 与 `store_elem` `:171-186` 按 `(sizeof T)` 分支复用 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le`；不支持步长由 `valid<T>`（`:111-130`）拒绝，`new<T>`（`:198`）返回全零无效哨兵。

27 个现有导出（全部位于 `anlang/lib/std/gvec.anl`）：`max_cap`（`:86`）、`initial_cap`（`:91`）、`header_len`（`:96`）、`supported`（`:101`）、`valid`（`:111`）、`grow`（`:132`）、`load_elem`（`:150`）、`store_elem`（`:171`）、`invalid`（`:188`）、`new`（`:198`）、`len_h`（`:225`）、`capacity_h`（`:234`）、`get_or_h`（`:243`）、`pop_h`（`:255`）、`set_h`（`:271`）、`len`（`:285`）、`capacity`（`:293`）、`get_or`（`:301`）、`push`（`:309`）、`pop`（`:342`）、`set`（`:397`）、`clear`（`:422`）、`free`（`:446`）、`iter`（`:455`）、`iter_next`（`:480`）、`iter_remaining`（`:518`）、`iter_free`（`:538`）。

所有权与效果规则（`:42-60`、`:285-551`）：

- `Vec<T>`、`Pop<T>`、`Iter<T>`、`IterStep<T>` 都是非 Copy 线性结构体；按值接收 `(Vec T)`/`(Iter T)` 的函数消费实参，每个线性值恰好移动或丢弃一次；`Iter`/`IterStep` 被 `iter_next` 消费并返回新迭代器，`iter_free` 释放缓冲句柄一次；
- 所有触碰 `bytes` 的函数声明 `(effects alloc)`；纯辅助 `max_cap`/`initial_cap`/`header_len`/`supported`/`invalid` 声明 `(effects)`；
- `iter<T>(v (Vec T)) -> (Iter T)` 校验后包装同一 `buf`/`len`/`cap`、`idx = 0`，无效向量返回全零 `Iter` 且不释放；`iter_next<T>(it (Iter T), fallback T) -> (IterStep T)` 有效且未耗尽时返回 `done=false`/元素/`idx+1` 新迭代器，无效或耗尽时返回 `done=true`/`fallback` 且原迭代器不变；`iter_remaining` 只读返回剩余数或 0；`iter_free` 有效时释放一次返回 `true`，无效返回 `false`。
- `Vec` 字段与头部不一致时 `push`/`pop`/`set`/`clear`/`iter` 按无效处理；`get_or`/`pop`/`set_h` 使用显式 `fallback T`/`bool` 哨兵。

### 2.4 单态化、`.anh` 模板与实例缓存现状

- 单态化在 `check_program_impl` 内、具体 Core 检查/验证之前执行；模板提取与按需展开实现在 `src/validate/check.c:8618` 起，入口为 `gen_monomorphize_module`（`src/validate/check.c:11008`）；类型/指令/调用重写与模板生成分别位于 `gen_rewrite_type`（`:9966`）、`gen_rewrite_call_inst`（`:10166`）、`gen_rewrite_op`（`:10293`）、`gen_rewrite_instr`（`:10444`）、`gen_rewrite_fn`（`:10543`）、`gen_request_function`（`:10662`）。
- 实例符号由 `gen_make_symbol` 生成：函数实例前缀 `anl_mono_`、类型实例前缀 `anl_mono_t_`，后接编码后的模块 ID、`__`、编码后的名字、`__`、实参个数及每个规范化类型实参的编码；区域参数形状追加 `__r...`（`src/validate/check.c:9481-9500`，规范见 `docs/GENERICS.md:476-486`）。
- `.anh` 模板段仅对公开泛型声明输出，规范发射器为 `anh_emit_template_type_canonical`/`anh_emit_template_fn_canonical`（`src/main.c:2359`、`:2400`），由 `anh_generate`（`src/main.c:2873-2915`）按声明顺序输出并在 `anh_collect_actual`（`src/main.c:3027`）校验；非泛型模块不输出 `(templates ...)` 且逐字节不变（`docs/GENERICS.md:488-508`）。
- 实例缓存键 `build_instance_key`（`src/main.c:1204-1237`）固定包含 `cache_format`、`version`、`mode`、`abi`、`cpu`、`clang_path`、`clang_stat`、`template_codegen`（模板规范文本 SHA-256，`build_template_codegen_hash` `src/main.c:1184-1202`）、每个 `type_arg` 与 `region_shape`；manifest 写出 `build_manifest_buf`（`src/main.c:1565`）按实例符号字典序排序（`docs/GENERICS.md:510-540`）。
- 现有跨模块导入重写与 `.anh` 校验在 `src/text/anl_imports.c` 与 `src/main.c`；模板段缺失诊断固定为 `E_TYPE_INVALID [INTERFACE] generic template for ... is missing from interface`（`docs/GENERICS.md:507`）。

### 2.5 借用、区域与字节缓冲现状

- `.anl` 源函数签名当前只接受可选注记/`(type-params ...)` 后紧接 `(params ...) (ret ...) (effects ...)`（`src/text/frontend.c:7922-7930`），不能书写 Core 的 `(regions r)`/`(outlives ...)`；`ANL_FORMAT.md:240-244` 规定源码通过 `with-borrow`/`with-borrow-mut` 自动管理 `frame` 区域和贷款。
- `with-borrow`/`with-borrow-mut` 在 `src/text/frontend.c:3200-3236` 降级为 `(borrow.shared !lN frame $x)`/`(borrow.mut ...)`，引用类型是 `(ref frame T)`/`(ref-mut frame T)`，BODY 结束后生成 `loan.end`；`with-index`/`with-index-mut`（`src/text/frontend.c:3630-3678`）通过 `index.checked.shared/mut` 在成功分支绑定 `(ref frame ELEM)`/`(ref-mut frame ELEM)`、失败分支计算 FALLBACK。
- `deref` 当前只允许 Copy 值（`src/text/frontend.c:3328-3337`），但 Core 位置投影支持 `(field (deref $q) F)` 形式（`tests/cases/smoke.anlir:17`）。
- 验证器贷款与区域规则：`borrow.shared`/`borrow.mut`/`reborrow.*`/`shared.borrow` 与 `loan.end` 在 `src/validate/validate.c:2557-2643`；`check_return_region` 在 `src/validate/validate.c:1483-1502` 对帧/动态区域返回报 `E_REGION_ESCAPE [V8]`；引用在贷款结束后使用报 `E_LOAN_AFTER_END [V6]`（`:2618`）；贷款结束时仍有派生引用存活报 `E_LOAN_END_LIVE_REF [V6]`（`:2628-2639`）。`docs/VALIDATOR.md:127-129` 规定了 borrow/reborrow 转移，`docs/VALIDATOR.md:192` 规定帧来源逃逸；`docs/CORE_IR.md:40-54` 规定区域模型，`:202-216` 规定借用指令。
- 函数类型不含区域（`docs/FUNCTION_VALUES.md:50`）；`docs/GENERICS.md:571` 明确把返回 `(ref ...)` 的借用 API 留待借用规则评审，`docs/GENERICS.md:665` 记录其与区域逃逸/缓存键的交互风险。
- `bytes` 缓冲原语是值句柄模型（`docs/STDLIB.md:274`）；现有原语只有安全读写/复制以及 `bytes.data_addr(h)` 返回原始 `u64` 地址（需 `unsafe` + `ptr.from_u64` 才能转指针），**没有**从字节偏移直接产生安全 Core 引用 `(ref r T)` 并登记贷款的原语；`std.gvec` 现有实现亦无 `unsafe`/`ptr.*`。

## 3. 方案比较

### 3.1 候选方案

- **方案 A：无回调的索引/折叠辅助**。在 `std.gvec` 增加类似 `each_h`/`fold_<op>` 的纯值辅助：例如只提供 `len`/`get_or_h`/`set_h` 循环组合，或增加固定操作（求和等）的 `fold` 辅助；不引入函数值，由调用者用 `iter`/`iter_next` 或句柄辅助函数自己循环。也可以把 `iter_next` 包装成单个递归模板 `fold`，但“对每个元素做什么”仍无法参数化，只能按固定操作复制代码。
- **方案 B：用户侧 `iter`/`iter_next` 循环（当前已可用）**。调用者写 `iter`、反复 `iter_next` 检查 `done`、处理 `fallback`、最后 `iter_free`。零编译器改动，`tests/gvec_smoke.py` 已覆盖。
- **方案 C：允许作用域类型参数出现在函数类型中 + 单态化函数引用 `(fnref (inst NAME TYPE...))`**。保持函数值 v1 的无捕获、静态引用语义；泛型模板中的函数类型可以提及外层 `type-params`，实例化后变成普通具体函数类型；`(fnref (inst F T...))` 在单态化阶段解析为具体实例符号 `anl_mono_...`，再交给现有函数值管线。`std.gvec` 的 `each`/`fold` 用纯回调参数实现；借用访问通过显式区域参数与作用域形式实现，不经过函数值。
- **方案 D：闭包与捕获环境**。函数值携带环境指针/额外分配，支持 `(lambda ...)` 或捕获局部变量；需要环境布局、捕获分析、闭包转换、所有权/释放（Copy vs Linear 闭包）、逃逸与区域规则、FFI 回调桥接、DWARF 与缓存键扩展。本阶段明确延后。

### 3.2 多维度比较

| 维度 | 方案 A（无回调辅助） | 方案 B（用户侧 iter 循环） | 方案 C（作用域类型参数 + 单态 fnref） | 方案 D（闭包） |
|---|---|---|---|---|
| 语法 | 固定名称辅助，无法表达任意逐元素操作 | 现有 `iter`/`iter_next`/`iter_free`，循环样本较多 | `each<T>(v, fallback, (fnref NAME))`、`(fnref (inst G T...))`；与现有 `(call (inst ...))`、`(call.fn ...)` 一致 | 需要新 `(lambda ...)` 或捕获语法与闭包类型/环境表示 |
| 类型与单态化 | 与现有泛型模板一致，但无类型级回调参数 | 不需要新规则 | 函数类型内允许外层绑定类型参数；显式 `(inst ...)` 保持；实例为普通具体 `(fn ...)` | 需要闭包类型、捕获类型推断与跨泛型/接口的环境表示 |
| Core 降级 | 纯 AnLang 模板 | 纯 AnLang 模板 | 单态化把 `T` 代入函数类型，把 `fnref (inst ...)` 重写为 `(fnref anl_mono_...)`，Core 无新函数值语义 | 需要闭包构造/调用新指令或环境参数 ABI |
| 解释器 vs LLVM | 已有 | 已有 | 复用现有 `fnref`/`call.indirect` 与实例生成；两后端一致、无需新值表示（实例函数名可直接解析） | 双后端都需闭包布局、分配与释放；DWARF/缓存额外字段 |
| 所有权/效果 | 容易保持 `Vec` 线性所有权，但无回调 | 显式消费/释放；效果由调用者声明 | 函数值 Copy 无释放义务；效果仍精确集合；`each`/`fold` 仅接受纯回调，效果不足报错明确 | 闭包可能捕获 Linear/Copy 值，需捕获所有权、drop 与效果组合 |
| 区域/借用 | 不涉及元素引用 | 不涉及元素引用 | 函数类型仍不含区域；回调只接收按值元素，不携带借用；借用访问独立设计 | 闭包捕获引用会引入新的区域逃逸/生命周期组合 |
| 诊断 | 模板现有诊断 | 无新诊断 | 复用 `E_TYPE_INVALID`/`E_TYPE_MISMATCH`/`E_EFFECT_MISMATCH` 与实例上下文；需保留旧 `fnref` 负例消息 | 需大量新诊断与消息 |
| 迁移风险 | 低，但 API 无法满足 `each` 目标 | 零 | 中等：改三处函数类型检查、fnref 解析/单态化、模板校验；非泛型路径可保持逐字节不变 | 高：语言、运行时、ABI、接口与缓存全面变化 |
| 实现成本 | 低但功能缺口仍在 | 零 | 中等且可分阶段（4a–4d）；复用现有函数值与单态化设施 | 高，超出本项范围 |

### 3.3 推荐

**推荐方案 C**，并保留方案 B 作为有副作用回调的既有用户侧路径：

- 函数值仍然只是静态函数引用，不引入闭包/环境指针；新增规则只允许**外层泛型声明的类型参数出现在函数类型中**，以及 `(fnref (inst NAME TYPE...))` 表示单态实例；这两项是现有泛型单态化与函数值机制的正面组合，不需要新的运行时表示。
- 由 v1 当前无效果多态，`std.gvec` 的回调参数必须以具体效果集合声明；本设计选择**纯回调 `(effects)`**（`each`/`fold` 自身声明 `(effects alloc)`），并明确有 I/O 或分配需求的循环继续使用 `iter`/`iter_next`，直到阶段 2 的 trait/效果扩展或独立效果多态设计。
- 借用/引用元素访问不通过函数值回调传递（函数类型不含区域），而是通过带区域参数的显式访问器与作用域形式实现；实现边界是新增最小 Core 引用原语并扩展验证器贷款规则（见 §4.5）。
- 方案 D 的闭包继续作为独立设计项，不在本阶段引入。

## 4. 推荐设计的精确规格

### 4.1 语法扩展

#### 4.1.1 函数类型中的外层类型参数

不新增函数类型语法形式，仍为：

```text
fn-type := (fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

新规则只有绑定/作用域一条：

- 在带 `(type-params (T...))` 的泛型声明（函数或类型内的函数字段/枚举载荷）中，`TYPE` 出现在 `(fn (params TYPE...) (ret TYPE) (effects ...))` 内部时，可以引用外层绑定的类型参数 `T`；该引用在模板结构检查中被接受，在单态化时按外层声明替换为闭合具体类型。
- 函数类型**自身**不声明类型参数：`(fn (type-params (T)) ...)` 不是合法形态，报 `E_TYPE_INVALID`（消息 `function types cannot declare type parameters`）；不支持 rank-2/高阶多态。
- 仍然禁止原始指针类型出现在函数类型参数/返回中（既有诊断保留：`raw pointer types are not allowed in function types`，`src/text/parser.c`、`src/text/frontend.c:510/523`），也继续禁止 C ABI/`export c`/extern 签名中的函数类型与泛型 `(export c)`。
- 具名具体函数类型保持精确匹配规则：参数个数、顺序、类型与效果集合必须相同（`docs/FUNCTION_VALUES.md:48`、`:252-257`）。单态化后函数类型不再含任何类型参数；具体 Core 检查器/验证器/后端不得见到残余类型参数（若出现报 `E_TYPE_INVALID`）。

示例模板（已实现语法）：

```text
(fn each
  (type-params (T))
  (params
    (v (Vec T))
    (fallback T)
    (f (fn (params T) (ret unit) (effects))))
  (ret unit)
  (effects alloc)
  ...)
```

定义完成后，外层实例化 `(call (inst each u64) v fb (fnref cb))` 的单态函数类型中 `T` 全部替换为 `u64`，回调参数类型成为现有普通类型 `(fn (params u64) (ret unit) (effects))`。

#### 4.1.2 显式实例化函数引用

```text
fnref-expr ::= (fnref NAME)
             | (fnref (inst NAME TYPE...))
```

规则：

- `NAME` 必须是泛型函数模板（本模块或导入后可见的非 `(private)` 函数）；`TYPE...` 个数必须等于 `(type-params ...)` 元数。
- 类型实参在模板上下文中可引用外层绑定的类型参数（如模板体内 `(fnref (inst helper T))`），单态化替换后必须是**闭合类型**；否则报 `E_TYPE_INVALID`（`type argument contains unbound type parameter U`，沿用 `docs/GENERICS.md:622`）。
- 结果类型是目标泛型函数签名把 `TYPE...` 替换后的普通函数类型 `(fn (params ...) (ret ...) (effects ...))`；对带 `(regions ...)` 或 `(safety unsafe)` 的目标取引用仍报 `E_UNSUPPORTED`（沿用 `docs/FUNCTION_VALUES.md:230`、`src/validate/check.c:2968-2976` 的消息）。
- 仍然禁止：对非泛型函数写 `(inst ...)`（`E_TYPE_INVALID`，`function f is not generic`）；把裸泛型函数名写成 `(fnref f)`（保留 `E_TYPE_INVALID`，`generic function f cannot be used as a function value`；建议消息追加提示改为 `; use (fnref (inst f T...))`，但必须同步更新负例预期，默认 4a 保持原文本）；`(inst ...)` 出现在 `let`/参数/返回/字段/`make`/`(call.fn (inst ...))` 等非 `(call ...)`/非 `(fnref ...)` 目标位置（`E_TYPE_INVALID`）。
- 函数值仍只能通过 `(fnref ...)` 构造、是 Copy、无释放义务、不能 `const`/`cast`/`cmp`/`print`/`drop`、不能存入 `vec`/`bytes` 等动态容器（`docs/FUNCTION_VALUES.md:227-234`、`:610`）。
- 跨模块使用：`(fnref (inst M.F T...))` 与模块限定/选择性导入别名按与 `(call (inst M.F T...))` 相同规则重写（`src/text/anl_imports.c`）；被导入模板缺失仍报既有 `E_TYPE_INVALID [INTERFACE]` 诊断。

示例（已实现语法）：

```text
(fn apply_cb
  (type-params (T))
  (params (x T) (f (fn (params T) (ret T) (effects))))
  (ret T)
  (effects)
  (return (call.fn f x)))

(fn id_generic
  (type-params (T))
  (params (x T))
  (ret T)
  (effects)
  (return x))

(let r (call (inst apply_cb u64) (const u64 5)
          (fnref (inst id_generic u64))))
```

### 4.2 类型、效果、所有权与诊断规则

- **类型检查**：模板结构检查只在 `(fn ...)` 内接受**已绑定**的外层类型参数；未绑定原子仍按既有规则报 `E_UNKNOWN_NAME`/`E_TYPE_INVALID`；具体实例中函数类型不再含类型参数。函数类型嵌套（返回函数值、回调参数本身是函数值）逐层替换并保持结构。
- **效果**：函数类型中的效果集合仍精确比较；没有纯函数到带效果函数类型的隐式提升（`docs/FUNCTION_VALUES.md:254-257`）。`(call.fn f args...)` 要求 `f` 的签名效果并集不超出调用者声明，否则 `E_EFFECT_MISMATCH [V11]`；调用者声明集合包含被调效果时合法。`each`/`fold` 自身需要 `alloc`，但被调用的纯回调效果为空集，包含关系成立（`{} ⊆ {alloc}`），无需效果多态。
- **所有权**：函数值是 Copy（无 `drop` 义务）；`(fnref (inst ...))` 创建无副作用、无效果；回调参数类型中的 `T` 在实例化后按具体类型决定 Copy/线性；`std.gvec` 本阶段支持步长 1/4/8 的数值 Copy 元素（`u8`/`u32`/`u64`）；若未来以线性结构体实例化，模板实例化后的检查会按现有 Copy/move 规则报告错误（不得在结构检查阶段假设 `T` 是 Copy，见 `docs/GENERICS.md:422`）。
- **函数值不参与区域/借用**：函数类型不含区域；`(fnref (inst ...))` 结果不含区域，不参与贷款；带区域参数的目标函数仍不能取引用。

### 4.3 单态化策略、实例命名、`.anh` 与缓存

1. **实例化位置**：继续在 `check_program_impl` 内、具体 Core 检查前由 `gen_monomorphize_module` 完成（`src/validate/check.c:11008`）。
2. **模板体重写**：`gen_rewrite_type`（`src/validate/check.c:9966`）遇到 `(fn (params ...) (ret ...) (effects ...))` 时递归重写参数与返回类型，把外层替换表 `subst` 应用到 `T`；这是放开 §2.1 三处拒绝后的唯一新增类型重写分支。
3. **`fnref (inst ...)` 重写**：`gen_rewrite_op`/`gen_rewrite_instr`（`src/validate/check.c:10293`、`:10444`）识别 `(let %t (fnref (inst NAME ARGS...)))`：
   - 解析 `NAME` 到函数模板（支持导入/限定名）；校验实参元数；
   - 用当前 `subst` 重写每个 `ARGS`，要求结果闭合（不得含未绑定类型参数）且合法（类型应用/元数由现有 `gen_rewrite_type` 校验）；
   - 调用现有 `gen_request_function`（`src/validate/check.c:10662`）产生或复用实例，得到实例符号 `SYMBOL`（普通 `anl_mono_...` 函数名）；
   - 输出 `(let %t (fnref SYMBOL))`，结果类型由实例化后的函数签名构造（替换 `T` 后的普通 `(fn ...)`）。
4. **闭包收集**：根扫描与实例体扫描必须把 `(fnref (inst ...))` 视为与 `(call (inst ...))` 同级的实例请求边，包括**非模板根函数**中直接写的 `(fnref (inst std.gvec.each u64))` 等；按 FIFO 发现、按规范化符号排序发射（`docs/GENERICS.md:467-471`、`:536-538`）。仅通过 `fnref` 可达的泛型函数也会生成实例定义；未使用模板不产生实例。
5. **终止性与预算**：`fnref (inst ...)` 请求沿用 `docs/GENERICS.md:440-445` 的闭合性、实参元组结构大小严格递减、深度 32、单模块唯一实例数 1024 规则（`src/validate/check.c:9659-9780`）；循环请求报 `E_TYPE_INVALID`（`infinite generic instantiation: ...`），超限报 `E_UNSUPPORTED`（`generic instantiation depth limit (32) exceeded` / `generic instance limit (1024) exceeded`）。诊断上下文仍为 `in instance <显示名> (from <父实例> -> ...): ...`。
6. **符号命名**：不为函数值新增符号类别；`(fnref (inst F T...))` 指向与 `(call (inst F T...))` 完全相同的实例符号。按 `docs/GENERICS.md:479-484` 编码，例如 `std.gvec` 的 `each<u64>` 实例符号为 `anl_mono_8_std_2Egvec__4_each__1_3_u64`（模块 ID 长度 8，`std_2Egvec`；类型实参 `3_u64`）；带 `(regions r)` 的借用访问器实例末尾追加区域形状 `__r...`。若同一实例同时被直接调用与 `fnref` 引用，只生成一份定义，后端按 `docs/FUNCTION_VALUES.md:419` 对取地址实例抑制 `alwaysinline`。
7. **`.anh` 模板**：公开泛型模板现在可能在签名或模板体中出现 `(fn ... T ...)` 与 `(fnref (inst ...))`；`anh_emit_template_fn_canonical`（`src/main.c:2400-2471`）按现有 S 表达式规范化写出，`anh_collect_actual`（`src/main.c:3027-3090`）与模板结构检查接受作用域内类型参数。**不改变 `(anh 1)` 格式版本**：不使用回调模板的 `.anh` 输出逐字节不变；旧编译器读取含类型参数函数类型的模板会以现有 `E_TYPE_INVALID` 明确失败，不会静默误读；模板差异仍归入 `template function` 类别（最多 10 条差异）。
8. **实例缓存**：复用 `build_instance_key`（`src/main.c:1204-1237`）全部字段，不新增字段、不改 `cache_format` 标识。`fnref` 请求得到的实例与 `call (inst ...)` 请求的同一实例键相同；`template_codegen` 哈希自然包含模板中函数类型内的 `T` 与 `fnref (inst ...)` 文本；`region_shape` 继续覆盖 `(regions r)` 模板。manifest（`src/main.c:1565`）多出新实例行并按符号字典序排序；`.anlcache` 仅因实例列表变化而变化；非泛型构建不创建 manifest、指纹逐字节不变。
9. **双后端**：单态化后的 Core 只含具体 `(fn ...)`、`(fnref SYMBOL)` 与 `(call.fn ...)`；解释器（`src/eval/eval.c:4253-4291`）按函数表/实例符号解析，LLVM 后端（`src/backend/llvm.c:1776-1794`、`scan_fnrefs` `src/backend/llvm.c:228-248`）取 `@SYMBOL` 地址并按精确签名间接调用，两边使用同一具体 Core 与实例符号；`--debug` 的 `DISubprogram` 继续用可读展示名 `std.gvec.each<u64>`，`linkageName` 保留 `anl_mono_...`，模板行映射沿用 12(e3)（`docs/GENERICS.md:402-405`）。

### 4.4 `std.gvec` 的 `each`/`fold` API 规格

因为 v1 无闭包且效果精确匹配，`each`/`fold` 的回调必须是**无捕获、纯效果**的静态函数引用；需要 I/O、打印或分配的循环继续使用现有 `iter`/`iter_next` 用户侧循环。两个新函数均为 `std.gvec` 模块内纯 AnLang 模板，不新增模块（模块计数保持 51），不新增 C 原语或 `unsafe`/`ptr.*`，不改动现有 27 个导出。

#### 4.4.1 `each<T>`

```text
(fn each
  (type-params (T))
  (params
    (v (Vec T))
    (fallback T)
    (f (fn (params T) (ret unit) (effects))))
  (ret unit)
  (effects alloc))
```

语义与所有权：

- 消费 `v`（其为线性 `Vec<T>`）、`fallback`（按 T 的所有权规则）与函数值 `f`；函数值 `f` 是 Copy，无释放义务，调用多次不产生 drop。callback 签名必须精确等于 `(fn (params T) (ret unit) (effects))`；传入带 `io`/`alloc`/`abort`/`task` 效果的函数值报 `E_TYPE_MISMATCH`，因为效果集合精确比较。
- 先按现有 `valid<T>` 规则校验向量（`buf` 有效、`bytes.len(h) == 16 + cap*sizeof T`、`1 <= cap <= 1048576`、`len <= cap`，且 `supported<T>` 为真，即 `sizeof T ∈ {1,4,8}`）。
- **有效空向量**（`len == 0`）：不调用 `f`；释放底层 `bytes` 句柄一次并返回 `unit`；`fallback` 按 T 的规则消费（本阶段支持的步长类型为数值 Copy，无释放副作用）。
- **有效非空向量**：按 `idx = 0 .. len-1` 升序逐个经 `load_elem<T>` 读取 `16 + idx*sizeof T` 处元素 `x`（`fallback` 作为 `load_elem` 的缺省值，Copy 特化下每步复制），执行一次 `(call.fn f x)`；`x` 的所有权转移给回调参数，回调返回值 `unit` 被消费/忽略；不改变缓冲内容；遍历完成后释放 `bytes` 句柄恰好一次并返回 `unit`。回调为纯函数，因此不存在中途 `abort` 跳过释放的路径。
- **无效向量**（包括全零哨兵、头部/字段不一致、`buf <= 0`、`supported<T>` 为假）：不调用 `f`、不读取元素、不释放句柄（与 `iter` 对无效向量返回全零 `Iter` 且不释放、`iter_free` 返回 `false` 的既有约定一致）；`fallback` 仍被消费/丢弃一次；返回 `unit`。
- 不支持步长（如 `u16`）走上述无效路径的哨兵语义（`supported<T>` 为 false 时 `valid<T>` 为 false）；非数值或无法通过模板体 `cast`/`load_elem` 实例化检查的 `T` 在实例化阶段按现有具体 Core 检查报 `E_TYPE_INVALID`/`E_TYPE_MISMATCH`（不得在模板结构检查阶段假设 `T` 的运算能力）。
- `[effects]`：声明 `(effects alloc)`（调用 `valid<T>`/`load_elem<T>`/`bytes.free` 及纯回调的花费均在 `alloc` 内）；不要求 `io` 或 `unsafe`。`each` 会消耗并释放有效向量的缓冲，调用后不得继续使用原 `Vec` 句柄；若需保留向量或带副作用遍历，使用既有 `iter`/`iter_next`/`iter_free` 或值 API。

#### 4.4.2 `fold<T, U>`（累加器变体）

```text
(fn fold
  (type-params (T U))
  (params
    (v (Vec T))
    (init U)
    (fallback T)
    (f (fn (params U T) (ret U) (effects))))
  (ret U)
  (effects alloc))
```

- 消费 `v`、`init`、`fallback` 与 Copy 函数值 `f`；回调必须是纯效果，精确类型 `(fn (params U T) (ret U) (effects))`。
- 向量校验与缓冲释放规则同 `each<T>`：有效时在遍历结束后释放缓冲恰好一次；无效时不调用回调、不释放缓冲；空向量不调用回调。
- 有效向量按 `idx` 升序：令 `acc = init`，对每个元素 `x` 执行 `acc = (call.fn f acc x)`（回调消费 `acc` 与 `x`，返回新的 `U`；若 `U` 为 Copy 特化为复制，若 `U` 为线性类型则每步所有权从旧 `acc` 移入回调并返回新 `acc`，最终返回最后 `acc` 或初始 `init`）；不使用 `acc` 的可变全局状态（无闭包/全局变量）。
- 无效向量返回 `init` 原值（与 `get_or`/`pop` 的 fallback 哨兵风格一致；`fallback T` 不被用于构造返回值，仅按 T 规则消费/丢弃一次）。有效空向量返回 `init` 并释放有效缓冲一次。
- 回调权限：`f` 为纯函数，不能执行 `io`/`alloc`/`abort`/`task` 操作；`fold` 本身声明 `(effects alloc)`。若未来引入效果多态或 trait 约束，可增加带效果回调的变体而不破坏本 API。

示例（`fold` 用法）：

```text
(fn add_step
  (params (acc u64) (x u64))
  (ret u64)
  (effects)
  (return (add acc x)))

(fn main
  (params)
  (ret u32)
  (effects alloc)
  (let v0 (call (inst new u64)))
  (let v1 (call (inst push u64) v0 (const u64 6)))
  (let v2 (call (inst push u64) v1 (const u64 7)))
  (let total
    (call (inst fold u64 u64) v2 (const u64 0) (const u64 0)
      (fnref add_step)))
  (return (cast wrap u32 total)))
```

### 4.5 借用/引用元素访问器

#### 4.5.1 `.anl` 区域参数与访问器签名

为让 `std.gvec` 在 `.anl` 中书写与 Core 一致的区域签名，4e 阶段（4e-1 已实现）在 `.anl` 函数签名中允许可选的 `(regions r...)`（以及可选的单个 `(outlives r1 r2)`）子句，位置与 Core 规范化模板一致：在可选 `(type-params ...)`/`(bounds ...)`/`(where ...)` 之后、`(params ...)` 之前（`src/main.c:2400-2460` 的 `anh_emit_template_fn_canonical` 已支持该顺序）；不写 `(regions ...)` 的既有函数行为保持不变（无新诊断、无代码生成变化）。区域名必须是标识符、不得重复、不得为保留名 `frame`/`static`；它们绑定到该函数签名/函数体类型中的 `(ref r T)`/`(ref-mut r T)`/`(slice ...)` 区域位置，未声明区域仍由现有 `region_name_known` 规则报 `E_UNKNOWN_NAME` `"unknown region"`（`src/validate/check.c:543-560`）。`.anl` 跨模块调用带 `(regions ...)` 的模板时，前端把形式区域映射到实参引用的实际区域并据此替换返回类型中的区域；`.anh` 规范模板输出、`anh --check`、跨模块导入、实例缓存键的 `region_shape` 与 DWARF 均保留 `(regions r)`/`(outlives r1 r2)` 子句。

在 `std.gvec` 新增两个借用访问器（纯 AnLang 模板，模板体通过 4.5.4 的最小原语访问缓冲，4e-1 已实现）：

```text
(fn get_ref
  (type-params (T))
  (regions r)
  (params (v (ref r (Vec T))) (idx u64))
  (ret (result (ref r T)))
  (effects alloc))

(fn get_mut
  (type-params (T))
  (regions r)
  (params (v (ref-mut r (Vec T))) (idx u64))
  (ret (result (ref-mut r T)))
  (effects alloc))
```

- 参数 `v` 是对调用者 `Vec<T>` 的共享/独占引用，调用者保留 `Vec<T>` 的所有权；访问器不消费 `v`（引用是 Copy；`ref-mut` 在调用后仍由调用者持有/重新借出）、不分配、不扩容、不释放缓冲。
- 返回使用现有内建结果类型 `(result T)`：成功为 `ok` 携带指向元素的 `(ref r T)`/`(ref-mut r T)`；无效向量（哨兵、伪造句柄、头部/字段不一致、`supported<T>` 为假）或 `idx >= len` 返回 `err` 结果，不创建引用、不登记新贷款、不修改缓冲。**不引入伪造的 fallback 引用参数**：引用不能像 `u8`/`u64` 那样凭空构造缺省值；需要按值 fallback 的调用者继续使用现有 `get_or`/`get_or_h`。
- 元素引用只在 `v` 的贷款有效期内可访问；`(ref r T)` 与输入 `(ref r (Vec T))` 共享区域 `r`（`get_mut` 对应 `ref-mut`），因此结果区域由调用点把形式区域 `r` 映射为实际区域（例如 `with-borrow` 产生的 `frame`，见 `src/validate/check.c:2610-2690` 的区域替换）。若在函数返回时返回帧区域的元素引用，报 `E_REGION_ESCAPE [V8]`（`src/validate/validate.c:1493`）。
- 效果：两个访问器均声明 `(effects alloc)`（复用 `valid<T>`/字节读写原语需要 `alloc`；读取仍按 `std.gvec` 既定约定声明 `alloc`，不因只读而省略，见 `anlang/lib/std/gvec.anl:60` 与 `docs/STDLIB.md:403`）。不要求 `unsafe`。
- 支持的元素类型沿用现有 `u8`/`u32`/`u64`（步长 1/4/8、数值 Copy）；`get_ref`/`get_mut` 只读/写 1/4/8 字节元素，不创建对非支持步长/线性类型的引用（实例化阶段对非数值 `T` 报既有 `E_TYPE_INVALID`/`E_TYPE_MISMATCH`；`supported<T>` 为假时返回 `err`）。

#### 4.5.2 作用域形式（`.anl` 便利语法）

为了在 `.anl` 中像 `with-index`（`src/text/frontend.c:3630-3678`）一样安全地消费 `result` 并限定引用作用域，4e-1 实现两个对称的作用域表达式（冻结语法，含对称的 `FALLBACK`）：

```text
(with-vec-ref V IDX (R) BODY FALLBACK)
(with-vec-ref-mut V IDX (R) BODY FALLBACK)
```

- `V` 必须是局部变量或参数位置（与 `with-borrow`/`with-index` 一致），其类型为 `Vec<T>`；`IDX` 为 `u64` 表达式；`(R)` 是单个绑定原子 `R`（解析器也接受与 `with-index` 一致的裸原子 `R` 写法）。
- 共享形式通过 `borrow.shared !l frame $V` 创建 `(ref frame (Vec T))` 并调用 `(inst get_ref T)`；成功分支把结果 `ok` 中的 `(ref frame T)` 绑定为 `R` 求值 `BODY`；失败分支（无效向量、步长不支持或 `idx >= len`）用 `result.take-err` 消费错误值后求值 `FALLBACK`，此时 `R` 不在作用域内；两个分支类型必须相同（否则报既有的分支类型不一致诊断，消息前缀 `with-vec-ref` / `with-vec-ref-mut`）。不会因越界中止，总是走 `FALLBACK`。两条路径汇合后自动 `loan.end !l`；若仍有派生元素引用存活报 `E_LOAN_END_LIVE_REF [V6]`（`src/validate/validate.c:2632-2638`）。
- 可变形式对 `V` 建立 `borrow.mut` 独占贷款并调用 `(inst get_mut T)`；成功时绑定 `(ref-mut frame T)` 给 `BODY`，失败时同样求值 `FALLBACK`；`FALLBACK` 与 `BODY` 类型必须相同，汇合后 `loan.end !l`。冻结决策：不再提供单独的 `bool` 哨兵形态；`get_mut`/`get_ref` 的 `result` 返回保持不变。
- 作用域形式不改变 `get_ref`/`get_mut` 的函数签名；用户也可在 Core 级直接调用两函数并显式消费 `result`。

#### 4.5.3 借用/区域/生命周期与别名规则

- **谁拥有 Vec**：调用者保留 `Vec<T>` 的所有权。`with-borrow`/`with-borrow-mut` 在调用者当前帧对 `$V` 建立共享或独占贷款（`src/text/frontend.c:3213`），`get_ref`/`get_mut` 只借用缓冲；`iter` 则不同：`iter` 消费 `Vec<T>` 并返回持有同一 `bytes` 句柄的 `Iter<T>`，由 `iter_free` 释放，不与元素引用并存（存在活动贷款时移动/消费 `$V` 会被 `E_LOAN_CONFLICT [V5]` 拒绝）。`each`/`fold` 同样消费并释放缓冲，不能与元素引用同时使用。
- **共享访问**：`ref r (Vec T)` 允许多个共享借用与只读访问；`get_ref` 返回的 `(ref r T)` 是 Copy，可按现有 `ref` 规则复制，但不能通过它写入；对共享引用元素的写尝试按现有 `write`/`deref` 规则报 `E_TYPE_MISMATCH`/`E_TYPE_INVALID`。
- **独占访问**：`ref-mut r (Vec T)` 是独占租借；在它存活期间对 `V` 的任何重叠读取、写入、移动、再次借用（包括 `push`/`pop`/`set`/`clear`/`free`/`iter`/`each`/`fold` 或 `get_ref`）均被 V5/V6 规则拒绝（`E_LOAN_CONFLICT`）；`get_mut` 返回的 `(ref-mut r T)` 不可复制（`docs/CORE_IR.md:202-216`），写入通过 `(write R VALUE)` 或既有 store 规则完成，写操作同步反映到缓冲元素（布局仍为 `16 + idx*sizeof T`，写入影响 `bytes` 缓冲与头部字段不变）。父独占引用在子借用期间暂停使用，子贷款结束后恢复（沿用 `reborrow.mut` 规则）。
- **缓冲贷款与句柄别名**：`Vec<T>` 的 `buf` 是公开的 `i64` 字段，现有 API 也允许复制句柄调用 `*_h` 辅助（`anlang/lib/std/gvec.anl:42-45`）。为避免“元素引用存活期间通过复制的 `buf` 句柄调用 `bytes.store_*`/`reserve`/`set_len`/`free` 或 `set_h`/`pop_h` 使引用悬空”，4e 在验证器中增加**缓冲贷款**规则：
  1. `bytes.borrow_elem.shared`/`mut` 成功产生元素引用时，为源缓冲登记共享/独占缓冲贷款，贷款键继承自源 `Vec` 位置/句柄来源，并与调用者 `with-borrow` 的贷款关联（源位置贷款结束时缓冲贷款必须结束）；验证器同时把从该 `Vec`/引用/`buf` 字段复制或派生的 `i64` 句柄值标记为同一缓冲来源（保守传播：经过局部/临时复制、字段读取、函数实参传递的可别名句柄继承来源；控制流合并时来源取并集；无法证明不相交时保守视为可别名）。
  2. 存在共享缓冲贷款时，对该缓冲来源的任何写入/扩容/截断/释放（`bytes.set_*`、`bytes.store_*`、`bytes.reserve`、`bytes.set_len`、`bytes.free`、`bytes.append*`、`bytes.copy_*`、`bytes.xor_pattern*`、`bytes.truncate`、`set_h`/`pop_h`、消费 `Vec` 的 `push`/`pop`/`set`/`clear`/`free`/`iter`/`each`/`fold`）报 `E_LOAN_CONFLICT [V5]`（消息形态如 `cannot mutate buffer while a borrowed element reference is live`）；存在独占缓冲贷款时上述操作一律拒绝，且读取只能经该独占引用。
  3. 贷款结束（`loan.end` 或作用域退出）时若仍有存活的元素引用报 `E_LOAN_END_LIVE_REF [V6]`（`loan ends while a derived reference is still live`）；贷款结束后继续使用派生引用报 `E_LOAN_AFTER_END [V6]`（`reference used after its loan ended or on a non-active path`）。
  4. 若句柄来源无法静态追踪（例如被传入未知调用、存入任意聚合后返回、与外部/`unsafe` 句柄混合或经整数转换），在存在缓冲贷款时创建新元素引用或对可别名句柄执行写入/释放一律保守拒绝（`E_LOAN_CONFLICT`/`E_UNSUPPORTED`），不能静默放行；`unsafe` 边界不因该规则获得豁免，源码不得把元素引用转成原始指针/整数或反向转换。
  5. **4e-2 实现冻结**：验证器在每条指令的流敏感状态中维护 `i64` 句柄来源格（`FRESH` = 本函数内 `bytes.new`/`bytes.new_from_raw` 产生；`ALIAS(key)` = 来自 `Vec`/`Iter` 的 `buf` 字段投影（键为源位置或 `@ref:` 引用键，无法归因时为通配别名）、经局部/临时 `copy`/`move`/`store` 或结构体字段读出的可别名句柄；`UNKNOWN` = 函数参数、非新鲜调用结果、整数转换及 `FRESH` 与 `ALIAS`/`UNKNOWN` 的控制流合并结果）。`bytes.borrow_elem.*` 贷款与对 `Vec`/`Iter` 位置的 `borrow.*` 贷款都标记为缓冲贷款，`loan.end` 在状态中撤销其活跃性；贷款结束后同名别名句柄恢复可写/可释放。存在共享缓冲贷款时，对匹配 `ALIAS(key)` 的写入/扩容/截断/释放/`take_string`、`set_h`/`pop_h` 以及消费 `Vec` 的操作报 `E_LOAN_CONFLICT [V5]`，只读操作（`bytes.len`/`capacity`/`get_u8`/`load_*`/`as_string`/`to_string`/`slice_to_string*`/`data_addr`）放行；存在独占缓冲贷款时上述写入操作一律拒绝，且对匹配 `ALIAS(key)` 的只读访问也报 `E_LOAN_CONFLICT [V5]`（`cannot read alias handle while an exclusive element reference is live`）。`UNKNOWN` 句柄在任一活动缓冲贷款下的写入/释放保守拒绝（`cannot mutate buffer while a borrowed element reference is live`），其只读访问放行（无法证明来源时只拒绝破坏性操作）。`FRESH` 句柄（包括在贷款作用域内新分配并释放的独立缓冲）始终允许。
  6. **跨调用处理（4e-2 实现）**：验证器对具体 Core 函数递归计算“函数体（传递地）是否包含写入/扩容/释放 `bytes` 句柄的操作”摘要（`std.gvec` 的 `len_h`/`capacity_h`/`get_or_h`/`iter_remaining`/`valid`/`load_elem` 等只读辅助摘要为否，`set_h`/`pop_h`/`set`/`push`/`pop`/`clear`/`free`/`iter_free`/`each`/`fold` 等为是）。存在活动缓冲贷款时，向摘要为“可能写入”的被调函数传递匹配 `ALIAS(key)` 或 `UNKNOWN` 的 `i64` 实参报 `E_LOAN_CONFLICT [V5]`（`cannot mutate alias handle while a borrowed element reference is live` / `cannot mutate buffer while a borrowed element reference is live`）；向只读被调函数传递 `ALIAS(key)` 在共享贷款下允许、在独占贷款下拒绝；`UNKNOWN` 实参到只读辅助允许；缺失摘要的外部/间接/函数指针调用保守视为可能写入。被调函数体内部无活动缓冲贷款，因此既有函数（无缓冲贷款）不产生任何新诊断。
- **与 `iter` 的关系**：`iter` 不返回 `(ref ...)`，它消费 `Vec` 取得缓冲句柄所有权并只在 `Iter` 中保存 `buf/len/cap/idx`；`iter_next` 按值复制元素，不产生指向缓冲的引用，因此不登记缓冲贷款。若调用者先持有元素引用，再试图移动/消费 `Vec` 建立 `iter`，被 V5 贷款冲突拒绝；若先调用 `iter`，原 `Vec` 已被消费，也就不存在同时借用的 `Vec` 局部。
- **逃逸规则**：元素引用与任何其它引用一样不得离开其区域；返回 `(ref frame T)`/`(ref-mut frame T)` 报 `E_REGION_ESCAPE [V8]`（`src/validate/validate.c:1493`）；把元素引用存入返回的结构体字段/枚举载荷、写入更长存续存储或在动态区域关闭后使用，分别沿用现有 `E_REGION_ESCAPE`/`E_LOAN_END_LIVE_REF`/`E_REGION_*` 规则（参见 `tests/cases/generics_interp_region_escape.anl` 与 `tests/generics_interp.py:223`）。函数类型不能携带区域，因此不能把“收元素引用”的回调传给 `each`/`fold`；借用遍历使用显式 `with-vec-ref` 循环或值 API。
- **4e-2 状态（已完成）**：上述“缓冲贷款与句柄别名”规则（规则 1-6）已由 4e-2 在验证器中实现：缓冲贷款表、`FRESH`/`ALIAS(key)`/`UNKNOWN` 句柄来源传播（局部/临时 `copy`/`move`/`store`、`buf` 字段与聚合字段投影、控制流合并）、`bytes.*` 读写/释放区分与独占读取拒绝、`loan.end` 作用域恢复、函数级写入摘要与保守调用边界（含复制句柄调用 `set_h`/`pop_h`）。4e-1 原有的位置贷款、区域与元素引用生命周期规则保持不变。

#### 4.5.4 实现边界：最小 Core 原语与双后端

现有 `bytes.*` 原语没有“由句柄+偏移产生安全 `(ref r T)`”的操作；`bytes.data_addr` 返回 `u64` 且需 `unsafe`/`ptr.*`（`docs/STDLIB.md:274`），不能作为安全元素引用使用。这是 12(f2b2) 第 4 部分的**不可避免边界**（遵循 `docs/GENERICS.md:547`、`:593` 的最小原语审计原则），4e 新增两个仅在单态化后出现于具体 Core、模板阶段保留类型操作数的内建原语（4e-1 已实现）：

```text
(bytes.borrow_elem.shared T REGION !LOAN SRC INDEX)
(bytes.borrow_elem.mut    T REGION !LOAN SRC INDEX)
```

语义（已实现）：

- `T` 在模板中可以是外层类型参数，单态化后为具体类型；`SRC` 为 `(ref REGION (Vec T))`（共享）或 `(ref-mut REGION (Vec T))`（独占）的 `%TEMP` 或 `$local` 位置（必须与 `REGION` 一致、共享/独占种类匹配，且内部具名结构体具有 `buf i64`、`len u64`、`cap u64` 字段）；`INDEX` 为 `u64` 临时值；`!LOAN` 为该函数内唯一的贷款 ID。
- 结果类型为 `(result (ref REGION T))` / `(result (ref-mut REGION T))`；`T` 在具体检查阶段必须是 `u8`/`u32`/`u64`（其他类型/线性类型按既有 `E_TYPE_INVALID` 拒绝）。运行时按 `valid<T>` 等价约束检查（句柄 `> 0`、步长 1/4/8、`bytes` 长度恰为 `16 + cap*sizeof T`、`1 <= cap <= 1048576`、头部 `cap`/`len` 与 `Vec` 字段一致）且 `idx < len`；失败返回 `err`（不创建引用、不映射地址、不登记运行时贷款）；成功返回 `ok` 引用，指向元素偏移 `16 + idx*sizeof T`，贷款激活且区域绑定到 `REGION`。原语不需要 `unsafe`、不分配、不修改缓冲、声明 `(effects alloc)`（缺 `alloc` 报 `E_EFFECT_MISMATCH`）。
- `.anl` 表面形式为 `(bytes.borrow_elem.shared SRC INDEX)` / `(bytes.borrow_elem.mut SRC INDEX)`：从 `SRC` 的 `(ref r (Vec T))`/`(ref-mut r (Vec T))` 类型推导 `T` 与区域并生成新的贷款 ID，降级到上面的 Core 形式；`std.gvec` 的 `get_ref`/`get_mut` 即通过该形式实现。
- **解释器**：沿用 `bytes.data_addr` 把有效 `bytes` 缓冲映射进模拟地址空间的做法，把元素引用表示为指向该缓冲的模拟内存引用（元素读写在 `deref`/`copy`/`write`/`move` 时直接同步底层缓冲字节），因此 `write` 立即对 `get_or_h` 与 `bytes.load_*` 可见；无效/越界路径返回 `err` 且不映射地址。
- **LLVM 后端**：按 `Vec` 句柄头布局解析数据指针，经内部 helper `@anl_bytes_borrow_elem` 校验后生成 `getelementptr i8` 元素 `ptr`；结果复用现有 `(result T)` 的 `{ i1, T }` 表示（`{ i1, ptr }`），访问宽度按单态化 `T` 取 1/4/8 字节并保持自然对齐；不向语言层暴露原始指针类型。无 `bytes.borrow_elem` 的程序不发射该 helper，非泛型 LLVM IR 字节不变。
- **验证器（4e-1/4e-2）**：按贷款创建指令登记 `bytes.borrow_elem.*` 的贷款、区域与来源键（从 `SRC` 引用的贷款继承父贷款/键或登记 `@ref:` 键），激活贷款并传播结果/`result.take-ok`/引用复制/返回同区域引用的调用结果中的贷款来源，使 `loan.end`、`E_LOAN_END_LIVE_REF`、`E_LOAN_AFTER_END`、`E_LOAN_CONFLICT` 与 `E_REGION_ESCAPE` 覆盖元素引用；形式区域参数中的贷款允许在函数返回时保持活跃（调用方贷款结束负责生命周期）。4e-2 在同一验证器中实现缓冲贷款表与 `i64` 句柄来源格（`FRESH`/`ALIAS(key)`/`UNKNOWN`），在流敏感状态中随局部/临时复制、字段投影与控制流合并传播；共享贷款下拒绝别名字柄的 `bytes.set_*`/`store_*`/`reserve`/`set_len`/`truncate`/`free`/`append*`/`copy_*`/`xor_pattern*`/`take_string`、`append_raw`/`copy_to_raw` 与消费 `Vec` 操作，独占贷款下同时拒绝别名只读访问，未知来源在任一贷款下拒绝写入/释放，`FRESH` 新缓冲保持允许；`loan.end` 撤销贷款活跃性后别名恢复可写/可释放。函数级“可能写缓冲”摘要（跨单态化具体实例传递递归计算）配合保守调用边界拒绝向会修改句柄的被调函数传递别名/未知 `i64` 实参，同时允许只读辅助；不新增诊断枚举与 C 运行时/后端改动。

### 4.6 与现有 27 个 `std.gvec` 导出的关系

`each`、`fold`、`get_ref`、`get_mut` 以及可选作用域形式都是**追加**；现有 27 个函数的名称、参数顺序、返回类型、效果声明、哨兵/fallback 行为、结构体字段布局和缓冲内存模型保持不变（`anlang/lib/std/gvec.anl:1-60`、`docs/STDLIB.md:403`）。不新增模块，模块总数保持 51。

## 5. 诊断与错误码

不新增 `include/anlangc/diag.h:6-42` 中的诊断枚举；所有新负例复用现有错误码，并保持原有消息模板与确定性排序（`docs/GENERICS.md:613-635` 的要求）。

| 类别 | 触发情形 | 错误码 | 示例消息形态 |
|---|---|---|---|
| 函数类型自身声明类型参数 | `(fn (type-params (T)) ...)` | `E_TYPE_INVALID` | `function types cannot declare type parameters` |
| 函数类型引用未绑定类型参数 | 非泛型声明/外部函数类型中的 `T` | `E_UNKNOWN_NAME` 或 `E_TYPE_INVALID`（沿用现有类型位置规则） | `unknown type T` / `type argument contains unbound type parameter U` |
| `fnref` 实例元数/目标错误 | `(fnref (inst f))`、`(fnref (inst f u64 u32))`、未知目标 | `E_TYPE_MISMATCH` / `E_UNKNOWN_NAME` | `function f expects 1 type argument, got 0`；`unknown function nope` |
| `fnref` 对非泛型函数 | `(fn f ...)` 上写 `(fnref (inst f u64))` | `E_TYPE_INVALID` | `function f is not generic`（沿用 `tests/generics_syntax_smoke.py:127`） |
| 裸泛型函数取引用 | `(fnref f)` 且 `f` 有类型参数 | `E_TYPE_INVALID` | `generic function f cannot be used as a function value`（保留既有负例子串；4a 先不改文本，若 4b 追加提示需同步测试预期） |
| `inst` 出现在非法位置 | `let`/参数/返回/字段/`call.fn` 目标等 | `E_TYPE_INVALID` | `(inst ...) is only allowed as a call target`（函数值场景扩展为 `... only allowed as a call target or fnref target`） |
| 函数值目标受限 | `(fnref (inst F T))` 指向带 `(regions ...)` 或 `(safety unsafe)` 的函数 | `E_UNSUPPORTED` | `fnref of an unsafe function is not supported`；`fnref of a function with region parameters is not supported`（`src/validate/check.c:2968-2976`） |
| 回调签名不匹配 | `each`/`fold` 实参效果、参数类型或返回类型不符；`(call.fn ...)` 实参数量/类型不符 | `E_TYPE_MISMATCH` | `function value signature mismatch: expected (fn (params u64) (ret unit) (effects)), got (fn (params u64) (ret unit) (effects io))` |
| 效果不足 | 调用需要 `io`/`task` 等效果的函数而声明未包含 | `E_EFFECT_MISMATCH` | `indirect call requires effect io not allowed by function declaration (effects alloc)`（`docs/FUNCTION_VALUES.md:279` 格式） |
| 实例化错误 | 模板体内对 `T` 的操作/所有权规则在具体实例失败（如非数值 `T`、线性 `T` 的 move/copy） | `E_TYPE_INVALID` / `E_TYPE_MISMATCH` / `E_PARTIAL_MOVE` 等（实例上下文） | `in instance std.gvec.each<u16> (from ...): ...` 后接原有诊断 |
| 实例化不终止/预算 | `fnref (inst ...)` 递归请求不递减、深度/实例数超限 | `E_TYPE_INVALID` / `E_UNSUPPORTED` | `infinite generic instantiation: f<u64> -> ...`；`generic instantiation depth limit (32) exceeded` |
| 借用区域逃逸 | 返回 `(ref frame T)`/`(ref-mut frame T)` 或存入逃逸存储 | `E_REGION_ESCAPE` | `reference to frame or dynamic region escapes by return`（`src/validate/validate.c:1493-1494`） |
| 贷款冲突 | 借用期间消费/修改 `Vec`、通过别名句柄写入/释放缓冲、独占借用期间重叠访问 | `E_LOAN_CONFLICT` | `cannot mutate buffer while a borrowed element reference is live`；`cannot move a place with an active loan` |
| 贷款结束/生命周期 | BODY/作用域结束仍有派生元素引用存活，或结束后继续使用 | `E_LOAN_END_LIVE_REF` / `E_LOAN_AFTER_END` | `loan ends while a derived reference is still live`；`reference used after its loan ended or on a non-active path`（`src/validate/validate.c:2618-2638`） |
| 无效/越界借用访问 | 向量无效、头部字段不一致、步长不支持或 `idx >= len` | 运行时 `err` 结果（无编译诊断）；若直接把错误结果 `ok` 载荷当引用使用按类型错误处理 | `get_ref` 返回 `(result ...)` 的 `err`；不写入/不释放/不登记贷款 |
| 写入共享引用 | 通过 `(ref r T)` 执行 `write`/store | `E_TYPE_MISMATCH` / `E_TYPE_INVALID` | 沿用现有 `write requires a mutable reference` |
| 非法位置/FFI | 函数类型/函数值出现在 `(export c)`、extern/C 绑定或 `(call.fnptr ...)` | `E_TYPE_INVALID` / `E_FFI_ABI` | 沿用 `docs/FUNCTION_VALUES.md:260-266` 现有机制 |
| 被拒绝的闭包/动态分派语法 | 若引入 `(lambda ...)`/捕获语法或运行时 trait 语法 | `E_UNSUPPORTED` / `E_TYPE_INVALID` | 保持未定义语法或在检查期报 `closures are not supported in this version` 等稳定消息（本阶段不新增语法） |

诊断质量要求（沿用 `docs/GENERICS.md:631-635` 与 `docs/FUNCTION_VALUES.md:271-285`）：

- 实例内错误必须带实例展示名与实例化链前缀（如 `in instance std.gvec.each<u64> (from example.main:12): ...`），并映射回模板源位置；
- 函数类型不匹配时完整打印规范化函数类型（参数、返回、效果集合）；
- 同一根因的级联错误合并/抑制，诊断按源位置、模板位置、错误码确定性排序；不得在诊断中输出内部索引或宿主地址；
- `--json` 包含 code/rule/file/line/column/message（`docs/ANL_FORMAT.md:28`）。

## 6. 分阶段实施计划

总约束（沿用 `docs/GENERICS.md:639`）：每个阶段都必须说明解释器与原生后端行为；不得削弱、删除或放宽既有检查与测试；优先纯 AnLang，只有在不可避免处修改 C 并逐项审计；**任何阶段都不得改变模块计数（保持 51）**，不修改既有 `std.gvec` 27 个导出行为，不改变非泛型代码生成字节，不弱化 `unsafe`/所有权/效果/区域边界。以下新测试脚本名为提案，落地时需同步 `Makefile`、CI 与 `docs/AI_TOOLING.md` 测试列表。

### 6.1 阶段 12(f2b2)-4a：语言规则与语法/结构检查

- **范围**：放开三处函数类型检查，允许模板内 `(fn ...)` 引用外层绑定的类型参数；扩展 `(fnref (inst NAME TYPE...))` 的解析/降级/结构检查（仍不执行单态化）；新增正/负例 fixture，错误码与消息符合 §5；保留现有 `tests/generics_syntax_smoke.py` 负例通过。
- **非目标**：不实现 `(fnref (inst ...))` 的单态化/执行、不实现 `each`/`fold`、不新增 `std.gvec` API、不实现界面/缓存变化、不实现借用原语。
- **可能改动文件**：`src/text/parser.c`（`validate_type_flags` 函数类型分支、Core `fnref` 解析 `:1343-1360`）、`src/text/frontend.c`（`validate_type_expr_flags` `:492-541`、`fnref` 降级 `:7353-7375`、函数签名解析需让模板内类型参数类型通过）、`src/validate/check.c`（`check_template_type` 函数类型分支 `:1126-1193`、`check_template_instruction` 的 `fnref` `:1274-1278`、`check_fnref` 允许 `(inst ...)` 仅经结构检查）、新增 `tests/cases/generics_callback_positive.anl`/`generics_callback_core_positive.anlir` 与 `tests/cases/generics_bad_callback_*.anl/.anlir`、新增 `tests/generics_callbacks_syntax.py`、`Makefile` 目标 `generics-callbacks-syntax-test`、CI 步骤；文档后续同步 `docs/ANL_FORMAT.md`/`docs/CORE_TEXT.md`/`docs/GENERICS.md`（本设计文档当前不修改它们正文）。
- **验收命令**：`make -j4`；`make generics-syntax-test`；`make generics-callbacks-syntax-test`；`make generics-check-test`；`make test`；`make consistency-test`；`make sync-test`（51 模块）；`make sanitize`。**不得改变**：非泛型语法/诊断、既有 `tests/generics_syntax_smoke.py` 与 `tests/cases/generics_bad_*.anl` 断言、无 `(fn ...)` 的模板输出、模块计数。

### 6.2 阶段 12(f2b2)-4b：单态函数值实例化与解释器支持（已完成）

- **范围**：在 `gen_rewrite_type`/`gen_rewrite_op`/`gen_rewrite_instr`/实例闭包扫描中把 `(fn ... T ...)` 替换为具体函数类型，把 `(fnref (inst NAME ARGS...))` 重写为 `(fnref SYMBOL)` 并调用 `gen_request_function`；覆盖模板内与具体根函数内请求、嵌套类型实参、终止性/预算、跨模块导入重写的解释器路径；解释器 `fnref`/`call.indirect` 直接解析实例符号；新增解释器 parity/执行用例与 `.stdout` 期望；保持 `emit-llvm` 错误路径/具体 Core 不泄漏模板形式（本阶段原生仍消费同一具体 Core，不要求新增后端特性）。
- **非目标**：不实现 LLVM 专用 DWARF/`.anh`/缓存新字段验证（4c）、不实现 `each`/`fold`（4d）、不实现借用访问器与缓冲原语（4e）、不改效果系统。
- **可能改动文件**：`src/validate/check.c`（`gen_rewrite_type` `:9966`、`gen_rewrite_op` `:10293`、`gen_rewrite_instr` `:10444`、`gen_rewrite_fn` `:10543`、`gen_request_function` `:10662`、`gen_monomorphize_module` `:11008`、`check_fnref` `:2938`、`check_template_type`/`check_template_instruction`）、`src/text/anl_imports.c`（导入重写 `fnref (inst ...)`）、`src/eval/eval.c`（必要时让函数值解析实例符号/函数表项，现有 `:4253-4291` 基础上验证）、新增 `tests/cases/generics_callbacks_interp_*.anl` 与 `.stdout`、新增 `tests/generics_callbacks_interp.py`（目标 `generics-callbacks-interp-test`）并扩展 `tests/generics_parity.py` 的 fixture 列表（保留全部既有断言）、`Makefile`/CI、提交说明中记录双后端一致性。
- **验收命令**：`make -j4`；`make generics-callbacks-interp-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-check-test`；`make generics-interface-test`；`make test`；`make consistency-test`；`make sync-test`（51 模块）；`make sanitize`。**不得改变**：已有函数值测试 `tests/fnvalue_smoke.py`、既有 `tests/generics_interp_*.stdout`、非泛型 Core/解释器行为、实例符号命名规则、错误码/排序。

### 6.3 阶段 12(f2b2)-4c：LLVM 后端、DWARF、接口与实例缓存集成（已完成）

- **范围**：验证 LLVM 后端对单态函数值实例（`@anl_mono_...` 地址、精确签名间接调用、取地址时抑制 `alwaysinline`）与解释器逐行输出一致；确保 `.anh` 模板写出/校验接受函数类型内的类型参数与 `(fnref (inst ...))`，`.anh` 模板代码生成哈希变化仅影响使用回调的模板；实例缓存键/`.anlinstcache` 清单包含 `fnref` 触发的实例且排序确定；调试构建 DWARF `DISubprogram` 使用可读名 `std.gvec.each<u64>` 并保留 `linkageName`，行表回溯模板源；发布构建不含调试信息。
- **非目标**：不实现 `std.gvec` 的 `each`/`fold`（4d，仍仅用测试模板/手写泛型函数验证）；不实现借用原语（4e）；不改缓存格式版本或键字段；不改变现有模板的 `.anh` 字节。
- **可能改动文件**：`src/backend/llvm.c`（`fnref`/`call.indirect` `:1776-1794`、`scan_fnrefs` `:228-248`、实例发射/调试名）、`src/main.c`（`anh_emit_template_fn_canonical` `:2400-2471`、模板校验 `:3027-3090`、`build_instance_key` `:1204-1237`、`build_scan_instances` `:1239`、`build_manifest_buf` `:1565`）、`src/validate/check.c`（实例元数据/展示名）、`src/text/anl_imports.c`（跨模块模板/名称重写）、新增 `tests/cases/generics_callbacks_dwarf_*.anl` 与 `.stdout`、`tests/generics_callbacks_backend.py`（目标 `generics-callbacks-backend-test`）。
- **验收命令**：`make -j4`；`make generics-callbacks-backend-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make anh-test`；`make debug-test`；`make test`；`make consistency-test`；`make sync-test`（51 模块）；`make sanitize`；必要时 `node editors/vscode/test/extension_smoke.js` 与 `node editors/vscode/test/dap_smoke.js`（仅在调试/扩展行为受影响时，正常应不变）。**不得改变**：非泛型 LLVM IR 字节、已有实例键与 manifest 行、非回调模板 `.anh` 字节、DWARF 既有实例测试、发布/调试规则。

### 6.4 阶段 12(f2b2)-4d：`std.gvec` `each`/`fold` API 与双后端冒烟

- **范围**：在 `anlang/lib/std/gvec.anl` 追加 §4.4 的 `each<T>` 与 `fold<T, U>`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）；实现有效/空/无效向量语义、fallback 消费、单次释放、纯回调精确效果匹配、`u8`/`u32`/`u64` 与泛型回调 `(fnref (inst ...))` 用例；更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致，模块计数保持 51）、`docs/GENERICS.md` §6.2/§8（仅实现后同步）、`docs/AI_TOOLING.md` 测试说明；扩展 `tests/gvec_smoke.py`（保留全部既有断言）或新增 `tests/gvec_each_smoke.py`（目标 `gvec-each-test`）。
- **非目标**：不实现借用/引用访问器（4e）、不新增模块（计数保持 51）、不改现有 27 个导出、不新增 C 原语/编译器 C 改动、不支持效果回调/闭包、不修改旧容器或测试断言。
- **可能改动文件**：`anlang/lib/std/gvec.anl`（子模块）、`docs/STDLIB.md`、`anlang/docs/STDLIB.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8、`tests/gvec_smoke.py` 与/或新增 `tests/gvec_each_smoke.py`、`Makefile`（`gvec-each-test`）、CI 步骤；如新增函数签名公开接口，按 `scripts/check_sync.py` 门禁同步文档（不新增模块）。
- **验收命令**：`make -j4`；`make gvec-test`；`make gvec-each-test`；`make generics-callbacks-interp-test`；`make generics-callbacks-backend-test`；`make generics-parity-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（0）；`make sanitize`。**不得改变**：既有 27 个 `std.gvec` 导出签名/行为/哨兵、既有 `tests/gvec_smoke.py` 断言、模块计数（51）、非泛型生成输出、旧容器与测试。

### 6.5 阶段 12(f2b2)-4e：借用/引用元素访问器与验证器规则

- **4e-1 状态（已完成）**：已实现 `.anl` `(regions r...)`/`(outlives r1 r2)` 签名子句（解析、导入重写、`.anh` 往返、跨模块区域映射）、`std.gvec` `get_ref<T>`/`get_mut<T>` 纯 AnLang 模板、`.anl` 作用域形式 `(with-vec-ref V IDX (R) BODY FALLBACK)` 与 `(with-vec-ref-mut V IDX (R) BODY FALLBACK)`、最小 Core 原语 `(bytes.borrow_elem.shared/mut T REGION !LOAN SRC INDEX)`（解析/前端降级/检查/模板单态化/验证器/解释器/LLVM helper 与 `{i1, ptr}` 结果表示）、贷款来源传播与形式区域贷款返回规则、双后端（解释器与原生 ASan/LSan）测试 `tests/generics_borrow_smoke.py` 与 `make generics-borrow-test`。4e-1 不包含缓冲贷款表与 `i64` 句柄别名保护，该部分由 4e-2 完成。
- **4e-2 状态（已完成）**：已实现 §4.5.3 的缓冲贷款表与 `i64` 句柄来源/别名追踪：验证器为 `bytes.borrow_elem.*` 及 `Vec`/`Iter` 位置借用登记缓冲贷款，在流敏感状态中维护 `FRESH`/`ALIAS(key)`/`UNKNOWN` 句柄来源并随 `copy`/`move`/`store`、`buf`/聚合字段投影与 `FRESH` 合并控制流保守传播；共享贷款下拒绝复制/别名句柄的写入、扩容、截断、释放、`take_string` 与 `set_h`/`pop_h` 等修改操作，独占贷款下同时拒绝别名只读访问，未知来源在任一活动缓冲贷款下保守拒绝写入/释放，`FRESH` 独立缓冲可与贷款并存分配/释放，`loan.end` 结束后别名恢复可写/可释放。通过具体 Core 函数递归写入摘要与保守调用边界处理跨函数实参，并保持只读 `std.gvec` 辅助在共享贷款下可用。新增 `tests/generics_borrow_alias_smoke.py` 与 `make generics-borrow-alias-test`（CI、`scripts/check_sync.py`、`docs/AI_TOOLING.md` 同步），覆盖 `.anl` 与直接 Core `borrow.shared`+`bytes.borrow_elem.shared` 路径、未知参数/调用、独占读取、消费 `Vec` 的既有 V5、控制流合并与仅新鲜句柄正例、`emit-llvm` 确定性及解释器/原生 ASan/LSan 逐行输出一致。仅修改 `src/validate/validate.c`，不新增诊断枚举，不改 `std.gvec` 导出/模块计数（51）/运行时/前端/后端，也不放宽既有检查。
- **原范围**：实现 §4.5：`.anl` `(regions r...)`/`(outlives ...)` 签名支持、`get_ref`/`get_mut`（及可选的 `with-vec-ref`/`with-vec-ref-mut` 作用域形式）、最小 Core 原语 `bytes.borrow_elem.shared/mut`、解释器与 LLVM 后端引用表示、验证器缓冲贷款与句柄来源追踪/跨调用返回引用检查、约定的诊断（复用既有码）；新增正例（读、写、多个共享引用、独占写入、头部/字段校验）与负例（逃逸、贷款冲突、结束后使用、别名句柄写入/释放、无效/越界返回 `err`）。
- **非目标**：不实现闭包/函数类型区域、不实现高阶引用返回、不实现跨线程/并发缓冲共享（不新增 `task` 语义）、不实现 `Vec` 之外容器的借用访问、不改 `std.gvec` 既有字段布局/27 个导出、不新增模块（51）、不改变 `bytes` 既有原语语义。
- **可能改动文件**：`src/text/parser.c`、`src/text/frontend.c`（函数签名 `regions`/`outlives`、`deref`/字段投影、作用域形式降级）、`src/validate/check.c`（区域名绑定、`get_ref`/`get_mut` 模板类型检查、结果类型/引用类型、跨调用区域替换）、`src/validate/validate.c`（缓冲贷款、句柄来源、`deref`/store/call 转移、`E_LOAN_*`/`E_REGION_ESCAPE` 检查）、`src/eval/eval.c`、`src/backend/llvm.c`（元素引用与数据指针 helper）、`anlang/lib/std/gvec.anl`、`docs/STDLIB.md`/`anlang/docs/STDLIB.md`、`docs/VALIDATOR.md`/`docs/GENERICS.md` §6.2/§8（实现后同步）、新增 `tests/cases/generics_borrow_*.anl`/`.anlir` 与 `.stdout`、新增 `tests/generics_borrow_smoke.py`（目标 `generics-borrow-test`）、`Makefile`/CI。
- **验收命令**：`make -j4`；`make generics-borrow-test`；`make generics-borrow-alias-test`；`make gvec-test`；`make gvec-each-test`；`make generics-parity-test`；`make generics-check-test`；`make generics-run-test`；`make generics-syntax-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（0）；`make sanitize`（含 ASan/LSan）。**不得改变**：既有借用/区域测试 `tests/cases/generics_interp_borrow_region.anl`/`generics_interp_borrow_conflict.anl`/`generics_interp_region_escape.anl` 的期望、既有 `bytes.*` 语义、函数值/泛型检查边界、模块计数与生成字节稳定性。

## 7. 风险与兼容性

1. **`.anh` 模板格式兼容性**：不提升 `(anh 1)` 版本；无回调的既有模板/非泛型模块 `.anh` 逐字节不变。使用新函数类型语法或 `(fnref (inst ...))` 的模板对旧编译器不可读（旧编译器输出既有 `E_TYPE_INVALID`，不会静默复用错误模板）；公开模板的规范序列化与代码生成哈希只影响包含新语法的模板。后续如需跨版本能力协商，应通过既有 `anh --check` 显式失败路径处理，而不是改变已有模板字节。
2. **实例缓存键与 manifest**：`build_instance_key` 字段顺序/格式不变（`src/main.c:1204-1237`）；同一实例无论经 `(call (inst ...))` 还是 `(fnref (inst ...))` 请求都得到同一键与符号，避免重复实例与缓存抖动；`template_codegen` 覆盖模板体中的新语法，模板体变化按既有规则只失效相关实例；`.anlinstcache` 排序确定，非泛型构建不生成或清除规则不变；不改变 `.anlcache` 非泛型指纹字节。
3. **`std.gvec` API 稳定性**：现有 27 个导出名称、参数、效果、哨兵/fallback、布局与头部校验不变；新 API 只追加；模块计数保持 51，不创建新模块。`each`/`fold` 仅支持当前数值 Copy 步长元素；将来若扩展到任意 `T` 需要 trait 约束（如 Copy/ToBytes）或新原语，届时另行设计而不能静默改变本设计的效果/所有权规则。
4. **非泛型代码生成与诊断稳定性**：非泛型路径不得进入新的函数类型替换/`fnref (inst ...)`/缓冲贷款分支，非泛型 Core/LLVM 输出与缓存指纹逐字节不变；既有 `tests/generics_syntax_smoke.py`、`tests/fnvalue_smoke.py`、`tests/gvec_smoke.py`、`tests/generics_interp.py`、`tests/generics_parity.py`、`tests/generics_interface.py`、`tests/generics_instcache.py`、`tests/generics_dwarf.py` 的所有断言保留；诊断保持英文稳定前缀/错误码/排序，不回退既有消息。
5. **效果与资源清理**：无效果多态意味着回调不能带 `io`/`alloc`；`each`/`fold` 必须在回调前后确保有效缓冲恰好释放一次且无效向量不释放，避免 ASan/LSan 泄漏；纯回调保证不存在中途 `abort` 导致释放路径遗漏；若未来支持可中止回调，必须重新定义清理/析构语义。
6. **借用/缓冲贷款复杂度**：句柄来源追踪与跨调用返回引用贷款是 4e 的主要复杂度与风险；保守规则可能拒绝某些合法但无法证明不别名的程序（尤其把 `buf` 句柄考入聚合或跨未知函数调用后），必须以确定性 `E_LOAN_CONFLICT`/`E_UNSUPPORTED` 拒绝而不是放行；诊断需解释触发位置与来源。无法在不新增原语的前提下安全产生指向 `bytes` 缓冲的 `(ref ... T)`，所以 4e 的最小 `bytes.borrow_elem.*` 原语属于不可避免边界，必须同步 `docs/CORE_IR.md`/`docs/CORE_TEXT.md`/`docs/VALIDATOR.md` 的后续实现变更与安全审计清单；若评审否决该原语，应回退为仅提供值语义的借用访问（仍不改既有导出），并将真正元素引用延后。
7. **类型参数/递归实例膨胀**：函数类型引用外层 `T` 与 `fnref (inst ...)` 可能形成递归实例请求；沿用结构大小严格递减与深度 32/实例数 1024 预算，超限报确定错误；`emit-llvm` 确定性与 `anl_mono_` 符号检查继续覆盖新实例；测试 `generics-callbacks-*` 必须包含循环/超限负例。
8. **跨模块与 DWARF/扩展**：导入别名、`(fnref (inst M.F T...))` 重写与 `.anh` 模板校验必须一致；调试实例名保持可读展示名并保留 `linkageName`；发布构建不含调试信息，VS Code 扩展拒绝调试发布产物的既有规则不变。
9. **开放问题**：`with-vec-ref-mut` 的失败分支返回形态已在 4e-1 冻结为与共享形式对称的 `(with-vec-ref-mut V IDX (R) BODY FALLBACK)`（不提供 `bool` 哨兵，`get_mut` 仍返回 `result`）；4e-2 冻结了共享元素引用存活时经别名 `bytes.len`/`bytes.get_u8`/`load_*` 的只读访问（允许）与缓冲贷款来源追踪的保守传播边界（`FRESH`/`ALIAS(key)`/`UNKNOWN` 三格、控制流合并保守为 `UNKNOWN`、跨调用写入摘要+保守调用边界、未知来源只拒绝写入/释放而放行只读）。

## 8. 参考

- [GENERICS.md](GENERICS.md)：泛型模板、函数类型边界（`docs/GENERICS.md:342-356`）、泛型函数值限制（`:423-424`）、单态化流水线（`:447-540`）、`std.gvec` 现状与剩余工作（`:550-586`、`:637-657`）、错误与诊断（`:613-635`）、风险（`:661-672`）。
- [FUNCTION_VALUES.md](FUNCTION_VALUES.md)：函数类型语法与属性（`:33-65`）、`fnref`/`call.fn` 语法与语义（`:88-234`）、检查与诊断（`:236-285`）、Core 降级与后端（`:288-434`）、FFI 边界（`:436-464`）、非目标（`:604-614`）。
- [STDLIB.md](STDLIB.md)：现有 51 个标准库模块与 `std.gvec` 契约（`docs/STDLIB.md:401-447`）、`bytes` 原语（`:274`）、其余旧容器契约。
- [COMPILER.md](COMPILER.md)：分层不变量、`.anh` 接口、契约/代码生成哈希与增量缓存（`docs/COMPILER.md:181-215`、`:333-357`）。
- [VALIDATOR.md](VALIDATOR.md)：验证范围与缓存键（`docs/VALIDATOR.md:26-33`）、贷款/借用转移（`:127-129`）、区域逃逸（`:192`）、诊断与恢复（`:209-220`）。
- [RAW_MEMORY.md](RAW_MEMORY.md)：`(repr c)`/packed 布局、原始指针与 FFI 安全边界、不安全上下文。
- [CONCURRENCY.md](CONCURRENCY.md)：线程、任务与并发值限制（未来若有跨线程 `Vec` 共享需另行评审，不属本设计范围）。
- [ANL_FORMAT.md](ANL_FORMAT.md)：`.anl` 顶层结构、函数/类型语法、函数值示例与借用/切片语法（`:240-244`）。
- [CORE_IR.md](CORE_IR.md)：区域与生命周期模型（`:40-54`）、类型类别（`:80-110`）、借用与区域指令（`:202-216`）、验证规则（`:299-333`）。
- [CORE_TEXT.md](CORE_TEXT.md)：`.anlir` 类型/函数/指令文本格式与函数类型语法（`:80-110`）。
- [LLVM_BACKEND.md](LLVM_BACKEND.md)：LLVM 代码生成、调试信息与函数值降低约定。
- [STDLIB_MEM.md](STDLIB_MEM.md)：`std.mem` 纯 AnLang 内存模块风格与最小原语审计先例。
- `Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）；GAP_PLAN 第 12 项 12(f2b2) 第 4 部分；相关实现依据：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`anlang/lib/std/gvec.anl`。
