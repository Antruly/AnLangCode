# 原始指针与原始内存设计 v0.1
- 状态：v1 已实现（`rawptr`/unsafe/`repr(C)`/`sizeof` 与解释器模拟地址空间；解释器与 LLVM 双后端覆盖）
- 日期：2026-12-21
- 依赖：[编译器设计](COMPILER.md)、[Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端](LLVM_BACKEND.md)、[目标 ABI 描述格式](TARGET_ABI.md)
- 实现入口：`src/text/parser.c`、`src/text/frontend.c`、`src/text/anl_imports.c`、`src/validate/check.c`、`src/validate/validate.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/ffi/ffi.c`

相关文档：[String 与运行时内存策略](MEMORY.md)、[C 互操作与动态库](C_FFI.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[Core IR 测试文本格式](CORE_TEXT.md)、[一等函数值设计](FUNCTION_VALUES.md)

v1 的原始指针与原始内存表面现已落地：`.anl` 支持 `(rawptr T)`/`(rawptr-mut T)`、`addr`、`ptr.*` 指令、`(repr c)`/`(repr c packed)` 布局、`sizeof`/`alignof`/`offsetof`、`(safety unsafe)` 与 unsafe 上下文规则；解释器提供模拟平坦地址空间与运行时陷阱，LLVM 后端发射带显式对齐的指针操作。本文保留冻结规范；文中标记为**本设计新增**的语法、类型位置、Core 指令和检查规则现为现行实现范围，v1 之外的能力见第 12 节。所有错误码复用 `include/anlangc/diag.h` 中已有的枚举，本设计不新增错误码。

本文使用以下术语：

- **原始指针**：本设计新增的语言值，源语言写作 `(rawptr T)`（只读目标）或 `(rawptr-mut T)`（可写目标），Core 中沿用已有的 `(ptr T)` / `(ptr-mut T)`。它是可空的 Copy 值，不拥有目标。
- **C 绑定指针**：`.anlbind` 绑定中的 `(ptr T)`（C `T *`）和 `(ptr-const T)`（C `const T *`），保持现有绑定语法不变。
- **原始操作**：地址取得、原始读写、指针偏移、指针与 `u64` 互转、空值与比较等构造或消费原始指针的源语言形式，全部要求不安全上下文。
- **含指针聚合**：至少一个字段（递归）是原始指针或含指针聚合的 `(repr c)` 结构体。
- **布局内建**：`(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 三个编译期常量表达式。

## 1. 范围
v1 目标是把“通过 FFI 操作的裸内存”变成语言的一等、显式、可验证的不安全表面：

1. 能在不安全上下文中取得局部、参数和布局内聚合字段的地址，并按类型的对齐要求读写。
2. 能做按字节的指针偏移、指针与 `u64` 的互转、空指针构造与判空/相等比较。
3. 能把 `.anlbind` 中的 C 指针类型和 `repr(C)`/packed 结构体布局映射到 AnLang 类型，并在 FFI 参数/返回值位置传递原始指针。
4. 能用安全包装函数把原始指针限制在模块内部：对外只暴露安全类型，在入口处校验空值、长度、对齐、范围和所有权，再调用 `call.extern`/`call.fnptr`。
5. 让后续标准库可以把额外系统调用封装（而不是现有 `os.*` 内建）写成 `.anlbind` 加安全包装，并让用户代码可以定义自己的 `repr(C)` 结构体和 packed 结构体。

v1 **不支持**以下内容：

- 安全代码中的指针算术或任何原始指针解引用；所有原始操作都必须位于不安全上下文。
- 垃圾回收、自动引用计数、自动释放原始内存或任意 allocator API。
- 安全代码中的整数到指针转换；`(ptr.from_u64 ...)` 只能在 unsafe 中出现。
- 用原始指针替代 `own`、`shared`、区域、引用和切片；原始指针不携带区域、不建立贷款、不参与所有权转移。
- C++ 风格引用、成员函数指针、位域、联合体、可变参数调用和显式对齐属性。
- 整体聚合值的 `ptr.load`/`ptr.store`（[8 节](#8-reprc-与-packed-结构体)给出字段类型限制）和未对齐原始读写原语。

## 2. 类型
### 2.1 命名与跨格式映射（本设计新增）
| 层面 | 只读目标 | 可写目标 | 说明 |
|---|---|---|---|
| `.anl` 源语言（本设计新增） | `(rawptr T)` | `(rawptr-mut T)` | 用户可见的原始指针类型 |
| Core 文本（沿用现有类型名） | `(ptr T)` | `(ptr-mut T)` | 与 `CORE_TEXT.md` 的 `(ptr TYPE)` / `(ptr-mut TYPE)` 一致 |
| `.anlbind` 绑定（沿用现有语法） | `(ptr-const T)` 对应 C `const T *` | `(ptr T)` 对应 C `T *` | 绑定语法不变 |
| C ABI 进入 Core 的映射（本设计明确） | `(ptr-const T)` → `(ptr T)` / `(rawptr T)` | `(ptr T)` → `(ptr-mut T)` / `(rawptr-mut T)` | 只读/可写方向与 C 的 `const` 意图一致 |

三种写法语义统一：

- `(rawptr T)` / `(ptr T)` 只能经 `ptr.load` 读取，不能 `ptr.store`；`(rawptr-mut T)` / `(ptr-mut T)` 既可读也可写。
- `(rawptr-mut T)` 可以在需要 `(rawptr T)` 的位置**单向弱化**（赋值、初始化、调用实参、`make` 字段初始化、FFI 实参等）；反向不允许。类型相等（函数签名、结构体字段声明等）仍按严格结构比较，不把弱化当作相等。
- 不支持隐式或显式的“指针目标类型重解释”：不能把 `(rawptr u8)` 直接当 `(rawptr u32)` 使用。需要目标类型变换时，只能显式经 `(ptr.to_u64 P)` 加 `(ptr.from_u64 T N)`，或通过重新取得地址。
- `(ptr-const T)` 只出现在 `.anlbind` 绑定文本中，不进入 `.anl` 和 Core；Core 规范打印只输出 `(ptr T)` / `(ptr-mut T)`。

### 2.2 值的属性
| 属性 | v1 规定 |
|---|---|
| 类别 | Copy；无所有权、无释放义务；显式 `drop` 被拒绝（沿用不可释放值诊断 `E_LINEAR_DROP`） |
| 表示宽度 | 目标平台指针宽度；v1 只启用 pointer size 为 8 的目标（x86-64/aarch64） |
| 对齐 | 等于目标平台指针对齐（通常 8） |
| 可空性 | 可空；null 是所有位为 0 的地址（整数 0），没有非空原始指针类型 |
| 区域/借用 | 类型中不含区域；不参与贷款和区域逃逸检查，但 `addr` 结果带用于逃逸诊断的来源标记 |
| 比较 | 支持 `eq`/`ne` 和 `ptr.is_null`；不支持 `lt`/`le`/`gt`/`ge`（跨分配地址顺序无定义） |
| 打印/常量 | 不能用 `print`/`eprint`、`cmp`、`(const ...)` 和数值 `cast` 构造或输出 |
| 内存初始化 | 原始内存内容不保证清零；读取未初始化字节是未定义行为（第 4 节） |

原始指针的指针变量本身可以重新赋值（`set`），复制它是复制地址位，不复制目标内存，也不改变目标的生命周期。

### 2.3 允许出现的位置
| 位置 | `(rawptr T)` / `(rawptr-mut T)` | 说明 |
|---|---|---|
| `(safety unsafe)` 函数的参数/返回值 | 允许 | 对外是不安全接口，调用点必须在 unsafe 中 |
| 普通安全函数的参数/返回值 | **拒绝**（`E_TYPE_INVALID`） | 原始指针不得泄漏进安全签名 |
| 任意函数体内的局部变量/临时值 | 类型允许，但所有产生/消费原始指针的形式仍要求 unsafe | 例如 `(let p (unsafe (addr x)))` 可在安全函数体内绑定，后续操作仍包在 unsafe 中 |
| `(repr c)` 结构体字段 | 允许 | 递归结构体和 C 结构体字段需要原始指针 |
| 普通 AnLang 结构体字段、枚举载荷、`(result T)`、`(shared T)`、引用/切片元素 | **拒绝**（`E_TYPE_INVALID`） | 避免原始指针潜伏在安全聚合类型中 |
| 固定数组元素 `(array (rawptr T) N)` | 仅作为 `(repr c)` 字段或不安全上下文中的局部值允许 | 数组复制按指针值复制 |
| `.anlbind` 绑定、`call.extern`/`call.fnptr` 实参与返回值 | 允许 | 必须在不安全上下文中调用 |
| `(export c)` 函数签名 | 仅 `(safety unsafe)` 导出函数允许 | 安全导出的 C 入口不直接暴露原始指针 |
| `own` 载荷 | 允许包裹含指针聚合（作为不透明拥有句柄） | 安全代码不得读取其中原始指针字段；`shared` 仍拒绝 |

**含指针聚合规则**：`(repr c)` 结构体只要（递归）含原始指针字段就是含指针聚合。含指针聚合的按值变量、字段读取和构造（`make`/`get`）只能在 unsafe 上下文、`(safety unsafe)` 函数体或 FFI 调用内部使用；含指针聚合本身不能直接出现在安全函数签名中，但可以作为 `own` 句柄的私有载荷配合显式关闭函数使用（第 9 节）。

### 2.4 指针目标类型
`T` 必须是可确定大小的指针目标，v1 允许：

- 标量 `bool`、`i8`、`i16`、`i32`、`i64`、`u8`、`u16`、`u32`、`u64`、`f32`、`f64`（不含 `i128`/`u128`）；
- 另一个原始指针类型；
- 元素类型满足本表的固定数组 `(array T N)`；
- 声明了 `(repr c)`（或 `(repr c packed)`）的结构体；
- `(type opaque NAME)` 命名不透明类型，仅可作为指针目标用于 FFI 句柄，不能按值 `ptr.load`/`ptr.store`。

`unit`、函数值类型、`string`、`own`/`shared`/引用/切片/`result`、区域令牌、向量类型和普通未标注布局的结构体不能作为原始指针目标（`E_TYPE_INVALID`）。

## 3. 源语言语法（本设计新增）
### 3.1 不安全规则与效果
- `.anl` 函数签名在 `(effects ...)` 之后、可选 `(export c)` 之前新增可选 `(safety unsafe)` 标记，与 Core 已有的 `(safety unsafe)` 对齐；省略等价于安全函数。
- 安全函数中，每个原始操作和每个含指针聚合操作都必须写在 `(unsafe EXPR)` 包装内（沿用现有单个表达式/语句的写法）；`(safety unsafe)` 函数内可以省略包装。
- 调用 `(safety unsafe)` 的 AnLang 函数、调用 `call.extern`/`call.fnptr`/`lib.*`/`export.fnptr` 仍必须处于不安全上下文。
- 原始操作本身不引入效果位：`addr`、`ptr.load`、`ptr.store`、`ptr.offset`、`ptr.to_u64`、`ptr.from_u64`、`ptr.null`、比较都是纯操作，不分配内存。分配相关效果只来自被调用的函数或 FFI：调用声明 `alloc` 的绑定（如 `malloc`/`mmap` 的 `.anlbind` 声明）必须由调用者声明 `alloc`；`(own.new ...)`/`(shared.new ...)` 仍带 `alloc`；不安全上下文不豁免效果检查。
- 布局内建 `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 是安全、无效果的编译期常量表达式，不需要 `unsafe`。

### 3.2 操作形式
所有下表形式均为**本设计新增**，除布局内建外都要求不安全上下文。

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(addr PLACE)` | `(rawptr-mut T)` | 取得位置的地址；`PLACE` 在 `.anl` 中是局部/参数名或嵌套字段投影 `(get PLACE FIELD)`，在 Core 中是 `$name`、`(field place F)`、`(index place N)`。不读取或移动 `PLACE`，但要求位置已初始化且未移动 |
| `(ptr.load P)` | `T` | 从原始指针按 `T` 读取；`P` 是 `(rawptr T)` 或 `(rawptr-mut T)`。`T` 限 `bool`、整数（不含 128 位）、`f32`/`f64`、原始指针；要求地址非空、对齐到 `alignof(T)` 且位于活动分配内 |
| `(ptr.store P V)` | 无（语句） | 向 `P` 写入 `V`；`P` 必须是 `(rawptr-mut T)`，`V` 类型为 `T`；`T` 白名单同 `ptr.load`；不释放旧内容（因为只允许 Copy 标量/指针） |
| `(ptr.offset P N)` | 与 `P` 相同的指针类型 | 按字节偏移 `N`（`i64`，可为负）；结果保留 `P` 的只读/可写属性；不检查是否越界 |
| `(ptr.to_u64 P)` | `u64` | 把指针地址转为整数；null 转为 0；不要求目标有效 |
| `(ptr.from_u64 T N)` | `(rawptr-mut T)` | 把 `u64` 地址转换为指向 `T` 的原始指针；`N` 必须是 `u64`，0 产生 null；不验证地址是否有效 |
| `(ptr.null T)` | `(rawptr-mut T)` | 构造指向 `T` 的 null 指针；可单向弱化为 `(rawptr T)` |
| `(ptr.is_null P)` | `bool` | 判断 `P` 的地址是否为 0；不要求目标有效 |
| `(eq A B)` / `(ne A B)` | `bool` | 扩展到同目标类型的原始指针（可写/只读可经单向弱化比较）；比较地址位，不比较指向内容 |
| `(sizeof TYPE)` | `u64` | 编译期常量：`TYPE` 的字节大小；仅接受标量、原始指针、固定数组、`repr(C)` 结构体/含指针聚合等布局已知类型 |
| `(alignof TYPE)` | `u64` | 编译期常量：`TYPE` 所需对齐 |
| `(offsetof TYPE FIELD)` | `u64` | 编译期常量：`repr(C)` 结构体中直接字段 `FIELD` 的字节偏移 |

说明：

- `ptr.load`/`ptr.store` 的地址对齐要求是 `alignof(T)`；读取或写入 packed 结构体中的未对齐字段不能绕过该检查直接使用 `ptr.load`，必须按第 8 节用字节访问或整体字段 `get`。
- 没有 `.checked` 版本：原始指针不携带边界和生命周期信息，无法在语言层做通用检查。需要检查的调用者应写安全包装函数，显式携带长度/容量并调用 `(ptr.is_null ...)`、算术比较等完成校验（第 9 节）。
- 不支持指针目标类型重解释转换、指针算术 `add/sub` 运算符形式、指针大小比较和指针 `cast`。指针偏移统一用 `ptr.offset`；整数转换统一用 `ptr.to_u64`/`ptr.from_u64`。
- `(addr PLACE)` 中的 `PLACE` 必须是可寻址位置：`(addr (const ...))`、`(addr (call ...))`、`(addr (ptr.load ...))` 等非位置表达式报 `E_PLACE_INVALID`；访问已移动/未初始化位置报 `E_INIT_READ`/`E_PARTIAL_MOVE`。

### 3.3 完整示例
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

`main` 返回 `11`。`unsafe (addr x)` 取得局部 `x` 的可写地址；`bump` 验证偏移后读写该局部；`ptr.from_u64` 演示构造 null 指针，`main` 没有解引用它。`sizeof header` 在 x86-64 System V 下为 `16`，`alignof header` 为 `8`，`offsetof header next` 为 `8`。

## 4. 语义规则
1. **不拥有目标**：原始指针不拥有、不释放、不自动 drop 目标；复制指针不复制目标内存，也不增加释放义务。返回或离开作用域时不会对原始指针调用 `drop`；显式 `drop` 报 `E_LINEAR_DROP`。
2. **与 `move`/`copy`/`drop` 的交互**：Copy 目标的复制不使已有指针失效；非 Copy 值被 `move`、`(own.take ...)`、`(own.drop ...)`、区域关闭、`set` 覆盖或字段投影移动后，指向原位置的原始指针立即悬空，之后读写是未定义行为。不能通过原始指针移动或 drop 目标（v1 的 `ptr.load` 只接受 Copy 标量/指针）。
3. **生命周期与来源**：`addr` 的结果来源分为当前帧（局部/参数）、堆所有权（`own`/区域/共享载荷）和静态数据；FFI 返回指针视为外部来源。指针只在目标分配存活、偏移位于分配范围内时有效。`ptr.offset` 不改变来源也不检查范围；`ptr.to_u64` 后再 `ptr.from_u64` 得到同地址但按新的静态目标类型解释，往返不延长生命周期。
4. **逃逸规则**：指向当前函数帧局部/参数的原始指针不得逃出该调用帧：不能作为函数返回值（安全或 unsafe 函数均不能把帧来源指针直接返回）、不能写入静态存储或生命周期更长的分配/聚合、不能保存到会被 C 保留的调用参数中。把帧来源指针传给 `call.extern`/`call.fnptr` 或 `(safety unsafe)` 函数作为**调用期间借用**是允许的（被调方必须不保存它，C 绑定契约由包装层负责）；要交给 C 长期保存或返回给调用者，必须改用独立拥有的分配并把所有权记录在明确句柄中。直接返回帧来源指针在检查期报 `E_REGION_ESCAPE`；经 `ptr.to_u64` 转成整数再转回或存入整数的逃逸检查无法追踪，由不安全契约负责，越帧使用属于未定义行为。
5. **别名规则**：原始指针可以与局部、引用、切片、其他原始指针和 C 内存任意别名；编译器和后端不得对原始读写假设 `noalias`、`nonnull`、`dereferenceable` 或更强的对齐/流依赖。对同一存储的读写按程序顺序可见；并发冲突留给后续线程模型处理（第 12 节）。
6. **有效类型与别名访问**：经 `(rawptr T)`/`(rawptr-mut T)` 访问的内存必须是有效的 `T` 对象，或由字节类型写入并可按布局兼容读取的对象。允许通过 `(rawptr u8)`/`(rawptr i8)` 读写任意对象的字节表示；以不兼容的 `T` 解释其他标量的字节表示是未定义行为（C 风格 effective type 规则）。C 侧结构体的字段布局按第 8 节与目标 ABI 匹配。
7. **未定义行为清单**（解释器尽力检测并给出诊断，原生后端为 UB）：
   - 解引用 null 指针；
   - 读取或写入不落在任何活动分配内、或越过分配边界的范围（含 `ptr.offset` 地址溢出）；
   - 读写地址未对齐到 `alignof(T)`（packed 字段按第 8 节处理）；
   - use-after-free：目标分配已被 `own.drop`/`own.take`、区域关闭、库关闭或作用域结束回收后仍经原始指针访问；
   - use-after-move：目标位置的值已被移动后仍经原始指针访问；
   - 读取未初始化的原始存储（新分配内存和结构体填充字节内容不保证为 0，不得依赖其值）；
   - 违反逃逸规则后使用悬空的帧地址；
   - 通过错误目标类型解释对象字节（字节访问除外）。
8. **空指针**：null 的地址位全为 0；`ptr.null`/`ptr.from_u64 T 0` 产生 null；`ptr.is_null` 只检查地址位。null 可以比较、转换和传给 C，但 `ptr.load`/`ptr.store` 解引用 null 为 UB。C 指针返回值可能为 null，安全包装函数必须检查。
9. **空聚合/填充**：`repr(C)` 结构体的填充字节内容不确定；`ptr.load` 不读取整个结构体的填充。`make` 构造的聚合填充字节不保证可比较；不能用原始字节比较判断两个聚合是否相等。
10. **效果与审计**：原始操作不新增效果位，但属于不安全边界，必须记录到构建审计的不安全操作清单中；安全包装函数的验证责任由包装函数承担，验证器不对其逻辑正确性背书。

## 5. 检查与诊断
### 5.1 检查器与验证器规则
前端 `src/text/frontend.c` 与 `src/validate/check.c` 负责解析和类型检查，`src/validate/validate.c` 负责不安全上下文、初始化和逃逸规则；`.anlir` 直接输入也必须经过同样的 Core 检查。

- **类型解析**：解析 `(rawptr T)` / `(rawptr-mut T)` 并在前端打印/降级时映射为 Core `(ptr T)` / `(ptr-mut T)`；`T` 不得为 `unit`、函数值、控制/所有权类型、字符串、向量或普通未标注布局结构体（`E_TYPE_INVALID`）。Core 文本继续接受 `(ptr T)` / `(ptr-mut T)`，拒绝 `(ptr-const T)`（仅 `.anlbind` 可用）。
- **不安全上下文**：每个原始操作和含指针聚合的读写/构造/字段读取都必须位于 `(unsafe ...)` 内，或所在函数声明 `(safety unsafe)`；否则报 `E_UNSAFE_CONTEXT`。`call.extern`/`call.fnptr` 等 FFI 入口沿用现有 `E_EXTERN_UNSAFE`/`E_UNSAFE_CONTEXT` 规则。
- **类型匹配**：`ptr.load` 的 `P` 必须是原始指针且目标 `T` 在允许白名单内，结果类型为 `T`；`ptr.store` 的 `P` 必须是 `(rawptr-mut T)`，`V` 必须匹配 `T`，把只读 `(rawptr T)` 传给 store 报 `E_TYPE_MISMATCH`；`ptr.offset` 偏移量必须是 `i64`；`ptr.to_u64` 只接受原始指针；`ptr.from_u64` 的整数必须是 `u64`；`ptr.is_null`/`eq`/`ne` 的操作数必须是兼容的原始指针。错误报 `E_TYPE_MISMATCH`。
- **单向弱化**：在赋值/初始化、实参、`make` 字段初始化、FFI 参数位置，允许 `(rawptr-mut T)` 匹配期望 `(rawptr T)`；反向、目标类型不同（即使大小相同）均报 `E_TYPE_MISMATCH`。
- **聚合限制**：普通结构体字段、枚举载荷、`(result T)`、`(shared T)`、引用/切片元素中出现原始指针，或安全函数签名中出现原始指针/含指针聚合（`own` 私有载荷除外），报 `E_TYPE_INVALID`。`(export c)` 安全函数签名出现原始指针同样报 `E_TYPE_INVALID`。
- **布局内建**：`sizeof`/`alignof`/`offsetof` 的操作数必须是布局已知类型；`offsetof` 的 `TYPE` 必须声明 `(repr c)`（可带 packed），`FIELD` 必须是其直接字段，否则报 `E_TYPE_INVALID`；未知类型/字段名按名字解析报 `E_UNKNOWN_NAME`。内建在前端折叠为 `(const u64 N)`，但 Core 检查仍应验证折叠值来自合法的布局类型。
- **位置与初始化**：`ptr.addr`/`addr` 的 `PLACE` 必须是可寻址位置（`$name` 及字段/固定数组下标投影）；对临时值、常量、函数值、非位置表达式取地址报 `E_PLACE_INVALID`；对未初始化位置取地址或读写已移动/部分移动位置报 `E_INIT_READ`/`E_PARTIAL_MOVE`；`ptr.addr` 的基位置不能是 `(deref ...)`（v1 只支持局部/参数/字段/固定数组下标）。
- **逃逸检查**：检查器为 `addr` 结果记录帧来源标记；帧来源指针出现在 `return` 值中报 `E_REGION_ESCAPE`；通过 `set`/`store` 写入静态聚合或逃逸分配的路径保守拒绝（`E_REGION_ESCAPE`）；传给 FFI 调用视为调用期借用，不报错但记录到审计不安全清单。
- **效果**：不改变现有 V11/V12 效果检查；`call.extern` 声明效果超出调用者报 `E_EFFECT_MISMATCH`，绑定本身的效果与声明不一致按现有 `E_FFI_EFFECT` 处理。
- **FFI ABI**：原始指针作为实参/返回值与 `.anlbind` 指针类型匹配；原始指针到 `(ptr T)`/`(ptr-const T)` 的映射遵循第 2.1 节，只读到可写的实参报 `E_TYPE_MISMATCH`；`repr(C)` 结构体与 `.anlbind` 结构体按布局兼容性校验，不一致报 `E_FFI_ABI`。
- **所有权与 Copy**：原始指针是 Copy，不产生 `drop` 义务；显式 `drop` 报 `E_LINEAR_DROP`；`copy` 一个原始指针不消费来源位置；指针临时值可不消费。

### 5.2 错误码表
下表全部复用 `include/anlangc/diag.h` 现有错误码；本设计不新增错误码。

| 情形 | 错误码 | 规则/阶段 |
|---|---|---|
| 在安全函数中未包 `(unsafe ...)` 使用原始操作；读写/构造含指针聚合未在不安全上下文；不安全函数调用不在 unsafe 中 | `E_UNSAFE_CONTEXT` | 验证器不安全上下文规则 |
| 原始指针类型/含指针聚合出现在安全函数签名、普通结构体字段、枚举载荷、`(result T)`、`(shared T)`、引用/切片元素；安全 `(export c)` 签名带原始指针；非法指针目标类型；`ptr.load`/`ptr.store` 使用非法 `T` 白名单 | `E_TYPE_INVALID` | 类型检查 `TYPE` |
| `ptr.store` 的目标是只读 `(rawptr T)`；`ptr.load`/`ptr.store` 的值类型不匹配；`ptr.offset` 偏移不是 `i64`；`ptr.to_u64`/`ptr.from_u64`/`ptr.is_null`/`eq`/`ne` 操作数类型错误；只读指针传给可写 FFI 参数 | `E_TYPE_MISMATCH` | 类型检查 `TYPE` |
| `addr` 操作数不是可寻址位置（常量、调用结果、临时值等） | `E_PLACE_INVALID` | 类型/位置检查 |
| `addr` 目标位置未初始化、已移动或部分移动 | `E_INIT_READ` / `E_PARTIAL_MOVE` | 初始化与所有权检查 |
| 帧来源原始指针作为返回值逃逸，或写入静态/更长生存储 | `E_REGION_ESCAPE` | 逃逸检查 |
| 对原始指针显式 `drop` | `E_LINEAR_DROP` | 所有权验证（不可释放值） |
| 调用带 `alloc` 的 FFI 绑定而调用者未声明 `alloc`；其他效果不足 | `E_EFFECT_MISMATCH` | 效果检查 V11/V12 |
| `.anlbind` 绑定效果与调用契约不一致；绑定类型不是可表示 C 指针 | `E_FFI_EFFECT` / `E_FFI_ABI` | FFI 检查 |
| `repr(C)` 结构体与 `.anlbind` 结构体布局不匹配；`sizeof`/`alignof`/`offsetof` 使用未知布局类型；`offsetof` 字段不存在或结构体未声明 `repr(C)` | `E_FFI_ABI` / `E_TYPE_INVALID` | 布局/FFI 检查 |
| `offsetof`/`sizeof` 引用不存在的类型或字段名 | `E_UNKNOWN_NAME` | 名字解析 |
| Core 中原始指针指令未在 unsafe 上下文；`ptr.from_u64` 出现在安全函数且不在 unsafe 中 | `E_UNSAFE_CONTEXT` | 验证器 |
| Core `(ptr-const T)` 出现在 Core 文本或非法 `ptr.*` 形式/结果形状错误 | `E_TYPE_INVALID` | Core 文本解析与检查 |

### 5.3 错误消息要求
诊断沿用现有 `ANL_DIAG` 结构，必须包含稳定错误码、规则编号（类型 `TYPE`、不安全上下文 `UNSAFE`、逃逸 `REGION`、FFI `FFI`）、源位置节点与跨模块源映射，并说明期望值与实际值。示例：

```text
E_UNSAFE_CONTEXT [UNSAFE] at 7:5: raw pointer operation requires unsafe context: ptr.load
E_TYPE_INVALID [TYPE] at 3:18: raw pointer types are not allowed in a safe function signature
E_TYPE_MISMATCH [TYPE] at 9:12: ptr.store requires (rawptr-mut u32), got (rawptr u32)
E_PLACE_INVALID [TYPE] at 12:14: addr requires a place, got a temporary value
E_REGION_ESCAPE [REGION] at 18:9: raw pointer to frame local x cannot escape the current function
E_FFI_ABI [FFI] at 21:5: repr(C) struct header layout does not match binding type example.raw.header
```

布局错误消息可以列出期望/实际的大小、对齐和字段偏移。不得把宿主原始地址、分配编号或内部索引放入诊断；解释器运行时陷阱消息除外（第 7 节，使用稳定分类名和模拟地址/分配编号）。同名根因的级联错误合并，诊断顺序按函数、基本块、节点和错误码确定性排序。

## 6. Core IR 表示与降级
### 6.1 Core 类型与类型声明扩展
- Core 复用已有 `(ptr TYPE)` 与 `(ptr-mut TYPE)`，不新增类型名；它们属于 Copy，语义类别沿用现有 `ANL_SEM_PTR` / `ANL_SEM_PTR_MUT`，不参与 Droppable/Linear 分类之外的区域/贷款分析。`type_is_copy` 对两者返回真，`type_is_shareable` 拒绝，`drop` 被拒绝。
- 含指针聚合仍用命名结构体类型表示，检查器递归判断其字段是否含 `(ptr ...)`/`(ptr-mut ...)`；`(shared T)` 递归拒绝原始指针字段，`(own T)` 允许。
- Core 类型声明新增布局标注（**本设计新增**）：

```text
(type struct NAME (repr c) (field FIELD TYPE)...)
(type struct NAME (repr c packed) (field FIELD TYPE)...)
```

没有 `(repr ...)` 的 `(type struct NAME ...)` 保持现有 AnLang 布局语义，不参与 `sizeof`/`offsetof`/原始内存布局计算。Core 文本规范打印保留 `(repr c)` 与 `(repr c packed)` 标注；`.anl` 与 Core 使用相同结构体类型声明形式。

- 布局内建在前端降级为 `(let %N (const u64 VALUE))`，Core 中没有单独的 `sizeof`/`offsetof` 指令；验证器通过类型声明确认该常量合法，Core 文本直接写 `(const u64 VALUE)` 即可。

### 6.2 Core 指令（本设计新增）
| 形式 | 结果类型 | 效果 | 说明 |
|---|---|---|---|
| `(ptr.addr PLACE)` | `(ptr-mut T)` | 无 | `PLACE` 是核心位置 `$name`、`(field place F)` 或 `(index place N)`；要求位置已初始化且基位置不是 `(deref ...)`。必须写成 `(let %N (ptr.addr ...))`；不安全上下文 |
| `(ptr.load %p)` | `T` | 无 | `%p` 类型为 `(ptr T)` 或 `(ptr-mut T)`；`T` 为标量/原始指针；要求不安全上下文；结果必须写成 `(let %N ...)` |
| `(ptr.store %p %v)` | 无 | 无 | `%p` 必须为 `(ptr-mut T)`，`%v` 类型为 `T`；直接作为无结果指令，不写 `let`；不安全上下文 |
| `(ptr.offset %p %off)` | 与 `%p` 相同 | 无 | `%off` 类型为 `i64`，单位字节；不改变指针类型；不安全上下文 |
| `(ptr.to_u64 %p)` | `u64` | 无 | `%p` 为原始指针；不安全上下文 |
| `(ptr.from_u64 TYPE %n)` | `(ptr-mut TYPE)` | 无 | `TYPE` 是指针目标类型；`%n` 为 `u64`；不安全上下文 |
| `(ptr.null TYPE)` | `(ptr-mut TYPE)` | 无 | 产生全零原始指针；不安全上下文 |
| `(ptr.is_null %p)` | `bool` | 无 | `%p` 为原始指针；不安全上下文 |
| `(ptr.eq %a %b)` | `bool` | 无 | 两个操作数目标类型相同（允许 `ptr-mut` 弱化到 `ptr`），比较地址位；不安全上下文 |

规则补充：

- 上述指令在 `(safety unsafe)` 函数内可省略 `unsafe` 包装；在安全函数内必须写成 `(let %N (unsafe (ptr.load ...)))` 或 `(unsafe (ptr.store ...))` 等现有 `unsafe` 包装形式，且不允许嵌套 `unsafe`。
- `ptr.from_u64`/`ptr.null` 的类型参数是目标类型而不是完整指针类型；结果类型为 `(ptr-mut TYPE)`，可经核心类型匹配规则弱化为 `(ptr TYPE)`。
- 操作数要求：`ptr.addr` 的 `PLACE` 根为局部 `$name`；`ptr.load`/`ptr.store`/`ptr.offset`/`ptr.to_u64`/`ptr.from_u64`/`ptr.null`/`ptr.is_null`/`ptr.eq` 的操作数都是临时值或位置读取结果，按现有 `copy`/`move` 规则使用。非 `unit` 结果不能丢弃，`ptr.store` 不能作为 `let` 右侧。
- 所有原始指针指令都不要求 `alloc` 效果；进入不安全上下文不允许跳过类型、效果、初始化和普通调用边界检查。

### 6.3 `.anl` 到 Core 的降级映射
```text
.anl 形式                          Core 文本
-------------------------------------------------------------------
(rawptr T) / (rawptr-mut T)        (ptr T) / (ptr-mut T)
(addr PLACE)                       (let %t (unsafe (ptr.addr PLACE_CORE)))   ; 安全函数内
                                   (let %t (ptr.addr PLACE_CORE))            ; unsafe 函数内
(ptr.load P)                       (let %t (ptr.load %p))
(ptr.store P V)                    (ptr.store %p %v)                         ; 无结果指令
(ptr.offset P N)                   (let %t (ptr.offset %p %n))
(ptr.to_u64 P)                     (let %t (ptr.to_u64 %p))
(ptr.from_u64 T N)                 (let %t (ptr.from_u64 T %n))
(ptr.null T)                       (let %t (ptr.null T))
(ptr.is_null P)                    (let %t (ptr.is_null %p))
(eq A B) / (ne A B)                (let %t (ptr.eq %a %b)) / (not (ptr.eq ...))
(sizeof T)                         (let %t (const u64 SIZE))
(alignof T)                        (let %t (const u64 ALIGN))
(offsetof T F)                     (let %t (const u64 OFFSET))
```

- `PLACE` 的 `.anl` 写法 `x` / `(get s f)` 降级为 Core 的 `$x` / `(field $s f)`；固定数组下标投影在 Core 中写作 `(index $a N)`。
- `(eq ...)`/`(ne ...)` 的指针比较在 Core 中统一降为 `(ptr.eq ...)`，`ne` 再沿用现有 `not` 的布尔取反降级；不引入新的比较操作码。
- 前端 `type_is_copy_expr` 必须把 `(rawptr T)`/`(rawptr-mut T)` 归为 Copy，`type_is_droppable_expr` 不得自动插入 `drop`；含指针聚合的自动移动/释放规则按结构体字段类型处理，原始指针字段本身不触发目标释放。
- 导入展开 `src/text/anl_imports.c` 的递归类型重写必须识别 `(rawptr ...)`/`(rawptr-mut ...)`，并保留 `(repr c)`/`(repr c packed)` 标注；对安全函数签名中的原始指针在导入展开后仍由检查器拒绝。

### 6.4 降级示例
源程序片段（完整程序见第 3.3 节）：

```text
(let x (const u32 10))
(let p (unsafe (addr x)))
(let q (unsafe (ptr.offset p (const i64 0))))
(unsafe (ptr.store q (const u32 42)))
(let y (unsafe (ptr.load q)))
(return y)
```

对应 Core：

```text
(anlir 1
  (module example.raw_memory)
  (functions
    (fn main
      (params)
      (ret u32)
      (effects)
      (locals (x u32) (p (ptr-mut u32)) (q (ptr-mut u32)) (y u32))
      (blocks
        (block @entry
          (let %0 (const u32 10))
          (store $x %0)
          (let %1 (unsafe (ptr.addr $x)))
          (store $p %1)
          (let %2 (copy $p))
          (let %3 (const i64 0))
          (let %4 (unsafe (ptr.offset %2 %3)))
          (store $q %4)
          (let %5 (copy $q))
          (let %6 (const u32 42))
          (unsafe (ptr.store %5 %6))
          (let %7 (copy $q))
          (let %8 (unsafe (ptr.load %7)))
          (store $y %8)
          (let %9 (copy $y))
          (return %9)))))
```

## 7. 解释器与 LLVM 后端
### 7.1 参考解释器：模拟平坦地址空间
解释器不把原始指针表示为宿主裸指针，而维护一个进程内的模拟平坦地址空间和分配表：

```text
allocation := { id, base, size, align, generation, state(alive|freed|closed),
                origin(frame|own|region|static|ffi_shadow), initialized_bytes }
```

- `base` 是按对称/请求对齐选取的单调递增模拟地址，分配之间保留不可访问的间隔，0 保留给 null；同一进程内不复用地址，因此 stale 指针一定能命中已标记 `freed`/`closed` 的条目。`generation` 用于诊断和内部一致性校验，指针值本身只保存 `u64` 地址。
- 每个局部槽、参数、结构体/数组聚合、`own`/`shared` 载荷、区域分配、静态数据以及显式建模的 FFI 缓冲区都在分配表登记大小、对齐和来源；`addr` 把位置解析为 `base + offset`。
- `ptr.offset` 按有符号字节偏移计算地址，检查地址位回绕（回绕立即作为运行时陷阱或 UB 行为）；不检查越界。`ptr.to_u64`/`ptr.from_u64` 只改变整数/地址位表示；`ptr.null` 产生 0；`ptr.is_null` 与 `ptr.eq` 比较地址位。
- `ptr.load`/`ptr.store` 在访问前依次检查：地址非 0 且位于表中某个条目的范围内；条目状态为 `alive`；`offset + sizeof(T) <= size`；`address % alignof(T) == 0`；访问字节均已初始化（写入时按字节标记初始化；`ptr.store` 不初始化未写的相邻/填充字节）。违反时抛出**解释器运行时陷阱**，不崩溃宿主进程。
- 运行时陷阱消息使用稳定分类前缀和模拟信息，例如：
  - `raw memory error: null dereference`
  - `raw memory error: out-of-bounds access at offset ... (allocation #...)`
  - `raw memory error: misaligned access for u32 (alignment 4)`
  - `raw memory error: use after free (allocation #... freed)`
  - `raw memory error: read of uninitialized memory`
  这些陷阱不是静态错误码，不走 `ANL_DIAG` 错误码表；CLI 以失败退出并输出分类消息，消息中不包含宿主真实地址。
- 来自 C FFI 的指针：解释器把落在已登记 AnLang 分配范围内的 C 返回值关联回该分配并正常校验；对于指向 C 自有内存、不在任何已登记分配中的外部指针，解释器只允许比较、判空、整数转换、`ptr.offset` 和原样传回 FFI，遇到 `ptr.load`/`ptr.store` 时抛出 `raw memory error: unknown external allocation`，避免用模拟地址直接访问宿主内存。需要解释器运行的正例由绑定把数据写进 AnLang 提供的缓冲区；直接解引用 C 自有内存的用例只要求原生后端（第 10 节）。
- 指针的 Copy/存储/聚合读写只是复制地址位；解释器不对指针本身做所有权或 drop 处理；显式 `drop` 由静态检查拒绝。
- 解释器不能动态检测的 UB（逃逸帧地址、effective type 错误、并发数据竞争）仍按第 4 节由不安全契约负责；解释器只承诺对空值、越界、未对齐、释放后使用、未初始化和未知外部分配的干净诊断。

### 7.2 LLVM 后端降级
| Core | LLVM |
|---|---|
| `(ptr T)` / `(ptr-mut T)` | opaque `ptr`（指针宽度由目标数据布局决定） |
| `(ptr.addr PLACE)` | 对局部 `alloca`/静态全局/字段或数组 `getelementptr` 取地址；被取地址的局部必须在预扫描中保留 `alloca`，不得 SSA 提升 |
| `(ptr.offset %p %off)` | `getelementptr i8, ptr %p, i64 %off`（**不加 `inbounds`**，避免越界偏移成为优化器 UB） |
| `(ptr.load %p)` | `load T, ptr %p, align ALIGN(T)`；显式 `align` 等于目标 ABI 算出的 `alignof(T)` |
| `(ptr.store %p %v)` | `store T %v, ptr %p, align ALIGN(T)` |
| `(ptr.to_u64 %p)` | `ptrtoint ptr %p to i64` |
| `(ptr.from_u64 TYPE %n)` | `inttoptr i64 %n to ptr` |
| `(ptr.null TYPE)` | `null`（类型 `ptr`） |
| `(ptr.is_null %p)` | `icmp eq ptr %p, null` |
| `(ptr.eq %a %b)` | `icmp eq ptr %a, %b` |

规则与策略：

- `ptr.addr` 对结构体字段使用 `getelementptr inbounds %struct.NAME, ptr %slot, i32 0, i32 FIELD_INDEX`；这里的字段 GEP 可以使用 `inbounds`，因为字段索引由检查器保证合法；`ptr.offset` 永远不使用 `inbounds`。固定数组下标同理使用静态合法下标。
- `repr(C)` 普通结构体按声明字段类型发射 LLVM 结构体，用目标数据布局保证字段偏移与 `TARGET_ABI.md` 第 4 节算法一致；`repr(C) packed` 结构体发射 LLVM packed 结构体 `<{ ... }>` 或等效按字节布局，字段访问使用 `extractvalue`/`insertvalue` 或带 `align 1` 的字节拷贝，绝不对 packed 字段假设自然对齐。后端启动时校验 LLVM 目标数据布局与 ABI 描述一致，不一致则拒绝编译。
- `bool` 在原始内存中占 1 字节且只允许 0/1：`ptr.store` 发射 `zext i1 to i8`；`ptr.load` 发射 `load i8` 后规范化/检查，不直接发射 `load i1` 以免产生 poison。整数和浮点按目标大小/对齐直接 load/store；指针类型按 `ptr` 宽度 load/store。
- **poison 与 `freeze` 策略**：原始操作本身是 UB 边界，后端不得通过 `freeze` 把 null 解引用、越界、未对齐或释放后访问变成确定行为，不得为原始指针加 `nonnull`、`dereferenceable`、`align` 强于自然对齐、`noalias` 或 TBAA `!tbaa` 元数据。`freeze` 只允许用于与原始操作无关、且不会掩盖 UB 的普通 SSA 值合并；不得对 `ptr.load` 的结果或 `ptr.offset` 地址插入 `freeze` 来抑制 poison。测试正例不得依赖未初始化字节、填充字节或超出对象范围的 GEP。
- `inttoptr`/`ptrtoint` 只出现在 `ptr.from_u64`/`ptr.to_u64` 的降级中；其他内部 helper（如 `bytes.*` 的句柄转换）保持现有实现不变，不借此暴露新的用户表面。空指针值使用 LLVM `null`，比较使用 `icmp eq/ne ptr`，不进行整型转换。
- 调用约定：原始指针按 `ptr` 参数传递，与 `.anlbind` C 指针 ABI 一致；`call.extern`/`call.fnptr` 的外部签名由绑定类型生成，不因为语言侧是 `(rawptr ...)` 而改变 ABI。

### 7.3 双后端一致性策略
- 正例（所有访问都合法且不依赖未初始化/填充字节）要求解释器 `anlangc run` 与原生 `anlangc native-run` 的 stdout 和返回码完全一致。
- 静态负例要求 `anlangc check --json` 和原生入口在检查/验证阶段以相同错误码失败，不进入执行。
- 运行时 UB 负例只要求解释器给出第 7.1 节的分类陷阱；原生后端按 UB 处理，不作为双后端等价断言（必要时可用 ASan 辅助确认越界/释放后使用不会静默成功）。解释器检测到的 UB 不得出现在任何正例中。
- C 自有内存指针解引用、库回调、真实系统调用结构体写入等依赖宿主 C 运行时的用例由原生后端验证；解释器覆盖模拟缓冲区写入和布局/地址计算。

## 8. `repr(C)` 与 packed 结构体
### 8.1 类型声明
在 `.anl` 和 Core 中，结构体在名字之后、字段之前使用布局标注（**本设计新增**）：

```text
(type struct header (repr c)
  (field magic u32)
  (field length u32)
  (field next (rawptr-mut header)))

(type struct packed_pair (repr c packed)
  (field tag u8)
  (field value u32))
```

- 不带 `(repr ...)` 的结构体保持现有 AnLang 布局，不是布局已知类型：不能用于 `sizeof`/`alignof`/`offsetof`、原始指针目标或 `.anlbind` 布局兼容校验。
- `(repr c)` 和 `(repr c packed)` 只允许用于结构体；不能写在枚举、别名或函数上。未知布局标记、重复标注报 `E_TYPE_INVALID`。
- `.anlbind` 绑定语法保持不变；`.anlbind` 的结构体/联合体布局继续由 `TARGET_ABI.md` 计算，`layout-check` 校验字段偏移/大小/对齐。v1 的 `.anlbind` 不新增 packed 字段；C 侧 packed 结构体在后续规范扩展前通过 C 中间层访问，或仅作为 AnLang 内部 `(repr c packed)` 类型使用。

### 8.2 布局算法
- 普通 `(repr c)` 布局完全采用 [目标 ABI 描述格式](TARGET_ABI.md) 第 4 节的 `layout-version 1` 算法：标量大小/对齐取自当前目标 ABI 描述，指针大小/对齐取自 `pointer` 字段；字段按声明顺序放在不小于当前偏移且对齐到字段对齐的位置，结构体对齐为字段对齐最大值，最终大小向上取整到结构体对齐。字段不重排、不重排尾部，不使用位域/匿名成员/零大小成员。当前编译目标没有可用 ABI 描述时，使用该布局标注/内建报 `E_FFI_ABI`。
- `(repr c packed)` 使用顺序打包规则：字段从偏移 0 起按声明顺序直接连续放置（每个字段占其 `sizeof` 字节，不插入字段间填充），结构体对齐恒为 1，大小等于各字段大小之和，无尾部填充；嵌套 `(repr c)` 字段自身保持其内部布局和大小，但在 packed 外层中不再按字段自身对齐取整。字段偏移仍记录原始声明字段的起点。
- packed 结构体字段的地址可能不满足字段自然对齐。安全代码读取 packed 字段（`get`）必须由编译器降级为按字节组装/拆分的拷贝，不得发射自然对齐的 load/store；`addr` 取得 packed 字段地址后，按目标类型 `T` 的 `ptr.load`/`ptr.store` 仅在地址实际满足 `alignof(T)` 时合法（通常不满足，属 UB）。需要字节访问时用 `(rawptr u8)` 视图。
- 结构体/联合体/数组内部的填充字节内容不保证为 0，不保证可比较，不得作为 ABI 数据读取；解释器为确定性可填入固定模式，但程序不得依赖。

### 8.3 字段类型限制（阶段 1）
`(repr c)` / `(repr c packed)` 字段只允许：

- Copy 标量：`bool`、`i8`/`u8`/`i16`/`u16`/`i32`/`u32`/`i64`/`u64`、`f32`/`f64`；
- 原始指针 `(rawptr T)` / `(rawptr-mut T)`（`T` 按第 2.4 节；通过指针递归合法）；
- 固定数组 `(array T N)`，元素类型为上述标量、原始指针或嵌套 `(repr c)` 结构体，`N > 0`；
- 嵌套 `(repr c)` / `(repr c packed)` 结构体（按值内嵌）。

阶段 1 拒绝：`i128`/`u128`、`bool` 以外的非 C 布局类型、`string`、函数值、向量、`own`/`shared`/引用/切片/`result`、区域令牌、枚举、联合体、未标注 `repr(C)` 的结构体、动态长度数组和零长数组。字段类型错误报 `E_TYPE_INVALID`。

按值传递限制：

- 布局内建、`addr`、字段投影和含指针聚合的按值复制覆盖上述所有嵌套类型。
- 跨 C ABI 按值传参/返回结构体仍遵循 [C 互操作与动态库](C_FFI.md) 的分阶段限制：当前仅对目标 ABI 后端已验证的标量、指针和普通单层 `repr(C)` 聚合开放；嵌套结构体按值分类、复杂聚合和联合体在 ABI 分类表完成前拒绝或要求通过指针传递（`E_FFI_ABI`/`E_UNSUPPORTED`）。把 AnLang `(repr c)` 结构体的指针传给 C 的 `(ptr struct_x)` 时，只要求 C 侧把它当指针使用；若按 `.anlbind` 结构体布局校验（`layout-check` 或显式布局兼容检查），大小/对齐/字段偏移不一致报 `E_FFI_ABI`。现有 `ffi.make`/`ffi.get` 对嵌套聚合字段映射的限制按 `ANL_FORMAT.md` 第 7 节保持不变。

### 8.4 大小、对齐与偏移内建
- `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 在 `.anl` 中作为 `u64` 常量表达式使用，可在 `let`、算术表达式、`return` 和 `const u64` 上下文出现；前端按当前目标 ABI 计算并降级为 `(const u64 N)`。
- `TYPE` 限于标量、原始指针、固定数组、`(repr c)`/`(repr c packed)` 结构体和含指针聚合；`offsetof` 的 `TYPE` 必须是 `repr(C)` 结构体且 `FIELD` 是其直接字段。嵌套字段偏移用多个 `offsetof` 相加得到。
- 这些内建不需要 `unsafe`、不产生运行时指令；`fmt` 保留原形，不折叠成魔法数字，便于审查。后端/解释器不直接实现它们，避免两套布局算法漂移。

## 9. FFI 与安全边界
### 9.1 `call.extern` / `call.fnptr` 的参数与返回
- 绑定参数类型 `(ptr-const T)` 在语言侧匹配 `(rawptr T)`，也接受 `(rawptr-mut T)` 的单向弱化；绑定参数 `(ptr T)` 在语言侧对应 `(rawptr-mut T)`，只读 `(rawptr T)` 实参报 `E_TYPE_MISMATCH`。绑定返回值 `(ptr T)`/`(ptr-const T)` 分别产生 `(rawptr-mut T)`/`(rawptr T)`，可包含 null。
- `call.extern BINDING FN args...` 与 `call.fnptr PTR args...` 仍只能出现在不安全上下文；绑定声明的效果必须由调用者声明覆盖，带 `alloc` 的绑定（如分配函数）要求调用者声明 `alloc`，否则报 `E_EFFECT_MISMATCH`。绑定作者的效果断言沿用现有 `E_FFI_EFFECT`/审计规则。
- 普通 AnLang 值不会自动转换为指针：`string` 不隐式转成 `(rawptr u8)` 或 C `char *`；需要把缓冲区传给 C 时，安全包装函数应使用 `repr(C)` 局部结构体/固定数组或带长度与地址获取操作的缓冲区 API；Core 提供 `bytes.new_from_raw`/`bytes.append_raw`/`bytes.copy_to_raw` 作为原始内存与拥有 `bytes` 缓冲之间的桥接原语（同样要求 `unsafe` 上下文和 `alloc` 效果，见 [C_FFI.md](C_FFI.md) 第 7 节与 [STDLIB.md](STDLIB.md)），并确保传给 C 的指针在调用期间地址稳定且不被移动。
- `.anlbind` 函数接收 `(ptr struct_x)` 时，语言侧只能传原始指针；如果该指针来自 AnLang `(repr c)` 结构体，不要求绑定声明同名结构体，若做布局兼容检查则比较大小、对齐和字段偏移。按值传结构体仍受第 8.3 节限制。
- FFI 不会隐式接管或释放指针：调用只传递地址位；C 是否保存指针、是否释放内存由绑定契约和包装函数负责。

### 9.2 安全包装函数的写法
安全包装函数对外只暴露安全类型：整数、`bool`、`string`、固定数组、`Result` 构成的检查结果、不含原始指针的 `(repr c)` 值，或由模块定义的拥有句柄。原始指针只出现在包装函数内部的不安全块或私有 `(safety unsafe)` 辅助函数中。

包装步骤：

1. 在入口校验所有安全输入（长度、范围、编码、句柄有效性）；生成或取得缓冲区时保证大小计算不溢出（使用检查算术或显式上界）。
2. 在 `(unsafe ...)` 中取得/接收原始指针，立即检查 `(ptr.is_null P)`、长度、对齐和边界（`P` 与长度必须来自同一次分配；不能只比较整数地址做泛化范围证明）。
3. 用 `(sizeof ...)`、`(offsetof ...)` 与目标 ABI 匹配的结构体布局构造 C 需要的参数；对需要写的结构体先初始化或由 C 完整写入，避免把未初始化字节当结果读取。
4. 调用 `call.extern`/`call.fnptr`，把 C 错误码或线程局部错误状态转换为安全错误值；必要时清空旧错误状态。
5. 返回前释放拥有的临时资源并确保 C 不保留指向栈上/临时缓冲区的指针；如果 C 保存了指针，必须把内存改为独立拥有分配并记录释放函数与关闭时机。
6. 不把原始指针、含指针聚合或 `(ptr ...)` 类型的值放进安全函数的参数/返回类型；不把 `.anlbind` 指针直接返回给安全调用者。

示例（示意，`example.libc` 绑定提供 `stat` 和 `free` 等符号）：

```text
(fn read_size_safe
  (params (path string))
  (ret (result u64))
  (effects io alloc)
  (let buf (make stat_buf (field size (const u64 0)))) ; repr(C) 局部缓冲区
  (let p (unsafe (addr buf)))
  (let rc (unsafe (call.extern example.libc stat path p)))
  (if (ne rc (const i32 0))
      (return (make result err ...))
      (do
        (let sz (unsafe (ptr.load (ptr.offset p (offsetof stat_buf size)))))
        (return (result.ok sz)))))
```

实际实现中 `stat` 的工作缓冲区和错误码映射由绑定和包装层完整定义；示例重点是原始指针在 `unsafe` 块内取得并仅在调用期间借用，安全签名不出现原始指针。C 返回的堆内存必须由同一 C 库的释放函数回收，禁止交给 AnLang 分配器或假设与 AnLang 内存可互换释放。

### 9.3 所有权与 C/AnLang 分配边界
| 来源 | 所有权与释放 | 安全包装策略 |
|---|---|---|
| AnLang 局部/帧缓冲（`repr(C)` 结构体、固定数组） | 随栈帧结束；`addr` 仅调用期借用 | 可传给不保存指针的 C 函数；不得让 C 保存或返回该指针 |
| AnLang `own` 载荷 | `own` 拥有；`own.drop`/`own.take` 后失效 | 可取得载荷内地址并在 `own` 存活期间传给 C；C 不得保存超过句柄生命周期 |
| AnLang 区域/共享/引用/切片 | 原有生命周期规则 | 原始指针不能把区域/贷款权利带出；不得用原始指针绕过贷款规则访问可变别名之外的数据 |
| C 库分配（`malloc`/`mmap` 等） | C 库所有，必须用对应释放函数回收；不能转成 `own T`、引用或切片 | 包装成模块私有句柄，句柄持有原始指针与长度；关闭函数调用 C 释放函数后使句柄失效；安全调用者永远拿不到指针值或 `(rawptr ...)` |
| 静态 C 数据/符号地址 | 进程生命周期或库区域生命周期 | `lib.symbol` 结果受库区域约束；静态地址仍可失效于库卸载，包装层遵守现有库区域规则 |
| C 回调传入的指针 | 由 C 调用契约定义；通常只在回调期间有效 | 回调入口立即校验空值/长度并复制为安全数据或安全句柄；不得保存裸指针而不注册生命周期 |

- `own` 包裹含指针聚合时是**拥有句柄**：安全代码只能创建、移动、传递和按模块提供的显式 `close`/`free` 函数消费它，不能读取其中原始指针字段；若库分配的内存需要专用释放函数，包装层用显式 `close` 消费句柄并调用 `call.extern` 释放，再释放自身存储，不依赖编译器自动 `drop` 调用 C 函数。
- 原始指针永远不参与自动 `drop`；把 `(rawptr ...)` 写入 `repr(C)` 字段或局部指针变量不产生所有权转移。把 AnLang 拥有值按值交给 C 后，在 AnLang 侧标记为已消费的规则仍按绑定契约执行（现有 FFI 规则不变）。
- `call.extern`/`call.fnptr` 的实参传递不隐式复制拥有值；指针实参只是地址位。C 保存指针的契约必须由包装函数显式建模，编译器只检查类型、布局、效果和不安全上下文。

### 9.4 `(export c)` 导出边界
- 接受或返回原始指针的 `(export c)` 函数必须声明 `(safety unsafe)`；安全导出函数的签名不得含原始指针。C 调用者看到的始终是 C ABI 签名，编译器不能验证 C 侧前提，因此 C 指针入口按不安全接口审计。
- 包装型 C 入口在函数体内先验证指针、长度、对齐和范围，再转换为安全值或安全句柄；验证失败返回错误码/状态码，不向 C 调用者展开语言错误或异常。
- 导出回调不得保存未经生命周期约定的裸指针；回调上下文、注销和并发规则由包装层和绑定契约负责（见 [C 互操作与动态库](C_FFI.md) 第 5、6 节）。

## 10. 测试入口与覆盖
当前测试入口为 `tests/cases/rawptr_*.anl`、`tests/rawptr_smoke.py`（`make rawptr-smoke-test`）以及 `make rawptr-layout-test`、`make rawptr-ops-test`、`make rawptr-eval-test`、`make rawptr-llvm-test` 与 `make bytes-raw-test`（对应 `tests/rawptr_layout_smoke.py`、`tests/rawptr_ops_smoke.py`、`tests/rawptr_eval_smoke.py`、`tests/rawptr_llvm_smoke.py`、`tests/bytes_raw_smoke.py`）。正例同时运行 `anlangc run` 与 `anlangc build` 产物比较 stdout/返回码，静态负例断言错误码，运行时负例运行 `anlangc run` 断言分类陷阱。解释器/原生后端均使用第 7 节的相同语义；正例不得依赖未初始化/填充字节。

### 10.1 正例（双后端输出一致）
| ID | 场景 | 断言 |
|---|---|---|
| R01 | `(addr x)` 取局部 `u32` 地址，`ptr.load`/`ptr.store` 改写 | 解释器与原生返回一致 |
| R02 | `ptr.offset` 正负偏移读写固定数组/结构体字段，`offsetof` 与偏移一致 | 两边结果一致 |
| R03 | `repr(C)` 结构体字段地址与 `sizeof`/`alignof`/`offsetof` 常量 | 两边返回值等于目标 ABI 计算值 |
| R04 | `ptr.to_u64`/`ptr.from_u64` 往返、`ptr.null`、`ptr.is_null`、`eq`/`ne` | 两边判空与比较一致 |
| R05 | `repr(C)` 含指针字段的递归结构体（如链表节点）构造/字段读取 | 两边地址与值一致，无泄露 |
| R06 | 固定数组字段地址、元素偏移和按 `u32`/`u64` 读写 | 两边结果一致 |
| R07 | `(repr c packed)` 结构体大小/偏移，安全 `get` 按字节读取字段 | 两边与布局内建一致，不触发对齐 UB |
| R08 | `(safety unsafe)` 辅助函数接收 `(rawptr-mut u32)` 并写入局部数组 | 两边结果一致；安全函数经 `unsafe` 调用 |
| R09 | 只读 `(rawptr T)` 经单向后传给只读操作与 `(ptr-const T)` FFI 参数 | 两边结果一致 |
| R10 | 含 `alloc` 效果的 C 分配/释放包装（`ffi-run` 路径），自定义安全句柄关闭后不泄露 | 原生运行与 ASan/泄漏检查通过；解释器对模拟缓冲区一致 |
| R11 | `(sizeof T)`/`(offsetof ...)` 用于溢出前长度计算并传入包装函数 | 两边返回预期 `Result` |
| R12 | 原始指针作为 Copy 值存于局部和 `repr(C)` 指针字段，多次复制/比较 | 两边结果一致，不产生 drop |

### 10.2 静态负例（`anlangc check` 与原生入口错误码一致）
| ID | 场景 | 预期诊断 |
|---|---|---|
| R13 | 安全函数中未包 `(unsafe ...)` 调用 `ptr.load`/`ptr.store`/`addr` | `E_UNSAFE_CONTEXT` |
| R14 | 安全函数签名含 `(rawptr u8)` 参数或返回类型 | `E_TYPE_INVALID` |
| R15 | 普通结构体字段、枚举载荷、`(result (rawptr u8))` 或 `(shared ...)` 含原始指针 | `E_TYPE_INVALID` |
| R16 | `ptr.store` 目标为只读 `(rawptr u32)`，或写入值类型不匹配 | `E_TYPE_MISMATCH` |
| R17 | `ptr.load` 目标为 `unit`/`string`/函数值/向量或未标注布局结构体 | `E_TYPE_INVALID` |
| R18 | `ptr.offset` 偏移量不是 `i64`；`ptr.from_u64` 整数不是 `u64`；`ptr.to_u64` 用在非指针 | `E_TYPE_MISMATCH` |
| R19 | `(addr (const u32 1))`、`(addr (call ...))` 等非位置取地址 | `E_PLACE_INVALID` |
| R20 | 对已移动/未初始化位置取地址或读写部分移动位置 | `E_INIT_READ` / `E_PARTIAL_MOVE` |
| R21 | 原始指针字段出现在安全 `(export c)` 函数签名（未标 `(safety unsafe)`） | `E_TYPE_INVALID` |
| R22 | `offsetof` 用在未标注 `repr(C)` 的结构体或不存在字段；`sizeof` 用在不透明/未知类型 | `E_TYPE_INVALID` |
| R23 | 从 unsafe 函数返回帧来源 `(addr x)` | `E_REGION_ESCAPE` |
| R24 | 对原始指针变量显式 `(drop p)` | `E_LINEAR_DROP` |
| R25 | 只读 `(rawptr u32)` 传给绑定 `(ptr u32)` 可写参数；`repr(C)` 与 `.anlbind` 布局不匹配 | `E_TYPE_MISMATCH` / `E_FFI_ABI` |
| R26 | 调用带 `alloc` 的 FFI 绑定但调用者声明 `(effects io)` | `E_EFFECT_MISMATCH` |
| R27 | Core 文本 `(ptr-const T)` 或非法 `ptr.*` 指令形状 | `E_TYPE_INVALID` |

### 10.3 运行时陷阱（解释器）
| ID | 场景 | 解释器期望 |
|---|---|---|
| R28 | `(ptr.from_u64 u32 (const u64 0))` 后 `ptr.load` | `raw memory error: null dereference`，进程干净失败 |
| R29 | `ptr.offset` 越过局部数组/聚合末尾后读写 | `raw memory error: out-of-bounds access` |
| R30 | 对 `u32` 指针按 `i64 1` 偏移后 `ptr.load` | `raw memory error: misaligned access` |
| R31 | 经取地址写入长期保留的指针，源分配释放/关闭后读取 | `raw memory error: use after free`（随 `own.drop`/区域关闭完成） |
| R32 | `ptr.load` 从未初始化分配读取 | `raw memory error: read of uninitialized memory` |
| R33 | 解引用未登记的 C 自有外部指针（解释器路径） | `raw memory error: unknown external allocation` |

### 10.4 构建与 sanitizer 期望
- 正例在 `make test`、解释器与原生后端都通过；不代表 UB 的负例只在解释器或检查阶段断言。
- 涉及 C 分配/释放的正例必须保证成功、错误和提前返回路径都释放；`make sanitize`（ASan+UBSan）下无越界、对齐、未定义行为和泄漏报告；解释器自身运行不得因模拟地址访问宿主崩溃。
- 新增 `tests/cases/rawptr_*.anl` 后按需加入 `tests/consistency.py` 固定程序列表，但不得放宽现有基线；实现完成后运行 `make consistency-test`、`make sync-test`、`make fnvalue-test` 保持通过。
- 不允许用削弱所有权/效果/验证器检查或关闭 ASan 来让负例通过。

## 11. 实现清单与拆分
### 11.1 文件入口
| 文件 | 需要改动 |
|---|---|
| `src/text/parser.c` | Core 类型声明解析 `(repr c)`/`(repr c packed)`；类型校验继续接受 `(ptr T)`/`(ptr-mut T)` 并拒绝 Core 中的 `(ptr-const T)`；Core 文本指令表新增 `ptr.addr/load/store/offset/to_u64/from_u64/null/is_null/eq` 形状和结果规则；不安全上下文标记。 |
| `src/text/frontend.c` | 解析 `(rawptr T)`/`(rawptr-mut T)`、结构体 `(repr ...)` 标注、`(safety unsafe)` 函数标记与 unsafe 规则；解析/折叠 `sizeof`/`alignof`/`offsetof`；实现 `addr`/`ptr.*`/指针 `eq`/`ne` 的降级和类型检查；`type_is_copy_expr`/`type_is_droppable_expr` 处理原始指针与含指针聚合；维护帧来源逃逸标记与位置校验。 |
| `src/text/anl_imports.c` | 模块合并时递归重写 `(rawptr ...)`/`(rawptr-mut ...)` 与 `(repr ...)` 结构体标注，保留 `(safety unsafe)`，确保导入后的类型和布局与源模块一致。 |
| `src/validate/check.c` | 扩展语义类型解析（复用 `ANL_SEM_PTR`/`ANL_SEM_PTR_MUT` 并补充只读/可写约束、单向弱化、含指针聚合可达性、布局已知性判断）；计算/缓存 `repr(C)`/packed 布局与 `sizeof`/`alignof`/`offsetof`；实现第 5 节类型检查与诊断；校验 FFI 布局兼容和指针 ABI 匹配。 |
| `src/validate/validate.c` | 新增 `ptr.*` 指令的不安全上下文检查（`E_UNSAFE_CONTEXT`）、位置合法性、初始化/移动检查、帧来源逃逸检查（`E_REGION_ESCAPE`）、Copy/不 drop 规则和效果规则；确认含指针聚合不违反 `shared` 约束。 |
| `src/eval/eval.c` | 实现第 7.1 节模拟平坦地址空间、分配表（base/size/align/generation/state/初始化位）、原始指令求值、运行时陷阱诊断、外部分配策略；确保 `addr` 与普通局部/聚合/own/区域/静态分配登记一致。 |
| `src/backend/llvm.c` | `lltype` 映射原始指针为 `ptr`；布局标注生成普通或 packed LLVM 结构体；实现 `ptr.addr`/`load`/`store`/`offset`/`to_u64`/`from_u64`/`null`/`is_null`/`eq`；被取地址局部保留 `alloca`；显式 `align`、无 `inbounds` 的 `ptr.offset`、无 `noalias`/`nonnull`/`freeze` 掩盖 UB 策略；校验目标数据布局与 ABI。 |
| `src/ffi/ffi.c`、`include/anlangc/ffi.h` | 保持 `.anlbind` `(ptr T)`/`(ptr-const T)` 解析；把绑定指针类型映射到 Core `(ptr-mut T)`/`(ptr T)`；提供 repr(C) 布局兼容校验辅助；不改变现有 C-1 ABI 限制。 |
| `include/anlangc/diag.h`、`src/diag/diag.c` | 复用现有错误码，不新增枚举；仅在需要时补充消息模板/规则名，保持公开 API 兼容。 |

本设计不新增 CLI 命令、MCP 工具、设置或标准库符号；不需要修改 `mcp/anlang_mcp.py`、`scripts/check_sync.py` 或现有测试夹具。`make sync-test` 必须保持通过。

### 11.2 实施阶段与可验收拆分
**(a) 类型/布局声明与布局内建。** 修改类型解析、布局计算和 `sizeof`/`alignof`/`offsetof` 折叠，支持 `(repr c)`/`(repr c packed)`、`(rawptr ...)` 类型与位置限制。验收：新增 `tests/cases/rawptr_layout.anl` 返回正确的 `sizeof`/`alignof`/`offsetof` 常量（x86-64 System V 下 `header` 为 16/8/8），`build/anlangc run` 与 `native-run` 结果一致；结构体字段和指针类型负例按码失败。

**(b) 不安全原始操作：解析/检查/验证/Core 降级。** 修改 `parser.c`、`frontend.c`、`anl_imports.c`、`check.c`、`validate.c`，实现 `addr`/`ptr.*`/指针比较、`(safety unsafe)` 和单向弱化。验收：`build/anlangc lower tests/cases/rawptr_ops.anl` 输出第 6 节的 `ptr.addr`/`ptr.load`/`ptr.store`/`ptr.offset` 形式；`build/anlangc check tests/cases/rawptr_bad_unsafe.anl` 以 `E_UNSAFE_CONTEXT` 失败；`make test` 保持 24 run, 0 failed。

**(c) 解释器模拟地址空间。** 修改 `eval.c`，实现分配表、地址/大小/对齐/世代检查、初始化跟踪、运行时陷阱和外部分配策略。验收：`build/anlangc run tests/cases/rawptr_ops.anl` 返回预期值；`rawptr_trap_oob.anl`/`rawptr_trap_misaligned.anl` 输出对应 `raw memory error:` 分类且不崩溃；`make test` 通过。

**(d) LLVM 后端。** 修改 `llvm.c`，实现指针类型、地址、load/store 显式对齐、offset GEP、整数互转、packed 布局和 UB/poison 策略。验收：`build/anlangc emit-llvm tests/cases/rawptr_ops.anl /tmp/rawptr_ops.ll` 包含 `getelementptr`、带 `align` 的 `load/store`、`ptrtoint`/`inttoptr` 且 `ptr.offset` 不带 `inbounds`；`build/anlangc native-run tests/cases/rawptr_ops.anl` 与解释器输出一致；`make sanitize` 无 sanitizer 报错。

**(e) `std.os` 额外 FFI 封装迁移候选。** 在标准库中用 `.anlbind` 绑定加安全包装新增系统调用封装，不改现有 `std.os` 内建函数：候选包括 `mmap`/`munmap`/`madvise` 的拥有缓冲区句柄、`stat`/`fstat` 结构体缓冲包装、`fcntl`/`ioctl` 结构体包装，以及后续 `io_uring_setup`/提交队列结构体。验收：新增模块通过 `anlangc check`，对应 `rawptr_*` FFI 正例在 `ffi-run`/原生后端通过且无泄漏；更新同步文档后 `make sync-test` 通过。现有 `std.os` 内建替换为 FFI 实现留到后续任务，不在本阶段删除任何内建。

**(f) 双后端测试与文档同步。** 新增 `tests/cases/rawptr_*.anl` 与 `tests/rawptr_smoke.py`，覆盖第 10 节正/负例；同步更新 [ANL_FORMAT.md](ANL_FORMAT.md)、[CORE_TEXT.md](CORE_TEXT.md)、[VALIDATOR.md](VALIDATOR.md)、[LLVM_BACKEND.md](LLVM_BACKEND.md)、[C_FFI.md](C_FFI.md) 和 [TARGET_ABI.md](TARGET_ABI.md)（packed/布局扩展在实现时按规范版本同步）。验收：`python3 tests/rawptr_smoke.py`、`make test`、`make backend-test`、`make consistency-test`、`make sanitize` 全部通过。

## 12. 非目标与后续扩展
- **安全指针算术与检查指针**：v1 不提供安全代码的指针算术、非空指针类型、边界携带指针或 `ptr.load.checked`；这些能力依赖后续的 provenance/能力指针设计。后续可增加带长度和对齐前言的切片式原始视图或检查原语，但不改变本设计“原始指针只能在不安全上下文操作”的边界。
- **所有权与区域替代**：原始指针不替代 `own`/`shared`/区域/引用/切片，也不提供自动内存管理或 GC。安全代码仍通过所有权和区域规则管理内存；原始指针只是 FFI 边界的不安全工具。
- **分配器 API**：v1 没有语言级 `alloc`/`free` 原始分配原语；C 分配通过 FFI 与包装句柄；后续可设计显式 allocator 接口（与 `alloc` 效果和拥有句柄结合），并考虑未对齐读写原语、联合体、位域和显式对齐属性。
- **多线程与同步**：`std.thread`/`std.sync` 已提供线程与原子/锁原语（见 [CONCURRENCY.md](CONCURRENCY.md)）：原始指针可跨线程传递但仅表示地址，指向内存的存活与并发访问正确性由包装层和调用者负责（需使用原子操作或互斥锁，否则构成数据竞争 UB）；`sync.raw_*` 原始内存原子操作在 v1 中仍未开放。
- **函数值边界**：函数值设计（[FUNCTION_VALUES.md](FUNCTION_VALUES.md)）与原始指针严格分离：函数值不能转成原始指针或 C `fnptr`，原始指针/整数也不能转成函数值；调用 C 函数指针继续使用 `call.fnptr`。后续若需要函数指针表或回调注册，应在函数值/FFI 边界上层包装，而不是通过原始内存伪造函数值。
- **安全沙箱与 provenance**：后续沙箱、指针来源追踪和硬件能力标签（如未来目标支持）会细化 `ptr.to_u64`/`ptr.from_u64` 的来源语义，可能限制整数往返或要求能力令牌；v1 先冻结平坦地址模型和逃逸检查，保留分配表中的 `origin`/`generation` 字段作为演进基础。
- **C ABI 扩展**：复杂嵌套聚合按值传递、联合体、变参、C 侧 packed 结构体导入、回调线程模型等，仍按 [C 互操作与动态库](C_FFI.md) 的 C-2/C-3 顺序推进；本设计只提供其所需的最小原始指针和 `repr(C)` 表面。


