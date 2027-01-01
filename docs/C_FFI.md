# C 互操作与动态库

- 状态：工作草案 0.2（C-1 链接/运行时调用、C-2 运行时加载与回调、C-3 聚合/浮点调用边界、C-4 单次调用多回调、C-5 联合体/嵌套聚合/变参调用边界、C-6 变参回调实参已实现；离线头文件转 `.anlbind` 标量、聚合/typedef、回调、变参函数原型（仅基线目标，生成 `(variadic true)`；变参回调仍拒绝）、多级指针/定长数组、外部全局变量、本地引号 `#include`、显式目录尖括号 `#include`、整数常量表达式（含受限 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换）、对象式整数宏、函数式宏定义可见性与受限条件编译切片、文件作用域 `_Static_assert`/`static_assert` 断言检查 `anlangc bindgen` 已实现；剩余边界见 §3 与 §9）
- 日期：2026-12-31
- 依赖：[编译器设计](COMPILER.md)、[Core IR 与验证规则](CORE_IR.md)、[原始指针与原始内存](RAW_MEMORY.md)
- 格式规范：[`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md)、[目标 ABI 描述格式](TARGET_ABI.md)
- 实现入口：`src/ffi/ffi.c`、`src/ffi/anldep.c`、`src/ffi/bindgen.c`、`src/text/frontend.c`、`src/validate/check.c`、`src/eval/eval.c`、`src/backend/llvm.c`、`src/main.c`、`runtime/anl_module_runtime.c`
- 测试入口：`make ffi-test`（`tests/ffi_smoke.py`、`tests/ffi/testlib.c`、`tests/ffi/x86_64-linux.anlabi`）、`make bindgen-test`（`tests/bindgen_smoke.py`，含静态归档链接、双后端对拍与篡改/构造负例，输出 `BINDGEN_OK`）、`make ffi-aggregate-test`（`tests/ffi_aggregate_smoke.py`）、`make ffi-union-varargs-test`（`tests/ffi_union_varargs_smoke.py`，并回归 `make ffi-test`/`make ffi-aggregate-test`，输出 `FFI_UNION_VARARGS_OK`）、`make ffi-multi-callback-test`（`tests/ffi-multi-callback_smoke.py`，输出 `FFI_MULTI_CALLBACK_OK`）、`make variadic-callbacks-test`（`tests/variadic_callbacks_smoke.py`，输出 `VARIADIC_CALLBACKS_OK`）

AnLang 必须能复用现有的 C 动态库。支持范围限定为 **C ABI**：链接时依赖 `.so`、`.dll`、`.dylib`，以及在运行时显式加载动态库。C++、Objective-C、C# 等语言的对象 ABI 不在范围内；需要时先提供稳定的 C 接口或中间层。

## 1. 安全边界

调用 C 代码永远是不安全操作。`.anlbind` 绑定文件和编译器只能检查声明、布局、类型转换和调用约定，不能检查动态库二进制实际导出的函数是否真的是那个签名，也不能证明 C 函数遵守文档承诺。

安全边界因此有三层：

1. **绑定声明**：精确描述目标平台的 C ABI 类型、符号、调用约定、效果声明和使用约束。
2. **不安全调用**：`call.extern` 和不安全加载接口只能出现在不安全上下文中。
3. **安全包装函数**：用不安全代码实现、对外暴露普通安全签名的一层 AnLang 函数。包装函数负责空指针、长度、范围、编码、所有权、错误码、线程和回调生命周期。编译器不能证明包装函数逻辑正确，只把它记录为受审计的信任边界。

进程内加载的原生库拥有整个进程的权限。一个有缺陷或恶意的库可以让进程崩溃、破坏内存或绕过 AnLang 的能力声明。内存安全保证只覆盖安全 AnLang 代码和正确实现的安全包装函数，不覆盖外来代码本身。需要隔离不受信任的原生库时，应使用独立进程和权限受限的接口，而不是同进程 FFI。

调用 C 动态库的项目必然依赖所选的本地库和操作系统的动态加载器。核心工具链不要求安装 C 编译器或 C 头文件；绑定和包装代码是项目自身的依赖。

## 2. `.anlbind` 绑定文件

C 接口不写在普通 `.anl` 源码里，而写在 `.anlbind` 绑定文件中。绑定文件是可编辑的源文件，描述一个本地库对外的 ABI 表面；安全包装函数仍写在 `.anl` 中。`.anlbind` 的正式语法、字段和规范化规则见 [`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md)；标量尺寸、布局和 C ABI 配置由 [目标 ABI 描述格式](TARGET_ABI.md) 定义。每份 `.anlbind` 只对应一个目标平台和一个 C ABI 配置。

绑定文件包含：

- 绑定 ID 和对应的本地库名称；链接模式下的 soname、导入库或链接名；运行时加载的允许名称或路径策略。
- 适用目标三元组和 C ABI 配置。不同目标可以使用不同字段，不能假定 `long`、指针大小或结构体布局跨平台一致。
- 符号名、调用约定、参数和返回值的 C 类型、是否为变参、是否可能不发生正常返回。
- 效果声明、所有权转移说明、线程约束和错误报告方式。这些是绑定作者代表 C 库作出的声明，不是编译器验证出的事实。
- 可选的头文件大小、偏移和对齐校验值，用于发现绑定声明与目标 ABI 不一致。

绑定通常由工具从 C 头文件离线生成，再作为 `.anlbind` 纳入项目并审查。编译 AnLang 时不需要 C 头文件、C 预处理器或 C 编译器。除常量表达式求值中受限的对象式整数宏与仅用于 `defined`/`#ifdef`/`#ifndef`/`#undef` 的函数式宏定义性外，C 宏展开、内联函数和无法用 C ABI 表达的部分需要小型 C 中间层导出普通函数，不能由绑定系统凭空还原。

`.anldep` 声明项目使用哪些 `.anlbind`、目标平台对应的本地库和运行时搜索策略。未在项目中声明的库不能被调用，默认不允许从当前工作目录或空的库名隐式加载。

一个最小形式如下，正式语法见 [`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md)：

```text
(anlbind 1
  (id example.z)
  (target "x86_64-unknown-linux-gnu")
  (c-abi sysv-amd64-v1)
  (library
    (runtime-name "libz.so.1")
    (link-name "z"))
  (functions
    (fn compress_bound
      (symbol "compressBound")
      (params (source_len c-ulong))
      (ret c-ulong)
      (effects pure)
      (unwind none))))
```

`effects pure` 在这里是绑定作者的断言。默认情况下，未声明效果的 C 函数按可能具有 `io`、`alloc`、`abort` 和 `task` 效果处理，不能当作纯函数。编译器强制调用者尊重声明效果，并把每个断言纳入审计输出；它不验证 C 库内部是否真的满足断言。

### 2.1 离线头文件转 `.anlbind`（标量、聚合/typedef、回调、变参函数原型、多级指针/定长数组、全局变量、本地/显式目录尖括号 `#include`、常量表达式（含 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换）、对象式整数宏、函数式宏定义可见性、受限条件编译、`#error`/`#warning` 指令与文件作用域 `_Static_assert`/`static_assert` 切片）

`anlangc bindgen` 是只覆盖受限 C 头文件子集的离线绑定生成器，不调用外部 C 预处理器或 C 编译器；它只在内部对本地引号 `#include "..."` 与显式 `--include-dir`/`-I` 目录搜索到的尖括号 `#include <...>` 做受限内联（未提供目录时尖括号包含仍跳过），在整数常量表达式求值中解析受限的对象式整数宏并求值受限的 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换，同时记录函数式宏定义性供条件指令与 `#undef` 可见（从不展开或求值），并支持受限整数条件编译指令、受限 `#error`/`#warning` 指令语义（活动 `#error` 拒绝、非活动 `#error` 跳过、`#warning` 活动/非活动均忽略）与文件作用域 `_Static_assert`/`static_assert` 常量断言检查（见下表与限制说明），不实现通用宏展开或完整 C 预处理：

```sh
anlangc bindgen header.h --id example.z \
  --target x86_64-unknown-linux-gnu --c-abi sysv-amd64-v1 \
  --runtime-name "libz.so.1" --link-name z \
  --include-dir include -o z.anlbind
```

支持与拒绝矩阵：

| C 头输入 | bindgen 结果 | 诊断/说明 |
|---|---|---|
| 标量、`void` 返回、任意层级 `const`/非 `const` 指针（含 `void *`、`const char *` C 字符串、`void **` 与多级指针）、普通外部函数原型（`extern` 可选）、固定宽度整数别名与 `size_t`/`ssize_t`/`ptrdiff_t` | 接受并生成确定排序绑定 | 注释、系统 `#include <...>` 与 `#pragma` 等其它未识别指令行仍被跳过（不解析系统头文件）；`#warning` 始终接受且不产生诊断，活动分支 `#error` 以 `E_UNSUPPORTED` 稳定拒绝（消息 `#error directive in bindgen` 或 `#error directive in bindgen: <文本>`），非活动分支 `#error` 跳过；条件编译指令按本表条件编译行求值并只解析活动分支；`#define`/`#undef` 按下表记录对象式整数宏及函数式宏定义性（函数式宏从不展开），主词法器不对声明/类型做宏展开；无命名类型时不生成 `types`/`layout-check` |
| 本地引号 `#include "relative.h"`（`#` 与 `include` 间可有空白，路径相对当前包含文件所在目录，支持子目录与 `..`） | 递归内联并按有效包含顺序解析声明；同一文件按规范化 `realpath` 只展开一次 | 包含文件在当前文件 `#include` 位置之前完成展开，因此后续声明可见被包含类型；包含文件内的 `#define`/`#undef` 按有效包含顺序记录并在包含位置之后对常量表达式可见；重复包含、自包含与互包含环由 include-once 跳过第二次（不产生重复声明、重复宏事件或重复诊断）；不允许绝对路径（`E_UNSUPPORTED`）；嵌套最多 32 层、总输入最多 16 MiB（`E_UNSUPPORTED`）；引号包含受条件编译门控：位于非活动分支（如 `#if 0` 内）时不展开、不读取文件（缺失文件不产生 `IO` 诊断）、不消耗 include-once，位于活动分支时按上述规则内联；每个文件维护独立条件栈（条件不能跨文件开闭），include guard（`#ifndef`/`#define`/`#endif`）按条件编译语义生效 |
| 尖括号 `#include <name>`（显式 `--include-dir DIR`、`--include-dir=DIR`、`-I DIR`、`-IDIR` 可重复，按给出顺序保留；默认未提供目录） | 未提供目录时静默跳过，不解析也不报错；提供目录时按顺序搜索 `<dir>/<name>`，首个存在且可读的常规文件（regular file，经 `stat`/`realpath`）胜出并递归内联，后续目录被遮蔽 | 仅搜索显式给出的目录，不隐式搜索当前目录、系统目录或打包系统头（即使包含文件目录存在同名 `stdio.h` 也不解析）；缺失（`ENOENT`/`ENOTDIR`）继续搜索后续目录，最终仍未找到时静默跳过且不产生诊断/输出；允许相对路径含子目录与 `..`，绝对路径（前导 `/`、`\` 或盘符 `X:`）以 `E_UNSUPPORTED`（`absolute angle-bracket include path '...' is not supported; use a relative header name`）拒绝；找到文件后共享引号包含的规范化 `realpath` include-once、32 层嵌套上限与 16 MiB 总输入上限；嵌套引号包含相对该文件所在目录解析，嵌套尖括号包含使用同一目录列表；缺失/未解析的系统符号仍需手工绑定或 C 中间层 |
| 尖括号 `#include` 错误：候选存在但不可读/非普通文件、嵌套过深、总输入过大、空/控制字符路径、畸形指令 | 拒绝且不写输出文件 | 候选路径存在但不可读或非普通文件（如目录、`stat`/`realpath` 权限错误或打开/读取失败）为 `IO`（`cannot read angle-bracket include '...'`），不静默跳过也不回退后续目录；深度超限为 `E_UNSUPPORTED` `angle-bracket include nesting exceeds limit of 32`；总输入超限沿用 `total header input size exceeds limit of 16777216 bytes`；空路径/控制字符为 `FORMAT`（`empty angle-bracket include path`、`invalid character in angle-bracket include path`）；缺 `>`、尾随多余 token 沿用 `FORMAT`（`unterminated angle-bracket include`、`unexpected tokens after #include`） |
| 引号 `#include` 错误：文件缺失/不可读、绝对路径、畸形指令（缺路径、未闭合引号或尖括号、尾随多余 token、空路径、控制字符）、嵌套过深或总输入过大 | 拒绝且不写输出文件 | 缺失/不可读为 `IO`（`cannot read quoted include '...'`）；绝对路径为 `E_UNSUPPORTED`（`absolute quoted include path ...`）；畸形为 `FORMAT`（`malformed #include directive ...`、`unterminated quoted include path`、`unexpected tokens after #include`、`unterminated angle-bracket include`、`empty quoted include path`、`invalid character in quoted include path`）；深度/总量为 `E_UNSUPPORTED`（`quoted include nesting exceeds limit of 32`、`total header input size exceeds limit of 16777216 bytes`） |
| 解析器宏表：对象式整数宏 `#define NAME BODY` 与函数式宏 `#define NAME(args) ...` / `#undef NAME`（`#` 与指令词间可有空白；`NAME` 为 C 标识符；对象式 `BODY` 去除首尾空白与首尾/行尾注释后作为替换列表（可为空，常见于 include guard）；函数式为 `NAME` 后紧跟 `(` 且无空白） | 按出现/有效包含顺序记入同一解析器宏表，按使用位置取最后一条 `#define`/`#undef` 为准；对象式整数宏仅在枚举成员初始化器、定长数组长度的整数常量表达式以及 `#if`/`#elif` 条件表达式求值中解析；函数式宏仅记录定义性，供 `#ifdef`/`#ifndef`/`#elifdef`/`#elifndef`、`defined NAME`/`defined(NAME)` 判定与 `#undef` 清除，从不展开/求值 | 函数式宏重定义（同名任意参数列表/体）总是接受，最后定义生效且不比较宏体；畸形参数列表（只要名称与紧跟 `(` 存在）保持接受为已定义函数式宏；对象式与函数式同名共用命名空间，后一个定义替换前者类型（对象式→函数式后常量表达式引用按函数式宏拒绝；函数式→对象式后按对象式求值）；相同定义的对象式重复 `#define` 允许；未 `#undef` 的不同对象式定义拒绝为 `FORMAT`（`differing redefinition of macro 'NAME'`）；`#undef NAME` 同时清除对象式与函数式宏；空替换列表的对象式宏（`#define GUARD` 或仅注释体）保持接受并记录（既有 include guard 头文件产物不变），仅在用于常量表达式时以 `E_TYPE_INVALID`（`macro 'NAME' has no value in constant expression`）拒绝；畸形 `#define`（缺名、非法名、名后非法字符）及畸形 `#undef`（缺名/非法名/多余 token）为 `FORMAT` 稳定拒绝；`#define`/`#undef` 仅在活动条件分支内记录，位于被跳过分支（如 `#if 0`）内的定义/取消不进入宏表、也不产生重定义诊断；宏只在常量表达式求值器生效，不能用作类型名/声明 token（如 `#define MYTYPE int` 后 `MYTYPE f(void);` 仍按未知类型 `E_UNSUPPORTED` 拒绝） |
| 常量表达式中的宏引用（对象式整数宏求值/函数式宏拒绝） | 标识符不是先前已声明枚举常量时按使用位置查找活动宏，递归把 `BODY` 作为完整整数常量表达式求值（同一文法/64 位二补码回绕/无符号优先转换/运行期 UB 规则），结果参与外层表达式并保留有符号/无符号属性 | 定义在使用位置之后（前向引用）或已 `#undef` 的宏以未知枚举常量拒绝（`E_TYPE_INVALID`，`unknown enum constant '...' in constant expression`）；解析为函数式宏的名称不以未知枚举常量或 0 处理，而是以 `E_UNSUPPORTED`（`function-like macro 'NAME' is not supported in bindgen constant expressions`）稳定拒绝（枚举值/数组长度/宏体一致）；宏体可引用先前已声明枚举常量与其他活动宏；自引用、互引用及超过 32 层宏展开深度为 `E_TYPE_INVALID`（`macro expansion depth exceeds limit of 32 in enum value\|array length`）；宏体内部诊断统一锚定在最外层使用处 `[行:列]`，消息与直接写表达式一致（除零/模零、`INT64_MIN / -1`、坏移位、负值左移、受限 `sizeof(TYPE)` 与整数类型转换支持的类型形式、赋值/逗号/浮点/字符串等；`sizeof` 的表达式或非法类型形式同样锚定使用处拒绝）；宏体完整表达式之后存在多余 token 为 `FORMAT`（`unexpected token after macro expansion in constant expression`） |
| 受限条件编译 `#if <整数常量表达式>`、`#ifdef NAME`、`#ifndef NAME`、`#elif <整数常量表达式>`、`#elifdef NAME`、`#elifndef NAME`、`#else`、`#endif`（`#` 与指令词间可有空白，行尾续行先拼接，行尾注释允许） | 按每文件独立条件栈（上限 64 层）求值并只保留活动分支的文本、声明、本地引号/尖括号 include 与 `#define`/`#undef` 事件；非活动分支跳过全部文本且不诊断、不内联引号/尖括号 include、不记录宏，只扫描嵌套条件指令定位外层 `#elif`/`#else`/`#endif`，正确跳过块/行注释、字符串/字符字面量与反斜杠续行以免其中 `#` 被误判为指令；已取分支后的 `#elif`/`#else` 保持非活动；include guard 模式正常生效 | `#if`/`#elif` 表达式复用下方有界整数常量表达式求值器（字符字面量、64 位二补码回绕、无符号优先、三元与同一组 UB 拒绝）并采用预处理语义：`defined NAME`/`defined(NAME)` 不展开 `NAME`，按当前宏表返回 1/0（对象式与函数式宏均按当前位置与 `#undef` 判定，函数式宏定义也返回 1）；非 `defined` 操作数且未定义为宏的标识符求值为 0（不同于枚举/数组常量表达式中的 `unknown enum constant`）；解析为函数式宏的标识符不当作 0，而是以 `E_UNSUPPORTED`（`function-like macro 'NAME' is not supported in bindgen constant expressions`）稳定拒绝（如 `#if FN(2)` 或裸 `#if FN`，宏体展开到 `#if` 中的函数式宏名同样拒绝）；活动对象式整数宏按当前位置展开；`sizeof`/`_Alignof`（即使枚举/数组/宏体常量表达式已支持受限 `sizeof(TYPE)`/`_Alignof(TYPE)`，条件指令仍按预处理语义拒绝）/整数类型转换（即使枚举/数组/宏体常量表达式已支持受限整数类型转换，条件指令及在其内求值的宏体仍以 `casts are not supported in bindgen constant expressions` 拒绝）/浮点/字符串/函数式宏操作数/尾随 token/超过 64 层表达式嵌套以既有或稳定 `FORMAT`/`E_UNSUPPORTED`/`E_TYPE_INVALID` 消息拒绝（`sizeof is not supported ...`、`_Alignof is not supported ...`、`casts are not supported ...`、`floating-point literals are not supported ...`、`string literals are not supported ...`、`function-like macro 'NAME' is not supported in bindgen constant expressions`、`unexpected token after conditional directive expression`、`constant expression nesting exceeds limit of 64 in conditional directive`）；`defined` 用法错误为 `FORMAT`（`expected identifier after defined in conditional directive`、`expected identifier after 'defined(' in conditional directive`、`expected ')' after defined in conditional directive`）；`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 缺名/非法名/多余 token 为 `FORMAT`（`malformed #<指令> directive: ...`）；未闭合条件为 `FORMAT`（`unterminated conditional directive (missing #endif)`）；孤立 `#elif`/`#else`/`#endif` 为 `FORMAT`（`unexpected #<指令> without matching #if`）；`#else` 后的 `#elif`/`#else` 为 `FORMAT`（`#elif after #else`、`#else after #else`）；条件嵌套超过 64 层为 `E_UNSUPPORTED`（`conditional directive nesting exceeds limit of 64`）；条件指令行不进展开输出，活动文本与片段行映射保持正确（被包含文件诊断仍带 `文件:行:列`）；不含条件指令的既有头文件产物逐字节不变 |
| `#error`/`#warning` 指令（`#` 与指令词间可有空白，行尾续行先拼接，完整指令词匹配故 `#errors` 等仍按未识别指令跳过） | 活动分支 `#error` 拒绝且不写输出文件；非活动分支 `#error` 跳过（不诊断不失败）；`#warning` 在活动与非活动分支均接受并跳过（不诊断不失败，空消息/仅注释消息同样接受）；活动分支的其它未识别指令仍跳过 | 活动 `#error` 为 `E_UNSUPPORTED`（`[FFI]`）：指令词后文本去除首尾空白并剔除 `/*...*/`/`//` 注释后非空时消息为 `#error directive in bindgen: <文本>`，为空（含仅注释）时为 `#error directive in bindgen`；诊断锚定指令位置（顶层为原始头文件行/列 span；被包含文件消息带 `<文件>:<行>:<列>: ` 前缀并锚定到顶层 `#include` 行），遇到即 fail-fast 不再解析后续声明且不写输出文件；位于非活动分支（含 `#if 0`、已取分支后的 `#elif`/`#else`）的 `#error` 与其中 include 的 `#error` 均跳过；`#warning` 不影响产物字节（含 `#warning` 头文件与去除后产物逐字节一致）；行续行与 `#  error` 空白拼写同其它指令 |
| 多级指针（typedef、参数/返回值、struct/union 字段、回调参数/返回） | 递归接受并发射 `(ptr ...)`/`(ptr-const ...)` | 每一层 `const` 按 C 类型准确映射：`const int **`→`(ptr (ptr-const c-int))`、`int * const *`→`(ptr-const (ptr c-int))`、`const int * const *`→`(ptr-const (ptr-const c-int))`；顶层指针对象自身的 `const`（如参数 `int * const p`）按 C 参数调整语义不误报为 `ptr-const`；任意解析层数仅受输入大小限制；指针字段/多级指针无论目标是否完整都按目标指针大小/对齐（基线 8/8）参与布局 |
| `typedef` 别名（标量、任意层指针、`const` 限定、定长数组 `typedef T arr[N]`（含多维/数组 typedef 链）、已声明的 `struct`/`union`/`enum`，可链式） | 接受并解析为规范底层类型 | 标量/指针/数组 typedef 不把别名写入 `.anlbind`；`const` 按层保留（指针对象 `const` 传播到外层 `ptr-const`，标量/数组元素 `const` 在退化指针目标时保留）；数组 typedef 作为字段展开为 `(array ...)`，作为参数按 C 规则退化为元素指针；未定长数组 typedef、指向数组的 typedef 或重复 typedef 拒绝 |
| 命名 `struct`/`union` 定义（字段为标量、typedef、任意层指针、定长数组（含多维/嵌套与标量/指针/枚举/完整命名聚合元素）、按值/指针嵌套命名聚合、自引用指针） | 接受并生成 `(types (type struct\|union ...))` | 按类型名排序；字段保持声明顺序；生成 `(layout-check (size ...) (align ...) (offset ...))`；按值使用不完整/递归字段拒绝；仅作为指针目标的不完整标签生成 `(type opaque ...)` |
| struct/union 定长数组成员与数组 typedef/多维数组（`T data[N]`、`arr4 data`、`T m[2][3]`、数组 typedef 作字段） | 接受；字段生成 `(array ELEM N)`，多维/嵌套维度按外层优先嵌套 `(array (array ELEM N) M)` | 数组布局 `sizeof = N * sizeof(ELEM)`、`alignof = alignof(ELEM)`，字段偏移按对齐规则计算；元素限标量、枚举（按底层整数标量）、指针（含多级）、完整命名 struct/union 与嵌套数组；元素为 `void`（`E_TYPE_INVALID`）、不完整/递归按值聚合或函数指针（`E_UNSUPPORTED`）拒绝；长度是整数常量表达式（含受限 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换）时按 §2.1 常量表达式规则求值（`.anlbind` 仍存计算后的正整数） |
| 数组参数与数组 typedef 参数（`T a[N]`、`T a[]`、`typedef T arr[N]` 参数、回调参数中的数组） | 接受并按 C 规则退化为 `(ptr ELEM)`/`(ptr-const ELEM)` | 保留元素 `const`（`const T a[4]`→`(ptr-const T)`、`const arr typedef` 同样保留）；`T *a[4]` 退化为 `(ptr (ptr T))`；`static`/限定符数组参数、内层 `[]` 未定长、多维数组参数（退化为指向数组的指针）以 `E_UNSUPPORTED` 拒绝 |
| 柔性数组成员（`T data[]`）、不定长数组 typedef、零长度数组（含求值为 0 的表达式）、负长度（含求值为负的表达式）、未知枚举常量或宏引用、浮点/字符串/不支持形式或类型的 `sizeof`/`_Alignof`（支持子集见下方 `sizeof(TYPE)`/`_Alignof(TYPE)` 行）/非法整数类型转换（支持子集见下方整数类型转换行）、溢出长度、数组布局溢出、数组返回（含 typedef 与回调返回）、指向数组的指针（`T (*p)[N]`/`arr *p`）、回调函数指针数组、元素为函数指针的数组、匿名聚合的数组 typedef、数组元素为 `void`/不完整/递归按值聚合 | 拒绝 | `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_FFI_ABI`/`FORMAT` 稳定消息：`flexible array types ...`、`zero-length array types ...`、`unspecified-length array types ...`、`array length must be a positive integer constant ...`、`unknown enum constant '...' in constant expression`、`division by zero in constant expression`、`shift count is out of range in constant expression`、`array of function pointer types ...`、`pointer-to-array types ...`、`multidimensional array parameters ...`、`function cannot return an array type ...`、`array of void is not allowed`、`incomplete ... array element`、`recursive by-value ...` 等 |
| `struct S;` / `union U;` / 仅指针使用的前向标签（后续可补定义） | 接受 | 从未定义且仅作指针目标时输出 `opaque`；按值或数组元素使用在声明处要求完整类型 |
| 命名 `enum E { ... }`、`typedef enum { ... } name;`、C23 显式底层类型 `enum E : <integer> { ... }` | 接受并生成 `(types (type enum ...))` | 默认底层 `c-int`；成员支持隐式递增、显式整数常量表达式初始化器（见下方常量表达式规则）、负值、十六进制/八进制字面量、后缀与尾逗号；成员名须为小写；成员名全头唯一、值须落在底层整数标量范围内（越界 `E_TYPE_INVALID`）；不同成员可同值；底层必须是有符号/无符号整数标量（拒绝浮点/`_Bool`/枚举/指针） |
| 枚举成员与数组长度中的整数常量表达式 | 接受有界确定性子集并求值（`.anlbind` 仍存计算后的整数） | 文法：整数字面量（十进制/十六进制/八进制，`u`/`U`/`l`/`L` 后缀）、字符字面量（`'a'` 与 `\n`/`\t`/`\'`/`\xHH`/`\ooo` 等转义，按字节值零扩展，多字符字面量拒绝）、括号、一元 `+`/`-`/`~`/`!`、二元 `*`/`/`/`%`/`+`/`-`/`<<`/`>>`/`<`/`<=`/`>`/`>=`/`==`/`!=`/`&`/`^`/`|`/`&&`/`||`、三元 `?:`、整数类型转换 `(TYPE) expr`（限下一行支持子集），以及对**先前已声明**枚举常量或活动对象式整数宏的引用（同一枚举更早成员、更早枚举与按位置可见的宏均可；未知/前向/自引用/`#undef` 后引用为 `E_TYPE_INVALID`）；赋值/逗号/浮点/字符串表达式稳定拒绝（`E_UNSUPPORTED`/`FORMAT`）；受限 `sizeof(TYPE)` 与整数类型转换分别见下两行；求值为 64 位二补码、有符号算术按 2^64 定义回绕（与既有单字面量幅值处理一致）、常规算术转换简化为“无符号优先”，字面量带 `u`/`U` 或幅值超过 `INT64_MAX` 视为无符号；运行期 UB 稳定拒绝：除零/模零、`INT64_MIN / -1`、移位计数不在 `[0, 63]`、对负值左移均为 `E_TYPE_INVALID`；嵌套深度超过 64 为 `FORMAT`；宏展开深度上限 32（见上两行）；数组长度还须求值为正整数（非正为 `E_UNSUPPORTED`，零值保持 `zero-length array types ...`，超 `SIZE_MAX` 保持 `E_TYPE_INVALID`） |
| 常量表达式中的 `sizeof(TYPE)`（枚举成员初始化器、定长数组长度、在枚举/数组上下文求值的对象式整数宏体） | 仅基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 支持；接受 `sizeof ( TYPE )`（类型名必须带括号）：C 标量类型说明符及其合法组合（`_Bool`、`char`/`signed char`/`unsigned char`、`short`/`short int`/`signed short`/`signed short int`/`unsigned short`/`unsigned short int`、`signed`/`int`/`signed int`/`unsigned`/`unsigned int`、`long`/`long int`/`signed long`/`signed long int`/`unsigned long`/`unsigned long int`、`long long`/`long long int`/`signed long long`/`signed long long int`/`unsigned long long`/`unsigned long long int`、`float`、`double`，及主解析器已接受的 `bool`）、内置别名（`int32_t`/`uint64_t`/`size_t`/`ssize_t`/`ptrdiff_t` 等）与已声明 typedef（含数组/指针/完整命名聚合与枚举）、已声明且完整的命名 `struct`/`union`/`enum`（不完整或 opaque 标签即使仅作指针目标也拒绝）、任意层指针（含 `void *`；基类型或 `*` 后的 `const`/`volatile` 接受并忽略，均按 8/8 计）、定长数组及多维数组（长度为同一有界整数常量表达式并可嵌套 `sizeof`；元素类型限标量/枚举/完整命名聚合/指针/数组）；结果为无符号 64 位值，可参与既有算术/比较/三元与枚举范围检查 | 非基线目标拒绝为 `E_UNSUPPORTED`（`sizeof requires the baseline x86-64 SysV target`）；`#if`/`#elif` 及条件指令中的宏体不适用并保持既有 `E_UNSUPPORTED`（`sizeof is not supported in bindgen constant expressions`）；`sizeof` 后缺括号（`sizeof x`/`sizeof int`）为 `E_UNSUPPORTED`（`sizeof requires a parenthesized type name in bindgen constant expressions`）；括号内为非类型表达式（`sizeof(1)`/`sizeof(a + b)`/`sizeof(x)`/`sizeof(枚举常量)` 及未知类型名）为 `E_UNSUPPORTED`（`sizeof of expressions is not supported in bindgen constant expressions`）；`sizeof(void)` 为 `E_TYPE_INVALID`（`invalid application of sizeof to void type`）；未定义标签为 `E_TYPE_INVALID`（`unknown <kind> '<tag>' in sizeof`），标签种类不符为 `E_TYPE_INVALID`（`tag '<tag>' is not a <kind> in sizeof`），不完整/opaque 标签或 typedef 为 `E_UNSUPPORTED`（`incomplete <kind> '<name>' cannot be used with sizeof in bindgen`）；函数类型/函数指针（含函数指针 typedef）与指向数组的抽象声明符（`int (*)[3]`/`int (*)(void)`）为 `E_UNSUPPORTED`（`unsupported sizeof type form in bindgen`）；`restrict` 为 `E_UNSUPPORTED`（`qualifier 'restrict' is not supported by bindgen`/`pointer qualifier 'restrict' is not supported by bindgen`），`_Atomic`/`_Complex`/`long double` 沿用稳定拒绝；`sizeof` 内数组未定长为 `E_UNSUPPORTED`（`incomplete array type cannot be used with sizeof in bindgen`），零/负长度为既有 `E_UNSUPPORTED`（`zero-length array types are not supported by bindgen`/`array length must be a positive integer constant in bindgen`），超 `SIZE_MAX` 或尺寸乘法溢出为 `E_TYPE_INVALID`（`array length out of range in bindgen`/`sizeof type size overflows in bindgen`）；`sizeof()`、缺 `)`、未终止或缺 `]` 为 `FORMAT`（`expected type name inside sizeof`/`expected ')' after sizeof type name in bindgen`/`expected ']' in sizeof array type in bindgen`）；`sizeof(int) +` 等尾随 token 仍由表达式解析器拒绝；不合法标量组合为 `E_TYPE_INVALID`（`invalid C type specifier combination`） |
| 常量表达式中的 `_Alignof(TYPE)`（枚举成员初始化器、定长数组长度、在枚举/数组上下文求值的对象式整数宏体、文件作用域 `_Static_assert`/`static_assert` 条件） | 仅基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 支持；接受 `_Alignof ( TYPE )`（类型名必须带括号）：C 标量类型说明符及其合法组合（`_Bool`/`bool`、`char`/`signed char`/`unsigned char`、`short`/`short int`/`signed short`/`signed short int`/`unsigned short`/`unsigned short int`、`signed`/`int`/`signed int`/`unsigned`/`unsigned int`、`long`/`long int`/`signed long`/`signed long int`/`unsigned long`/`unsigned long int`、`long long`/`long long int`/`signed long long`/`signed long long int`/`unsigned long long`/`unsigned long long int`、`float`、`double`，`const`/`volatile` 限定接受并忽略）、内置别名（`int32_t`/`uint64_t`/`size_t`/`ssize_t`/`ptrdiff_t` 等）与已声明 typedef（解析为标量/指针/数组/完整命名聚合或枚举者继承其对齐）；已声明且完整的命名 `struct`/`union`/`enum`（标签或 typedef 别名；struct/union 取其计算布局对齐，enum 取底层整数标量对齐）；任意层指针（含 `void *` 与 `*` 后 `const`/`volatile`）按 8 计；定长数组及多维数组 `T[N]`（长度由同一有界整数常量表达式求值，可嵌套 `sizeof`/`_Alignof`，须为正非零）按 C 规则取元素对齐；结果为无符号 64 位值，可参与既有算术/比较/三元/枚举范围检查及 `_Static_assert` 条件 | 非基线目标拒绝为 `E_UNSUPPORTED`（`_Alignof requires the baseline x86-64 SysV target`）；`#if`/`#elif` 及条件指令中的宏体不适用并保持既有 `E_UNSUPPORTED`（`_Alignof is not supported in bindgen constant expressions`）；`_Alignof` 后缺括号为 `E_UNSUPPORTED`（`_Alignof requires a parenthesized type name in bindgen constant expressions`）；括号内为非类型表达式（`_Alignof(x)`/`_Alignof(1)`/`_Alignof(a + b)`/`_Alignof(枚举常量)` 及未知类型名）为 `E_UNSUPPORTED`（`_Alignof of expressions is not supported in bindgen constant expressions`）；`_Alignof(void)` 为 `E_TYPE_INVALID`（`invalid application of _Alignof to void type`）；未定义标签为 `E_TYPE_INVALID`（`unknown <kind> '<tag>' in _Alignof`），标签种类不符为 `E_TYPE_INVALID`（`tag '<tag>' is not a <kind> in _Alignof`），不完整/opaque 标签或 typedef 为 `E_UNSUPPORTED`（`incomplete <kind> '<name>' cannot be used with _Alignof in bindgen`）；函数类型/函数指针（含函数指针 typedef）、指向数组的抽象声明符（`int (*)[3]`/`int (*)(void)`）与匿名聚合/枚举形式为 `E_UNSUPPORTED`（`unsupported _Alignof type form in bindgen`）；`restrict` 为 `E_UNSUPPORTED`（`qualifier 'restrict' is not supported by bindgen`/`pointer qualifier 'restrict' is not supported by bindgen`），`_Atomic`/`_Complex`/`long double` 沿用稳定拒绝；数组未定长为 `E_UNSUPPORTED`（`incomplete array type cannot be used with _Alignof in bindgen`），零/负长度为既有 `E_UNSUPPORTED`（`zero-length array types are not supported by bindgen`/`array length must be a positive integer constant in bindgen`），超 `SIZE_MAX` 或尺寸乘法溢出为 `E_TYPE_INVALID`（`array length out of range in bindgen`/`_Alignof type size overflows in bindgen`）；`_Alignof()`、缺 `)`、未终止或缺 `]` 为 `FORMAT`（`expected type name inside _Alignof`/`expected ')' after _Alignof type name in bindgen`/`expected ']' in _Alignof array type in bindgen`）；尾随 token 由表达式解析器拒绝；不合法标量组合为 `E_TYPE_INVALID`（`invalid C type specifier combination`） |
| 常量表达式中的整数类型转换 `(TYPE) expr`（枚举成员初始化器、定长数组长度、在枚举/数组上下文求值的对象式整数宏体；不适用于 `#if`/`#elif`） | 仅基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 支持；转换按一元前缀参与既有优先级（`(int)3 + 1`、`(int)(a + b)`，支持嵌套），`(3)` 与 `(A)`（枚举常量/宏）仍是括号表达式而非转换；目标限可解析的整数标量：`_Bool`/`bool`、`char`/`signed char`/`unsigned char`、`short`/`short int`/`signed short`/`signed short int`/`unsigned short`/`unsigned short int`、`signed`/`int`/`signed int`/`unsigned`/`unsigned int`、`long`/`long int`/`signed long`/`signed long int`/`unsigned long`/`unsigned long int`、`long long`/`long long int`/`signed long long`/`signed long long int`/`unsigned long long`/`unsigned long long int`（`const`/`volatile` 限定符接受并忽略）、内置别名（`int8_t`/`uint32_t`/`uint64_t`/`size_t`/`ssize_t`/`ptrdiff_t` 等）与解析为整数标量的已声明 typedef、以及完整命名 enum 标签或 typedef 枚举（按声明/默认底层整数标量转换）；按目标位宽（8/16/32/64）截断 64 位二补码值：有符号目标从目标位宽符号扩展并标记有符号，无符号目标零扩展并标记无符号，`_Bool`/`bool` 零→0、非零→1（无符号），结果参与既有算术/比较/三元/常规算术转换“无符号优先”与枚举范围检查；转换不抑制操作数内的 UB（如 `(int)(1/0)` 仍报除零），操作数内可嵌套 `sizeof` 与转换 | 非基线目标拒绝为 `E_UNSUPPORTED`（`casts require the baseline x86-64 SysV target`）；`#if`/`#elif` 及在其内求值的宏体保持既有 `E_UNSUPPORTED`（`casts are not supported in bindgen constant expressions`）；非整数目标（`float`/`double`、指针含 `void *`、struct/union、数组、函数类型、`void`、解析为非整数/指针/聚合的 typedef）为 `E_UNSUPPORTED`（`casts to non-integer types are not supported in bindgen constant expressions`）；`long double` 为 `E_UNSUPPORTED`（`long double is not supported by bindgen`）；未定义标签或类型名为 `E_TYPE_INVALID`（`unknown type '<tag>' in constant expression cast`），标签种类不符为 `E_TYPE_INVALID`（`tag '<tag>' is not a <kind> in constant expression cast`），不完整/opaque 或未完成枚举为 `E_UNSUPPORTED`（`incomplete enum '<name>' cannot be used in a cast in bindgen`）；匿名 struct/union/enum 转换形式为 `E_UNSUPPORTED`（`unsupported cast type form in bindgen`）；缺类型/缺 `)`/缺操作数/空括号/缺标签名为 `FORMAT`（`expected type name in constant expression cast`、`expected ')' after cast type name in constant expression`、`expected <kind> tag name in constant expression cast`、`expected integer constant expression`）；`restrict`/`_Atomic`/`_Complex` 沿用稳定拒绝；不合法类型组合为 `E_TYPE_INVALID`（`invalid C type specifier combination`） |
| 文件作用域 `_Static_assert(条件);` / `_Static_assert(条件, "消息");`（含 C23 `static_assert(...)` 拼写） | 接受并求值，不向 `.anlbind` 输出任何内容 | 条件复用枚举/数组/宏体的有界整数常量表达式求值器并可在条件中使用受限 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换（`#if` 的预处理限制不适用）；按声明在头文件中的位置求值，仅先前已声明枚举常量、已声明类型/typedef/聚合标签与活动对象式整数宏可见（后续声明/前向引用为 `E_TYPE_INVALID` `unknown enum constant '...' in constant expression`，`#if` 中未定义标识符求值为 0 的预处理语义不适用）；非零通过，零为 `E_TYPE_INVALID`（`static assertion failed in bindgen constant expression`，带消息时追加 `: <消息>`），诊断锚定 `_Static_assert`/`static_assert` 关键字 span，失败不写输出；可选消息须为一个或多个相邻普通 `"..."` 字符串字面量（转义按 C 规则校验但不解码；失败消息保留转义原文、非可打印字节替换 `?`、按 64 字节截断；空消息省略后缀）；位于 `#if 0` 等非活动分支的断言随分支跳过（不求值、不诊断、不触发缺失 include）；条件可用 64 位回绕/无符号优先/三元/字符字面量等既有规则 |
| `_Static_assert`/`static_assert` 拒绝矩阵：条件求值为 0（含 `sizeof`/`_Alignof` 不匹配）、除零/模零/坏移位/除法溢出、未知或前向标识符（含未定义宏名与 `defined(...)`）、`sizeof`/`_Alignof` 表达式或 `void`/不完整/未知类型、非整数/指针/聚合/数组/`void`/函数转换、非基线目标上的 `sizeof`/`_Alignof`/转换、畸形语法（缺 `(`/`)`/`;`、空括号、逗号后缺消息、非字符串消息如数字、消息后多余 token、未闭合/非法转义消息、条件后尾随 token）、以及非文件作用域位置（struct/union/enum 体内、函数参数列表） | 拒绝且不写输出 | 条件/UB/宏/类型错误沿用常量表达式求值器稳定消息（`E_TYPE_INVALID`/`E_UNSUPPORTED`/`FORMAT`，上下文名为 `static assertion`，如 `expected integer constant expression in static assertion`、`division by zero in constant expression`、`unknown enum constant '...' in constant expression`、`sizeof of expressions is not supported in bindgen constant expressions`、`casts to non-integer types are not supported in bindgen constant expressions`、`sizeof requires the baseline x86-64 SysV target`、`casts require the baseline x86-64 SysV target`）；条件为 0 为 `E_TYPE_INVALID`（`static assertion failed in bindgen constant expression` 或带 `: <消息>`）；语法为 `FORMAT`（`expected '(' after static assertion`、`expected ')' or ',' after static assertion condition`、`expected ')' after static assertion condition`、`expected ')' after static assertion message`、`expected ';' after static assertion`、`expected string literal message in static assertion`、`unterminated string literal in static assertion message`、`invalid escape in static assertion message string literal`）；非文件作用域为 `E_UNSUPPORTED`（`static assertions are only supported at file scope in bindgen`）；失败/拒绝不产生部分 `.anlbind` 输出 |
| `typedef struct { ... } name;` / `typedef union { ... } name;` / `typedef enum { ... } name;` | 接受 | 匿名聚合/枚举以 typedef 名作为 `.anlbind` 类型名（须小写且不与既有类型名冲突）；`typedef struct { ... } *ptr;`、`typedef struct { ... } arr[4];` 等未直接命名类型的匿名 typedef 被拒绝 |
| 非基线目标/ABI 出现 `struct`/`union`/`enum` | 拒绝 | `E_UNSUPPORTED`：聚合/枚举支持固定为 `--target x86_64-unknown-linux-gnu` 与 `--c-abi sysv-amd64-v1`；仅标量/指针/标量或数组 typedef（不发射布局）的头文件仍可用于其他目标字符串（不生成布局校验） |
| 位域、匿名嵌套聚合、空结构体/联合体/枚举、重复字段/枚举成员/typedef/标签、大写 `struct`/`union`/`enum` 标签、字段名、枚举成员名、非法底层/越界枚举值 | 拒绝 | `E_UNSUPPORTED`/`E_FFI_ABI`/`E_TYPE_INVALID`/`FORMAT`，对应位域/匿名聚合/空类型/重复/小写标识符/整数标量/越界等稳定消息 |
| 函数指针/回调 typedef（`typedef R (*cb)(P...);`，可链式别名）、直接回调参数（`int f(int (*cb)(int), ...)`）与结构体回调字段（`void (*cb)(int);`） | 接受并内联为 `(fnptr (params ...) (ret ...))` | 支持 `void`/标量/枚举（按底层整数标量）/任意层级指针参数（含回调数组参数退化后的指针），以及 `void`/标量/指针返回；回调签名与参考解释器 trampoline 支持边界一致：最多 6 个参数，含浮点参数时最多 3 个参数；typedef 别名不写入产物；回调指针字段按目标指针大小/对齐（基线 8/8）参与 `layout-check` 偏移与总大小计算 |
| 回调签名超限/不支持形式：变参回调 `...`、嵌套函数指针（回调参数/返回为函数指针、指向函数指针的指针）、按值聚合参数或返回、位域等字段、普通函数类型参数 `cb(int)` 或函数返回函数指针（含 `typedef` 回调返回）、回调数组返回、超过 6 参数或含浮点的超过 3 参数 | 拒绝 | `E_UNSUPPORTED`/`E_TYPE_INVALID`/`FORMAT` 稳定消息（`variadic callbacks ...`、`nested function pointer ...`、`callbacks with aggregate ...`、`more than 6 parameters`、`more than 3 parameters`、`plain function-typed parameters ...`、`function returning a function pointer ...`、`function cannot return an array type ...`） |
| 函数返回数组（`typedef int arr4[4]; arr4 f(void);`、`int f(void)[4];`、回调或函数指针返回数组） | 拒绝 | `E_TYPE_INVALID`，`function cannot return an array type in bindgen` |
| 文件作用域数据声明：`extern` 可选、多声明符（`extern int a, b;`）、无初始化器的暂定定义（`int g;`）；标量、指针/多级指针、typedef 链、按值 `struct`/`union`/`enum` 与指向不完整/`opaque` 标签的指针 | 接受并生成 `(globals (global ID (symbol "C符号") (type T) (mutable true\|false))...)`，按全局 ID 排序 | 声明 ID 与 C 符号须为小写标识符（`symbol` 写入实际 C 符号名）；`extern` 可省略，无初始化器暂定声明按外部符号声明处理，多声明符逐个展开并按 C 声明规则共享基础类型；`mutable false` 当且仅当解析后的对象类型顶层为 `const` 限定（`const int g`、`int const g`、`const struct S g`、`const` typedef、`char *const p`、`int **const p`），`const char *p`/`const int *p` 指针对象本身仍为 `mutable true`；`const` 不写入 `(type ...)`，仅体现在 `(mutable false)`；typedef 不泄漏别名；不完整标签仅可作指针目标，按值使用时要求完整类型 |
| 全局变量拒绝矩阵：`static` 内部链接变量、带初始化器定义（`extern int g = 1;`、`int g = 1;`、`int g = {1};`）、数组及数组 typedef 全局（`extern int arr[4];`，§3.3 仅允许结构体/联合体字段）、`void` 全局、按值不完整/`opaque` 标签、函数指针变量（直接或 typedef）、大写/重复/与函数符号冲突、声明语法错误（缺名、尾逗号、缺分号、多余 token、同一声明混用函数与变量声明符） | 拒绝 | `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_FFI_ABI`/`FORMAT` 稳定消息：`static/inline declarations ...`、`initialized global variable declarations ...`、`array global variables ...`、`function pointer global variables ...`、`void is only allowed ...`、`incomplete ... cannot be used by value ...`、`lowercase identifier ...`、`duplicate global declaration ...`、`function symbol collides with global symbol ...`/`global symbol collides with function symbol ...`、`expected global variable ...` 等；初始化器不会被静默忽略或生成错误可变性 |
| 变参函数原型 `...`（固定参数后或仅 `...` 的 C23 形式，含 `void` 返回、多固定参数、指针/`const char *`/`size_t`/`float`/按值聚合固定参数，可与普通函数/全局混合） | 仅基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 接受，并在 `.anlbind` 的 `(fn ...)` 中于 `(ret ...)` 后、`(effects ...)` 前确定性输出 `(variadic true)`；固定参数沿用既有类型/命名/重复/限定符校验；非变参函数不输出该字段（既有头文件产物逐字节不变） | 非基线目标以 `E_UNSUPPORTED` 拒绝（`variadic C functions require the baseline x86-64 SysV target`）；`...` 非末位/重复/位于 `...` 后的额外参数或逗号为 `FORMAT`（`'...' must be the final parameter in a function parameter list`），缺逗号（`int f(int a ...);`）为 `FORMAT`（`expected ',' or ')' in parameter list`），`void` 与 `...` 混用仍按 `void is only allowed ...` 拒绝；`...` 出现在字段/typedef/全局声明中保持稳定拒绝，回调签名中的 `...` 仍以 `E_UNSUPPORTED` `variadic callbacks are not supported by bindgen` 拒绝；变参函数定义体仍以 `function definitions are not supported by bindgen` 拒绝 |
| `_Atomic`/`volatile`/`restrict`/`long double`、函数定义、`static`/`inline` | 拒绝 | `E_UNSUPPORTED`（对应限定符/构造消息） |
| 大写或非小写符号、重复声明、非法参数、空函数集 | 拒绝 | `E_FFI_ABI`；截断/畸形为 `FORMAT`；非法类型组合为 `E_TYPE_INVALID` |
| CLI 缺参数或未知选项 | 拒绝 | 用法错误退出码 2；绑定拒绝退出码 1，且不写输出文件 |

- 生成的绑定函数按绑定 ID 确定性排序，`(globals ...)` 按全局 ID 确定性排序（每个条目含 `(symbol "C符号")`、规范 `(type T)` 与 `(mutable true|false)`），`(types ...)` 按类型名确定性排序；声明解析顺序遵循有效包含顺序（`#include` 内容在指令处先展开），最终输出排序与不含 include 的等价扁平化头文件逐字节一致；对象 `(effects unknown)` 保守映射为 `io | alloc | abort | task`，由绑定审查者按库契约收紧；`link-name` 可选，未提供时省略；仅含全局声明的头文件也会生成绑定。
- 本地 `#include` 仅做受限声明内联：引号包含 `#include "..."` 以 `options.source_path`/CLI 输入路径所在目录为基准解析相对路径（嵌套时相对当前包含文件目录），尖括号包含 `#include <...>` 仅在提供显式 `--include-dir`/`-I` 目录时按顺序搜索 `<dir>/<name>`（首个存在且可读的常规文件胜出，缺失静默跳过，未提供目录时全部跳过）；两者共享按规范化 `realpath` 维护的已访问集合实现 include-once（重复包含、自包含和互包含环均跳过后续展开；同一文件先引号后尖括号或反之只展开一次），不读取绝对路径，嵌套深度上限 32、全部输入合计 16 MiB。候选存在但不可读/非普通文件等非 `ENOENT`/`ENOTDIR` 失败以 `IO` 稳定拒绝且不回退；被包含文件内的解析诊断消息带 `<文件>:<行>:<列>: ` 前缀，其位置锚定到顶层头文件的 `#include` 指令行；顶层文件自身（含 include 之后的声明）的 `[行:列]` 仍映射到原始头文件位置。条件编译仅支持上表所列受限整数条件指令，每个文件独立维护条件栈（条件不能跨文件开闭），非活动分支内的引号/尖括号 include 不展开、不搜索、不读取且不产生缺失/IO 诊断；函数式宏仅记录定义性而不展开；不实现通用 C 宏展开与完整 C 预处理（宏类型、函数式宏调用/展开、声明/类型位置替换、`#if` 中的非整数表达式、系统头查找与 `#pragma` 等其它指令语义仍需显式声明或 C 中间层；`#error`（活动分支拒绝、非活动分支跳过）与 `#warning`（始终接受跳过）按上表语义处理）。
- 文件作用域 `_Static_assert`/`static_assert` 断言只做解析、求值与检查，不进入 `.anlbind`：条件用枚举/数组/宏体同一有界整数常量表达式求值器（可用受限 `sizeof(TYPE)`、`_Alignof(TYPE)` 与整数类型转换），按声明位置求值（后续声明/前向引用不可见）；非零通过，零以 `E_TYPE_INVALID`（`static assertion failed in bindgen constant expression`，带消息时附加经净化的 64 字节截断消息）锚定关键字 span 拒绝且不写输出；可选消息只接受普通字符串字面量（支持相邻字面量拼接，转义校验不解码），非字符串/畸形语法为稳定 `FORMAT`；struct/union/enum 体内与参数列表中的断言以 `E_UNSUPPORTED`（`static assertions are only supported at file scope in bindgen`）拒绝；非活动条件分支内的断言不解析不求值；不含断言的既有头文件产物逐字节不变。
- 布局校验值由 bindgen 按 [目标 ABI 描述格式](TARGET_ABI.md) 的 `layout-version 1` 算法和内置 LP64 x86-64 System V 标量/指针对齐表（`c-long` 8、任意层级指针与函数指针 8、`c-char` 有符号、数组 `N * sizeof(ELEM)` 且对齐等于元素对齐等）自行计算，不调用 C 编译器；只对基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 的命名聚合/枚举生成。非基线目标不接受聚合/枚举，因此不会伪造跨目标偏移。
- 产物直接进入现有 `.anlbind` 解析与消费路径（`ffi-check`/`ffi-run`/`ffi-emit-llvm`），不新增 ABI；`ffi-check` 另外校验枚举底层整数类型、成员值范围与重复成员、结构体/联合体重复字段、数组正长度/完整元素/布局、全局名/符号重复与函数/全局符号冲突，拒绝 `void`/不透明/数组/函数指针全局绑定类型，并允许指针指向自引用/不完整命名类型与 `(ptr (ptr ...))`/`(ptr-const ...)` 递归组合。端到端静态链接用法：

```sh
anlangc bindgen gen.h --id example.gen --target x86_64-unknown-linux-gnu \
  --c-abi sysv-amd64-v1 --runtime-name "$PWD/libgen.so" --link-name gen \
  -o gen.anlbind
anlangc ffi-check tests/ffi/x86_64-linux.anlabi gen.anlbind app.anl
anlangc ffi-run   tests/ffi/x86_64-linux.anlabi gen.anlbind app.anl
anlangc ffi-emit-llvm tests/ffi/x86_64-linux.anlabi gen.anlbind app.anl app.ll
clang -O2 app.ll libgen.a -o app -lm -ldl   # 静态归档；动态链接用 -L. -lgen -Wl,-rpath,.
```

- 验收门禁 `make bindgen-test`（`tests/bindgen_smoke.py`，输出 `BINDGEN_OK`）覆盖：`#error`/`#warning` 指令正例（活动/非活动 `#warning` 接受且无诊断、非活动分支 `#error` 跳过、条件/include 非活动分支内 `#error` 跳过、`#warning` 混合声明与无告警头文件逐字节一致、`#errors` 未识别指令跳过）与负例（顶层/空消息/仅注释/注释剥离/续行/活动 `#if`/`#elif`/嵌套/被包含引号与尖括号活动文件带 `文件:行:列` 前缀/宏门控的活动 `#error` 以 `E_UNSUPPORTED` `#error directive in bindgen[: <文本>]` 稳定拒绝、锚定位置、fail-fast 且不写输出）、变参函数原型正例（多固定参数、指针/`const char *`/`size_t`/`float`/按值聚合固定参数、`void` 返回、仅 `...`、与非变参函数/全局混合、`(variadic true)` 字段顺序与重排字节稳定、既有非变参头文件产物逐字节不变、真实 clang 变参 C 库默认实参提升动态/静态双后端对拍）与负例（非基线目标 `variadic C functions require the baseline x86-64 SysV target`、`...` 非末位/重复/缺逗号/尾随逗号、`void` 与 `...` 混用、结构体字段/typedef/全局中的 `...`、变参函数定义体、变参回调 `variadic callbacks ...`）、文件作用域 `_Static_assert`/`static_assert` 正例（`_Static_assert(1)`、带字符串/相邻拼接/转义消息、`sizeof(int)`、`sizeof(struct ...)` 与布局校验、`_Alignof(TYPE)` 标量/typedef/指针/完整命名聚合与枚举/定长与多维数组/数组 typedef/宏体/表达式与布局、宏值、整数转换、枚举常量、多条断言、`#ifdef`/`#if 1` 活动分支、`#if 0` 跳过假条件与缺失 include、C23 `static_assert` 拼写、真实 clang 编译库动态/静态双后端对拍、无断言头文件逐字节稳定）与负例（条件为 0 及带消息/截断/锚定位置、`sizeof` 不匹配、除零/模零/坏移位、未知/前向/未定义标识符与 `defined`、`sizeof` 表达式、非整数转换、缺 `(`/`)`/`;`、空括号、逗号无消息、非字符串消息、尾随 token、未闭合/非法转义消息、struct/union/enum 体内与参数列表拒绝、失败不写输出），同一真实头由 clang 编译 C 库并由 bindgen 解析（标量、`void`、任意层指针与逐层 `const` 映射、`void *`、`void **`、C 字符串、typedef 链/const 传播/数组与多级指针 typedef、匿名与命名 struct/union、定长数组字段与数组 typedef/多维嵌套数组、数组参数与数组 typedef 参数/回调数组参数退化、嵌套/自引用指针/前向 opaque、enum 显式底层/负值/尾逗号、枚举成员与数组长度整数常量表达式求值正例（运算符/字符字面量/跨枚举引用/三元/后缀字面量与表达式数组长度及布局、受限 `sizeof(TYPE)` 标量/typedef/指针/多维数组/完整命名聚合与枚举/宏体/表达式及真实 clang sizeof 库动态静态双后端对拍与布局校验、整数类型转换 `(TYPE) expr` 全整数宽度/有符号无符号/`_Bool`/内置别名与 typedef/完整枚举/嵌套/二元与三元/宏体/数组长度正例及真实 clang 类型转换库动态静态双后端对拍与布局校验、无类型转换头文件与字面量等价头文件产物逐字节一致）、对象式整数 `#define`/`#undef` 宏常量表达式正例（宏体表达式、嵌套/递归引用与 32 层边界、相同重定义与 `#undef` 后重定义、行尾/块注释、多行续行、引用先前枚举常量、跨本地引号 include 位置可见性、条件内宏按分支记录、真实 clang 宏库 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 动态/静态双后端对拍，函数式宏仅记录定义性（不展开）且既有 HEADER 产物逐字节不变、函数式宏定义性条件正例（`defined NAME`/`defined(NAME)`、`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 定义/未定义、`#undef` 与重定义、对象式/函数式同名切换、条件门控声明与引号 include、畸形参数列表接受、真实 clang 函数式宏条件库 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 动态/静态双后端对拍））、聚合/枚举/数组字段按值与指针参数和返回、函数指针 typedef/别名链、直接回调参数与结构体回调字段）、真实 C 回调库的 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 解释器与原生逐行对拍（标量/浮点/枚举/`void`/多级指针/数组参数回调与上下文标量、结构体回调字段布局及 C 侧调用）、真实 C 数组/指针库的双后端逐行对拍（多维/枚举/结构体/指针数组字段与 `ffi.make` 嵌套数组合成、`int **`/`const int **`/`int ***` 多级指针函数与字段、typedef 数组与指针参数退化、按值含数组/多级指针聚合的传参与 `ffi.get` 字段读取语义）、真实 C 全局变量库的双后端逐行对拍（`extern.global.get`/`set` 覆盖可变标量/指针/结构体/联合体/枚举、不可变 const 标量/指针/结构体/枚举与 typedef const、多声明符、暂定声明、不透明指针与空/非空指针值；动态 `.so` 与静态归档链接一致且静态可执行文件不依赖动态库；不可变写入拒绝）、同一份 IR 分别链接动态 `.so` 与静态 `.a` 且结果一致（静态可执行文件不依赖动态库）、生成的 `layout-check` 尺寸/对齐/偏移/枚举底层/枚举范围/重复字段/缺失命名类型/重复枚举名/回调签名字段偏移/数组长度/零长度数组篡改负例、签名/参数个数/缺失函数/缺失运行时库/缺失符号/效果契约负例、非基线目标聚合拒绝与标量目标兼容，本地引号 `#include` 内联（兄弟/子目录/`..` 相对包含、嵌套包含链、`#include <...>` 跳过且不解析同名本地文件、默认 include-once 的重复包含与自/互包含环、无 include 头文件与手工扁平化头文件产物逐字节一致、条件分支门控引号 include（`#if 0` 内跳过且缺失文件不报 `IO`、`#if 1` 内联）、真实 clang 编译 C 库经 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 动态/静态链接双后端对拍，以及缺失/绝对路径/畸形语法/跨头重复声明/大小写错误在包含文件中的 `文件:行:列` 定位、顶层错误行映射、32 层深度边界与 16 MiB 输入上限拒绝）、显式 `--include-dir`/`-I` 尖括号 `#include <...>` 正例（`--include-dir DIR`/`--include-dir=DIR`/`-I DIR`/`-IDIR` 四种拼写、首个目录遮蔽后续目录、多目录回退与子目录/`..`、跨目录嵌套尖括号、尖括号包含文件内相对引号包含、引号+尖括号同 realpath include-once 双向、活动 `#if 1` 展开与非活动 `#if 0` 跳过且不产生 IO 诊断、缺失尖括号包含静默跳过、无尖括号头文件与无 `--include-dir` 产物逐字节稳定）、真实 clang `-I` 与 bindgen `--include-dir` 动态/静态双后端对拍，以及绝对路径/空与控制字符/畸形/嵌套深度 33/总输入 16 MiB/目录候选 `IO` 负例与 CLI 缺失/空值/未知选项退出码 2）、受限条件编译正例（`#if 1`/`#if 0`、算术/宏值 `#if`、`#ifdef`/`#ifndef`、`defined X`/`defined(X)`、`#elif` 链与 `#else`、嵌套条件、`#elifdef`/`#elifndef`、包围声明与引号 include 的条件、条件前宏定义影响分支、include guard、`#if` 字符字面量、被跳过注释/字符串/字符中的 `#` 不干扰嵌套、条件前后包含文件与顶层诊断行号映射、真实 clang 条件编译库动态/静态双后端对拍、无条件下既有 HEADER/AGG/CALLBACK/GLOBALS/ARR 夹具逐字节稳定）与条件编译负例（未闭合 `#if`/`#ifdef`/`#ifndef`、孤立 `#endif`/`#else`/`#elif`、`#else` 后 `#elif`/`#else`、缺失/非法/尾随 `#if` 表达式与 `defined` 用法错误、`#if`/`#elif` 中除零/模零/坏移位/负移位/`INT64_MIN / -1`/`sizeof`/类型转换（条件指令及宏体保持 `casts are not supported ...`）/浮点/字符串/函数式宏操作数/尾随 token、超过 64 层条件嵌套、畸形 `#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 名、非活动分支内畸形 include 被忽略）、以及上述 C 构造拒绝矩阵（含多级指针 const/typedef/嵌套指针、定长/多维数组与数组参数、柔性/零长/不定长数组与常量表达式负例（除零/模零/坏移位/负移位/负值左移/未知枚举常量/前向与自引用/不支持形式或非法类型的 `sizeof`（表达式、`void`、不完整/未知类型、函数与函数指针、指向数组抽象声明符、零/负数组长度、溢出、缺括号/空/缺 `)`、`restrict` 限定符、非基线目标）/整数类型转换负例（非整数/指针/聚合/数组/void/函数类型、不完整或未完成枚举、未知类型、不合法组合、匿名形式、缺类型/缺操作数/缺括号/空括号、内部除零与坏移位、非基线目标）与赋值/逗号/浮点/字符串/深嵌套/缺失操作数/双运算符/非法字面量）、宏负例（函数式宏用于枚举/数组/宏体常量表达式与 `#if`/`#elif` 操作数（`E_UNSUPPORTED` `function-like macro 'NAME' is not supported in bindgen constant expressions`）、空体/仅注释体宏用于常量表达式、缺名/非法名/名后非法字符/不同重定义/畸形 `#undef`、自引用与互引用/33 层深度超限、前向引用、`#undef` 后引用、宏体非法 `sizeof` 形式/非法整数类型转换/浮点/字符串/赋值/逗号/除零/模零/坏移位/尾随 token、宏用作类型名仍未知类型）、指向数组的指针、多维数组参数、数组返回、函数指针数组、数组元素非法、静态/带初始化器/数组/void/不透明/函数指针/重复/大写/语法全局变量与位域/变参回调/嵌套/聚合/超限回调/语法负例）。`.anh`/`.anlo`/`.anla` 的契约、ABI/布局版本、校验和与二进制篡改负例分别由 `make dual-abi-test`、`make dual-abi-dynamic-test`、`make anla-cli-test` 固定；`bindgen` 不改变这些原生 ABI 语义，也不开放闭包、动态 ABI 或新运行期能力。
- 仍不接受的头文件构造包括：除常量表达式中的对象式整数宏与受限整数条件指令外的通用 C 宏展开（宏类型、函数式宏调用/展开、声明/类型位置替换）、受限整数条件指令之外的完整 C 预处理（非整数 `#if` 表达式、跨文件条件、`#pragma` 等其它指令语义；`#error`/`#warning` 已按 §2.1 支持）、系统头文件解析（本地引号 `#include` 与显式目录尖括号 `#include` 已受限内联，未提供目录或未找到的尖括号包含仍跳过，不隐式解析系统头，见上）、受限 `sizeof(TYPE)`/`_Alignof(TYPE)` 与整数类型转换子集之外的 `sizeof`/`_Alignof`/转换形式（表达式、`void`、不完整/未知类型、函数/函数指针/指向数组抽象声明符、零/负数组长度、溢出、`restrict` 限定符、非基线目标，以及转换到浮点/指针/聚合/数组/函数/`void`/不完整枚举或未知类型）及 `#if`/`#elif` 条件表达式中的 `sizeof`/`_Alignof` 与类型转换、赋值/逗号/浮点/字符串形式、位域、柔性/零长度/未定长数组、指向数组的指针、多维数组参数、函数指针数组、数组返回、匿名聚合的数组 typedef、匿名嵌套聚合、非基线目标变参函数、回调变参/嵌套函数指针/按值聚合回调/超限回调签名、带初始化器的全局变量定义、`static`（内部链接）全局变量、数组或函数指针全局变量、按值不完整/`opaque` 全局类型、`static`/`inline` 函数、跨目标聚合布局（需按目标 ABI 另行扩展）、C 中间层生成。这些情况由 C 中间层或后续切片处理。

## 3. C ABI 类型映射

C 类型必须在 `.anlbind` 中显式映射，不能从 AnLang 固定宽度整数猜测：

| C 侧 | `.anlbind` 绑定类型 | 规则 |
|---|---|---|
| `void` 返回 | `c-void` | 进入 Core 后对应 `unit`；作为指针目标时表示不透明类型 |
| `char`、`signed char`、`unsigned char` | `c-char`、`c-schar`、`c-uchar` | 不默认按文本处理；`c-char` 的符号性由目标描述给出 |
| `short`、`int`、`long`、`long long` | `c-short`、`c-int`、`c-long`、`c-llong` 及其无符号形式 | 宽度和对齐由目标描述决定 |
| `int32_t` 等定宽类型 | `c-int32`、`c-uint32` 等固定宽度名称 | 通过目标描述的别名解析，目标支持时才可用 |
| `size_t`、`ssize_t`、`ptrdiff_t` | `c-size`、`c-ssize`、`c-ptrdiff` | 大小等于指针大小，不能当作固定宽度整数 |
| `float`、`double` | `c-float`、`c-double` | 对应 IEEE 754；安全包装层可映射为 `f32`、`f64`；`long double` 不支持 |
| `_Bool` | `c-bool` | 进入安全代码前必须验证为 0 或 1 |
| `T *`、`const T *` | `(ptr T)`、`(ptr-const T)` | 只在不安全上下文中解引用；空指针由原始指针值表示 |
| 函数指针 | `(fnptr (params ...) (ret ...))` | 默认 C 调用约定；Core 中加载后的函数指针为 `(extern_fn ...)` |
| 结构体、联合体 | `(struct ...)`、`(union ...)` | 布局按目标描述计算，可用 `layout-check` 校验 |
| 固定数组 | `(array T N)` | 只作为字段，不自动衰变为指针 |
| 枚举 | `(enum ... (underlying ...))` | 布局等于底层整数类型；进入 AnLang 枚举前检查取值范围 |
| 位域 | 不直接映射 | 由 C 中间层提供读写函数 |
| 字符串和字节缓冲区 | 指针或数组 | 编码、长度、结尾空字节和所有权都由包装函数明确处理 |

AnLang 的整数、浮点数和 C 类型之间没有隐式转换；语言侧整数宽度上限为 64 位，`i128`/`u128` 在解析/检查期报 `E_UNSUPPORTED`，绑定中宽度超过 64 位的整数字段/参数/返回值也在 FFI 检查中以 `E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝。跨边界时由绑定层生成显式转换：缩小整数、浮点转整数和无符号转换都使用检查形式并返回错误值；失败不能变成静默截断。长度为零的切片可能对应空指针，也可能对应非空指针，绑定必须写出调用方要求的约定，不能假定两者等价。

`repr(C)` 结构体的字段偏移、大小和上界对齐由编译器按目标 ABI 计算。绑定文件可以携带从 C 头文件得到的期望值；在生成该目标的调用代码时，布局不一致必须使编译失败。联合体必须显式选择当前有效成员，直接读取非活动成员只允许在不安全上下文中；安全包装函数通常用带标签的 AnLang 枚举跟踪活动成员。位域和依赖编译器扩展的布局没有通用 ABI，不直接支持。

边界处的原始内存表面由 `.anl`/Core 的原始指针与 `repr(C)` 布局提供：`.anlbind` 的 `(ptr-const T)` 对应语言侧 `(rawptr T)`/Core `(ptr T)`，`(ptr T)` 对应 `(rawptr-mut T)`/`(ptr-mut T)`，绑定返回值可包含 null；`repr(C)` 结构体可与 C 结构体按大小/对齐/字段偏移做布局兼容校验，`(repr c packed)` 仅作为 AnLang 内部布局类型使用。调用 `call.extern`/`call.fnptr` 仍必须位于不安全上下文，只读指针不能传给可写 C 参数，带 `alloc` 的绑定要求调用者声明 `alloc`。原始指针和 `repr(C)` 的完整规则（单向弱化、安全包装、所有权边界、布局算法与负例错误码）见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 8、9 节。按值传递和返回结构体、浮点数以及变参调用依赖目标 ABI 的详细分类规则。

按值传递和返回结构体、联合体、嵌套聚合、浮点数以及变参调用依赖目标 ABI 的详细分类规则。参考解释器与 LLVM 原生后端均按 x86-64 System V 规则递归分类并验证：联合体成员在偏移 0 处合并八字节类别（例如全浮点联合体为 SSE、`double`+整数联合体合并为 INTEGER），嵌套聚合按字段偏移递归合并，超过 16 字节的聚合按 MEMORY 使用 `sret`/`byval`。变参调用在调用点直接展开：固定参数按绑定签名检查，额外实参按 C 默认实参提升（`bool`/窄整数提升为 `int`、`float` 提升为 `double`）并允许标量、指针、按值聚合和导出 C 回调函数指针，变参调用同时设置 `%al` 为使用的 SSE 寄存器数。变参回调实参按普通 GP/栈指针传递，不占用 SSE 寄存器，并与其他回调参数一起计入单次调用最多 16 个回调参数上限；回调签名中的聚合/嵌套函数指针以及超过 16 个回调参数仍显式拒绝。

当前实现状态（2026-12-22）：

- `.anlbind` 解析/布局校验、`call.extern`/`call.fnptr`/`lib.open`/`lib.symbol`/`lib.close`/`export.fnptr`/`extern.global.get/set`/`ffi.make`/`ffi.get` 以及 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 已落地；解析器校验枚举底层必须为整数标量、枚举成员值范围/重复名、结构体/联合体重复字段、数组正长度/元素完整性/布局、全局变量名/符号重复与函数符号冲突，并拒绝 `void`/不透明/数组/函数指针全局绑定类型；允许指针引用自引用/不完整命名类型与递归 `(ptr (ptr ...))`/`(ptr-const ...)` 表达式；`make ffi-test`、`make ffi-aggregate-test`、`make ffi-union-varargs-test`、`make ffi-multi-callback-test` 与 `make variadic-callbacks-test` 在参考解释器与 clang 原生后端逐行对拍。数组字段在绑定/布局/Core 中保留元素类型与长度元数据（支持标量/指针/枚举/命名聚合/嵌套数组元素）；绑定可识别 `(variadic true)`/`(varargs true)` 与 `(params ... ...)` 变参声明并在检查期/调用期支持固定参数加可变实参；联合体 `ffi.make` 可只提供当前活动成员，按写入顺序覆盖偏移 0 的字节，读取其他成员时按 ABI 重新解释位模式。
- 原生 AnLang ABI 的显式类型化加载器复用同一组 `lib.open`/`lib.symbol`/`lib.close` 内建：当 `lib.open` 参数以 `.anl.so` 结尾时校验内嵌 `.anlmeta` 与 `anl_abi_*` 守卫符号，`lib.symbol` 的 `(lib.symbol h "SYMBOL" (fn (params ...) (ret ...) (effects ...)))` 形式解析导出符号并绑定标量 ABI 签名，`lib.close` 卸载并拒绝过期/伪造/重复关闭句柄；详见 [DUAL_ABI.md](DUAL_ABI.md) §2.6 与 `make native-module-test`。
- 参考解释器 FFI 桥支持：固定参数个数不再受 6 个或「含浮点最多 3 个」的人为限制，按 x86-64 System V 调用约定依次使用整型寄存器（`rdi`/`rsi`/`rdx`/`rcx`/`r8`/`r9`）、SSE 寄存器（`xmm0`–`xmm7`）与栈参数槽传递整型/布尔/指针/回调/`f32`/`f64` 及其混合列表；返回 `void`、整型、布尔、指针、`f32`/`f64`，以及按值聚合。按值聚合参数支持标量/指针字段、数组字段（标量/指针/枚举/命名聚合与嵌套数组元素）、联合体和嵌套聚合：`<= 16` 字节按 x86-64 System V 八字节 INTEGER/SSE coercion 递归分类（联合体各成员在偏移 0 合并类别，嵌套聚合按字段偏移合并）后在寄存器足够时按寄存器传递，寄存器不足时整个对象落到栈上；`> 16` 字节（含大数组成员/联合体聚合）按 MEMORY 类在栈上按值传递。聚合返回值中 `<= 16` 字节的标量/数组成员/联合体/嵌套聚合按同一八字节分类经 `rax`/`rdx`/`xmm0`/`xmm1` 返回；`> 16` 字节以及 ABI 归类为 MEMORY 的含数组字段标量聚合走隐藏 `sret` 指针（占用首个整型参数寄存器）。浮点参数与聚合返回可任意组合。变参 C 调用支持任意数量的额外实参（固定参数之后）：窄整数/`bool` 按 C 默认实参提升为 `int`（带符号扩展/零扩展），`f32` 提升为 `double`，指针和按值聚合按同一 SysV 分类传递；变参调用中的导出 C 回调实参按回调签名分配独立 trampoline 槽并通过 GP 或栈槽传递，回调前后夹杂的默认提升标量实参保持原 ABI 分类，进入目标前把 `%al` 设置为实际使用的 SSE 寄存器数（含固定与变参浮点参数/聚合 SSE 八字节；回调指针不增加 `%al`），聚合 varargs 同样支持寄存器与栈传入。常用回调签名仍为最多 6 个整型/指针/布尔参数或最多 3 个含浮点参数，返回上述标量/指针或 `void`；单次 FFI 调用最多支持 16 个回调参数，每个回调参数分配独立的 trampoline 槽，支持同签名/混合签名、栈上传递的回调指针、同一导出函数重复传入、C 侧多次回调以及回调体内嵌套 FFI 调用的按槽保存/恢复；全局支持整数/布尔/浮点/指针及标量字段聚合（`<= 4096` 字节）。
- 参考解释器对未支持签名显式拒绝并报 `E_UNSUPPORTED`（消息以 `reference interpreter ...` 开头）：超过 16 个回调参数（含变参回调实参）、聚合参数/返回或嵌套函数指针的回调签名，以及其它未列出的全局类型/无法分类的聚合字节布局。检查期接受变参调用中的导出 C 函数指针实参（由 `export.fnptr` / `__callback` 类型确定），参考解释器在调用前按回调签名构造 trampoline 槽并在签名不受支持时按上述 `reference interpreter ...` 前缀拒绝；非法变参实参类型（非回调的字符串及其它不支持的类型）以 `E_TYPE_MISMATCH`（`variadic FFI argument type is not supported`）拒绝，非导出 C 函数以 `E_TYPE_INVALID`（`function is not exported with C ABI`）拒绝。拒绝发生在调用前或结果解码前，不会按错误 ABI 静默调用，也不会触碰目标 C 函数。
- LLVM 原生后端在外部 C 调用（`call.extern`/`call.fnptr`）处按目标 C ABI 对聚合参数/返回做八字节分类与 coercion（当前按 x86-64 System V 验证），标量、数组成员（含嵌套数组与指针/枚举/聚合元素）、联合体和嵌套聚合使用同样的 INTEGER/SSE 递归八字节分类；联合体内部按最大对齐生成等尺寸的整数数组类型以保持字段偏移，返回/参数按合并类别选择 `float`/`double`/整数 ABI 类型；大于 16 字节的聚合返回走隐藏 sret 指针、按值大聚合参数走 `byval`。变参声明与调用带 `...`，额外实参按默认提升后的类型、按值聚合 `byval` 以及导出 C 回调函数指针 `ptr` 传入，调用指令使用显式变参函数类型（如 `call i32 (i32, ...) @"f"(i32 %n, ptr @cb, ...)`）；`ffi-emit-llvm` 输出可直接交给 clang 编译链接。既有标量/聚合调用输出保持 ABI 兼容。
- 当前绑定解析不保留指针目标类型名：`.anl` 侧 FFI 指针统一以 `(ptr u8)`/`(rawptr u8)` 表示，`call.extern` 指针参数接受任意原始指针，目标类型与 `const` 方向由包装层和 unsafe 契约负责；`c-void`/不透明类型指针的精确目标类型标注留待后续。

## 4. Core IR 中的外部调用

绑定声明在 Core 中降为带 `unsafe` 标记的 `call.extern` 指令。它包含被调符号或函数指针、完整的 C ABI 签名、调用约定、绑定 ID、目标 ABI 配置、声明的效果和“不会跨边界展开”的契约。

`call.extern` 的规则：

- 只能在不安全上下文中出现。安全包装函数内部的调用点仍是不安全上下文，只是包装函数对外是安全的。
- 实参和返回值只使用 ABI 可表示的类型；AnLang 类型到 C 类型的转换必须由显式指令完成。
- 调用是可能不返回的普通外部调用；C 侧抛异常、`longjmp` 或通过信号处理器跳回 AnLang 栈帧不属于合法返回路径。绑定必须声明目标函数不会这样离开；不满足时需要使用 C 中间层把控制流转换成错误码。
- 被调 C 函数可能在任意线程运行或保留回调指针；这些性质不由编译器推导，由包装函数的线程和生命周期约定负责。
- 外部调用声明的效果必须包含在调用者的允许效果集合中。绑定作者可以把一个函数断言为 `pure`，但这会作为受审查断言记录在审计清单里，编译器不能证明该断言。
- 外部调用可以返回错误码、设置线程局部错误状态或调用回调。将 C 的 `errno` 或平台最后错误值映射为 `Result` 的操作必须在调用后立即进行，包装函数要在调用前清除旧状态，避免把旧错误当成新结果。

### 4.1 函数指针和动态库生命周期

运行时加载的库句柄拥有一个区域。`lib.symbol` 解析出的函数具有类型 `(extern_fn r sig)`，其中 `r` 是该库的区域。验证器保证：

- 函数指针只在库句柄存活、区域存活期间使用。
- 关闭库时不能存在仍可使用的函数指针、由库返回的借用或仍在执行的调用。
- 库句柄被移动或关闭后，派生函数指针失效，不能再次调用。
- 链接时就已存在的库符号属于静态区域，功能上始终可用，直到进程退出。

库句柄是 Linear 值，必须显式关闭或交给插件管理器。C 库自己创建的后台线程和已注册回调可能在句柄关闭后继续运行，编译器看不到这些状态；包装函数必须先停止这些活动再关闭库。`dlclose` 不一定立即卸载库，但已解析符号的生命周期仍按关闭处理，不能继续依赖它们。

### 4.2 运行时加载接口

动态加载由随工具链分发的小型平台运行层提供，底层调用操作系统加载器：Linux 使用 `dlopen` 系列，macOS 使用系统动态加载接口，Windows 使用 `LoadLibrary` 系列。接口至少包括：

- `lib.open`：按 `.anldep` 允许的策略打开库，得到线性句柄和区域；带 `alloc`、`io` 和不安全标记。路径以 `.anl.so` 结尾时切换到原生 AnLang 模块加载（校验 `.anlmeta` 与 ABI 守卫符号，见 [DUAL_ABI.md](DUAL_ABI.md) §2.6），非 `.anl.so` 名称保持 C 运行时加载语义。
- `lib.symbol`：按准确符号名和签名解析函数，得到绑定到库区域的 `extern_fn`；C 绑定形式签名由 `.anlbind` 声明提供，加载器不能核对；原生模块形式 `(lib.symbol h "SYMBOL" (fn (params ...) (ret ...) (effects ...)))` 由 `.anl` 显式类型标注检查并解析导出符号。
- `lib.close`：消费句柄并使区域结束，检查不存在存活的函数指针或派生借用；原生模块同时失效底层句柄，重复关闭/伪造/过期句柄被拒绝。

运行时加载只适用于托管目标。完全静态链接、独立运行或不提供动态加载器的目标不能使用该接口。链接时动态依赖是优先方式；它由操作系统装载器在进程启动时处理，布局和符号解析更可靠，也更容易审计。

## 5. 内存、所有权和回调跨越边界

C 指针进入 AnLang 后仍是原始指针，不能直接变成 `own T`、引用或安全句柄。包装函数必须根据库的契约决定谁拥有内存、何时释放、用哪个函数释放。C 库分配的内存只能由该库声明的释放函数回收，不能交给 AnLang 分配器，也不能假设与 AnLang 内存可互换释放。

- 把 AnLang 数据传给 C 时，数据必须位于 C 兼容布局的存储中，并在调用期间保持地址稳定。C 只在调用期间借用该指针时，包装函数可以借用局部存储并在调用结束后返回；C 会保存指针时，包装函数必须转移一个独立分配的所有权并记录释放责任。
- 把 AnLang 拥有值交给 C 后，该值在 AnLang 中变为已消费；C 是否复制、保存或接管由绑定契约说明。
- C 返回的指针若不是拥有值，就不能包装成会释放它的安全类型；悬空风险由包装函数控制。
- 回调指针只在 C 调用期间有效，C 保存回调时必须把回调注册生命周期与包装对象绑定。回调上下文的所有权、注销和并发调用必须由包装层明确保证。

C 调用 AnLang 需要显示导出的 C ABI 入口：

- 普通函数通过 `export "c"` 暴露，参数和返回值限制为 C ABI 类型。
- 导出函数不能向 C 调用者展开 AnLang 栈或使用非 C 调用约定。
- 接受指针、长度或外部状态的安全导出函数必须在入口处验证这些前提；无法验证的入口以不安全接口导出，由调用方承担契约。
- 回调 thunk 不得跨 C 边界抛出或传播语言级失败；失败必须通过 C 接口的返回值或状态码表达。回调可能在任意线程运行，线程规则与普通 C 调用相同。

## 6. 安全包装函数的责任

一个可被安全 AnLang 调用的绑定必须经过包装函数。包装函数应满足：

- 对外签名只包含安全类型；不透明 C 类型包装成拥有明确操作集的句柄，不把原始指针暴露给安全调用者。
- 校验空指针、长度、整数范围、枚举范围、编码和结尾空字节；把 C 错误码和线程局部错误状态转换成 `Result`。
- 明确内存所有权、释放函数和失败后的清理。部分成功的外部调用不能留下未记录的分配或半初始化句柄。
- 记录线程亲和性。不是线程安全的库由包装层加锁或拒绝跨任务使用；回调可能并发进入时不能携带普通独占引用。
- 管理回调和库的生命周期，注销后才关闭库；导出回调不能展开。
- 保持效果声明不超过真实外部调用契约；包装函数不能通过省略不安全块来隐藏外部效果。

编译器可以自动检查其中一部分机械规则：不安全调用必须在包装函数的不安全块内，安全接口不能泄露原始指针或区域引用，库关闭时不存在派生存活符号，调用参数类型和 ABI 布局匹配。空指针、并发、释放配对和逻辑前提无法由编译器验证。

## 7. 构建、链接和运行

**链接时动态库。** `.anldep` 为目标平台列出 `.anlbind`、链接名和必要的搜索信息。编译器把外部符号作为动态重定位交给链接器，最终可执行文件使用原生动态依赖表；操作系统装载器负责在启动时加载。`.anlo` 记录导入的库名称、符号版本和 ABI 目标，链接时目标不匹配或缺少符号则失败。运行时库缺失由系统加载器报告，或以包装层启动检查给出错误。

**运行时加载。** `.anldep` 声明允许加载的库名或路径。默认策略是使用构建时确定的绝对路径或受信任目录，不接受裸文件名导致的当前工作目录搜索。实际加载的库路径、哈希和符号列表可写入 `.anlr`，便于复现和故障定位。加载库等价于把任意本地机器码引入当前进程，能力声明只是审计标签，不是沙箱。

**交叉编译。** 交叉编译需要目标 ABI 配置和链接所需的导入库或桩；真正的共享库必须存在于目标运行环境。编译器只能检查声明和布局，不能验证目标机器上实际库的二进制是否与绑定一致。绑定按目标分别记录，不能用 x86-64 Linux 的绑定推断 Windows 的 `long` 大小或结构体调用方式。

**打包。** 使用 FFI 的程序正常依赖原生库的安装和搜索路径。AnLang 工具链不自动打包或下载第三方 C 库。库版本、soname 和哈希应写入 `.anldep`；运行记录 `.anlr` 记录实际加载的文件，以便区分“构建时依赖”和“运行时实际使用的副本”。

### 从 AnLang 导出 C ABI 动态库

C ABI 导出的默认基线是 Linux ELF（x86-64）；`--target windows build --shared` 复用同一驱动路径生成 PE32+ `.dll`（`make win-native-test` 验证产物命名与 dry-run argv），但 Windows 宿主真实链接/导入库消费及 macOS/Mach-O 导出尚未验证/实现。

**导出限制。** 只有带 `(export c)` 的本地函数才会出现在动态符号表中。导出函数的参数和返回类型只能是 ABI 兼容类型：`unit`、`bool`、8/16/32/64 位整数、`f32`/`f64`、原始指针、`(ffi BINDING TYPE)` 聚合以及回调函数指针；`string`、固定数组、结构体引用/切片和其他非标量类型会被拒绝（`E_TYPE_INVALID`，`V16`，例如 `exported C function has an ABI-incompatible parameter type`）。含原始指针的导出签名必须声明 `(safety unsafe)`；安全导出函数不得暴露原始指针。导出函数不能向 C 调用者展开语言级错误，调用方无法观察区域/借用/移动规则，边界校验由导出函数自己完成。

**构建。** `anlangc build --shared` 不需要 `main`，向 clang 追加 `-shared -fPIC`，并保持与可执行构建相同的 runtime 静态库 `libanlangrt.a` 和 `-lz -ldl -lm -lpthread`、`--cpu` 与 `--debug` 规则：

```sh
anlangc check lib.anl
anlangc build --shared lib.anl -o libfoo.so
anlangc build --shared lib.anl                    # 默认输出 ./lib<stem>.so
anlangc build --shared lib.anl --cpu native       # 目标 CPU 配置同样生效
anlangc build --shared lib.anl --force            # 忽略增量缓存
```

未指定 `-o` 时输出当前目录的 `lib<输入文件名去掉 .anl>.so`；文件里没有任何 `(export c)` 函数也会成功产出空的导出库。`.anlcache` 指纹包含 shared/executable/static 模式，`--shared`、`--static` 与可执行构建不会复用彼此的产物。导出的符号以普通全局定义发出，可用 `nm -D --defined-only` 检查，C 侧可以用 `dlopen`/`dlsym` 或直接链接该 `.so` 调用。

**所有者、释放与 string ↔ C 缓冲边界。** AnLang 的 `string` 不是 C `char *`（`(export c)` 也不接受 `string` 签名），因此跨边界统一按 `(ptr, len)` 传递内存，并用 Core 的原始内存桥接原语转换：

- `(bytes.new_from_raw p len) -> i64`：把 C 传入的 `(rawptr u8)` 缓冲区的前 `len` 字节复制进新的 `bytes` 句柄，句柄独立拥有数据；`len == 0` 返回有效空句柄，`p` 为 null 且 `len > 0`、`len > (1<<48)`、地址无效或分配失败返回 `0`。C 缓冲区在调用返回后可以由 C 侧释放或复用。
- `(bytes.append_raw h p len) -> bool`：把 `p[0..len)` 追加到句柄末尾并自动扩容；无效句柄、null 指针配非零长度或过大长度返回 `false` 且不修改。
- `(bytes.copy_to_raw h src_off dst len) -> bool`：把句柄的 `[src_off, src_off+len)` 写回 C 提供的 `(rawptr-mut u8)` 缓冲区；偏移越界、`dst` 为 null 且 `len > 0` 或无效句柄返回 `false` 且不写入；不会自动写入结尾 NUL，需要 C 字符串时由调用方处理终止符。
- 句柄的释放由 `bytes.free(h)` 完成；`bytes.to_string(h)` 复制成独立的 AnLang `string`，`bytes.as_string(h, start, len)` 是只在下次修改/扩容/`free` 前有效的零拷贝视图，不得跨越 C 边界长期保存。
- 以上原语以及 `bytes.data_addr` 等原始指针操作只能在 `unsafe` 块或 `(safety unsafe)` 函数内使用，并在函数 `(effects ...)` 中声明 `alloc`。ABI 兼容签名中可以用 `(rawptr u8)`/`(rawptr-mut u8)` 暴露 C 指针；空指针与长度合法性由导出函数检查（例如先判断 `p == null && len > 0` 再调用 `bytes.new_from_raw`，失败返回状态码）。

典型导出入口形如：

```text
(fn raw_len
  (params (p (rawptr u8)) (n u64))
  (ret i64)
  (effects alloc)
  (safety unsafe)
  (export c)
  (let h (bytes.new_from_raw p n))
  (if (eq h (const i64 0)) (do (return (const i64 -1))) (do))
  (let len (bytes.len h))
  (bytes.free h)
  (return (cast wrap i64 len)))
```

`std.http1`/`std.http3`/`std.json` 等依赖 runtime 的功能也会被静态链接进 `.so`，因此导出函数可以调用标准库并保持原有语义；动态符号只包含 `(export c)` 函数和 runtime 必要入口。

**多线程并发调用。** 生成的模块 runtime 用内部原子自旋锁（`@anl_str_lock`）保护进程级字符串 arena（`@anl_str_head`）、`bytes` 活跃句柄链表（`@anl_bytes_live_head`）和字符串 pin 空闲链表（`@anl_str_pin_freelist`）。因此同一个 `--shared` `.so` 或 `--static` 镜像被多个宿主线程并发调用时，字符串连接/格式化等分配、`bytes`/`vec`/`strbuf` 缓冲的分配/扩容/`free`、`str.pin`/`str.unpin` 与 arena 登记/摘链路径是线程安全的，不需要调用方用全局 mutex 串行化，也不需要每线程 `dlmopen` 复制一份 `.so`；每个加载的库镜像各自持有独立的 runtime 状态与锁。`std.sync`/`std.thread` 的句柄表也由运行时内部锁保护。

这条线程安全保证只覆盖运行时内部共享结构，不改变语言对用户数据的规则：不可变 `string` 可跨线程只读共享；跨线程修改同一个 `bytes`/容器/应用状态仍需调用方独占句柄或通过 `std.sync` 互斥锁、原子句柄同步；互斥锁配对、条件变量前置条件、线程 `join` 等协议仍按 [CONCURRENCY.md](CONCURRENCY.md)。其他 runtime provider 的一次性加载（provider 配置、OpenSSL crypto/TLS 懒加载）与 Linux io_uring 环表已使用 `pthread_once`/`pthread_mutex_t` 同步；有状态标准库句柄（同一 `bytes`/容器/句柄对象）以及 Windows/BSD 编译守卫的平台句柄表（kqueue/IOCP）仍没有额外的跨线程并发承诺，除非其文档明确说明；C 宿主应在共享这些句柄时外部加锁或按线程隔离。`--shared`/`--static` 库没有生成的 `main`，不会自动调用 `anl_str_cleanup()`：字符串 arena 块按进程生命周期保留到进程退出，宿主在仍有分配或线程运行时不应卸载库；当前不导出显式 arena 清理/重置 API。

### 从 AnLang 导出 C ABI 静态库

`anlangc build --static` 同样不需要 `main`：先用 clang 以与可执行构建相同的 `-O0 -g`/`-O2` 与 `--cpu` 规则把模块 IR 编译成目标对象（`clang -c -x ir`，调试/优化选择与可执行构建一致），再用 GNU `ar` 的 MRI 脚本把模块对象和 runtime 归档 `build/libanlangrt.a` 的全部成员合并进单个归档，成员名互不冲突。默认输出当前目录的 `lib<输入文件名去掉 .anl>.anla`，`-o` 可覆盖；`--static` 与 `--shared` 同时给出会以退出码 2 报错。

```sh
anlangc check lib.anl
anlangc build --static lib.anl -o libfoo.anla
anlangc build --static lib.anl                    # 默认输出 ./lib<stem>.anla
anlangc build --static lib.anl --cpu native       # 目标 CPU 配置同样生效
anlangc build --static lib.anl --force            # 忽略增量缓存
```

归档已包含 runtime 对象，C 调用方无需显式链接 `libanlangrt.a`：

```sh
cc app.c libfoo.anla -lz -ldl -lm -lpthread -o app
```

若构建时找不到 `libanlangrt.a`，编译器会在 stderr 警告并仍把模块对象打进归档；此时 C 调用方需要自行链接 runtime 及 `-lz -ldl -lm -lpthread`。`.anlcache` 指纹包含 static/shared/executable 类型（`kind` 字段），三者不会复用彼此的产物；静态归档只要求输出是普通文件，不要求可执行位。归档成员可用 `ar t` 查看，导出符号可用 `nm -g --defined-only` 检查。`.anla` 的静态库命名与 `.anlo` 对象文件命名遵循仓库命名约定（见子模块 `anlang/docs/NAMING.md`）。

## 8. 实施顺序

**C-1：链接时调用（已实现，Linux x86-64 System V）。** 已支持 `.anlbind` 解析、布局校验、effects/unsafe 边界、标量和指针、`repr(C)` 结构体、固定参数、`call.extern`、`extern.global`、安全包装函数与审计诊断，并覆盖原生可执行文件的非静态动态链接。运行时加载、回调与联合体布局解析已随 C-2/C-3 部分实现；变参调用与变参回调实参已随 C-5/C-6 实现。

**C-2：运行时加载和双向调用（核心已实现，跨平台待补）。** 已加入 `lib.open`、`lib.symbol`、`lib.close` 及库区域生命周期，支持 `export "c"`、`export.fnptr` 回调 thunk、`.anldep` 运行时库白名单与常用回调签名；`make ffi-test`、`make ffi-multi-callback-test`、`make c-abi-test` 覆盖符号调用、布局、多回调、全局和错误路径。macOS/Windows 目标 ABI 描述与动态加载器尚未接入本门禁。

**C-3：复杂 ABI 和工具（核心已实现，工具链待补）。** 参考解释器与原生后端已支持浮点参数/返回、按值聚合参数（`<= 16` 字节八字节 coercion 与 `> 16` 字节栈按值传递）、小型聚合寄存器返回与 `> 16` 字节/数组成员聚合 sret 返回、整数/浮点混合调用、超过 6 个参数及超过 3 个浮点参数、按值联合体（全浮点 SSE、类别合并 INTEGER、大联合体 sret/byval）、嵌套聚合参数/返回、变参 C 调用（默认实参提升、聚合 varargs、变参回调实参、`%al` SSE 计数），以及常用标量/浮点/指针回调与单次调用最多 16 个回调参数（同/混签名、栈传递、嵌套重入、动态 `lib.symbol`）；`make ffi-union-varargs-test` 覆盖联合体/嵌套聚合/变参的 ABI 分类、负例和双后端对拍，`make variadic-callbacks-test`（`tests/variadic_callbacks_smoke.py`，输出 `VARIADIC_CALLBACKS_OK`）覆盖变参回调实参的默认提升、两个/混合回调、SSE 计数边界、`call.fnptr`、负例和双后端对拍。离线头文件转 `.anlbind` 的标量、聚合/typedef、回调、多级指针/定长数组、全局变量、本地引号 `#include`、受限条件编译与文件作用域 `_Static_assert`/`static_assert` 断言检查切片已落地（`anlangc bindgen` 与 `make bindgen-test`，覆盖标量/`void`/任意层指针与逐层 `const`/C 字符串、typedef 链、struct/union/enum 声明与自计算 x86-64 SysV 布局校验、按值/指针聚合参数与返回、struct/union 定长数组字段与数组 typedef/多维嵌套数组、数组参数与数组 typedef/回调数组参数退化、函数指针 typedef/直接回调参数/结构体回调字段内联 `(fnptr ...)`、文件作用域全局变量声明与顶层 `const`/typedef const/指针 const 的 `mutable` 映射、本地引号 `#include` 相对/子目录/嵌套解析与 include-once 环处理及缺失/畸形/深度/大小诊断，以及真实 C 回调/数组/指针/全局/include 库的 `ffi-check`/`ffi-run`/`ffi-emit-llvm` 消费；柔性/零长/不定长数组、指向数组的指针、多维数组参数、数组返回、函数指针数组、位域/匿名嵌套聚合/变参函数/变参或嵌套或聚合或超限回调等明确拒绝，非基线目标不接受聚合）；枚举成员与数组长度整数常量表达式、对象式整数宏、函数式宏定义可见性与受限条件编译切片已落地（有界确定性子集：整数字面量/字符字面量/括号/一元 `+`/`-`/`~`/`!`/二元算术、位、关系、相等、逻辑运算与三元 `?:`/先前已声明枚举常量与活动对象式整数宏引用；`#define`/`#undef` 按有效包含与使用位置生效、函数式宏仅记录定义性（供 `defined`/`#ifdef`/`#ifndef`/`#undef`，从不展开；用于常量表达式或 `#if`/`#elif` 操作数以 `E_UNSUPPORTED` 稳定拒绝）、相同重定义允许、不同重定义/畸形/空体宏用于常量表达式/前向/`#undef` 后/32 层宏深度超限稳定拒绝；条件编译支持 `#if`/`#ifdef`/`#ifndef`/`#elif`/`#elifdef`/`#elifndef`/`#else`/`#endif`、`defined`（对象式与函数式宏均按定义性返回 1）与未定义标识符求值为 0、每文件独立 64 层条件栈、非活动分支跳过文本/宏/include/诊断；64 位定义回绕求值、“无符号优先”转换简化与运行期 UB 稳定拒绝见 §2.1 矩阵）；复杂头文件（通用 C 宏展开、完整 C 预处理与系统头文件解析、跨目标聚合布局、柔性/不定长数组与多维数组参数、匿名聚合数组、回调返回函数指针或按值回调聚合等）的转换和 C 中间层生成仍待完成。位域、语言扩展布局和 C++ ABI 始终通过 C 中间层处理。

## 9. 已定格式与仍待决定的事项

`.anlbind` 的正式语法、目标 ABI 描述的字段、标量模型和 C 布局算法已分别在 [`.anlbind` 绑定文件格式](ANLBIND_FORMAT.md) 与 [目标 ABI 描述格式](TARGET_ABI.md) 中冻结。

已确定的实现决策（2026-12-22）：

- **效果声明信任等级**：绑定必须显式声明 `(effects ...)`；`pure` 表示调用者不需要任何效果位，`unknown` 保守映射为 `io | alloc | abort | task`，其它组合按字面效果检查。`pure` 等声明是绑定作者的受审查断言，编译器只检查调用者声明覆盖绑定效果并在诊断中记录，不验证 C 库内部行为。
- **离线 bindgen 标量、聚合/typedef、回调、多级指针与定长数组切片**：`anlangc bindgen` 接受标量/`void`/任意层指针与 C 字符串原型、typedef 链（解析为规范标量/指针/数组/命名类型，逐层 `const` 映射为 `(ptr-const ...)`/`(ptr ...)` 且不额外声称 `const`）、命名及 typedef 匿名 struct/union/enum（含显式 C23 enum 底层、负值/尾逗号、不完整标签按指针生成 opaque）、struct/union 定长数组字段与数组 typedef/多维嵌套数组（发射 `(array ELEM N)`，元素限标量/枚举/指针/完整命名聚合/嵌套数组，布局为 `N * sizeof(ELEM)` 且对齐等于元素对齐）、数组参数与回调数组参数按 C 规则退化为元素指针（保留元素 `const`）、函数指针 typedef/别名链、直接回调参数与结构体回调字段（解析并内联为 `(fnptr (params ...) (ret ...))`，参数/返回限制为与参考解释器 trampoline 一致的标量/枚举/任意层指针/`void` 签名且最多 6 参数、含浮点最多 3 参数）、文件作用域全局变量声明（`extern` 可选、多声明符、无初始化器暂定声明按外部符号处理，接受标量/指针/typedef/按值 struct/union/enum 与不透明指针目标，按全局 ID 排序发射 `(globals (global ID (symbol "C符号") (type T) (mutable true|false)))`；`mutable false` 对应解析后对象类型顶层 `const` 含 typedef const 与 `T *const`，`const T *` 仍为 `mutable true`；`static`、带初始化器定义、数组、`void`、按值不完整/不透明、函数指针变量及重复/大写/冲突声明稳定拒绝），跳过注释及系统 `#include <...>`/`#pragma` 等指令，不进行通用宏展开，但按受限规则内联本地引号 `#include "..."`（相对包含文件目录、按 realpath include-once、最多 32 层/16 MiB，绝对路径与缺失/畸形指令稳定拒绝，系统 `<...>` 仍跳过，非活动条件分支内的引号 include 跳过且不报 IO），并按受限条件栈求值 `#if`/`#ifdef`/`#ifndef`/`#elif`/`#elifdef`/`#elifndef`/`#else`/`#endif`（每文件独立、最多 64 层，`#if` 复用有界整数常量表达式求值器并支持 `defined NAME`/`defined(NAME)`，未定义标识符求值为 0，非活动分支仅扫描嵌套条件而不解析声明/宏/include 或诊断，活动分支才记录宏事件，条件指令行从展开输出移除且行映射保持）；生成 `(effects unknown)`、按绑定 ID 排序函数声明、按类型名排序 `(types ...)`；仅对基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 自行计算并输出 `layout-check`（不调用 C 编译器，任意层指针与函数指针字段按指针 8 字节大小/对齐参与偏移与聚合大小），非基线目标的聚合/枚举以 `E_UNSUPPORTED` 拒绝，避免伪造布局。枚举成员初始化器与数组长度接受整数常量表达式有界子集（整数字面量含后缀、字符字面量按字节值零扩展、括号、一元 `+`/`-`/`~`/`!`、二元 `*`/`/`/`%`/`+`/`-`/`<<`/`>>`/`<`/`<=`/`>`/`>=`/`==`/`!=`/`&`/`^`/`|`/`&&`/`||`、三元 `?:`、先前已声明枚举常量引用；受限 `sizeof(TYPE)` 在枚举成员初始化器、定长数组长度及枚举/数组上下文宏体中求值（仅基线目标；接受标量合法组合、内置别名与 typedef、完整命名 struct/union/enum、任意层指针、定长与多维数组，结果作为无符号 64 位值与既有算术/三元/枚举范围检查组合；表达式、`void`、不完整/未知类型、函数与函数指针、指向数组抽象声明符、零/负长度、溢出、缺括号/空/缺 `)`、`restrict` 与非基线目标以稳定诊断拒绝，`#if`/`#elif` 仍保持 `sizeof is not supported ...`）；受限整数类型转换 `(TYPE) expr` 在枚举成员初始化器、定长数组长度及枚举/数组上下文宏体中求值（仅基线目标；支持整数标量/合法组合、内置别名与整数标量 typedef、完整命名或 typedef 枚举（按底层整数标量），按目标位宽截断 64 位二补码值、有符号符号扩展/无符号零扩展、`_Bool`/`bool` 归一，结果参与既有算术/比较/三元与枚举范围检查；非整数/指针/聚合/数组/void/函数/不完整枚举/未知类型/匿名形式/缺操作数/缺括号/非基线目标稳定拒绝，`#if`/`#elif` 及在其内求值的宏体保持 `casts are not supported in bindgen constant expressions`）；赋值/逗号/浮点/字符串稳定拒绝），求值为 64 位二补码、有符号算术按 2^64 定义回绕、常规算术转换简化为“无符号优先”（`u`/`U` 后缀或幅值超 `INT64_MAX` 的字面量为无符号），除零/模零、`INT64_MIN / -1`、移位计数越界与负值左移为 `E_TYPE_INVALID`，嵌套深度上限 64（超出为 `FORMAT`），越界值仍按底层类型范围拒绝；解析器按出现/有效包含顺序记录对象式整数宏 `#define NAME BODY` 与函数式宏 `#define NAME(args) ...`/`#undef NAME`（函数式宏 `NAME(` 无空白仅记录定义性，供 `defined`/`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef` 与 `#undef` 可见，从不展开/求值，重定义总接受且最后定义生效，畸形参数列表保持接受；对象式与函数式同名共用命名空间并由后定义替换；相同对象式重定义允许，不同对象式重定义/畸形稳定 `FORMAT`，空体/仅注释体对象式宏接受并仅在常量表达式使用时拒绝，宏指令仅在活动条件分支内记录），在常量表达式求值器中按使用位置查找活动宏并把宏体作为完整整数常量表达式递归求值（同一文法与 64 位/UB 规则，诊断锚定最外层使用处，展开深度上限 32，超出/自引用/互引用为 `E_TYPE_INVALID`，前向/`#undef` 后按未知枚举常量拒绝，函数式宏名以 `E_UNSUPPORTED` `function-like macro 'NAME' is not supported in bindgen constant expressions` 拒绝，尾随 token 为 `FORMAT`），宏不用于声明/类型 token 替换；主词法器未改动，先前接受的头文件产物逐字节不变。产物复用现有 `.anlbind` 解析与消费路径，不定义新 ABI；变参函数原型仅在基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 接受并在 `(ret ...)` 后、`(effects ...)` 前确定性输出 `(variadic true)`（固定参数沿用既有类型/命名/重复/限定符校验，支持固定参数后 `...` 与仅 `...` 的 C23 形式；非基线目标以 `E_UNSUPPORTED` `variadic C functions require the baseline x86-64 SysV target` 拒绝；`...` 非末位/重复/缺逗号/`void` 混用与字段/typedef/全局中的 `...` 稳定拒绝，变参回调仍以 `variadic callbacks are not supported by bindgen` 拒绝）；柔性/零长/未定长/求值非正或未知枚举常量的数组、指向数组的指针、多维数组参数、数组返回、函数指针数组、数组元素为 `void`/不完整/递归聚合、bitfield/匿名嵌套聚合/普通函数类型参数/回调变参/嵌套函数指针/指向函数指针的指针/按值聚合回调/超限回调/函数返回函数指针/函数定义等以 `E_UNSUPPORTED`/`E_TYPE_INVALID`/`E_FFI_ABI`/`FORMAT` 拒绝。
- **bindgen 变参函数原型切片**：`anlangc bindgen` 在基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` 接受 C 变参函数原型（固定参数后 `...` 以及仅 `...` 的 C23 写法，`void` 返回与多固定参数、指针/`const char *`/`size_t`/`float`/按值聚合固定参数均沿用既有校验），在 `.anlbind` 的 `(fn ...)` 中于 `(ret ...)` 后、`(effects ...)` 前确定性输出 `(variadic true)`（非变参函数不输出，既有头文件产物逐字节不变；字段顺序与声明重排字节稳定）；非基线目标以 `E_UNSUPPORTED` `variadic C functions require the baseline x86-64 SysV target` 拒绝；`...` 非末位/重复/尾随额外参数、缺逗号、`void` 混用以及字段/typedef/全局声明中的 `...` 稳定拒绝，变参回调保持 `variadic callbacks are not supported by bindgen`，变参函数定义体保持 `function definitions are not supported by bindgen`；`tests/bindgen_smoke.py` 新增真实 clang 变参 C 库（`vsum`/`vmix`/`vfmt`/`vpair_sum`/`vscale`/`vlog`/`vbare`，`-std=c2x`）默认实参提升、聚合固定参数、指针/字符串/`size_t`/`float` 固定参数与动态/静态双后端对拍，以及输出字段顺序/重排确定性、无变参头文件字节稳定、非基线目标与全部负例矩阵；`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §4、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **bindgen 常量表达式整数类型转换切片**：`(TYPE) expr` 仅在枚举成员初始化器、定长数组长度与枚举/数组上下文对象式整数宏体中按基线目标求值；目标限整数标量关键字及合法组合与 `const`/`volatile` 限定、内置别名或整数标量 typedef、完整命名或 typedef 枚举（按其底层整数标量）；按目标位宽截断 64 位二补码值（有符号符号扩展、无符号零扩展并标记无符号、`_Bool`/`bool` 零→0/非零→1），结果参与既有算术/比较/三元/“无符号优先”与枚举范围检查；转换不抑制操作数内 UB（如 `(int)(1/0)`），`(3)` 与 `(A)`（枚举常量/宏）仍为括号表达式；`#if`/`#elif` 与在其内求值的宏体保持 `E_UNSUPPORTED` `casts are not supported in bindgen constant expressions`，非基线目标为 `casts require the baseline x86-64 SysV target`，非整数目标为 `casts to non-integer types are not supported in bindgen constant expressions`，`long double` 为 `long double is not supported by bindgen`，未知标签/种类不符为 `unknown type '<tag>' in constant expression cast`/`tag '<tag>' is not a <kind> in constant expression cast`，不完整/opaque 或未完成枚举为 `incomplete enum '<name>' cannot be used in a cast in bindgen`，匿名 struct/union/enum 形式为 `unsupported cast type form in bindgen`，缺类型/缺 `)`/缺操作数/空括号/缺标签名为 `FORMAT`，`restrict`/`_Atomic`/`_Complex` 与不合法类型组合沿用既有稳定拒绝；`tests/bindgen_smoke.py` 将 `enum_cast_keyword`/`enum_cast_typedef`/`array_expr_cast_length`/`macro_body_cast` 负例转为正例并保留 `cond_if_cast`，新增全整数宽度/有符号无符号/`_Bool`/typedef/完整枚举/嵌套/二元三元/宏体/数组长度正例、真实 clang 类型转换 C 库动态静态双后端对拍与布局校验、无类型转换头文件与字面量等价头文件产物逐字节一致、非基线目标及完整负例矩阵（含条件指令与宏体内的转换、非整数/指针/聚合/数组/void/函数/不完整枚举/未知类型/匿名形式/缺操作数/缺括号/内部除零与坏移位）；`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §3、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **bindgen 显式目录尖括号 `#include` 切片**：`anlangc bindgen` 新增可重复的 `--include-dir DIR`/`--include-dir=DIR`/`-I DIR`/`-IDIR` 与 `anl_bindgen_options.include_dirs`/`include_dir_count`（默认 `NULL`/0 保留既有尖括号跳过行为且产物逐字节不变）；提供目录时按给出顺序搜索 `<dir>/<name>`，首个存在且可读的常规文件胜出（`realpath` 共享引号 include-once、32 层嵌套与 16 MiB 总输入上限；嵌套引号相对找到文件目录、嵌套尖括号沿用同一目录列表），未找到（`ENOENT`/`ENOTDIR`）静默跳过，绝对路径（前导 `/`、`\` 或盘符 `X:`）为 `E_UNSUPPORTED`（`absolute angle-bracket include path '...' is not supported; use a relative header name`），候选存在但不可读或非普通文件为 `IO`（`cannot read angle-bracket include '...'`），空路径/控制字符为 `FORMAT`（`empty angle-bracket include path`/`invalid character in angle-bracket include path`），深度超限为 `E_UNSUPPORTED` `angle-bracket include nesting exceeds limit of 32`，总输入超限沿用既有消息；非活动条件分支不搜索/不读取/不诊断；CLI 缺失值退出码 2（`anlangc: bindgen --include-dir requires a value`/`anlangc: bindgen -I requires a value`），空值退出码 2（`requires a non-empty value`），未知选项保持退出码 2；仅搜索显式目录，不捆绑或隐式解析系统头；`tests/bindgen_smoke.py` 覆盖四种选项拼写、目录遮蔽/回退/嵌套/引号内嵌尖括号、双向 include-once、条件门控、缺失跳过、字节稳定、真实 clang `-I` 双后端动态/静态对拍及绝对路径/畸形/深度/大小/目录 IO/CLI 负例；`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §3、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **bindgen 文件作用域 `_Static_assert`/`static_assert` 切片**：`anlangc bindgen` 在文件作用域接受 `_Static_assert ( 常量表达式 ) ;`、`_Static_assert ( 常量表达式 , "消息" ) ;` 及 C23 `static_assert(...)` 拼写（断言本身不写入 `.anlbind`，不含断言的既有头文件产物逐字节不变）；条件按声明位置复用枚举/数组/宏体的有界整数常量表达式求值器（受限 `sizeof(TYPE)` 与整数类型转换可用，`#if` 的预处理限制不适用；后续声明/前向引用不可见，未知标识符与 UB 稳定拒绝；非活动条件分支（如 `#if 0`）随分支跳过不诊断）；求值为 0 时以 `E_TYPE_INVALID`（`static assertion failed in bindgen constant expression`，带消息时追加 `: <消息>`，消息原文保留转义、非可打印字节替换 `?`、按 64 字节截断，空消息省略后缀）锚定关键字 span 拒绝且不写输出，非零通过；可选消息须为普通 `"..."` 字符串字面量（支持相邻字面量拼接、转义校验但不解码），非字符串/缺 `(`/`)`/`;`、空括号、逗号无消息、消息后多余 token、未闭合或非法转义消息分别以稳定 `FORMAT` 消息拒绝；struct/union/enum 体内与函数参数列表等非文件作用域位置以 `E_UNSUPPORTED`（`static assertions are only supported at file scope in bindgen`）拒绝；`tests/bindgen_smoke.py` 新增正例（基本断言、消息/拼接/转义、`sizeof` 与布局、宏、转换、枚举常量、多条、条件门控/`#if 0` 跳过、C23 拼写、真实 clang 库动态/静态双后端对拍、无断言头文件字节稳定）与负例矩阵，`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §3、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **bindgen 常量表达式 `_Alignof(TYPE)` 切片**：`anlangc bindgen` 在枚举成员初始化器、定长数组长度、枚举/数组上下文对象式整数宏体与文件作用域 `_Static_assert`/`static_assert` 条件中求值 C11 `_Alignof ( TYPE )`（仅基线 `x86_64-unknown-linux-gnu`/`sysv-amd64-v1`；类型名必须带括号，复用 `sizeof(TYPE)` 的受限类型名文法）：接受 C 标量合法组合与 `const`/`volatile` 限定、`_Bool`/`bool`、内置别名与解析为标量/指针/数组/完整命名聚合或枚举的已声明 typedef、完整命名 `struct`/`union`/`enum`（标签或 typedef；struct/union 取布局对齐，enum 取底层整数标量对齐）、任意层指针（含 `void *` 与 `*` 后 `const`/`volatile`，按 8 计）以及定长/多维数组 `T[N]`（长度由同一有界整数常量表达式求值，可嵌套 `sizeof`/`_Alignof`，按 C 规则取元素对齐）；结果为无符号 64 位值，参与既有算术/比较/三元/无符号优先与枚举范围检查并可驱动 `_Static_assert`；非基线目标为 `E_UNSUPPORTED` `_Alignof requires the baseline x86-64 SysV target`，`#if`/`#elif` 及条件指令中的宏体保持 `E_UNSUPPORTED` `_Alignof is not supported in bindgen constant expressions`，表达式/标识符/枚举常量/未知类型名为 `_Alignof of expressions is not supported in bindgen constant expressions`，缺括号为 `_Alignof requires a parenthesized type name in bindgen constant expressions`，`void` 为 `invalid application of _Alignof to void type`，未知标签/种类不符为 `unknown <kind> '<tag>' in _Alignof`/`tag '<tag>' is not a <kind> in _Alignof`，不完整/opaque 为 `incomplete <kind> '<name>' cannot be used with _Alignof in bindgen`，函数类型/函数指针/指向数组抽象声明符/匿名形式为 `unsupported _Alignof type form in bindgen`，`restrict`、数组未定长/零/负长度、尺寸溢出与缺 `)`/缺 `]`/尾随 token 沿用镜像稳定消息；`tests/bindgen_smoke.py` 新增 `_Alignof` 全类型/qualifier/宏体/数组长度/`_Static_assert` 正例矩阵、真实 clang `_Alignof` C 库（C 侧 `_Alignof` 对比、动态 `.so` 与静态 `.a` 双后端对拍、布局校验）、无 `_Alignof` 头文件与字面量等价产物字节稳定、非基线目标及全部负例矩阵；`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §3、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **bindgen `#error`/`#warning` 指令切片**：`anlangc bindgen` 预处理按 §2.1 处理 `#error`/`#warning`：活动分支 `#error` 以 `E_UNSUPPORTED` 稳定拒绝（消息 `#error directive in bindgen: <文本>`，文本为指令词后内容去除首尾空白并剔除 `/*...*/`/`//` 注释；空文本或仅注释时为 `#error directive in bindgen`；诊断锚定指令 span，被包含文件消息带 `<文件>:<行>:<列>` 前缀并锚定到顶层 `#include` 行，fail-fast 不解析后续声明且不写输出）；非活动分支 `#error` 跳过；`#warning` 在活动/非活动分支均接受并跳过（无诊断、不失败、不影响产物字节）；完整指令词匹配（`#errors` 等仍未识别指令跳过），空白/续行与其它指令一致；`tests/bindgen_smoke.py` 新增上述正例（含 `#warning` 字节稳定、非活动/条件/include 跳过、`#errors`）与负例（顶层/空消息/仅注释/注释剥离/续行/活动 `#if`/`#elif`/嵌套/被包含引号与尖括号活动文件/宏门控/锚定位置/fail-fast/不写输出），`docs/C_FFI.md` §2.1/§9、`docs/ANLBIND_FORMAT.md` §3、`docs/AI_TOOLING.md`、`docs/LANGUAGE_COMPLETION.md`（`abi`）、`BACKLOG_AUDIT.md`（BA-004）、`.claude/skills`、`CHANGELOG.md`、`include/anlangc/bindgen.h` 与 `tests/docs_drift_smoke.py` 同步。
- **参考解释器与原生 ABI 支持边界**：浮点与整型/指针混合参数/返回、按值聚合参数（`<= 16` 字节八字节 coercion、`> 16` 字节栈传递）、小型聚合寄存器返回、`> 16` 字节与数组成员聚合 sret 返回、按值联合体与嵌套聚合（联合体成员在偏移 0 合并八字节类别，嵌套字段按偏移递归合并；全浮点联合体走 SSE，`double`+整数联合体合并为 INTEGER，大联合体/嵌套聚合走 sret/byval）、变参 FFI 调用（固定参数后接受提升后的标量/指针/聚合实参及导出 C 回调函数指针并设置 `%al` SSE 计数）、超过 6 个参数/3 个浮点参数和常用回调签名已实现（支持矩阵见第 3 节）。超过 16 个回调参数（含变参回调）以及聚合/嵌套函数指针回调仍由参考解释器在调用前显式拒绝并报 `E_UNSUPPORTED`（消息以 `reference interpreter ...` 开头）；变参回调实参在检查期接受并由解释器按回调签名验证，文档与诊断保持一致。原生后端对小型聚合使用同样的 x86-64 System V 八字节 coercion，联合体内部使用与最大对齐匹配的整数数组类型，数组成员/嵌套聚合/联合体按同一分类处理，大聚合返回使用 sret、按值大聚合使用 byval，变参调用使用显式 `...` 函数类型和默认提升，变参导出 C 回调实参以 `ptr` 函数指针实参传入。
- **回调线程与生命周期**：v1 回调只在 C 调用期间同步有效；C 保存回调时由包装层负责注册/注销和把注册生命周期绑定到包装对象。参考解释器与原生后端均允许 C 在同一次调用中多次回调，参考解释器为每个回调参数维护独立的 16 槽 trampoline 表并在嵌套调用时保存/恢复槽绑定，超过 16 个回调参数在调用前显式拒绝；回调并发进入时的应用状态同步仍由包装层负责。
- **动态库加载策略**：`.anldep` 的 `ffi` 段按库名字节精确匹配并限制 `lib.open`；没有 `ffi` 段时不启用白名单。`lib.open` 与绑定 `runtime-name` 的字符串直接交给系统动态加载器（Linux `dlopen`），绑定解析要求非空且长度受限；工具链不自动搜索、下载或打包第三方库，构建时确定的绝对路径/受信任目录策略由项目部署和包装层保证。
- **运行时共享状态并发**：字符串/`bytes`/`vec` 分配路径、进程级字符串 arena 链表和 `std.sync`/`std.thread` 句柄表已线程安全（见第 7 节）；参考解释器为单线程确定性模型（`thread.spawn` 同步执行）。有状态标准库句柄、第三方 C 全局和回调重入的应用状态共享契约仍由包装层负责。

仍待实现或决定：

- 受限变参（如 `format` 属性/原型约束）以及非 x86-64 System V 目标的聚合/变参 ABI 验证；当前联合体/嵌套聚合/变参分类与 `%al` 约定仅按 x86-64 System V 验证，超过 16 个回调参数的解释器槽位上限和聚合/嵌套函数指针回调仍为显式 `E_UNSUPPORTED` 边界。
- 完整 C 头文件转 `.anlbind`（变参回调/嵌套函数指针/按值聚合/超限回调签名、回调类型别名保留为命名声明、柔性/零长/未定长数组、指向数组的指针与多维数组参数、匿名聚合数组、通用 C 宏展开与受限整数条件指令之外的完整 C 预处理及系统头文件预处理（`#error`/`#warning` 语义已按 §2.1 支持；`#pragma` 等其它指令仍待实现）、带初始化器或 `static` 的全局变量定义、数组/函数指针全局变量、非基线/跨平台聚合布局与 C 中间层生成）仍待实现；当前 bindgen 覆盖受限标量/任意层指针/typedef/struct/union/enum、定长数组（含多维/嵌套）、枚举成员与数组长度整数常量表达式（含受限 `sizeof(TYPE)`、`_Alignof(TYPE)` 与受限整数类型转换，其中 `#if`/`#elif` 拒绝 `sizeof`/`_Alignof`/类型转换）及其中求值的对象式整数宏与仅记录定义性的函数式宏（§2.1 有界子集）、受限整数条件编译（§2.1 有界子集）、标量/枚举/多级指针/`void` 回调、文件作用域全局变量（标量/指针/按值聚合/不透明指针，顶层 const 映射为 `mutable false`）与本地引号/显式目录尖括号 `#include` 内联子集（未提供目录或未找到的尖括号包含仍跳过，不隐式解析系统头），聚合布局校验仅支持 x86-64 System V 基线。
- 回调上下文所有权和注销保证的接口表达（如注册表/句柄化回调）以及跨线程回调重入的运行时支持。
- macOS/Windows 的 FFI 目标 ABI 描述、动态加载器与 Windows x64 聚合 ABI 差异验证。
- 动态库搜索路径配置、加载哈希/路径记录到 `.anlr` 的可复现策略。
- 多线程 C 回调与标准库有状态句柄、部分 runtime provider 初始化状态的共享约束。
