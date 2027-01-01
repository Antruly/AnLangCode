# 一等闭包与捕获设计 v0.1

- 状态：规格设计与 S1/S2/S3a/S3b-a/S3b-b/S3b-c/S3b-d/S3b-e/S3b-f/S3b-g/S3b-h/S3b-i/S3b-j/S3c/S4-a/S4-b/S6 实现注记（2027-01-02）；阶段 0 门禁、S1 Copy 捕获、S2 拥有捕获/可变状态、S3a 共享借用捕获、S3b-a 可变借用捕获、S3b-b 可变借用闭包跨函数同步传参切片、S3b-c 可变借用捕获闭包重借切片、S3b-d 外层闭包 move 捕获嵌套可变借用闭包切片、S3b-e 本地聚合存储可变借用闭包切片、S3b-f 外层 lift 体内嵌套内层可变借用闭包切片、S3b-g 外层闭包 move 捕获可变借用闭包聚合切片、S3b-h `(own T)`/`(shared T)` 句柄载荷借用捕获切片、S3b-i 持有可变借用闭包的本地聚合跨同步函数实参切片、S3b-j match 结果闭包切片、S3c unsafe 闭包最小切片、S4-a 互操作拒绝契约/审计门禁、S4-b 缓存指纹审计/1.0 文档边界、S6 闭包 fuzz/负例语料门禁（含 `.anh` 接口畸形输入语料）、S6 闭包调用微基准/二进制大小门禁与 S6 文档收敛已落地，S3b 其余子集与 S4 其余子集尚未实现，open issues #1/#2/#3/#4/#109 仍 OPEN
- 依据：[`docs/LANGUAGE_COMPLETION.md`](LANGUAGE_COMPLETION.md) `parse-frontend` 缺口「没有闭包语法」，以及 AnLang issue #1（LLVM 后端完整区域/`own`/`shared` lowering、双后端 parity、无缺少依据的 alias 假设、IR fuzz 与编译时间/二进制大小基准）和 issue #4（安全测试、fuzz 与性能门禁）
- 依赖：[`.anl` 源语言格式](ANL_FORMAT.md)、[一等函数值](FUNCTION_VALUES.md)、[Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端](LLVM_BACKEND.md)、[泛型](GENERICS.md)、[trait 对象与方法值](TRAITS_OBJECTS.md)、[协程](COROUTINES.md)、[C 互操作与动态库](C_FFI.md)、[诊断错误码目录](DIAGNOSTICS.md)、[AI 工具链](AI_TOOLING.md)
- 实现入口（计划）：`src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/abi/dual_abi.c`
- 门禁：`make closures-spec-test`（`tests/closures_spec_smoke.py`，成功标记 `CLOSURES_SPEC_OK`）、S1 门禁 `make closures-copy-test`（`tests/closures_copy_smoke.py`，成功标记 `CLOSURES_COPY_OK`）、S2 门禁 `make closures-move-test`（`tests/closures_move_smoke.py`，成功标记 `CLOSURES_MOVE_OK`）与 S3a 门禁 `make closures-borrow-test`（`tests/closures_borrow_smoke.py`，成功标记 `CLOSURES_BORROW_OK`）与 S3b-a 门禁 `make closures-borrow-mut-test`（`tests/closures_borrow_mut_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_OK`）、S3b-b 门禁 `make closures-borrow-mut-call-test`（`tests/closures_borrow_mut_call_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_CALL_OK`）、S3b-c 门禁 `make closures-borrow-mut-reborrow-test`（`tests/closures_borrow_mut_reborrow_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_REBORROW_OK`）、S3b-d 门禁 `make closures-borrow-mut-nested-test`（`tests/closures_borrow_mut_nested_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_NESTED_OK`）、S3b-e 门禁 `make closures-borrow-mut-aggregate-test`（`tests/closures_borrow_mut_aggregate_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_AGGREGATE_OK`）、S3b-f 门禁 `make closures-borrow-mut-inner-test`（`tests/closures_borrow_mut_inner_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_INNER_OK`）、S3b-g 门禁 `make closures-borrow-mut-outer-agg-test`（`tests/closures_borrow_mut_outer_agg_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_OUTER_AGG_OK`）、S3b-h 门禁 `make closures-borrow-mut-handle-test`（`tests/closures_borrow_mut_handle_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_HANDLE_OK`）、S3b-i 门禁 `make closures-borrow-mut-agg-arg-test`（`tests/closures_borrow_mut_agg_arg_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_AGG_ARG_OK`）、S3b-j 门禁 `make closures-borrow-mut-match-test`（`tests/closures_borrow_mut_match_smoke.py`，成功标记 `CLOSURES_BORROW_MUT_MATCH_OK`）、S3c 门禁 `make closures-unsafe-test`（`tests/closures_unsafe_smoke.py`，成功标记 `CLOSURES_UNSAFE_OK`）、S4-a 门禁 `make closures-interop-test`（`tests/closures_interop_smoke.py`，成功标记 `CLOSURES_INTEROP_OK`）与 S6 门禁 `make closures-fuzz-test`（`tests/closures_fuzz_smoke.py`，成功标记 `CLOSURES_FUZZ_OK`，覆盖 `.anl` 源、Core `.anlir` 与 `.anh` 接口畸形输入语料）与 S6 性能/大小门禁 `make closures-bench-test`（`tests/closure_bench_smoke.py`，成功标记 `CLOSURES_BENCH_OK`）
- 阶段 0 历史约束：只新增规格、测试与同步文档，**不修改 `src/`**、不实现闭包语法或执行语义；S1 起按第 11 节实现 `src/`，实现注记见下。
- S1 实现入口：`src/text/frontend.c`、`src/text/parser.c`、`src/text/anl_imports.c`、`src/text/summary.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/validate/semantic.h`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`。
- S2 实现入口：`src/text/frontend.c`（`(move NAME)` 捕获、lift 本地恢复、移出/可变规则）、`src/text/parser.c`、`src/validate/semantic.h`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`。
- S3a 实现入口：`src/text/frontend.c`（`(borrow NAME)` 捕获与只读 `(ref r0 T)` lift 绑定）、`src/text/parser.c`、`src/validate/semantic.h`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`（`(regions r0...)`/`(borrow r0 T)` 与环境指针槽）。
- S3b-a 实现入口：`src/text/frontend.c`（`(borrow-mut NAME)` 捕获、`(ref-mut r0 T)` lift 临时绑定、同函数使用限制与源独占贷款跟踪）、`src/text/parser.c`、`src/validate/check.c`、`src/validate/validate.c`（`is_mut` 捕获贷款、`capture.set` 拒绝、`closure_has_move_captures` 独占调用与 Core 限制）、`src/eval/eval.c`、`src/backend/llvm.c`（`(borrow-mut r0 T)` 指针槽与地址逃逸扫描）。
- S3b-b 实现入口：`src/text/frontend.c`（顶层 `call`/`call.fn`/`call.closure`/`call.indirect` 实参溢出检查仅允许直接 `(borrow-mut ...)` 闭包值并保留非直接容器拒绝，调用返回后释放 `call.fn` 实参临时捕获贷款）、`src/validate/validate.c`（`call`/`call.indirect`/`call.closure` 参数结束捕获贷款与临时 `cap_loans` 清理、`validator_reject_borrow_mut_container` 仅允许直接闭包值）；解释器与 LLVM 复用既有闭包参数/环境布局，无运行期格式变化。
- S3b-c 实现入口：`src/text/frontend.c`（lift 体内 `(with-borrow NAME BIND BODY)`/`(with-borrow-mut NAME BIND BODY)` 对 `(borrow-mut NAME)` 捕获绑定 `(ref frame T)`/`(ref-mut frame T)` 并生成 `reborrow.shared`/`reborrow.mut` + `loan.end`，字段投影/非 Copy move-out 稳定诊断延伸至重借绑定）、`src/validate/check.c`（`reborrow.shared` 接受 `(ref ...)`/`(ref-mut ...)` 源，`reborrow.mut` 仍仅接受 `(ref-mut ...)` 源）、`src/validate/validate.c`（无来源贷款的捕获引用重借登记 `@handle:` 贷款键与冲突检查）；解释器与 LLVM 复用既有引用/指针降级，无运行期区域/贷款指令与格式变化。
- S3b-d 实现入口：`src/text/frontend.c`（外层闭包 `(move f)` 捕获嵌套 borrow-mut 闭包的值/类型放宽、外层 temp 借用源贷款集合转移与 `type_first_borrow_closure_region` 嵌套逃逸扫描、`reject_nested_borrow_mut_call_arg` 放行直接闭包值）、`src/validate/validate.c`（`capture.env (move P)` 仅放行直接闭包值并把被移动闭包携带的 `cap_loans`/源贷款转入外层环境 temp，`closure.drop`/消费调用结束外层持有贷款；`type_first_borrow_region`/`type_escapes_rec` 递归捕获类型拒绝嵌套逃逸）；解释器与 LLVM 复用既有递归闭包环境布局/drop helper，无运行期格式或 ABI 变化。
- S3b-e 实现入口：`src/text/frontend.c`（`make` struct/enum/array 闭包聚合值构造、`borrowed_sources` 贷款记录传播、`(get h f)`/enum `match`/固定数组 slice+index 的提取转移、多闭包聚合提取与 match/slice 结果闭包稳定拒绝）、`src/validate/validate.c`（按路径状态化的 `cap_loans` 捕获贷款集合、`make.*`/`store`/`move` 投影与 `deref` 转移、`drop`/`closure.drop`/回调消费结束贷款与 `get`/`deref` 字段类型投影语义、递归 named 类型检测与返回逃逸）、`src/eval/eval.c`（`move` 移出后清空源槽以对齐部分移动 drop 语义）；解释器与 LLVM 复用既有递归闭包环境/drop helper，无运行期格式或 ABI 变化。
- S3b-f 实现入口：`src/text/frontend.c`（lift 体内对 `(borrow-mut NAME)` 外层捕获绑定允许内层 `(captures (borrow-mut NAME))` 闭包，内层捕获类型取外层 `(ref-mut r0 T)` 的 `T` 并生成新区域/确定性类型，Capture 环境降低为 `(capture.env (borrow-mut r T (deref %outer_ref)))`；拒绝返回/逃逸内层闭包、由外层闭包按 move/borrow/value 捕获内层、共享 borrow 捕获外层源、非 borrow-mut/共享源构造、`set` 写入外层 owned 捕获槽、`alloc` 缺失等）、`src/text/parser.c`（`capture.env` 贷款位置操作数允许 `(deref %TEMP)` 形式）、`src/validate/check.c`（`capture.env` borrow-mut 捕获位置写权限检查，拒绝经共享引用/共享载荷可变捕获）、`src/validate/validate.c`（`capture.env` 位置类型改用 `expr_sem_type` 覆盖 deref 投影，内层捕获贷款以 `@handle:` 键进入既有 `cap_loans`/`local_caps`/`temp_caps` 状态传播与 `closure.drop`/聚合 drop/消费结束）、`tests/closures_borrow_mut_inner_smoke.py`；解释器与 LLVM 复用既有 `(deref %TEMP)` 位置降级与闭包环境指针槽，无运行期区域/贷款指令、无运行时布局/ABI 变更。
- S3b-j 实现入口：`src/text/frontend.c`（`match_emit_branch_tail`/`emit_sequential_match_branches`/`lower_match_expr` 分支结果 `borrowed_sources` 聚合到 match 结果槽并在 join 临时量/局部量上恢复贷款、`emit_bind_from_place` 从 match 槽克隆提取闭包贷款、`result.ok` 临时捕获贷款传递、`call.fn` 直接临时闭包调用后的 `closure.drop` 与临时贷款释放）、`src/validate/validate.c`（`result.make-ok` 捕获贷款传递，复用既有 `store`/`move`/分支 `local_caps` 并集与 match 结果槽到接收局部的贷款转移）、`tests/closures_borrow_mut_match_smoke.py`；解释器与 LLVM 复用既有闭包环境/隐藏参数/递归 drop helper，无运行期格式、ABI 或 alias 属性变化。
- S3b-i 实现入口：`src/text/frontend.c`（`reject_nested_borrow_mut_call_arg` 放行直接本地聚合承载类型 `type_is_borrow_mut_closure_carrier`，`get`/deref 多闭包单提取检查不再依赖 `borrowed_source_count`，调用返回后释放聚合实参临时捕获贷款）、`src/validate/validate.c`（`validator_reject_borrow_mut_container` 放行 `ANL_SEM_NAMED` 非 opaque struct/enum 与 `ANL_SEM_ARRAY` 聚合实参，`call`/`call.indirect`/`call.closure` 消费实参并结束/清理临时捕获贷款，`transfer_move_cap_loans` 对无 `cap_loans` 聚合参数仍拒绝多闭包单提取）、`tests/closures_borrow_mut_agg_arg_smoke.py`；解释器与 LLVM 复用既有聚合值传参/递归 drop/闭包环境布局，无运行期格式或 ABI 变化。
- S3c 实现入口：`include/anlangc/layout.h`/`src/layout.c`（共享安全判定：仅声明 `(safety unsafe)` 才允许 rawptr）、`src/text/frontend.c`/`src/text/parser.c`/`src/validate/check.c`/`src/validate/validate.c`（unsafe 闭包类型/表达式/lift 函数安全标记、安全上下文调用检查与 rawptr 许可）、`src/backend/llvm.c`（从 lift 重建带 safety 的闭包类型，不改变运行期描述符布局）。

本文使用以下术语：

- **静态函数值**：现有 `(fnref NAME)` / `(fnref (inst NAME TYPE...))` 产生的 `(fn (params T...) (ret T) (effects E...))` 值，Copy、无环境、指针宽度。
- **闭包表达式**：本设计新增的 `(closure ...)` 表达式，显式声明参数、返回类型、效果、捕获列表与函数体。
- **捕获列表**：`(captures ...)` 中逐项声明的捕获，支持 Copy 值捕获、显式 `(move NAME)`、`(borrow NAME)` 与 `(borrow-mut NAME)`。
- **闭包环境**：闭包值携带的捕获值/借用/所有权句柄集合；捕获力非空时在构造点分配并在消费时释放。
- **可调用值**：静态函数值、闭包值与 trait 方法值的统称，三者共享 `(call.fn ...)` 调用语法但静态类型与构造规则不同。

## 1. 背景与当前状态

`docs/LANGUAGE_COMPLETION.md` 的 `parse-frontend` 行记录缺口「没有闭包语法」；`docs/FUNCTION_VALUES.md` 第 12 节也明确 v1 只有静态 `fnref`，捕获局部变量的函数值另行设计。下表是阶段 0 冻结时的历史拒绝契约（S1 已把其中闭包表达式/类型行升级为实现语义；`(lambda ...)`/`(fn ...)` 表达式、`(capture x)` 与 `(fnref NAME (captures ...))` 仍保持原拒绝诊断）。当前实现与负例契约见第 10 节与第 11 节 S1 实现注记。

| 当前输入形态 | 实跑诊断 |
|---|---|
| `(closure (params ...) (ret ...) (effects ...) (captures ...) BODY...)` 表达式位置 | `E_TYPE_INVALID [ANL] at 行:列: unknown expression form` |
| `(lambda ...)` 表达式位置 | `E_TYPE_INVALID [ANL] at 行:列: unknown expression form` |
| `(fn (params ...) ...)` 表达式位置 | `E_TYPE_INVALID [ANL] at 行:列: unknown expression form` |
| `(capture x)` 表达式位置 | `E_TYPE_INVALID [ANL] at 行:列: unknown expression form` |
| 参数/返回/字段/泛型实参中的 `(closure ...)` 类型 | `E_UNKNOWN_NAME [NAME] at 行:列: unknown type closure` |
| `(fnref add1 (captures (move x)))` | `E_TYPE_INVALID [ANL] at 行:列: fnref takes a function name` |

本规格定义完整目标语义、错误码、`.anh`/增量哈希策略与分阶段路线图。阶段 0 只冻结文档与拒绝契约；后续阶段必须按第 11 节逐阶段落地，并在同一变更中把记录本表升级为真实语义测试（不得削弱既有负例覆盖）。

设计目标：

1. 捕获必须显式：Copy 捕获可以写 `NAME`，非 Copy 必须显式 `(move NAME)` 或 `(borrow NAME)`/`(borrow-mut NAME)`；禁止隐式捕获、隐式按值复制非 Copy 值或隐式借用。
2. 生命周期与区域、`own`、贷款规则共用现有验证器不变量，不引入 GC、引用计数或运行时类型擦除。
3. 效果与 `unsafe` 边界保持显式：闭包体声明的效果与安全属性是闭包类型的一部分，调用点完整传播。
4. 与现有静态 `fnref`/`call.fn`、泛型单态化、trait 方法值、协程和 FFI 边界清晰组合，不破坏无闭包模块的 `.anh`、IR 与缓存字节稳定性。
5. 解释器与 LLVM 原生后端语义逐行一致，满足 issue #1 的区域/`own` lowering 和无缺少依据的 alias 假设要求，并满足 issue #4 的 ASan/LSan/UBSan、负例 fuzz 与性能/二进制大小门禁要求。

## 2. 闭包语法与类型

### 2.1 闭包表达式语法

```text
closure-expr :=
  (closure
    [(safety unsafe)]
    (params (NAME TYPE)...)
    (ret TYPE)
    (effects EFFECT...)
    (captures CAPTURE...)
    STATEMENT...)

CAPTURE := NAME
         | (move NAME)
         | (borrow NAME)
         | (borrow-mut NAME)
```

规则：

- `(params ...)` 与 `(ret ...)` 与函数声明一致，显式写出参数名/类型与返回类型；无参数写 `(params)`，返回 `unit` 写 `(ret unit)`。
- `(effects EFFECT...)` 必须显式写出，可为空 `(effects)`；效果取自 `io`、`alloc`、`abort`、`task`，作为集合参与类型相等与调用点效果检查。闭包体本身的副作用受该集合约束；捕获力非空的闭包构造还要求调用者声明 `alloc`（见第 6 节）。
- `(captures ...)` 必须显式写出；没有捕获时写 `(captures)`。省略 `(captures ...)`、使用空捕获项或未知捕获模式均为 `E_TYPE_INVALID`。
- 可选 `(safety unsafe)` 位于 `(closure` 之后、`(params ...)` 之前；省略表示安全闭包。不安全闭包体可直接执行原始指针操作，其类型包含不安全标记，调用点需要不安全上下文（见第 6 节）。
- 闭包体是语句序列；自然到达末尾且返回类型为 `unit` 时隐式返回 `unit`，非 `unit` 必须显式 `return`。`yield`、嵌套 `coro`、顶层声明、`defer` 之外的声明形式在闭包体内按普通函数规则检查。
- 闭包表达式是表达式，可出现在 `let`、`return`、调用实参、`make` 字段、枚举载荷、固定数组元素、`if`/`match` 分支结果与 `call.fn` 目标位置。
- 闭包表达式不得声明 `(type-params ...)`、`(regions ...)`、`(outlives ...)` 或 `(export c)`；出现时按第 10 节报错。外层泛型函数的 `(type-params ...)` 可在闭包参数/返回/捕获类型中引用，随外层模板实例化替换。
- 闭包值不自动转为 `(fnptr ...)`/`(extern_fn ...)`，也不能出现在 `(export c)`、extern 声明、`.anlbind`、trait 声明或模块公开接口中（见第 7、9 节）。

### 2.2 捕获项

| 捕获形式 | 允许的值类别 | 构造点行为 | 闭包体内绑定 | 释放/结束 |
|---|---|---|---|---|
| `NAME` | 仅 `Copy` 类型 | 复制当前值的快照到环境 | 不可变的值 `T` | 无资源释放；随环境释放 |
| `(move NAME)` | 任意拥有类型（含非 Copy、`own T`） | 移动 `NAME` 到环境，源位置变为 moved | 拥有的局部 `T`；可 `(set NAME EXPR)`，禁止整体移出 | 闭包 drop 时按普通 Droppable 规则释放一次 |
| `(borrow NAME)` | 可借用的局部/参数/字段地点 | 建立共享贷款，记录区域 `r` | 类型为 `(ref r T)` 的只读引用 | 闭包 drop/离开作用域时结束贷款 |
| `(borrow-mut NAME)` | 可写且唯一的局部/参数/字段地点 | 建立独占贷款，记录区域 `r` | 类型为 `(ref-mut r T)` 的可变引用 | 闭包 drop/离开作用域时结束贷款 |

- `NAME` 与 `(move NAME)` 的捕获名必须在当前词法作用域中已初始化；未声明报 `E_UNKNOWN_NAME`，未初始化/已移动报 `E_INIT_READ`。
- 同一闭包内捕获名不得重复，绑定别名不得与外层局部同名遮蔽；重复捕获同一源变量（包括混用 `(move x)` 与 `(borrow x)`）报 `E_DUPLICATE_NAME`。
- 捕获目标必须是局部变量、参数或可寻址字段投影中的绑定名；捕获任意临时表达式、常量、函数名或类型名报 `E_TYPE_INVALID`（消息含 `closure capture must be a binding`）。
- 默认 `NAME` 捕获非 Copy 类型报 `E_TYPE_INVALID`（消息 `non-Copy capture requires explicit (move NAME), (borrow NAME) or (borrow-mut NAME)`），不得静默 clone。
- 捕获列表的声明顺序同时是闭包环境中字段的确定顺序；相邻相同模式/类型仍按名字与声明顺序区分，保证 `.anlir`/IR/哈希确定性。

### 2.3 闭包类型

闭包值具有独立于静态函数类型的静态类型：

```text
closure-type :=
  (closure
    [(safety unsafe)]
    (regions REGION...)
    (params TYPE...)
    (ret TYPE)
    (effects EFFECT...)
    (captures CAPTYPE...))

CAPTYPE := (copy TYPE)
         | (move TYPE)
         | (borrow REGION TYPE)
         | (borrow-mut REGION TYPE)
```

规则：

- `(regions REGION...)` 可省略，表示无借用捕获；每个出现在 `(borrow REGION TYPE)`/`(borrow-mut REGION TYPE)` 中的区域必须在 `(regions ...)` 中声明，未声明报 `E_UNKNOWN_NAME`（消息 `unknown region`），重复声明报 `E_DUPLICATE_NAME`；区域名不得使用 `frame`/`static` 保留名，规则与函数 `(regions ...)` 一致。
- 类型相等按参数类型序列、返回类型、效果集合（集合相等、规范顺序）、安全属性、区域 alpha 等价与捕获类型序列（模式、区域绑定与类型）结构比较；规范打印按声明顺序输出捕获，效果按 `io alloc abort task` 固定顺序输出。
- 闭包类型是线性/非 Copy 类型；捕获力非空的闭包值要求恰好消费一次（`drop`、move、传参、返回、存入聚合后由聚合 drop）。无捕获闭包表达式 `(closure ... (captures) BODY...)` 在结构上退化为静态函数值，其类型规范化为对应的 `(fn (params T...) (ret T) (effects E...))`（安全闭包）或带安全标记的内部函数类型；它与 `(fnref NAME)` 类型相等、可互操作，是 Copy 值，无分配与释放义务。
- 非 Copy 闭包值不能与 `(fn ...)` 互相赋值、比较、`cast`、`cmp`、`print`、`const` 或序列化；`call.fn` 是唯一调用入口（见第 7 节）。
- 闭包类型可出现于模块内部局部变量、参数、返回、结构体字段、枚举载荷、固定数组、泛型实例内部；不得出现在 `(export c)`、extern/C 绑定、trait 声明/impl 公共签名、`.anh` 公开接口或 `.anl.so` 导出符号中（违反按第 9、10 节报错）。
- 闭包类型中的 `rawptr`/`rawptr-mut` 仅允许出现在 `(safety unsafe)` 闭包；安全闭包类型出现原始指针报 `E_TYPE_INVALID`，与函数签名限制一致。

## 3. 捕获规则与所有权

### 3.1 构造点求值顺序

在闭包表达式所在的表达式求值位置，按以下顺序执行：

1. 从左到右检查/求值捕获列表的源绑定：
   - `NAME`：验证 `Copy` 后复制当前值到新环境槽；
   - `(move NAME)`：验证已初始化后将源位置标记 moved，并把所有权移入环境槽；
   - `(borrow NAME)` / `(borrow-mut NAME)`：对源位置建立新贷款并记录区域 `r`。
2. 若捕获力非空，执行环境分配（要求调用者具备 `alloc` 效果并消耗该效果）；无捕获闭包不分配，不要求 `alloc`。
3. 在作用域中产生闭包值；闭包体此时不执行。

捕获求值采用从左到右固定顺序；左侧捕获导致贷款/移动冲突时立即报错，不产生部分构造的闭包值。捕获构造本身不执行闭包体，因此不引入闭包体声明的 `io`/`abort`/`task` 效果；但捕获力非空的构造总是需要 `alloc`。

### 3.2 所有权与移动

- 捕获值在闭包构造点被复制或移动一次；之后闭包环境拥有相应槽的所有权。
- 被 `(move NAME)` 捕获的源变量在构造点后立即视为 moved：后续读取、再次捕获、显式 `drop`、自动 drop 均不重复执行；读取报 `E_INIT_READ`（消息含 `use of moved local`）。
- 被 `(borrow NAME)`/`(borrow-mut NAME)` 捕获的源变量在闭包存活期间不能移动、显式 `drop` 或被冲突地重新借用；违反按 `E_LOAN_CONFLICT`/`E_INIT_READ` 拒绝。贷款在闭包 drop 或离开作用域时结束。
- 闭包值是线性拥有值：必须恰好消费一次（`drop`、按值传递、按值返回、移入聚合并由聚合消费、作为调用实参按被调参数消费）。作用域结束仍存活报 `E_UNCONSUMED_VALUE`；消费后再次使用报 `E_INIT_READ`；对无捕获闭包/静态函数值显式 `drop` 仍按现有不可释放值规则报 `E_LINEAR_DROP`。
- 捕获力非空的闭包不能是 Copy：复制尝试报 `E_TYPE_MISMATCH`（消息含 `closure value is not Copy`），必须显式 move/重新构造。
- `drop` 闭包时：先按捕获声明逆序释放拥有的捕获槽（`(move NAME)` 按类型 Droppable 规则释放，重复释放由所有权验证器阻止），再结束 `(borrow ...)`/`(borrow-mut ...)` 贷款并释放环境分配；整个过程恰好一次。
- 闭包存入结构体/枚举/固定数组后，移动/`drop`/匹配消费遵循现有非 Copy 聚合规则；聚合的自动 drop 负责释放其中闭包环境。

### 3.3 与 `(move)`/`copy` 核心操作的关系

前端降级到 Core 后，捕获槽读取遵循现有 Copy 判定：

- Copy 捕获槽读取生成 `copy`；
- 非 Copy `(move ...)` 捕获槽读取在普通表达式中生成 `move`（会移动槽，后续读取受 `E_INIT_READ` 约束），但 v1 禁止把非 Copy 捕获值整体移出闭包体（见第 5 节），因此只能出现在诊断为 `E_TYPE_INVALID` 的形态之外；
- 借用捕获槽返回引用值（引用本身为 Copy），对引用的读/写分别经 `deref`/`write` 并受贷款和区域规则约束。

## 4. 区域、生命周期与 `own` 交互

### 4.1 闭包区域与生命周期

- 每个 `(borrow NAME)`/`(borrow-mut NAME)` 捕获获得一个捕获区域 `r`，绑定到源位置的作用域与活动贷款；闭包值自身的有效区域是所有借用捕获区域与分配生命周期约束的交集。
- 闭包值不能比任一借用捕获的源位置存活更久：返回闭包、存入跨作用域返回的聚合、或将闭包移入生命周期更长的区域时，验证器报 `E_REGION_ESCAPE`（消息含 `closure escapes captured` 与区域名）。
- 借用闭包调用（`call.fn`）对借用捕获的使用不得超出其区域；闭包离开作用域或显式 drop 后贷款结束，再使用闭包报 `E_INIT_READ`/`E_LOAN_AFTER_END`；源位置在贷款结束前被关闭/释放报 `E_LOAN_END_LIVE_REF`/`E_REGION_CLOSE_LIVE`。
- 闭包类型中的区域参数可按现有函数区域规则进行显式区域映射/替换：把借用闭包传入声明 `(regions r)` 的函数、返回类型含区域参数的函数指针/泛型实例时，实参捕获区域必须满足对应 `outlives`/关系约束，否则报 `E_LOAN_OUTLIVES_REGION`/`E_REGION_RELATION`。
- 无捕获安全闭包规范化后的函数类型不含区域，与现有 `(fn ...)` 区域规则一致（`(fnref NAME)` 仍不引用带 `(regions ...)` 或 `(safety unsafe)` 的 Core 函数）；无捕获 `(safety unsafe)` 闭包当前不改写为 `(fn ...)`，以稳定 `E_UNSUPPORTED` 拒绝。
- 闭包体的局部变量与参数按普通函数区域/贷款规则检查；`(defer ...)` 在闭包体作用域内按现有 LIFO 语义执行，返回值求值后、环境释放前执行，闭包体的 `defer` 不得引用已经移动/结束的捕获槽。

### 4.2 `own` 交互

- `(own T)` 不是 Copy，默认 `NAME` 捕获报 `E_TYPE_INVALID`，必须用 `(move NAME)` 或借用形式。
- `(move NAME)` 捕获 `(own T)`：所有权转入闭包环境，源 `own` 句柄变为 moved；闭包 drop 时按 `own.drop` 语义释放载荷与分配一次；返回、传递、存入聚合后由新的所有者负责一次释放。禁止同时保留源句柄使用或 `own.take`（`E_INIT_READ`/`E_LOAN_CONFLICT`）。
- `(borrow NAME)`/`(borrow-mut NAME)` 捕获 `(own T)`：闭包借用被拥有载荷（共享借用绑定为 `(ref r T)`，可变借用绑定为 `(ref-mut r T)`；对 `shared T` 只允许 `(borrow NAME)`，`(borrow-mut NAME)` 对不可变共享载荷报 `E_TYPE_INVALID`）。闭包存活期间不能 `own.take`、`own.drop`、移动或冲突地重借该句柄，否则报 `E_LOAN_CONFLICT`；闭包 drop 后贷款结束。
- `own` 载荷内部的活动引用不能逃出 `own` 的释放边界；把借用载荷的闭包返回出 `own` 所在区域报 `E_REGION_ESCAPE`。
- 闭包值本身不引入新的 `own` 包装：非 Copy 闭包值按线性句柄管理，环境分配由编译器内部管理；`own.new`/`own.take` 不接受闭包类型作为载荷（`E_TYPE_INVALID`，与现有 `own` 载荷限制及函数值限制一致）。

### 4.3 与 `shared`/rawptr/FFI 指针

- `(shared T)` 句柄可被 `(move NAME)` 捕获（所有权转移一次）或被 `(borrow NAME)` 共享借用；不可变载荷禁止可变借用捕获。
- 原始指针（`(rawptr T)`/`(rawptr-mut T)`、`(rawptr c T)` 等）按 Copy 值捕获只允许出现在 `(safety unsafe)` 闭包或通过显式 `(unsafe ...)` 包装的使用中；安全闭包捕获原始指针报 `E_TYPE_INVALID` 或 `E_UNSAFE_CONTEXT`（诊断阶段按第 6 节）。原始指针捕获不建立区域/贷款保护，其有效性由不安全契约负责，不能把安全闭包当作 memory-safe 保证的 escape hatch。
- 不能捕获 `(extern_fn r sig)`、`lib.symbol` 结果、C 回调指针并转成安全闭包；FFI 边界仍按 `docs/C_FFI.md` 显式 `unsafe` 契约处理。

## 5. 可变捕获规则

AnLang 的绑定默认不可变；闭包捕获中的可变性必须通过显式模式表达，不引入隐式捕获或不可见共享可变状态。

1. **Copy 值捕获 `NAME`**：闭包体内绑定为不可变只读值。试图 `(set NAME ...)`、移动/`drop` 捕获值、或把它当作可变借用/可变引用传入，报 `E_TYPE_INVALID`（消息 `cannot mutate copy capture NAME`）。
2. **`(move NAME)` 拥有捕获**：
   - 闭包体内可读取（Copy 按值复制，非 Copy 仅允许 Copy 字段投影/借用读取），可用 `(set NAME EXPR)` 整体重初始化环境槽：先按普通 `set` 规则释放/丢弃旧值，再写入新值；对非 Copy 旧值释放恰好一次。
   - v1 禁止把 `(move NAME)` 捕获值整体移出闭包体（包括 `(return NAME)` 或按值传给消费参数），报 `E_TYPE_INVALID`（消息 `cannot move out of owned closure capture; use set or return a copied value`）。这样闭包的每次调用不改变“捕获槽是否已移动”的外部状态，调用可重复且调用点无需闭包调用摘要；需要取回拥有值的场景由外层状态句柄/显式返回新值设计承担。
   - 对 `(move NAME)` 的 `(set NAME EXPR)` 不额外产生效果；若 `EXPR` 有副作用/效果，按闭包声明的 `(effects ...)` 检查并在调用点传播。
   - 因闭包值本身线性且不可 Copy，多个闭包持有各自独立环境与状态，不共享可变状态；同一闭包值的调用按独占借用处理（见下）。
3. **`(borrow NAME)` 共享借用捕获**：闭包体内绑定为只读 `(ref r T)`；只允许经 `deref`/字段投影读取与把 Copy 值复制出来；任何 `write`、可变借用、`set`、`drop` 或非 Copy 值移动报 `E_TYPE_INVALID`（消息 `cannot mutate shared borrow capture NAME`）。共享贷款持续到闭包 drop，期间源位置不可移动/释放/独占借用；违反报 `E_LOAN_CONFLICT`。
4. **`(borrow-mut NAME)` 可变借用捕获**：闭包体内绑定为 `(ref-mut r T)`，使用现有 `(write NAME EXPR)`、`deref` 与字段投影修改被借位置；`(deref NAME)` 对非 Copy 载荷的 move 语义仍适用。独占贷款持续到闭包 drop；闭包存活期间源位置不能被读取、移动、释放或被另一共享/独占借用，否则报 `E_LOAN_CONFLICT`。闭包体不得把借用本身重新借出到逃逸区域，违反区域规则报 `E_REGION_ESCAPE`。
5. **调用期访问规则**：`call.fn` 调用非 Copy 闭包值按“借出闭包值”处理：
   - 闭包体不修改任何捕获时，调用只需共享访问闭包值；但闭包值本身仍为线性，重复调用合法（每次调用借用，不消费闭包值）。
   - 闭包体含对 `(move ...)` 的 `set` 或使用 `(borrow-mut ...)` 时，调用需要独占借用闭包值；对闭包值的活跃共享借用/别名冲突报 `E_LOAN_CONFLICT`。
   - 调用期间同一闭包的借用捕获源仍受其构造时建立的贷款约束；重入调用若导致同一独占借用重叠，验证器/运行时不得产生别名 UB（解释器确定性拒绝或静态拒绝，原生后端不得发射带无依据 `noalias` 的 IR）。
6. **并发限制**：v1 闭包值不可跨线程发送或用于 `thread.spawn`；可变捕获不属于原子状态，跨线程使用报 `E_TYPE_MISMATCH`/`E_UNSUPPORTED`（与现有工作函数固定签名一致）。

## 6. 效果、unsafe 与安全边界

### 6.1 效果集合

- 闭包声明必须显式列出 `(effects ...)`；闭包体内每条操作都要在声明集合内，违反报 `E_EFFECT_MISMATCH`（`operation effect is not allowed by function declaration`，规则 V11/V12）。
- 闭包构造：
  - 无捕获闭包（规范化为静态函数类型）无效果，不要求 `alloc`；
  - 捕获力非空的闭包构造需要 `alloc` 效果（环境分配），调用者未声明报 `E_EFFECT_MISMATCH`；构造本身不执行闭包体，不消耗闭包体声明的 `io`/`abort`/`task` 效果；
  - `drop` 闭包不需要额外语言效果；内部释放不得泄漏（ASan/LSan 验证）。
- `call.fn` 调用闭包：被调闭包的效果集合必须包含在调用者声明集合内；缺失报 `E_EFFECT_MISMATCH`（消息 `indirect call requires effect ...`）。不做隐式效果提升/降级：纯闭包不能赋给要求带效果闭包类型的位置，带效果闭包也不能传给纯闭包类型参数（`E_TYPE_MISMATCH`）。
- 规范效果顺序沿用 `io alloc abort task`；类型相等按集合比较。

### 6.2 unsafe 传播

- 安全闭包体内执行原始指针操作、unsafe 函数调用或 FFI 调用必须包在 `(unsafe ...)` 内，否则报 `E_UNSAFE_CONTEXT`；包装后内部不安全操作不使闭包类型变为 unsafe。
- `(safety unsafe)` 闭包体可直接执行不安全操作；其闭包类型包含 `(safety unsafe)`。调用 `(safety unsafe)` 闭包需要在 `(safety unsafe)` 函数或 `(unsafe ...)` 包装内，否则报 `E_UNSAFE_CONTEXT`（消息含 `call to unsafe closure requires unsafe context`）。安全闭包类型与不安全闭包类型不相等，不能互相赋值/传参/返回（`E_TYPE_MISMATCH`）。
- 不安全闭包不能被 C 调用者或公开接口以任何方式暴露（第 7、9 节）；`(fnref NAME)` 对带 `(safety unsafe)` 函数的既有 `E_UNSUPPORTED` 拒绝保持不变。
- 闭包捕获 `own`/`shared`/引用与贷款必须保持线性与别名安全；验证器不得因闭包环境指针而放宽 `E_LOAN_CONFLICT`/`E_INIT_READ`/`E_REGION_ESCAPE` 等检查，LLVM 后端不得对闭包环境或借用指针发射缺少证明的 `noalias`/`dereferenceable`/`nonnull` 属性（与 issue #1 要求一致）。

### 6.3 安全属性与未定义行为边界

- 在验证通过的 Core 中，闭包值只能由合法闭包表达式产生；不存在 null 闭包、默认闭包、整数/指针 `cast` 为闭包或 `unsafe` 伪造闭包的路径。
- 捕获槽的读取/写入经过与普通局部/引用相同的初始化、移动与贷款检查；闭包环境的释放恰好一次，避免悬空借用与 double free。
- 对借用/可变借用捕获，源位置与闭包值生命周期由静态区域检查约束；无法静态证明的逃逸、冲突或未消费值必须拒绝，而不是转为运行时 UB。
- 运行时若解释器遇到环境与静态类型不一致（编译器内部缺陷）按内部错误终止，不作为语言语义或 UB。

## 7. 与现有语言特性的交互

### 7.1 `(fnref NAME)` 与 `(fnref (inst NAME TYPE...))`

- `fnref` 保持 v1 语义不变：只接受模块内或导入可见的静态函数名/显式泛型实例，产生无环境 `(fn ...)` 类型，Copy、无释放义务；不能引用闭包、闭包 lift 后的内部符号或局部变量。
- `(fnref NAME (captures ...))` 不是闭包构造语法；现有 `E_TYPE_INVALID [ANL] fnref takes a function name` 拒绝保持为稳定负例，后续不会把 `fnref` 改成捕获构造入口。
- 无捕获闭包 `(closure (params ...) (ret ...) (effects ...) (captures) BODY...)` 规范化为等价静态函数类型，可与 `(fnref NAME)` 值类型相等、互相传参/赋值/返回，并共享 `call.fn` 路径；其内部 lift 函数符号不得被用户 `fnref` 引用（`E_UNKNOWN_NAME` 或 `E_TYPE_INVALID`）。
- 带 `(regions ...)` 或 `(safety unsafe)` 的静态函数 `fnref` 仍按现有规则报 `E_UNSUPPORTED`；闭包不通过 `fnref` 构造或暴露。

### 7.2 `(call.fn ...)` 与 `(call.indirect ...)`

- 表面 `(call.fn FVAL ARG...)` 是统一调用入口，接受静态 `(fn ...)` 值、无捕获闭包（同为函数类型）、带捕获闭包类型与 trait 方法值；按 `FVAL` 静态类型选择调用约定，不需要运行时类型标签或 `unsafe`。
- 静态函数值与无捕获闭包降级为现有 Core `(call.indirect %f args...)`，LLVM 为带精确签名的直接/间接函数调用，无环境参数。
- 带捕获闭包降级为内部 Core `(call.closure %c args...)`，LLVM 从环境对象读取代码指针与环境指针并以隐藏环境参数调用 lift 函数；效果并入调用者，实参与返回类型静态精确匹配（`E_TYPE_MISMATCH`），`unit` 返回仍遵循现有 `call.fn` 语句/表达式规则。
- 企图把 `(extern_fn ...)`/`(fnptr ...)` 与闭包类型混用/互转报 `E_TYPE_MISMATCH`；对闭包用 `(call.fnptr ...)` 仍要求不安全上下文且参数类型不匹配时拒绝（`E_TYPE_MISMATCH`/`E_UNSAFE_CONTEXT`）。

### 7.3 泛型与单态化

- 设计目标：闭包类型与闭包表达式可出现在泛型函数/泛型类型模板内，参数/返回/捕获类型可引用外层 `(type-params ...)`；实例化时按具体类型实参替换捕获类型与闭包体类型，并在同一个具体 Core 模块中 lift 对应闭包函数，符号名基于确定性实例身份生成（`anl_closure_<module>__<instance>__<n>`，不导出）。该模板内闭包形态尚未开放，1.0 按 S4-a/S4-b 拒绝契约处理。
- 泛型函数带 `(bounds ...)`/`(where ...)` 时，闭包体内 `call.trait`/`const.trait`/关联类型投影按外层 bounds 求解；缺失/冲突遵循 `E_TRAIT_BOUND`/`E_IMPL_CONFLICT` 等现有稳定诊断。闭包自身不得声明 `(type-params ...)`、bounds 或 where（`E_TYPE_INVALID`）。
- `(fnref (inst NAME TYPE...))` 仍只用于静态泛型函数实例；把闭包作为泛型实参的类型仅限模块内部具体实例，不能出现在 `.anh` 公开模板签名中（第 9 节）。
- 泛型实例化预算、确定性 IR 与实例缓存键（`anlinstcache`）必须稳定覆盖闭包类型实参与捕获描述，见第 9 节；具体实例的闭包 lift 定义属于模块内部代码生成，由构建指纹的规范化源码内容哈希覆盖。
- S4-a/S4-b 拒绝与保留契约：泛型函数/类型模板声明中的闭包类型或闭包表达式、含 `(type-params ...)` 的闭包类型与泛型模板类型实参中的闭包都报 `E_UNSUPPORTED [TYPE] generic closures are not supported in this version`；闭包类型不实现 trait，泛型 `(bounds ...)` 实例化闭包报 `E_TRAIT_BOUND`。**S4-b 规格决策**：模块内部具体泛型实例（如 `(inst id (closure ...))`）以闭包类型作类型实参的既有单态化行为保持不变、不开放 ABI；其 `.anlinstcache` 实例键包含规范化闭包类型文本（参数/返回/效果/captures 模式与类型/regions/safety），闭包类型任意变化产生不同实例键，闭包 lift 定义/函数体变化由构建指纹失效，模板声明本身仍拒绝闭包。

### 7.4 trait 与 trait 方法值

- trait 方法值 `(method ...)` 的既有设计（`docs/TRAITS_OBJECTS.md`）继续生效：接收者绑定、共享/可变借用与按值捕获、`alloc` 要求、线性消费释放与 `call.fn` 调用规则不变；本文不把 `(method ...)` 改写成 `(closure ...)`。
- `call.fn` 统一接受 trait 方法值与闭包值，但二者静态类型不同、不可互相赋值或转换；方法值捕获规则与闭包 `(captures ...)` 语法互不替代。
- 闭包体可调用 `call.trait` 静态分派、`call.dyn` 动态分派、`method` 方法值构造与 `call.fn`；闭包捕获的值作为 `Self`/接收者传入时遵循现有借用/消费规则。
- v1 trait 声明/impl 方法签名中不得出现 `(closure ...)` 类型（`E_UNSUPPORTED`，消息 `closure types are not allowed in trait signatures in this version`）；闭包不自动实现 trait，也不隐式转换为 `(dyn Trait)`（需要时用显式包装类型并在安全边界包装，或留待后续扩展）。trait 对象方法值捕获与闭包捕获的代码生成可共享内部环境表示，但对外语义与诊断保持分离。

### 7.5 协程

- 闭包值不得作为协程 `(params ...)`、`(ret ...)`、`(yield ...)` 或局部变量的类型（除非是无捕获闭包规范化后的既有函数类型且该位置本身接受函数值；当前协程槽位仍只支持 Copy 标量与 owned `string`，函数值槽位未开放）。违反报 `E_UNSUPPORTED`（消息 `closure values are not supported in coroutine slots in this version`）。
- 协程体内构造带捕获闭包、捕获跨 `yield` 的协程局部变量、在闭包体内使用 `yield` 均报 `E_UNSUPPORTED`（`yield is only allowed inside a (coro ...) body` 或 `closure is not supported inside coro`）；不得把协程帧槽地址泄露给闭包环境。
- 协程函数（展开后的 `NAME_new`/`NAME_next` 等）自身可调用闭包/静态函数值，但不得把闭包环境跨 `yield` 状态保存；后续阶段若扩展槽位再重新评估。

### 7.6 FFI 与 C 边界

- 闭包值与闭包类型不得出现在 `(export c)` 参数/返回、extern 声明、`.anlbind`、`lib.symbol`、`call.fnptr`、`export.fnptr` 或原生 `.anh`/`.anl.so` 公开 ABI 中：检查期报 `E_TYPE_INVALID [TYPE] closure type is not allowed in C ABI signatures`（或 `E_UNSUPPORTED` 于接口导出阶段），与既有函数类型/trait 对象 C ABI 拒绝一致。
- 闭包不能直接转成 C 函数指针或 `(extern_fn ...)`；C 回调仍通过 `(export c)` 包装函数 + `(unsafe (export.fnptr ...))` 处理。包装层可有自己的显式状态句柄并把它作为普通 C ABI 参数传入，但不能把捕获环境隐含进 C 回调，也不能把 C 指针伪造为闭包。
- FFI 调用在闭包体内按既有 `unsafe`/效果规则检查；`(safety unsafe)` 闭包调用 FFI 仍需声明其调用效果与 unsafe 上下文；安全闭包中的 FFI 调用必须位于 `(unsafe ...)` 内。
- `thread.spawn` 的工作函数仍必须是 `(fn (params u64) (ret u64) (effects ... task))` 静态函数值/无捕获闭包；带捕获闭包不能跨线程发送或作为工作函数（`E_TYPE_MISMATCH`/`E_UNSUPPORTED`）。

## 8. Core IR 降级、解释器与 LLVM 表示

### 8.1 Core 类型与指令（S1 已实现子集）

- Core 类型新增独立 `(closure [(safety unsafe)] [(regions ...)] (params TYPE...) (ret TYPE) (effects EFFECT...) (captures CAPTYPE...))`，检查器使用独立语义类别 `ANL_SEM_CLOSURE`（不复用 `ANL_SEM_FN`，也不与方法值 `(method ...)` 标记互转），携带参数/返回/效果/安全/捕获描述；`type_is_copy` 对捕获力非空闭包为 false、对无捕获规范化函数类型为 true。内部隐藏环境参数使用独立 Core 类型 `(capture-env (copy T)...)`（`ANL_SEM_CAPTURE_ENV`，只出现在 lift 函数首参与内部指令中，`.anl` 类型位置拒绝）。
- S1 仅接受安全闭包、Copy 类型按值捕获与无捕获闭包；S2 在此基础上接受 `(move NAME)` 拥有捕获（含 Copy/非 Copy/`own`/嵌套闭包）、`(move T)` 闭包/环境捕获类型、lift 捕获槽的 `capture.get` 移出与 `capture.set` 写回（旧值释放、`Copy` 槽拒绝 `E_TYPE_INVALID`）以及 `closure.drop` 按声明逆序释放拥有捕获后释放环境；S3a 接受共享 `(borrow NAME)` 捕获（类型 `(regions r0...)` + `(captures (borrow r0 T))`，环境槽存源位置指针、lift 绑定 `(ref r0 T)`、`capture.get` 返回只读引用，无运行期区域/贷款指令）；`(borrow-mut NAME)` 在 S3b-a 接受局部/值参数源并绑定 `(ref-mut r0 T)`（环境槽存源指针、`capture.get` 返回可变引用、无运行期区域/贷款指令），首版只允许同函数内直接调用/移动/drop 与标量/字段写入；S3b-b 在此基础上允许直接可变借用闭包值跨同步函数边界按值传参（顶层 `call`、`call.fn`/`call.closure` 与静态函数值 `call.indirect` 的实参/闭包参数），被调方调用/移动/drop 消费恰好一次，调用方在消费调用返回后可再次使用源位置；S3b-c 允许 lift 体内对 `(borrow-mut NAME)` 捕获重借：`(with-borrow NAME BIND BODY)` 经 `reborrow.shared` 建立临时 `(ref frame T)` 贷款、`(with-borrow-mut NAME BIND BODY)` 经 `reborrow.mut` 建立临时 `(ref-mut frame T)` 贷款并在作用域结束 `loan.end`，捕获引用访问受贷款键冲突检查（写/可变重借读冲突、共享重借写冲突报 `E_LOAN_CONFLICT`，重借绑定逃逸报 `E_LOAN_END_LIVE_REF`），非直接闭包容器传参、聚合存储、lift 体内构造内层嵌套借用捕获、按值/借用捕获外层闭包、lift 体内非 Copy move-out/drop、返回逃逸、`(safety unsafe)`、区域贷款重入、`own`/shared 借用捕获、泛型/trait/协程/FFI/`(export c)`/公开 `.anh` 等未实现或非法位置按第 10、11 节返回 `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_TYPE_MISMATCH`/`E_REGION_ESCAPE`/`E_LOAN_CONFLICT`。S3b-d 在上述基础上允许外层闭包以 `(move f)` 捕获已构造的 `(borrow-mut x)` 闭包值 `f`：外层环境 move 槽持有内层闭包值，外层 lift 体内 `call.fn f` 通过内层闭包环境调用，外层 `closure.drop`/消费调用递归释放内层闭包并结束源 `x` 的独占贷款（贷款集合随 move 捕获转移到外层闭包），源 `x` 在外层闭包存活期间继续受 `E_LOAN_CONFLICT` 保护、释放/消费后可复用；外层闭包返回/逃逸、非 Copy 捕获移出、lift 体内构造 `(borrow-mut x)` 内层捕获（即 lift 体嵌套借用）、按值/借用捕获嵌套闭包、`(own)`/shared 借用捕获、泛型/trait/协程/FFI/公开 `.anh` 等仍按稳定诊断拒绝。S3b-e 在上述基础上支持本地聚合存储 `(borrow-mut NAME)` 闭包：`(make Holder (field f f))` 结构体字段、`(make E a (field f f))` 枚举载荷与固定数组 `(array (closure ...) f)` 构造后把闭包携带的独占源贷款集合随值转移（frontend `borrowed_sources` 与 validator 状态化 `cap_loans`），支持经 `(get h f)`/结构体与枚举 `match` 提取与消费、固定数组 `with-slice-mut`+`with-index-mut` 索引提取并在作用域内消费、字段闭包 `call.fn` 与作为实参传入同步函数、显式 `(drop h)`/聚合作用域自动 drop 递归释放闭包环境并在 loan 结束后复用源变量、`set` 替换闭包、混合 Copy/move/borrow-mut 捕获、分支/循环本地聚合与嵌套外层闭包聚合存储；仍拒绝源变量在聚合存活期间读取/移动/释放/重设/共享借用或第二独占捕获（`E_LOAN_CONFLICT`）、聚合 double drop/use-after-move（`E_INIT_READ`）、结构体/枚举/数组聚合返回逃逸（`E_REGION_ESCAPE`）、对含多个 borrow-mut 闭包的聚合提取其中单个闭包（`E_UNSUPPORTED`）、match/slice 结果返回闭包（`E_UNSUPPORTED`）、按值/`(move h)` 捕获闭包聚合（嵌套捕获 `E_UNSUPPORTED`）、把聚合作为跨函数实参（S3b-i 起直接本地聚合按值同步传参已支持，见 S3b-i 注记）以及 lift 体内内层 `(borrow-mut x)` 构造与非 Copy move-out/drop/capture-as-value（S3b-f 起 lift 体内内层 `(captures (borrow-mut x))` 构造/调用/移动/本地聚合存储/drop 已支持，见 S3b-f 注记）；聚合内闭包环境布局/隐藏参数/递归 drop helper 复用既有 LLVM/解释器表示，无运行期区域/贷款指令与格式/ABI 变化。S3b-j 允许 `match` 表达式返回从枚举/结构体/result 载荷绑定、臂内字段投影提取或临时闭包表达式得到的 `(borrow-mut NAME)` 闭包值，把各分支结果携带的独占源贷款并集合并到 match 隐藏结果槽与 join 结果临时/局部（源在结果存活期保持 `E_LOAN_CONFLICT` 保护、drop/同步消费后源可复用、结果 double drop/use-after-move 为 `E_INIT_READ`、未消费为 `E_UNCONSUMED_VALUE`），并保持返回/聚合逃逸 `E_REGION_ESCAPE`、多闭包单提取 `E_UNSUPPORTED`、按值/共享捕获与 lift 内层捕获限制以及公开 `.anh`/C ABI/trait/coro/generic 拒绝不变。
- 前端将闭包表达式降级为确定性的内部顶层声明与指令：
  ```text
  ; 捕获力非空时的降级示意
  (let %env (capture.env (copy $x) (move $y) (borrow r $z) (borrow-mut r $w)))
  (let %c (closure.make %env anl_closure_<module>__<id>))
  ; 调用
  (call.closure %c %arg1 ...)
  ; 消费
  (closure.drop %c)
  ```
  - 无捕获闭包降级为 lift 函数的静态函数引用 `(let %c (fnref anl_closure_...))`（安全无区域/unsafe 标记时类型即 `(fn ...)`），复用现有 `call.indirect`/LLVM 间接调用路径。
  - 捕获力非空闭包产生内部环境对象（确定性字段布局：按捕获声明顺序，每项模式/类型/区域/对齐固定）与静态代码指针；`closure.make` 生成线性闭包值，`call.closure` 以隐藏环境参数调用 lift 函数，`closure.drop` 按逆序执行捕获释放与贷款结束并释放环境。
  - lift 函数符号 `anl_closure_<encoded-module>__<deterministic-id>` 不导出、不可被用户 `fnref` 引用（`.anl` 中为保留前缀，Core `summary`/`.anh`/`anhi` 过滤该内部符号）；S1 id 按模块内源码 lowering 顺序确定性编号，符号与两条 `emit-llvm` 逐字节一致。捕获槽访问使用内部 Core 指令 `capture.get`/`capture.set`：S1 lift 首参为隐藏 `(capture-env ...)`，环境布局为代码指针头（8 字节）加按捕获声明顺序、目标对齐排列的 Copy 槽；`capture.get` 读取槽，`capture.set` 在 S1 以 `E_UNSUPPORTED` 拒绝。
- Core parser/checker/validator 新增对上述指令与类型的独立校验：`(capture.env ...)` 的捕获模式/类型/线性；`closure.make` 的 `alloc` 效果与捕获求值顺序；`call.closure` 的实参/返回/效果/unsafe 与闭包值访问冲突；`closure.drop` 的恰好一次消费与释放。直接提交的畸形 `.anlir` 也必须在前端之前被拒绝（沿用现有统一诊断模型）。

### 8.2 参考解释器

- 解释器闭包值表示为 `{lift_fn_index, env_handle}` 或等价的不可伪造内部句柄：lift 函数进入已验证函数表，环境是解释器拥有的独立槽数组（捕获 Copy 值为拷贝、move 值为拥有的值、borrow/borrow-mut 为对源位置/帧的受控引用与贷款记录）。
- 环境分配与释放由解释器帧/堆管理；`capture.env`/`closure.make` 记录所有权与贷款，`call.closure` 按 lift 函数执行并处理返回/效果，`closure.drop` 逆序释放捕获并结束贷款；对已消费/伪造句柄/越界 lift 索引按内部错误或稳定诊断处理，不产生宿主 UB。
- 解释器构造捕获与贷款时执行与验证器一致的冲突检查，确保与原生后端相同的正反例结果；与静态函数值/方法值共享 `call.indirect` 分派但按静态类型区分。

### 8.3 LLVM 后端

- 类型映射：捕获力非空闭包值表示为指针宽度环境对象（内部结构体/堆分配）；无捕获闭包与静态函数值同为 `ptr`（函数地址）。
- 闭包环境布局按确定性字段顺序与目标 datalayout/ABI 对齐；捕获的 Copy 值内联存储，move 捕获值按类型存储，borrow/borrow-mut 捕获存储指向源位置/借用的指针及区域生命周期元数据（仅编译期使用，不进入运行时代码）。`alloc` 环境用 `calloc`/`malloc` 等价内部分配并在 `closure.drop` 释放，释放路径不得泄漏（ASan/LSan）。
- lift 函数发射为内部函数（隐藏/内部链接），签名包含隐藏环境参数与显式参数，返回类型与 `lltype` 映射一致；`call.closure` 从闭包值读取代码与环境指针并发射精确签名的间接调用；`unit` 返回沿用 `i8` 约定。
- 借用捕获的环境指针与贷款区域不得产生缺少证明的 `noalias`/`nonnull`/`dereferenceable`/`!tbaa` 假设；`(move ...)` 捕获的 move-in/move-out 使用现有零初始化/移动语义，环境释放按逆序 drop；区域/贷款冲突必须在检查/验证阶段拒绝。
- 被 `closure.make`/`fnref` 取地址的 lift 函数与函数定义不得被 `alwaysinline` 消除；确定性符号与 IR 两次输出一致，ASan/UBSan/LSan clean。

## 9. `.anh` 契约与增量/缓存哈希

- **公开接口禁止闭包类型**：v1 模块接口（`.anh` 公开函数/类型/常量/trait/impl/导出、原生 ABI `.anh`、`.anl.so` 导出符号、`anhi`/`summary` 公开签名）不得包含 `(closure ...)` 类型或闭包值。检查/导出阶段报 `E_UNSUPPORTED [INTERFACE] closure types are not allowed in module interfaces in this version`（C ABI 位置优先按第 7.6 节 `E_TYPE_INVALID [TYPE] closure type is not allowed in C ABI signatures`），退出码 `1` 且不写 `.anh`/`.anlo`/`.anl.so`/IR/二进制。
- **`.anh` 字节稳定性**：由于合法闭包是模块内部实现细节且无公开闭包类型，所有闭包程序与无闭包程序生成的传统/原生 `.anh` 内容与结构保持不变；模块内部闭包体的增加/修改不改变公开 `.anh` 契约，不向 `.anh` 引入新的必选段。若后续 ABI 扩展需要接口闭包段，必须使用可选 `(closures (abi-version 1) ...)` 段并校验闭包 ABI 版本（`ABI 版本`）：版本不兼容报 `E_FFI_ABI [FFI] unsupported closure ABI version N (expected 1)`，畸形段报 `E_TYPE_INVALID [INTERFACE] malformed closures section: ...`，本阶段不发射该段。
- **增量构建与实例缓存**：闭包 lift 声明属于模块内部代码生成指纹。后续阶段可在现有内容哈希与 trait/impl 哈希之外追加确定性字段 `closures_codegen`（SHA-256，输入为按 lift 符号名排序的规范化闭包声明：符号名、捕获模式/类型/区域、闭包类型/效果/安全、deferred 捕获初始化与函数体 Core 规范化文本；不包含私有调试信息或宿主路径）。S1 决策不新增该字段：现有构建/实例指纹已哈希规范化源码/模板文本，闭包体、捕获列表、效果或 lift 符号变化自然使 `.anlcache`/`.anlinstcache` 失效；无闭包模块缓存键、`.anh` 与 IR 逐字节不变；同一输入两次 `emit-llvm` 的 SHA-256 必须一致（由 `closures-copy-test` 断言）。
- **`.anlir` 直接输入**：Core parser/checker 对闭包类型/指令与非法段统一稳定拒绝；合法闭包模块的 `.anlir` 仅作为内部 Core 表示，不允许通过 `.anlir` 绕过接口闭包禁令。导入展开时闭包 lift 符号按模块前缀隔离，跨模块导入可见性规则与函数/类型一致，私有闭包 lift 符号不导出。
- **S4-a 互操作拒绝与 1.0 缓存审计**：1.0 仅预留 `closures_codegen` 字段而不实现，不写入 `.anh`、`.anlcache` 或 `.anlinstcache`；模块内部闭包体/捕获/效果修改仍由现有内容/模板指纹使缓存自然失效，公开 `.anh` 字节保持不变。任何 `(closures (abi-version ...))` 接口段在 1.0 均作为非法接口结构以退出码 1 拒绝（`invalid interface structure`）且不写产物；第 9 节的专用版本/畸形段诊断留待未来可选闭包 ABI 扩展，本阶段不发射也不接受该段。`.anlbind` 中的闭包类型报 `FORMAT [FFI] unknown FFI type form`，typed `lib.symbol` 报 `E_UNSUPPORTED [V16] native module symbol types must be scalar atoms`，`call.fnptr` 对闭包报 `E_TYPE_INVALID [ANL] call.fnptr requires a foreign function`。
- **S4-b 缓存指纹审计结论（1.0）**：未发现闭包相关缓存失效/误命中漏洞；不新增缓存字段、不改变 IR/ABI 字节。现有指纹覆盖范围如下：
  - `.anlcache` 构建指纹哈希编译器版本、模式/目标/CPU/clang 信息、入口展开后的规范化 `.anl` 源码（含传递导入模块）以及 trait/impl、原生库、泛型实例子清单与 manifest 解析字段；闭包签名、参数/返回/效果、捕获模式与类型（copy/move/borrow/borrow-mut）、区域、safety、布局、lift 体或符号变化都会改变规范化源码哈希使缓存失效；同一入口再次构建不会误报 `up to date`。
  - `.anlinstcache` 实例键哈希缓存格式/版本/模式/ABI/CPU/clang 信息、模板规范化 codegen 哈希、trait/impl 契约与 codegen 哈希、每个类型实参规范化文本与区域形状；模块内部具体泛型实例的闭包类型实参（captures 模式/类型、regions、safety、参数/返回/效果）变化会产生不同实例键。泛型模板/声明中的闭包在进入实例扫描前按 `E_UNSUPPORTED` 拒绝，不会写入或复用旧 `.anlinstcache`。
  - `.anh`/公开接口路径：公开闭包类型、C ABI、`lib.symbol`、`.anlbind` 与任何 `(closures ...)` 段都拒绝且不写产物；内部闭包不进入公开 `.anh`/`anhi`/`summary`，跨 copy/move/borrow/borrow-mut/unsafe/布局修改公开 `.anh` 字节保持稳定；导入模块的源码闭包修改通过展开源码与模块图哈希使依赖方缓存失效。
  - 审计证据：`tests/closures_interop_smoke.py` 实跑覆盖上述构建指纹变体、`.anlinstcache` 键变化、导入闭包编辑失效、缓存存在时的公开接口拒绝与泛型模板拒绝；`make closures-interop-test`（输出 `CLOSURES_INTEROP_OK`）为门禁。
- **MCP/文档工具**：不新增 MCP 工具、CLI 子命令或标准库模块；`anlang_check`/`anlang_run`/`anlang_native_run`/`anlang_build`/`anlang_emit_llvm` 在实现阶段自然返回闭包诊断与执行结果，`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 保持逐字节一致，MCP 标准库模块计数不变。

## 10. 错误码表与负例矩阵

### 10.1 实跑拒绝契约（阶段 0 历史表 + S1/S2 当前行为）

S1/S2 当前行为要点（完整断言见 `tests/closures_copy_smoke.py` 与 `tests/closures_move_smoke.py`）：

| S1 情形 | 错误码 / 规则 | 稳定消息 |
|---|---|---|
| 无捕获 / Copy 捕获闭包表达式与类型（模块内部） | 接受（解释器/原生执行） | 无 |
| 缺少 `(captures ...)` 或闭包类型缺少 captures | `E_TYPE_INVALID` / `ANL` 或 `TYPE` | `malformed closure: expected params, ret, effects and captures` / `malformed closure type` |
| 未知/重复捕获名 | `E_UNKNOWN_NAME`/`E_DUPLICATE_NAME`，规则 `NAME` | `unknown closure capture NAME` / `duplicate closure capture NAME` |
| 非 Copy 裸捕获 | `E_TYPE_INVALID` / `ANL` | `non-Copy capture requires explicit (move NAME), (borrow NAME) or (borrow-mut NAME)` |
| `(move NAME)` 拥有捕获、非 Copy 移动捕获、`capture.set` 可变捕获槽（仅模块内部） | 接受（解释器/原生执行） | 无 |
| `(borrow NAME)` 共享借用捕获（S3a：局部变量/函数参数源、模块内部；S3b-h：`(own T)`/`(shared T)` 句柄局部/值参数载荷 `(borrow h)` -> `(ref r0 T)`） | 接受（解释器/原生执行） | 无 |
| `(borrow-mut NAME)` 可变借用捕获（S3b-a：局部变量/值参数源、同函数直接调用/移动/drop/写字段；S3b-b：直接闭包值跨同步函数边界传参并在被调方调用/移动/drop 消费恰好一次；S3b-c：lift 体内 `with-borrow`/`with-borrow-mut` 临时共享/可变重借与 `loan.end`；S3b-d：外层闭包 `(move f)` 捕获可变借用闭包、调用/释放并延迟源独占贷款；S3b-e：本地结构体/枚举/固定数组聚合存储、字段调用/提取、显式/自动聚合 drop 转移并释放源独占贷款；S3b-f：外层 `(borrow-mut x)` lift 体内构造内层 `(captures (borrow-mut x))` 闭包、调用/移动/本地聚合存储/drop、临时独占重借贷款与源复用；S3b-g：外层闭包 `(captures (move h))` move 捕获持有 `(borrow-mut x)` 闭包的直接本地聚合（结构体字段/枚举载荷/定长数组元素，含嵌套聚合），外层 lift 体内字段路径调用内层闭包、外层 drop/跨函数消费递归释放并结束转移后的源独占贷款；S3b-h：`(own T)` 句柄载荷 `(borrow-mut h)` -> `(ref-mut r0 T)`，经 `deref`/`get`/`write` 读写载荷、重复调用、局部/参数源、drop/消费后句柄复用、跨函数同步消费与导入重写；S3b-i：本地结构体/枚举/定长数组聚合（含嵌套与多闭包聚合）按值跨同步函数边界传入 `call`/`call.fn`/`call.closure`/`call.indirect`，被调方消费参数并调用/转发，调用方源贷款在调用期保持、返回后源可复用，聚合实参移动后使用报 `E_INIT_READ`；S3b-j：`match` 表达式返回枚举/结构体/result 载荷绑定、臂内投影提取或临时构造的 `(borrow-mut NAME)` 闭包，分支结果独占贷款合并到结果临时/局部，drop/同步消费后源复用、结果双重消费/未消费稳定拒绝） | 接受（解释器/原生执行） | 无 |
| `(closure (safety unsafe) ... (captures ...)`（S3c：有捕获的 unsafe 闭包，rawptr 仅 unsafe 允许；安全上下文调用报 `E_UNSAFE_CONTEXT`） | 接受（解释器/原生执行）；安全上下文调用 `E_UNSAFE_CONTEXT` / `UNSAFE` | `call to unsafe closure requires unsafe context` |
| 安全闭包捕获/参数/返回 `rawptr` | `E_TYPE_INVALID` / `TYPE` | `raw pointer types are not allowed in closure types` |
| `(borrow-mut NAME)` lift 体内嵌套捕获的不支持形态（内层闭包被外层/其他闭包按 move/borrow/value 捕获、共享 borrow 捕获外层 borrow-mut 源、从非 borrow-mut/共享/copy/move 捕获源或外层参数构造 borrow-mut 内层、外层 owned 捕获槽 `set` 存入内层闭包）、非 Copy move-out/drop、多闭包聚合单闭包提取、slice 结果闭包（match 结果闭包 S3b-j 起已支持，见 S3b-j 注记）、按值或 `(borrow ...)` 捕获含 borrow-mut 闭包的聚合（S3b-g 起直接本地聚合的 `(move h)` 捕获已接受）、非直接/非聚合容器（如 trait/dyn 实参）跨函数传参（S3b-i 起直接本地聚合实参已接受）、聚合返回逃逸/按值或借用捕获嵌套/非 Copy 捕获移出、被调方返回逃逸或未消费/使用已 drop 闭包、调用方使用已传参闭包、无捕获 `(safety unsafe)` 闭包、泛型闭包类型/表达式 | `E_UNSUPPORTED` / `TYPE`（容器传参）等稳定诊断 | 明确的 `... not supported in this version` / `closure escapes captured region` / `use of moved local` / `owned local is not consumed before return` 消息 |
| 句柄载荷借用捕获存活期 `own.take`/`own.drop`/`shared.drop`/移动句柄/第二冲突捕获 | `E_LOAN_CONFLICT` / `V5` 或 `ANL` | `handle cannot be consumed while its payload is borrowed` / `place conflicts with an active loan` / `new loan conflicts with an active loan` |
| `(borrow-mut h)` 捕获 `(shared T)` 句柄 | `E_TYPE_INVALID` / `TYPE` | `cannot mutably borrow shared handle` |
| 移动源后再用/释放、重复 drop、调用已消费闭包 | `E_INIT_READ` / `V1` | `use of moved local` |
| 移出/释放拥有捕获、非 Copy 字段移出、修改 Copy 捕获槽 | `E_TYPE_INVALID` / `ANL` 或 `TYPE` | `cannot move out of owned closure capture; use set or return a copied value` / `cannot mutate copy capture` |
| Core `capture.set` Copy 槽或越界槽 | `E_TYPE_INVALID` / `TYPE` | `cannot mutate copy capture` / `capture slot index is out of range` |
| 缺 `alloc` 构造捕获闭包 | `E_EFFECT_MISMATCH` / `V11` | `closure construction requires alloc` |
| 闭包体未声明效果、调用点缺闭包效果 | `E_EFFECT_MISMATCH` / `V11` | `operation effect is not allowed by function declaration` / `indirect call requires effect <effect>` |
| 未消费闭包、drop 无捕获闭包、拷贝闭包 | `E_UNCONSUMED_VALUE`/`E_LINEAR_DROP`/`E_TYPE_MISMATCH` | `owned local is not consumed before return` / `value cannot be dropped` / `closure value is not Copy` |
| 修改或 drop Copy 捕获 | `E_TYPE_INVALID` / `ANL` | `cannot mutate copy capture NAME` |
| `(export c)`/C ABI 闭包类型；trait/协程槽位/协程体闭包 | `E_TYPE_INVALID`/`E_UNSUPPORTED` | `closure type is not allowed in C ABI signatures` / `closure types are not allowed in trait signatures in this version` / `closure values are not supported in coroutine slots in this version` / `closure is not supported inside coro` |
| 公开 `.anh`/`anhi` 签名闭包类型 | `E_UNSUPPORTED` / `INTERFACE` | `closure types are not allowed in module interfaces in this version` |
| 泛型声明/类型实参模板中的闭包类型或 `(closure (type-params ...))` | `E_UNSUPPORTED` / `TYPE` | `generic closures are not supported in this version` |
| 泛型 trait 约束以闭包类型实例化 | `E_TRAIT_BOUND` / `TYPE` | `no impl of trait ... for type (closure ...)` |
| 协程槽位/体内闭包与 `thread.spawn` 捕获闭包 | `E_UNSUPPORTED` / `E_TYPE_MISMATCH` | `closure values are not supported in coroutine slots in this version` / `closure is not supported inside coro` / `thread.spawn worker must be ...` |
| FFI/`.anlbind`/typed `lib.symbol`/`call.fnptr`/C ABI/公开 `.anh`/`.anl.so` 闭包或畸形 `(closures ...)` 接口段 | `FORMAT`/`E_UNSUPPORTED`/`E_TYPE_INVALID`；接口段 `invalid interface structure` | 统一退出码 1、稳定消息且不写产物（S4-a 门禁） |

下表保留阶段 0 冻结时的历史拒绝契约（测试已按 S1 更新，历史负例覆盖未删除）：

| 负例形态 | 错误码 / 规则 | 当前稳定消息 |
|---|---|---|
| `(closure ...)` 表达式 | `E_TYPE_INVALID` / `ANL` | `unknown expression form` |
| `(lambda ...)` 表达式 | `E_TYPE_INVALID` / `ANL` | `unknown expression form` |
| `(fn ...)` 表达式位置 | `E_TYPE_INVALID` / `ANL` | `unknown expression form` |
| `(capture x)` 表达式 | `E_TYPE_INVALID` / `ANL` | `unknown expression form` |
| 任意类型位置 `(closure ...)` | `E_UNKNOWN_NAME` / `NAME` | `unknown type closure` |
| `(fnref add1 (captures (move x)))` | `E_TYPE_INVALID` / `ANL` | `fnref takes a function name` |
| 导入模块中的 `(closure ...)` 类型 | `E_UNKNOWN_NAME` / `NAME` | `unknown type closure` |
| `.anlir` 类型位置中的 `(closure ...)` | `FORMAT` / `SYNTAX` | `unknown type form` |
| `.anlir` 指令位置中的 `(closure ...)` | `FORMAT` / `SYNTAX` | `unknown instruction` |

当前所有命令（`parse`/`check`/`run`/`emit-llvm`/`build`/`native-run`、`--json`）必须统一以退出码 `1` 拒绝、stdout 不输出程序结果、不写 IR/二进制、不崩溃；该契约由 `tests/closures_spec_smoke.py` 实跑断言。

### 10.2 目标语义错误码与稳定诊断（实现阶段）

| 情形 | 错误码 | 规则/阶段 | 稳定消息要点 |
|---|---|---|---|
| 闭包语法畸形、缺少 `(captures ...)`、未知捕获模式、捕获非绑定表达式、非 Copy 默认捕获、闭包类型出现 `(type-params ...)`/`(regions ...)`/`(export c)`、`rawptr` 出现在安全闭包、变异只读捕获、移出拥有捕获、`own` 载荷限制 | `E_TYPE_INVALID` | 前端/类型检查 | `malformed closure` / `non-Copy capture requires explicit ...` / `cannot mutate copy capture` / `cannot mutate shared borrow capture` / `cannot move out of owned closure capture` |
| 捕获名不存在、未绑定区域、未知 `call.fn` 目标 | `E_UNKNOWN_NAME` | 名称解析 | `unknown closure capture NAME` / `unknown region` / `unknown name` |
| 重复捕获名/捕获模式、重复区域名 | `E_DUPLICATE_NAME` | 名称/结构检查 | `duplicate closure capture NAME` / `duplicate region` |
| 实参/返回/捕获类型不匹配、闭包拷贝、闭包与 `(fn ...)`/方法值/C 指针混用、调用不安全闭包类型不匹配 | `E_TYPE_MISMATCH` | 类型检查 | `call.fn argument ...` / `closure value is not Copy` / `closure signature mismatch` |
| 闭包体效果超出声明、捕获力非空构造缺少 `alloc`、调用缺少闭包效果 | `E_EFFECT_MISMATCH` | 效果检查（V11/V12） | `operation effect is not allowed` / `closure construction requires alloc` / `indirect call requires effect` |
| 安全闭包体未包装不安全操作、调用 `(safety unsafe)` 闭包缺少不安全上下文 | `E_UNSAFE_CONTEXT` | 安全检查 | `requires unsafe context` / `call to unsafe closure requires unsafe context` |
| 移动捕获后再用、闭包 drop/调用消费后使用、捕获未初始化 | `E_INIT_READ` | 所有权验证 | `use of moved local` / `read of uninitialized local` / `use of consumed closure` |
| 捕获力非空闭包未消费、作用域退出仍存活 | `E_UNCONSUMED_VALUE` | 所有权验证 | `unconsumed closure value` |
| 对无捕获闭包/静态函数值 `drop` | `E_LINEAR_DROP` | 所有权验证 | 沿用不可释放值诊断 |
| 借用/可变借用捕获与活动贷款冲突、移动/释放被借用源、调用期借用冲突 | `E_LOAN_CONFLICT` | 贷款验证 | `place conflicts with an active loan` / `closure capture conflicts with active loan` |
| 闭包离开作用域后仍使用、贷款结束后使用捕获 | `E_LOAN_AFTER_END` | 贷款验证 | 沿用现有贷款结束诊断 |
| 闭包逃逸出捕获区域、返回借用捕获闭包 | `E_REGION_ESCAPE` | 区域验证 | `closure escapes captured region` |
| 闭包区域关系不满足、借用捕获区域短于目标 | `E_LOAN_OUTLIVES_REGION` | 区域/关系验证 | `closure capture region does not outlive` |
| 区域关闭时活动闭包贷款仍存在 | `E_LOAN_END_LIVE_REF` / `E_REGION_CLOSE_LIVE` | 区域验证 | 沿用现有区域关闭诊断 |
| 闭包出现在 C ABI/`export c`/extern/`lib.symbol`/`call.fnptr` 边界 | `E_TYPE_INVALID` / `E_UNSUPPORTED` | 类型/FFI | `closure type is not allowed in C ABI signatures` |
| 闭包出现在 `.anh`/模块公开接口/`anhi` 导出 | `E_UNSUPPORTED` | 接口导出 | `closure types are not allowed in module interfaces in this version` |
| trait 签名使用闭包类型、闭包出现在协程槽位/协程内构造、捕获 `thread.spawn`/线程发送、泛型/unsafe 目标不支持路径 | `E_UNSUPPORTED` | 检查/接口 | `closure types are not allowed in trait signatures in this version` / `closure values are not supported in coroutine slots in this version` |
| 未来 `.anh` 闭包 ABI 段版本不兼容 | `E_FFI_ABI` | 接口加载 | `unsupported closure ABI version N (expected 1)` |
| `(map ...)`、模式匹配 `match` 等不支持闭包捕获语义的位置 | 按所在位置既有码 | 检查 | 不新增未定义语法，不静默忽略 |

诊断沿用现有 `ANL_DIAG` 结构：稳定错误码、规则、源位置/跨模块源映射、期望/实际类型与位置，级联错误合并抑制，顺序确定；不得只输出自然语言而无错误码，也不得泄漏内部索引/宿主地址/工具名。任何新错误码都必须同步 `docs/DIAGNOSTICS.md` 与错误码目录门禁，本规格不新增闭包专属错误码，优先复用现有码。

### 10.3 负例与边界矩阵（实现阶段测试要求）

| ID | 场景 | 预期 |
|---|---|---|
| C01 | 非 Copy 值默认 `NAME` 捕获 | `E_TYPE_INVALID` |
| C02 | `(move x)` 后再次使用/捕获 `x` | `E_INIT_READ` |
| C03 | `(borrow x)` 后移动/释放/可变借用 `x` | `E_LOAN_CONFLICT` |
| C04 | `(borrow-mut x)` 后读取/借用 `x`，或两个可变借用捕获 | `E_LOAN_CONFLICT` |
| C05 | 借用捕获闭包返回/逃逸源作用域 | `E_REGION_ESCAPE` |
| C06 | 闭包存活期间 `own.take`/`own.drop` 被借用句柄 | `E_LOAN_CONFLICT` |
| C07 | 捕获力非空闭包作用域结束未消费 | `E_UNCONSUMED_VALUE` |
| C08 | 闭包消费后再次 `call.fn`/`drop` | `E_INIT_READ` |
| C09 | 修改 Copy/共享借用捕获、移出拥有捕获 | `E_TYPE_INVALID` |
| C10 | 闭包体效果超出声明/构造缺 `alloc`/调用缺效果 | `E_EFFECT_MISMATCH` |
| C11 | 安全闭包未包裹原始操作、调用不安全闭包缺 `unsafe` | `E_UNSAFE_CONTEXT` |
| C12 | 闭包用于 `(export c)`/extern/FFI/`.anh` 公开接口 | `E_TYPE_INVALID` / `E_UNSUPPORTED` |
| C13 | 闭包用于 trait 签名/协程槽位/协程体构造/`thread.spawn` | `E_UNSUPPORTED` / `E_TYPE_MISMATCH` |
| C14 | 捕获名重复/未知、区域未声明、实参/返回类型不符 | `E_DUPLICATE_NAME` / `E_UNKNOWN_NAME` / `E_TYPE_MISMATCH` |
| C15 | 无捕获闭包与静态 `fnref` 互操作、闭包拷贝 | 前者正例；拷贝报 `E_TYPE_MISMATCH` |

## 11. 分阶段实现路线图与每阶段门禁

以下阶段按依赖顺序拆分；每个阶段必须同时提交实现、解释器与原生双后端测试（逐步启用，不再以 `E_UNSUPPORTED` 代替真实语义）、文档更新与同步检查。门禁命令中带 `make closures-*-test` 的目标在对应实现阶段随实现新增并接入 Makefile/CI/`scripts/check_sync.py`/`docs/AI_TOOLING.md`；阶段 0 只新增并运行 `closures-spec-test`。

**S1 实现注记（2026-12-24）**：首个 Copy 捕获垂直切片已落地，覆盖第 11 节阶段 1–4 的 Copy/无捕获子集：`.anl` 前端 lift 与类型检查、Core `(closure ...)`/`(capture-env ...)` 类型与 `capture.env`/`capture.get`/`capture.set`/`closure.make`/`call.closure`/`closure.drop` 指令、checker/validator 线性与效果、解释器与 LLVM 原生后端、`anl_imports` 闭包体调用/类型重写、公开接口与原生 ABI 拒绝。S1 门禁 `make closures-copy-test`（`tests/closures_copy_smoke.py`，输出 `CLOSURES_COPY_OK`）覆盖 0/1/N Copy 捕获、重复借用调用、传参/返回/聚合/`if` 逃逸、drop/未消费/拷贝/缺 `alloc`/效果传播/参数返回类型/未实现形态拒绝、`.anlir` 正反例、导入重写、双后端逐行对拍、ASan/LSan、两次 `emit-llvm` SHA-256 一致与无闭包模块 IR/`.anh` 字节不变。S1 不新增 `closures_codegen` 字段（现有源码/模板哈希已使含闭包模块自然失效缓存，无闭包字节不变）；`(move/borrow/borrow-mut)`、可变捕获/`capture.set`、非 Copy 后续语义、`(safety unsafe)`、泛型闭包、trait/协程/FFI/公开 `.anh` 闭包形态在 S1 时明确拒绝；S2 已把 `(move ...)` 与 `capture.set` 替换为真实语义（见 S2 注记），其余留给 S3/S4。

**S2 实现注记（2026-12-24）**：拥有捕获与可变状态切片已落地：`.anl` 前端支持 `(move NAME)`（Copy/非 Copy/`own`/嵌套闭包）捕获、源变量移动标记、lift 内 move 捕获本地绑定与返回点 `capture.set` 恢复、`set NAME` 重初始化拥有捕获槽（先释放旧值）、Copy 字段投影与 `with-borrow` 读取、移出拥有捕获（返回、传值、非 Copy 字段、`drop`、嵌套闭包再 move）与修改 Copy 捕获的稳定 `E_TYPE_INVALID` 拒绝；Core parser/checker/validator 支持 `(capture-env (move T)...)`、`capture.get` 对 move 槽的移出语义、`capture.set` 槽写入（仅 move 槽，消费值临时量）及拥有捕获线性状态；解释器移出/写回槽位、逆序释放拥有捕获并检测重复 drop/已消费闭包；LLVM 后端按声明顺序布局 Copy/move 槽、`capture.get` 移出后清零槽、`capture.set` 先 drop 旧槽再写新值、`closure.drop`/闭包 drop helper 按逆序释放拥有捕获并处理空槽/递归释放环境。S2 门禁 `make closures-move-test`（`tests/closures_move_smoke.py`，输出 `CLOSURES_MOVE_OK`）覆盖可变 Copy 计数、非 Copy 结构体字段/整体 set、借用读取、混合捕获顺序、嵌套闭包、聚合自动 drop、分支/循环构造与释放、效果传播、返回/传参签名、导入重写、Core `.anlir` 正例与 `own` 捕获/替换一次释放、逆序 drop IR 顺序断言、移动后使用/重复 drop/未消费/移出捕获/缺 `alloc`/效果/不支持形态/公开接口拒绝、双后端逐行对拍、ASan/LSan、两次 `emit-llvm` SHA-256 一致与无闭包模块 IR/`.anh` 字节不变；`(borrow ...)`/`(borrow-mut ...)`、`(safety unsafe)`、区域/贷款、泛型/trait/协程/FFI/公开 `.anh` 闭包形态继续明确拒绝，留给 S3/S4。

**S3a 实现注记（2026-12-24）**：共享借用捕获最小垂直切片已落地：`.anl` 前端接受局部变量/函数参数 `(borrow NAME)`（只读 `(ref r0 T)` 引用绑定，按声明顺序生成确定性区域 `r0..`）、拒绝 `(borrow-mut NAME)`/`(safety unsafe)`/字段或聚合捕获语法/`own`/`shared` 句柄借用/逃逸返回/公开 `.anh`/泛型/trait/协程/FFI；Core closure 类型携带 `(regions r0...)` 与 `(captures (borrow r0 T))`，`capture-env`/lift 环境使用指针槽（不复制值、不发射运行期 `region.open`/`region.close`/`borrow.*`/`loan.end`），`capture.get` 返回 `(ref r0 T)`，`capture.set` 对共享借用槽稳定报 `E_TYPE_INVALID` `cannot mutate shared borrow capture`；checker/validator 校验区域声明（未知/重复/保留名）、`capture.env` 借用初始化与冲突、静态贷款经 `closure.drop`/聚合 `drop`/同步调用参数结束，源位置在闭包存活期移动/释放/重绑报 `E_LOAN_CONFLICT`，返回或聚合逃逸报 `E_REGION_ESCAPE` `closure escapes captured region <r>`；解释器以受控引用值持有源位置指针、LLVM 以指针槽存储源地址且禁止对借用指针添加无依据 alias 属性；S3a 门禁 `make closures-borrow-test`（`tests/closures_borrow_smoke.py`，输出 `CLOSURES_BORROW_OK`）覆盖正反例、`.anlir` 正例与 Core 负例、导入重写、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致及无闭包模块 IR/`.anh` 字节不变；S3b-a 可变借用捕获最小切片已落地（见下）。

**S3b-a 实现注记（2026-12-30）**：可变借用捕获最小垂直切片已落地：`.anl` 前端接受局部变量/值参数 `(borrow-mut NAME)`（`(ref-mut r0 T)` lift 绑定、确定性 `r0..` 区域、环境指针槽、无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end`），支持同一函数内直接 `call.fn`/移动绑定/`drop` 与标量/结构体整体写入及字段读取；Core closure/capture-env 类型与指令携带 `(borrow-mut r0 T)`，`capture.get` 返回 `(ref-mut r0 T)`，`capture.set` 对可变借用槽稳定报 `E_TYPE_INVALID` `cannot mutate borrow-mut capture`；首版拒绝跨函数传参（S3b-b 注记解禁）、聚合存储（本地 struct/enum/array 聚合存储由 S3b-e 注记解禁）、lift 体内构造内层嵌套借用捕获、lift 体内非 Copy move-out/drop/重借出、`own` 句柄借用（`E_UNSUPPORTED`）与 `shared` 句柄可变借用（`E_TYPE_INVALID`），共享借用闭包的只读/冲突规则不退化（S3b-d 起外层闭包 `(move f)` 嵌套捕获可变借用闭包已支持，内层 lift 体内构造仍拒绝）；checker/validator 以 `is_mut` 独占贷款跟踪源位置在闭包存活期的读取/写入/移动/释放/重借冲突（`E_LOAN_CONFLICT`），`closure_has_move_captures()` 同时识别 `MOVE` 与 `BORROW_MUT` 以独占访问闭包，支持经投影解引用位置的字段写入并在首版拒绝 Core 跨函数/聚合/嵌套/逃逸（跨函数传参由 S3b-b 注记解禁）；解释器持有可变引用与源槽指针、LLVM 复用指针槽并把源位置标记为取址；S3b-a 门禁 `make closures-borrow-mut-test`（`tests/closures_borrow_mut_smoke.py`，输出 `CLOSURES_BORROW_MUT_OK`）覆盖正反例、`.anlir` 正例与 Core 负例、导入重写、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致及无闭包模块 IR/`.anh` 字节不变；区域贷款重入、其余 S3b 子集与 S4 仍待实现。

**S3b-b 实现注记（2026-12-31）**：可变借用闭包跨同步函数边界传参垂直切片已落地：`.anl` 前端允许直接 `(borrow-mut ...)` 闭包值作为顶层 `call`、`call.fn`（闭包参数与静态函数值 `call.indirect` 路径）与 `call.closure` 的实参传入同步函数，被调方可将闭包参数作为闭包值调用/移动/drop 并恰好消费一次，调用方源位置的独占贷款在闭包存活期间继续由 `E_LOAN_CONFLICT` 强制、在消费调用返回后结束并可再次使用源位置；前端在顶层调用与 `call.fn` 参数消费后释放临时捕获贷款（修复 `call.fn`/`call.indirect` 后源仍显示活跃贷款的问题），`call.trait`/`call.dyn` 实参仍按既有消息拒绝；Core/validator 对 `call`、`call.indirect`、`call.closure` 实参仅放行直接闭包值（非直接聚合/容器仍报 `passing borrow-mut closures across functions is not supported in this version`），消费实参时停用挂接在实参临时值上的捕获贷款并清空 `cap_loans`，调用方使用已消费闭包/重复 drop、被调方未消费参数/使用已 drop 闭包/返回参数逃逸、被调方聚合存储（本地 struct/enum/array 聚合存储由 S3b-e 注记解禁）与嵌套捕获、调用方源读取/写入/移动/释放/共享借用冲突均保持既有稳定诊断（`E_INIT_READ`/`E_UNCONSUMED_VALUE`/`E_REGION_ESCAPE`/`E_UNSUPPORTED`/`E_LOAN_CONFLICT`）；lower Core 区域/捕获元数据、闭包环境指针槽隐藏参数、解释器与 LLVM 后端表示不变，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令且不新增 `noalias`/`nonnull`/`dereferenceable` 等缺少证明属性；S3b-a 门禁已把跨函数正例转为双后端测试并补充跨函数负例，新增 S3b-b 专用门禁 `make closures-borrow-mut-call-test`（`tests/closures_borrow_mut_call_smoke.py`，输出 `CLOSURES_BORROW_MUT_CALL_OK`）覆盖顶层/`call.fn`/`call.closure`/`fnref`/链式/参数源/循环/混合捕获与导入重写正例、上述负例、`.anlir` 正反例、导入重写、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、lower 元数据与无非法 alias 属性、无闭包模块 IR/`.anh` 字节不变；区域贷款重入、多闭包聚合提取/聚合实参等聚合限制、嵌套捕获、返回逃逸、`own`/shared 借用捕获、泛型/trait/协程/FFI/公开 `.anh` 等其余 S3b/S4 子集仍按规格拒绝。

**S3b-c 实现注记（2026-12-31）**：可变借用捕获闭包重借垂直切片已落地：`.anl` 前端接受 lift 体内对 `(borrow-mut NAME)` 捕获的 `(with-borrow NAME BIND BODY)`（临时只读 `(ref frame T)` 贷款，Core `reborrow.shared`）与 `(with-borrow-mut NAME BIND BODY)`（临时独占 `(ref-mut frame T)` 贷款，Core `reborrow.mut`），在 `BODY` 结束后生成 `loan.end`；重借绑定支持标量读写、结构体整体写入、Copy 字段 `get` 投影与作用域结束后的源写回，写操作对闭包捕获源与调用方可见，顺序/分支/循环重借、混合捕获顺序、跨函数被调闭包与导入重写保持双后端一致；重借作用域内对捕获的读写/共享视图写入/嵌套冲突重借/字段访问按既有 `E_LOAN_CONFLICT`/`E_TYPE_INVALID` 拒绝，重借绑定逃逸报 `E_LOAN_END_LIVE_REF`，非 Copy move-out/drop/capture-as-value 保持原 `E_UNSUPPORTED` 稳定诊断；Core `reborrow.shared` 接受 `(ref ...)`/`(ref-mut ...)` 源、`reborrow.mut` 仍仅接受 `(ref-mut ...)` 源，无来源贷款的捕获引用重借按 `@handle:` 源引用键登记贷款以与 `deref`/`store` 冲突检查一致；解释器与 LLVM 复用既有指针降级，无运行期 `region.open`/`region.close` 或新 alias 属性。S3b-c 门禁 `make closures-borrow-mut-reborrow-test`（`tests/closures_borrow_mut_reborrow_smoke.py`，输出 `CLOSURES_BORROW_MUT_REBORROW_OK`）覆盖上述正例、冲突/嵌套/逃逸/非 Copy 负例、`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、lower 元数据、无非法 alias 属性与无闭包模块 IR/`.anh` 字节不变；S3b-a 与 S3b-b 门禁同步将原重借拒绝负例升级为正例/冲突负例并补充断言。

**S3b-d 实现注记（2027-01-01）**：外层闭包 `(move f)` 捕获嵌套可变借用闭包垂直切片已落地：`.anl` 前端允许外层闭包以 `(move f)` 捕获已构造的直接闭包值 `f`（其类型包含顶层或嵌套 `(captures (borrow-mut r T))`），把 `f` 的 `borrowed_sources` 贷款记录转移到外层闭包 temp/变量（源变量 `borrow_loan_count`/`borrow_mut_loan_count` 保持到外层释放或消费调用结束），lift 体内按常规 move 捕获恢复/`call.fn f` 调用路径执行且外层 `closure.drop` 经既有递归 drop helper 释放内层闭包；`call`/`call.fn`/`call.closure` 仅放行直接闭包值（含外层闭包）作为参数并保持非直接容器拒绝，`type_first_borrow_closure_region` 递归捕获类型使外层闭包返回/逃逸报 `E_REGION_ESCAPE`；Core validator 对 `capture.env (move P)` 放行直接 `ANL_SEM_CLOSURE` 操作数，把被移动闭包携带的 `cap_loans` 与原 `(borrow r P)`/`(borrow-mut r P)` 源贷款合并挂接到外层环境 temp（`closure.make`→`store` 继承到外层闭包局部，`closure.drop`/被调方消费调用/`drop` 结束该贷款并清空临时 `cap_loans`），`type_first_borrow_region`/`type_escapes_rec` 递归捕获类型使 `.anlir` 外层闭包返回逃逸稳定报 `E_REGION_ESCAPE`；嵌套内层 `(borrow-mut x)` 构造（lift 体 `nested_capture_inner`）、外层闭包按值/借用捕获、聚合存储（本地 struct/enum/array 聚合存储由 S3b-e 注记解禁）、非 Copy move-out/drop/capture-as-value、缺 `alloc`（外层构造需要 `alloc`）、`(safety unsafe)` 安全上下文调用、`own`/shared 句柄借用、泛型/trait/协程/FFI/公开 `.anh` 等仍保持既有稳定诊断；解释器与 LLVM 复用既有闭包环境/递归 drop 布局与隐藏环境参数，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无运行期格式/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-d 门禁 `make closures-borrow-mut-nested-test`（`tests/closures_borrow_mut_nested_smoke.py`，输出 `CLOSURES_BORROW_MUT_NESTED_OK`）覆盖主正例（调用、重复调用、释放后源复用）、混合捕获/分支/循环/三层 move 链/unsafe 外层/跨函数传参与被调方构造/导入重写、上述稳定负例、Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、lower 元数据与无非法 alias 属性、无闭包 IR/`.anh` 字节不变；S3b-a/S3b-b 门禁同步把原外层嵌套捕获负例升级为双后端正例并补充外层使用已移动/源冲突/未消费/Core 负例，`nested_capture_inner` 保持 `E_UNSUPPORTED` 负例。S3b 其余子集（区域贷款重入、多闭包部分聚合提取/聚合实参、`own`/shared 借用捕获等）与 S4 仍按规格拒绝。

**S3b-e 实现注记（2027-01-01）**：本地聚合存储可变借用闭包垂直切片已落地：`.anl` 前端放开 `(make Holder (field f f))` 结构体字段、`(make E a (field f f))` 枚举载荷与 `(array (closure ...) f)` 固定数组的 borrow-mut 闭包值存储，并把闭包 `borrowed_sources` 记录经 `make.*`/`let`/`move`/`store`/`set` 传播到聚合值；`(get h f)`、结构体/枚举 `match` 字段绑定与固定数组 `with-slice-mut`+`with-index-mut` 索引+`deref` 提取把对应聚合值的贷款记录转移到提取闭包并允许在作用域内调用/消费/释放，显式 `drop` 与作用域自动 drop 经既有递归 drop helper 释放闭包环境；前端拒绝聚合多闭包提取、slice 结果闭包（match 结果闭包 S3b-j 起已支持，见 S3b-j 注记）、按值/`move` 捕获聚合、聚合跨函数实参及 lift 体内内层构造与非 Copy move-out/drop/capture-as-value。Core/validator 把 `cap_loans` 从函数级静态表改为按 CFG 状态复制/并集（`local_caps`/`temp_caps`），`make.*`/`store` 合并聚合内贷款，`move` 整值/投影/`deref` 在移动值持有全部聚合闭包时转移贷款并清空源槽（持有多个闭包而仅提取单个时稳定 `E_UNSUPPORTED`），`drop`/`closure.drop`/消费调用结束时停用并清理，支持跨 `if`/循环/`match` 分支状态；补充 named struct/enum 的 borrow-mut 捕获检测、`expr_sem_type` 的 `variant`/`result.ok-place` 投影类型与 `type_first_borrow_region` 递归返回逃逸检查；解释器 `move` 移出后清空源位置以对齐 LLVM 部分移动 drop 语义。LLVM/解释器复用既有闭包环境指针槽、递归 drop helper 与隐藏环境参数，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无运行期格式/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-e 门禁 `make closures-borrow-mut-aggregate-test`（`tests/closures_borrow_mut_aggregate_smoke.py`，输出 `CLOSURES_BORROW_MUT_AGGREGATE_OK`）覆盖上述结构体/枚举/数组正例、字段与跨函数调用、`get`/`match`/索引提取、drop/set/分支/循环/嵌套聚合/导入重写、源冲突/重复 drop/移动后使用/聚合返回逃逸/多闭包提取/按值或 move 捕获聚合/聚合实参/match 与 slice 结果闭包负例、`.anlir` 正例与 Core 负例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256、lower 元数据与无运行期 region/loan 指令/无非法 alias 属性、无闭包 IR/`.anh` 字节不变；S3b-a/S3b-b/S3b-d 门禁同步把原聚合存储拒绝负例升级为双后端/正例并补充聚合源冲突/逃逸/double drop 等负例，`nested_capture_inner` 与 lift 体内内层捕获保持 `E_UNSUPPORTED` 负例（S3b-f 起该形态已升级为双后端正例，见 S3b-f 注记）。S3b 其余子集（区域贷款重入、`own`/shared 借用捕获、完整聚合捕获等）与 S4 仍按规格拒绝。


**S3b-f 实现注记（2027-01-01）**：外层 lift 体内嵌套内层可变借用闭包切片已落地：`.anl` 前端允许在外层闭包 `(borrow-mut x)` 的 lift 体内构造内层闭包 `(captures (borrow-mut x))`；内层捕获类型取外层 `(ref-mut r0 T)` 绑定的底层 `T` 并生成新区域（确定性 `r0` 起点）与 `(capture-env (borrow-mut r T))` 类型，lift 降低为 `capture.env (borrow-mut r (deref %outer_ref))`——外层帧的独占捕获引用被临时重借为内层环境指针槽中的独占贷款（无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令），贷款以 `@handle:` 引用键进入验证器既有 `cap_loans`/`local_caps`/`temp_caps` 状态传播，内层闭包调用/移动绑定/本地结构体与枚举聚合存储（复用 S3b-e 路径）/显式 drop/作用域聚合自动 drop/跨函数同步传参与导入重写均保持双后端逐行一致；内层 drop/消费结束独占贷款后外层 `x` 可再次读写/借用，内层存活期间外层 `x` 的读取/写入/字段访问/重借/按值移动/释放报 `E_LOAN_CONFLICT`；内层闭包返回/聚合返回逃逸报 `E_REGION_ESCAPE`，use-after-drop/double-drop/use-after-move/未消费保持 `E_INIT_READ`/`E_UNCONSUMED_VALUE`，内层闭包被外层闭包按 move/borrow/value 捕获、外层 owned 捕获槽 `set` 存内层、从非 borrow-mut/共享/copy/move 捕获源或外层参数构造 borrow-mut 内层、共享 borrow 捕获外层 borrow-mut 源按稳定 `E_UNSUPPORTED [TYPE] nested closure captures of borrow-mut closures are not supported in this version` 拒绝，外层构造缺 `alloc` 报 `E_EFFECT_MISMATCH [V11] closure construction requires alloc`；Core parser 扩展 `capture.env` 贷款位置允许 `(deref %TEMP)`，checker 对 `capture.env` borrow-mut 操作数执行写权限检查（经共享引用/共享载荷拒绝 `cannot mutate through an immutable reference`），validator `capture.env` 位置类型改用 `expr_sem_type` 覆盖 deref 投影并把内层捕获贷款并入状态化 `cap_loans`；解释器与 LLVM 复用既有 `(deref %TEMP)` 位置降级、环境指针槽与隐藏环境参数，无运行期格式/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-f 门禁 `make closures-borrow-mut-inner-test`（`tests/closures_borrow_mut_inner_smoke.py`，输出 `CLOSURES_BORROW_MUT_INNER_OK`）覆盖主正例（重复调用、drop 后外层复用、确定性 IR、lower 元数据与无运行期 region/loan 指令）、作用域聚合自动 drop、顺序内层闭包、移动本地后 drop、结构体/枚举聚合存储、结构体字段源写、外层多 borrow-mut 捕获、闭包参数+Copy 捕获混合、三层嵌套、循环、跨函数传递与导入重写正例，上述稳定负例、`.anlir` 正例与 Core 负例（源冲突、重复 drop、返回逃逸、共享引用可变化拒绝、缺 `alloc`）、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、无非法 alias 属性、无闭包 IR/`.anh` 字节不变与门禁接线检查；S3b-a/aggregate/nested 门禁把原 `nested_capture_inner`/`nested_inner_lift_capture` 拒绝负例升级为双后端正例并补充内层逃逸/源冲突/按外层捕获等新负例，`nested_smoke` 命令矩阵改为锁定内层被外层闭包捕获的新拒绝；S3b 其余子集（区域贷款重入、`own`/shared 借用捕获、完整聚合捕获等）与 S4 仍按规格拒绝。

**S3b-g 实现注记（2027-01-01）**：外层闭包 move 捕获可变借用闭包聚合垂直切片已落地：`src/text/frontend.c` 允许非 lift 上下文中的外层闭包以 `(move h)` 捕获类型包含 borrow-mut 闭包的直接本地聚合值（结构体字段/枚举载荷/定长数组元素，`type_contains_borrow_mut_closure` 递归扫描），复用 S3b-d 的 `borrowed_sources` 记录转移：聚合变量携带的源贷款集合在捕获构造时转入外层闭包 temp/变量（源变量 `borrow_loan_count`/`borrow_mut_loan_count` 保持到外层闭包 `drop`/消费调用结束），外层 lift 体内 `h` 作为普通拥有值经既有 S3b-e 字段路径 `(call.fn (get h f))` 调用内层闭包（重复调用支持），外层 `closure.drop`/跨函数消费调用经既有递归 drop helper 释放聚合与每个内层闭包环境并结束全部转移贷款；lift 体内对含 borrow-mut 闭包聚合的 `(move h)` 捕获、按值/共享借用捕获此类聚合、`set` 向 owned 捕获槽存入此类值保持 `E_UNSUPPORTED [TYPE] nested closure captures of borrow-mut closures are not supported in this version` 稳定拒绝，外层 lift 体内对 move 捕获聚合的 `get`/`match` 提取按既有 `cannot move out of owned closure capture` 拒绝，并新增前端守卫：move 捕获聚合经 `with-index-mut`/`with-slice-mut` 的 `(deref ...)` 非 Copy 移出提取同样拒绝（修复 move 捕获聚合二次调用读取已移出槽位的健全性缺口）；`src/validate/validate.c` 对 `capture.env (move P)` 放行携带非空 `cap_loans` 集合的聚合位置（与 S3b-d 直接闭包值情形并列）：贷款集合随 `(move P)` 并入外层环境 temp 的 `cap_loans`（`closure.make`→`store` 继承到外层闭包局部），外层闭包存活期间源读取/写入/释放/共享借用与第二独占捕获报 `E_LOAN_CONFLICT`，`closure.drop`/被调方消费调用/`drop` 恰好一次结束贷款并清空捕获集合，Core `.anlir` 的外层闭包返回逃逸经 `type_first_borrow_closure_region` 递归捕获类型报 `E_REGION_ESCAPE`；解释器与 LLVM 复用既有闭包环境/递归 drop 布局与隐藏环境参数，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无运行时布局/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-g 门禁 `make closures-borrow-mut-outer-agg-test`（`tests/closures_borrow_mut_outer_agg_smoke.py`，输出 `CLOSURES_BORROW_MUT_OUTER_AGG_OK`）覆盖结构体/枚举/数组/嵌套聚合正例（字段调用、重复调用、混合 Copy 捕获、外层闭包再存入本地聚合并提取、跨函数消费后源复用、导入重写）、上述稳定负例、Core `.anlir` 正反例（drop-only 与字段调用 lift 体、源冲突/重复 drop/use-after-move/未消费/返回逃逸）、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、lower 元数据与无运行期 region/loan 指令、无非法 alias 属性、无闭包 IR/`.anh` 字节不变与门禁接线检查；S3b-a/S3b-e 门禁把原聚合 move 捕获拒绝负例升级为双后端正例并补充按值/共享借用捕获替换负例；S3b 其余子集（区域贷款重入、`own`/shared 借用捕获、完整聚合捕获等）与 S4 仍按规格拒绝。


**S3b-h 实现注记（2027-01-01）**：`(own T)`/`(shared T)` 句柄载荷借用捕获垂直切片已落地：`.anl` 前端 `src/text/frontend.c` 允许 `(borrow NAME)`/`(borrow-mut NAME)` 捕获 `(own T)` 与 `(shared T)` 句柄局部/值参数（`(borrow-mut NAME)` 对 `(shared T)` 保持 `E_TYPE_INVALID [TYPE] cannot mutably borrow shared handle`），捕获类型与闭包类型取句柄载荷 `T`（而非 `(own T)`/`(shared T)`），lift 绑定为 `(ref r0 T)` / `(ref-mut r0 T)`，并按既有 `borrow_loan_count`/`borrow_mut_loan_count` 与 `borrowed_sources` 机制在闭包存活期保护源句柄；checker `src/validate/check.c` `check_capture_env_op` 对句柄局部 `(borrow r P)`/`(borrow-mut r P)` 取 `place_type->inner` 作为环境槽类型，并对 `(borrow-mut r (deref %h))` 的 `shared` 句柄临时量同样报 `cannot mutably borrow shared handle`，`capture.get` 相应返回 `(ref r T)`/`(ref-mut r T)`；验证器 `src/validate/validate.c` 复用 `cap_sites` 贷款键（`$h` 或 `@handle:%h`）与 `check_handle_loan_conflict`，`own.take`/`own.drop`/`shared.drop` 对句柄临时量报 `E_LOAN_CONFLICT [V5] handle cannot be consumed while its payload is borrowed`，`$h` 移动/释放报 `place conflicts with an active loan`，第二冲突捕获报 `new loan conflicts with an active loan`，`closure.drop`/跨函数消费调用结束贷款后句柄可复用；解释器 `src/eval/eval.c` 与 LLVM `src/backend/llvm.c` 的 `capture.env` 借用句柄时取句柄载荷单元格（LLVM 从句柄局部 alloca `load ptr`），环境指针槽与 lift `(ref r T)`/`(ref-mut r T)` 读写载荷，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无新增 `noalias`/`nonnull`/`dereferenceable` 属性、无 IR/ABI 格式变化；标准闭包规则（共享借用捕获只读 `cannot mutate shared borrow capture NAME`、返回/逃逸 `E_REGION_ESCAPE`、double drop/use-after-move `E_INIT_READ`、未消费 `E_UNCONSUMED_VALUE`、缺 `alloc` `E_EFFECT_MISMATCH`、公开 `.anh`/C ABI/trait/协程/泛型闭包拒绝）保持不变；S3b-h 门禁 `make closures-borrow-mut-handle-test`（`tests/closures_borrow_mut_handle_smoke.py`，输出 `CLOSURES_BORROW_MUT_HANDLE_OK`）覆盖 `(own T)` 的 `(borrow h)`/`(borrow-mut h)` 与 `(shared T)` 的 `(borrow h)` 读写载荷、混合捕获、重复调用、局部/参数源、drop/消费后复用、跨函数同步消费、导入重写、上述稳定负例、Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、无非法 alias 属性、无闭包 IR/`.anh` 字节不变与门禁接线检查；S3a/S3b-a 门禁将原 `own_borrow_capture`/`own_handle_capture` 拒绝负例升级为双后端正例并补充 `(borrow-mut shared)`/`own.take` 冲突等真负例，fuzz 语料增加句柄借用正例与句柄移动冲突负例；S3b 其余子集（区域贷款重入、完整聚合捕获等）与 S4 仍按规格拒绝。

**S3b-i 实现注记（2027-01-01）**：持有 `(borrow-mut NAME)` 闭包的本地聚合跨同步函数实参切片已落地：`src/text/frontend.c` 的 `reject_nested_borrow_mut_call_arg` 经 `type_is_borrow_mut_closure_carrier` 放行直接本地结构体/枚举/定长数组（含嵌套与多闭包聚合）作为 `call`/`call.fn`/`call.closure`/`call.indirect`（静态函数值）实参，调用方先把聚合移动到实参临时量并把 `borrowed_sources` 转移到调用后的临时捕获贷款（`release_temp_borrows` 在同步调用返回后释放，源变量恢复可用而聚合变量已移动）；被调方聚合参数作为拥有局部参数消费（显式 `(drop h)` 或作用域自动 drop），可经 `(get h f)`/struct 与 enum `match`/数组 slice+index 提取并调用闭包、链式转发或直接 drop，多闭包聚合单闭包提取在 `get`/deref/match 路径按类型闭包计数拒绝（不再依赖参数/局部是否有 `borrowed_sources`）。`src/validate/validate.c` 的 `validator_reject_borrow_mut_container` 放行 `ANL_SEM_NAMED` 非 opaque struct/enum 与 `ANL_SEM_ARRAY` 实参，`call`/`call.indirect`/`call.closure` 消费实参临时量、停用并清空其 `temp_caps` 捕获贷款（调用前源访问保持 `E_LOAN_CONFLICT`、调用后源可复用）；`transfer_move_cap_loans` 在无 `cap_loans` 的聚合参数上仍按类型闭包计数拒绝多闭包单提取（修复参数聚合多闭包提取穿透缺口）。`call.trait`/`call.dyn` 聚合实参、callee 返回/逃逸聚合、未消费参数、调用方 use-after-move、源冲突、按值/共享借用捕获聚合与公开 `.anh`/C ABI/trait/coro/generic 闭包保持既有稳定诊断；解释器与 LLVM 复用既有聚合值传参、递归 drop helper 与闭包环境指针槽布局，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无运行期布局/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-i 门禁 `make closures-borrow-mut-agg-arg-test`（`tests/closures_borrow_mut_agg_arg_smoke.py`，输出 `CLOSURES_BORROW_MUT_AGG_ARG_OK`）覆盖 struct/enum/array/nested 正例、`get`/match/index 调用、链式转发、重复调用、混合 Copy/直接闭包实参、作用域 auto-drop、多闭包聚合整体 drop、`call.fn` 闭包参数与 `fnref`/`call.indirect`、导入重写、上述稳定负例、Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 emit-llvm SHA-256、无运行期 region/loan 指令、无非法 alias 属性、无闭包 IR/`.anh` 字节不变与门禁接线检查；S3b-a/S3b-b/S3b-e/S3b-g 门禁同步把原聚合实参拒绝负例升级为双后端正例并补充传入聚合 use-after-move 与 callee 返回逃逸负例。S3b 其余子集与 S4 仍按规格拒绝。
**S3b-j 实现注记（2027-01-02）**：`match` 表达式返回可变借用闭包切片已落地：`.anl` 前端允许 `match` 分支结果返回从枚举/结构体/result 载荷绑定（如 `(match e (a f2) f2 (b f3) f3)`）、臂内 `(get ...)` 字段投影提取或临时闭包表达式构造的 `(borrow-mut NAME)` 闭包值，`lower_match_expr` 删除旧 `returning borrow-mut closures from match expressions is not supported in this version` 拒绝；`emit_bind_from_place` 在模式绑定提取闭包时从共享 match 槽克隆 `borrowed_sources` 贷款计数，`match_emit_branch_tail` 把各分支结果临时量的捕获贷款并集累加到 match 结果贷款集合后释放分支副本，join 时释放 match 槽原始贷款并在 joined 临时量恢复并集贷款，使接收 `let`/局部绑定或后续 `call` 继续受源独占保护；`result.ok` 构造临时量与 `call.fn` 直接临时闭包调用（补充 `closure.drop` 与临时贷款释放）同样传播/结束贷款；`src/validate/validate.c` 对 `result.make-ok` 传递 `cap_loans` 并复用既有 `store`/`move`/分支 `local_caps`/`temp_caps` 状态合并，将 match 隐藏结果槽与 joined 临时/接收局部的独占贷款正确传递、恰好一次结束并将源恢复可用。源在结果存活期读取/写入/移动/释放/共享借用/第二独占捕获报 `E_LOAN_CONFLICT`（前端 `ANL` 或验证器 `V5`），结果 use-after-move/double drop 报 `E_INIT_READ`，未消费结果报 `E_UNCONSUMED_VALUE`，函数返回或聚合返回逃逸报 `E_REGION_ESCAPE`，多闭包聚合单闭包提取保持 `E_UNSUPPORTED`，缺 `alloc`、按值/共享借用捕获、lift 体内层捕获限制与公开 `.anh`/C ABI/trait/coro/generic 拒绝保持不变；解释器与 LLVM 复用既有闭包环境/隐藏参数/递归 drop helper，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令、无运行期布局/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-j 门禁 `make closures-borrow-mut-match-test`（`tests/closures_borrow_mut_match_smoke.py`，输出 `CLOSURES_BORROW_MUT_MATCH_OK`）覆盖枚举/结构体/result match 结果正例、臂内投影与临时闭包、循环/分支/混合 Copy/本地结构体与数组/直接与跨函数消费/导入重写、上述稳定负例、Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 emit-llvm SHA-256、无运行期 region/loan 指令、无非法 alias 属性、无闭包 IR/`.anh` 字节不变与门禁接线检查；S3b-a/S3b-e 门禁原 `agg_match_result_closure`/`match_result_closure` 拒绝负例已升级为双后端正例并补充源冲突/逃逸/重复 drop 真负例。S3b 其余子集与 S4 仍按规格拒绝。

**S3c 实现注记（2026-12-30）**：unsafe 闭包最小垂直切片已落地：`.anl` 前端与 Core `(closure (safety unsafe) ...)` 类型/表达式携带 safety，lift 函数带 `(safety unsafe)`；安全闭包仍拒绝 rawptr 参数/返回/捕获（`E_TYPE_INVALID` `raw pointer types are not allowed in closure types`），有捕获的 unsafe 闭包允许 rawptr 按现有规则捕获与操作；在 `(unsafe ...)` 或 `(safety unsafe)` 函数中可调用 unsafe 闭包，普通上下文调用报 `E_UNSAFE_CONTEXT [UNSAFE]` `call to unsafe closure requires unsafe context`；safe/unsafe 闭包类型不相等，互相传参/返回/赋值报 `E_TYPE_MISMATCH`。前端、Core parser、checker 与 validator 复用 `anl_safety_form_is_unsafe`/`anl_decl_is_unsafe`/`anl_closure_type_is_unsafe`/`anl_safety_permits_rawptr` 共享判定；解释器与 LLVM 复用既有闭包环境布局与隐藏环境参数，不增加运行期 safety 位，不把无捕获 unsafe 闭包改写为 `(fn ...)`（当前以 `E_UNSUPPORTED` `unsafe closures without captures are not supported in this version` 拒绝）；公开 `.anh`/`anhi`、C ABI/`export c`、trait 签名仍拒绝闭包类型，泛型/协程/FFI 互操作仍属 S4。S3c 门禁 `make closures-unsafe-test`（`tests/closures_unsafe_smoke.py`，输出 `CLOSURES_UNSAFE_OK`）覆盖正反例、rawptr 捕获许可/拒绝、unsafe 调用上下文、safe↔unsafe mismatch、`.anlir` 正反例、导入重写、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致及无闭包模块 IR/`.anh` 字节不变。

**S4-a 实现注记（2026-12-30）**：互操作拒绝契约与负例/审计门禁已落地（不改语言语义、不开放 ABI、不新增缓存字段）：S4-a 门禁 `make closures-interop-test`（`tests/closures_interop_smoke.py`，输出 `CLOSURES_INTEROP_OK`）覆盖泛型模板/函数/类型实参与 `(closure (type-params ...))`、trait 约束、协程槽位/体内与 `thread.spawn`、FFI/`lib.symbol`/`call.fnptr`/`.anlbind`/C ABI/原生 `.anl.so`/公开 `.anh`/`anhi`/导入 `.anh`/畸形 `(closures ...)` 接口段与 `.anlir` 段的统一稳定诊断和无产物契约；源码导入的内部闭包保持双后端逐行对拍与 ASan/LSan 清洁，内部闭包体修改使构建缓存失效而公开 `.anh` 字节不变、`.anh`/`anhi`/`summary` 过滤 `closure`/`anl_closure_`/`closures_codegen` 内部符号；`closures_codegen` 1.0 仅预留不实现，公开 ABI 保持不变。模块内部具体泛型实例以闭包类型作类型实参的现有行为未在 S4-a 修改，留待 S4-b 决策是否需要统一支持或拒绝。

**S4-b 实现注记（2026-12-30）**：缓存指纹审计与 1.0 文档边界已落地（不改语言语义、不开放 ABI、不新增缓存字段）：核实 `.anlcache` 规范化源码/展开导入哈希、`.anlinstcache` 模板/类型实参/区域形状键、模块图哈希、trait/impl 契约与 `.anh` 公开拒绝路径均已覆盖闭包签名、捕获模式/类型（copy/move/borrow/borrow-mut）、unsafe safety、布局与 lift 体变化，未发现真实缓存失效或误命中漏洞；S4-b 决策保持模块内部具体泛型实例以闭包类型作类型实参的既有单态化行为并在文档与测试中显式锁定（不进入 `.anh` 公开接口/模板）。`tests/closures_interop_smoke.py` 新增变体审计：六种闭包形态（copy/move/borrow/borrow-mut/unsafe/布局签名）构建指纹互异且公开 `.anh` 字节一致并拒绝泄露 `closure`/`anl_closure_`/`closures_codegen`；导入源码闭包修改使入口构建缓存失效；五种泛型闭包类型实参（copy/move/unsafe/签名/捕获类型）产生互异 `.anlinstcache` 键；存在有效缓存时公开接口闭包变更仍按 `E_UNSUPPORTED [INTERFACE]` 拒绝且不覆盖既有 `.anh`，泛型模板闭包在 `check`/`build` 均拒绝且不复用旧缓存；`closures_codegen` 与 `(closures ...)` 在 1.0 继续保持仅预留不实现。


**S6 实现注记（2026-12-31）**：闭包 fuzz/负例语料门禁 `make closures-fuzz-test`（`tests/closures_fuzz_smoke.py`，输出 `CLOSURES_FUZZ_OK` 与 `closures fuzz smoke ok`）已落地：固定种子（`0x5EED0F0C`/`0x5EED0F0D`）生成与变异 `.anl` 闭包源语料，覆盖 Copy/move/borrow/borrow-mut/unsafe 捕获、嵌套闭包、畸形与截断捕获/参数列表、非法类型/效果、超长捕获/参数/效果列表与深层嵌套边界；每个拒绝输入要求退出码 1、稳定诊断码且无 IR/二进制产物，接受输入校验 `emit-llvm`/`lower` 确定性；Core `.anlir` 闭包类型与 `capture.env`/`closure.make`/`call.closure`/`closure.drop`/`capture.get`/`capture.set` 畸形语料要求稳定 `E_*` 拒绝且无产物；14 个有界有效闭包程序覆盖双后端逐行对拍、ASan/LSan 预加载清洁运行、两次 `emit-llvm` SHA-256 一致与无闭包模块 IR/`.anh` 字节稳定。闭包调用微基准与二进制大小门禁以及 `.anh` 专项畸形输入扩展/文档收敛见后续注记。

**S6 性能与二进制大小门禁注记（2026-12-31）**：闭包调用微基准与二进制大小门禁 `make closures-bench-test`（`tests/closure_bench_smoke.py`，输出 `CLOSURES_BENCH_OK` 与 `closures bench smoke ok`）已落地，不依赖预装 libasan、不使用解释器计时：固定生成并 `anlangc build -O2` 编译 5 个等价原生程序（静态 `fnref` 基线、Copy 捕获闭包、move 捕获闭包、共享 borrow 捕获闭包、可变 borrow-mut 捕获闭包），每个程序在原生循环内执行 5,000,000 次同一 xor/add 递推并用 `std.time.monotonic_ns` 计时，输出 checksum 与循环耗时；9 轮交错运行校验 checksum 非空、跨变体一致且等于 Python 参考值，报告各变体 min/median 与每轮 closure/static 比值，门禁要求 min per-round 比值 `<= 6.0x`（本地正常 min 约 1.6x–2.2x，并发压力下最高约 2.9x，保留约 2x 余量；median 仅报告不作硬阈值，避免共享 CI 调度噪声误报）；二进制大小比较静态与各捕获闭包可执行文件的 `stat().st_size`，要求增长 `<= max(4096, 5% of static)` 字节，并二次重建断言大小确定一致；门禁自带合成失败自检（比值超限、二进制增长超限、输出 checksum 不一致、重建大小不确定均必须被拒绝）；实测与阈值记录于 `docs/BENCHMARKS.md`、`docs/SECURITY_TESTING.md`。阶段 6 剩余 `.anh` 专项畸形输入扩展与文档收敛见下一条注记。

**S6 `.anh` 畸形输入语料与文档收敛注记（2027-01-01）**：S6 最后一项 `.anh` 专项畸形输入扩展已并入 `make closures-fuzz-test`（`tests/closures_fuzz_smoke.py`，输出 `CLOSURES_FUZZ_OK` 与 `closures fuzz smoke ok`），不新增独立门禁步骤；固定种子 `0x5EED0F0E` 的 92 个固定 `.anh` 接口用例（含 4 个无闭包合法基线：传统函数-only/含结构体/含公开常量与原生含结构体接口，均验证 `.anl` 消费方导入 `check ok` 与 `emit-llvm`/`lower` 确定性，并全部验证 `anh --check` 通过；同步修复 `anh --check` 对传统 `.anh` 类型条目比较时取错名称字段导致含类型接口误报不一致的缺陷，并由传统含结构体基线锁定）与 88 个拒绝用例，覆盖公开 `.anh` 函数参数/返回、结构体字段、枚举载荷、嵌套数组、move/borrow/unsafe 闭包类型、闭包常量与 trait 段中的闭包（传统与原生接口，稳定 `E_UNSUPPORTED` 或既有接口结构/常量拒绝，消息与诊断码逐例断言），畸形 `(closures)`/`(closures (abi-version 1|99))`/重复或畸形字段与函数字段中的 `(closures ...)`，错误 `anh` 版本/根 opcode/缺 types/functions/module 段/重复或未知段/截断/垃圾/空文件/NUL/截断 UTF-8/深层嵌套/畸形类型与声明超限，重复或未知函数字段/参数/函数名，畸形/重复/溢出常量，以及原生 `abi`/`layout`/`target`/`compiler-version`/`contract-hash`/`codegen-hash` 元数据与 `(abi ...)` 放置/重复段错误；每个拒绝用例经真实 `.anl` 消费方 `anlangc check` 导入断言退出码 1、稳定诊断码（`E_*` 或 `FORMAT`）与消息、无崩溃/信号/超时/sanitizer 输出，`emit-llvm`/`build` 不写 IR/二进制/缓存产物，并在适用处断言 `anh --check` 退出码 1 且输出稳定拒绝诊断；同种子 120 个固定种子变异覆盖三个合法 `.anh` 种子（传统函数-only、传统含结构体、编译器生成的原生含结构体接口，插入/删除/替换/截断/字节翻转），断言无崩溃/超时、退出码仅 0/1、拒绝必带稳定诊断码、被接受的变异校验 `check ok` 与确定性 IR/lower。阶段 6 要求的 fuzz/负例语料（`.anl`/Core `.anlir`/`.anh`）、闭包调用微基准/二进制大小门禁、文档/技能/MCP 同步与 `docs/LANGUAGE_COMPLETION.md` 能力矩阵缺口说明收敛均已完成；闭包特性本身仍按规格将未实现的 S3b 其余子集与 S4 其余子集留在 S3/S4，未验证的 ASan/LSan 预加载由既有门禁在具备 libasan 的环境执行，open issues #1/#2/#3/#4/#109 仍 OPEN。

### 阶段 0：规格与拒绝契约（已完成）

- 产出：`docs/CLOSURES.md`（本文）、`tests/closures_spec_smoke.py`、`make closures-spec-test`、CI/AI_TOOLING/CHANGELOG/check_sync/STDLIB 同步；`docs/ANL_FORMAT.md` 与 `docs/LANGUAGE_COMPLETION.md` 指向本规格并保留「尚未实现」缺口记录。
- 门禁（必须全部通过）：

```sh
make -j4
make closures-spec-test
make docs-drift-test
make test
make sync-test
make consistency-test
```

- 验收：文档必需章节/关键词/错误码/路线图标题/链接与同步面校验通过；当前编译器对 `(closure ...)`/`(lambda ...)`/`(fn ...)` 表达式、`(closure ...)` 类型、`(fnref NAME (captures ...))` 与导入模块形态统一稳定拒绝（退出码 `1`、无产物、无崩溃）；现有静态函数值、借用/区域与 trait/方法值正例在解释器与 LLVM 原生双后端输出一致并通过 ASan/LSan。

### 阶段 1：前端语法、类型与捕获检查

- 范围：`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`（及必要头文件/`src/validate/semantic.h`），解析 `(closure ...)`、捕获列表、闭包类型与环境类型表示；实现第 2–6 节的结构/名称/类型/效果/unsafe/所有权/贷款/区域静态检查；执行路径暂以显式 `E_UNSUPPORTED` 拒绝或仅支持解析/检查，不生成运行代码。
- 变更文件：`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/text/parser.c`（如需 Core 类型语法）、`include/anlangc/` 头文件、`docs/ANL_FORMAT.md`、`tests/closures_syntax_smoke.py`、Makefile/CI/sync 文档。
- 门禁：`make closures-syntax-test`（新增）、`make closures-spec-test`（同步更新阶段状态/当前拒绝表）、`make test`、`make docs-drift-test`、`make sync-test`、`make consistency-test`。
- 验收：正例解析/类型检查通过（解释器/原生执行路径若未实现则以明确 `E_UNSUPPORTED` 拒绝），C01–C14 所有静态错误码与 `--json`/全命令矩阵稳定一致，无崩溃/泄漏/产物。

### 阶段 2：Core IR 降级与验证

- 范围：`src/text/frontend.c` 降级 `capture.env`/`closure.make`/`call.closure`/`closure.drop` 与 `anl_closure_` lift 声明；`src/text/parser.c` Core 文本类型/指令与 opcode 白名单；`src/validate/check.c`、`src/validate/validate.c` 校验线性/捕获/贷款/效果/unsafe；确定性符号与布局；`.anlir` 往返与畸形 Core 负例。
- 变更文件：`src/text/frontend.c`、`src/text/parser.c`、`src/validate/check.c`、`src/validate/validate.c`、`docs/CORE_IR.md`、`docs/CORE_TEXT.md`、`docs/VALIDATOR.md`、`docs/ANL_FORMAT.md`、`docs/CLOSURES.md`、测试与同步面。
- 门禁：`make closures-core-test`（新增）、`make closures-syntax-test`、`make test`、`make consistency-test`、`make safety-test`、`make closures-spec-test`。
- 验收：`lower` 输出结构化闭包指令与确定性 lift 符号；手写 `.anlir` 正/负例通过同一验证器；闭包类型/指令未泄漏到解释器/LLVM 未验证路径；无闭包模块既有 IR/Core 输出不变。

### 阶段 3：参考解释器执行

- 范围：`src/eval/eval.c` 实现闭包值 `{lift_fn_index, env}`、捕获环境分配/初始化/逆序释放、`call.closure` 调用/返回/效果、`closure.drop` 与贷款结束；`call.fn` 统一分派；解释器帧/堆管理与错误路径清理。
- 变更文件：`src/eval/eval.c`、`include/anlangc/`（如需要求值接口）、`tests/closures_interp_smoke.py`、相关文档/同步面。
- 门禁：`make closures-interp-test`（新增）、`make closures-core-test`、`make test`、`make consistency-test`（新增闭包代表用例）、`make sanitize`。
- 验收：Copy/move/borrow/borrow-mut 捕获、可变捕获规则、嵌套闭包、闭包返回/聚合存储、`own`/区域生命周期与贷款冲突正反例；解释器输出确定性与错误路径清理（ASan/LSan）；C01–C15 语义负例与错误码稳定。

### 阶段 4：LLVM 原生后端与双后端一致性

- 范围：`src/backend/llvm.c` 实现闭包环境布局/分配/释放、lift 函数内部链接与隐藏环境参数、`capture.env`/`closure.make`/`call.closure`/`closure.drop` lowering、确定性符号与 IR、`alwaysinline` 取地址保护、无缺少依据的 alias 假设（issue #1）；`capture.env`/闭包值在 `if`/`match`/数组/结构体中传递。
- 变更文件：`src/backend/llvm.c`、`docs/LLVM_BACKEND.md`、`tests/closures_backend_smoke.py`、`tests/closures_parity_smoke.py`、相关文档/同步面。
- 门禁：`make closures-backend-test`（新增）、`make closures-parity-test`（新增）、`make closures-interp-test`、`make consistency-test`、`make region-parity-test`、`make llvm-own-region-test`、`make sanitize`、`make safety-test`。
- 验收：解释器与 clang 原生逐行输出/退出码一致；ASan/LSan/UBSan 无泄漏/错误；两次 `emit-llvm` SHA-256 一致；无闭包模块与静态函数值 IR 回归不变；闭包捕获区域/`own`/贷款逃逸正负例双后端一致。

### 阶段 5：泛型、trait 方法值、协程、FFI 与接口/哈希互操作

- 范围：泛型单态化中的闭包类型替换与 lift 实例化、bounds/trait 求解；`call.fn` 与 trait 方法值的统一调用分派（语义不混合）；协程/FFI/export/`thread.spawn` 拒绝路径与诊断；`.anh` 公开接口拒绝与 `closures_codegen` 实例缓存/构建指纹（第 9 节）；`src/abi/dual_abi.c` 与 `src/main.c` 接口/缓存路径（如需要）；模块导入/私有符号隔离。
- 变更文件：`src/text/check.c`、`src/text/frontend.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/abi/dual_abi.c`、`docs/GENERICS.md`、`docs/TRAITS_OBJECTS.md`、`docs/COROUTINES.md`、`docs/C_FFI.md`、`docs/DUAL_ABI.md`、`docs/ANL_FORMAT.md`、`docs/CLOSURES.md`、测试与同步面。
- 门禁：`make closures-interop-test`（新增）、`make generics-parity-test`、`make generics-instcache-test`、`make traits-object-method-value-test`、`make traits-instcache-test`、`make dual-abi-test`、`make ffi-test`、`make closures-spec-test`、`make docs-drift-test`、`make sync-test`。
- 验收：泛型闭包实例/缓存失效与确定性；trait 方法值回归不变；协程/FFI/导出/`.anh` 公开接口闭包形态稳定拒绝且不写产物；无闭包模块 `.anh` 与缓存键逐字节不变；`.anh` 版本/畸形段策略按第 9 节测试。

### 阶段 6：安全、fuzz、性能与文档收敛（issue #4）

- 范围：闭包负例语料与畸形输入 fuzz（Core/AST/`.anh`/`.anlir`）、ASan/UBSan/LSan 清理、贷款/区域/移动负例回归、闭包调用微基准与二进制大小门禁（对比静态 `fnref` 与等价捕获闭包，设定可接受阈值并检查无回归）、文档/技能/MCP 同步更新、`docs/LANGUAGE_COMPLETION.md` 能力矩阵缺口收敛（仅在双后端正/负/安全测试齐备后更新状态）。
- 门禁：`make closures-fuzz-test`（新增）、`make closures-bench-test`（新增）、`make fuzz-test`、`make fuzz-gate-test`、`make safety-test`、`make sanitize`、`make bench`、`make closures-parity-test`、`make closures-slots-test`（如新增槽位/扩展）、`make closures-spec-test`、`make docs-drift-test`、`make sync-test`、`make consistency-test`。
- 验收：所有负例稳定诊断且无崩溃/泄漏；性能基线与二进制大小门禁通过并记录证据；文档同步检查全绿；`LANGUAGE_COMPLETION.md` 中「没有闭包语法」缺口按真实实现状态更新，未验证项显式标注而非伪造完成。

## 12. 非目标、风险与同步清单

### 12.1 非目标（v1 之外）

- 隐式捕获、隐式 clone/复制非 Copy 值、自动引用计数或 GC 环境。
- 闭包跨 C ABI/FFI 传递、闭包与 C 函数指针自动互转、C 回调捕获环境。
- 闭包自动实现 trait、闭包转 `(dyn Trait)`、闭包类型作为 trait 方法签名公开类型。
- 闭包值进入协程槽位、跨线程发送或作为 `thread.spawn` 工作函数。
- 闭包作为 `.anh` 公开接口类型、跨模块 `.anh` 闭包类型导入/导出、闭包动态库 ABI 导出。
- 闭包体 `yield`、嵌套 `coro`、闭包内声明 `(type-params ...)`/trait/impl/顶层项、可恢复闭包消费（consuming closure）等未来扩展；需要时另行设计并更新本规格。

### 12.2 风险与缓解

| 风险 | 缓解 |
|---|---|
| 环境指针别名与生命周期导致悬空/UB | 复用区域/贷款/所有权验证器；借用捕获显式贷款、逃逸报 `E_REGION_ESCAPE`；issue #1 要求原生无缺少依据 alias 属性 |
| 捕获求值顺序/重复释放/泄漏 | 固定从左到右捕获构造、逆序 drop、线性恰好一次消费；ASan/UBSan/LSan 双后端测试 |
| 闭包调用可变捕获与重入产生别名 | 独占/共享借用规则、调用期访问检查、不可 Copy 闭包值；解释器确定性拒绝、原生不发射无依据 `noalias` |
| `.anh`/缓存字节漂移或增量失效不完整 | 公开接口禁止闭包类型；`closures_codegen` 在 1.0 仅预留不实现且对无闭包模块省略；构建/实例缓存用规范化源码、模板与闭包类型实参哈希覆盖闭包变体；两次输出哈希比对、变体指纹与负例篡改测试 |
| 与泛型/trait/方法值/协程/FFI 组合复杂 | 按阶段拆分互操作矩阵，每阶段双后端与回归门禁；方法值语义保持不变并共用内部调用路径 |
| issue #4 安全/fuzz/性能要求未闭环 | 阶段 6 专用负例语料/fuzz/闭包调用微基准与二进制大小门禁（`make closures-fuzz-test`、`make closures-bench-test`）并接入 CI，未验证项显式记录 |

### 12.3 同步清单

每次修改本规格或后续实现闭包时，必须同步更新并运行对应门禁：

- 文档：`docs/CLOSURES.md`、`docs/ANL_FORMAT.md`、`docs/FUNCTION_VALUES.md`、`docs/CORE_IR.md`、`docs/CORE_TEXT.md`、`docs/VALIDATOR.md`、`docs/LLVM_BACKEND.md`、`docs/GENERICS.md`、`docs/TRAITS_OBJECTS.md`、`docs/COROUTINES.md`、`docs/C_FFI.md`、`docs/DUAL_ABI.md`、`docs/DIAGNOSTICS.md`、`docs/LANGUAGE_COMPLETION.md`、`docs/AI_TOOLING.md`、`CHANGELOG.md`
- 工具与同步：`Makefile`、`.github/workflows/ci.yml`、`scripts/check_sync.py`、`mcp/anlang_mcp.py`（如需工具描述/资源，但不新增闭包专用工具或标准库模块）、项目技能文档 `anlang/SKILL.md` 与 `anlang-dev/SKILL.md`
- 标准库文档：`docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 必须逐字节一致；标准库模块列表与 MCP `List <N> standard library modules` 计数保持一致（当前 70 个模块；本规格不新增模块）
- 测试：`tests/closures_spec_smoke.py`（当前门禁，输出 `CLOSURES_SPEC_OK`）以及阶段 1–6 新增的双后端/负例/ASan/LSan/fuzz/性能测试（含 `tests/closure_bench_smoke.py`，输出 `CLOSURES_BENCH_OK`）；不得削弱既有 `make test`、`make consistency-test`、`make docs-drift-test`、`make sync-test` 覆盖。

### 12.4 验证命令（阶段 0 与 S1 当前可执行）

```sh
make -j2
make closures-spec-test
make closures-copy-test
make closures-interop-test
make closures-fuzz-test
make closures-bench-test
make closures-borrow-mut-test
make closures-borrow-mut-call-test
make closures-borrow-mut-reborrow-test
make closures-borrow-mut-nested-test
make closures-borrow-mut-aggregate-test
make closures-borrow-mut-inner-test
make closures-borrow-mut-outer-agg-test
make closures-borrow-mut-handle-test
make docs-drift-test
make test
make sync-test
make consistency-test
make sanitize
```

成功标记：`CLOSURES_SPEC_OK` / `closures spec smoke ok`、`CLOSURES_COPY_OK` / `closures copy smoke ok`、`CLOSURES_BORROW_MUT_CALL_OK` / `closures borrow mut call smoke ok`、`CLOSURES_BORROW_MUT_REBORROW_OK` / `closures borrow mut reborrow smoke ok`、`CLOSURES_BORROW_MUT_NESTED_OK` / `closures borrow mut nested smoke ok`、`CLOSURES_BORROW_MUT_AGGREGATE_OK` / `closures borrow mut aggregate smoke ok`、`CLOSURES_BORROW_MUT_INNER_OK` / `closures borrow mut inner smoke ok`、`CLOSURES_BORROW_MUT_OUTER_AGG_OK` / `closures borrow mut outer agg smoke ok`、`CLOSURES_BORROW_MUT_HANDLE_OK` / `closures borrow mut handle smoke ok`、`CLOSURES_BORROW_MUT_AGG_ARG_OK` / `closures borrow mut agg arg smoke ok`、`CLOSURES_BORROW_MUT_MATCH_OK` / `closures borrow mut match smoke ok`、`CLOSURES_INTEROP_OK` / `closures interop smoke ok`、`CLOSURES_FUZZ_OK` / `closures fuzz smoke ok` 与 `CLOSURES_BENCH_OK` / `closures bench smoke ok`。
