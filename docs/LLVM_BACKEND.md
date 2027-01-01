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
| `(fn ...)` | `ptr`（函数值，见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)） |
| `(closure ...)`、`(capture-env ...)` | `ptr`（捕获闭包为堆环境对象指针；无捕获闭包规范化为 `(fn ...)`；内部环境参数同为 `ptr`） |

参数和 Core 局部变量默认在入口块分配 `alloca` 槽；对于**未取地址的标量局部变量**，后端直接在 SSA 中维护当前值并在多前驱基本块开头发射 `phi`，不再生成 alloca/load/store。被借用、切片、字段/索引/变体投影引用的局部仍保留内存槽。Core 临时值映射为 LLVM SSA 值（常量临时值直接内联）。

## 3. 已支持指令

- 常量、`copy`/`move`、`store`、`drop`（对 `own`/`shared`/结构体/固定数组/枚举/`result` 递归释放，`move` 后清零被移出的可释放位置，见第 3.3 节）；
- `arith`（`wrap`、`checked`、`sat` 的常见整数运算与 `proven` 的确定性 overflow/除零守卫；`mul.sat`、`div.checked`/`rem.checked`、checked cast 溢出/NaN 与移位计数边界按定义饱和、返回错误结果或安全降级，避免发射 LLVM poison）、`shift`（`proven` 发射范围守卫）、`bit`、`unary neg`（`proven` 发射 `MIN` 守卫）/`bitnot`/`fneg`、`float`；
- `cmp`、`select`、`cast`（整数/浮点宽度和符号转换，`checked` 返回结果结构）；
- `make.struct`、字段位置 `(field ...)`、`make.array`、位置 `(index ...)`、`(deref ...)`、枚举变体位置 `(variant ...)` 与 `(result.ok-place ...)`；
- `call` 本地函数与单态实例、`(fnref F)`/`(fnref (inst ...))` 取函数地址与 `call.indirect` 间接调用（被取地址函数抑制 `alwaysinline`，`(fn ...)` 映射为 `ptr`）；`result.is-ok`/`take-ok`/`take-err`（`result.is-ok` 接受临时值或位置操作数）；
- S1/S2 闭包指令：`capture.env` 用 `@anl_obj_alloc_align(size, align)` 分配确定性环境（8 字节代码指针头 + 按捕获声明顺序自然对齐的 Copy/move 槽）并按序 `store` 捕获值；`capture.get` 从环境 `getelementptr i8` 后 `load` 槽类型，对 `(move T)` 槽在移出后写入 `zeroinitializer`；`capture.set` 先对拥有槽调用对应 drop helper 释放旧值再 `store` 新值；`closure.make` 把 lift 函数地址写入环境头并返回环境 `ptr`；`call.closure` 从环境头加载代码指针，以环境 `ptr` 作为隐藏首参并附带显式实参发射精确签名调用（返回 `unit` 沿用 `i8`）；`closure.drop` 按捕获声明逆序对 move 槽发射 drop helper（必要时）后调用 `@anl_obj_free` 释放环境；闭包类型 drop helper 空值检查后逆序释放 move 槽再释放环境，支持结构体/数组等聚合递归 drop。lift 函数以 `anl_closure_*` 内部符号发射普通隐藏环境首参函数；环境/闭合值不附加缺少证明的 `noalias`/`nonnull`/`dereferenceable` 属性；S3b-b 跨同步函数传递 `(borrow-mut ...)` 闭包复用现有 `ptr` 形参与隐藏环境参数布局，不新增运行期字段或属性，两次 `emit-llvm` 输出逐字节确定；S3b-c 闭包 lift 体内 `with-borrow`/`with-borrow-mut` 重借降低为 Core `reborrow.shared`/`reborrow.mut`（裸 `ptr`，无运行期贷款操作）与 `loan.end`（无代码），S3b-d 外层闭包 `(move f)` 嵌套捕获 borrow-mut 闭包复用 move 槽 `ptr` 与递归 `anl_drop_*`/闭包 drop helper 释放内层环境与隐藏环境参数布局，S3b-e 本地结构体/枚举/固定数组聚合存储 borrow-mut 闭包同样复用既有闭包环境 `ptr` 槽、递归 `anl_drop_*`/闭包 drop helper（`(drop h)`/自动 drop 释放闭包环境）与字段/数组/枚举投影访问，S3b-f 内层嵌套可变借用捕获的 `(capture.env (borrow-mut r (deref %ref)))` 复用 `(deref %TEMP)` 位置降级读取 `%ref` 中保存的源位置裸 `ptr` 并写入内层环境指针槽（不复制值、不新增运行期字段/描述符/ABI 或 alias 属性、无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令）；不新增运行期字段/描述符/ABI 变化或 alias 属性，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令；S3b-g 外层闭包 move 捕获含 borrow-mut 闭包的聚合复用既有递归闭包环境/聚合 drop helper 与隐藏环境参数（外层 lift 体经既有字段路径调用内层闭包，外层 `closure.drop`/消费递归释放聚合与内层环境），不新增运行期字段/描述符/ABI 变化或 alias 属性，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令；S3b-h `(own T)`/`(shared T)` 句柄载荷借用捕获的 `(capture.env (borrow r $h))`/`(borrow-mut r $h)` 从句柄局部 alloca `load ptr` 取得载荷单元格指针并写入环境指针槽（槽类型为载荷 `T`，lift 以 `(ref r T)`/`(ref-mut r T)` 读写该载荷；`(deref %h)` 句柄临时量复用既有位置降级），不新增运行期字段/描述符/ABI 变化或 `noalias`/`nonnull`/`dereferenceable` 属性，无运行期 `region.open`/`region.close`/`borrow.*`/`loan.end` 指令；S3b-i 聚合实参跨同步函数按既有聚合值传参/递归 drop helper/闭包环境指针槽布局复用（无运行期字段/描述符/ABI 变化、无新增 `noalias`/`nonnull`/`dereferenceable` 或运行期 region/loan 指令，解释器与 LLVM 逐行一致）； S3b-j：`match` 结果闭包复用既有闭包环境指针槽、隐藏环境参数与递归 drop helper，无新增运行期区域/贷款指令、无布局/ABI 或 `noalias`/`nonnull`/`dereferenceable` 属性变化。
- `borrow.shared`/`borrow.mut`、`reborrow.shared`/`mut`、`loan.end`、`slice.from.shared`/`mut`、`slice.len`、`index.checked`/`proven`；`slice.from.*` 的 `START`/`LEN` 可为十进制字面量或整数临时值：动态/临时边界在发射 `getelementptr inbounds` 前先按无符号 `u64` 检查 `START <= N` 与 `LEN <= N - START`（减法避免 `START + LEN` 溢出），有符号值额外发射 `>= 0` 检查；失败进入确定性 trap，向 stderr 输出规范行 `anl trap: E_CONTROL_FLOW: slice bounds out of range`（`exit(70)` 并清理跟踪分配），通过检查后才形成切片指针，`LEN == 0` 且 `START == N` 合法；`index.checked.*` 的结果指针在越界分支不会被解引用，因此发射非 `inbounds` GEP 以避免 poison/UB（`index.proven.*` 的 `inbounds` GEP 在守卫通过之后发射）；
- `own.new`/`own.take`/`own.drop`、`shared.new`/`shared.clone`/`shared.drop`/`shared.borrow`（对齐对象分配、原子引用计数与递归载荷释放，见第 3.3 节）；
- `region.open`/`region.alloc`/`region.close`、`check.cond`（失败路径清理跟踪分配后输出规范行 `anl trap: E_CONTROL_FLOW: contract check failed` 并以退出码 70 终止，与解释器一致；区域令牌生命周期检查与关闭时递归释放载荷见第 3.3 节）；
- `call.extern`、`call.fnptr`、`lib.open`、`lib.symbol`、`lib.close`、`extern.global.get/set`、`ffi.make`、`ffi.get`、`export.fnptr`；
- `sync.*`（原子/互斥锁/条件变量/线程标识/TLS）与 `thread.spawn`/`thread.join` 降级为 `@anl_sync_*` / `@anl_thread_*` 运行时调用（`runtime/anl_sync_runtime.c`、`runtime/anl_thread_runtime.c`）；模块使用 `thread.spawn`/`thread.join` 时生成的 `main` 在所有返回路径调用 `@anl_thread_drain()`（阻塞 join 残留 worker，跳过当前线程且幂等）再调用 `@anl_str_cleanup()`，保证退出顺序 drain-before-cleanup；未使用线程原语时不发射该运行时调用，保持独立 IR 测试/无运行时链接路径不变；
- 终结指令 `br`、`switch`、`return`、`abort`；
- `simd.*`（`u8x16`/`u8x32`：`splat_u8(_32)`、`load_str16/32`、`load_str16/32_unchecked`、`eq/lt/gt/and/or/xor/not/movemask/extract`、`shr_u8/shl_u8`、`sub_u8/add_u8`）与 `simd.shuffle_u8`；`vec.copy_within_u32`/`vec.fill_u32`/`vec.get_u32_unchecked`/`vec.set_u32_unchecked`/`vec.append_u32_unchecked`/`vec.append_u32_4_unchecked`/`vec.append_u32_5_unchecked`/`vec.data_addr_u32`；`str.load_u32_le_unchecked`/`str.load_u64_le_unchecked`/`str.load_u16_le_unchecked`/`str.byte_at_unchecked`/`str.slice_unchecked`/`str.count_digits8_unchecked`/`str.parse_digits8_unchecked`；`bytes.get_u8/set_u8/copy_within/copy_within_unchecked/slice_to_string/slice_to_string_unchecked/as_string/truncate/reserve/set_len/capacity/data_addr/xor_pattern/xor_pattern_unchecked/copy_from_str/copy_from_str_unchecked/load_u64_le/store_u64_le/load_u64_le_unchecked/store_u64_le_unchecked/load_u32_le/store_u32_le/new_from_raw/append_raw/copy_to_raw`；
- 原始指针与 `repr(C)` 布局：`ptr.addr`/`ptr.load`/`ptr.store`/`ptr.offset`/`ptr.to_u64`/`ptr.from_u64`/`ptr.null`/`ptr.is_null`/`ptr.eq`（见第 3.1 节）；
- 内部字符串/缓冲区运行时：`@anl_alloc_or_abort` 与 `@anl_str_free_tracked` 用 `@anl_str_lock`（`atomicrmw xchg`/原子 store 自旋锁）保护 `@anl_str_head`、`@anl_bytes_live_head` 和 `@anl_str_pin_freelist` 的链表操作，`malloc`/`free` 在锁外执行；`anl_str_cleanup()` 在锁内摘链后释放，支持 `std.thread` 与 C ABI 多线程并发分配；生成 `main` 先调用 `@anl_thread_drain()` 再清理（见 [MEMORY.md](MEMORY.md)）。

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

## 3.3 所有权与生命周期降级

`region`/`own`/`shared`/`reborrow`/`drop` 的降级与运行时检查如下（回归见 `make llvm-own-region-test` 与 `make region-parity-test`）：

- **对齐对象分配**：`own.new`/`shared.new`/`region.alloc` 使用 `@anl_obj_alloc_align(size, align)` 分配带隐藏原始指针头的对齐块（支持至 32 字节对齐，超限或尺寸溢出/非法对齐直接 `abort`），由 `@anl_obj_free` 释放；内部 `bytes`/`vec` 仍使用无头的 `@anl_cell_alloc`/`@anl_cell_free`，不会与对齐对象头混用。
- **`own`/`shared` 布局与引用计数**：`(own T)` 句柄直接指向对齐的 `T` 载荷；`(shared T)` 使用 32 字节对齐前缀（前 8 字节为 `i64` 引用计数，其余为对齐保留），载荷位于前缀之后并保持至少 `alignof(T)` 对齐。`shared.clone` 通过 `@anl_shared_retain` 执行 `atomicrmw add ... acq_rel` 并检查空句柄/计数下溢/溢出；`shared.drop`（以及通用 `drop`）通过生成的具体类型 drop helper 执行 `atomicrmw sub ... acq_rel`，旧计数 `<= 0` 触发内部错误 abort，旧计数 `== 1` 时递归释放载荷再释放前缀；`shared.borrow` 调用 `@anl_shared_payload` 检查空句柄。
- **递归 drop helper**：后端按类型生成 `@anl_drop_N(ptr)`（`own`、`shared`、结构体字段、数组循环、枚举按 tag 分支的载荷字段、`result` 的 ok 载荷；递归类型通过 helper 缓存安全复用）。`own`/`shared` 空句柄跳过释放，`own.take` 在加载/释放外层存储前显式判空并 abort；`own.drop`、`shared.drop`、通用 `drop`（临时值或位置）与 `region.close` 都复用同一套 drop helper，避免嵌套句柄泄漏或重复释放。
- **部分移动**：从可寻址的可释放位置 `move` 时，后端在读出值后用 `zeroinitializer` 清零源位置（对指针/句柄字段即为 null），因此移动字段后对剩余结构体执行 `drop` 只释放未移动字段，不会二次释放。
- **非 Copy `deref` 移动**：`(move (deref REF))` 对非 Copy 聚合/枚举/含字符串或线性字段的值按 `load` 读出目标聚合，并在 `type_needs_drop` 时对源位置写入 `zeroinitializer`（与部分移动一致），随后由 drop helper 与解释器的幂等释放语义对齐；`make deref-noncopy-test`（`tests/deref_noncopy_smoke.py`）验证解释器/原生逐行输出、确定性 IR 约束、ASan/LSan、`clang -fsanitize=address,undefined` 与 sanitized 编译器。
- **动态区域**：`region.open` 通过 `@anl_region_open` 分配 `{next, state, alloc_head}` 令牌并登记到进程级令牌链表（`@anl_str_cleanup` 统一回收）；`region.alloc` 从区域槽读取令牌，`@anl_region_push` 校验令牌非空且 `state == 1`、检查尺寸/对齐，分配固定 32 字节头（`next` + drop 回调）的对齐行并记录载荷 drop 回调（无 droppable 字段时为 `null`）；`region.close` 调用 `@anl_region_close` 校验令牌打开状态，遍历区域行先回调 drop helper 释放嵌套 `own`/`shared` 再释放行存储，标记 `state = 2`。重复关闭、关闭后分配或非法令牌在运行时 abort；静态验证器仍先行拒绝这些程序。
- **借用/重借用与别名策略**：`borrow.shared`/`borrow.mut`/`reborrow.*`（含 `reborrow.shared` 从 `(ref-mut ...)` 源及闭包 lift 捕获引用重借）降级为无额外属性的 `ptr` 指针，不发射 `noalias`、`nonnull`、`dereferenceable`、`freeze` 或 TBAA 元数据；`move`/`store`/`borrow.mut`/`ptr.addr`/独占索引与切片对共享载荷和不可变引用在检查阶段直接拒绝。
- **静态前置检查**：`shared T` 载荷只读（禁止 `store`、`move`、`borrow.mut`、`ptr.addr`、`ptr.store` 及独占索引/切片），不可变引用/切片/原始指针同样禁止写入；`shared.borrow`/`shared.clone`/`borrow.*` 要求句柄临时值未消费，消费句柄（`own.take`/`own.drop`/`shared.drop`/`drop`）在其载荷存在活动贷款时报 `E_LOAN_CONFLICT`；`reborrow` 要求源区域长于目标区域，`borrow.*` 要求被借位置的生命周期覆盖目标区域（拒绝把帧局部借用进形式区域或更短区域之外的逃逸）。
- **IR 约束回归**：`tests/llvm_own_region_smoke.py` 对正例校验解释器/原生逐行输出、ASan/LSAN 与 `clang -fsanitize=address,undefined` 编译运行、IR 禁止属性（`noalias`/`nonnull`/`dereferenceable`/`!tbaa`/`!noalias`/`freeze`/`llvm.assume`）以及 `atomicrmw`/drop/region helper 的存在；负例覆盖共享不可变性、消费冲突、区域关系/生命周期、未消费与效果错误，并在 `check` 与 `emit-llvm` 两条路径都锚定拒绝；另有 `check.cond` 失败在双后端均失败的运行时负例。
- **双后端 parity 证明门禁**：`make region-parity-test`（`tests/region_parity_smoke.py`）对 region alloc/borrow/reborrow、`own` move/drop 排序、`shared` 引用读取/跨函数返回、合法 region 返回与嵌套 region 调用、以及 `.anl` 借用/切片 lowering 做解释器/原生逐字节输出对拍、确定性 IR 与 sanitized IR/UBSan、ASan/LSan 与 sanitized 编译器检查；静态负例（region escape、double move、use-after-move、borrow conflict、shared 不可变、关闭活贷款）要求解释器与 `emit-llvm`/`build`/`native-run` 返回同一诊断码且不写出产物；运行时负例要求 `check.cond` 失败、slice 越界与 proven index 越界在双后端输出同一规范 `anl trap: E_CONTROL_FLOW: contract check failed` / `anl trap: E_CONTROL_FLOW: slice bounds out of range` / `anl trap: E_BOUNDS_PROOF_MISSING: bounds proof failed at runtime` 行并以退出码 70 终止（`emit-llvm` 发射 `@fwrite` + `@exit(i32 70)`，不再 `abort`）。

## 4. 当前限制

- 动态区域、`own.*`/`shared.*`、`reborrow.*`、`check.cond` 已支持降级；`region.close` 递归释放区域中所有 Droppable 分配，`own.drop`/`own.take` 释放对象，`shared` 使用原子引用计数并在最后一个句柄释放时递归释放载荷；动态区域令牌在进程清理时统一回收（类似字符串 arena），复杂的别名跟踪与所有权流由验证器静态保证（见 [VALIDATOR.md](VALIDATOR.md)）；
- 后端以文本 IR 为目标，不直接链接 LLVM 库；通过 `clang -O2` 编译原生程序；
- 整数类型最大宽度为 64 位（`i8..i64`/`u8..u64`）；`i128`/`u128` 在 `.anl` 前端与 Core parser/checker 阶段统一以 `E_UNSUPPORTED` 拒绝（消息 `128-bit integer types (i128/u128) are not supported`），后端不会接收 128 位整数，因此不会发射把 `i128` 传给 `printf i64` 的无效 IR；
- 函数值仅支持无捕获静态函数引用（`fnref NAME` / `fnref (inst ...)`）；带 `(regions ...)` 或 `(safety unsafe)` 目标的 `fnref` 在检查期报 `E_UNSUPPORTED`，函数值也不能跨 C ABI（见 [FUNCTION_VALUES.md](FUNCTION_VALUES.md)）；
- `proven` 模式：验证器先拒绝缺少证明的程序（`check`/`run`/`emit-llvm`/`build`/`native-run` 返回码 `1`，不写出 IR/二进制）；对通过验证的降级，`index.proven.*` 发射 `icmp ult i64 idx, len` 守卫、`arith proven` 发射 `@llvm.[su]{add,sub,mul}.with.overflow` 或除零/`MIN / -1` 守卫、`shift proven` 发射 `icmp ult count, bits` 守卫、`unary neg proven` 发射 `== MIN` 守卫。守卫失败时调用确定性 trap：向 `stderr` 写出规范行 `anl trap: <CODE>: <message>`（`E_BOUNDS_PROOF_MISSING` / `E_ARITH_PROOF_MISSING`），清理跟踪分配后调用 `exit(70)` 并 `unreachable`，与参考解释器完全一致；`wrap`/`sat`/`checked` 路径保持不变（回归见 `make proven-trap-test` / `tests/proven_trap_smoke.py`，含解释器/clang 原生/ASan/UBSan 对拍）；
- **IR 门禁与已知偏差**：`make ir-fuzz-test`（`tests/ir_fuzz_smoke.py`）在固定种子语料中加入 own/shared/region/reborrow/check.cond 与 vec helper 正例及结构化所有权变异；对每个被接受用例（含变异）执行 `emit-llvm`、banned-token 策略扫描（`noalias`/`nonnull`/`dereferenceable`/`!tbaa`/`!noalias`/`getelementptr inbounds i8`/`llvm.assume`/`freeze`）、`clang -O2 -x ir` 编译运行，并与 `anlangc run` 归一化 stdout 及诊断码对拍；release 与 ASan+UBSan 编译器两轮比较 IR SHA-256 与上述判定，JSON 报告记录 `corpus_sha256`、`native_compile_rc`、`native_output_match`、`ir_policy_ok`、`diagnostic_codes_consistent`。固定用例 `pos_vec_helper` 暴露内部 vec/str/bytes helper blob 仍发射 `!tbaa` 元数据附件（`!900004..!900013`），与 §3.1 及借用/重借用别名策略冲突，门禁按策略失败；该已知偏差留待 issue #1 方向 C 决定（移除或白名单+证明），此前不放宽扫描。`make ir-fuzz-bench-test` 复用该门禁并附加 `bench-size` 基准检查；
- 双后端 region/own/shared 正反例与运行时 trap 同码对拍已由 `make region-parity-test`（`tests/region_parity_smoke.py`）覆盖；完整 lowering 边界收紧仍是后续工作（issue #1）；编译时间/二进制大小已有 `make bench-size` 与 `make ir-fuzz-bench-test` 门禁，基线更新须同步 `docs/BENCHMARKS.md`；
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

运行时归档优先使用 `ANLANG_RUNTIME_ARCHIVE`，其次可执行文件同目录 `libanlangrt.a`（Windows 主机），Linux 交叉时使用 `build-win/libanlangrt.a`；Windows 运行时归档在 `Makefile.win` 中包含 `runtime/anl_win32_libc.c`（`stdout`/`stderr`/`stdin`、`dprintf`、`getline`、`memmem`、`__errno_location`、`setenv`/`unsetenv`、`dlopen` 系列 shim），`clock_gettime`/`nanosleep` 由 winpthreads 提供。`--target windows` 也用于 `emit-llvm` 与 `anlo`（输出 COFF `.anlo` 对象），`--shared` 输出 PE32+ DLL（默认 `lib<stem>.dll`）。Linux 目标参数与输出路径保持原样；目标 triple 写入 `.anlcache` 指纹。`make win-native-test` 运行 `tests/win_native_smoke.py` 检查 Linux IR fixture、Windows IR 头部、dry-run argv 构造、clang COFF 编译以及（工具链存在时）真实 PE 构建与 Wine 执行。`--target windows anlo` 只表示编译为 COFF 对象；原生 AnLang ABI 的 `.anh`/`.anlmeta` 目标元数据仍固定为 Linux 基线，`--anl-shared` 拒绝非 Linux 目标（见 [DUAL_ABI.md](DUAL_ABI.md)）。
