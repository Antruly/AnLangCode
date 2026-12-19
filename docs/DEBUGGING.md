# 调试（Debug 构建与 DWARF 调试信息）

`anlangc build --debug`（等价 `-O0` 或 `-g`）会生成带 DWARF 行号表和变量信息的原生二进制：

- 编译器后端为每个有函数体的函数生成 `DISubprogram`，为指令生成指向 `.anl` 源码行/列的 `DILocation`；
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
- 结构体、数组、枚举等聚合类型目前仅以等宽的整数基础类型回退展示，**不支持**展开字段或索引元素；`slice`/`string` 仅显示其指针字，不显示长度或内容。表达式求值、DAP/VS Code 调试器适配不在当前范围内。
- 行号映射来自 AnLang→Core 的行映射表：不含 `import` 的文件可精确映射到原始 `.anl` 文件；含 `import` 的文件会被展开重排，部分行可能回退到函数起始行，但不会影响编译与运行。
- 后端内建的运行时辅助函数（如字符串拼接、IO 辅助）不附带源码行号。
