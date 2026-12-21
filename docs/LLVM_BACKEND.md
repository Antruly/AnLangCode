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
| `(own T)`、`(shared T)`、`(ref ...)`、`(ref-mut ...)`、`(ptr T)`、`(ptr-mut T)`、指针 | opaque `ptr`（宽度与对齐由目标数据布局决定） |
| `(slice ...)` | `{ ptr, i64 }` |
| `(result T)` | `{ i1, T }` |
| `u8x16` | `<16 x i8>` |
| `u8x32` | `<32 x i8>`（`--cpu x86-64-v3|native` 下使用 `ymm`） |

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
- 终结指令 `br`、`switch`、`return`、`abort`；
- `simd.*`（`u8x16`/`u8x32`：`splat_u8(_32)`、`load_str16/32`、`load_str16/32_unchecked`、`eq/lt/gt/and/or/xor/not/movemask/extract`、`shr_u8/shl_u8`、`sub_u8/add_u8`）与 `simd.shuffle_u8`；`vec.copy_within_u32`/`vec.fill_u32`/`vec.get_u32_unchecked`/`vec.set_u32_unchecked`/`vec.append_u32_unchecked`/`vec.append_u32_4_unchecked`/`vec.append_u32_5_unchecked`/`vec.data_addr_u32`；`str.load_u32_le_unchecked`/`str.load_u64_le_unchecked`/`str.load_u16_le_unchecked`/`str.byte_at_unchecked`/`str.slice_unchecked`/`str.count_digits8_unchecked`/`str.parse_digits8_unchecked`；`bytes.get_u8/set_u8/copy_within/copy_within_unchecked/slice_to_string/slice_to_string_unchecked/as_string/truncate/reserve/set_len/capacity/data_addr/xor_pattern/xor_pattern_unchecked/copy_from_str/copy_from_str_unchecked/load_u64_le/store_u64_le/load_u64_le_unchecked/store_u64_le_unchecked/load_u32_le/store_u32_le/new_from_raw/append_raw/copy_to_raw`；
- 原始指针与 `repr(C)` 布局：`ptr.addr`/`ptr.load`/`ptr.store`/`ptr.offset`/`ptr.to_u64`/`ptr.from_u64`/`ptr.null`/`ptr.is_null`/`ptr.eq`（见第 3.1 节）；
- 内部字符串/缓冲区运行时：`@anl_alloc_or_abort` 与 `@anl_str_free_tracked` 用 `@anl_str_lock`（`atomicrmw xchg`/原子 store 自旋锁）保护 `@anl_str_head`、`@anl_bytes_live_head` 和 `@anl_str_pin_freelist` 的链表操作，`malloc`/`free` 在锁外执行；`anl_str_cleanup()` 在锁内摘链后释放，支持 `std.thread` 与 C ABI 多线程并发分配（见 [MEMORY.md](MEMORY.md)）。

## 3.1 原始指针与 `repr(C)` 布局

完整规范见 [RAW_MEMORY.md](RAW_MEMORY.md) 第 7.2、8 节；本节列出后端实现约束。

- 类型：Core `(ptr T)` / `(ptr-mut T)` 都降级为 opaque `ptr`；指针宽度和 ABI 对齐来自目标数据布局（当前 x86-64 为 8 字节）。
- `ptr.addr`：对被取地址的局部/参数在预扫描中强制保留 `alloca` 槽，不得 SSA 提升；字段地址使用 `getelementptr inbounds %struct.NAME, ptr %slot, i32 0, i32 FIELD_INDEX`，固定数组下标同理使用静态合法下标，普通局部取地址直接取槽地址。
- `ptr.load` / `ptr.store`：发射 `load T, ptr %p, align ALIGN(T)` 与 `store T %v, ptr %p, align ALIGN(T)`，`align` 等于目标 ABI 计算出的 `alignof(T)`；`bool` 在原始内存占 1 字节且只允许 0/1（store 发射 `zext i1 to i8`，load 发射 `load i8` 后规范化，不直接 `load i1`），整数和浮点按目标大小/对齐直接读写，指针按 `ptr` 读写。
- `ptr.offset`：发射 `getelementptr i8, ptr %p, i64 %off`，**不加 `inbounds`**，避免越界偏移成为优化器 UB；生成的 IR 中不得出现 `getelementptr inbounds i8`。
- `ptr.to_u64` / `ptr.from_u64`：分别发射 `ptrtoint ptr %p to i64` 与 `inttoptr i64 %n to ptr`；`ptr.null` 使用 `null`，`ptr.is_null`/`ptr.eq` 使用 `icmp eq ptr ..., null` / `icmp eq ptr %a, %b`，不通过整数往返实现判空与比较。
- `repr(C)` 结构体按目标 ABI 算法发射 LLVM 结构体（字段顺序、填充与尾部填充由目标数据布局给出）；`(repr c packed)` 发射 LLVM packed 结构体 `<{ ... }>`，字段访问使用 `align 1`（例如 packed `u32` 字段为 `load i32, ptr ..., align 1`），绝不对 packed 字段假设自然对齐。后端校验 LLVM 目标数据布局与 ABI 描述一致，不一致拒绝编译。
- UB/poison 策略：原始操作本身是 UB 边界，后端不得对原始指针载荷或 `ptr.load` 结果添加 `freeze` 来掩盖 poison，也不得为原始指针加 `nonnull`、`dereferenceable`、强于自然对齐的 `align`、`noalias` 或 TBAA `!tbaa`/`!noalias` 元数据；`ptr.offset` 地址不得被 `freeze`。正例不依赖未初始化字节、填充字节或越界 GEP。
- `inttoptr`/`ptrtoint` 仅用于 `ptr.from_u64`/`ptr.to_u64` 的降级（其他内部 helper 的句柄转换不属于用户原始指针表面）；外部调用按 `ptr` 参数传递，与 `.anlbind` C 指针 ABI 一致。

## 3.2 FFI 和动态库

- 带绑定环境时使用 `anlangc ffi-emit-llvm <abi> <binding.anlbind> <file> [out.ll]`；
- `lib.open`/`lib.symbol`/`lib.close` 降级为 `dlopen`/`dlsym`/`dlclose`，库名和符号名作为私有常量字符串发射；
- `call.extern` 直接调用链接期外部符号，并生成 `declare`；`call.fnptr` 按绑定中的函数签名通过函数指针间接调用；
- `ffi.make`/`ffi.get` 将绑定结构体映射为 LLVM 聚合类型并用 `insertvalue`/`extractvalue` 实现；
- `extern.global.get/set` 生成外部全局变量声明并读写；
- 链接原生程序时需要提供 `dlopen`/`dlsym`/`dlclose` 所在库（glibc 通常已包含，旧系统加 `-ldl`）。

## 4. 当前限制

- 动态区域、`own.*`/`shared.*`、`reborrow.*`、`check.cond` 已支持降级；`region.close` 释放区域中所有分配，`own.drop`/`own.take` 释放对象，`shared` 使用引用计数；复杂的别名跟踪仍由验证器静态保证；
- 后端以文本 IR 为目标，不直接链接 LLVM 库；通过 `clang -O2` 编译原生程序；
- `simd.shuffle_u8` 的 intrinsic 需要目标特性：`--cpu x86-64-v2` 在 16 字节上使用 `@llvm.x86.ssse3.pshuf.b.128`，`--cpu x86-64-v3|native` 在 16/32 字节上使用 `pshuf.b.128`/`@llvm.x86.avx2.pshuf.b`（native 假设宿主支持 AVX2）；`--cpu baseline`（默认）以及 `x86-64-v2` 的 32 字节路径改发等价标量/双 128 位 IR helper，保证无需 SSSE3/AVX2 也能正确编译运行；
- `simd.load_str16/32` 在偏移完整落在串内时使用 `load <N x i8>, align 1`，否则逐字节标量拼装并补 0；`simd.load_str16/32_unchecked` 直接发射一条 `getelementptr` + `load <N x i8>, align 1`，不做范围检查或补零（调用者负责保证偏移合法，x86 上为 `movdqu`/`vmovdqu`）；`simd.shr_u8`/`simd.shl_u8` 把 `u32` 移位量广播为 `<N x i8>`，在 `n >= 8` 时选择零向量，否则生成 `lshr`/`shl <N x i8>`（x86 字节移位由 clang 降为 16 位移位加掩码）；`simd.sub_u8`/`simd.add_u8` 把 `u32` 截断为 `i8` 后 splat 为 `<N x i8>` 并生成 `sub/add <N x i8>`（`--cpu native`/AVX2 为单条 `vpsubb`/`vpaddb`；baseline 由 clang 合法化为 SSE2/标量），与 `simd.gt` 组合可两指令完成 `(v-0x20)>0x5E` 掩码；`str.count_digits8_unchecked` 内联发射单条 64 位 `align 1` load + SWAR 字节范围掩码 + `llvm.cttz.i64`/`lshr 3`，`str.parse_digits8_unchecked` 在 `len-off>=8` 时内联发射单条 64 位 load + 按 `count` 左移对齐 + 三段甜点乘数打包（无除法和 helper 调用），否则在同一函数内走无调用的标量循环；`vec.data_addr_u32`/`bytes.data_addr` 对无效句柄（`<=0`）分支返回 0，否则 `inttoptr` 后仅发射一次句柄头数据指针 `load ptr, ptr` 再 `ptrtoint`；`vec.copy_within_u32` 与 `bytes.copy_within` 降级为对 `@llvm.memmove.p0.p0.i64` 的调用；`bytes.xor_pattern`/`bytes.xor_pattern_unchecked` 的 helper 为 `alwaysinline`，在图案长度为 1/4/16 时通过 splat/`shufflevector` 预展开一次 32 字节重复图案，并以 128 字节 4 路独立 `<32 x i8>` load/xor/store 热循环加 32 字节循环与标量尾部处理（`--cpu native` 为 4 个独立 `ymm` 的 `vpxor`/`vxorps` 与 `vmovups` 128 字节展开，`--cpu baseline` 拆成 SSE2 16 字节操作），其余长度退化为标量循环；unchecked 版本仅做无效句柄检查、跳过范围检查；`bytes.set_len` 在容量内设置长度并对增长部分用 `@llvm.memset` 填 0；`bytes.copy_from_str` 调用 `@llvm.memmove.p0.p0.i64`；`bytes.load_u64_le`/`store_u64_le` 与 `load_u32_le`/`store_u32_le` 使用 `align 1` 小端 load/store；`bytes.*` 其余原语由内部 LLVM IR helper 实现并与解释器保持相同的越界/无效句柄语义；`bytes.new_from_raw` 在检查长度上界与 null 后直接用 `malloc` 创建句柄并拷贝数据（分配失败返回 0），`bytes.append_raw` 校验句柄/指针后复用 `anl_bytes_append_str` 的扩容路径，`bytes.copy_to_raw` 校验范围后调用 `@llvm.memmove.p0.p0.i64` 写回 C 缓冲区；无检查热路径原语直接内联发射 IR（不调用带检查 helper）：`str.load_u64_le_unchecked`/`load_u32_le_unchecked`/`load_u16_le_unchecked`/`byte_at_unchecked` 生成 `getelementptr` + 单条 `align 1` load（无 `icmp`/分支/helper），`str.slice_unchecked` 生成指针偏移与长度减法；`bytes.load_u64_le_unchecked`/`store_u64_le_unchecked` 生成 `inttoptr` + 数据指针 load + `align 1` load/store，无任何检查分支；`bytes.copy_within_unchecked`/`copy_from_str_unchecked` 在无效句柄检查后直接调用 `@llvm.memmove.p0.p0.i64`；`vec.get/set/append_u32_*_unchecked` 跳过下标/容量检查直接指针运算与 load/store，`append_u32_4_unchecked`/`append_u32_5_unchecked` 用两条小端 i64 store 打包前 4 个 u32（5 元素版再加一条 i32 store）并更新 len；`bytes.slice_to_string_unchecked` 直接构造缓冲内部视图；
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

`build`/`native-run` 默认在 `PATH` 中查找 `clang`，也可以用环境变量 `ANLANG_CLANG` 指定编译器路径。`build --dry-run`（或 `--dry-run` 置于任意位置）只把将要执行的外部命令按 `dry-run: <shell-quoted argv>` 打印到 stdout，不生成产物也不会命中/写入 `.anlcache`；`native-run --target windows` 在非 Windows 主机上以退出码 2 拒绝执行。

## 6. 目标 CPU 配置（`--cpu`）

`anlangc build <file> -o out --cpu PROFILE` 选择目标 CPU 配置，可选值：

- `baseline`（默认）：不向 clang 传 `-march`，生成通用 x86-64 代码；`u8x32` 由 clang 合法拆成 128 位操作，`simd.shuffle_u8` 使用标量 IR helper。
- `x86-64-v2`：传 `-march=x86-64-v2`（SSE4.2/SSSE3）；16 字节 `simd.shuffle_u8` 使用 `pshufb`，32 字节由两个 128 位 `pshufb` 组成。
- `x86-64-v3`：传 `-march=x86-64-v3`（AVX2）；`<32 x i8>` 使用 `ymm`，`simd.shuffle_u8` 使用 `vpshufb`。
- `native`：传 `-march=native`；后端按宿主具备 AVX2 发射 AVX2 intrinsic（在支持 AVX2 的机器上可验证 `vpcmpeqb`/`vpmovmskb`/`vpshufb` 的 `ymm` 指令）。

`emit-llvm` 也接受 `--cpu` 以选择对应的 IR 降级；`run`/`check` 接受 `--cpu` 但解释器语义不受影响。`--cpu` 的值写入 `.anlcache` 指纹，切换配置会触发重新编译。`anlangc --help` 列出该选项。


## 7. 目标平台（`--target`）

`emit-llvm`、`build`、`native-run`、`anlo` 与 `ffi-emit-llvm` 接受 `--target TARGET` / `--target=TARGET`（也读取环境变量 `ANLANG_TARGET`，命令行优先），可选值：

- `host`：编译主机平台（默认；Linux 为 `x86_64-pc-linux-gnu`，Windows `_WIN32` 主机为 `x86_64-pc-windows-gnu`）；
- `linux` / `x86_64-pc-linux-gnu`：Linux x86-64 ELF 目标，头部保持历史输出 `; anlang LLVM IR v1\ntarget triple = "x86_64-pc-linux-gnu"\n\n`（逐字节不变，无 datalayout 行）；
- `windows` / `windows-gnu` / `x86_64-pc-windows-gnu` / `x86_64-w64-windows-gnu`：Windows x86-64 GNU/COFF 目标，头部发射
  `target datalayout = "e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"` 与
  `target triple = "x86_64-pc-windows-gnu"`，其余 IR 主体与 Linux 目标相同（Windows 专属 helper 只改变 `time`/`process` 等平台调用约定）。

Windows 目标的驱动流程：`clang --target=x86_64-pc-windows-gnu -c -x ir module.ll -o module.o` 生成 COFF 对象，再调用 MinGW gcc（`ANLANG_MINGW_GCC`；Linux 交叉主机默认探测 `x86_64-w64-mingw32-gcc` 系列前缀，Windows 主机默认 `gcc`）链接：

```sh
x86_64-w64-mingw32-gcc -static -o app.exe module.o build-win/libanlangrt.a \
  -lws2_32 -ladvapi32 -lz -lm -lpthread
```

运行时归档优先使用 `ANLANG_RUNTIME_ARCHIVE`，其次可执行文件同目录 `libanlangrt.a`（Windows 主机），Linux 交叉时使用 `build-win/libanlangrt.a`；Windows 运行时归档在 `Makefile.win` 中包含 `runtime/anl_win32_libc.c`（`stdout`/`stderr`/`stdin`、`dprintf`、`getline`、`memmem`、`__errno_location`、`setenv`/`unsetenv`、`dlopen` 系列 shim），`clock_gettime`/`nanosleep` 由 winpthreads 提供。`--target windows` 也用于 `emit-llvm` 与 `anlo`（输出 COFF `.anlo` 对象），`--shared` 输出 PE32+ DLL（默认 `lib<stem>.dll`）。Linux 目标参数与输出路径保持原样；目标 triple 写入 `.anlcache` 指纹。`make win-native-test` 运行 `tests/win_native_smoke.py` 检查 Linux IR fixture、Windows IR 头部、dry-run argv 构造、clang COFF 编译以及（工具链存在时）真实 PE 构建与 Wine 执行。
