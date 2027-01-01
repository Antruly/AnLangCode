# `.anlbind` 绑定文件格式 v1

- 状态：规范草案 1
- 日期：2026-12-19
- 关联：[C 互操作与动态库](C_FFI.md)、[目标 ABI 描述格式](TARGET_ABI.md)

本规范定义 AnLang 的第一个 `.anlbind` 文件格式。`.anlbind` 描述一个 C 动态库在**一个目标平台和一个 C ABI 配置**下的外部接口。一个库需要支持多个目标时，为每个目标各写一份 `.anlbind`；这样文件内不需要条件声明，布局和符号规则也不会取决于构建目标。

`.anlbind` 只描述 ABI 表面和绑定作者的效果断言。安全包装函数属于普通 `.anl` 源码，不写在 `.anlbind` 中。

## 1. 词法和规范形式

文件是 UTF-8 文本，内容是单个带括号的 S 表达式：

```text
(anlbind 1 <字段>...)
```

注释不属于 v1 格式。键名、类型名、函数绑定 ID、字段名和参数名使用小写标识符：

```text
name    = [a-z][a-z0-9_]*
qname   = name ("." name)*
profile = [a-z][a-z0-9-]*
```

字符串用双引号包围，支持 `\"`、`\\`、`\n`、`\r`、`\t` 和 `\u{十六进制}` 转义；其他控制字符必须转义。C 符号名使用可打印 ASCII 字符组成的字符串，不含 NUL。

整数是十进制数；只有签名允许负数的字段可以带前导 `-`。布尔值是原子 `true` 或 `false`。C ABI 配置名是 `profile` 形状的原子。

规则：

- 每个表单中字段名不得重复，未知字段、错误参数个数和多余顶层表单都是错误。
- 字段在表单中的出现顺序不影响语义；规范化编码按本规范列出的顺序输出。
- 顶部 `types`、`functions`、`globals` 中的声明顺序不影响语义；规范化编码按声明 ID 排序输出。
- 结构体和联合体的字段顺序、函数参数顺序有语义，不能重排。
- 规范化编码去掉所有非必要空白；规范化哈希对规范化编码计算，使用带域分隔的 SHA-256。空白和字段书写顺序不同但语义相同的文件具有相同哈希。
- 规范解析器接受上述任意顺序；规范打印器只输出规范化顺序。编译器以哈希标识绑定；绑定语义变化必须改变哈希并触发相关安全包装重新检查。

## 2. 顶层结构

```text
(anlbind 1
  (id <qname>)
  (target <string>)
  (c-abi <profile>)
  (library <library-fields>)
  (types <type-decl>...)?
  (functions <fn-decl>...)?
  (globals <global-decl>...)?)
```

| 字段 | 必需 | 含义 |
|---|---|---|
| `id` | 是 | 绑定 ID，例如 `example.z`。同一绑定的多个目标文件共用 ID，身份由绑定 ID、目标和 C ABI 配置共同确定 |
| `target` | 是 | 精确目标三元组，必须与已安装的目标 ABI 描述一致 |
| `c-abi` | 是 | C ABI 配置名，必须与目标 ABI 描述一致 |
| `library` | 是 | 本地库身份和链接名 |
| `types` | 否 | 命名类型声明；按需出现 |
| `functions` | 否 | 函数声明；按需出现 |
| `globals` | 否 | 数据符号声明；按需出现 |

`library` 表单：

```text
(library
  (runtime-name <string>)
  (link-name <string>)?)
```

`runtime-name` 是加载器看到的库名：ELF 的 soname、Mach-O 的 install name 或 Windows 的 DLL 文件名。`link-name` 是链接器使用时的库标识，例如 ELF 和 macOS 下传给 `-l` 的名字，或 Windows 的导入库名。只在运行时加载、不参与链接的绑定可以省略 `link-name`。库的搜索目录、允许的加载路径和链接策略由 `.anldep` 声明，不写进 `.anlbind`。

目标三元组与 C ABI 配置必须解析到工具链中唯一的目标 ABI 描述；找不到、存在歧义或版本不支持时失败。

## 3. 类型

`types` 中所有命名类型在同一个命名空间内互相可见，声明顺序不影响解析。命名类型不能与标量类型名或保留表单词冲突。每个类型最多声明一次。

### 3.1 类型声明

`types` 中每个声明以 `type` 表单开头：

```text
(type opaque <name>)
(type struct <name> (field <name> <type>)... (layout-check ...)?)
(type union  <name> (field <name> <type>)... (layout-check ...)?)
(type enum   <name> (underlying <int-scalar>) (value <name> <integer>)... (layout-check ...)?)
```

- `opaque` 是不完整类型，只能作为指针目标出现，不能按值传递或作为字段。
- `struct` 和 `union` 必须至少有一个字段，字段名在类型内唯一。字段顺序就是 C 声明顺序并决定布局。格式本身没有匿名成员语法，位域不映射。`anlangc bindgen` 对 C11 匿名 `struct`/`union` 成员（无标签、无声明符的成员定义）递归展平：其成员按声明位置提升为外层聚合的普通命名字段，偏移为匿名成员偏移加内部字段偏移（匿名联合的提升字段可重叠；匿名成员的大小、对齐与填充计入外层布局，联合内匿名结构体保留嵌套结构体偏移）；`.anlbind` 仍输出扁平字段列表，格式不变。重复提升名、空匿名成员与命名域为匿名聚合类型（`struct { ... } in;`、匿名聚合数组 typedef）仍不支持；需要时通过 C 中间层导出命名访问函数。
- `enum` 的底层类型必须是有符号或无符号整数标量，不能是浮点、布尔或另一个枚举。枚举成员名唯一，值必须在底层类型可表示范围内；不同成员可以有相同数值。枚举的布局等于底层整数类型。
- 不支持灵活数组成员、零长数组、`_Atomic`、向量类型、`long double`、复数类型和编译器扩展的对齐或打包属性。需要这些布局时使用显式中间层。指针声明符 `*` 后的 `restrict`、解析后基类型为指针的基位置 `restrict`（如指针 typedef `restrict ip`）与函数参数数组括号内 `restrict` 由 `anlangc bindgen` 接受并作为别名提示忽略（不改变 `.anlbind` 类型拼写/布局/ABI，与去 `restrict` 头文件产物逐字节一致）；非指针 `restrict` 与字段/typedef/全局/类型名中的数组方括号 `restrict` 仍拒绝。
- `anlangc bindgen` 生成的 `types` 声明按类型名排序，字段/枚举值保持 C 声明顺序（匿名成员提升字段位于匿名成员声明位置，内部字段顺序保持 C 声明顺序）；对基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 的命名聚合/枚举会附带按布局算法计算出的 `layout-check`（不调用 C 编译器；含匿名成员时布局与 clang `sizeof`/`_Alignof`/`offsetof` 一致），未定义且仅作指针目标的标签输出为 `opaque`。结构体/联合体定长数组字段发射为 `(array ELEM N)`（多维/嵌套数组按外层优先嵌套，如 `int m[2][3]` 为 `(array (array c-int 3) 2)`）；任意层级指针递归发射 `(ptr ELEM)`/`(ptr-const ELEM)` 且不泄漏 typedef 别名。数组 typedef 解析为规范数组类型后用于字段；数组或数组 typedef 参数按 C 规则退化为元素指针，结构体/联合体字段外的 `(array ...)` 不会由生成器输出；柔性/零长/未定长数组、指向数组的指针、函数指针数组与数组返回不在生成器接受范围内。枚举成员初始化器与数组长度接受有界整数常量表达式子集（整数字面量含 `u`/`U`/`l`/`L` 后缀、字符字面量与转义、括号、一元 `+`/`-`/`~`/`!`、二元算术/位/关系/相等/逻辑运算、三元 `?:`、先前已声明枚举常量引用），按 64 位二补码定义回绕语义求值并把计算后的整数写入 `(value ...)`/`(array ... N)`（格式本身不变）；受限 `sizeof(TYPE)`（仅基线目标；支持标量合法组合、内置别名与 typedef、完整命名 struct/union/enum、任意层指针及定长/多维数组，结果按无符号 64 位整数与既有算术/三元/枚举范围检查组合；非基线目标、表达式、`void`、未知类型、不完整或 opaque 标签（即使仅作指针目标）、函数与函数指针、指向数组抽象声明符、数组零/负长度、尺寸溢出、缺括号/空/缺 `)`、非指针 `restrict`、数组方括号内 `restrict` 以稳定诊断拒绝（指针 typedef 基位置 `restrict` 接受并忽略）；`#if`/`#elif` 条件表达式中的 `sizeof` 仍按既有消息拒绝）与受限 `_Alignof(TYPE)`/C23 `alignof(TYPE)`（两者为等价别名，同样仅基线目标；支持标量合法组合、内置别名与 typedef、完整命名 struct/union/enum、任意层指针及定长/多维数组，按 C 类型对齐表取值，结果作为无符号 64 位整数参与既有算术/三元/枚举范围检查；非基线目标、表达式、`void`、未知或不完整/opaque 类型、函数与函数指针、指向数组抽象声明符、数组零/负长度、尺寸溢出、缺括号/空/缺 `)`、非指针 `restrict`、数组方括号内 `restrict` 以稳定诊断拒绝（指针 typedef 基位置 `restrict` 接受并忽略），诊断按源码拼写使用 `_Alignof` 或 `alignof`；`#if`/`#elif` 条件表达式中的 `_Alignof`/`alignof` 仍按既有消息拒绝，`alignof` 仅在常量表达式求值器中识别，声明中的同名函数/变量与 `alignof_foo` 等标识符保持普通 C 标识符）与受限整数类型转换 `(TYPE) expr`（仅枚举成员初始化器、定长数组长度及枚举/数组上下文对象式整数宏体、基线目标；目标限 `_Bool`/`bool`、整数标量合法组合、内置别名与整数标量 typedef、完整命名或 typedef 枚举（按底层整数标量）；按目标 8/16/32/64 位宽截断 64 位二补码值，有符号符号扩展、无符号零扩展并标记无符号，`_Bool`/`bool` 零→0、非零→1，结果参与既有算术/比较/三元/无符号优先与枚举范围检查，`(3)`/`(A)` 等仍为括号表达式；非基线目标为 `casts require the baseline x86-64 SysV target`，非整数目标（浮点/指针/聚合/数组/函数/`void`/非整数 typedef）为 `casts to non-integer types are not supported in bindgen constant expressions`，`long double` 为 `long double is not supported by bindgen`，未知标签/种类不符为 `unknown type '<tag>' in constant expression cast`/`tag '<tag>' is not a <kind> in constant expression cast`，不完整/未完成枚举为 `incomplete enum '<name>' cannot be used in a cast in bindgen`，匿名形式为 `unsupported cast type form in bindgen`，缺类型/缺 `)`/缺操作数/缺标签名为 `FORMAT`，非指针 `restrict`（指针 typedef 基位置 `restrict` 已接受，但指针目标转换仍按非整数转换拒绝）/`_Atomic`/`_Complex` 与不合法组合沿用稳定拒绝；`#if`/`#elif` 与其中求值的宏体保持 `casts are not supported in bindgen constant expressions`）与赋值/逗号/浮点/字符串表达式、除零/模零、`INT64_MIN / -1`、越界移位计数、负值左移、未知或前向/自引用枚举常量与超过 64 层嵌套以稳定诊断拒绝，枚举值仍须落在底层整数标量范围内、数组长度仍须为正整数。文件作用域及 struct/union 成员列表中的 `_Static_assert(...)` 与 C23 `static_assert(...)` 声明由同一常量表达式求值器按声明位置检查但不写入 `.anlbind`（不含断言的既有头文件产物逐字节不变；struct/union 成员断言可位于成员前/后/之间、多次出现及匿名 struct/union 成员体内，不生成字段也不影响布局/偏移/`layout-check` 输出，求值时所在聚合仍不完整，故对其自身 `sizeof`/`_Alignof`/`alignof` 按既有不完整类型诊断拒绝）：条件可用 `sizeof(TYPE)`、`_Alignof(TYPE)`/C23 `alignof(TYPE)`、整数类型转换、活动对象式整数宏与先前已声明枚举常量（后续声明/前向引用不可见，UB 稳定拒绝，非活动条件分支内的断言不求值不诊断）；可选消息须为一个或多个相邻普通 `"..."` 字符串字面量（转义校验但不解码，非字符串/未闭合/非法转义为 `FORMAT`）；条件为 0 时以 `E_TYPE_INVALID` `static assertion failed in bindgen constant expression` 拒绝（带消息时追加 `: <消息>`，保留转义原文、非可打印字节替换 `?`、按 64 字节截断，空消息省略后缀），诊断锚定 `_Static_assert`/`static_assert` 关键字 span 且失败不写输出；enum 体内、函数参数列表与数组长度等不允许位置中的断言以 `E_UNSUPPORTED` `static assertions are only supported at file scope or inside struct/union member lists in bindgen`（数组长度等表达式位置按既有常量表达式诊断）拒绝；畸形语法（缺 `(`/`)`/`;`、空括号、逗号无消息、消息后多余 token 等）为稳定 `FORMAT` 消息（`expected '(' after static assertion`、`expected ')' or ',' after static assertion condition`、`expected ')' after static assertion condition`、`expected ')' after static assertion message`、`expected ';' after static assertion`、`expected string literal message in static assertion`、`unterminated string literal in static assertion message`、`invalid escape in static assertion message string literal`）。`anlangc bindgen` 还在同一常量表达式求值器中解析解析器级宏表（`#define NAME BODY` 对象式整数宏、`#define NAME(args) ...` 函数式宏与 `#undef NAME`，按有效包含顺序与使用位置生效，`#undef` 同时清除两类宏；函数式宏仅记录定义性供 `defined`/`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 与 `#undef` 使用、从不展开或求值，重定义总接受且最后定义生效、畸形参数列表保持接受，同名对象式/函数式共用命名空间并由后定义替换；相同对象式重定义允许，不同对象式重定义与畸形定义以 `FORMAT` 拒绝，空体/仅注释体对象式宏接受并仅在常量表达式使用时以 `E_TYPE_INVALID` 拒绝，前向/`#undef` 后引用以 `E_TYPE_INVALID` 拒绝，函数式宏名用于常量表达式以 `E_UNSUPPORTED`（`function-like macro 'NAME' is not supported in bindgen constant expressions`）稳定拒绝，宏体沿用同一文法与 UB 规则、诊断锚定最外层使用处，宏展开深度上限 32）；宏只在 bindgen 生成阶段解析，不写入 `.anlbind`，也不能替代类型名或声明记号；常量表达式之外的宏、系统头与受限条件编译之外的预处理仍不展开。`anlangc bindgen` 还支持受限整数条件编译指令 `#if`/`#ifdef`/`#ifndef`/`#elif`/`#elifdef`/`#elifndef`/`#else`/`#endif`（`#` 与指令词间可有空白、尾随注释允许、续行先拼接）：每文件独立条件栈上限 64 层（超出为 `E_UNSUPPORTED` `conditional directive nesting exceeds limit of 64`），`#if`/`#elif` 复用上述有界整数常量表达式求值器并采用预处理语义（`defined NAME`/`defined(NAME)` 不展开操作数并按当前宏表与 `#undef` 返回 1/0（对象式与函数式宏定义均返回 1），未定义标识符求值为 0，解析为函数式宏的非 `defined` 操作数以 `E_UNSUPPORTED`（`function-like macro 'NAME' is not supported in bindgen constant expressions`）稳定拒绝），只保留活动分支的文本、声明、引号 `#include` 与 `#define`/`#undef` 事件，非活动分支跳过全部文本且不诊断/不内联 include/不记录宏（仅扫描嵌套条件指令，正确跳过注释、字符串/字符字面量与续行）；未闭合条件、孤立 `#elif`/`#else`/`#endif`、`#else` 后的 `#elif`/`#else`、畸形 `defined`/`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 与表达式语法错误以稳定 `FORMAT`/`E_UNSUPPORTED` 诊断拒绝，`#if` 中除法/模零、坏移位、`INT64_MIN / -1`、`sizeof`/`_Alignof`/`alignof`、类型转换（保持 `casts are not supported in bindgen constant expressions`）、浮点/字符串字面量、函数式宏操作数与尾随 token 沿用或映射到既有求值器消息；条件指令行从展开输出移除且活动片段行映射保持。`anlangc bindgen` 同时接受文件作用域外部数据声明并输出按全局 ID 排序的 `(globals ...)`：`extern` 可选、支持多声明符与无初始化器暂定声明，标量/指针/typedef/按值 `struct`/`union`/`enum` 与指向不完整标签的指针均可；`mutable false` 对应解析后对象类型顶层 `const`（含 `const T`、`T const`、const typedef、`const struct` 与 `T *const`），`const T *` 指针对象本身仍为 `mutable true`；`static`、带初始化器定义、数组、函数指针、`void` 与按值不完整/`opaque` 全局由稳定诊断拒绝。`anlangc bindgen` 也以受限方式内联本地引号 `#include "..."`：路径相对当前包含文件目录解析（支持子目录与 `..`，拒绝绝对路径），按规范化 `realpath` include-once 跳过重复包含及自/互包含环，嵌套上限 32 层、全部输入合计上限 16 MiB（超限、缺失/不可读与畸形指令以稳定诊断拒绝且不写输出）；本地引号包含与显式目录尖括号包含共享按规范化 `realpath` 的 include-once、32 层嵌套与 16 MiB 总输入上限；尖括号 `#include <...>` 仅在提供显式 `--include-dir`/`-I` 目录时按顺序搜索 `<dir>/<name>`（首个存在且可读的常规文件胜出，缺失静默跳过，未提供目录时全部跳过，不隐式搜索当前目录、系统目录或打包系统头），绝对路径（前导 `/`、`\` 或盘符 `X:`）以 `E_UNSUPPORTED` 拒绝，候选存在但不可读/非普通文件以 `IO` 拒绝且不回退后续目录，空/控制字符路径为 `FORMAT`，嵌套过深（`angle-bracket include nesting exceeds limit of 32`）与总输入过大沿用既有上限诊断；被尖括号包含的文件内嵌套引号包含相对其所在目录解析、嵌套尖括号包含使用同一目录列表；非活动条件分支内的尖括号包含不搜索、不读取、不诊断；`#pragma` 与其它未识别指令行仍跳过且不求值；`#warning` 在活动与非活动分支均接受并跳过（不诊断、不失败、不影响产物字节）；活动分支的 `#error` 以 `E_UNSUPPORTED` 稳定拒绝（指令词后文本去首尾空白并剔除块/行注释后非空时消息为 `#error directive in bindgen: <文本>`，空或仅注释时为 `#error directive in bindgen`，锚定指令位置，被包含文件带 `<文件>:<行>:<列>` 前缀，fail-fast 不解析后续声明且不写输出），非活动分支的 `#error` 跳过；`#error`/`#warning` 与其它指令一样允许 `#` 后空白、行续行与完整指令词匹配（`#errors` 等仍按未识别指令跳过）；引号包含位于非活动条件分支（如 `#if 0`）内时不展开、不读取文件且不消耗 include-once，位于活动分支时按上述规则内联；声明按有效包含顺序解析后再按上述排序规则输出；不含条件指令的头文件生成结果逐字节不变，被包含文件内诊断消息带 `<文件>:<行>:<列>` 前缀并锚定到顶层 `#include` 行，顶层诊断行号保持原头文件位置。

### 3.2 布局校验

`layout-check` 可选，用来防止绑定声明与 C 头文件的实际布局不一致：

```text
(layout-check
  (size <integer>)
  (align <integer>)?
  (offset <field-name> <integer>)*)
```

`size` 和 `align` 必须为正整数；`offset` 中的字段必须属于当前结构体或联合体。默认由编译器按目标 ABI 从字段序列计算扁平布局，再逐项比较给出的值；任何不一致都是绑定错误。未给出的属性不校验。`enum` 也可以写 `size` 和 `align`，但不能写字段偏移。

当 `layout-check` 同时给出 `size`、`align` 与每个字段的 `offset`，且声明偏移相对字段对齐、落在 `size` 内、首个字段偏移为 0、可由带匿名 struct/union 成员的递归展平布局解释（允许匿名联合重叠与内层结构体偏移）并由最大尾部对齐上取整恰好得到 `size` 时，该完整显式布局被接受为有效布局（供生成器表达 C11 匿名 struct/union 展平后重叠或带填充的字段偏移）；不完整、对齐/越界/最小尺寸不一致或与默认扁平布局不符的篡改仍以 `layout-check field offset mismatch`/`layout-check size mismatch`/`layout-check align mismatch` 拒绝。

### 3.3 类型表达式

```text
type    = scalar | c-void | name
        | (ptr type)
        | (ptr-const type)
        | (array type N)
        | (fnptr (params type...) (ret ret-type))

ret-type = type | c-void
```

- `c-void` 只能作为指针目标或函数返回类型；不能作为参数、字段、数组元素或被按值传递。
- `ptr` 和 `ptr-const` 的 ABI 表示相同，都是目标平台的指针；`ptr-const` 只表达指向只读数据的意图，帮助包装层判断是否能写入，不替代 C 侧的 const 检查。
- `(fnptr (params ...) (ret ...))` 是 C 函数指针，使用目标的默认 C 调用约定，固定参数个数，不能变参，也不能声明是否可能展开；函数指针类型只用于存储和传递，调用它的规则由包装层负责。命名类型声明只有 `opaque`/`struct`/`union`/`enum`，因此 `anlangc bindgen` 将函数指针 typedef 别名解析后内联为 `(fnptr ...)` 写入参数或字段类型（以及回调自身的返回类型）；头文件函数返回函数指针仍被生成器以 `E_UNSUPPORTED` 拒绝；生成器接受与参考解释器 trampoline 一致的标量/枚举/任意层级指针/`void` 签名（最多 6 参数，含浮点时最多 3 参数），回调参数中的数组声明按 C 规则退化为元素指针并可用；拒绝变参、嵌套函数指针、按值聚合、位域、数组或函数指针返回、数组 of 函数指针、多维数组参数和超限回调签名。
- `(array T N)` 只允许出现在结构体或联合体字段中；长度必须是正整数，元素类型必须是完整对象类型。作为函数参数时 C 数组会退化为指针，绑定必须直接写指针类型。
- 命名类型引用只能引用同一个 `.anlbind` 中声明的类型，不能跨绑定引用类型。

### 3.4 标量类型名

以下标量名对所有目标存在，其大小、对齐和符号性来自目标 ABI 描述：

```text
c-char c-schar c-uchar
c-short c-ushort c-int c-uint
c-long c-ulong c-llong c-ullong
c-bool
c-size c-ssize c-ptrdiff
c-float c-double
```

固定宽度 C 类型名通过目标 ABI 描述的别名解析：

```text
c-int8 c-uint8 c-int16 c-uint16 c-int32 c-uint32 c-int64 c-uint64
```

固定宽度类型必须解析到尺寸和符号性相同的整数标量；目标不提供某个宽度时，该名称不可用。`c-char` 的符号性单独由目标描述给出，因为它随目标变化。

## 4. 函数声明

```text
(fn <name>
  (symbol <string>)
  (symbol-version <string>)?
  (params (<name> <type>)*)
  (ret <ret-type>)
  (variadic true)?
  (effects <effects>)
  (unwind none)
  (call-conv c)?)
```

- `<name>` 是函数绑定 ID，在函数命名空间内唯一，用于 `.anl` 包装代码引用。
- `symbol` 是 C 源码层面的导出符号名，不含目标平台的符号前缀；编译器按目标 ABI 描述添加或处理前缀。符号名在同一个 `.anlbind` 的所有函数和全局变量中唯一。
- `symbol-version` 只在 ELF 目标可用，表示精确的 GNU 符号版本；其他目标出现此字段是绑定错误。需要版本选择时不能省略或猜测。
- `params` 必须出现，可以为空。参数名唯一，在安全包装中只作为文档和错误定位名称。
- 参数和返回值必须是 3.3 允许的类型。返回 `c-void` 映射为 Core 的 `unit`。
- `variadic true` 可选，表示 C 变参函数（固定参数后带 `...` 或仅 `...`）；省略时表示非变参。`anlangc bindgen` 仅在基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 目标生成变参函数声明时，在 `(ret ...)` 之后、`(effects ...)` 之前确定性输出 `(variadic true)`；非变参函数不输出该字段，既有头文件产物逐字节不变。解析器也兼容 `(varargs true)`/`(vararg true)`/裸 `(variadic)` 字段以及 `params` 列表中尾随 `...`/`varargs`/`variadic`/`(rest ...)` 等写法并识别为变参声明。变参函数的固定参数仍须满足 3.3 的类型限制；调用期的可变实参按 C 默认实参提升规则处理。函数指针 `(fnptr ...)` 仍不支持变参。
- `effects` 是绑定作者对 C 函数调用者可见效果的声明，取值为下列之一：
  - `(effects pure)`：断言函数没有可观察副作用、分配、中止或任务操作；
  - `(effects <effect>...)`：`effect` 取自 `io`、`alloc`、`abort`、`task`，写出非空子集；顺序不影响语义；
  - `(effects unknown)`：等价于 `io alloc abort task` 的保守集合。
- `unwind none` 是必需声明，表示 C 函数不会通过异常、`longjmp` 或信号跳转穿过调用边界。不能保证这一点的函数必须由 C 中间层转换成普通错误返回后再绑定。
- `call-conv c` 是唯一支持的调用约定，也是省略时的默认值。其他调用约定和按值传递尚不支持的目标聚合分类必须在绑定阶段报告，不得猜测；变参函数通过 `(variadic true)` 显式声明，`anlangc bindgen` 仅在基线 x86-64 System V 目标生成。
- 绑定中的效果声明是受审查断言，不是编译器验证的事实。安全包装函数必须传播这些效果，除非其内部另有明确的不安全效果声明和审计记录。

## 5. 全局变量声明

```text
(global <name>
  (symbol <string>)
  (symbol-version <string>)?
  (type <type>)
  (mutable true|false))
```

全局变量名在全局命名空间内唯一；符号名与函数共享 C 命名空间，不能重复。类型必须是完整对象类型，不能是 `c-void`、不透明类型或函数类型；`(array ...)` 类型表达式只允许出现在结构体/联合体字段中，作为全局类型与函数指针/不透明/`void` 类型一样由解析器以 `E_FFI_ABI` 拒绝。`mutable false` 表示 C 侧声明为只读，这只是给包装层的提示，链接器和编译器无法阻止对同一内存的写入。访问 C 全局变量只能产生原始地址或原始指针，解引用和写入仍是不安全操作。

## 6. 规范示例

```text
(anlbind 1
  (id example.audio)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library
    (runtime-name "libaudio.so.2")
    (link-name "audio"))
  (types
    (type opaque device)
    (type struct level
      (field left c-short)
      (field right c-short)
      (layout-check (size 4) (align 2) (offset left 0) (offset right 2)))
    (type enum codec
      (underlying c-int)
      (value pcm 0)
      (value opus 1)))
  (functions
    (fn get_level
      (symbol "audio_get_level")
      (params
        (d (ptr device))
        (out (ptr level)))
      (ret c-int)
      (effects io)
      (unwind none))
    (fn version
      (symbol "audio_version")
      (params)
      (ret (ptr-const c-char))
      (effects pure)
      (unwind none)))
  (globals
    (global max_channels
      (symbol "audio_max_channels")
      (type c-int)
      (mutable false))))
```

该文件只适用于 `x86_64-unknown-linux-gnu` 上的 System V AMD64 C ABI。其他目标需要各自的绑定文件；即使符号名相同，`c-long` 的大小或结构体布局也可能不同。

## 7. 验证和产物

绑定文件通过以下验证后才可用于不安全外部调用：

1. 语法、字段唯一性、声明 ID 唯一性和符号唯一性。
2. 目标三元组与 `c-abi` 存在唯一匹配的目标 ABI 描述，且编译器支持该配置。
3. 所有命名类型可解析；按值递归、不透明类型按值使用和非法字段类型被拒绝。
4. 按目标 ABI 完成布局计算，`layout-check` 全部匹配；不支持的类型和 ABI 情形被拒绝。
5. 函数参数和返回值符合 C 类型限制；效果集合合法；`unwind none` 存在；调用约定受支持。
6. 全局变量类型完整；符号和类型引用有效。

绑定产物是编译器内部的绑定描述，包含规范化哈希、目标 ABI 描述哈希、布局结果、符号和效果断言。安全包装函数编译时依赖该描述；绑定语义或目标 ABI 描述变化会使包装模块和其调用者失效。原始绑定接口不会以安全函数的形式进入 `.anhi`；进入 `.anhi` 的只能是 `.anl` 中的安全包装函数。
