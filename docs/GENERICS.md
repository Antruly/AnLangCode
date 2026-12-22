# 泛型、单态化与最小 trait 设计 v0.1

- 状态：设计草案 0.1（阶段 12(a) 设计文档；阶段 12(b) 语法与结构检查、阶段 12(c) 前端单态化与检查、阶段 12(d) 解释器完整语义、阶段 12(e1) 原生 LLVM 实例代码生成与双后端 parity、阶段 12(e2a) `.anh` 模板持久化与跨模块泛型导入、阶段 12(e2b) 按实例缓存键与 `.anlinstcache` 条目、阶段 12(e3) 调试实例 DWARF 行映射与可读规范化实例名、阶段 12(f1) 第一个泛型容器 `std.gvec`、阶段 12(f2a) `std.gvec` 的 `pop`/`set` 与非消费句柄辅助 `pop_h`/`set_h`、阶段 12(f2b1) 纯 AnLang 泛型 `std.gopt`（`Option<T>`）、阶段 12(f2b2) 第 1 部分纯 AnLang 泛型 `std.gpair`（`Pair<T,U>`）、阶段 12(f2b2) 第 2a 部分 `std.gvec` 只读迭代器 API（`Iter<T>`/`IterStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`）、阶段 12(f2b2) 第 3 部分纯 AnLang 泛型 `std.gres`（`Res<T,E>`）与阶段 12(f2b2) 第 4d 部分 `std.gvec` 纯回调 API（`each<T>`/`fold<T,U>`）与第 4e-1 部分 `std.gvec` 借用-ref（`(ref ...)`）元素访问器/`bytes.borrow_elem.*` 最小原语以及第 4e-2 部分缓冲贷款表与 `i64` 句柄来源/别名追踪、`std.gmap`/`std.gset` 纯回调 `each`/`fold`（阶段 D）已实现；剩余 12(f2b2) 后续通用容器）
- 日期：2026-12-21
- 12(f2b2) 第 4 部分设计记录：[GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)（`std.gvec` 的 `each`/回调迭代与借用/引用元素访问）
- 需求来源：`Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）、GAP_PLAN 第 12 项
- 依赖：[编译器设计](COMPILER.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[一等函数值设计](FUNCTION_VALUES.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[标准库文档](STDLIB.md)、[`std.mem` 设计](STDLIB_MEM.md)、[可变字符串设计](MUTABLE_STRING.md)、[LLVM 后端](LLVM_BACKEND.md)
- 实现入口（计划）：`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/layout.c`、`src/main.c`、`src/diag/diag.c`

相关文档：[编译器设计](COMPILER.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[验证器设计](VALIDATOR.md)、[Core IR 与验证规则](CORE_IR.md)、[标准库文档](STDLIB.md)

本文记录 AnLang 最小泛型与单态化容器的设计决策。本文是纯设计文档：不修改任何 `.c`/`.h`、标准库 `.anl`、测试、`docs/STDLIB.md`、Makefile、CI、MCP 或同步脚本；文中所有新语法、新模板格式、新单态化阶段与新标准库容器均为**提案**或**计划**，现状描述均以当前工作树源码与文档为准。

本文使用以下术语：

- **泛型模板（generic template）**：带类型参数 `(type-params (T...))` 的函数或结构体/枚举声明，本身不直接进入类型检查、验证或代码生成，只作为单态化的输入。
- **单态化（monomorphization）**：把模板按具体类型实参替换成普通、无类型参数的具体 Core 类型与函数。
- **类型实参（type argument）**：实例化时替换类型参数的具体类型，必须是**闭合类型**（不含自由类型变量）。
- **实例（instance）**：某个模板加上一组具体类型实参与区域参数形状后生成的具体函数或类型。
- **显式实例化（explicit instantiation）**：在调用点写 `(call (inst NAME TYPE...) args...)`，v1 不提供隐式类型推断。
- **trait**：类型类风格的静态约束；本文 §3.4 保留设计与阶段 2 理由，阶段 2 静态单态化、阶段 3 默认方法与阶段 4 泛型/blanket impl 切片已在 [TRAITS.md](TRAITS.md) 记录实现状态（`make traits-test` / `make traits-default-test` / `make traits-generic-test`）。

## 1. 需求与目标 / 非目标

议题 #2 指出标准库容器目前以单一元素类型逐一复制实现（`std.vec64`、`std.deque`、`std.pq`、`std.strmap`、`std.bitset` 等），新增元素类型或容器组合需要复制整套逻辑；议题 #4 关注语言表面缺少可复用的抽象设施。GAP_PLAN 第 12 项要求给出最小泛型 / trait 或单态化容器的设计记录。

v1 目标：

1. 为函数、结构体和枚举引入**类型参数**，语法与现有 S 表达式风格一致，生成无运行时类型擦除的单态化代码。
2. 调用点使用**显式类型实参** `(inst NAME TYPE...)`，不引入类型推断与合一（unification），保证语义与诊断确定。
3. 单态化后的结果就是当前编译器已经认识的普通 Core 类型与函数，复用现有类型检查、效果检查、所有权/区域验证、解释器与 LLVM 后端，保证双后端一致性。
4. 扩展 `.anh` 接口与增量缓存，使公开泛型模板可跨模块实例化，实例按需生成并单独缓存。
5. 为标准库第一个通用容器 `std.gvec` 铺路，同时保持既有单态容器模块与测试完全不变。
6. 保留最小静态 trait 语法位置，但在 v1 明确延后到阶段 2，不在本设计中引入动态分派。

v1 非目标：

- 高阶类型（higher-kinded types）、关联类型、类型族。
- 编译期特化（specialization）与为同一类型实参提供多份不同实现。
- 运算符重载、隐式转换、方法调用语法（不改动现有 `(call F ...)` 与字段投影风格）。
- 运行时反射、类型标签、`any`/`dyn` 类型、trait 对象、动态分派、虚表。
- 依赖类型、编译期求值/常量泛型（数组长度仍是正整数常量，不是泛型参数）。
- 对已有模板体做跨类型参数的类型推断，或为泛型函数生成闭包/函数值（见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md) 第 1 节与第 12 节）。
- 泛型跨 C ABI 直接导出。
- 在 v1 修改 `std.vec64`、`std.deque`、`std.pq`、`std.strmap`、`std.mem`、`std.mstr` 的公开 API。

## 2. 现状

### 2.1 解析器与类型语法

当前 `.anl` 与 Core 文本共用解析入口：

- `src/text/parser.c:191-200` 列出原始类型原子 `unit`、`bool`、`i8`..`u128`、`f32`/`f64`、`u8x16`/`u8x32`、`region-token`。
- `src/text/parser.c:208-225` 的 `validate_type` 接受原子类型或内建类型形式；`src/text/parser.c:232-240` 处理 `own`、`shared`、`result`、`ptr`、`ptr-mut`（均只接一个类型参数），`src/text/parser.c:243` 处理 `(array T N)`，`src/text/parser.c:264` 处理 `(ref REGION T)` / `(ref-mut ...)` / `(slice ...)` / `(slice-mut ...)`，`src/text/parser.c:273-291` 处理函数值类型 `(fn (params TYPE...) (ret TYPE) (effects ...))`。
- `src/text/parser.c:327-420` 的 `validate_type_body` 只接受 `(type struct NAME ...)`、`(type enum NAME (variant ...)...)` 与 `(type opaque NAME ...)`；`(repr ...)` 只允许出现在结构体名字之后、字段之前（`src/text/parser.c:334-358`）。`src/text/parser.c:422-449` 的 `validate_types_section` 要求 `(types (type ...))`。
- 函数声明形式见 [ANL_FORMAT.md](ANL_FORMAT.md) 第 2 节与 `src/text/parser.c` 的函数解析：`(fn NAME [(private|pub)] [(inline)] [(doc "...")] (params ...) (ret ...) (effects ...) [(safety unsafe)] [(export c)] BODY)`。
- 当前 `src/` 中不存在 `trait`、`impl`、`where`、`generic` 等语言语法实现；对 `trait|generic|where|impl` 的搜索只命中 `*_impl` 等函数名（如 `src/text/sexpr.c:388`、`src/text/frontend.c:7295`、`src/validate/check.c:7793`、`src/backend/llvm.c:12157`、`src/main.c:1701`），没有类型参数、约束或泛型声明节点。

因此当前语法中 `(Box u64)` 这样的列表类型形式会被 `validate_type` 以 `unknown type form` 拒绝（`src/text/parser.c:288-291` 的兜底分支）；`(fn ... (type-params ...) ...)` 也没有对应解析分支。

### 2.2 类型检查、Core 表示与后端

- 语义类型种类定义在 `src/validate/semantic.h:16-38`，包含 `ANL_SEM_NAMED`、`ANL_SEM_ARRAY`、`ANL_SEM_OWN`、`ANL_SEM_SHARED`、`ANL_SEM_REF`、`ANL_SEM_REF_MUT`、`ANL_SEM_SLICE`、`ANL_SEM_SLICE_MUT`、`ANL_SEM_RESULT`、`ANL_SEM_PTR`、`ANL_SEM_PTR_MUT`、`ANL_SEM_VECTOR`、`ANL_SEM_FN` 等；没有类型变量或类型应用种类。
- `src/validate/check.c:284-346` 的 `type_equal` 按具体语义类型递归比较；`src/validate/check.c:364` 判定 Copy；`src/validate/check.c:459` 按名字查找命名类型；入口 `src/validate/check.c:7793`（`check_program_impl`）消费的是已降级 Core 程序。
- `src/layout.c:251-313` 只对具体结构体声明计算字段布局；公开入口为 `anl_layout_size_align`（`src/layout.c:364`）、`anl_layout_storage_size_align`（`src/layout.c:373`）、`anl_layout_field_offset`（`src/layout.c:494`）。`sizeof`/`alignof`/`offsetof` 已是安全、无效果的编译期常量（[VALIDATOR.md](VALIDATOR.md) 第 9 节，`docs/VALIDATOR.md:199`），但只能作用于布局已知的具体类型。
- 前端把 `.anl` 写成 Core 文本：`write_core_type` 位于 `src/text/frontend.c:513`，表达式降级入口为 `lower_expr`（`src/text/frontend.c:1498`、`1571`），整体入口 `anl_lower_impl` 在 `src/text/frontend.c:7295`。
- 解释器在 `src/eval/eval.c:9094` 的 `eval_function` 按名字执行 Core 函数，公开入口 `anl_core_eval_args` / `anl_core_eval` 在 `src/eval/eval.c:9285`、`9357`。
- LLVM 后端在 `src/backend/llvm.c:12157` 的 `llvm_emit_impl` 遍历 Core 函数并逐个 `emit_function`（`src/backend/llvm.c:12256`），公开入口 `anl_llvm_emit` 在 `src/backend/llvm.c:12432`。
- 验证器按函数独立工作，公开规则见 [VALIDATOR.md](VALIDATOR.md)；解释器与 LLVM 后端共享同一份检查/验证后的 Core 程序。

### 2.3 当前标准库容器的重复与痛点

现有容器全部单态且大多基于 `bytes` 句柄手工维护字节布局：

- `anlang/lib/std/strmap.anl`（602 行）：字符串键哈希映射，固定 32 字节槽位与 arena 段，头部常量见 `anlang/lib/std/strmap.anl:6-25`。
- `anlang/lib/std/vec64.anl`（160 行）：`u64` 向量，头部 `cap`/`len` 以 `bytes.load_u64_le` / `bytes.store_u64_le` 读写，槽偏移在 `anlang/lib/std/vec64.anl:8-10`。
- `anlang/lib/std/deque.anl`（221 行）：环形队列，头部 32 字节（`cap`/`len`/`head`），`push_front`/`push_back`/`pop_*` 均直接操作 `bytes.*`。
- `anlang/lib/std/pq.anl`（219 行）：优先级队列，记录内嵌 `priority`/`value` 两个 `u64`，比较函数固定为 `less`（`anlang/lib/std/pq.anl:23-27`）。
- `anlang/lib/std/bitset.anl`（140 行）：位集合。
- `anlang/lib/std/mem.anl`（444 行）：arena 与世代句柄表，固定常量与 `bytes` 布局见 `anlang/lib/std/mem.anl:4-30`。
- `anlang/lib/std/mstr.anl`（667 行）：可变字符串，建立在 `bytes` 缓冲与池槽表之上。

这些模块的公开说明在 [STDLIB.md](STDLIB.md)（`std.deque` 在 `docs/STDLIB.md:323`，`std.bitset` 在 `340`，`std.pq` 在 `357`，`std.strmap` 在 `371`，`std.vec64` 在 `385`，`std.gvec` 在 `401`，`std.mem` 在 `415`，`std.mstr` 在 `440`）；阶段 12(f1) 新增 `std.gvec` 后模块总数为 47（原有 46 个模块保持不变）。每增加一种元素宽度（`u32`/`u64`/`i64`）或记录形状，就要复制整套容量增长、边界检查、释放与错误哨兵代码；`bytes.*` 本身也提供 `vec.*_u32` 这类内建特化。泛型的目标是让这些模板只写一份，由单态化产生具体实例，同时保持现有模块继续可用。

### 2.4 既有文档已经假定单态化

- [COMPILER.md](COMPILER.md) 第 7 节把“供跨模块单态化使用的公开泛型类型化模板”列为 `.anhi`/接口内容（`docs/COMPILER.md:192`）。
- 代码生成哈希包含公开泛型模板，模板变化只触发依赖模块重新生成代码，不触发重新做类型检查（`docs/COMPILER.md:198-200`）。
- [COMPILER.md](COMPILER.md) 第 8 节规定“泛型实例按需单态化并单独缓存，不对每个模块预先生成全部实例”（`docs/COMPILER.md:210`）。
- [VALIDATOR.md](VALIDATOR.md) 第 2 节规定类型、效果和所有权规则在单态化后的具体函数上验证，每个具体实例化以“函数 ID + 类型实参 + 区域参数形状 + 目标 ABI 标识”为缓存键验证一次（`docs/VALIDATOR.md:28`）。
- [CORE_IR.md](CORE_IR.md) 第 9 节把“递归类型、泛型实例和共享载荷‘可共享’判据的完整算法”列为待冻结事项（`docs/CORE_IR.md:427`）。
- [FUNCTION_VALUES.md](FUNCTION_VALUES.md) 明确 v1 函数值排除函数值作为泛型参数，并暂不组合泛型函数与函数值（`docs/FUNCTION_VALUES.md:27`、`docs/FUNCTION_VALUES.md:611`）。

### 2.5 接口与增量缓存现状

- `.anh` 由 `anlangc anh` 生成，写出模块 ID、类型、函数签名、effects 与 doc；`src/main.c:1185` 规范化打印 S 表达式，`src/main.c:1237-1287` 归一化函数签名并保留 `params`/`ret`/`effects`/`doc`。当前格式没有模板体、类型参数与类型应用。
- `anlangc build` 在入口编译前按同目录 `.anh` 校验被导入模块，不一致时失败且不更新缓存（[COMPILER.md](COMPILER.md) 第 14 节，`docs/COMPILER.md:333-338`）。
- 原生构建缓存位于输出文件旁的 `.anlcache`：`build_fingerprint` 在 `src/main.c:759` 计算指纹，`cache_is_fresh` 在 `src/main.c:833` 校验，`write_cache_file` 在 `src/main.c:877` 写入，`build_native_file_cached` 在 `src/main.c:888`；缓存键已包含编译器构建标识、输入内容、debug 标志与 `--cpu`（[COMPILER.md](COMPILER.md) 第 15 节，`docs/COMPILER.md:340-342`）。当前没有按泛型实例粒度的缓存条目。

## 3. 语法设计

### 3.1 泛型声明

所有新增形式都是现有 S 表达式列表的扩展；非泛型程序字节级保持原样。

函数声明在可选属性之后、`(params ...)` 之前允许一个 `(type-params (T1 T2 ...))`：

```text
(fn NAME
  [(private|pub)] [(inline)] [(doc "...")]
  (type-params (T1 T2 ...))        ; 可选；非泛型函数省略
  (params (NAME TYPE)...)
  (ret TYPE)
  (effects EFFECT...)
  [(safety unsafe)] [(export c)]
  STATEMENT...)
```

规则：

- `(type-params (...))` 若出现必须非空，名字必须是合法标识符，且同一列表内不得重复（否则 `E_DUPLICATE_NAME`）。
- 类型参数只在该声明的签名与函数体内可见；在本声明的类型位置，与类型参数同名的原子优先解析为类型参数。类型参数名不得与原始类型原子（`u64`、`unit` 等）相同（`E_TYPE_INVALID`）。
- 泛型函数不得同时带 `(export c)`（`E_TYPE_INVALID`）；`(safety unsafe)` 允许，按 §4 规则在实例化后检查。
- 非泛型函数不得写空的 `(type-params ())`，避免与“无类型参数”产生两种写法。

结构体与枚举把 `(type-params (...))` 放在类型名之后、可选 `(repr ...)` 之前：

```text
(type struct NAME (type-params (T1 ...)) [(repr c) | (repr c packed)] (field FIELD TYPE)...)
(type enum NAME (type-params (T1 ...)) (variant V (field FIELD TYPE)...)...)
```

- 无类型参数的类型声明语法保持不变。
- `(type opaque NAME ...)` 在 v1 不支持 `(type-params ...)`（`E_TYPE_INVALID`），因为 opaque 类型没有可替换字段且无法推导实例布局。
- 类型名与元数（arity）绑定；同一模块内同名同元数或同名不同类型元数均报 `E_DUPLICATE_NAME`。调用点应用的类型实参数必须等于声明元数。
- `.anl` 与 Core 文本使用完全相同的 `(type-params ...)` 形式；Core 中模板位于 `(types (type ...))` 与顶层 `(fn ...)` 中，由前端在单态化前识别。

### 3.2 类型应用与调用点显式实例化

类型语法扩展为：

```text
TYPE ::= ATOM                          ; 原始类型、无参数命名类型或类型参数
       | (Ctor TYPE1 ... TYPEn)        ; 命名类型的类型应用，n = Ctor 的元数
       | (own TYPE) | (shared TYPE) | (result TYPE)
       | (ptr TYPE) | (ptr-mut TYPE)
       | (array TYPE N)                ; N 仍为正整数字面量
       | (ref REGION TYPE) | (ref-mut REGION TYPE)
       | (slice REGION TYPE) | (slice-mut REGION TYPE)
       | (ffi BINDING TYPE)
       | (fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

规则：

- 对已声明的泛型类型 `Box<T>`，写 `(Box u64)`；嵌套写 `(Vec (Box u64))`；与既有内建组合写 `(result (Box u64) string)`、`(array (Box u64) 4)`、`(own (Vec u64))`。
- 无参数类型只能写成原子 `Point`，不能写 `(Point)`；元数不符报 `E_TYPE_MISMATCH`（过多/过少参数）或 `E_TYPE_INVALID`（把非泛型类型当构造器应用）。
- 内建类型形式（`own`、`result`、`array`、`ref`、`slice`、`fn` 等）不能被用户声明覆盖，也不接受 `type-params` 语法。
- 类型参数在声明体内可出现在任意上述位置，包括字段类型、函数参数/返回类型、内建类型参数位置；模板体内不得对类型参数本身进行“再次应用”。

函数实例化使用显式形式 `(inst NAME TYPE...)`，只允许出现在 `(call ...)` 的目标位置：

```text
(call (inst NAME TYPE1 ... TYPEn) ARG...)
```

- `NAME` 指向当前模块或导入后可见的泛型函数；类型实参个数必须等于其类型参数个数。
- 非泛型函数仍写 `(call NAME ARG...)`；对泛型函数省略 `(inst ...)` 直接写 `(call NAME ...)` 报 `E_TYPE_INVALID`（不是隐式推断）。
- `(inst ...)` 不是一等值：阶段 12(f2b2)-4a 起只能作为 `(call ...)` 目标或 `(fnref ...)` 目标；不得出现在 `let`、参数、返回、字段、`make`、`(call.fn ...)` 或 `(export ...)` 中（`E_TYPE_INVALID`）。
- **v1 决策：只支持显式实例化，不做类型推断。** 理由：无需统一算法与约束求解，调用点类型实参直接决定实例符号与缓存键，错误位置明确；模板内递归泛型调用同样显式写 `(inst helper T)`，外层实例化时把 `T` 替换为闭合具体类型。若未来引入推断，其范围也只能限于实参和返回类型中可直接观察到的局部合一，且不得跨模块或穿过泛型函数边界，歧义时必须报错而不是任选；该扩展不改变现有显式语法。

### 3.3 示例

以下示例均为**设计示例（尚未实现，未运行）**，展示目标语法形态。示例统一假设内置的 `bytes.*` 原语已存在；示例 C 中新增的 `(sizeof T)`、`(bytes.load_elem T ...)`、`(bytes.store_elem T ...)` 是本设计在 §6 讨论的提案接口扩展，当前并不存在。

示例 A：泛型结构体 `Pair<T, U>`、泛型函数 `pair_swap` 与显式实例化：

```text
(anl 1
  (module example.pair)

  (type struct Pair
    (type-params (T U))
    (field left T)
    (field right U))

  (fn pair_swap
    (type-params (T U))
    (params (p (Pair T U)))
    (ret (Pair U T))
    (effects)
    (return
      (make (Pair U T)
        (field left (get p right))
        (field right (get p left)))))

  (fn main
    (params) (ret u32) (effects)
    (let p (make (Pair u64 i32)
              (field left (const u64 7))
              (field right (const i32 -3))))
    (let q (call (inst pair_swap u64 i32) p))
    (return (const u32 0))))
```

示例 B：泛型枚举 `Option<T>` 与模式匹配：

```text
(anl 1
  (module example.option)

  (type enum Option
    (type-params (T))
    (variant none)
    (variant some (field value T)))

  (fn option_is_some
    (type-params (T))
    (params (o (Option T)))
    (ret bool)
    (effects)
    (return
      (match o
        (some value) (const bool true)
        (none) (const bool false))))

  (fn check
    (params (o (Option u64)))
    (ret bool)
    (effects)
    (return (call (inst option_is_some u64) o))))
```

示例 C：泛型 `Vec<T>` 风格容器（`std.gvec` 提案模型，基于 `bytes` 缓冲和 §6 提案的按元素读写原语）：

```text
(anl 1
  (module example.gvec)

  (type struct Vec
    (type-params (T))
    (field buf i64)
    (field len u64)
    (field cap u64))

  (fn vec_cap
    (type-params (T))
    (params) (ret u64) (effects)
    (return (const u64 4)))

  (fn vec_new
    (type-params (T))
    (params) (ret (Vec T)) (effects alloc)
    (let total (add (const u64 16) (mul (call (inst vec_cap T)) (sizeof T))))
    (let h (bytes.new total))
    (if (le h (const i64 0)) (do (abort (const u32 1))) (do))
    (let s1 (bytes.store_u64_le h (const u64 0) (call (inst vec_cap T))))
    (let s2 (bytes.store_u64_le h (const u64 8) (const u64 0)))
    (return (make (Vec T)
      (field buf h)
      (field len (const u64 0))
      (field cap (call (inst vec_cap T))))))

  (fn vec_len
    (type-params (T))
    (params (v (Vec T)))
    (ret u64)
    (effects alloc)
    (return (bytes.load_u64_le (get v buf) (const u64 8) (const u64 0))))

  (fn vec_push
    (type-params (T))
    (params (v (Vec T)) (x T))
    (ret (Vec T))
    (effects alloc)
    (let h (get v buf))
    (let n (call (inst vec_len T) v))
    (if (ge n (get v cap)) (do (abort (const u32 2))) (do))
    (let off (add (const u64 16) (mul n (sizeof T))))
    (if (not (bytes.store_elem T h off x))
      (do (abort (const u32 3)))
      (do))
    (let w (bytes.store_u64_le h (const u64 8) (add n (const u64 1))))
    (return v))

  (fn vec_free
    (type-params (T))
    (params (v (Vec T)))
    (ret unit)
    (effects alloc)
    (let freed (bytes.free (get v buf)))
    (return)))
```

示例 D：对应的 Core 文本形态（模板与单态化输出，节选）：

```text
; 前端保留的模板（进入 .anh 与模板表，不直接交给检查器）
(type struct Box (type-params (T)) (field value T))
(fn box_get
  (type-params (T))
  (params (b (Box T))) (ret T) (effects)
  (return (get b value)))

; 单态化后交给 check.c / validate.c / eval.c / llvm.c 的具体 Core
(types
  (type struct anl_mono_t_3_Box__1_3_u64 (field value u64)))
(fn anl_mono_3_Box__7_box_get__1_3_u64
  (params (b anl_mono_t_3_Box__1_3_u64)) (ret u64) (effects)
  (return (get b value)))
```

### 3.4 trait / impl：阶段 2/3/4 已实现，v1 保留设计

**决策：v1 核心泛型阶段不实现 trait 约束、trait 求解、`impl` 块或任何动态分派；相关关键字与形式保留给阶段 2。阶段 2 静态单态化垂直切片现已实现非泛型 trait + 具体 impl + 显式 `(inst ...)` 上的 bounds 求解与 `(call.trait ...)` 改写；阶段 3 默认方法切片进一步允许 trait 方法带默认体并在单态化时按接收者类型替换 `Self` 生成具体 `anl_impl_` 调用；阶段 4 泛型/blanket impl 切片支持 `(impl (type-params (T ...)) (bounds (Eq T)...) Trait (Box T) ...)` 形式的 impl 级类型参数、可选 bounds/where、嵌套类型应用与裸类型参数目标，按具体实例类型按需实例化并传递/求解 impl 级 bound 义务，以模式统一执行 coherence 与孤儿规则（仍不支持动态分派/trait 对象/关联项/泛型 trait 方法/特化/方法值）。** 完整设计、错误码表、实现状态与迁移路径见 [TRAITS.md](TRAITS.md)，契约测试入口为 `make traits-test`（`tests/traits_smoke.py`）、`make traits-spec-test`（`tests/traits_spec_smoke.py`）、`make traits-default-test`（`tests/traits_default_smoke.py`）与 `make traits-generic-test`（`tests/traits_generic_smoke.py`）。理由：

- 当前所有类型检查、效果检查、所有权与区域验证都在单态化后的具体实例上执行（[VALIDATOR.md](VALIDATOR.md) 第 2 节）。v1 的泛型模板只做结构检查，模板体内使用的具体操作在实例化后按实参类型检查；这足以实现只需移动/布局/内存读写的容器（`Pair`、`Option`、`Vec<T>`），而不需要约束系统。
- 引入 trait 需要额外定义一致性（coherence/orphan）规则、`impl` 与 `.anh` 契约哈希的表示、静态分派降级（字典传递或按实例展开）、约束对错误信息和缓存键的影响，以及 trait 与 `own`/`shared`/区域规则的交互；这些应作为独立设计评审，不阻塞 v1 容器。
- trait 对象、动态分派与运行时反射不是 v1 目标；即使阶段 2 实现 trait，也应先采用静态单态化展开，不引入 vtable。

示例语法（阶段 2/3/4 垂直切片已实现静态分派、默认方法与泛型 impl；顶层 `(where ...)` 与其余未支持扩展仍明确拒绝）：

```text
(trait Eq
  (fn eq (params (a Self) (b Self)) (ret bool) (effects)))

(impl Eq u64
  (fn eq (params (a u64) (b u64)) (ret bool) (effects)
    (return (eq a b))))

(impl (type-params (T)) (bounds (Eq T)) Eq (Box T)
  (fn eq (params (a (Box T)) (b (Box T))) (ret bool) (effects)
    ... (call.trait Eq eq av bv)))

(fn find
  (type-params (T))
  (bounds (Eq T))
  (params (haystack (slice r T)) (needle T))
  (ret (Option u64))
  (effects)
  ...)
```

阶段 2/3/4 的 trait 必须保持可叠加性：不改变 v1 已定义的 `(type-params ...)`、`(inst ...)` 与类型应用语法；函数签名中的 `(bounds ...)` 只作为可选附加子句出现在 `(type-params ...)` 与 `(regions ...)`/`(params ...)` 之间；泛型 impl 的 `(type-params ...)` 与 `(bounds ...)`/`(where ...)` 只出现在 `(impl ...)` 头部、trait 名之前。v1 模板体内若对 `T` 使用具体操作（如 `(add a b)` 或 `(eq a b)`），该操作只在实例化时检查：若某个具体类型实参不支持该操作，报告类型检查错误并附带模板位置与实例化链（见 §7）。

### 3.5 阶段 12(b) 实现澄清

以下细节是对 §3、§5、§7 的最小澄清，不改变既有设计：

- **标识符形态**：类型参数名使用 `[A-Za-z][A-Za-z0-9_]*`（与 §3.3 示例中的 `T`/`U` 及 `duplicate type parameter T` 诊断一致）；泛型声明示例中的首字母大写类型名（`Pair`、`Option`、`Box`）同样按 `[A-Za-z][A-Za-z0-9_]*` 接受。既有函数名、字段名、变体名、局部名与区域名仍保持 `[a-z][a-z0-9_]*`；非泛型程序行为不变。
- **诊断码映射**：
  - 空、形状错误或位置错误的 `(type-params ...)`（包括 `(type-params ())`、写在 `params` 之后、写在 `opaque` 上）→ `E_TYPE_INVALID`；重复类型参数名 → `E_DUPLICATE_NAME`（消息 `duplicate type parameter T`）。
  - 阶段 2 起 `trait`/`impl`/`bounds`/`where`/`call.trait` 进入语义解析与单态化检查（重复/未知/畸形/缺 impl/重复 impl/孤儿/方法签名不匹配分别报 `E_DUPLICATE_NAME`/`E_UNKNOWN_NAME`/`E_TYPE_INVALID`/`E_TRAIT_BOUND`/`E_IMPL_CONFLICT`/`E_ORPHAN_IMPL`/`E_TRAIT_METHOD`；顶层 `where` 仍报 `E_UNSUPPORTED` `where clauses are not supported in this version`）。
  - 无参数类型写成应用或把类型参数当作构造器应用 → `E_TYPE_INVALID`（`type Point is not generic`、`type parameter T cannot be applied to type arguments`）；泛型类型缺少或多余类型实参（裸写 `Box`、`(Box)`、`(Box u64 u32)`）→ `E_TYPE_MISMATCH`（`type Box expects 1 type argument, got 2`）；类型位置或类型应用实参中的未知类型/未绑定类型参数 → `E_UNKNOWN_NAME`（`unknown type Nope`）。
  - `(call (inst ...))` 与 `(fnref (inst ...))` 元数不符 → `E_TYPE_MISMATCH`；未知目标函数 → `E_UNKNOWN_NAME`；对非泛型函数用 `inst`（`function f is not generic`）、对泛型函数省略 `inst`（`function map has type parameters; use (call (inst map T...) ...)`）、在 `let`/参数/返回/`call.fn` 目标等非 `call`/非 `fnref` 目标位置使用 `inst` → `E_TYPE_INVALID`；类型实参中未绑定的类型参数 → `E_TYPE_INVALID`（`type argument contains unbound type parameter U`）；裸 `(fnref f)` 引用泛型函数保留 `E_TYPE_INVALID`（`generic function f cannot be used as a function value`）。
  - 泛型函数 `(export c)`、不透明类型的类型参数、原始类型同名的类型参数、函数类型自身声明 `(type-params ...)` → `E_TYPE_INVALID`（`function types cannot declare type parameters`）；阶段 12(f2b2)-4a 起泛型声明内 `(fn ...)` 函数类型可以引用外层绑定类型参数（未绑定原子仍报 `E_UNKNOWN_NAME`，原始指针仍报 `raw pointer types are not allowed in function types`）。
- **保留前缀**：§5.3 的实现选择在 12(b) 固定为 `anl_mono_`；用户声明的函数名或类型名以 `anl_mono_` 开头报 `E_DUPLICATE_NAME`（`name anl_mono_x uses reserved prefix anl_mono_`）。
- **中间 Core 形态**：泛型类型声明与函数模板在 Core 文本中保留 `(type-params (T...))`（函数位于函数名之后、`regions`/`params` 之前；类型位于类型名之后、`repr`/字段之前），类型应用写作 `(Ctor TYPE...)`，调用目标写作 `(call (inst NAME TYPE...) ...)`。模板体内的布局内建以 `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 绑定指令形式保留，不在模板阶段折叠。无类型参数的非泛型声明逐字节保持不变。
- **12(b) 检查边界**：结构检查在前端 `.anl` 解析/降级、Core 文本解析器与 `check.c` 模板结构检查三处一致执行（元数、绑定、重复名、非法位置、`export c` 互斥、保留前缀与保留 trait 语法）。模板声明本身通过 `anlangc parse` 并可在不含具体泛型应用的模块中通过 `anlangc check`；模板函数不进入类型/效果/所有权检查与验证器，也不生成实例。具体函数或模板体中的泛型类型应用/显式实例化在检查阶段以 `E_UNSUPPORTED` 明确拒绝（`generic type application requires monomorphization`、`generic function instantiation requires monomorphization`），解释器与原生路径在 12(b) 中仍只接受非泛型程序。阶段 12(b) 验收脚本为 `tests/generics_syntax_smoke.py`（`make generics-syntax-test`）。

### 3.6 阶段 12(c) 实现澄清

以下细节补充 §3.5 与 §4/§5，不改变既有语言与语义设计：

- **单态化位置**：阶段 12(c) 在 `check_program_impl` 入口（Core 文本解析完成后的 AST 上）执行模板提取与按需单态化，随后把具体 `anl_core_module` 交给原有 `build_named_types`/`check_named_type_fields`/`check_function`、验证器与解释器。因此 `.anl` 与 `.anlir` 走同一单态化与检查路径；非泛型模块不进入单态化分支，原模块与原有 Core 输出保持一致。
- **`lower` 中间形态**：`anl_anl_lower` 与 `anlangc lower` 仍输出带 `(type-params ...)`、类型应用与 `(inst ...)` 的中间 Core（保留 12(b) 行为），单态化后的具体 Core 不写回源码文本；诊断位置通过模板/实例节点的原始 span 映射到 `.anl` 源行。`anlangc check`/`run`/`summary` 等在解析后使用单态化后的具体模块。
- **模板体特化**：类型参数替换为具体类型后，具体类型为 Copy 的 `(move PLACE)` 会改写为 `(copy PLACE)`；模板中结构体字段 `get` 不再提前把变量标记为完全消费，使实例化后由现有验证器按剩余字段/部分移动规则处理 `drop`。模板中保留的 `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 在实例中对具体类型按现有 `layout` 规则折叠为 `(const u64 N)`；不满足布局条件时报 `E_TYPE_INVALID`（`sizeof requires a sized type` / `offsetof requires a repr(C) struct type`）。
- **命名与确定性**：实例符号按 §5.3 生成：`anl_mono_`/`anl_mono_t_` + 编码(模块 ID) + `__` + 编码(名称) + `__` + 类型实参个数，随后每个实参以 `_` 分隔再编码(规范化类型文本)；嵌套类型应用按未改写前的规范化应用文本编码（例如 `(Box u64)`），因此相同规范类型实参得到同一符号。展示名使用 `module.Name<Type1,Type2>`；最终生成的类型与函数实例按符号名字典序排列发射，重复编译产生相同顺序与相同诊断。
- **递归与预算**：同模板递归请求只有沿实例化链每一步都使实参元组结构大小按字典序严格减小时才允许；否则在首次触发请求处报 `E_TYPE_INVALID`，消息为 `infinite generic instantiation: A -> B -> ...`。深度超过 32 报 `E_UNSUPPORTED`（`generic instantiation depth limit (32) exceeded`）；单模块唯一实例数超过 1024 报 `E_UNSUPPORTED`（`generic instance limit (1024) exceeded`）。
- **实例诊断上下文**：检查器、验证器与实例生成阶段在实例内报错时，消息前缀为 `in instance <展示名> (from <父实例> -> ...): <原有诊断>`，span 指向模板源位置；同一实例只检查/验证一次。
- **原生边界**：解释器与原生路径共用同一具体 Core；阶段 12(e1) 起，`check_program_impl` 把单态化后的具体模块保存在 `anl_checked_program` 中（通过 `anl_checked_program_module` 读取），`build`、`emit-llvm`、`native-run`、`ffi-emit-llvm` 均把该具体模块交给 LLVM 后端，不再对泛型输入报 `E_UNSUPPORTED`。`anlangc lower` 仍按 §3.6 输出含模板/`(inst ...)` 的中间 Core；非泛型原生路径逐字节不变；`.anh` 输出在阶段 12(e2a) 起对公开泛型声明/函数增加模板段，非泛型模块保持不变（见 §3.9 与 §5.4）。验收脚本为 `tests/generics_check.py`（`make generics-check-test`）、`tests/generics_run.py`（`make generics-run-test`）与 `tests/generics_parity.py`（`make generics-parity-test`）；阶段 12(e2a) 的接口与跨模块泛型导入澄清见 §3.9，阶段 12(e3) 的调试 DWARF 名称与行映射澄清见 §3.10。

### 3.7 阶段 12(d) 实现澄清

以下细节补充 §3.6 与 §8 的 12(d) 验收范围，不改变既有语义设计；解释器（`src/eval/eval.c`）继续只执行 12(c) 产出的具体 Core，本阶段未修改 `eval.c`。

- **模板借用的 Copy 判定**：前端降级不再在模板阶段对类型参数（或含类型参数的 pointee）拒绝 `(deref REF)`；模板保留 `(copy (deref ...))`，实例化后由具体类型的检查判定 Copy 性。具体类型为 Copy 时正常执行；非 Copy 实例在实例诊断上下文中报 `E_UNSUPPORTED`（消息 `deref of non-Copy values is not supported`，与 `.anl` 直接 `deref` 非 Copy 值的稳定诊断一致），符合 §4.2。
- **泛型模块中的 `set` 清旧值序列**：前端生成的 `(set NAME EXPR)` 以 `(let %t (move $NAME)) (drop %t) (store $NAME ...)` 清空旧绑定；单态化在 Copy 特化时保留该精确三步序列中的 `move`，避免改写为 `copy` 后局部仍处于已初始化状态而触发 `E_STORE_INITIALIZED`。该修复同时覆盖泛型模板与含泛型模板模块内的非泛型函数；非泛型模块仍不进入单态化分支，Core 输出逐字节不变。前端隐藏结果局部（`match_tmp`/`if_tmp`/`idx_tmp`/`vec_tmp`）在分支汇合处的 `move` 同样在 Copy 特化时保留，避免循环状态机因 `copy` 后局部保持已初始化而在下一轮 `store` 触发 `E_STORE_INITIALIZED`。
- **解释器语义与 parity 期望文件**：新增 `tests/cases/generics_interp_option_pair.anl`（`Option<T>`/`Pair<T,U>` 构造、嵌套 `(Pair (Option T) U)`、匹配载荷绑定、拷贝与线性载荷）、`generics_interp_cross.anl`（同一模板不同实参的独立结果、递归同型实例、嵌套规范类型实参）、`generics_interp_borrow_region.anl`（`slice`/`ref` 参数、`with-borrow`/`with-borrow-mut`、`write`、`deref`、`set`）、`generics_interp_layout.anl`（实例类型上的 `sizeof`/`alignof`/`offsetof` 折叠，含 `repr c packed` 与嵌套实例）以及 Core 侧 `generics_interp_core_regions.anlir`（显式 `(regions r)` 模板）、`generics_interp_core_field.anlir`（字段位置 `borrow.mut` 写入）。每个 `.anl` parity 用例旁的同名 `.stdout` 文件只包含程序自身输出行；12(e) 原生可执行文件的 stdout 与 `.stdout` 逐字节比较，解释器 CLI 额外输出 `main` 的返回值行（这些 fixture 返回 `0`，故解释器期望为 `.stdout` 加 `0\n`）。
- **实例命名确定性的可观测性**：`anlangc lower` 按 §3.6 保持中间 Core（含 `(type-params ...)`/`(inst ...)`），不写回具体实例；确定性实例符号通过 `anlangc run <fixture> anl_mono_...` 入口查找直接验证（覆盖嵌套实参规范文本 `(Pair u64 u64)` 与区域参数形状后缀 `__r`），且重复 `lower`/`check` 输出逐字节相同。
- **负例与原生边界**：`tests/generics_interp.py` 断言实例内效果/所有权/借用冲突/区域逃逸错误、`opaque` 实例上的 `sizeof`/`alignof` 错误、无限实例化与深度/实例数预算诊断；阶段 12(e1) 起原先“泛型原生被拒绝”的断言改为验证泛型 `build`/`native-run`/`emit-llvm` 可成功编译运行且输出与解释器一致，非泛型 `build`/`native-run` 仍可运行且输出与解释器一致。验收脚本为 `tests/generics_interp.py`（`make generics-interp-test`）与 `tests/generics_parity.py`（`make generics-parity-test`）。

### 3.8 阶段 12(e1) 实现澄清

以下细节补充 §3.6、§3.7 与 §8 的 12(e1) 验收范围；不改变既有语义设计，不涉及 12(e2) 的 `.anh` 模板持久化/缓存键，也不涉及 12(e3) 的实例 DWARF 行映射。

- **具体模块传递**：`check_program_impl` 在单态化后把具体 `anl_core_module` 保存在 `anl_type_checker->module`（`chk.module = effective`）；`include/anlangc/check.h` 暴露只读访问器 `anl_checked_program_module`。`src/main.c` 的 `emit-llvm`、`build`（含 `--shared`/`--static`/`--debug`）、`native-run` 与 `ffi-emit-llvm` 在检查/验证通过后改用该具体模块调用 `anl_llvm_emit*`，并移除原先基于文本扫描的 `reject_generic_native` 拒绝；泛型语法/检查/验证错误保留原有诊断码与位置。`anlangc lower` 与 `.anh` 输出仍保持中间 Core 与既有格式。非泛型模块的具体模块即原模块，LLVM 输出逐字节不变。
- **后端接受具体引用临时值**：LLVM 后端补齐具体 Core 中由 `(copy $ref)`/`(deref $ref)` 产生的引用类型元数据传播（`copy`/`move` 传播 `deref` 目标类型；`place_ptr_ex` 的 `deref` 同时接受引用临时值与带 `(ref ...)`/`(own ...)` 等类型的局部），使泛型 `ref`/`slice` 实例（如 `generics_interp_borrow_region.anl`、`generics_interp_core_regions.anlir`）可在原生后端生成正确代码。
- **双后端 parity**：新增 `tests/generics_parity.py`（`make generics-parity-test`）：对 `tests/cases/generics_interp_*.anl` 的 `.stdout` 固定期望以及新增 `tests/cases/generics_parity_container.anl`（泛型结构容器、泛型函数、Copy/移动特化），分别运行 `anlangc run` 与 `build` 后执行可执行文件，断言退出码为 0、stdout 逐行一致且与 `.stdout` 一致；对每个 fixture 断言两次 `emit-llvm` 输出逐字节相同且不泄漏 `(type-params`/`(inst ` 模板形式；验证非泛型 `examples/hello/hello.anl` 仍构建运行输出 `Hello, World!`；并保留泛型实例检查错误的原始诊断码负例（覆盖 `check`/`build`/`emit-llvm`）。`.anlir` 泛型 Core 用例验证原生构建与确定性 IR 输出。
- **调试构建观察（12(e3) 范围）**：`anlangc build --debug` 可编译泛型 fixture，产物包含 DWARF `.debug_info` 并可运行输出与解释器一致；模板到具体实例的逐行 DWARF 行映射与可读规范化实例名在阶段 12(e3) 实现（见 §3.10）。发布构建（`-O2`）不包含调试信息，既有扩展行为不变。

### 3.9 阶段 12(e2a) 实现澄清

以下细节补充 §3.5–§3.8、§5.4 与 §8 的 12(e2a) 范围；不包含 12(e2b) 的按实例 `.anlcache` 缓存键/实例级缓存条目，也不包含 12(e3) 的实例 DWARF 行映射。

- **`.anh` 模板段**：仅当模块（含展开后的导入模块）声明公开泛型类型或公开泛型函数时，在 `(functions ...)` 之后追加 `(templates ...)` 段；类型模板按声明顺序在前，函数模板按声明顺序在后。无公开泛型时完全不输出该段，非泛型 `.anh` 与变更前逐字节一致，校验器继续接受无模板段的旧格式 `.anh`。`(private)` 泛型类型/函数（包括导入模块中的私有泛型）不进入模板段，也不能被依赖模块实例化。
- **规范形态**：类型模板保留 Kind（`struct`/`enum`）、类型参数、可选 `(repr ...)` 以及字段/变体；函数模板保留 `(type-params ...)`、可选 `regions`/`outlives`、`params`、`ret`、`effects`、可选 `doc`/`inline`/`safety`，以及降级后的具体化前 Core 模板体（`locals` 与 `blocks`）。所有子表达式通过既有规范化 S 表达式写出器输出为紧凑、确定性的文本；同一输入重复运行 `anlangc anh` 输出逐字节相同。
- **接口校验与缺失模板诊断**：`anh --check` 与构建前同目录 `.anh` 校验把公开模板按类型模板/函数模板分别与源文件重新生成的期望比较；模板体、类型参数名/数量、签名/字段/变体变化按既有最多 10 条差异格式报告（类别为 `template type`/`template function`）。若期望存在公开模板而 `.anh` 缺少（如旧版本生成、手工删除模板段或标为 `(private)`），除差异行外额外输出 `E_TYPE_INVALID [INTERFACE] generic template for <module>.<name><T,...> is missing from interface`，退出码为 1；`build` 在写出可执行文件与 `.anlcache` 前失败。
- **跨模块泛型导入重写**：`src/text/anl_imports.c` 在 `.anl` 导入合并时保留泛型 `type`/`fn` 声明的 `(type-params ...)`，在类型参数作用域内不改写类型参数名，解析导入模块的类型应用构造器与 `(inst M.f T...)` 目标（保留模块限定名与选择性导入别名），并重写 `make`/`cast`/`sizeof`/`alignof`/`offsetof` 等位置中的类型应用，使依赖模块导出的泛型函数/结构体/枚举可在消费模块中检查、解释执行、原生构建与 `emit-llvm`。`.anh` 模板段用于接口持久化与校验；当前跨模块实例化仍通过导入合并后的源码模板进行，`.anh` 模板读取作为独立模块接口加载留待后续阶段。
- **测试覆盖**：新增 `tests/cases/generics_interface_public.anl`（公开+私有泛型函数与泛型类型）、`tests/cases/generics_interface_lib.anl` 与 `tests/cases/generics_interface_main.anl`（跨模块泛型函数/结构体/枚举、选择性导入与模块限定实例化）；验收脚本为 `tests/generics_interface.py`（`make generics-interface-test`）。

### 3.10 阶段 12(e3) 实现澄清

以下细节补充 §3.6、§5.2 与 §8 的 12(e3) 范围；不改变实例符号命名、`.anlinstcache` 键/清单、`.anlcache` 指纹、诊断文本或单态化语义。

- **可读实例名**：`anl_checked_instance` 暴露每个实例的规范化展示名 `module.Name<TypeArgs...>`（类型实参为规范化 Core 文本，逗号分隔且无多余空格；导入模板按其定义模块与原始模板名还原可读前缀，如 `example.generics_interface_lib.id<u64>`、`example.generics_interface_lib.pair_swap<u64,u64>`）。`--debug` 构建在 LLVM IR 的 `DISubprogram` 中把该展示名写入 `name:`，并把实际实例符号 `anl_mono_...` 写入 `linkageName:`，经 clang 产出 `DW_AT_name` = 可读规范化名、`DW_AT_linkage_name` = 实际实例符号；非泛型函数与发布构建的 IR/DWARF 输出不变。`emit-llvm` 非调试路径不发射 `!dbg`/DI 元数据或无调试实例名。
- **模板到实例行映射**：单态化克隆模板 AST 时保留每个块与语句的模板 `span`，因此实例内每条指令的 `DILocation` 与二进制行表回溯到模板源文件与模板语句行（含同文件模板、跨模块导入模板及存在匹配 `.anh` 接口校验的构建；`id<T>` 与 `pair_swap<T,U>` 等实例均覆盖，多个实例拥有各自地址范围的行表行）。实例代码生成不引入新的类型 DIE 策略：已有实例类型 DIEs 保持原样。
- **发布与扩展规则**：`-O2`/默认发布构建不包含 `.debug_info`/`.debug_line` 等调试段，`emit-llvm` 无调试元数据；VS Code 扩展拒绝调试发布构建的既有规则不变。
- **测试覆盖**：新增 `tests/cases/generics_dwarf_same.anl`、`tests/cases/generics_dwarf_lib.anl`、`tests/cases/generics_dwarf_main.anl`（及对应 `.stdout`）与 `tests/generics_dwarf.py`（`make generics-dwarf-test`），验证可读 DWARF 名称与 `DW_AT_linkage_name` 唯一性、模板源文件/行映射、多实例区分、`.anh` 接口构建、构建确定性、gdb `info functions anl_mono_`/模板行断点/回溯、发布构建无调试段与非泛型 hello DWARF 结构不变。

## 4. 语义与类型系统

### 4.1 参数多态与单态化语义

- 泛型是**编译期参数多态**，没有运行时类型参数、类型擦除或类型标签传递。每个闭合类型实参组合生成独立的 Core 类型与函数实例。
- 类型参数 `T` 在模板中是不透明占位符：模板签名与类型位置的结构检查只验证语法、元数、名字绑定与类型变量作用域；不验证 `T` 支持哪些操作、是否 Copy、是否可释放、布局大小，因为这些取决于具体实参。
- 实例化时先把类型参数替换为闭合类型，再生成具体声明；随后该实例按普通 Core 类型/函数参与类型检查、效果检查、验证与代码生成。实例的类型身份由规范化的类型实参决定：`(Box u64)` 与 `(Box (u64))` 不构成两种类型（后者本身就是语法错误），且不同模块中对同一公开泛型类型的同一实参实例指向同一个规范化类型名。
- 泛型类型实例化递归展开字段：若 `(Box T)` 字段类型包含 `T`，替换后得到具体字段类型；若字段本身是 `(Pair T u64)`，使用前也必须递归实例化 `Pair` 的对应实参。字段中只允许**闭合**类型实参，因此不会出现部分应用的泛型类型作为字段。
- 模板不进入运行时；未使用的泛型模板不产生实例、不占运行时符号。只有从具体代码或已请求实例可达的实例才被生成。

### 4.2 类型、效果、所有权与区域检查的位置

- **实例化前（结构检查）**：检查 `type-params` 列表合法性、类型参数在声明中的绑定与使用、类型应用元数、内建类型形式参数个数、返回类型/参数类型是否是合法类型表达式、`export c` 与泛型互斥等。公开泛型签名在依赖模块中只以结构检查后的模板形式出现在接口中（对应 [VALIDATOR.md](VALIDATOR.md) 第 2 节“泛型定义的公开部分先做结构检查”）。
- **实例化后（完整检查）**：所有类型规则、效果规则、所有权/借用/区域规则和验证器规则都在具体实例上执行一次；验证缓存键与 [VALIDATOR.md](VALIDATOR.md) 第 2 节一致：函数 ID + 类型实参 + 区域参数形状 + 目标 ABI 标识（`docs/VALIDATOR.md:28`）。
- **效果**：泛型函数在模板中显式声明 `(effects ...)`，v1 不做效果多态（效果集合不能含类型变量）。调用泛型函数 `(call (inst F T) ...)` 仍按现有规则把被调函数的声明效果并入调用点效果；实例化不新增也不删除效果，因此 `io`/`alloc`/`task`/`abort` 的并集规则与原语言完全一致（`E_EFFECT_MISMATCH` 在实例化后的检查中报告）。
- **所有权与 Copy**：`T` 的 Copy/线性属性由实参决定。模板体中读取参数、移动/借用字段、`drop` 插入等都在实例化后的具体类型上分析；泛型参数 `x T` 在实例为线性类型时按线性值处理，在实例化为 Copy 类型时按 Copy 处理。不得在模板结构检查阶段假定 `T` 是 Copy。
- **借用、切片与区域**：`(ref REGION T)`、`(ref-mut REGION T)`、`(slice REGION T)`、`(slice-mut REGION T)` 中的 `T` 可含类型参数；区域名仍按现有 `.anl`/Core 规则书写与推断。实例化保留区域参数形状，按现有函数内借用与逃逸规则检查；帧来源指针或视图逃出调用帧仍报 `E_REGION_ESCAPE`（[VALIDATOR.md](VALIDATOR.md) 第 8 节）。`(own T)` 与 `(shared T)` 的规则不变：`shared` 载荷递归拒绝原始指针等限制在实例化后的具体类型上检查；若某个 `T` 实例化后违反共享载荷约束，报告 `E_TYPE_INVALID`（并指出模板字段与实参类型）。
- **函数值**：按 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)，v1 的 `(fnref NAME)` 指向非泛型函数；阶段 12(f2b2)-4a 起按 [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md) §4.1/§6.1 接受外层绑定类型参数出现在函数类型中以及 `(fnref (inst F T...))` 的语法/结构检查（不生成单态函数值实例、不执行；裸 `(fnref F)` 引用泛型函数仍报 `E_TYPE_INVALID`）；完整泛型函数值组合按 4b–4e 保持后续阶段（`docs/FUNCTION_VALUES.md:27`、`docs/FUNCTION_VALUES.md:611`）。
- **不安全边界**：`(safety unsafe)` 与 `(unsafe ...)` 规则不因泛型放宽；实例化后的具体函数体仍按现有 unsafe 边界检查，`E_UNSAFE_CONTEXT` 等规则原样适用。

### 4.3 布局、`repr(C)` 与 `sizeof`/`alignof`

- 泛型结构体声明本身没有单一布局；只有具体实例 `(Box u64)` 有布局。布局在类型实参替换后，使用现有 `src/layout.c:364`/`373` 的计算路径按实例类型计算。
- `(repr c)` 与 `(repr c packed)` 可以出现在泛型结构体上：替换后字段类型均为具体类型，按 [RAW_MEMORY.md](RAW_MEMORY.md) 第 8 节的 C 布局规则计算；实例若出现布局不可表示的结构（例如不透明类型）、违反 `(repr c)` 字段限制，报 `E_TYPE_INVALID`/`E_FFI_ABI`。
- `sizeof`/`alignof`/`offsetof` 在模板体内可以写 `(sizeof T)`、`(alignof T)`、`(offsetof (Box T) value)` 等形式，但模板本身不折叠求值；实例化替换为具体类型后按现有安全编译期常量规则折叠。若实参类型布局未知（如 `opaque`），报 `E_TYPE_INVALID`，不得产生运行期查询。
- `.anh` 模板不携带某一具体目标的布局数值；布局随实例按目标 ABI 计算，并进入实例缓存键的目标 ABI 部分。

### 4.4 FFI 边界

- v1 不允许泛型函数带 `(export c)`，也不允许在 `(extern ...)` / `.anlbind` 绑定或 `(call.fnptr ...)` 签名中出现未实例化的类型参数（`E_TYPE_INVALID`）。`(call.extern ...)` 只能调用具体类型签名的外部函数。
- 不为泛型函数自动生成 C ABI 符号；需要从 C 调用的具体功能由用户在非泛型 `(export c)` 函数中写显式调用 `(call (inst F T) ...)` 作为薄包装。
- 泛型结构体的具体实例若带 `(repr c)`，其布局可计算，但不得直接作为 `(export c)` 函数的签名类型；需要 FFI 时在包装函数中使用具体字段布局或显式定义非泛型镜像结构体（沿用 [RAW_MEMORY.md](RAW_MEMORY.md) 第 9 节边界）。

### 4.5 实例化递归、终止性与限制

- 每个实例请求的实参必须是闭合类型（不含自由类型变量）；模板内部发出的请求首先被外层实参替换，替换后仍须闭合，否则报 `E_TYPE_INVALID`。
- 同一实例（规范化类型实参相同）重复请求命中同一实例，不重复生成；同类型参数下的递归函数/类型（如 `Vec<T>` 调用 `Vec<T>`）终止于已存在实例。
- 禁止无休止产生新实例：类型实参按结构大小（原始类型/无参命名类型大小为 1，类型应用大小为 `1 + Σ 各实参大小`，其余组合形式同样递归计数）度量；若实例化图中存在从某实例回到自身的请求链且每一步都没有使实参元组（按字典序）结构大小严格减小，则报 `E_TYPE_INVALID`（“infinite generic instantiation”），并给出循环实例链。典型被拒绝的例子是 `(type struct Nest (type-params (T)) (field next (Nest (Box T))))` 或函数 `f<T>` 调用 `f<Box<T>>`。
- 实现附带确定性预算：单次编译的实例化深度上限 32，单模块唯一实例数上限 1024（提案常量，写入设计文档与诊断；超过时报 `E_UNSUPPORTED`，不静默截断）。预算只用于在恶意模板下保护编译时间，正常使用不应触发；后续可在不改变语义的前提下调整常量并同步测试。

## 5. 单态化与编译流水线

### 5.1 单态化发生的位置

**决策：单态化发生在语法解析/导入合并与模板结构检查之后、现有 Core 类型检查（`src/validate/check.c:7793`）之前，由前端降级路径完成。** 具体理由：

1. 现有 `ANL_SEM_*`（`src/validate/semantic.h:16-38`）没有类型变量节点，`type_equal`（`src/validate/check.c:284`）、效果检查与验证器都假定类型具体；在进入 `check_program_impl` 前把所有模板请求展开为具体 Core，可以让检查器、验证器、解释器和 LLVM 后端保持“只处理具体 Core”的不变量，最大程度复用现有代码。
2. 解释器（`src/eval/eval.c:9285`）与 LLVM（`src/backend/llvm.c:12157`）消费同一份检查后的具体 Core，天然共享单态化语义与实例命名，避免双后端各自实现实例化而产生分歧。
3. 单态化只需要模板与类型实参，不需要先知道类型/效果/所有权检查结果；检查在具体实例上按 [VALIDATOR.md](VALIDATOR.md) 第 2 节执行，失败时报告实例位置（含模板来源映射）。

实现位置：在 `src/text/frontend.c` 的降级流程中新增模板提取与单态化阶段（计划实现为 `anl_generic_extract` / `anl_generic_monomorphize` 等函数，或独立 `src/text/generics.c` 并在阶段 12(b) 首次接入构建；本文不修改构建文件）。`anl_anl_lower` 对外仍返回**具体 Core**（无 `type-params`、无 `(inst ...)`），同时通过新的内部/辅助接口暴露模板表供 `.anh` 生成与缓存使用。（阶段 12(b) 尚未实现单态化：`anl_anl_lower` 暂在中间 Core 中保留模板与显式实例化/类型应用节点，见 §3.5 与 §8；阶段 12(c) 完成后再恢复此不变量。）

### 5.2 流水线阶段

1. **解析**（`src/text/parser.c`）：`.anl` 与 Core 文本解析器接受 §3 的 `(type-params ...)`、`(type ... (type-params ...))`、类型应用 `(Ctor T...)` 与 `(call (inst NAME T...) ...)`；阶段 2 起还接受 `trait`/`impl`/`bounds`/`where`/`call.trait` 并在单态化阶段求解（顶层 `where` 与未支持扩展仍拒绝）。非泛型输入路径保持不变。
2. **前端降级与模板提取**（`src/text/frontend.c:7295`）：把 `.anl` 降级为含具体声明、模板声明与实例化请求的中间 Core；导入合并时把依赖模块的公开模板带入模板环境（来源为 `.anh` 模板或本模块模板表）。
3. **结构检查**（阶段 12(b) 新增）：
   - 检查模板声明与类型应用的语法/元数/绑定/重复名/保留前缀。
   - 校验公开泛型签名与类型声明可序列化为 `.anh` 模板。
   - 不进行效果/所有权/区域检查。
4. **单态化**（`src/text/frontend.c` 或 `src/text/generics.c`，阶段 12(c)）：
   - 从非泛型具体函数以及外部入口可达的根收集显式实例化请求与类型应用，建立确定性工作队列（FIFO，按源码首现顺序；最终发射按规范化符号排序）。
   - 对每个请求检查实参闭合性、元数、终止条件与预算，替换类型参数（及区域参数形状）生成具体 `(type ...)` 与 `(fn ...)`，清除模板标记。
   - 扫描新生成的实例体，收集其中新的 `(inst ...)` 与类型应用，直到闭包稳定；重复实例去重。
   - 去除 `(type-params ...)` 与模板声明，只把具体 Core 交给现有检查器；模板与实例映射保留在旁路表中供诊断行映射、`.anh` 与缓存使用。
5. **类型/效果/所有权检查**（`src/validate/check.c:7793`）：对具体 Core 做原有检查，无泛型特判；同一实例只检查一次。
6. **验证**（`src/validate/validate.c`）：对具体实例函数按 [VALIDATOR.md](VALIDATOR.md) 流程验证；验证结果可按实例键缓存。
7. **解释执行与 LLVM 代码生成**：`src/eval/eval.c:9094`/`9285` 与 `src/backend/llvm.c:12157`/`12432` 直接处理具体实例；实例符号在两边一致。阶段 12(e3) 起，调试构建（`--debug`/`-O0 -g`）为实例生成可回溯到模板源行的 DWARF 信息，`DW_AT_name` 保留可读规范化名（`DW_AT_linkage_name` 保留实际实例符号）；发布构建（`-O2`）不携带调试信息并保持扩展拒绝调试的既有规则。

### 5.3 实例符号命名与规范化

- **展示名**（诊断、调试信息、文档）：`module.Name<TypeArgs...>`，如 `example.pair.Pair<u64,i32>`、`example.pair.pair_swap<u64,i32>`；类型实参使用规范化 Core 文本，逗号分隔、无多余空白。阶段 12(e3) 的调试 DWARF `DW_AT_name` 使用同一规范化展示名（跨模块模板还原定义模块与原始模板名）。
- **符号标识**（Core 函数名、LLVM 符号、缓存条目）：使用保留命名空间 `anl_mono_`（阶段 12(b) 已在标识符保留规则中固定为 `anl_mono_` 并写入 docs）。编码必须无歧义且跨平台确定：
  - 原始字符串 `s` 编码为 `len(s)_escaped(s)`，其中 `len(s)` 是十进制字节长度，`escaped(s)` 保留 ASCII 字母数字，其他每个字节写为 `_XX`（两位大写十六进制，`_` 自身编码为 `_5F`，`.` 编码为 `_2E`）。
  - 函数实例名 = `anl_mono_` + 编码(模块 ID) + `__` + 编码(函数名) + `__` + 类型实参个数 + 每个实参的编码(规范化类型文本)。
  - 类型实例名 = `anl_mono_t_` + 编码(模块 ID) + `__` + 编码(类型名) + `__` + 类型实参个数 + 各实参编码(规范化类型文本)。
  - 若实例签名带区域参数形状，则在末尾追加 `__r` + 该形状的规范化编码（不使用有碰撞风险的短哈希）。
  - 示例：`example.pair` 中 `pair_swap<u64,i32>` 的实例符号为 `anl_mono_12_example_2Epair__9_pair_5Fswap__2_3_u64_3_i32`（其中 `12_example_2Epair` 的 `12` 为原字符串长度）。
- 合成的实例名不得与用户定义符号冲突：单态化阶段在加入符号前做符号表冲突检查，冲突报 `E_DUPLICATE_NAME`；同时文档把 `anl_mono_` 前缀声明为编译器保留命名空间。
- 实例在 Core 与 LLVM 中均为模块内部定义（与现有非导出函数一致），不作为 C ABI 导出符号；不同模块各自生成所需的同一实例时，按 [COMPILER.md](COMPILER.md) 第 7-8 节模块级缓存模型处理（若未来链接阶段需要去重，属于链接器/运行库层设计，不在 v1 承诺跨模块共享同一份机器码）。

### 5.4 `.anh` 接口中的泛型模板

- `.anh` 现有规范格式（`src/main.c` 中的 `anh_*` 生成/校验路径）新增泛型模板段，仅当模块包含公开泛型声明或公开泛型函数时出现；非泛型模块的 `.anh` 输出保持逐字节不变，现有 `make anh-test` 不动。规范形态如下（实际输出每项缩进一行，下面的行内展示仅表示结构）：

```text
(anh 1
  (module example.mod)
  (types ...)
  (functions ...)
  (templates
    (type struct Box (type-params (T)) [(repr c|repr c packed)] (field value T) ...)
    (type enum Option (type-params (T)) (variant none) (variant some (field value T)) ...)
    (fn id (type-params (T)) [(regions ...)] [(outlives ...)] (params (x T)) (ret T) (effects) [(doc "...")] [(inline)] [(safety unsafe)] [(locals ...)] (blocks ...))))
```

- 模板段内容与顺序：
  - 类型模板按源码/Core 声明顺序在前，随后函数模板按源码/Core 声明顺序；类型模板保留 `struct`/`enum` 种类、名称、`(type-params (T...))`、可选 `repr` 与字段/枚举变体；函数模板保留公开签名（`(type-params ...)`、`params`、`ret`、`effects`、可选 `regions`/`outlives`/`doc`/`inline`/`safety`）以及**规范化的类型化模板体**（`locals` 与降级后的 Core `blocks`，供依赖模块单态化，对应 [COMPILER.md](COMPILER.md) 第 7 节“公开泛型类型化模板”）。模板体与各子表达式按确定性规范化 S 表达式写入（紧凑单空格、字符串规范转义，复用 `anh_write_expr`），来源仅为公开的泛型声明；`(private)` 泛型不进入 `.anh`，只能模块内实例化。
  - 无公开泛型的模块不输出 `templates` 段；`.anh` 校验器接受缺少该段的旧格式文件。非泛型类型/函数仍位于原有 `(types ...)`/`(functions ...)` 段，泛型声明不重复列入这两个段。
  - 模板段受**代码生成哈希**约束而不受契约哈希约束（`docs/COMPILER.md:196-200`）：模板体变化只使依赖模块重新生成实例代码，不触发重新做类型/效果检查；公开签名变化同时改变契约哈希，触发依赖重检。阶段 12(e2b) 起模板的规范代码生成哈希已纳入实例缓存键（见 §5.5）。
- 跨模块实例化规则：依赖模块遇到来自被导入模块的 `(inst M.F T...)` 或泛型类型应用时，必须能在被导入模块的接口/模板中找到对应公开模板；模板缺失（例如 `.anh` 由旧版本生成、或函数被标为 `(private)`、或模板被删除）报 `E_TYPE_INVALID`，消息说明模块、函数/类型名与类型实参。阶段 12(e2a) 采用固定诊断：`E_TYPE_INVALID [INTERFACE] generic template for <module>.<name><T,...> is missing from interface`（在 `anh --check` 与构建前 `.anh` 校验中输出，并伴有既有 `template type`/`template function` 差异行）；未新增独立诊断码，沿用现有 `E_TYPE_INVALID`。
- `.anh` 校验命令（`anlangc anh --check` 与 build 时同目录 `.anh` 校验）遵循相同规范化：模板体、类型参数名/数量、签名/字段/变体变化必须被识别为差异并列出（沿用最多 10 条差异的既有行为，类别记作 `template type`/`template function`）；缺少公开模板段或条目时同时输出上述显式 `E_TYPE_INVALID` 诊断并返回非零。

### 5.5 增量缓存与确定性

- 实现状态：阶段 12(e2a) 已完成公开模板的 `.anh` 持久化、校验与跨模块泛型导入重写；阶段 12(e2b) 已完成每次原生构建所具化实例（函数实例 `anl_mono_*` 与类型实例 `anl_mono_t_*`）的确定性 64 位十六进制 SHA-256 实例缓存键、`<output>.anlinstcache` 实例级缓存条目，以及把排序后的实例键纳入 `.anlcache` 构建指纹的失效语义。本阶段不实现跨构建复用/跳过 LLVM 或 clang 代码生成，也不缓存实例级 IR。
- 实例缓存键组合（复用 `build_fingerprint` 的 `hash_field(label, bytes)` 风格，每个字段按 `label\n<十进制字节长度>\n<内容>\n` 依次散列，字段顺序固定）：
  1. `cache_format`：缓存格式标识 `anlangc-instance-cache 1`；
  2. `version`：编译器版本/构建标识 `ANLANG_VERSION_STRING`（当前 `0.1.0`）；
  3. `mode`：`debug` 或 `release`；
  4. `abi`：目标 ABI 标识（`anl_llvm_target_triple`：Linux 默认 `x86_64-pc-linux-gnu`，`--target windows` 为 `x86_64-pc-windows-gnu`，与 LLVM 后端发射的 target triple 一致）；
  5. `cpu`：`--cpu` 取值，未指定时为 `baseline`；
  6. `clang_path`：解析后的 clang 路径（与构建指纹相同）；
  7. `clang_stat`：clang 文件标识 `size|mtime_sec.mtime_nsec|inode`（与构建指纹相同的字符串）；
  8. `template_codegen`：产生该实例的模板规范代码生成哈希——对 §5.4 同一套规范化发射器生成的模板单行文本（`(type ...)` 或 `(fn ...)`，公开模板与私有模板使用同一规范化形式，私有模板不会写入 `.anh`）计算 64 位小写十六进制 SHA-256；只包含该实例来源模板，同一模块中其他模板的主体变化不影响此哈希；
  9. `type_arg`：按声明顺序对每个规范化具体类型实参重复一次；内容为已用于实例符号后缀的规范化类型文本（如 `u64`、`(Option u64)`）；
  10. `region_shape`：模板 `(regions ...)` 的紧凑规范文本（与实例符号末尾 `__r...` 使用同一文本），无区域参数时为空串（长度 0）。
  11. `traits_contract`/`traits_codegen`（可选，阶段 2C）：仅当模块声明 trait 时追加，内容为该模块 `(traits ...)` 段契约哈希与代码生成哈希（`.anh` 同名哈希字段的 64 位小写十六进制 SHA-256；`traits_codegen` 包含 trait 默认体）；无 trait 模块不追加，既有实例键字节保持不变。
  12. `impls_contract`/`impls_codegen`（可选，阶段 2C）：仅当模块声明 impl 时追加，内容为该模块 `(impls ...)` 段契约/代码生成哈希（impl 方法体不计入）；trait 默认体、impl 方法签名或泛型 impl 头部变化会改变对应实例键并触发实例缓存/`.anlcache` 失效，impl 方法体单独变化不改变这些字段与实例键。
- 实例级缓存条目（manifest）：原生构建成功且至少具化一个泛型实例时，在输出文件旁确定性写出 `<output>.anlinstcache`，格式为：

```text
anlangc-instance-cache 1
version=<ANLANG_VERSION_STRING>
instance=<symbol> key=<64 lowercase hex>
```

  每个具化实例（函数实例与类型实例都包含）一行 `instance=`，按实例符号字典序排序；不含时间戳或绝对路径，相同输入重复构建得到逐字节相同的 manifest。非泛型构建（以及无泛型实例的手写具体 Core `.anlir`）不创建该文件；若非泛型重建复用了此前泛型输出的路径，会移除陈旧 manifest。manifest 在成功构建后写出/刷新；缺失、畸形或过期的 manifest 不会导致崩溃，但会使构建缓存判定失效并触发重新构建与重写。
- `.anlcache` 集成与失效：仅当实例列表非空时，`build_fingerprint` 在既有字段（`version`/`mode`/`kind`/`input`/`clang_path`/`clang_stat`/`cpu`/`source`，顺序与字节均不变）之后追加 `hash_field("instances", ...)`，内容为按符号排序的 `<symbol> <key>\n` 行；实例列表为空时不追加该字段，因此非泛型 `.anlcache` 文件格式与指纹逐字节不变。任一实例键变化都会改变构建指纹并使旧输出缓存失效；未变更的泛型输出重建命中 `.anlcache` 时输出 `anlangc: up to date`、零次新增 clang 调用，且 manifest 保持完整不变。
- 验证器缓存键仍为“函数 ID + 类型实参 + 区域参数形状 + 目标 ABI 标识”（`docs/VALIDATOR.md:28`），本阶段未改变验证器路径。
- 实例按需生成并单独缓存，不预先生成模块中所有可能实例（`docs/COMPILER.md:210`）；模板变化只改变对应模板实例的键（其他模板实例的键保持相同），不影响契约哈希未变的依赖模块的类型检查缓存（`docs/COMPILER.md:198-200`）。当前按实例键隔离失效粒度体现在 manifest 键值上；单输出 `.anlcache` 仍以整个构建指纹判定新鲜度，跨实例的代码生成复用留待后续阶段。
- 确定性：
  - 模板规范化与 `.anh` 输出按声明顺序和规范化类型文本确定；
  - 实例发现使用 FIFO 工作队列，最终 Core 发射按实例规范化符号字典序排列，避免依赖哈希表遍历顺序；
  - 诊断按源版本、模板位置、实例化链与错误码稳定排序；相同输入重复编译得到逐字节相同的 Core/`.anh`（对确定的 LLVM 后端保持既有确定性要求）。
- 解释器一致性：解释器不自行解析泛型语法；它接收同一条前端单态化管线产出的具体 Core（`anl_core_eval` 路径），因此同一程序的解释执行与原生编译执行使用同一组实例符号、类型布局与检查结果。

## 6. 标准库策略

### 6.1 原则

- 现有单态容器模块继续工作、公开 API 与行为不变；在泛型容器被验证可等价替代之前不删除、不重命名、不改变哨兵/错误语义。
- 尽可能用纯 AnLang 实现泛型容器；只有在元素按任意 `T` 读写内存这一不可避免的边界上增加最小 Core 原语或复用现有 `bytes.*` 单态化规则。
- 阶段 12(f1) 在真正新增模块的同一合并请求中新增 `std.gvec`，模块计数由 46 更新为 47，并同步 `docs/STDLIB.md`、`anlang/docs/STDLIB.md`、MCP、技能文档与 README；其余旧模块与 `docs/GENERICS.md` 设计契约保持不变。

### 6.2 第一批泛型容器：`std.gvec`、`std.gopt`、`std.gpair` 与 `std.gres`（阶段 12(f1)、12(f2a)、12(f2b1)、12(f2b2) 第 1/2a/3/4d/4e-1/4e-2 部分已实现；其余待实现）

第一个通用容器定稿为 `std.gvec`（泛型动态向量 `Vec<T>`），沿用现有 `std.vec64` 的容量增长、头部字段与失败哨兵约定，而不是另造一套内存模型。以下 API 草案保留为设计记录，阶段 12(f1) 已实现其中的 `new`/`len`/`capacity`/`push`/`get_or`/`clear`/`free` 核心子集，阶段 12(f2a) 已补全 `Pop<T>` 与 `pop`/`set` 值 API 及非消费句柄辅助 `pop_h`/`set_h`，阶段 12(f2b2) 第 2a 部分已补全只读迭代器 API `Iter<T>`/`IterStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`，阶段 12(f2b2) 第 4d 部分已补全纯回调 API `each<T>`/`fold<T, U>`（实现澄清见本节末；`pop` 实际签名带显式 `fallback T` 并返回 `(Pop T)`）：

- 数据表示借用 `bytes` 句柄：头部保存 `cap`、`len`（与 `std.vec64` 的 `u64` 布局对齐），元素区按 `(sizeof T)` 与 `(alignof T)` 计算偏移；元素读写通过 §6.3 讨论的最小泛型原语完成，或要求 `T` 提供字节序列化辅助（见开放问题）。
- API 草案（与现有 `std.vec64` 风格一致，返回 `bool`/哨兵而非异常）：

```text
(anl 1
  (module std.gvec)
  (fn new (type-params (T)) (params) (ret (Vec T)) (effects alloc) ...)
  (fn len (type-params (T)) (params (v (Vec T))) (ret u64) (effects alloc) ...)
  (fn capacity (type-params (T)) (params (v (Vec T))) (ret u64) (effects alloc) ...)
  (fn push (type-params (T)) (params (v (Vec T)) (x T)) (ret (Vec T)) (effects alloc) ...)
  (fn pop (type-params (T)) (params (v (Vec T))) (ret (Vec T)) (effects alloc) ...)
  (fn get_or (type-params (T)) (params (v (Vec T)) (idx u64) (fallback T)) (ret T) (effects alloc) ...)
  (fn set (type-params (T)) (params (v (Vec T)) (idx u64) (x T)) (ret (Vec T)) (effects alloc) ...)
  (fn clear (type-params (T)) (params (v (Vec T))) (ret (Vec T)) (effects alloc) ...)
  (fn free (type-params (T)) (params (v (Vec T))) (ret unit) (effects alloc) ...))
```

- 泛型 `get` 返回元素拥有值或引用涉及 `T` 的线性/Copy 属性与借用规则，v1 可先提供 `get_or`（按值返回，显式 fallback）和固定下标形式；是否提供返回 `(ref ...)` 的借阅 API 留到 12(f) 与借用规则一起评审。
- 优先级不高于通用枚举/结构体先行：若编译器改动尽量小，也可以先在 `std.gvec` 中提供 `Option<T>`、`Pair<T,U>` 等纯值组合，再落地动态向量；这不改变 §6.3 的内存原语评估。

阶段 12(f1) 实现澄清（纯 AnLang，零 C 改动）：

- 模块文件 `anlang/lib/std/gvec.anl`，`Vec<T>` 字段为 `buf i64`（共享 `bytes` 句柄）、`len u64`、`cap u64`。底层 `bytes` 缓冲沿用 `std.vec64` 的 16 字节小端头部：`cap`（偏移 0）、`len`（偏移 8），元素区从偏移 16 开始，步长 `sizeof T`，元素 `idx` 偏移为 `16 + idx*sizeof T`；头部保持基址 8 字节对齐，支持步长为 1/4/8 的 `u8`/`u32`/`u64` 元素类型。
- 元素读写复用现有按宽度原语：`u8` 用 `bytes.get_u8`/`set_u8`，`u32` 用 `bytes.load_u32_le`/`store_u32_le`，`u64` 用 `bytes.load_u64_le`/`store_u64_le`，由单态化后折叠的 `(sizeof T)` 常量分支选择；不新增 C 原语，不使用 `unsafe`/`ptr.*`。非支持步长（如 `u16`）的 `supported<T>` 为 false，`new` 返回 `buf=0, len=0, cap=0` 哨兵且其余操作保持哨兵语义。
- 校验 `valid<T>` 要求句柄有效、`bytes.len(h) == 16 + cap*sizeof T`、`1 <= cap <= 1048576` 且 `len <= cap`；初始容量 4，`push` 满时容量翻倍并夹取到 `1048576`，失败时原样返回输入向量；`clear` 清空长度并保留容量，无效向量原样返回；`free` 释放有效句柄（无效句柄安全无操作）；`get_or` 越界或无效返回显式 `fallback`。
- `Vec<T>` 是非 Copy 线性结构体，`len`/`capacity`/`get_or` 与 `push`/`clear`/`free` 一样接收 `(Vec T)` 并消费实参；为支持对同一缓冲的重复读取，模块同时提供基于 Copy 句柄字段 `(get v buf)` 的 `len_h`/`capacity_h`/`get_or_h`（调用者也可直接读取 `(get v len)`/`(get v cap)`）。
- 双后端验收：`tests/gvec_smoke.py`（`make gvec-test`）对 `u8`/`u32`/`u64` 覆盖 `new`、跨容量阈值增长、`len`/`capacity`/`get_or` 命中与未命中、`clear` 保留容量、`free`、无效/伪造句柄与最大容量边界，并比较解释器与原生（ASan/LSan）输出逐行一致；`emit-llvm` 确定且不泄漏模板形式。
- 阶段 12(f2a) 补全值 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：新增泛型结果结构 `Pop<T>`（字段 `vec (Vec T)`、`value T`），`pop<T>(v (Vec T), fallback T) -> (Pop T)` 对有效非空向量递减头部与返回 `Vec` 的 `len`（容量不变、不缩容）并通过 `load_elem` 读取最后一个元素（`idx = old_len - 1`），无效向量、头部/字段不一致、空向量或不支持步长时原样返回输入向量且 `value = fallback`；`set<T>(v (Vec T), idx u64, x T) -> (Vec T)` 在有效且 `idx < len` 时通过 `store_elem` 覆盖 `16 + idx*sizeof T` 处元素并原样返回字段，无效向量、头部/字段不一致、越界或写入失败时不写入并原样返回输入向量；非消费句柄辅助 `pop_h<T>(h i64, fallback T) -> T` 仅按同一规则校验头部（不依赖过期 `Vec` 字段），递减头部 `len` 并返回弹出值或 `fallback`，`set_h<T>(h i64, idx u64, x T) -> bool` 在范围内写入返回 `true`，否则返回 `false` 且不写入。`pop`/`set` 复用 `load_elem`/`store_elem` 与同一校验风格；空 `pop`、越界/失败 `set` 保持缓冲逐字节不变；`pop` 后再次 `push` 复用既有容量。`tests/gvec_smoke.py`（保留全部既有断言）扩展覆盖 `u8`/`u32`/`u64` 的 `pop`/`set`/`pop_h`/`set_h`、容量边界弹出后复用、缓冲逐字节不变、头部/字段不一致、伪造/无效句柄与 `u16` 非支持步长，并新增 `set` 类型误用负例（`E_TYPE_INVALID`）；解释器与原生（ASan/LSan）输出逐行一致。
- 阶段 12(f2b1) 已实现 `std.gopt`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：新增 `anlang/lib/std/gopt.anl`，提供泛型枚举 `Option<T>`（变体 `none` 与 `some (field value T)`）及 API `opt_none<T>() -> (Option T)`、`opt_some<T>(value T) -> (Option T)`、`is_some<T>(o (Option T)) -> bool`、`is_none<T>(o (Option T)) -> bool`、`unwrap_or<T>(o (Option T), fallback T) -> T`、`flatten<T>(o (Option (Option T))) -> (Option T)`；所有函数声明 `(effects)`，所有权正确：`is_some`/`is_none` 消费 `o` 并在 `some` 分支丢弃载荷，`unwrap_or` 在 `some` 分支丢弃 `fallback` 并返回载荷、`none` 分支返回 `fallback`，`flatten` 外层 `none` 返回内层 `none`、外层 `some inner` 原样返回内层选项（覆盖 `(Option (Option T))` 嵌套泛型实例化）；Copy 与线性载荷（测试中使用本地两字段 `Box2` 结构体）在 ASan/LSan 下无泄漏。同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（48→49 并列出 `std.gopt`）、`docs/AI_TOOLING.md` 测试列表、README 的 `make sync-test` 示例输出（49 个标准库模块），并新增 `tests/gopt_smoke.py`、`make gopt-test` 与 CI 步骤；验收覆盖 `u8`/`u32`/`u64` 值、嵌套 `flatten`、非 Copy `Box2` 载荷、解释器与原生（ASan/LSan）输出逐行一致、`emit-llvm` 确定性与 `anl_mono_` 实例符号、跨模块 `.anh` 模板段与 `(inst ...)` 消费程序、以及 `unwrap_or` 错误 fallback 类型（`E_TYPE_INVALID`）与实例化负例。本阶段不修改 `std.gvec`/`std.vec64` 或旧容器、不新增 C 原语/编译器 C 改动、不使用 `unsafe`/`ptr.*`，模块计数由 48 变为 49。
- 阶段 12(f2b2) 第 1 部分已实现 `std.gpair`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：新增 `anlang/lib/std/gpair.anl`，提供泛型结构体 `Pair<T, U>`（字段 `first T`、`second U`）及 API `pair_make<T,U>(first T, second U) -> (Pair T U)`、`pair_first<T,U>(p (Pair T U)) -> T`、`pair_second<T,U>(p (Pair T U)) -> U`、`pair_swap<T,U>(p (Pair T U)) -> (Pair U T)`；所有函数声明 `(effects)`，所有权正确：`pair_first`/`pair_second` 消费 `p`，移出请求字段并显式 `drop` 被丢弃字段，`pair_swap` 消费 `p` 并交换构造 `(Pair U T)`，每个字段恰好移动或丢弃一次；Copy 与线性载荷（测试中使用本地两字段 `Box2` 结构体与 `std.gopt` 的 `Option<T>`）在 ASan/LSan 下无泄漏。同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（49→50 并列出 `std.gpair`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md` 测试列表、`scripts/check_sync.py` 必需目标与 README 的 `make sync-test` 示例输出（50 个标准库模块），并新增 `tests/gpair_smoke.py`、`make gpair-test` 与 CI 步骤；验收覆盖 `u8`/`u32`/`u64`/`bool` 与混合 `(Pair u64 i32)` 值、`pair_first`/`pair_second`/`pair_swap`、非 Copy `Box2`/`Option<T>` 载荷、解释器与原生（ASan/LSan）输出逐行一致、`emit-llvm` 确定性与 `anl_mono_` 实例符号、非泛型 hello 控制、跨模块 `.anh` 模板段与 `(inst ...)` 消费程序、以及错误配对类型（`E_TYPE_INVALID`）与实例化负例。本阶段不修改 `std.gvec`/`std.gopt`/`std.vec64` 或旧容器、不新增 C 原语/编译器 C 改动、不使用 `unsafe`/`ptr.*`，模块计数由 49 变为 50。
- 阶段 12(f2b2) 第 2a 部分已实现 `std.gvec` 只读迭代器 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：在 `anlang/lib/std/gvec.anl` 追加泛型结构 `Iter<T>`（字段 `buf i64`、`len u64`、`cap u64`、`idx u64`）与 `IterStep<T>`（字段 `done bool`、`value T`、`iter (Iter T)`）及 `iter<T>(v (Vec T)) -> (Iter T)`、`iter_next<T>(it (Iter T), fallback T) -> (IterStep T)`、`iter_remaining<T>(it (Iter T)) -> u64`、`iter_free<T>(it (Iter T)) -> bool`；`iter` 消费 `Vec<T>` 并经 `valid<T>` 校验后以 `idx = 0` 包装同一 `buf`/`len`/`cap`（无效向量返回全零 `Iter`，不释放句柄）；`iter_next` 校验 `it.buf` 并在 `idx < len` 时经 `load_elem<T>` 读取 `16 + idx*sizeof T` 处元素，返回 `done = false`、元素值与 `idx + 1` 的新 `Iter`，无效或耗尽时返回 `done = true`、`fallback` 且输入迭代器不变；`iter_remaining` 对有效迭代器且 `idx <= len` 返回 `len - idx`，否则返回 `0`（只读不修改缓冲或字段）；`iter_free` 对有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效/零句柄返回 `false` 且不释放；`Iter`/`IterStep` 与其他泛型结构体一样按所有权消费（`(effects alloc)`，每个线性值恰好移动或丢弃一次）。同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md` 测试说明；扩展 `tests/gvec_smoke.py`（保留全部既有断言）覆盖 `u8`/`u32`/`u64` 完整迭代（顺序、计数、`done=true` 恰好一次、最终剩余 0）、空向量立即 `done=true` 与 `fallback`、全零/无效向量哨兵迭代器、`iter_free` 单次释放返回 `true` 与无效句柄返回 `false`，以及 `iter_next` 实例化类型不匹配与缺失 `(inst ...)` 负例（`E_TYPE_INVALID`）；解释器与原生（ASan/LSan）输出逐行一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号。本阶段不修改 `std.gvec` 既有函数行为或 `std.gopt`/`std.gpair`/`std.vec64`/旧容器，不新增模块（模块计数保持 50）、C 原语或编译器 C 改动，不使用 `unsafe`/`ptr.*`。
- 阶段 12(f2b2) 第 3 部分已实现 `std.gres`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：新增 `anlang/lib/std/gres.anl`，提供泛型枚举 `Res<T, E>`（变体 `ok (field value T)` 与 `err (field error E)`）及 API `res_ok<T,E>(v T) -> (Res T E)`、`res_err<T,E>(e E) -> (Res T E)`、`is_ok<T,E>(r (Res T E)) -> bool`、`is_err<T,E>(r (Res T E)) -> bool`、`unwrap_or<T,E>(r (Res T E), fallback T) -> T`、`unwrap_err_or<T,E>(r (Res T E), fallback E) -> E`、`res_swap<T,E>(r (Res T E)) -> (Res E T)`；所有函数声明 `(effects)`，所有权正确：`is_ok`/`is_err` 消费 `r` 并在对应分支丢弃载荷，`unwrap_or` 在 `ok` 分支丢弃 `fallback` 并返回载荷、在 `err` 分支丢弃 `err` 载荷并返回 `fallback`，`unwrap_err_or` 在 `err` 分支丢弃 `fallback` 并返回载荷、在 `ok` 分支丢弃 `ok` 载荷并返回 `fallback`，`res_swap` 消费 `r` 并把 `ok v` 转为携带 `error v` 的 `err`、把 `err e` 转为携带 `value e` 的 `ok`，每个载荷与 fallback 恰好移动或丢弃一次；Copy 与线性载荷（测试中使用本地两字段 `Box2` 结构体在 `T` 与 `E` 两个位置以及混合实例化）在 ASan/LSan 下无泄漏。同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（50→51 并列出 `std.gres`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md` 测试列表、`scripts/check_sync.py` 必需目标与 README 的 `make sync-test` 示例输出（51 个标准库模块），并新增 `tests/gres_smoke.py`、`make gres-test` 与 CI 步骤；验收覆盖 `u8`/`u32`/`u64` 值、`res_ok`/`res_err`/`is_ok`/`is_err`/`unwrap_or`/`unwrap_err_or`/`res_swap` 双向及混合 `(Res u64 i32)`/`(Res u8 u64)` 值、非 Copy `Box2` 在 `T`/`E`/混合与交换位置、解释器与原生（ASan/LSan）输出逐行一致、`emit-llvm` 确定性与 `anl_mono_` 实例符号、非泛型 hello 控制、跨模块 `.anh` 模板段与 `(inst ...)` 消费程序、以及错误 fallback 类型/错误载荷类型（`E_TYPE_INVALID`）与缺失 `(inst ...)` 负例。本阶段不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.vec64` 或旧容器、不新增 C 原语/编译器 C 改动、不使用 `unsafe`/`ptr.*`，模块计数由 50 变为 51。
- 阶段 12(f2b2) 第 4b 部分已实现单态函数值实例化与解释器支持（`src/validate/check.c`）：`gen_rewrite_op` 将 `(fnref (inst NAME ARGS...))` 经 `gen_rewrite_call_inst`/`gen_request_function` 重写为 `(fnref anl_mono_...)` 并登记实例请求边（覆盖模板体内替换外层类型参数、具体根函数、嵌套/泛型类型应用与跨模块导入模板），`check_fnref` 接受生成实例符号；具体 Core 不残留 `(fnref (inst ...))` 或未替换类型参数；解释器与原生后端消费同一具体 Core（函数表解析实例符号、`call.indirect` 按实例签名调用），`emit-llvm` 输出确定且同一实例同时被 `call` 与 `fnref` 请求时只生成一份定义；新增 `tests/generics_callbacks_interp.py`、`make generics-callbacks-interp-test`、CI 步骤与 fixture（含 depth 32 / 实例数 1024 负例）；不实现 4c LLVM 专用 DWARF/`.anh`/缓存变化、4d `each`/`fold`、4e 借用访问器，不改变模块计数（51）。
- 阶段 12(f2b2) 第 4c 部分已完成 LLVM 后端、DWARF、`.anh` 接口与实例缓存集成验证（零编译器 C 改动）：确认具体 Core 中的单态函数值实例接口已满足 4c 要求，并新增 `tests/generics_callbacks_backend.py`（`make generics-callbacks-backend-test`）与 CI 步骤、`tests/cases/generics_callbacks_backend_inline.anl`/`.stdout` 与 `tests/cases/generics_callbacks_backend_iface.anl`/`.stdout` fixture；验证原生 LLVM 执行回调程序（含 `(Box T)` 签名上的 `(fnref (inst ...))`）与解释器逐行一致并在 ASan/LSan 预加载下无报告；`call.indirect` 使用精确实例签名、`emit-llvm` 两次输出逐字节一致、共享 `call`+`fnref` 实例仅生成一份定义；内联模板实例仅在未被 `fnref` 取地址时保留 `alwaysinline`（取地址时抑制，普通内联辅助函数保持 `alwaysinline`）；`.anh` 接受函数类型内绑定类型参数与 `(fnref (inst ...))` 模板体，`anh --check` 能检测模板体/类型参数列表/`fnref` 目标变更，回调 `.anh` 确定性输出且非回调模板与 hello `.anh` 字节不变；`.anlinstcache` 包含 `fnref` 触发实例（`box_value<u64>`、`id_generic<u32>`、`id_generic<u64>`）、条目排序与跨构建键稳定、仅回调模板体修改时其实例键变化，hello 不生成清单；调试构建 `DISubprogram` 使用可读名（如 `example.generics_callbacks_interp_basic.id_generic<u64>`）并保留 `linkageName`，行表回溯模板源行，发布构建无 `.debug_*` 段；不实现 4d `std.gvec` `each`/`fold`、4e 借用访问器与新语言语法，不改变模块计数（51）、缓存格式/键字段、既有模板 `.anh` 字节与非泛型 LLVM IR 字节。
- 阶段 12(f2b2) 第 4d 部分已实现 `std.gvec` 纯回调 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：在 `anlang/lib/std/gvec.anl` 追加 `each<T>(v (Vec T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit` 与 `fold<T, U>(v (Vec T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`，两者均声明 `(effects alloc)` 且不新增模块（模块计数保持 51）、不改动既有 27 个 `std.gvec` 导出；有效向量经 `valid<T>` 且 `Vec` 字段与字节头部 `cap`/`len` 一致后按 `idx = 0 .. len-1` 升序经 `load_elem<T>` 读取元素并调用纯回调（`each` 忽略 `unit` 返回值，`fold` 以 `acc = (call.fn f acc x)` 累积并返回最终值），遍历后释放 `bytes` 句柄恰好一次；有效空向量不调用回调（`fold` 返回 `init`）并释放一次；无效向量（零哨兵、头部/字段不一致、`buf <= 0`、不支持步长）不调用回调、不读取元素、不释放句柄（`fold` 原样返回 `init`），`fallback` 按 `T` 所有权规则消费一次；回调效果集合精确匹配，带 `io`/`alloc`/`abort`/`task` 效果的回调被拒绝；`tests/gvec_each_smoke.py`（`make gvec-each-test`）覆盖 `u8`/`u32`/`u64` 的 `each`/`fold` 双后端逐行一致（ASan/LSan）、空/无效/非支持步长哨兵语义、泛型回调 `(fnref (inst ...))` 与共享实例单定义、`emit-llvm` 确定性与负例诊断。
- 阶段 12(f2b2) 第 4e-1 部分已实现 `std.gvec` 借用/引用元素访问（见 [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md) §4.5/§6.5）：`.anl` 函数签名支持可选 `(regions r...)`/`(outlives r1 r2)` 并在跨模块导入、`.anh`、实例缓存与 DWARF 中保留区域形状；`anlang/lib/std/gvec.anl` 追加纯 AnLang 模板 `get_ref<T>(v (ref r (Vec T)), idx u64) -> (result (ref r T))` 与 `get_mut<T>(v (ref-mut r (Vec T)), idx u64) -> (result (ref-mut r T))`（均 `(effects alloc)`，按 `valid<T>` 等价头部/字段/步长检查与 `idx < len` 返回 `ok` 元素引用或 `err`，不消费调用者的 `Vec<T>`，不改既有 29 个导出，模块计数保持 51）；新增最小 Core 原语 `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut`（解析、`.anl` 表面形式 `(bytes.borrow_elem.shared SRC IDX)`/`.mut`、检查、模板单态化、验证器贷款/区域/来源传播、解释器模拟内存元素引用与 LLVM `{i1, ptr}` helper/`getelementptr` 双后端）；新增 `.anl` 作用域形式 `(with-vec-ref V IDX (R) BODY FALLBACK)` 与冻结为对称 `FALLBACK` 的 `(with-vec-ref-mut V IDX (R) BODY FALLBACK)`；新增 `tests/generics_borrow_smoke.py`、`make generics-borrow-test`、CI 步骤、`scripts/check_sync.py` 必需目标与 `docs/AI_TOOLING.md` 条目，覆盖正/负例、`emit-llvm`/`.anh`/`.anlinstcache` 与 ASan/LSan 双后端逐行一致。
- 阶段 12(f2b2) 第 4e-2 部分已实现 `std.gvec` 元素引用的缓冲贷款表与 `i64` 句柄来源/别名追踪（只改 `src/validate/validate.c`，零 C 运行时/LLVM/前端改动，无新诊断枚举，模块计数保持 51）：验证器为 `bytes.borrow_elem.*` 贷款及 `Vec`/`Iter` 位置借用登记缓冲贷款，在流敏感状态中按 `FRESH`（本函数 `bytes.new`/`bytes.new_from_raw`）/`ALIAS(key)`（`buf`/聚合字段投影与经 `copy`/`move`/`store` 传播的可别名句柄）/`UNKNOWN`（参数、非新鲜调用结果及控制流合并）传播 `i64` 句柄来源，`loan.end` 后恢复别名可写/可释放；共享贷款下拒绝匹配别名的 `bytes.set_*`/`store_*`/`reserve`/`set_len`/`truncate`/`free`/`append*`/`copy_*`/`xor_pattern*`/`take_string` 与消费 `Vec` 操作（`E_LOAN_CONFLICT [V5]`）并允许只读访问，独占贷款下写入一律拒绝且别名只读也拒绝，未知来源在任一活动贷款下拒绝写入/释放，独立 `FRESH` 缓冲保持可分配/写/释放；通过递归函数写入摘要与保守调用边界拒绝复制句柄经 `set_h`/`pop_h` 等修改性辅助调用，同时保留只读 `std.gvec` 辅助（`len_h`/`capacity_h`/`get_or_h`/`iter_remaining` 等）。新增 `tests/generics_borrow_alias_smoke.py`、`make generics-borrow-alias-test`、CI 步骤、`scripts/check_sync.py` 必需目标与 `docs/AI_TOOLING.md` 条目，覆盖 .anl 与直接 Core 路径、未知参数/调用、独占读取、控制流合并/仅新鲜句柄、消费 `Vec` 既有 V5、`emit-llvm` 确定性与解释器/原生 ASan/LSan 逐行一致。
- 阶段 12(f2b2) 其余部分实现 A 已实现 `std.gdeque`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：新增 `anlang/lib/std/gdeque.anl`，提供泛型线性结构体 `Deque<T>`（`buf i64`/`len u64`/`cap u64`/`head u64`）、24 字节字节头部（`cap@0`/`len@8`/`head@16`，槽位偏移 `24 + slot * (sizeof T)`，初始容量 8、最大容量 1048576、2 的幂容量）及辅助 `max_cap`/`initial_cap`/`header_len`/`supported`/`slot_of`/`elem_offset`/`valid`/`grow_h`/`load_elem`/`store_elem`/`invalid` 与导出 `new`/`len_h`/`capacity_h`/`get_or_h`/`len`/`capacity`/`get_or`/`push_back`/`push_front`/`free`；所有触碰 `bytes` 的函数声明 `(effects alloc)`，纯辅助声明 `(effects)`；`new<T>` 对 `u16` 等不支持步长返回全零哨兵；`valid<T>` 校验支持步长、`h > 0`、字节长度 `24 + cap * (sizeof T)`、`1 <= cap <= 1048576`、2 的幂、`len <= cap`、`head < cap`，无效/伪造/损坏头部不读写元素区且不修改缓冲；`grow_h` 按冻结步骤 `bytes.reserve`/`set_len` 后按 `head` 线性化（未回绕一次 `copy_within`，回绕三段 `copy_within`），失败时 `bytes.truncate` 回滚且不更新头部；`push_back`/`push_front` 校验 `Deque` 字段与头部 `cap`/`len`/`head` 一致，满时倍增并线性化（`head = 0`），失败时丢弃 `x` 并原样返回输入值；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（51→52 并列出 `std.gdeque`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`Makefile`（`gdeque-test`）、CI 步骤、`scripts/check_sync.py` 必需目标与 README 模块计数；新增 `tests/gdeque_smoke.py` 覆盖 `u8`/`u32`/`u64` 创建/倍增/回绕、前后插入、`get_or` 命中与未命中、`*_h`、无效/伪造/损坏头部与 `u16` 哨兵、`.anh` 跨模块与负例。`DequePop<T>`、`pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`set`/`set_h`/`clear`、迭代器、回调与借用/引用访问器仍待后续阶段；模块计数由 51 变为 52。
- 阶段 12(f2b2) 其余部分实现 B 已扩展 `std.gdeque`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 52）：在 `anlang/lib/std/gdeque.anl` 追加线性结构体 `DequePop<T>`（字段 `deque (Deque T)`、`value T`）与导出 `pop_front_h`/`pop_back_h`/`set_h`/`pop_front`/`pop_back`/`set`/`clear`；`pop_front_h`/`pop_back_h`/`set_h` 仅校验字节头部（不依赖过期 `Deque` 字段），非空弹出读取队首/队尾元素并写回 `len`/`head`（`new_len == 0` 时 `head = 0`，`pop_front_h` 在 `head + 1 == cap` 时 `head = 0`），`set_h` 在 `index < len` 时按逻辑下标槽位写入；值 API `pop_front`/`pop_back`/`set`/`clear` 校验 `valid<T>(buf)` 且 `Deque` 的 `cap`/`len`/`head` 与字节头部一致，`pop_*` 成功时返回更新后的 `Deque` 字段与弹出值（容量不缩容），失败路径原样返回输入 `v` 且不写缓冲/头部（`pop_*` 的 `value = fallback`，`set` 丢弃 `x`），`clear` 写回 `len = 0`、`head = 0` 并保留容量；全部触碰 `bytes` 的函数声明 `(effects alloc)`，每个线性值/`x`/`fallback` 恰好消费或丢弃一次；扩展 `tests/gdeque_smoke.py`（保留全部实现 A 断言）覆盖 `u8`/`u32`/`u64` 的 `pop_front`/`pop_back` 回绕顺序、单元素弹出 `head = 0` 规范化、容量边界弹出后继续插入、`pop_front_h`/`pop_back_h`/`set_h`/`set`/`clear` 成功与失败语义、越界 `set`/`set_h`、无效/零/伪造/损坏头部与头部字段不一致逐字节不变、`u16` 哨兵、`DequePop` 字段提取、`.anh` 模板与 `anl_mono_` 符号、双后端逐行一致（ASan/LSan）以及 `set`/`pop_front`/`set_h`/`pop_back_h` 类型/元数误用与消费后读取负例（`E_TYPE_INVALID`/`E_INIT_READ`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 测试说明与本节/§8 记录；迭代器、回调与借用/引用访问器仍待后续阶段。
- 阶段 12(f2b2) 其余部分实现 C 已为 `std.gdeque` 追加只读迭代器 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 52）：在 `anlang/lib/std/gdeque.anl` 追加线性结构体 `DequeIter<T>`（字段 `buf i64`/`len u64`/`cap u64`/`head u64`/`idx u64`）与 `DequeStep<T>`（字段 `done bool`/`value T`/`iter (DequeIter T)`）及导出 `iter`/`iter_next`/`iter_remaining`/`iter_free`（全部声明 `(effects alloc)`，每个线性值与 `fallback` 恰好消费或丢弃一次）；`iter` 消费 `Deque<T>`，经 `valid<T>` 校验 `buf` 后返回复制 `buf`/`len`/`cap`/`head` 且 `idx = 0` 的 `DequeIter`（无效返回全零 `DequeIter`，不释放句柄）；`iter_next` 校验句柄且 `idx < len` 时按逻辑下标经 `slot_of(cap, head, idx)` 与 `elem_offset<T>` 计算槽位偏移并由 `load_elem<T>` 读取元素，返回 `done = false`、元素值与 `idx + 1` 的新迭代器，无效或耗尽时返回 `done = true`、`value = fallback` 且原样保留输入迭代器；`iter_remaining` 对有效迭代器且 `idx <= len` 返回 `len - idx` 否则 `0`；`iter_free` 对有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效句柄返回 `false` 且不释放；扩展 `tests/gdeque_smoke.py`（保留全部实现 A/B 断言）覆盖 `u8`/`u32`/`u64` 跨回绕与 `head` 接近 `cap` 的完整逻辑顺序迭代、空队列 `done = true`/`fallback`/输入迭代器不变、迭代中与结束后的 `iter_remaining`、`iter_free` 单次释放、无效/零/伪造/损坏头部与 `u16` 不支持步长迭代器句柄（`done = true`/`fallback`、剩余 `0`、`iter_free` 返回 `false`、缓冲逐字节不变）、`.anh` 模板与跨模块 `(inst ...)` 消费、`emit-llvm` 确定性与 `anl_mono_` 迭代器实例符号、双后端（ASan/LSan）逐行一致，以及迭代器类型/元数误用、消费后读取（`E_INIT_READ`）与缺失 `(inst ...)`（`E_TYPE_INVALID`）负例；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 与本节/§8 记录。回调（`each`/`fold`）与借用/引用访问器仍待后续阶段。
- 阶段 12(f2b2) 其余部分实现 D（12(f2b2)-4f）已为 `std.gdeque` 追加纯回调 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 53）：在 `anlang/lib/std/gdeque.anl` 追加镜像 `std.gvec` 的纯回调模板 `each<T>(v (Deque T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit` 与 `fold<T, U>(v (Deque T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`（均声明 `(effects alloc)`），先经 `valid<T>` 校验 `buf` 且 `Deque` 的 `cap`/`len`/`head` 与字节头部 `cap@0`/`len@8`/`head@16` 一致；有效队列按逻辑下标 `i = 0 .. len-1` 升序经 `slot_of(cap, head, i)`、`elem_offset<T>` 与 `load_elem<T>` 读取元素并调用纯回调（`each` 忽略 `unit` 返回值，`fold` 以 `acc = (call.fn f acc x)` 累积并返回最终值），遍历后释放 `bytes` 句柄恰好一次（有效空队列不调用回调，`fold` 返回 `init` 并释放一次）；无效、头部字段不一致、损坏头部或不支持步长（`u16` 哨兵）时回调不被调用、不读取元素、不释放句柄，`fold` 原样返回 `init`，`fallback` 按 `T` 所有权规则消费一次；新增 `tests/gdeque_each_smoke.py`（`make gdeque-each-test`，CI 步骤与 `scripts/check_sync.py` 必需目标同步）覆盖 `u8`/`u32`/`u64` 的 `fold` 顺序/取值、混合累加器、泛型回调共享实例、`push_front`/`pop_front` 构造的回绕与非零 `head` 队列、`each` 副作用观察、有效空队列、无效/负句柄/头部字段不一致/损坏 `cap`/`len`/`head`/伪造头部/`u16` 哨兵、回调签名/效果/返回/元数误用、错误的 `fallback` 类型、缺失 `(inst ...)`、消费后读取（`E_INIT_READ`）、`.anh` 模板往返与跨模块 `(inst ...)` 消费、`emit-llvm` 确定性与 `anl_mono_` 实例符号、解释器与原生（ASan/LSan）逐行一致；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 与 `docs/GENERIC_CONTAINERS.md` 状态说明。借用/引用访问器仍不在范围内。

- 阶段 12(f2b2) 其余 `std.gstrmap` 实现 A 已新增 `std.gstrmap` 模块（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数由 52 变为 53）：新增 `anlang/lib/std/gstrmap.anl`，提供固定 `string` 键 + 泛型 Copy 标量值 `T`（步长 1/4/8 的 `u8`/`u32`/`u64`）的开放寻址映射；72 字节 `bytes` 头部（`magic@0`/`cap@8`/`len@16`/`tombs@24`/`stride@32`/`seg1@40`/`keys@48`/`keylen@56`/`seg2@64`）、1–2 个 `std.mem` arena 槽段（每槽 32 字节，偏移 `32 + local*32`）、独立键缓冲（`append_range` 复制键字节，支持空串/内嵌 NUL/UTF-8）、本地 FNV-1a 64 位加位混合哈希与逐字节比较；实现 A 导出 `new`/`len`/`capacity`/`contains`/`get_or`/`put`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`seg_slots`/`magic`/`seg_payload`/`supported`/`valid_header`/`valid`/`load_elem`/`store_elem`/`seg_for`/`slot_off`/`hash_of`/`tag_of`/`key_equals` 及探测/槽读写辅助；`new` 容量取不小于 `max(cap, 8)` 的最小 2 的幂，最大 1048576，失败返回 0；`stride` 初始为 0，首次成功 `put<T>` 绑定为 `sizeof T`，之后 `put<T>`/`get_or<T>` 校验步长一致；不支持的 `u16` 等步长返回 `false`/`fallback` 且头部不变；无效/伪造/损坏头部返回 `0`/`false`/`fallback` 或 `free` 无操作且不读写槽载荷、不修改缓冲；键字节复制到独立缓冲，调用者修改/释放源缓冲不影响已存储键；实现 A 表容量固定（表满时 `put` 返回 false），`remove`/`clear` 与 `rehash`/增长/墓碑压缩留待实现 B（不实现迭代器/回调/借用访问器）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py` 描述（52→53 并列出 `std.gstrmap`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8、`docs/GENERIC_CONTAINERS.md` §2、`scripts/check_sync.py` 必需目标、`Makefile`、CI 与 README 模块计数；新增 `tests/gstrmap_smoke.py` 覆盖 `u8`/`u32`/`u64`、容量边界、`put`/`contains`/`get_or`/`len`/`capacity`、步长绑定与不匹配、键复制、无效/伪造/损坏头部逐字节不变、`free`、`.anh` 模板跨模块、`emit-llvm` 确定性与负例，解释器与原生（ASan/LSan）逐行一致。
- 阶段 12(f2b2) 其余 `std.gstrmap` 实现 B 已扩展 `std.gstrmap`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 53）：在 `anlang/lib/std/gstrmap.anl` 追加 `remove`/`clear`/`rehash` 与增长/墓碑压缩辅助（`zero_arena`/`zero_segments`/`find_empty_slot`/`store_entry`）；`remove` 命中后将槽 `tag` 置 1、`len` 饱和减 1、`tombs` 加 1，缺失/无效返回 false 且不修改头部或槽；`clear` 经 `valid_header` 后清零 1–2 个槽段载荷（保留 arena 32 字节头）、`bytes.truncate(keys, 0)` 并写回 `len = 0`/`tombs = 0`/`keylen = 0`，保留 `cap`/`stride`/句柄；`rehash(h, newcap)` 校验 `[8, 1048576]` 的 2 的幂容量，新建 1–2 个槽段与键缓冲（初始容量 `max(keylen, 16)`），遍历旧槽跳过空槽/墓碑、校验旧键偏移/长度、按 8 字节原值复制值字段并在完整构建后一次性交换头字段（保留 `magic`/`stride`、`tombs = 0`、更新 `cap`/`seg1`/`seg2`/`keys`/`keylen`），失败释放新建资源且不修改旧映射；`put<T>` 在 `(len + tombs) * 10 >= cap * 7` 时按存活比例扩容（`cap * 2`）或同容量重排（压缩墓碑并回收孤儿键字节），`cap == 1048576` 且存活比例达到 70% 返回 false，键追加失败按 `bytes.truncate` 回滚；扩展 `tests/gstrmap_smoke.py`（保留既有断言并更新 70% 增长下的表满语义）覆盖 `u8`/`u32`/`u64` 删除/含 `get_or`/`contains` 语义、墓碑复用、`clear` 保留 `cap`/`stride` 并清空 `len`/`tombs`/`keylen`/键缓冲、跨 70% 阈值扩容与最大容量 1048576 存活 70% 边界（伪造合法头部验证两段布局）、同容量墓碑压缩与键缓冲回收、无效/伪造/损坏头部对 `remove`/`clear`/`rehash` 逐字节不变、固定种子 `0x67737472` 伪随机操作序列与 Python 参考字典逐键比对，以及解释器（`anlangc run`）与原生（ASan/LSan）逐行一致；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/GENERIC_CONTAINERS.md` §2；迭代器/回调/借用访问器仍不在范围内。
- 阶段 12(f2b2) 其余 `std.gstrmap` 实现 C 已完成文档与加固收尾（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 53，`anlang/lib/std/gstrmap.anl` 公开签名与 A/B 行为不变）：扩展 `tests/gstrmap_smoke.py`（保留全部既有断言）新增泛型库模块（模板体含 `(inst std__gstrmap__put T)`/`(inst std__gstrmap__get_or T)`）的 `.anh` 模板往返与 `anh --check` 变更检测（模板体、模板签名与临时副本中 `std.gstrmap` 模板体变化均被检测；删除 `.anh` 中 `std__gstrmap__put` 模板条目报 `E_TYPE_INVALID [INTERFACE]` 缺失诊断）、通过已校验 `.anh` 的跨模块模板消费示例（泛型库 `map_roundtrip` 与限定实例名调用）、消费方在依赖模板签名变化时 `check` 报 `E_TYPE_INVALID`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且不留下产物或缓存；新增固定种子 `0x67737472` 的墓碑/重插/清空 fuzz（`u8`/`u32`/`u64`，80 步）与 Python 参考字典逐键比对，以及固定种子伪造/损坏头部 fuzz（多种头部字段破坏与随机 72 字节头部，覆盖 `valid_header`/`len`/`capacity`/`contains`/`get_or`/`put`/`remove`/`clear`/`rehash`/`free` 的哨兵返回且头部/槽段/键缓冲逐字节不变）；保持 `emit-llvm` 两次输出 SHA-256 一致与 `anl_mono_` 实例符号检查；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERIC_CONTAINERS.md` §2 与 `docs/AI_TOOLING.md` 测试说明。
- 阶段 12(f2b2) 其余 `std.gpq<T>` 设计草案已完成（纯文档，模块计数保持 53，无代码/测试/子模块改动）：在 [GENERIC_PQ.md](GENERIC_PQ.md) 冻结泛型优先队列 `std.gpq<T>` 的规格：`GPQ<T>` 线性结构体（`buf i64`/`len u64`/`cap u64`/`stride u32`/`flags u32`）、32 字节头部（`cap@0`/`len@8`/`seq@16`/`stride@24`/`flags@28`）、16 字节槽位（值低 `stride` 字节 + `seq u64@8`）、初始容量 8/最大 1048576/2 的幂容量、`valid<T>` 校验、显式纯比较器 `(fn (params T T) (ret bool) (effects))`（首参先弹出为真，相等按插入序号 FIFO）、`new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`pop`/`peek_or`/`clear`/`free` 与 `GPQPop<T>`/`GPQPeek<T>`、失败哨兵与所有权/效果规则、诊断复用、测试验收、阶段 A/B/C 拆分与同步清单；不实现代码、不新增模块或触碰 `docs/STDLIB.md`/`anlang` 子模块。
- 阶段 12(f2b2) 其余 `std.gpq` 实现 A 已新增 `std.gpq` 模块（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数由 53 变为 54）：新增 `anlang/lib/std/gpq.anl`，提供泛型 Copy 标量（步长 1/4/8 的 `u8`/`u32`/`u64`）优先队列 `GPQ<T>`（字段 `buf i64`/`len u64`/`cap u64`/`stride u32`/`flags u32`）、32 字节头部（`cap@0`/`len@8`/`seq@16`/`stride@24 u32`/`flags@28 u32`）与从偏移 32 起的 16 字节槽位（低 `stride` 字节元素值 + `seq u64@8`），初始容量 8、最大容量 1048576、容量为 2 的幂、总长度 `32 + cap*16`；`valid<T>` 只读校验头部并拒绝非支持步长/`h <= 0`，不读写槽位；显式纯比较器 `(fn (params T T) (ret bool) (effects))` 以首参先弹出为真，`before` 先按比较器再按较小插入序号（稳定 FIFO），`push` 上滤 `p = (i-1)>>1` 并饱和递增头部 `seq`；实现 A 导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`valid`/`load_elem`/`store_elem`/`before`/`grow_h`/`invalid`（规格见 [GENERIC_PQ.md](GENERIC_PQ.md) §3–§6/§9/§10）；`new<u16>` 等不支持步长返回全零哨兵；无效/伪造/损坏头部与字段不一致返回 `0`/原输入/无操作且头部与缓冲逐字节不变，最大容量满队列 `push` 原样返回输入并丢弃 `x`，`grow_h` 失败回滚；不实现 `GPQPop<T>`/`GPQPeek<T>` 与 `pop`/`peek_or`/`clear`（留待实现 B）、迭代器/回调/借用访问器；新增 `tests/gpq_smoke.py` 与 `make gpq-test`、CI 步骤及 `scripts/check_sync.py` 必需目标，覆盖双后端逐行一致（ASan/LSan）、堆序/稳定性模型、增长与高字节零、最大容量满队列、无效/伪造/损坏头部字节不变、比较器/缺失 `(inst ...)`/消费后读取/效果负例、`.anh` 模板往返与 `anh --check` 变更检测/缺失模板/篡改 `.anh`、`emit-llvm` 确定性与 `anl_mono_` 实例符号；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py` 描述（53→54 并列出 `std.gpq`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8、`docs/GENERIC_CONTAINERS.md` §2、`scripts/check_sync.py`、`Makefile`、CI 与 README 模块计数。
- 阶段 12(f2b2) 其余 `std.gpq` 实现 B 已扩展 `std.gpq`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数保持 54，不改变实现 A 公开签名/语义与既有测试断言）：在 `anlang/lib/std/gpq.anl` 追加线性结构体 `GPQPop<T>`/`GPQPeek<T>`（字段 `queue (GPQ T)`、`value T`）与导出 `pop`/`peek_or`/`clear`（均声明 `(effects alloc)`，按 §6.3 通过 `(get v ...)` 与 `drop v` 恰好消费队列与 `fallback`，不 `drop`/`cast`/`const` 比较器）；`pop` 校验 `valid<T>` 与 `len`/`cap`/`stride`/`flags` 字段一致，空/无效/不一致返回输入队列原样与 `value = fallback` 且不调用 `cmp`、不读写槽位，非空读取根值后令 `m = len - 1`：`m == 0` 仅写头部 `len = 0` 不触碰槽位，`m > 0` 读取末尾记录并以 `before` 选较小孩子（存在右孩子时用 `before(rv2, rs2, lv2, ls2)` 比较）下滤写回槽位 `i` 与头部 `len = m`（容量与 `seq` 不变），相等键按 `before` 的插入序号规则保持稳定 FIFO；`peek_or` 校验同 `pop`，非空只读槽位 0 根值并原样返回输入队列字段且成功路径丢弃 `fallback`，空/无效/不一致返回 `fallback`，全程不调用 `cmp`、不写头部/缓冲；`clear` 校验同 `pop`，成功写头部 `seq = 0` 与 `len = 0` 并保留 `cap`/`stride`/`flags` 与全部槽位字节（写失败尝试恢复旧 `seq`），无效/不一致/写失败原样返回输入且不写缓冲；扩展 `tests/gpq_smoke.py`（保留既有全部断言与输出行末尾 `gpq smoke ok`）覆盖空/单元素 u8/u32/u64、`peek_or`/`pop` 前后字节不变与 `len`/`capacity`/`len_h`/`capacity_h`、相等键插入序 FIFO（最小/最大比较器、u8/u32/u64）、确定性 push/pop/peek_or/clear 序列对 Python `heapq` 参考模型（键 `(key, seq)`）、`clear` 重置 `len`/`seq` 与重新从 0 计数、最大容量满队列 pop/peek_or/clear、字段不一致与无效/伪造/损坏头部（含 u16 哨兵）pop/peek_or/clear 返回原队列/`fallback` 且头部与全部槽位逐字节不变、固定种子 `0x67707101` 伪随机操作 fuzz 与随机伪造/损坏头部 fuzz（对照 `heapq` 模型逐步比对）、跨模块 `.anh` 模板往返与 `(fnref (inst cmp u64))` 消费 `(inst pop u64)`/`(inst peek_or u64)`、`emit-llvm` 确定性与 `pop`/`peek_or`/`clear` 的 `anl_mono_` 符号、以及错误 `fallback` 类型/消费后读取 `E_INIT_READ`/省略 `(inst ...)`/纯调用者 `E_EFFECT_MISMATCH` 负例；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERIC_CONTAINERS.md` §2 与本节；不实现迭代器/回调/借用访问器或其他容器。
- 阶段 12(f2b2) 其余 `std.gpq` 实现 C 已完成测试与文档加固（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 54，`anlang/lib/std/gpq.anl` 公开签名与 A/B 行为不变）：扩展 `tests/gpq_smoke.py`（保留全部既有断言与末尾 `gpq smoke ok`）新增泛型库模块（`push_u64`/`pop_u64`/`peek_u64`/`clear_u64` 包装与 `qop_generic<T>` 模板调用 `(inst push T)`/`(inst pop T)`/`(inst peek_or T)`/`(inst clear T)`）的 `.anh` 模板往返与 `anh --check` 模板体/签名/导入 `std.gpq` 的 `pop` 模板变更检测，删除 `.anh` 中 `std__gpq__push` 模板条目报 `E_TYPE_INVALID [INTERFACE]`（`missing from interface`），通过已校验 `.anh` 的第二模块以 `(inst ...)` 与跨模块 `(fnref (inst cmp u64))` 消费，篡改 `.anh` 后 `build` 报 `interface mismatch` 且不留下可执行文件/`.anlcache`/`.anlinstcache`，并检查消费程序 `emit-llvm` 两次输出 SHA-256 一致、含 `anl_mono_` 的 `push`/`pop`/`peek_or`/`before` 实例符号且不泄漏模板、解释器与原生（ASan/LSan）stdout 逐行一致且无 sanitizer 报告；新增 `seq` 饱和测试（伪造合法头部 `seq = u64::MAX` 与 `u64::MAX - 1`，`push` 写入记录序号并保持头部 `seq` 饱和，相等键按 Python 堆参考模型记录确定性次序退化）以及填充槽位队列的损坏头部与固定种子 `0x67707102` 伪造/损坏头部 fuzz（覆盖全部公开 API 除 `new` 外及 `u16` 哨兵，断言返回哨兵/原值且头部与全部槽位逐字节不变）；扩展 `pop`/`peek_or`/`clear` 负例覆盖纯调用者 `E_EFFECT_MISMATCH`（连同既有错误 `fallback` 类型、消费后读取、缺失 `(inst ...)`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERIC_CONTAINERS.md` §2 与本节/§8。

- 阶段 12(f2b2) 其余 `std.gmap` 实现 A 已新增 `std.gmap` 模块（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数由 54 变为 55）：新增 `anlang/lib/std/gmap.anl`，提供任意步长 1/4/8 的 Copy 标量键 `K` 与值 `V`（`u8`/`u32`/`u64`）的开放寻址映射 `GMap<K, V>`（字段 `buf i64`/`len u64`/`cap u64`/`kstride u32`/`vstride u32`/`flags u32`）与 `GMapPut<K, V>`（字段 `map (GMap K V)`/`ok bool`/`had bool`/`old V`），均为非 Copy 线性结构体；64 字节头部（`magic u64@0 = 7452720092032270337`/`cap@8`/`len@16`/`tombs@24`/`kstride u32@32`/`vstride u32@36`/`flags u32@40`/`pad u32@44`/`reserved0@48`/`reserved1@56`）与 32 字节槽位（`state u32@0` 0 空/1 存活/2 墓碑、键低 `kstride` 字节@8、值低 `vstride` 字节@16、保留@24），初始容量 8、最大容量 1048576、容量为 2 的幂、总长度 `64 + cap * 32`；显式纯函数值 `hash (fn (params K) (ret u64) (effects))` 与 `eq (fn (params K K) (ret bool) (effects))`，`mix64` 位混合与 `probe_start(hv, cap) = mix64(hv) & (cap - 1)`、有界线性探测（最多 `cap` 步，记录首个墓碑、`state 0` 停止、未知状态跳过不调用 `eq`）；实现 A 导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`get_or`/`get_or_h`/`put`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported_k`/`supported_v`/`mix64`/`probe_start`/`valid_header`/`valid`/`load_key`/`store_key`/`load_val`/`store_val`/`invalid`（内部探测/槽写入辅助 `find_slot`/`find_insert_slot`/`store_slot` 为 `(private)`），规格见 [GENERIC_MAP.md](GENERIC_MAP.md) §3–§6/§9/§10；`put` 在固定容量下覆盖已有键不做负载检查，新键在 `(len + tombs) * 10 >= cap * 7` 或探测无可用槽时失败返回 `ok=false`、`had=false`、`old=zero<V>` 且缓冲逐字节不变；不支持步长（如 `u16`）返回全零哨兵，无效/伪造/损坏头部与字段快照不一致返回 `0`/`false`/`fallback`/原输入语义且不调用 `hash`/`eq`、头部与全部槽位逐字节不变；不实现 `GMapRemove<K, V>`、`remove`/`clear`/`rehash`/增长/墓碑压缩（留待实现 B）、迭代器/回调/借用访问器或其他容器；新增 `tests/gmap_smoke.py`、`make gmap-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 9 种 `u8`/`u32`/`u64` 键值组合、空映射、`*_h` 非消费查询、`GMapPut` 字段、弱哈希碰撞链与 70% 满容量失败字节不变、重复键覆盖、未知状态/墓碑跳过与复用、全部无效/伪造/损坏头部与字段不匹配逐字节不变、`u16` 哨兵、双后端逐行一致（ASan/LSan）、负例诊断、`.anh` 模板与跨模块 `(fnref (inst ...))` 消费、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（54→55 并列出 `std.gmap`）、`.claude/skills/anlang/SKILL.md`、`README.md`/`README.zh-CN.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8、`docs/GENERIC_CONTAINERS.md` §2、`scripts/check_sync.py`、`Makefile`、CI 与 `docs/GENERIC_MAP.md` §9。
- 阶段 12(f2b2) 其余 `std.gmap` 实现 B 已扩展 `std.gmap`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数保持 55，不改变实现 A 公开签名/语义与既有测试断言）：在 `anlang/lib/std/gmap.anl` 追加线性结构体 `GMapRemove<K, V>`（`map (GMap K V)`/`ok bool`/`had bool`/`old V`）与 `remove`/`clear`/`rehash` 及内部 `rehash_buf`，将 `put` 的负载检查前置为 §5.1 步骤 1（`(len + tombs) * 10 >= cap * 7` 时存活达 70% 则容量翻倍、`cap == max_cap` 直接失败且缓冲逐字节不变，否则同容量重排压缩墓碑并清零 `tombs`），实现 70% 负载增长、墓碑复用递减、无可用槽防御失败、`remove` 置墓碑不缩容、`clear` 以 `set_len(0)`/`set_len(total)` 清零全部槽位保留 `magic`/`cap`/步长/`flags`、公开 `rehash` 校验 `new_cap ∈ [8, 1048576]` 为 2 的幂且 `>= len` 且不调用 `eq`、失败/非法参数原样返回输入且旧缓冲逐字节不变；扩展 `tests/gmap_smoke.py`（保留既有断言，仅按 §5.1 更新两处固定容量溢出期望为增长语义）覆盖 `remove`/`clear`/`rehash` 语义与字段/无效/字段不匹配路径、碰撞链删除后查询、墓碑同容量压缩与复用、`cap=8→16→32` 增长阈值与九种 `u8`/`u32`/`u64` 键值组合经增长保持、`rehash` 非法参数与伪造 10 活槽回滚、最大容量 70% 满失败与 `remove`-后-`put` 同容量压缩（32 MiB 伪造缓冲断言后立即释放）、固定种子 `0x676d6170` 操作序列对照 Python `dict` 参考模型（含 `ok`/`had`/`old`/`len`/`capacity`/`tombs`）逐行比对、固定种子 `0x676d6171` 伪造/损坏头部 fuzz 与 `u16` 哨兵（全部 API 返回哨兵/原输入且缓冲逐字节不变）及 `GMapRemove` 移动后读取 `E_INIT_READ` 负例，双后端逐行一致（最大容量重排扫描因解释器固定步数预算仅在原生 ASan/LSan 后端执行）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）及 `docs/GENERIC_MAP.md` §9 状态。
- 阶段 12(f2b2) 其余 `std.gmap` 实现 C 已完成测试与文档加固（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 55，`anlang/lib/std/gmap.anl` 未改动且公开签名与 A/B 行为不变）：扩展 `tests/gmap_smoke.py`（保留既有全部断言与末尾 `gmap smoke ok`）补齐 `.anh` 模板条目断言（含 `GMapRemove`/`remove`/`clear`/`rehash`，且私有 `rehash_buf` 不作为公开模板输出）、库自身 `map_get` 模板体与签名变更及导入 `std.gmap` 的 `rehash` 模板体变更的 `anh --check` 差异检测（一致路径保持 `anh check ok`）、删除 `.anh` 中 `std__gmap__put` 模板条目触发 `E_TYPE_INVALID [INTERFACE]`（`missing from interface`）并由消费方 `build` 确认 `interface mismatch`、篡改 `.anh` 中 `rehash` 参数类型后消费方在干净目录 `build` 报 `interface mismatch` 且不留下输出可执行文件/`.anlcache`/`.anlinstcache`、跨模块消费方经 `(inst ...)` 与跨模块 `(fnref (inst hash_any u64))`/`(fnref (inst eq_any u64))` 覆盖 `put`/`remove`/`clear`/`rehash` 并保持解释器与原生（ASan/LSan）stdout 逐行一致、消费方 `emit-llvm` 两次输出 SHA-256 一致且含 `remove`/`clear`/`rehash`/`contains_h`/`get_or_h` 等 `anl_mono_` 实例符号且不泄漏模板；扩展 §7 负例探针：`(fn (type-params (K)) ...)` 函数类型拒绝、`(GMap Nope u64)` 未知类型 `E_UNKNOWN_NAME`、活跃 `Vec` 元素借用贷款期间经别名 `i64` 句柄调用 `contains_h` 触发 `E_LOAN_CONFLICT [V5]`（`cannot mutate alias handle while a borrowed element reference is live`）以及纯调用者 `remove`/`clear`/`rehash` 的 `E_EFFECT_MISMATCH`，并核对 `make gmap-test` 运行时预算（实测约 33 秒，低于 §8 的 120 秒上限）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERIC_CONTAINERS.md` §2 与本节/§8。
- 阶段 12(f2b2) 其余 `std.gmap` 实现 D 已完成纯回调 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 55，不改变既有公开签名与 A/B/C 行为）：在 `anlang/lib/std/gmap.anl` 追加模板 `each<K, V>(v (GMap K V), f (fn (params K V) (ret unit) (effects))) -> unit` 与 `fold<K, V, A>(v (GMap K V), init A, f (fn (params A K V) (ret A) (effects))) -> A`；先经 `valid<K, V>` 与 `len`/`cap`/`kstride`/`vstride`/`flags` 字段一致性校验，有效时按槽位索引升序对 `state == 1` 存活条目调用纯回调并在遍历后释放 `bytes` 句柄恰好一次；有效空映射不调用回调且 `fold` 返回 `init`；无效、伪造、损坏头部、字段不匹配或 `u16` 哨兵不调用回调、不读取槽位、不释放句柄（`fold` 返回 `init`）且缓冲逐字节不变；新增 `tests/gmap_each_smoke.py`、`make gmap-each-test`（同时运行 `tests/gset_each_smoke.py`）、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖空/单元素/`u8`·`u32`·`u64`/墓碑/扩容/同容量墓碑压缩/回绕布局的 Python 参考模型对照、`each` 回调调用序列、回调重入与效果/类型/消费后读取负例、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号、双后端（ASan/LSan）逐行一致（raw 标记 `GMAP_EACH_OK`）；同步两份 `STDLIB.md`、`docs/GENERIC_MAP.md`、`docs/GENERIC_SET.md`、`docs/AI_TOOLING.md`、`CHANGELOG.md`、`Makefile`、CI 与 `scripts/check_sync.py`。
- 阶段 12(f2b2) 其余 `std.gset<K>` 设计草案已完成（纯文档，模块计数保持 55，无代码/测试/子模块改动）：在 [GENERIC_SET.md](GENERIC_SET.md) 冻结泛型哈希集合 `std.gset<K>` 的规格：任意步长 1/4/8 的 Copy 标量键 `K` + 沿用 [GENERIC_MAP.md](GENERIC_MAP.md) §4 的显式纯哈希/相等函数值 `hash (fn (params K) (ret u64) (effects))`、`eq (fn (params K K) (ret bool) (effects))`；独立开放寻址布局（不包装 `GMap<K, u8>`）：`GSet<K>`/`GSetInsert<K>`/`GSetRemove<K>` 线性结构体、48 字节头部（`magic u64@0 = 7454413357118914561`/`cap@8`/`len@16`/`tombs@24`/`stride u32@32`/`flags u32@36`/`reserved u64@40`）、16 字节槽位（`state u32@0`/`key` 低 `stride` 字节@8）、初始容量 8/最大 1048576/2 的幂容量、`valid_header`/`valid<K>` 只读校验、`mix64`/`probe_start` 与有界线性探测、`new`/`len_h`/`capacity_h`/`len`/`capacity`/`insert`/`contains`/`contains_h`/`remove`/`clear`/`rehash`/`free`、70% 负载扩容/同容量墓碑压缩、失败哨兵与所有权/效果规则、诊断复用、测试验收、阶段 A/B/C 拆分、同步清单与风险；不实现代码、不新增模块或触碰 `docs/STDLIB.md`/`anlang` 子模块。
- 阶段 12(f2b2) 其余 `std.gset<K>` 实现 A 已新增 `std.gset` 模块（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数由 55 变为 56）：新增 `anlang/lib/std/gset.anl`，提供任意步长 1/4/8 的 Copy 标量键 `K`（`u8`/`u32`/`u64`）的开放寻址集合 `GSet<K>`/`GSetInsert<K>`（线性结构体）、48 字节头部（魔数 `7454413357118914561`）与 16 字节槽位、初始容量 8/最大 1048576、`mix64`/`probe_start`/有界线性探测、显式纯 `hash`/`eq` 函数值、只读 `valid_header`/`valid<K>` 与步长 1/4/8 键读写（规格见 [GENERIC_SET.md](GENERIC_SET.md) §3–§6/§8–§10）；导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`insert`/`free` 与 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported`/`mix64`/`probe_start`/`valid_header`/`valid`/`load_key`/`store_key`/`invalid`；`insert` 固定容量下已有键返回 `ok=true, inserted=false` 不写入，新键在 `(len + tombs) * 10 >= cap * 7` 或无可用槽时返回 `ok=false, inserted=false` 且缓冲逐字节不变，不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩与 `GSetRemove<K>`；新增 `tests/gset_smoke.py`、`make gset-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 u8/u32/u64 键步长、碰撞链、幂等插入、无效/伪造/损坏头部与字段不匹配字节不变、`u16` 哨兵、负例、双后端 parity、`.anh`/跨模块与 `emit-llvm` 确定性；同步文档、MCP、技能、README、`Makefile`、CI 与 §8
- 阶段 12(f2b2) 其余 `std.gset<K>` 实现 B 已扩展 `std.gset`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数保持 56，不改变实现 A 公开签名/语义）：在 `anlang/lib/std/gset.anl` 追加线性结构体 `GSetRemove<K>`（`set (GSet K)`/`ok bool`/`removed bool`）与 `remove`/`clear`/`rehash` 及内部 `rehash_buf`，将 `insert` 的负载检查前置为 §5.1 步骤 1（`(len + tombs) * 10 >= cap * 7` 时存活达 70% 则容量翻倍、`cap == max_cap` 直接失败且缓冲逐字节不变，否则同容量重排压缩墓碑并清零 `tombs`），实现墓碑置写、饱和计数、清空保留 `cap`/步长/`flags`/`magic` 与 `rehash` 原子替换/失败回滚且不调用 `eq`（规格见 [GENERIC_SET.md](GENERIC_SET.md) §5.1–§5.3/§6/§9）；扩展 `tests/gset_smoke.py`（保留既有断言并同步原固定容量满块至增长语义，保留末尾 `gset smoke ok`）覆盖 u8/u32/u64 删除命中/缺失与碰撞链、墓碑复用、清空复用与容量保持、增长阈值 8→16→32、墓碑驱动同容量压缩、`rehash` 合法/非法参数与回滚字节不变、`rehash` 不调用 `eq`、最大容量满失败与同容量压缩（原生 ASan/LSan，断言后立即释放 16 MiB 缓冲）、固定种子 `0x67736574` 操作 fuzz 对照 Python `set` 参考模型逐行双后端一致、`GSetRemove` 移动后读取 `E_INIT_READ` 与纯调用者 `remove`/`clear`/`rehash` `E_EFFECT_MISMATCH`；同步 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERIC_CONTAINERS.md`、`docs/AI_TOOLING.md` 与 [GENERIC_SET.md](GENERIC_SET.md) §9
- 阶段 12(f2b2) 其余 `std.gset<K>` 实现 C 已加固 `std.gset`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新 C 原语，模块计数保持 56，不改变 A/B 公开签名/行为与既有断言）：扩展 `tests/gset_smoke.py`（保留既有断言与末尾 `gset smoke ok`），补齐 `.anh` 模板断言（`GSetRemove`/`remove`/`clear`/`rehash` 条目存在且私有辅助不导出）、`anh --check` 检测模板体/签名/依赖模板变更、缺失 `std__gset__*` 模板触发 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无输出/`.anlcache`/`.anlinstcache`、跨模块 `(inst ...)` 与 `(fnref (inst hash_any/eq_any u64))` 覆盖 `insert`/`contains_h`/`remove`/`clear`/`rehash` 的解释器/原生 ASan/LSan parity、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号（含 `remove`/`clear`/`rehash` 且无模板泄漏）、固定种子 `0x67736575` 伪造/损坏头部（含 `u16` 哨兵与 `rehash` 非 2 的幂/越界/`< len` 回滚、trap hash/eq 证明无效路径不调用）fuzz、`(fn (type-params ...))`/`E_UNKNOWN_NAME`/纯调用者 `E_EFFECT_MISMATCH`/消费后 `E_INIT_READ` 与字段提取/`GSet`/`GSetRemove` 声明错误等负例探针；同步 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERIC_CONTAINERS.md`、`docs/AI_TOOLING.md` 与 [GENERIC_SET.md](GENERIC_SET.md) §9。
- 阶段 12(f2b2) 其余 `std.gset<K>` 实现 D 已完成纯回调 API（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 56，不改变既有公开签名与 A/B/C 行为）：在 `anlang/lib/std/gset.anl` 追加模板 `each<K>(v (GSet K), f (fn (params K) (ret unit) (effects))) -> unit` 与 `fold<K, A>(v (GSet K), init A, f (fn (params A K) (ret A) (effects))) -> A`；校验、槽位升序遍历与单次释放规则镜像 `std.gmap`/`std.gdeque` 既有约定，先经 `valid<K>` 与 `len`/`cap`/`stride`/`flags` 字段一致性校验，无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读槽位、不释放句柄且 `fold` 返回 `init`；新增 `tests/gset_each_smoke.py`（由 `make gmap-each-test` 运行，raw 标记 `GSET_EACH_OK`）覆盖枚举布局与 Python 参考模型对照、`each` 回调调用序列、回调重入/效果/类型/消费后读取负例、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` 确定性与 `anl_mono_` 符号、双后端（ASan/LSan）逐行一致，并同步相关文档与门禁。

### 6.3 元素存储所需的最小扩展

现有 `bytes.*` 按 `u32`/`u64` 固定宽度提供 `load_u64_le`/`store_u64_le` 等（`std.vec64` 与 `std.strmap` 依赖这些原语，`anlang/lib/std/vec64.anl:12-44`）。阶段 12(f1) 对 `u8`/`u32`/`u64` 直接按折叠后的 `(sizeof T)` 选择现有 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le`，因此不需要新增 C 原语；下面的泛型按元素原语仍只是后续扩展（例如更多元素宽度或结构体元素）的候选设计。任意的 `T` 需要：

- `(sizeof T)` / `(alignof T)`：已有安全编译期内建（`docs/VALIDATOR.md:199`），在单态化后对具体类型折叠；泛型实例中用于计算字节长度和偏移。
- 泛型按元素安全读写（提案，尚未实现；12(f1) 不需要）：`(bytes.load_elem T h off)` 与 `(bytes.store_elem T h off v)`，语义等价于在当前 `bytes` 安全校验（句柄有效、范围检查、对齐按 `alignof T` 或明确允许未对齐）下按具体类型 `T` 做 Copy 载入或写入；仅作为单态化内建使用，不暴露给未实例化模板的运行时实现。阶段 12(f1) 以 `std.gvec` 内部的 `load_elem<T>`/`store_elem<T>` 模板函数 + 折叠 `(sizeof T)` 分支复用现有按宽度 `bytes.*` 原语实现同一语义，不引入新内建。若后续扩展需要，替代方案是要求 `T` 满足阶段 2 的 trait（如 `ToBytes`/`FromBytes`）并在纯 AnLang 中逐字段序列化，或再评估最小 `bytes.*_elem` 原语。
- 不引入 `unsafe` 暴露给容器用户：`std.gvec` 可在安全子集内实现；若实现需要原始指针，必须封装在 `std.gvec` 内部的 `(safety unsafe)` 辅助函数中，并按 [RAW_MEMORY.md](RAW_MEMORY.md) 的边界审计，不得放宽安全边界。

### 6.4 迁移与弃用策略

- 第一阶段只新增 `std.gvec`，不触碰 `std.vec64`、`std.deque`、`std.pq`、`std.strmap`、`std.bitset`、`std.mem`、`std.mstr` 的既有签名与实现；它们的测试（含 `tests/containers_smoke.py` 与 `tests/strbuf_*.py`）必须保持逐字节输出不变，不修改断言。
- 后续迁移按“新增泛型模块 → 旧模块保留为兼容包装或保持原样 → 文档标注兼容层与弃用计划 → 至少一个稳定版本后再讨论移除”的顺序进行；任何迁移必须给出双后端 parity、基准与行为等价证据。
- 专用容器如 `std.strmap` 的字符串键哈希/arena 段有独立契约，不强行并入通用 `Vec<T>`；通用映射若未来出现（如 `std.gmap`），再单独设计。
- 阶段 12(f1) 已新增 `std.gvec` 模块，并在同一合并请求中更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`mcp/anlang_mcp.py` 描述（46→47）、仓库技能文档（skills 目录）、`docs/AI_TOOLING.md` 测试列表与 README 中的模块计数（46→47）；`scripts/check_sync.py` 从 `lib/std/*.anl` 动态派生模块列表并门禁模块文档覆盖，因此无需硬编码名单，`make sync-test` 输出 47 个标准库模块。
- 阶段 12(f2b1) 已新增 `std.gopt` 模块，并在同一合并请求中更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`mcp/anlang_mcp.py` 描述（48→49 并列出 `std.gopt`）、`docs/AI_TOOLING.md` 测试列表、`Makefile` 的 `gopt-test`、CI 步骤与 README 中的 `make sync-test` 示例输出（49 个标准库模块）；`scripts/check_sync.py` 从 `lib/std/*.anl` 动态派生模块列表并门禁模块文档覆盖，`make sync-test` 输出 49 个标准库模块。
- 阶段 12(f2b2) 第 1 部分已新增 `std.gpair` 模块，并在同一合并请求中更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`mcp/anlang_mcp.py` 描述（49→50 并列出 `std.gpair`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md` 测试列表、`Makefile` 的 `gpair-test`、`scripts/check_sync.py` 必需目标、CI 步骤与 README 中的 `make sync-test` 示例输出（50 个标准库模块）；`make sync-test` 输出 50 个标准库模块。
- 阶段 12(f2b2) 第 2a 部分仅扩展 `std.gvec`（不新增模块），并在同一合并请求中同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md` 测试说明；`make sync-test` 仍输出 50 个标准库模块。
- 阶段 12(f2b2) 第 3 部分已新增 `std.gres` 模块，并在同一合并请求中更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`mcp/anlang_mcp.py` 描述（50→51 并列出 `std.gres`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md` 测试列表、`Makefile` 的 `gres-test`、`scripts/check_sync.py` 必需目标、CI 步骤与 README 中的 `make sync-test` 示例输出（51 个标准库模块）；`make sync-test` 输出 51 个标准库模块。
- 阶段 12(f2b2) 其余实现 A 已新增 `std.gdeque` 模块，并在同一合并请求中更新 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`mcp/anlang_mcp.py` 描述（51→52 并列出 `std.gdeque`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md` 测试列表、`Makefile` 的 `gdeque-test`、`scripts/check_sync.py` 必需目标、CI 步骤与 README 中的 `make sync-test` 示例输出（52 个标准库模块）；`make sync-test` 输出 52 个标准库模块。
- 阶段 12(f2b2) 其余实现 B 仅扩展 `std.gdeque`（不新增模块，模块计数保持 52），并在同一合并请求中同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md` 测试说明；`make sync-test` 仍输出 52 个标准库模块。
- 阶段 12(f2b2) 其余实现 C 仅扩展 `std.gdeque` 的只读迭代器 API（不新增模块，模块计数保持 52），并在同一合并请求中同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md` 测试说明；`make sync-test` 仍输出 52 个标准库模块。
- 阶段 12(f2b2) 其余部分实现 D（12(f2b2)-4f）仅追加 `std.gdeque` 的纯回调 `each<T>`/`fold<T, U>`（不新增模块，模块计数保持 53），并在同一合并请求中同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`docs/GENERICS.md` §6.2/§8、`docs/GENERIC_CONTAINERS.md` 与 `docs/AI_TOOLING.md` 测试说明；`make sync-test` 仍输出 53 个标准库模块。

### 6.5 不得改变的内容

- `tests/strbuf_*.py` 及现有容器/字符串测试的期望输出与覆盖范围；
- `std.vec64`、`std.deque`、`std.pq`、`std.strmap`、`std.bitset`、`std.mem`、`std.mstr` 的公开名称、参数顺序、错误/哨兵语义与效果声明；
- 原有 46 个模块的公开名称、参数顺序、错误/哨兵语义与效果声明保持不变；阶段 12(f1) 仅新增 `std.gvec`（总数 47），阶段 12(f2b1) 仅新增 `std.gopt`（总数 49），阶段 12(f2b2) 第 1 部分仅新增 `std.gpair`，模块总数由 49 变为 50；阶段 12(f2b2) 第 2a 部分仅追加 `std.gvec` 迭代器 API，不改变模块总数（50）；阶段 12(f2b2) 第 3 部分仅新增 `std.gres`，模块总数由 50 变为 51；阶段 12(f2b2) 第 4d 部分仅追加 `std.gvec` 的 `each`/`fold` 纯回调 API，不改变模块总数（51）；阶段 12(f2b2) 其余实现 A 仅新增 `std.gdeque`，模块总数由 51 变为 52；阶段 12(f2b2) 其余实现 B 仅追加 `std.gdeque` 的 `DequePop<T>` 与 `pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`set`/`set_h`/`clear` API，不改变模块总数（52）；阶段 12(f2b2) 其余实现 C 仅追加 `std.gdeque` 的 `DequeIter<T>`/`DequeStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free` 只读迭代器 API，不改变模块总数（52）（回调与借用/引用访问器仍待后续阶段）。阶段 12(f2b2) 其余部分实现 D（12(f2b2)-4f）仅追加 `std.gdeque` 的纯回调 `each`/`fold` API，不改变模块总数（保持 53）。
- 阶段 12(f2b2) 其余 `std.gstrmap` 实现 A 已新增 `std.gstrmap` 模块（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`），模块总数由 52 变为 53；`remove`/`clear` 与 `rehash`/增长/墓碑压缩留待实现 B，不改变模块总数（保持 53）。
- 阶段 12(f2b2) 其余 `std.gstrmap` 实现 B 仅扩展 `std.gstrmap` 的删除/清空/重排/增长与墓碑压缩语义（不新增模块，模块总数保持 53），并在同一合并请求中同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（保持 `diff -q` 一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/GENERIC_CONTAINERS.md` §2；`make sync-test` 仍输出 53 个标准库模块。

## 7. 错误与诊断

本节所有代码均取自现有诊断枚举（`include/anlangc/diag.h:6-42`，名称函数 `src/diag/diag.c:52-123`），v1 不新增诊断码；若后续认为需要更细的泛型专用码，必须同步头文件、诊断表、文档与 MCP/技能门禁。诊断必须绑定源位置（`.anl` 行映射保留）、模板位置与实例化链，且排序确定。

| 类别 | 触发情形 | 现有代码 | 示例消息形态 |
|---|---|---|---|
| 语法/形式不支持 | 空的或重复的 `type-params`；`type-params` 位置错误；顶层 `where` 保留语法；阶段 2 未支持扩展 | `E_UNSUPPORTED`（解析层无法识别的新形式/顶层 where）、`E_DUPLICATE_NAME`（重复类型参数/trait/方法名）、`E_TYPE_INVALID`（非法类型参数名/位置/impl 目标） | `where clauses are not supported in this version`；`duplicate type parameter T`；`bounds clause must list (TRAIT TYPE) obligations` |
| 名字未绑定 | 类型位置引用未声明的类型或类型参数；`(inst UNKNOWN ...)` | `E_UNKNOWN_NAME` | `unknown type Nope in type (Box Nope)` |
| 元数/种类不匹配 | 泛型类型实参个数不符；模式匹配/字段访问引用不存在的类型；无参数类型被写成 `(Point)`；对非泛型函数使用 `(inst F T)`；对泛型函数省略 `(inst ...)` | `E_TYPE_MISMATCH`（参数个数与参数类型层级）或 `E_TYPE_INVALID`（非类型构造器/非法应用位置） | `type Box expects 1 type argument, got 2`；`function map has type parameters; use (call (inst map T...) ...)` |
| 未绑定/自由类型变量 | 实例请求替换后仍含类型参数；公开模板缺失 | `E_TYPE_INVALID` | `type argument contains unbound type parameter U`；`generic template for module.pair.pair_swap<u64,i32> is missing from interface` |
| 推断歧义 | v1 不提供隐式推断，因此不存在歧义诊断；若未来引入推断，歧义必须报错而非静默选择 | `E_TYPE_MISMATCH`（未来路径；v1 显式形式不会触发） | 未来：`cannot infer type argument T for map; write (inst map TYPE)` |
| 实例化不终止/超预算 | 递归实例化未使实参结构严格减小；深度或实例数超过 §4.5 常量 | `E_TYPE_INVALID`（无限递归检测）、`E_UNSUPPORTED`（预算超限） | `infinite generic instantiation: f<u64> -> f<(Box u64)> -> ...`；`generic instantiation depth limit (32) exceeded` |
| 实例类型/效果/所有权错误 | 实例化后 `T` 不支持模板体操作、效果并集不足、移动/借用/区域逃逸等 | 沿用现有检查码：`E_TYPE_MISMATCH`、`E_TYPE_INVALID`、`E_EFFECT_MISMATCH`、`E_REGION_ESCAPE`、`E_LOAN_*`、`E_INIT_READ`、`E_PARTIAL_MOVE`、`E_UNSAFE_CONTEXT`、`E_REGION_*`、`E_CONTROL_FLOW` 等 | `in instance pair_swap<u64,i32> (from example.pair:12): ...` 后接原有具体检查诊断 |
| FFI/函数值边界 | 泛型 `(export c)`；泛型函数取 `fnref`；泛型类型用于 C ABI 位置 | `E_TYPE_INVALID` / `E_FFI_ABI` / `E_FFI_EFFECT`（沿用现有 FFI 诊断） | `generic function map cannot be exported with (export c)`；`generic function cannot be used as a function value` |
| 模板缺失/接口不一致 | `.anh` 缺少公开模板、模板规范化不一致或损坏 | `E_TYPE_INVALID`（缺失模板）、既有接口校验诊断路径（构建前 `interface mismatch`/`interface check failed`） | `interface mismatch: path (template pair_swap differs)` |
| 共享载荷/布局约束 | 实例化 `shared T` 含原始指针；`repr c` 实例布局非法或 `sizeof` 作用于无布局类型 | `E_TYPE_INVALID` / `E_FFI_ABI` | `shared payload type (Box (ptr u8)) is not shareable`；`sizeof requires a sized type` |
| trait 约束（阶段 2 已实现） | 义务无匹配 impl、重复 impl、孤儿实现、方法缺失/签名或效果不一致 | `E_TRAIT_BOUND`、`E_IMPL_CONFLICT`、`E_ORPHAN_IMPL`、`E_TRAIT_METHOD`、`E_EFFECT_MISMATCH` | `no impl of trait Eq for type u64`；`conflicting impl of trait Eq for type u64 (also declared earlier)`；`method eq has incompatible signature` |

诊断质量要求：

- 实例化错误必须同时显示模板声明位置与触发实例化的调用链（最多若干层，按源码顺序），帮助定位“哪个类型实参加入后失败”；重复实例只检查一次，但诊断在首次触发请求处报告并列出后续引用位置。
- 模板结构检查的错误不得延迟到实例化才暴露明显的语法/元数问题；反之，依赖 `T` 的操作/所有权性质不得在结构检查阶段武断拒绝。
- 所有消息为稳定英文标识与人类可读描述组合，符合现有诊断格式（`--json` 时包含 code/rule/file/line/column/message，见 [ANL_FORMAT.md](ANL_FORMAT.md) 第 0 节）。

## 8. 实现阶段拆分

每个阶段都遵循同一约束：**解释器与原生后端路径都要说明并验证**（单个阶段如暂未涉及某后端，必须明确写出该后端当前行为与后续阶段的对齐点）；**不得削弱、删除或放宽任何既有测试与检查**；**尽可能使用纯 AnLang 与既有编译器机制，仅在不可避免处修改 C/编译器代码**，并在阶段交付说明中列出不可避免的 C 改动理由。

| 阶段 | 交付物 | 约束与边界 | 验收命令 |
|---|---|---|---|
| 12(a) | 本文档 `docs/GENERICS.md`：现状、语法、语义、流水线、接口/缓存、诊断、标准库策略、阶段 12(a..f) 与风险 | 不修改任何 `.c`/`.h`、`.anl`、测试、`docs/STDLIB.md`、Makefile、CI、MCP；可仅在 `docs/COMPILER.md` 追加一行指向本文的链接；说明双后端路径（本阶段无实现，解释器与原生均保持现状并依赖同一 Core 管线）；不削弱既有测试；纯 AnLang/零代码改动 | `wc -l docs/GENERICS.md`；链接检查脚本无缺失；`make -j4`；`make test`；`make consistency-test`；`make sync-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`git status --short` 与 `git -C anlang status --short` |
| 12(b) | 语法与结构检查：扩展 `src/text/parser.c` 解析 `(type-params ...)`、泛型 `type` 声明、类型应用 `(Ctor T...)`、`(call (inst NAME T...) ...)`，保留 trait 语法并明确拒绝；新增模板结构检查（重复/未绑定类型变量、元数、非法位置、`export c` 互斥、保留前缀冲突）；新增负例测试（语法/元数/未绑定/保留 trait 等）并确认解释器与原生路径仍只接受非泛型程序（两者均不产生泛型实例，现有行为一致） | 不可自行放宽既有检查与测试；尽量只做解析/结构层最小 C 改动，不做标准库泛型实现；双后端路径说明：本阶段不改变执行，二者均拒绝未实现的泛型执行并按现有诊断输出；纯 AnLang 部分为零，C 改动限于解析与结构检查不可避免部分 | `make -j4`；`make test`；`make generics-syntax-test`（`tests/generics_syntax_smoke.py`）；`make consistency-test`；`make sync-test`；`make sanitize`（已实现） |
| 12(c) | 前端单态化与检查：实现模板提取、显式实例化闭包、闭合性/终止性/预算检查、确定性符号命名与类型/函数实例生成；实例类型/效果/所有权检查按现有规则在具体 Core 上运行（解释器路径先跑通，`anlangc check/run` 能检查并解释执行泛型示例；原生路径明确在 12(e) 接入，但本阶段要保证 Core 形态可直接供 LLVM 后端和解释器共用并对既有非泛型原生路径无影响）；新增正反例测试覆盖终止性、预算、效果与借用错误 | 不削弱既有检查；纯 AnLang 优先，C 改动仅限于前端单态化与必要诊断；解释器与原生路径说明：解释器消费同一具体 Core，原生在 12(e) 打开前拒绝/不生成泛型实例并保持原有非泛型行为；不改变 stdlib 模块计数 | `make -j4`；`make test`；`make sanitize`；`python3 tests/generics_check.py`（计划新增）；`python3 tests/generics_run.py`（计划新增，解释器）；`make consistency-test`；`make sync-test` |
| 12(d) | 解释器完整语义：覆盖泛型函数/类型的值构造、模式匹配、借用/区域实例化、`sizeof`/`alignof` 折叠、`Option<T>`/`Pair<T,U>` 等示例的解释执行；与 12(c) 的检查输出一致；新增双后端对照用例的“解释器侧预期”并准备与 12(e) 原生输出逐行比较 | 不改变解释器语义特例来绕过检查；不新增仅解释器支持的语言特性；纯 AnLang 示例优先，C 改动仅限解释器所需的通用实例信息读取；双后端路径说明：解释器为现有 `src/eval/eval.c:9094`/`9285` 对具体 Core 的执行（不感知泛型语法），原生路径在 12(e) 前保持非泛型语义不变；不削弱既有测试 | `make -j4`；`make test`；`python3 tests/generics_run.py`；`make generics-interp-test`；`make sanitize`；`make consistency-test`；`make sync-test` |
| 12(e1)（已完成） | LLVM 原生实例代码生成 + 双后端 parity：`check_program_impl` 暴露单态化后的具体 Core（`anl_checked_program_module`）；`build`/`emit-llvm`/`native-run`/`ffi-emit-llvm` 移除泛型拒绝并消费具体模块；LLVM 后端支持泛型实例中的引用/临时值传播；新增 `tests/generics_parity.py`（解释器/原生逐行 stdout 对比、emit-llvm 确定性、非泛型 hello 回归与泛型检查负例） | 不实现 `.anh` 模板持久化、增量 `.anlcache` 键变更与调试实例 DWARF 行映射（留待 12(e2)/12(e3)）；不削弱既有检查与测试；非泛型 LLVM 输出逐字节不变；C 改动仅限具体模块传递与后端必要的引用元数据修复 | `make -j4`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make test`；`make debug-test`；`make anh-test`；`make sanitize`；`make consistency-test`；`make sync-test` |
| 12(e2a)（已完成） | `.anh` 模板持久化与跨模块泛型使用：公开泛型类型/函数模板写入确定性 `(templates ...)` 段（签名+规范化 Core 模板体），非泛型 `.anh` 逐字节不变，私有泛型排除；`anh --check` 与构建前接口校验比较模板体/类型参数/签名并拒绝旧格式缺失模板（显式 `E_TYPE_INVALID` 诊断）；修复导入重写器对泛型声明、裸类型应用、`(inst M.f T...)` 与模块限定/选择性导入的支持；新增 `tests/generics_interface.py`、`make generics-interface-test` 与跨模块 fixture | 不实现按实例 `.anlcache` 缓存键/实例级缓存条目（12(e2b)），不改 DWARF 实例行映射（12(e3)）；不改变非泛型 `.anh` 与 `.anlcache` 兼容路径；不新增标准库泛型容器；不削弱既有测试与安全边界 | `make anh-test`；`make generics-interface-test`；`make generics-parity-test`；`make debug-test`；`make test`；`make sanitize`；`make consistency-test`；`make sync-test` |
| 12(e2b)（已完成） | 按实例增量缓存键与实例级缓存条目：原生构建为每个具化函数/类型实例计算确定性 64 位十六进制 SHA-256 键（格式标识、版本、debug/release、目标 ABI/`--cpu`/`--target` 与 clang 身份、模板规范代码生成哈希、规范化具体类型实参、区域参数形状）；成功构建写出确定性排序的 `<output>.anlinstcache`（非泛型构建不创建）；排序后的 `<symbol> <key>\n` 仅在实例非空时纳入 `.anlcache` 指纹；新增 `tests/generics_instcache.py`、`make generics-instcache-test` 与双模板 fixture | 不实现跨构建复用/跳过代码生成或实例级 IR 缓存；不改变非泛型 `.anlcache` 格式与指纹字节；不改变实例符号命名、诊断或 DWARF 行映射（12(e3)）；不新增标准库泛型容器（12(f)）；不削弱既有测试 | `make generics-instcache-test`；`make incremental-test`；`make generics-parity-test`；`make generics-interface-test`；`make test`；`make debug-test`；`make sanitize`；`make consistency-test`；`make sync-test` |
| 12(e3)（已完成） | 调试构建实例 DWARF 行映射：`anl_checked_instance` 暴露 `module.Name<TypeArgs...>` 可读规范化名；`--debug` 的 `DISubprogram` 以可读名作为 `DW_AT_name` 并用 `linkageName` 保留 `anl_mono_...` 实例符号（`DW_AT_linkage_name`）；实例语句 `DILocation` 与行表回溯到模板源文件/行（同文件、跨模块及 `.anh` 接口构建）；发布构建不含调试信息；新增 `tests/generics_dwarf.py`、`make generics-dwarf-test` 与 DWARF fixtures | 实例符号命名、`.anlinstcache`、`.anlcache` 指纹、诊断、单态化语义与非泛型/发布 DWARF 不变；不新增实例类型 DIE 策略；不削弱既有测试与扩展拒绝调试发布产物的规则 | `make generics-dwarf-test`；`make debug-test`；`make generics-parity-test`；`node editors/vscode/test/extension_smoke.js`；`node editors/vscode/test/dap_smoke.js` |
| 12(f1)（已完成） | 第一个泛型容器 `std.gvec`（`Vec<T>` 核心 API）：新增 `anlang/lib/std/gvec.anl`，字段 `buf i64`/`len u64`/`cap u64`，沿用 `std.vec64` 的 16 字节头部（`cap@0`/`len@8`）与元素区偏移 `16 + idx*sizeof T`；支持 `u8`/`u32`/`u64` 元素（按折叠 `(sizeof T)` 复用现有 `bytes.get_u8/set_u8`、`load_u32_le/store_u32_le`、`load_u64_le/store_u64_le`，无 C 改动/无 `unsafe`/`ptr.*`）；实现 `new`/`len`/`capacity`/`push`/`get_or`/`clear`/`free` 及非消费句柄辅助 `len_h`/`capacity_h`/`get_or_h`（初始容量 4、容量翻倍夹取到 1048576、无效/失败哨兵与 `fallback` 语义、`clear` 保留容量、`free` 释放句柄）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数 46→47）、`mcp/anlang_mcp.py`、技能文档、`docs/AI_TOOLING.md`、README；新增 `tests/gvec_smoke.py`、`make gvec-test` 与 CI 步骤 | 不修改旧容器（`std.vec64`/`std.deque`/`std.pq`/`std.strmap`/`std.bitset`/`std.mem`/`std.mstr`）公开 API 与全部旧测试；不实现 `pop`/`set`/迭代器/借用-ref 元素 API 或其他容器（12(f2)）；不新增 C 原语或修改编译器 C 代码；不削弱任何检查；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gvec_smoke.py`）消费同一单态化具体 Core，逐行输出一致，`emit-llvm` 确定且无模板形式 | `make -j4`；`make gvec-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make vec-test`；`make mstr-test`；`make test`；`make consistency-test`；`make sync-test`（47 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2a)（已完成） | `std.gvec` 值 API 补全：在 `anlang/lib/std/gvec.anl` 新增泛型结果结构 `Pop<T>`（`vec (Vec T)`/`value T`）与 `pop`/`set` 及非消费句柄辅助 `pop_h`/`set_h`；`pop(v, fallback) -> (Pop T)` 对有效非空向量递减头部/Vec 长度（容量不变、不缩容）并用 `load_elem` 读取最后元素，无效/头部字段不一致/空向量/不支持步长时原样返回输入向量且 `value = fallback`；`set(v, idx, x) -> (Vec T)` 在 `idx < len` 时用 `store_elem` 覆盖并原样返回字段，否则不写入原样返回；`pop_h`/`set_h` 仅按同一规则校验头部（不依赖过期 Vec 字段）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数保持 47）与 `docs/GENERICS.md` §6.2/§8；扩展 `tests/gvec_smoke.py`（保留全部既有断言）覆盖双后端 pop/set 语义、空 pop/越界 set 缓冲逐字节不变、容量边界 pop 后 push 复用容量、伪造/无效句柄、`u16` 非支持步长与 `set` 类型误用 `E_TYPE_INVALID` | 不实现迭代器/`each`/回调、借用/引用（`(ref ...)`）元素访问与其他容器（留待 12(f2b)）；不修改既有 `new`/`len`/`capacity`/`push`/`get_or`/`clear`/`free`/`len_h`/`capacity_h`/`get_or_h`/`valid`/`grow`/`load_elem`/`store_elem`/`invalid` 行为；不修改旧容器或测试断言；不新增 C 原语、不修改编译器 C 代码、不使用 `unsafe`/`ptr.*`；不改变 stdlib 模块计数（47）；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gvec_smoke.py`）逐行输出一致 | `make -j4`；`make gvec-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make vec-test`；`make mstr-test`；`make test`；`make consistency-test`；`make sync-test`（47 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b1)（已完成） | 纯 AnLang 泛型 `Option<T>` 模块 `std.gopt`：新增 `anlang/lib/std/gopt.anl`，提供枚举 `Option<T>`（`none`、`some (field value T)`）与 `opt_none`/`opt_some`/`is_some`/`is_none`/`unwrap_or`/`flatten`（全部 `(effects)`，消费选项值并按所有权规则显式 `drop` 被丢弃的载荷或 fallback，`flatten` 接受 `(Option (Option T))` 覆盖嵌套实例化）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数 48→49）、`mcp/anlang_mcp.py`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§6.4/§8、README 模块计数；新增 `tests/gopt_smoke.py`、`make gopt-test` 与 CI 步骤 | 不实现迭代器/`each`/回调、借用/引用（`(ref ...)`）元素访问器、`Pair`、其他容器或 `std.gvec` 新 API（留待 12(f2b2)）；不修改 `std.gvec`/`std.vec64`/其他现有标准库模块或旧测试；不新增 C 原语、不修改编译器 C 代码、不使用 `unsafe`/`ptr.*`；不削弱既有检查与测试；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gopt_smoke.py`）消费同一单态化具体 Core 并逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号 | `make -j4`；`make gopt-test`；`make gvec-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（49 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 1 部分（已完成） | 纯 AnLang 泛型 `Pair<T, U>` 模块 `std.gpair`：新增 `anlang/lib/std/gpair.anl`，提供泛型结构体 `Pair<T, U>`（`first T`、`second U`）与 `pair_make`/`pair_first`/`pair_second`/`pair_swap`（全部 `(effects)`，消费配对值并显式 `drop` 被丢弃字段，`pair_swap` 返回 `(Pair U T)`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数 49→50）、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§6.4/§8、`scripts/check_sync.py` 必需目标与 README 模块计数；新增 `tests/gpair_smoke.py`、`make gpair-test` 与 CI 步骤 | 不实现 `std.gvec` 迭代器/`each`/回调、借用/引用（`(ref ...)`）元素访问器或其他容器（留待 12(f2b2) 其余部分）；不修改 `std.gvec`/`std.gopt`/`std.vec64`/其他现有标准库模块或旧测试；不新增 C 原语、不修改编译器 C 代码、不使用 `unsafe`/`ptr.*`；不削弱既有检查与测试；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gpair_smoke.py`）消费同一单态化具体 Core 并逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gpair-test`；`make gopt-test`；`make gvec-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（50 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 2a 部分（已完成） | `std.gvec` 只读迭代器 API：在 `anlang/lib/std/gvec.anl` 追加泛型结构 `Iter<T>`（`buf i64`/`len u64`/`cap u64`/`idx u64`）与 `IterStep<T>`（`done bool`/`value T`/`iter (Iter T)`）及 `iter`/`iter_next`/`iter_remaining`/`iter_free`（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）；`iter` 消费 `Vec<T>` 经 `valid<T>` 校验后以 `idx = 0` 包装（无效返回全零 `Iter`，不释放句柄）；`iter_next` 校验句柄并在 `idx < len` 时经 `load_elem<T>` 读取 `16 + idx*sizeof T`，返回 `done=false`/元素值与 `idx+1` 的新 `Iter`，无效或耗尽时返回 `done=true`/`fallback` 且原样保留输入迭代器；`iter_remaining` 对有效迭代器且 `idx <= len` 返回 `len - idx` 否则 `0`（只读不修改）；`iter_free` 对有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效/零句柄返回 `false` 且不释放；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数保持 50）、`docs/GENERICS.md` §6.2/§8 与 `docs/AI_TOOLING.md` 测试说明；扩展 `tests/gvec_smoke.py`（保留全部既有断言）覆盖 `u8`/`u32`/`u64` 与空向量完整迭代、顺序/计数/单次 `done=true`/最终剩余 0、无效与零句柄、`iter_free` 单次释放以及 `iter_next` 实例化与缺失 `(inst ...)` 负例（`E_TYPE_INVALID`）；解释器与原生（ASan/LSan）输出逐行一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号 | 不实现 `each`/回调式迭代、借用/引用（`(ref ...)`）元素访问器或其他容器；不修改既有 `std.gvec` API 行为、`std.gopt`/`std.gpair`/`std.vec64`/旧容器或测试断言；不新增模块、C 原语或编译器 C 改动；不使用 `unsafe`/`ptr.*`；不改变模块计数（50） | `make -j4`；`make gvec-test`；`make gpair-test`；`make gopt-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（50 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 3 部分（已完成） | 纯 AnLang 泛型结果模块 `std.gres`：新增 `anlang/lib/std/gres.anl`，提供泛型枚举 `Res<T, E>`（`ok (field value T)`、`err (field error E)`）与 `res_ok`/`res_err`/`is_ok`/`is_err`/`unwrap_or`/`unwrap_err_or`/`res_swap`（全部 `(effects)`，消费结果值并显式 `drop` 被丢弃的载荷或 fallback，`res_swap` 返回 `(Res E T)`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致、模块计数 50→51）、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§6.4/§8、`scripts/check_sync.py` 必需目标与 README 模块计数；新增 `tests/gres_smoke.py`、`make gres-test` 与 CI 步骤 | 不实现 `std.gvec` `each`/回调式迭代、借用/引用（`(ref ...)`）元素访问器或其他容器；不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.vec64`/其他现有标准库模块或旧测试；不新增 C 原语、不修改编译器 C 代码、不使用 `unsafe`/`ptr.*`；不削弱既有检查与测试；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gres_smoke.py`）消费同一单态化具体 Core 并逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gres-test`；`make gpair-test`；`make gopt-test`；`make gvec-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 4a 部分（已完成） | 语言规则与语法/结构检查：放开三处函数类型检查，允许泛型声明内 `(fn ...)` 引用外层 `(type-params ...)` 绑定类型参数（函数类型自身声明 `(type-params ...)` 报 `E_TYPE_INVALID`/`function types cannot declare type parameters`；原始指针与 C ABI 限制不变）；`.anl`/Core `.anlir` 解析、降级与结构检查接受 `(fnref (inst NAME TYPE...))`（元数/非泛型/未知模板诊断沿用既有消息，目标带 `(regions ...)` 或 `(safety unsafe)` 报 `E_UNSUPPORTED`，模板体内可用外层类型参数并拒绝非法位置 `(inst ...)`）；导入重写器对 `fnref (inst M.F T...)` 做最小名字/类型限定而不单态化；新增 `tests/generics_callbacks_syntax.py`、`make generics-callbacks-syntax-test`、CI 步骤与正/负例/跨模块 fixture | 不实现 `(fnref (inst ...))` 的单态化/实例符号/执行（留待 4b），不实现 `each`/`fold`、`std.gvec` API、借用原语与界面/缓存变化；不改变模块计数（51）、既有非泛型行为与 `std.gvec` 导出；4b 需在 `gen_rewrite_type`/`gen_rewrite_op`/实例闭包扫描中把 `fnref (inst ...)` 重写为 `(fnref anl_mono_...)` 并请求实例 | `make -j4`；`make generics-syntax-test`；`make generics-callbacks-syntax-test`；`make generics-check-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make sanitize` |
| 12(f2b2) 第 4b 部分（已完成） | 单态函数值实例化与解释器支持：`gen_rewrite_op` 把 `(fnref (inst NAME ARGS...))` 重写为 `(fnref anl_mono_...)` 并请求/复用函数实例（模板体内外层类型参数替换、具体根函数、嵌套类型实参与 `(Box T)` 等泛型类型应用、跨模块导入模板），`check_fnref` 接受生成实例符号，具体 Core 不泄漏模板形式；解释器 `fnref`/`call.indirect` 与原生 LLVM 路径消费同一具体 Core；`call` 与 `fnref` 请求同一实例时去重且输出确定；新增 `tests/generics_callbacks_interp.py`、`make generics-callbacks-interp-test`、CI 步骤与正/负例/核心/跨模块 fixture 并扩展 `tests/generics_parity.py` | 不实现 4c LLVM 专用 DWARF/`.anh`/缓存字段验证、4d `std.gvec` `each`/`fold`、4e 借用访问器与缓冲原语；不改变模块计数（51）、既有 `fnvalue_smoke.py`/`generics_interp_*.stdout` 期望、非泛型 Core/解释器行为、实例符号命名、错误码/排序；不修改 `anlang/**`、`docs/STDLIB.md`、`mcp/**`、`scripts/**`、README 与 `.claude/**` | `make -j4`；`make generics-syntax-test`；`make generics-callbacks-syntax-test`；`make generics-callbacks-interp-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make fnvalue-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 4c 部分（已完成） | LLVM 后端、DWARF、`.anh` 接口与实例缓存集成验证：新增 `tests/generics_callbacks_backend.py`、`make generics-callbacks-backend-test`、CI 步骤与 `tests/cases/generics_callbacks_backend_inline.anl`/`generics_callbacks_backend_iface.anl` fixture；覆盖原生与解释器逐行一致（含 `Box<T>` 签名 `fnref`）及 ASan/LSan 预加载清洁、`call.indirect` 精确实例签名、取地址时抑制 `alwaysinline`（非取地址实例与普通内联辅助保持）、`emit-llvm` 确定性与共享实例单一定义、`.anh` 函数类型内类型参数与 `(fnref (inst ...))` 模板的写出/校验/变更检测/确定性及非回调 `.anh` 与 hello 哈希不变、`.anlinstcache` 包含 `fnref` 触发实例且排序确定/键稳定/按回调模板体失效与 hello 无清单、调试 DWARF 可读名+`linkageName`+模板行映射与发布无 `.debug_*`；验证显示既有实现无需修改编译器 C 源码 | 不实现 4d `std.gvec` `each`/`fold`、4e 借用访问器与新语言语法；不改变缓存格式版本/键字段、既有模板 `.anh` 字节、非泛型 LLVM IR 字节与模块计数（51）；不削弱既有测试与断言 | `make -j4`；`make generics-callbacks-backend-test`；`make generics-callbacks-interp-test`；`make generics-parity-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make anh-test`；`make debug-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 4d 部分（已完成） | `std.gvec` 纯回调 API：在 `anlang/lib/std/gvec.anl` 追加纯 AnLang 模板 `each<T>(v (Vec T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit` 与 `fold<T, U>(v (Vec T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`（均声明 `(effects alloc)`，零 C 改动、无 `unsafe`/`ptr.*`、不新增模块/模块计数保持 51、不改既有 27 个导出）；有效向量按升序经 `load_elem<T>` 调用纯回调并释放 `bytes` 句柄恰好一次，有效空向量不调用回调（`fold` 返回 `init`）且释放一次，无效向量（零哨兵/头部字段不一致/`buf <= 0`/不支持步长）不调用回调、不读取元素、不释放句柄且 `fold` 返回 `init`，`fallback` 按 `T` 规则消费一次，回调效果精确匹配且带 `io`/`alloc`/`abort`/`task` 被拒绝；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERICS.md` §6.2/§8、`docs/AI_TOOLING.md` 测试说明；新增 `tests/gvec_each_smoke.py`、`make gvec-each-test`、`scripts/check_sync.py` 必需目标与 CI 步骤 | 不实现 4e 借用/引用访问器与 `bytes.borrow_elem.*`、不新增模块、不修改既有 `std.gvec` 导出行为/哨兵，不修改 `std.gopt`/`std.gpair`/`std.gres`/`std.vec64` 或旧容器与既有测试断言，不新增 C 原语或修改编译器 C 源码、不使用 `unsafe`/`ptr.*`；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gvec_each_smoke.py`）逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` `each`/`fold` 实例符号与共享回调实例单定义 | `make -j4`；`make gvec-each-test`；`make gvec-test`；`make generics-callbacks-syntax-test`；`make generics-callbacks-interp-test`；`make generics-callbacks-backend-test`；`make generics-parity-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 4e-1 部分（已完成） | `std.gvec` 借用/引用元素访问器 stage 1：`.anl` 函数签名可选 `(regions r...)`/`(outlives r1 r2)`（解析、导入重写、`.anh`/缓存/DWARF 保留）；`std.gvec` 追加 `get_ref<T>`/`get_mut<T>` 纯 AnLang 模板；最小 Core 原语 `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut` 经解析/前端表面形式/检查/模板单态化/验证器/解释器/LLVM helper 双后端实现；`.anl` `(with-vec-ref V IDX (R) BODY FALLBACK)`/`(with-vec-ref-mut V IDX (R) BODY FALLBACK)` 作用域形式与既有贷款/区域诊断；新增 `tests/generics_borrow_smoke.py`、`make generics-borrow-test`、CI 步骤、`scripts/check_sync.py` 必需目标与 `docs/AI_TOOLING.md`：覆盖 `u8`/`u32`/`u64` 读写与最后元素、直接 `with-borrow`+`get_ref`/`get_mut`+`match` 结果操作、多个共享引用、空/越界/零哨兵/头部字段不一致 `FALLBACK` 且不触碰缓冲、`emit-llvm` 确定性与 `anl_mono_` 实例符号、`.anh` 区域模板与跨模块 `(inst ...)` 消费、`.anlinstcache` 区域形状确定性及 ASan/LSan 双后端逐行一致；负例复用既有 `E_UNKNOWN_NAME`/`E_REGION_ESCAPE`/`E_LOAN_CONFLICT`/`E_LOAN_AFTER_END`/`E_LOAN_END_LIVE_REF`/`E_TYPE_INVALID`/`E_EFFECT_MISMATCH` | 不实现 4e-2 缓冲贷款表与 `i64` 句柄来源/别名追踪、不宣称别名句柄保护、不实现闭包/函数类型区域/其他容器/并发共享缓冲、不改既有 `std.gvec` 导出行为或模块计数（51）、不改 `runtime/**` 与非泛型输出字节；双后端说明：解释器与原生（`anlangc build` + 执行，ASan/LSan）逐行一致 | `make -j4`；`make generics-borrow-test`；`make gvec-test`；`make gvec-each-test`；`make generics-callbacks-syntax-test`；`make generics-callbacks-interp-test`；`make generics-callbacks-backend-test`；`make generics-parity-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-interface-test`；`make generics-instcache-test`；`make generics-dwarf-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 第 4e-2 部分（已完成） | `std.gvec` 缓冲贷款表与 `i64` 句柄来源/别名追踪：验证器为 `bytes.borrow_elem.*` 及 `Vec`/`Iter` 借用登记缓冲贷款，维护流敏感 `FRESH`/`ALIAS(key)`/`UNKNOWN` 句柄来源格并传播经局部/临时复制、字段投影、控制流合并（保守为 `UNKNOWN`）与 `loan.end` 作用域切换；共享贷款下拒绝复制 `buf` 句柄的写入/扩容/截断/释放/`take_string`（`E_LOAN_CONFLICT [V5]`）并允许只读，独占贷款下拒绝写入与别名只读，未知来源写入/释放保守拒绝，独立 `FRESH` 缓冲保持可分配/写/释放；按具体 Core 函数递归写入摘要与保守调用边界处理复制句柄调用 `set_h`/`pop_h`/`set`/`push`/`pop`/`clear`/`free`/`iter`/`each`/`fold` 等，保留只读 `std.gvec` 辅助在共享贷款下可用；仅改 `src/validate/validate.c`，不新增诊断枚举、不改 `std.gvec` 导出/模块计数（51）/运行时/前端/后端；同步 `docs/GENERIC_CALLBACKS.md`、`docs/VALIDATOR.md`、`docs/GENERICS.md`、`docs/CORE_TEXT.md`、`docs/AI_TOOLING.md`；新增 `tests/generics_borrow_alias_smoke.py`、`make generics-borrow-alias-test`、`scripts/check_sync.py` 必需目标与 CI 步骤 | 不改既有 `std.gvec` 导出行为、`tests/generics_borrow_smoke.py`/旧测试断言、模块计数（51）与既有检查强度；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/generics_borrow_alias_smoke.py`）逐行输出一致，`emit-llvm` 确定 | `make -j4`；`make generics-borrow-alias-test`；`make generics-borrow-test`；`make gvec-test`；`make gvec-each-test`；`make generics-parity-test`；`make test`；`make consistency-test`；`make sync-test`（51 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余实现 A（已完成） | 实现 A 新增纯 AnLang 泛型环形双端队列模块 `std.gdeque`（`anlang/lib/std/gdeque.anl`）：`Deque<T>`（`buf i64`/`len u64`/`cap u64`/`head u64`）、24 字节字节头部（`cap@0`/`len@8`/`head@16`，槽位偏移 `24 + slot * (sizeof T)`）、辅助 `max_cap`/`initial_cap`/`header_len`/`supported`/`slot_of`/`elem_offset`/`valid`/`grow_h`/`load_elem`/`store_elem`/`invalid` 与导出 `new`/`len_h`/`capacity_h`/`get_or_h`/`len`/`capacity`/`get_or`/`push_back`/`push_front`/`free`（规格见 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §3/§5；零 C 改动、无 `unsafe`/`ptr.*`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`（模块计数 51→52 并列出 `std.gdeque`）、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`Makefile`（`gdeque-test`）、CI 步骤、`scripts/check_sync.py` 必需目标与 README 模块计数；新增 `tests/gdeque_smoke.py`、`make gdeque-test` 与 CI 步骤 | 不实现 `DequePop<T>`、`pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`set`/`set_h`/`clear`、迭代器、回调或借用/引用访问器（下一阶段 B）；不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.gres`/旧容器公开 API 与既有测试断言；零 C 改动、无 `unsafe`/`ptr.*`、无新原语；不削弱任何检查；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan 下的 `tests/gdeque_smoke.py`）逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gdeque-test`（`gdeque smoke ok`）；`make gvec-test`；`make gres-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余实现 B（已完成） | 在 `anlang/lib/std/gdeque.anl` 追加 `DequePop<T>`（`deque (Deque T)`/`value T`）与 `pop_front`/`pop_back`/`pop_front_h`/`pop_back_h`/`set`/`set_h`/`clear`（规格见 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §3.3/§5；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：`*_h` 辅助仅校验字节头部，值 API 校验 `valid<T>` 与 `cap`/`len`/`head` 字段一致；`pop_*` 空队规范化 `head = 0`、容量不缩容，失败返回输入原值/`fallback` 且不写缓冲；`set`/`set_h` 在 `index < len` 时写入逻辑下标槽位，否则丢弃 `x`/返回 `false`/原输入不变；`clear` 重置 `len = 0`、`head = 0` 并保留容量；扩展 `tests/gdeque_smoke.py`（保留全部既有断言）覆盖 `u8`/`u32`/`u64` 弹出回绕顺序、单元素规范化、容量边界弹出后插入、无效/伪造/损坏头部与头部字段不一致逐字节不变、`u16` 哨兵、`DequePop` 字段提取、`.anh` 模板与 `anl_mono_` 符号、双后端逐行一致（ASan/LSan）及新增负例（`E_TYPE_INVALID`/`E_INIT_READ`）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 与 `docs/GENERICS.md` §6.2/§8 | 不新增模块、不改变模块计数（52）；不实现迭代器、回调或借用/引用访问器（后续阶段）；不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.gres`/旧容器或既有实现 A 导出行为与测试断言；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；不削弱任何检查；双后端说明：解释器与原生（`anlangc build` + 执行，ASan/LSan）逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gdeque-test`（`gdeque smoke ok`）；`make gvec-test`；`make gres-test`；`make generics-parity-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余实现 C（已完成） | 为 `anlang/lib/std/gdeque.anl` 追加只读迭代器 API `DequeIter<T>`/`DequeStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`（规格见 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §5；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）：`iter` 经 `valid<T>` 校验后包装 `buf`/`len`/`cap`/`head` 与 `idx = 0`（无效返回全零哨兵）；`iter_next` 按逻辑下标经 `slot_of`/`elem_offset<T>`/`load_elem<T>` 跨回绕读取并推进 `idx`，无效或耗尽返回 `done = true`/`fallback` 且输入迭代器不变；`iter_remaining` 返回 `len - idx` 或 `0`；`iter_free` 有效释放一次返回 `true`，无效返回 `false` 且不释放；扩展 `tests/gdeque_smoke.py`（保留全部既有断言）覆盖 `u8`/`u32`/`u64` 回绕与 `head` 接近 `cap` 迭代、空队列、剩余计数、单次释放、无效/零/伪造/损坏头部与 `u16` 迭代器句柄逐字节不变、`.anh` 模板与跨模块 `(inst ...)` 消费、`emit-llvm` 确定性与 `anl_mono_` 符号、双后端逐行一致（ASan/LSan）及类型/元数/消费后读取/缺失 `(inst ...)` 负例；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 与 `docs/GENERICS.md` §6.2/§8 | 不新增模块、不改变模块计数（52）；不实现 `each`/`fold` 回调或 `get_ref`/`get_mut`/`with-deque-ref` 借用/引用访问器；不修改 `std.gvec`/`std.gopt`/`std.gpair`/`std.gres`/旧容器或既有实现 A/B 导出行为与测试断言；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；不削弱任何检查；双后端说明：解释器与原生（`anlangc build` + 执行，ASan/LSan）逐行输出一致，`emit-llvm` 确定且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gdeque-test`（`gdeque smoke ok`）；`make gvec-test`；`make gres-test`；`make generics-parity-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余实现 D：`std.gdeque` 纯回调 API（12(f2b2)-4f，已完成） | 在 `anlang/lib/std/gdeque.anl` 追加镜像 `std.gvec` 的纯回调模板 `each<T>(v (Deque T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit` 与 `fold<T, U>(v (Deque T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`（纯 AnLang、`(effects alloc)`、零 C 改动、无 `unsafe`/`ptr.*`）：先经 `valid<T>` 校验 `buf` 且 `Deque` 的 `cap`/`len`/`head` 与头部 `cap@0`/`len@8`/`head@16` 一致；有效队列按逻辑下标升序经 `slot_of`/`elem_offset<T>`/`load_elem<T>` 调用纯回调，遍历后释放 `bytes` 句柄恰好一次；有效空队列不调用回调（`fold` 返回 `init`）并释放一次；无效/字段不一致/损坏头部/`u16` 哨兵不调用回调、不读取元素、不释放句柄（`fold` 原样返回 `init`），`fallback` 消费一次；新增 `tests/gdeque_each_smoke.py`、`make gdeque-each-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 `u8`/`u32`/`u64` `fold` 顺序与取值、混合累加器、泛型回调共享实例、回绕与非零 `head` 队列、`each` 顺序观察、空/无效/字段不一致/损坏头部/伪造头部/`u16` 哨兵、回调签名/效果/返回/元数/`fallback` 类型/缺失 `(inst ...)`/消费后读取负例、`.anh` 模板往返与跨模块消费、`emit-llvm` 确定性与 `anl_mono_` 实例符号、双后端（ASan/LSan）逐行一致；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md` 与 `docs/GENERIC_CONTAINERS.md` | 不新增模块、不改变模块计数（53）；不改既有 `std.gdeque` A/B/C 导出签名/行为与测试断言；不实现借用/引用访问器；不修改 `std.gvec`/`std.gstrmap`/其他容器或既有测试断言；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；不削弱任何检查；双后端说明：解释器（`anlangc run`）与原生（`anlangc build` + 执行，ASan/LSan）逐行输出一致，`emit-llvm` 输出两次 SHA-256 一致且带 `anl_mono_` 实例符号，非泛型 hello 输出不变 | `make -j4`；`make gdeque-each-test`（`gdeque each smoke ok`）；`make gdeque-test`（`gdeque smoke ok`）；`make gvec-each-test`；`make gvec-test`；`make gres-test`；`make generics-syntax-test`；`make generics-check-test`；`make generics-run-test`；`make generics-parity-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 53 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余设计：`std.gstrmap<V>`（设计草案 v0.1，已完成） | 纯设计文档 [GENERIC_STRMAP.md](GENERIC_STRMAP.md)：固定 `string` 键 + 泛型 Copy 标量值 `V`（步长 1/4/8）的 `std.gstrmap<V>` 冻结规格（72 字节头部、1–2 个 `std.mem` arena 槽段、独立键缓冲、本地 FNV-1a/字节比较、步长绑定、仅裸 `i64` 句柄 API、显式 `(inst ...)`、失败哨兵语义、诊断复用、测试验收、阶段拆分、同步清单与风险） | 仅新增设计文档并链接到 [COMPILER.md](COMPILER.md)、本节与 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §2；不新增/修改 `.anl`、C 源码、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 52；不实现 trait/bounds/闭包、`std.gmap`/`std.gset`/`std.gpq`；`anlang` 子模块无改动 | `make -j4`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 52 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；链接检查 |
| 12(f2b2) 其余 `std.gstrmap` 实现 A（已完成） | 实现 A 新增纯 AnLang 泛型字符串键映射模块 `std.gstrmap`（`anlang/lib/std/gstrmap.anl`，模块计数 52→53）：固定 `string` 键 + 泛型 Copy 标量值 `T`（步长 1/4/8 的 `u8`/`u32`/`u64`）、72 字节头部（`magic@0`/`cap@8`/`len@16`/`tombs@24`/`stride@32`/`seg1@40`/`keys@48`/`keylen@56`/`seg2@64`）、1–2 个 `std.mem` arena 槽段（每槽 32 字节，偏移 `32 + local*32`）、独立键缓冲（`append_range` 复制键字节）、本地 FNV-1a 位混合哈希与逐字节比较；导出 `new`/`len`/`capacity`/`contains`/`get_or`/`put`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`seg_slots`/`magic`/`seg_payload`/`supported`/`valid_header`/`valid`/`load_elem`/`store_elem`/`seg_for`/`slot_off`/`hash_of`/`tag_of`/`key_equals` 及探测辅助（规格见 [GENERIC_STRMAP.md](GENERIC_STRMAP.md) §4/§5/§9）；`new` 容量取不小于 `max(cap, 8)` 的最小 2 的幂、最大 1048576、失败返回 0；`stride` 首次成功 `put<T>` 绑定并校验一致，`u16` 等不支持步长返回哨兵/`fallback`；无效/伪造/损坏头部不读写槽载荷且不修改缓冲；键字节复制后调用者修改/释放源缓冲不影响已存储键；新增 `tests/gstrmap_smoke.py`、`make gstrmap-test` 与 CI 步骤覆盖双后端逐行一致、ASan/LSan、`.anh` 跨模块、`emit-llvm` 确定性与负例 | 零 C 改动、无 `unsafe`/`ptr.*`；实现 A 表容量固定（表满时 `put` 返回 false），不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩（实现 B）、迭代器/回调/借用访问器；不修改既有模块与测试断言 | `make gstrmap-test` |
| 12(f2b2) 其余 `std.gstrmap` 实现 B（已完成） | 扩展 `anlang/lib/std/gstrmap.anl`（模块计数保持 53，纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`）追加 `remove`/`clear`/`rehash` 与增长/墓碑压缩辅助（`zero_arena`/`zero_segments`/`find_empty_slot`/`store_entry`）：`remove` 置墓碑并饱和维护 `len`/`tombs`；`clear` 清零 1–2 个槽段载荷、截断键缓冲并重置 `len`/`tombs`/`keylen`（保留 `cap`/`stride`/句柄）；`rehash(h, newcap)` 完整构建新槽段与紧凑键缓冲、校验旧键范围后一次性交换头字段（保留 `magic`/`stride`、`tombs = 0`），失败释放新资源且不修改旧映射；`put<T>` 按 `(len + tombs) * 10 >= cap * 7` 扩容或同容量压缩，`cap == 1048576` 且存活 70% 返回 false，键追加失败回滚；扩展 `tests/gstrmap_smoke.py`（保留既有断言并更新增长后的表满语义）覆盖 `u8`/`u32`/`u64` 删除/清空/`get_or`/`contains`、墓碑复用、跨 70% 阈值扩容、最大容量两段布局与 70% 边界、同容量墓碑压缩与键缓冲回收、无效/伪造/损坏头部对新增 API 逐字节不变、固定种子 `0x67737472` fuzz 与 Python 参考字典一致、双后端（ASan/LSan）逐行一致（规格见 [GENERIC_STRMAP.md](GENERIC_STRMAP.md) §4/§5/§9） | 不新增模块、不改变模块计数（53）；不实现迭代器/回调/借用访问器；不修改既有模块或实现 A 的公开签名与既有 API 语义；零 C 改动、无 `unsafe`/`ptr.*`、无新原语；不削弱任何检查；不修改 `std.strmap`/`std.mem` 等既有容器 | `make gstrmap-test` |
| 12(f2b2) 其余 `std.gstrmap` 实现 C（已完成） | 文档与加固收尾（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 53，公开签名与 A/B 行为不变）：扩展 `tests/gstrmap_smoke.py`（保留全部既有断言）新增 `.anh` 模板往返与 `anh --check` 模板体/签名/`std.gstrmap` 模板变更检测、删除 `std__gstrmap__put` 模板条目触发 `E_TYPE_INVALID [INTERFACE]` 缺失诊断、通过已校验 `.anh` 的跨模块模板消费示例、消费方模板签名变化 `check` 报 `E_TYPE_INVALID` 与篡改 `.anh` 时 `build` 报 `interface mismatch`（不留产物/缓存）；新增固定种子 `0x67737472` 墓碑 fuzz（`u8`/`u32`/`u64`，80 步）与固定种子伪造/损坏头部 fuzz（所有 API 哨兵返回且头部/槽段/键缓冲逐字节不变）；保持 `emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号检查（规格见 [GENERIC_STRMAP.md](GENERIC_STRMAP.md) §9） | 不新增模块、不改变模块计数（53）；不实现迭代器/回调/借用访问器；不新增 C 原语/诊断/导出或放宽检查；不修改 `std.gstrmap` 公开签名与 A/B 语义、其他容器或既有测试断言 | `make gstrmap-test`（`gstrmap smoke ok`） |
| 12(f2b2) 其余设计：`std.gpq<T>`（设计草案 v0.1，已完成） | 纯设计文档 [GENERIC_PQ.md](GENERIC_PQ.md)：泛型优先队列 `std.gpq<T>`（任意步长 1/4/8 的 Copy 标量 `T` + 显式纯比较器函数值 `(fn (params T T) (ret bool) (effects))`）冻结规格：`GPQ<T>`/`GPQPop<T>`/`GPQPeek<T>` 线性结构体、32 字节头部、16 字节槽位（值 + 插入序号）、初始容量 8/最大 1048576、`valid<T>` 校验、`new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`pop`/`peek_or`/`clear`/`free` API、堆上滤/下滤与稳定 FIFO 算法、所有权/效果、诊断复用、测试验收、阶段 A/B/C 拆分、同步清单与风险 | 仅新增设计文档并链接到 [COMPILER.md](COMPILER.md)、本节与 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §2；不新增/修改 `.anl`、C 源码、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 53；不实现 trait/bounds/闭包；`anlang` 子模块无改动 | `make -j4`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 53 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；链接检查 |
| 12(f2b2) 其余 `std.gpq` 实现 A（已完成） | 实现 A 新增纯 AnLang 泛型优先队列模块 `std.gpq`（`anlang/lib/std/gpq.anl`，模块计数 53→54，零 C 改动、无 `unsafe`/`ptr.*`、无新原语）：`GPQ<T>` 线性结构体（`buf i64`/`len u64`/`cap u64`/`stride u32`/`flags u32`）、32 字节头部（`cap@0`/`len@8`/`seq@16`/`stride@24`/`flags@28`）、16 字节槽位（低 `stride` 字节值 + `seq u64@8`）、初始容量 8/最大 1048576/2 的幂容量、`valid<T>` 只读校验、显式纯比较器 `(fn (params T T) (ret bool) (effects))` 与稳定 FIFO `before`、上滤 `push` 与饱和 `seq`、`grow_h` 倍增回滚；导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`valid`/`load_elem`/`store_elem`/`before`/`grow_h`/`invalid`（规格见 [GENERIC_PQ.md](GENERIC_PQ.md) §3–§6/§9/§10）；新增 `tests/gpq_smoke.py`、`make gpq-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖双后端逐行一致与 ASan/LSan、最小/最大堆槽位模型、增长/高字节零/最大容量满队列、无效/伪造/损坏头部逐字节不变、比较器/缺失 `(inst ...)`/消费后读取/效果负例、`.anh` 模板往返与变更检测、`emit-llvm` 确定性与 `anl_mono_` 符号；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`mcp/anlang_mcp.py`、`.claude/skills/anlang/SKILL.md`、`docs/AI_TOOLING.md`、`docs/GENERICS.md` §6.2/§8、`docs/GENERIC_CONTAINERS.md` §2、`scripts/check_sync.py`、`Makefile`、CI 与 README | 不实现 `GPQPop<T>`/`GPQPeek<T>`/`pop`/`peek_or`/`clear`（留待实现 B）、迭代器/回调/借用访问器或其他容器；不修改既有 `std.pq`/`std.gvec`/`std.gdeque`/`std.gstrmap` 与测试断言；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；不削弱任何检查；仅实现 A 将模块计数由 53 变为 54；双后端说明：解释器与原生（`anlangc build` + 执行，ASan/LSan）逐行输出一致，`emit-llvm` 两次 SHA-256 一致且带 `anl_mono_` 实例符号 | `make gpq-test`（`gpq smoke ok`）；`make gstrmap-test`；`make gdeque-test`；`make gdeque-each-test`；`make gvec-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 54 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gpq` 实现 B（已完成） | 在 `anlang/lib/std/gpq.anl` 追加 `GPQPop<T>`/`GPQPeek<T>`（`queue (GPQ T)`/`value T`）与 `pop`/`peek_or`/`clear`（规格见 [GENERIC_PQ.md](GENERIC_PQ.md) §3.1/§3.3/§5.2/§5.3/§5.5/§6.1/§6.3/§7/§8/§9；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、无新原语）：`pop` 空/无效/字段不一致返回原队列与 `fallback` 且不调用 `cmp`/不触碰槽位，非空读取根值并下滤末尾记录（`m == 0` 仅写头部 `len = 0`，`m > 0` 按 `before` 选较小孩子写回槽位并写 `len = m`，容量与 `seq` 不变），`before` 的插入序号保持相等键稳定 FIFO；`peek_or` 只读根值且不写缓冲/不调用 `cmp`；`clear` 写头部 `seq = 0`/`len = 0` 保留容量与槽位字节；扩展 `tests/gpq_smoke.py`（保留既有断言）覆盖空/单元素/重复键稳定性、`clear` 序号重置、最大容量满队列、字段不一致与无效/伪造/损坏头部逐字节不变、字段 u16 哨兵、固定种子 `0x67707101` fuzz 与 `heapq` 模型、伪造头部 fuzz、跨模块 `(inst pop u64)`/`(inst peek_or u64)` 与 `(fnref (inst cmp u64))`、负例与 `emit-llvm` 符号/确定性 | 不新增模块、不改变模块计数（保持 54）；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`/新 C 原语；不改变实现 A 公开签名/语义与既有测试断言；不实现迭代器、回调、借用/引用访问器或其他容器 | `make gpq-test` → `gpq smoke ok`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`；`make sync-test`（54 stdlib modules）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gpq` 实现 C（已完成） | 测试与文档加固（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 54，公开签名与 A/B 行为不变）：扩展 `tests/gpq_smoke.py`（保留全部既有断言与末尾 `gpq smoke ok`）覆盖泛型库模块（`push_u64`/`pop_u64`/`peek_u64`/`clear_u64` 包装与 `qop_generic<T>`）的 `.anh` 模板往返与 `anh --check` 模板体/签名/导入 `std.gpq` 模板变更检测、删除 `.anh` 中 `std__gpq__push` 模板条目触发 `E_TYPE_INVALID [INTERFACE]`（`missing from interface`）、通过已校验 `.anh` 的第二模块消费 `(inst ...)` 与跨模块 `(fnref (inst cmp u64))`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且不留下输出/缓存、`emit-llvm` 两次输出 SHA-256 一致且含 `anl_mono_` `push`/`pop`/`peek_or`/`before` 实例符号且不泄漏模板、解释器与原生（ASan/LSan）输出逐行一致、`seq` 饱和（`u64::MAX` 与 `u64::MAX - 1` 伪造头部、插入记录与头部保持饱和、相等键按 Python 参考模型记录确定性次序退化）、填充队列损坏头部与固定种子 `0x67707102` 伪造/损坏头部 fuzz（含 `u16` 哨兵，全部公开 API 除 `new` 外哨兵/原值且头部与全部槽位逐字节不变）；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERIC_CONTAINERS.md` §2 与本节/§8 | 不新增模块、不改变模块计数（保持 54）；不新增 C 原语/诊断/导出或放宽检查；不实现回调/迭代器/借用访问器或其他容器；不改变公开签名与 A/B 行为及既有测试断言 | `make gpq-test` → `gpq smoke ok`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 54 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` |
| 12(f2b2) 其余设计：`std.gmap<K, V>`（设计草案 v0.1，已完成） | 纯设计文档 [GENERIC_MAP.md](GENERIC_MAP.md)：泛型哈希映射 `std.gmap<K, V>`（任意步长 1/4/8 的 Copy 标量键 `K` 与值 `V` + 显式纯哈希/相等函数值 `hash (fn (params K) (ret u64) (effects))`、`eq (fn (params K K) (ret bool) (effects))`）冻结规格：`GMap<K, V>`/`GMapPut<K, V>`/`GMapRemove<K, V>` 线性结构体、64 字节头部、32 字节槽位、初始容量 8/最大 1048576、`valid_header`/`valid<K, V>` 只读校验、`new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`get_or`/`get_or_h`/`put`/`remove`/`clear`/`rehash`/`free` API、`mix64` 位混合与有界线性探测、70% 负载扩容/同容量墓碑压缩、失败哨兵语义、诊断复用、测试验收、阶段 A/B/C 拆分、同步清单与风险 | 仅新增设计文档并链接到 [COMPILER.md](COMPILER.md)、本节与 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §2；不新增/修改 `.anl`、C 源码、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 54；不实现 trait/bounds/闭包；`anlang` 子模块无改动 | `make -j4`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 54 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；链接检查 |
| 12(f2b2) 其余 `std.gmap` 实现 A（已完成） | 实现 A 新增纯 AnLang 泛型哈希映射模块 `std.gmap`（`anlang/lib/std/gmap.anl`，模块计数 54→55，零 C 改动、无 `unsafe`/`ptr.*`、无新原语）：`GMap<K, V>`/`GMapPut<K, V>` 线性结构体、64 字节头部与 32 字节槽位、初始容量 8/最大 1048576、`valid_header`/`valid<K, V>` 只读校验、`mix64`/`probe_start`/有界线性探测与墓碑记录、显式纯 `hash`/`eq` 函数值、步长 1/4/8 键值读写；导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`get_or`/`get_or_h`/`put`/`free` 与 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported_k`/`supported_v`/`mix64`/`probe_start`/`valid_header`/`valid`/`load_key`/`store_key`/`load_val`/`store_val`/`invalid`（规格见 [GENERIC_MAP.md](GENERIC_MAP.md) §3–§6/§9/§10）；`put` 固定容量下覆盖已有键不做负载检查，新键在 `(len + tombs) * 10 >= cap * 7` 或无可用槽时失败且缓冲逐字节不变，不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩与 `GMapRemove<K, V>`；新增 `tests/gmap_smoke.py`、`make gmap-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 9 种键值组合、碰撞链、重复键覆盖、无效/伪造/损坏头部与字段不匹配字节不变、`u16` 哨兵、负例、`.anh` 跨模块与 `emit-llvm` 确定性；同步文档、MCP、技能、README、`Makefile`、CI 与 §8 | 不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩/`GMapRemove<K, V>`、迭代器/回调/借用访问器或其他容器；不修改既有容器实现与语义断言（仅同步 gpq smoke 末尾模块计数门禁常量 54→55）；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；仅实现 A 将模块计数由 54 变为 55；双后端说明：解释器与原生（ASan/LSan）逐行输出一致，`emit-llvm` 两次 SHA-256 一致且带 `anl_mono_` 实例符号 | `make gmap-test`（`gmap smoke ok`）；`make gpq-test`；`make gstrmap-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gmap` 实现 B（已完成） | 在 `anlang/lib/std/gmap.anl` 追加 `GMapRemove<K, V>` 与 `remove`/`clear`/`rehash`/内部 `rehash_buf`、70% 负载扩容（容量翻倍）与同容量墓碑压缩、最大容量边界与失败回滚（规格见 [GENERIC_MAP.md](GENERIC_MAP.md) §5.1/§5.2/§5.3/§6/§7/§8/§9）；扩展 `tests/gmap_smoke.py` 覆盖删除/清空/重排语义、碰撞链与墓碑复用、增长阈值与九种键值组合、`rehash` 非法参数与回滚、最大容量满失败与同容量压缩（原生 ASan/LSan，断言后立即释放 32 MiB 缓冲）、固定种子 `0x676d6170` 操作序列对照 Python `dict` 模型逐行比对、固定种子 `0x676d6171` 伪造/损坏头部 fuzz 与 `u16` 哨兵、`GMapRemove` 移动后 `E_INIT_READ` 负例及双后端逐行一致 | 不新增模块、模块计数保持 55；不新增 C 原语/诊断、不使用 `unsafe`/`ptr.*`；不修改实现 A 公开签名/语义与既有测试断言（仅按 §5.1 更新两处固定容量溢出期望）；不实现迭代器/回调/借用访问器或其他容器；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/GENERICS.md` §6.2/§8 与 `docs/GENERIC_CONTAINERS.md` §2 | `make gmap-test`（`gmap smoke ok`）；`make gpq-test`；`make gstrmap-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gmap` 实现 C（已完成） | 测试与文档加固（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，模块计数保持 55，`anlang/lib/std/gmap.anl` 未改动，公开签名与 A/B 行为不变）：扩展 `tests/gmap_smoke.py`（保留全部既有断言与末尾 `gmap smoke ok`）补齐 `.anh` 模板条目断言（含 `GMapRemove`/`remove`/`clear`/`rehash`，且私有 `rehash_buf` 不作为公开模板输出）、`map_get` 模板体/签名与导入 `std.gmap` 的 `rehash` 模板体变更的 `anh --check` 检测、删除 `.anh` 中 `std__gmap__put` 模板条目触发 `E_TYPE_INVALID [INTERFACE]`（`missing from interface`）、篡改 `.anh` 中 `rehash` 参数类型后消费方在干净目录 `build` 报 `interface mismatch` 且无输出/`.anlcache`/`.anlinstcache`、跨模块消费方经 `(inst ...)` 与 `(fnref (inst hash_any u64))`/`(fnref (inst eq_any u64))` 覆盖 `put`/`remove`/`clear`/`rehash`（双后端逐行一致）、消费方 `emit-llvm` 两次 SHA-256 一致与 `remove`/`clear`/`rehash`/`contains_h`/`get_or_h` 等 `anl_mono_` 实例符号、§7 全部负例探针（含 `(fn (type-params ...))` 拒绝、未知类型 `Nope` 的 `E_UNKNOWN_NAME`、活跃 `Vec` 借用贷款下别名 `i64` 句柄调用 `contains_h` 的 `E_LOAN_CONFLICT [V5]`、纯调用者 `remove`/`clear`/`rehash` 的 `E_EFFECT_MISMATCH`）及 `make gmap-test` 120 秒运行时预算核对；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）、`docs/AI_TOOLING.md`、`docs/GENERIC_CONTAINERS.md` §2、本节/§8 与 `docs/GENERIC_MAP.md` §9 状态 | 不新增模块、不改变模块计数（保持 55）；不修改 `anlang/lib/std/gmap.anl`、不新增 C 原语/诊断/导出或放宽检查；不实现回调/迭代器/借用访问器或其他容器；不改变公开签名与 A/B 行为及既有测试断言 | `make gmap-test` → `gmap smoke ok`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` |
| 12(f2b2) 其余 `std.gmap` 实现 D（已完成） | 在 `anlang/lib/std/gmap.anl` 追加纯回调模板 `each<K, V>`/`fold<K, V, A>`（纯 AnLang、`(effects alloc)`、零 C 改动、无 `unsafe`/`ptr.*`、模块计数保持 55）：先经 `valid<K, V>` 与 `len`/`cap`/`kstride`/`vstride`/`flags` 字段一致性校验，有效时按槽位升序对存活条目调用纯回调并在结束后释放缓冲一次，空映射不调用回调且 `fold` 返回 `init`，无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读槽位、不释放且缓冲逐字节不变；新增 `tests/gmap_each_smoke.py`、`make gmap-each-test`（同时运行 `tests/gset_each_smoke.py`）、CI 步骤与 `scripts/check_sync.py` 目标；覆盖布局与 Python 参考模型对照、回调调用序列、不重入/效果/类型/消费负例、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` SHA-256 确定性与 `anl_mono_` 符号、双后端 ASan/LSan 逐行一致；同步两份 `STDLIB.md`、`docs/GENERIC_MAP.md`、`docs/GENERIC_SET.md`、`docs/AI_TOOLING.md`、`CHANGELOG.md`、`Makefile`、CI 与 `scripts/check_sync.py` | `make gmap-each-test` → `GMAP_EACH_OK`；既有关卡保持绿 |
| 12(f2b2) 其余设计：`std.gset<K>`（设计草案 v0.1，已完成） | 纯设计文档 [GENERIC_SET.md](GENERIC_SET.md)：泛型哈希集合 `std.gset<K>`（任意步长 1/4/8 的 Copy 标量键 `K` + 沿用 [GENERIC_MAP.md](GENERIC_MAP.md) §4 的显式纯哈希/相等函数值）冻结规格：独立开放寻址布局（不包装 `GMap<K, u8>`）、`GSet<K>`/`GSetInsert<K>`/`GSetRemove<K>` 线性结构体、48 字节头部（独立魔数 `7454413357118914561`）与 16 字节槽位、初始容量 8/最大 1048576、`valid_header`/`valid<K>` 只读校验、`new`/`len_h`/`capacity_h`/`len`/`capacity`/`insert`/`contains`/`contains_h`/`remove`/`clear`/`rehash`/`free` API、`mix64` 位混合与有界线性探测、70% 负载扩容/同容量墓碑压缩、失败哨兵语义、诊断复用、测试验收、阶段 A/B/C 拆分、同步清单与风险 | 仅新增设计文档并链接到 [COMPILER.md](COMPILER.md)、本节与 [GENERIC_CONTAINERS.md](GENERIC_CONTAINERS.md) §2；不新增/修改 `.anl`、C 源码、测试、`Makefile`、CI、MCP、技能、README 或 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`；模块计数保持 55；不实现 trait/bounds/闭包；`anlang` 子模块无改动 | `make -j4`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 55 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；链接检查 |
| 12(f2b2) 其余 `std.gset` 实现 A（已完成） | 实现 A 新增纯 AnLang 泛型哈希集合模块 `std.gset`（`anlang/lib/std/gset.anl`，模块计数 55→56，零 C 改动、无 `unsafe`/`ptr.*`、无新原语）：`GSet<K>`/`GSetInsert<K>` 线性结构体、48 字节头部（魔数 `7454413357118914561`）与 16 字节槽位、初始容量 8/最大 1048576、`valid_header`/`valid<K>` 只读校验、`mix64`/`probe_start`/有界线性探测、显式纯 `hash`/`eq` 函数值、步长 1/4/8 键读写；导出 `new`/`len_h`/`capacity_h`/`len`/`capacity`/`contains`/`contains_h`/`insert`/`free` 与辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported`/`mix64`/`probe_start`/`valid_header`/`valid`/`load_key`/`store_key`/`invalid`；`insert` 固定容量下已有键返回 `ok=true, inserted=false` 不写入，新键在 `(len + tombs) * 10 >= cap * 7` 或无可用槽时返回 `ok=false, inserted=false` 且缓冲逐字节不变，不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩与 `GSetRemove<K>`；新增 `tests/gset_smoke.py`、`make gset-test`、CI 步骤与 `scripts/check_sync.py` 必需目标，覆盖 u8/u32/u64 键、碰撞链、幂等插入、无效/伪造/损坏头部与字段不匹配字节不变、`u16` 哨兵、负例、双后端 parity、`.anh`/跨模块与 `emit-llvm` 确定性；同步文档、MCP、技能、README、`Makefile`、CI 与 §6.2 | 不实现 `remove`/`clear`/`rehash`/增长/墓碑压缩/`GSetRemove<K>`、迭代器/回调/借用访问器或其他容器；不修改既有容器实现与语义断言（仅同步 gmap/gpq smoke 末尾模块计数门禁常量 55→56）；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；仅实现 A 将模块计数由 55 变为 56；双后端说明：解释器与原生（ASan/LSan）逐行输出一致，`emit-llvm` 两次 SHA-256 一致且带 `anl_mono_` 实例符号 | `make gset-test`（`gset smoke ok`）；`make gmap-test`；`make gpq-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gset` 实现 B（已完成） | 在 `anlang/lib/std/gset.anl` 追加 `GSetRemove<K>` 与 `remove`/`clear`/`rehash`/内部 `rehash_buf`、70% 负载扩容（容量翻倍）与同容量墓碑压缩、最大容量边界与失败回滚（规格见 [GENERIC_SET.md](GENERIC_SET.md) §5.1/§5.2/§5.3/§6/§7/§8/§9）；扩展 `tests/gset_smoke.py` 覆盖 u8/u32/u64 删除命中/缺失与碰撞链、墓碑复用、清空复用与容量保持、增长阈值 8→16→32、墓碑驱动同容量压缩、`rehash` 非法参数与回滚、`rehash` 不调用 `eq`、最大容量满失败与同容量压缩（原生 ASan/LSan，断言后立即释放 16 MiB 缓冲）、固定种子 `0x67736574` 操作序列对照 Python `set` 模型逐行比对、`GSetRemove` 移动后读取与纯调用者 `remove`/`clear`/`rehash` 负例；同步文档、`docs/STDLIB.md`/`anlang/docs/STDLIB.md`（逐字节一致）与本文 §6.2 | 不新增模块、不改变模块计数（保持 56）；不新增 C 原语、不修改实现 A 公开签名/语义，不实现迭代器/回调/借用访问器或 `GMap` 包装；零 C 改动、无新原语、不使用 `unsafe`/`ptr.*`；双后端说明：解释器与原生（ASan/LSan）逐行输出一致，最大容量用例原生运行 | `make gset-test`（`gset smoke ok`）；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`；`make sanitize` |
| 12(f2b2) 其余 `std.gset` 实现 C（已完成） | 扩展 `tests/gset_smoke.py`（保留既有断言与末尾 `gset smoke ok`）补齐 `.anh` 模板条目与 `anh --check` 模板体/签名/依赖模板变更检测、缺失 `std__gset__remove` 模板 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无输出/缓存、跨模块 `(inst ...)`/`(fnref (inst hash_any/eq_any u64))` 覆盖 `insert`/`contains_h`/`remove`/`clear`/`rehash` 双后端 parity、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 符号、固定种子 `0x67736575` 伪造/损坏头部（含 `u16` 哨兵、`rehash` 非法参数回滚、trap hash/eq）fuzz 与补充负例探针；同步 `docs/STDLIB.md`/`anlang/docs/STDLIB.md`、`docs/GENERIC_CONTAINERS.md` §2、`docs/AI_TOOLING.md` 与 [GENERIC_SET.md](GENERIC_SET.md) §9 | 不新增模块、不改变模块计数（保持 56）；不修改 `anlang/lib/std/gset.anl` 行为/签名、C/运行时或其他容器，不新增原语/诊断/导出或放宽检查；零 C 改动、无 `unsafe`/`ptr.*`；双后端说明：解释器与原生（ASan/LSan）逐行输出一致 | `make gset-test`（`gset smoke ok`）；`make gmap-test`；`make gpq-test`；`make test`（`anlangc tests: 24 run, 0 failed, version 0.1.0`）；`make consistency-test`（6 行）；`make sync-test`（`sync check ok: 18 MCP tools, 7 resources, 56 stdlib modules`）；`make mcp-test`；`diff -q docs/STDLIB.md anlang/docs/STDLIB.md`（rc=0）；`make sanitize` |
| 12(f2b2) 其余 `std.gset` 实现 D（已完成） | 在 `anlang/lib/std/gset.anl` 追加纯回调模板 `each<K>`/`fold<K, A>`（纯 AnLang、`(effects alloc)`、零 C 改动、无 `unsafe`/`ptr.*`、模块计数保持 56）：校验、槽位升序遍历与单次释放规则镜像既有容器约定，无效/伪造/损坏头部/字段不匹配/`u16` 哨兵不调用回调、不读槽位、不释放且 `fold` 返回 `init`；新增 `tests/gset_each_smoke.py`（`make gmap-each-test` 同时运行，raw 标记 `GSET_EACH_OK`）覆盖布局模型、回调调用序列、重入/效果/类型/消费负例、`.anh` 模板往返与 `(inst ...)`、`emit-llvm` 确定性与 `anl_mono_` 符号、双后端 ASan/LSan 逐行一致 | `make gmap-each-test` → `GSET_EACH_OK`；既有关卡保持绿 |

阶段依赖与风险控制：12(a) 冻结本设计；12(b) 先让语法/结构错误明确，不先合入半成品执行；12(c) 单态化必须保持非泛型 Core 输出不变，避免扰动既有缓存与测试；12(d) 与 12(e) 的 parity 用例在接入 LLVM 前先写解释器侧期望；12(e) 的 `.anh` 与缓存格式变更必须提供升级/拒绝旧格式的明确错误，不能静默复用错误缓存；12(f) 只有在 12(e) 双后端与接口测试通过后才改标准库，且单次新增模块严格遵守同步门禁。

## 9. 风险与开放问题

1. **单态化编译期膨胀**：大量不同类型实参或深层嵌套泛型会产生大量实例，增加 Core 代码大小、检查时间与二进制体积。缓解：按需实例化（[COMPILER.md](COMPILER.md) 第 8 节）、实例去重、§4.5 的确定性深度/数量预算与终止性检查；阶段 12(e) 的缓存按实例粒度失效；基准阶段记录编译时间与产物大小，不预先承诺数字。
2. **`.anh` 接口与缓存抖动**：公开模板体进入 `.anh` 后，模板实现变化是否只影响代码生成哈希而不触发依赖模块重检，以及 `.anh --check` 如何处理模板差异，需要严格区分契约哈希与代码生成哈希（`docs/COMPILER.md:196-200`）。缓解：模板体只进入代码生成哈希，签名进入契约哈希；非泛型 `.anh` 输出保持不变；提供旧版 `.anh` 缺模板的明确诊断而非假定模板存在。
3. **所有权、与线性/Copy 属性及区域交互**：模板中对 `T` 的操作在实例化后才能确定 Copy/线性/可释放及借用合法性，可能出现错误报在实例位置而非模板作者直觉的位置；返回 `(ref ... T)` 的泛型 API 与区域逃逸检查、视图生命周期容易产生复杂交互（参见 [VALIDATOR.md](VALIDATOR.md) 第 8 节与 [RAW_MEMORY.md](RAW_MEMORY.md) 第 9 节）。缓解：实例化后的完整检查复用现有验证器，诊断附带模板位置与实例化链；`std.gvec` 第一阶段避免返回引用、先用按值 `get_or`/显式所有权接口；区域参数形状纳入缓存键（`docs/VALIDATOR.md:28`）。
4. **布局与跨模块 `sizeof`/`alignof`**：同一泛型类型在不同模块使用相同实参必须得到相同布局；`(repr c)` 泛型实例与 FFI 布局映射、opaque 类型作实参、目标 ABI/`--cpu` 差异都会影响布局。缓解：布局只由具体实例在目标上计算（`src/layout.c:364`/`373`/`494`），同一目标 ABI 与规范化实参确定同一布局；实例缓存键包含目标 ABI；模板不缓存具体布局；无布局类型使用 `sizeof` 报 `E_TYPE_INVALID`。
5. **解释器与原生后端 parity**：虽然两者共用具体 Core，但调试信息、溢出/边界检查、`bytes.*` 实现、`sizeof` 折叠与实例符号错误可能造成分歧。缓解：单态化只在现有检查前的公共前端路径执行一次；阶段 12(d)/12(e) 的 parity 测试固定输入逐行比较解释器与原生输出；继续运行 `make sanitize` 与既有差分/fuzz 测试；不针对某一后端做语义特例。
6. **实例化不终止与拒绝服务**：递归泛型可能在模板作者不知情时生成无限多具体类型（如 `Nest<T>` 套 `Box<T>`）。缓解：闭合实参 + 结构大小严格递减规则 + 深度 32/实例数 1024 预算，统一报 `E_TYPE_INVALID`/`E_UNSUPPORTED`；这些规则与常量在阶段 12(c) 连同负例测试一起冻结。
7. **错误消息质量与模板/实例双位置**：复杂嵌套实例化可能输出很深的类型名和调用链，用户难以定位是哪个类型实参触发失败。缓解：规范化展示名、模板与实例双位置映射、限制链长度但保留首个失败点；结构检查尽早报告语法/元数错误；诊断排序确定且可 JSON 输出。
8. **标准库迁移与模块计数/同步门禁**：过早将 `std.vec64` 等改为泛型包装会破坏既有 API、`tests/strbuf_*.py` 输出或性能，且新增模块必须同时更新 `docs/STDLIB.md`、`anlang/docs/STDLIB.md`、MCP、技能与 `scripts/check_sync.py` 计数。缓解：§6 的渐进策略，旧模块保持不变；新增 `std.gvec` 只在一个完整同步的合并请求中进行；不随意更新 `make bench` 修正基线。
9. **类型参数元数据与调试构建体积**：实例改名与 DWARF 行映射需要把模板位置映射到实例，可能增加调试信息与内存占用；发布构建必须不含调试信息且扩展拒绝调试发布产物（[AGENTS.md](../AGENTS.md) 规则）。缓解：模板到实例映射存于编译期旁路，发布构建不发射；调试构建只保留必要行映射与可读实例名；阶段 12(e) 验证 `--debug`/`-O2` 行为与扩展 smoke 测试。
10. **trait 延迟的可用性取舍**：没有 trait，泛型模板体使用 `T` 的操作只能在实例化时按具体类型接受或拒绝，错误发现偏晚、文档无法表达约束。缓解：v1 明确采用实例化后检查并记录模板/实例双位置；在文档中限制首版容器所需操作；阶段 2 以独立设计补充 `(bounds ...)`、`trait`/`impl` 与静态分派，不破坏 v1 语法。

## 10. 参考

- [COMPILER.md](COMPILER.md)：分层不变量、`.anhi`/接口、契约哈希与代码生成哈希、增量缓存、`.anh` 与 `--cpu`（见 `docs/COMPILER.md:192`、`198`、`210`、`333-342`）。
- [ANL_FORMAT.md](ANL_FORMAT.md)：`.anl` 顶层结构、函数/类型语法、表达式与当前限制。
- [CORE_TEXT.md](CORE_TEXT.md)：Core 文本格式。
- [VALIDATOR.md](VALIDATOR.md)：验证范围（单态化后的具体函数与缓存键，`docs/VALIDATOR.md:28`）、`sizeof`/`alignof`/`offsetof` 与不安全边界（`docs/VALIDATOR.md:199`）。
- [CORE_IR.md](CORE_IR.md)：类型模型、聚合指令与待冻结事项（泛型实例与递归类型，`docs/CORE_IR.md:427`）。
- [FUNCTION_VALUES.md](FUNCTION_VALUES.md)：v1 函数值非目标与泛型函数值后续扩展（`docs/FUNCTION_VALUES.md:27`、`611`）。
- [GENERIC_CALLBACKS.md](GENERIC_CALLBACKS.md)：12(f2b2) 第 4 部分泛型回调迭代与借用/引用元素访问设计（`std.gvec` `each`/`fold`、函数类型中的类型参数、`(fnref (inst ...))`、`get_ref`/`get_mut`）。
- [RAW_MEMORY.md](RAW_MEMORY.md)：`(repr c)`/packed 布局、原始指针与 FFI 安全边界。
- [STDLIB_MEM.md](STDLIB_MEM.md)：`std.mem` arena/句柄表模型与迁移策略。
- [MUTABLE_STRING.md](MUTABLE_STRING.md)：`std.mstr` 与 `std.strbuf` 的池化与纯 AnLang 设计风格。
- [STDLIB.md](STDLIB.md)：现有 53 个标准库模块与容器契约（`std.deque`、`std.bitset`、`std.pq`、`std.strmap`、`std.vec64`、`std.mem`、`std.mstr` 与阶段 12(f1) 新增的 `std.gvec`、阶段 12(f2b1) 新增的 `std.gopt`、阶段 12(f2b2) 第 1 部分新增的 `std.gpair`、阶段 12(f2b2) 第 3 部分新增的 `std.gres`、阶段 12(f2b2) 其余实现 A/B/C 新增/扩展的 `std.gdeque`、阶段 12(f2b2) 其余实现 A 新增的 `std.gstrmap`）。
- [LLVM_BACKEND.md](LLVM_BACKEND.md)：LLVM 代码生成与调试信息约定。
- [BENCHMARKS.md](BENCHMARKS.md)：基准与基线门禁。
- `Antruly/AnLang` 议题 #2（工具链与标准库缺口）、议题 #4（语言表面能力）；相关实现依据：`src/text/parser.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/layout.c`、`src/main.c`、`src/diag/diag.c`，以及标准库 `anlang/lib/std/strmap.anl`、`vec64.anl`、`deque.anl`、`bitset.anl`、`pq.anl`、`mem.anl`、`mstr.anl`。
