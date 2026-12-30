# 无栈协程与类型化槽位

本文描述 AnLang 语言级 `(coro ...)` 协程的语法、标量类型面、按类型分槽的运行时布局、LLVM 降级与诊断契约。语法上位于 `.anl` 顶层声明，实现在 `src/text/anl_imports.c` 的展开阶段、`src/text/frontend.c` / `src/validate/check.c` / `src/eval/eval.c` / `src/backend/llvm.c` 的内建与 `runtime/anl_coro_runtime.c` 的状态机运行时。

相关文档：[`ANL_FORMAT.md` §3.2](ANL_FORMAT.md)、[`STDLIB.md`](STDLIB.md) 的 `std.coro`、[`CONCURRENCY.md` §13](CONCURRENCY.md)、[`LLVM_BACKEND.md`](LLVM_BACKEND.md)。

## 1. 语法与生成函数

```lisp
(coro NAME
  (params (P1 T1) (P2 T2)...)
  (ret T | (result T))
  (yield T)
  (effects EFFECT...)
  BODY...)
```

- 声明可出现在入口文件（无需 import）或导入模块顶层；导入模块按模块名前缀导出生成函数。
- 命名冲突（1.0 明确拒绝，展开阶段检查，不产生 IR/二进制产物）：生成函数名与同模块用户函数或另一协程生成名冲突报 `FORMAT [SYNTAX] duplicate function name`（签名表不再静默覆盖）；同模块顶层常量与生成函数同名沿用 `E_DUPLICATE_NAME [NAME] top-level const name ... duplicates a function name`；选择性导入别名冲突报 `FORMAT [ANL-IMPORT] selective import alias collides with module declaration`。捕获槽/内部命名：参数重名报 `E_TYPE_INVALID [ANL] duplicate variable`；参数/局部/循环变量/模式绑定名与顶层常量重名报 `E_DUPLICATE_NAME [NAME] local name <name> collides with top-level const`；内部生成名使用 `coro_`/`coro1_`..`coro15_` 前缀并避开协程参数与顶层常量，16 个候选全部冲突报 `E_UNSUPPORTED [TYPE] too many coro internal name clashes`。
- 展开器生成四个普通函数：
  - `NAME_new(P1, ...) -> i64`：创建类型化状态句柄并把参数写入对应槽位；
  - `NAME_next(h i64) -> T`：恢复执行到下一个 `yield` 或 `return`，返回 `T`；
  - `NAME_done(h i64) -> bool`：查询完成标记；
  - `NAME_free(h i64)`：释放句柄。
- `ret` 与 `yield` 类型必须相同（同为 Copy 标量类型 `T`），`NAME_next` 即返回 `T`；`ret` 也可声明为 `(result T)`（`yield` 仍为 `T`，`(result T)` 载荷 `T` 必须为 Copy 标量），此时 `NAME_next(h i64) -> (result T)`：每个 `yield` 返回 `(result.ok v)`，`return EXPR` 自动包装为 `(result.ok EXPR)`（直接返回 `(result T)` 值如 `(return (result.err (result T)))` 时原样返回）。不匹配（含 `f32`≠`f64`、`f32`≠`i32`、`(result u32)` 与 `yield u64`）时报 `E_TYPE_MISMATCH [TYPE] coro ret and yield types must match`。
- 错误传播：协程体内 `(result.ok EXPR)` 构造成功值、`(result.err (result T))` 构造错误值；`(try EXPR)` 要求 `EXPR` 为 `(result T)` 且协程为 `(ret (result T))`，求值后 `ok` 将载荷绑定为 `T` 标量槽位并继续，`err` 立即置完成标记（`coro.set_done`）、返回 `(return (result.err (result T)))` 并终止，后续 `NAME_next` 不再执行协程体且句柄可正常 `_done`/`_free`，不破坏 `std.sched` 任务状态；`try` 可嵌套于调用参数、checked 算术、`let`/`set`/`yield`/`return` 表达式并按依赖顺序提升为 `CORO_SK_TRY` 状态，result 载荷仅接受 Copy 标量（`(ret (result string))` + `(yield string)` 字符串协程另见下条与 §2.1）。`(try ...)`、`(result.ok ...)`/`(result.err ...)` 与协程 `match` 的 result/enum/struct 模式（`coro_match_plan`/`CORO_SK_MATCH_PLAN`）可在同一协程体内共存。
- 参数、返回、`yield` 与局部变量支持全部 Copy 标量宽度：`u8`、`u16`、`u32`、`u64`、`i8`、`i16`、`i32`、`i64`、`bool` 以及浮点标量 `f32`、`f64`。标量返回协程保持既有表面：`string`、聚合/引用/指针等其他类型在展开期以稳定 `E_UNSUPPORTED` 拒绝。
- 仅当协程同时声明 `(ret (result string))` 与 `(yield string)` 时启用 owned `string` 槽位（`string_mode`）：参数、局部变量、`let`/`set`、`yield`、`return`、`(result.ok ...)`/`(result.err (result string))` 与 `(try ...)` 均可携带 `string`，并可与标量槽位混用；裸 `(ret string)`/`(yield string)`、`(ret (result string))` 配非 `string` `yield`、以及标量协程中的 `string` 参数/局部仍按既有 `E_UNSUPPORTED` 拒绝。字符串变量是线性拥有的值：在 `let` 右值、`set` 右值、`yield`、`return`、`try` 或调用实参中读取即移动（源绑定变为已移动），再次使用（跨 `yield` 后或同块内）报 `E_INIT_READ [V1] use of moved local`；`str.*`/`print*` 只读内建与 `str.concat` 等参数按借用不移动，`set` 覆盖目标并把新值重新置为可用。`match` 模式绑定保持 Copy 标量限制。
- 保留既有语义：`NAME_next` 从上次 `yield` 的续体恢复，所有局部变量/参数/循环变量/模式绑定通过类型化槽位跨 `yield` 保持；`yield` 与 `return` 值必须与声明类型一致，否则报 `E_TYPE_MISMATCH [TYPE]`。

## 2. 类型化槽位布局（解释器与 LLVM 一致）

状态句柄是一块连续分配内存，布局由 `runtime/anl_coro_runtime.c` 冻结，并被 LLVM 后端以同名结构体类型镜像：

```text
%anl.coro.state = type { i32, i32, i64, i64, i64, i64, ptr }   ; 48 字节，8 字节对齐
%anl.coro.slot  = type { i8, i8, i8, i8, i32 }                 ; 8 字节，4 字节对齐
```

运行时句柄头字段顺序（偏移固定）：

| 偏移 | 字段 | 类型 |
|---|---|---|
| 0 | `magic` | `u32` |
| 4 | `nslots` | `u32` |
| 8 | `state` | `i64` |
| 16 | `done` | `i64` |
| 24 | `data_offset` | `u64`（相对句柄起点的 8 字节对齐槽位数据区偏移） |
| 32 | `data_size` | `u64`（槽位数据区字节数） |
| 40 | `next_live` | `ptr`（线程局部存活链表） |

紧随头部是描述符表（每槽 8 字节：`type`、`width`、`align`、`reserved`、`offset u32`，`offset` 相对数据区起点），起始偏移 48；槽位数据区起点 `data_offset = align_up(48 + nslots * 8, 8)`。槽位按声明顺序依次布局：每槽先按自身对齐向上取整偏移，再占用 `width` 字节。槽位类型编码、描述符字符、宽度与对齐一一对应：

| 类型 | 描述符字符 | `coro.slot_type` 返回值 | 宽度 | 对齐 | 有符号 |
|---|---|---|---|---|---|
| `i8` | `c` | 1 | 1 | 1 | 是 |
| `u8` | `B` | 2 | 1 | 1 | 否 |
| `bool` | `b` | 3 | 1 | 1 | 否（规范化为 0/1） |
| `i16` | `h` | 4 | 2 | 2 | 是 |
| `u16` | `H` | 5 | 2 | 2 | 否 |
| `i32` | `i` | 6 | 4 | 4 | 是 |
| `u32` | `I` | 7 | 4 | 4 | 否 |
| `i64` | `l` | 8 | 8 | 8 | 是 |
| `u64` | `L` | 9 | 8 | 8 | 否 |
| `f32` | `f` | 10 | 4 | 4 | 否（IEEE-754 位模式） |
| `f64` | `d` | 11 | 8 | 8 | 否（IEEE-754 位模式） |
| `string` | `s` | 12 | 16 | 8 | 否（`{ptr, len}` owned 字符串） |

- 新生成代码在 `NAME_new` 中调用 `(coro.new_typed STATE NSLOTS "描述符串")`，描述符串按参数与局部变量槽位顺序给出（例如 `"cBlHbI"`、`"cBdbf"`、字符串协程 `"sl"`）；`coro.slot_get_typed`/`coro.slot_set_typed` 按声明类型以精确宽度读写并做有符号/无符号扩展与布尔规范化。字符串槽位描述符为 `'s'`（类型编码 `11`，`coro.slot_type` 返回 `12`），宽度 16、对齐 8，载荷布局与 `string` 的 `{ptr, len}` 表示一致，偏移仍按声明顺序对齐计算。
- 浮点槽位（`f`/`d`，`slot_type` 为 `10`/`11`）按 IEEE-754 位模式原样往返：`f32` 取低 32 位、`f64` 取 64 位作为 `uint64_t` 位模式传输与存储，不经过浮点↔整数数值转换，因此 NaN payload、signaling NaN、`±Inf`、`-0.0`、次正规数与最大有限值均保持精确位模式；typed get/set 类型不匹配（`f32`≠`f64`、`f32`≠`i32` 等）仍按类型编码校验。

### 2.1 Owned 字符串槽位

- 运行时在 `coro.new_typed` 中识别 `'s'` 并分配 16/8 槽位。`coro.slot_set_typed h idx string value` 将字符串字节复制到运行时拥有的存储并替换（释放）旧值；`coro.slot_get_typed h idx string` 将拥有值从槽位移出（槽位变空）并返回进程生命周期内有效的 `{ptr, len}` 视图，重复 get 返回空串、绝不 double free。字符串缓冲区由 `replace`、`coro.set_done true`（协程退出/完成清理）与 `coro.free`（销毁清理）释放；被移出返回给调用方的缓冲保持有效至进程退出，运行时在进程清理时释放剩余拥有缓冲，ASan/LSan 干净。实现上每次移出缓冲都登记到进程级 `atexit` 单链表（首次字符串分配时注册一次清理回调 `anl_coro_string_cleanup`），运行期不逐次回收，因此长循环反复 `coro.slot_get_typed ... string` 会让该链表与保留内存随调用次数增长，直到进程退出才统一释放（1.0 待决策边界，见 §6；`tests/coro_string_slots_smoke.py` 清理边界用例锁定保活视图与退出清理行为）。协程句柄本身按线程私有管理，跨线程共享同一句柄不受支持；进程级 owned-string 缓冲链表与一次性 `atexit` 注册在 `runtime/anl_coro_runtime.c` 中由内部互斥锁/`pthread_once` 保护，模块使用 `thread.spawn`/`thread.join` 时原生生成 `main` 在退出清理前先 drain 残留 `std.thread` worker。解释器 `eval.c` 经 `anl_coro_slot_get_string`/`anl_coro_slot_set_string` 与 `val_string` 往返，LLVM 后端声明并调用 `@anl_coro_slot_get_string(ptr, i64) -> { ptr, i64 }` 与 `@anl_coro_slot_set_string(ptr, i64, ptr, i64) -> i64`，`%anl.coro.state`/`%anl.coro.slot` 布局不变。
- 展开器在 `NAME_new` 中为字符串参数调用 `coro.slot_set_typed ... string` 写入槽位；`NAME_next` 入口用 `coro.slot_get_typed ... string` 移出全部字符串参数/局部，在每次 `yield` 前把全部字符串绑定写回槽位（跨 `yield` 保持），协程完成时 `coro.set_done true` 清理槽位缓冲。线性 move 检查在展开期执行（见 §1），生成代码自身安全往返；运行时对混合类型访问（对 `string` 槽位做标量 typed 访问返回 `0`/`false`、对标量槽位做 `string` 访问返回空串/`false`，legacy `coro.slot_get`/`slot_set` 在字符串槽位返回 `0`/`false`）、非法描述符字符/长度（`coro.new_typed` 返回 `0`）、越界、伪造/已释放句柄与重复 `coro.free` 返回安全哨兵且不触发 UB/double free。
- 旧的 `coro.new(initial_state, slots)` 等价于全部槽位为 `i64`（`l`），`coro.slot_get`/`coro.slot_set` 保持既有 `i64` 语义并兼容 `std.coro`/`std.sched`；在类型化句柄上按槽位实际类型读写低宽度字节（在 `f32`/`f64` 槽位上即原始位模式：`f32` 按键宽零扩展为 32 位位模式，`f64` 为 64 位位模式）。
- 运行时严格校验句柄存活、槽位索引与类型编码：类型不匹配的 typed get 返回 `0`、typed set 返回 `false` 且不写入；越界/伪造/已释放句柄返回安全哨兵（`state -1`、`done true`、`slot_get 0`、布局查询 `0`、`slot_offset` 无效返回全 1 的 `u64`、`free` 安全空操作）。
- 布局查询内建（Core 指令与 AnLang 表面语法一致）：`(coro.slot_type h idx) -> u32`、`(coro.slot_width h idx) -> u32`、`(coro.slot_align h idx) -> u32`、`(coro.slot_offset h idx) -> u64`、`(coro.data_offset h) -> u64`、`(coro.data_size h) -> u64`。它们同时由解释器运行时与 LLVM 运行时调用返回同一布局，测试以解释器/原生逐行对拍验证。
- LLVM 后端为窄类型 lowering 发射精确位宽：`NAME_new` 接收 `i8/i16/i32/i64/i1/float/double` 参数，`NAME_next` 返回对应位宽（`bool` 为 `i1`，`f32` 为 `float`，`f64` 为 `double`）；typed get 结果按目标宽度 `trunc i64`（`bool` 经 `icmp ne i64 ..., 0`，`f32` 经 `trunc i64 -> i32` 后 `bitcast i32 to float`，`f64` 经 `bitcast i64 to double`），typed set 整数 `zext` 到 `i64`、布尔 `zext i1`，`f32`/`f64` 分别 `bitcast float to i32` + `zext` 与 `bitcast double to i64` 后调用 `@anl_coro_slot_set_typed`，与运行时描述符宽度/对齐及位模式一致。

## 3. 语句与作用域

支持的协程体语句：

- `let`、`set`、`yield`、`return`、`break`/`continue`；
- `if`/`while`、`for`（循环变量必须为 `u32` 或 `u64`，起止类型一致）、`loop`（`(loop (do ...))` 无限循环，支持嵌套、`break`/`continue` 与内部 `yield`）；
- 独立调用语句 `(call ...)`/`(call.trait ...)`/`(call.fn ...)` 与 `print`/`println`/`eprint`/`eprintln`；
- `match` 语句：支持与普通函数一致的 bool/整数/通配/绑定/const 字面量模式以及 result ok/err、enum 变体（标量载荷绑定、不可反驳嵌套 struct 载荷）与 struct 字段模式（命名/shorthand/位置/省略字段/整数、bool 与字符串字面量字段测试/`(const TYPE LIT)`/嵌套 struct/显式 `(struct ...)`/空模式）；分支体可为 `(do ...)` 或单条语句；穷尽性、重复枚举/result 分支、重复字段/重复绑定、不可达分支与类型检查与普通函数一致；模式绑定按 Copy 标量类型分配类型化槽位（描述符与既有 coro typed/float 一致），分支局部 `let`/`set` 与绑定跨 `yield` 保持；非 Copy 标量绑定类型与顶层字符串 scrutinee/模式保持 `E_UNSUPPORTED`。

`if`/`while`/`for`/`loop`/`match` 的 `(do ...)` 块与模式绑定各自独立作用域，同名局部变量在不同分支展开为唯一槽位；`yield` 后所有局部变量（含 `f32`/`f64` 与字符串协程中的 `string`）与 result/enum/struct 模式标量绑定通过 typed slot get/set 跨状态保持；`match` scrutinee 只求值一次，聚合 scrutinee 在分派状态内求值并按普通 match 规则消费（不占用用户槽位），模式绑定才写入类型化槽位。局部变量类型由表达式推断（常量、`f32`/`f64` 浮点算术与 `fadd`/`fsub`/`fmul`/`fdiv`、整数算术/比较、`cast`、已知函数调用的返回类型、`match` 分支值等），未知表达式回退 `i64`；字符串协程中的 `string` 局部支持 `let`/`set`/跨 `yield` 保持并要求线性使用（重复使用已移动绑定报 `E_INIT_READ`）；标量协程中的 `string`、聚合、指针或引用等非 Copy 标量结果仍报 `E_UNSUPPORTED`，字符串协程中的聚合/指针/引用局部同样拒绝。

## 4. 稳定诊断

- `yield` 位于 `coro` 外：`E_UNSUPPORTED [TYPE] yield is only allowed inside a (coro ...) body`；`try` 位于 `coro` 外：`E_UNSUPPORTED [TYPE] try is only allowed inside a (coro ...) body`；`await` 位于协程外报 `E_UNSUPPORTED [TYPE] await is not supported in this version`，位于协程内报 `await is not supported inside coro`，位于 `try` 内报 `result propagation across await is not supported`。
- 嵌套 `coro`：`E_UNSUPPORTED [TYPE] unsupported nested coro declaration inside coro`（`try` 内同样拒绝）。
- `try` 诊断：形状错误 `E_TYPE_INVALID [TYPE] try requires one expression`；非 `(result T)` 操作数 `E_TYPE_MISMATCH [TYPE] try requires a (result T) value`；标量返回协程使用 `try` `E_TYPE_MISMATCH [TYPE] try requires a coroutine returning (result T)`；语句位置裸 `try` 报 `E_TYPE_INVALID [TYPE] try requires (try EXPR) in an expression position`；跨 `yield` 传播 `E_UNSUPPORTED [TYPE] result propagation across yield is not supported`；表达式位置 `yield` 报 `E_UNSUPPORTED [TYPE] yield is not supported as an expression inside coro`；`(result.ok ...)` 参数数量与 `(result.err ...)` 类型错误沿用前端 `E_TYPE_INVALID`/`E_TYPE_MISMATCH` 诊断。
- `unsafe`：`E_UNSUPPORTED [TYPE] unsupported unsafe statement inside coro`。
- `defer`：协程体内（含分支/循环与 owned 字符串协程）统一报 `E_UNSUPPORTED [TYPE] defer is not supported inside coro`，`check`/`run`/`emit-llvm`/`build`/`native-run` 一致拒绝且不生成 IR/产物；不改语义，清理语义属 post-1.0。
- 其他不支持的语句（如 `drop`）：`E_UNSUPPORTED [TYPE] unsupported statement inside coro`。
- `unit`/聚合/指针/引用等非 Copy 标量参数、返回、`yield`、局部类型：`E_UNSUPPORTED [TYPE] coro <param|ret|yield|local> type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)`；`unit` 不是 Copy 标量，因此 `(ret unit)`/`(yield unit)` 亦按此拒绝。
- 生成符号与内部命名冲突：`(coro NAME ...)` 生成的 `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free` 与同模块用户函数或另一协程生成名冲突时在展开/签名阶段以 `FORMAT [SYNTAX] duplicate function name` 拒绝（退出码 1，无 IR/二进制产物，签名表不静默覆盖）；顶层常量与生成函数同名报 `E_DUPLICATE_NAME`，选择性导入别名冲突报 `FORMAT [ANL-IMPORT] selective import alias collides with module declaration`。协程参数重名报 `E_TYPE_INVALID [ANL] duplicate variable`；参数/局部/循环变量/模式绑定与顶层常量重名报 `E_DUPLICATE_NAME [NAME] local name <name> collides with top-level const`；内部前缀避开参数与顶层常量，全部冲突报 `E_UNSUPPORTED [TYPE] too many coro internal name clashes`。
- `await` 位于协程外：`E_UNSUPPORTED [TYPE] await is not supported in this version`。
- 不支持的参数/返回/`yield`/局部类型（标量协程中的 `string` 以及聚合、引用/指针等）：`E_UNSUPPORTED [TYPE] coro <param|ret|yield|local> type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)`；裸 `(ret string)`/`(yield string)` 与 `(ret (result string))` 配非 `string` `yield` 仍按此拒绝。字符串协程中的已移动绑定：`E_INIT_READ [V1] use of moved local`（`yield` 移出后跨 `yield` 复用、`let`/`set` 移动后再次读取、`str.*` 借用已移动绑定等）；字符串协程 `yield`/`return`/`set` 类型不匹配：`E_TYPE_MISMATCH [TYPE] coro <yield|return|set> value must have type string`。
- 字符串槽位运行时负例（稳定安全行为）：`coro.new_typed` 描述符非法字符（如 `"sx"`）或长度与 `nslots` 不一致（如 `"ss"` 配 1 槽）返回 `0`；混合类型访问（字符串槽位上的标量 typed get/set、标量槽位上的 `string` typed get/set、legacy `slot_get`/`slot_set` 对字符串槽位）返回 `0`/`false`/空串；越界索引、重复 `coro.free` 与已释放/伪造句柄访问返回安全哨兵且不 double free；已 `set_done true` 的协程槽位拥有缓冲被清理。
- `ret` 与 `yield` 类型不同（含 `f32`≠`f64`、`f32`≠`i32`）：`E_TYPE_MISMATCH [TYPE] coro ret and yield types must match`。
- `yield`/`return`/`set` 表达式类型不匹配：`E_TYPE_MISMATCH [TYPE] coro <yield|return|set> value must have type <T>`。
- 非法 `loop` 形式：`E_TYPE_INVALID [TYPE] loop must be (loop (do ...))`；非法 `for` 变量与非穷尽 `match` 保持既有类型诊断。
- 不支持的模式/槽位类型保持稳定 `E_UNSUPPORTED`：非 Copy 标量模式绑定（字符串/聚合/引用/指针等）报 `coro match binding type must be a Copy scalar (i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)`；顶层字符串 scrutinee 保持 `coro match currently supports bool and integer scrutinees`；嵌套可反驳 enum/result 载荷保持 `E_TYPE_INVALID` 拒绝（普通函数 `match` 已支持完整嵌套可反驳模式），重复字段、未知变体/字段、非穷尽与重复/不可达分支沿用普通 `match` 的 `E_TYPE_INVALID`/`E_TYPE_MISMATCH`/`E_DUPLICATE_NAME` 消息；效果与 unsafe 规则沿用普通函数检查（协程体内 `unsafe` 语句仍报 `E_UNSUPPORTED`）。

## 5. 限制与测试

- 固定实现上限（源码 `src/text/anl_imports.c`）：512 状态（`CORO_MAX_STATES`）、256 槽位（`CORO_MAX_SLOTS`，参数与局部共享）、32 参数（`CORO_MAX_PARAMS`）、1024 环境项（`CORO_MAX_ENV`）、64 match 分支（`CORO_MAX_MATCH_BRANCHES`）、320 线性 move 检查变量（`CORO_LIN_MAX`）、64 模式绑定（`coro_collect_apat_bindings`）；超限分别报稳定 `E_UNSUPPORTED`（`too many coro states`/`too many coro slots`/`too many coro params`/`too many nested coro scopes`/`too many match branches`/`too many pattern bindings`），测试证据见 `tests/syntax_sugar_contract_smoke.py` 的 `coro_limit_params`/`coro_limit_slots`/`coro_limit_states` 与 `coro_internal_name_clash`。标量协程槽位仅支持 Copy 标量（整数/bool/`f32`/`f64`），`(ret (result string))` + `(yield string)` 协程额外支持线性 owned `string` 槽位（参数/局部/`yield`/`return`/`result.ok`/`result.err`/`(try ...)` 载荷），但聚合/引用/指针槽位仍不支持；`(result T)` 载荷在标量协程中仍必须是 Copy 标量，result 值本身不能作为局部变量跨 `yield` 保存，因此协程 `match` 的 result/enum/struct 模式仅允许 Copy 标量载荷/字段绑定（字符串协程中的 `match` 模式绑定同样保持 Copy 标量限制），顶层字符串 scrutinee 与嵌套可反驳 enum/result 载荷遵循普通 match 限制；不支持 `unsafe` 或嵌套 `coro` 声明；无 async/await 或原生栈协程。
- 测试：`make coro-string-test`（`tests/coro_string_slots_smoke.py`，输出 `CORO_STRING_OK`；并发协程字符串分配/清理与退出顺序另由 `make thread-exit-test`（`tests/thread_exit_smoke.py`）覆盖）覆盖字符串参数/局部/`yield`/`return`/跨 `yield` 保持、`set` 替换、`(ret (result string))`/`(result.ok ...)`/`(result.err ...)`/`(try ...)` 与导入模块字符串协程、空串/1 KiB 边界值、`'s'` 描述符与 `slot_type 12`/宽度 16/对齐 8/确定性偏移、解释器与原生逐行对拍、move-out 与 replace/`set_done`/`free` 清理、混合类型访问/非法描述符/越界/重复 `coro.free` 运行时负例、use-after-move 跨 `yield` 与其他稳定编译期负例、LLVM `%anl.coro.state`/`%anl.coro.slot` 与字符串运行时调用 lowering、ASan/LSan 干净以及文档/Makefile/CI/sync 校验；`make coro-try-result-test`（`tests/coro_try_result_smoke.py`）覆盖 `(ret (result T))` 协程、`(result.ok ...)`/`(result.err ...)`、`(try ...)` 成功/错误路径跨 `yield` 与嵌套表达式、checked 算术与函数返回 result、整数/bool/f32/f64 载荷、导入模块协程、`std.sched` 任务错误终止与兄弟任务隔离、与协程 `match` 模式共存、稳定负例与解释器/原生/ASan/LSan 逐行对拍；`make coro-float-test`（`tests/coro_float_smoke.py`）覆盖 `f32`/`f64` 参数/返回/`yield`/局部与 `set`、`if`/`while`/`loop`/`for`/`match` 分支局部跨 `yield` 保持、NaN/Inf/-0.0/次正规/最大有限值等 IEEE-754 位模式往返、描述符 `f`/`d` 与 `slot_type` 10/11/宽高对齐布局、typed get/set 与 legacy 位模式读写/类型不匹配/越界/无效描述符/伪造与已释放句柄、导入模块浮点协程、LLVM `%anl.coro.state`/`%anl.coro.slot` 与 `bitcast` lowering、稳定负例诊断、解释器/原生/ASan/LSan 双后端对拍；`make coro-typed-test`（`tests/coro_typed_smoke.py`）覆盖整数/bool 宽度作为参数/返回/yield/局部、边界值、类型化槽位布局、`loop`、导入模块、LLVM 结构体/签名检查与稳定负例；`make coro-match-test`（`tests/coro_match_smoke.py`）覆盖协程 `match` 的 result Ok/Err、enum 变体绑定、struct 字段模式、嵌套/绑定/通配、跨 `yield` 类型化槽位保持与布局描述符、导入模块/泛型实例调用、穷尽/重复/不可达/类型/效果/unsafe/不支持模式稳定负例以及解释器/原生/ASan/LSan 对拍；既有 `make coro-test`、`make coro-yield-test`、`make coro-sched-test`、`make coro-entry-test`、`make async-anio-test` 保持通过。

## 6. 1.0 契约状态与待决策项

- **已锁定（1.0 候选）**：Copy 标量（`u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`/`bool`/`f32`/`f64`）参数/局部/`yield`/返回；`(ret (result T))` 配合 `(yield T)`、`(result.ok ...)`、`(result.err (result T))` 与 `(try ...)` 错误传播；协程内结果匹配、`match` 语句受限子集、生成函数/内部命名冲突规则（`FORMAT [SYNTAX] duplicate function name`、`E_DUPLICATE_NAME`、`E_UNSUPPORTED [TYPE] too many coro internal name clashes`）与协程内 `defer` 专用拒绝诊断（`defer is not supported inside coro`）均由 `make syntax-sugar-contract-test`（`tests/syntax_sugar_contract_smoke.py`，输出 `SYNTAX_SUGAR_CONTRACT_OK`）固定 golden、双后端 stdout 与拒绝诊断。`(result T)` 的 `err` 当前无载荷，`(result.err v)` 以 `E_TYPE_MISMATCH`（`result.err requires a (result T) type`）拒绝。
- **已实现但 1.0 身份待决策**：`(ret (result string))` + `(yield string)` 线性 owned `string` 槽位（`make coro-string-test` 覆盖，返回视图有效至进程退出、`set_done`/`free` 释放槽位缓冲，移出缓冲登记进程级 `atexit` 链表且运行期不回收，长循环增长与预算需明确）；协程内 `match` 语句与表达式模式集不同（语句受限、表达式走普通前端完整嵌套）。
- **1.0 明确拒绝/未实现（稳定诊断，不生成 IR/产物）**：`unit` 协程签名、聚合/引用/指针非 Copy 标量槽位、`unsafe`、嵌套 `coro`、`await`/async、协程内 `defer`（`defer is not supported inside coro`）、`for` 非 `u32`/`u64` 循环变量、`yield`/`try` 位于协程外、`try` 语句位置或跨 `yield`/`await`、生成函数名与内部生成名/捕获槽冲突、以及 §5 的实现上限超限。`coro.*` 仅作为编译器内部状态机 ABI 记录在 [`CORE_TEXT.md` §4.14](CORE_TEXT.md)，不是公开稳定 Core 内建的冻结承诺。
- **post-1.0 项（1.0 不承诺支持）**：协程内 `defer` 清理语义（正常/`return`/`try` err/循环退出路径）、原生栈协程与 async/await、聚合/引用/指针槽位、公开冻结 `coro.*` 公共 Core 内建（若未来冻结另发契约）。
- **待决策（1.0 冻结前）**：1. `(result T)` 是否正式定义为无载荷 `err(unit)`，或新增 `(result T E)`/错误枚举以观测错误种类；当前 `CORE_TEXT.md`/`CORE_IR.md` 已按“无载荷、错误种类未定”记录。2. 字符串协程 1.0 收编（定义所有权/回收/上限，解决移出视图进程级 `atexit` 链表随长循环无界增长并补长循环内存测试）或显式拒绝推迟到 1.x；3. 协程 `match` 语句与表达式统一模式集；4. `coro.*` 公共 Core 内建冻结或标记编译器内部；5. 生成名冲突规则是否保持当前 `FORMAT` 阶段拒绝（本轮按现有规则保持）。
