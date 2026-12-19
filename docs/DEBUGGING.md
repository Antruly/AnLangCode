# 调试（Debug 构建与 DWARF 行号表）

`anlangc build --debug`（等价 `-O0` 或 `-g`）会生成带 DWARF 行号表的原生二进制：

- 编译器后端为每个有函数体的函数生成 `DISubprogram`，为指令生成指向 `.anl` 源码行/列的 `DILocation`；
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
```

gdb 可直接按 `.anl` 源文件名和行号下断点：

```sh
gdb -q -batch -ex "break debug_demo.anl:18" -ex run -ex "info line *\$pc" \
    -ex continue -ex "info line *\$pc" -ex quit build/debug/debug_demo
```

## 当前范围与限制

- 目前只生成**行号表**（编译单元、子程序、源码行列映射），没有局部变量/参数/表达式求值等变量级调试信息（`info locals` 等不可用）。
- 行号映射来自 AnLang→Core 的行映射表：不含 `import` 的文件可精确映射到原始 `.anl` 文件；含 `import` 的文件会被展开重排，部分行可能回退到函数起始行，但不会影响编译与运行。
- 后端内建的运行时辅助函数（如字符串拼接、IO 辅助）不附带源码行号。
