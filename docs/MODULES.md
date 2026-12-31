# 模块清单与模块解析设计 v0.1

- 状态：工作草案 0.1（gap plan 第 13 项，设计冻结；13(a)、13(b)、13(c) 已实现；BA-003/#2 模块依赖图与逐模块增量编译已实现）
- 依赖：[编译器设计](COMPILER.md)、[`.anl` 源语言格式](ANL_FORMAT.md)、[标准库文档](STDLIB.md)、[Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端设计](LLVM_BACKEND.md)
- 相关文档：[泛型、模板与单态化设计](GENERICS.md)、[原始指针与原始内存设计](RAW_MEMORY.md)、[可变 String 与每字符串内存回收设计](MUTABLE_STRING.md)、[标准库设计原则](STDLIB_DESIGN.md)、[调试（Debug 构建与 DWARF 调试信息）](DEBUGGING.md)、[`.anldep` 绑定清单格式](ANLDEP_FORMAT.md)、[AI 工具接口](AI_TOOLING.md)、[C 互操作与动态库](C_FFI.md)、[字符串与运行时内存策略](MEMORY.md)
- 实现入口：`include/anlangc/anl_manifest.h`、`src/text/anl_manifest.c`、`src/text/anl_imports.c`、`include/anlangc/anl_module_graph.h`、`src/text/anl_module_graph.c`、`src/main.c`（13(a)、13(b)、13(c) 与 BA-003 已实现）

本文冻结 AnLang 的模块清单 `anlang.toml` v1 与模块解析规则，使独立仓库（例如 `Antruly/anio`）可以直接被导入，而不需要临时环境变量，也不需要把源码复制进编译器源码树。本文是纯设计文档：不创建或修改编译器 C 代码、测试、Makefile、CI、标准库子模块、MCP 描述或 README 计数；文中新增接口、文件、错误与测试均标注为**计划**或**提案**。所有诊断复用 `include/anlangc/diag.h` 已有枚举，不新增错误码。

本文使用以下术语：

- **清单（manifest）**：名为 `anlang.toml` 的文件；v1 只定义与模块解析有关的键和既有编辑器脚手架兼容键。
- **包根目录（package root）**：清单文件真实路径所在的目录；所有清单内相对路径以它为基准。
- **导入说明（import spec）**：`.anl` 中 `(import "…")` 的字符串字面量内容。
- **搜索根（search root）**：解析某个导入说明时依次尝试的目录，包括包根目录、`include` 目录和 `[dependencies]` 的路径目录。
- **声明包（declaring package）**：v1 只有根清单一个包；导入文件所在的文件系统位置不改变“声明包”的定义。
- **显式路径**：以 `/` 开头的绝对导入说明，或 `./`、`../` 开头的相对导入说明。
- **规范化路径**：经 `realpath` 解析符号链接与 `..` 后的绝对路径，所有缓存与去重都使用它。

## 1. 问题描述与当前行为

### 1.1 目标

1. 让独立仓库（例如 `anio`）通过声明式清单被其他包导入，且不需要 `ANLANG_INCLUDE_PATH`、不复制文件到编译器源码树。
2. 给定入口 `.anl` 与根清单后，解析结果确定、与当前工作目录无关、可复现。
3. 导入展开、`.anh` 接口校验、`.anlcache` 增量缓存、`.anlinstcache` 实例缓存和 `deps` 查询看到同一份解析结果。
4. 没有 `anlang.toml` 的现有项目保持逐字节一致的行为，包括诊断、输出与缓存指纹。
5. 不改变 `(import ...)`、选择性导入和 stdlib 模块规则，不引入网络访问、版本求解或工作区概念。

### 1.2 现状核验（以当前工作树源码为准）

| 事实 | 源码位置 | 说明 |
|---|---|---|
| 导入展开的相对解析 | `src/text/anl_imports.c:1105-1160` | 以当前文件路径的目录前缀拼接导入说明；先 `fopen` 探测相对路径，失败后扫描 `ANLANG_INCLUDE_PATH`（冒号分隔），仍未找到则保留相对路径传给 `process_file`，由 `process_file_impl` 在读文件失败时报告 `cannot read imported file`（`src/text/anl_imports.c:1015`） |
| 导入展开接受绝对路径 | `src/text/anl_imports.c:1117-1122` | 导入说明以 `/` 开头时原样使用，不 `realpath`、不做包含检查；路径缓冲为 1024 字节 |
| 展开侧环境变量 | `src/text/anl_imports.c:1133` | 读取 `getenv("ANLANG_INCLUDE_PATH")`，按 `:` 分割，只在相对路径探测失败后使用 |
| 第二套解析器（构建校验） | `src/main.c:3040-3078`（前向声明 `src/main.c:1577`） | `build_resolve_import` 先拼当前目录相对路径并 `build_probe_readable`，失败后同样扫描 `ANLANG_INCLUDE_PATH`；缓冲 4096 字节；与展开侧是两份独立实现 |
| `.anh` 接口校验的导入递归 | `src/main.c:3090-3153`，调用点 `src/main.c:3117`、`src/main.c:3120`、`src/main.c:3145` | `build_verify_imports_rec` 调用 `build_resolve_import`；解析失败或 `realpath` 失败直接 `continue` 跳过；已访问集合按规范化路径记录；递归深度上限 32；入口函数 `build_verify_interfaces` 在 `src/main.c:3155` |
| 接口校验触发时机 | `src/main.c:1286-1291` | `build_native_file_cached` 在计算指纹和查 `.anlcache` 之前调用 `build_verify_interfaces(input)` |
| 私有泛型扫描的导入递归 | `src/main.c:1689-1742`，调用 `src/main.c:1732` | `anh_scan_private_file` 也调用 `build_resolve_import` 扫描 `.anl` 导入 |
| 模块去重与导入环检测 | `src/text/anl_imports.c:1044-1053` | 按模块 ID（`(module …)`）复用已加载模块；同一模块处于 `in_progress` 时报错 `cyclic module import`（`ANL_ERR_CHECK`） |
| stdlib 解析 | `src/text/anl_imports.c`、`src/main.c` | 编译器没有特殊 `std.*` 解析分支；标准库是普通 `.anl` 文件，通过路径导入（如 `"std/os.anl"`、`"../vendor/anio/anio.anl"`）和 `ANLANG_INCLUDE_PATH` 或绝对路径定位；仓库根 `lib/std -> ../anlang/lib/std` 是符号链接 |
| `anlang.toml` 现状 | `src/`、`include/` | 编译器源码与头文件中**没有**任何 `anlang.toml` 读取逻辑；只有编辑器与文档提及：`editors/vscode/extension.js:568-598` 的 `readProjectManifest`、`docs/DEBUGGING.md`、`editors/vscode/README.md` |
| 环境变量现状更正 | `src/main.c:3059`、`src/text/anl_imports.c:1133` | 实际核验结果：`ANLANG_INCLUDE_PATH` 在两条解析路径中都存在（冒号分隔）；不存在名为 `include_dir` 的编译器符号；不存在 `anlang.toml` 解析器 |
| 依赖 JSON 输出 | `src/main.c:3171-3238`，写 `"imports":[` 于 `src/main.c:3202` | 实际 CLI 命令是 `anlangc deps <file>`，没有 `--emit-imports` 选项；输出模块 ID 与源码中**字面**导入字符串数组，不解析路径；`tests/deps_smoke.py` 断言 `../../lib/std/io.anl` 原样出现 |
| 构建指纹与缓存 | `src/main.c:1061-1160`、`src/main.c:1286-1337` | `build_fingerprint` 对版本、调试模式、产物种类、入口绝对路径、clang 路径与 stat、CPU 配置、**展开后的源文本**、泛型实例行做 SHA-256；不含导入解析路径，也不含清单身份或内容哈希；`.anlcache` 文件名在 `src/main.c:1302`，`.anlinstcache` 在 `src/main.c:1308`，实例清单格式见 `src/main.c:1218-1235` |
| 展开调用点 | `src/main.c:261`、`src/main.c:428`、`src/main.c:1076`、`src/main.c:1400`、`src/main.c:3348` | 分别位于 `load_core_source`（覆盖 `parse`/`check`/`run`/`summary`/`anh`/`anhi` 等）、FFI 路径、`build_fingerprint`、FFI 输入展开、`lower` |
| 编辑器清单形状 | `editors/vscode/README.md:79-87`、`editors/vscode/extension.js:568-598` | 编辑器脚手架使用顶层 `name`、`entry` 与 `[build] out`，读取器只匹配单行 `key = "string"`；编译器清单必须兼容这些既有字段 |

### 1.3 现状问题

1. **独立仓库无法声明依赖位置**：用户只能设置 `ANLANG_INCLUDE_PATH`、写绝对导入路径，或把源码复制进编译器树。前两者让构建依赖进程环境和当前工作目录，后者破坏独立仓库边界。
2. **两套解析器不一致**：展开侧在相对路径失败后仍把原相对路径传入并报 `cannot read imported file`；校验侧遇到不可读路径或 `realpath` 失败直接静默跳过。校验阶段看到的导入图可能与真正展开的导入图不同。
3. **缓存不记录解析结果**：`.anlcache` 只哈希展开后的源文本；同一文本由不同规范化路径选出时（例如符号链接或搜索根变化）不会使缓存失效，诊断与 DWARF 文件来源也可能与校验阶段不同。
4. **无清单身份**：缓存无法区分“清单改动导致同一文件被选中”和“清单只是空白改动”；也无法对清单解析失败提供稳定的 `file:line` 诊断。
5. **编辑器与编译器清单契约未统一**：编辑器已读取 `anlang.toml`，编译器完全不读；若不定义兼容规则，严格校验的编译器会拒绝编辑器脚手架创建的合法项目。

## 2. `anlang.toml` v1 清单规范

### 2.1 位置、根发现与唯一性

- 清单文件名固定为 `anlang.toml`，大小写敏感，不搜索其他文件名。
- 编译器从**入口 `.anl` 文件**（命令参数给出的待编译/检查/执行文件）的规范化路径所在目录开始，逐级向父目录查找 `anlang.toml`，直到文件系统根目录（`/`）。遇到的第一个存在的普通文件（`stat` 后为 `S_ISREG`）即根清单。没有匹配时进入**遗留模式**，全部现有行为逐字节不变。
- 根清单一旦找到就立即加载并校验；格式或语义错误是硬错误，不回退到遗留模式，也不继续向更上层查找。
- 根清单所在文件经 `realpath` 规范化后的父目录为**包根目录**。清单自身是符号链接时，以符号链接目标的真实路径所在目录为包根目录。
- v1 只加载根清单这一份清单。位于包根目录子目录、`include` 目录或依赖目录中的其他 `anlang.toml` 不参与解析，也不改变“声明包”的身份；依赖目录里的清单被忽略（非工作区设计）。
- 根发现与入口参数有关：入口路径若是相对路径，先按命令行惯例以当前工作目录解析，再 `realpath`；此后所有清单内相对路径、搜索根和导入候选解析都只依赖规范化路径，与当前工作目录无关。
- 显式 CLI 覆盖 `--manifest PATH` 属于阶段 13(c)：给出后跳过自动向上查找，直接加载该清单；`PATH` 按命令行惯例相对当前工作目录解析后 `realpath`，必须是存在的普通文件，否则报 `IO [MANIFEST]` 并以退出码 1 失败。重复给出 `--manifest` 是用法错误，退出码 2。未给出时保持 2.1 的自动发现规则。

### 2.2 示例

推荐的标准清单（独立仓库或应用）：

```toml
[package]
name = "myapp"
version = "0.1.0"

include = ["src", "vendor"]

[dependencies]
anio = { path = "../anio" }
anlang = { path = "../AnLangCode/anlang/lib" }
```

上述清单表示：

- 包根目录是 `anlang.toml` 所在目录；
- 裸相对导入先在包根目录查找，再依次在 `src`、`vendor` 中按声明顺序查找，再按依赖名 ASCII 字典序在 `../anio`、`../AnLangCode/anlang/lib` 中查找，最后回退到导入文件所在目录；
- `../anio` 与 `../AnLangCode/anlang/lib` 必须已经存在且是目录，否则加载清单即失败。

既有编辑器脚手架（必须被编译器 v1 接受）：

```toml
name = "myproject"
entry = "src/main.anl"

[build]
out = "build/myproject"
```

该清单没有 `[package]` 表，顶层 `name` 等价提供包名；`entry` 与 `[build].out` 只供工具链使用，编译器只校验类型与路径安全性，不改变导入解析。

### 2.3 TOML 子集（编译器内置、无外部库）

编译器实现一个只覆盖以下语法的 TOML v1 子集，不引入外部 TOML 库：

| 语法元素 | v1 规定 |
|---|---|
| 编码 | UTF-8；不接受 NUL 字节；文件大小上限 1 MiB，超过报 `FORMAT [MANIFEST]` |
| 换行 | `\n` 或 `\r\n`；行尾空白与行首空白忽略 |
| 注释 | 字符串外的 `#` 到行尾为注释 |
| 空行 | 允许 |
| 表头 | `[package]`、`[dependencies]`、`[build]`；不支持 `[[...]]` 数组表；重复表头报 `E_DUPLICATE_NAME [MANIFEST]` |
| 键 | 仅裸键，正则 `[A-Za-z_][A-Za-z0-9_-]*`；不支持引号键、点分键、内联表嵌套 |
| 值 | 仅双引号基本字符串与单行字符串数组、单行内联表 `{ path = "..." }`；整数、浮点、布尔、日期、多行字符串、多行数组均不支持 |
| 字符串转义 | `\"`、`\\`、`\n`、`\r`、`\t`；其他转义与未闭合字符串报 `FORMAT [MANIFEST]` |
| 数组 | `include = ["a", "b"]`；`[]` 允许；元素只能是字符串；逗号分隔；不允许尾逗号；必须与键在同一行；数组元素数量上限 256 |
| 内联表 | 仅用于 `[dependencies]` 的值，形如 `{ path = "..." }`；必须单行；只能有且仅有 `path` 一个键；顺序无关；未知键或缺少 `path` 报 `E_TYPE_INVALID [MANIFEST]` |
| 重复键 | 同一表内重复键报 `E_DUPLICATE_NAME [MANIFEST]`；顶层键与 `[package]` 键冲突同样报 `E_DUPLICATE_NAME [MANIFEST]` |
| 未知表或未知键 | 报 `E_TYPE_INVALID [MANIFEST]`，不静默忽略（编辑器兼容键在 2.4 明确列出） |

解析器必须为每个键、值、字符串和数组元素保留源文本偏移，以便诊断给出 `anlang.toml` 的 1 基行号与列号。解析结果与诊断写入 `anl_arena` 与 `anl_diag_list`，生命周期与现有前端一致。

### 2.4 键、类型与语义决策表

| 位置 / 键 | 类型与允许形状 | 必需性 / 默认值 | 相对基准与约束 | 对解析的作用 |
|---|---|---|---|---|
| `[package]` 表 | 表 | 可选；若存在则 `name` 必需 | 无 | 标识包；v1 只有根清单一个包 |
| `[package].name` | 字符串，非空，正则 `[A-Za-z_][A-Za-z0-9_.-]*` | 若存在 `[package]` 则必需 | 不允许 `std` 或以 `std.` 开头（保留命名空间） | 元数据；不作为导入前缀 |
| `[package].version` | 字符串，非空，字符集 `[0-9A-Za-z.+-]` | 可选，默认 `"0.0.0"` | 不做语义化版本排序或求解 | 仅元数据与 `anlangc manifest` 输出 |
| 顶层 `name` | 字符串，规则同 `[package].name` | 与 `[package].name` 二选一必需；两者同时存在报 `E_DUPLICATE_NAME` | 不允许 `std` 或以 `std.` 开头 | 既有编辑器脚手架兼容别名 |
| 顶层 `entry` | 字符串，非空相对路径 | 可选 | 相对包根目录；不允许绝对路径；词法规范化后不得越出包根目录；`realpath` 后必须在包根目录内 | 工具链元数据；编译器 v1 不据此切换入口 |
| 顶层 `out`、顶层 `output` | 字符串，非空相对路径 | 可选；两者同时出现报 `E_DUPLICATE_NAME`（与 `[build].out` 也冲突） | 相对包根目录；不允许绝对路径；不得越出包根目录 | 工具链元数据；编译器不读写输出路径 |
| 顶层 `include` | 字符串数组，最多 256 项 | 可选，默认空数组；重复键报 `E_DUPLICATE_NAME` | 每项非空相对路径；不允许绝对路径；规范化后必须位于包根目录内；必须是存在的目录；规范化后不得重复；规范化为空（`.`）报 `E_TYPE_INVALID` | 按数组顺序构成 `include` 搜索根；允许 `"vendor"`、`"src"` 形式，不接受 `[[include]]` |
| `[dependencies]` 表 | 表，依赖项最多 256 个 | 可选，空表等价无依赖 | 键为依赖名，必须匹配裸键正则且不能是 `std` 或以 `std.` 开头；重复键报 `E_DUPLICATE_NAME` | 每个依赖贡献一个搜索根 |
| `[dependencies].NAME` | 内联表，且仅有 `path` 字符串键 | 每个依赖必需 `path` | `path` 非空相对路径；不允许绝对路径；允许 `..`（用于声明同级仓库，见 2.5）；`realpath` 后必须是存在的目录；规范化后不得与包根、任一 `include` 目录或另一依赖目录相同，否则报 `E_TYPE_INVALID` | 依赖根按依赖名 ASCII 字典序排序后构成搜索根 |
| `[build]` 表 | 表 | 可选；只允许 `out` 键 | 同顶层 `out` | 编辑器脚手架兼容；编译器仅校验，不参与解析 |
| `[build].out` | 字符串，非空相对路径 | 可选 | 同顶层 `out`；与顶层 `out`/`output` 同时存在报 `E_DUPLICATE_NAME` | 工具链元数据 |

说明：

- `include` 是 v1 的规范数组形式；`[[include]]` 属于不支持语法，按 2.3 报 `FORMAT [MANIFEST]`（带准确行号），实现任务不自行扩展。
- 所有路径字符串都必须是正斜杠 `/` 分隔的 UTF-8 文本；包含反斜杠 `\`、NUL、`~`、`$`、`*`、`?`、`[` 中任一字符的路径报 `E_TYPE_INVALID [MANIFEST]`；不做环境变量或通配符展开。

### 2.5 路径规范化、相对基准与 `..` 规则

所有清单路径的基准都是 2.1 定义的规范化包根目录，而不是当前工作目录。

规范化步骤（按顺序应用于每个路径字符串）：

1. 拒绝空字符串、绝对路径（首字符 `/` 或 Windows 盘符形式）以及 2.4 禁止的字符。
2. 按 `/` 分割并做词法规范化：丢弃空组件（折叠重复 `/`）与 `.` 组件；对 `..` 组件弹出一个已累积组件。
3. 词汇层面检查：
   - `include`、`entry`、`out`/`output`/`[build].out`：若 `..` 试图越过包根目录，立即报 `E_TYPE_INVALID [MANIFEST]`（不等待文件系统）；
   - `[dependencies].NAME.path`：允许保留前导 `..` 组件，因为同级独立仓库（例如 `../anio`）是第 13 项的核心场景；但绝不允许绝对路径或逃逸到无法解释的位置。
4. 将规范化相对路径与包根目录拼接，调用 `realpath` 得到规范化绝对路径。`realpath` 失败（不存在、权限、悬空符号链接）报 `E_TYPE_INVALID [MANIFEST]`，位置指向该路径字符串；诊断消息包含原始值。
5. 规范化后再做包含检查：
   - `include`、`entry`、`out` 等必须满足 `canonical_path` 等于包根或位于包根之下（按路径边界判断：`/a/b` 包含 `/a/b/c`，不包含 `/a/bc`）；符号链接解析到包根之外同样报 `E_TYPE_INVALID [MANIFEST]`，不静默接受；
   - 依赖 `path` 允许规范化到包根之外，但必须存在且是目录；符号链接按其目标参与去重与后续导入包含检查；
   - 同一 `include` 项内部若因符号链接导致两个不同文本指向同一规范化目录，后出现项报 `E_TYPE_INVALID [MANIFEST]`（重复根）；
   - 依赖路径规范化后与包根、`include` 根或其他依赖根相同，报 `E_TYPE_INVALID [MANIFEST]`（重复根）；依赖目录自身等于包根视为自依赖错误。
6. `include` 与依赖路径在加载清单时就必须存在并可访问；缺失依赖路径是清单加载错误，而不是等到某条导入失败时才暴露。

### 2.6 重复与冲突决策表

| 情形 | 结果 | 诊断代码与规则 |
|---|---|---|
| 同一表重复键 | 失败 | `E_DUPLICATE_NAME [MANIFEST]` |
| 重复表头（如两个 `[package]`） | 失败 | `E_DUPLICATE_NAME [MANIFEST]` |
| `[package].name` 与顶层 `name` 同时出现 | 失败 | `E_DUPLICATE_NAME [MANIFEST]` |
| `out`、`output`、`[build].out` 中任意两个同时出现 | 失败 | `E_DUPLICATE_NAME [MANIFEST]` |
| `include` 数组内规范化路径重复 | 失败 | `E_TYPE_INVALID [MANIFEST]` |
| 依赖名重复 | 失败（解析阶段即触发重复键） | `E_DUPLICATE_NAME [MANIFEST]` |
| 依赖规范化根与包根、`include` 根或其他依赖根重复 | 失败 | `E_TYPE_INVALID [MANIFEST]` |
| 包名或依赖名为 `std` 或以 `std.` 开头 | 失败 | `E_TYPE_INVALID [MANIFEST]` |
| 未知表或未知键 | 失败 | `E_TYPE_INVALID [MANIFEST]` |
| 路径为绝对路径、越出包根（非依赖路径）、含反斜杠或通配符 | 失败 | `E_TYPE_INVALID [MANIFEST]` |
| 清单声明路径不存在或不是目录（`include`/依赖） | 失败 | `E_TYPE_INVALID [MANIFEST]` |

### 2.7 畸形 TOML 与诊断

| 情形 | `anl_status` | 诊断枚举 | 渲染代码 | 规则标签 | 位置 |
|---|---|---|---|---|---|
| TOML 子集语法错误（未闭合字符串、非法转义、非法表头、多行数组、`[[include]]`、非法键） | `ANL_ERR_FORMAT` | `ANL_DIAG_FORMAT` | `FORMAT` | `MANIFEST` | `anlang.toml` 的 1 基行:列 |
| 清单超限（超过 1 MiB、超过 256 项） | `ANL_ERR_FORMAT` | `ANL_DIAG_FORMAT` | `FORMAT` | `MANIFEST` | 触发超限的位置（文件超限用 1:1） |
| 键/值类型或形状错误、未知键、保留名、绝对路径、路径逃逸、缺失路径、重复根 | `ANL_ERR_CHECK` | `ANL_DIAG_TYPE_INVALID` | `E_TYPE_INVALID` | `MANIFEST` | 对应键或值字符串的行:列 |
| 重复键、重复表头、互斥键同时出现 | `ANL_ERR_CHECK` | `ANL_DIAG_DUPLICATE_NAME` | `E_DUPLICATE_NAME` | `MANIFEST` | 后出现键的行:列 |
| `--manifest PATH` 指向的文件不存在或不可读 | `ANL_ERR_IO` | `ANL_DIAG_IO` | `IO` | `MANIFEST` | 命令行诊断（文件字段为 `PATH`，行列为 0） |
| 导入在清单模式下无法解析（见第 3 节） | `ANL_ERR_IO` | `ANL_DIAG_IO` | `IO` | `IMPORT` | 触发导入的 `.anl` 文件与导入字符串行:列 |

清单诊断沿用现有诊断输出路径：`--json` 时以 JSON 行输出，包含 `code`、`rule`、`file`、`line`、`column`、`message`；文本模式与现有 `.anl` 诊断格式一致，并明确显示 `anlang.toml` 路径。消息至少包含原始路径或键名以及期望形状。所有清单加载错误使命令以退出码 1 失败；命令用法错误（重复 `--manifest` 等）退出码 2。

## 3. 解析算法

### 3.1 入口与上下文

计划新增 `include/anlangc/anl_manifest.h`（13(a)）：

```c
typedef struct anl_manifest_dep {
  const char *name;
  const char *canonical_dir;
} anl_manifest_dep;

typedef struct anl_manifest {
  const char *manifest_path;   /* realpath 后的清单绝对路径 */
  const char *root_dir;        /* realpath 后的包根目录 */
  char manifest_sha256[65];    /* 清单原始字节的 SHA-256 十六进制 */
  const char *name;
  const char *version;
  const char *includes[256];
  size_t include_count;
  anl_manifest_dep deps[256];  /* 按 name ASCII 字典序排序 */
  size_t dep_count;
} anl_manifest;

typedef struct anl_import_context {
  const anl_manifest *manifest; /* NULL = 遗留模式 */
  struct anl_resolution_map *resolutions; /* 单次命令内共享解析结果 */
} anl_import_context;
```

计划函数：

- `anl_status anl_manifest_find_root(anl_arena *, const char *entry_path, char **out_manifest_path, char **out_root_dir, anl_diag_list *)`：从入口文件规范化父目录向上查找并返回清单真实路径与包根；未找到返回 `ANL_OK` 且输出为 `NULL`（遗留模式）；找到但非普通文件或不可读报诊断。
- `anl_status anl_manifest_load(anl_arena *, const char *manifest_path, anl_manifest **out, anl_diag_list *)`：读取、解析、校验并计算 SHA-256；失败返回 2.7 的状态并填充诊断。
- 每条 `.anl` 命令在解析入口路径之后只调用一次根发现与加载；结果放入 `anl_import_context`，贯穿展开、校验、私有扫描、指纹与列表查询。
- 解析函数 `anl_status anl_resolve_import(anl_arena *, anl_import_context *, const char *importing_path, const char *spec, size_t spec_len, char **out_canonical, anl_diag_list *)` 是唯一导入解析实现。它把 `(规范化导入文件路径, 原始导入说明字节)` 作为内存映射键缓存结果；同一命令内任何阶段对同一键得到完全相同的规范化路径或同一失败诊断，不重复进行文件系统探测。
- 现有 `anl_anl_expand_file` / `anl_anl_expand_file_mapped` 保留原签名并等价于传入 `NULL` 上下文（纯遗留行为）；新增带 `const anl_import_context *` 参数的展开入口供编译器内部使用。

### 3.2 导入分类与搜索顺序

导入语法不变：`(import "PATH")` 与 `(import "PATH" (only ...))`。清单模式只改变 `PATH` 如何映射到文件。

设导入发生在规范化路径为 `F` 的 `.anl` 文件，`F` 所在目录为 `D`，`S` 为原始导入说明字符串：

| 顺序 | 类别 | 候选构造 | 命中规则 | 失败/越界行为 |
|---|---|---|---|---|
| 0a | 绝对导入说明（`S` 以 `/` 开头） | 直接使用 `S` | 必须是可读普通文件；规范化后作为结果 | 缺失报 `IO [IMPORT]`；这是保留的显式逃逸口（见第 5 节），不禁止，但规范化后参与缓存身份 |
| 0b | 显式相对导入说明（`S` 以 `./` 或 `../` 开头） | `D + "/" + S` | 规范化后必须是可读普通文件，且位于包根、任一 `include` 根或任一依赖根之内（按路径边界判断） | 越出所有声明根或符号链接逃逸报 `E_TYPE_INVALID [MANIFEST]`；缺失报 `IO [IMPORT]`，**不**继续落入后续搜索根（显式路径具有权威性） |
| 1 | 声明包根目录 | `root_dir + "/" + S`，S 必须是相对非显式路径 | 规范化后是普通文件且位于包根内 | 路径越界或符号链接逃逸报 `E_TYPE_INVALID [MANIFEST]`；不存在则继续 |
| 2 | `include` 根（声明顺序） | 对每个 `includes[i]`：`includes[i] + "/" + S` | 规范化后是普通文件且位于该 `include` 根内；按数组顺序取第一个命中 | 若存在但规范化逃出该根报 `E_TYPE_INVALID [MANIFEST]`；不存在则继续下一个 |
| 3 | 依赖根（依赖名 ASCII 字典序） | 对每个 `deps[j].canonical_dir`：`dir + "/" + S` | 规范化后是普通文件且位于该依赖根内；取第一个命中 | 逃逸报 `E_TYPE_INVALID [MANIFEST]`；不存在则继续 |
| 4 | 导入文件当前目录（向后兼容） | `D + "/" + S` | 规范化后是普通文件且位于包根或任一已声明根内；仅当第 1–3 步都未命中时尝试 | 缺失则最终报 `IO [IMPORT]`；逃逸报 `E_TYPE_INVALID [MANIFEST]` |

补充规则：

1. **符号链接与 `..` 逃逸**：对每一个候选，先在词法上拼接并检查，再调用 `realpath`。候选若存在（`lstat` 成功或 `realpath` 成功）但规范化目标不满足“位于构造该候选所用的根目录之下”，视为逃逸硬错误，立即失败，不能回退去尝试下一个根，也不能静默跳过。
2. **非常规文件**：候选存在但不是普通文件（目录、FIFO 等）时，对该候选报 `E_TYPE_INVALID [MANIFEST]`（消息标明不是普通文件），不继续搜索。
3. **未找到**：所有适用根都不存在候选时，报 `IO [IMPORT]`，消息包含导入说明 `S`、导入文件 `F`、行:列以及按顺序尝试过的规范化搜索根列表。遗留模式仍沿用现有 `cannot read imported file` 行为，不产生该新诊断。
4. **`std/` 保留路径**：导入说明以 `std/` 开头时，跳过第 1 步（声明包根目录）和第 4 步（导入文件当前目录），也跳过依赖名为 `std` 的路径（该名称在 2.4 已被禁止）；只允许第 0 步显式路径、第 2 步 `include` 根和第 3 步依赖根按声明顺序解析。这样包自身目录中的 `std/...` 树不能遮蔽标准库。此外，如果被解析文件的 `(module ...)` ID 以 `std.` 开头，但导入说明不以 `std/` 开头，解析报 `E_TYPE_INVALID [MANIFEST]`（禁止通过重命名路径把自有模块伪装成 `std.*`）。标准库模块规则与模块 ID 本身不变，`docs/STDLIB.md` 不修改。
5. **清单模式下忽略环境变量**：一旦找到或指定根清单，解析器不读取 `ANLANG_INCLUDE_PATH`；环境变量只在遗留模式（无清单、无 `--manifest`）下按现有逻辑生效。因此给定入口与清单后结果与工作目录和环境无关。
6. **相对路径与 `..` 的兼容**：清单模式下的显式 `../` 导入（例如 `../vendor/anio/anio.anl`）继续可用，但规范化后必须落在某个已声明根内；不存在清单时完全保留旧行为（无包含限制）。

### 3.3 规范化、确定性与循环处理

- 所有选中文件对外使用 `realpath` 规范化路径。
- 解析顺序完全由清单字段顺序与规则固定：`include` 保持数组顺序，依赖按名称 ASCII 字典序，无目录遍历、无 glob、无文件系统枚举顺序依赖。
- 根发现完成后，解析不查询当前工作目录；入口路径自身的相对解析发生在根发现之前，之后的所有路径都是绝对规范化路径。
- 导入图环检测沿用现有机制：`anl_anl_expand_file` 按模块 ID 维护 `in_progress` 状态，遇到环报 `cyclic module import`（`ANL_ERR_CHECK`），不因清单改变。新增共享解析器本身不递归加载文件，只返回路径，因此不会引入独立递归环。
- 清单校验递归（`build_verify_imports_rec`）保持已访问规范化路径集合与深度上限 32；它必须使用共享解析器，并把解析失败当作硬错误向上返回，不再 `continue` 或静默跳过。
- 清单依赖没有依赖图求解、传递解析或循环检查：依赖只是搜索根。重复根或自依赖已在清单加载时报错；两个依赖目录互相指向彼此的源码只通过普通导入环规则处理。
- 展开侧不再保留固定模块数/导入数/导出符号数上限：模块表、导入表、`(only ...)` 选择表、模块导出符号表（类型/trait/函数/常量）、签名/类型声明表与 trait 关联名表按需在 arena/堆上动态增长（移除 `IMP_MAX_MODULES`/`IMP_MAX_IMPORTS`/`IMP_MAX_SYMS`），超内存返回 `ANL_ERR_OOM`；`IMP_MAX_ORIGINS`（200000）仅限制来源映射记录数，不拒绝导入展开。前端 lowering 的顶层常量表同样动态增长（函数上限 `ANL_MAX_FUNCS` 2048 与协程 `CORO_MAX_*` 保持独立）；`make import-limits-test`（`tests/import_limits_smoke.py`，输出 `IMPORT_LIMITS_OK`）覆盖 70 模块、单模块 40 导入、模块内 1100 函数/类型/常量、确定性输出与 1 MiB 栈限制。路径缓冲仍按既有规则处理，若超过实现上限报 `IO [IMPORT]`/`E_TYPE_INVALID [MANIFEST]`，不截断。

### 3.4 策略决策表

| 决策点 | 选择 | 理由 |
|---|---|---|
| 无清单时的解析 | 完全沿用现有相对 + `ANLANG_INCLUDE_PATH` 逻辑与诊断 | 兼容性硬要求 |
| 清单模式下的环境变量 | 忽略 `ANLANG_INCLUDE_PATH` | 可复现、无临时环境变量依赖 |
| 绝对导入说明 | 继续允许并视为权威显式路径 | 现有测试与源码大量使用绝对路径；语义明确且可审计 |
| 清单内绝对路径 | 一律拒绝 | 清单随仓库移动，绝对路径不可移植且破坏复现性 |
| 依赖 `path` 中的 `..` | 允许前导 `..`，规范化后必须存在目录 | 支持同级独立仓库（`../anio`）而不复制源码 |
| `include` 中的 `..` | 词法越出包根即拒绝，符号链接逃逸也拒绝 | `include` 是本包内部根 |
| 显式 `./`/`../` 缺失 | 直接失败，不回退其他根 | 显式路径应可预测，避免同名文件被意外选中 |
| 搜索根冲突 | 清单加载时拒绝重复/自依赖；不同根同路径按顺序取第一个 | 消除静默歧义，同时保留确定性顺序 |
| 导入缓存 | 单次命令内存映射，不落盘 | 保证各阶段一致且不引入新缓存文件格式 |

## 4. 与现有特性的交互

### 4.1 语法与模块系统

- `(import ...)` 与 `(import ... (only ...))` 语法、模块命名空间访问、选择性导入重命名、可见性与模块 ID 前缀重写规则全部不变。
- 清单不引入模块名映射表：导入说明仍是路径字符串；`[package].name`、依赖名只用于元数据、保留名检查和诊断。
- `.anl` 源文件内容不需要修改；独立仓库只需在仓库根提供 `anlang.toml` 或由上层项目清单通过 `include`/`[dependencies]` 指向它。

### 4.2 `.anh` 接口校验与私有泛型扫描

- 共享解析器替换 `build_resolve_import` 的内部实现；`build_verify_imports_rec`（`src/main.c:3090`）、`anh_scan_private_file`（`src/main.c:1689-1742`）与展开阶段使用同一个 `anl_import_context` 与解析映射，因此：
  - 校验阶段解析到与展开阶段完全相同的规范化文件；解析失败时报告诊断并从 `build_native_file_cached` 返回非零，不写产物、不更新 `.anlcache`、不调用 clang；
  - 接口文件路径仍由被导入的规范化 `.anl` 路径把后缀 `.anl` 替换为 `.anh` 得到（现有 `build_interface_path` 逻辑），并保持递归深度 32、已访问规范化路径集合与最多 10 条差异输出；
  - 私有泛型扫描同样得到相同解析结果，避免跨依赖模板自检时漏文件。
- 泛型模板 `.anh`（`(templates ...)` 段）的格式、规范化、哈希和可见性规则完全不变；受清单影响的只有模板来源文件如何被找到。
- `anh`、`anhi`、`anh --check` 等命令通过 `load_core_source` 使用同一上下文；生成接口时导入路径解析结果与构建时一致。

### 4.3 依赖 JSON 与查询接口

- 实际命令 `anlangc deps <file>`（`src/main.c:3171`，JSON `"imports"` 数组位于 `src/main.c:3202`）保持现有输出形状与字面导入字符串语义；无论是否存在清单，`module` 与 `imports` 两键及导入说明原样输出，不加入绝对路径，保证 `tests/deps_smoke.py` 与既有消费者逐字节兼容。仓库不存在 `--emit-imports` 选项，本文不新增该别名。
- 解析后的依赖列表属于阶段 13(c) 的独立命令 `anlangc manifest <file>`，输出清单身份、搜索根与每条导入的 `from`/`spec`/`resolved` 映射（JSON，键顺序固定，导入按展开遍历顺序排序），避免破坏 `deps` 既有契约。

### 4.4 增量缓存 `.anlcache` 与 `.anlinstcache`

缓存必须参与解析一致性，规则如下：

1. **解析先于缓存命中**：`build_native_file_cached`（`src/main.c:1286`）在检查 `.anlcache` 之前完成根清单加载、共享解析器构建导入映射以及 `.anh` 校验。清单错误或导入解析错误永远不能命中旧缓存。
2. **清单模式新增指纹字段**：当根清单存在时，`build_fingerprint`（`src/main.c:1061`）追加以下哈希字段（沿用 `hash_field` 的长度前缀拼接，字段顺序固定）：
   - `manifest_path`：规范化清单绝对路径；
   - `manifest_sha256`：清单原始字节的 64 位十六进制 SHA-256（任何字节变化，包括空白与注释变化，都会使指纹变化）；
   - `manifest_roots`：按解析顺序编码的搜索根列表，每行 `kind:name:canonical_dir\n`，`kind` 为 `package`、`include` 或 `dependency`，包根 name 为空，依赖按名称升序；
   - `resolved_imports`：单次解析映射中去重并按字典序排序的行，每行 `<规范化导入文件>\t<原始导入说明>\t<规范化目标文件>\t<命中根种类>\n`。它覆盖所有层级导入，包括依赖文件内部的导入。
3. **无清单时指纹不追加清单字段**：遗留模式下不追加任何清单相关字段；`build_fingerprint` 对展开后的 `.anl` 源码做规范化 S 表达式摘要（注释与空白不敏感，依赖及传递依赖内容变化仍会改变指纹），因此现有 `tests/incremental_smoke.py` 的 clang 调用次数期望不变。
4. **缓存文件格式不变**：`.anlcache` 仍由 `write_cache_file` 写入 `anlangc-build-cache 1`、`version=`、`fingerprint=` 三行（`src/main.c:1209-1217`），只更新指纹值；不新增缓存文件、不改变 `.anlcache` 路径规则。旧编译器产生的缓存因指纹不含新字段（或字段不同）首次重建一次。
5. **`.anlinstcache` 不变**：`anlangc-instance-cache 1` 格式、排序、符号与 64 位实例键规则保持不变，仍然不含任何路径或清单信息；`tests/generics_instcache.py` 的“不含 `/`、`\`”断言继续成立。解析变化通过 `.anlcache` 指纹与重新构建触发实例重算。
6. **保证缓存与检查一致**：因为 `.anh` 校验、指纹计算、展开（包括 `load_core_source` 与 `build_fingerprint` 各自的展开调用）都读取同一个 `anl_import_context` 与同一份已完成的解析映射，缓存命中或失效时都不存在“检查用一份解析、编译用另一份解析”的窗口。缓存只保存摘要，不保存解析映射；每次命令重新解析清单与文件系统，但结果确定且带哈希校验。

### 4.5 编译器子命令一致性

| 命令 | 是否发现根清单 / 解析导入 | 行为 |
|---|---|---|
| `check`、`run`、`lower`、`summary`、`parse`（`.anl` 输入）、`anhi`、`anh`、`anh --check` | 是（经 `load_core_source` / 共享上下文） | 清单错误或解析错误同样失败并输出诊断 |
| `emit-llvm`、`build`（含 `--shared`/`--static`）、`native-run` | 是（展开、校验、指纹共用上下文） | `.anh` 校验、缓存、产物生成使用同一解析映射 |
| `ffi-check`、`ffi-run`、`ffi-emit-llvm`（`.anl` 输入） | 是（其内部展开点 `src/main.c:428`、`src/main.c:1400` 接入上下文） | 与主流程一致 |
| `bindgen`（C 头文件输入） | 否（离线解析受限 C 头文件原型，不读取 `.anl` 清单/导入） | 只做语法/类型子集校验并输出 `.anlbind`，不进入 `.anl` 展开流程 |
| `deps` | 13(a) 仅做入口清单加载校验；不用于导入解析 | 输出形状与字面导入语义不变；13(a) 视为读取 `.anl` 的命令入口（见 6.1 澄清） |
| `fmt` | 否（纯语法格式化） | 不读取清单，不改变现有行为 |
| `manifest`（13(c) 已实现） | 是 | 输出清单与解析映射 JSON |
| `--version`、`--help` | 否 | 不受影响 |

### 4.6 与 `anio`、`vendor_anio.sh`（gap plan 第 15/16 项）的关系

- 仓库中的 vendored 快照保持普通目录与纯 `.anl` 文件：`anlang/lib/vendor/anio/` 下的 5 个模块（`anio.anl`、`anio_tcp.anl`、`anio_udp.anl`、`anio_pipe.anl`、`anio_op_tcp.anl`）均保留 `; vendored from Antruly/anio @ <sha>` 头注释；`anlang/lib/std/anio*.anl` 5 个薄适配层与 `anlang/scripts/vendor_anio.sh` 的同步/生成流程不访问网络，也不读写 `anlang.toml`。
- 解析器不识别 `; vendored from ...` 头注释，只按路径与模块声明处理文件；vendored 目录不需要清单，且即使其中放置清单也会被根清单模式忽略（2.1）。
- 第 15/16 项若需要让引用方定位 vendored 快照，消费方清单用 `include = ["lib"]`（若快照位于包内）或 `[dependencies]` 指向包含 `std/` 与 `vendor/` 的目录（例如 `anlang = { path = "../AnLangCode/anlang/lib" }`）；vendored 文件内部的 `(import "std/os.anl" ...)` 通过同一清单依赖根解析，无需修改 vendored 快照或适配层。
- 现有测试不创建清单，继续走遗留模式与 `ANLANG_INCLUDE_PATH`（例如 `tests/anio_adapter_smoke.py`），逐字节兼容。

### 4.7 模块依赖图与逐模块增量编译（BA-003 / issue #2）

`anlangc build` 在 `.anlcache` 整程序缓存之前增加逐模块依赖图与内容寻址缓存对象层：

- **图发现**：导入展开阶段在处理每个 `.anl` 模块时记录其规范化路径、模块 ID、导出/依赖关系、规范化源哈希与稳定公共接口哈希（去除函数体、注释与空白，保留类型/签名/模板/效果）。导入的 `.anh` 原生接口以文件内容哈希作为依赖键。
- **持久化 manifest**：每个 `(入口规范化路径, 输出规范化路径)` 对应缓存目录下的一个 `graphs/<sha256>.manifest`，格式为 `anlangc-module-graph 1` 头、`entry` 行（模块 ID、路径 hex、源哈希、接口哈希、模块内容键、直接依赖 ID 与依赖键、缓存对象名与对象 SHA-256）以及覆盖整个正文的 `checksum=` 行。缓存目录优先级：`ANLANG_MODULE_GRAPH_DIR` > `$XDG_CACHE_HOME/anlangc/module-graph` > `$HOME/.cache/anlangc/module-graph` > `$TMPDIR/anlangc-module-graph`；不写入源码/输出目录，也不产生软件包依赖缓存。
- **独立产物**：每个模块的内容键为 `sha256(schema/版本/模块 ID/规范化路径/根标识/源哈希/接口哈希/导入说明与目标依赖键)`，编译产物为 `objects/<key>.anlmo` 缓存对象（`anlangc-module-object 1`，包含模块重写后的声明片段、跨文件行映射来源记录、元数据与 `body_sha256`）。未改动模块直接复用该对象，改写的名称解析/协程降级/声明序列化不会重跑。
- **失效规则**：模块源规范化哈希、接口哈希、依赖键、编译器版本或路径变化使该模块重建；模块依赖键变化使所有反向依赖方重建；未受影响的同层模块复用产物。注释/空白编辑不改变规范化哈希，不触发重建或 `clang` 调用。整程序 `.anlcache` 与 `.anlinstcache` 格式和语义保持不变，最终代码生成仍由 clang 完成。
- **可验证决策**：`build --module-graph-json PATH`（`-` 写标准输出）输出固定字段 JSON：`entry_module`、`module_graph`、`manifest`、按模块 ID 排序的 `modules`（含 `status`/`reason`/`source_hash`/`interface_hash`/`key`/`artifact`/`artifact_hash`/`dependencies`）以及 `rebuilt`/`reused` 列表与计数；`build --module-graph-log` 向标准错误输出 `anlangc: module <id>: rebuilt|reused (<reason>)`。默认构建不输出额外日志以保持既有 CLI 契约。
- **安全与负例**：manifest 校验魔数、版本、入口/输出路径、字段形状、对象名必须等于 `<key>.anlmo`（纯 basename，禁止 `/`、`..` 与路径穿越）、依赖键格式与整文件 SHA-256；缓存对象校验 `body_sha256`、元数据哈希与 manifest `artifact_hash`，拒绝符号链接/非普通文件。损坏或被篡改的 manifest 使本次构建按 `manifest-invalid` 全量重建并原子重写；损坏/篡改/符号链接对象按 `artifact-corrupt` 重建该模块并自愈；路径穿越字段在重算 checksum 后仍判为无效且不会访问缓存目录外文件。
- **并发与确定性**：同输出构建沿用 `.anlcache` 输出锁序列化；不同输出可并行，对象与 manifest 通过临时文件 + `rename` 原子写入；相同输入、配置和路径产生逐字节一致的模块对象、manifest 与内容键。缓存元数据不改变模块展开文本，因此解释器/原生输出与 DWARF 来源映射保持一致。
- **测试入口**：`tests/module_graph_smoke.py` + `make module-graph-test`（通过时输出 `module graph smoke ok`），覆盖图发现、叶子/接口/注释编辑决策、产物复用（inode 不变）、确定性、单模块边界、解释器/原生诊断与输出一致性、对象/清单篡改与损坏、符号链接/路径穿越、并发同输出/不同输出构建及 CLI 选项负例；`make import-limits-test`（`tests/import_limits_smoke.py`，`IMPORT_LIMITS_OK`）覆盖无固定上限的展开规模与低栈确定性；不削弱既有 `incremental-test`/`incremental-hash-test`/`debug-test`/`anh-test`。

## 5. 可复现性与安全

| 约束 | 设计与验证规则 |
|---|---|
| 无网络 | 编译器不下载清单、依赖或源码；没有 registry、lockfile 或远程 URL 语法 |
| 无隐式 PATH/环境查找 | 清单模式不读取 `ANLANG_INCLUDE_PATH`，不查 `PATH`、`HOME`、编译器工作目录；依赖解析只来自根清单字段与显式导入说明 |
| 清单内路径 | 只允许同清单解析器支持的相对路径；拒绝绝对路径、`~`、`$`、通配符与环境展开；依赖允许显式 `..` 但必须存在目录并参与规范化去重 |
| 导入字符串的绝对路径 | 保留支持，作为作者显式写下的权威路径；文档建议新项目使用清单相对路径。导入字符串不是清单条目，因此不套用清单绝对路径禁令，但同样被 `realpath` 规范化并写入缓存指纹 |
| 符号链接 | 所有目标经 `realpath`；候选若逃出构造它的搜索根立即报 `E_TYPE_INVALID [MANIFEST]`，不静默跳过；清单自身符号链接以目标目录为包根 |
| `..` 逃逸 | 清单 `include`/`entry`/输出路径词法或真实路径越出包根即拒绝；导入候选越出对应搜索根即拒绝；显式 `./`/`../` 导入必须最终落在已声明根内 |
| 缺失依赖路径 | 清单加载阶段即报错，错误包含 `anlang.toml` 行:列，不延迟到首次导入 |
| 重复与歧义 | 重复键、重复表头、互斥键、重复搜索根与保留名均为硬错误；不同根同名文件按固定顺序取第一个，不做隐式回退猜测 |
| 解析确定性 | `include` 保序，依赖按名称 ASCII 排序，无文件系统枚举；入口与清单规范化后与工作目录无关；结果写入确定性指纹 |
| 资源上限 | 清单 1 MiB、`include` 256 项、依赖 256 项；超限报 `FORMAT [MANIFEST]`；模块图 manifest 16 MiB/4096 模块、缓存对象 64 MiB/100 万行映射、路径 32 KiB；超限按无效缓存拒绝；展开侧模块数/导入数/导出符号数无固定上限（动态增长，OOM 报 `ANL_ERR_OOM`；`IMP_MAX_ORIGINS` 200000 仅限制来源映射记录，`CORO_MAX_*` 协程上限独立保留） |
| 模块缓存篡改/损坏 | manifest 与 `.anlmo` 对象带整文件/正文 SHA-256、路径与对象名校验；损坏或篡改按 `manifest-invalid`/`artifact-corrupt` 拒绝旧对象并重写；不信任缓存内容 |
| 缓存路径穿越 | manifest 只接受 `<key>.anlmo` 纯文件名且对象固定位于 `objects/`；含 `..`、`/`、绝对路径或符号链接的对象被拒绝，不读取/写入缓存根之外 |
| 循环 | 导入环沿用模块 ID 检测与 `cyclic module import`；校验递归保留已访问规范化路径与深度 32；依赖无递归展开 |

## 6. 阶段拆分

### 6.1 阶段 13(a)：清单解析器、根发现与诊断

范围：

- 新增 `include/anlangc/anl_manifest.h` 与 `src/text/anl_manifest.c`，实现 2.3–2.7 的 TOML 子集解析、schema 校验、路径规范化、`realpath` 检查、`include`/依赖加载、SHA-256 计算与诊断定位。
- 实现根发现（2.1 向上查找，含符号链接清单规则），把清单加载接到 `.anl` 命令入口：找到合法清单时建立 `anl_import_context`（解析器在 13(a) 仍走遗留路径，不使用清单搜索根）；清单格式/语义错误在命令开始时失败并输出 `file:line:column` 诊断；无清单行为不变。
- 新增 `tests/manifest_smoke.py` 与 Makefile 目标 `manifest-test`，覆盖：规范清单接受、编辑器旧脚手架接受、所有 `FORMAT`/`E_DUPLICATE_NAME`/`E_TYPE_INVALID` 负例的文件:行诊断、缺失依赖目录、绝对路径、保留名 `std`、`include`/符号链接逃逸、`..` 在依赖路径中的合法用法、无清单遗留路径不变；`scripts/check_sync.py` 若维护 Makefile 目标列表则同步加入 `manifest-test`。

验收命令：`make manifest-test`（通过时输出 `manifest smoke ok`）。

实现状态：13(a) 已实现。实现中对设计细节的澄清与收紧：

- 2.2 规范示例把 `include` 写在 `[package]` 表内，而 2.4 表把 `include` 列为顶层键；实现同时接受顶层 `include` 与 `[package].include`（两者语义相同，同时出现按重复键报 `E_DUPLICATE_NAME [MANIFEST]`，位置为后出现者）。
- `entry`/`out`/`output`/`[build].out` 不要求目标已存在：词法规范化后必须留在包根内；若路径存在（含符号链接或悬空符号链接），用 `realpath` 检查并拒绝逃出包根，若路径尚不存在则对最长的已存在前缀调用 `realpath` 并检查包根包含关系（编辑器脚手架尚不存在的输出目录因此可被接受）。`include` 与依赖路径仍要求存在且为目录。
- 根发现遇到名为 `anlang.toml` 但 `stat` 后不是普通文件（含悬空符号链接）或无法检查的路径时立即报诊断，不继续向父目录查找。
- 文本模式清单诊断沿用现有 `CODE [RULE]` 格式并显式带清单路径：`CODE [MANIFEST] at <manifest>:<line>:<column>: <message>`；`--json` 复用现有 JSON 诊断输出并包含 `code`/`rule`/`file`/`line`/`column`/`message`。
- 13(a) 的 CLI 入口接线覆盖所有读取 `.anl` 入口的命令（`parse`/`check`/`run`/`lower`/`summary`/`anhi`/`anh`/`build`/`native-run`/`emit-llvm`/`ffi-*`/`deps`）；`deps` 仅在加载阶段校验清单，输出与导入解析仍保持遗留字面语义。
- 依赖名在语法上仍受 2.3 裸键正则限制（不含 `.`），因此保留名检查对依赖键实际覆盖 `std`；`std.*` 形式的保留名由 `[package].name` 与顶层 `name` 覆盖。

### 6.2 阶段 13(b)：解析搜索顺序、导入改写、接口与缓存集成、文档同步

范围：

- 实现第 3 节共享解析器与解析映射缓存；接入 `src/text/anl_imports.c`（替换 1105–1160 的逻辑）、`src/main.c` 的 `build_resolve_import`、`build_verify_imports_rec`、`anh_scan_private_file`、`build_fingerprint`、`build_native_file_cached`，并把上下文传入所有 `anl_anl_expand_file*` 调用点（第 4.5 节表）。
- 实现 `std/` 保留路径与模块 ID 守卫、显式路径权威性、符号链接/`..` 逃逸硬错误、未找到导入的 `IO [IMPORT]` 诊断、清单模式忽略 `ANLANG_INCLUDE_PATH`。
- 按第 4.4 节把 `manifest_path`、`manifest_sha256`、`manifest_roots`、`resolved_imports` 加入清单模式构建指纹，保持无清单指纹逐字节不变、`.anlcache` 格式与 `.anlinstcache` 格式/无路径约束不变。
- 保持 `anlangc deps` 输出不变；保持 `.anh` 模板段与泛型实例键不变。
- 同步文档与 agent 契约：更新 `docs/ANL_FORMAT.md` 导入说明、`docs/COMPILER.md` 接口/增量章节、`docs/DEBUGGING.md` 与相关文档；若新增命令/选项进入代理面，按 `AGENTS.md` 同步 `docs/`、技能文档、`scripts/check_sync.py` 期望与 README，但本阶段不新增 MCP 工具。
- 新增 `tests/manifest_resolve_smoke.py` 与 Makefile 目标 `manifest-resolve-test`：覆盖 0–4 搜索顺序、`include` 顺序、依赖名称排序、`std/` 不可遮蔽、`./`/`../` 权威性与缺失失败、越界/符号链接拒绝、模块 ID `std.*` 守卫、导入环、`.anh` 接口校验与解析错误传播、`.anlcache` 因清单内容/解析路径变化失效、无清单 `.anlcache` 指纹不变、`.anlinstcache` 无路径断言、`deps` 字面输出不变、清单下 clang 调用次数缓存命中。

验收命令：`make manifest-resolve-test`（通过时输出 `manifest resolve smoke ok`）。

实现状态：13(b) 已实现。实现中的澄清：

- 共享解析器与解析映射缓存位于 `src/text/anl_manifest.c`（`anl_resolve_import`、`anl_resolve_import_at`、`anl_resolution_map_*`）；展开、`.anh` 校验、私有泛型扫描、指纹与缓存共用 CLI 的单一 `anl_import_context`。
- `resolved_imports` 指纹行的命中根种类固定为 `absolute`（0a）、`relative`（0b）、`package`（1）、`include`（2）、`dependency`（3）或 `current`（4）；`manifest_roots` 对包根与 `include` 项使用空 name（`include` 在清单结构中只保留规范化路径），依赖使用依赖名。
- 13(b) 不新增 `--manifest` CLI 选项或 `anlangc manifest` 命令（属于 13(c)）；`docs/MODULES.md` 第 3/4 节的函数签名与缓存字段按上文实现。

### 6.3 阶段 13(c)：`--manifest` 覆盖、依赖列表与文档

范围：

- 在 CLI 全局选项解析中新增 `--manifest PATH` / `--manifest=PATH`（跳过自动发现，2.1 语义；重复出现退出码 2；`fmt` 等不解析导入的命令给出用法错误或明确忽略，按第 4.5 节表实现为用法错误退出码 2）。
- 新增 `anlangc manifest <file>`（不改变 `deps`）：输出固定键顺序 JSON，字段为 `manifest`（字符串或 `null`）、`root`、`package`、`version`、`includes`、`dependencies`（`name`/`path` 按名称排序，`path` 为规范化绝对路径）、`imports`（`from`/`spec`/`resolved`，按展开遍历顺序确定性排序）；无清单时各列表为空、`manifest` 为 `null` 且退出码 0。错误诊断与命令失败遵循 2.7。
- 更新 `anlangc --help`、`docs/COMPILER.md`、`docs/DEBUGGING.md`、`docs/AI_TOOLING.md`（若工具协议保持不变则仅记录 CLI 命令）与 `docs/MODULES.md` 状态；不实现 VS Code 或 MCP 的清单感知改造，只在第 7 节列明后续影响。
- 新增 `tests/manifest_cli_smoke.py` 与 Makefile 目标 `manifest-cli-test`，覆盖 `--manifest` 覆盖向上发现、缺失清单报 `IO`、重复选项退出码 2、`manifest` JSON 与 `deps` 输出兼容性。

验收命令：`make manifest-cli-test`（通过时输出 `manifest cli smoke ok`）。

实现状态：13(c) 已实现。实现中的澄清：

- 全局选项 `--manifest PATH` / `--manifest=PATH` 在命令分发前剥离，因此不影响 `build -o`、`run FILE -- args`、`anh --check` 与 `ffi-*` 的位置参数；重复出现、缺少值或空路径、以及 `fmt`/`--help`/`--version` 等不解析清单的命令均以退出码 2 失败。覆盖加载跳过向上发现，清单目标不存在、不可读或不是普通文件时输出文件字段为命令行 `PATH`、行列为 0 的 `IO [MANIFEST]` 诊断并以退出码 1 失败；畸形清单沿用 13(a) 的规范化清单路径与行列诊断。
- `anlangc manifest <file>` 在成功时输出单行紧凑 JSON，键顺序固定为 `manifest`、`root`、`package`、`version`、`includes`、`dependencies`、`imports`；`imports` 按展开阶段首次解析顺序（同一文件内保持源码顺序、跨文件为首次访问 DFS 顺序，按 `(from, spec)` 去重）列出规范化绝对路径。无清单时保持遗留相对路径与 `ANLANG_INCLUDE_PATH` 解析，`manifest`/`root`/`package`/`version` 为 `null`、列表按实际结果输出（无导入时为空数组）且退出码为 0；清单或导入解析失败时仅向标准错误输出诊断且不输出部分 JSON。
- 查询命令与展开阶段共用同一解析映射；`anlangc deps <file>` 输出形状与字面导入语义保持不变。`docs/AI_TOOLING.md` 仅新增 `manifest-cli-test` 测试条目，未修改 MCP 工具或 VS Code 扩展。

### 6.4 明确非目标

本设计及其三个阶段均**不**包含：

- 包注册表、包发布、下载器、依赖缓存目录或任何网络访问。
- 版本约束、版本求解、锁文件生成或兼容性矩阵；`version` 仅作为元数据字符串。
- Cargo 风格工作区、成员包、继承字段、传递依赖图或特性开关。
- 嵌套清单自动发现、依赖自身清单合并或依赖内相对导入的重新基准（依赖根只是搜索根）。
- 修改 `(import ...)` / 选择性导入语法、模块 ID 命名规则、stdlib 模块清单或 `docs/STDLIB.md` 的 64 个模块计数。
- 新增诊断枚举值；只复用 `include/anlangc/diag.h` 现有代码名称。
- 编译器读取或写入 `.anldep`、`.anlbind` 或其它构建描述文件，除非已有流程已这样做。

## 7. 风险与兼容性

### 7.1 兼容性

| 风险 | 影响 | 缓解 / 验证 |
|---|---|---|
| 无清单项目行为变化 | 现有项目可能因诊断、路径选择、缓存指纹变化回归 | 遗留模式保留两套旧语义并按原顺序合并为共享实现；无清单不追加指纹字段；现有 `make test`、`make consistency-test`、`make debug-test`、`make incremental-test`、`make generics-instcache-test`、`make deps-test` 必须全部通过 |
| 编辑器脚手架清单被严格解析拒绝 | 既有 `editors/vscode` 生成的 `name`/`entry`/`[build].out` 项目无法构建 | 2.4 明确接受这些兼容键并验证形状；`tests/manifest_smoke.py` 包含脚手架正例；未来编辑器若增加新键必须先更新清单 schema |
| `ANLANG_INCLUDE_PATH` 在清单模式被忽略 | 依赖环境变量的旧构建或 VS Code `includeDirs`/`libraryDirs` 在存在 `anlang.toml` 时失效 | 文档明确迁移到 `include`/`[dependencies]`；无清单项目完全不变；测试覆盖清单模式环境变量不参与解析 |
| 祖先目录存在无关 `anlang.toml` | 在用户主目录或测试临时目录祖先放清单会改变项目解析 | 自动向上查找是设计决定（2.1）；诊断输出根清单路径；新测试在隔离目录内创建清单并可用 13(c) `--manifest` 显式指定；文档提示根发现行为 |
| 搜索顺序使同名文件优先级变化 | 添加清单后包根/`include` 文件可能先于导入文件同目录文件命中 | 顺序在 3.2 固定并文档化；当前目录保留为最后回退；显式 `./`/`../` 具有权威性；迁移时移除重复文件 |
| 绝对导入路径与清单目录重复 | 代码可能继续依赖不可移植路径 | 保留兼容但写入解析指纹；文档推荐相对路径；清单内部禁止绝对路径 |
| 依赖路径允许 `..` | 依赖可指向包根外；审计面增大 | 仅清单显式声明的依赖路径允许；必须存在目录、参与重复检查与规范化；安全表明确声明 |
| 符号链接逃逸检查误伤仓库内符号链接 | 例如 `lib/std -> ../anlang/lib/std` | 以 `realpath` 判断真实目标是否仍在声明根内；包内指向包内的符号链接合法，包内指向包外的 `include` 必须改写成依赖路径 |

### 7.2 缓存风险

- 清单内容哈希包含注释与空白：清单仅格式改动也会使缓存重建一次。这是为避免复杂规范化器与潜在歧义的有意取舍。
- 每次命令都解析清单与导入并计算摘要：解析不读取导入文件正文（由展开读取），但会做 `realpath`/`open` 探测；成本与现有解析同阶，缓存命中仍需完成解析与 `.anh` 校验，和现有 `build_verify_interfaces` 在缓存检查之前的行为一致。
- `.anlcache` 指纹字段新增只发生在清单模式；不得改变无清单字段顺序或值。

### 7.3 VS Code 扩展与 MCP 面影响（仅列明，不在本设计实现）

- `editors/vscode/extension.js`：
  - `readProjectManifest`（约 568–598 行）只正则匹配单行 `key = "string"`，不理解 `[package]`、`include` 数组和 `[dependencies]` 内联表；后续需要解析同一 v1 子集或调用编译器 `anlangc manifest`。
  - `findProjectRoot` 只在至多 8 层祖先和 workspace 目录查找 `anlang.toml`，与编译器“向上到文件系统根”的规则需统一。
  - 导入解析（项目树缺失导入、Go to Definition、`findProjectRoot`/`projectConfig` 附近逻辑）目前只按相对路径与 `includeDirs`/`libraryDirs`（通过 `ANLANG_INCLUDE_PATH`）解析；需要读取 `include` 与依赖根或复用编译器解析结果。
  - `AnLang: New Project` 脚手架写入顶层 `name`、`entry`、`[build].out`；在编译器 v1 兼容规则下仍可用，后续可迁移为 `[package]` 并可选择写入 `include`。
  - 设置 `anlang.includeDirs`、`anlang.libraryDirs` 当前导出为 `ANLANG_INCLUDE_PATH`；存在 `anlang.toml` 时该环境变量被编译器忽略，需要在扩展侧提示或转换为清单配置，且 `editors/vscode/test/extension_smoke.js` 的环境断言需相应更新。
  - `docs/DEBUGGING.md` 与 `editors/vscode/README.md` 中的 `anlang.toml` 示例需要与 `[package]` 规范形态对齐（保持旧形状兼容说明）。
- `mcp/anlang_mcp.py`：
  - 工具 `anlang_deps`（约 110 行定义、285 行调用）调用 `anlangc deps`，输出继续为字面导入列表，不自动获得解析信息；如需解析结果应新增工具或调用 13(c) `anlangc manifest`。
  - 若后续新增 MCP 工具/资源或修改工具描述，按 `AGENTS.md` 同步更新 `docs/AI_TOOLING.md`、技能文档、`scripts/check_sync.py` 期望与 README；本设计不修改 MCP 工具数量或资源数量。
  - MCP 以子进程调用 `anlangc`，不自己解析清单；清单错误会以编译器诊断文本返回给调用方。

### 7.4 其它风险

- 清单解析器自研子集需要与 TOML 语法保持明确边界：错误信息必须指出不支持的语法并给出行列，避免静默误解析；测试覆盖每个不支持形状。
- 依赖名排序使用 ASCII 字节序，避免 locale 依赖；实现不得使用本地化排序。
- 规范化路径与 DWARF 文件来源：展开后 token 来源记录规范化路径还是原始路径需要在 13(b) 固定为规范化路径（与 `.anh` 查找/缓存一致），并验证 `tests/debug_import_smoke.py` 与泛型 DWARF 测试仍按原始文件名映射断点。

## 8. 参考

- [编译器设计](COMPILER.md)：分层、诊断、增量缓存与 `.anh` 模块接口契约。
- [`.anl` 源语言格式](ANL_FORMAT.md)：`(import ...)`、选择性导入、可见性与模块 ID。
- [标准库文档](STDLIB.md)：stdlib 模块与 `std.anio` vendored 适配层规则。
- [标准库设计原则](STDLIB_DESIGN.md)：模块划分与兼容原则。
- [泛型、模板与单态化设计](GENERICS.md)：`.anh` 模板段、跨模块泛型与 `.anlinstcache` 实例键。
- [原始指针与原始内存设计](RAW_MEMORY.md)：设计文档结构与安全边界术语。
- [可变 String 与每字符串内存回收设计](MUTABLE_STRING.md)：设计文档阶段拆分与验收命令写法。
- [调试（Debug 构建与 DWARF 调试信息）](DEBUGGING.md)：跨文件行号映射与编辑器 `anlang.toml` 行为。
- [`.anldep` 绑定清单格式](ANLDEP_FORMAT.md)：现有清单类文件的格式边界。
- [AI 工具接口](AI_TOOLING.md)：MCP 工具与资源同步约束。
- [C 互操作与动态库](C_FFI.md)：FFI 命令与产物路径约定。
- [Core IR 与验证规则](CORE_IR.md)、[验证器设计](VALIDATOR.md)、[LLVM 后端设计](LLVM_BACKEND.md)、[字符串与运行时内存策略](MEMORY.md)：编译器流水线与运行时背景。
