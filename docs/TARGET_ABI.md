# 目标 ABI 描述格式 v1

- 状态：规范草案 1
- 日期：2026-12-19
- 关联：[C 互操作与动态库](C_FFI.md)、[`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md)、[原始指针与原始内存](RAW_MEMORY.md)

本规范定义 AnLang 工具链使用的**目标 ABI 描述**。`.anlbind` 绑定文件只写目标三元组和 C ABI 配置名；工具链根据这两个名字找到唯一的描述文件，再据此检查 C 类型、布局、符号和调用约定。

目标 ABI 描述是工具链输入，不是项目源文件。项目不能提供自定义描述来改变布局或调用规则。工具链只接受内置、经过审查且与编译器实现一致的描述。

## 1. 规范形式

文件是 UTF-8 文本，单个 S 表达式：

```text
(target-abi 1
  (target <string>)
  (c-abi <profile>)
  (object-format elf|pe|macho)
  (dynamic-loader elf|pe|macho|none)
  (endian little|big)
  (pointer (size <integer>) (align <integer>))
  (symbol-prefix <string>)
  (scalars <scalar-entry>...)
  (aliases <alias-entry>...)
  (layout-version 1)
  (stack-align <integer>))
```

词法、字符串转义、重复字段拒绝和规范化规则与 [`.anlbind` 格式](ANLBIND_FORMAT.md) 相同。字段顺序不影响语义，规范化编码按上表顺序输出，`scalars` 按标量名排序，`aliases` 按名称排序，哈希使用带域分隔的 SHA-256。

`target` 与 `c-abi` 组成唯一键；工具链中同一键只能有一个描述。同一目标三元组可以使用不同 C ABI 配置，例如同一处理器架构上的不同操作系统或调用约定，但必须使用不同的 `c-abi` 名或不同目标和配置组合。

## 2. 目标属性

| 字段 | 含义 |
|---|---|
| `target` | 精确目标三元组，例如 `x86_64-unknown-linux-gnu`。必须与编译器支持的代码生成目标一致 |
| `c-abi` | C 调用约定和聚合分类配置，见第 5 节 |
| `object-format` | 目标对象和可执行文件格式：`elf`、`pe` 或 `macho` |
| `dynamic-loader` | 原生动态加载器接口：`elf`、`macho`、`pe` 或 `none`；`none` 表示不支持加载共享库 |
| `endian` | 字节序，`little` 或 `big` |
| `pointer` | 指针的大小和对齐，均为正整数 |
| `symbol-prefix` | 目标对象符号表使用的 C 符号前缀；通常为空字符串，Mach-O 为下划线 `"_"` |
| `layout-version` | 布局算法版本；v1 必须为 `1`，算法见第 4 节 |
| `stack-align` | 调用边界要求的栈对齐字节数，必须是大于零的 2 的幂，且不小于最大标量和指针对齐 |

`object-format` 与 `dynamic-loader` 描述宿主平台，不改变 C ABI 类型规则。`none` 目标不能使用运行时加载接口；链接时依赖仍由工具链和目标平台的静态/动态链接能力决定。`dynamic-loader` 与 `object-format` 不要求取值相同，例如同一对象格式可能使用不同的系统加载器接口，但当前 v1 只接受表中枚举值。

`symbol-prefix` 只影响对象符号表中的外部符号名。绑定文件里的 `symbol` 始终写 C 源码层面的名字；编译器添加前缀生成链接符号。运行时 `lib.symbol` 按目标平台的加载器接口传入 C 符号名，由该接口处理底层名称规则。

## 3. 标量模型

```text
(scalars
  (c-char (size N) (align N) (signed true|false))
  (c-schar (size N) (align N))
  (c-uchar (size N) (align N))
  (c-short (size N) (align N))
  (c-ushort (size N) (align N))
  (c-int (size N) (align N))
  (c-uint (size N) (align N))
  (c-long (size N) (align N))
  (c-ulong (size N) (align N))
  (c-llong (size N) (align N))
  (c-ullong (size N) (align N))
  (c-bool (size N) (align N))
  (c-size (size N) (align N))
  (c-ssize (size N) (align N))
  (c-ptrdiff (size N) (align N))
  (c-float (size N) (align N))
  (c-double (size N) (align N)))
```

规则：

- 以上 17 个基础标量必须全部出现且各出现一次。大小和对齐必须为正整数；对齐必须是 2 的幂。
- 每个标量的大小必须是对齐的整数倍，否则数组和结构体布局无法保证元素之间无额外填充。
- `c-char`、`c-schar`、`c-uchar` 的大小为 1、对齐为 1。C 的“一个字节”按字符类型定义。
- `c-char` 必须写明 `signed true` 或 `signed false`；其他基础标量不允许出现 `signed` 字段，符号性由名称决定。
- 整数标量的宽度必须满足 `sizeof(short) <= sizeof(int) <= sizeof(long) <= sizeof(long long)`，且这些都是不小于 1 的 2 的幂。
- `c-size`、`c-ssize`、`c-ptrdiff` 的大小必须等于指针大小。`c-size` 是无符号类型，`c-ssize` 和 `c-ptrdiff` 是有符号类型；它们各自的名称已经表达了符号性。
- `c-float` 大小必须为 4，`c-double` 大小必须为 8；工具链按 IEEE 754 binary32 和 binary64 处理。`long double`、复数、十进制浮点和半精度浮点不在 v1 支持范围。
- `c-bool` 表示 C 的 `_Bool`。大小和对齐由描述给出；安全包装函数只接受值为 0 或 1 的 C 布尔，其他整数值必须由包装层拒绝或规范化。
- 原始内存中的布尔表示沿用相同的 1 字节约束：`bool` 占用 1 字节、只允许 0/1，`ptr.load`/`ptr.store` 按字节读写并规范化，不得依赖其他位模式（当前所有目标描述中 `c-bool` 均为 `(size 1) (align 1)`，AnLang `bool` 在 `repr(C)` 布局中也占 1 字节、对齐 1）。

### 3.1 固定宽度别名

```text
(aliases
  (c-int8   <基础整数标量>)
  (c-uint8  <基础整数标量>)
  (c-int16  <基础整数标量>)
  (c-uint16 <基础整数标量>)
  (c-int32  <基础整数标量>)
  (c-uint32 <基础整数标量>)
  (c-int64  <基础整数标量>)
  (c-uint64 <基础整数标量>))
```

八个别名必须全部出现且各出现一次。目标标量可以是任一基础整数标量，但不能是 `c-char`、`c-bool`、`c-float` 或 `c-double`；被指向的标量必须有相同的大小和符号性。例如 LLP64 目标的 `c-int64` 通常指向 `c-llong`，LP64 目标通常指向 `c-long`；具体映射由描述决定。

## 4. C 布局算法

`layout-version 1` 定义以下算法：

- **标量**：大小和对齐直接取自标量表。
- **指针、函数指针**：大小和对齐等于 `pointer` 字段；当前 x86-64 System V 目标描述为 `(pointer (size 8) (align 8))`（指针 8 字节、对齐 8），原始指针类型 `(rawptr T)`/`(ptr-mut T)` 的布局与 C 指针一致。
- **枚举**：大小和对齐等于其声明指定的底层整数标量。
- **数组**：元素依次连续排列，无元素间填充；`sizeof(T[N]) = N * sizeof(T)`，对齐等于元素对齐。要求 `sizeof(T)` 是对齐的整数倍，标量规则已保证基础情形，复合类型也按下列规则修正。
- **结构体**：从偏移 0 开始。字段按声明顺序放在不小于当前偏移且对齐到该字段对齐的位置；当前偏移推进 `sizeof(field)`。结构体对齐等于所有字段对齐的最大值（空结构体不存在，最小为 1）。最终大小向上取整到结构体对齐的整数倍，末尾可以产生尾部填充。字段偏移就是放置后的当前位置。
- **联合体**：所有字段位于偏移 0；对齐等于所有字段对齐的最大值；大小等于最大字段大小向上取整到对齐的整数倍，必要时产生尾部填充。
- **命名类型**：使用上述规则解析后的布局。按值递归（一个类型的大小依赖自身）是非法的；通过指针形成递归是允许的。

字段的排列不重排，不进行尾部字段重排，不支持 `packed`、显式对齐、位域、匿名成员或零大小成员（针对 C `.anlbind` 布局描述）；结构体末尾按上方算法保留尾部填充，填充字节内容不保证为 0，不能作为 ABI 数据读取或比较。

AnLang 源语言/Core 的 `(repr c)` 结构体使用本节 `layout-version 1` 算法（字段顺序、对齐填充、最大对齐、末尾向上取整到结构体对齐）；`(repr c packed)` 是语言层扩展，不属于本文件的 C ABI 描述：字段从偏移 0 起按声明顺序连续放置、不插入字段间填充，结构体对齐恒为 1，大小为各字段大小之和且无尾部填充；读取 packed 字段必须使用 `align 1` 或按字节组装/拆分，对 packed 字段取地址后按目标类型自然对齐要求读写属于 UB。`repr(C)`/packed 的字段类型限制、布局内建 `sizeof`/`alignof`/`offsetof` 与完整算法见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 6、8 节。

如果目标机器的 LLVM 数据布局与这里按标量表算出的布局不一致，编译器必须拒绝该目标配置，不能用 LLVM 的布局悄悄覆盖描述。

## 5. C ABI 配置

`c-abi` 指定参数传递、返回值传递、寄存器使用、栈布局和聚合分类规则。v1 识别的配置名如下：

| 配置名 | 适用范围 |
|---|---|
| `sysv-amd64-v1` | x86-64 System V ABI，适用于 Linux 和遵循该 ABI 的 x86-64 系统 |
| `win64-x64-v1` | Microsoft x64 ABI |
| `aapcs64-v1` | 64 位 Arm AAPCS64 ABI，适用于 Linux 等非 Apple 目标 |
| `apple-arm64-v1` | Apple 平台的 64 位 Arm ABI |

配置名绑定到编译器和后端中已实现的调用规则，不在描述文件中用寄存器表或分类脚本定义。描述只负责把目标三元组关联到配置，并提供该目标的标量和布局参数。新增配置、修改已有配置的调用约定或聚合分类算法，必须通过规范版本或工具链实现版本引入，不能通过编辑项目文件引入。

后端按配置完成标量、指针、聚合和返回值的分类与传递。绑定格式 v1 也限制：只支持默认 C 调用约定和绑定阶段明确支持的类型；超出编译器已验证范围的聚合分类必须拒绝，不能假设 LLVM 会自动与 C 编译器一致。

编译器必须检查 `(target, c-abi)` 组合是否为其认识的组合。比如 `win64-x64-v1` 不能配到一个 AArch64 目标上；未知配置、未知组合或描述与编译器内置参数不一致时拒绝加载。

## 6. 规范示例

以下是 `x86_64-unknown-linux-gnu` 的 LP64 System V 描述：

```text
(target-abi 1
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (object-format elf)
  (dynamic-loader elf)
  (endian little)
  (pointer (size 8) (align 8))
  (symbol-prefix "")
  (scalars
    (c-char   (size 1) (align 1) (signed true))
    (c-schar  (size 1) (align 1))
    (c-uchar  (size 1) (align 1))
    (c-short  (size 2) (align 2))
    (c-ushort (size 2) (align 2))
    (c-int    (size 4) (align 4))
    (c-uint   (size 4) (align 4))
    (c-long   (size 8) (align 8))
    (c-ulong  (size 8) (align 8))
    (c-llong  (size 8) (align 8))
    (c-ullong (size 8) (align 8))
    (c-bool   (size 1) (align 1))
    (c-size   (size 8) (align 8))
    (c-ssize  (size 8) (align 8))
    (c-ptrdiff (size 8) (align 8))
    (c-float  (size 4) (align 4))
    (c-double (size 8) (align 8)))
  (aliases
    (c-int8   c-schar)
    (c-uint8  c-uchar)
    (c-int16  c-short)
    (c-uint16 c-ushort)
    (c-int32  c-int)
    (c-uint32 c-uint)
    (c-int64  c-long)
    (c-uint64 c-ulong))
  (layout-version 1)
  (stack-align 16))
```

同一描述配到 Windows x64 时，`c-long` 必须是 4 字节，`c-int64` 和 `c-uint64` 应指向 `c-llong` 和 `c-ullong`，`c-abi` 应改为 `win64-x64-v1`，并作为另一份描述存在。

## 7. 加载与验证

1. 读取文件并做与 `.anlbind` 相同的词法和结构验证；字段、声明和别名不得重复，未知字段拒绝。
2. 验证全部必需标量、固定宽度别名和引用完整性；数值范围、2 的幂、大小与对齐关系、指针大小和 `c-size` 系列大小关系全部满足。
3. 应用第 4 节算法完成布局；编译器检查 LLVM 目标数据布局和这里的结果一致。
4. 检查 `(target, c-abi)` 组合属于工具链支持的组合，且 `c-abi` 与 `object-format`、架构、目标环境相容。
5. 计算规范化哈希；哈希和描述内容一起固定进 `.anlbind` 编译结果和 `.anlo` 元数据。之后目标描述或编译器 ABI 实现版本变化时，相关绑定、包装和对象不得被静默复用。

第一版描述不定义 `long double`、向量、位域、可变参数或自定义调用约定的扩展字段；需要这些能力时必须先扩展规范和对应后端验证，不能把一个不合规签名当作普通 C ABI 调用。
