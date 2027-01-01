# Core IR 测试文本格式 v1

- 状态：规范草案 1
- 日期：2026-12-19
- 关联：[Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[验证测试用例](VALIDATION_TESTS.md)

本规范定义用于验证器测试和 Core IR 调试的文本格式，测试夹具文件使用 `.anlir` 后缀。它只表示**已通过类型化 HIR 降级后的 Core 程序**，不是 AnLang 用户源码，也不是最终缓存用的二进制编码。

v1 覆盖单线程安全核心、共享不可变值、动态区域、结果值、C 外部调用、动态库加载以及第 4.12 节的原始指针操作；任务、原子操作、图区域、内联汇编等仍留到扩展版本；遇到未知指令名一律拒绝。`destructure` 在 HIR 降级时展开为字段或元素位置的移动与释放组合，不单独出现在本测试文本中。

## 1. 词法和规范形式

- 文件是 UTF-8 文本，无 BOM，只包含一个 `(anlir 1 ...)` 表单。
- 不提供注释。测试断言和说明放在夹具之外。
- 列表使用圆括号。空白只用于分隔原子，不影响语义。
- 用户名字（类型、字段、函数、局部、区域、块）使用 `[a-z][a-z0-9_]*`；模块 ID 使用点分隔的同类名字，例如 `example.regions`。
- 带前缀的原子表示不同实体：局部 `$name`，临时值 `%` 后跟十进制数，贷款 `!name`，基本块标签 `@name`。
- 保留区域名是 `frame`（当前调用帧）和 `static`（静态数据），不能用作区域参数或动态区域名。
- 整数是十进制，可以带前导负号；浮点是带小数点或指数的十进制数；布尔是 `true` 或 `false`。字符串字面量用于 `lib.open` 路径与 `coro.new_typed` 槽位类型描述符（`coro.*` 见 §4.14）。
- 结构体和枚举是名义类型。字段、变体、参数、局部、临时值、贷款和块标签在各自命名空间内不得重复。
- 规范化编码去除多余空白，保留声明、块和指令顺序，使用带域分隔的 SHA-256（域为 `anlang-core-text-v1`）。空白不同的同一文件哈希相同；改变控制流或声明顺序会改变哈希。

顶层字段必须按以下顺序出现：

```text
(anlir 1
  (module <module-id>)
  (types <type-decl>...)?       ; 可省略
  (imports <fn-decl>...)?       ; 只有签名，没有函数体
  (functions <fn>...))
```

`types` 和 `imports` 为空时可以省略；`functions` 至少要有一个函数。模块内类型名在全部类型声明之间互相可见；按值递归由验证器或类型检查拒绝，通过 `own` 或 `shared` 的递归合法。

## 2. 类型

### 2.1 类型表达式

```text
unit bool i8 i16 i32 i64 u8 u16 u32 u64 f32 f64 u8x16 u8x32
region-token
named-type
(Ctor TYPE...)                 ; 泛型类型应用，Ctor 为已声明泛型类型；类型名可首字母大写
(array TYPE N)
(own TYPE)
(shared TYPE)
(ref REGION TYPE)
(ref-mut REGION TYPE)
(slice REGION TYPE)
(slice-mut REGION TYPE)
(result TYPE)
(ptr TYPE)
(ptr-mut TYPE)
(ffi BINDING TYPE)
(fn (params TYPE...) (ret TYPE) (effects EFFECT...))
```

- `REGION` 是函数区域参数、保留名 `frame`/`static`，或由 `region.open` 引入的动态区域名。
- `i128`/`u128` 是保留的 128 位整数类型名，当前未实现：Core parser 与 checker 在任意类型位置（包括 `(own T)`、数组、字段、参数/返回、`cast`、`arith`、`sizeof` 等）统一报 `E_UNSUPPORTED [TYPE]`（消息 `128-bit integer types (i128/u128) are not supported`）；`.anl` 前端同样在类型位置拒绝，解释器与 LLVM 后端不会接收这些类型。
- `(result T)` 是检查形式操作和 `index.checked` 的内建结果类型。它有 `ok(T)` 和 `err` 两个变体；当前 `err` 无载荷（没有定义错误种类/`error` 类型，错误载荷与错误码模型待 1.0 决策），不可复制，必须通过结果指令消费一次。
- `u8x16` 是 16 字节向量值类型（LLVM `<16 x i8>`），`u8x32` 是 32 字节向量值类型（LLVM `<32 x i8>`），都属于 Copy/Droppable 标量值，只允许被 `simd.*` 指令消费或产出；不能参与普通算术、比较、打印、`const` 或 `cast`，也不能作为结构体/枚举字段类型（检查期报 `E_TYPE_INVALID`/`E_TYPE_MISMATCH`）。
- 函数值类型写作 `(fn (params TYPE...) (ret TYPE) (effects EFFECT...))`：`(params)` 和 `(effects)` 可以为空，效果名不得重复；它是 Copy 类型，不参与 Droppable/Linear 分类，不能用于 `const`/`cast`/`cmp`/`print`/`drop`，也不能作为 `(ffi BINDING TYPE)` 或 `export c` 签名的一部分。函数值类型不含区域。泛型模板中的 `(fn ...)` 可引用外层 `(type-params ...)` 绑定的类型参数；函数类型自身不得声明 `(type-params ...)`（报 `E_TYPE_INVALID`，消息 `function types cannot declare type parameters`）；原始指针类型仍不得出现在函数类型参数/返回中。
- 原始指针类型 `(ptr T)`（只读目标）与 `(ptr-mut T)`（可写目标）是 Copy、可空、无所有权、无释放义务的值，可空性由整数 0（LLVM `null`）表示；`(ptr-mut T)` 可在赋值、初始化、实参等位置单向弱化为 `(ptr T)`，反向不允许。Core 文本拒绝 `(ptr-const T)`（仅 `.anlbind` 绑定使用）；目标 `T` 限于标量（`i8`/`i16`/`i32`/`i64`、`u8`/`u16`/`u32`/`u64`、`bool`、`f32`/`f64`；不含已拒绝的 `i128`/`u128`）、原始指针、固定数组、`(repr c)`/`(repr c packed)` 结构体和命名不透明类型（`E_TYPE_INVALID`）。原始指针不得出现在安全函数签名、普通结构体字段、枚举载荷、`(shared T)` 或引用/切片元素中，只允许 `(repr c)` 字段、不安全接口和 `own` 私有载荷。详见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 2、5 节。
- 外部函数类型由 `lib.symbol` 等指令推断，不写在局部声明中；`(extern_fn ...)` 与 `(fn ...)` 严格分离。
- `(shared T)` 和 `(own T)` 的约束与 [Core IR](CORE_IR.md) 相同。`frame` 只表示当前函数帧区域，不能出现在返回类型的区域中。

### 2.2 类型声明

```text
(type struct NAME (field FIELD TYPE)...)
(type struct NAME (type-params (T...)) (field FIELD TYPE)...)
(type struct NAME (repr c) (field FIELD TYPE)...)
(type struct NAME (type-params (T...)) (repr c) (field FIELD TYPE)...)
(type struct NAME (repr c packed) (field FIELD TYPE)...)
(type enum NAME (variant NAME)? (variant NAME (field FIELD TYPE)...)...)
(type enum NAME (type-params (T...)) (variant NAME)? (variant NAME (field FIELD TYPE)...)...)
(type opaque NAME)?             ; 仅外部接口摘要需要时允许；不支持 type-params
```

带 `(type-params (T...))` 的类型声明是泛型模板；`type-params` 位于类型名之后、`(repr ...)` 与字段/变体之前，列表非空且名字不重复、不与原始类型同名。`opaque` 类型带 `type-params` 报 `E_TYPE_INVALID`。类型参数在字段与载荷类型中按名字绑定；类型名/类型参数名允许 `[A-Za-z][A-Za-z0-9_]*`。

`(repr c)` 和 `(repr c packed)` 是结构体布局标注，位于名字之后、字段之前；不带标注的结构体保持原有 AnLang 布局，不参与 `sizeof`/`alignof`/`offsetof` 和原始内存布局兼容计算。`repr(C)` 字段类型限于 Copy 标量（不含 128 位）、原始指针、固定数组和嵌套布局结构体；`(repr c)` 静态布局与 packed 打包规则见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 6、8 节。

结构体至少一个字段；枚举至少一个变体，无载荷变体只写 `(variant NAME)`。变体有载荷时字段列表非空。类型声明顺序不影响解析。

## 3. 函数和块

### 3.1 函数声明和定义

导入函数声明只包含签名：

```text
(fn NAME
  (type-params (T...))?          ; 泛型函数模板；位于函数名之后、regions 之前
  (regions REGION...)?
  (outlives LONGER SHORTER)*
  (params (NAME TYPE)...)
  (ret TYPE)
  (effects EFFECT...)
  (safety safe|unsafe)?
  (export c)?)
```

本地函数在签名之后追加 `(locals ...)?` 和 `(blocks ...)`：

```text
(fn NAME
  <签名部分>
  (locals (NAME TYPE)...)?
  (blocks (block @LABEL INSTR... TERMINATOR)...))
```

规则：

- 泛型函数可带 `(type-params (T...))`（非空、无重复、不得与原始类型同名）；泛型函数模板不得带 `(export c)`；其类型参数可出现在模板签名的 `(fn ...)` 函数类型中（函数类型自身不得声明 `(type-params ...)`，阶段 12(f2b2)-4a 起接受）。阶段 12(b) 做模板结构检查；阶段 12(c) 在解析后的 Core 上提取模板与显式实例化请求，按需生成具体类型/函数实例（符号以 `anl_mono_`/`anl_mono_t_` 开头，按 `(type-params ...)`、类型应用与 `(inst ...)` 替换）后再交给现有检查器、验证器与解释器；非泛型模块不进入单态化分支。模板内可保留 `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 绑定指令，在具体实例中折叠为 `(const u64 N)`。阶段 12(e1) 起 `check_program_impl` 保存单态化后的具体模块供 LLVM 后端使用，原生 `build`/`emit-llvm`/`native-run` 不再拒绝泛型输入；`parse`/`lower` 的中间 Core 形态不变。
- 签名字段按上面列出的顺序出现；`regions` 可以省略或为空；`outlives` 可以出现零次或多次，每次写一条约束 `(outlives r0 r1)`，表示 `r0` 至少和 `r1` 一样长。
- 参数名和局部名共用命名空间，不得重名，也不能与区域参数重名。参数和局部槽在 Core 层都是局部位置，通过 `$name` 访问。参数初始已初始化，局部初始未初始化。
- 效果按固定顺序写出，取自 `io`、`alloc`、`abort`、`task`；`(effects)` 表示空集合。省略 `safety` 等价于 `safe`；不安全函数写 `(safety unsafe)`。
- 本地函数可以在 `safety` 后写 `(export c)`，表示按 C ABI 导出为可回调函数；其参数和返回类型只能是 ABI 兼容的标量、指针、FFI 聚合或回调指针，不能声明区域参数。`(ffi BINDING TYPE)` 表示绑定中的 C 结构体/联合体按值类型。
- 第一个块必须是 `@entry`，其余块标签唯一。每个块至少有一个终结指令且只能有一个；终结指令后不能再出现指令。
- 临时值 `%N` 在整个函数内定义一次。写指令可以为空结果（直接作为指令），有结果的指令必须写成 `(let %N (op ...))`。
- 函数值、导入函数和本地函数通过函数名解析；导入函数没有函数体，只提供签名摘要。

### 3.2 指令和终结指令

有结果的指令统一写成 `(let %N (指令 ...))`，无结果的指令直接写成 `(指令 ...)`。结果类型由指令和操作数类型决定，不额外标注。块内的位置访问使用位置语法：

```text
place := $NAME
       | (field place FIELD)
       | (index place N)
       | (deref operand)            ; operand 是引用类型的临时值或位置
       | (variant place Variant FIELD)
```

`(index place N)` 只用于固定数组的常量下标，必须静态在界内；切片和动态下标必须使用第 4.5 节的索引指令。`(variant ...)` 的基类型必须是枚举且当前控制流已知标签匹配该变体。

终结指令：

```text
(br @LABEL)
(switch %V (case VALUE @LABEL)... (default @LABEL)?)
(return)
(return %V)
(abort)
```

`switch` 的 scrutinee 只能是 `bool` 或整数；`CASE` 是匹配类型的十进制整数，或布尔字面量。分支必须覆盖所有可能值或提供 `default`；`default` 至多一个且放最后。所有目标标签必须存在。

## 4. 指令形式

### 4.1 常量、复制和计算

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(const T LITERAL)` | `T` | 仅基本标量；`unit` 不写 LITERAL；浮点字面量写到该类型可表示 |
| `(copy place)` | 位置的 Copy 类型 | 从已初始化位置复制标量或共享视图 |
| `(move place)` | 位置的类型 | 移动拥有值或视图，位置失效 |
| `(store place %v)` | 无 | 写入未初始化位置，支持 Copy 和拥有值 |
| `(drop operand)` | 无 | 消费 Droppable 值；operand 为临时值或位置 |
| `(defer INSTR...)` | 无 | 清理指令组：按顺序执行一个或多个无结果指令（可含 `(unsafe ...)` 包装）；由前端在源语言作用域退出点按 LIFO 生成，可出现在任意块内，效果与所有权验证递归作用于其指令 |
| `(arith MODE OP T %a %b)` | `T` 或 `(result T)` | 整数运算；`OP` 为 `add`、`sub`、`mul`、`div`、`rem`；模式规则见下 |
| `(shift MODE OP T %a %b)` | `T` 或 `(result T)` | `OP` 为 `shl`、`shr`；`MODE` 为 `wrap`、`checked` 或 `proven` |
| `(bit OP T %a %b)` / `(unary bitnot T %a)` | `T` | 位运算 |
| `(unary neg MODE T %a)` | `T` 或 `(result T)` | 整数取负；模式为 `wrap`、`sat`、`checked`、`proven` |
| `(float OP T %a %b)` / `(unary fneg T %a)` | `T` | 浮点运算；`OP` 为 `add`、`sub`、`mul`、`div`，遵循 IEEE 规则 |
| `(cmp OP T %a %b)` | `bool` | 比较；`OP` 为 `eq`、`ne`、`lt`、`le`、`gt`、`ge` |
| `(cast MODE FROM TO %a)` | `TO` 或 `(result TO)` | 显式数值转换；`MODE` 为 `checked`、`wrap`、`bits` |
| `(select T %cond %a %b)` | `T` | 条件选择，`%cond` 为 `bool` |

`(defer INSTR...)` 是显式清理块指令：它本身不产生值，不能绑定到 `let`，嵌套 `defer` 被拒绝；其中每条指令必须不产生值（`check` 拒绝结果值），并遵守普通指令的安全上下文、效果与所有权规则。`INSTR...` 在控制流到达该块的该位置时依次执行，因此前端可把它放在正常块末尾、`return` 之前及 `break`/`continue` 分支之前，用多个嵌套/顺序的 `defer` 指令表达后进先出清理顺序。解释器与 LLVM 后端按顺序执行这些指令；验证器递归转移所有权/效果状态并检查清理后的临时值与局部位。

算术规则：

- `add/sub/mul` 支持 `wrap`、`sat`、`checked`、`proven`。`div/rem` 只支持 `checked` 和 `proven`；有符号除法和余数仍受除零和最小负数除以 -1 的约束。
- `wrap`、`sat`、`proven`、浮点运算和位运算直接产生 `T`；`checked` 产生 `(result T)`。`proven` 需要验证器证明不溢出。
- `shift wrap` 产生确定结果；`shift checked` 产生 `(result T)`；`shift proven` 需要证明位移量在范围内。`bits` 转换只允许等宽类型之间。所有数值转换都显式写 `cast`。

### 4.2 聚合值

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(make.struct T (field F %v)...)` | `T` | 字段顺序不限，但必须完整且各出现一次 |
| `(make.enum T Variant (field F %v)...)` | `T` | 无载荷变体写 `(make.enum T Variant)` |
| `(make.array (array E N) %v...)` | `(array E N)` | 元素个数必须等于 `N` |
| `(tag T operand)` | `u32` | 读取枚举标签；`operand` 为枚举临时值或枚举位置 |

`tag` 的结果与枚举操作数的标签有来源关系；`switch` 在这个结果上分支时为对应变体建立事实，供 `variant` 位置投影使用。值的聚合字段通过临时值整体移动或复制后使用，不直接对临时值做字段投影。

### 4.3 所有权和共享值

| 形式 | 结果 | 说明 |
|---|---|---|
| `(own.new %v)` | `(own T)` | 消费 `%v`，带 `alloc` 效果 |
| `(own.take %h)` | `T` | 消费堆句柄并取出载荷 |
| `(own.drop %h)` | 无 | 消费句柄并释放内容 |
| `(shared.new %v)` | `(shared T)` | 消费 `%v`，带 `alloc` 效果 |
| `(shared.clone %h)` | `(shared T)` | 产生新句柄；`%h` 不被消费 |
| `(shared.drop %h)` | 无 | 消费一个共享句柄 |
| `(shared.borrow !LOAN REGION %h)` | `(ref REGION T)` | 建立绑定到共享句柄的只读贷款 |

`own`、`shared` 和引用的解引用位置用 `(deref %t)` 或 `(deref $local)` 表示；共享载荷只能读、复制 Copy 字段或建立共享贷款。

### 4.4 借用、重借用和贷款结束

| 形式 | 结果 | 说明 |
|---|---|---|
| `(borrow.shared !L REGION place)` | `(ref REGION T)` | 创建共享贷款和引用 |
| `(borrow.mut !L REGION place)` | `(ref-mut REGION T)` | 创建独占贷款和独占引用 |
| `(reborrow.shared !L REGION %r)` | `(ref REGION T)` | 从已有 `(ref ...)` 或 `(ref-mut ...)` 引用派生共享视图 |
| `(reborrow.mut !L REGION %r)` | `(ref-mut REGION T)` | 从已有独占引用派生独占视图 |
| `(loan.end !L)` | 无 | 结束指定贷款 |

贷款 ID 在函数内唯一；`loan.end` 必须指向已创建的贷款。`shared.borrow`、`index.*` 等产生引用的指令同样声明贷款 ID。重借用的父贷款由引用的来源自动确定；源引用来自 `capture.get`（无来源贷款）时贷款键绑定到该引用临时量（`@handle:`），因此 `reborrow.shared`/`reborrow.mut` 之后对源捕获引用的 `store`/`deref` 使用按重叠键与共享/独占语义检查冲突（闭包 lift 中 `with-borrow`/`with-borrow-mut` 即生成此类 `reborrow.*` + `loan.end`）。S3b-d 嵌套外层闭包不新增 Core 指令/类型：`(capture.env (move $f))` 接收直接闭包值（`$f` 类型可含嵌套 `borrow-mut` 捕获类型），源独占贷款集合随 `capture.env`→`closure.make`→`store` 转移到外层闭包值并被外层 `closure.drop`/消费调用结束；闭合类型/`capture-env` 嵌套文本保持不变，解释器与 LLVM 递归 drop 内层闭包，无运行期区域/贷款指令。S3b-f 嵌套内层可变借用捕获同样不新增 Core 指令/类型：`(capture.env (borrow-mut r (deref %ref)))`（贷款位置操作数允许 `(deref %TEMP)`）从外层 `capture.get` 得到的 `(ref-mut r0 T)` 临时引用读取源指针槽建立内层临时独占贷款（键为 `@handle:%ref`，无运行期 `reborrow`/区域/贷款指令），内层 `closure.drop`/聚合 `drop`/消费调用结束贷款；共享引用 `(deref %ref)` 上的 `borrow-mut` 由 checker 写权限检查拒绝。S3b-h 句柄载荷借用捕获同样不新增 Core 指令/类型：`(capture.env (borrow r $h))` / `(borrow-mut r $h)`（`$h` 为 `(own T)`/`(shared T)` 句柄局部/参数）或 `(borrow r (deref %h))` / `(borrow-mut r (deref %h))`（`%h` 为句柄临时量）捕获句柄载荷 `T` 并生成 `(capture-env (borrow r T))` / `(capture-env (borrow-mut r T))`、lift `(ref r T)` / `(ref-mut r T)` 绑定；`(borrow-mut ...)` 对 `(shared T)` 句柄报 `E_TYPE_INVALID` `cannot mutably borrow shared handle`，句柄消费/移动在贷款存活期报 `E_LOAN_CONFLICT`，`closure.drop`/跨函数消费调用结束后句柄可复用，无运行期 region/loan 指令；S3b-e 本地聚合存储同样不新增 Core 指令/类型：`(make.struct ...)`/`(make.enum ...)`/`(make.array ...)` 汇集操作数的捕获贷款集合，`(move (field ...))`/`(move (variant ...))`/`(move (deref %ref))`/`(move $h)` 在移动值持有聚合全部闭包时转移贷款并清空源槽（多闭包部分提取稳定 `E_UNSUPPORTED`），`(drop $agg)` 与 `(closure.drop ...)` 结束贷款；验证器按 CFG 状态复制/并集 `cap_loans`（`local_caps`/`temp_caps`），解释器 `move` 移出后清空源槽以对齐部分移动 drop 语义。

### 4.5 区域和索引

| 形式 | 结果 | 说明 |
|---|---|---|
| `(region.open D)` | `region-token` | 创建动态区域 `D`，带 `alloc` 效果；`D` 在函数内唯一，不可是 `frame`/`static` 或参数区域 |
| `(region.alloc D %v)` | `(ref-mut D T)` | 消费 `%v`，在区域中分配，带 `alloc` 效果 |
| `(region.close %tok)` | 无 | 消费区域令牌并关闭区域 |
| `(index.checked.shared REGION !L place %i)` | `(result (ref REGION T))` | 带边界检查的共享索引，成功时产生受贷款保护的引用 |
| `(index.checked.mut REGION !L place %i)` | `(result (ref-mut REGION T))` | 带边界检查的独占索引 |
| `(index.proven.shared REGION !L place %i)` | `(ref REGION T)` | 需要边界事实 |
| `(index.proven.mut REGION !L place %i)` | `(ref-mut REGION T)` | 需要边界事实 |

索引指令的 `place` 必须是固定数组、共享切片或共享独占切片对应的位置；空切片或动态长度切片的长度事实来自切片值。`index.checked` 的结果值被消费后才完成其内部控制流；如果其结果从未被消费，按未消费所有权值处理。

### 4.6 结果值

| 形式 | 结果 | 说明 |
|---|---|---|
| `(result.is-ok %r)` | `bool` | 读取结果标签，不消费 `%r` |
| `(result.take-ok %r)` | `T` | 仅在支配分支已证明标签为 `ok` 时合法；消费 `%r` |
| `(result.take-err %r)` | 无 | 仅在标签为 `err` 时合法；消费并丢弃 `err`（当前无载荷） |
| `(result.make-ok %v)` | `(result T)` | 由标量/Copy 临时值构造 `ok(T)`；消费拥有值操作数，必须绑定 `let` |
| `(result.make-err (result T))` | `(result T)` | 构造无载荷 `err`；参数是结果类型 `(result T)` 而非操作数，必须绑定 `let` |
| `(result.ok-place PLACE)` | 位置投影 | `ok` 载荷位置投影；仅在已由 `result.is-ok` 支配分支证明标签为 `ok` 时合法，可作为 `copy`/`move`/`field`/`index` 等位置基 |

`result.is-ok` 与 `result.take-ok`、`result.take-err`、`result.ok-place` 通过分支事实连接。没有先读取标签的结果必须消费一次；结果被复制或未消费都是验证错误。`result.make-err` 不接受错误载荷值：`(result.err v)` 在 `.anl` 前端按 `E_TYPE_MISMATCH`（`result.err requires a (result T) type`）拒绝；带载荷 `err` 是 1.0 待决策项。

### 4.7 调用、契约和不安全块

| 形式 | 结果 | 说明 |
|---|---|---|
| `(call F %arg...)` | `F` 的返回类型，`unit` 时无结果 | 调用本地函数或导入函数；泛型函数必须显式写 `(call (inst F T...) %arg...)`，省略 `(inst ...)` 报 `E_TYPE_INVALID` |
| `(call (inst F T...) %arg...)` | 实例化后的返回类型 | 显式实例化泛型函数；`T...` 为闭合或模板内可见的类型参数，个数必须等于 `F` 的 `type-params` 元数；`(inst ...)` 只能出现在 `call` 或 `fnref` 目标位置 |
| `(fnref FUNC)` | `FUNC` 签名对应的 `(fn (params ...) (ret ...) (effects ...))` | 取得函数值，必须写成 `(let %N (fnref FUNC))`；无效果，不需要不安全上下文；函数值为 Copy，可任意复制，裸 `FUNC` 必须是已声明的非泛型函数，泛型函数名写 `(fnref F)` 报 `E_TYPE_INVALID`（`generic function F cannot be used as a function value`） |
| `(fnref (inst F T...))` | 目标模板签名代入 `T...` 后的 `(fn (params ...) (ret ...) (effects ...))` | 取得泛型函数模板 `F` 的显式实例函数值；`T...` 为闭合具体类型或模板体内可见的外层类型参数，个数必须等于 `F` 的 `type-params` 元数；`F` 必须为泛型函数模板（非泛型报 `function F is not generic`）且不得带 `(regions ...)` 或 `(safety unsafe)`（报 `E_UNSUPPORTED`）；阶段 12(f2b2)-4a 仅做解析/结构检查，不生成单态实例符号（`fnref` 重写留待 4b） |
| `(call.indirect %f %arg...)` | 被调函数签名的返回类型，`unit` 时无结果 | 通过函数值临时值 `%f` 间接调用；实参数量与类型必须与被调签名匹配，效果取被调签名并受当前函数声明约束；`%f` 不被消费；返回 `unit` 时直接作为语句，不写 `let` |
| `(call.extern BINDING F %arg...)` | 绑定返回类型，`unit` 时无结果 | 调用链接时绑定的 C 函数；只能在不安全上下文 |
| `(call.fnptr %fn %arg...)` | 函数指针签名的返回类型 | 通过 `lib.symbol` 得到的函数指针调用；只能在不安全上下文 |
| `(extern.global.get BINDING GLOBAL)` | 绑定全局的 Core 标量类型 | 读取外部 C 全局；只能在不安全上下文，带 `io` 效果 |
| `(extern.global.set BINDING GLOBAL %v)` | 无 | 写入可变外部 C 全局；只能在不安全上下文，带 `io` 效果 |
| `(check.cond %cond)` | 无 | 运行期契约检查；失败路径带 `abort` 效果并在双后端输出 `anl trap: E_CONTROL_FLOW: contract check failed`、以退出码 70 终止，不提供安全证明事实 |
| `(lib.open D "NAME")` | 库句柄 | 打开运行时库并引入区域 `D`，带 `alloc`、`io` 和不安全标记 |
| `(lib.symbol D %lib BINDING F)` | 绑定到区域 `D` 的函数指针 | 解析符号；函数签名和效果取自绑定摘要 |
| `(lib.close %lib)` | 无 | 消费库句柄；要求没有存活函数指针和调用 |
| `(ffi.make BINDING TYPE (field FIELD %v)...)` | `(ffi BINDING TYPE)` | 构造绑定中的 C 结构体按值 |
| `(ffi.get %agg FIELD)` | 字段对应的 Core 类型 | 从 C 结构体按值临时值中读取字段 |
| `(slice.from.shared REGION !LOAN PLACE START LEN)` | `(slice REGION T)` | 从固定数组创建共享切片视图；START/LEN 为十进制常量或整数临时值 `%t`（运行期越界/负值/溢出确定性 trap：`anl trap: E_CONTROL_FLOW: slice bounds out of range`，退出码 70） |
| `(slice.from.mut REGION !LOAN PLACE START LEN)` | `(slice-mut REGION T)` | 从固定数组创建独占切片视图；START/LEN 规则同上 |
| `(slice.len %slice)` | `u64` | 读取切片长度 |
| `(export.fnptr FUNC)` | 回调函数指针 | 获取 `(export c)` 函数的 C ABI 回调指针；只能在不安全上下文 |
| `(unsafe (指令 ...))` | 同内部指令 | 标记内部指令处于不安全上下文；写法和 `let` 的组合见规则 |

- `unsafe` 可以包住无结果指令：`(unsafe (call.extern example.audio get_level %0 %1))`；也可以包在有结果的右侧：`(let %2 (unsafe (call.extern ...)))`。
- 不安全函数 `(safety unsafe)` 内可以省略 `unsafe` 包装；安全函数必须显式包装每个不安全调用或原始操作。
- 原始指针指令（第 4.12 节）与其位置规则同样受不安全上下文约束：安全函数中必须写成 `(let %N (unsafe (ptr.load ...)))` 或 `(unsafe (ptr.store ...))`；`(safety unsafe)` 函数内可省略包装且不允许嵌套 `unsafe`。不安全上下文、初始化和逃逸规则见 [VALIDATOR.md](VALIDATOR.md) 第 9 节，完整规范见 [RAW_MEMORY.md](RAW_MEMORY.md)。
- 自定义外部符号的 `BINDING` 是 `.anlbind` 绑定 ID，`F` 是绑定中的函数 ID；绑定的目标、ABI 和效果摘要由测试环境提供，并与当前目标核对。
- `call` 的调用目标、参数和区域实例化规则与 [Core IR](CORE_IR.md) 一致；结果类型为 `unit` 时不能用 `let`。

### 4.8 资源名和操作数约定

- 操作数位置的根只能是局部 `$name`；通过 `(deref %t)` 可以访问临时引用或句柄指向的位置。
- `store`、`copy`、`move`、`drop`、`borrow.*` 使用的 place 必须是可寻址位置，不能把临时值直接当作位置。
- 整数字面量必须与目标整数类型匹配；浮点字面量和 `f32`/`f64` 的精度转换必须通过 `cast`。
- `switch` 的 case 字面量必须属于 scrutinee 类型；重复 case 或缺少覆盖是验证错误。
- 所有在指令中引用的局部、临时值、贷款、块标签、类型和导入函数都必须已声明或之前定义；区域可在 `region.open` 之后使用，`frame` 和 `static` 始终可用。

### 4.9 SIMD 向量原语

除 `(simd.sub_u8 %v %k)`/`(simd.add_u8 %v %k)` 按约定登记 `alloc` 效果外，下列指令都是纯指令（不引入额外效果），操作数均为 `%TEMP` 临时值，结果类型由指令决定；`u8x16` 是 16 字节向量类型，`u8x32` 是 32 字节向量类型。`simd.eq/lt/gt/and/or/xor/not/movemask/extract/shuffle_u8` 同时接受两种宽度，但二元指令的两个操作数必须同宽，结果宽度与操作数一致。

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(simd.splat_u8 %x)` | `u8x16` | 把 `u32` 的低 8 位（`x & 0xFF`）广播到全部 16 字节 |
| `(simd.splat_u8_32 %x)` | `u8x32` | 把 `u32` 的低 8 位（`x & 0xFF`）广播到全部 32 字节 |
| `(simd.load_str16 %s %off)` | `u8x16` | 从 `%s`（`string`）的 `u64` 偏移 `%off` 起读取 16 字节；`off + i >= len(s)` 的位置读作 `0`，越界安全且无 UB |
| `(simd.load_str32 %s %off)` | `u8x32` | 从 `%s`（`string`）的 `u64` 偏移 `%off` 起读取 32 字节；`off + i >= len(s)` 的位置读作 `0`，越界安全且无 UB |
| `(simd.load_str16_unchecked %s %off)` | `u8x16` | 未检查读取 16 字节：调用者必须保证 `off + 16 <= len(s)`；LLVM 直接生成 `getelementptr` + `load <16 x i8>, align 1`（无越界分支/补零）；越界属未定义行为，解释器仍安全补 0 |
| `(simd.load_str32_unchecked %s %off)` | `u8x32` | 未检查读取 32 字节：调用者必须保证 `off + 32 <= len(s)`；其余同 `simd.load_str16_unchecked` |
| `(simd.shr_u8 %v %n)` | 同宽 | 逐字节逻辑右移：结果 `i` = `(v[i] >> n) & 0xFF`；`%n` 为 `u32`，`n >= 8` 时结果为全 0 |
| `(simd.shl_u8 %v %n)` | 同宽 | 逐字节逻辑左移：结果 `i` = `(v[i] << n) & 0xFF`；`%n` 为 `u32`，`n >= 8` 时结果为全 0 |
| `(simd.sub_u8 %v %k)` | 同宽 | 逐字节回绕减法：结果 `i` = `(v[i] - (k & 0xFF)) & 0xFF`；`%k` 为 `u32`，需要 `alloc` 效果；表面表达式为 `simd.sub_u8_16`/`simd.sub_u8_32` |
| `(simd.add_u8 %v %k)` | 同宽 | 逐字节回绕加法：结果 `i` = `(v[i] + (k & 0xFF)) & 0xFF`；`%k` 为 `u32`，需要 `alloc` 效果；表面表达式为 `simd.add_u8_16`/`simd.add_u8_32` |
| `(simd.eq %a %b)` | 同宽 | 逐字节相等：真 `0xFF`，假 `0x00` |
| `(simd.lt %a %b)` | 同宽 | 逐字节无符号 `a < b`：真 `0xFF`，假 `0x00` |
| `(simd.gt %a %b)` | 同宽 | 逐字节无符号 `a > b`：真 `0xFF`，假 `0x00` |
| `(simd.and %a %b)` / `(simd.or %a %b)` / `(simd.xor %a %b)` | 同宽 | 逐位与/或/异或 |
| `(simd.not %a)` | 同宽 | 逐位取反 |
| `(simd.shuffle_u8 %v %mask)` | 同宽 | 字节查表（`pshufb`/AVX2 `vpshufb`）：32 字节按 16 字节 lane 独立查表，结果 `i` = (`mask[i] & 0x80`) ? `0` : `v[laneBase + (mask[i] & 15)]`，`laneBase` 在 32 字节时是 `i & ~15`，16 字节时为 0 |
| `(simd.movemask %v)` | `u32` | 第 `i` 位为字节 `i` 的最高位（`i=0..15` 或 `0..31`），其余高位清零 |
| `(simd.extract %v %idx)` | `u32` | 取第 `idx` 字节（0..255）；`idx >= 16`（`u8x16`）或 `idx >= 32`（`u8x32`）返回 0 |

- `simd.eq/lt/gt` 在 LLVM 后端生成目标无关的 `<16 x i8>`/`<32 x i8>` 比较并扩展为 `0xFF/0x00`；`simd.movemask` 用 `icmp slt` + `bitcast <16 x i1> to i16` / `<32 x i1> to i32`，在 x86-64 上可优化为 `pcmpeqb`/`pmovmskb`（`--cpu x86-64-v3|native` 时为 `vpcmpeqb`/`vpmovmskb` 的 ymm 形式）。
- `simd.load_str16`/`simd.load_str32` 在偏移完整落在串内时执行 `load <16 x i8>`/`load <32 x i8>, align 1`，否则逐字节标量拼装并在末尾补 0；解释器与原生后端语义一致。`simd.load_str16_unchecked`/`simd.load_str32_unchecked` 直接发射一条 `load <N x i8>, align 1`，不生成越界分支或补零 helper；x86 上对应 `movdqu`/`vmovdqu`（基线 32 字节拆为两条 16 字节 load）。
- `simd.shr_u8`/`simd.shl_u8` 在 LLVM 后端把 `%n` 广播为 `<N x i8>`（`n >= 8` 时选择零向量）并生成 `lshr/shl <N x i8>`；解释器逐字节移位，语义与原生一致。
- `simd.sub_u8`/`simd.add_u8` 在 LLVM 后端把 `%k` 截断为 `i8` 并广播为 `<N x i8>`，生成单条 `sub/add <N x i8>`（`--cpu native`/AVX2 下为单条 `vpsubb`/`vpaddb`；baseline 由后端合法化为 SSE2/标量指令）；解释器逐字节回绕计算。常见用法 `(simd.gt (simd.sub_u8 %v 0x20) (splat 0x5E))` 以两条向量指令生成字节范围掩码。
- `simd.shuffle_u8` 在 `--cpu x86-64-v2`（16 字节）或 `--cpu x86-64-v3|native`（16/32 字节）下使用 `@llvm.x86.ssse3.pshuf.b.128` / `@llvm.x86.avx2.pshuf.b` intrinsic；`--cpu baseline` 下无法保证 SSSE3/AVX2，后端改发等价的标量 IR helper（32 字节拆成两个 16 字节 lane helper），结果一致但较慢；`--cpu x86-64-v2` 的 32 字节 shuffle 由两个 16 字节 `pshufb` 组成。
- `u8x16`/`u8x32` 值可以 `copy`/`move`/`store` 到局部槽，用于 `let` 绑定；不支持全局变量或结构体/枚举字段。

### 4.10 `vec` 缓冲原语

`vec.*_u32` 操作 `i64` 句柄指向的动态 `u32` 向量（`alloc` 效果；句柄 `<= 0` 视为无效并返回失败）。`vec.copy_within_u32`/`vec.fill_u32` 是原地区间操作，成功返回 `bool`：

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(vec.copy_within_u32 %h %dst %src %n)` | `bool` | 在 `u32` 向量内做 `memmove` 语义区间拷贝（允许重叠）；要求 `dst <= len`、`src <= len`、`n <= len - src`、`n <= len - dst`，越界返回 `false` 且不写入 |
| `(vec.fill_u32 %h %dst %val %n)` | `bool` | 把从 `%dst` 起 `%n` 个元素设为 `%val`（`u32`）；要求 `dst <= len` 且 `n <= len - dst`，越界返回 `false` 且不写入 |
| `(vec.data_addr_u32 %h)` | `u64` | 返回数据区首字节地址；无效句柄（`%h <= 0`）返回 0；`alloc` 效果；扩容/重分配后地址失效；需在 `unsafe` 中配合 `ptr.*` 解引用 |

- LLVM 后端对 `copy_within_u32` 调用 `@llvm.memmove.p0.p0.i64`（无重叠要求），对 `fill_u32` 使用直接循环；解释器使用 `memmove` 与元素循环，边界与重叠语义和原生后端一致。
- 无检查热路径指令（均需 `alloc` 效果；前提不满足为未定义行为，解释器安全兜底）：`(vec.get_u32_unchecked %h %idx)` 返回 `u32`、`(vec.set_u32_unchecked %h %idx %v)` 返回 `bool`（无效句柄返回 `false`）、`(vec.append_u32_unchecked %h %v)`、`(vec.append_u32_4_unchecked %h %a %b %c %d)`、`(vec.append_u32_5_unchecked %h %a %b %c %d %e)` 均返回 `bool`。读写前提 `idx < len(h)`，追加前提容量足够（先用 `(vec.reserve_u32 %h (add (vec.len_u32 %h) EXTRA))` 预留绝对容量）；原生后端跳过下标/容量检查，直接指针运算 + `align 4` load/store，批量追加用两条小端 i64 store（前 4 个 u32）加可选的尾 i32 store 与 len 更新；无效句柄返回 0/false。
- `vec.data_addr_u32` 在 LLVM 后端检查 `%h <= 0`（是则结果 0），否则执行一次 `inttoptr` + `load ptr`（句柄头偏移 0 的数据指针）并 `ptrtoint` 为 `i64`；解释器把缓冲数据映射进模拟地址空间并返回模拟地址（无效句柄返回 0），底层缓冲与模拟内存互为别名。任何改变容量的操作后旧地址失效或触发 runtime 陷阱。
- `vec.new_u32`/`push_u32`/`len_u32`/`get_u32`/`set_u32`/`pop_u32`/`clear_u32`/`reserve_u32`/`capacity_u32`/`shrink_u32`/`swap_u32`/`to_string_u32`/`free_u32` 语义见 `docs/STDLIB.md`。

### 4.11 `bytes` 缓冲原语

`bytes.*` 操作 `i64` 句柄指向的可变字节缓冲（`alloc` 效果；句柄 `<= 0` 视为无效）。除原有追加/转换外，以下原语提供随机读写、区间移动与视图：

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(bytes.get_u8 %h %idx %fb)` | `u32` | 读取第 `%idx`（`u64`）字节；越界或无效句柄返回 `%fb`（`u32`） |
| `(bytes.set_u8 %h %idx %v)` | `bool` | 写入 `%v & 0xFF` 到第 `%idx` 字节；越界或无效句柄返回 `false` 且不修改 |
| `(bytes.copy_within %h %dst %src %n)` | `bool` | 按字节 `memmove` 语义拷贝（允许重叠）；要求 `dst <= len`、`src <= len`、`n <= len - src`、`n <= len - dst`，越界返回 `false` 且不写入；`dst == src` 无操作，`n == 0` 且 `dst`/`src <= len` 返回 `true`；原生后端调用 `@llvm.memmove.p0.p0.i64` |
| `(bytes.slice_to_string %h %start %len)` | `string` | 对 `[start, start+len)` 安全截断并复制为独立字符串，空区间返回 `""` |
| `(bytes.as_string %h %start %len)` | `string` | 零拷贝视图：指向缓冲内部并安全截断；仅在下一次修改该 bytes 句柄（含扩容/`reserve`）或 `free` 之前有效，不得逃逸 |
| `(bytes.truncate %h %newlen)` | `bool` | `newlen <= len` 时截断长度并返回 `true`，否则返回 `false` 且不修改 |
| `(bytes.reserve %h %cap)` | `bool` | 确保容量至少为 `cap`（不收缩，保留长度与内容）；无效句柄/溢出/分配失败返回 `false` |
| `(bytes.xor_pattern %h %off %len %pat)` | `bool` | 对缓冲区间 `[off, off+len)` 原地 XOR `pat[i % str.len(pat)]`；要求 `off <= len(h)` 且 `len <= len(h) - off`，越界返回 `false` 且不修改；`len == 0` 或空图案无操作返回 `true` |
| `(bytes.xor_pattern_unchecked %h %off %len %pat)` | `bool` | 前提 `off + len <= len(h)`；跳过边界检查并执行与安全版相同的 XOR；无效句柄返回 `false` |
| `(bytes.set_len %h %n)` | `bool` | `n <= capacity(h)` 时把长度设为 `n`（增长部分填 0，缩短即截断）并返回 `true`；否则返回 `false` 且不修改 |
| `(bytes.capacity %h)` | `u64` | 返回当前容量；无效句柄返回 0 |
| `(bytes.data_addr %h)` | `u64` | 返回数据区首字节地址；无效句柄（`%h <= 0`）返回 0；`alloc` 效果；扩容/重分配后地址失效；需在 `unsafe` 中配合 `ptr.*` 解引用 |
| `(bytes.load_u32_le %h %off %default)` | `u64` | 从 `off` 读取 4 字节小端并零扩展；`off + 4 > len(h)` 或无效句柄返回 `%default` |
| `(bytes.store_u32_le %h %off %v)` | `bool` | 向 `off` 写入 4 字节小端 `u32` 值；`off + 4 > len(h)` 或无效句柄返回 `false` 且不修改 |
| `(bytes.copy_from_str %h %dst %s %start %end)` | `bool` | 把 `s[start:end)` 安全截断（`end = min(end, len(s))`、`start = min(start, end)`）后覆盖写到 `h` 的 `dst` 起；要求 `dst <= len(h)` 且 `n <= len(h) - dst`，越界返回 `false` 不写入；`n == 0` 且 `dst <= len(h)` 返回 `true` |
| `(bytes.load_u64_le %h %off %default)` | `u64` | 从 `off` 读取 8 字节小端；`off + 8 > len(h)` 或无效句柄返回 `%default` |
| `(bytes.store_u64_le %h %off %v)` | `bool` | 向 `off` 写入 8 字节小端；`off + 8 > len(h)` 或无效句柄返回 `false` 且不修改 |
| `(bytes.new_from_raw %p %len)` | `i64` | 从 `(ptr u8)`/`(ptr-mut u8)` 复制 `%len` 字节到新的拥有句柄；`len == 0` 返回有效空句柄；`%p` 为 null 且 `len > 0`、`len > (1<<48)`、地址无效或分配失败返回 `0`；需 `unsafe` 上下文与 `alloc` 效果 |
| `(bytes.append_raw %h %p %len)` | `bool` | 把 `%p[0..len)` 追加到 `%h` 末尾，容量不足自动扩容；无效句柄或 null 指针配非零长度返回 `false` 且不修改；`len == 0` 且句柄有效返回 `true`；需 `unsafe` 上下文与 `alloc` 效果 |
| `(bytes.copy_to_raw %h %src_off %dst %len)` | `bool` | 把 `%h[src_off .. src_off+len)` 写入 `(ptr-mut u8)` 缓冲区 `%dst`；要求 `src_off <= len(h)` 且 `len <= len(h) - src_off`，否则返回 `false` 不写入；`dst == null && len > 0` 返回 `false`；`len == 0` 且偏移合法返回 `true`；需 `unsafe` 上下文与 `alloc` 效果 |
| `(bytes.borrow_elem.shared T REGION !LOAN SRC %idx)` | `(result (ref REGION T))` | 从指向 `(Vec T)` 的共享引用 `SRC`（`%TEMP` 或 `$local`，内部具名结构体字段须为 `buf i64`/`len u64`/`cap u64`）取得元素引用；`T` 必须是 `u8`/`u32`/`u64`；校验句柄 `> 0`、步长、`bytes` 长度等于 `16 + cap*sizeof T`、`1 <= cap <= 1048576`、头部 `cap`/`len` 与 `Vec` 字段一致且 `idx < len`，失败返回 `err` 不登记贷款；成功返回指向 `16 + idx*sizeof T` 的 `ok` 引用并激活贷款/绑定区域；需要 `alloc` 效果，不需要 `unsafe`，不分配不修改缓冲 |
| `(bytes.borrow_elem.mut T REGION !LOAN SRC %idx)` | `(result (ref-mut REGION T))` | 同上，但 `SRC` 必须是 `(ref-mut REGION (Vec T))` 并返回可写元素引用 `(ref-mut REGION T)`；共享/独占种类或区域不匹配按类型错误拒绝；需要 `alloc` 效果 |

- LLVM 后端为这些原语发射内部 helper（保持与解释器一致的边界/无效句柄语义）；`get_u8/set_u8` 走直接索引，`copy_within` 使用 LLVM `memmove`，`slice_to_string` 分配独立副本，`as_string` 直接返回缓冲内部指针与截断长度。
- `bytes.xor_pattern`/`bytes.xor_pattern_unchecked` 的 LLVM helper 标记 `alwaysinline`，入口只做必要检查（安全版检查句柄与无溢出范围；unchecked 仅检查无效句柄）并一次性取出缓冲数据指针；对 `str.len(pat)` 为 1/4/16 时先用 splat/`shufflevector` 预展开一次 32 字节重复图案，随后以 128 字节展开热循环（4 个独立的 `load <32 x i8>, align 1` → `xor <32 x i8>` → `store <32 x i8>, align 1`），再接 32 字节向量循环与标量尾部；`--cpu native`/AVX2 下生成 4 个独立 `ymm` 的 `vpxor`/`vxorps` 与 `vmovups/vmovdqu` 128 字节循环，`baseline` 拆为 SSE2 16 字节操作对。其余图案长度逐字节标量处理。`bytes.copy_from_str` 调用 `@llvm.memmove.p0.p0.i64`，`set_len` 扩容部分用 `@llvm.memset` 填 0，`load_u64_le`/`store_u64_le` 与 `load_u32_le`/`store_u32_le` 使用 `align 1` 小端读写。
- 无检查热路径指令（均需 `alloc` 效果）：`(bytes.copy_within_unchecked %h %dst %src %n)` 前提 `dst + n <= len(h)` 且 `src + n <= len(h)`，跳过边界检查直接调用 `@llvm.memmove.p0.p0.i64`（无效句柄返回 `false`）；`(bytes.copy_from_str_unchecked %h %dst %s %start %n)` 前提 `dst + n <= len(h)` 且 `start + n <= str.len(s)`（无效句柄返回 `false`）；`(bytes.load_u64_le_unchecked %h %off)` 与 `(bytes.store_u64_le_unchecked %h %off %v)` 前提 `off + 8 <= len(h)`，原生后端直接 `inttoptr` + 指针运算 + `align 1` load/store，无无效句柄或边界分支（无效句柄/越界为 UB）；`(bytes.slice_to_string_unchecked %h %off %len)` 前提 `off + len <= len(h)`，零拷贝视图直接指向缓冲内部。`str` 侧对应 `(str.load_u64_le_unchecked %s %off)`、`(str.load_u32_le_unchecked %s %off)`、`(str.load_u16_le_unchecked %s %off)`（零扩展为 `u32`）、`(str.byte_at_unchecked %s %off)`（`u32`）与 `(str.slice_unchecked %s %start %end)`（零拷贝视图），原生后端同样直接发射 `getelementptr` + `align 1` load 或无检查切片构造，不生成边界/default 分支。解释器对越界/无效句柄安全返回 0、`false` 或空视图。
- `bytes.data_addr` 与 `vec.data_addr_u32` 使用同一句柄头布局（偏移 0 为数据指针），原生后端同样只做一次数据指针加载（无效句柄分支返回 0）；解释器把缓冲数据映射进模拟地址空间并返回模拟地址（无效句柄返回 0）。任何可能重新分配/迁移缓冲的操作后旧地址失效或触发陷阱；调用方应先 `bytes.reserve` 固定容量。
- 无检查数字解析指令（均需 `alloc` 效果）：`(str.count_digits8_unchecked %s %off)` 返回 `u64`，统计 `s[off..off+8]` 开头连续 ASCII 数字个数（前提 `off + 8 <= len(s)`；0..8，遇非数字停止）；`(str.parse_digits8_unchecked %s %off %count)` 返回 `u64`，解析从 `off` 起 `count` 个数字（前提 `off + count <= len(s)`、`1 <= count <= 8`、全部为数字）。原生后端使用 64 位 `align 1` load + SWAR：`count_digits8` 生成字节比较掩码后 `cttz`/`lshr 3` 得到位数；`parse_digits8` 在剩余至少 8 字节时按 `count` 将低半字节左移对齐并做三阶段甜点乘数打包（无除法/查表），剩余不足 8 字节但 `count` 位有效时走内联标量循环（无 helper 调用）；解释器逐字节实现且对越界安全截断。
- 原始内存桥接指令（`bytes.new_from_raw`/`bytes.append_raw`/`bytes.copy_to_raw`）必须在不安全上下文中出现（`unsafe` 包装或 `(safety unsafe)` 函数），并要求 `alloc` 效果；目标指针类型为 `(ptr u8)`（接受 `(ptr-mut u8)` 单向弱化）或写入用的 `(ptr-mut u8)`。原生后端 helper 使用 `malloc` 分配并跟踪数据（失败或 `len > (1<<48)`/null+`len>0` 返回 `0`），追加复用 `anl_bytes_append_str` 的扩容路径，写回使用 `llvm.memmove.p0.p0.i64`；解释器在模拟地址空间内解析原始指针并检查范围与初始化状态，与原生语义一致。
- `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut` 是泛型模板内引用的最小安全原语（模板阶段 `T` 可为类型参数，单态化后为具体 `u8`/`u32`/`u64`）；解释器把元素引用映射到 `bytes` 缓冲的模拟地址并在 `deref`/`copy`/`write` 时同步底层字节，LLVM 后端经 `@anl_bytes_borrow_elem` helper 校验后返回 `{ i1, ptr }` 结果并在元素偏移生成 `getelementptr`；验证器按贷款/区域规则登记，`result.take-ok`、`copy`/`move` 与返回同区域引用的调用结果传播贷款来源；`E_LOAN_END_LIVE_REF`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT`/`E_REGION_ESCAPE` 适用。缓冲贷款表与 `i64` 句柄来源/别名追踪（`FRESH`/`ALIAS(key)`/`UNKNOWN`，含复制句柄写入/释放拒绝与未知来源保守拒绝）已在阶段 4e-2 实现（见 `docs/GENERIC_CALLBACKS.md` §4.5.3）。
- 原有 `bytes.new/append_u8/append2_u8/append_str/append_range*/len/to_string/take_string/free` 语义见 `docs/STDLIB.md`。

### 4.12 原始指针指令

下列指令均为纯指令（不要求 `alloc` 效果），必须在不安全上下文中出现（`unsafe` 包装或 `(safety unsafe)` 函数）；Core 文本只使用 `(ptr T)`/`(ptr-mut T)`，`.anl` 的 `addr`/`(eq ...)`/`(ne ...)`/`sizeof` 等由前端降级到这些形式。完整语义与诊断码见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 5、6 节。

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(ptr.addr PLACE)` | `(ptr-mut T)` | `PLACE` 根为局部 `$name`，可嵌套 `(field ...)`/`(index ...)`，不得以 `(deref ...)` 为基；要求位置已初始化，必须写成 `(let %N (ptr.addr ...))` |
| `(ptr.load %p)` | `T` | `%p` 为 `(ptr T)` 或 `(ptr-mut T)`；`T` 限标量（不含 128 位）、`bool`、浮点或原始指针；必须写成 `let` |
| `(ptr.store %p %v)` | 无 | `%p` 必须为 `(ptr-mut T)`，`%v` 类型为 `T`；直接作为语句，不能绑定 `let` |
| `(ptr.offset %p %off)` | 与 `%p` 相同 | `%off` 为 `i64`，按字节偏移；保留只读/可写属性；必须写成 `let` |
| `(ptr.to_u64 %p)` | `u64` | 指针地址转整数；null 为 0；必须写成 `let` |
| `(ptr.from_u64 TYPE %n)` | `(ptr-mut TYPE)` | `%n` 为 `u64`，0 产生 null；`TYPE` 是目标类型而非完整指针类型；必须写成 `let` |
| `(ptr.null TYPE)` | `(ptr-mut TYPE)` | 构造全零地址指针（LLVM `null`）；必须写成 `let` |
| `(ptr.is_null %p)` | `bool` | 判断地址位是否为 0；必须写成 `let` |
| `(ptr.eq %a %b)` | `bool` | 两个同目标类型原始指针（`ptr-mut` 可弱化为 `ptr`）比较地址位；`ne` 降级为对其结果应用 `not` |

- 操作数均为临时值或位置读取结果，按现有 `copy`/`move` 规则使用；非 `unit` 结果不能丢弃。`ptr.addr` 的结果带帧来源标记，直接作为函数返回值或写入更长生命周期位置报 `E_REGION_ESCAPE`。
- `.anl` 中 `(sizeof TYPE)`、`(alignof TYPE)`、`(offsetof TYPE FIELD)` 在前端折叠为 `(const u64 VALUE)`，Core 没有独立布局指令；Core 文本直接写常量，验证器仍依据类型声明检查布局合法性。
- `(ptr.from_u64 TYPE %n)` 与 `(ptr.null TYPE)` 产生 `(ptr-mut TYPE)`，可在类型匹配位置单向弱化为 `(ptr TYPE)`；只读 `(ptr T)` 不能用于 `ptr.store`（`E_TYPE_MISMATCH`）。

### 4.13 `sync.*` 与 `thread.*` 同步原语

下列指令操作不透明 `i64` 同步/线程句柄与普通标量，不需要不安全上下文；`sync.raw_*` 原始内存原子原语尚未开放，保留给 [RAW_MEMORY.md](RAW_MEMORY.md) 后续工作。操作数均为 `%TEMP` 临时值，结果非 `unit` 时写成 `(let %N ...)`。

| 形式 | 结果类型 | 固定效果 |
|---|---|---|
| `(sync.atomic_new_u64 %v)` / `(sync.atomic_new_u32 %v)` | `i64` | `alloc task` |
| `(sync.atomic_free %h)` | `bool` | `alloc task` |
| `(sync.atomic_load_u64 %h %ord)` / `(sync.atomic_load_u32 %h %ord)` | `u64` / `u32` | `task` |
| `(sync.atomic_store_u64 %h %v %ord)` / `(sync.atomic_store_u32 %h %v %ord)` | `bool` | `task` |
| `(sync.atomic_add_u64 %h %delta %ord)` / `sub` / `..._u32` | 与值同宽 | `task` |
| `(sync.atomic_cas_u64 %h %exp %des %ord)` / `(sync.atomic_cas_u32 %h %exp %des %ord)` | `bool` | `task` |
| `(sync.mutex_new)` / `(sync.condvar_new)` | `i64` | `alloc task` |
| `(sync.mutex_free %h)` / `(sync.condvar_free %h)` | `bool` | `alloc task` |
| `(sync.mutex_lock %h)` / `(sync.mutex_try_lock %h)` / `(sync.mutex_unlock %h)` | `bool` | `task` |
| `(sync.condvar_wait %cv %m)` | `bool` | `task` |
| `(sync.condvar_signal %cv)` / `(sync.condvar_broadcast %cv)` | `bool` | `task` |
| `(sync.thread_id)` | `u64` | 无 |
| `(sync.tls_get %slot)` / `(sync.tls_set %slot %v)` | `u64` / `bool` | `task` |
| `(thread.spawn %f %arg)` | `i64` | `task alloc` 加 `%f` 签名的效果集合 |
| `(thread.join %h)` | `u64` | `task` |

验证规则：

- `sync.*` / `thread.*` 是封闭内建名集合；未知名字报 `E_UNKNOWN_NAME`。操作数数量或结果形态与上表不符报 `E_TYPE_INVALID`。
- 句柄参数 `%h`、`%cv`、`%m` 必须为 `i64`；Ordering `%ord` 与 TLS 槽位 `%slot` 必须为 `u32`；原子值/增量/比较参数宽度必须与指令姓名中的 `u64`/`u32` 一致，否则报 `E_TYPE_MISMATCH`。
- Ordering 的静态常量必须在 `0..4`：当 `%ord` 定义为 `(let %ord (const u32 N))` 且 `N > 4` 时报 `E_TYPE_INVALID`；非常量值由检查器接受、运行时按越界失败处理。
- `thread.spawn` 的 `%f` 必须是函数值类型 `(fn (params u64) (ret u64) (effects E...))` 且 `task ∈ E`；参数个数、参数/返回类型不匹配或缺少 `task` 报 `E_TYPE_MISMATCH`。`%arg` 必须为 `u64`，否则报 `E_TYPE_MISMATCH`。调用者声明的效果集合必须覆盖 `{task, alloc} ∪ E`，否则验证器按 V11 报 `E_EFFECT_MISMATCH`。`thread.join` 的 `%h` 必须为 `i64`，否则报 `E_TYPE_MISMATCH`。
- 所有操作数均为 Copy 值，按普通 `copy`/临时值规则使用，`%f` 不消费；结果均为普通标量（`i64`/`u64`/`u32`/`bool`），没有新的所有权分类、贷款或区域行为。同步句柄的 `0`/无效/已释放运行时语义与返回失败值见 [CONCURRENCY.md](CONCURRENCY.md) 第 8 节。


### 4.14 `coro.*` 状态机运行原语（附录）

`coro.*` 是 `(coro ...)` 展开（生成 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free`）与 `std.coro` 使用的状态机运行原语，解析器、检查器、验证器、解释器与 LLVM 后端均支持；它们是线性状态机 ABI 的编译器内部契约，是否作为稳定公共 Core 内建冻结到 1.0 仍待决策（见 [`COROUTINES.md`](COROUTINES.md) §6）。所有 `coro.*` 指令固定需要 `alloc` 效果，操作数为 `%TEMP`（句柄 `%h` 为 `i64`、槽位索引 `%idx` 为 `u32`、状态 `%state` 为 `i64`、槽位数 `%slots` 为 `u32`）：

| 形式 | 结果类型 | 说明 |
|---|---|---|
| `(coro.new %state %slots)` | `i64` | 旧式全 `i64` 槽位状态句柄，失败返回 `0` |
| `(coro.new_typed %state %slots "desc")` | `i64` | 类型化状态句柄；描述符逐槽为 `c`/`B`/`b`/`h`/`H`/`i`/`I`/`l`/`L`/`f`/`d`/`s`（字符串槽 `s` 为 16/8 owned `{ptr,len}`），非法字符或长度不符返回 `0` |
| `(coro.free %h)` | 无 | 释放句柄；重复/伪造/已释放句柄为安全空操作 |
| `(coro.state %h)` | `i64` | 读取状态；无效句柄返回 `-1` |
| `(coro.set_state %h %state)` | 无 | 写入状态 |
| `(coro.done %h)` | `bool` | 查询完成标记；无效句柄返回 `true` |
| `(coro.set_done %h %b)` | 无 | 设置完成标记；`true` 时清理槽位拥有缓冲 |
| `(coro.slot_get %h %idx)` | `i64` | 旧式低宽度/位模式读取；无效/不匹配返回 `0` |
| `(coro.slot_set %h %idx %v)` | `bool` | 旧式写入；无效/不匹配返回 `false` |
| `(coro.slot_get_typed %h %idx TYPE)` | `TYPE` | 按类型精确宽度读取 `TYPE`（Copy 标量或 `string`）；不匹配返回 `0`/`false`/空串；`string` 为移出语义（槽位变空，返回进程生命周期视图，移出缓冲登记进程级 `atexit` 链表且运行期不回收，长循环增长） |
| `(coro.slot_set_typed %h %idx TYPE %v)` | `bool` | 按类型写入；`TYPE string` 复制并替换/释放旧拥有缓冲并线性消费 `%v` |
| `(coro.slot_type %h %idx)` / `slot_width` / `slot_align` | `u32` | 读取槽位类型编码（1..12）/字节宽度/对齐；无效句柄/索引返回 `0` |
| `(coro.slot_offset %h %idx)` / `(coro.data_offset %h)` / `(coro.data_size %h)` | `u64` | 读取槽位数据区相对偏移/数据区起始偏移/数据区大小；无效句柄返回安全哨兵 |

布局由 `runtime/anl_coro_runtime.c` 冻结并与 LLVM `%anl.coro.state`/`%anl.coro.slot` 结构体一致（详见 [`COROUTINES.md`](COROUTINES.md) §2）；运行时严格校验存活句柄、槽位索引与类型编码，伪造/已释放句柄不触发 UB/double free。解释器与 LLVM 后端共享同一语义，门禁见 `make syntax-sugar-contract-test` 与 `make coro-*test`。
- 1.0 边界与命名规则：生成的 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 与用户函数/另一协程冲突在展开/签名阶段以 `FORMAT [SYNTAX] duplicate function name` 拒绝（不静默覆盖签名表），内部生成名/捕获槽冲突使用稳定 `E_DUPLICATE_NAME`/`E_TYPE_INVALID`/`E_UNSUPPORTED [TYPE] too many coro internal name clashes`；协程内 `defer` 以 `E_UNSUPPORTED [TYPE] defer is not supported inside coro` 明确拒绝（post-1.0 再评估清理语义）。实现上限（源码 `src/text/anl_imports.c`）：512 状态（`CORO_MAX_STATES`）/256 槽位（`CORO_MAX_SLOTS`，参数+局部）/32 参数（`CORO_MAX_PARAMS`）/1024 环境项（`CORO_MAX_ENV`）/64 match 分支（`CORO_MAX_MATCH_BRANCHES`），超限稳定拒绝；测试证据见 `make syntax-sugar-contract-test`（`tests/syntax_sugar_contract_smoke.py`）。字符串槽位 `coro.slot_get_typed ... string` 移出的视图由进程级 `atexit` 链表保活至进程退出（每次移出新增一项，运行期不回收，长循环增长属 1.0 待决策边界）。`coro.*` 仍为内部契约，公开冻结或维持内部属 1.0 待决策。

## 5. 完整示例

以下函数合法：移动拥有参数到局部，读取字段，借用局部字段读取，结束贷款，释放局部并返回。

```text
(anlir 1
  (module example.smoke)
  (types
    (type struct pair
      (field left u32)
      (field right u32)))
  (functions
    (fn main
      (params (p (own pair)))
      (ret unit)
      (effects)
      (locals (q (own pair)))
      (blocks
        (block @entry
          (let %0 (move $p))
          (store $q %0)
          (let %1 (borrow.shared !a frame (field (deref $q) left)))
          (let %2 (copy (deref %1)))
          (loan.end !a)
          (drop $q)
          (return))))))
```

这个函数应被拒绝：`%0` 被移动后再次移动 `$p`。

```text
(anlir 1
  (module example.reject)
  (types
    (type struct pair (field left u32) (field right u32)))
  (functions
    (fn main
      (params (p (own pair)))
      (ret unit)
      (effects)
      (locals (q (own pair)))
      (blocks
        (block @entry
          (let %0 (move $p))
          (store $q %0)
          (let %1 (move $p))
          (drop %1)
          (drop $q)
          (return))))))
```

第二个函数在主节点 `(move $p)` 处报告 `E_INIT_READ`。
