# 一等函数值设计 v0.1

- 状态：v1 已实现（静态无捕获 `fnref`/`call.fn`/函数类型；解释器与 LLVM 原生后端双后端覆盖）
- 日期：2026-12-20
- 依赖：[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 与验证规则](CORE_IR.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端](LLVM_BACKEND.md)、[C 互操作与动态库](C_FFI.md)
- 实现入口：`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`

函数类型、`(fnref NAME)` / `(fnref (inst NAME TYPE...))` 与 `(call.fn ...)` 已在 `.anl` 前端、Core parser、检查器、验证器、参考解释器和 LLVM 后端实现；正负例由 `tests/fnvalue_smoke.py`（`make fnvalue-test`）、`tests/generics_callbacks_*.py` 与 `tests/consistency.py` 覆盖。本文保留 v1 冻结的类型、效果与安全边界作为规范，标记为**本设计新增**的条目现为现行实现范围；仍不在 v1 范围内的能力见第 12 节。

本文使用以下术语：

- **直接调用**：`(call F args...)`，调用目标是当前模块或导入后可见的函数名。
- **函数值**：本设计新增的语言值，类型写作 `(fn (params T...) (ret T) (effects E...))`，只能由 `(fnref NAME)` 产生。
- **间接调用**：`(call.fn FVAL args...)`，通过函数值调用目标函数。
- **C 函数指针**：`.anlbind` 绑定中的 `(fnptr ...)` 以及 Core 中的 `(extern_fn r sig)`，与语言函数值严格分离。

## 1. 范围

v1 只支持**无捕获的静态函数引用**：

```text
函数值 ::= (fnref NAME)
```

- `NAME` 指向本模块的 `fn`，或通过 `(import ...)` 可见的非 `(private)` 函数。
- 函数值只携带函数身份与静态签名，不携带环境、不捕获局部变量。
- v1 不支持闭包、捕获环境、方法值、部分应用、函数值作为泛型参数、可变参数函数值。
- v1 不支持函数值作为 C ABI 参数/返回值，也不支持与 `(fnptr ...)`、`(extern_fn ...)` 互转。
- v1 允许函数类型出现在参数、返回类型、结构体字段、枚举载荷、固定数组元素和局部变量推断结果中；允许函数值存入变量、聚合值和现有固定数组。

函数值没有运行时可变状态，也没有所有权或释放语义；它是指向静态代码的 Copy 值。

## 2. 类型语法与属性

### 2.1 函数类型（本设计新增）

`.anl` 与 Core 文本使用同一种函数类型语法：

```text
fn-type := (fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

规则：

- `(params TYPE...)` 中的 `TYPE` 按顺序列出参数类型；没有参数时写 `(params)`。参数没有名字。
- `(ret TYPE)` 必须有且只有一个返回类型；返回 `unit` 时写 `(ret unit)`。
- `(effects EFFECT...)` 必须显式写出，不能省略，空效果集合写 `(effects)`；`EFFECT` 取自 `io`、`alloc`、`abort`、`task`，不得重复。
- 效果集合是函数类型的一部分。两个函数值类型相等，当且仅当参数个数、各参数类型顺序、返回类型都相同，且效果集合作为集合相等；规范打印按 `io alloc abort task` 的固定顺序输出。
- 函数类型可以嵌套，例如返回函数值或参数本身是函数类型。
- 函数类型不包含区域参数、区域约束、`safety` 分类或 `export c` 标记。`(regions ...)`、`(outlives ...)`、`(safety unsafe)` 只属于函数声明，不出现在函数值类型中。

示例：

```text
(fn (params) (ret unit) (effects io))

(fn (params u32 u32) (ret u32) (effects alloc))
```

类型检查要求：

- 写出的函数类型必须至少与一个可见函数的签名一致，才能用于声明/推断实际值；仅作为声明但不匹配任何实现时由使用点报告 `E_TYPE_MISMATCH`。
- 函数类型不得出现在 `(export c)` 函数的参数或返回类型中，也不得出现在 extern/C 绑定签名中；检查期报 `E_TYPE_INVALID`。
- 函数值类型不是数值类型、不是字符串，也不是 `const`、`cast`、`cmp`、`print` 的操作数类型（见第 4、5 节）。

### 2.2 与 C ABI 函数指针的命名区分

| 名称 | 所属格式 | 形态 | 来源 | 调用方式 | 安全边界 |
|---|---|---|---|---|---|
| 语言函数值类型 | `.anl` / Core（本设计新增） | `(fn (params T...) (ret T) (effects E...))` | `(fnref NAME)` | `(call.fn ...)` / `(call.indirect ...)`，不需要 `unsafe` | 安全，纯语言值 |
| C 绑定函数指针类型 | `.anlbind` 绑定 | `(fnptr (params ...) (ret ...))` | 绑定声明，不是 Core 值类型 | 由 FFI 调用边界使用 | 不安全调用边界 |
| 已加载的外部函数指针 | Core IR | `(extern_fn r sig)` | `lib.symbol`（绑定到库区域 `r`），不是 `fnref` | `(call.fnptr ...)`，必须在不安全上下文 | 不安全，绑定库区域生命周期 |

三者之间**没有隐式转换，也没有显式转换指令**。Core 文本中的函数值类型一律写 `(fn ...)`；`(extern_fn ...)` 保持不变，不能当作 `(fn ...)` 使用，`(fnref NAME)` 也不能指向 extern 绑定或 `lib.symbol` 的结果。

### 2.3 值的属性

| 属性 | v1 规定 |
|---|---|
| 类别 | Copy |
| 表示宽度 | 指针宽度（x86-64 为 8 字节） |
| 所有权 | 无；复制次数不受限；不要求恰好消费一次 |
| 释放义务 | 无；源语言不会自动插入 `drop`；显式 `drop` 被拒绝 |
| 可空性 | 不可空；没有 null 函数值，也没有默认函数值 |
| 区域/借用 | 类型中不含区域；函数值不参与贷款、借用和区域逃逸判断 |
| 相等/顺序 | 不支持比较、排序、哈希或打印 |

## 3. 源语言语法（本设计新增）

### 3.1 函数引用表达式

```text
(fnref NAME)
```

- `NAME` 必须是函数名原子，解析规则与 `(call NAME ...)` 相同：本模块函数名、导入模块的限定名（如 `example.mathlib.sum`），或选择性导入后的本地别名。
- 结果类型由目标函数的 `(params ...)`、`(ret ...)`、`(effects ...)` 构造出的函数类型，效果集合按集合规范化。
- `(fnref NAME)` 本身不产生任何效果，不读写外部状态，不分配，不需要 `(unsafe ...)`。
- 目标函数可以在当前函数之后声明；由于模块先登记全部函数签名再降级函数体，自引用和互递归函数的引用均合法。

合法示例：

```text
(let f (fnref add1))
(return (call.fn f x))
(return (call apply (fnref inc) x))
```

非法形式：

```text
(fnref)                       ; 缺少函数名 → E_TYPE_INVALID
(fnref (lib.symbol ...))      ; 操作数不是函数名 → E_TYPE_INVALID
(fnref local_var)             ; 局部变量不是函数符号 → E_TYPE_INVALID
(fnref missing_fn)            ; 不存在或不可见 → E_UNKNOWN_NAME
```

### 3.2 间接调用

```text
(call.fn FVAL ARG...)
```

- `FVAL` 是求值为函数值的任意表达式，例如局部变量、`(fnref NAME)`、`(get struct field)`、返回函数值的 `(call ...)` 或 `(if ...)` 等。
- 求值顺序固定为：先求值 `FVAL`，再从左到右求值参数 `ARG...`（与现有参数降级顺序一致）。
- 返回类型不是 `unit` 时，`(call.fn ...)` 只能作为表达式使用（在 `let`、`return`、参数等位置），不能单独作为语句丢弃结果。
- 返回类型是 `unit` 时，`(call.fn ...)` 可作为语句；不能作为表达式使用。
- 间接调用不需要 `(unsafe ...)`；即使效果集合为空也不例外。

三种调用形式的区别：

| 形式 | 目标 | 类型要求 | `unsafe` | 说明 |
|---|---|---|---|---|
| `(call F ARG...)` | 静态函数名 | 按函数声明检查参数与效果 | 否 | 现有直接调用，本设计不改变 |
| `(call.fn FVAL ARG...)` | 函数值表达式 | `FVAL` 类型必须是 `(fn (params ...) (ret ...) (effects ...))`，实参数量和类型精确匹配；效果并入调用者 | 否 | 本设计新增 |
| `(call.fnptr PTR ARG...)` | `(extern_fn r sig)` 或 FFI 库函数 | C 绑定签名 | 是 | 现有 C FFI 调用，本设计不改变 |

### 3.3 函数类型的使用位置

函数类型可以写在以下位置（本设计新增支持）：

```text
; 参数与返回类型
(fn apply
  (params (f (fn (params u32) (ret u32) (effects))) (x u32))
  (ret u32)
  (effects)
  (return (call.fn f x)))

; 结构体字段
(type struct stepper
  (field op (fn (params u32) (ret u32) (effects))))

; 枚举载荷
(type enum step_op
  (variant map (field op (fn (params u32) (ret u32) (effects)))))

; 固定数组元素
(let ops (array (fn (params u32) (ret u32) (effects)) (fnref inc) (fnref dec)))

; 局部变量推断
(let f (fnref add1))
```

函数值类型的变量读取会生成 `copy`（因为函数值是 Copy），字段/载荷/数组元素读取也按 Copy 字段复制。不得把函数类型写在 `(export c)` 签名、extern 声明或任何 C ABI 绑定/FFI 类型位置上。

### 3.4 完整示例

以下程序演示高阶函数 `apply`、把函数值传给高阶函数以及使用函数值实现数值折叠：

```text
(anl 1
  (module example.fold)

  (fn add1
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))

  (fn double
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x x)))

  (fn apply
    (params (f (fn (params u32) (ret u32) (effects)))
            (x u32))
    (ret u32)
    (effects)
    (return (call.fn f x)))

  (fn fold_n
    (params (f (fn (params u32 u32) (ret u32) (effects)))
            (acc u32)
            (n u32))
    (ret u32)
    (effects)
    (if (eq n (const u32 0))
        (do (return acc))
        (do (let next (call.fn f acc n))
            (return (call fold_n f next (sub n (const u32 1)))))))

  (fn sum_step
    (params (acc u32) (x u32))
    (ret u32)
    (effects)
    (return (add acc x)))

  (fn main
    (params)
    (ret u32)
    (effects)
    (let inc (fnref add1))
    (let twice (fnref double))
    (let a (call.fn inc (const u32 4)))
    (let b (call apply twice a))
    (let total (call fold_n (fnref sum_step) (const u32 0) (const u32 4)))
    (return (add b total))))
```

`main` 返回 `20`：`a = 5`，`b = 10`，`total = 0 + 1 + 2 + 3 + 4 = 10`。

## 4. 语义规则

1. **Copy 传播**：函数值可自由复制；复制不产生新资源，不增加释放义务。函数值可存入变量、结构体、枚举载荷和固定数组，并可多次调用或重新取出。
2. **引用目标可见性**：`(fnref NAME)` 的目标必须是本模块函数或通过 `(import ...)` 可见的非 `(private)` 函数。跨模块引用 `(private)` 函数与引用不存在函数一样不可解析，报 `E_UNKNOWN_NAME`。
3. **自引用与互递归**：函数引用自身或同模块其他函数合法；只要签名已登记，声明顺序不影响结果。对导入函数的引用仅依赖可见导出符号。
4. **禁止来源**：不能对 `lib.symbol` 的结果、extern 绑定、C 回调指针或局部变量使用 `fnref`；`(fnref NAME)` 的语法只接受函数名，且该函数必须是 AnLang `fn`。对带 `(regions ...)` 或 `(safety unsafe)` 的 Core 函数取引用属于 v1 不支持路径，报 `E_UNSUPPORTED`。
5. **禁止互转**：函数值不能 `cast` 为整数、指针或任何其他类型，整数/指针/C 函数指针也不能转为函数值。`(fn ...)` 与 `(fnptr ...)`、`(extern_fn ...)` 是不同类型，不能互相赋值、传参、返回或比较。
6. **禁止比较/打印/常量**：不能对函数值使用 `eq`/`ne`/`lt`/`le`/`gt`/`ge`、`cmp`、`print`/`eprint`、`const`，也不能用作需要数值/字符串/聚合的指令输入。
7. **效果透明**：函数值本身不携带运行时效果；效果只作为静态签名的一部分参与类型匹配和间接调用检查。创建函数值没有效果，调用函数值产生被调签名的效果。
8. **无空值、无默认值**：不存在 null 函数值，也不存在零初始化的函数值；局部变量必须先由 `(fnref ...)`、参数或聚合字段赋值后才能读取。

## 5. 类型、效果检查与诊断

### 5.1 检查规则

- `(call.fn FVAL ARG...)`：
  - `FVAL` 的类型必须是 `(fn (params T1 ... Tn) (ret R) (effects E...))`；否则报 `E_TYPE_MISMATCH`（`FVAL` 是其他类型）或 `E_TYPE_INVALID`（`FVAL` 是非法类型形式）。
  - 实参个数必须等于 `n`，每个实参类型必须与对应的 `Ti` 完全一致（包含嵌套类型）；参数与返回类型的区域/所有权规则不参与函数类型，实参仍按普通调用规则消费（拥有值实参被消费，Copy 实参可复制）。
  - 调用结果为 `R`；`R` 是 `unit` 时无结果，否则产生 `R` 类型临时值。
  - 被调函数签名的效果集合必须包含在调用者声明的效果集合内；不满足报 `E_EFFECT_MISMATCH`（规则 V11 / V12）。
- `(fnref NAME)`：
  - 目标不存在、未导入、被 `(private)` 隐藏：`E_UNKNOWN_NAME`。
  - NAME 不是函数符号（局部变量、参数、类型、FFI 绑定、表达式）：`E_TYPE_INVALID`。
  - 目标带 Core 区域参数或 `(safety unsafe)`：`E_UNSUPPORTED`。
  - 目标带 `(export c)` 不影响其作为语言函数的引用；但语言函数值与 `(export.fnptr NAME)` 是不同值，不能互转。
- 函数类型匹配：
  - 签名必须完全一致：参数数量、参数类型顺序、返回类型、效果集合都一致。
  - v1 **不做**纯函数值到带效果函数值类型的隐式提升：类型为 `(fn (params u32) (ret u32) (effects))` 的函数值不能赋给需要 `(fn (params u32) (ret u32) (effects io))` 的位置，报 `E_TYPE_MISMATCH`。
  - 反过来，带 `io` 的函数值也不能传给纯函数类型；但带 `io` 效果的调用者可以调用纯函数。
- 非法位置/类型形式：
  - 在 `(export c)` 参数/返回、extern 绑定或 C ABI 类型中出现 `(fn ...)`，报 `E_TYPE_INVALID`。
  - 对函数类型使用 `const`、`cast`、`cmp`、`print`、`eprint`，或把函数值传给要求数值/字符串/聚合的指令，报 `E_TYPE_INVALID`。
  - 格式错误的函数类型（缺少 `(params ...)`/`(ret ...)`/`(effects ...)`、参数列表含名字、未知或重复效果、非类型位置）报 `E_TYPE_INVALID`。
  - 把非 `unit` 的 `(call.fn ...)` 当语句丢弃，或把 `unit` 的 `(call.fn ...)` 当表达式使用，报 `E_TYPE_INVALID`。

### 5.2 错误码表

| 情形 | 错误码 | 规则/阶段 |
|---|---|---|
| `(fnref MISSING)`，跨模块引用 `(private)` 函数，未导入的限定名 | `E_UNKNOWN_NAME` | 名称解析/检查 |
| `fnref` 目标不是函数符号；函数类型出现在 export/extern 签名；函数值 `const`/`cast`/`cmp`/`print`；函数类型语法错误 | `E_TYPE_INVALID` | 类型/语法检查 |
| 函数值签名不匹配（含参数个数、参数类型、返回类型、效果集合差异）；`call.fn` 实参数量或类型不匹配；非函数值用于 `call.fn`；与 `fnptr`/`extern_fn` 混用 | `E_TYPE_MISMATCH` | 类型检查 |
| 间接调用的被调效果超出调用者声明效果 | `E_EFFECT_MISMATCH` | 效果检查（V11） |
| 对带区域参数或 `(safety unsafe)` 的函数取引用；v1 不支持的函数值扩展路径 | `E_UNSUPPORTED` | 检查/验证 |
| 显式 `drop` 函数值（不是可释放值） | `E_LINEAR_DROP`（沿用现有不可释放值诊断） | 所有权验证 |

### 5.3 错误消息要求

诊断沿用现有 `ANL_DIAG` 结构，必须包含：

- 稳定错误码（上表）与规则编号（类型规则用 `TYPE`，效果/调用规则用 `V11`/`V12`/`V15`）；
- 源位置节点和跨模块展开后的源映射；
- 期望值与实际值：函数类型按规范形式完整打印参数、返回和效果集合，例如：

```text
E_TYPE_MISMATCH [TYPE] at 12:14: function value signature mismatch: expected (fn (params u32) (ret u32) (effects)), got (fn (params u32) (ret u32) (effects io))
E_EFFECT_MISMATCH [V11] at 8:5: indirect call requires effect io not allowed by function declaration (effects)
E_TYPE_MISMATCH [TYPE] at 9:20: call.fn argument 2: expected u32, got i32
E_UNKNOWN_NAME [NAME] at 4:10: function is not visible: other.private_helper
```

同名根因导致的级联错误要合并或抑制；诊断顺序按函数、基本块、节点和错误码确定性排序。不得只输出自然语言而不给错误码，也不得把内部索引或宿主地址放入用户诊断。

## 6. Core IR 表示与降级

### 6.1 Core 类型（本设计新增）

Core 文本类型列表新增：

```text
(fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

它与 [CORE_TEXT.md](CORE_TEXT.md) 现有类型并列；`(extern_fn r sig)` 仍只表示 C ABI 外部函数指针。函数值类型不包含区域；`(fn ...)` 不得作为 `(ffi BINDING TYPE)` 或 `export c` 签名的一部分。

Core 类型检查把函数类型映射为语义类型类别（实现上新增 `ANL_SEM_FN`）：

- 参数类型数组、参数个数、返回类型、效果位集；
- Copy；不参与 Droppable/Linear 分类；`copy` 合法，`const`/`cast`/`cmp`/`print`/`drop` 非法；
- `type_equal`、区域匹配和替换函数将函数类型按结构比较，参数/返回中的类型递归比较；效果集合按集合比较；函数类型本身不含区域，因此区域匹配/替换直接比较函数类型即可。

### 6.2 Core 指令（本设计新增）

| 形式 | 结果类型 | 效果 | 说明 |
|---|---|---|---|
| `(fnref FUNC)` | `FUNC` 签名对应的 `(fn (params ...) (ret ...) (effects ...))` | 无 | `FUNC` 必须是已声明函数；结果作为临时值，必须写成 `(let %N (fnref FUNC))`。没有副作用，不需要 `unsafe`。 |
| `(call.indirect %f %arg...)` | 被调函数签名的返回类型；返回 `unit` 时无结果 | 被调函数签名的效果集合 | `%f` 是函数值类型的临时值；参数个数、类型和被调签名完全匹配；返回 `unit` 时直接作为指令，不写成 `let`。 |

Core 文本规则补充：

- 函数类型中 `(params)` 可为空，`(effects)` 可为空；效果名必须合法且不重复。
- `(fnref FUNC)` 中 `FUNC` 是模块函数名；当 FUNC 是 imported 声明时同样可用，但该声明必须在当前 Core 模块可见（模块合并后导入函数已是当前模块的函数条目）。
- `(call.indirect ...)` 的第一个操作数只能是临时值 `%f`；若函数值存于局部槽，先通过 `(let %f (copy $slot))` 取出。
- 返回值是 `unit` 时不能写 `(let %N (call.indirect ...))`；非 `unit` 时不能作为无结果指令丢弃。
- 函数值的复制使用 `(copy place)`；移动不是必需，但显式 `(move place)` 对函数值不产生所有权义务。

Core 文本示例（对应第 3.5 节的 `add1`/`apply`/`main`）：

```text
(anlir 1
  (module example.fnval)
  (functions
    (fn add1
      (params (x u32))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $x))
          (let %1 (const u32 1))
          (let %2 (arith wrap add u32 %0 %1))
          (return %2))))
    (fn apply
      (params (f (fn (params u32) (ret u32) (effects))) (x u32))
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (copy $f))
          (let %1 (copy $x))
          (let %2 (call.indirect %0 %1))
          (return %2))))
    (fn main
      (params)
      (ret u32)
      (effects)
      (blocks
        (block @entry
          (let %0 (fnref add1))
          (let %1 (const u32 4))
          (let %2 (call apply %0 %1))
          (return %2)))))
```

### 6.3 `.anl` 到 Core 的降级映射

```text
.anl 表单                          Core 文本
-------------------------------------------------------------------
(fnref NAME)                       (let %t (fnref RESOLVED_NAME))
(call.fn FVAL a1...)               (let %t (call.indirect %f %a1...))      ; 非 unit
(call.fn FVAL a1...)               (call.indirect %f %a1...)              ; unit 语句
(fn (params T...) ...)             同名类型表达式出现在局部/参数/字段/返回位置
```

- 前端的名字解析与 `(call ...)` 一致：先由导入展开改写为模块内部函数名，再在检查阶段解析；`(fnref ...)` 和 `(call ...)` 的导入重写必须同步支持。
- 类型相等的实现需要规范化效果顺序，保证 `.anl` 中不同书写顺序但集合相同的函数类型匹配；生成 Core 时输出规范顺序。
- 函数值变量/字段读取生成 `copy`（不是 `move`）；`let` 生成局部槽 `store`；`get` 对 Copy 字段生成 `copy`；`array`、`make`、`match` 对函数值字段复制。前端 `type_is_copy_expr` 和 Core 语义 `type_is_copy` 都必须把 `(fn ...)` 归为 Copy。
- 前端 `type_is_droppable_expr` 与自动释放逻辑不得把函数值当作需要 `drop` 的值；函数值不产生 `drop`。
- 对 `(export c)` 签名、C ABI 参数/返回位置的函数类型，前端可以尽早拒绝，Core 检查仍需独立拒绝，保证 `.anlir` 直接输入也安全。
- 函数值在 `if`/`match` 分支结果中经隐藏局部槽传递时，槽类型为函数类型；槽的复制/存储沿用 Copy 规则，不改变现有隐藏槽机制。

### 6.4 验证器需要增加的规则

- 名称/类型阶段（[VALIDATOR.md](VALIDATOR.md) 第 3 节“结构和类型检查”）：解析 `(fn ...)` 类型；检查函数类型语法与效果集合；检查 `(fnref FUNC)` 目标存在且安全；检查 `(call.indirect %f %arg...)` 的操作数类型、实参数量和类型。
- 效果检查（V11）：`fnref` 无效果；`call.indirect` 需要被调签名的效果集合属于当前函数声明集合，否则 `E_EFFECT_MISMATCH`。
- 所有权/初始化转移：函数值是 Copy：
  - `copy` 不改变来源位置，允许函数值任意次数复制；
  - `store` 到未初始化/已移动位置后位置初始化；
  - 函数值临时值不需要消费；离开作用域不产生 `E_UNCONSUMED_VALUE`；
  - `call.indirect` 的 `%f` 不消费；实参与 `call` 相同，按被调参数类型消费/复制；
  - `drop` 不接受函数值（不是 Droppable）。
- 区域与借用：不变。函数值类型不含区域，因此函数值本身不建立贷款、不携带区域、不受区域关闭/逃逸检查约束；函数值不影响参数/返回签名的区域规则。`call.indirect` 调用不引入新的区域实例化，因为目标签名不含区域参数。
- 控制流/支配：与普通临时值相同，`%f` 必须先定义后使用（V14）；未初始化函数值槽不得读取（V1）。

## 7. 解释器与 LLVM 后端

### 7.1 参考解释器

解释器不把函数值表示为宿主函数指针，而表示为**模块函数表中的索引**：

- 验证后的模块函数集合（含合并后的导入函数）在求值入口建立函数表；每个条目保存函数声明、规范签名和在模块函数表中的下标。
- `(fnref FUNC)` 解析 FUNC 到函数表下标，产生函数值（运行时值类型为 `ANL_SEM_FN`，携带该下标）；该操作无副作用。
- `(call.indirect %f %arg...)` 读取 `%f` 的函数值下标，从函数表取出目标函数声明，按既有调用路径调用（与 `call` 等价，但目标是解析出的函数），再按返回类型处理 `unit` 或返回值。效果和实参类型在静态检查/验证阶段已经确认；解释器不重复做效果检查。
- 函数值复制就是复制不可变的下标；存入变量/聚合/数组同样保存下标。函数值不拥有运行时内存，不需要释放。
- 若解释器遇到越界下标、非函数值下标或签名与静态类型不一致，说明验证器或解释器存在缺陷，按编译器内部错误处理，不能当作程序语义或未定义行为。
- 解释器的 `call.fnptr`/`export.fnptr` 路径完全不变；函数值不会被转成 `opaque_ptr` 或 `callback_entry`。

### 7.2 LLVM 后端

类型映射与语义：

| Core | LLVM |
|---|---|
| `(fn ...)` | `ptr`（opaque pointer，指针宽度） |
| 结构体/数组/局部槽中的函数值 | 对应字段/元素/槽为 `ptr` |
| `(let %n (fnref F))` | 临时值直接为 `@F`（类型 `ptr`）；需要物化时 `store ptr @F`，后续 `load ptr` |
| `(call.indirect %f %arg...)` | 带精确签名的间接调用 `%r = call R %f(T1 %a1, ...)`；返回 `unit` 时沿用后端既有约定（函数返回 `i8`，无结果调用写作 `call i8 %f(...)` 或不绑定结果） |

- 函数值调用使用与直接 `call` 完全相同的参数/返回 LLVM 类型映射（`lltype`），包括聚合按值、向量和标量；不增加隐藏的环境指针，也不切换到 C ABI。因此同一个函数声明直接调用与经函数值间接调用在 ABI 上完全一致。
- `(fnref F)` 降为取 `@F` 的地址；LLVM 中函数符号的地址是 `ptr`，不需要额外运行时函数表。因为当前编译器把导入模块展开进同一 Core 模块，目标函数位于同一个 LLVM 模块内，其地址可直接使用。
- 后端必须为每个临时值和局部槽记录其 Core 类型（含函数类型），用于生成带精确签名的间接 `call`：类型可从参数/局部声明、`(fnref F)` 的目标声明、`(copy/move ...)` 的来源位置、`(select TYPE ...)`、字段/数组元素类型等静态信息推导；不能依赖 LLVM opaque pointer 推断签名。
- **unit 返回**：沿用现有后端把 `unit` 映射为 `i8` 值并在函数体返回 `i8 0` 的约定；`call.indirect` 的 LLVM 签名必须与被调函数定义完全一致，不能对 `unit` 使用 `void` 而造成签名不匹配。
- **参数 ABI**：参数按 `lltype` 逐个按值传递，与 `call` 一致；不隐式转换、不传额外上下文。
- **取地址与内联**：带 `(inline)` 注解的函数当前会发射 LLVM `alwaysinline`。在发射函数定义前，后端先扫描整个模块收集所有 `(fnref F)` 的目标集合；若 F 被取地址，则该函数**不得**带 `alwaysinline` 属性（并保留完整定义，不能被内联/删除），否则 LLVM 无法保留可被间接调用的函数体。未被取地址的 `(inline)` 函数保持现有行为。直接调用仍可由优化器正常内联，但不得消除被取地址函数的外部可调用定义。
- 函数值作为 LLVM `ptr` 可存入局部槽、聚合和数组；`copy`/`store`/`load`/`make.struct`/`make.array`/`get` 沿用现有降级，不需要额外指令。
- LLVM 后端不得为函数值生成任何 `inttoptr`/`ptrtoint` 转换、比较或空值检查；`@F` 永远是非空有效地址。

示例（示意，非最终格式）：

```text
define internal i32 @add1(i32 %arg0) nounwind {
  ...
}

; (let %0 (fnref add1)) 的临时值值串为 @add1，LLVM 类型为 ptr
; (let %1 (copy $f)) / (call.indirect %1 %x)：
  %f = load ptr, ptr %f.slot
  %r = call i32 %f(i32 %arg0)
```

## 8. FFI 与导出边界

C 回调仍完全走现有 FFI 路径：

- 获取回调指针：`(unsafe (export.fnptr F))`，F 必须声明 `(export c)`，签名必须与绑定中的 C ABI 签名兼容。
- 通过 C 函数指针调用：`(unsafe (call.fnptr PTR args...))`，PTR 类型为 `(extern_fn r sig)` 或来自 `lib.symbol`；同时需要绑定环境和 `unsafe`。
- 函数值 `(fn ...)` 不得跨越 C ABI：不能作为 `(export c)` 的参数/返回类型，不能传给 `(call.fnptr ...)`，不能由 `(export.fnptr ...)` 或 `lib.symbol` 产生；C 调用者看到的始终是 C ABI 函数指针或约定好的标量/聚合参数。

包装层负责在语言函数值与 C 回调之间转换，且只用现有语言构造实现：

```text
; 语言函数值 -> C 回调：用 (export c) 包装函数调用 (fnref ...) / (call.fn ...)
(fn callback_add1
  (params (x i32))
  (ret i32)
  (effects)
  (export c)
  (return (call.fn (fnref add1_i32) x)))

; 包装函数对外只暴露 C ABI 签名；需要交给 C 时在 unsafe 块取回调指针
(let cb (unsafe (export.fnptr callback_add1)))

; C 回调 -> 语言函数值：包装函数用静态 fnref 或通过项目自己的状态表
; 选定的函数值调用 (call.fn ...)；函数值本身不进入 C ABI。
```

- 因为闭包类型不允许进入 C ABI 签名与公开 `.anh`（S1/S2 仅有模块内部 Copy/`(move ...)` 捕获闭包），包装层不能把捕获环境装进 C 回调；需要上下文时由包装层用自己的显式状态表/句柄管理，并通过普通 C ABI 参数传递句柄。
- `(call.fn ...)` 不需要 `unsafe`，即使它调用的函数内部有 `io` 效果；效果由调用者的 `(effects ...)` 静态约束。`(call.fnptr ...)` 始终需要 `unsafe`。
- 语言函数值与 `(export.fnptr F)` 可能指向同一个函数实现，但类型、来源和调用约定不同；都产生非空的 `ptr`。不允许互相转换，也不允许把函数值当作 C 回调传入 `(call.fnptr)`。

## 9. 校验、诊断与安全边界

### 9.1 未定义行为边界

- 不存在空函数值，且函数值不可能被伪造：唯一构造方式是合法的 `(fnref NAME)`，其目标在编译期解析为确定的模块函数；没有 `const`、`cast`、整数/指针转换、比较、反序列化或不安全指令能构造或改写函数值。
- 即使在不安全块或不安全函数中，也不能把原始指针、整数或 `(extern_fn ...)` 转换成 `(fn ...)`，`call.indirect` 只接受静态类型为 `(fn ...)` 的临时值。
- 验证通过的 Core 中，`fnref` 的目标一定存在且为安全函数；`call.indirect` 的实参数量、类型和效果全部由静态检查保证，调用目标来自已验证的函数值，不存在把无效指针当函数调用或调用错误签名的执行路径。
- LLVM 后端取地址不会导致函数定义被 `alwaysinline` 消除；函数值具有静态生命周期，存入跨帧聚合/返回值不产生悬空引用。
- 不安全代码与 FFI 不能产生函数值，因此安全代码不会因外来代码篡改函数值而进入未定义调用；C 回调边界由包装层和既有 `call.fnptr` 不安全契约负责。

### 9.2 安全属性和审计清单

函数值不引入新的所有权、区域或借用不变量；验证器应把 `fnref`/`call.indirect` 纳入已有的类型、效果、控制流检查。构建审计输出无需把 `fnref` 列为不安全边界（它不是不安全操作）；但 `export.fnptr`/`call.fnptr` 仍按现有规则列入不安全调用/回调清单。

## 10. 测试入口与覆盖

测试分为解释器与 LLVM 原生后端两组，所有正例都要求两边输出（stdout 与返回值）一致；负例要求两个入口在检查/验证阶段以相同错误码失败。

### 10.1 正例

| ID | 场景 | 双后端断言 |
|---|---|---|
| F01 | `(let f (fnref add1))` 后 `(call.fn f x)` | 解释器和原生输出一致 |
| F02 | 把 `(fnref inc)` 传给高阶函数 `apply` | 两边都返回预期值 |
| F03 | 结构体字段保存函数值，`make`/`get` 后间接调用 | 多次复制调用结果一致 |
| F04 | 函数返回函数值，调用方接收后间接调用 | 返回类型与直接调用一致 |
| F05 | 局部变量推断函数类型；同一函数值多次调用（Copy） | 两边结果一致，函数值不被移动/释放 |
| F06 | 自引用或互递归函数取引用并间接调用 | 两边递归结果一致 |
| F07 | 带 `io` 效果函数取引用并在声明 `io` 的调用者中间接调用 | 两边输出一致 |
| F08 | 枚举载荷/固定数组存放函数值 | 两边结果一致；数组仅用固定长度构造 |

### 10.2 负例

| ID | 场景 | 预期诊断 |
|---|---|---|
| F09 | 间接调用实参个数错误 | `E_TYPE_MISMATCH` |
| F10 | 间接调用实参类型错误（如 `i32` 传 `u32`） | `E_TYPE_MISMATCH` |
| F11 | 把纯函数值传给带 `io` 函数类型的参数（无隐式效果提升） | `E_TYPE_MISMATCH` |
| F12 | 纯调用者间接调用带 `io` 效果的函数值 | `E_EFFECT_MISMATCH` |
| F13 | 跨模块 `fnref` 引用目标模块 `(private)` 函数或未导入符号 | `E_UNKNOWN_NAME` |
| F14 | `(fnref nonexistent)` | `E_UNKNOWN_NAME` |
| F15 | `(export c)` 函数签名含函数类型 | `E_TYPE_INVALID` |
| F16 | 函数值 `cast` 为整数、整数 `cast` 为函数值、函数值比较/打印/`const` | `E_TYPE_INVALID` |
| F17 | 把 `(fnref F)` 结果传给 `(call.fnptr ...)`，或把 `lib.symbol` 结果传给 `(call.fn ...)` | `E_TYPE_MISMATCH` |
| F18 | 对带区域参数或 `unsafe` 的 Core 函数 `fnref` | `E_UNSUPPORTED` |
| F19 | 间接调用返回 `unit` 的结果被当作表达式，或非 `unit` 结果被丢弃 | `E_TYPE_INVALID` |

测试入口：`tests/cases/fnvalues_*.anl`、`tests/fnvalue_smoke.py`（`make fnvalue-test`）与 `tests/generics_callbacks_*.py`。脚本对正例运行 `anlangc run` 与 `anlangc build` 产物比较输出（ASan/LSan 预加载），对负例运行 `anlangc check` 断言错误码；`tests/consistency.py` 已固定包含 `tests/cases/fnvalues_apply.anl` 与 `tests/cases/fnvalues_fold.anl`。

## 11. 实现清单与拆分

### 11.1 文件入口（已落地）

| 文件 | 实现状态与职责 |
|---|---|
| `src/text/parser.c` | Core 文本类型校验新增 `(fn ...)` 形态与效果字段检查；`is_known_opcode` 增加 `fnref`、`call.indirect`；指令形状与结果规则（`fnref` 必须有结果，`call.indirect` 可为无结果）校验。 |
| `src/text/frontend.c` | 解析函数类型表达式；支持 `(fnref NAME)` 与 `(call.fn FVAL args...)`；类型相等按规范化效果比较；`type_is_copy_expr` 把函数类型归为 Copy、`type_is_droppable_expr` 不自动 `drop`；实现/检查位置限制、函数名解析、错误码映射；更新 `lower_call` 类似路径与 `(export c)` 签名拒绝。 |
| `src/text/anl_imports.c` | 导入展开时识别并改写 `(fnref NAME)` 中的函数名（与 `(call NAME ...)` 相同规则）；类型重写递归处理 `(fn (params ...) (ret ...) (effects ...))` 中的参数/返回类型；沿用 `(private)` 不导出的可见性过滤。 |
| `src/validate/check.c` | 新增语义类型类别 `ANL_SEM_FN`（参数类型、返回类型、效果位集）及 `type_equal`/`type_match_regions`/`type_substitute_regions`/`type_is_copy`/`type_is_shareable` 等分支；解析 `(fn ...)` 类型；检查 `fnref` 目标与 `call.indirect` 签名/实参/效果信息；拒绝 `(export c)`/extern ABI 中的函数类型，以及 `const`/`cast`/`cmp`/`print` 等非法使用；提供 validator/eval/backend 所需的函数签名查询。 |
| `src/validate/validate.c` | 识别 `fnref`（无效果、无消费）与 `call.indirect`（参数消费与 `call` 相同、`%f` 不消费、效果取被调签名并入 V11 检查）；确认 Copy 值不要求消费、不参与 `drop` 义务；函数类型不参与区域/贷款分析。 |
| `src/eval/eval.c` | 运行时函数值表示模块函数表索引；建立函数表；实现 `(fnref FUNC)` 与 `(call.indirect %f %args...)` 求值、`unit` 返回处理；复制/存储自然沿用；越界索引按编译器内部错误。 |
| `src/backend/llvm.c` | `lltype`/布局把 `(fn ...)` 映射为 `ptr`（8 字节）；实现 `(fnref F)` 为 `@F` 地址、`(call.indirect)` 为带精确签名的间接 `call`；跟踪临时/局部函数类型；两遍扫描 `fnref` 目标并抑制被取地址函数的 `alwaysinline`；保持 `unit` 返回 `i8` 和参数 ABI 与直接调用一致。 |
| `include/anlangc/` | 复用 `diag.h` 现有错误码枚举，不新增错误码；按需在 `check.h` 暴露函数签名/类型查询（供 eval/backend 使用），如 `eval.h`、`backend.h`、`frontend.h`、`core.h` 的 API 需要携带检查后类型信息则同步声明；保持现有公开 CLI/函数签名兼容。内部 `src/validate/semantic.h` 增加 `ANL_SEM_FN` 及其签名数据。 |
| 文档同步 | [ANL_FORMAT.md](ANL_FORMAT.md)（§3 表达式、§4 语句、§5 降级、§6.1 FFI 边界）；[CORE_TEXT.md](CORE_TEXT.md)（§2.1 类型、§3.1 声明、§4 指令）；[VALIDATOR.md](VALIDATOR.md)（类型/指令转移与效果检查）；[LLVM_BACKEND.md](LLVM_BACKEND.md)（类型映射、指令、限制）；[C_FFI.md](C_FFI.md) 可补充函数值与 C 回调之间的包装层示例（若需要）。 |

不需要修改 `runtime/`、`mcp/`、`.claude/skills/` 或 `scripts/check_sync.py`：本设计不增加 CLI 命令、MCP 工具、设置或标准库符号。`make sync-test` 仍须保持通过。

### 11.2 实施阶段与验收命令

以下阶段均已完成并落地；验收命令可直接运行（测试入口见第 10 节）。

**阶段 1：解析与类型检查（已完成）**

修改 `src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c` 及相关头文件，完成函数类型语法、`fnref`、`call.fn` 的解析/检查与错误码。验收：

```sh
make -j4
build/anlangc lower tests/cases/fnvalues_apply.anl
build/anlangc check tests/cases/fnvalues_bad_effect.anl   # 期望非 0 且含 E_EFFECT_MISMATCH
make test
```

**阶段 2：Core 降级与文本格式（已完成）**

修改 `src/text/parser.c`（Core 文本）和前端降级，支持 `(fn ...)` Core 类型、`(fnref FUNC)`、`(call.indirect %f ...)`。验收：

```sh
make -j4
build/anlangc lower tests/cases/fnvalues_fold.anl | grep -E '\(fnref |\(call\.indirect '
build/anlangc check tests/cases/fnvalues_fold.anl
make consistency-test
```

**阶段 3：解释器（已完成）**

修改 `src/eval/eval.c`，实现函数表索引与间接调用。验收：

```sh
make -j4
build/anlangc run tests/cases/fnvalues_fold.anl        # 期望输出包含 20
make test
```

**阶段 4：LLVM 后端（已完成）**

修改 `src/backend/llvm.c`，实现 `(fnref)`、`(call.indirect)`、类型映射与 `alwaysinline` 取地址处理。验收：

```sh
make -j4
build/anlangc emit-llvm tests/cases/fnvalues_fold.anl /tmp/fnvalues_fold.ll
grep -E 'call .* %|@add1' /tmp/fnvalues_fold.ll
build/anlangc build tests/cases/fnvalues_fold.anl -o /tmp/fnvalues_fold
/tmp/fnvalues_fold
make backend-test
```

**阶段 5：双后端测试（已完成）**

新增 `tests/cases/fnvalues_*.anl` 与 `tests/fnvalue_smoke.py`，覆盖第 10 节正/负例，并在需要时把代表正例接入 `tests/consistency.py`。验收：

```sh
python3 tests/fnvalue_smoke.py
make test
make backend-test
make consistency-test
make sanitize
```

**阶段 6：文档与同步（已完成）**

同步更新 [ANL_FORMAT.md](ANL_FORMAT.md)、[CORE_TEXT.md](CORE_TEXT.md)、[VALIDATOR.md](VALIDATOR.md)、[LLVM_BACKEND.md](LLVM_BACKEND.md) 以及必要的测试说明。验收：

```sh
make -j4
make sync-test
make consistency-test
```

## 12. 非目标与后续扩展

以下内容不在 v1 范围内，留待后续文档和实现：

- **闭包与捕获环境**：函数值不携带环境指针；捕获局部变量的函数值、逃逸闭包和生命周期规则另行设计。
- **方法与部分应用**：绑定接收者的方法值、部分应用/柯里化不在 v1；v1 只允许对完整函数名取引用，并通过显式参数调用。
- **全局函数值常量与动态函数值容器**：v1 仅允许函数值出现在局部、参数、返回、结构体字段、枚举载荷和固定长度 `(array T N)` 元素中；模块级全局变量/常量以及 `vec` 等动态容器存放函数值留待后续扩展（固定数组的构造和复制按本设计第 2、4 节执行）。
- **trait 与泛型函数值**：函数值不能作为泛型参数，也不支持 trait 对象或动态方法分派；泛型函数与函数值组合留待后续。
- **与 C 函数指针互通**：v1 中 `(fn ...)`、`(fnptr ...)`、`(extern_fn ...)` 严格隔离；自动 thunk 生成、C 回调到语言函数值的通用桥接和 C 函数指针直接作为语言函数值留待单独设计。当前只能由手写包装函数在各边界内部转换。

除此之外，v1 不新增可变参数函数值、函数值算术/比较、函数值序列化/打印或跨进程表示；任何此类形式都按工艺约定保持未定义语法或在检查期报 `E_UNSUPPORTED`/`E_TYPE_INVALID`。

## S1 闭包注记

自 S1 Copy 捕获垂直切片与 S2 拥有捕获/可变状态切片起，静态函数值之外新增独立闭包值类型：无捕获闭包规范化并与本文 `(fnref ...)`/`call.fn` 的 `(fn ...)` 类型与调用语义互操作；Copy/`(move ...)` 捕获闭包为独立线性非 Copy 类型，可显式 drop，`(move ...)` 捕获支持非 Copy 值与 `set` 可变槽，详见 [CLOSURES.md](CLOSURES.md) 与 `make closures-copy-test`/`make closures-move-test`。本文关于静态函数值签名、效果与区域约束、C ABI 拒绝的规则保持不变。
