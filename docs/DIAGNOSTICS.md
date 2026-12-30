# 编译器诊断错误码目录

本目录扫描 `src/` 中的全部 `E_` 错误码（当前 33 个，权威映射位于
`include/anlangc/diag.h` 与 `src/diag/diag.c`），为每个错误码记录名称、触发条件、
最小可复现负例，以及解释器/原生后端/前端检查阶段的一致行为。

门禁：`make diagnostics-catalog-test`（`tests/diagnostics_catalog_smoke.py`）。

## 约定

- 检查阶段错误（`.anl` 前端、Core parser、checker、validator、FFI binding）都发生在解释器
  与 LLVM 后端之前：`anlangc check`、`run`、`emit-llvm`、`native-run` 以及 FFI 命令
  `ffi-check`、`ffi-run`、`ffi-emit-llvm` 均以非零退出码拒绝，并输出
  `E_<CODE> [RULE] at 行:列: 消息`；`--json` 输出的 `code` 字段与错误码相同。
  原生后端不会收到被拒绝的程序，也不会生成输出文件。
- 运行时错误 `E_CONTROL_FLOW` 只在解释器求值阶段产生语言级诊断；`check` 可以通过，
  `native-run` 以运行时 trap/abort 终止（非零退出）。
- `E_INDEX_UNPROVEN` 仍声明在诊断枚举与名称表中，但当前 `src/` 没有发射点（保留码）。
  它的条目显式标注跳过原因；若后续加入发射点，门禁会要求补齐可触发示例。
- 每个条目的“示例模式”是机器可读字段：`check` 运行 `check`/`run`/`emit-llvm`（及可用
  时的 `native-run`），`ffi` 运行三条 FFI 命令，`runtime` 验证检查通过后解释器诊断与
  原生 trap，`reserved` 检查无发射点并显式打印 skip。
- 若宿主缺少 `clang` 等工具或处于非 Linux 平台，门禁会在对应原生/FFI 检查处输出显式
  `SKIP:` 行并计入跳过统计；不会伪装为已执行。

## `E_UNKNOWN_NAME`

- **名称**: 未知名 / unknown name
- **阶段**: 前端与名称检查（`ANL` / `NAME`）
- **触发条件**: 引用不存在的函数、类型、字段或未导入/不可见符号。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在前端或检查阶段以 `E_UNKNOWN_NAME` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_unknown_name)
  (fn main (params) (ret unit) (effects)
    (let f (fnref no_such_fn))
    (return)))
```

## `E_DUPLICATE_NAME`

- **名称**: 重名 / duplicate name
- **阶段**: 解析与名称检查（`NAME`）
- **触发条件**: 同名声明重复，或类型参数/字段/函数使用保留前缀等冲突名称。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在解析/检查阶段以 `E_DUPLICATE_NAME` 拒绝，不进入执行或代码生成。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_duplicate_name)
  (type struct Box (type-params (T T)) (field value T))
  (fn main (params) (ret unit) (effects) (return)))
```

## `E_TYPE_MISMATCH`

- **名称**: 类型不匹配 / type mismatch
- **阶段**: 前端与类型检查（`ANL` / `TYPE`）
- **触发条件**: 实参/返回值/操作数的类型、数量或函数值签名与签名声明不一致。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在类型检查阶段以 `E_TYPE_MISMATCH` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_type_mismatch)
  (fn add_one (params (x u32)) (ret u32) (effects)
    (return (add x (const u32 1))))
  (fn main (params) (ret u32) (effects)
    (return (call.fn (fnref add_one) (const u32 1) (const u32 2)))))
```

## `E_TYPE_INVALID`

- **名称**: 非法类型或类型形式 / invalid type
- **阶段**: 前端、Core parser 与类型检查（`ANL` / `TYPE`）
- **触发条件**: 类型位置语法非法、空/错位泛型参数、在 C ABI 位置使用函数类型、S1/S2 闭包畸形形态（缺/未知/重复捕获、非 Copy 裸捕获、修改或 drop Copy 捕获、移出或 drop 拥有捕获、非 Copy 字段移出、Core `capture.set` Copy 槽或越界槽、闭包类型出现在 `(export c)`/C ABI 等）等非法类型形式；稳定消息包括 `malformed closure ...`、`non-Copy capture requires explicit (move NAME), (borrow NAME) or (borrow-mut NAME)`、`cannot mutate copy capture NAME`、`cannot move out of owned closure capture; use set or return a copied value`、`capture slot index is out of range`、`closure type is not allowed in C ABI signatures`。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在解析/类型检查阶段以 `E_TYPE_INVALID` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_type_invalid)
  (fn f (type-params ()) (params) (ret unit) (effects) (return))
  (fn main (params) (ret unit) (effects) (return)))
```

## `E_PLACE_INVALID`

- **名称**: 非法位置操作 / invalid place
- **阶段**: 前端与类型检查（`TYPE`）
- **触发条件**: 需要可寻址位置的指令（如 `addr`/`ptr.addr`/字段投影）收到常量、临时值或非结构体位置，或常量下标越界。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在检查阶段以 `E_PLACE_INVALID` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_place_invalid)
  (fn main (params) (ret u32) (effects)
    (let p (unsafe (addr (const u32 1))))
    (return (const u32 0))))
```

## `E_UNSUPPORTED`

- **名称**: 不支持的语言特性 / unsupported
- **阶段**: 前端、Core parser 与检查/验证（`TYPE` / `V3` / `FFI`）
- **触发条件**: 保留或未实现的语法/类型（如 `i128`/`u128`、trait 方法体/泛型 trait/关联项、顶层 `where`、不支持的 FFI 形式、1.x 可变全局声明 `(var ...)`/`(global ...)`/`(static ...)`/`(mutable ...)`（顶层、导入模块与函数内统一消息 `mutable global declarations are not supported in AnLang 1.x`））；S1/S2 未实现的闭包捕获模式 `(borrow/borrow-mut)`、`(safety unsafe)`、区域/泛型捕获，以及 trait 签名/协程槽位/协程体/公开 `.anh` 接口中的闭包形态也返回 `E_UNSUPPORTED`（消息包含 `... not supported in this version`、`closure types are not allowed in trait signatures in this version`、`closure values are not supported in coroutine slots in this version`、`closure is not supported inside coro`、`closure types are not allowed in module interfaces in this version`）。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在进入解释器或后端前以 `E_UNSUPPORTED` 拒绝，不产生输出文件。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_unsupported)
  (fn main (params (x i128)) (ret unit) (effects) (return)))
```

## `E_INIT_READ`

- **名称**: 读取未初始化/已移动值 / init read
- **阶段**: 所有权验证器（`V1` / `V2`）
- **触发条件**: 读取未初始化局部、读取已移动局部或重复消费已消费的所有权临时值。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_INIT_READ` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_init_read)
  (type struct S (field x u32))
  (fn main (params) (ret u32) (effects)
    (let s (make S (field x (const u32 1))))
    (let t s)
    (return (get s x))))
```

## `E_PARTIAL_MOVE`

- **名称**: 部分移动后使用聚合 / partial move
- **阶段**: 所有权验证器（`V1`）
- **触发条件**: 聚合的某个字段已被移动/部分初始化后，整体移动或使用该聚合。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_PARTIAL_MOVE` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_partial_move)
  (types (type struct pair (field a u32) (field b u32)))
  (functions (fn f (params) (ret unit) (effects) (locals (s pair))
    (blocks (block @entry (let %0 (const u32 1))
      (let %1 (const u32 2))
      (let %2 (make.struct pair (field a %0) (field b %1)))
      (store $s %2) (let %3 (move (field $s a)))
      (let %4 (move $s)) (return))))))
```

## `E_STORE_INITIALIZED`

- **名称**: 覆盖已初始化位置 / store initialized
- **阶段**: 所有权验证器（`V3`）
- **触发条件**: 未释放/未移动旧值就向已初始化局部或其子位置写入。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_STORE_INITIALIZED` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_store_initialized)
  (functions (fn f (params) (ret unit) (effects)
    (locals (x u32))
    (blocks (block @entry (let %0 (const u32 1))
      (store $x %0) (store $x %0) (return))))))
```

## `E_LOAN_CONFLICT`

- **名称**: 借用贷款冲突 / loan conflict
- **阶段**: 所有权与借用验证器（`V5` / `V6`）
- **触发条件**: 活动贷款与新的共享/独占借用、读写或父贷款使用重叠，或所有者被移动。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_LOAN_CONFLICT` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_loan_conflict)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (borrow.shared !a frame $x))
      (let %1 (borrow.mut !b frame $x))
      (loan.end !b) (loan.end !a) (return))))))
```

## `E_LOAN_END_LIVE_REF`

- **名称**: 贷款结束时仍有存活引用 / loan end live ref
- **阶段**: 借用验证器（`V6`）
- **触发条件**: `loan.end` 结束时派生引用仍存活，或函数返回时仍有活动贷款。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_LOAN_END_LIVE_REF` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_loan_end_live_ref)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry (let %0 (borrow.shared !a frame $x))
      (loan.end !a) (drop %0) (return))))))
```

## `E_LOAN_AFTER_END`

- **名称**: 使用已结束贷款的引用 / loan after end
- **阶段**: 借用验证器（`V6`）
- **触发条件**: 结束不活动的贷款，或在贷款结束后使用引用。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_LOAN_AFTER_END` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_loan_after_end)
  (functions (fn f (params (x u32)) (ret unit) (effects)
    (blocks (block @entry (let %0 (borrow.shared !a frame $x))
      (loan.end !a) (loan.end !a) (return))))))
```

## `E_LOAN_OUTLIVES_REGION`

- **名称**: 贷款超出区域有效期 / loan outlives region
- **阶段**: 区域验证器（`V7`）
- **触发条件**: 在已关闭/未存活区域建立或使用贷款。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_LOAN_OUTLIVES_REGION` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_loan_outlives_region)
  (functions (fn f (params (x u32)) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0)) (region.close %0)
      (let %1 (borrow.shared !a d0 $x)) (loan.end !a)
      (return))))))
```

## `E_REGION_ESCAPE`

- **名称**: 引用/帧指针逃出区域 / region escape
- **阶段**: 区域验证器（`V8` / `REGION`）
- **触发条件**: 把指向当前函数帧或动态区域的引用、切片或原始指针作为返回值逃逸（含写入更长存活位置）。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_REGION_ESCAPE` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_region_escape)
  (fn leak (params) (ret (rawptr-mut u32)) (effects)
    (safety unsafe)
    (let x (const u32 1))
    (return (addr x)))
  (fn main (params) (ret unit) (effects) (return)))
```

## `E_REGION_CLOSE_LIVE`

- **名称**: 关闭仍有存活引用/子区域的区域 / region close live
- **阶段**: 区域验证器（`V9`）
- **触发条件**: `region.close` 时区域仍有活动贷款、存活引用，或重复打开/关闭区域。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_REGION_CLOSE_LIVE` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_region_close_live)
  (functions (fn f (params (x u32)) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (region.open d0))
      (let %1 (borrow.shared !a d0 $x))
      (region.close %0) (loan.end !a) (return))))))
```

## `E_UNCONSUMED_VALUE`

- **名称**: 所有权值未消费 / unconsumed value
- **阶段**: 所有权验证器（`V4` / `V15`）
- **触发条件**: 返回或离开路径上仍有未消费的 `own`/`shared`/`result` 等所有权值、未关闭的动态区域或库句柄。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_UNCONSUMED_VALUE` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_unconsumed_value)
  (functions (fn f (params) (ret unit) (effects alloc)
    (blocks (block @entry
      (let %0 (const u32 1)) (let %1 (own.new %0))
      (return))))))
```

## `E_LINEAR_DROP`

- **名称**: 不可释放值被释放 / linear drop
- **阶段**: 所有权验证器（`V4`）
- **触发条件**: 对不可释放值（如共享引用、函数值、原始指针）显式 `drop` 或隐式遗忘。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_LINEAR_DROP` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_linear_drop)
  (fn add (params (x u32)) (ret u32) (effects) (return x))
  (fn main (params) (ret unit) (effects)
    (let f (fnref add))
    (drop f)
    (return)))
```

## `E_EFFECT_MISMATCH`

- **名称**: 效果不匹配 / effect mismatch
- **阶段**: 效果验证器（`V11`）；S1/S2 闭包构造缺 `alloc` 报 `closure construction requires alloc`，闭包调用点缺声明效果报 `indirect call requires effect <effect>`
- **触发条件**: 函数调用、内建操作或终止符所需效果不在调用者声明的效果集合内。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_EFFECT_MISMATCH` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_effect_mismatch)
  (fn noisy (params) (ret unit) (effects io) (return))
  (fn main (params) (ret unit) (effects)
    (call noisy)
    (return)))
```

## `E_REGION_RELATION`

- **名称**: 区域关系不满足 / region relation
- **阶段**: 类型检查与区域验证器（`V12` / `V7`）
- **触发条件**: 调用不满足 `outlives` 约束、实参把同一形式区域映射到不同实际区域，或返回区域无法推断。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在检查/验证阶段以 `E_REGION_RELATION` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_region_relation)
  (imports (fn use_pair (regions r0 r1) (outlives r0 r1)
    (params (x (ref r0 u32)) (y (ref r1 u32))) (ret unit) (effects)))
  (functions (fn f (regions a0 a1)
    (params (x (ref a0 u32)) (y (ref a1 u32)))
    (ret unit) (effects) (blocks (block @entry
      (let %0 (copy $x)) (let %1 (copy $y))
      (call use_pair %0 %1) (return))))))
```

## `E_INDEX_UNPROVEN`

- **名称**: 索引既无检查也无证明 / index unproven（保留码）
- **阶段**: 设计中的索引验证类别（`src/diag/diag.c` 名称表）
- **触发条件**: 文档 `CORE_IR.md` 定义的“索引既无检查也无证明”类别；当前实现中带检查的索引使用 `index.checked.*`，带证明的索引缺少事实时由验证器报告 `E_BOUNDS_PROOF_MISSING`，因此本码在 `src/` 中尚无发射点。
- **双后端一致行为**: 无运行/检查触发路径；保留码不改变现有检查语义。
- **示例模式**: reserved
- **跳过原因**: 保留码当前无发射点（仅声明于 `include/anlangc/diag.h` 与 `src/diag/diag.c`），无法提供触发该前缀的负例；门禁断言源码确无发射点并显式计为 skip，若后续加入发射点则要求补齐示例。

## `E_UNSAFE_CONTEXT`

- **名称**: 不安全操作位于安全上下文 / unsafe context
- **阶段**: 验证器（`UNSAFE`）
- **触发条件**: 原始指针解引用/读写、FFI 调用或含指针聚合操作出现在 `(unsafe ...)` 或 `(safety unsafe)` 之外。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_UNSAFE_CONTEXT` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_unsafe_context)
  (fn main (params) (ret u32) (effects)
    (let x (const u32 1))
    (let p (unsafe (addr x)))
    (return (ptr.load p))))
```

## `E_BOUNDS_PROOF_MISSING`

- **名称**: 缺少边界证明事实 / bounds proof missing
- **阶段**: 验证器（`V13`）
- **触发条件**: `index.proven.*` 缺少可证明下标在界内的控制流/范围事实。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_BOUNDS_PROOF_MISSING` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_bounds_proof_missing)
  (functions (fn f (params (i u32))
    (ret unit) (effects) (locals (arr (array u32 2))) (blocks
      (block @entry (let %0 (copy $i))
        (let %1 (index.proven.shared frame !a $arr %0))
        (loan.end !a) (return))))))
```

## `E_ARITH_PROOF_MISSING`

- **名称**: 缺少算术证明事实 / arith proof missing
- **阶段**: 验证器（`V13`）
- **触发条件**: `arith proven ...`/`unary neg proven` 缺少不溢出、不除零或不移位越界的证明事实。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在同一验证阶段以 `E_ARITH_PROOF_MISSING` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1 (module example.diag_arith_proof_missing)
  (functions (fn f (params (a u32) (b u32))
    (ret unit) (effects) (blocks (block @entry (let %0 (copy $a))
      (let %1 (copy $b)) (let %2 (arith proven add u32 %0 %1))
      (return))))))
```

## `E_CONTROL_FLOW`

- **名称**: 控制流/运行时终止错误 / control flow
- **阶段**: 解释器求值（`EVAL`）与运行时中止
- **触发条件**: 执行 `abort`、失败契约检查、非法分支目标、结果错误取值、求值资源上限，或 `with-slice`/`with-slice-mut` 运行期边界的越界/负值/溢出等运行时控制流终止（检查期合法）。
- **双后端一致行为**: `check` 通过；解释器 `run` 对 `abort` 等输出 `E_CONTROL_FLOW [EVAL] ...` 并以退出码 1 终止，原生 `native-run` 在运行时 abort（信号/非零退出）；运行期切片边界失败在解释器与原生后端均输出规范 trap 行 `anl trap: E_CONTROL_FLOW: slice bounds out of range` 并以退出码 70 终止（见 `docs/ANL_FORMAT.md` §6.1）；两者都不会静默继续执行。
- **示例模式**: runtime

```anl
(anl 1
  (module example.diag_control_flow)
  (fn main (params) (ret unit) (effects abort)
    (abort)))
```

## `E_FFI_ABI`

- **名称**: FFI 绑定/ABI 不匹配 / FFI ABI
- **阶段**: FFI 绑定与 ABI 加载（`FFI`）
- **触发条件**: 绑定目标、C ABI、类型布局、符号冲突或 `.anldep` 策略与目标 ABI 不匹配。
- **双后端一致行为**: `ffi-check`/`ffi-run`/`ffi-emit-llvm` 均在绑定/ABI 检查阶段以 `E_FFI_ABI` 拒绝，不进入解释器或 LLVM 后端，不产生输出文件。
- **示例模式**: ffi

```anlir
(anlir 1 (module example.diag_ffi_abi)
  (functions (fn main (params) (ret unit) (effects)
    (blocks (block @entry (return))))))
```

```anlbind
(anlbind 1 (id example.diag_ffi_abi)
  (target "aarch64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libbad.so"))
  (functions))
```

## `E_FFI_EFFECT`

- **名称**: 外部调用效果不匹配 / FFI effect
- **阶段**: FFI 绑定与效果验证（`FFI` / `V16`）
- **触发条件**: 绑定中未知的效果名，或 `call.extern`/全局访问所需效果超出调用者声明。
- **双后端一致行为**: `ffi-check`/`ffi-run`/`ffi-emit-llvm` 均在检查/验证阶段以 `E_FFI_EFFECT` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: ffi

```anlir
(anlir 1 (module example.diag_ffi_effect)
  (functions (fn main (params) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (const i32 1))
      (unsafe (call.extern example.diag_ffi_effect record %0))
      (return))))))
```

```anlbind
(anlbind 1 (id example.diag_ffi_effect)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libbad.so"))
  (functions
    (fn record (symbol "record")
      (params (v c-int)) (ret c-void)
      (effects io) (unwind none))))
```

## `E_EXTERN_UNSAFE`

- **名称**: 外部调用不在不安全上下文 / extern unsafe
- **阶段**: 检查器与 FFI 验证（`V16`）
- **触发条件**: `call.extern`、`extern.global.*` 等外部操作出现在 `(unsafe ...)` 或 `(safety unsafe)` 之外。
- **双后端一致行为**: `ffi-check`/`ffi-run`/`ffi-emit-llvm` 均在检查/验证阶段以 `E_EXTERN_UNSAFE` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: ffi

```anlir
(anlir 1 (module example.diag_extern_unsafe)
  (functions (fn main (params) (ret unit) (effects)
    (blocks (block @entry
      (let %0 (const i32 1))
      (call.extern example.diag_ffi_effect record %0)
      (return))))))
```

```anlbind
(anlbind 1 (id example.diag_ffi_effect)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libbad.so"))
  (functions
    (fn record (symbol "record")
      (params (v c-int)) (ret c-void)
      (effects io) (unwind none))))
```

## `E_LIBRARY_CLOSE_LIVE`

- **名称**: 关闭库时仍有存活函数指针/调用 / library close live
- **阶段**: FFI 验证器（`V16`）
- **触发条件**: `lib.close` 时仍有来自该库的存活 `extern_fn` 函数指针、借用值或未完成外部调用。
- **双后端一致行为**: `ffi-check`/`ffi-run`/`ffi-emit-llvm` 均在验证阶段以 `E_LIBRARY_CLOSE_LIVE` 拒绝，不进入解释器或 LLVM 后端，不会实际加载/关闭宿主库。
- **示例模式**: ffi

```anlir
(anlir 1 (module example.diag_library_close_live)
  (functions (fn main (params (a i32) (b i32)) (ret i32) (effects alloc io)
    (blocks (block @entry
      (let %0 (copy $a)) (let %1 (copy $b))
      (let %2 (unsafe (lib.open d0 "libm.so.6")))
      (let %3 (unsafe (lib.symbol d0 %2 example.diag_lib add_i)))
      (unsafe (lib.close %2))
      (let %4 (unsafe (call.fnptr %3 %0 %1))) (return %4))))))
```

```anlbind
(anlbind 1 (id example.diag_lib)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library (runtime-name "libm.so.6"))
  (functions
    (fn add_i (symbol "add_i")
      (params (a c-int) (b c-int)) (ret c-int)
      (effects pure) (unwind none))))
```

## `E_TRAIT_BOUND`

- **名称**: trait 约束未满足 / trait bound unmet
- **阶段**: 单态化与 trait 求解（`TYPE`）
- **触发条件**: 模板实例化后的闭合约束找不到唯一 `impl`，或带 `bounds` 的模板体在未声明对应 bound 时调用 `call.trait`。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在单态化阶段以 `E_TRAIT_BOUND` 拒绝，不进入解释器或 LLVM 后端，诊断包含模板位置、替换后的义务与实例链。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_trait_bound)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (fn same (type-params (T)) (bounds (Eq T))
    (params (a T) (b T)) (ret bool) (effects)
    (return (call.trait Eq eq a b)))
  (fn main (params) (ret u32) (effects)
    (let r (call (inst same u64) (const u64 1) (const u64 1)))
    (return (const u32 0))))
```

## `E_IMPL_CONFLICT`

- **名称**: 重复或重叠 impl / impl conflict
- **阶段**: 单态化与 coherence 检查（`TYPE`）
- **触发条件**: 同一 `(trait, type)` 对存在多个匹配的 `impl`（同一模块或合并后的跨模块程序）。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在 coherence 检查阶段以 `E_IMPL_CONFLICT` 拒绝，不进入解释器或 LLVM 后端，诊断指向冲突声明位置。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_impl_conflict)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))
  (impl Eq u64 (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (ne a b))))
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
```

## `E_ORPHAN_IMPL`

- **名称**: 孤儿 impl / orphan impl
- **阶段**: 单态化与 coherence 检查（`TYPE`）
- **触发条件**: `impl` 的 trait 与目标头部类型都来自其他模块（跨模块合并后的归属检查）。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在 coherence 检查阶段以 `E_ORPHAN_IMPL` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anlir
(anlir 1
  (module example.diag_orphan_impl)
  (types
    (type struct libb__S (field x u32))
    (trait liba__Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
    (impl liba__Eq libb__S
      (fn eq (params (a libb__S) (b libb__S)) (ret bool) (effects)
        (blocks (block @entry (let %0 (const bool true)) (return %0))))))
  (functions
    (fn main (params) (ret unit) (effects)
      (blocks (block @entry (return))))))
```

## `E_TRAIT_METHOD`

- **名称**: trait/impl 方法集合或签名不匹配 / trait method
- **阶段**: 单态化与结构检查（`TYPE`）
- **触发条件**: `impl` 缺少 trait 必需方法、包含多余方法，或方法参数/返回/区域形状/安全属性与 trait 声明不匹配。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在 trait 方法校验阶段以 `E_TRAIT_METHOD` 拒绝，不进入解释器或 LLVM 后端。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_trait_method)
  (trait Eq (fn eq (params (a Self) (b Self)) (ret bool) (effects)))
  (impl Eq u64)
  (fn main (params) (ret u32) (effects) (return (const u32 0))))
```

## `E_TRAIT_OBJECT`

- **名称**: trait 对象/方法值违反对象安全 / trait object
- **阶段**: 前端与结构后检查（`TYPE`）
- **触发条件**: `(dyn.make ...)` / `(call.dyn ...)` 引用的 trait 不满足对象安全（例如方法按值接收 `Self`、返回 `Self`、关联类型/常量、泛型方法或非对象安全 supertrait），或 `(method (TRAIT (dyn Trait)) METHOD)` 未绑定接收者。
- **双后端一致行为**: `check`/`run`/`emit-llvm`/`native-run` 均在前端或结构后检查阶段以 `E_TRAIT_OBJECT` 拒绝，不进入解释器或 LLVM 后端，不产生输出文件。
- **示例模式**: check

```anl
(anl 1
  (module example.diag_trait_object)
  (trait Tr (fn get (params (c Self)) (ret u64) (effects)))
  (fn main (params) (ret u32) (effects alloc)
    (let d (dyn.make Tr (const u64 1)))
    (drop d)
    (return (const u32 0))))
```
