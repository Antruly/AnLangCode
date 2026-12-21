# 调试（Debug 构建与 DWARF 调试信息）

`anlangc build --debug`（等价 `-O0` 或 `-g`）会生成带 DWARF 行号表和变量信息的原生二进制：

- 编译器后端为每个有函数体的函数生成 `DISubprogram`，为指令生成指向 `.anl` 源码行/列的 `DILocation`；泛型实例（`anl_mono_*`）的 `DW_AT_name` 使用可读规范化展示名（如 `example.generics_interface_lib.id<u64>`），实际实例符号保留在 `DW_AT_linkage_name`（LLVM `linkageName:`），实例语句行号回溯到模板源文件与行；
- 为每个函数参数和用户局部变量生成 `DILocalVariable` 与 `DIBasicType`/`DIDerivedType` 类型元数据：
  - 位于栈槽（alloca）的变量使用 `llvm.dbg.declare` 声明；
  - 标量 SSA 提升变量在入口、赋值以及 phi 处使用 `llvm.dbg.value` 更新当前值；
- 原生编译阶段调用 `clang -O0 -g -x ir`，保留完整调试信息（DWARF 5）；
- 默认的 Release 构建（`--release` 或 `-O2`）以及 `anlangc emit-llvm` 不会生成任何 `!dbg`/DI 元数据，二进制中也没有 `.debug_*` 段。

## 用法

```sh
./build/anlangc build tests/cases/debug_demo.anl -o build/debug/debug_demo --debug
readelf --debug-dump=decodedline build/debug/debug_demo
readelf --debug-dump=info build/debug/debug_demo | grep -E "DW_TAG_compile_unit|DW_AT_name|DW_TAG_subprogram"
gdb -q build/debug/debug_demo
(gdb) break debug_demo.anl:18
(gdb) run
(gdb) bt
(gdb) info args
(gdb) info locals
(gdb) print i
(gdb) next
(gdb) print acc
```

gdb 可直接按 `.anl` 源文件名和行号下断点：

```sh
gdb -q -batch -ex "break debug_demo.anl:18" -ex run -ex "info line *\$pc" \
    -ex continue -ex "info line *\$pc" -ex quit build/debug/debug_demo

# 查看 main 的局部变量，以及 add2 的参数和局部变量
gdb -q -batch -ex "break debug_demo.anl:18" -ex run \
    -ex "info locals" -ex "print i" -ex "print acc" -ex quit build/debug/debug_demo
gdb -q -batch -ex "break debug_demo.anl:8" -ex run \
    -ex "info args" -ex "print a" -ex "print b" -ex "print s" \
    -ex "ptype a" -ex quit build/debug/debug_demo
```

## 当前范围与限制

- 支持 `info args`、`info locals`、`print <变量>`、`ptype <变量>`，单步后 SSA 变量值会更新。
- 类型支持：`i8`/`i16`/`i32`/`i64`/`u8`/`u16`/`u32`/`u64` 映射为有符号/无符号基础类型，`bool` 为布尔类型，`f32`/`f64` 为浮点类型；指针/`ref`/`own`/`shared`/`slice`/`string` 以 64 位指针类型展示。
- 结构体、数组、枚举等聚合类型目前仅以等宽的整数基础类型回退展示，**不支持**展开字段或索引元素；`slice`/`string` 仅显示其指针字，不显示长度或内容。表达式求值（Watch/悬停/REPL）通过 gdb `-data-evaluate-expression` 提供；DAP/VS Code 调试器适配已接入（见下节“VS Code 调试入口”，`node editors/vscode/test/dap_smoke.js` 覆盖），但仅支持 debug 构建，且不支持修改变量（`supportsSetVariable: false`）或数据断点（`supportsDataBreakpoints: false`）等扩展能力。
- 行号映射来自 AnLang→Core 的行映射表与展开阶段的 token 级来源映射：含 `import` 的工程会按每个 token 映射回它所属的原始 `.anl` 文件与原始行/列（每个函数的 `DISubprogram` 与局部变量指向对应源文件的 `DIFile`），因此 `main.anl` 与导入的 `util.anl` 都能按原始行号下断点；泛型实例同样按模板源文件与模板语句行号映射（同文件与跨模块导入模板、带 `.anh` 接口校验的构建均适用），实例符号仍可通过 `info functions anl_mono_` 或链接名断点解析。存在 `anlang.toml` 的清单模式下，导入文件来源记录共享解析器返回的 `realpath` 规范化路径，与 `.anh` 查找和构建指纹一致；无清单模式沿用原始路径字节。
- 后端内建的运行时辅助函数（如字符串拼接、IO 辅助）不附带源码行号。

## VS Code 调试入口

VS Code 插件（`editors/vscode`）已接入基于 gdb/MI 的 DAP 调试适配器，提供 `anlang` 调试器类型与 `anlang` 行断点：

- **F5 / 编辑器标题按钮**：在 `.anl` 文件上直接按 F5，或运行命令 `AnLang: 调试当前文件（Debug 构建）` / `anlang.debugRun`。插件会先用 `anlangc build <file> -o <root>/build/debug/<stem> --debug` 构建，再启动 VS Code 调试面板。活动文件没有 `(fn main ...)`、不在项目内或焦点不在 `.anl` 编辑器时，会自动回退到 `anlang.toml` 的 `entry`（默认 `src/main.anl`）并在输出通道/通知中提示；未提供 `launch.json` 时调试配置提供器默认指向 `${workspaceFolder}/<entry>`。
- **launch.json**：`type: "anlang"`、`request: "launch"`、`program` 可填 `.anl` 源文件（自动 `--debug` 构建）或已构建的 debug 二进制（`${file}`、`${workspaceFolder}` 均可）。
- **调试面板**：支持行断点、Variables（局部变量与参数）、Watch、单步（Step Over/Into/Out）、Continue/Pause。
- **内存查看**：调试会话激活时运行 `AnLang: 查看内存（调试会话）`（`anlang.inspectMemory`），输入地址或 gdb 表达式（默认 `$sp`）与字节数（1–256，默认 64），在侧边面板以 16 字节/行显示十六进制、地址与 ASCII 列，可点击 Refresh 重新读取。
- **仅 Debug 构建可调试**：Release 构建没有 DWARF 信息，解析配置时会检查 `.debug_line` 段并以 `Release build is not debuggable ... --debug` 拒绝启动；请使用 `--debug` 重新构建。
