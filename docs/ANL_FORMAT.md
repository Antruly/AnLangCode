# `.anl` 源语言格式 v0.1

- 状态：工作草案 0.1
- 日期：2026-12-19
- 实现：`src/text/frontend.c`，CLI `anlangc check/run/lower <file.anl>`

`.anl` 是 AnLang 的高层源码格式。编译器把它降为规范 `.anlir` Core 文本，再执行名称/类型检查、验证和解释执行。当前版本是可用子集，语法面向 AI 生成，不追求人类可读性。

## 0.1 内建输出与字符串

- 字符串字面量 `"..."` 与 `(string "...")` 是一等 `string` 值（Copy 视图，可绑定、比较、传参、`match` 与打印），不再只是输出专用形式；字符串字节/所有权与 `str.*` 语义见 [STDLIB.md](STDLIB.md)。
  ```text
  (print "text")     ; 原样输出，不追加换行
  (println "text")   ; 输出后追加换行
  ```
- 打印/文件等调用需要声明 `io` 效果。
- 字符串字面量支持 `\"`、`\\`、`\n`、`\r`、`\t` 和 `\u{HEX}`（1–6 位十六进制 Unicode 标量值）；其他转义与非法 Unicode 标量按 `E_TYPE_INVALID` 拒绝；重新发射含控制字符的字符串时使用 `\u{XX}` 形式。
- 等价 Core 指令是 `(print "text")`；解释器和 LLVM 后端都实现了输出。
- 最简单的 Hello World：
  ```text
  (anl 1
    (module example.hello)
    (fn main (params) (ret u32) (effects io)
      (println "Hello, World!")
      (return (const u32 0))))
  ```

## 0. 注释、格式化和工具

- `.anl` 支持 `;` 行注释和 `#| ... |#` 块注释（块注释可以嵌套）；注释不会进入 Core。
- `anlangc fmt <file> [out]` 或 `anlangc fmt -w <file>` 输出稳定的规范格式（注释会被去掉）。
- `anlangc summary <file> [symbol]` 输出模块、类型和函数的 JSON 摘要，可按符号过滤。
- 任意命令加 `--json` 时诊断以 JSON 行输出，包含 code/rule/file/line/column/message。
- 支持结构化文档属性：顶层 `(doc "...")` 以及函数签名中的 `(doc "...")`（位于函数名和 `params` 之间），`fmt` 会保留这些属性。
- 函数签名可在 `(doc ...)` 之前加 `(inline)` 注解（`(fn NAME [(private|pub)] [(inline)] [(doc "...")] (params ...) ...)`），后端将其发射为 LLVM `alwaysinline`，用于热路径小函数（如 `std.json` 的字符串扫描助手）。
- Core 检查/验证诊断会通过行映射回显到原始 `.anl` 行（有跨文件导入时映射到合并后的源文本）。
- 返回前会自动为未消费的非 Copy 顶层局部变量和参数插入 `drop`；`Copy` 类型无需显式释放。

## 1. 顶层结构

文件是单个 S 表达式：

```text
(anl 1
  (module <qname>)
  (type ...)*
  (const ...)*
  (coro ...)*
  (fn ...)*)
```

- 版本必须为 `1`。
- `(module NAME)` 必需且唯一。
- `(type ...)` 直接使用 Core 类型声明语法，例如
  `(type struct pair (field left u32) (field right u32))`。
- 整数标量类型为 `i8`/`i16`/`i32`/`i64`（有符号）与 `u8`/`u16`/`u32`/`u64`（无符号）；`i128`/`u128` 是保留但未实现的 128 位整数类型名，在 `.anl` 前端、Core parser 与 checker 的类型位置统一以 `E_UNSUPPORTED`（消息 `128-bit integer types (i128/u128) are not supported`）拒绝，不进入解释器或 LLVM 后端（包括常量、算术、比较、`cast`、布局 `sizeof`/`alignof`/`offsetof`、打印与 FFI/`export c` 签名）。
- 结构体在名字后可带 `(repr c)` 或 `(repr c packed)` 布局标注，字段列出方式不变；带标注的结构体是布局已知类型，可按目标 ABI 计算 `sizeof`/`alignof`/`offsetof` 并与 FFI 布局对应（见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 8 节）。未标注结构体保持现有 AnLang 布局。
- 至少有一个函数；函数先全部登记签名，再逐个降级，因此可以递归或前向调用。
- 顶层允许类型、函数、只读常量和 `(coro ...)` 协程声明；`(coro ...)` 可在入口文件与导入模块声明（入口文件无需 import 也会展开，见 §3.2）。
- 1.x 不提供可变全局/顶层可变存储：`(var ...)`、`(global ...)`、`(static ...)`、`(mutable ...)` 是保留的顶层声明关键字，在 `.anl` 前端（无导入与导入展开路径）、导入模块重写以及 Core `.anlir` parser（顶层与函数/基本块指令位置）统一以 `E_UNSUPPORTED`（`[ANL]`，消息 `mutable global declarations are not supported in AnLang 1.x`）拒绝，不进入检查、解释器或 LLVM 后端，也不会被静默忽略或误报为内部错误。编译期常量使用 §1.1 的 `(const NAME TYPE EXPR)`（求值后内联，不产生运行期全局）；C 全局只能经显式 FFI 绑定（`extern.global.get`/`extern.global.set`，见 §6.1 与 [C_FFI.md](C_FFI.md)）在 `unsafe`/FFI 上下文访问。1.x 之后若引入全局存储，将另行规定可变全局、原子/TLS、静态初始化顺序与模块可见性；在此之前不提供受限可变全局或相关选项。

### 1.1 顶层常量

声明语法为 `(const NAME TYPE EXPR)`，也可在名字后写可选可见性 `(pub)`/`(private)`（默认 `pub`）：`(const NAME [(private|pub)] TYPE EXPR)`。

- `NAME` 为 `[A-Za-z][A-Za-z0-9_]*` 标识符，不得以 `anl_mono_` 开头，也不得与已有函数、类型或其他常量重名（重名报 `E_DUPLICATE_NAME`）。
- `TYPE` 仅允许整数标量 `i8`/`i16`/`i32`/`i64`/`u8`/`u16`/`u32`/`u64`、`f32`/`f64`、`bool` 与 `string`；结构体、枚举、数组、引用/指针、`unit`、`u8x16`/`u8x32` 等类型报 `E_UNSUPPORTED`。`i128`/`u128` 继续按既有约定报 `E_UNSUPPORTED`（消息 `128-bit integer types (i128/u128) are not supported`）。
- `EXPR` 仅允许纯编译期可求值表达式：字面量（`(const TYPE LITERAL)`、顶层或组合中按目标类型推断的整数字面量/浮点字面量、`true`/`false`、字符串字面量 `"..."`）、先前声明的已知常量名，以及它们的纯组合：`add`/`sub`/`mul` 与 `.sat` 变体、`band`/`bor`/`bxor`/`bitnot`、`shl`/`shr`、`fadd`/`fsub`/`fmul`/`fdiv`、`eq`/`ne`/`lt`/`le`/`gt`/`ge`、`not`/`and`/`or`、`select`、`if`、`cast wrap`/`cast bits`、`str.concat`/`str.eq`/`str.len`/`str.slice`。常量在编译期完成类型与效果检查并求值，使用时内联为对应的 Core 字面量/字符串指令，因此解释器与 LLVM 原生后端得到相同值。
- 常量初始化器必须无效果/纯：调用声明了效果（`io`/`alloc`/`abort`/`task`）的函数或 `print`/`println`/`eprint` 等副作用操作报 `E_EFFECT_MISMATCH`（消息含 `must be pure`）；调用无效果函数也不在允许的组合内，报 `E_UNSUPPORTED`（消息含 `cannot evaluate`）；其他无法求值的表达式同样报 `E_UNSUPPORTED`。
- 初始化器只能引用在其之前声明的常量（含函数体中对常量的引用）；引用尚未声明的后续常量报 `E_UNKNOWN_NAME`（消息含 `forward reference`），自引用或互相引用成环报 `E_UNSUPPORTED`（消息含 `circular reference` 与 `cycle`）。类型不匹配（声明类型与求值结果不一致，或运算/比较操作数类型不一致）报 `E_TYPE_MISMATCH`；未知常量名报 `E_UNKNOWN_NAME`。
- 跨模块导入：非 `(private)` 常量与函数/类型一样可由其他模块导入，支持限定访问 `<module-id>.NAME`、`(only NAME)` 与 `(only (NAME ALIAS))` 别名；模块内常量在合并后的程序中按模块名前缀隔离，`(private)` 常量不能被其他模块导入或限定访问。
- `.anh` 接口导出与导入：传统 `anlangc anh` 与 `anlangc anh --native` 在当前模块存在公开顶层常量时，于 `(module ...)`（原生接口在 `(abi ...)` 之后）追加确定性的可选 `(consts ...)` 段，每项为求值后的规范字面量 `(const NAME TYPE VALUE)`（`string` 按规范转义，浮点按 `%.17g` 并保留小数点），声明按常量名字典序排序；`(private)` 常量不导出，无公开常量的模块不输出该段且 `.anh` 字节不变。`anh --check` 与 `build` 的同目录 `.anh` 校验按常量名比较类型与值，缺失/多余/不一致均报告 `const NAME` 差异；跨模块 `(import "foo.anh" ...)`（原生 ABI 接口与无 ABI 的传统接口）可读取导出的常量类型与求值，并在消费方展开为常量声明（`(private)` 不可导入）。`.anh` 中不支持的常量形态（非标量类型、畸形/越界值等）稳定报 `E_UNSUPPORTED`，重复常量名报 `E_DUPLICATE_NAME`，不会静默忽略。
- 例：
  ```text
  (const BASE u32 40)
  (const ANSWER u32 (add BASE 2))
  (const LABEL string (str.concat "ans" "wer"))
  (fn main (params) (ret u32) (effects io)
    (println ANSWER)
    (println (str.eq LABEL "answer"))
    (return (const u32 0)))
  ```

## 2. 函数

```text
(fn NAME
  (params (NAME TYPE)...)
  (ret TYPE)
  (effects EFFECT...)
  [(safety unsafe)]
  STATEMENT...)
```

- 参数和返回类型必须显式写出；不写区域参数，不使用生命周期标注。
- 效果集合显式声明，与 Core 相同：`io`、`alloc`、`abort`、`task`。
- `(safety unsafe)` 位于 `(effects ...)` 之后、可选 `(export c)` 之前；省略等价于安全函数。不安全函数内可以省略原始操作的 `(unsafe ...)` 包装，安全函数内的每个原始操作和含指针聚合操作仍必须显式包在 `(unsafe EXPR)` 中。
- 不声明 `locals`；`let` 语句自动生成 Core 局部槽。
- 返回 `unit` 的函数如果自然到达末尾，会自动补 `(return)`。

### 2.1 函数类型

函数值类型写作：

```text
(fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

- `(params ...)` 按顺序只列出参数类型，不写参数名；无参数写 `(params)`。
- `(ret TYPE)` 必须有且只有一个返回类型；返回 `unit` 时写 `(ret unit)`。
- `(effects ...)` 必须显式写出，不能省略；空效果集合写 `(effects)`，效果取自 `io`、`alloc`、`abort`、`task`，作为集合参与类型相等比较。
- 函数类型可以出现在参数、返回类型、结构体字段、枚举载荷、固定数组元素和局部变量推断结果中；可以嵌套。
- 函数值是 Copy 值，没有所有权、区域或释放义务；不能 `const`、`cast`、`cmp` 或打印。
- 函数类型不得出现在 `(export c)` 签名、extern/C 绑定或任何 C ABI 类型位置中（检查期报 `E_TYPE_INVALID`）。
- 泛型声明（函数或泛型类型字段/载荷）中的函数类型可以引用外层 `(type-params ...)` 绑定的类型参数；函数类型自身不得声明 `(type-params ...)`（报 `E_TYPE_INVALID`，消息 `function types cannot declare type parameters`），原始指针类型仍不得出现在函数类型参数/返回中；非泛型上下文中的未绑定类型原子仍按既有规则报错。
- `(fnref (inst NAME TYPE...))` 可取得泛型函数模板 `NAME` 的显式实例函数值；`NAME` 必须是非私有泛型函数模板，类型实参元数必须与 `(type-params ...)` 匹配，结果类型为代入类型实参后的函数类型。该函数值会单态化并重写为具体实例符号，在解释器与 LLVM 后端执行；目标带 `(regions ...)` 或 `(safety unsafe)` 报 `E_UNSUPPORTED`。
- 阶段 0 记录的「没有闭包」缺口已由 S1 Copy 捕获闭包垂直切片部分闭合：安全闭包支持 `(closure [(safety unsafe)]? (params (NAME TYPE)...) (ret TYPE) (effects ...) (captures CAPTURE...) BODY...)`，其中无捕获闭包规范化为 Copy 的 `(fn ...)` 值并与 `(fnref NAME)` 类型互操作，Copy 类型捕获写成裸 `NAME` 并产生独立线性非 Copy 的 `(closure (params T...) (ret T) (effects ...) (captures (copy T)...))` 类型；捕获闭包可显式 `(drop ...)`，在模块内部参数/返回/聚合/`if` 分支中逃逸。S2 已支持 `(move NAME)` 拥有捕获、`capture.set`/`set` 可变捕获槽、逆序捕获释放与 `own` 一次释放；S3a 支持局部变量/函数参数共享 `(borrow NAME)` 捕获（只读 `(ref r0 T)` lift 绑定、环境指针槽、无运行期区域/贷款指令，源生命周期/逃逸/冲突按 `E_LOAN_CONFLICT`/`E_REGION_ESCAPE` 拒绝）；S3b-a 支持局部变量/值参数 `(borrow-mut NAME)` 可变借用捕获（`(ref-mut r0 T)` lift 绑定、环境指针槽、直接调用/移动/drop 与标量/结构体整体写入及字段读取，源独占贷款冲突/逃逸按 `E_LOAN_CONFLICT`/`E_REGION_ESCAPE` 拒绝）；S3b-b 支持直接 `(borrow-mut NAME)` 闭包值跨同步函数边界传参并在被调方调用/移动/drop 恰好消费一次（顶层 `call`/`call.fn`/`call.closure` 与静态函数值，调用方源独占贷款在闭包存活期间保持、消费调用返回后源可复用；返回逃逸/未消费/使用已消费闭包/聚合存储/嵌套捕获仍稳定拒绝）；S3b-c 支持 lift 体内对 `(borrow-mut NAME)` 捕获重借：`(with-borrow NAME BIND BODY)` 建立临时只读 `(ref frame T)` 贷款，`(with-borrow-mut NAME BIND BODY)` 建立临时独占 `(ref-mut frame T)` 贷款并在 `BODY` 结束 `loan.end`，写操作对捕获源与调用方可见，作用域内捕获冲突读写/共享视图写入/嵌套冲突重借报 `E_LOAN_CONFLICT`/`E_TYPE_INVALID`，重借绑定逃逸报 `E_LOAN_END_LIVE_REF`，非 Copy move-out/drop/capture-as-value 仍保持原稳定诊断；S3b-d 支持外层闭包以 `(move f)` 捕获已构造的 `(borrow-mut x)` 闭包值并在外层 lift 体内经 `call.fn f` 调用、在外层 `closure.drop`/消费调用时递归释放内层闭包并结束源 `x` 独占贷款（源 `x` 在外层闭包存活期间仍受 `E_LOAN_CONFLICT` 保护、释放后可复用，混合捕获/分支/循环/跨函数传参/unsafe 外层/导入重写双后端一致），lift 体内构造 `(borrow-mut x)` 内层捕获、外层闭包返回/逃逸/按值或借用捕获/非 Copy 捕获移出仍稳定拒绝；S3b-e 支持在本地结构体字段、枚举载荷与定长数组中存储 `(borrow-mut NAME)` 闭包，经字段 `call.fn`、`(get h f)`/`match`/数组 slice+index 提取消费，显式或自动聚合 `drop` 递归释放闭包环境并结束转移后的源独占贷款（源在聚合存活期受 `E_LOAN_CONFLICT` 保护、释放后可复用），混合捕获/`set`/分支/循环/嵌套外层聚合与导入重写均保持双后端一致；聚合多闭包提取、按值或 `(move h)` 捕获闭包聚合、聚合跨函数实参（S3b-i 起直接本地聚合同步实参已支持）、match/slice 结果闭包与聚合返回逃逸仍稳定拒绝；S3b-f 支持在外层 `(borrow-mut x)` 闭包 lift 体内构造内层 `(captures (borrow-mut x))` 闭包并调用/移动/本地聚合存储/drop（内层临时独占重借贷款、外层源冲突与释放后可复用，跨函数同步传递与导入重写双后端一致），内层返回/聚合返回逃逸、被外层闭包按 move/borrow/value 捕获、共享 borrow 捕获外层 borrow-mut、非 borrow-mut/copy/move/共享源或外层参数构造、外层 owned 捕获槽 `set` 存储与缺 `alloc` 等稳定拒绝；S3b-g 支持外层闭包以 `(move h)` 捕获类型包含 borrow-mut 闭包的直接本地聚合（结构体字段/枚举载荷/定长数组元素，含嵌套聚合），转移后的源独占贷款随外层闭包存活、外层 lift 体内经字段路径`(call.fn (get h f))` 调用内层闭包、外层 `closure.drop`/跨函数消费递归释放聚合并结束贷款后源可复用，按值/共享借用捕获此类聚合、聚合跨函数实参、外层闭包返回逃逸、lift 体内聚合 move 捕获、owned 捕获槽 `set` 存储与 move 捕获聚合的 `get`/`match`/slice 移出提取仍稳定拒绝；S3b-i 起允许持有 `(borrow-mut NAME)` 闭包的本地聚合（结构体/枚举/定长数组，含嵌套与多闭包聚合）按值作为 `call`/`call.fn`/`call.closure`/静态函数值同步实参传入函数，被调方消费参数并可经字段/载荷/索引调用或继续转发，调用方源贷款在调用期保持、返回后源可复用且聚合变量已移动，导入重写与直接闭包+聚合混合实参支持，callee 返回/逃逸、未消费、源冲突、多闭包单提取与 `call.trait`/`call.dyn`/公开 `.anh`/C ABI 闭包仍稳定拒绝；S3c 起有捕获的 `(safety unsafe)` 闭包类型/表达式携带 safety，rawptr 仅 unsafe 闭包参数/返回/捕获允许，调用须在 `(unsafe ...)` 或 `(safety unsafe)` 函数内（否则 `E_UNSAFE_CONTEXT` `call to unsafe closure requires unsafe context`），safe/unsafe 闭包类型互相不匹配（`E_TYPE_MISMATCH`），无捕获 unsafe 闭包不改写为 `(fn ...)` 而以 `E_UNSUPPORTED` 拒绝；非直接闭包容器跨函数传参、聚合多闭包提取、match/slice 结果闭包、内层闭包被外层闭包捕获/外层 owned 捕获槽存储/不支持源构造、外层嵌套闭包返回/逃逸/按值或借用捕获、lift 体内非 Copy move-out/drop、字段/聚合借用捕获语法、`own`/`shared` 句柄借用、闭包返回/公开 `.anh`/泛型/trait/协程/FFI 借用闭包仍按 `docs/CLOSURES.md` 第 10–11 节以 `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_TYPE_MISMATCH`/`E_REGION_ESCAPE` 明确拒绝。函数值仍不与 C 函数指针（`(fnptr ...)` / `(extern_fn ...)`）互转。完整规格见 [CLOSURES.md](CLOSURES.md)；门禁 `make closures-spec-test`（`tests/closures_spec_smoke.py`，输出 `CLOSURES_SPEC_OK`）、`make closures-copy-test`（`tests/closures_copy_smoke.py`，输出 `CLOSURES_COPY_OK`）、`make closures-move-test`（`tests/closures_move_smoke.py`，输出 `CLOSURES_MOVE_OK`）、`make closures-borrow-test`（`tests/closures_borrow_smoke.py`，输出 `CLOSURES_BORROW_OK`）、`make closures-borrow-mut-test`（`tests/closures_borrow_mut_smoke.py`，输出 `CLOSURES_BORROW_MUT_OK`）、`make closures-borrow-mut-call-test`（`tests/closures_borrow_mut_call_smoke.py`，输出 `CLOSURES_BORROW_MUT_CALL_OK`）、`make closures-borrow-mut-reborrow-test`（`tests/closures_borrow_mut_reborrow_smoke.py`，输出 `CLOSURES_BORROW_MUT_REBORROW_OK`）、`make closures-borrow-mut-nested-test`（`tests/closures_borrow_mut_nested_smoke.py`，输出 `CLOSURES_BORROW_MUT_NESTED_OK`）、`make closures-borrow-mut-aggregate-test`（`tests/closures_borrow_mut_aggregate_smoke.py`，输出 `CLOSURES_BORROW_MUT_AGGREGATE_OK`）、`make closures-borrow-mut-inner-test`（`tests/closures_borrow_mut_inner_smoke.py`，输出 `CLOSURES_BORROW_MUT_INNER_OK`）、`make closures-borrow-mut-outer-agg-test`（`tests/closures_borrow_mut_outer_agg_smoke.py`，输出 `CLOSURES_BORROW_MUT_OUTER_AGG_OK`）、`make closures-unsafe-test`（`tests/closures_unsafe_smoke.py`，输出 `CLOSURES_UNSAFE_OK`）与 S4-a 互操作拒绝/审计门禁、S4-b 缓存指纹审计/1.0 文档边界 `make closures-interop-test`（`tests/closures_interop_smoke.py`，输出 `CLOSURES_INTEROP_OK`；闭包签名/捕获/borrow/borrow-mut/unsafe/布局变化使 `.anlcache` 失效且泛型闭包类型实参产生互异 `.anlinstcache` 键，内部闭包修改保持公开 `.anh` 字节稳定；`closures_codegen` 与 `(closures ...)` 在 1.0 仅预留不实现/不写入 `.anh`/缓存，公开 ABI 不变；模块内部具体泛型实例以闭包类型作类型实参的既有行为保持）。

详见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)。

### 2.2 泛型声明与显式实例化（阶段 12(b)/12(c)）

阶段 12(b) 实现泛型声明语法与结构检查；阶段 12(c) 在检查前按需单态化并检查/解释执行具体实例；阶段 12(e1) 起原生 `build`/`emit-llvm`/`native-run` 也消费同一具体 Core 并执行泛型实例；阶段 12(e2a) 起 `.anh` 接口持久化公开泛型模板并支持跨模块泛型导入；阶段 12(e3) 起调试实例 DWARF 行映射已落地（见 [DEBUGGING.md](DEBUGGING.md) 与 `make generics-dwarf-test`）。

- 函数签名可在可选属性（`private`/`pub`、`inline`、`doc`）之后、`(params ...)` 之前写一个 `(type-params (T ...))`，例如：
  `(fn box_get (type-params (T)) (params (b (Box T))) (ret T) (effects) (return (get b value)))`。
  类型参数列表必须非空、名字为 `[A-Za-z][A-Za-z0-9_]*` 且不得重复、不得与原始类型原子同名；泛型函数不得带 `(export c)`。
- 结构体和枚举在类型名之后、可选 `(repr ...)` 之前允许 `(type-params (T ...))`；`(type opaque ...)` 不支持类型参数。类型名允许首字母大写（如 `Pair`、`Option`、`Box`），既有小写命名保持不变。
- 类型语法新增类型应用 `(Ctor TYPE...)`，其中 `Ctor` 是已声明泛型类型，元数必须匹配；无参数类型只能写原子形式。模板体内类型参数可以出现在函数值类型 `(fn ...)` 的参数/返回位置（引用外层绑定的类型参数），但不得本身再被应用；函数类型自身不得声明 `(type-params ...)`；`(inst ...)` 只能作为 `(call ...)` 目标或 `(fnref ...)` 目标。
- 调用泛型函数写显式实例化 `(call (inst NAME TYPE...) ARG...)`，取得单态函数值写 `(fnref (inst NAME TYPE...))`；省略 `(inst ...)`（裸调用/裸 `fnref` 泛型函数）、对非泛型函数写 `(inst ...)`、类型实参元数不符、未知模板或在 `let`/参数/返回类型/`call.fn` 目标等非 `call`/非 `fnref` 目标位置使用 `(inst ...)` 都会在解析/结构检查阶段报错。
- 阶段 12(f2b2)-4e-1 起函数签名在可选 `(type-params ...)`/`(bounds ...)`/`(where ...)` 之后、`(params ...)` 之前还允许可选 `(regions r1 r2 ...)` 与可选单个 `(outlives r1 r2)`；区域名为标识符、不得重复或使用 `frame`/`static`，并为该函数签名/函数体类型中的 `(ref r T)`/`(ref-mut r T)`/`(slice ...)` 绑定区域名。未声明区域在类型检查阶段报 `E_UNKNOWN_NAME` `"unknown region"`；不写这些子句的函数保持原有行为。跨模块调用带 `(regions ...)` 的模板时前端按实参引用映射形式区域并替换返回类型区域；`.anh` 模板、跨模块导入与实例缓存保留区域形状。
- 阶段 2/3/4/5/6 起支持静态 trait/impl/约束切片、默认方法、泛型 impl、关联类型与关联常量（完整设计、错误码表与迁移路径见 [TRAITS.md](TRAITS.md)，阶段 7 GAT 泛型关联类型规格设计见 [TRAITS_GAT.md](TRAITS_GAT.md)，阶段 8 trait 对象/方法值语法与诊断见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)，测试入口 `make traits-test`、`make traits-spec-test`、`make traits-default-test`、`make traits-generic-test`、`make traits-assoc-test`、`make traits-const-test`、`make traits-gat-spec-test`、`make traits-gat-7d-test`、`make traits-object-spec-test`、`make traits-object-syntax-test` 与 `make traits-instcache-test`）：
  - 顶层 `(trait NAME ...)` 声明能力接口，子项为 `(fn METHOD (params ...) (ret ...) (effects ...) [默认体...])`、`(assoc type NAME)` 或 supertrait 子句 `(supertrait Parent...)` / `(supertraits Parent...)` 或 `(assoc const NAME TYPE VALUE)`（TYPE 为整数标量类型，VALUE 为纯整数字面量/既有 const 形式）；方法签名可使用 `Self`、当前 trait 声明的关联类型名、`(regions ...)`/`(outlives ...)`/`(safety ...)`，不支持泛型 trait 方法；supertrait 父 trait 必须已声明、不可重复或成环，`impl Child for T`（具体/泛型/blanket）必须同时具备通过 impl 表或 bounds 求解的 `impl Parent for T`（否则 `E_TRAIT_BOUND`），`(bounds (Child T))`/`(where (Child T))` 通过 supertrait 传递蕴含允许 `(call.trait Parent ...)` 与默认体/关联投影解析；supertrait 子句只允许在 trait 声明中（其他位置报 `E_TYPE_INVALID`）；GAT 泛型关联类型实现（阶段 7A–7D 已支持 `(assoc type NAME (type-params (T ...)))` 声明、具体/泛型 impl GAT 绑定、投影解析、supertrait 父 GAT 投影与 `.anh` GAT 契约；空 `(type-params ())` 列表以 `E_TYPE_INVALID` 文本 `associated type type-params must not be empty` 拒绝，阶段 7 规格见 [TRAITS_GAT.md](TRAITS_GAT.md)），遗留 `(super ...)` 形态仍以 `E_UNSUPPORTED` 拒绝；
  - 顶层 `(impl [type-params] [bounds] TRAIT TYPE [(assoc type NAME TYPE)|(assoc const NAME VALUE)...] (fn METHOD ...)...)` 为具体闭合类型（标量/`bool`/`string`、具体命名 struct/enum 或具体类型应用）或泛型/blanket 模式实现 trait；泛型 impl 形式为 `(impl (type-params (T ...)) [(bounds|where (TRAIT TYPE)...)] TRAIT TYPE ...)`，目标可使用嵌套类型应用（如 `(Box (Box T))`）、多类型参数与裸类型参数 blanket 目标，每个类型参数必须被目标使用且不可被应用，bounds 仅在声明 type-params 时允许且 bounds/where 不可同时/重复出现；impl 级 bounds 在实例化时随具体类型实参传递并递归求解（缺失/递归义务报 `E_TRAIT_BOUND`）。每个 trait 关联类型与关联常量必须在 impl 中恰好绑定一次（关联类型绑定为具体类型、既有泛型实例或泛型 impl 类型参数；关联常量绑定为与声明 TYPE 匹配的纯整数字面量/既有 `(const TYPE LITERAL)` 形式；缺失/多余报 `E_TRAIT_METHOD`，重复报 `E_IMPL_CONFLICT`，非法绑定类型或值类型/范围不符报 `E_TYPE_INVALID`）；方法名集合与签名（`Self := TYPE` 与关联类型名 := 绑定后的参数/返回/区域 alpha 等价/安全属性/效果）必须与 trait 一致，模板/具体/blanket 模式重叠报 `E_IMPL_CONFLICT`，跨模块孤儿实现（头部为外部类型或未覆盖类型参数）报 `E_ORPHAN_IMPL`，方法缺失/多余/签名不匹配报 `E_TRAIT_METHOD`，仅效果不一致报 `E_EFFECT_MISMATCH`；
  - 函数签名在 `(type-params ...)` 之后、`(regions ...)` 之前可写一个 `(bounds (Trait Type)...)` 或等价 `(where (Trait Type)...)` 子句（不能同时写两者）；模板实例化时按替换后的义务查找唯一 impl，缺失报 `E_TRAIT_BOUND`（带 `in instance ...` 实例链）；顶层 `(where ...)` 仍报 `E_UNSUPPORTED`；
  - 表达式/语句 `(call.trait TRAIT METHOD ARG...)` 或显式 `(call.trait (TRAIT TYPE) METHOD ARG...)` 在模板或具体函数中静态解析为唯一 impl 方法并改写为普通 `(call anl_impl_... )`；无法推断/冲突 `Self` 报 `E_TYPE_INVALID`；解释器与 LLVM 后端只看到普通具体调用，不生成 vtable 或运行时字典；
  - 关联常量访问写 `(const.trait (TRAIT TYPE) NAME)`（显式 Self 类型，可出现在 trait 默认体、impl 方法与带 bound 的泛型函数投影中），前端降级为 Core `(assoc-const TRAIT ITEM TYPE)` 并在单态化/impl 解析时替换为具体 Core `(const TYPE LITERAL)`；无匹配 impl 或缺 bound 报 `E_TRAIT_BOUND`，未知 trait/常量报 `E_UNKNOWN_NAME`；
  - `.anh` 可选 `(traits ...)`/`(impls ...)` 段规范化序列化 GAT 声明 `(assoc type NAME (type-params (T ...)))` 与绑定 `(assoc type NAME (type-params (U ...)) TYPE)`，保留声明顺序、元数、参数名与参数顺序；impl 方法体变化不改变契约，绑定类型/元数/参数名变化由 `anh --check` 检为差异；无 trait 模块（含非 GAT trait/impl 模块）在阶段 2C 前的原有段格式基础上仅在存在的 `(traits ...)`/`(impls ...)` 段开头增加确定性哈希字段（无 trait 模块不出现该段且输出逐字节不变）：`(traits (contract-hash "<64 lowercase hex>") (codegen-hash "<64 lowercase hex>") (trait ...))` 与 `(impls (contract-hash "<64 lowercase hex>") (codegen-hash "<64 lowercase hex>") (impl ...))`。哈希为对各声明规范化单行文本（按源码顺序、每行以 `\n` 结尾）计算并编码为小写十六进制的 SHA-256：`contract-hash` 使用不含方法默认体的 trait 规范化声明与不含方法体的 impl 规范化声明（含 type-params/bounds/目标模式/关联绑定/方法签名/关联常量值），`codegen-hash` 在 `contract-hash` 基础上额外包含 trait 方法默认体（impl 方法体仍不计入）；同一输入两次 `anh` 输出字节与 SHA-256 一致。`anh --check`、构建前同目录 `.anh` 导入契约比较与 `.anlcache`/`.anlinstcache` 实例缓存键（`build_instance_key` 对声明 trait/impl 的模块追加 `traits_contract`/`traits_codegen`/`impls_contract`/`impls_codegen` 字段，构建指纹同步追加）校验上述哈希：trait 方法签名/默认体、impl 方法签名或泛型 impl 头部变化报差异并失效缓存，impl 方法体单独变化保持 `.anh` 与实例缓存键不变；篡改/缺失/畸形哈希字段被拒绝；原生 ABI 仍拒绝公开 trait/impl/GAT 导出；门禁 `make traits-instcache-test`（`tests/traits_instcache_smoke.py`，输出 `TRAITS_INSTCACHE_OK`）；
  - trait 名不能作为普通类型使用；trait 对象类型必须显式写 `(dyn Trait)`（阶段 8A 已结构化解析并保留 `(dyn Trait)` 类型与 `(dyn.make ...)`/`(call.dyn ...)`/`(method ...)` 形态；`(dyn.make ...)`/`(drop ...)` 由阶段 8B 实现，`(call.dyn ...)` 动态分派由阶段 8C 实现，`(method ...)` 保持阶段 8D 前拒绝，见 §2.3 与 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)）；用户函数名/类型名/trait 名不得使用编译器保留前缀 `anl_mono_` 或 `anl_impl_`（`E_DUPLICATE_NAME`）。- 泛型模板经降级保留在中间 Core 中（带 `(type-params ...)` 与类型应用）；`anlangc parse`/`lower` 保持该中间形态。阶段 12(c) 起 `anlangc check`/`run` 等在解析后执行模板提取与按需单态化，再对具体 Core 做类型/效果/所有权检查与解释执行；阶段 12(e1) 起原生 `build`/`emit-llvm`/`native-run` 同样使用单态化后的具体 Core 生成 LLVM 并执行，不再对泛型输入报 `E_UNSUPPORTED`（泛型语法/检查错误保留原有诊断码）；阶段 12(e2a) 起导入重写器保留泛型声明与 `(inst ...)`/类型应用并写入 `.anh` 模板段，阶段 12(e3) 起调试实例 DWARF 行映射已落地（`make generics-dwarf-test`）。完整语义见 [GENERICS.md](GENERICS.md)。

### 2.3 trait 对象与方法值语法（阶段 8A）

阶段 8A 在 `.anl`、`.anlir` 与导入展开中结构化解析并保留以下显式形态（不改变既有 `call.trait` 静态单态化分派）：

```text
(dyn Trait)                              ; trait 对象类型（仅允许一个可见 trait）
(dyn.make TRAIT EXPR)                    ; 构造 trait 对象（阶段 8B 已实现）
(call.dyn TRAIT METHOD RECEIVER ARG...)  ; 动态分派调用（阶段 8C 已实现）
(method (TRAIT TYPE) METHOD RECEIVER)    ; 显式 trait 与具体 Self 类型的方法值
(method TRAIT METHOD RECEIVER)           ; 从接收者推断 Self 的方法值
(method (TRAIT TYPE) METHOD)             ; 无捕获静态未绑定方法值
```

- `(dyn ...)` 必须且只能包含一个当前作用域可见的 trait；裸 `dyn`、空 `(dyn)` 或非原子参数报 `E_TYPE_INVALID [TYPE] dyn type must be (dyn TRAIT)`，多 trait 报 `E_TYPE_INVALID [TYPE] dyn type takes exactly one trait in this version`，未知/不可见 trait 报 `E_UNKNOWN_NAME [NAME] unknown trait Trait`。
- 阶段 8B 已实现对象安全、胖指针与静态构造：`(dyn Trait)` 必须引用对象安全 trait（trait 级类型参数、泛型 trait 方法/impl 方法形态、关联类型/关联常量/GAT、按值/`own` `Self` 接收者、`Self` 非接收者位置、递归非对象安全 supertrait、默认体纯度违反等报 `E_TRAIT_OBJECT [TYPE]`，消息形态见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md) §7.2）；`(dyn Trait)` 运行时为两个指针宽度字段 `{data, vtable}`（`x86_64` 16 字节、对齐 8，`VTABLE_ABI_VERSION = 1`），按值线性消费。
- `(dyn.make TRAIT EXPR)` 将 `EXPR` 的具体值移动并堆分配包装为 `(dyn Trait)`，要求 `alloc` 效果，静态唯一解析 `impl TRAIT S`（缺失报 `E_TRAIT_BOUND`）；生成的静态只读 vtable 为 `size: u64, align: u64, drop: fnptr, method[0]...`，按 supertrait 闭包深度优先前序（声明顺序）再当前 trait 方法声明顺序分配槽位，内部符号名 `anl_vtable_<encoded module>__<encoded trait>__<encoded type>`，thunk 第一参数为 data 指针并调用既有 `anl_impl_*` 具体方法；`(drop DYN_OBJ)` 经 vtable drop 槽丢弃具体值后释放 data，静态所有权保证恰好一次消费（重复消费 `E_INIT_READ`、未消费 `E_UNCONSUMED_VALUE`）。
- `(dyn Trait)` 出现在 FFI/`(export c)`/原生公开导出签名报 `E_TYPE_INVALID [TYPE] trait-object type is not allowed in C ABI signatures`；`(call.dyn TRAIT METHOD RECEIVER ARG...)` 在阶段 8C 已实现动态分派：解释器/LLVM 按 vtable 槽间接调用 thunk，接收者支持 `(ref r (dyn Trait))`/`(ref-mut r (dyn Trait))`/拥有 `(dyn Trait)`，接收者与实参数量/类型不匹配报 `E_TYPE_MISMATCH` 稳定诊断，方法效果并入调用者（`E_EFFECT_MISMATCH`），`(safety unsafe)` 方法需处于 `(unsafe ...)` 或 `(safety unsafe)` 函数（`E_UNSAFE_CONTEXT`），借用对象/返回借用逃逸沿用 `E_REGION_ESCAPE`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT`；`(method ...)` 在阶段 8D 实现前保持 `E_TYPE_INVALID [ANL] unknown expression form`，裸动态未绑定方法值报 `E_TRAIT_OBJECT [TYPE] dyn method value requires a receiver`。
- 无 trait 对象模块的 `lower`/LLVM IR/`.anh` 字节不变；同一 `(Trait, ConcreteType)` 的 vtable/thunk IR 逐字节确定（`emit-llvm` 两次一致）。这些正反例在 `parse`/`check`/`run`/`emit-llvm`/`build`/`native-run` 与 `--json` 下一致；门禁 `make traits-object-safety-test`（`tests/traits_object_safety_smoke.py`，`TRAITS_OBJECT_SAFETY_OK`）、`make traits-object-dyn-test`（`tests/traits_object_dyn_smoke.py`，`TRAITS_OBJECT_DYN_OK`）与 `make traits-object-syntax-test`。
- `.anh` 可选 `(trait-objects (abi-version 1) (vtables ...))` 段由阶段 8E 发射：仅当模块公开接口或实现出现 `(dyn Trait)`/`(dyn.make ...)`/`(call.dyn ...)`/方法值时出现，按 trait 名排序列出 vtable，槽序为 supertrait 闭包深度优先后接本 trait 方法声明顺序，槽项记录连续索引、`Trait.method`、接收者模式、规范化效果、返回类型与 SHA-256 前 16 位摘要，不包含 impl 方法体或私有符号；无 trait 对象模块与静态 trait 模块的 `.anh` 逐字节不变。`anh --check`、`build` 同目录接口校验与 `.anh` 导入严格校验 `(abi-version 1)`、字段完整性及槽结构：版本不兼容报 `E_FFI_ABI [FFI] unsupported trait object ABI version N (expected 1)`，畸形段报 `E_TYPE_INVALID [INTERFACE] malformed trait-objects section: ...`，契约变化报 `trait object contract mismatch for Trait`，退出码 1 且不写产物/缓存，并使增量构建缓存指纹失效；门禁 `make traits-object-abi-test`（`tests/traits_object_abi_smoke.py`，输出 `TRAITS_OBJECT_ABI_OK`）。

## 3. 表达式

| 形式 | 说明 |
|---|---|
| `name` | 读取变量；Copy 类型生成 `copy`，其他类型生成 `move` |
| `(const TYPE LITERAL)` | 标量常量，语法与 Core 相同 |
| `(add a b)`、`(sub a b)`、`(mul a b)` | 同类型整数的回绕运算（`wrap`） |
| `(add.checked a b)` 等 | 同类型整数的检查运算，返回 `(result T)`；还有 `sub.checked`、`mul.checked`、`div.checked`、`rem.checked` |
| `(eq a b)`、`(ne ...)`、`(lt ...)`、`(le ...)`、`(gt ...)`、`(ge ...)` | 比较运算，结果 `bool` |
| `(not a)`、`(and a b)`、`(or a b)` | 布尔逻辑运算 |
| `(band a b)`、`(bor a b)`、`(bxor a b)`、`(bitnot a)` | 位运算 |
| `(shl a b)`、`(shr a b)` | 移位运算（wrap 模式） |
| `(fadd a b)`、`(fsub ...)`、`(fmul ...)`、`(fdiv ...)` | 浮点运算 |
| `(add.sat a b)`、`(sub.sat ...)`、`(mul.sat ...)` | 饱和算术 |
| `(cast MODE TYPE expr)`、`(select cond a b)` | 数值转换与条件选择 |
| `(simd.splat_u8 x)` | 把 `u32` 低 8 位铺满 16 字节，结果 `u8x16` |
| `(simd.splat_u8_32 x)` | 把 `u32` 低 8 位铺满 32 字节，结果 `u8x32` |
| `(simd.load_str16 s off)` | 从 `string` 的 `u64` 偏移读取 16 字节，越界位置补 0，结果 `u8x16` |
| `(simd.load_str32 s off)` | 从 `string` 的 `u64` 偏移读取 32 字节，越界位置补 0，结果 `u8x32` |
| `(simd.load_str16_unchecked s off)` | 未检查读取 16 字节，结果 `u8x16`；调用者保证 `off + 16 <= str.len(s)`，原生后端直接发射未对齐向量 load，越界为未定义行为（解释器仍安全按越界补 0） |
| `(simd.load_str32_unchecked s off)` | 未检查读取 32 字节，结果 `u8x32`；调用者保证 `off + 32 <= str.len(s)`，其余同 `load_str16_unchecked` |
| `(simd.shr_u8 v n)`、`(simd.shl_u8 v n)` | 逐字节逻辑右/左移，`n` 为 `u32`（运行时值或常量）；每字节独立移入 0，`n >= 8` 时所有字节为 0；操作数与结果同宽（`u8x16` 或 `u8x32`） |
| `(simd.sub_u8_16 v k)`、`(simd.sub_u8_32 v k)` | 逐字节回绕减法 `(v[i] - (k & 0xFF)) & 0xFF`，`k` 为 `u32`（常量或运行时值）；也接受通用写法 `(simd.sub_u8 v k)`；需要 `alloc` 效果 |
| `(simd.add_u8_16 v k)`、`(simd.add_u8_32 v k)`、`(simd.add_u8 v k)` | 逐字节回绕加法 `(v[i] + (k & 0xFF)) & 0xFF`；需要 `alloc` 效果 |
| `(simd.eq a b)`、`(simd.lt a b)`、`(simd.gt a b)` | 逐字节比较（`lt`/`gt` 无符号），真为 `0xFF`、假为 `0x00`，结果与操作数同宽（要求两个操作数同为 `u8x16` 或同为 `u8x32`） |
| `(simd.and a b)`、`(simd.or a b)`、`(simd.xor a b)`、`(simd.not a)` | 逐位向量运算，结果与操作数同宽 |
| `(simd.shuffle_u8 v mask)` | 逐字节查表（`pshufb`/AVX2 `vpshufb`）：`mask` 最高位为 1 输出 0，否则取 `v` 对应 16 字节 lane 内 `mask & 15` 位置；`u8x32` 按两个 128 位 lane 独立查表，结果与操作数同宽 |
| `(simd.movemask v)` | 取 16 或 32 个字节的最高位组成掩码（`u8x16` 用低 16 位、`u8x32` 用 32 位），结果 `u32` |
| `(simd.extract v idx)` | 读取 `u64` 下标处的字节（0..255）；`idx >= 16`（`u8x16`）或 `idx >= 32`（`u8x32`）返回 0，结果 `u32` |
| `(vec.copy_within_u32 h dst src n)` | 在 `u32` 向量内做 `memmove` 语义区间拷贝（允许重叠），下标/数量为 `u64`；越界返回 `false` 且不写入，结果 `bool` |
| `(vec.fill_u32 h dst value n)` | 用 `value u32` 填充从 `dst` 起 `n` 个元素；越界返回 `false` 且不写入，结果 `bool` |
| `(str.load_u64_le_unchecked s off)`、`(str.load_u32_le_unchecked s off)`、`(str.load_u16_le_unchecked s off)` | 未检查小端读取 8/4/2 字节（结果 `u64`/`u32`/`u32`，16 位零扩展）；调用者保证 `off + 8/4/2 <= str.len(s)`，原生后端直接发射单条 `align 1` load，越界为未定义行为（解释器安全返回 0） |
| `(str.byte_at_unchecked s off)` | 未检查读取 1 字节并零扩展为 `u32`；前提 `off < str.len(s)`，原生后端单条 `load i8`，越界为未定义行为（解释器安全返回 0） |
| `(str.slice_unchecked s start end)` | 返回 `s[start:end)` 的零拷贝视图，结果 `string`；前提 `start <= end <= str.len(s)`，原生后端只做指针偏移与长度减法 |
| `(str.count_digits8_unchecked s off)` | 统计 `s[off..off+8]` 开头连续 ASCII 数字（0–8），遇非数字停止，结果 `u64`；前提 `off + 8 <= str.len(s)`，越界为未定义行为（解释器安全截断）；需要 `alloc` 效果 |
| `(str.parse_digits8_unchecked s off count)` | 解析 `s[off..off+count)` 的 `count` 个数字为 `u64`（前提 `off + count <= str.len(s)`、`1 <= count <= 8`、全部为数字）；原生后端 64 位 load + SWAR 打包，剩余不足 8 字节时以内联标量循环兜底；需要 `alloc` 效果 |
| `(vec.data_addr_u32 h)` | 返回 `vec<u32>` 数据区首字节原始地址（元素 4 字节对齐），结果 `u64`；无效句柄返回 0；任何改变容量的操作（push/append/reserve/shrink/free 等）后地址失效；需要 `alloc` 效果 |
| `(bytes.data_addr h)` | 返回 bytes 数据区首字节原始地址，结果 `u64`；无效句柄返回 0；任何可能重分配/迁移缓冲的操作后地址失效；需要 `alloc` 效果 |
| `(bytes.new_from_raw p len)` | 把 `(rawptr u8)`/`(rawptr-mut u8)` 指针 `p` 的前 `len u64` 字节复制进新的独立拥有 bytes 句柄，结果 `i64`；`len == 0` 返回有效空句柄；`p` 为 null 且 `len > 0`、`len > (1<<48)`、地址无效或分配失败返回 `0`；需 `unsafe` 与 `alloc` 效果 |
| `(bytes.append_raw h p len)` | 把 `p[0..len)` 追加到句柄 `h` 末尾（容量不足自动扩容），结果 `bool`；无效句柄、null 指针配非零长度或过大长度返回 `false` 且不修改；`len == 0` 且句柄有效返回 `true`；需 `unsafe` 与 `alloc` 效果 |
| `(bytes.copy_to_raw h src_off dst len)` | 把 `h[src_off .. src_off+len)` 写入 `(rawptr-mut u8)` 缓冲区 `dst[0..len)`，结果 `bool`；要求 `src_off <= len(h)` 且 `len <= len(h) - src_off`，越界返回 `false` 不写入；`dst` 为 null 且 `len > 0` 返回 `false`；`len == 0` 且偏移合法返回 `true`；需 `unsafe` 与 `alloc` 效果 |
| `(vec.get_u32_unchecked h idx)`、`(vec.set_u32_unchecked h idx v)` | 未检查读取/写入 `u32` 元素（`idx u64`），前提 `idx < vec.len(h)`；读返回 `u32`（无效句柄返回 0），写返回 `bool`（无效句柄返回 `false`），原生后端直接指针运算 + load/store |
| `(vec.append_u32_unchecked h v)`、`(vec.append_u32_4_unchecked h a b c d)`、`(vec.append_u32_5_unchecked h a b c d e)` | 未检查追加 1/4/5 个 `u32`，结果 `bool`；前提容量足够（可先用 `(vec.reserve_u32 h (add (vec.len_u32 h) EXTRA))`），原生后端直接写元素并更新 len，批量版用 8 字节打包 store |
| `(bytes.copy_within_unchecked h dst src n)`、`(bytes.copy_from_str_unchecked h dst s start n)` | 未检查区间拷贝（`llvm.memmove`）；前者前提 `dst + n <= bytes.len(h)`、`src + n <= bytes.len(h)`，后者从 `s[start:start+n)` 拷到 `h[dst:dst+n)` 且前提两端范围合法；结果 `bool`，无效句柄返回 `false` |
| `(bytes.load_u64_le_unchecked h off)`、`(bytes.store_u64_le_unchecked h off v)` | 未检查 `align 1` 8 字节小端读写，前提 `off + 8 <= bytes.len(h)`；结果 `u64`/`bool`，原生后端无分支直接 load/store，越界/无效句柄为未定义行为 |
| `(bytes.slice_to_string_unchecked h off len)` | 返回缓冲内 `[off, off+len)` 的零拷贝视图，结果 `string`；前提 `off + len <= bytes.len(h)`，生命周期约束同 `bytes.as_string` |
| `(do stmt... final-expr)` | 块表达式；内部 `let` 变量在块结束自动 `drop` |
| `(call F args...)` | 调用函数；参数类型必须匹配，结果类型取函数签名 |
| `(call.trait TRAIT METHOD args...)`、`(call.trait (TRAIT TYPE) METHOD args...)` | 静态 trait 方法调用；单态化阶段解析为唯一 impl 方法并改写为普通具体 `call`（`anl_impl_` 符号），无运行时查找；trait 方法签名/返回中的关联类型名按 impl 绑定替换（泛型函数中内部 Core 投影 `(assoc-type TRAIT ITEM SELF)` 在实例化时求值），不在 `(type-params ...)` 的 bounds 中声明相应义务时模板结构检查报 `E_TRAIT_BOUND`（`(bounds (Child T))` 通过 supertrait 传递闭包满足 `Parent` 义务；父 trait GAT 投影只在父 trait 自身 impl 中查找） |
| `(fnref NAME)` | 引用模块内或导入可见的非泛型函数，产生对应函数类型的函数值；本身无效果，不需要 `unsafe` |
| `(fnref (inst NAME TYPE...))` | 引用泛型函数模板 `NAME` 的显式实例，产生代入 `TYPE...` 后的函数类型；解析/单态化后重写为具体实例符号并在解释器与 LLVM 后端执行（模板体可引用外层绑定的类型参数）；目标带 `(regions ...)` 或 `(safety unsafe)` 报 `E_UNSUPPORTED` |
| `(call.fn FVAL args...)` | 通过函数值间接调用；参数数量、类型和被调签名静态检查，效果并入调用者，不需要 `unsafe`；返回非 `unit` 时作为表达式使用 |
| `(if cond then-expr else-expr)` | 条件表达式；两分支类型必须相同，通过隐藏局部槽合并结果 |
| `(match r (ok v) then-expr (err) else-expr)` | `result` 匹配：分支消费 `result`，ok 载荷绑定为变量（也支持 `(ok _)`/`(err _)` 与通配 `_`）；详见 §3.1 |
| `(match e (Variant v...) expr ...)` | 枚举匹配：覆盖所有变体或提供通配分支，载荷字段按顺序绑定（复制/移动按字段类型）；详见 §3.1 |
| `(match x PATTERN expr ...)` | 通用模式匹配：bool/整数/字符串字面量、通配 `_`、绑定、struct 字段绑定、`result` ok/err 解构；穷尽性、重复/不可达分支与绑定变量类型检查；详见 §3.1 |
| `(make StructType (field NAME expr)...)` | 构造结构体 |
| `(get var field)` | 读取结构体变量的字段；字段为 Copy 时复制，否则移动 |
| `(rawptr T)`、`(rawptr-mut T)` | 原始指针类型：只读/可写目标，Copy 值，可空；可写类型可单向弱化为只读。仅允许在不安全上下文或 `(repr c)` 字段等受限位置使用（见下文） |
| `(unsafe EXPR)` | 不安全上下文包装；包装原始操作、含指针聚合读写、unsafe 函数调用与 FFI 调用 |
| `(addr PLACE)` | 取得局部/参数/字段/固定数组元素位置的地址，结果 `(rawptr-mut T)`；`PLACE` 必须是可寻址位置（`x` 或 `(get PLACE FIELD)`） |
| `(ptr.load P)` | 从原始指针按目标类型读取标量/指针；要求地址非空、对齐且位于活动分配内 |
| `(ptr.offset P N)` | 按字节偏移 `N`（`i64`，可为负）移动指针，保留只读/可写属性；不做越界检查 |
| `(ptr.to_u64 P)`、`(ptr.from_u64 T N)` | 指针与 `u64` 地址互转；`N` 为 `u64`，0 产生 null；不验证地址有效性 |
| `(ptr.null T)`、`(ptr.is_null P)` | 构造指向 `T` 的 null 指针；判断指针地址是否为 0 |
| `(eq A B)`、`(ne A B)` | 比较扩展：同目标类型的原始指针比较地址位，不比较指向内容；不支持大小顺序比较 |
| `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` | 安全、无效果的编译期 `u64` 常量：类型字节大小、对齐和 `repr(C)` 结构体字段偏移 |

`i128`/`u128` 不是可用标量：其名字保留为 128 位整数类型，但任何类型位置（`const`/算术/比较/`cast`/`sizeof`/字段/参数/返回/泛型实参/FFI 或 `export c` 签名）在 `.anl` 前端与 Core parser/checker 统一报 `E_UNSUPPORTED`（消息 `128-bit integer types (i128/u128) are not supported`），解释器与 LLVM 后端不会收到这些类型。

`u8x16` 是 16 字节向量、`u8x32` 是 32 字节向量的内建 Copy 类型，只能由 `simd.*` 表达式产出和消费；普通算术、比较、`const`、`cast`、打印、结构体/枚举字段和 C 导出接口都拒绝它们（检查期报 `E_TYPE_INVALID` 或 `E_TYPE_MISMATCH`）。没有 `(const u8x16 ...)` / `(const u8x32 ...)` 字面量。`simd.shuffle_u8` 在 `--cpu baseline` 下降级为等价标量 IR helper，在 `x86-64-v2` 上 16 字节用 `pshufb`，在 `x86-64-v3`/`native` 上 16/32 字节用 `pshufb`/`vpshufb`；具体见 `docs/LLVM_BACKEND.md`。

变量是不可变绑定。非 Copy 变量被读取一次后即被移动；需要重复使用时应复制字段或重新构造，不能隐式克隆。

`(and a b)` 与 `(or a b)` 降级为 Core `select`，**两操作数都会先求值**（无短路语义），副作用按从左到右发生；需要短路求值时使用 `if`。`(not a)` 降级为与 `false` 的 `cmp eq`。整数字面量仅支持十进制（有符号类型可带前导 `-`），`0x`/`0b` 前缀、数字下划线分隔与无符号类型负数字面量均以 `E_TYPE_INVALID [TYPE] invalid integer literal for type` 拒绝。

### 3.1 模式匹配（`match`）

#### 语法

```text
(match SCRUTINEE
  PATTERN THEN-EXPR
  ...)
```

`match` 是表达式，必须至少有一个 `PATTERN THEN-EXPR` 分支对（分支总数为偶数）；所有分支的结果类型必须相同。结果通过隐藏局部槽合并，可用于 `let`、`return`、调用实参、算术运算、条件分支和嵌套 `match` 等任意表达式位置。支持的模式：

| 模式 | 说明 |
|---|---|
| `_` | 通配模式；匹配任意值且不产生绑定 |
| `name` | 不可反驳绑定模式；绑定当前值（变量名须为小写标识符，函数内不得与其他绑定/局部同名遮蔽） |
| `true`、`false` | bool 字面量；也接受 `(const bool true)` / `(const bool false)` |
| `42`、`-7` | 整数字面量；负数仅允许用于有符号 scrutinee，字面量必须落在对照类型的取值范围（如 `u8` 的 `0..255`、`i8` 的 `-128..127`）；也接受 `(const u32 42)` 形式且类型必须与 scrutinee 一致 |
| `"text"` | 字符串字面量（支持 `\"`/`\\`/`\n`/`\r`/`\t`/`\u{HEX}` 转义）；也接受 `(string "text")` |
| `(ok PATTERN)`、`(err)`、`(err _)` | 内建 `(result T)` 解构；`ok` 载荷 `PATTERN` 可为任意模式（含字面量、嵌套枚举/result/struct/`_`/绑定），`err` 无载荷；`(err _)` 等价于 `(err)` |
| `(Variant PATTERN...)` | 枚举变体模式（含用户自定义 `ok`/`err` 枚举，如 `std.fs` 的 `i64_result`）；分支内按声明顺序绑定载荷字段，字段数必须与变体一致，字段模式可为任意模式（绑定、`_`、字面量、嵌套 enum/result/struct 等，支持任意层级嵌套） |
| `(StructType (field NAME PATTERN)...)`、`(StructType (NAME PATTERN)...)` | struct/字段绑定模式；可按名字绑定部分字段（`(field NAME PATTERN)` 及其简写 `(NAME PATTERN)`），未列出的字段忽略但仍随 scrutinee 消费；字段模式可嵌套 enum/result/struct 或对 Copy 字段使用字面量比较 |
| `(struct StructType (field NAME PATTERN)...)`、`(struct (field NAME PATTERN)...)` | 显式 struct 模式；省略类型时使用 scrutinee 的 struct 类型（字段可写 `(field NAME PATTERN)` 或 `(NAME PATTERN)`），空模式 `(StructType)` / `(struct)` 匹配该类型任意值 |
| `(StructType PATTERN...)` | 位置式 struct 字段模式；模式元数必须等于结构体字段总数（按声明顺序绑定），字段模式可为任意嵌套模式 |

#### 语义

- **类型检查与绑定类型**：scrutinee 必须是 `bool`、整数标量（`i8`..`i64`/`u8`..`u64`）、`string`、`(result T)`、已声明枚举或已声明结构体。嵌套模式按每层构造函数/字段类型递归检查。每个绑定变量的编译期类型精确来自其位置：枚举载荷字段类型（含泛型代入）、struct 字段类型（含泛型代入）、`result` 内层类型 `T` 或整个 scrutinee 类型；`_` 不绑定。字面量模式必须与所在位置的类型匹配（`bool`/整数/字符串），否则报 `E_TYPE_MISMATCH [TYPE]`。
- **所有权与消费**：`match` 恰好消费 scrutinee 一次。分支内绑定非 Copy 字段时生成移动、Copy 字段（标量/字符串/引用等）生成复制；分支结束自动释放分支绑定并丢弃/清理剩余聚合值（部分 move 后的 struct/enum/result 仍可安全 drop），随后将分支结果写入隐藏结果槽。绑定变量只在所属分支内可见，分支外使用报未知变量；非 Copy 绑定重复移动由验证器以 `E_INIT_READ` 拒绝；同一模式（含嵌套）内重复绑定变量报 `E_DUPLICATE_NAME`。嵌套分支匹配测试只读取/比较投影字段，绑定移动仅在该分支所有条件成立后执行，因此失败分支不会消费 scrutinee。
- **穷尽性（exhaustiveness）**：按模式矩阵递归检查嵌套结构的完整覆盖：枚举匹配必须覆盖每个变体的所有子模式取值，或提供通配/绑定分支，缺失时报 `E_TYPE_INVALID [ANL]`（顶层枚举消息 `enum match must cover every variant: missing enum branch`）；`result` 必须覆盖 `ok`（含其载荷子模式）和 `err` 或提供通配/绑定分支（`result match must cover ok and err`）；`bool` 必须覆盖 `true` 和 `false` 或提供通配/绑定分支；整数/字符串匹配必须在对应位置有通配/绑定分支；struct/嵌套字段与构造参数按乘积/和类型递归判断。`(ok ...)`/`(err)` 与通配 `_` 均参与结构覆盖检查。
- **重复与不可达分支诊断**：结构相同（忽略绑定名，整数字面量按数值比较如 `1` 与 `01`）的重复枚举分支报 `duplicate enum branch`，重复的 bool/整数值/字符串/`result` `ok`/`err` 分支报 `duplicate match branch`；被前序分支覆盖的分支、通配/绑定分支之后的所有分支以及全部取值已被覆盖之后的分支报 `unreachable match branch`；struct 模式下重复字段名报 `duplicate struct field in pattern`；未知枚举变体/struct 字段报 `E_TYPE_INVALID [ANL]`。
- **降级与双后端一致性**：顶层 enum/result/struct 分支按顺序生成受控条件分派（`tag` 比较、`result.is-ok` 与字段字面量 `cmp`/`str.eq`），嵌套 enum/result 子模式仅在父构造匹配的块内检查，保证不会对非活动变体/err 载荷做投影；成功路径使用 `variant` 与 `result.ok-place` 位置投影移动/复制绑定。bool/整数使用 `switch` 或 `cmp eq`；字符串使用 `str.eq`；分支结果经隐藏局部槽在 join 块合并。所有生成指令经同一 Core 检查/验证器后由解释器与 LLVM 后端执行，输出逐行一致。
- **当前限制与未进入 1.0 的形态**：模式嵌套深度上限 32；单次 `match` 最多 64 个分支、枚举最多 64 个变体；分支绑定变量名在函数内保持唯一（沿用现有不做同名遮蔽的规则）。函数内完整模式匹配（含嵌套可反驳 enum/result/struct 与字面量）为 1.0 候选；or-pattern、guard、范围模式与浮点 scrutinee 未实现：or-pattern `(or ...)` 与 `(range ...)` 以 `E_TYPE_MISMATCH [TYPE] pattern does not match scrutinee type` 拒绝，guard 分支语法以 `E_TYPE_INVALID [ANL] match requires a scrutinee and PATTERN EXPR branch pairs` 拒绝，浮点 scrutinee 以 `E_TYPE_INVALID [ANL] match requires a bool, integer, string, result, enum, or struct value` 拒绝。协程内 `match` **语句**为受限子集：顶层 scrutinee 仅支持 bool/整数，result/enum/struct 模式仅允许不可反驳（绑定/通配/嵌套 struct）载荷，嵌套字面量/可反驳载荷报 `E_TYPE_INVALID [ANL] enum pattern field must be an irrefutable binding, wildcard, or struct pattern`，顶层字符串 scrutinee 与非 Copy 标量绑定报稳定 `E_UNSUPPORTED`；协程内 `match` **表达式**（用于 `let`/`set`/`return` 等位置）走普通前端，当前接受完整嵌套可反驳模式。语句/表达式模式集统一是 1.0 待决策项（见 [COROUTINES.md](COROUTINES.md) §6）。

### 3.2 协程声明（`coro` / `yield`）

顶层协程声明语法：

```text
(coro NAME
  (params (P TYPE)...)
  (ret SCALAR | (result SCALAR) | (result string))
  (yield SCALAR | string)
  (effects EFFECT...)
  BODY...)
```

其中 `SCALAR` 为 Copy 标量宽度：`u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`/`bool` 及浮点标量 `f32`/`f64`；`ret` 与 `yield` 类型必须一致（`f32`≠`f64`、`f32`≠`i32` 报 `E_TYPE_MISMATCH`）。当 `ret` 为 `(result T)` 时 `NAME_next` 返回 `(result T)`，`yield` 值包装为 `(result.ok v)`，`return EXPR` 包装为 `(result.ok EXPR)`（直接返回 `(result T)` 值原样传递）；协程体内可用 `(result.ok EXPR)`、`(result.err (result T))` 与 `(try EXPR)`：`try` 要求 `EXPR` 为 `(result T)` 且载荷为 Copy 标量（`(ret (result string))` + `(yield string)` 字符串协程同样支持 `string` 载荷），`ok` 绑定载荷并继续，`err` 置完成标记并返回错误结果，终止后调度器任务状态保持正常。`try` 可用于 `let`/`set`/`yield`/`return` 及嵌套表达式，语句位置裸 `try` 报 `E_TYPE_INVALID`；`try` 位于协程外报 `E_UNSUPPORTED`（`try is only allowed inside a (coro ...) body`），非 result 操作数/标量协程/cross-yield 错误分别给稳定 `E_TYPE_MISMATCH`/`E_UNSUPPORTED` 诊断。

- 展开器把 `(coro ...)` 降级为四个普通函数 `NAME_new(params...) -> i64`、`NAME_next(h i64) -> SCALAR`、`NAME_done(h i64) -> bool`、`NAME_free(h i64)`，复用 `coro.*` 状态机运行时（无栈、不切换 C 栈）。声明可出现在入口文件或导入模块顶层；入口文件的 `(coro ...)` 与导入模块使用同一展开器（无 import 的入口文件同样展开，不再报 `unknown top-level anl item`）。导入模块按模块名前缀导出生成函数。生成的 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 与同模块用户函数或另一协程生成名冲突时，在展开/签名阶段以 `FORMAT [SYNTAX] duplicate function name` 拒绝（退出码 1，无 IR/产物，签名表不静默覆盖）；同模块顶层常量与生成函数同名报 `E_DUPLICATE_NAME`，选择性导入别名冲突报 `FORMAT [ANL-IMPORT] selective import alias collides with module declaration`。捕获槽/内部命名：参数重名报 `E_TYPE_INVALID [ANL] duplicate variable`；参数/局部/循环变量/模式绑定与顶层常量重名报 `E_DUPLICATE_NAME [NAME] local name <name> collides with top-level const`；内部生成名前缀从 `coro_`/`coro1_`..`coro15_` 避开参数与顶层常量，全部冲突报 `E_UNSUPPORTED [TYPE] too many coro internal name clashes`。实现上限 512 状态/256 槽位/32 参数等见 [`COROUTINES.md`](COROUTINES.md) §5（源码 `src/text/anl_imports.c` `CORO_MAX_*`）。
- 按类型分槽：参数、返回/yield 值、局部变量、循环变量与模式绑定都按其 Copy 标量类型分配类型化槽位（宽度/对齐 1/2/4/8 字节：`bool` 1/1，`f32` 4/4，`f64` 8/8），展开器通过 `coro.new_typed`（描述符串：`c`/`B`/`b`/`h`/`H`/`i`/`I`/`l`/`L`/`f`/`d`，`coro.slot_type` 返回 1..11）与 `coro.slot_get_typed`/`coro.slot_set_typed` 读写；浮点槽位按 IEEE-754 位模式原样往返（`f32` 低 32 位、`f64` 8 字节），不经浮点↔整数数值转换，NaN payload/Inf/-0.0 等位模式保持一致；LLVM 对浮点 typed get/set 使用 `bitcast` 与 `zext`/`trunc`，与运行时宽度/对齐一致。运行时句柄头/槽位描述符布局与 LLVM `%anl.coro.state`/`%anl.coro.slot` 结构体一致，`coro.slot_type`/`coro.slot_width`/`coro.slot_align`/`coro.slot_offset`/`coro.data_offset`/`coro.data_size` 可查询布局；`coro.new`/`coro.slot_get`/`coro.slot_set` 保持全 `i64` 兼容语义（在浮点槽位上读写原始位模式）。
- 字符串槽位（仅 `(ret (result string))` + `(yield string)` 协程启用）：描述符字符 `'s'`（类型编码 `11`，`coro.slot_type` 返回 `12`），宽度 16、对齐 8（`{ptr, len}` owned 字符串）；参数/局部/`yield`/`return`/`result.ok`/`result.err`/`(try ...)` 可携带 `string`，在 `NAME_new` 复制写入、`NAME_next` 移出并在每次 `yield` 前写回全部字符串槽位跨 `yield` 保持；`coro.slot_set_typed ... string` 复制并替换/释放旧值，`coro.slot_get_typed ... string` 移出并返回进程生命周期视图（重复 get 为空串；每次移出登记进程级 `atexit` 链表保活至进程退出，运行期不回收，长循环增长属 1.0 待决策边界），`coro.set_done true` 与 `coro.free` 释放槽位拥有缓冲；LLVM 调用 `@anl_coro_slot_get_string`/`@anl_coro_slot_set_string`。字符串绑定线性 move：`let`/`set`/`yield`/`return`/`try`/调用实参读取即移动，再次使用报 `E_INIT_READ`（`use of moved local`），`str.*`/`print*` 与 `str.concat` 参数按借用；混合类型访问、非法描述符字符/长度、越界、重复 `coro.free` 与已释放句柄返回安全哨兵且不 double free。完整细节见 [`COROUTINES.md`](COROUTINES.md) §2.1。
- 保留既有语义：`NAME_next` 恢复执行到下一个 `yield`（返回对应类型值并保存续体）或 `return`（置完成标记并返回）；`NAME_done` 查询完成状态；`NAME_free` 释放句柄。运行时对伪造/已释放句柄安全返回哨兵值（`state` `-1`、`done` `true`、`slot_get` `0`、布局查询 `0`）。
- **1.0 契约锁定（方向 A）**：1.0 候选范围冻结为 Copy 标量（`i8`..`i64`/`u8`..`u64`/`bool`/`f32`/`f64`）参数/局部/`yield`/返回与 `(ret (result T))` 错误传播子集；`unit` 不是 Copy 标量，`(ret unit)`/`(yield unit)` 以 `E_UNSUPPORTED [TYPE] coro ret|yield type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)` 拒绝。生成的 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 与用户函数同名冲突在 FORMAT/语法阶段以 `FORMAT [SYNTAX] duplicate function name`（退出码 1）拒绝。协程内 `defer` 不属于 1.0，以 `E_UNSUPPORTED [TYPE] defer is not supported inside coro` 明确拒绝（不改写清理语义，post-1.0 再评估）。`(ret (result string))` + `(yield string)` owned 字符串协程已实现并有 `make coro-string-test` 覆盖，返回视图有效至进程退出，但**是否为 1.0 标准子集尚待决策**；`coro.*` 作为编译器内部 ABI 记录在 [`CORE_TEXT.md` §4.14](CORE_TEXT.md)，是否冻结为公共 Core 内建同为待决策项。完整待决策清单见 [COROUTINES.md](COROUTINES.md) §6。
- 保留既有语义：`NAME_next` 恢复执行到下一个 `yield`（返回对应类型值并保存续体）或 `return`（置完成标记并返回）；`NAME_done` 查询完成状态；`NAME_free` 释放句柄。运行时对伪造/已释放句柄安全返回哨兵值（`state` `-1`、`done` `true`、`slot_get` `0`、布局查询 `0`）。
- 协程体支持的语句：`let`、`set`、`yield`、`return`、`break`/`continue`、`if`/`while`、`for`（`VAR` 必须为 `u32`/`u64`，起止类型一致，支持 `continue`/`break`）、`loop`（`(loop (do ...))` 无限循环，支持嵌套、`break`/`continue` 与内部 `yield`）、独立调用语句 `(call ...)`/`(call.trait ...)`/`(call.fn ...)` 与 `print`/`println`/`eprint`/`eprintln`，以及 `match` 语句 `(match SCRUT PATTERN BODY...)`（支持与普通函数一致的 bool/整数/通配/绑定/`(const TYPE LIT)` 模式，以及 result `(ok PATTERN)`/`(err)`/`(err _)`、enum 变体载荷绑定（不可反驳绑定/通配/嵌套 struct）与 struct 字段模式（命名/shorthand/位置/省略字段/整数、bool、字符串字面量字段测试/嵌套 struct/显式 `(struct ...)`/空模式）；分支 `BODY` 可为 `(do stmt...)` 或单条语句；穷尽性、重复枚举/result 分支、重复字段/绑定、不可达分支与类型检查与普通函数一致；模式绑定以 Copy 标量 typed slot 跨 `yield` 保持；非 Copy 标量绑定类型与顶层字符串 scrutinee/模式报稳定 `E_UNSUPPORTED`）。`match` 作为纯表达式用于 `let`/`set`/`return` 等位置时继续由普通前端降级。
- 作用域与跨 `yield` 状态：`if`/`while`/`for`/`loop`/`match` 的 `(do ...)` 块与模式绑定各自独立作用域；分支内可重复声明同名局部变量（展开为唯一槽位），`yield` 后所有局部变量通过类型化槽位读写跨状态保持；`for` 循环变量、结束值与 `match` 的 Copy 标量绑定/result/enum/struct 字段绑定同样跨 `yield` 保持（槽位描述符/宽度/对齐与既有 coro typed/float 完全一致）；`match` 的 scrutinee 只求值一次，聚合 scrutinee 在分派状态内求值并按普通 match 规则消费。支持 Copy 标量局部变量（含 `f32`/`f64`，宽度/对齐与声明类型一致）；字符串协程额外支持 `string` 局部与跨 `yield` 保持。
- 稳定诊断：`yield` 位于 `coro` 之外报 `E_UNSUPPORTED`（消息 `yield is only allowed inside a (coro ...) body`）；`try` 位于协程外报 `E_UNSUPPORTED`（`try is only allowed inside a (coro ...) body`）；嵌套 `coro`、`unsafe` 与其他不支持的语句报 `E_UNSUPPORTED`（消息含 `unsupported ... inside coro` 或 `unsupported statement inside coro`）；协程内 `defer` 报 `E_UNSUPPORTED`（`defer is not supported inside coro`）；生成函数名与用户函数/另一协程生成名冲突报 `FORMAT [SYNTAX] duplicate function name`（签名表不静默覆盖）；参数重名、参数/局部/循环变量/模式绑定与顶层常量冲突、内部前缀耗尽分别报 `E_TYPE_INVALID [ANL] duplicate variable` / `E_DUPLICATE_NAME [NAME] local name <name> collides with top-level const` / `E_UNSUPPORTED [TYPE] too many coro internal name clashes`；`unit`/聚合/指针/引用等参数/返回/yield/局部类型报 `E_UNSUPPORTED`（`coro <param|ret|yield|local> type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)`）；不支持的 `params`/`ret`/`yield`/局部类型（标量协程中的 `string`、裸 `(ret string)`/`(yield string)`、`(ret (result string))` 配非 `string` `yield` 以及聚合、引用/指针等）报 `E_UNSUPPORTED`（消息 `coro <param|ret|yield|local> type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)`）；`ret`/`yield` 类型不一致（含 `f32`≠`f64`、`f32`≠`i32`）报 `E_TYPE_MISMATCH`（`coro ret and yield types must match`）；`yield`/`return`/`set` 值类型报 `E_TYPE_MISMATCH`（消息含期望类型名，字符串协程为 `coro <yield|return|set> value must have type string`）；字符串协程移动后再用报 `E_INIT_READ [V1] use of moved local`；非法 `loop` 形式、非 `u32`/`u64` 的 `for` 循环变量、non-exhaustive `match` 等给对应类型诊断；不支持的模式/槽位类型（非 Copy 标量模式绑定、标量协程中的字符串/结构体聚合/引用/指针槽位、顶层字符串 scrutinee 与嵌套可反驳 enum/result 载荷）报稳定 `E_UNSUPPORTED`；result/enum/struct 模式的穷尽/重复/不可达/类型/效果/unsafe 错误沿用普通函数稳定诊断。
- 当前限制：标量协程参数/返回/yield/局部仅支持 Copy 标量（整数/bool/`f32`/`f64`）；`(ret (result string))` + `(yield string)` 协程额外支持线性 owned `string` 槽位与标量混用，但聚合/引用/指针槽位仍不支持；语句集不包含 `unsafe` 与嵌套 `coro`；`match` 语句支持 result/enum/struct 模式但模式绑定仅限 Copy 标量槽位（字符串/聚合/引用/指针绑定与顶层字符串 scrutinee 仍为 `E_UNSUPPORTED`）；固定上限 512 状态/256 槽位/32 参数；无 async/await 或原生栈协程。完整布局与 API 见 [`COROUTINES.md`](COROUTINES.md)。
- 测试：`make coro-string-test`（`tests/coro_string_slots_smoke.py`，`CORO_STRING_OK`）覆盖字符串参数/局部/yield/return/result/try、跨 `yield` 保持、空串与 1 KiB 边界、`'s'` 描述符与 16/8 布局、move 语义与清理、混合类型/非法描述符/越界/重复 free 运行时负例、use-after-move 编译期负例、LLVM 字符串运行时调用与解释器/原生/ASan/LSan 对拍；`make coro-float-test`（`tests/coro_float_smoke.py`）覆盖 `f32`/`f64` 参数/返回/yield/局部、分支局部跨 `yield` 保持、IEEE-754 位模式往返（NaN/Inf/-0.0）、描述符/类型编码/布局、导入模块、LLVM `bitcast` lowering 与负例诊断；`make coro-typed-test`（`tests/coro_typed_smoke.py`）覆盖整数/bool Copy 标量宽度、类型化槽位布局、`loop`、导入模块与负例诊断；`make coro-entry-test`（`tests/coro_entry_smoke.py`）覆盖入口文件、`for`/`match`/调用语句、`yield` 值传递、分支作用域、伪造/已释放句柄、负例、解释器/原生逐行一致与 ASan/LSan；`make coro-match-test`（`tests/coro_match_smoke.py`）覆盖协程 `match` 的 result/enum/struct 模式、嵌套/绑定/通配、跨 `yield` 槽位布局/类型、导入模块/泛型实例调用、稳定负例与解释器/原生/ASan/LSan 对拍；`make coro-try-result-test`（`tests/coro_try_result_smoke.py`）覆盖 `(ret (result T))`、`(result.ok ...)`/`(result.err ...)`、`(try ...)` 跨 `yield` 错误传播与终止、match 共存、`std.sched` 任务隔离、稳定负例与解释器/原生/ASan/LSan 对拍；`make coro-yield-test`、`make coro-test`、`make coro-sched-test` 覆盖导入模块、手工状态机与调度器。

## 4. 语句

| 形式 | 说明 |
|---|---|
| `(let name expr)` | 建立变量绑定并初始化；变量名不得重复或遮蔽参数 |
| `(set name expr)` | 重新赋值；先移动并释放旧值，再写入新值 |
| `(drop name)` | 消费一个变量；拥有类型在返回前必须被消费、移动或作为返回值离开 |
| `(defer STMT)` | 作用域退出清理；在所在 block 退出时按后进先出（LIFO）逆序执行；声明点求值并捕获 STMT 的操作数，实际副作用延后到退出点 |
| `(ptr.store P V)` | 向可写原始指针 `P` 写入与目标类型匹配的 `V`；要求不安全上下文；不产生值 |
| `(unsafe STMT)` | 在安全函数中把单条不安全语句（如 `ptr.store`）标记为不安全上下文 |
| `(return expr)` | 返回与签名类型一致的值 |
| `(return)` | 仅用于返回 `unit` |
| `(call F args...)` | 调用返回 `unit` 的函数作为语句；非 `unit` 调用必须用于 `let` 或 `return` |
| `(call.fn FVAL args...)` | 间接调用返回 `unit` 的函数作为语句；调用通过函数值进行，参数和效果检查与表达式形式相同，不需要 `unsafe` |
| `(while cond (do stmt...))` | 条件为 `bool` 的循环；支持 `(break)`、`(continue)` |
| `(for i start end (do stmt...))` | `u32`/`u64` 范围循环，自动递增 `i`；支持 `break`/`continue` |
| `(loop (do stmt...))` | 无限循环；通过 `break`/`continue` 控制 |
| `(if cond (do stmt...) (do stmt...))` | 语句形式的条件分支 |

`return` 后的语句是非法的。`let`、`if` 和 `make` 生成的操作会自动编号为 Core 临时值，条件分支隐藏的局部槽名为 `if_tmpN`。

### 4.1 `defer` 作用域退出语句

`(defer STMT)` 在当前词法 block（函数入口、`if` 分支、`while`/`for`/`loop` 循环体与 `(do ...)` 块）退出时执行。同一个作用域内多个 `defer` 按后进先出（LIFO）逆序执行；嵌套作用域从最内层向外执行。正常走到 block 末尾、显式 `return`、以及离开该 block 的 `break`/`continue` 都会触发对应作用域的清理；函数入口 block 的 `defer` 在返回值求值完成后、实际返回前执行；trap 与进程退出不保证执行（`abort` 不触发清理）。循环体内的 `defer` 属于循环体作用域：每轮迭代在离开 body 时执行一次（包括该轮的 `continue`、`break` 与正常结束），下一轮重新登记。

- **声明点捕获与所有权**：`STMT` 的实参/操作数在 `defer` 声明点求值（`Copy` 值复制，非 `Copy` 拥有值移动）并绑定到独立临时值；实际副作用（`drop`/`call`/`ptr.store` 等）在作用域退出点执行。因此 `(defer (drop h))` 或 `(defer (call release h))`（`h` 非 `Copy`）在声明点消费 `h`：之后使用 `h` 或对同一句柄重复 `defer` 由验证器以既有 `E_INIT_READ`（如 `use of moved local`）拒绝；在 defer 中使用未初始化值报 `E_INIT_READ`（`read of uninitialized local`）。被 defer 消费的局部不再自动 `drop`；其余自动 `drop` 在 defer 清理之后执行。
- **允许的语句形态与限制**：`STMT` 必须是产生 `unit` 的语句形态，支持 `(drop NAME)`、`(call ...)`、`(call.fn ...)`、`(call.trait ...)`、`(ptr.store ...)`、`(write REF EXPR)`、`(print ...)`/`(println ...)`/`(eprint ...)`/`(eprintln ...)`、`(unsafe STMT)` 包装，以及 `bytes.free`/`bytes.zeroize`/`vec.free_u32`/`vec.clear_u32`/`str.unpin`/`async.close`/`async.timer_close`/`tls.close`/`tls.x509_free`/`tls.server_ctx_free`/`net.close`/`crypto.*_free`/`regex.free`/`time.sleep_ms`/`slice.fill_u32`/`slice.copy_u32`/`slice.reverse_u32`/`slice.sort_u32` 等既有无结果内建。嵌套 `return`/`yield` 报 `E_UNSUPPORTED`（消息 `return is not allowed inside defer` / `yield is not allowed inside defer`）；嵌套 `defer` 报 `E_UNSUPPORTED`（`nested defer is not allowed`）；`let`/`set`/`if`/`while`/`for`/`loop`/`break`/`continue`/`abort`/借用作用域等不支持语句报 `E_UNSUPPORTED`（`unsupported statement in defer`）；非 `unit` 表达式或调用报 `E_TYPE_INVALID`（`defer expression must have unit type`）；`defer` 参数个数错误报 `E_TYPE_INVALID`（`defer must be (defer STATEMENT)`）。
- **效果与安全上下文**：defer 体的指令并入所在函数的 Core 块，效果检查与普通语句一致：纯函数（`(effects)`）中的 `io`/`alloc` 等效果操作报 `E_EFFECT_MISMATCH`（`operation effect is not allowed by function declaration`）；不安全操作仍需处于 `(safety unsafe)` 函数或 `(unsafe ...)` 包装内，否则报 `E_UNSAFE_CONTEXT`（如 `raw pointer operation requires unsafe context: ptr.store`）。
- **Core 表示**：前端在声明点发出捕获指令（局部 `move`/`copy` 到临时值），并在每个作用域退出点按 LIFO 生成 `(defer INSTR...)` 清理指令组（可含多个无结果指令，如 `println` 的打印与换行）；Core parser/check/validate/eval/LLVM 后端递归校验、统计效果并执行这些清理指令，因此解释器与原生后端逐行一致。
- **允许语句的规范边界与实现限制**：允许语句为 `drop`、返回 `unit` 的 `call`/`call.fn`/`call.trait`/`call.closure`、`ptr.store`、`write`、`print*`、`unsafe` 包装以及规范列出的无结果内建白名单（如 `bytes.free`/`vec.free_u32`/`str.unpin`/`async.close`/`tls.close`/`net.close`/`regex.free`/`crypto.*_free`/`slice.*_u32` 等）；未列入的内建、`let`/`set`/`if`/`while`/`for`/`loop`/`break`/`continue`/`abort`/借用作用域报 `E_UNSUPPORTED [TYPE] unsupported statement in defer`，嵌套 `defer`/`return`/`yield` 分别报 `E_UNSUPPORTED`（`nested defer is not allowed`/`return is not allowed inside defer`/`yield is not allowed inside defer`），非 `unit` 表达式报 `E_TYPE_INVALID`（`defer expression must have unit type`）。前端最多 128 个活跃 defer/局部（`ANL_MAX_DEFERS`/`ANL_MAX_LOCALS`），超过报 `E_TYPE_INVALID [ANL] too many defer statements`。协程体内 `defer` 未进入 1.0，统一以 `E_UNSUPPORTED [TYPE] defer is not supported inside coro` 拒绝（不改语义；清理语义属 post-1.0，见 [COROUTINES.md](COROUTINES.md) §6）。

## 5. 降级规则

- 变量 `x` 绑定到 Core 局部槽 `$x`，`let` 生成 `store $x`。
- `if`/`while`/`for`/`loop` 的 `(do ...)` 块体是独立作用域：块内 `let` 变量在块结束时自动释放（包括 Copy 标量），因此循环体会在每轮重新初始化局部槽；块结束后再读取会被验证器拒绝。
- 算术生成 `arith wrap`；比较生成 `cmp`。
- `if` 生成 `switch` 和三个块：then、else、join；结果经隐藏局部槽传递。
- `(defer STMT)` 降级为声明点的操作数捕获指令与各作用域退出点（block 末尾、`return`、`break`/`continue`、循环体每轮结束）按 LIFO 顺序发出的 Core `(defer INSTR...)` 清理块组；`return` 路径先求值返回值，再执行所有活动作用域的 defer，最后执行其余自动 `drop` 并返回。
- `call` 生成 Core `call`；`make` 生成 `make.struct`；`get` 生成字段投影的 `copy`/`move`。
- `match` 生成受控嵌套条件分派（`switch`/`cmp`/`str.eq`/`select`/`tag`/`variant`/`result.is-ok`/`result.ok-place`）与隐藏结果局部槽；嵌套子模式只在父模式匹配块内投影，分支绑定生成唯一 Core 局部并在分支结束释放；`result.ok-place` 为 Core 位置投影 `(result.ok-place PLACE)`，与 `variant`/`field` 一样支持 `copy`/`move`/`tag`/`result.is-ok`/嵌套投影。
- `(result.ok EXPR)`/`(result.err (result T))` 降级为 `(result.make-ok %t)`/`(result.make-err (result T))`；`(try EXPR)` 仅在协程体内展开为结果分支检查（`result.is-ok`/`take-ok`/`coro.set_done`/返回错误结果），普通函数 `try` 报 `E_UNSUPPORTED`。
- `(coro ...)` 展开为 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 四个普通函数，使用 `coro.new_typed`/`coro.slot_get_typed`/`coro.slot_set_typed`/`coro.state`/`coro.set_state`/`coro.done`/`coro.set_done`/`coro.free` 状态机原语；Core 指令契约与待决策状态见 [`CORE_TEXT.md` §4.14](CORE_TEXT.md)。`(defer ...)` 与 `match` 的 lowering 分别见 §4.1 与 §3.1。
- `(fnref NAME)` 降级为 `(let %t (fnref RESOLVED_NAME))`，`(fnref (inst NAME TYPE...))` 降级为 `(let %t (fnref (inst RESOLVED_NAME TYPE...)))`（类型实参按当前模板参数解析），名字解析与 `(call ...)` 相同（包括导入展开和选择性导入别名）；前端/单态化阶段会将其重写为具体实例符号（`anl_mono_...`），目标带 `(regions ...)` 或 `(safety unsafe)` 报 `E_UNSUPPORTED`。
- `(simd.sub_u8_16/32 ...)`/`(simd.add_u8_16/32 ...)` 降级为 Core `(simd.sub_u8 ...)`/`(simd.add_u8 ...)`；`str.count_digits8_unchecked`/`str.parse_digits8_unchecked`、`vec.data_addr_u32`/`bytes.data_addr`、`bytes.new_from_raw`/`bytes.append_raw`/`bytes.copy_to_raw` 降级为同名 Core 指令；安全函数中的 `bytes.new_from_raw`/`bytes.append_raw`/`bytes.copy_to_raw` 仅在 `(unsafe ...)` 包装内降级，否则验证器报 `E_UNSAFE_CONTEXT`。
- `os.setsockopt_ip_mreq(fd i64, option u32, group_ip string, iface_ip string)`、`os.setsockopt_ip_u8(fd i64, option u32, value u32)` 与 `os.getsockopt_ip_u8(fd i64, option u32)` 降级为同名 Core 指令并要求 `io` 效果，操作数消费与 `os.setsockopt` 相同；常量内建 `os.ipproto_ip`、`os.ip_add_membership`、`os.ip_drop_membership`、`os.ip_multicast_ttl`、`os.ip_multicast_loop` 为零操作数 `u32` 指令且无效果。参数个数错误报 `E_TYPE_INVALID`，类型不匹配报 `E_TYPE_MISMATCH`，缺少 `io` 效果报 `E_EFFECT_MISMATCH`；运行时语义与平台桩见 [OS_BACKENDS.md](OS_BACKENDS.md)，`std.os` 薄包装与常量见 [STDLIB.md](STDLIB.md)。
- `(call.fn FVAL a...)` 降级为 `(let %t (call.indirect %f a...))`（非 `unit` 返回），返回 `unit` 时降级为 `(call.indirect %f a...)`。
- 函数类型在 Core 文本中保持 `(fn (params ...) (ret ...) (effects ...))` 形态，LLVM 后端映射为 `ptr`。
- 生成结果继续经过完整验证器，因此移动后使用、未消费拥有值、错误区域和 FFI 边界仍由 Core 层规则拒绝。

## 6. 示例

```text
(anl 1
  (module example.sum)
  (type struct pair
    (field left u32)
    (field right u32))
  (fn sum
    (params (p pair))
    (ret u32)
    (effects)
    (let a (get p left))
    (let b (get p right))
    (drop p)
    (return (add a b)))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let p (make pair
             (field left (const u32 10))
             (field right (const u32 20))))
    (return (call sum p))))
```

使用 `anlangc run file.anl` 会先降级、验证再解释执行；`anlangc lower file.anl` 只打印生成的 Core 文本。

## 6.1 借用、切片与 FFI

借用通过作用域表达式自动管理区域 `frame` 和贷款：

```text
(let v (with-borrow a r (deref r)))              ; 共享借用
(let u (with-borrow-mut a r (write r (const u32 9)))) ; 可变借用
```

- `(with-borrow X R BODY)` / `(with-borrow-mut X R BODY)` 把引用绑定为 `R`，在 `BODY` 结束后自动生成 `loan.end`；在闭包 lift 体内对 `(borrow-mut NAME)` 捕获重借时，`R` 分别为临时只读 `(ref frame T)` 与独占 `(ref-mut frame T)`，降低为 Core `reborrow.shared`/`reborrow.mut`，作用域内对捕获的冲突读写/共享视图写入/嵌套冲突重借报 `E_LOAN_CONFLICT`/`E_TYPE_INVALID`，重借绑定逃逸/作用域后使用报 `E_LOAN_END_LIVE_REF`，非 Copy move-out/drop/capture-as-value 保持既有稳定诊断；
- `(deref R)` 读取 Copy 类型引用内容；对非 Copy 聚合值（结构体/枚举/含字符串或线性字段的值，含泛型实例化后的非 Copy 类型）按 move 语义从被引用位置移出：仅允许可变引用 `(ref-mut ...)`（共享/不可变引用移动报 `E_TYPE_INVALID`，消息 `cannot move out of an immutable reference` / `cannot move out of shared payload`），移出后原位置变为 moved，后续读取/再次 `deref`/再次借用/释放报 `E_INIT_READ`（消息 `use of moved local`），与活动贷款冲突报 `E_LOAN_CONFLICT`（消息 `place conflicts with an active loan` / `new loan conflicts with an active loan`），被借源局部不再自动 drop；字段投影 `(field (deref R) F)` 仍可用于 Copy 字段读取；`(write R VALUE)` 写入可变引用并返回 `unit`；
- `(with-slice ARR START LEN S BODY)` / `(with-slice-mut ...)` 创建切片并自动结束贷款，`(len S)` 读取长度；`START`/`LEN` 可为十进制非负整数字面量，也可为运行期求值的 8–64 位整数表达式（按声明顺序先于切片创建求值，按语义解释为非负 `u64` 偏移与长度）。两者均为字面量时在检查期校验 `START <= N` 且 `LEN <= N - START`，越界或负字面量报 `E_TYPE_INVALID`（消息 `slice bounds are out of range`）；含运行期表达式时在解释器与 LLVM 原生后端运行期检查同一条件（用减法判断避免 `START + LEN` 溢出），越界、负的有符号值或溢出触发确定性 trap：向 stderr 输出 `anl trap: E_CONTROL_FLOW: slice bounds out of range` 并以退出码 `70` 终止，双后端行为一致且不形成越界指针或 UB；`LEN == 0`（含 `START == N` 的尾部空切片）与 `START == N - 1, LEN == 1` 等边界值合法；非整数边界报 `E_TYPE_MISMATCH`（消息 `slice bounds must be integers`）。例如 `(with-slice arr st len s ...)` 中 `st`/`len` 可以是局部 `u64`/`i64`/`u32`/`i32` 或算术表达式。
- `(with-index SLICE IDX (R) BODY FALLBACK)` / `(with-index-mut ...)` 进行带边界检查的索引：`IDX` 为运行期整数表达式（不要求字面量），成功时把引用绑定为 `R` 并计算 `BODY`，越界、负的有符号值（按位型视为大无符号数）或 `u64` 最大值等任意 `>= len(SLICE)` 的值计算 `FALLBACK`，两个分支类型必须相同；检查形式在原生后端使用非 `inbounds` GEP，失败分支不形成 UB；`proven` 形式仍由验证器要求边界证明；
- 阶段 12(f2b2)-4e-1 起提供向量借用作用域 `(with-vec-ref V IDX (R) BODY FALLBACK)` / `(with-vec-ref-mut V IDX (R) BODY FALLBACK)`：`V` 为类型 `(Vec T)` 的局部变量/参数，`IDX` 为 `u64`，`(R)` 是单个绑定原子（也接受裸原子 `R`）；共享/独占形式分别经 `std.gvec` 的 `get_ref<T>`/`get_mut<T>` 取得元素引用并在成功分支把 `(ref frame T)`/`(ref-mut frame T)` 绑定为 `R` 计算 `BODY`，无效向量、非支持步长或越界（不中止）时计算 `FALLBACK`（`R` 不在作用域内），两个分支类型必须相同，汇合后结束贷款；`BODY`/`FALLBACK` 中移动或修改被借用的 `Vec` 受既有 `E_LOAN_CONFLICT` 检查，返回帧元素引用报 `E_REGION_ESCAPE`，在贷款结束后使用元素引用报 `E_LOAN_AFTER_END`/`E_LOAN_END_LIVE_REF`；
- 底层最小原语在 `.anl` 中写作 `(bytes.borrow_elem.shared SRC IDX)` / `(bytes.borrow_elem.mut SRC IDX)`（`SRC` 为 `(ref r (Vec T))`/`(ref-mut r (Vec T))` 引用，`IDX` 为 `u64`），返回 `(result (ref r T))`/`(result (ref-mut r T))`，声明 `(effects alloc)`、不需要 `unsafe`、不分配不修改缓冲；`std.gvec` 的 `get_ref`/`get_mut` 在其上实现；
- `(array T e1 e2 ...)` 构造定长数组。

FFI 必须写在 `(unsafe ...)` 内，并由 `anlangc ffi-run <abi> <binding.anlbind> <file.anl> [manifest.anldep]` 提供 ABI 与绑定环境：

```text
(let lib (unsafe (lib.open "libc.so.6")))
(let f (unsafe (lib.symbol lib example.c abs)))
(let r (unsafe (call.fnptr f x)))
(unsafe (lib.close lib))
```

- `(lib.open "NAME")`、`(lib.symbol HANDLE BINDING FN)`、`(lib.close HANDLE)`；
- `(ffi.make BINDING TYPE (field NAME EXPR)...)` 构造 C 结构体/联合体按值聚合（联合体可只提供当前活动成员，多个成员按写入顺序覆盖偏移 0 字节）；
- `(ffi.get AGG FIELD)` 读取按值聚合字段（会自动消费临时聚合值，联合体读取按 ABI 重新解释位模式）；
- `(call.extern BINDING FN args...)`、`(call.fnptr F args...)`（变参绑定在固定参数后接受额外实参，按 C 默认实参提升并支持按值聚合和导出 C 回调函数指针）；
- `(export.fnptr FN)` 获取声明为 `(export c)` 的函数的回调指针；
- `(extern.global.get BINDING GLOBAL)`、`(extern.global.set BINDING GLOBAL VALUE)`；
- 函数的 `(effects ...)` 后可以写 `(export c)` 声明 C 回调导出。

## 6.2 函数值示例

以下程序定义 `add1`、`inc` 和高阶函数 `apply`，`main` 通过 `(fnref ...)` 取得函数值并用 `(call.fn ...)` 间接调用，返回 `11`：

```text
(anl 1
  (module example.fnvalues_apply)
  (fn add1
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn inc
    (params (x u32))
    (ret u32)
    (effects)
    (return (add x (const u32 1))))
  (fn apply
    (params (f (fn (params u32) (ret u32) (effects))) (x u32))
    (ret u32)
    (effects)
    (return (call.fn f x)))
  (fn main
    (params)
    (ret u32)
    (effects)
    (let a (call.fn (fnref add1) (const u32 4)))
    (let b (call apply (fnref inc) (const u32 5)))
    (return (add a b))))
```

## 6.3 原始指针与 `repr(C)` 示例

以下程序对应 `tests/cases/rawptr_ops.anl`：`header` 使用 `(repr c)` 布局并含一个递归的 `(rawptr-mut header)` 字段；`bump` 是 `(safety unsafe)` 函数，直接读写与偏移 `(rawptr-mut u32)`；`main` 在安全函数中用 `(unsafe ...)` 取得局部地址、调用不安全函数并构造 null 指针，返回 `11`。

```text
(anl 1
  (module example.raw_memory)

  (type struct header
    (repr c)
    (field magic u32)
    (field length u32)
    (field next (rawptr-mut header)))

  (fn bump
    (params (p (rawptr-mut u32)) (delta i64))
    (ret u32)
    (effects)
    (safety unsafe)
    (let q (ptr.offset p delta))
    (let old (ptr.load q))
    (ptr.store q (add old (const u32 1)))
    (return (ptr.load q)))

  (fn main
    (params)
    (ret u32)
    (effects)
    (let x (const u32 10))
    (let p (unsafe (addr x)))
    (let y (unsafe (call bump p (const i64 0))))
    (let h (unsafe (ptr.from_u64 header (const u64 0))))
    (let is_null (unsafe (ptr.is_null p)))
    (if is_null
        (return (const u32 0))
        (return y))))
```

- 原始指针目标 `T` 限制为标量（`i8`/`i16`/`i32`/`i64`、`u8`/`u16`/`u32`/`u64`、`bool`、`f32`/`f64`；`i128`/`u128` 已在解析/检查期以 `E_UNSUPPORTED` 拒绝）、另一个原始指针、固定数组、`(repr c)`/`(repr c packed)` 结构体或命名不透明类型；`unit`、`string`、函数值、所有权/引用/切片/`result`、向量和未标注布局结构体被拒绝（`E_TYPE_INVALID`）。
- 原始指针不得出现在安全函数签名、普通结构体字段、枚举载荷、`(shared T)`、引用/切片元素中；`(repr c)` 字段允许。`own` 可包裹含指针聚合作为私有句柄。
- 安全函数内所有原始操作与含指针聚合操作必须包在 `(unsafe ...)` 中；`(safety unsafe)` 函数或 FFI 边界内可省略。完整规则、错误码、布局算法与测试矩阵以 [RAW_MEMORY.md](RAW_MEMORY.md) 为准。

## 6.4 并发内建（`sync.*` / `thread.*`）

`sync.*` 与 `thread.*` 是封闭内建原语命名空间，可直接在 `.anl` 表达式中调用；`std.sync` 与 `std.thread` 是逐函数转发的纯 AnLang 薄包装（见 [STDLIB.md](STDLIB.md)）。内建调用不需要 `unsafe`；`sync.raw_*` 原始内存原子操作尚未开放。非 `unit` 结果必须作为表达式使用（绑定到 `let`、作为 `return` 值或实参），不能裸作语句丢弃。

| 形式 | 参数 | 结果 | 效果 |
|---|---|---|---|
| `(sync.atomic_new_u64 v)` / `(sync.atomic_new_u32 v)` | `v` 为 `u64` / `u32` | `i64` | `alloc task` |
| `(sync.atomic_free h)` | `h i64` | `bool` | `alloc task` |
| `(sync.atomic_load_u64 h order)` / `..._u32` | `h i64`, `order u32` | `u64` / `u32` | `task` |
| `(sync.atomic_store_u64 h v order)` / `..._u32` | `h i64`, `v` 与宽度一致, `order u32` | `bool` | `task` |
| `(sync.atomic_add_u64 h delta order)` / `sub` / `..._u32` | `h i64`, `delta` 与宽度一致, `order u32` | 与宽度一致（返回旧值） | `task` |
| `(sync.atomic_cas_u64 h expected desired order)` / `..._u32` | `h i64`, `expected`/`desired` 与宽度一致, `order u32` | `bool` | `task` |
| `(sync.mutex_new)` / `(sync.condvar_new)` | 无 | `i64` | `alloc task` |
| `(sync.mutex_free h)` / `(sync.condvar_free h)` | `h i64` | `bool` | `alloc task` |
| `(sync.mutex_lock h)` / `try_lock` / `unlock` | `h i64` | `bool` | `task` |
| `(sync.condvar_wait cv m)` | `cv i64`, `m i64` | `bool` | `task` |
| `(sync.condvar_signal cv)` / `broadcast` | `cv i64` | `bool` | `task` |
| `(sync.thread_id)` | 无 | `u64` | 无 |
| `(sync.tls_get slot)` / `(sync.tls_set slot value)` | `slot u32` / `slot u32`, `value u64` | `u64` / `bool` | `task` |
| `(thread.spawn f arg)` | `f` 为工作函数值, `arg u64` | `i64` | `task alloc` ∪ `f` 的效果集合 |
| `(thread.join h)` | `h i64` | `u64` | `task` |

- `order` 为内存序 `u32`：`0` relaxed、`1` acquire、`2` release、`3` acq_rel、`4` seq_cst；作为字面常量且越出 `0..4` 时在检查期报 `E_TYPE_INVALID`，非常量运行时越界不执行内存操作并返回失败值（`load`/`add`/`sub` 返回 0，`cas`/`store` 返回 `false`）。
- 句柄 `i64` 对应不透明运行时段表；`0`、无效、已释放或已 join 的句柄按 [CONCURRENCY.md](CONCURRENCY.md) 第 8 节语义返回确定失败值（`atomic_load`/`add`/`sub` 返回 0，其余布尔操作返回 `false`，`thread.join` 返回 0）。互斥锁非递归：同线程重入 `mutex_lock`/`mutex_try_lock` 返回 `false`；`condvar_wait` 要求调用者持有 `m`；`thread_id` 主线程为 1；TLS 有 64 个槽位，越界时 `tls_get` 返回 0、`tls_set` 返回 `false`。
- `thread.spawn` 的 `f` 必须静态类型为 `(fn (params u64) (ret u64) (effects ... task))`，即单参数 `u64`、返回 `u64` 且效果集合包含 `task`；`arg` 必须为 `u64`。调用者效果集合必须覆盖 `{task, alloc} ∪ E`（`E` 为 `f` 的效果集合）。`thread.join` 等待并释放线程句柄，返回工作函数的 `u64` 结果。`std.thread` 的 `spawn`/`spawn_alloc`/`spawn_io`/`spawn_io_alloc` 分别固定工作函数效果组合，包装效果见 [STDLIB.md](STDLIB.md) 的 `std.thread` 小节。
- 诊断：参数个数或内建形状错误报 `E_TYPE_INVALID`；句柄非 `i64`、原子值宽度不匹配、`order`/`slot` 非 `u32`、`thread.spawn` 工作函数签名不匹配或 `arg` 非 `u64`、`thread.join` 句柄非 `i64` 报 `E_TYPE_MISMATCH`；调用者缺少必需效果报 `E_EFFECT_MISMATCH`（规则 V11）；未知 `sync.*` / `thread.*` 名称报 `E_UNKNOWN_NAME`。

### 6.4.1 异步循环跨线程唤醒/停止内建（`async.wake*` / `async.stop`）

`async.wake_new`、`async.wake`、`async.stop`、`async.stopped`、`async.wake_close` 是 `std.async` 跨线程唤醒/停止 API 的底层封闭内建原语，均由 `lib/std/async.anl` 薄包装逐函数转发；其余 `async.*` 内建（`new`/`add`/`remove`/`wait`/`ready_*`/`close`/`timer_*`）语义不变。

| 形式 | 参数 | 结果 | 效果 |
|---|---|---|---|
| `(async.wake_new loop)` | `loop i64`（当前线程存活 loop） | `i64`（wake 句柄或 0） | `io alloc task` |
| `(async.wake wh)` / `(async.stop wh)` / `(async.stopped wh)` | `wh i64` | `bool` | `task` |
| `(async.wake_close wh)` | `wh i64` | `bool` | `io alloc task` |

- loop 句柄表为每线程（解释器按逻辑线程作用域区分）64 槽世代表，foreign-thread loop 句柄使用返回 `wait=-1`/`wake_new=0` 且 `errno=EBADF`；wake 句柄表为进程级 256 槽世代表，`wake`/`stop`/`stopped`/`wake_close` 可跨线程调用，返回句柄绑定一个 loop 并在 loop `close` 时随句柄表失效；0/伪造/已关闭句柄稳定返回 `false`/`0` 且 `errno=EBADF`。
- `async.wake` 通过 eventfd 唤醒阻塞中的 `wait`（返回 0，超时预算仍有界）；`async.stop` 幂等设置停止标志并唤醒，停止后 `wait` 立即返回 0，重复 `stop` 与停止后 `wake` 返回 `true`；`async.wake_close` 释放绑定 eventfd。`anio` provider 显式返回未支持（包装层 `errno=ENOSYS`）。
- 诊断：参数个数错误或句柄类型非 `i64` 报 `E_TYPE_INVALID`（包装层参数类型不匹配同期拒绝）；调用者缺少 `task`（或 `wake_new`/`wake_close` 的 `io alloc task`）报 `E_EFFECT_MISMATCH`；非 `unit` 结果必须作为表达式使用（裸语句报 `E_TYPE_INVALID`）；未知 `async.wake*`/`stop` 名称按未知表达式拒绝。解释器与 LLVM 原生后端逐行一致，运行时契约与测试矩阵见 [CONCURRENCY.md](CONCURRENCY.md) 与 [STDLIB.md](STDLIB.md)。

```text
(anl 1
  (module example.thread_atomic)
  (fn worker
    (params (arg u64))
    (ret u64)
    (effects task)
    (let h (cast wrap i64 arg))
    (let old (sync.atomic_add_u64 h (const u64 1) (const u32 0)))
    (return (const u64 0)))
  (fn main
    (params)
    (ret u32)
    (effects alloc task)
    (let a (sync.atomic_new_u64 (const u64 0)))
    (let t (thread.spawn (fnref worker) (cast wrap u64 a)))
    (let r (thread.join t))
    (let total (sync.atomic_load_u64 a (const u32 4)))
    (let freed (sync.atomic_free a))
    (return (cast wrap u32 total))))
```

## 7. 当前限制

- FFI 按值聚合支持结构体、联合体与嵌套聚合参数/返回及变参调用（含变参导出 C 回调实参）；超过 16 个回调参数与聚合/嵌套函数指针回调签名仍显式拒绝；FFI 函数参数类型由生成的 Core 检查；
- 浮点（`f32`/`f64` 的 `fadd`/`fsub`/`fmul`/`fdiv`、比较与 `cast`）与位运算（`band`/`bor`/`bxor`/`bitnot`、`shl`/`shr`）已支持并由解释器与原生双后端测试覆盖；`i128`/`u128` 128 位整数在 `.anl` 前端与 Core parser/checker 统一以 `E_UNSUPPORTED` 拒绝（消息 `128-bit integer types (i128/u128) are not supported`），解释器与 LLVM 后端不会接收这些类型；
- 1.x 可变全局决策：顶层/导入模块/函数内 `var`、`global`、`static`、`mutable` 声明（`.anl` 与 `.anlir`）均以 `E_UNSUPPORTED` 稳定拒绝，不提供受限可变全局、原子全局或 TLS 选项；只保留编译期 `(const ...)` 与只读静态数据，后续版本范围见 §1。
- 语法糖 1.0 契约与未实现边界：`match`（函数内完整版）、`defer`（普通函数）、`(coro ...)`/`yield` 的 Copy 标量 + `(ret (result T))` 子集与协程内 `try` 已锁定并由 `make syntax-sugar-contract-test`（`tests/syntax_sugar_contract_smoke.py`，`SYNTAX_SUGAR_CONTRACT_OK`）以 golden/正反例覆盖；or-pattern/guard/范围/浮点 `match`、`defer` 协程内使用、`unsafe`/嵌套 `coro`、`await`、聚合/引用/指针协程槽位与 `unit` 协程在进入后端前以稳定诊断拒绝；字符串协程、`result.err` 载荷/错误模型、协程内 `defer`、协程语句/表达式 `match` 统一与 `coro.*` 公共内建身份是 1.0 待决策项（见 [COROUTINES.md](COROUTINES.md) §6）；
- 模块导入支持独立命名空间：`(import "a.anl")` 后必须用 `<目标模块名>.<符号名>`（如 `example.mathlib.sum`、`example.mathlib.pair`）访问目标模块的类型和函数；
- 可见性：函数、类型或常量名后可选 `(pub)`（默认）或 `(private)`；`(private)` 声明仅在模块内可见，不能被其他模块导入；
- 选择性导入：`(import "a.anl" (only sum pair (point p)))` 把选中的符号引入当前模块的非限定作用域，列表项 `(原名 别名)` 可重命名；别名冲突会被拒绝；
- 无 `anlang.toml` 时导入路径沿用相对导入文件目录 + `ANLANG_INCLUDE_PATH` 的遗留规则；入口 `.anl` 向上找到 `anlang.toml` 后进入清单模式：按绝对路径（0a）、显式 `./`/`../`（0b）、包根、`include` 数组顺序、依赖名 ASCII 序、导入文件目录（4）解析，忽略 `ANLANG_INCLUDE_PATH`，`std/` 仅允许显式/include/依赖路径，越出声明根或符号链接逃逸报 `E_TYPE_INVALID [MANIFEST]`，全部未命中报 `IO [IMPORT]`；导入目标若声明 `std.*` 模块 ID 则只能经 `std/` 路径导入。详见 [MODULES.md](MODULES.md) 第 3 节。
- 每个模块的顶层类型和函数在合并后的 Core 中按模块名加前缀隔离，模块内部引用自动改写；循环导入会报告错误；
- 导入展开不设固定模块数/导入数/导出符号数上限（模块、导入、`(only ...)` 选择、类型/trait/函数/常量导出与签名表按需动态增长；`IMP_MAX_ORIGINS` 200000 仅限制来源映射记录数，OOM 报 `ANL_ERR_OOM`）；`make import-limits-test`（`tests/import_limits_smoke.py`，`IMPORT_LIMITS_OK`）覆盖 70 模块、单模块 40 导入、1100 函数/类型/常量、确定性输出与 1 MiB 栈限制；
- `.anl` 中的非 Copy 变量读取自动移动，跨分支的可变所有权仍需通过 `set` 和验证器检查；
- `if`/`match` 的分支绑定变量名在函数内保持唯一，不支持同名遮蔽；普通函数 `match` 支持任意层级的 enum/result/struct 嵌套可反驳模式（详见 §3.1），协程 `match` 语句的 enum/result 载荷仍限不可反驳嵌套模式与 bool/整数/result/enum/struct 顶层 scrutinee，协程 `match` 表达式走普通前端支持完整嵌套（两者统一待决策）；
- 函数值在 S1 起支持无捕获与 Copy 类型捕获闭包（显式 `(captures ...)`，见 [CLOSURES.md](CLOSURES.md) 与 §2.1）；S2 起支持 `(move NAME)` 拥有捕获（Copy/非 Copy/`own`/嵌套闭包）、`capture.set` 与 `(set NAME ...)` 可变捕获槽（先释放旧值再写入）、逆序捕获 drop 与源移动后使用 `E_INIT_READ`、重复 drop/未消费 `E_UNCONSUMED_VALUE`、移出或 drop 拥有捕获 `E_TYPE_INVALID` 诊断；S3a 起支持局部/参数 `(borrow NAME)` 共享借用捕获（只读 `(ref r0 T)` 绑定、环境指针槽、静态贷款与 `E_LOAN_CONFLICT`/`E_REGION_ESCAPE` 诊断、无运行期 `region.open`/`close`）；S3b-a 起支持局部/值参数 `(borrow-mut NAME)` 可变借用捕获（`(ref-mut r0 T)` 绑定、同函数直接调用/移动/drop 与字段写入、独占贷款冲突）；S3b-b 起支持直接可变借用闭包值跨同步函数边界传参并由被调方调用/移动/drop 恰好消费一次（调用方源独占贷款在闭包存活期保持、返回后可复用，聚合/嵌套/返回逃逸/未消费或消费后使用等其余消费操作仍拒绝）；S3b-c 起支持 lift 体内对 `(borrow-mut NAME)` 捕获的 `with-borrow`/`with-borrow-mut` 重借（临时 `(ref frame T)`/`(ref-mut frame T)` 贷款与 `loan.end`，冲突/逃逸/非 Copy move-out 稳定诊断）；S3b-d 起支持外层闭包 `(move f)` 捕获嵌套 `(borrow-mut x)` 闭包值（内层调用、外层释放/消费结束源独占贷款并允许源复用、混合/分支/循环/跨函数/unsafe/导入双后端一致，内层 lift 构造 `(borrow-mut x)` 仍拒绝）；S3b-e 起支持本地结构体/枚举/固定数组聚合存储 `(borrow-mut NAME)` 闭包、字段调用/`get`/`match`/数组索引提取与显式/自动聚合 drop 结束转移贷款（源存活期冲突、释放后复用，混合捕获/分支/循环/嵌套外层聚合/导入双后端一致；多闭包提取、match/slice 结果闭包、按值或 move 捕获聚合、聚合实参（S3b-i 起直接本地聚合同步实参已支持）、聚合返回逃逸仍拒绝）；S3b-f 起支持外层 `(borrow-mut x)` 闭包 lift 体内嵌套内层 `(captures (borrow-mut x))` 闭包构造/调用/移动/本地聚合存储/drop 与临时独占重借贷款（内层存活期外层源访问/重借冲突，释放后复用；内层返回/逃逸、被外层闭包按 move/borrow/value 捕获、外层 owned 捕获槽存储与非 borrow-mut/shared 源构造仍稳定拒绝）；S3b-g 起支持外层闭包 `(captures (move h))` move 捕获持有 `(borrow-mut x)` 闭包的直接本地聚合（结构体字段/枚举载荷/定长数组元素，含嵌套聚合），源独占贷款随外层闭包存活、外层 lift 体内字段路径调用、外层 drop/跨函数消费递归释放并结束贷款后源可复用（按值/借用捕获聚合、聚合实参、外层返回逃逸、lift 体内聚合 move 捕获/`set` 存储/移出提取仍拒绝）；S3c 起有捕获的 `(safety unsafe)` 闭包类型/表达式携带 safety，rawptr 仅 unsafe 闭包允许，调用需 unsafe 上下文（`E_UNSAFE_CONTEXT`），safe/unsafe 互不匹配（`E_TYPE_MISMATCH`），无捕获 unsafe 闭包以 `E_UNSUPPORTED` 拒绝且不改写为 `(fn ...)`；S3b-h 起支持 `(own T)`/`(shared T)` 句柄局部/参数载荷的 `(borrow NAME)` 捕获（只读 `(ref r0 T)`）与 `(own T)` 的 `(borrow-mut NAME)` 捕获（`(ref-mut r0 T)`；对 `(shared T)` 仍报 `E_TYPE_INVALID` `cannot mutably borrow shared handle`），捕获类型取载荷 T、闭包存活期句柄消费/移动/冲突捕获报 `E_LOAN_CONFLICT`、drop/消费后句柄可复用；S3b-i 起支持持有 `(borrow-mut NAME)` 闭包的本地结构体/枚举/定长数组聚合（含嵌套/多闭包聚合）按值跨同步函数边界传参（`call`/`call.fn`/`call.closure`/`call.indirect` 静态函数值），被调方消费参数并调用/转发，调用方源贷款调用期保持、返回后源可复用，callee 返回/逃逸、未消费、源冲突、多闭包单提取与 `call.trait`/`call.dyn` 实参仍拒绝；S3b-j 起支持 `match` 表达式返回枚举/结构体/result 载荷绑定、臂内字段投影提取或临时闭包表达式构造的 `(borrow-mut NAME)` 闭包，把分支结果独占贷款合并到 match 结果临时/局部（源存活期冲突、drop/同步消费后复用、结果 double drop/use-after-move `E_INIT_READ`、未消费 `E_UNCONSUMED_VALUE`、返回/聚合逃逸 `E_REGION_ESCAPE`、多闭包单提取 `E_UNSUPPORTED`）；区域贷款重入、字段/聚合借用捕获、泛型/trait/协程/FFI/公开 `.anh` 闭包等其余 S3b/S4 子集继续明确拒绝，仍不支持部分应用或与 C 函数指针互转；闭包与捕获的设计规格、捕获规则、效果/unsafe 传播、`.anh`/增量哈希与分阶段路线图见 [CLOSURES.md](CLOSURES.md)（门禁 `make closures-spec-test`/`tests/closures_spec_smoke.py`、`make closures-copy-test`/`tests/closures_copy_smoke.py`、`make closures-move-test`/`tests/closures_move_smoke.py`、`make closures-borrow-test`/`tests/closures_borrow_smoke.py`、`make closures-borrow-mut-test`/`tests/closures_borrow_mut_smoke.py`、`make closures-borrow-mut-call-test`/`tests/closures_borrow_mut_call_smoke.py`、`make closures-borrow-mut-reborrow-test`/`tests/closures_borrow_mut_reborrow_smoke.py`、`make closures-borrow-mut-nested-test`/`tests/closures_borrow_mut_nested_smoke.py`、`make closures-borrow-mut-aggregate-test`/`tests/closures_borrow_mut_aggregate_smoke.py`、`make closures-borrow-mut-inner-test`/`tests/closures_borrow_mut_inner_smoke.py`、`make closures-borrow-mut-outer-agg-test`/`tests/closures_borrow_mut_outer_agg_smoke.py`、`make closures-borrow-mut-handle-test`/`tests/closures_borrow_mut_handle_smoke.py`、`make closures-borrow-mut-agg-arg-test`/`tests/closures_borrow_mut_agg_arg_smoke.py`（S3b-i 聚合实参跨同步函数传参，输出 `CLOSURES_BORROW_MUT_AGG_ARG_OK`）、`make closures-borrow-mut-match-test`/`tests/closures_borrow_mut_match_smoke.py`（S3b-j match 结果闭包，输出 `CLOSURES_BORROW_MUT_MATCH_OK`）、`make closures-unsafe-test`/`tests/closures_unsafe_smoke.py` 与 `make closures-interop-test`/`tests/closures_interop_smoke.py`）；阶段 8A 起 `(method ...)` 方法值语法已结构化解析并保留且由阶段 8D 实现执行语义，详见 [TRAITS_OBJECTS.md](TRAITS_OBJECTS.md)；
- 函数值不能跨越 C ABI：不能出现在 `(export c)` 签名或 extern 绑定中，也不能传给 `(call.fnptr ...)`；需要 C 回调时仍使用 `(export c)` 包装函数并配合 `(export.fnptr ...)` / `(call.fnptr ...)`（见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)）。
