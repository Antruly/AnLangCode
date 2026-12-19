# LLVM 后端 v0.1

- 状态：工作草案 0.1
- 实现：`include/anlangc/backend.h`、`src/backend/llvm.c`
- CLI：`anlangc emit-llvm <file.anl|.anlir> [out.ll]`

## 1. 管线

```
.anl / .anlir -> parse -> check -> validate -> anl_llvm_emit -> textual LLVM IR
```

后端只接受已通过解析、类型检查和验证的 Core 模块；生成标准文本 LLVM IR，可由 `clang`、`llc` 或 LLVM C API 继续优化、汇编和链接。

## 2. 类型映射

| Core 类型 | LLVM 类型 |
|---|---|
| `bool` | `i1` |
| `unit` | `i8`（值表示，便于统一局部槽与调用） |
| `i8/u8` … `i64/u64` | `i8` … `i64` |
| `f32/f64` | `float/double` |
| 命名结构体 | `%struct.NAME` |
| `(array T N)` | `[N x T]` |
| `(own T)`、`(shared T)`、`(ref ...)`、`(ref-mut ...)`、指针 | `ptr` |
| `(slice ...)` | `{ ptr, i64 }` |
| `(result T)` | `{ i1, T }` |

参数和 Core 局部变量默认在入口块分配 `alloca` 槽；对于**未取地址的标量局部变量**，后端直接在 SSA 中维护当前值并在多前驱基本块开头发射 `phi`，不再生成 alloca/load/store。被借用、切片、字段/索引/变体投影引用的局部仍保留内存槽。Core 临时值映射为 LLVM SSA 值（常量临时值直接内联）。

## 3. 已支持指令

- 常量、`copy`/`move`、`store`、`drop`；
- `arith`（`wrap`、`checked`、`sat` 的常见整数运算）、`shift`、`bit`、`unary neg/bitnot/fneg`、`float`；
- `cmp`、`select`、`cast`（整数/浮点宽度和符号转换，`checked` 返回结果结构）；
- `make.struct`、字段位置 `(field ...)`、`make.array`、位置 `(index ...)`、`(deref ...)`；
- `call` 本地函数、`result.is-ok`/`take-ok`/`take-err`；
- `borrow.shared`/`borrow.mut`、`reborrow.shared`/`mut`、`loan.end`、`slice.from.shared`/`mut`、`slice.len`、`index.checked`/`proven`；
- `own.new`/`own.take`/`own.drop`、`shared.new`/`shared.clone`/`shared.drop`/`shared.borrow`（共享引用计数，payload 前 8 字节为计数）；
- `region.open`/`region.alloc`/`region.close`、`check.cond`（失败路径 abort）；
- `call.extern`、`call.fnptr`、`lib.open`、`lib.symbol`、`lib.close`、`extern.global.get/set`、`ffi.make`、`ffi.get`、`export.fnptr`；
- 终结指令 `br`、`switch`、`return`、`abort`。

## 3.1 FFI 和动态库

- 带绑定环境时使用 `anlangc ffi-emit-llvm <abi> <binding.uvb> <file> [out.ll]`；
- `lib.open`/`lib.symbol`/`lib.close` 降级为 `dlopen`/`dlsym`/`dlclose`，库名和符号名作为私有常量字符串发射；
- `call.extern` 直接调用链接期外部符号，并生成 `declare`；`call.fnptr` 按绑定中的函数签名通过函数指针间接调用；
- `ffi.make`/`ffi.get` 将绑定结构体映射为 LLVM 聚合类型并用 `insertvalue`/`extractvalue` 实现；
- `extern.global.get/set` 生成外部全局变量声明并读写；
- 链接原生程序时需要提供 `dlopen`/`dlsym`/`dlclose` 所在库（glibc 通常已包含，旧系统加 `-ldl`）。

## 4. 当前限制

- 动态区域、`own.*`/`shared.*`、`reborrow.*`、`check.cond` 已支持降级；`region.close` 释放区域中所有分配，`own.drop`/`own.take` 释放对象，`shared` 使用引用计数；复杂的别名跟踪仍由验证器静态保证；
- 后端以文本 IR 为目标，不直接链接 LLVM 库；通过 `clang -O2` 编译原生程序；
- 结果值中错误负载被省略，仅保留 `(ok, payload)` 结构；
- 不适合把返回 `unit` 的函数按 C ABI 导出。

## 5. 使用

```sh
anlangc emit-llvm tests/cases/hello.anl hello.ll
clang hello.ll -o hello

# 集成命令：生成 IR 并调用 clang 编译
anlangc build examples/hello/hello.anl -o hello
./hello

# 一步编译并运行（临时可执行文件）
anlangc native-run examples/hello/hello.anl
```

`build`/`native-run` 默认在 `PATH` 中查找 `clang`，也可以用环境变量 `ANLANG_CLANG` 指定编译器路径。
