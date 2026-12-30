当前共 70 个标准库模块；闭包/捕获设计规格与阶段 0 拒绝契约见 `docs/CLOSURES.md` 与 `make closures-spec-test`（`tests/closures_spec_smoke.py`，输出 `CLOSURES_SPEC_OK`；闭包/捕获 S1/S2/S3a/S3b-a/S3c/S4-a/S4-b 已落地并有分阶段门禁，互操作拒绝与缓存边界见 `docs/CLOSURES.md`，不新增标准库模块）；验收证据仪表盘（70 个模块行=实际模块数=MCP `List 70 standard library modules` 计数、逐模块真实 commit、关键 smoke fresh/log marker 与双后端证据、GAT 7C/7D 已完成并纳入 `make traits-gat-generic-test`/`make traits-gat-contract-test`/`make traits-gat-7d-test` 门禁、trait objects 8B–8E 的逐阶段验收状态（8B/8C/8D/8E 已实现并有门禁证据）以及 Windows VM/MinGW、kqueue/macOS 等仍未验证/进行中项）见 `docs/evidence/STDLIB_EVIDENCE.md`，由 `make stdlib-evidence-test` 校验；本轮（第 4 轮）证据刷新覆盖的切片验收入口：`make traits-gat-generic-test`、`make traits-gat-contract-test`、`make traits-object-safety-test`、`make traits-object-dyn-test`，并保留既有 `make traits-gat-test`、`make traits-gat-7d-test`、`make traits-object-syntax-test`、`make coro-match-test`、`make coro-try-result-test`、`make coro-string-test`、`make os-udp-sendto-test`、`make os-udp-multicast-test`、`make gmap-each-test`；新增 `tests/stdlib_evidence_refresh_4_smoke.py` 串联刷新门禁；FFI 多回调切片已由 `make ffi-multi-callback-test`（`tests/ffi-multi-callback_smoke.py`，输出 `FFI_MULTI_CALLBACK_OK`）覆盖，单次 FFI 调用支持最多 16 个回调参数（同/混签名、栈传递、嵌套重入、动态 `lib.symbol`）并保持解释器/原生对拍；FFI 联合体/嵌套聚合/变参调用切片已由 `make ffi-union-varargs-test`（`tests/ffi_union_varargs_smoke.py`，输出 `FFI_UNION_VARARGS_OK`，并回归 `make ffi-test`/`make ffi-aggregate-test`）覆盖，按 x86-64 System V 支持按值联合体（全浮点 SSE、double+int 合并 INTEGER、>16 字节 sret/byval）、嵌套聚合参数/返回与变参调用（默认实参提升、聚合 varargs、`%al` SSE 计数）并保持解释器/原生逐行对拍；嵌套可反驳模式切片由 `make pattern-match-nested-test`（`tests/pattern_match_nested_smoke.py`，输出 `PATTERN_MATCH_NESTED_OK`）覆盖；原生 ABI 模块 v1 可导入纯 `.anl` 标准库模块（如 `std/string.anl`、`std/io.anl`）并编译期内联自包含，由 `make native-module-import-test`（`tests/native_module_import_smoke.py`，输出 `NATIVE_MODULE_IMPORT_OK`）覆盖；本文档在 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 保持逐字节一致。

通用容器模块以显式泛型与单态化实现，当前标准库模块不使用 `trait`/`impl`/`where`/`bounds` 约束；语言层阶段 2 静态 trait/impl 垂直切片、阶段 3 trait 默认方法切片、阶段 4 泛型/blanket impl 切片、阶段 5 关联类型切片、阶段 6 supertrait 切片与关联常量切片已实现（`make traits-test`、`make traits-default-test`、`make traits-generic-test`、`make traits-assoc-test`、`make traits-super-test`、`make traits-const-test`，设计/错误码/迁移路径见 `docs/TRAITS.md`，阶段 7 GAT 泛型关联类型规格设计见 `docs/TRAITS_GAT.md` 与 `make traits-gat-spec-test`，阶段 7A GAT 语法与数据模型结构化表示/约束诊断与双后端门禁见 `make traits-gat-syntax-test`（`tests/traits_gat_syntax_smoke.py`），阶段 7B 具体 impl GAT 绑定/投影解析、方法签名替换、默认体 `Self`/GAT 替换、泛型函数投影单态化、`const.trait` 目标归一化、递归预算与双后端/ASan 门禁见 `make traits-gat-test`（`tests/traits_gat_smoke.py`）；阶段 7C 泛型 impl 本地 GAT 参数替换与 bounds 传递、supertrait 父 GAT 投影与传递闭包、coherence/孤儿规则保持、`.anh` `(traits ...)`/`(impls ...)` GAT 序列化与变更检测及无 trait/非 GAT 字节兼容见 `make traits-gat-generic-test`（`tests/traits_gat_generic_smoke.py`）与 `make traits-gat-contract-test`（`tests/traits_gat_contract_smoke.py`）；阶段 7D 空参数语义、负例升级与全量验收见 `make traits-gat-7d-test`（`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`），空 `(type-params ())` 参数列表以 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝；阶段 8 trait 对象/动态分派/方法值规格设计见 `docs/TRAITS_OBJECTS.md` 与 `make traits-object-spec-test`；阶段 8A 已在 `.anl`/`.anlir`/import 展开中结构化保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)`、`(method ...)` 并新增 `E_TRAIT_OBJECT` 与畸形/未知 trait/对象安全诊断（`make traits-object-syntax-test`/`tests/traits_object_syntax_smoke.py`）；阶段 8B 已实现对象安全规则、`(dyn Trait)` 两指针胖指针表示、`(dyn.make ...)` 静态构造与静态只读 vtable/thunk/drop 槽（`VTABLE_ABI_VERSION = 1`、确定性内部符号与槽序）、`(drop ...)` 恰好一次消费/释放以及 FFI/`(export c)` 拒绝，解释器/原生双后端与 ASan/LSan 门禁见 `make traits-object-safety-test`/`tests/traits_object_safety_smoke.py`）；阶段 8C 已实现动态分派 `(call.dyn ...)`（胖指针 vtable 槽查表与间接调用、方法 thunk 接收者借用/可变借用与 owned 接收者消费释放、效果合并、unsafe 上下文与借用对象区域逃逸诊断，解释器/原生双后端对拍、ASan/LSan 无泄漏与确定性 IR，门禁 `make traits-object-dyn-test`/`tests/traits_object_dyn_smoke.py`，输出 `TRAITS_OBJECT_DYN_OK`）/遗留 `(super ...)` 形态/泛型 trait 方法等；阶段 8D 已实现方法值 `(method ...)`（具体类型方法值与 `(dyn Trait)` 接收者方法值的解析/类型检查、共享/可变借用与按值捕获/线性消费、静态未绑定具体方法值、效果合并、函数类型兼容与 `call.fn` 调用、unsafe/区域目标与对象安全拒绝、解释器/原生双后端对拍与 ASan/LSan 无泄漏、确定性 IR 与 `fnref` 回归，门禁 `make traits-object-method-value-test`/`tests/traits_object_method_value_smoke.py`，输出 `TRAITS_OBJECT_METHOD_VALUE_OK`）；阶段 2C 已完成 trait/impl 可选 `.anh` 段 `(contract-hash ...)`/`(codegen-hash ...)` 确定性哈希、`anh --check`/导入同目录 `.anh` 契约比较与实例缓存键/构建指纹失效（impl 方法体变化复用实例缓存与 `.anh`，trait 默认体/impl 签名/泛型 impl 头部变化失效，无 trait 模块 `.anh`/缓存字节不变），门禁 `make traits-instcache-test`（`tests/traits_instcache_smoke.py`，输出 `TRAITS_INSTCACHE_OK`）；阶段 8E 已实现 `.anh` `(trait-objects (abi-version 1) (vtables ...))` 可选契约段、ABI 版本/畸形段校验、无 trait 对象模块字节兼容与契约变化增量缓存失效（`make traits-object-abi-test`/`tests/traits_object_abi_smoke.py`，输出 `TRAITS_OBJECT_ABI_OK`），阶段 8E `.anh` 契约/ABI 版本（复核）与阶段 7D 之后的 GAT 扩展/遗留 `(super ...)` 形态/泛型 trait 方法等仍为非目标或后续阶段。
编译器诊断错误码名称、触发条件、最小负例与双后端一致行为见 `docs/DIAGNOSTICS.md`（`make diagnostics-catalog-test` 门禁）。

Windows 分发包（`scripts/win_package.py build` / `scripts/win_package.sh`）会原样打包 `lib/std` 与 `lib/vendor` 的全部标准库模块，并在包内 `manifest.json` 与外部 `.manifest.json` 记录每个模块文件的尺寸与 SHA-256；`make win-packaging-test` 校验产物清单/哈希、版本一致性、脚本语法与跨目录可复现性，布局与 VM 验证步骤见 `docs/WINDOWS.md`。

模块也可以声明顶层只读常量 `(const NAME TYPE EXPR)`：支持纯效果的整数/浮点标量、`bool` 与 `string` 字面量或已知常量组合（编译期求值与类型/效果检查），`(private)` 常量仅在模块内可见，其余常量可被导入方限定或选择性导入；详见 `docs/ANL_FORMAT.md` §1.1。

## `std.io`

- `newline()`
- 标量输出（同时提供 `println_*`）：`print_u8` / `println_u8`、`print_u16` / `println_u16`、`print_u32` / `println_u32`、`print_u64` / `println_u64`、`print_i32` / `println_i32`、`print_i64` / `println_i64`、`print_f32` / `println_f32`、`print_f64` / `println_f64`、`print_bool` / `println_bool`
- 标准错误输出：`eprint_u8`、`eprintln_u8`、`eprint_u16`、`eprintln_u16`、`eprint_u32`、`eprintln_u32`、`eprint_u64`、`eprintln_u64`、`eprint_i32`、`eprintln_i32`、`eprint_i64`、`eprintln_i64`、`eprint_f32`、`eprintln_f32`、`eprint_f64`、`eprintln_f64`、`eprint_bool`、`eprintln_bool`、`eprint_string`、`eprintln_string`，写入 stderr
- 标准输入：`stdin_read(n)`、`stdin_read_line()`、`stdin_read_all()`（详见「`std.fs` 与 `stdin`」）

批量输出优先直接使用内建 `(print ...)` / `(println ...)`，支持字符串字面量、字符串值以及 bool/int/float 标量；整数标量为 `i8`/`i16`/`i32`/`i64` 与 `u8`/`u16`/`u32`/`u64`，`i128`/`u128` 在解析/检查期以 `E_UNSUPPORTED` 拒绝（见 `docs/ANL_FORMAT.md`）。

## `std.math`

- `min_u32`、`max_u32`、`clamp_u32`
- `min_i32`、`max_i32`、`abs_i32`
- `gcd_u32`
- `pow_u32`、`pow_u64`（快速幂，回绕语义）
- `lcm_u64`（最小公倍数，0 与任何数返回 0，回绕语义）、`mod_pow_u64`（防溢出模幂，mod 为 0 返回 0）
- `is_prime_u64`（确定性 Miller-Rabin 素性测试，任意 u64）
- `next_prime_u64`（不小于 x 的最小素数，x <= 2 返回 2，超过 u64 最大素数返回 0）
- `prev_prime_u64`（不大于 x 的最大素数，x < 2 返回 0，x = 2 返回 2；u64 最大值返回 18446744073709551557）
- `div_ceil_u64(a, b)`：无符号 64 位向上取整除法 `ceil(a / b)`，`b = 0` 返回 0（不触发错误）
- `ceil_sqrt_u64(x)`：不小于 `sqrt(x)` 的最小整数（最小 `r` 使 `r*r >= x`），`x = 0` 返回 0，u64 最大值返回 4294967296
- `nth_root_u64(x, n u32)`：整数 n 次方根下取整（满足 `r^n <= x` 的最大 `r`，即 `floor(x^(1/n))`，防 u64 溢出；`n = 0` 返回 0、`n = 1` 返回 `x`）
- `div_floor_i64(a, b)`、`div_ceil_i64(a, b)`、`mod_floor_i64(a, b)`：有符号向下/向上取整除法与向下取整余数（Python `//`、`%` 语义，`b = 0` 返回 0；`a = -9223372036854775808` 且 `b = -1` 时两个除法返回 `-9223372036854775808`、余数返回 0）
- `binomial_u64(n, k)`、`binomial_u64_or(n, k, fallback)`：无符号 64 位二项式系数（`C(n, k)`，`k = 0` 或 `k = n` 为 1）；`k > n` 或结果超过 u64 最大值返回 `fallback`（无 `_or` 版本返回 0）；
- `permutation_u64(n, k)`、`permutation_u64_or(n, k, fallback)`：无符号 64 位排列数（`P(n, k) = n*(n-1)*...*(n-k+1)`，`k = 0` 为 1）；`k > n` 或结果超过 u64 最大值返回 `fallback`（无 `_or` 版本返回 0）；
- `clamp_u64`
- `min_f64`、`max_f64`、`abs_f64`、`clamp_f64`
- `gcd_u64`
- `min_i64`、`max_i64`、`abs_i64`、`clamp_i64`
- `min_u64`、`max_u64`
- `is_even`、`is_odd`
- `clamp_i32`

## `std.bit`

- `mask(idx)`、`test_bit`、`set_bit`、`clear_bit`、`toggle_bit`
- `is_power_of_two`（u32）、`is_power_of_two_u64`
- `popcount_u32`
- `clz_u32`、`ctz_u32`
- `rotl_u32`、`rotr_u32`、`rotl_u64`、`rotr_u64`
- `popcount_u64`、`clz_u64`、`ctz_u64`
- `bswap_u32`、`bswap_u64`
- `next_power_of_two_u32`、`next_power_of_two_u64(x)`（`x = 0` 返回 `1`；u64 超过 2^63 时返回 `0` 以避免溢出）
- `bit_length_u32(x)`：无符号位数（`0` 返回 `0`，否则 `floor(log2(x))+1`，等价 Python `int.bit_length()`）
- `bit_length_u64(x)`：64 位版本，`0` 返回 `0`，否则 `floor(log2(x))+1`
- `bit_reverse_u32(x)`：按位反转 32 位（位 `i` ↔ 位 `31-i`，两次反转还原）
- `bit_reverse_u64(x)`：按位反转 64 位（位 `i` ↔ 位 `63-i`，两次反转还原）
- `gray_encode_u64(x)`：二进制反射 Gray 码编码，`x ^ (x >> 1)`（逻辑右移，64 位无符号）
- `gray_decode_u64(g)`：Gray 码解码，`gray_encode_u64` 的逆（逐位前缀异或还原，任意 64 位输入含最高位为 1 的值）

## `std.string`

`string` 是内置的不可变 UTF-8 字节串 Copy 类型，字面量 `"text"` 的类型就是 `string`。

- 运行时线程安全（Issue #21）：原生后端生成的字符串 arena（`anl_alloc_or_abort`/`anl_str_free_tracked`/`anl_str_cleanup`）、`bytes` 活跃句柄链表和 `str.pin` 空闲链表由内部原子自旋锁 `@anl_str_lock` 保护，支持 `std.thread` 工作线程与 C ABI `--shared`/`--static` `.so`/归档及 `--anl-shared` `.anl.so` 动态库的并发调用；不可变 `string` 可跨线程只读共享，`str.pin` id 可在 `unpin` 前经 `u64` 往返跨线程 `pinned` 读取，非正 id 的 `pinned`/`unpin` 在解释器与原生后端均安全返回空串/无操作；解释器仍为单线程确定性模型（`thread.spawn` 同步执行）但逐项语义与原生一致。字符串 arena 的清理边界仍是生成 `main` 返回前（须先 join 所有线程），`--shared`/`--static`/`--anl-shared` 库无 `main` 清理，保持进程生命周期语义；`make string-thread-test`（`tests/string_thread_safety_smoke.py`）覆盖并发拼接/比较/slice/替换/分配释放压力、跨线程 pin、C ABI `.so` 与 `.anl.so` 并发宿主、解释器/原生正反例与 ASan/UBSan/LSan。
- `length(s string) -> u64`
- `is_empty(s string) -> bool`
- `equals(a string, b string) -> bool`
- `concat(a string, b string) -> string`
- `substring(s string, start u64, len u64) -> string`（越界时安全截断到字符串末尾）
- `index_of(s string, needle string) -> u64`（未找到返回 `18446744073709551615`）
- `index_of_from(s string, needle string, start u64) -> u64`
- `contains(s string, needle string) -> bool`
- `starts_with(s string, prefix string) -> bool`
- `ends_with(s string, suffix string) -> bool`
- `replace_all(s string, from string, to string) -> string`
- `repeat(s string, n u64) -> string`（单次分配原生实现）
- `trim(s string) -> string`（裁剪 ASCII 空白，不分配）
- `trim_start(s string) -> string`、`trim_end(s string) -> string`
- `to_upper(s string) -> string`、`to_lower(s string) -> string`（ASCII 单次分配）
- `compare(a string, b string) -> i32`（字典序：-1/0/1）
- `equals_ignore_case(a string, b string) -> bool`（ASCII 大小写不敏感比较，仅折叠 A-Z/a-z，非 ASCII 字节精确比较）
- `starts_with_ignore_case(s string, prefix string) -> bool`（ASCII 大小写不敏感前缀判断，空前缀为 true）
- `ends_with_ignore_case(s string, suffix string) -> bool`（ASCII 大小写不敏感后缀判断，空后缀为 true）
- `contains_ignore_case(s string, needle string) -> bool`（ASCII 大小写不敏感子串判断，空 needle 为 true）
- `index_of_ignore_case(s string, needle string) -> u64`（ASCII 大小写不敏感查找首次出现，未找到返回 `18446744073709551615`，空 needle 返回 `0`）
- `index_of_ignore_case_from(s string, needle string, start u64) -> u64`（从字节下标 `start` 起查找，空 needle 在 `start <= len(s)` 时返回 `start`，否则与未找到相同）
- `replace_all_ignore_case(s string, from string, to string) -> string`（ASCII 大小写不敏感替换所有出现，`from` 为空时返回原串，`to` 原样插入）
- `rfind(s string, needle string, start u64) -> u64`（向后查找，未找到返回 U64_MAX）
- `byte_at(s string, idx u64) -> u8`（越界安全返回 0）
- `pin(s string) -> i64`、`pinned(id i64) -> string`、`unpin(id i64)`：通用字符串引用原语（对应 Core `str.pin/str.pinned/str.unpin`）；`pin` 保存 `s` 的不透明引用 id，`pinned` 取回原字符串引用，`unpin` 归还 id 以便复用；id 在 `unpin` 后不得再次使用（AnLang 字符串生命周期覆盖整个程序；解释器在 `pin` 时持有字节副本、`pinned` 返回独立副本、`unpin` 时释放 pin 副本，确保 pin 住来自 `bytes.as_string` 等零拷贝视图的字符串后不会因底层缓冲复用/释放而失效）
- 底层 Core 字符串扫描原语（供 `std.json` 原生 DOM 等内部热路径使用，解释器与原生行为一致）：`str.load_u32_le/str.load_u64_le(s, pos)` 小端读取 4/8 字节，越界返回 0；`str.find_special(s, from, c1, c2, lo, hi)` 返回首个等于 `c1`/`c2` 或 `< lo`/`> hi` 的字节下标，未找到返回 `U64_MAX`（`str.find_special_slow` 为同语义纯标量版本）；`str.parse_digits8(s, pos)` 从 `pos` 解析最多 8 位十进制数字，返回 `(value << 4) | digit_count`，无数字返回 0；`str.scan_quoted(s, from, quote, esc, lo, hi)` 返回首个 `quote` 位置 + 1（正值），或首个 `esc`/越界字节位置 + 1 的负值，未命中返回 0
- 无检查数字解析 Core 原语（需要 `alloc` 效果；前提不满足在原生后端为未定义行为，解释器按合法输入逐字节处理）：`str.count_digits8_unchecked(s, off u64) -> u64` 从 `s[off..off+8]`（前提 `off + 8 <= str.len(s)`）统计开头连续 ASCII 数字（`0x30..0x39`）的个数（0..8），遇非数字立即停止；`str.parse_digits8_unchecked(s, off u64, count u64) -> u64` 把从 `off` 起 `count` 个数字（前提 `off + count <= str.len(s)`、`1 <= count <= 8` 且全部为数字）解析为 `u64`。原生后端对两者都使用 64 位 `align 1` load + SWAR 判定/打包（`parse` 用按 `count` 左移对齐字节与甜点乘数完成 8 字节打包，剩余不足 8 字节时走无调用内联标量循环），不调用 helper；`count_digits8` 仅约十余条整数指令，`parse_digits8` 无除法/分支表。
- 无检查热路径 Core 字符串原语（调用方保证前提，违反前提在原生后端为未定义行为，解释器安全兜底返回 0/截断）：`str.load_u64_le_unchecked(s, off u64) -> u64`、`str.load_u32_le_unchecked(s, off u64) -> u32`、`str.load_u16_le_unchecked(s, off u64) -> u32`（零扩展 16 位小端值）分别要求 `off + 8/4/2 <= str.len(s)`；`str.byte_at_unchecked(s, off u64) -> u32` 要求 `off < str.len(s)`；`str.slice_unchecked(s, start u64, end u64) -> string` 返回 `s[start:end)` 的零拷贝视图，要求 `start <= end <= str.len(s)`。原生后端直接生成 `getelementptr` + `align 1` load（无边界分支/default/helper 调用），`str.slice_unchecked` 只做指针偏移与长度减法；均需要 `alloc` 效果。
- `parse_u64(s)` / `parse_u64_or(s, fallback)`（十进制解析，失败返回 0/fallback）
- `replace_first(s, from, to)`（只替换首次出现）
- ASCII 字符谓词：`is_digit(c u8)`、`is_alpha`、`is_alnum`、`is_space`、`is_upper`、`is_lower`
- `trim_chars(s, chars)`、`trim_start_chars`、`trim_end_chars`（按字符集合裁剪首尾）
- `parse_i64_or(s, fallback)`（有符号十进制解析，溢出/非法返回 fallback）
- `parse_hex_u64_or(s, fallback)`（无 0x 前缀十六进制解析，溢出/非法返回 fallback）
- `parse_u64_radix_or(s, base, fallback)` / `parse_u64_radix(s, base)`（2..36 进制无符号解析，字母大小写等价，空串/非法 base/非法字符/溢出返回 fallback，便捷版返回 0）
- `parse_i64_radix_or(s, base, fallback)` / `parse_i64_radix(s, base)`（2..36 进制有符号解析，支持可选单个前导 `-`，字母大小写等价，不接受 `+`/空白，空串/非法 base/非法字符/溢出返回 fallback，便捷版返回 0）
- `edit_distance(a string, b string) -> u64`（字节级 Levenshtein 编辑距离：按原始字节比较，插入/删除/替换各计 1，UTF-8 多字节按字节计距；对称，空串与空串返回 0，空串与非空返回另一串字节长度）；`hamming_distance_or(a string, b string, fallback u64) -> u64`（等长时返回逐字节不同的位置数，长度不等返回 fallback）；纯 AnLang；
- `format_f64(x)`（默认 6 位小数格式化）
- `split_whitespace_count(s)`、`split_whitespace_part(s, idx)`（返回第 idx 个空白分隔词）；
- `line_count(s)`、`line_part(s, idx)`；
- `count_occurrences(s, needle)`
- `find_last(s, needle)`
- `format_u64(x)`（原生无符号十进制格式化，`str.from_u64`）
- `format_i64(x)`（原生有符号十进制格式化，`str.from_i64`）
- `pad_left(s, width, pad)`、`pad_right(s, width, pad)`
- 字符串内存分配 helper 现在检查溢出和 `malloc` 失败，异常路径 abort。
- `split_count(s string, sep string) -> u64`
- `split_part(s string, sep string, index u64) -> string`（越界返回空串）
- `split_into(s string, sep string, out (slice-mut frame string), cap u64) -> u64`（写入调用方数组，返回写入数量）
- `join_parts(parts (slice frame string), sep string) -> string`
- `uuid_is_valid(s string) -> bool`：严格校验 UUID 文本（36 字符 `8-4-4-4-12` 短横线规范形式或 32 字符无短横线十六进制形式，大小写均可，不接受花括号、`urn:uuid:` 前缀、冒号分隔或任何空白），合法返回 true；
- `uuid_canonical_or(s string, fallback string) -> string`：同上口径校验合法 UUID 文本，返回小写 36 字符短横线规范形式，非法返回 fallback；
- `uuid_format(hi u64, lo u64) -> string`：由大端 128 位两半（hi 为高 64 位、lo 为低 64 位）格式化小写短横线规范 UUID 文本；
- `uuid_version_or(s string, fallback u64) -> u64`：合法 UUID 文本返回版本半字节（32 位十六进制串第 13 位，值 0..15），非法返回 fallback；
- `strip_prefix_or(s string, prefix string, fallback string) -> string`：若 `s` 以字节前缀 `prefix` 开头则返回去掉该前缀后的剩余串（空前缀返回原串），否则返回 fallback；
- `strip_suffix_or(s string, suffix string, fallback string) -> string`：若 `s` 以字节后缀 `suffix` 结尾则返回去掉该后缀后的剩余串（空后缀返回原串），否则返回 fallback；
- `print_string(s)` / `println_string(s)`

对应表面表达式为 `(str.concat a b)`、`(str.slice s start len)`；字符串字面量和字符串变量都是 `string` 类型。

## `std.simd`

`u8x16` / `u8x32` 向量扫描与查表助手（纯 AnLang 实现，底层使用 Core `simd.*` 原语）。所有函数标注 `(effects alloc)` 作为保守效果声明，当前实现不分配内存。`u8x32` 对应 32 字节（AVX2 `ymm`）向量；`--cpu` 控制后端目标特性（见 `docs/LLVM_BACKEND.md`）。

- `find_any(s string, set string, from u64) -> u64`：从字节下标 `from` 起查找第一个属于 `set` 字节集合的位置；找不到、`from >= len(s)` 或 `set` 为空返回 `U64_MAX`。`set` 长度 1..8 时使用 16 字节块 SIMD 快路径（`load_str16` + 逐字节 `splat_u8`/`eq`/`or` 合并 + `movemask` + `ctz_u32`），尾部不足 16 字节走标量；`set` 长度大于 8 时回退 `scalar_find_any`。
- `find_byte(s string, b u32, from u64) -> u64`：按单个字节值（只使用 `b & 0xFF`）查找首个位置；SIMD 块 + 标量尾部，找不到/`from >= len(s)` 返回 `U64_MAX`。
- `count_byte(s string, b u32) -> u64`：统计字节 `b & 0xFF` 出现次数（SIMD 块用 `movemask` + `popcount_u32`，尾部标量）。
- `scalar_find_any(s string, set string, from u64) -> u64`：纯标量参考实现，语义与 `find_any` 相同，供测试对照和基准比较。
- `splat_u8_32(b u32) -> u8x32`：把 `b & 0xFF` 广播到 32 字节（Core `simd.splat_u8_32`）。
- `load_str32(s string, off u64) -> u8x32`：从 `off` 读取 32 字节，越界位置补 0（Core `simd.load_str32`，越界安全）。
- `load_str16_unchecked(s string, off u64) -> u8x16`、`load_str32_unchecked(s string, off u64) -> u8x32`：未检查 SIMD 载入（Core `simd.load_str16_unchecked`/`simd.load_str32_unchecked`）。调用者必须保证 `off + 16 <= str.len(s)`（或 `off + 32 <= str.len(s)`）；原生后端直接发射一条对齐无关的 `load <N x i8>, align 1`（x86 上为 `movdqu`/`vmovdqu`），不做越界分支或补零，越界属未定义行为；解释器仍安全地按越界补 0 处理。合法偏移下结果与 `load_str16`/`load_str32` 完全一致。
- `shr_u8_16(v u8x16, n u32) -> u8x16`、`shr_u8_32(v u8x32, n u32) -> u8x32`：逐字节逻辑右移（Core `simd.shr_u8`）；每个字节独立移入 0，`n` 可为运行时值或常量，`n >= 8` 时所有字节结果为 0。原生后端生成 `lshr <N x i8> %v, splat(n)` 并在 `n >= 8` 时选择零向量（x86 降为 16 位移位加掩码）；解释器逐字节实现。
- `shl_u8_16(v u8x16, n u32) -> u8x16`、`shl_u8_32(v u8x32, n u32) -> u8x32`：逐字节逻辑左移（Core `simd.shl_u8`），语义同 `shr_u8_*`；可与 `simd.shuffle_u8`、`simd.and` 组合做 nibble 查表分类（`lo = shuffle(tbl_lo, and(v, 0x0F))`、`hi = shuffle(tbl_hi, shr_u8(v, 4))`）。
- `shuffle_u8_16(v u8x16, mask u8x16) -> u8x16`、`shuffle_u8_32(v u8x32, mask u8x32) -> u8x32`：按字节查表（`pshufb`/AVX2 `vpshufb`，32 字节按两个 128 位 lane 独立查表）；`mask` 字节最高位为 1 时输出 0，否则输出 `v` 对应 lane 内 `mask & 15` 位置的字节（Core `simd.shuffle_u8`）。基线 `--cpu baseline` 构建会降级为等价的标量 IR helper；`x86-64-v2` 使用 SSE3 `pshufb`，`x86-64-v3`/`native` 使用 AVX2 `vpshufb`。
- Core SIMD 算术原语（表面表达式直接可用，需要 `alloc` 效果）：`simd.sub_u8_16(v u8x16, k u32) -> u8x16`、`simd.sub_u8_32(v u8x32, k u32) -> u8x32` 逐字节计算 `(b - (k & 0xFF)) & 0xFF`（回绕）；`simd.add_u8_16(v u8x16, k u32) -> u8x16`、`simd.add_u8_32(v u8x32, k u32) -> u8x32` 逐字节计算 `(b + (k & 0xFF)) & 0xFF`（回绕）。`k` 可为常量或运行时 `u32` 值；原生后端生成 `sub/add <N x i8> %v, splat(k)`（`--cpu native`/AVX2 下为单条 `vpsubb`/`vpaddb`，baseline 降为 SSE2/标量实现），解释器逐字节实现；可与 `simd.gt` 组合成 `(v - 0x20) > 0x5E` 两指令范围掩码。通用 Core 指令名为 `simd.sub_u8`/`simd.add_u8`（宽度由向量操作数决定）。
- `find_byte32(s string, b u32, from u64) -> u64`、`count_byte32(s string, b u32) -> u64`、`find_any32(s string, set string, from u64) -> u64`：`u8x32` 版本的按字节查找/计数，块大小 32 字节，尾部走标量；返回值语义与 `find_byte`/`count_byte`/`find_any` 一致。
- `u8x16`/`u8x32` 类型只允许被 Core `simd.*` 内建产出和消费；普通算术、比较、打印、`const` 以及结构体/枚举字段类型均会报类型错误（`E_TYPE_INVALID`/`E_TYPE_MISMATCH`）。
- 示例：`(import "../../lib/std/simd.anl" (only find_any find_any32 find_byte find_byte32 count_byte count_byte32 scalar_find_any splat_u8_32 load_str32 load_str16_unchecked load_str32_unchecked shr_u8_16 shr_u8_32 shl_u8_16 shl_u8_32 shuffle_u8_16 shuffle_u8_32))`。

## `std.testing`

- `assert(cond bool)`：条件为假时 abort；
- `assert_eq_u32`、`assert_ne_u32`、`assert_eq_u64`、`assert_ne_u64`、`assert_eq_bool`、`assert_eq_string`；
- `assert_true`、`assert_false`、`assert_eq_i32`、`assert_eq_i64`、`assert_lt_u32`、`assert_le_u32`、`assert_gt_u32`、`assert_ge_u32`；
- 调用这些函数需要 `abort` 效果，测试失败时程序以失败路径终止。

## `std.array`

共享切片参数类型为 `(slice frame T)`，可变切片为 `(slice-mut frame T)`。

- `(with-slice ARR START LEN S BODY)` / `(with-slice-mut ...)` 支持运行期求值的整数 `START`/`LEN` 边界（也接受非负十进制字面量）；运行期越界、负值或溢出统一触发确定性 trap `anl trap: E_CONTROL_FLOW: slice bounds out of range`（退出码 70，解释器与 LLVM 原生后端一致），`LEN == 0` 与 `START == len(ARR)` 的零长度切片合法；详见 `docs/ANL_FORMAT.md` §6.1。
- `sum_u32(s (slice frame u32)) -> u64`
- `count_u32(s, value) -> u64`
- `contains_u32(s, value) -> bool`
- `max_u32_or(s, fallback) -> u32`
- `min_u32_or(s, fallback) -> u32`
- `first_u32(s, fallback) -> u32`
- `last_u32(s, fallback) -> u32`
- 这些读操作使用 Core 原生 `slice.sum_u32` / `slice.count_u32` / `slice.max_u32` 内建，LLVM 后端生成一次原生循环而不是逐元素 bounds-result 分支
- `set_at_u32(s (slice-mut frame u32), idx u64, value u32) -> bool`：使用原生 `slice.set_u32`，越界返回 `false`
- `fill_u32(s (slice-mut frame u32), n u64, value u32) -> unit`：使用原生 `slice.fill_u32` 仅填充前 n 个元素（超出切片长度会安全截断）
- `copy_u32(dst (slice-mut frame u32), src (slice frame u32), n u64) -> unit`：使用原生 `slice.copy_u32`，按两边长度安全截断后复制
- `swap_u32(s (slice-mut frame u32), i u64, j u64) -> bool`：原生 `slice.swap_u32`，越界返回 `false`
- `reverse_u32(s)`：原生 `slice.reverse_u32` 原地反转
- `sort_u32(s)`：原生 `slice.sort_u32` 原地升序排序
- `index_of_u32(s, value) -> u64`、`last_index_of_u32(s, value) -> u64`（未找到 U64_MAX）
- `binary_search_u32(s, value) -> u64`（升序切片二分查找）
- `rotate_left_u32(s, n)`、`rotate_right_u32(s, n)`（原生原地旋转）

示例：

```text
(import "../../lib/std/string.anl" (only length equals println_string))
(import "../../lib/std/array.anl" (only sum_u32 contains_u32))
```

运行 `examples/stdlib/demo.anl` 可以查看字符串和数组操作的完整示例。

## 新增补充 API（v0.1）

- `std.array`: `min_u32_or`, `last_u32`, `sort_u32`, `reverse_u32`, `swap_u32`, `index_of_u32`, `last_index_of_u32`, `binary_search_u32`, `rotate_left_u32`, `rotate_right_u32`, `fill_u32`（仅前 n 项）, `set_at_u32`（原生边界检查）
- `std.string`: `trim_start`, `trim_end`, `to_upper`, `to_lower`, `compare`, `rfind`, `byte_at`, `parse_u64`, `parse_u64_or`, `format_u64`, `format_i64`, `pad_left`, `pad_right`, `count_occurrences`, `find_last`
- `std.math`: `gcd_u64`, `min_i64`, `max_i64`, `abs_i64`, `clamp_i64`, `clamp_u64`, `pow_u64`, `min_f64`, `max_f64`, `abs_f64`, `clamp_f64`, `sqrt_f64`, `floor_f64`, `ceil_f64`, `trunc_f64`, `is_prime_u32`, `factorial_u64`
- `std.bit`: `popcount_u64`, `clz_u64`, `ctz_u64`, `rotl_u64`, `rotr_u64`, `bswap_u32`, `bswap_u64`, `next_power_of_two_u32`, `next_power_of_two_u64`, `is_power_of_two_u64`, `bit_reverse_u32`, `bit_reverse_u64`
- `std.testing`: `assert`, `assert_eq_u32`, `assert_ne_u32`, `assert_eq_u64`, `assert_eq_bool`, `assert_eq_string`
- 字符串原生 helper 统一检查分配失败；`str.repeat/concat/join/replace` 检查长度溢出。

## `std.fmt` 与 stderr（v0.1 补充）

- `std.io`: `eprint_*` / `eprintln_*`（`u8/u16/u32/i32/u64/i64/f32/f64/bool/string`），写入 stderr；
- `.anl` 内建 `(eprint x)` / `(eprintln x)`；
- `str.from_u64_hex` 与 `std.string.format_hex_u64(x)`：原生十六进制格式化（小写）；
- `std.fmt`: `decimal_u64`、`decimal_i64`、`hex_u64`、`boolean`。
- `std.fmt`: `binary_u64(x)`、`octal_u64(x)`、`binary_u64_padded(x, width)`：最小二进制/八进制表示（`x = 0` 返回 `0`），`binary_u64_padded` 左侧补 `0` 到 width（不截断）。
- `std.fmt`: `grouped_u64(x)`、`grouped_i64(x)`：十进制表示每 3 位从右插入逗号分组（如 `1234567` → `1,234,567`），负数保留 `-` 且符号不参与分组。
- `std.fmt`: `radix_u64(x, base)`、`radix_u64_upper(x, base)`：任意进制 2..36 最小表示（小写/大写字母，`x = 0` 返回 `0`，非法 base 返回空串）。
- `std.fmt`: `radix_i64(x, base)`、`radix_i64_or(x, base, fallback)`：有符号 i64 任意进制 2..36 最小表示（小写字母，负数前缀 `-`，`i64` 最小值不溢出；`radix_i64` 非法 base 返回空串，`radix_i64_or` 非法 base 返回 fallback）；纯 AnLang；

## `std.fs` 与 `stdin`（文件 I/O）

`std.fs`:
- `read_file(path) -> string`（整个文件；失败返回空串）
- `write_file(path, content) -> bool`（覆盖写入）
- `append_file(path, content) -> bool`（追加）
- `exists(path) -> bool`
- `open_read(path)` / `open_write(path)` / `open_append(path)` / `open_read_write(path) -> i64`（返回文件句柄，失败返回 -1）
- `read(fd, n) -> string`
- `write(fd, data) -> i64`
- `flush(fd)` / `close(fd) -> i64`
- `seek(fd, offset, whence) -> i64`（whence: 0=SET,1=CUR,2=END），以及 `seek_set/seek_cur/seek_end`
- `remove(path) -> bool`、`rename(old, new) -> bool`、`size(path) -> i64`（失败 -1）
- `mkdir(path) -> bool`、`rmdir(path) -> bool`
- `read_file_or(path, fallback) -> string`、`copy_file(src, dst) -> bool`
- `last_error() -> i64`：最近一次文件操作失败的 POSIX errno；
- 原始 fd 随机访问、持久化、权限、文件锁与原子替换：见下文「std.fs 随机访问、持久化、权限、文件锁与原子替换（Issue #13）」（`open_rw`/`open_exclusive`/`open_dir`/`open_append_raw`/`close_fd`/`read_fd`/`write_fd`/`append_fd`/`pread`/`pwrite`/`truncate`/`ftruncate`/`fsync`/`fdatasync`/`sync_dir`/`fchmod`/`chown`/`fchown`/`flock`/`fcntl_lock`/`lock_*`/`atomic_write*` 及对应 `*_result`）；这些函数操作 `std.os` 原始 OS fd，**不得**与返回 `FILE*` 句柄的 `open_read`/`open_write`/`open_append`/`open_read_write`/`read`/`write`/`flush`/`close`/`seek` 混用；
- 异步文件 IO：见下文「异步文件 IO API（纯 AnLang 线程池，Issue #13）」（`async_pool_new`/`async_read_file`/`async_write_file`/`async_job_*`/`async_pool_*`，`effects alloc task` 或 `io alloc task`）；
- `std.errno` 常量函数：完整 Linux/通用 POSIX errno 集合（`ok/eperm/enoent/.../ehwpoison/eftype`，数值与 `asm-generic/errno*.h` 一致，含 `eagain`/`ewouldblock`、`edeadlk`/`edeadlock`、`euclean`/`efscorrupted` 等别名），以及 `name(code i64) -> string`（返回符号名如 `"EAGAIN"`，未知值返回 `"UNKNOWN"`，均无副作用）

`std.io`:
- `stdin_read(n) -> string`
- `stdin_read_line() -> string`（去掉行尾 `\n`/`\r`，EOF 返回空串）
- `stdin_read_all() -> string`

Core 内建：`file.open/read/write/flush/close/seek/read_all/write_all/append_all/exists` 与 `stdin.read/read_line/read_all`，效果均为 `io`，解释器和 LLVM 后端行为一致。

## `std.args` 与 `std.env`（命令行参数和环境变量）

- `std.args`: `count() -> u64`、`get(i u64) -> string`（越界返回空串）、`get_or(i, fallback)`
- `std.env`: `get(name) -> string`（不存在返回空串）、`get_or(name, fallback)`、`has(name) -> bool`、`set(name, value) -> bool`、`unset(name) -> bool`、`remove(name) -> bool`（`unset` 别名，便于按移除语义调用）、`count() -> u64`、`entry(i u64) -> string`（第 `i` 项 `KEY=VALUE`，越界返回空串）、`name(i u64) -> string`、`value(i u64) -> string`（按 `entry(i)` 的首个 `=` 切分，越界或格式异常返回空串）
- Core 内建：`args.count`、`args.get`、`env.get`、`env.has`、`env.set`、`env.unset`、`env.count`、`env.entry_at`，效果为 `io`；
- `env.count` / `env.entry_at(i u64)` 直接遍历当前进程环境（顺序由宿主 OS 决定，不保证与插入顺序一致；环境可变期间不保证快照稳定；`KEY=VALUE` 中不含 NUL，`entry_at` 越界返回空串）；解释器与原生行为一致；
- 解释器传参: `anlangc run program.anl -- arg1 arg2`；
- 原生运行: `anlangc native-run program.anl arg1 arg2` 或直接运行生成的可执行文件；
- `args.get(0)` 返回第一个用户参数（不包含程序自身路径），解释器和原生行为一致。

- `std.fmt` 补充：`decimal_f64(x, precision)`、`hex_padded(x, width)`、`i64_padded(x, width, pad, right_align)`、`pad_left`、`pad_right`、`u64_padded`；
- `std.string.format_f64_prec(x, precision)` 与 Core `str.from_f64`：原生/解释器 `%.*f` 精度格式化。

## `std.vec`（动态 `u32` 向量，Issue #2 起步）

- `new(cap u64) -> i64`：创建动态向量（初始容量至少 4；返回句柄）；
- `push(h, v u32) -> bool`：追加元素，自动扩容（realloc）；
- `len(h) -> u64`；
- `get_or(h, i u64, fallback u32) -> u32`：越界返回 fallback；
- `set(h, i, v) -> bool`：越界返回 false；
- `pop(h) -> u32`（空返回 0）；
- `reserve(h, cap) -> bool`；
- `contains(h, val) -> bool`；
- `sum(h) -> u64`；
- `reverse(h)`（原地反转）；
- `sort(h)`（原地升序插入排序）；
- `insert(h, idx, val) -> bool`（在 idx 插入并右移尾部）；
- `fill(h, val)`（填充所有现有元素）；
- `capacity(h) -> u64`、`shrink_to_fit(h) -> bool`；
- `resize(h, new_len, fillv) -> bool`（扩容填充 / 缩容弹出）；
- `remove_at(h, idx, fallback) -> u32`（交换删除，越界返回 fallback）；
- `clear(h)`（长度归零）；
- `free(h)`：释放数据与句柄；
- `append_str(h i64, s string) -> bool`（一次调用批量追加字符串的全部字节，每个字节占一个 u32 元素；Core `vec.append_str_u32`）；
- `slice_to_string(h i64, start u64, len u64) -> string`（把 `u32` 字节元素的安全截断区间复制为新字符串；Core `vec.slice_to_string_u32`）；
- `append6(h, a,b,c,d,e,f u32) -> bool`（单次调用追加 6 个 u32；Core `vec.append_u32_6`）；
- `append2(h, a,b u32) -> bool`（单次调用追加 2 个 u32；Core `vec.append_u32_2`）；
- `pop2(h) -> i64`（弹出末尾 2 个 u32，打包为低 32 位=前一个元素、高 32 位=后一个元素；长度不足 2 返回 0；Core `vec.pop_u32_2`）；
- `set3(h, idx u64, a,b,c u32) -> bool`（要求 `idx + 3 <= len`，一次写入 3 个连续 u32；Core `vec.set_u32_3`）；
- `append5(h, a,b,c,d,e u32) -> bool`（单次调用追加 5 个 u32；Core `vec.append_u32_5`）；
- `set2(h, idx u64, a,b u32) -> bool`（要求 `idx + 2 <= len`，一次写入 2 个连续 u32；Core `vec.set_u32_2`）；
- `copy_within(h, dst u64, src u64, n u64) -> bool`：在 `u32` 向量内做 `memmove` 语义的区间拷贝（支持重叠，`dst == src` 为无操作）；按元素下标检查 `dst + n <= len` 且 `src + n <= len`（`n == 0` 时要求 `dst <= len`、`src <= len`），越界返回 `false` 且不修改数据；对应 Core `vec.copy_within_u32`（原生后端调用 LLVM `llvm.memmove`）。
- `fill_range(h, dst u64, value u32, n u64) -> bool`：把从 `dst` 开始的 `n` 个元素设为 `value`；要求 `dst + n <= len`，越界返回 `false` 且不修改数据；对应 Core `vec.fill_u32`。
- `lower_bound(h, key u32) -> u64`（升序向量中第一个 >= key 的下标，均小于 key 或空向量返回 len）；
- `upper_bound(h, key u32) -> u64`（升序向量中第一个 > key 的下标，均不大于 key 或空向量返回 len）；
- `count_equal(h, key u32) -> u64`（升序向量中等于 key 的元素个数）；
- `index_of(h, val u32) -> u64`（线性查找首次出现的下标，未找到返回 len）；`last_or(h, fallback u32) -> u32`（末元素，空向量返回 fallback）；`remove_first(h, val u32) -> bool`（删除首次匹配并保持剩余元素相对顺序，不存在返回 false）；
- `swap(h, i, j) -> bool`（交换下标 i 与 j 的元素；任一下标越界返回 false 且不修改，i == j 且合法时无操作返回 true）；`extend(h, other) -> bool`（把 other 的全部元素按顺序追加到 h；h 与 other 为同一句柄时只追加原长度快照的元素一次，原子数翻倍；空 other 无操作返回 true；任一 push 失败返回 false 并保留已追加前缀）；`is_sorted(h) -> bool`（判断是否非降序排列，空向量与单元素返回 true）；
- `rotate_left(h, k) -> unit`（原地左旋 k 位，k 按 len 取模；空向量/单元素无操作）；`rotate_right(h, k) -> unit`（原地右旋 k 位，k 按 len 取模；空向量/单元素无操作）；
- `dedup(h) -> u64`（原地删除相邻重复元素，保留每组首个元素与相对顺序，返回被删除的元素个数；空向量/单元素/无相邻重复返回 0）；`is_deduped(h) -> bool`（判断向量是否不存在相邻相等元素，空向量与单元素返回 true；不修改向量）；
- `binary_search(h, key u32) -> i64`（升序向量中二分查找 key，存在返回第一个等于 key 的下标，不存在或空向量返回 -1；不修改向量）；`insert_sorted(h, val u32) -> bool`（按 lower_bound 位置插入 val 保持非降序，重复元素插在已有相等元素之前；成功返回 true，失败返回 false）；
- 对应 Core 内建 `vec.new_u32/push_u32/len_u32/get_u32/set_u32/pop_u32/clear_u32/reserve_u32/capacity_u32/shrink_u32/swap_u32/to_string_u32/free_u32/append_str_u32/slice_to_string_u32/append_u32_6/append_u32_2/append_u32_5/append_u32_4/pop_u32_2/set_u32_3/set_u32_2/replace_u32_2/write_u32_5/exchange_u32_2/set_len_u32/copy_within_u32/fill_u32`，需要 `alloc` 效果，解释器与原生行为一致（其中 `replace_u32_2/exchange_u32_2` 返回被覆盖的两个旧值打包为低/高 32 位 i64，失败返回 0；`exchange_u32_2` 按容量检查；`write_u32_5` 只保证容量并按索引写入、不修改长度，`set_len_u32` 在容量内设置长度）。
- 无检查热路径 Core 向量原语：`vec.get_u32_unchecked(h, idx u64) -> u32`、`vec.set_u32_unchecked(h, idx u64, v u32) -> bool`、`vec.append_u32_unchecked(h, v u32) -> bool`、`vec.append_u32_4_unchecked(h, a,b,c,d u32) -> bool`、`vec.append_u32_5_unchecked(h, a,b,c,d,e u32) -> bool`。读写前提为 `idx < vec.len(h)`，追加前提为容量足够（可先用 `vec.reserve_u32(h, len(h) + extra)` 预留绝对容量；`reserve_u32` 参数是目标容量而非增量）。跳过下标/容量检查，原生后端直接指针运算 + load/store（`append_u32_4_unchecked`/`append_u32_5_unchecked` 用两条小端 8 字节 store 打包前 4 个 u32，5 元素版再发一条 4 字节 store，并更新 len）；无效句柄返回 0/false；均需要 `alloc` 效果。
- `vec.data_addr_u32(h i64) -> u64`：返回 `vec<u32>` 当前数据区首字节的原始地址（元素 4 字节对齐，可配合 Core `ptr.from_u64`/`ptr.offset`/`ptr.load`/`ptr.store` 在 `unsafe` 块中直接访问元素）；无效句柄（`h <= 0`）返回 0。任何可能导致重新分配或迁移数据区的操作（`push`/`append`/`reserve`/`shrink`/`free` 等）之后旧地址立即失效，调用方应先 `vec.reserve_u32` 预留足够容量再取地址。原生后端只做一次头字段数据指针加载（无效句柄分支返回 0）；解释器把缓冲数据映射进模拟地址空间并返回模拟地址（与 `vec.get_u32/set_u32` 共享底层缓冲），因此解释器与原生测试都可用 `ptr.load/store` 对照 `vec.get_u32/set_u32`；需要 `alloc` 效果。

- 紧凑字节缓冲 Core 内建（供 `std.json` 写入路径等热路径使用，解释器与原生行为一致）：`bytes.new(cap u64) -> i64`（容量不足自动增长，底层数据按字符串跟踪并在程序退出时统一释放）、`bytes.append_u8(h, b u32) -> bool`、`bytes.append2_u8(h, a, b u32) -> bool`、`bytes.append_str(h, s string) -> bool`、`bytes.append_range(h, s, start, end) -> bool`、`bytes.append_range_u8(h, s, start, end, b) -> bool`、`bytes.append_range2_u8(h, s, start, end, a, b) -> bool`（后三者对 `[start, end)` 做安全截断，空区间仅追加尾部字节）、`bytes.get_u8(h, idx u64, fallback u32) -> u32`（`idx >= len` 或无效句柄返回 fallback）、`bytes.set_u8(h, idx u64, v u32) -> bool`（只写入 `v & 0xFF`；越界或无效句柄返回 `false` 且不修改）、`bytes.copy_within(h, dst u64, src u64, n u64) -> bool`（按字节 `memmove` 语义，允许重叠；`dst == src` 无操作；要求 `dst <= len`、`src <= len`、`n <= len - src`、`n <= len - dst`，`n == 0` 且 `dst`/`src <= len` 返回 `true`；越界返回 `false` 且不修改；原生后端调用 `@llvm.memmove.p0.p0.i64`）、`bytes.slice_to_string(h, start u64, len u64) -> string`（对 `[start, start+len)` 做安全截断并复制为独立字符串，空区间或无效句柄返回 `""`）、`bytes.as_string(h, start u64, len u64) -> string`（零拷贝视图，直接指向缓冲内部并做同样安全截断；仅在下一次修改该 bytes 句柄（含扩容/`reserve`）或 `free` 之前有效，不得逃逸或长期保存）、`bytes.truncate(h, newlen u64) -> bool`（`newlen <= len` 时把长度设为 `newlen` 并返回 `true`，否则返回 `false` 且不修改）、`bytes.reserve(h, cap u64) -> bool`（确保容量至少为 `cap`，已足够时不收缩并返回 `true`，保留现有长度与内容；无效句柄/溢出/分配失败返回 `false`）、`bytes.xor_pattern(h, off u64, len u64, pat string) -> bool`（对 `[off, off+len)` 原地执行 `h[off+i] ^= pat[i % str.len(pat)]`；要求 `off <= len(h)` 且 `len <= len(h) - off`（防溢出），否则返回 `false` 且不修改；`len == 0` 或空图案为无操作并返回 `true`；原生后端 helper 标记 `alwaysinline`，对 `str.len(pat)` 为 1/4/16 时预展开一次 32 字节图案向量（`<32 x i8>`，AVX2 下为 `vpxor`/`vxorps %ymm`），热循环每迭代处理 128 字节（4 路独立 32 字节 load/xor/store），随后 32 字节向量循环与标量尾部；其余图案走标量循环；解释器逐字节执行）、`bytes.xor_pattern_unchecked(h, off u64, len u64, pat string) -> bool`（调用者需保证 `off + len <= len(h)`，跳过边界检查但保持与安全版相同的 XOR 语义；无效句柄返回 `false`；`len == 0` 或空图案返回 `true`；用于已校验热路径）、`bytes.set_len(h, n u64) -> bool`（`n <= capacity(h)` 时把逻辑长度设为 `n`，增长部分填 0、缩短即截断，返回 `true`；否则返回 `false` 且不修改）、`bytes.capacity(h) -> u64`（返回当前容量，无效句柄返回 0）、`bytes.load_u32_le(h, off u64, default u64) -> u64`（从 `off` 读 4 字节小端并零扩展为 `u64`；`off + 4 > len(h)` 或无效句柄返回 `default`）、`bytes.store_u32_le(h, off u64, v u32) -> bool`（向 `off` 写入 4 字节小端值 `v`；`off + 4 > len(h)` 或无效句柄返回 `false` 且不修改）、`bytes.copy_from_str(h, dst u64, s string, start u64, end u64) -> bool`（把 `s[start:end)` 覆盖写到 `h` 的 `dst` 起；`end = min(end, str.len(s))`、`start = min(start, end)` 安全截断，`n = end - start`；要求 `dst <= len(h)` 且 `n <= len(h) - dst`，否则返回 `false` 不写入；`n == 0` 且 `dst <= len(h)` 返回 `true`；原生后端调用 `llvm.memmove`）、`bytes.load_u64_le(h, off u64, default u64) -> u64`（从 `off` 读 8 字节小端；`off + 8 > len(h)` 或无效句柄返回 `default`）、`bytes.store_u64_le(h, off u64, v u64) -> bool`（向 `off` 写入 8 字节小端；`off + 8 > len(h)` 或无效句柄返回 `false` 且不修改）、`bytes.len(h) -> u64`、`bytes.is_live(h i64) -> bool`（仅检查 `h` 是否为当前存活 `bytes` 句柄，不解除引用；无效/已释放/伪造或非 bytes 句柄返回 `false`；需要 `alloc` 效果）、`bytes.zeroize(h i64) -> bool`（安全清零原语：对存活句柄当前长度及完整容量逐字节执行 volatile 写 0，长度保持不变并返回 `true`；无效/已释放句柄返回 `false` 且不解引用；解释器与原生行为一致；需要 `alloc` 效果）、`bytes.data_addr(h) -> u64`（返回当前数据区首字节原始地址；无效句柄返回 0；任何可能重新分配/迁移缓冲的操作（`append*`/`reserve`/`free` 等）之后地址失效，调用前可先 `bytes.reserve` 固定容量；原生后端为一次数据指针加载，解释器把缓冲数据映射进模拟地址空间并返回模拟地址，可配合 `ptr.from_u64`/`ptr.load/store` 访问字节；需要 `alloc` 效果）、`bytes.to_string(h) -> string`（独立副本）、`bytes.take_string(h) -> string`（零拷贝转移缓冲所有权，之后不得再写入该句柄）、`bytes.free(h)`；无检查热路径原语：`bytes.copy_within_unchecked(h, dst u64, src u64, len u64) -> bool`（前提 `dst + len <= len(h)` 且 `src + len <= len(h)`，跳过边界检查直接 `llvm.memmove`；无效句柄返回 `false`）、`bytes.copy_from_str_unchecked(h, dst u64, s string, start u64, len u64) -> bool`（把 `s[start:start+len)` 拷贝到 `h[dst:dst+len)`，前提 `dst + len <= len(h)` 且 `start + len <= str.len(s)`；无效句柄返回 `false`）、`bytes.load_u64_le_unchecked(h, off u64) -> u64` 与 `bytes.store_u64_le_unchecked(h, off u64, v u64) -> bool`（前提 `off + 8 <= len(h)`；原生后端直接指针运算 + `align 1` load/store，无检查分支；无效句柄/越界为未定义行为）、`bytes.slice_to_string_unchecked(h, off u64, len u64) -> string`（前提 `off + len <= len(h)`，零拷贝视图直接指向缓冲内部，有效性与 `bytes.as_string` 相同）；上述无检查原语均需要 `alloc` 效果。原始内存桥接原语（均要求 `unsafe` 上下文——写在 `unsafe` 块中或 `(safety unsafe)` 函数内——并需要 `alloc` 效果，解释器与原生行为一致）：`bytes.new_from_raw(p (rawptr u8), len u64) -> i64`（把 `p[0..len)` 的 `len` 字节复制进新建的独立拥有 bytes 句柄；接受 `(rawptr-mut u8)` 单向弱化；`len == 0` 返回与 `bytes.new(0)` 相同的有效空句柄且不要求 `p` 非空；`p` 为 null 且 `len > 0`、`len > (1<<48)`、地址无效或分配失败返回 `0`）、`bytes.append_raw(h i64, p (rawptr u8), len u64) -> bool`（把 `p[0..len)` 追加到 `h` 末尾，容量不足自动扩容；无效 `h` 或 `p == null && len > 0` 或 `len` 过大返回 `false` 且不修改；`len == 0` 且 `h` 有效返回 `true`）、`bytes.copy_to_raw(h i64, src_off u64, dst (rawptr-mut u8), len u64) -> bool`（把 `h[src_off .. src_off+len)` 写入 C 内存 `dst[0..len)`；要求 `src_off <= len(h)` 且 `len <= len(h) - src_off`（防溢出），否则返回 `false` 且不写入；`dst == null && len > 0` 返回 `false`；`len == 0` 且 `src_off <= len(h)` 返回 `true`（不要求 `dst` 非空）；无效 `h` 返回 `false`）。
- 原始地址访问示例（原始指针指令需 `unsafe` 包装；设计与完整规则见 [RAW_MEMORY.md](https://github.com/Antruly/AnLangCode/blob/main/docs/RAW_MEMORY.md)）：
  ```text
  (let p (unsafe (ptr.from_u64 u32 (vec.data_addr_u32 v))))
  (unsafe (ptr.store (ptr.offset p (const i64 4)) (const u32 42)))
  (let y (unsafe (ptr.load (ptr.offset p (const i64 4)))))
  ```

## `std.strbuf`（动态字符串构建器，Issue #2）

- `new(cap u64) -> i64`；
- `append(h, s string) -> bool`（追加 `s` 的全部字节，失败返回 false）；
- `append_byte(h, b u32) -> bool`；
- `append_u64(h, x u64) -> bool`、`append_i64(h, x i64) -> bool`、`append_line(h, s) -> bool`（追加字符串并换行）；
- `append_bool(h, b bool) -> bool`：追加小写 `true` 或 `false`；
- `append_hex_u64(h, x u64) -> bool`：追加小写十六进制（无 `0x` 前缀、无前导零，0 为 `0`）；
- `append_slice(h, s, start, end) -> bool`（追加 `s` 的 `[start, end)` 字节，越界按规则截断/空操作）、`append_repeat(h, s, times) -> bool`（重复追加 `times` 次）、`append_u64_padded(h, x, width) -> bool`（十进制左侧补 `0` 到 width，不截断）。
- `len(h) -> u64`；
- `finish(h) -> string`（经共享 `bytes` 引擎 `bytes.to_string`，独立字符串副本）；
- `clear(h)`、`free(h)`；
- 需要 `alloc` 效果；解释器与原生后端行为一致。
- 实现与兼容说明：内部存储已由 `vec<u32>` 切换为与 `std.mstr` 共享的 `bytes` 字节缓冲引擎（单缓冲 `bytes` 句柄 + 字节存储，见 `docs/MUTABLE_STRING.md` §4.3）；以上函数名、参数与返回类型、`i64` 句柄、失败哨兵与输出语义均保持不变。`std.strbuf` 现为既有调用方的**兼容层**：旧句柄不带世代校验，调用方不得在 `free` 后继续使用句柄；新代码应使用 `std.mstr`（池 + 世代校验句柄，可确定性拒绝陈旧句柄）。`std.strbuf` 自 v0.1 起标记为兼容层/弃用，至少保留到下一个次版本（v0.2），移除需单独立项并经维护者确认，本设计周期内不删除；完整弃用与兼容时间表见 `docs/MUTABLE_STRING.md` §7.3。

## `std.strvec`（owned-string 动态数组）

纯 AnLang 实现的 owned-string 动态数组（模块 `std.strvec`），状态保存在两个 `bytes` 缓冲句柄中：外部 `i64` 句柄为 64 字节元数据缓冲（`magic@0`、版本 `1@8`、元素长度 `len@16`、槽容量 `cap@24`、独立字符串数据缓冲句柄 `data_handle@32`、保留 0 字段 `@40/@48/@56`），槽表从偏移 64 开始每槽 16 字节（偏移 `u64@0`、长度 `u64@8`，小端），数据缓冲按追加顺序保存字符串字节。由于 AnLang `string` 是 Copy，`push`/`set` 把传入字符串（含 `bytes.as_string` 临时视图）的字节复制为容器自有数据，`get` 通过 `bytes.slice_to_string` 返回独立拥有副本，之后 `clear`/`free`/修改容器均不影响已返回字符串；空串以偏移 0、长度 0 保存。槽容量 `new` 夹取到 `[8, 1048576]` 并向上取 2 的幂，满时翻倍（上限 1048576），自有字符串数据总字节上限 16 MiB（`16777216`）；移除/替换尾部元素会回收其尾部数据字节，其他被删除/覆盖字符串的字节保留到 `clear`（截断数据长度、保留容量）或 `free`（释放数据与元数据缓冲）。所有函数声明 `(effects alloc)`，解释器与原生后端行为一致；非法、已释放、伪造或损坏句柄安全返回 0/`false`/fallback/`unit`，读取槽位前校验偏移与长度范围，不使用 `unsafe` 或 `ptr.*`；句柄生命周期（`clear` 保留容量、`free` 释放双缓冲且重复/陈旧句柄无操作）与共享 `bytes` 引擎说明见 `docs/MUTABLE_STRING.md`。

- `new(cap u64) -> i64`：创建数组，槽容量夹取到 `[8, 1048576]` 并向上取 2 的幂（`0`/小于 8 得 8），分配失败返回 0；
- `len(h i64) -> u64`：当前元素个数，无效句柄返回 0；
- `capacity(h i64) -> u64`：当前槽容量，无效句柄返回 0；
- `push(h i64, s string) -> bool`：追加 `s` 的自有副本；无效句柄、槽已满且扩容失败、超过 16 MiB 数据上限或分配失败返回 `false` 且不修改现有元素；
- `get(h i64, index u64, fallback string) -> string`：返回 `index` 处字符串的独立副本；越界、无效句柄或损坏槽返回 `fallback`；空串返回 `""`；
- `set(h i64, index u64, s string) -> bool`：用 `s` 的自有副本替换 `index` 处元素（`index < len`）；越界、无效句柄、超上限或分配失败返回 `false` 且原元素不变；
- `remove(h i64, index u64) -> bool`：删除 `index` 处元素并保持其余元素相对顺序（后续槽左移）；越界或无效句柄返回 `false`；
- `clear(h i64) -> bool`：清空元素（`len` 归零）并截断数据长度为 0、保留已分配槽与数据容量；无效句柄返回 `false`；
- `free(h i64) -> unit`：释放自有数据缓冲与元数据缓冲；无效/已释放/伪造句柄为安全无操作；

## `std.set`（动态 `u32` 集合，Issue #2）

- `new(cap u64) -> i64`；
- `add(h, val) -> bool`（已存在返回 false）；
- `contains(h, val) -> bool`；
- `remove(h, val) -> bool`（末尾交换删除）；
- `len(h) -> u64`、`clear(h)`、`free(h)`；
- 集合运算：`is_subset(h, other)`、`equals(a, b)`、`union_into(dst, src)`、`intersection_into(dst, src)`、`union_new(a, b)`、`intersection_new(a, b)`、`difference_into(dst, other)`、`symmetric_difference_into(dst, other)`（就地变为 `dst Δ other`，同一句柄时清空）、`symmetric_difference_new(a, b)`、`is_disjoint(a, b)`；
- `to_vec(h) -> i64`（返回包含集合全部元素的新 `std.vec` 句柄，空集合返回空向量，不修改集合，元素顺序未定义）；`difference_new(a, b) -> i64`（返回新集合，元素为在 a 中且不在 b 中的元素；不修改 a、b；a 与 b 同一句柄或等价时返回空集合）；`is_empty(h) -> bool`（集合元素个数为 0 返回 true）；需要 `alloc` 效果。
- 基于开放寻址哈希表实现（幂次容量、0.7 装载因子、tombstone 删除、自动扩容、最多 1,048,576 容量），平均 O(1) 查找；需要 `alloc` 效果。

## `std.map`（动态 `u32 -> u32` 映射，Issue #2）

- `new(cap u64) -> i64`；
- `set(h, key, val) -> bool`（插入或更新）；
- `get_or(h, key, fallback) -> u32`；
- `contains(h, key) -> bool`；
- `remove(h, key) -> bool`（末尾交换删除）；
- `keys(h) -> i64`、`values(h) -> i64`（返回新 `std.vec` 句柄）；
- `merge_into(dst, src) -> bool`；
- `set_if_absent(h, key, fallback) -> bool`：仅当 key 不存在时插入 fallback 并返回 true，已存在则不修改并返回 false；
- `get_or_insert(h, key, fallback) -> u32`：key 存在返回其值，否则插入 fallback 并返回 fallback；
- `increment(h, key, delta) -> bool`：key 存在时将其值加上 delta（u32 模 2^32 回绕），不存在时插入 delta；返回写入是否成功；
- `len(h) -> u64`、`clear(h)`、`free(h)`；
- 基于开放寻址哈希表实现（负载因子 0.7、tombstone、自动扩容、最多 1,048,576 容量），平均 O(1) 查找；`keys/values` 返回新 `std.vec`；需要 `alloc` 效果。

## `std.deque`

纯 AnLang 实现的固定容量可增长环形双端队列（`u64` 元素），状态保存在 `bytes` 缓冲句柄内：32 字节头部依次存放容量、长度、`head` 下标和保留字段，元素从偏移 32 开始每项占 8 字节小端 `u64`；满时容量翻倍（上限 1,048,576 槽位）并就地线性化环内元素。

- `new(cap u64) -> i64`：创建队列，容量夹取到 `[8, 1048576]`，失败返回 0；
- `len(h i64) -> u64`：当前元素数量，无效句柄返回 0；
- `capacity(h i64) -> u64`：当前槽位容量，无效句柄返回 0；
- `clear(h i64) -> bool`：清空长度并归零 `head`，无效句柄返回 false；
- `push_back(h, v u64) -> bool`：尾部追加，满时自动扩容，无效/OOM 返回 false；
- `push_front(h, v u64) -> bool`：头部追加，满时自动扩容，无效/OOM 返回 false；
- `pop_front(h, fallback u64) -> u64`：弹出队首，空或无效句柄返回 fallback；
- `pop_back(h, fallback u64) -> u64`：弹出队尾，空或无效句柄返回 fallback；
- `get(h, index u64, fallback u64) -> u64`：读取逻辑下标元素，越界或无效返回 fallback；
- `set(h, index u64, v u64) -> bool`：覆盖逻辑下标元素，越界或无效返回 false；
- `free(h i64) -> unit`：释放底层缓冲，无效句柄安全无操作；
- 所有函数声明 `(effects alloc)`，解释器与原生后端行为一致。

## `std.bitset`

纯 AnLang 实现的动态位集，底层为 `bytes` 缓冲，位 `i` 位于字节 `i / 8` 的 `1 << (i % 8)`（小端位序）。

- `new(bits u64) -> i64`：按 `ceil(bits / 8)` 字节分配（请求超过 1 GiB 返回 0），容量向上取整到整字节；
- `len(h i64) -> u64`：位容量（缓冲字节数 × 8），无效句柄返回 0；
- `set(h, idx u64) -> bool`：置位，越界或无效句柄返回 false；
- `clear(h, idx u64) -> bool`：清位，越界或无效句柄返回 false；
- `toggle(h, idx u64) -> bool`：翻转位，越界或无效句柄返回 false；
- `test(h, idx u64) -> bool`：测试位，越界、未置位或无效句柄返回 false；
- `count(h i64) -> u64`：统计全部 1 位数（`std.bit.popcount_u32`）；
- `first_set(h i64) -> i64`：最小置位下标，空集或无效句柄返回 -1；
- `last_set(h i64) -> i64`：最大置位下标，空集或无效句柄返回 -1；
- `clear_all(h i64) -> bool`：清零全部位，无效句柄返回 false；
- `free(h i64) -> unit`：释放底层缓冲，无效句柄安全无操作；
- 所有函数声明 `(effects alloc)`，解释器与原生后端行为一致。

## `std.pq`

纯 AnLang 实现的 `(priority u64, value u64)` 最小优先队列（二叉堆），同优先级按插入序号 FIFO 出队；状态保存在 `bytes` 缓冲句柄内：32 字节头部依次存放容量、长度、下一个插入序号和保留字段，元素记录从偏移 32 开始每项 32 字节（`priority`、`value`、`seq`、保留），满时容量翻倍（上限 1,048,576 槽位）。

- `new(cap u64) -> i64`：创建优先队列，容量夹取到 `[8, 1048576]`，失败返回 0；
- `len(h i64) -> u64`：当前元素数量，无效句柄返回 0；
- `clear(h i64) -> bool`：清空长度并重置插入序号，无效句柄返回 false；
- `push(h, priority u64, value u64) -> bool`：插入元素并上滤，满时自动扩容，无效/OOM 返回 false；
- `top_priority(h, fallback u64) -> u64`：最小元素的优先级，空或无效句柄返回 fallback；
- `top_value(h, fallback u64) -> u64`：最小元素的值，空或无效句柄返回 fallback；
- `pop(h i64) -> bool`：删除最小元素（末尾元素补根后下滤），空或无效句柄返回 false；
- `free(h i64) -> unit`：释放底层缓冲，无效句柄安全无操作；
- 所有函数声明 `(effects alloc)`，解释器与原生后端行为一致。

## `std.strmap`

纯 AnLang 实现的开放寻址哈希表（`string -> i64`），状态保存在 64 字节外层 `bytes` 头部中：`magic@0`、`cap@8`、`cnt@16`、`tomb@24`、第一槽段 arena 句柄 `seg1@32`、独立键缓冲句柄 `keys@40`、键缓冲逻辑长度 `keylen@48`（等于 `bytes.len(keys)`）、第二槽段 arena 句柄 `seg2@56`（仅 `cap == 1048576` 时非 0，其余容量恒为 0）。槽位存储按 `docs/STDLIB_MEM.md` §13.3/10(d2) 拆分为 1–2 个 `std.mem` arena 段：`cap <= 524288` 使用单个 `seg1`，`cap == 1048576` 使用两个各承载 524288 槽的段，每段载荷容量恰为 `524288*32 = 16777216` 字节（arena 头固定 32 字节）；每槽 32 字节（`tag@0`、`key_off@8`、`key_len@16`、`i64` 值@24），槽偏移为 `32 + local*32`（`slot < 524288` 选 `seg1`，否则选 `seg2` 且 `local = slot - 524288`）。`valid` 通过 `std.mem.valid` 校验 1–2 个 arena 的 magic/version/容量/长度，要求 arena 载荷容量等于 `seg_payload(cap)`，并拒绝伪造句柄与 `h`/`seg1`/`seg2`/`keys` 之间的重复句柄；键字节复制到独立键缓冲，支持空串、内嵌 NUL 与任意字节，不假设 NUL 结尾。`rehash` 先构建新段与新键缓冲并在全部成功后提交头部（提交失败时回滚头部）再释放旧段与旧键缓冲，非法参数或分配/构建失败时头部与旧缓冲保持不变；`clear` 在修改前校验段容量与键句柄存活，失败路径不部分修改。哈希为本地 FNV-1a 64 位加位混合（确定性且分布均匀）；空槽标记为 0、墓碑标记为 1，其余槽保存混合哈希标记并用 `key_equals` 校验长度与字节。负载因子 `(live + tombs) / cap >= 0.7` 时自动扩容（容量翻倍，上限 1,048,576 槽位）或同容量重排以压缩墓碑并重建紧凑键缓冲。热路径优化（基准见 `docs/BENCHMARKS.md`）：`hash_of` 在取得长度后使用 `str.byte_at_unchecked`；`key_equals` 在长度与偏移边界检查后通过 `bytes.as_string` 零拷贝视图与 `str.eq` 比较；`valid`/各操作在 `bytes.len` 校验后使用 unchecked 头字段读取，内部探测、重排与写入通过 `(private)` 的 `slot_load_fast`/`slot_store_fast`/`store_entry_fast` 跳过已校验范围内的重复边界检查；公开辅助签名、布局、失败语义与损坏头部拒绝行为不变。测试入口 `make strmap-test`（`tests/strmap_smoke.py` + `tests/strmap_arena_smoke.py`，后者输出 `STRMAP_ARENA_OK`，覆盖单/双段边界、槽偏移、伪造/损坏/重复句柄与失败原子性）与 `make strmap-arena-test`（仅 arena 存储测试）在解释器、原生后端及 ASan/LSan 下运行。

- `new(cap u64) -> i64`：创建映射，容量取不小于 `max(cap, 8)` 的最小 2 的幂，最大 1,048,576 槽位；超过上限或分配失败返回 0；
- `len(h i64) -> u64`：存活条目数，无效句柄返回 0；
- `put(h i64, key string, value i64) -> bool`：插入或更新键值，必要时扩容或重排；无效句柄或分配失败返回 false；
- `get_or(h i64, key string, fallback i64) -> i64`：读取键对应值，缺失或无效句柄返回 fallback；
- `contains(h i64, key string) -> bool`：键是否存在，无效句柄返回 false；
- `remove(h i64, key string) -> bool`：删除存活条目并放置墓碑，条目数减一；缺失或无效句柄返回 false；
- `clear(h i64) -> bool`：清空条目与墓碑（重置 1–2 个槽段与键缓冲长度，保留容量），修改前校验，无效句柄或失败返回 false 且不部分修改；
- `free(h i64) -> unit`：释放映射、槽段与键缓冲，无效句柄安全无操作；
- 所有函数声明 `(effects alloc)`，解释器与原生后端行为一致。

## `std.vec64`

纯 AnLang 实现的动态可增长 `u64` 向量，底层为 `bytes` 缓冲句柄：16 字节头部依次存放容量（偏移 0）与长度（偏移 8），元素从偏移 16 开始每项占 8 字节小端 `u64`；初始容量夹取到 `[8, 1048576]`，满时容量翻倍（上限 1,048,576 槽位）。

- `new(cap u64) -> i64`：创建向量，容量夹取到 `[8, 1048576]`，失败返回 0；
- `len(h i64) -> u64`：当前元素数量，无效句柄返回 0；
- `capacity(h i64) -> u64`：当前槽位容量，无效句柄返回 0；
- `push(h, value u64) -> bool`：尾部追加元素，满时自动扩容，无效/越限/OOM 返回 false；
- `pop(h, fallback u64) -> u64`：删除并返回末尾元素，空或无效句柄返回 fallback；
- `get_or(h, index u64, fallback u64) -> u64`：读取下标元素，越界或无效句柄返回 fallback；
- `set(h, index u64, value u64) -> bool`：覆盖下标元素（要求 `index < len`），越界或无效句柄返回 false；
- `clear(h i64) -> bool`：清空长度并保留容量，无效句柄返回 false；
- `reserve(h, cap u64) -> bool`：扩容到至少 `cap`（按翻倍增长），`cap` 超过上限或无效句柄返回 false；
- `free(h i64) -> unit`：释放底层缓冲，无效句柄安全无操作；
- 所有函数声明 `(effects alloc)`，解释器与原生后端行为一致。

## `std.gvec`

纯 AnLang 实现的第一个泛型容器模块（阶段 12(f1)，值 API `pop`/`set` 在阶段 12(f2a) 补全，只读迭代器 API 在阶段 12(f2b2) 第 2a 部分补全，纯回调 API 在阶段 12(f2b2) 第 4d 部分补全，借用/引用元素访问器在阶段 12(f2b2) 第 4e-1 部分补全），提供泛型动态向量 `Vec<T>`、弹出结果结构 `Pop<T>`、只读迭代器结构 `Iter<T>`/`IterStep<T>` 与借用访问器 `get_ref<T>`/`get_mut<T>`（模块 `std.gvec`）。`Vec<T>` 结构体字段为 `buf i64`（`bytes` 缓冲句柄）、`len u64` 与 `cap u64`；`Pop<T>` 结构体字段为 `vec (Vec<T>)` 与 `value T`；`Iter<T>` 字段为 `buf i64`、`len u64`、`cap u64` 与 `idx u64`；`IterStep<T>` 字段为 `done bool`、`value T` 与 `iter (Iter<T>)`。底层缓冲沿用 `std.vec64` 的 16 字节小端头部：容量 `cap`（偏移 0）与长度 `len`（偏移 8），元素区从偏移 16 开始，步长为 `sizeof T`（元素 `idx` 位于 `16 + idx*sizeof T`，头部保持 8 字节对齐）。本阶段支持 `u8`、`u32`、`u64` 元素，按单态化折叠后的 `sizeof T` 选择现有 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le` 读写；值/迭代器/回调 API 不新增 C 原语；借用访问器使用阶段 12(f2b2)-4e-1 的最小 Core 原语 `bytes.borrow_elem.shared`/`bytes.borrow_elem.mut`（无需 `unsafe`，不使用 `ptr.*`）。有效向量的 `bytes` 长度必须保证恰为 `16 + cap*sizeof T`，`1 <= cap <= 1048576` 且 `len <= cap`；初始容量为 4，满时容量翻倍并夹取到 1048576。因为 `Vec<T>` 是非 Copy 的线性结构体，接收 `(Vec T)` 的函数会消费该值；需要反复读取同一缓冲时可使用基于 Copy 句柄字段 `(get v buf)` 的 `len_h`/`capacity_h`/`get_or_h`/`pop_h`/`set_h`，或直接读取 `(get v len)`/`(get v cap)`。所有访问缓冲的函数声明 `(effects alloc)`（只读迭代器查询 `iter_remaining` 通过 `valid<T>` 校验句柄，同样声明 `(effects alloc)`），解释器与原生后端行为一致；只读迭代器 API 已提供 `Iter<T>`/`IterStep<T>` 与 `iter`/`iter_next`/`iter_remaining`/`iter_free`；纯回调 API 已提供 `each<T>`/`fold<T, U>`；借用访问器已提供 `get_ref<T>`/`get_mut<T>`（`.anl` 便捷作用域形式为 `(with-vec-ref V IDX (R) BODY FALLBACK)` 与 `(with-vec-ref-mut V IDX (R) BODY FALLBACK)`）；缓冲句柄别名贷款追踪等 4e-2 验证器规则与其他通用容器留待后续阶段。

- `new() -> (Vec T)`：创建初始容量为 4 的向量；元素步长不受支持（`sizeof T ∉ {1,4,8}`）或分配失败返回 `buf=0, len=0, cap=0` 的无效哨兵；
- `push(v (Vec T), x T) -> (Vec T)`：尾部追加元素，满时容量翻倍（上限 1048576）；无效句柄、头部与字段不一致、元素写入失败或已达最大容量时原样返回输入向量；
- `pop(v (Vec T), fallback T) -> (Pop T)`：有效非空向量把头部与返回 `Vec` 的 `len` 减 1（容量不变、不缩容），读取最后一个元素（`idx = len - 1`）作为 `value` 并返回更新后的向量；无效向量、头部/字段不一致、空向量或不支持步长时原样返回输入向量且 `value = fallback`；
- `set(v (Vec T), idx u64, x T) -> (Vec T)`：有效向量且 `idx < len` 时覆盖 `16 + idx*sizeof T` 处元素并原样返回字段；无效向量、头部/字段不一致、`idx >= len` 或写入失败时不写入并原样返回输入向量；
- `len(v (Vec T)) -> u64`、`capacity(v (Vec T)) -> u64`：当前元素数量与容量，无效句柄返回 0；
- `get_or(v (Vec T), idx u64, fallback T) -> T`：按 `idx` 读取元素，越界或无效向量返回 `fallback`；
- `clear(v (Vec T)) -> (Vec T)`：清空长度并保留容量，无效向量原样返回；
- `free(v (Vec T)) -> unit`：释放底层 `bytes` 缓冲，无效句柄安全无操作；
- `len_h(h i64) -> u64`、`capacity_h(h i64) -> u64`、`get_or_h(h i64, idx u64, fallback T) -> T`：基于 `bytes` 句柄的非消费读取辅助（无效句柄分别返回 0 / `fallback`）；
- `pop_h(h i64, fallback T) -> T`：基于 `bytes` 句柄的非消费弹出，仅校验头部（不依赖过期的 `Vec` 字段），递减头部 `len` 并返回弹出元素；无效句柄或空向量返回 `fallback`；
- `set_h(h i64, idx u64, x T) -> bool`：基于 `bytes` 句柄的非消费写入，`idx < len` 时写入并返回 `true`，越界或无效句柄返回 `false` 且不写入；
- `iter<T>(v (Vec T)) -> (Iter T)`：消费 `v`，通过 `valid<T>` 校验 `buf`；有效时返回同一 `buf`/`len`/`cap` 且 `idx = 0` 的迭代器（不释放句柄），无效时返回全零 `Iter`；
- `iter_next<T>(it (Iter T), fallback T) -> (IterStep T)`：校验 `it.buf` 并检查 `it.idx < it.len`；有剩余元素时经 `load_elem<T>` 读取 `16 + idx*sizeof T` 处元素，返回 `done = false`、`value = 元素` 与 `idx + 1` 的新 `Iter`；无效或耗尽时返回 `done = true`、`value = fallback` 且输入迭代器不变；
- `iter_remaining<T>(it (Iter T)) -> u64`：有效迭代器且 `idx <= len` 时返回 `len - idx`，否则返回 `0`；不越界读取、不修改缓冲或迭代器字段；
- `iter_free<T>(it (Iter T)) -> bool`：有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效或零句柄返回 `false` 且不释放；
- `each<T>(v (Vec T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit`：纯 AnLang 模板，消费 `v`、`fallback` 与纯 Copy 函数值 `f`，声明 `(effects alloc)`；有效向量（经 `valid<T>` 校验且 `Vec` 字段与字节头部 `cap`/`len` 一致）按 `idx = 0 .. len-1` 升序经 `load_elem<T>` 读取 `16 + idx*sizeof T` 处元素并调用一次 `(call.fn f x)`（`x` 移交给回调，忽略 `unit` 返回值），遍历后释放 `bytes` 句柄恰好一次；有效空向量不调用回调并释放一次；无效向量（零哨兵、头部/字段不一致、`buf <= 0`、不支持步长）不调用回调、不读取元素、不释放句柄，`fallback` 按 `T` 所有权规则消费一次；
- `fold<T, U>(v (Vec T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`：纯 AnLang 模板，消费 `v`、`init`、`fallback` 与纯 Copy 函数值 `f`，声明 `(effects alloc)`；有效向量按 `idx` 升序执行 `acc = (call.fn f acc x)`（初值 `acc = init`），遍历后释放 `bytes` 句柄恰好一次并返回最终累加值；有效空向量返回 `init` 并释放一次；无效向量不调用回调、不释放句柄并原样返回 `init`，`fallback` 消费一次；回调必须精确匹配纯效果签名，带 `io`/`alloc`/`abort`/`task` 效果的回调被拒绝；
- `get_ref<T>(v (ref r (Vec T)), idx u64) -> (result (ref r T))`（`(type-params (T)) (regions r)`）：纯 AnLang 模板，声明 `(effects alloc)`，不消费 `v`、不分配/扩容/释放缓冲；按 `valid<T>` 等价约束与 `idx < len` 检查后通过 `bytes.borrow_elem.shared` 返回携带元素引用 `(ref r T)` 的 `ok`，无效向量/步长或越界返回 `err`（不创建引用、不登记贷款、不修改缓冲）；调用者保留 `Vec<T>` 所有权；
- `get_mut<T>(v (ref-mut r (Vec T)), idx u64) -> (result (ref-mut r T))`（`(type-params (T)) (regions r)`）：纯 AnLang 模板，声明 `(effects alloc)`，通过 `bytes.borrow_elem.mut` 返回携带可写元素引用 `(ref-mut r T)` 的 `ok` 或 `err`；成功引用有效期内可通过 `write` 修改缓冲元素（后续 `get_or_h`/`bytes.load_*` 可见），头部 `cap`/`len` 不变；
- 迭代器值与其他泛型结构体一样按所有权规则消费：`Iter<T>` 与 `IterStep<T>` 线性，字段通过 `get` 读取，每个值与 fallback 恰好移动或丢弃一次；
- `max_cap() -> u64`（1048576）、`initial_cap() -> u64`（4）与辅助函数 `header_len`、`supported`、`valid`、`grow`、`load_elem`、`store_elem`、`invalid`。
- 头部校验拒绝错误长度、`cap` 越界（`< 1` 或 `> 1048576`）、`len > cap` 以及伪造 `bytes` 句柄；`u16` 等非支持步长类型在 `new` 返回无效哨兵且所有操作保持哨兵/`fallback` 语义；空向量 `pop`、越界 `set` 与失败写入保持缓冲逐字节不变，`pop` 从不缩小容量且后续 `push` 复用既有容量。

## `std.gopt`

纯 AnLang 实现的泛型可选值模块 `Option<T>`（阶段 12(f2b1)，模块 `std.gopt`，零 C 改动、不使用 `unsafe`/`ptr.*`）。`Option<T>` 为泛型枚举，包含小写变体 `none` 与携带单个载荷字段 `value T` 的 `some`；所有函数声明 `(effects)`，丢弃值处显式 `drop`，因此 Copy 与线性载荷都按所有权规则正确处理、无泄漏。`is_some` 与 `is_none` 消费选项值（线性所有权）并在 `some` 分支丢弃载荷后返回布尔结果；`unwrap_or` 消费选项，`some` 分支丢弃 fallback 并返回载荷，`none` 分支返回 fallback；`flatten` 消费 `Option<Option<T>>`，外层 `none` 返回 `(Option T)` 的 `none`，外层 `some inner` 原样返回内层选项。阶段 12(f2b1) 仅新增本模块；`Pair<T, U>` 已由阶段 12(f2b2) 第 1 部分的 `std.gpair` 提供，`std.gvec` 的只读迭代器 API 已由阶段 12(f2b2) 第 2a 部分提供，`Res<T, E>` 已由阶段 12(f2b2) 第 3 部分的 `std.gres` 提供，`each`/`fold` 纯回调 API 已由阶段 12(f2b2) 第 4d 部分提供，借用/引用（`(ref ...)`）元素访问与其他通用容器仍留待后续阶段。

- `opt_none<T>() -> (Option T)`：构造 `none`；
- `opt_some<T>(value T) -> (Option T)`：构造 `some` 并保存 `value`；
- `is_some<T>(o (Option T)) -> bool`：消费 `o`，`some` 丢弃载荷返回 `true`，`none` 返回 `false`；
- `is_none<T>(o (Option T)) -> bool`：消费 `o`，`some` 丢弃载荷返回 `false`，`none` 返回 `true`；
- `unwrap_or<T>(o (Option T), fallback T) -> T`：消费 `o`，`some v` 丢弃 `fallback` 并返回 `v`，`none` 返回 `fallback`；
- `flatten<T>(o (Option (Option T))) -> (Option T)`：消费 `o`，外层 `none` 返回 `none`，外层 `some inner` 原样返回 `inner`（覆盖嵌套泛型类型实例化）。

## `std.gpair`

纯 AnLang 实现的泛型键值对模块 `Pair<T, U>`（阶段 12(f2b2) 第 1 部分，模块 `std.gpair`，零 C 改动、不使用 `unsafe`/`ptr.*`）。`Pair<T, U>` 为泛型结构体，字段为 `first T` 与 `second U`；所有函数声明 `(effects)`，每个字段恰好移动或 `drop` 一次，因此 Copy 与线性载荷都按所有权规则正确处理、无泄漏。`pair_first`/`pair_second` 消费配对值，移出请求的字段并显式 `drop` 被丢弃的字段；`pair_swap` 消费 `Pair<T, U>` 并以交换后的值构造 `Pair<U, T>`。阶段 12(f2b2) 第 1 部分仅新增本模块；`std.gvec` 的只读迭代器 API 已由阶段 12(f2b2) 第 2a 部分提供，`Res<T, E>` 已由阶段 12(f2b2) 第 3 部分的 `std.gres` 提供，`each`/`fold` 纯回调 API 已由阶段 12(f2b2) 第 4d 部分提供，借用/引用（`(ref ...)`）元素访问仍留待后续阶段。

- `pair_make<T, U>(first T, second U) -> (Pair T U)`：构造 `Pair<T, U>`；
- `pair_first<T, U>(p (Pair T U)) -> T`：消费 `p`，移出并返回 `first`，显式 `drop` 丢弃的 `second`；
- `pair_second<T, U>(p (Pair T U)) -> U`：消费 `p`，移出并返回 `second`，显式 `drop` 丢弃的 `first`；
- `pair_swap<T, U>(p (Pair T U)) -> (Pair U T)`：消费 `p`，返回交换 `first`/`second` 后的 `Pair<U, T>`。

## `std.gres`

纯 AnLang 实现的泛型结果模块 `Res<T, E>`（阶段 12(f2b2) 第 3 部分，模块 `std.gres`，零 C 改动、不使用 `unsafe`/`ptr.*`）。`Res<T, E>` 为泛型枚举，包含小写变体 `ok`（携带单个载荷字段 `value T`）与 `err`（携带单个载荷字段 `error E`）；所有函数声明 `(effects)`，丢弃值处显式 `drop`，因此 Copy 与线性载荷都按所有权规则正确处理、无泄漏。`is_ok`/`is_err` 消费结果值（线性所有权）并在对应分支丢弃载荷后返回布尔结果；`unwrap_or` 消费结果，`ok` 分支丢弃 fallback 并返回载荷，`err` 分支丢弃 `err` 载荷并返回 fallback；`unwrap_err_or` 消费结果，`err` 分支丢弃 fallback 并返回载荷，`ok` 分支丢弃 `ok` 载荷并返回 fallback；`res_swap` 消费 `Res<T, E>` 并返回交换 `ok`/`err` 后的 `Res<E, T>`。阶段 12(f2b2) 第 3 部分仅新增本模块；`std.gvec` 的 `each`/`fold` 纯回调 API 已由阶段 12(f2b2) 第 4d 部分提供，借用/引用（`(ref ...)`）元素访问仍留待后续阶段。

- `res_ok<T, E>(v T) -> (Res T E)`：构造携带 `v` 的 `ok`；
- `res_err<T, E>(e E) -> (Res T E)`：构造携带 `e` 的 `err`；
- `is_ok<T, E>(r (Res T E)) -> bool`：消费 `r`，`ok` 丢弃载荷返回 `true`，`err` 丢弃载荷返回 `false`；
- `is_err<T, E>(r (Res T E)) -> bool`：消费 `r`，`ok` 丢弃载荷返回 `false`，`err` 丢弃载荷返回 `true`；
- `unwrap_or<T, E>(r (Res T E), fallback T) -> T`：消费 `r`，`ok v` 丢弃 `fallback` 并返回 `v`，`err e` 丢弃 `err` 载荷并返回 `fallback`；
- `unwrap_err_or<T, E>(r (Res T E), fallback E) -> E`：消费 `r`，`err e` 丢弃 `fallback` 并返回 `e`，`ok v` 丢弃 `ok` 载荷并返回 `fallback`；
- `res_swap<T, E>(r (Res T E)) -> (Res E T)`：消费 `r`，`ok v` 返回携带 `error v` 的 `err`，`err e` 返回携带 `value e` 的 `ok`。

## `std.gdeque`

纯 AnLang 实现的泛型环形双端队列模块 `Deque<T>`（gap plan 12(f2b2) 其余部分实现 A/B/C 与回调实现 D（12(f2b2)-4f），模块 `std.gdeque`，规格见 `docs/GENERIC_CONTAINERS.md` §3/§5 与 `docs/GENERIC_CALLBACKS.md` §4.4，零 C 改动、不使用 `unsafe`/`ptr.*`）。`Deque<T>` 为线性结构体，字段为 `buf i64`、`len u64`、`cap u64`、`head u64`；底层单个 `bytes` 缓冲头部为 24 字节：`cap`（偏移 0）、`len`（偏移 8）、`head`（偏移 16）均为小端 `u64`，元素槽位从偏移 24 开始，槽位 `s` 位于 `24 + s * (sizeof T)`；逻辑下标 `i` 对应物理槽位 `(head + i) mod cap`（`head + i >= cap` 时减一次 `cap`）。初始容量 8、最大容量 1048576、容量为 2 的幂；支持 `u8`/`u32`/`u64` 步长 1/4/8 的 Copy 标量元素。`valid<T>(h)` 先拒绝非支持步长与 `h <= 0`（不触碰 `bytes.*`），再只读校验 `bytes.len(h) == 24 + cap * (sizeof T)`、`1 <= cap <= 1048576`、`cap` 为 2 的幂、`len <= cap`、`head < cap`；无效/伪造/损坏头部不读写元素区、不修改缓冲。所有触碰 `bytes` 的函数声明 `(effects alloc)`，纯布局/算术辅助（`max_cap`/`initial_cap`/`header_len`/`supported`/`slot_of`/`elem_offset`/`invalid`）声明 `(effects)`。`*_h` 非消费辅助只依赖字节头部；值 API 消费 `Deque<T>`，成功返回重构后的队列，无效/头部字段不一致/失败时原样返回输入并消费 `x`/`fallback`。实现 A 提供 `new`/`len_h`/`capacity_h`/`get_or_h`/`len`/`capacity`/`get_or`/`push_back`/`push_front`/`free` 及辅助函数 `max_cap`/`initial_cap`/`header_len`/`supported`/`slot_of`/`elem_offset`/`valid`/`grow_h`/`load_elem`/`store_elem`/`invalid`；实现 B 追加线性结构体 `DequePop<T>`（字段 `deque (Deque T)`、`value T`）与非消费辅助 `pop_front_h`/`pop_back_h`/`set_h` 及值 API `pop_front`/`pop_back`/`set`/`clear`：`*_h` 辅助仅校验字节头部，值 API 同时校验 `Deque` 的 `cap`/`len`/`head` 与头部一致；`pop_*` 弹出后队列为空时规范化 `head = 0`，容量不缩容；失败路径不写缓冲/头部并分别返回 `fallback`/`false`/原输入值；`clear` 重置 `len = 0`、`head = 0` 并保留容量。实现 C 追加线性结构体 `DequeIter<T>`（字段 `buf i64`、`len u64`、`cap u64`、`head u64`、`idx u64`）与 `DequeStep<T>`（字段 `done bool`、`value T`、`iter (DequeIter T)`）及只读迭代器 API `iter`/`iter_next`/`iter_remaining`/`iter_free`：`iter` 消费 `Deque<T>` 经 `valid<T>` 校验后以 `idx = 0` 包装（无效返回全零 `DequeIter`，不释放句柄）；`iter_next` 校验句柄并在 `idx < len` 时按逻辑下标经 `slot_of(cap, head, idx)` 与 `elem_offset<T>` 计算槽位偏移，由 `load_elem<T>` 读取元素并返回 `done = false`、元素值与 `idx + 1` 的新 `DequeIter`，无效或耗尽时返回 `done = true`、`value = fallback` 且原样保留输入迭代器；`iter_remaining` 对有效迭代器且 `idx <= len` 返回 `len - idx`，否则 `0`（只读不修改）；`iter_free` 对有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效或零句柄返回 `false` 且不释放；所有触碰 `bytes` 的迭代器函数声明 `(effects alloc)`。回调实现 D（12(f2b2)-4f）追加镜像 `std.gvec` 的纯回调模板 `each<T>`/`fold<T, U>`（均为纯 AnLang、`(effects alloc)`，回调必须为纯效果 `(effects)` 静态函数引用）；借用/引用访问器仍留待后续阶段。

- `new<T>() -> (Deque T)`：创建初始容量 8、空队列；步长不受支持（如 `u16`）或分配/初始化失败返回全零哨兵；
- `len_h<T>(h i64) -> u64` / `capacity_h<T>(h i64) -> u64`：校验头部后返回 `len`/`cap`，无效返回 0；
- `get_or_h<T>(h i64, index u64, fallback T) -> T`：按逻辑下标读取元素，无效或越界返回 `fallback`；
- `len<T>(v (Deque T)) -> u64` / `capacity<T>(v (Deque T)) -> u64` / `get_or<T>(v (Deque T), index u64, fallback T) -> T`：取 `buf`、丢弃 `v` 后委托对应 `*_h`；
- `push_back<T>(v (Deque T), x T) -> (Deque T)`：校验 `valid<T>` 与 `cap`/`len`/`head` 字段一致；满时调用 `grow_h<T>` 倍增并线性化（`head = 0`），在尾部写入 `x` 并递增 `len`；失败时丢弃 `x` 并原样返回 `v`、不修改头部与缓冲；
- `push_front<T>(v (Deque T), x T) -> (Deque T)`：校验与扩容同上；`new_head = (head == 0) ? cap - 1 : head - 1`，在 `new_head` 写入 `x` 并更新 `head`/`len`；失败语义同 `push_back`；
- `DequePop<T>`：线性结构体，字段 `deque (Deque T)` 与 `value T`；
- `pop_front_h<T>(h i64, fallback T) -> T` / `pop_back_h<T>(h i64, fallback T) -> T`：仅校验字节头部；非空时读取队首/队尾元素，更新头部 `len`/`head`（`new_len == 0` 时 `head = 0`；`pop_front_h` 在 `head + 1 == cap` 时 `head = 0`）并返回元素，容量不变；无效/损坏头部/不支持步长或空队列返回 `fallback` 且不写入；
- `set_h<T>(h i64, index u64, x T) -> bool`：仅校验字节头部；`index < len` 时按逻辑下标槽位写入并返回 `true`，不修改头部；无效/损坏头部/不支持步长或 `index >= len` 时丢弃 `x` 并返回 `false`，不写入且不改变缓冲；
- `pop_front<T>(v (Deque T), fallback T) -> (DequePop T)` / `pop_back<T>(v (Deque T), fallback T) -> (DequePop T)`：校验 `valid<T>` 且 `cap`/`len`/`head` 字段与头部一致；非空时读取并更新头部 `len`/`head`（空队列规范化 `head = 0`，容量不缩容），返回更新后的 `Deque` 字段与弹出值；无效/字段不一致/不支持步长/空队列时原样返回输入 `v` 且 `value = fallback`，不写入、不改头部；
- `set<T>(v (Deque T), index u64, x T) -> (Deque T)`：校验同 `pop_*`；`index < len` 时写入逻辑下标对应槽位并原样返回字段（头部不变）；无效/字段不一致/不支持步长/越界或写入失败时丢弃 `x` 并原样返回输入 `v`，不写入缓冲；
- `clear<T>(v (Deque T)) -> (Deque T)`：校验同 `pop_*`；成功时写回头部 `len = 0`、`head = 0`（容量不变）并返回更新后的 `Deque`；无效/字段不一致/不支持步长时原样返回输入 `v`，不写入；
- `free<T>(v (Deque T)) -> unit`：仅当 `valid<T>(buf)` 为真时释放一次缓冲，无效句柄安全无操作，丢弃 `v`；
- `DequeIter<T>`/`DequeStep<T>`：线性结构体，字段分别为 `buf i64`/`len u64`/`cap u64`/`head u64`/`idx u64` 与 `done bool`/`value T`/`iter (DequeIter T)`；每个值与 `fallback` 按所有权规则恰好消费或丢弃一次；
- `iter<T>(v (Deque T)) -> (DequeIter T)`：消费 `v`，通过 `valid<T>` 校验 `buf`；有效时返回同一 `buf`/`len`/`cap`/`head` 且 `idx = 0` 的迭代器（不释放句柄），无效时返回全零 `DequeIter`；
- `iter_next<T>(it (DequeIter T), fallback T) -> (DequeStep T)`：校验 `it.buf` 并检查 `it.idx < it.len`；有剩余元素时按 `slot_of(it.cap, it.head, it.idx)`、`elem_offset<T>` 计算偏移并经 `load_elem<T>` 读取元素，返回 `done = false`、`value = 元素` 与 `idx + 1` 的新 `DequeIter`（`buf`/`len`/`cap`/`head` 复制自输入迭代器）；无效或耗尽时返回 `done = true`、`value = fallback` 且输入迭代器不变；
- `iter_remaining<T>(it (DequeIter T)) -> u64`：有效迭代器且 `idx <= len` 时返回 `len - idx`，否则返回 `0`；不越界读取、不修改缓冲或迭代器字段；
- `iter_free<T>(it (DequeIter T)) -> bool`：有效迭代器释放 `bytes` 句柄一次并返回 `true`，无效或零句柄返回 `false` 且不释放；
- `each<T>(v (Deque T), fallback T, f (fn (params T) (ret unit) (effects))) -> unit`：纯 AnLang 模板，消费 `v`、`fallback` 与纯 Copy 函数值 `f`，声明 `(effects alloc)`；先经 `valid<T>` 校验 `buf` 且 `Deque` 的 `cap`/`len`/`head` 与字节头部 `cap@0`/`len@8`/`head@16` 一致；有效队列（含空队列）按逻辑下标 `i = 0 .. len-1` 升序经 `slot_of(cap, head, i)`、`elem_offset<T>` 与 `load_elem<T>` 读取元素并调用一次 `(call.fn f x)`（`x` 移交给回调，忽略 `unit` 返回值），遍历后释放 `bytes` 句柄恰好一次（有效空队列不调用回调并释放一次）；无效或字段不一致的队列不调用回调、不读取元素、不释放句柄，`fallback` 按 `T` 所有权规则消费一次；
- `fold<T, U>(v (Deque T), init U, fallback T, f (fn (params U T) (ret U) (effects))) -> U`：纯 AnLang 模板，消费 `v`、`init`、`fallback` 与纯 Copy 函数值 `f`，声明 `(effects alloc)`；校验与释放规则同 `each`；有效队列按逻辑下标 `i` 升序执行 `acc = (call.fn f acc x)`（初值 `acc = init`），遍历后释放 `bytes` 句柄恰好一次并返回最终累加值（有效空队列返回 `init` 并释放一次）；无效或字段不一致的队列不调用回调、不释放句柄并原样返回 `init`，`fallback` 消费一次；回调必须精确匹配纯效果签名，带 `io`/`alloc`/`abort`/`task` 效果的回调被拒绝；
- 辅助：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 24`、`supported<T>()`、`slot_of(cap, head, index)`、`elem_offset<T>(slot) = 24 + slot * (sizeof T)`、`valid<T>(h)`、`grow_h<T>(h)`（`bytes.reserve`/`set_len` 后按 `head` 情况线性化，失败时 `bytes.truncate` 回滚且不更新头部）、`load_elem<T>`/`store_elem<T>`（按步长 1/4/8 选择既有 `bytes.*` 原语）、`invalid<T>()`（全零哨兵）。

## `std.gstrmap`

纯 AnLang 实现的泛型字符串键开放寻址哈希映射模块（gap plan 12(f2b2) 其余实现 A/B/C，模块 `std.gstrmap`，规格见 `docs/GENERIC_STRMAP.md`，实现 C 为文档与测试加固且不新增导出，零 C 改动、不使用 `unsafe`/`ptr.*`）。键类型固定为内置 `string`，哈希为本地 FNV-1a 64 位加位混合，键比较逐字节进行；值类型为泛型 Copy 标量 `T`，仅支持 `(sizeof T)` 为 1/4/8 的 `u8`/`u32`/`u64`，通过 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le` 读写。状态保存在 72 字节 `bytes` 头部：`magic@0`、`cap@8`、`len@16`、`tombs@24`、`stride@32`（0 表示未绑定，首次成功 `put<T>` 绑定为 `sizeof T`）、`seg1@40`（第一槽段 `std.mem` arena 句柄）、`keys@48`（独立键缓冲句柄，键字节经 `append_range` 复制，支持空串、内嵌 NUL 与 UTF-8 字节）、`keylen@56`（等于 `bytes.len(keys)`）、`seg2@64`（仅 `cap == 1048576` 时非 0）。槽段为 1–2 个 `std.mem` arena，每槽固定 32 字节（`tag@0`、`key_off@8`、`key_len@16`、`value@24`），槽偏移为 `32 + local * 32`（`slot < 524288` 用 `seg1`，否则用 `seg2` 且 `local = slot - 524288`）。所有触碰 `bytes` 的函数声明 `(effects alloc)`，纯布局/算术辅助声明 `(effects)`。热路径优化（基准见 `docs/BENCHMARKS.md`）：`hash_of` 使用 `str.byte_at_unchecked`；`key_equals` 在边界检查后使用 `bytes.as_string` 零拷贝视图与 `str.eq`；`valid_header`/各操作在 `bytes.len` 校验后使用 unchecked 头字段读取；内部 `find_slot`/`find_insert_slot`/`find_empty_slot`/`store_entry`/`rehash`/`put`/`remove` 通过 `(private)` 的 `slot_load_fast`/`slot_store_fast`/`store_entry_fast` 读写已校验槽位，`std.mem.valid` 同样使用 unchecked 头字段读取；公开 API、布局与全部无效/伪造头部拒绝语义不变。

- `new(cap u64) -> i64`：容量取不小于 `max(cap, 8)` 的最小 2 的幂，最大 1048576 槽位；`cap > 1048576` 或分配失败返回 0；头部 `stride = 0`、`len = tombs = keylen = 0`；
- `len(h i64) -> u64`：校验 `valid_header` 后返回存活条目数，无效/损坏头部返回 0；
- `capacity(h i64) -> u64`：校验后返回槽位容量，无效返回 0；
- `contains(h i64, key string) -> bool`：校验后本地哈希并探测，无效或不存在返回 false；
- `get_or<T>(h i64, key string, fallback T) -> T`：校验 `supported<T>`、`valid_header` 与步长；未绑定空映射、步长不匹配、不支持步长、键不存在或无效返回 `fallback`，命中时经 `load_elem<T>` 读取槽偏移 24 处值；
- `put<T>(h i64, key string, value T) -> bool`：校验 `supported<T>`、`valid_header` 与步长；`stride == 0` 时在空映射上绑定为 `sizeof T`；已存在键只覆盖槽内值字段而不追加键字节；新键先 `append_range` 复制键字节再以 `tag` 最后写入方式写入槽字段并更新 `len`/`tombs`/`keylen`（失败回滚键缓冲）；不支持步长、步长不匹配、无效/损坏头部、`cap == 1048576` 且存活比例达到 70% 或失败返回 false，失败路径显式 `drop value`；插入前按 `(len + tombs) * 10 >= cap * 7` 检查负载：存活比例达到 70% 时以 `cap * 2` 重排扩容（最大 1048576），否则以同容量 `rehash` 压缩墓碑并回收孤儿键字节；
- `remove(h i64, key string) -> bool`：校验 `valid_header` 后探测键；命中置墓碑、`len` 饱和减 1、`tombs` 加 1 并返回 true；缺失或无效返回 false 且不修改头部或槽位；
- `clear(h i64) -> bool`：校验 `valid_header` 后清零 1–2 个槽段载荷（保留 arena 32 字节头）、截断键缓冲并重置 `len`/`tombs`/`keylen`，保留 `cap`、`stride` 与句柄；无效或失败返回 false；
- `free(h i64) -> unit`：校验 `valid_header` 后依次释放 `seg2`（若非 0）、`seg1`、`keys` 与头部一次；无效或零句柄安全无操作；
- `rehash(h i64, newcap u64) -> bool`：校验 `valid_header` 与 `newcap` 为 `[8, 1048576]` 的 2 的幂；新建 1–2 个槽段与键缓冲（初始容量 `max(keylen, 16)`），跳过空槽/墓碑、校验旧键偏移/长度并按 8 字节原值复制值字段，完整构建并校验成功后一次性交换头字段（保留 `magic`/`stride`、`tombs = 0`、更新 `cap`/`seg1`/`seg2`/`keys`/`keylen`）再释放旧段与旧键缓冲；失败释放新建资源并保持旧映射不变；
- 辅助/内部函数：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 72`、`slot_size() = 32`、`seg_slots() = 524288`、`magic() = 7454429843038498817`、`seg_payload(cap)`、`supported<T>()`、`valid_header(h)`、`valid<T>(h)`、`load_elem<T>(h, off, fallback)`、`store_elem<T>(h, off, value)`、`seg_for(seg1, seg2, slot)`、`slot_off(slot)`、`hash_of(s)`、`tag_of(hv)`、`key_equals(...)` 与 `zero_arena`/`zero_segments`/`seg_free`/`find_empty_slot`/`store_entry` 等探测/槽读写辅助；
- 无效、伪造或损坏头部（`h <= 0`、长度/魔数/容量/计数/步长/句柄非法、重复句柄、段长度不符、`keylen != bytes.len(keys)`）返回 `0`/`false`/`fallback` 或 `free` 无操作，不读写槽载荷且不修改任何缓冲；`u16` 等非支持步长返回哨兵/`fallback` 且头部不变；调用者传入的键字节被复制，调用后修改或释放源缓冲不影响已存储键；无 `*_h` 辅助（公开 API 直接接收裸 `i64` 句柄）。

## `std.gpq`

纯 AnLang 实现的泛型优先队列模块 `GPQ<T>`（gap plan 12(f2b2) 其余部分实现 A/B/C，模块 `std.gpq`，模块计数保持 54，规格见 `docs/GENERIC_PQ.md` §3–§6/§9/§10，零 C 改动、不使用 `unsafe`/`ptr.*` 或新原语）。`GPQ<T>` 为线性结构体，字段为 `buf i64`、`len u64`、`cap u64`、`stride u32`、`flags u32`；底层单个 `bytes` 缓冲含 32 字节小端头部：`cap u64@0`、`len u64@8`、`seq u64@16`、`stride u32@24`、`flags u32@28`，随后为 `cap` 个固定 16 字节槽位（槽位 `i` 位于 `32 + i * 16`，槽内偏移 0 的低 `stride` 字节保存元素值、偏移 8 保存插入序号 `seq u64`，高字节由初始零填充保持 0）。支持 `u8`/`u32`/`u64` 步长 1/4/8 的 Copy 标量元素，经单态化 `(sizeof T)` 选择 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le` 读写。初始容量 8、最大容量 1048576、容量为 2 的幂，缓冲总长度恰为 `32 + cap * 16`。`valid<T>(h)` 先拒绝不支持步长与 `h <= 0`（不触碰 `bytes.*`），再只读校验头部（总长度、容量范围与 2 的幂、`len <= cap`、`stride == sizeof T`、`flags == 0`），不读写槽位、不修改缓冲。比较器冻结为 `(fn (params T T) (ret bool) (effects))`，`(cmp a b)` 为真表示 `a` 应先于 `b` 弹出；记录比较 `before` 先调用 `cmp(a,b)`，比较器视为相等时按较小插入序号 FIFO 排序，每次最多调用两次纯比较器；`push` 饱和递增头部 `seq`（达到 `u64::MAX` 后不再递增）：达到边界后继续 `push` 仍以 `u64::MAX` 写入新记录并保持头部 `seq = u64::MAX`，此后比较器视为相等且序号同为 `u64::MAX` 的记录不再保证严格 FIFO，次序由堆槽位决定但保持确定性；`clear` 重置 `seq = 0` 恢复序号空间。所有触碰 `bytes` 的函数声明 `(effects alloc)`（`new`/`len_h`/`capacity_h`/`len`/`capacity`/`push`/`pop`/`peek_or`/`clear`/`free` 与 `valid`/`load_elem`/`store_elem`/`grow_h`），纯辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`slot_off`/`supported`/`before`/`invalid` 声明 `(effects)`。实现 A/B/C 导出：

- `GPQ<T>`：线性结构体，字段 `buf i64`、`len u64`、`cap u64`、`stride u32`、`flags u32`；
- `new<T>() -> (GPQ T)`：创建初始容量 8、空队列（头部 `cap=8`、`len=0`、`seq=0`、`stride=sizeof T`、`flags=0`）；步长不受支持（如 `u16`）或分配/初始化失败返回全零哨兵并释放已分配缓冲；
- `len_h<T>(h i64) -> u64` / `capacity_h<T>(h i64) -> u64`：只读校验头部后返回 `len`/`cap`，无效、伪造或损坏头部返回 0；
- `len<T>(v (GPQ T)) -> u64` / `capacity<T>(v (GPQ T)) -> u64`：取出 `buf`、丢弃 `v` 后委托 `len_h`/`capacity_h`（不要求 `GPQ` 字段与头部一致），无效返回 0；
- `push<T>(v (GPQ T), x T, cmp (fn (params T T) (ret bool) (effects))) -> (GPQ T)`：校验 `valid<T>(buf)` 且 `GPQ` 的 `len`/`cap`/`stride`/`flags` 与头部一致；满时调用 `grow_h<T>` 倍增容量（夹取到 1048576）；按上滤（父下标 `(i - 1) >> 1`）与 `before` 插入记录并写回头部 `seq = saturating(s + 1)` 与 `len = old_len + 1`；成功返回更新后的 `GPQ<T>`；无效、字段不一致、达到最大容量或扩容/写入失败时丢弃 `x` 一次并原样返回输入 `v`，不修改头部与缓冲（扩容按回滚语义恢复长度）；
- `GPQPop<T>` / `GPQPeek<T>`：线性结构体，字段均为 `queue (GPQ T)` 与 `value T`，分别承载更新后的队列/输入队列原样与弹出/查看值；
- `pop<T>(v (GPQ T), fallback T, cmp (fn (params T T) (ret bool) (effects))) -> (GPQPop T)`：校验 `valid<T>(buf)` 且 `GPQ` 的 `len`/`cap`/`stride`/`flags` 与头部一致；空队列（`len == 0`）、无效、字段不一致时原样返回输入 `v` 与 `value = fallback`，不调用 `cmp`、不读写槽位或头部；非空时读取槽位 0 的根值 `rv`，令 `m = len - 1`：`m == 0` 仅写头部 `len = 0`（不触碰槽位，`cap`/`seq`/`stride`/`flags` 不变）并返回 `queue(len=0)` 与 `value = rv`；`m > 0` 读取末尾槽位 `len - 1` 的记录 `(lv, ls)`，从 `i = 0` 按 `left = 2*i + 1 < m` 选左右孩子中 `before` 更小者（存在右孩子时用 `before(rv2, rs2, lv2, ls2)` 比较），当 `before((bv, bs), (lv, ls))` 为真时把 `(bv, bs)` 写入槽位 `i` 并令 `i = best`，否则停止，循环后把 `(lv, ls)` 写入槽位 `i` 并写头部 `len = m`（容量与 `seq` 不变）；所有读写限于 `[0, len - 1]`；成功路径显式丢弃 `fallback` 一次，返回 `queue(buf, len=m, cap, stride, flags)` 与 `value = rv`；重复键按 `before` 的较小插入序号稳定 FIFO 弹出；
- `peek_or<T>(v (GPQ T), fallback T, cmp (fn (params T T) (ret bool) (effects))) -> (GPQPeek T)`：校验同 `pop`；非空时读取槽位 0 的根值并返回输入 `v` 原样字段与 `value = 根值`（成功路径丢弃 `fallback` 一次）；空、无效或字段不一致时返回输入 `v` 原样与 `value = fallback`；两种路径均不调用 `cmp`，不写头部或缓冲；
- `clear<T>(v (GPQ T)) -> (GPQ T)`：校验同 `pop`；成功时写头部 `seq = 0` 与 `len = 0`，保留 `cap`/`stride`/`flags` 与全部槽位字节，返回 `GPQ<T>{buf, len=0, cap, stride, flags}`（清零 `seq` 使后续 `push` 的稳定 FIFO 序号从头开始）；无效、字段不一致或头部写失败（尝试恢复旧 `seq`）时原样返回输入 `v` 且不修改头部/缓冲；
- `free<T>(v (GPQ T)) -> unit`：取出 `buf` 并丢弃 `v`；仅当 `valid<T>(buf)` 为真时释放 `bytes` 句柄恰好一次，无效或零句柄安全无操作；
- 辅助：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 32`、`slot_size() = 16`、`slot_off(index) = 32 + index * 16`、`supported<T>()`（`sizeof T ∈ {1,4,8}`）、`valid<T>(h)`、`load_elem<T>(h, off)`/`store_elem<T>(h, off, value)`（按步长 1/4/8 选择既有 `bytes.*` 原语，缺省 0/越界返回 false 且不写入）、`before<T>(a, sa, b, sb, cmp)`、`grow_h<T>(h)`（`bytes.reserve`/`set_len` 后写头部 `cap`，失败时 `bytes.truncate` 回滚并返回 false，保留 `len`/`seq`/`stride`/`flags` 与既有槽位，新槽位清零）、`invalid<T>()`（全零哨兵）。

实现 A/B/C 不提供迭代器、`each`/`fold` 回调、借用/引用访问器或其他容器；无效、伪造或损坏头部（`h <= 0`、截断头部、错误总长度、`cap` 为 0/非 2 的幂/超过 1048576、`len > cap`、`stride` 不匹配或非法、`flags != 0`、不支持步长）返回 `0`/原输入/`fallback`/无操作且头部与缓冲逐字节不变（`pop`/`peek_or` 返回输入队列原样与 `value = fallback`，不调用 `cmp`、不读写槽位；`clear` 原样返回输入且不写头部/缓冲），`free` 不释放无效句柄；空队列 `pop`/`peek_or` 同样返回 `fallback` 且不触碰缓冲；最大容量满队列的 `push` 原样返回输入并丢弃 `x`，`pop`/`peek_or`/`clear` 按上述语义处理（`pop` 在合法满队列上下滤并写回 `len - 1`，`clear` 清零 `len`/`seq` 保留容量与槽位）。比较器必须精确匹配纯效果函数类型，带 `io`/`alloc` 等效果、参数/返回类型或元数不符、非函数值实参、缺失 `(inst ...)`、消费后读取与纯调用者调用 `(effects alloc)` 操作按既有诊断拒绝；`GPQ`/`GPQPop`/`GPQPeek` 线性值与 `fallback` 在每个成功/失败路径恰好消费一次；`.anh` 接口缺少公开泛型模板报 `E_TYPE_INVALID [INTERFACE]`（`missing from interface`），篡改 `.anh` 的构建报 `interface mismatch` 且不写出产物或更新缓存。

实现 C 完成测试与文档加固并保持模块计数 54（纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`，公开签名与实现 A/B 行为不变）：扩展 `tests/gpq_smoke.py`（保留既有全部断言）覆盖泛型库模块（`push_u64`/`pop_u64`/`peek_u64`/`clear_u64` 包装与 `qop_generic<T>`）的 `.anh` 模板往返与 `anh --check` 模板体/签名/导入 `std.gpq` 模板变更检测、缺失模板 `E_TYPE_INVALID [INTERFACE]`、通过已校验 `.anh` 的跨模块 `(inst ...)` 与 `(fnref (inst cmp u64))` 消费、篡改 `.anh` 构建 `interface mismatch` 且不留下产物或缓存、`emit-llvm` 两次输出 SHA-256 一致与 `anl_mono_` `push`/`pop`/`peek_or`/`before` 实例符号且不泄漏模板、解释器与原生（ASan/LSan）输出逐行一致、`seq` 饱和（`u64::MAX` 与 `u64::MAX - 1` 伪造头部，记录序号与头部保持饱和并对照 Python 参考模型记录相等键的确定性次序退化）、填充槽位队列的损坏头部与固定种子 `0x67707102` 伪造头部 fuzz（含 `u16` 哨兵，全部公开 API 除 `new` 外返回哨兵/原值且头部与全部槽位逐字节不变），以及 `pop`/`peek_or`/`clear` 的错误 `fallback` 类型、消费后读取、缺失 `(inst ...)` 与纯调用者效果不匹配负例；同步 `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md`（逐字节一致）。

## `std.gmap`

纯 AnLang 实现的泛型哈希映射模块 `GMap<K, V>`（gap plan 12(f2b2) 其余部分实现 A（阶段 A）、实现 B（阶段 B）、实现 C（阶段 C 测试与文档加固）与实现 D（阶段 D 纯回调 `each`/`fold`，公开既有签名不变），模块 `std.gmap`，模块计数 54→55，规格见 `docs/GENERIC_MAP.md` §3–§6/§9/§10，零 C 改动、不使用 `unsafe`/`ptr.*` 或新原语）。`GMap<K, V>`、`GMapPut<K, V>` 与 `GMapRemove<K, V>` 为线性结构体，字段分别为 `buf i64`/`len u64`/`cap u64`/`kstride u32`/`vstride u32`/`flags u32`、`map (GMap K V)`/`ok bool`/`had bool`/`old V` 与 `map (GMap K V)`/`ok bool`/`had bool`/`old V`；底层单个 `bytes` 缓冲含 64 字节小端头部：`magic u64@0`（`7452720092032270337`）、`cap u64@8`、`len u64@16`、`tombs u64@24`、`kstride u32@32`、`vstride u32@36`、`flags u32@40`、`pad u32@44`、`reserved0 u64@48`、`reserved1 u64@56`，随后为 `cap` 个固定 32 字节槽位（槽位 `i` 位于 `64 + i * 32`，`state u32@0` 为 0 空/1 存活/2 墓碑、槽内偏移 8 的低 `kstride` 字节存键、偏移 16 的低 `vstride` 字节存值、`reserved u64@24` 恒 0）。支持 `u8`/`u32`/`u64`（步长 1/4/8）的 Copy 标量键与值，经单态化 `(sizeof K)`/`(sizeof V)` 选择 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le` 读写。哈希与相等为显式纯函数值 `hash (fn (params K) (ret u64) (effects))` 与 `eq (fn (params K K) (ret bool) (effects))`；`mix64` 位混合后 `probe_start(hv, cap) = mix64(hv) & (cap - 1)`，有界线性探测最多 `cap` 步（`state 0` 停止未找到、`state 1` 调用 `eq(stored, query)`、墓碑与未知状态跳过且不调用 `eq`）。初始容量 8、最大容量 1048576、容量为 2 的幂，缓冲总长度恰为 `64 + cap * 32`；`put` 在 `(len + tombs) * 10 >= cap * 7` 时执行负载检查：存活条目达到 70%（`len * 10 >= cap * 7`）时容量翻倍（`cap == 1048576` 时直接失败不扩容），否则在同容量重排压缩墓碑（`tombs` 归零）；插入可复用首个墓碑并递减 `tombs`，覆盖已有键不追加槽，删除仅置墓碑、`len` 饱和减 1 且不缩容。`valid_header(h)` 只读校验头部（`h > 0`、长度、魔数、容量范围与 2 的幂、`len`/`tombs`/`len + tombs <= cap`、步长 `1/4/8`、`flags`/`pad`/保留字段为 0），`valid<K, V>(h)` 先检查支持步长再校验头部与 `kstride`/`vstride` 匹配 `sizeof K`/`sizeof V`。所有触碰 `bytes` 的函数声明 `(effects alloc)`，纯辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported_k`/`supported_v`/`mix64`/`probe_start`/`invalid` 声明 `(effects)`。热路径优化（基准见 `docs/BENCHMARKS.md`）：`valid_header`/`valid` 在长度校验后以 unchecked u64 合并读取头部字段，探测、值读取、删除与 `rehash_buf` 在验证后使用 unchecked 槽位/键值读写（公开 `load_key`/`store_key`/`load_val`/`store_val` 的越界/无效安全回退与全部损坏头部行为不变）。实现 A+B+C+D 导出：

- `new<K, V>() -> (GMap K V)`：创建初始容量 8 的空映射并清零 320 字节缓冲，写入头部 `magic`/`cap=8`/`len=0`/`tombs=0`/`kstride`/`vstride`/`flags=0` 与零保留字段；不支持步长（如 `u16`）或失败释放已分配缓冲并返回全零哨兵；
- `len_h<K, V>(h i64) -> u64` / `capacity_h<K, V>(h i64) -> u64`：校验 `valid<K, V>(h)` 后返回头部的 `len`/`cap`，无效或损坏头部返回 0；
- `len<K, V>(v (GMap K V)) -> u64` / `capacity<K, V>(v (GMap K V)) -> u64`：取出 `buf`、丢弃 `v` 后委托 `len_h`/`capacity_h`（不要求结构体字段一致），无效返回 0；
- `contains_h<K, V>(h i64, key K, hash, eq) -> bool` / `get_or_h<K, V>(h i64, key K, fallback V, hash, eq) -> V`：只校验 `valid<K, V>(h)` 后按有界线性探测查询，不消费结构体；无效/损坏/步长不支持/未命中返回 `false`/`fallback`；
- `contains<K, V>(v (GMap K V), key K, hash, eq) -> bool` / `get_or<K, V>(v (GMap K V), key K, fallback V, hash, eq) -> V`：校验 `valid<K, V>(buf)` 与 `len`/`cap`/`kstride`/`vstride`/`flags` 字段一致后探测；命中时 `get_or` 读取槽内值并丢弃 `fallback` 一次，未命中返回 `fallback`；无效/不匹配路径不调用 `hash`/`eq`、不读写槽位；
- `put<K, V>(v (GMap K V), key K, value V, hash, eq) -> (GMapPut K V)`：校验头部与字段快照后先执行 §5.1 负载检查（70% 存活时翻倍容量、达到最大容量直接失败且缓冲逐字节不变；存活比例低于 70% 但占用率达 70% 时同容量重排压缩墓碑并清零 `tombs`，重排失败返回原映射且旧缓冲逐字节不变），成功重排后以新句柄继续；随后按 §4.3 进行插入探测：已有键覆盖只写值字段并返回 `ok=true`、`had=true`、`old=旧值`（不改 `len`/`tombs`），新键依次写键、值、状态（状态最后写）并在复用墓碑时递减 `tombs`、递增 `len`，返回 `ok=true`、`had=false`、`old=zero<V>`；任何失败返回 `ok=false`、`had=false`、`old=zero<V>` 且输入映射语义不变（已成功重排时为合法重排映射），`key`/`value` 与 `v` 在所有路径恰好消费一次；
- `remove<K, V>(v (GMap K V), key K, hash, eq) -> (GMapRemove K V)`：校验头部与字段快照后按 §4.3 探测；命中时读取旧值、将槽状态置为墓碑 `2`、`len` 饱和减 1、`tombs` 加 1（不超过 `cap`），返回 `GMapRemove{map=更新后的映射, ok=true, had=true, old=被删值}` 且从不缩容；未命中返回 `map` 原样、`ok=true`、`had=false`、`old=zero<V>`；无效/不匹配/步长不支持返回 `map` 原样、`ok=false`、`had=false`、`old=zero<V>` 且不写头部/槽位、不调用 `hash`/`eq`；
- `clear<K, V>(v (GMap K V)) -> (GMap K V)`：校验头部与字段快照；成功时用 `bytes.set_len(h, 0)` 再 `bytes.set_len(h, 64 + cap * 32)` 清零全部槽位，恢复 `magic`/`cap` 并写回 `len=0`、`tombs=0`、`kstride`/`vstride`/`flags`/保留字段，返回同 `buf`、`len=0`、`cap`/步长/`flags` 保持的新 `GMap`，之后可继续复用；无效/不匹配原样返回 `v` 且不写字节；
- `rehash<K, V>(v (GMap K V), new_cap u64, hash, eq) -> (GMap K V)`：校验头部、字段快照与 `new_cap ∈ [8, 1048576]` 为 2 的幂且 `new_cap >= len`；按 §5.2 分配并清零新缓冲、只复制存活（`state == 1`）条目、墓碑与未知状态不复制、`tombs=0`，不调用 `eq`；仅全部成功后才释放旧缓冲并返回 `cap=new_cap`、`len=存活数` 的新映射，非法参数或重排失败原样返回 `v` 且旧缓冲逐字节不变；
- `each<K, V>(v (GMap K V), f (fn (params K V) (ret unit) (effects))) -> unit`：先校验 `valid<K, V>(buf)` 与 `len`/`cap`/`kstride`/`vstride`/`flags` 字段一致性；有效时按槽位索引 `0..cap-1` 升序仅对存活（`state == 1`）条目经 `load_key`/`load_val` 读取键值并调用纯回调 `f(k, v)` 一次，跳过空槽与墓碑，遍历结束后释放 `bytes` 句柄恰好一次并返回 `unit`；无效/伪造/损坏头部、字段不匹配或 `u16` 等不支持步长时不调用回调、不读取槽位、不释放句柄且缓冲逐字节不变；回调必须为纯效果 `(effects)`，效果按既有函数值精确匹配与 `call.fn` 调用者合并规则检查（`io`/`alloc` 回调或纯调用者调用均报既有诊断），纯回调无法重入分配操作；
- `fold<K, V, A>(v (GMap K V), init A, f (fn (params A K V) (ret A) (effects))) -> A`：校验与单次释放规则同 `each<K, V>`，有效时按槽位升序以 `acc = init` 依次执行 `acc = f(acc, k, v)` 返回最终累加值；空映射返回 `init`，无效/伪造/损坏头部、字段不匹配或 `u16` 步长不调用回调、不读取槽位、不释放句柄并返回 `init`；回调为纯效果并按既有函数值/效果规则检查；
- `free<K, V>(v (GMap K V)) -> unit`：取出 `buf` 并丢弃 `v`；仅当 `valid<K, V>(buf)` 为真时释放 `bytes` 句柄恰好一次，无效或零句柄安全无操作；
- 辅助/内部函数：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 64`、`slot_size() = 32`、`magic() = 7452720092032270337`、`slot_off(index) = 64 + index * 32`、`supported_k<K>()`/`supported_v<V>()`（`sizeof ∈ {1,4,8}`）、`mix64(x)`、`probe_start(hv, cap)`、`valid_header(h)`、`valid<K, V>(h)`、`load_key<K>(h, off)`/`store_key<K>(h, off, value)`/`load_val<V>(h, off)`/`store_val<V>(h, off, value)`（按步长 1/4/8 选择既有 `bytes.*` 原语，越界/无效安全返回 0/`false` 且不写入）、`invalid<K, V>()`，内部探测/槽写入辅助 `find_slot`/`find_insert_slot`/`store_slot` 与内部重排辅助 `rehash_buf<K, V>(h, new_cap, hash, eq) -> i64`（不导出；成功释放旧缓冲返回新句柄，失败返回 `0` 且旧缓冲不变）。

实现 A+B+C+D 不提供迭代器、借用/引用访问器或其他容器；实现 D 追加纯回调模板 `each<K, V>`/`fold<K, V, A>`（阶段 D；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、不改变既有公开签名与 A/B/C 行为、模块计数保持 55、不使用 `hash`/`eq`），其验收入口为 `make gmap-each-test`（`tests/gmap_each_smoke.py`，raw 标记 `GMAP_EACH_OK`）；无效、伪造或损坏头部（`h <= 0`、截断头部、错误总长度、错误魔数、`cap` 为 0/4/3/1048577/非 2 的幂、`len > cap`、`tombs > cap`、`len + tombs > cap`、`kstride`/`vstride` 非法或与 `sizeof` 不符、`flags`/`pad`/保留字段非 0、`u16` 等不支持步长）以及字段快照不一致均返回 `0`/`false`/`fallback`/`ok=false` 或原输入映射/`free` 无操作，且头部与全部槽位逐字节不变；函数值 `hash`/`eq` 为 Copy 静态函数引用，不 `drop`/`cast`/`const`，不存入映射或头部；重排期间旧缓冲与新缓冲短暂并存，成功后立即释放旧缓冲，最大容量缓冲为 33554496 字节。

## `std.gset`

纯 AnLang 实现的泛型哈希集合模块 `GSet<K>`（gap plan 12(f2b2) 其余部分实现 A+B+C（阶段 A 模块骨架与固定容量核心 API，阶段 B 删除/清空/重排与增长边界，阶段 C 接口/模板、确定性、固定种子伪造头部 fuzz 与负例诊断加固）与实现 D（阶段 D 纯回调 `each`/`fold`，公开既有签名不变），模块 `std.gset`，模块计数 55→56（实现 A 引入，实现 B/C 保持 56），规格见 `docs/GENERIC_SET.md` §3–§6/§8–§10，零 C 改动、不使用 `unsafe`/`ptr.*` 或新原语）。`GSet<K>`、`GSetInsert<K>` 与 `GSetRemove<K>` 为线性结构体，字段分别为 `buf i64`/`len u64`/`cap u64`/`stride u32`/`flags u32`、`set (GSet K)`/`ok bool`/`inserted bool` 与 `set (GSet K)`/`ok bool`/`removed bool`；底层单个 `bytes` 缓冲含 48 字节小端头部：`magic u64@0`（`7454413357118914561`，`0x6773657400000001`）、`cap u64@8`、`len u64@16`、`tombs u64@24`、`stride u32@32`、`flags u32@36`、`reserved u64@40`，随后为 `cap` 个固定 16 字节槽位（槽位 `i` 位于 `48 + i * 16`，`state u32@0` 为 0 空/1 存活/2 墓碑、槽内偏移 `4..7` 保留恒 0、偏移 8 的低 `stride` 字节存键、键字段高位字节恒 0）。支持 `u8`/`u32`/`u64`（步长 1/4/8）的 Copy 标量键，经单态化 `(sizeof K)` 选择 `bytes.get_u8`/`set_u8`、`load_u32_le`/`store_u32_le`、`load_u64_le`/`store_u64_le` 读写。哈希与相等为显式纯函数值 `hash (fn (params K) (ret u64) (effects))` 与 `eq (fn (params K K) (ret bool) (effects))`；`mix64` 位混合后 `probe_start(hv, cap) = mix64(hv) & (cap - 1)`（与 `std.gmap` 逐位一致），有界线性探测最多 `cap` 步（`state 0` 停止未找到、`state 1` 调用 `eq(stored, query)`、墓碑与未知状态跳过且不调用 `eq`）。初始容量 8、最大容量 1048576、容量为 2 的幂，缓冲总长度恰为 `48 + cap * 16`（初始 176 字节）。`valid_header(h)` 只读校验头部（`h > 0`、长度、魔数、容量范围与 2 的幂、`len`/`tombs`/`len + tombs <= cap`、步长 `1/4/8`、`flags`/`reserved` 为 0），`valid<K>(h)` 先检查支持步长再校验头部与 `stride` 匹配 `sizeof K`。所有触碰 `bytes` 的函数声明 `(effects alloc)`，纯辅助 `max_cap`/`initial_cap`/`header_len`/`slot_size`/`magic`/`slot_off`/`supported`/`mix64`/`probe_start`/`invalid` 声明 `(effects)`。热路径优化（基准见 `docs/BENCHMARKS.md`）：`valid_header`/`valid` 在长度校验后以 unchecked u64 合并读取头部字段，探测、键读写、删除与 `rehash_buf` 在验证后使用 unchecked 槽位/键读写（公开 `load_key`/`store_key` 的安全回退与全部损坏头部行为不变）。实现 A+B+C+D 导出：

- `new<K>() -> (GSet K)`：创建初始容量 8 的空集合并清零 176 字节缓冲，写入头部 `magic`/`cap=8`/`len=0`/`tombs=0`/`stride`/`flags=0` 与零保留字段；不支持步长（如 `u16`）或失败释放已分配缓冲并返回全零哨兵；
- `len_h<K>(h i64) -> u64` / `capacity_h<K>(h i64) -> u64`：校验 `valid<K>(h)` 后返回头部的 `len`/`cap`，无效或损坏头部返回 0；
- `len<K>(v (GSet K)) -> u64` / `capacity<K>(v (GSet K)) -> u64`：取出 `buf`、丢弃 `v` 后委托 `len_h`/`capacity_h`（不要求结构体字段一致），无效返回 0；
- `contains_h<K>(h i64, key K, hash, eq) -> bool`：只校验 `valid<K>(h)` 后按有界线性探测查询，不消费结构体；无效/损坏/步长不支持/未命中返回 `false` 且无效路径不调用 `hash`/`eq`；
- `contains<K>(v (GSet K), key K, hash, eq) -> bool`：校验 `valid<K>(buf)` 与 `len`/`cap`/`stride`/`flags` 字段一致后探测；无效/不匹配路径不调用 `hash`/`eq`、不读写槽位；消费 `v` 与 `key` 各一次；
- `insert<K>(v (GSet K), key K, hash, eq) -> (GSetInsert K)`：校验头部与字段快照后先执行 70% 负载检查：当 `(len + tombs) * 10 >= cap * 7` 时，若 `len * 10 >= cap * 7` 且 `cap < max_cap` 则以 `cap * 2` 重排扩容（`cap == max_cap` 时直接返回 `ok=false`、`inserted=false`，头部与槽位逐字节不变），否则以同容量内部重排压缩墓碑并清零 `tombs`；重排成功后重新读取头部 `cap`/`len`/`tombs` 再探测。已有键返回 `ok=true`、`inserted=false` 且不写任何字节；新键先写键字段、最后写槽状态 `1`（复用墓碑时递减 `tombs`）并递增 `len`，返回 `ok=true`、`inserted=true`；失败路径集合语义不变、`ok=false`、`inserted=false`，`key` 与 `v` 在所有路径恰好消费一次；
- `remove<K>(v (GSet K), key K, hash, eq) -> (GSetRemove K)`：校验头部与字段快照后按有界线性探测查找；命中时把槽状态置为墓碑 `2`、`len` 饱和减 1、`tombs` 加 1，返回 `GSetRemove{set=更新后的集合, ok=true, removed=true}`；未命中返回 `set` 原样、`ok=true`、`removed=false`；无效/不匹配/步长不支持返回 `set` 原样、`ok=false`、`removed=false`；从不缩容，`key` 与 `v` 在所有路径恰好消费一次；
- `clear<K>(v (GSet K)) -> (GSet K)`：校验头部与字段快照后用 `set_len(0)` 再 `set_len(48 + cap * 16)` 清零全部槽位并恢复头部 `magic`/`cap`/`stride`/`flags`/保留字段，`len=0`、`tombs=0`，保留 `cap`/步长/`flags`/`magic` 与 `buf` 并返回 `len=0` 的新集合；无效/不匹配原样返回 `v` 且缓冲逐字节不变；
- `rehash<K>(v (GSet K), new_cap u64, hash, eq) -> (GSet K)`：校验头部、字段快照与 `new_cap ∈ [8, 1048576]` 为 2 的幂且 `new_cap >= len`；按 §5.2 构建新缓冲并原子替换，成功释放旧缓冲并返回 `cap=new_cap`、`len=存活数`、`tombs=0` 的新集合；非法参数或重排失败原样返回 `v` 且旧缓冲逐字节不变；保留不调用的 `eq` 参数，重排不调用 `eq`；
- `each<K>(v (GSet K), f (fn (params K) (ret unit) (effects))) -> unit`：先校验 `valid<K>(buf)` 与 `len`/`cap`/`stride`/`flags` 字段一致性；有效时按槽位索引 `0..cap-1` 升序仅对存活（`state == 1`）条目经 `load_key` 读取键并调用纯回调 `f(k)` 一次，跳过空槽与墓碑，遍历结束后释放 `bytes` 句柄恰好一次并返回 `unit`；无效/伪造/损坏头部、字段不匹配或 `u16` 等不支持步长时不调用回调、不读取槽位、不释放句柄且缓冲逐字节不变；回调必须为纯效果 `(effects)`，效果按既有函数值精确匹配与 `call.fn` 调用者合并规则检查（`io`/`alloc` 回调或纯调用者调用均报既有诊断），纯回调无法重入分配操作；
- `fold<K, A>(v (GSet K), init A, f (fn (params A K) (ret A) (effects))) -> A`：校验与单次释放规则同 `each<K>`，有效时按槽位升序以 `acc = init` 依次执行 `acc = f(acc, k)` 返回最终累加值；空集合返回 `init`，无效/伪造/损坏头部、字段不匹配或 `u16` 步长不调用回调、不读取槽位、不释放句柄并返回 `init`；回调为纯效果并按既有函数值/效果规则检查；
- `free<K>(v (GSet K)) -> unit`：取出 `buf` 并丢弃 `v`；仅当 `valid<K>(buf)` 为真时释放 `bytes` 句柄恰好一次，无效或零句柄安全无操作；
- 辅助/内部函数：`max_cap() = 1048576`、`initial_cap() = 8`、`header_len() = 48`、`slot_size() = 16`、`magic() = 7454413357118914561`、`slot_off(index) = 48 + index * 16`、`supported<K>()`（`sizeof ∈ {1,4,8}`）、`mix64(x)`、`probe_start(hv, cap)`、`valid_header(h)`、`valid<K>(h)`、`load_key<K>(h, off)`/`store_key<K>(h, off, value)`（按步长 1/4/8 选择既有 `bytes.*` 原语，越界/无效安全返回 0/`false` 且不写入）、`invalid<K>()`，内部探测/槽写入辅助 `find_slot`/`find_insert_slot`/`store_slot` 与内部重排辅助 `rehash_buf<K>(h, new_cap, hash, eq) -> i64`（`(private)`，不导出；新缓冲由 `set_len` 清零、只复制 `state == 1` 槽位的 8 字节键字段、以 `hash` 重新探测、墓碑不复制且 `tombs=0`；全部成功后才释放旧缓冲并返回新句柄，失败返回 `0` 且旧缓冲逐字节不变）。

实现 A+B+C+D 不提供迭代器、借用/引用访问器或其他容器；实现 D 追加纯回调模板 `each<K>`/`fold<K, A>`（阶段 D；纯 AnLang、零 C 改动、无 `unsafe`/`ptr.*`、不改变既有公开签名与 A+B+C 行为、模块计数保持 56、不使用 `hash`/`eq`），其验收入口为 `make gmap-each-test`（`tests/gset_each_smoke.py`，raw 标记 `GSET_EACH_OK`）；无效、伪造或损坏头部（`h <= 0`、截断头部、错误总长度、错误魔数、`cap` 为 0/4/3/1048577/非 2 的幂、`len > cap`、`tombs > cap`、`len + tombs > cap`、`stride` 非法或与 `sizeof` 不符、`flags`/`reserved` 非 0、`u16` 等不支持步长）以及字段快照不一致均返回 `0`/`false`/`ok=false` 或原输入集合/`free` 无操作，且头部与全部槽位逐字节不变；函数值 `hash`/`eq` 为 Copy 静态函数引用，不 `drop`/`cast`/`const`，不存入集合或头部；重排期间旧缓冲与新缓冲短暂并存，成功后立即释放旧缓冲，最大容量缓冲为 `48 + 1048576 * 16 = 16777264` 字节（约 16 MiB）；阶段 C 扩展 `tests/gset_smoke.py`（保留既有断言）补齐 `.anh` 模板条目与 `anh --check` 模板体/签名/依赖模板变更检测、缺失 `std__gset__*` 模板触发 `E_TYPE_INVALID [INTERFACE]`、篡改 `.anh` 后 `build` 报 `interface mismatch` 且无输出/`.anlcache`/`.anlinstcache`、跨模块 `(inst ...)` 与 `(fnref (inst hash_any/eq_any u64))` 覆盖 `insert`/`contains_h`/`remove`/`clear`/`rehash` 的解释器/原生 ASan/LSan parity、`emit-llvm` 两次 SHA-256 一致与 `anl_mono_` 实例符号（含 `remove`/`clear`/`rehash` 且无模板泄漏）、固定种子 `0x67736575` 伪造/损坏头部（含 `u16` 哨兵与 `rehash` 非 2 的幂/越界/`< len` 回滚、trap hash/eq 证明无效路径不调用）fuzz 及补充负例诊断探针；测试入口 `make gset-test`（`tests/gset_smoke.py`）。

## `std.mem`

纯 AnLang 内存管理模块，提供 arena（bump）分配子面与 generational 句柄表子面；完整设计与后续迁移计划（10(d)）见 `docs/STDLIB_MEM.md`。

arena 状态保存在单个 `bytes` 缓冲句柄内，总逻辑长度恒为 `32 + cap`：32 字节头部依次存放魔数 `ANL_MEM_MAGIC`（`0x414E4C4D454D3031`，偏移 0）、版本 `1`（偏移 8）、payload 容量 `cap`（偏移 16，2 的幂，范围 `[256, 16777216]`）与已用字节数 `used`（偏移 24，`<= cap`）；数据区从偏移 32 开始。所有函数声明 `(effects alloc)`，不抛错、不使用 `errno`，失败返回 `0`/`false`，成功分配返回缓冲内绝对字节偏移（`>= 32`），新分配与复用区域均不保证清零。

- `arena_new(initial_cap u64) -> i64`：创建 arena；`initial_cap == 0` 取默认 256，否则向上取 2 的幂并夹取到 `[256, 16777216]`；超过 `ANL_MEM_MAX_CAP`（16777216）或分配失败返回 0；
- `arena_alloc(a i64, size u64, align u64) -> u64`：按 `align ∈ {1, 2, 4, 8, 16}` 对齐分配 `size` 字节；必要时容量倍增（上限 16 MiB）；`size == 0`、非法对齐、无效/伪造句柄、算术溢出、超出上限或扩容失败返回 0 且不修改 `used`/`cap`；
- `arena_reset(a i64) -> bool`：将 `used` 置 0，保留容量与底层缓冲且不清零旧字节，无效句柄返回 false；
- `arena_used(a i64) -> u64`：当前已用字节数，无效句柄返回 0；
- `arena_checkpoint(a i64) -> u64`：返回回滚标记 `32 + used`（空 arena 为 32），无副作用，无效句柄返回 0；
- `arena_restore(a i64, mark u64) -> bool`：要求 `32 <= mark <= 32 + used`，令 `used = mark - 32`（LIFO 由调用者保证，不清零旧字节）；无效句柄或越界标记返回 false 且 `used` 不变；
- `arena_free(a i64) -> bool`：校验头部后释放底层缓冲并使旧句柄失效；无效、伪造或已释放句柄返回 false 且不调用 `bytes.free`；
- 头部校验拒绝跨类型、伪造或损坏句柄（魔数、版本、容量范围与 2 的幂、`used <= cap`、`bytes.len(a) == 32 + cap`）；`valid` 在 `bytes.len` 范围检查后使用 unchecked 头字段读取以加速校验（拒绝行为不变）。

句柄表状态保存在单个 `bytes` 缓冲句柄内，总逻辑长度恒为 `64 + cap*32 + payload_cap`：64 字节头部依次存放魔数 `ANL_HSLOT_MAGIC`（`0x414E4C484C534C54`，偏移 0）、版本 `1`（偏移 8）、槽数 `cap`（偏移 16，2 的幂，范围 `[8, 1048576]`）、`live_count`（偏移 24）、`free_head`（偏移 32）、`next_unused`（偏移 40）、`payload_cap`（偏移 48，0 或不超过 16777216 的 2 的幂）与 `payload_used`（偏移 56）；随后是 `cap * 32` 字节的固定槽数组，每槽依次存放 `state`（u32，偏移 0：0=free、1=live、2=tombstone）、`generation`（u32，偏移 4，初始 1，释放时递增并在 `0xFFFFFFFF` 后跳过 0 回绕到 1）、`payload_off`（u64，偏移 8）、`payload_size`（u64，偏移 16）与 `next_free`（u64，偏移 24）；最后是 payload 区（基址 `64 + cap*32`，容量从 0 按需倍增到 16 MiB）。句柄编码为 `(generation << 32) | (slot + 1)`，`0` 永不有效；释放只写 tombstone、推进世代并把槽压入嵌入式自由链表，payload 保留到销毁。所有函数声明 `(effects alloc)`。

- `hslot_new(cap u64) -> i64`：创建定长槽数句柄表；`cap == 0` 取默认 8，否则向上取 2 的幂并夹取下限 8；`cap > 1048576` 或分配失败返回 0；
- `hslot_alloc(t i64, payload_size u64) -> u64`：优先从自由链表复用 tombstone 槽，否则取 `next_unused` 新槽；在 payload 区按 8 字节对齐分配 `payload_size` 字节并按需倍增容量（上限 16 MiB）；返回非 0 句柄；无效表、`payload_size == 0`、表满、超上限/溢出或扩容失败返回 0 且不修改槽位、自由链表、计数或 `payload_used`；
- `hslot_resolve(t i64, h u64) -> u64`：校验表头、槽位范围、槽为 live 且世代匹配以及 payload 偏移一致后返回 payload 绝对偏移（可配合 `bytes.load_u64_le`/`store_u64_le` 访问）；无效表、`h == 0`、越界、陈旧世代、已释放槽或内部偏移不一致返回 0，无副作用；
- `hslot_free(t i64, h u64) -> bool`：校验 live 槽与世代匹配后标为 tombstone、递增世代（跳过 0）、压入自由链表并令 `live_count` 减 1，不回收 payload；无效表、`h == 0`、越界、陈旧/重复释放或非 live 槽返回 false；
- `hslot_live_count(t i64) -> u64`：当前 live 槽数量，无副作用，无效句柄返回 0；
- `hslot_destroy(t i64) -> bool`：校验头部后一次性释放槽数组与 payload 区并使旧句柄失效；无效、伪造或已销毁句柄返回 false 且不调用 `bytes.free`；
- 内部辅助 `next_generation(g u32) -> u32` 实现世代递增与 `0xFFFFFFFF -> 1` 回绕（`0` 永不作为世代）；句柄表头部校验拒绝跨类型、伪造或损坏句柄（魔数、版本、`cap` 范围与 2 的幂、各计数约束、`payload_cap` 约束与 `bytes.len(t) == 64 + cap*32 + payload_cap`）。

## `std.mstr`

纯 AnLang 可变字符串模块（池 + 世代槽表；阶段 11(b)–11(d2) 已实现，11(e) 条件阶段以无代码改动 + 基准实测证据关闭、11(f) 文档与同步收尾完成，后续显式生命周期切片补齐 `detach` 与 `clear_and_release`；完整设计、决策记录与弃用时间表见 `docs/MUTABLE_STRING.md`）。可变字符串句柄为 `u64`，编码 `(generation << 32) | (slot + 1)`（高 32 位世代永不为 0）；池句柄为 `i64`（0 无效）。池状态保存在单个 `bytes` 缓冲内：64 字节头部依次为魔数 `0x414E4C4D53545250`（`4705782555642974800`，偏移 0）、版本 `1`（偏移 8）、槽数 `cap`（偏移 16，2 的幂，范围 `[8, 1048576]`）、`live`（偏移 24）、自由链表头 `free_head`（偏移 32，`slot + 1` 编码）、`next_unused`（偏移 40）与保留字段（偏移 48、56，恒为 0）；随后是 `cap * 32` 字节固定槽表，每槽依次存放 `state`（u32，偏移 0：0=free、1=live、2=tombstone）、`generation`（u32，偏移 4，初始 1，释放时递增并在 `0xFFFFFFFF` 后回绕到 1）、数据缓冲句柄 `data_handle`（i64，偏移 8）、字节长度 `len`（u64，偏移 16）与 `next_free`（u64，偏移 24）。每个存活句柄独占独立 `bytes` 数据缓冲；`free` 立即 `bytes.free` 数据缓冲并把槽标为 tombstone、推进世代、压入自由链表，`detach` 则把内容所有权转移为独立不可变 `string` 后立即回收槽位，`clear_and_release` 释放当前容量并换成 8 字节最小缓冲而保持句柄存活，因此陈旧、重复或伪造句柄在读取数据前即被确定性拒绝。所有函数声明 `(effects alloc)`，不抛错、不使用 `errno`，失败返回 `0`/`false` 且不部分修改状态（失败不消耗槽、不改变长度/容量/内容）。

- `pool_new(max_live u64) -> i64`：创建池；`max_live == 0` 取默认 8，否则向上取 2 的幂并夹取到 `[8, 1048576]`；`max_live > 1048576` 或分配失败返回 0；
- `pool_destroy(pool i64) -> bool`：校验池头后释放所有 live 数据缓冲及池缓冲；无效或伪造池返回 false 且不调用 `bytes.free`；销毁后的池句柄按约定不得再使用；
- `pool_live(pool i64) -> u64`：当前 live 槽数，无效池返回 0；
- `is_live(pool i64, h u64) -> bool`：校验池头、句柄编码、槽为 live 且世代匹配（用于区分空串与失败/陈旧句柄）；
- `new(pool i64) -> u64`：创建空字符串，默认容量 64；优先复用自由链表中的 tombstone 槽，否则推进 `next_unused`；池无效、池满或分配失败返回 0 且不消耗槽；
- `with_cap(pool i64, cap u64) -> u64`：创建空字符串，初始容量 `max(cap, 8)`；`cap == 0` 等价于 `new`（容量 64）；`cap > 16777216`、无效池、池满或分配失败返回 0；
- `len(pool i64, h u64) -> u64`：返回字节长度，不修改；无效/陈旧句柄返回 0（与空串的 0 重合，可用 `is_live` 区分）；
- `capacity(pool i64, h u64) -> u64`：返回当前已分配字节容量，不修改；无效/陈旧句柄返回 0（与空串句柄可能返回 0 的情形同样以 `is_live` 区分）；
- `append(pool i64, h u64, s string) -> bool`：追加 `s` 的全部字节；容量不足时按 checked 加法与 `max(need, current * 2)` 增长（上限 16 MiB / `16777216`）；无效/陈旧句柄、溢出、超上限或分配失败返回 false 且长度、容量与内容不变；
- `append_byte(pool i64, h u64, b u32) -> bool`：追加 `b & 0xFF`，失败语义同上；
- `append_slice(pool i64, h u64, s string, start u64, end u64) -> bool`：追加 `s[start, end)`；`start >= str.len(s)` 或 `start >= end` 时无操作返回 true，`end > str.len(s)` 截断到 `str.len(s)`；无效/陈旧句柄或容量失败返回 false；
- `append_range(pool i64, h u64, start u64, end u64) -> bool`：按调用前的旧长度追加本句柄自身的字节 `[start, end)`（按字节下标，不验证 UTF-8 边界）；`start >= len` 或 `start >= end` 时无操作返回 true，`end > len` 截断到 `len`；先按 checked 加法检查 `need = len + (clamped_end - start)` 与 16 MiB 上限并一次性预留/增长容量，再从旧偏移复制到新区域，因此自追加/重叠别名与扩容导致的数据指针变化都是安全的；无效/陈旧句柄、溢出、超上限或分配失败返回 false 且长度/容量/内容不变；
- `replace(pool i64, h u64, from string, to string) -> bool`：从左到右替换全部非重叠出现的 `from` 为 `to`（匹配后从 `pos + str.len(from)` 继续，按字节比较）；`from == ""` 时无操作返回 true；目标长度使用 checked 加法并检查 16777216 字节上限；实现先扫描计算目标长度，再把完整结果写入独立的新数据缓冲（容量 `max(new_len, 8)`），写完后原子替换槽中的 `data_handle`/`len` 并释放旧缓冲，因此旧缓冲在 `from`/`to` 读取期间保持有效，失败时原内容、长度与容量不变；`from`/`to` 不得是本句柄未失效的 `view`（调用者前置条件）；
- `trim(pool i64, h u64) -> bool`：原地去除首尾满足字节值 `<= 0x20` 的字节（按字节、不具 UTF-8 感知，与 `str.trim_start`/`str.trim_end` 口径一致）；保留区间通过 `bytes.copy_within` 前移到偏移 0 并缩短逻辑长度，容量保留、句柄保持 live 且世代不变；无首尾空白或空串成功且不变；无效/陈旧句柄返回 false；
- `trim_end(pool i64, h u64) -> bool`：仅去除尾部字节值 `<= 0x20` 的字节并缩短逻辑长度，容量保留、句柄保持 live；空串或无尾部空白成功且不变；无效/陈旧句柄返回 false；
- `clear(pool i64, h u64) -> bool`、`reset(pool i64, h u64) -> bool`、`reuse(pool i64, h u64) -> bool`：同义操作，把逻辑长度置 0 并保留已分配容量，句柄保持 live 且世代不变；无效/陈旧句柄返回 false；
- `free(pool i64, h u64) -> bool`：释放数据缓冲、槽标为 tombstone、世代递增（跳过 0）并压入自由链表；重复释放、陈旧或伪造句柄返回 false 且不触碰已释放内存；
- `detach(pool i64, h u64) -> string`：把当前内容所有权转移为独立不可变 `string` 并立即回收槽位（效果等价于接管数据缓冲后 tombstone、推进世代、压入自由链表；原生后端通过 `bytes.take_string` 零拷贝转交，解释器复制到 arena 后释放原缓冲）；调用后旧 `h` 立即失效（`is_live` 返回 false，后续操作返回失败哨兵），转移得到的字符串与池及槽位后续复用完全独立；空句柄 detach 返回 `""` 且同样释放槽位（可用 `is_live` 区分转移后的空串与失败）；无效/陈旧/伪造句柄返回 `""` 且不修改池；
- `clear_and_release(pool i64, h u64) -> bool`：把逻辑长度置 0 并释放当前数据缓冲，替换为最小容量 8 字节的新缓冲；句柄保持 live、世代不变、可继续追加复用且 `capacity` 变为 8；无效/陈旧/伪造句柄或分配失败返回 false 且原状态不变；与保留容量的 `clear`/`reset`/`reuse` 互补；
- 变更/释放后的旧句柄在 `len`/`capacity` 上返回 0，在 bool 操作上返回 false；池头部校验拒绝跨类型、伪造或损坏句柄（魔数、版本、槽数范围与 2 的幂、`live <= cap`、`free_head`/`next_unused` 范围、保留字段为 0 与 `bytes.len(pool) == 64 + cap*32`）。
- `slice(pool i64, h u64, start u64, len u64) -> string`：按字节（不具 UTF-8 感知）安全夹取区间 `[start, start+len)`——`start` 夹取到当前长度，`take = min(len, cur_len - clamped_start)`——并复制为独立不可变 `string`（口径同 Core `bytes.slice_to_string`）；空区间返回 `""`；不改变 `h`、不与其数据缓冲产生别名；无效/陈旧/伪造句柄返回 `""`；
- `view(pool i64, h u64, start u64, len u64) -> string`：零拷贝借用视图，采用与 `slice` 相同的安全夹取规则（口径同 Core `bytes.as_string`），直接指向数据缓冲内部；仅在下次修改或释放 `h` 之前有效，不得逃逸或长期保存；空区间或无效/陈旧/伪造句柄返回 `""`；
- `finish(pool i64, h u64) -> string`：把当前内容复制为独立不可变 `string`（口径同 Core `bytes.to_string`）；不修改也不消费 `h`，之后对 `h` 的修改或释放不影响已返回的字符串；无效/陈旧/伪造句柄返回 `""`；
- `dup(pool i64, h u64) -> string`：`finish` 的同义别名，两者导出相同语义（取得独立拥有副本）；无效/陈旧/伪造句柄返回 `""`；
- `slice`/`view`/`finish`/`dup` 与 `replace`/`trim`/`trim_end`/`append_range` 及既有函数一样通过池头与句柄校验（live 槽且世代匹配）并只使用 `bytes.*` 安全原语，声明 `(effects alloc)`，不使用 `unsafe` 或 `ptr.*`。阶段 11(d2) 已将 `std.strbuf` 内部统一到同一共享 `bytes` 字节缓冲引擎，并在 `std.strbuf` 章节标注其兼容层定位与基准测试；阶段 11(e) 条件评估已以无代码改动 + 基准实测证据关闭（见 `docs/MUTABLE_STRING.md` §7.1），阶段 11(f) 文档与同步收尾已完成（见 §7.2），后续显式生命周期切片已补齐 `detach`/`clear_and_release`；当前标准库模块总数为 70（与 MCP `anlang_stdlib` 描述及 `make sync-test` 一致），完整决策记录、基准实测与 `std.strbuf` 弃用时间表见 `docs/MUTABLE_STRING.md` §7。

## `std.hash`

- `fnv1a_u32(s string) -> u32`：FNV-1a 32 位字符串哈希；
- `fnv1a_u64(s string) -> u64`：FNV-1a 64 位字符串哈希；
- `crc32(s string) -> u32`：标准 CRC-32（IEEE 802.3）校验和（空串返回 0）；
- `crc32c(s string) -> u32`：CRC-32C（Castagnoli，RFC 3720 / iSCSI）校验和（空串返回 0）；
- `adler32(s string) -> u32`：标准 Adler-32 校验和（空串返回 1）；
- `crc16_ccitt(s string) -> u32`：CRC-16/CCITT-FALSE 校验和（多项式 0x1021、初值 0xFFFF、不反转、xorout 0，空串返回 0xFFFF）；
- `crc16_xmodem(s string) -> u32`：CRC-16/XMODEM 校验和（多项式 0x1021、初值 0x0000、不反转、xorout 0，空串返回 0）；
- `crc16_arc(s string) -> u32`：CRC-16/ARC（亦作 CRC-16/IBM）校验和（反射多项式 0xA001、初值 0x0000、输入输出反转、xorout 0，空串返回 0）；
- `crc16_modbus(s string) -> u32`：CRC-16/MODBUS 校验和（反射多项式 0xA001、初值 0xFFFF、输入输出反转、xorout 0，空串返回 0xFFFF）；
- `crc16_x25(s string) -> u32`：CRC-16/X-25（亦作 CRC-16/IBM-SDLC）校验和（反射多项式 0x8408、初值 0xFFFF、输入输出反转、xorout 0xFFFF，空串返回 0）；
- `crc16_kermit(s string) -> u32`：CRC-16/KERMIT（亦作 CRC-16/CCITT-TRUE）校验和（反射多项式 0x8408、初值 0x0000、输入输出反转、xorout 0，空串返回 0）；
- `crc16_dnp(s string) -> u32`：CRC-16/DNP 校验和（反射多项式 0xA6BC、初值 0x0000、输入输出反转、xorout 0xFFFF，空串返回 0xFFFF）；
- `crc16_usb(s string) -> u32`：CRC-16/USB 校验和（反射多项式 0xA001、初值 0xFFFF、输入输出反转、xorout 0xFFFF，空串返回 0）；
- `crc16_t10dif(s string) -> u32`：CRC-16/T10-DIF 校验和（多项式 0x8BB7、初值 0x0000、不反转、xorout 0，空串返回 0）；
- `crc16_dect_r(s string) -> u32`：CRC-16/DECT-R 校验和（多项式 0x0589、初值 0x0000、不反转、xorout 0x0001，空串返回 0x0001）；
- `crc16_dect_x(s string) -> u32`：CRC-16/DECT-X 校验和（多项式 0x0589、初值 0x0000、不反转、xorout 0，空串返回 0）；
- `crc16_cdma2000(s string) -> u32`：CRC-16/CDMA2000 校验和（多项式 0xC867、初值 0xFFFF、不反转、xorout 0，空串返回 0xFFFF）；
- `crc16_gsm(s string) -> u32`：CRC-16/GSM 校验和（多项式 0x1021、初值 0x0000、不反转、xorout 0xFFFF，空串返回 0xFFFF）；
- `crc64_xz(s string) -> u64`：CRC-64/XZ（亦作 CRC-64/GO-ECMA）校验和（多项式 0x42F0E1EBA9EA3693、初值 0xFFFFFFFFFFFFFFFF、输入输出反转、xorout 0xFFFFFFFFFFFFFFFF，空串返回 0）；
- `crc64_ecma(s string) -> u64`：CRC-64/ECMA-182 校验和（多项式 0x42F0E1EBA9EA3693、初值 0、不反转、xorout 0，空串返回 0）；
- `crc32_bzip2(s string) -> u32`：CRC-32/BZIP2 校验和（多项式 0x04C11DB7、初值 0xFFFFFFFF、不反转、xorout 0xFFFFFFFF，空串返回 0）；
- `crc32_mpeg2(s string) -> u32`：CRC-32/MPEG-2 校验和（多项式 0x04C11DB7、初值 0xFFFFFFFF、不反转、xorout 0，空串返回 0xFFFFFFFF）；
- `crc32_jamcrc(s string) -> u32`：CRC-32/JAMCRC 校验和（反射多项式 0xEDB88320、初值 0xFFFFFFFF、输入输出反转、xorout 0，等价于 `crc32(s) ^ 0xFFFFFFFF`，空串返回 0xFFFFFFFF）；
- `crc32_posix(s string) -> u32`：CRC-32/POSIX（CKSUM）校验和（多项式 0x04C11DB7、初值 0x00000000、不反转、xorout 0xFFFFFFFF，空串返回 0xFFFFFFFF）；
- `crc32_xfer(s string) -> u32`：CRC-32/XFER 校验和（多项式 0x000000AF、初值 0x00000000、不反转、xorout 0，空串返回 0）；
- `adler32_combine(a1 u32, a2 u32, len2 u64) -> u32`：合并两段数据的 Adler-32 校验和（`a1 = adler32(A)`、`a2 = adler32(B)`、`len2 = len(B)`，返回 `adler32(A + B)`，对任意 u64 `len2`）；
- `crc32_combine(crc1 u32, crc2 u32, len2 u64) -> u32`：合并两段数据的 CRC-32 校验和（`crc1 = crc32(A)`、`crc2 = crc32(B)`、`len2 = len(B)`，返回 `crc32(A + B)`，同 zlib `crc32_combine` 口径；`len2 == 0` 返回 `crc1`；纯 AnLang 的 GF(2) 矩阵幂实现，直接 O(log len2)）；
- `crc8_atm(s string) -> u32`：CRC-8/ATM 校验和（多项式 0x07、初值 0x00、不反转、xorout 0x00，空串返回 0）；
- `crc8_maxim(s string) -> u32`：CRC-8/MAXIM-DOW 校验和（反射多项式 0x8C，初值 0x00、输入输出反转、xorout 0x00，空串返回 0）。
- `crc8_dvb_s2(s string) -> u32`：CRC-8/DVB-S2 校验和（多项式 0xD5、初值 0x00、不反转、xorout 0x00，空串返回 0）；
- `crc8_sae_j1850(s string) -> u32`：CRC-8/SAE-J1850 校验和（多项式 0x1D、初值 0xFF、不反转、xorout 0xFF，空串返回 0）；
- `murmur3_32(s string, seed u32) -> u32`：MurmurHash3 x86_32 非加密哈希（4 字节小端块，seed 为 32 位初值，空串 seed 0 返回 0）；
- `xxhash32(s string, seed u32) -> u32`：xxHash32 非加密哈希（16 字节步进四 lane 累加，4 字节小端块，剩余字节逐字节混入，seed 为 32 位初值，空串 seed 0 返回 0x02cc5d05）；
- `siphash24(s string, k0 u64, k1 u64) -> u64`：SipHash-2-4 带密钥伪随机函数（8 字节小端块，尾块含长度字节，k0/k1 为 128 位密钥的两半，空串 k0=0x0706050403020100 k1=0x0f0e0d0c0b0a0908 返回 0x726fdb47dd0e0e31）；
- `xxhash64(s string, seed u64) -> u64`：xxHash64 非加密哈希（32 字节步进四 lane 累加 + merge round，8 字节小端块，4 字节与单字节尾块，seed 为 64 位初值，空串 seed 0 返回 0xef46db3751d8e999）；

## `std.path`

- `basename(path) -> string`：最后路径分量；
- `dirname(path) -> string`：目录部分（无目录返回 `"."`，根目录返回 `"/"`）；
- `extension(path) -> string`：去点扩展名（无扩展名返回空串）；
- `join(a, b) -> string`：连接路径分量，自动补 `/`；
- `is_absolute(path) -> bool`：是否以 `/` 开头；
- `normalize_or(path, fallback) -> string`：纯词法路径规范化（合并重复 `/`、去掉 `.` 段、用 `..` 消去前一个普通段，绝对路径的 `..` 停在根，相对路径开头的 `..` 保留，不保留末尾 `/` 但保留根 `/`）；空输入或含 NUL 返回 fallback，结果为空时返回 `"."`；
- `normalize(path) -> string`：`normalize_or(path, "")` 的便捷封装，失败（空输入或含 NUL）返回空串；
- `is_normalized(path) -> bool`：路径非空且等于 `normalize_or(path, "")` 时返回 true，空串或含 NUL 返回 false；
- `glob_match(pattern, name) -> bool`：按字节做词法通配符匹配（`*` 匹配零个或多个不含 `/` 的字节，`?` 匹配恰好一个不等于 `/` 的字节，其余字节为字面量，不支持 `[...]` 字符类和 `\` 转义）；空 pattern 只匹配空 name，连续 `*` 等价于单个 `*`；含 NUL 的 pattern 或 name 返回 false。
- `relative_or(from, to, fallback) -> string`：纯词法计算从 `from` 到 `to` 的相对路径（两侧先经 `normalize_or` 规范化，去掉公共前缀分量后用 `../` 回退并连接剩余分量；两侧相同返回 `"."`）；空输入、含 NUL、一绝对一相对、规范化后含开头 `..` 分量时返回 `fallback`。
- `stem_or(path, fallback) -> string`：纯词法返回路径最后分量的去扩展名文件名（与 `extension` 同口径：整条路径最后一个 `.` 在最后 `/` 之后且不在末尾才视为扩展名；空路径、含 NUL 返回 `fallback`）；
- `with_extension_or(path, ext, fallback) -> string`：纯词法替换路径最后分量的扩展名（`ext` 为空则去掉扩展名；非空 `ext` 须为 1..16 个 ASCII 字母或数字，否则返回 `fallback`；空路径、含 NUL、路径以 `/` 结尾返回 `fallback`）；
- `with_stem_or(path, stem, fallback) -> string`：纯词法替换路径最后分量的文件名主干（保留原目录前缀与扩展名，扩展名口径同 `extension`；`stem` 须非空、不含 `/` 或 NUL、不得为 `.`/`..`；空路径、含 NUL、路径以 `/` 结尾或非法 `stem` 返回 `fallback`）；
- `paths_equal(a, b) -> bool`：词法路径等价判断（两侧先经 `normalize_or` 规范化后逐字节比较；空输入或含 NUL 返回 false）；
- `is_subpath(parent, child) -> bool`：词法路径包含判断（两侧先规范化；相等为 true，根目录包含任意绝对路径，绝对/相对混用为 false，其余要求 `child` 以 `parent + "/"` 为前缀；空输入或含 NUL 返回 false）；
- `component_count(path) -> u64`：返回路径规范化后的分量个数（根 `/` 与 `.` 为 0，绝对路径不把根算作分量，`..` 计为分量；空输入或含 NUL 返回 0）；
- `component_part(path, index) -> string`：返回规范化后从 0 开始的第 index 个分量；越界、空输入、含 NUL、`/`、`.` 返回空串；
- `common_prefix_or(a, b, fallback) -> string`：词法返回两个路径按分量比较的最长公共前缀（先 `normalize_or`；绝对路径无公共分量为 `/`，相对路径无公共分量为 `.`；空输入、含 NUL、一绝对一相对返回 `fallback`）；
- `common_prefix_components(a, b) -> u64`：返回上述最长公共前缀的分量个数（`/`、`.` 与无效输入或绝对/相对混用返回 0）；
- `join_normalized_or(a, b, fallback) -> string`：纯词法连接 `a`/`b` 后经 `normalize_or` 规范化；任一为空、含 NUL 或 `b` 为绝对路径时返回 `fallback`，防止后段绝对路径覆盖基路径；
- `is_confined_relative(path) -> bool`：路径非空、无 NUL、相对且词法规范化后不逃逸到基目录之上（规范化结果不得为 `..` 或以 `../` 开头；`.` 视为安全）；空路径、绝对路径、含 NUL 或 `..` 逃逸返回 `false`；
- `join_confined_or(base, rel, fallback) -> string`：先校验 `base` 非空且无 NUL、`rel` 满足 `is_confined_relative`，词法连接并规范化后要求结果仍位于规范化 `base` 内（`is_subpath`）；`..` 逃逸、绝对 `rel`、含 NUL 或非法输入返回 `fallback`；
- `glob_match_path(pattern, path) -> bool`：按 `/` 分段匹配字节路径的 glob；单段内 `*` 匹配任意非分隔字节序列、`?` 匹配单个字节、`[...]` 支持范围 `a-z` 与 `!`/`^` 取反、`\\` 转义下一字节，未闭合 `[` 按字面量处理；整段 `**` 匹配零个或多个路径段（跨 `/`，`a/**/b` 可匹配 `a/b`，`sub/**` 可匹配 `sub` 及其后代）；任何 NUL 字节均不匹配；

## `std.utf8`

- `valid(s string) -> bool`：严格 UTF-8 校验（拒绝过长编码、代理项、越界码点、截断序列）；
- `sanitize(s string) -> string`：将任意字节串转为严格 UTF-8（按 RFC 3629 逐序列校验；合法序列原样保留，每个非法字节单独替换为一个 U+FFFD，NUL 视为合法并保留）；
- `char_count(s string) -> u64`：统计 UTF-8 码点数（非续字节计数）；
- `codepoint_at(s, pos u64) -> u32`：从字节位置解码码点，非法/截断返回 U+FFFD；
- `encode_codepoint(cp u32) -> string`：UTF-8 编码（非法/代理项输出 U+FFFD）；
- `next_index(s string, pos u64) -> u64`、`char_offset(s string, idx u64) -> u64`、`char_at(s string, idx u64) -> u32`、`char_slice(s string, start u64, count u64) -> string`：按 `next_index` 码点边界推进（跳过续字节）与切片；越界/溢出索引夹取，`char_slice` 对 `start + count` 溢出安全处理，超界返回空串或末尾截断而不越界；
- `utf16le_encode(s string) -> string`：将 UTF-8 字符串按码点编码为 UTF-16LE 字节串（BMP 2 字节小端，U+10000..U+10FFFF 编码为代理对，非法 UTF-8 按 U+FFFD 处理）；
- `utf16le_decode_or(s, fallback string) -> string`：严格 UTF-16LE 解码为 UTF-8（输入字节数须为偶数，拒绝孤立或不成对的代理项），非法输入返回 fallback。
- `utf16be_encode(s string) -> string`：将 UTF-8 字符串按码点编码为 UTF-16BE 字节串（BMP 2 字节大端，U+10000..U+10FFFF 编码为代理对，非法 UTF-8 按 U+FFFD 处理，不加 BOM）；
- `utf16be_decode_or(s, fallback string) -> string`：严格 UTF-16BE 解码为 UTF-8（输入字节数须为偶数，拒绝孤立或不成对的代理项，U+FEFF 作为普通字符保留），非法输入返回 fallback。
- `utf32le_encode(s string) -> string`：将 UTF-8 字符串按码点编码为 UTF-32LE 字节串（每个码点固定 4 字节小端，补充平面码点直接输出单个 4 字节码点而非代理对，非法 UTF-8 按 U+FFFD 处理，不加 BOM）；
- `utf32le_decode_or(s, fallback string) -> string`：严格 UTF-32LE 解码为 UTF-8（输入字节数须为 4 的倍数，拒绝代理项与大于 U+10FFFF 的值，U+0000 正常解码，U+FEFF 作为普通字符保留），非法输入返回 fallback。
- `utf32be_encode(s string) -> string`：将 UTF-8 字符串按码点编码为 UTF-32BE 字节串（每个码点固定 4 字节大端，补充平面码点直接输出单个 4 字节码点而非代理对，非法 UTF-8 按 U+FFFD 处理，不加 BOM）；
- `utf32be_decode_or(s, fallback string) -> string`：严格 UTF-32BE 解码为 UTF-8（输入字节数须为 4 的倍数，拒绝代理项与大于 U+10FFFF 的值，U+0000 正常解码，U+FEFF 作为普通字符保留），非法输入返回 fallback。
- `truncate_bytes(s string, max_bytes u64) -> string`：返回最长前缀且字节数 ≤ max_bytes，不切断合法 UTF-8 多字节序列；非法/截断字节按单字节单元原样保留；
- `truncate_chars(s string, max_chars u64) -> string`：返回前 max_chars 个码点的前缀（码点不足返回原串）；
- `is_valid_codepoint(cp u32) -> bool`：判断码点是否为合法 Unicode 标量值（`cp <= 0x10FFFF` 且不在代理区 `0xD800..0xDFFF`）；
- `is_whitespace(cp u32) -> bool`：按 Unicode `White_Space` 属性判定（25 个码点：`U+0009..U+000D`、`U+0020`、`U+0085`、`U+00A0`、`U+1680`、`U+2000..U+200A`、`U+2028`、`U+2029`、`U+202F`、`U+205F`、`U+3000`；`U+001C..U+001F` 不算空白，非法/代理/越界码点返回 false；由生成表 `std.unicode_data` 提供）；
- `is_control(cp u32) -> bool`：按 Unicode 通用类别 `Cc` 判定（等价于 `category(cp) == 26`，`U+0000..U+001F` 与 `U+007F..U+009F` 返回 true，代理/越界返回 false）；
- `is_alphabetic(cp u32) -> bool`：Unicode `Alphabetic` 属性（与 Python `str.isalpha()` 口径一致，含 `Other_Alphabetic` 组合标记/Nl 等）；
- `is_numeric(cp u32) -> bool`：Unicode `Numeric` 属性（`Nd`/`Nl`/`No`，与 Python `str.isnumeric()` 口径一致）；
- `is_upper(cp u32) -> bool`：Unicode `Uppercase` 属性（`Lu` 与 `Other_Uppercase`，与 Python `str.isupper()` 口径一致）；
- `is_lower(cp u32) -> bool`：Unicode `Lowercase` 属性（`Ll` 与 `Other_Lowercase`，与 Python `str.islower()` 口径一致）；
- `category(cp u32) -> u32`：返回 Unicode 通用类别稳定代码 0..29（0 Cn、1 Lu、2 Ll、3 Lt、4 Lm、5 Lo、6 Mn、7 Mc、8 Me、9 Nd、10 Nl、11 No、12 Pc、13 Pd、14 Ps、15 Pe、16 Pi、17 Pf、18 Po、19 Sm、20 Sc、21 Sk、22 So、23 Zs、24 Zl、25 Zp、26 Cc、27 Cf、28 Cs、29 Co；未分配与 `cp > 0x10FFFF` 返回 0，代理区返回 28）；
- `to_upper(s string) -> string`：逐码点 Unicode 简单大写映射（1:1、与区域无关）；纯 ASCII 走单次分配快速路径；保持合法 UTF-8 输出，非法/截断 UTF-8 字节原样逐字节复制且不越界；多码点完整映射（如 `ß -> SS`）保持原码点不变；
- `to_lower(s string) -> string`：逐码点 Unicode 简单小写映射（1:1；如 `İ` 的多码点完整小写保持原码点不变，`Σ` 恒映射为 `σ`，不实现上下文终结 sigma 规则）；ASCII 快速路径、非法 UTF-8 与多码点规则同上；
- `fold_case(s string) -> string`：逐码点 Unicode 简单 1:1 case folding（如 `ς -> σ`、`ẞ -> ß`；多码点完整折叠如 `ß -> ss` 保持原码点不变）；ASCII 快速路径与非法 UTF-8 规则同上；
- `fold_case_full(s string) -> string`：完整 Unicode 大小写折叠（按 Unicode 16.0.0 CaseFolding 全量 C+F 映射逐码点折叠，含多码点结果如 `ß -> ss`、`ẞ -> ss`、`İ -> i` + U+0307、`ﬃ -> ffi`、希腊/连字/补充平面映射）；无多码点映射时回退到简单 1:1 折叠；纯 ASCII 走 `str.to_lower` 快速路径；非法/截断 UTF-8 字节原样逐字节保留；
- `trim_whitespace(s string) -> string`：裁剪首尾 Unicode `White_Space` 码点（`is_whitespace` 口径），内部空白保留；全空白返回空串；非法 UTF-8 字节视为非空白并原样保留；
- `grapheme_next(s string, start u64) -> u64`：按 Unicode UAX #29 扩展字素簇（Unicode 16.0.0）规则返回从 `start` 起的下一个字素簇边界字节偏移（`start` 视为簇起点；`start >= str.len(s)` 返回 `str.len(s)`）；线性扫描，不回溯重扫；
- `grapheme_count(s string) -> u64`：统计扩展字素簇数量（线性时间）；空串返回 0；
- `grapheme_at(s string, index u64) -> string`：返回零基第 `index` 个字素簇的原始字节切片；越界返回空串；
- `grapheme_slice(s string, start u64, count u64) -> string`：返回从第 `start` 个簇起、最多 `count` 个簇的字节切片（越界夹取；`count == 0` 或 `start` 超出簇数返回空串）；
- `reverse_graphemes(s string) -> string`：按字素簇倒序重排并保持簇内字节不变；单遍反向写入 `bytes` 缓冲，线性时间；
- `word_next(s string, start u64) -> u64`：按 Unicode UAX #29 单词边界（Unicode 16.0.0）规则返回从 `start` 起的下一个单词边界字节偏移（`start` 视为段起点；`start >= str.len(s)` 返回 `str.len(s)`）；覆盖 WB1–WB999（CRLF/Newline、ZWJ × Extended_Pictographic、WSegSpace 连续、Extend/Format/ZWJ 忽略、字母/数字/希伯来引号/片假名/ExtendNumLet 连接、区域指示符奇偶配对）；线性扫描；非法/截断 UTF-8 字节按单字节 Other 单元处理并原样保留；
- `word_count(s string) -> u64`：统计 UAX #29 单词单元数量（线性时间）；空串返回 0；
- `word_at(s string, index u64) -> string`：返回零基第 `index` 个单词单元的原始字节切片；越界返回空串；
- `word_slice(s string, start u64, count u64) -> string`：返回从第 `start` 个单词单元起、最多 `count` 个单元的字节切片（越界夹取；`count == 0` 或 `start` 超出单元数返回空串）；
- `line_next(s string, start u64) -> u64`：按 Unicode UAX #14 默认行断行算法（Unicode 16.0.0，LB1–LB31，含 LB15a/b/c/d、LB19/LB19a、LB25、LB28a、LB30a/b 与 East Asian Width 规则）返回从 `start` 起的下一个允许断行边界字节偏移（强制与可选断行均计为边界；`start` 视为行起点；`start >= str.len(s)` 返回 `str.len(s)`）；线性扫描；非法/截断 UTF-8 字节按隔离单字节单元前后断开并原样保留；
- `line_count(s string) -> u64`：按 UAX #14 默认断行机会统计行段数量（线性时间）；空串返回 0；
- `line_at(s string, index u64) -> string`：返回零基第 `index` 个行段（按 UAX #14 默认断行边界切分）的原始字节切片；越界返回空串；
- `line_slice(s string, start u64, count u64) -> string`：返回从第 `start` 个行段起、最多 `count` 个行段的字节切片（越界夹取；`count == 0` 或 `start` 超出段数返回空串）；
- `normalize_nfd(s string) -> string`：Unicode 16.0.0 全量 NFD 规范化（非 Hangul 生成式规范分解表 + 组合类稳定排序 + Hangul 音节算法分解）；非法 UTF-8 字节原样保留并视为单字节 starter（ccc=0，阻断跨字节排序/组合）；
- `normalize_nfc(s string) -> string`：Unicode 16.0.0 全量 NFC 规范化（NFD 后按组合类与阻断规则做规范组合，含已排除 composition exclusion 的组合表与 Hangul L+V / LV+T 算法组合）；纯 ASCII 走零分配快速路径；非法 UTF-8 字节处理同 `normalize_nfd`；
- `is_normalized_nfd(s string) -> bool`：判断字符串是否已是 NFD（无规范分解码点/Hangul 音节且每个非零组合类序列不降序；非法 UTF-8 字节视为 starter）；
- `is_normalized_nfc(s string) -> bool`：判断字符串是否已是 NFC（比较 `normalize_nfc(s)` 与原串；需要 alloc）；
- 流式 UTF-8 解码器（句柄为 `i64`，128 字节 `bytes` 头部含 magic/version/配置/计数/待续字节/错误信息，仅当句柄存活且头部匹配时有效；无效、已释放或外来句柄的读取接口返回 false/0、`stream_decoder_error_offset` 返回 U64_MAX、`feed`/`finish` 返回空串，`free` 为安全无操作）：
  - `stream_decoder_new(strict bool, strategy u32) -> i64`：创建增量解码器（失败返回 0，`strategy` 仅支持 0/1）；`strategy=0` 对每个非法字节各输出一个 U+FFFD（与 `sanitize` 一致），`strategy=1` 按 Unicode/WHATWG 最大非法子序列（maximal subpart）合并替换（如 `E2 82 41` 输出一个 U+FFFD 后跟 `A`）；`strict=true` 时遇到首个非法序列即记录错误并停止解码，不输出 U+FFFD；
  - `stream_decoder_valid(h) -> bool`：判断句柄是否为存活且头部匹配的解码器（对已释放/伪造/外来的 `bytes` 句柄安全返回 false）；
  - `stream_decoder_free(h) -> unit`：释放解码器句柄（仅当校验通过才释放，重复释放/无效句柄为安全无操作）；
  - `stream_decoder_reset(h) -> bool`：清空计数、待续字节、错误与 finished/failed 状态并保留 strict/strategy 配置；无效句柄返回 false；
  - `stream_decoder_strict(h) -> bool`、`stream_decoder_strategy(h) -> u32`、`stream_decoder_finished(h) -> bool`、`stream_decoder_failed(h) -> bool`、`stream_decoder_has_error(h) -> bool`：读取配置与状态；`has_error` 在 strict 与替换模式下都会在检测到首个非法序列后置为 true，`failed` 仅 strict 模式置为 true；
  - `stream_decoder_error_offset(h) -> u64`、`stream_decoder_error_length(h) -> u64`、`stream_decoder_error_reason(h) -> u32`：首个非法序列的 0 起始绝对字节偏移（无错误/无效句柄返回 U64_MAX）、最大非法前缀字节长度（无错误为 0）与原因码（0 无、1 非法首字节、2 非法续字节、3 过长编码、4 代理项码点、5 越界码点、6 在 `finish` 时发现截断序列）；
  - `stream_decoder_feed(h, chunk string) -> string`：喂入一个字节块并返回本次新解码出的 UTF-8 字节；块末尾未完成的合法前缀（1..3 字节）保留到后续块，跨块组合完整后原样输出；非法序列按 `strategy` 替换或在 strict 模式返回当前块中非法序列之前的合法前缀并置 `failed=true`/停止（后续 `feed`/`finish` 对 strict 失败句柄返回空串；`feed` 在已 `finish` 或无效句柄上也返回空串且不统计）；strict 模式下 `bytes_in` 计入触发错误的那一整块块长度，之后的块不再计入；
  - `stream_decoder_finish(h) -> string`：在所有块结束后调用，将尾部未完成的待续字节按 `strategy` 输出 U+FFFD（`strategy=0` 每字节一个，`strategy=1` 一个），或在 strict 模式记录原因 6 截断错误并返回空串；无待续字节返回空串；幂等，标记 `finished=true`，无效/已完成后调用返回空串；
  - `stream_decoder_bytes_in(h) -> u64`、`stream_decoder_bytes_out(h) -> u64`、`stream_decoder_codepoints(h) -> u64`、`stream_decoder_invalid_bytes(h) -> u64`、`stream_decoder_replacements(h) -> u64`、`stream_decoder_pending_bytes(h) -> u64`：增量统计（累计输入字节、累计输出字节、已成功解码的合法 Unicode 标量值数不含 U+FFFD、属于非法序列的输入字节数、输出 U+FFFD 个数、当前保留的待续字节数 0..3）；strict 模式 `replacements=0`、`invalid_bytes` 为首个非法序列长度；无效句柄都返回 0；
- 流式 UTF-8 编码器（`i64` 句柄，96 字节 `bytes` 头部校验与安全 sentinel 规则同解码器）：
  - `stream_encoder_new(strict bool) -> i64`：创建增量编码器（失败返回 0）；
  - `stream_encoder_valid(h) -> bool`、`stream_encoder_free(h) -> unit`、`stream_encoder_reset(h) -> bool`、`stream_encoder_strict(h) -> bool`、`stream_encoder_finished(h) -> bool`、`stream_encoder_failed(h) -> bool`、`stream_encoder_has_error(h) -> bool`：生命周期、配置与状态接口，语义同解码器；
  - `stream_encoder_push(h, cp u32) -> string`：推入一个 Unicode 标量值并返回其 UTF-8 编码（0/1/2/3/4 字节）；合法标量为 `cp <= 0x10FFFF` 且不在代理区；无效时 `strict=true` 记录首个错误、`failed=true` 并返回空串且停止，`strict=false` 输出 U+FFFD 并继续；`finished`/`failed`/无效句柄上返回空串且不修改统计；
  - `stream_encoder_finish(h) -> string`：标记完成（无缓冲字节，返回空串；幂等）；
  - `stream_encoder_error_offset(h) -> u64`、`stream_encoder_error_reason(h) -> u32`：首个非法标量的 0 起始标量序号（无错误/U64_MAX）与原因码（0 无、1 代理项 `U+D800..U+DFFF`、2 大于 `U+10FFFF`）；
  - `stream_encoder_codepoints_in(h) -> u64`、`stream_encoder_codepoints_out(h) -> u64`、`stream_encoder_invalid_codepoints(h) -> u64`、`stream_encoder_replacements(h) -> u64`、`stream_encoder_bytes_out(h) -> u64`：增量统计（接受的推入次数含无效值、已输出标量数含 U+FFFD、非法值数、U+FFFD 替换数、输出字节数）；无效句柄返回 0；
- 全角/半角 ASCII 兼容映射（按 Unicode 兼容形式规则做算法映射，无查表；仅覆盖 ASCII 兼容区，其他码点与非法/截断 UTF-8 字节原样保留）：
  - `fullwidth_ascii_cp(cp u32) -> u32`：单码点映射 `U+0020 -> U+3000`、`U+0021..U+007E -> U+FF01..U+FF5E`（加 `0xFEE0`，覆盖数字 `0..9 -> U+FF10..U+FF19`、大写 `A..Z -> U+FF21..U+FF3A`、小写 `a..z -> U+FF41..U+FF5A` 与 ASCII 标点 `!..~ -> U+FF01..U+FF5E`），其余值（包括控制字符 `U+0000..U+001F`、`U+007F`、已全角字符、半角片假名等）原样返回；
  - `halfwidth_ascii_cp(cp u32) -> u32`：逆映射 `U+3000 -> U+0020`、`U+0021..U+007E` 的全角形式 `U+FF01..U+FF5E -> U+0021..U+007E`（减 `0xFEE0`），其余值（含 `U+FF00`、`U+FF5F..U+FFEF` 等非 ASCII 兼容全角/半角字符）原样返回；
  - `to_fullwidth_ascii(s string) -> string`：按 `fullwidth_ascii_cp` 逐码点转换，ASCII 空格/数字/字母/标点转为全角，其他 Unicode 码点与非法/截断 UTF-8 字节原样保留；
  - `to_halfwidth_ascii(s string) -> string`：按 `halfwidth_ascii_cp` 逐码点转换，全角 ASCII 兼容区与 `U+3000` 转回 ASCII，其他 Unicode 码点（含半角片假名 `U+FF61..U+FFDC` 与全角符号）与非法/截断 UTF-8 字节原样保留；对 ASCII 可打印字符及空格满足 `to_halfwidth_ascii(to_fullwidth_ascii(s)) == s`。
- 扩展字素簇覆盖 UAX #29 规则 GB1–GB13：CRLF、Control/CR/LF 断点、Hangul `L/V/T/LV/LVT`、Extend/ZWJ、SpacingMark、Prepend、Indic_Conjunct_Break 连字规则 GB9c（Consonant … Linker … Extend × Consonant）、Extended_Pictographic 的 `EP Extend* ZWJ × EP`（GB11，含家庭/职业等 ZWJ 表情序列）、区域指示符配对（GB12/13，国旗奇偶成对），以及肤色修饰符/变体选择符/组合标记；非法/截断 UTF-8 字节按单字节 Control 簇处理（前后均断开，保留原始字节）；官方 `GraphemeBreakTest-16.0.0.txt` 1093 条用例全部通过；规范化覆盖 Unicode 16.0.0 全部 2081 个非 Hangul 规范分解源（含 BMP 与补充平面）以及全部 11172 个 Hangul 音节，与 Python `unicodedata.normalize` 对比验证；单词边界覆盖 UAX #29 WB1–WB999，官方 `WordBreakTest-16.0.0.txt` 1826 条用例全部通过；行边界覆盖 UAX #14 默认 LB1–LB31，官方 `LineBreakTest-16.0.0.txt` 16672 条用例全部通过；完整大小写折叠覆盖 Unicode 16.0.0 全部 104 个多码点折叠源及全部 1557 个折叠源，与 Python `str.casefold` 对比验证。

> Unicode 属性、大小写、字素簇/单词/行边界属性与规范化数据由 `scripts/gen_unicode_data.py` 基于 Python `unicodedata`（Unicode 16.0.0）与 `scripts/ucd/` 下随仓库 vendored 的 Unicode 16.0.0 UCD 文件（GraphemeBreakProperty、WordBreakProperty、LineBreak、emoji-data Extended_Pictographic、DerivedCoreProperties Indic_Conjunct_Break）离线生成到 `lib/std/unicode_data.anl`，禁止手写或手改范围表；属性/字素/单词/行表为按起始码点升序的连续区间表，大小写表为按源码点升序的 `(source, target)` 表，多码点完整折叠表为定长 24 位十六进制记录表，规范分解/组合表为定长记录的有序表，所有查询均为 O(log n) 二分查找（无逐字符线性表扫描）。

## `std.unicode_data`

> 生成模块：由 `scripts/gen_unicode_data.py` 从 Python `unicodedata`（Unicode 16.0.0）与 `scripts/ucd/` 下的 Unicode 16.0.0 UCD 文件生成，勿手工编辑。属性表 4282 条连续区间，每条 8 位十六进制字符：`(start << 10) | (category << 5) | flags`，`start` 升序且覆盖 `0..0x10FFFF`；类别码与 `std.utf8.category` 相同，flags 位 1 alphabetic、2 numeric、4 uppercase、8 lowercase、16 White_Space。大小写表按源码点升序，每条 12 位十六进制字符（6 位源码点 + 6 位目标码点），仅记录简单 1:1 映射；Unicode 16.0.0 下 upper/lower/fold 分别为 1450/1459/1453 对。多码点完整折叠表按源码点升序，每条 24 位十六进制字符 `(source, d1, d2, d3)`（不足 3 个目标码点补 0；Unicode 16.0.0 共 104 条）。字素属性表 1917 条连续区间，每条 8 位十六进制字符：`(start << 10) | (gcb << 6) | (incb << 4) | flags`，`gcb` 为 Grapheme_Cluster_Break 代码（0 Other、1 CR、2 LF、3 Control、4 Extend、5 ZWJ、6 Regional_Indicator、7 Prepend、8 SpacingMark、9 L、10 V、11 T、12 LV、13 LVT），`incb` 为 Indic_Conjunct_Break（0 None、1 Linker、2 Consonant、3 Extend），flags 位 1 为 Extended_Pictographic。单词属性表 2034 条连续区间，每条 8 位十六进制字符：`(start << 6) | (wb << 1) | flags`，`wb` 为 Word_Break 代码（0 Other、1 CR、2 LF、3 Newline、4 Extend、5 ZWJ、6 Regional_Indicator、7 Format、8 Katakana、9 Hebrew_Letter、10 ALetter、11 Single_Quote、12 Double_Quote、13 MidNumLet、14 MidLetter、15 MidNum、16 Numeric、17 ExtendNumLet、18 WSegSpace），flags 位 1 为 Extended_Pictographic。行属性表 3797 条连续区间，每条 8 位十六进制字符：`(start << 11) | (lb << 5) | flags`，`lb` 为原始 Line_Break 代码（0 BK、1 CM、2 CR、3 GL、4 LF、5 NL、6 SP、7 WJ、8 ZW、9 ZWJ、10 AI、11 AK、12 AL、13 AP、14 AS、15 B2、16 BA、17 BB、18 CB、19 CJ、20 CL、21 CP、22 EB、23 EM、24 EX、25 H2、26 H3、27 HL、28 HY、29 ID、30 IN、31 IS、32 JL、33 JT、34 JV、35 NS、36 NU、37 OP、38 PO、39 PR、40 QU、41 RI、42 SA、43 SG、44 SY、45 VF、46 VI、47 XX），flags 位 1 East_Asian_Width F/W/H、2 Extended_Pictographic && Cn、4 General_Category Pi、8 Pf、16 Mn/Mc（供 LB1 解析 SA）。规范分解表按源码点升序，每条 18 位十六进制字符 `(source, d1, d2)`（单码点分解时 `d2 == 0`；Hangul 音节算法处理故不列出；Unicode 16.0.0 共 2081 条）；组合类表 590 条连续区间，每条 8 位十六进制字符 `(start << 8) | ccc`；组合表按 `(a, b)` 升序，每条 18 位十六进制字符 `(a, b, composite)`（已排除 composition exclusion，Unicode 16.0.0 共 1360 对）。

- `property_record(cp u32) -> u32`：返回 `(category << 5) | flags`（越界返回 0，即 Cn/无属性）；
- `category_code(cp u32) -> u32`：返回类别码 0..29；
- `is_alphabetic(cp u32) -> bool`、`is_numeric(cp u32) -> bool`、`is_upper(cp u32) -> bool`、`is_lower(cp u32) -> bool`、`is_whitespace(cp u32) -> bool`：查询对应属性位（越界返回 false）；
- `upper_cp(cp u32) -> u32`、`lower_cp(cp u32) -> u32`、`fold_cp(cp u32) -> u32`：返回简单 1:1 大写/小写/折叠映射码点，无映射或越界返回原 `cp`；
- `fold_full_packed(cp u32) -> u64`：返回多码点完整折叠打包值 `d1 | (d2 << 21) | (d3 << 42)`，无多码点映射或越界返回 0（简单 1:1 映射由 `fold_cp` 提供）；
- `grapheme_props(cp u32) -> u32`：返回 `(gcb << 6) | (incb << 4) | flags`；越界返回 0；
- `word_props(cp u32) -> u32`：返回 `(wb << 1) | flags`；越界返回 0；
- `line_props(cp u32) -> u32`：返回 `(lb << 5) | flags`；越界返回 `XX` 原始类（`47 << 5`）；
- `decomp_packed(cp u32) -> u64`：返回规范分解打包值 `d1 | (d2 << 21)`，无分解/越界返回 0；单码点分解 `d2 == 0`；Hangul 音节不在表中；
- `combining_class(cp u32) -> u32`：返回规范组合类 0..255（越界返回 0）；
- `compose_pair(a u32, b u32) -> u32`：返回查表规范组合结果码点，无组合返回 0（Hangul 算法组合由 `std.utf8` 处理）。

## `std.random`

- `mix64(state u64) -> u64`：SplitMix64 混合函数；
- `next_u64(state)`、`next_u32(state)`；
- `range_u64(state, bound)`、`range_u32(state, bound)`：确定性范围映射（bound 为 0 返回 0）；
- `unit_f64(state) -> f64`：确定性 `[0,1)` 浮点值。

## `std.json`（JSON 写入/校验 API + 纯 AnLang SIMD DOM 构建/修改/序列化、RFC 6901 指针读写、RFC 6902 JSON Patch、RFC 7396 JSON Merge Patch 与流式分词器）

> 实现 vendored 自 [Antruly/anjson](https://github.com/Antruly/anjson)：完整实现位于
> `lib/vendor/anjson/anjson.anl`（由 `scripts/vendor_anjson.sh` 从 anjson 仓库
> `src/anjson.anl` 同步，文件头记录 vendored 提交）；`lib/std/json.anl` 是保持原有
> 导出名称、签名与 effects 的薄适配层，转发到 vendored 模块。

写入/校验 API（纯 AnLang）：

- `escape(s) -> string`：转义 JSON 字符串内容（`"`、`\`、控制字符 `\b\f\n\r\t`、`\u00XX`）；
- `quote(s) -> string`：输出带双引号的 JSON 字符串字面量；
- `unescape_or(s, fallback) -> string`：将 JSON 字符串内容（不含两侧引号）反转义为原始字节串；支持 `\"`、`\\`、`\/`、`\b`、`\f`、`\n`、`\r`、`\t` 与 `\uXXXX`（含合法代理对，合并为 4 字节 UTF-8）；孤立代理、非法转义、原始控制字节（`< 0x20`）或截断输入返回 fallback；其余字节原样直通；
- `u64_literal`、`i64_literal`、`bool_literal`、`null_literal`；
- `validate(s) -> i64`：纯 AnLang 迭代式单遍校验（不限制嵌套深度）；合法返回 0，非法返回 1-based 错误字节偏移；严格校验 UTF-8、`\uXXXX` 代理对、控制字符与数字/浮点范围；
- `minify_or(text, fallback) -> string`、`pretty_or(text, indent u32, fallback) -> string`：基于 `validate` 的压缩/缩进格式化写入器；
- `pointer_escape(token) -> string`：按 RFC 6901 转义单个 JSON Pointer 引用令牌（`~` → `~0`、`/` → `~1`，其余字节原样保留）；
- `pointer_unescape_or(token, fallback) -> string`：按 RFC 6901 反转义单个引用令牌（单遍从左到右 `~1` → `/`、`~0` → `~`，`~01` 得 `~1`）；含 NUL、末尾孤立 `~` 或 `~` 后非 `0`/`1` 返回 `fallback`；
- `pointer_join_or(pointer, token, fallback) -> string`：把转义后的 `token` 追加到 `pointer` 末尾（空 pointer 得 `/` + token，否则 `pointer` + `/` + token）；pointer 非空且不以 `/` 开头、pointer 含非法 `~` 转义、任一参数含 NUL 返回 `fallback`；
- `valid(s) -> bool`：严格校验，等价于 `validate(s) == 0`。

DOM 读 API：

- `parse_result(s) -> doc_result`：解析为不透明 i64 句柄；成功 `ok(handle)`，失败 `err(offset)`（错误偏移由 `validate` 给出）；
- `free_handle(h)`、`value_type(h) -> u32`、`path_type(h, path) -> u32`、`path_len(h, path) -> i64`、`path_u64/i64/f64/bool/string(h, path, fallback)`；路径以 `/` 分段（连续 `/` 跳过、空路径为根、数组段必须全数字、对象取首个匹配键），类型码 0/1/2/3/4/5/6/7 分别为无效/null/bool/int/real/string/array/object；
- RFC 6901 JSON Pointer 查询（悬空/非法 `~` 转义或含 NUL 的 pointer 视为无效）：`pointer_type(h, pointer) -> u32`、`pointer_len(h, pointer) -> i64`、`pointer_u64/i64/f64/bool/string(h, pointer, fallback)`；空 pointer 为根，非空必须以 `/` 开头，令牌按单遍 `~1` → `/`、`~0` → `~` 解码（支持空令牌与空键，数组段须为十进制下标且不溢出），对象取首个匹配键；
- RFC 6901 JSON Pointer 类型化读写（全部校验不透明句柄；非法/伪造句柄、非法 pointer、缺失路径、类型不匹配均以独立枚举变体返回，不访问非法内存）：
  - `ptr_result` 枚举：`ok_null`、`ok_bool(value bool)`、`ok_int(value i64)`、`ok_uint(value u64)`、`ok_real(value f64)`、`ok_string(value string)`（解码后的字符串）、`ok_array(len u64)`、`ok_object(len u64)`，错误为 `err_invalid_handle`、`err_invalid_pointer`、`err_missing`、`err_type_mismatch`、`err_invalid_value`；
  - `ptr_status` 枚举：`ok` 或 `err_invalid_handle`/`err_invalid_pointer`/`err_missing`/`err_type_mismatch`/`err_invalid_value`；
  - `ptr_get(h, pointer) -> ptr_result`：按 RFC 6901 取目标值；空 pointer 为根，非空须以 `/` 开头，令牌以单遍 `~1` → `/`、`~0` → `~` 解码（支持空令牌/空键/数组下标，含 `~` 与 `/` 的键）；非负 JSON 整数返回 `ok_uint`，负整数返回 `ok_int`，带小数/指数返回 `ok_real`；指针含 NUL、悬空 `~` 或非法 `~x` 返回 `err_invalid_pointer`；路径不存在/数组越界/数组令牌 `-` 返回 `err_missing`；沿标量继续下钻、空数组令牌或非十进制数组令牌返回 `err_type_mismatch`；
  - `ptr_exists(h, pointer) -> bool`：句柄有效、pointer 合法且目标存在时为 true，否则 false；
  - `ptr_escape(token) -> ptr_result`：转义单个引用令牌（`~` → `~0`、`/` → `~1`，其余字节直通），返回 `ok_string`；`ptr_unescape(token) -> ptr_result`：单遍反转义引用令牌，含 NUL、末尾孤立 `~` 或 `~` 后非 `0`/`1` 返回 `err_invalid_pointer`，否则 `ok_string`；
  - `ptr_set_null/bool/u64/i64/f64/string/array/object(h, pointer[, value]) -> ptr_status`：空 pointer 替换根；对象路径替换已有成员或在父对象末尾新建成员；数组路径替换已有下标（支持 `0`/前导零十进制解析），最终令牌 `-` 表示向父数组末尾追加；父路径缺失返回 `err_missing`，沿标量或非十进制数组令牌下行返回 `err_type_mismatch`，数组越界/`-` 用于替换以外场景返回 `err_missing`，字符串值/新对象键要求有效 UTF-8、`f64` 仅接受有限值（否则 `err_invalid_value`）；失败不修改已有树；
  - `ptr_remove(h, pointer) -> ptr_status`：删除对象成员或数组元素；根（空 pointer）返回 `err_invalid_value`；缺失成员/越界下标/`-` 返回 `err_missing`；标量父路径或非十进制数组令牌返回 `err_type_mismatch`；失败不修改已有树；
- DOM 构建/修改（全部返回不透明 i64 句柄或 bool，不暴露裸指针）：`dom_new() -> i64` 创建根为 null 的 DOM（分配失败返回 0）；`dom_reset(h) -> bool` 释放已解码字符串、固定源串与路径/数组缓存并把句柄重置为 null 根（句柄保持有效，可继续复用）；`dom_set_null/bool/u64/i64/f64/string/array/object(h, path[, value]) -> bool` 替换 `path` 处已有值（空 `path` 为根，路径语义同 `path_*`）；`dom_array_push_null/bool/u64/i64/f64/string/array/object(h, path[, value]) -> bool` 向 `path` 处数组末尾追加值；`dom_object_put_null/bool/u64/i64/f64/string/array/object(h, path, key[, value]) -> bool` 设置 `path` 处对象的原始 `key` 成员（已存在则替换并保持成员位置，否则追加到末尾；`key` 可为任意有效 UTF-8 字节串，含 `/`、`~`、NUL 时可通过 pointer 查询访问）；`dom_array_remove(h, path, index u64) -> bool`、`dom_object_remove(h, path, key) -> bool` 删除元素/成员；字符串与键要求有效 UTF-8（写入后保持原始字节，仅序列化时转义），`f64` 仅接受有限值（NaN/±Infinity 返回 false），uint 覆盖完整 `u64`，int 覆盖完整 `i64`；非法/伪造/尺寸过小/未对齐或 magic 不匹配的句柄、缺失路径、类型不匹配或非法输入均返回 false 且不修改已有树；
- DOM 序列化：`dom_compact_or(h, fallback) -> string` 输出紧凑 JSON，`dom_pretty_or(h, indent u32, fallback) -> string` 以 `indent`（0..8）空格缩进输出；无效句柄或越界 indent 返回 fallback；解析得到的简单字符串/数字尽可能原样输出，转义字符串与构建写入的字符串按 JSON 规则转义，`i64` 负数保留符号，`u64` 支持完整范围，构建的有限 `f64` 输出可被严格解析的十进制/科学计数法字面量；序列化支持任意嵌套深度（迭代栈，无递归限制）；
- 句柄所有权：`parse_result` 成功返回的句柄与 `dom_new()` 返回的句柄均归调用者所有，必须且只能通过 `free_handle(h)` 释放（释放其节点 arena、解码存储、源串 pin 与缓存）；释放后句柄失效，不得再次使用；`dom_reset` 仅重置内容而不释放句柄本身；对无效/伪造句柄调用 `free_handle`、查询、修改或序列化均安全返回空值/fallback 而不访问非法内存；
- DOM 实现为纯 AnLang：单遍迭代解析（父帧编码在容器节点字段中，支持任意嵌套深度；无递归栈限制）、`simd.*` 与 `str.find_special/str.load_*_le/str.parse_digits8` 原语扫描、零拷贝字符串/数字偏移、输入字符串经 `str.pin` 固定而不复制、仅转义字符串写入按需分配的 scratch vec（`vec.append_str_u32/slice_to_string_u32`）、12×u32 句柄头（含数组与路径结果缓存）+ 4×u32 节点 arena（`std.vec` 批量原语）；DOM 构建/修改把字符串写入句柄内解码字节 vec（偏移高位标记），修改通过迭代栈在新临时 arena 中复制树并替换/删除/注入节点，成功后一次提交并清空路径与数组缓存，失败时保留原树；序列化使用迭代栈输出；重复 parse/free 复用句柄内存；写入器（`escape/quote/unescape_or/minify_or/pretty_or/dom_compact_or/dom_pretty_or`）使用 16 字节 SIMD 分块扫描、整段批量追加与 `bytes.*` 紧凑字节缓冲（`take_string` 零拷贝交付，避免 `u32` 展开与二次拷贝），`minify_or` 对无空白输入直接返回原串；`path_f64` 对可精确表示的短小数走无 `strtod` 快路径；
- 解析/构建/修改/序列化语义（重复键首项、UTF-8/代理对、数字 int/real 分类与溢出、`1e999` 拒绝、`-0`、DOM 构建与修改往返、RFC 6901 指针转义查询、伪造/无效句柄、错误偏移、约 1 MiB 大文档）由 `tests/json_native_parity.py` 与 `tests/json_dom_smoke.py` 在解释器与原生后端及 ASan/LSAN 下逐项校验；历史 yyjson 后端已移除；
- DOM/解析边界：输入字符串长度上限 2,147,483,000 字节（超限 `parse_result` 返回 `err(offset)`，`stream_new*` 返回 0）；DOM 节点 arena 以 4×u32 节点存储，解析、路径查询、修改复制与序列化均为迭代实现（无递归栈限制），内存为 O(节点数 + 解码字符串字节数)，输入字符串经 `str.pin` 零拷贝固定；
- 流式拉取分词器（不构建 DOM/节点树，按需返回下一个 token）：
  - `stream_token` 枚举：`token(kind u32, start u64, end u64)`、`end`、`err(offset u64)`、`err_invalid_handle`；kind 码：1 `object_begin`（`{`）、2 `object_end`（`}`）、3 `array_begin`（`[`）、4 `array_end`（`]`）、5 `key`、6 `value_string`、7 `value_number`、8 `value_true`、9 `value_false`、10 `value_null`；`start`/`end` 为原输入中 0-based 字节区间 `[start, end)`（字符串 key/value 含两侧引号；容器开闭与数字/字面量为自身字节范围）；
  - `stream_new(text) -> i64`（默认最大嵌套深度 65536）、`stream_new_depth(text, max_depth u64) -> i64`（`max_depth` 须为 1..1,000,000，否则或分配失败/输入超长返回 0）；`stream_reset(h) -> bool` 回到输入起点重放；`stream_free(h)` 释放句柄并解除输入 pin（对无效/伪造句柄安全空操作）；`stream_next(h) -> stream_token` 拉取下一个 token；
  - 严格校验与 `validate` 一致（字符串 UTF-8/转义/代理对、数字范围 `1e999` 拒绝、对象冒号/逗号、数组逗号、尾随数据），非法输入返回 `err(offset)`，`offset` 为 1-based 字节偏移并与 `validate(s)` 返回值一致；超深输入在超限容器开括号处返回该字节 1-based 偏移；结束后再次调用返回 `end`，出错后再次调用返回同一错误偏移；无效句柄返回 `err_invalid_handle`；
  - 内存行为与限制：输入字符串经 `str.pin` 零拷贝固定（不复制整串），句柄头 10×u32 + 每层嵌套 1×u32 栈帧（O(depth)，受 `max_depth` 限制），不分配节点/DOM/token 列表，每个 token 仅校验自身字节范围并即时返回；整串 API 不做分块 feed 缓冲；字符串与数字扫描复用 `parse_string`/`parse_number` 的 SIMD/快路径校验器；
- 指针读写与流式分词器语义（Python `json` 语料对拍：`ptr_get`/`ptr_exists`/`ptr_escape`/`ptr_unescape`、`ptr_set_*`/`ptr_remove` 全类型与 `-` 追加、`~0`/`~1`/空键/Unicode/非法指针、轮转与重解析、流式 token 序列与偏移、非法 JSON 偏移与 `validate` 一致、10k 深度嵌套、约 4.6 MiB 大文档、伪造/无效句柄、ASan/LSAN 泄漏检查）由 `tests/json_stream_smoke.py`（`make json-stream-test`）在解释器与原生后端及 ASan/LSAN 下逐项校验；
- RFC 6902 JSON Patch 与 RFC 7396 JSON Merge Patch（修改型 DOM 句柄 API，均需 `alloc` 效果，原子提交）：
  - `patch_status` 枚举：`ok`、`err_invalid_handle`、`err_invalid_pointer`、`err_invalid_patch`、`err_missing`、`err_type_mismatch`、`err_invalid_index`、`err_index_out_of_range`、`err_test_failed`、`err_invalid_value`；
  - `patch_apply(h, patch) -> patch_status`：对有效 DOM 句柄原子应用 RFC 6902 JSON Patch；`patch` 必须是合法 JSON 字符串且顶层为操作对象数组（操作对象须含字符串 `op`/`path`，`add`/`replace`/`test` 须含 `value`，`move`/`copy` 须含字符串 `from`，未知成员忽略；非法 JSON、非数组、非对象操作、缺字段/类型错误或未知 `op` 返回 `err_invalid_patch`）。支持 `add`/`remove`/`replace`/`move`/`copy`/`test`：`path`/`from` 为 RFC 6901 指针（语法非法或含 NUL 返回 `err_invalid_pointer`；数组下标须为无前导零十进制数，格式非法返回 `err_invalid_index`，越界/溢出返回 `err_index_out_of_range`；`-` 仅作为 `add` 的最终令牌表示数组末尾追加，其余场景不存在返回 `err_missing`；沿标量下钻返回 `err_type_mismatch`；对象成员不存在返回 `err_missing`）；`add` 替换已有对象成员/数组元素、在对象末尾新建成员、数组指定下标插入（`0..len`，`len` 追加）或 `-` 追加，空 `path` 替换根；`remove` 删除对象成员或数组元素（空 `path` 删除根返回 `err_invalid_value`）；`replace` 要求目标存在（空 `path` 替换根）；`move` 先按 RFC 删除源再在目标位置 `add`（数组下标按删除后文档解释），`from` 为目标 `path` 的严格前缀或从根移入子路径返回 `err_invalid_patch`，`from == path` 且源存在时为无操作；`copy` 先深拷贝源值再 `add`（可复制到自身子路径或根）；`test` 按 JSON 值相等比较（数字按数值精确比较，含整数/实数及十进制/指数规范化；对象键顺序无关、数组顺序相关、字符串按解码后 UTF-8 字节比较），不等返回 `err_test_failed`；
  - `merge_patch_apply(h, patch) -> patch_status`：对有效 DOM 句柄原子应用 RFC 7396 JSON Merge Patch；`patch` 为任意合法 JSON 值（非法 JSON 返回 `err_invalid_patch`）：若 `patch` 为对象则与目标对象递归合并（目标不是对象时视为空对象；成员值为 `null` 时删除该键，对象值递归合并，其他值深拷贝替换/新增），保留目标已有成员顺序并将新成员按 patch 顺序追加；若 `patch` 为非对象（标量、数组、`null`）则整体替换文档；沿用相同错误枚举；
  - 原子性与句柄生命周期：`patch_apply`/`merge_patch_apply` 在独立工作副本上执行全部操作/序列化合并结果，仅当所有步骤成功时一次提交到目标句柄（保留句柄 id、清理路径/数组缓存并转移 arena/解码串/源串 pin）；任一操作、解析、类型/路径/索引校验或 `test` 失败都会释放全部临时句柄/缓冲并保持目标句柄原内容不变，失败后可继续查询/序列化/重试；无效/伪造（含尺寸过小、未对齐、magic 不匹配）句柄返回 `err_invalid_handle` 且不解引用，已释放句柄不得再次使用；目标句柄仍由调用者在合适时机通过 `free_handle` 释放；patch JSON 临时句柄在函数返回前释放；
  - 实现/复杂度：补丁与合并补丁均为纯 AnLang，单次操作/合并对工作文档做一次迭代式紧凑序列化与重新解析（时间与临时内存 O(文档字节数 + 节点数)，不递归，支持深层文档）；每次 API 调用分配并释放独立工作句柄、临时文本字符串与 patch 解析句柄，成功后仅保留提交结果；
  - RFC 6902/7396 语义与边界（RFC 6902 Appendix A 示例、RFC 7396 Appendix A 示例、Python 独立参考对照的随机差分向量、`add`/`remove`/`replace`/`move`/`copy`/`test` 全部合法与非法路径/索引/类型、数字与对象/数组深度相等、嵌套对象/数组/转义键/Unicode、失败回滚（含多操作中后续 `test`/路径失败）、空 patch、忽略未知操作成员、深度 400 嵌套数组与 300 层对象合并、600 元素数组边界、失效/伪造句柄生命周期）由 `tests/json_patch_smoke.py`（`make json-patch-test`）在解释器与原生后端及 ASan/LSAN 下逐项校验；
- `tests/bench/bench_json.py` 测量 `anlang-native-dom`，`tests/bench/bench_dom_parity.py` 与 `tests/bench/bench_json_dimensions.py` 提供可选的 C 对照（外部 yyjson 源码）。

## `std.time`

- `unix_seconds() -> i64`：当前 Unix 秒时间戳；
- `monotonic_ns() -> u64`、`monotonic_ms() -> u64`：单调时钟；
- `sleep_ms(ms u64)`：休眠至少指定毫秒；
- `is_leap_year(year i64) -> bool`：判断 Gregorian 闰年；
- `days_in_month(year i64, month i64) -> i64`：返回该年该月天数，非法月份返回 `0`；
- `parse_iso8601_utc_or(text, fallback) -> i64`：严格解析 `YYYY-MM-DDTHH:MM:SSZ`（固定 20 字符，UTC，范围 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，秒 0..59，无闰秒/时区偏移）为 Unix 秒；格式或日期非法返回 `fallback`；
- `parse_iso8601_utc(text) -> i64`：同上便捷封装，失败返回 `0`（注意合法 `1970-01-01T00:00:00Z` 也为 `0`）；
- `parse_iso8601_offset_or(text, fallback) -> i64`：严格解析 `YYYY-MM-DDTHH:MM:SSZ`（固定 20 字符，语义同 `parse_iso8601_utc_or`）或 `YYYY-MM-DDTHH:MM:SS±HH:MM`（固定 25 字符，`±` 为 `+`/`-`，偏移小时 00..23、分钟 00..59，中间冒号固定；`+08:00` 表示本地比 UTC 快 8 小时，UTC = 本地时间 - 偏移，`-00:00` 视为零偏移）为 Unix 秒；换算后的 UTC 时刻须落在 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`（含端点），格式、日期或越界返回 `fallback`；
- `parse_iso8601_offset(text) -> i64`：同上便捷封装（等价于 `parse_iso8601_offset_or(text, 0)`），失败返回 `0`；
- `utc_from_parts_or(year, month, day, hour, minute, second, fallback) -> i64`：把 Gregorian UTC 日期时间转换为 Unix 秒（范围 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，秒 0..59，与 `parse_iso8601_utc_or` 范围一致）；任一越界或非法日期（如非闰年 2 月 29 日）返回 `fallback`；
- `utc_from_parts(year, month, day, hour, minute, second) -> i64`：同上便捷封装，失败返回 `0`；
- `format_iso8601_utc_or(t, fallback) -> string`：把 Unix 秒转换为固定 20 字符的 UTC ISO-8601 文本 `YYYY-MM-DDTHH:MM:SSZ`（纯 AnLang，范围 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，含端点；年份固定 4 位，月/日/时/分/秒零填充两位，无小数秒/时区偏移/BOM/换行，与 `parse_iso8601_utc_or` 严格往返）；越界返回 `fallback`；
- `format_iso8601_utc(t) -> string`：同上便捷封装（等价于 `format_iso8601_utc_or(t, "")`），越界返回空串；
- `format_http_date_or(t, fallback) -> string`：把 Unix 秒转换为固定 29 字符的 RFC 7231 IMF-fixdate 文本 `Wdy, DD Mon YYYY HH:MM:SS GMT`（纯 AnLang，范围 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，含端点；星期名 `Sun Mon Tue Wed Thu Fri Sat`、月份名 `Jan..Dec`，月/日/时/分/秒零填充两位，固定 `GMT` 字面量，与 Python `email.utils.formatdate(t, usegmt=True)` 逐字节一致）；越界返回 `fallback`；
- `format_http_date(t) -> string`：同上便捷封装（等价于 `format_http_date_or(t, "")`），越界返回空串；
- `parse_http_date_or(s, fallback) -> i64`：严格解析 IMF-fixdate（固定 29 字节，`Wdy, DD Mon YYYY HH:MM:SS GMT`，仅接受大写 `GMT`，星期名必须等于该日期真实的 Gregorian 星期，日期与时间须合法且落在 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，秒 0..59，无闰秒；拒绝 RFC 850、asctime、扩展格式、空白包裹或尾部换行）为 Unix 秒；格式、语义或越界返回 `fallback`；
- `parse_http_date(s) -> i64`：同上便捷封装（等价于 `parse_http_date_or(s, 0)`），失败返回 `0`（注意合法 `Thu, 01 Jan 1970 00:00:00 GMT` 也为 `0`）；
- `iso_weekday(unix_s i64) -> i64`：返回 Unix 秒对应 UTC 日期的 ISO 8601 星期编号（1=Monday … 7=Sunday，纯 AnLang）；`unix_s < 0` 或 `unix_s > 253402300799`（即 `9999-12-31T23:59:59Z`）返回 `0`；
- `iso_week_year(unix_s i64) -> i64`：返回 Unix 秒对应 UTC 日期的 ISO 8601 周编号年份（week-numbering year，年界附近可能与日历年不同，例如 `2016-01-01` 属于 2015 周年的第 53 周、`2019-12-30` 属于 2020 周年的第 1 周，纯 AnLang）；越界返回 `0`；
- `iso_week_number(unix_s i64) -> i64`：返回 Unix 秒对应 UTC 日期的 ISO 8601 周号（`1..53`，纯 AnLang）；越界返回 `0`；
- `format_iso8601_offset_or(t, offset_minutes, fallback) -> string`：把 Unix 秒转换为固定 25 字符的带时区偏移 ISO-8601 文本 `YYYY-MM-DDTHH:MM:SS±HH:MM`（纯 AnLang，不依赖系统时区）；本地墙钟时刻为 `t + offset_minutes * 60`，`offset_minutes` 范围 `-1439..1439`（分钟，`±HH:MM` 两位零填充，`0` 输出 `+00:00`，负偏移取绝对值），`t` 与本地时刻均须落在 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`（含端点）；无 BOM/小数秒/空格/换行，与 `parse_iso8601_offset_or` 严格往返；越界返回 `fallback`；
- `format_iso8601_offset(t, offset_minutes) -> string`：同上便捷封装（等价于 `format_iso8601_offset_or(t, offset_minutes, "")`），越界返回空串；
- `format_rfc2822_or(t, offset_minutes, fallback) -> string`：把 Unix 秒转换为固定 31 字符的 RFC 2822 邮件日期 `Wdy, DD Mon YYYY HH:MM:SS ±HHMM`（纯 AnLang，不依赖系统时区）；本地墙钟时刻为 `t + offset_minutes * 60`，星期名与日期取本地时刻，`offset_minutes` 范围 `-1439..1439`（偏移输出不带冒号、两位零填充，`0` 输出 `+0000`，负偏移取绝对值如 `-0001`），`t` 与本地时刻均须落在 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`（含端点），与 Python `email.utils.format_datetime` 逐字节一致；越界返回 `fallback`；
- `format_rfc2822(t, offset_minutes) -> string`：同上便捷封装（等价于 `format_rfc2822_or(t, offset_minutes, "")`），越界返回空串；
- `parse_rfc2822_or(s, fallback) -> i64`：严格解析固定 31 字节的 RFC 2822 日期 `Wdy, DD Mon YYYY HH:MM:SS ±HHMM`（大写英文星期/月缩写、严格零填充、星期须等于该本地日期的真实 Gregorian 星期、日期时间合法、偏移 `±HHMM` 小时 00..23 分钟 00..59、`-0000` 视为零偏移，拒绝小写、缺零、多余空白、尾随换行、秒小数与括号注释），返回 UTC Unix 秒；本地与换算后的 UTC 时刻均须落在 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，否则返回 `fallback`；
- `parse_rfc2822(s) -> i64`：同上便捷封装（等价于 `parse_rfc2822_or(s, 0)`），失败返回 `0`；
- `format_iso8601_date_or(t, fallback) -> string`：把 Unix 秒转换为固定 10 字符的 UTC 日期文本 `YYYY-MM-DD`（纯 AnLang，范围 `1970-01-01` 至 `9999-12-31`）；越界返回 `fallback`；
- `format_iso8601_date(t) -> string`：同上便捷封装（等价于 `format_iso8601_date_or(t, "")`），越界返回空串；
- `parse_iso8601_date_or(s, fallback) -> i64`：严格解析固定 10 字节的 `YYYY-MM-DD` UTC 日期（严格数字与 `-` 位置、真实 Gregorian 日期、年份 1970..9999）为当日 `00:00:00Z` 的 Unix 秒；非法返回 `fallback`；
- `parse_iso8601_date(s) -> i64`：同上便捷封装（等价于 `parse_iso8601_date_or(s, 0)`），失败返回 `0`（注意合法 `1970-01-01` 也为 `0`）；
- `format_iso_week_date_or(t, fallback) -> string`：把 Unix 秒对应的 UTC 日期格式化为固定 10 字符的 ISO 8601 扩展周日期 `YYYY-Www-D`（年份为 ISO 周编号年 4 位、周号两位零填充 `01..53`、星期 1=Monday..7=Sunday；范围 `1970-01-01T00:00:00Z` 至 `9999-12-31T23:59:59Z`，含端点）；越界返回 `fallback`；
- `format_iso_week_date(t) -> string`：同上便捷封装（等价于 `format_iso_week_date_or(t, "")`），越界返回空串；
- `parse_iso_week_date_or(s, fallback) -> i64`：严格解析固定 10 字节的 `YYYY-Www-D`（大写 `W`、年份 1970..9999、周 01..53 且该周须存在于该 ISO 年、日 1..7）为该周该日 `00:00:00Z` 的 Unix 秒；非法或结果超出 `1970-01-01`..`9999-12-31` 返回 `fallback`；
- `parse_iso_week_date(s) -> i64`：同上便捷封装（等价于 `parse_iso_week_date_or(s, 0)`），失败返回 `0`（注意合法 `1970-W01-4` 也为 `0`）；
- `format_time_of_day_or(hour, minute, second, fallback) -> string`：把时刻格式化为固定 8 字符 `HH:MM:SS`（两位零填充，hour 0..23、minute 0..59、second 0..59）；越界返回 `fallback`；
- `format_time_of_day(hour, minute, second) -> string`：同上便捷封装（等价于 `format_time_of_day_or(hour, minute, second, "")`），越界返回空串；
- `parse_time_of_day_or(s, fallback) -> i64`：严格解析固定 8 字节 `HH:MM:SS`（冒号固定在第 3、6 字节，其余为 ASCII 数字，hour 0..23、minute 0..59、second 0..59）为自午夜起的秒数（0..86399）；格式或范围非法返回 `fallback`；
- `parse_time_of_day(s) -> i64`：同上便捷封装（等价于 `parse_time_of_day_or(s, 0)`），失败返回 `0`（注意合法 `00:00:00` 也为 `0`）；
- `ns_to_us(ns u64) -> u64`、`ns_to_ms(ns u64) -> u64`、`ns_to_s(ns u64) -> u64`：纳秒向下取整转换为微秒/毫秒/秒；
- `ms_to_ns_or(ms, fallback)`、`us_to_ns_or(us, fallback)`、`s_to_ns_or(s, fallback)`：转换为纳秒，乘以 `1000000` / `1000` / `1000000000` 时若超出 `u64` 最大值返回 `fallback`；
- `ms_to_ns(ms)`、`us_to_ns(us)`、`s_to_ns(s)`：同上便捷封装，溢出时饱和到 `u64` 最大值（`18446744073709551615`）；
- `duration_add_ns_or(a, b, fallback)`、`duration_add_ns(a, b)`：两个非负纳秒时长相加；`_or` 溢出返回 `fallback`，简版饱和到 `u64` 最大值；
- `duration_sub_ns_or(a, b, fallback)`、`duration_sub_ns(a, b)`：非负纳秒时长相减；`b > a` 时 `_or` 返回 `fallback`，简版饱和到 `0`；
- `duration_ns_from_parts_or(seconds, millis, nanos, fallback)`、`duration_ns_from_parts(seconds, millis, nanos)`：把秒/毫秒/纳秒组合为 `u64` 纳秒时长；各步乘法/加法溢出时 `_or` 返回 `fallback`，简版饱和到 `u64` 最大值（无负值输入）；
- `sleep_ns(ns u64)`：阻塞休眠至少 `ns` 纳秒，按毫秒向上取整调用 `sleep_ms`（POSIX 休眠不早于请求时长；不会声称异步非阻塞）；
- `monotonic_elapsed_ns(since_ns u64) -> u64`、`monotonic_elapsed_ms(since_ns u64) -> u64`：读取单调时钟并返回自 `since_ns` 起经过的纳秒/毫秒数（时钟回退或 `since_ns` 在未来时安全饱和为 `0`）；
- `local_offset_minutes_or(unix_s i64, fallback i64) -> i64`、`local_offset_minutes(unix_s i64) -> i64`：返回 `unix_s` 时刻 OS 本地时区相对 UTC 的偏移分钟数（东为正，如 UTC+08:00 为 `480`，UTC-05:00 为 `-300`），通过 C 库 `localtime_r`/`localtime_s` 与 `timegm`/`_mkgmtime` 计算（不内置外部 tzdata，也不在 AnLang 内解析 tz 文件；便携方式依赖宿主 libc 的 POSIX `TZ`/系统时区配置）；转换失败时 `_or` 返回 `fallback`，简版返回 `0`；偏移按整分钟截断；Core 内建 `time.local_offset_minutes(unix_s, fallback) -> i64` 提供同一能力；
- `format_iso8601_local_or(t, fallback)`、`format_iso8601_local(t)`：在 `t` 时刻查询本地偏移并用 `format_iso8601_offset_or` 格式化为 25 字符 `YYYY-MM-DDTHH:MM:SS±HH:MM`（固定按该时刻的 OS 本地偏移，不在 AnLang 内做 DST 规则切换）；偏移或本地时刻越界/查询失败返回 `fallback` / 空串，否则与 `parse_iso8601_offset_or` 严格往返；
- `format_rfc2822_local_or(t, fallback)`、`format_rfc2822_local(t)`：同上使用本地偏移调用 `format_rfc2822_or` 输出 RFC 2822 本地日期；失败返回 `fallback` / 空串；
- 基于 `time` / `clock_gettime(CLOCK_MONOTONIC)` / `nanosleep` / libc 本地时区原生调用，效果 `io`；解析、日历、时长换算与偏移格式化函数为纯 AnLang（仅 `local_offset_minutes*` 与格式化/解析封装按需声明 `io`/`alloc`），无额外效果。

## `std.codec`

- `hex_encode(s) -> string`：小写十六进制编码；
- `hex_decode_or(s, fallback) -> string`：十六进制解码（非法/奇数长度返回 fallback）；
- `base64_encode(s) -> string`：标准 Base64（带 `=` 填充）；
- `base64_decode_or(s, fallback) -> string`：标准 Base64 解码（严格校验填充与字符集）；
- `base64_mime_encode(s) -> string`：MIME Base64 编码（标准 Base64 带 `=` 填充，按 76 字符折行且每行以 `\n` 结尾，空串输出空串；语义与 Python `base64.encodebytes` 一致）；
- `base64_mime_decode_or(s, fallback) -> string`：MIME Base64 解码（忽略输入中的 `\r` 与 `\n`，其余按 `base64_decode_or` 的严格规则解码；其他空白/非法字符/错误填充返回 fallback，空串返回空串）；
- `z85_encode_or(s, fallback) -> string`：ZeroMQ RFC 32 Z85 编码（字母表 `0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&<>()[]{}@%$#`，每 4 字节大端 u32 输出 5 字符，无填充；输入长度不是 4 的倍数返回 fallback，空串返回空串）；
- `z85_decode_or(s, fallback) -> string`：严格 Z85 解码（长度须为 5 的倍数，字母表外字符或 5 字符组数值超过 32 位返回 fallback；输出 4 字节大端；输入为空返回空串）；
- `base36_encode(s) -> string`：Base36 编码（字母表 `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ`，输入按大端无符号大整数转换，每个前导 `0x00` 字节输出一个前导 `'0'`，空串输出空串）；
- `base36_decode_or(s, fallback) -> string`：严格 Base36 解码（仅接受 `0-9A-Za-z`，大小写等价；每个前导 `'0'` 输出一个 `0x00` 字节，其余按大端大整数转为无多余前导零的字节串；空串返回空串；非法字符返回 fallback）；
- `base62_encode(s) -> string`：Base62 编码（字母表 `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz`，大小写敏感，输入按大端无符号大整数转换，每个前导 `0x00` 字节输出一个前导 `'0'`，空串输出空串）；
- `base62_decode_or(s, fallback) -> string`：严格 Base62 解码（仅接受上述字母表且大小写敏感；每个前导 `'0'` 输出一个 `0x00` 字节，其余按大端大整数转为无多余前导零的字节串；空串返回空串；非法字符返回 fallback）；
- `crockford32_encode(s) -> string`：Crockford Base32 编码（字母表 `0123456789ABCDEFGHJKMNPQRSTVWXYZ`，不含 I/L/O/U；输出大写、无填充、无 check symbol；按 MSB-first 位流每 5 位一组，末组右侧补零位；空串输出空串）；
- `crockford32_decode_or(s, fallback) -> string`：严格 Crockford Base32 解码（大小写不敏感，忽略所有 `-`，`I`/`L` 视为 `1`、`O` 视为 `0`，`U` 与其他字符非法；结尾剩余位须少于 5 位且全为 0，否则返回 `fallback`；输入为空或仅含 `-` 返回空串）；
- `base32_encode(s) -> string`：RFC 4648 Base32（字母表 `ABCDEFGHIJKLMNOPQRSTUVWXYZ234567`，带 `=` 填充，输出长度为 8 的倍数）；
- `base32_decode_or(s, fallback) -> string`：严格 RFC 4648 Base32 解码（长度须为 8 的倍数，`=` 只允许在结尾且最多 6 个，其余字符须为大写字母表字符；非法输入返回 fallback）。
- `base32hex_encode(s) -> string`：RFC 4648 §7 Base32hex（字母表 `0123456789ABCDEFGHIJKLMNOPQRSTUV`，带 `=` 填充，输出长度为 8 的倍数，语义与 Python `base64.b32hexencode` 一致）；
- `base32hex_decode_or(s, fallback) -> string`：严格 RFC 4648 §7 Base32hex 解码（长度须为 8 的倍数，`=` 只允许在结尾且最多 6 个，其余字符须为大写字母表字符 `0-9`/`A-V`；非法输入返回 fallback）。
- `base58_encode(s) -> string`：Bitcoin Base58 编码（字母表 `123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz`；每个前导 `0x00` 输出 `1`，任意长度无溢出）；
- `base58_decode_or(s, fallback) -> string`：严格 Bitcoin Base58 解码（每个前导 `1` 对应一个 `0x00`，字母表外字符立即返回 fallback，不产生多余前导零）。
- `b85_encode(s) -> string`：RFC 1924 Base85 编码（字母表 `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~`，无填充，语义与 Python `base64.b85encode` 一致）；
- `b85_decode_or(s, fallback) -> string`：严格 RFC 1924 Base85 解码（长度 `% 5 == 1`、字母表外字符或 32 位溢出返回 fallback；尾部残组右补 `'u'` 并只输出前 `m-1` 字节，与 Python `base64.b85decode` 一致）。
- `base45_encode(s) -> string`：RFC 9285 §4 Base45 编码（字母表 `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:`，无前缀与换行，每 2 字节输出 3 字符、末字节输出 2 字符）；
- `base45_decode_or(s, fallback) -> string`：严格 RFC 9285 Base45 解码（长度 `% 3 == 1`、字母表外字符（含小写、`=`、空白）、3 字符组数值 > 65535 或 2 字符组数值 > 255 返回 fallback；输入为空返回空串）。
- `ascii85_encode(s) -> string`：Adobe ASCII85 编码（字母表 `'!'`(33) 至 `'u'`(117)，无 `<~`/`~>` 定界符与换行，每 4 字节组全零输出 `z`，末尾残组右补零后只输出前 n+1 字符，空串输出空串；语义与 Python `base64.a85encode` 默认参数一致）；
- `ascii85_decode_or(s, fallback) -> string`：严格 ASCII85 解码（仅接受 `'!'`..`'u'` 与组边界的 `'z'`，空白、`~`、`<`、`>` 及其他字符返回 fallback；残组长度 1、组内 `z` 或完整 5 字符组数值超 32 位返回 fallback；残组右补 `'u'` 并只输出前 m-1 字节；输入为空返回空串）。
- `quoted_printable_encode(s) -> string`：RFC 2045 quoted-printable 编码（纯 AnLang；按输出列宽计算逻辑行长度，任意 token 前若 `col > 0` 且 `col + token 长度 > 75` 则先输出软换行 `=\r\n`；输入 `"\r\n"` 或 `"\n"` 输出 `"\r\n"` 并重置列数，单独 `"\r"` 编码为 `=0D`；`=` 编码为 `=3D`；字节 33..126（除 `=`）原样输出；空格与 TAB 仅在其后不是逻辑行尾时原样输出，否则编码为 `=20`/`=09`；其余字节编码为大写十六进制 `=XX`；空串输出空串）；
- `quoted_printable_decode_or(s, fallback) -> string`：严格 quoted-printable 解码（`=` 后仅接受紧邻的 `"\r\n"`/`"\n"` 软换行（跳过且不输出）或两个大写十六进制数字 `[0-9A-F]`；小写 `a-f`、末尾孤立 `=`、`"= "` 等非法序列立即返回 fallback；其他字节原样输出，不做行尾空白裁剪；输入为空返回空串）。
- `punycode_encode(s) -> string`：RFC 3492 Punycode 编码（纯 AnLang，不输出 ACE 前缀 `xn--`，语义与 Python `str.encode("punycode")` 一致；基本码点原样输出并在存在基本码点时追加分隔符 `-`，空串返回空串，非法 UTF-8 输入返回空串）；
- `punycode_decode_or(s, fallback) -> string`：严格 RFC 3492 Punycode 解码（按最后一个 `-` 切分基本部分与扩展段，基本部分字节须全部为 ASCII，扩展数字大小写不敏感且仅接受 `a-z`/`A-Z`/`0-9`，不完整、非法字符、代理区、超出 `U+10FFFF` 或数值溢出均返回 fallback；输入为空返回空串，单独的 `-` 解码为空串）。
- `zbase32_encode(s) -> string`：RFC 6188 z-base-32 编码（字母表 `ybndrfg8ejkmcpqxot1uwisza345h769`，小写、无填充、无换行；MSB-first 每 5 位一组，末组右侧补零位；空串输出空串）；
- `zbase32_decode_or(s, fallback) -> string`：严格 z-base-32 解码（仅接受小写字母表字符，大小写敏感；结尾剩余位须少于 5 位且全为 0，否则返回 `fallback`；输入为空返回空串）；

## `std.process`

- 类型 `exec_result`：`ok` 携带 `stdout string`、`stderr string`、`exit_code i64`、`signal i64`；`err` 携带 `code i64`（POSIX errno；`110` 为 `ETIMEDOUT`）；`spawn_result` 为 `ok child i64` / `err code i64`（child > 0，失败为 errno）；`wait_result` 为 `exited(code)` / `signaled(sig)` / `timed_out(sig)` / `running` / `err(code)`；`read_result` 为 `data(bytes)` / `eof` / `retry` / `err(code)`；`write_result` 为 `ok(written)` / `err(code)`；
- `run_command(cmd) -> i64`：通过 shell 执行命令，返回退出码（异常/信号返回 -1）；仅用于受信任命令，不用于拼接外部输入；
- `run_ok(cmd) -> bool`：退出码为 0 返回 true；
- `pid() -> u64`：当前进程 ID；
- `cwd() -> string`：当前工作目录；
- `chdir(path) -> bool`：切换当前工作目录，成功返回 true（路径含 NUL 或失败返回 false，不改变 cwd）；
- `argv_new() -> i64`、`argv_add(h, arg) -> bool`、`argv_finish(h) -> string`、`argv_free(h)`：构建 NUL 分隔的 argv blob 句柄（`bytes` 缓冲）；每个 `argv_add` 追加一个参数及其结尾 NUL（空字符串参数合法；参数内的 shell 元字符、空格、`$`、反引号均原样作为单个 argv 元素，不经 shell 解释）；`argv_finish` 返回当前 blob 副本，句柄仍由调用者用 `argv_free` 释放；
- `env_new() -> i64`、`env_add(h, key, value) -> bool`、`env_finish(h) -> string`、`env_free(h)`：构建 NUL 分隔的 `KEY=VALUE` 环境 blob（空 key、key 含 `=`、key/value 含 NUL 时 `env_add` 显式返回 false）；空 blob 配合 `spawn_replace_env` 表示空环境；
- `spawn_opts(argv_blob, workdir, env_blob, inherit_env bool) -> spawn_result`、`spawn(argv_blob, workdir, env_blob) -> spawn_result`、`spawn_replace_env(argv_blob, workdir, env_blob) -> spawn_result`：直接 `fork` + `execvp`（`inherit_env=true` 继承父环境；否则按 env_blob 精确替换并自行按该环境的 PATH 查找可执行文件），不经过 shell；`workdir` 为空继承父 cwd，否则在子进程中 `chdir`（失败经错误管道返回 errno，父进程 cwd 不变）；默认建立 stdin/stdout/stderr 三对管道，父端 fds 设为非阻塞（stdin 写端、stdout/stderr 读端）；`spawn` 在 env_blob 为空时继承环境，非空时替换；缺失可执行文件返回 `ENOENT`（2），无权限返回 `EACCES`，非法 argv/env/参数返回 `EINVAL`，非目录或缺失 workdir 返回对应 errno；所有失败路径关闭管道、回收子进程并释放槽位，无僵尸/泄漏；子进程默认恢复 `SIGPIPE` 为 `SIG_DFL`；子进程槽表带世代号，陈旧/伪造句柄被拒绝；
- `child_pid(child) -> u64`、`stdin_fd/stdout_fd/stderr_fd(child) -> i64`：子进程 pid（无效返回 0）与父端 fd（无效/已关闭返回 -1）；
- `close_stdin/close_stdout/close_stderr(child) -> bool`：关闭对应父端 fd 并在槽位中标记关闭（重复关闭/无效返回 false）；关闭 stdin 写端使子进程看到 EOF；
- `send_signal(child, sig) -> bool`、`terminate(child) -> bool`（SIGTERM=15）、`kill(child) -> bool`（SIGKILL=9）、`signal_pid(pid, sig) -> i64`（仅接受 pid>0；成功返回 0，失败返回负 errno；sig=0 可探测进程存在）、`signal_ignore(sig)` / `signal_default(sig) -> bool`（分别安装 SIG_IGN / 恢复 SIG_DFL；无效信号返回 false）、`signal_watch(sig, write_fd) -> bool` / `signal_unwatch(sig, write_fd) -> bool`（POSIX 自管道观测：为信号安装/移除异步信号安全的处理函数，把 1 字节信号编号写入可写的 open fd（通常为非阻塞 pipe 写端）；同一信号最多 8 个不同 watcher fd，重复 watch 幂等，最后一个移除时恢复先前的处置；无效信号/fd（含已关闭或只读 fd）、SIGKILL/SIGSTOP、Windows 或失败返回 false）、`raise_signal(sig) -> bool`、`signal_name(sig) -> string`（SIGHUP/SIGINT/SIGQUIT/SIGILL/SIGABRT/SIGBUS/SIGFPE/SIGKILL/SIGUSR1/SIGSEGV/SIGUSR2/SIGPIPE/SIGALRM/SIGTERM/SIGCHLD/SIGCONT/SIGSTOP/SIGTSTP，未知返回 `SIGUNKNOWN`）与常量函数 `signal_int()=2`、`signal_kill()=9`、`signal_pipe()=13`、`signal_term()=15`、`signal_chld()=17`；
- `wait(child, timeout_ms) -> wait_result`：可靠等待并只回收一次；`timeout_ms < 0` 阻塞，`0` 非阻塞轮询（仍运行返回 `running`，不杀死），`> 0` 超时后发送 SIGKILL、阻塞回收并返回 `timed_out(sig)`（signal 通常为 9，`exit_code=-1`）；正常退出返回 `exited(code)`，信号终止返回 `signaled(sig)`；重复 `wait` 返回同一缓存终态（超时后仍返回 `timed_out`）；等待循环处理 `EINTR`，不遗留僵尸；`try_wait(child)` 等价 `wait(child, 0)`；`exit_code(child)` 返回正常退出码或 -1，`wait_signal(child)` 返回终止信号（0 未信号终止，-1 无效句柄）；`free(child) -> bool` 释放句柄：关闭剩余管道，对尚未回收的子进程发送 SIGKILL 并阻塞回收，成功后旧句柄失效（重复释放返回 false），确保误用不会留下僵尸/管道泄漏；
- 流式管道读取：`read_stdout_timeout(child, max_len, timeout_ms) -> read_result`、`read_stderr_timeout(...)`（`timeout_ms < 0` 阻塞到数据/EOF，`0` 单次非阻塞，`> 0` 等待至多毫秒，超时返回 `err(ETIMEDOUT=110)`）；`read_stdout(child, max_len)` / `read_stderr(child, max_len)` 为阻塞封装，`try_read_stdout` / `try_read_stderr` 为非阻塞单次读取（无数据返回 `retry`）；`max_len` 必须在 `1..16777216` 字节（0 或越界返回 `err(EINVAL=22)`），无效/已关闭 fd 返回 `err(EBADF=9)`；无数据时通过 `os.set_errno(0)` + `os.read` + `os.errno` 区分 EOF（errno 0）与 `EAGAIN`（11，返回 `retry`），真实错误返回 `err(errno)`；
- 流式管道写入：`write_stdin(child, data) -> write_result` 阻塞写完全部字节；`write_stdin_timeout(child, data, timeout_ms) -> write_result`（`<0` 阻塞，`0` 非阻塞尽力写，`>0` 等待至多毫秒，超时返回 `err(110)`）；`try_write_stdin(child, data)` 为 `timeout_ms=0` 封装；子进程提前关闭 stdin 时返回 `err(EPIPE=32)` 而不终止父进程（内部临时忽略 SIGPIPE），无数据写入成功返回 `ok(written)`；
- `exec(argv_blob, input, max_output u64, timeout_ms i64) -> exec_result`：直接 `fork` + `execvp`（不走 shell，`argv_blob` 第一项为可执行文件路径，后续项为参数，按 NUL 分隔且末尾可带终结 NUL），同时把 `input` 字节写入子进程 stdin，捕获 stdout/stderr 与退出状态；`max_output` 为每个输出流的字节上限（必须 `1..268435456`，即 256 MiB；为 `0` 或越界返回 `EINVAL`），超出返回 `EFBIG`（`27`）并终止/回收子进程；`timeout_ms > 0` 时按单调时钟截止，超时 `SIGKILL` 子进程并回收，返回 `ETIMEDOUT`（`110`）；`timeout_ms <= 0` 不设超时；缺失可执行文件返回 `ENOENT`（`2`），不可执行/无权限返回 `EACCES`；正常退出时 `exit_code >= 0`、`signal == 0`；被信号终止时 `exit_code == -1`、`signal == 终止信号编号`（Linux 实测 `SIGTERM` = 15）；所有失败路径（参数错误、管道/fork/exec 失败、超时、输出超限）都关闭管道、回收子进程并释放结果句柄，不遗留僵尸进程；stdout/stderr 捕获在子进程退出前通过 `poll` 同时读写 stdin/stdout/stderr，避免大输入与大输出互相阻塞；stdin 写端被提前关闭（子进程不读完输入）按正常流程继续；
- `capture(argv_blob, input, max_output u64, timeout_ms i64, workdir, env_blob, inherit_env bool) -> exec_result`：纯 AnLang 编排的 `spawn_opts` + 非阻塞并发读写 stdin/stdout/stderr + 每流输出上限 + 单调时钟超时终止；`max_output` 校验同 `exec`；超时/输出超限/读写错误均通过 `free` 杀死并回收子进程、关闭管道并释放构建缓冲，返回 `err(ETIMEDOUT=110)`/`err(EFBIG=27)`/errno；成功返回 `ok(stdout, stderr, exit_code, signal)`（被信号终止时 `exit_code=-1`、`signal` 为信号编号）；可同时设置 workdir 与替换/继承环境，父进程 cwd/env 不被修改；
- `exec_simple(argv_blob) -> exec_result`：`exec(argv_blob, "", 16777216, 0)` 便捷封装（空 stdin、每流 16 MiB 上限、不设超时）；
- `error_name(code i64) -> string`：常见错误码名（`ok/EPERM/ENOENT/EIO/EAGAIN/ENOMEM/EACCES/EINVAL/EMFILE/EFBIG/ETIMEDOUT/EUNKNOWN`）；
- Core 内建：`process.run`、`process.pid`、`process.cwd`、`process.chdir`、`process.spawn_argv(argv_blob, input, max_output, timeout_ms) -> i64`、`process.result_error(h)`、`process.result_exit_code(h)`、`process.result_signal(h)`、`process.result_stdout(h)`、`process.result_stderr(h)`、`process.result_free(h)`、`process.spawn_child(argv_blob, workdir, env_blob, env_mode) -> i64`（成功返回子句柄 >0，失败返回负 errno；env_mode 0=继承且 env_blob 必须为空，1=按 env_blob 替换）、`process.child_info(h, which) -> i64`（0=pid、1=stdin 写 fd、2=stdout 读 fd、3=stderr 读 fd、4=exit_code、5=signal；无效返回 -1）、`process.child_close_io(h, which) -> bool`、`process.child_wait(h, timeout_ms) -> i64`（0=正常退出，>0=信号编号，-11=`EAGAIN` 仍运行，-110=`ETIMEDOUT` 已 SIGKILL 并回收，其余负 errno）、`process.child_free(h) -> bool`、`process.kill_pid(pid, sig) -> i64`（0 或负 errno）、`process.signal_set(sig, action) -> i64`（0=SIG_DFL、1=SIG_IGN；负数 `-((write_fd << 16) | tag)`（tag 0x5754=watch、0x5755=unwatch）供 `signal_watch`/`signal_unwatch` 使用；0 或负 errno）、`process.child_write(h, data, timeout_ms) -> i64`（返回已写字节数或负 errno；`timeout_ms<=0` 非阻塞/超时可能部分写入，内部处理 SIGPIPE），效果均为 `io`；`process.spawn_argv` 返回不透明结果句柄（>0），失败也返回带 errno 的句柄；结果句柄与子进程句柄分别由 runtime 固定槽表 + 世代号校验，`result_free`/`child_free` 成功后旧句柄失效，重复释放返回 `false`，已释放/伪造句柄的数值访问返回 `-1`、字符串访问返回空串；调用者必须成对释放句柄（`std.process.exec`/`capture` 已负责释放）；
- 效果 `io`；外部命令能力应仅在受信任环境使用；平台说明：argv 捕获与新子进程 API 均为 POSIX `fork/execvp|execve/pipe/poll/waitpid/kill/sigaction` 实现（Linux 验证），Windows 构建的该内建返回 `ENOSYS`（负 errno）。

### `std.fs` result 风格错误 API

- 类型：`i64_result`、`string_result`、`bool_result`（`ok` 带 `value`，`err` 带 `code`）；
- 所有 result API 先做路径校验（空串或内嵌 NUL 返回 `EINVAL`，字节长度超过 4096 返回 `ENAMETOOLONG`），调用前清零线程 errno，并在底层未给出 errno 时回退 `EIO(5)`；失败路径返回明确 errno 而不是中止进程；
- `open_result(path, mode) -> i64_result`：成功返回 `ok(fd > 0)`，失败返回 `err(errno)`；
- `read_file_result(path) -> string_result`：成功返回 `ok(content)`（空文件为 `ok("")`）；空/NUL/超长路径、缺失、目录（`EISDIR`）以及读取/分配/关闭错误均返回 `err(errno)`，不会把读取错误当作成功；
- `write_file_result(path, content) -> bool_result`、`append_file_result(path, content) -> bool_result`、`remove_result(path) -> bool_result`：成功返回 `ok(true)`，失败返回 `err(errno)`；
- `copy_file_result(src, dst) -> bool_result`：读取 `src` 后写入 `dst`，传播读取/写入 errno（缺失 `src` 返回 `ENOENT`，目标目录不存在返回 `ENOENT`）；
- `read_result(fd, n) -> string_result`：读取最多 `n` 字节；EOF 返回 `ok("")`，读取错误返回 `err(errno)`，`fd <= 0` 返回 `EBADF(9)` 而不进入运行时解引用；
- `write_result(fd, data) -> i64_result`：返回写入字节数或 `err(errno)`，`fd <= 0` 返回 `EBADF`；
- `flush_result(fd) -> bool_result`、`close_result(fd) -> bool_result`：成功 `ok(true)`，失败或 `fd <= 0` 返回 `err(errno)`/`EBADF`；
- `seek_result(fd, offset, whence) -> i64_result` 与 `seek_set_result(fd, offset)`、`seek_cur_result(fd, offset)`、`seek_end_result(fd, offset)`：返回新偏移或 `err(errno)`，`fd <= 0` 返回 `EBADF`；
- `mkdir_result(path) -> bool_result`（默认模式 0755，受 umask 约束）、`mkdir_mode_result(path, mode) -> bool_result`、`rmdir_result(path) -> bool_result`、`rename_result(old, new) -> bool_result`、`chmod_result(path, mode) -> bool_result`、`symlink_result(target, link_path) -> bool_result`：成功 `ok(true)`，失败返回 `err(errno)`；
- `error_name(code) -> string`：`EPERM/ENOENT/EIO/EBADF/EAGAIN/ENOMEM/EACCES/EEXIST/ENOTDIR/EISDIR/EINVAL/EFBIG/ENOSPC/ENAMETOOLONG/ENOSYS/ENOTEMPTY/ELOOP/EOVERFLOW/EINPROGRESS/ECANCELED`（未知值返回 `EUNKNOWN`，`0` 返回 `ok`）。

### `std.fs` 元数据、遍历、glob 与临时文件 API（Issue #13）

所有新增路径参数先做纯 AnLang 校验：空串或内嵌 NUL 返回 `EINVAL`，字节长度超过 4096 返回 `ENAMETOOLONG`；结果型 API 沿用 `i64_result`/`string_result`/`bool_result`（`ok(value)` / `err(errno)`）。目录列表/遍历的行格式为 `kind<TAB>name` 或 `kind<TAB>relative/path`，`kind` 与 `kind()` 同口径（`1` 文件、`2` 目录、`3` 符号链接、`4` 其他，均由 `lstat` 判定）；目录内条目按字节序排序。与既有 `list_dir` 一致，列表行使用换行分隔，因此含换行/制表符的文件名无法在行格式中无歧义表示（文件名中的非 UTF-8 字节按原字节保留）。

- `list_dir_result(path) -> string_result` / `readdir_result(path) -> string_result`：按字节排序的目录条目名（换行分隔），失败返回 errno；
- `readdir_or(path, fallback) -> string` / `readdir(path) -> string`：结果型 API 的 fallback/空串封装；
- `readdir_entries_result(path) -> string_result`：逐条目 `lstat` 合并类型，输出 `kind<TAB>name` 行；读取目录失败或条目竞态消失时显式返回 errno；
- `readdir_entries_or(path, fallback) -> string` / `readdir_entries(path) -> string`：同上 fallback/空串封装；
- `kind_result(path) -> i64_result`：`lstat` 类型结果（缺失/错误返回 errno，悬空符号链接返回 `ok(3)`）；
- `kind_name(k) -> string`：`missing`/`file`/`dir`/`symlink`/`other`/`unknown`；
- `lexists(path) -> bool`：任意目录项存在性（包含目录、悬空符号链接与特殊文件）；
- `target_kind(path) -> i64`：跟随符号链接后的类型；悬空链接或符号链接循环返回 `0`；
- `size_result(path) -> i64_result` / `size_or(path, fallback) -> i64`：经 `stat`（跟随符号链接）返回字节大小或 errno/fallback；
- `mtime_result(path) -> i64_result` / `mtime_or(path, fallback) -> i64`、`mode_result(path) -> i64_result` / `mode_or(path, fallback) -> i64`：修改时间秒数与权限位结果式/fallback 封装；
- `chmod_result(path, mode) -> bool_result`、`mkdir_mode_result(path, mode) -> bool_result`（显式创建模式，受 umask 约束）、`rmdir_result(path) -> bool_result`、`rename_result(old, new) -> bool_result`、`symlink_result(target, link_path) -> bool_result`：失败返回 errno；
- `realpath_result(path) -> string_result` / `canonical_result(path) -> string_result`：规范绝对路径；非法路径、缺失、悬空符号链接与循环分别返回 errno（如 `ENOENT`/`ELOOP`）；
- `walk_error_abort() -> u32`（0：遇子条目错误即中止）、`walk_error_skip() -> u32`（1：跳过不可读子条目/子树并继续）；
- `walk_entries_policy_result(root, max_depth, max_entries, on_error) -> string_result`：有界确定性递归遍历，输出 `kind<TAB>relative-path` 行；每目录条目按字节排序并采用 DFS 前序；`max_depth` 0 仅列根目录直接条目，目录条目深度小于 `max_depth` 时继续递归；`max_depth` 上限 64、`max_entries` 范围 1..100000，越界返回 `EINVAL`，超过条目上限返回 `EOVERFLOW`；符号链接永不跟随（循环安全，悬空链接保留为 kind 3）；根目录错误总是返回 errno；`on_error=1` 仅跳过子条目的 `lstat`/目录读取错误；保存输出缓冲与计数器分配失败返回 `ENOMEM`；
- `walk_entries_result(root, max_depth, max_entries) -> string_result`（中止策略）、`walk_entries_skip_result(root, max_depth, max_entries) -> string_result`（跳过策略）、`walk_entries_policy_or(root, max_depth, max_entries, on_error, fallback) -> string`、`walk_entries_or(root, max_depth, max_entries, fallback) -> string`、`walk_entries(root, max_depth, max_entries) -> string`、`walk_entries_skip_or(root, max_depth, max_entries, fallback) -> string`：上述遍历的结果/fallback/空串封装；
- `glob_result(root, pattern, max_depth, max_entries) -> string_result`：对上述有界遍历结果按相对路径应用 `path.glob_match_path(pattern, rel)` 过滤，返回匹配相对路径（换行分隔，DFS 前序）；pattern 需非空、无 NUL 且不超过 4096 字节，否则返回 `EINVAL`/`ENAMETOOLONG`；
- `glob_or(root, pattern, max_depth, max_entries, fallback) -> string`、`glob(root, pattern, max_depth, max_entries) -> string`：结果型 glob 的 fallback/空串封装；
- `temp_dir_result(base_dir, prefix) -> string_result` / `temp_dir_or(base_dir, prefix, fallback) -> string`：在 `base_dir` 下创建唯一临时目录（`prefix` 长度 ≤64 且不含 `/`/NUL）；最多 128 次尝试，名称后缀为 16 位十六进制随机 token（优先 CSPRNG `crypto.random_bytes_or`，不可用时以单调时钟、pid 与尝试序号混合）；`mkdir(0700)` 后 `chmod(0700)` 保证权限，冲突重试，其他错误返回 errno；
- `temp_file_result(dir, prefix) -> string_result` / `temp_file_or(dir, prefix, fallback) -> string`：在 `dir` 下以 `fopen(..., "wx")` 独占创建唯一空文件并在返回前 `chmod(0600)`；冲突重试，其他错误返回 errno；
- `temp_file_write_result(dir, prefix, content) -> string_result` / `temp_file_write_or(dir, prefix, content, fallback) -> string`：独占创建并 `chmod(0600)` 后写入全部 `content` 并 flush/close；任一步失败时删除该文件并返回 errno（失败路径不留下半写文件）；
- `remove_tree_result(path) -> bool_result` / `remove_tree(path) -> bool`：后序递归删除文件、符号链接或目录树；符号链接一律 unlink 而不跟随（不会删除链接目标或进入循环）；拒绝空/NUL/超长路径以及规范化后为 `/`、`.`、`..` 或以 `../` 开头的逃逸目标（`EINVAL`）；缺失返回 `ENOENT`，读取/删除失败返回 errno。

### 异步文件 IO API（纯 AnLang 线程池，Issue #13）

当前 `std.fs` 的同步文件、目录与遍历 API 仍是阻塞调用（`effects io`），适合普通程序与工作线程；`std.async`/`std.sched`/`std.anio`/`std.coro` 事件循环回调中不得直接调用。异步文件 API 使用有界纯 AnLang worker 池（基于 `std.thread` + `std.sync`），提交与轮询不执行阻塞文件 syscall，因此可由事件循环线程安全驱动：

- 句柄与状态：`async_pool_new(max_workers u32, queue_cap u32) -> i64`（`(effects io alloc task)`；`0` 取默认值 `max_workers=2`、`queue_cap=64`；范围 `1..16` 与 `1..1024`，越界或不可用 provider 返回 `0`）；pool 句柄由 runtime 同步原子句柄表校验（0/负值/越界/篡改/已释放句柄在解引用前拒绝）；job 句柄编码 pool tag（27 位）、世代号（20 位）与槽位号（`slot+1`，低 16 位），伪造、跨 pool、已释放或世代不匹配的句柄返回确定性失败值而不触及 job 表；`async_state_invalid()=0`、`async_state_queued()=1`、`async_state_running()=2`、`async_state_done()=3`、`async_state_failed()=4`、`async_state_cancelled()=5`；`async_max_bytes()=16777216`（单次读写 16 MiB 上限）。
- `async_backend() -> string`：返回 `ANLANG_FS_ASYNC_BACKEND` 配置值（未设置/空串为 `"threadpool"`）；当前切片仅实现 `threadpool` provider，设置为 `io_uring` 或其他名称时 `async_pool_new` 返回 `0`（显式失败，不静默回退）；配置读取只使用环境变量，配置文件与 `std.backend` provider 键扩展见后续 io_uring 接入。
- 提交：`async_read_file(pool, path) -> i64`、`async_write_file(pool, path, data) -> i64`（`(effects alloc task)`）只做路径/参数校验、不超过 16 MiB 的路径+写入数据复制与有界队列入队，不打开文件、不阻塞；成功返回正 job 句柄；pool 无效/已 shutdown 返回 `-22`（`-EINVAL`），队列已满或 live job 槽位（`queue_cap + max_workers`）已满返回 `-11`（`-EAGAIN`），分配失败返回 `-12`（`-ENOMEM`）。路径校验失败（空串/内嵌 NUL `EINVAL`，>4096 字节 `ENAMETOOLONG`）或写入数据超过 16 MiB（`EFBIG`）仍返回正 job 句柄，job 直接进入 failed 状态并携带该 errno。
- 执行与完成：`async_pool_poll(pool) -> bool` 与 `async_job_poll(pool, job) -> bool` 非阻塞地派发/回收 worker 并检查完成状态（终态 done/failed/cancelled 为 true，queued/running 或无效句柄为 false）；`async_job_wait(pool, job) -> bool` 阻塞等待终态（仅调用线程阻塞，事件循环线程应使用 `async_job_poll`）；`async_job_state(pool, job) -> i64` 返回上述状态码（无效/已释放为 `0`）；`async_job_error(pool, job) -> i64` 返回 `-1` 无效句柄、`-2` 尚未完成、`0` 成功、正 errno 失败/取消（如 `ENOENT=2`、`EACCES=13`、`EISDIR=21`、`EINVAL=22`、`EFBIG=27`、`ENAMETOOLONG=36`、`ECANCELED=125`）；读写按 64 KiB 分块执行（支持 >1 MiB 文件与二进制数据，`string` 长度全程按字节计，不截断 NUL），读取结果由 owned `string` 复制返回；`async_job_result(pool, job) -> string` 仅对成功 read job 返回内容（其余返回空串，空文件与失败通过 `async_job_error` 区分）。
- 取消与释放：`async_job_cancel(pool, job) -> bool` 仅取消尚未开始的 queued job：置 cancelled/`ECANCELED` 并从有界队列移除（释放队列容量）后返回 true；对 running/终态/无效句柄返回 false；`async_job_free(pool, job) -> bool` 只释放终态 job 并回收路径/数据/结果缓冲，推进槽位世代号，queued/running/无效/重复释放返回 false；`async_pool_shutdown(pool) -> bool` 幂等：取消全部 queued job（`ECANCELED`）、等待正在运行的 job 完成、回收并 join 全部 worker 线程；`async_pool_free(pool) -> bool` 在仍有 live job 时拒绝（false），否则必要时先 shutdown，释放 worker context、状态缓冲与互斥锁并使旧 pool 句柄失效；`async_pool_active_workers(pool)` 与 `async_pool_live_jobs(pool)` 暴露当前 worker/live job 计数便于泄漏检查。
- 安全边界：所有共享的 pool/job 状态仅位于内部 `bytes` 缓冲，访问由 `std.sync` 互斥锁保护；路径与 payload 在入队前复制、结果在发布终态前写入并仅由 job 所有，取消/释放只在确定终态后回收，避免 fd/缓冲区 use-after-free；worker 内每个打开的文件在成功与所有错误路径都成对 close，结果/读取超限先关闭再释放；`std.async` 的 loop、fd、timer 句柄不暴露给回调，异步 API 不改变现有同步函数语义。
- 架构说明（为何对事件循环线程安全，以及 io_uring 如何替换）：提交、轮询与状态查询只在调用线程做短临界区状态操作（入队/检查/派发/回收已完成线程），不执行 `open`/`read`/`write`/`flush`/`close`/`lstat` 等可能阻塞的 syscall；文件操作全部在 `std.thread` worker 上执行，互斥锁不在 syscall 期间持有；完成结果经互斥锁发布后由 `async_job_poll` 非阻塞读取；`async_job_wait` 才会阻塞调用线程。解释器沿用 `thread.spawn` 同步执行 worker 的确定性模型：提交只入队（因此取消未开始 job 在双后端都确定），首次 poll/wait 才驱动 worker 完成。后续 Linux `io_uring` provider 可复用同一 job 状态机/队列/API 与错误码：`async_submit_priv` 改由 `std.os` 的 `io_uring_init`/`io_uring_prep_read`/`io_uring_prep_write`/`io_uring_prep_close`/`io_uring_prep_statx`（或等价原语）向环提交带 runtime 拥有缓冲与 pin 生命周期的 SQE，`async_job_poll` 通过 `io_uring_submit`/`io_uring_peek`/`io_uring_result` 消费 CQE 并映射 `res`/负 errno 到 job 终态，取消未开始 job 直接不提交或移除 SQE，shutdown 排空 CQ 并销毁环；loop 线程仍只做非阻塞完成交接，provider 由 `ANLANG_FS_ASYNC_BACKEND=threadpool|io_uring` 选择，未知或不可用 provider 显式失败不回退。
- 验收测试：`make fs-async-test`（`tests/fs_async_smoke.py`）在解释器与原生双后端覆盖临时目录读写、并发读写、有界队列/队列满 `-EAGAIN`、取消未开始/释放队列容量、ENOENT/EACCES/EISDIR/EINVAL/ENAMETOOLONG/EFBIG、伪造/陈旧/跨 pool 句柄拒绝、>1 MiB 二进制文件 SHA-256 往返、重复任务 fd 与 worker 无泄漏（`/proc/self/fd`、`active_workers=0`、`live_jobs=0`）、provider 选择显式失败以及 ASan/LSan。

### `std.fs` 随机访问、持久化、权限、文件锁与原子替换（Issue #13）

本组 API 是 `std.os` 原始 fd 原语的纯 AnLang 安全封装（`effects io`，部分分配路径为 `io alloc`），返回或接受**原始 OS fd**（`std.os.file_open_read/write/append/rw/exclusive/dir`、`fd_close`、`read/write`、`seek`、`pread/pwrite` 等）；它们与上文返回 `FILE*` 的 `open_read/open_write/open_append/open_read_write` 及 `read/write/flush/close` 是两套独立句柄体系，不能交叉传递。所有路径参数先经 `path_error` 校验（空串/NUL 为 `EINVAL`，>4096 字节为 `ENAMETOOLONG`），结果型 API 沿用 `i64_result`/`string_result`/`bool_result`（`ok(value)` / `err(errno)`）；错误码以 POSIX errno 表示，可用 `error_name` 或 `last_error` 读取。Linux 为真实系统调用实现；Windows 对文件打开/定位读写/截断/同步与 `flock` 尽力以 Win32 句柄表/`OVERLAPPED`/`LockFileEx` 实现，`fchmod`/`chown`/`fchown` 及 POSIX `fcntl` 记录锁返回 `ENOSYS`。

- 原始 fd 打开与基础读写：
  - `open_rw(path) -> i64` / `open_rw_result(path)`：`O_RDWR | O_CREAT`（模式 0644，不截断，`O_CLOEXEC`）打开文件，返回 fd 或 `-1`/errno；
  - `open_exclusive(path, mode) -> i64` / `open_exclusive_result(path, mode)`：`O_CREAT | O_EXCL` 独占新建（模式 `mode & 07777`），已存在为 `EEXIST`；
  - `open_dir(path) -> i64` / `open_dir_result(path)`：`O_RDONLY | O_DIRECTORY | O_CLOEXEC` 打开目录用于目录同步，非目录为 `ENOTDIR`；
  - `open_append_raw(path) -> i64`：`O_WRONLY | O_CREAT | O_APPEND`（模式 0644，`O_CLOEXEC`）打开原始追加 fd；
  - `close_fd(fd) -> bool`、`read_fd(fd, max_len) -> string`、`write_fd(fd, data) -> i64`、`append_fd(fd, data) -> i64`（写入 `O_APPEND` 打开的 fd 时每次写入原子追加）。
- 随机访问（不改变文件偏移）：
  - `pread(fd, offset, max_len) -> string` / `pread_result(fd, offset, max_len) -> string_result`：`pread(2)` 至多 `min(max_len, 16 MiB)` 字节；偏移/长度非法返回空串并保留 `EINVAL`，EOF 与错误由 `pread_result` 区分（EOF 为 `ok("")`，错误为 `err(errno)`，内部先将 errno 置 0）；
  - `pwrite(fd, offset, data) -> i64` / `pwrite_result(fd, offset, data) -> i64_result`：循环 `pwrite(2)` 写完所有字节，遇到 `EINTR` 重试；负偏移为 `EINVAL`，空串写入返回 `0`；不移动共享文件偏移；允许越过 EOF 创建稀疏零洞。
- 截断与持久化：
  - `truncate(path, length) -> bool` / `truncate_result`、`ftruncate(fd, length) -> bool` / `ftruncate_result`：缩短或零扩展文件，负长度为 `EINVAL`；
  - `fsync(fd) -> bool` / `fsync_result`、`fdatasync(fd) -> bool` / `fdatasync_result`：把文件/元数据刷到稳定存储，失败保留 errno（如无效 fd 为 `EBADF`）；
  - `sync_dir(path) -> bool` / `sync_dir_result(path)`：`open_dir` 后对目录 fd 执行 `fsync` 并关闭，用于持久化创建/重命名/删除目录项；
  - `realpath_result`/`canonical_result`（已有）继续提供规范化绝对路径与 `ENOENT`/`ELOOP`/`EINVAL` 错误语义。
- 权限与属主：
  - `chmod(path, mode) -> bool` / `chmod_result(path, mode) -> bool_result`（已有路径权限封装）；
  - `fchmod(fd, mode) -> bool` / `fchmod_result(fd, mode) -> bool_result`：对 raw fd 调用 `fchmod(2)`；
  - `chown(path, uid, gid) -> bool` / `chown_result`、`fchown(fd, uid, gid) -> bool` / `fchown_result`：`uid`/`gid` 为 `-1` 表示不修改对应字段，小于 `-1` 返回 `EINVAL`，非 root 修改他人属主返回 `EPERM`。
- 文件锁：
  - BSD `flock(2)`：`flock(fd, op) -> bool` / `flock_result(fd, op)`、`flock_shared(fd, nonblock)`、`flock_exclusive(fd, nonblock)`、`flock_unlock(fd)`；`op` 位由 `std.os` 常量函数提供（Linux 值：`flock_sh()=1`、`flock_ex()=2`、`flock_nb()=4`、`flock_un()=8`，可用 `bor` 组合；非法 op 位返回 `EINVAL`）。锁关联 open file description，同一文件独立的两个 open fd 互相冲突，非阻塞冲突为 `EAGAIN`/`EWOULDBLOCK`；
  - POSIX 记录锁 `fcntl(F_GETLK/F_SETLK/F_SETLKW)`：`fcntl_lock(fd, cmd, kind, start, length) -> i64`（`whence` 固定 `SEEK_SET=0`）、`fcntl_lock_result(...) -> i64_result`、`lock_shared(fd, start, length, nonblock) -> bool`、`lock_exclusive(fd, start, length, nonblock) -> bool`、`lock_unlock(fd, start, length) -> bool`、`lock_query(fd, kind, start, length) -> i64`；常量函数 `f_getlk()=5`、`f_setlk()=6`、`f_setlkw()=7`、`f_rdlck()=0`、`f_wrclk()=1`、`f_unlck()=2`，`length=0` 表示到 EOF。`fcntl_lock`/`lock_query` 成功返回 `0`，失败返回 `-1` 并保留 errno；`F_GETLK` 查询返回 `0=无冲突`、`1=读锁冲突`、`2=写锁冲突`（不修改自身锁），POSIX 锁按进程归属，同进程内不同 fd 不互斥，跨进程/不同进程的 fd 冲突返回 `EAGAIN`/`EACCES`。
- 原子替换（可验证的崩溃一致性序列）：
  - `atomic_write(path, content) -> bool` / `atomic_write_result(path, content) -> bool_result`：在目标同目录以 `open_exclusive` 独占新建唯一临时文件 `.anl-tmp-<16 hex>`（最多 128 次冲突重试；已有目标保留其权限低 12 位，否则 0644），写入全部内容 → `fsync` 临时文件 → `close_fd` → `rename` 原子覆盖目标（`os.rename` 同目录 rename 原子）→ `open_dir` + `fsync` 父目录持久化目录项；任一步失败返回 errno 并尽最大努力清理临时文件，在 `rename` 前目标旧内容保持不变；目标为目录（`EISDIR`）、父目录不存在（`ENOENT`）、无权创建临时文件（`EACCES`，只读目录）时均显式失败且不留下临时文件。`atomic_write` 在目录 fsync 失败时返回 false（此时 rename 已完成，调用者可据此告警）；真实掉电/文件系统日志重放不在测试内模拟，可验证部分为 temp→fsync→rename→dir-fsync 顺序、失败清理、旧内容保留与并发写入原子性。
- 验收测试：`make fs-locking-test`（`tests/fs_locking_smoke.py`）在解释器与原生双后端覆盖常量/边界、`pread`/`pwrite` 偏移不变与稀疏洞、负偏移/坏 fd/空读写/EOF 区分、`truncate`/`ftruncate` 扩缩、`fsync`/`fdatasync`/`sync_dir`/`open_dir` 错误路径、`append_fd`/`append_file`、`chmod`/`fchmod`/`chown`/`fchown`（含非 root `EPERM`/只读目录 `EACCES`）、`flock` 共享/排他/升级/非阻塞冲突与非法 op、POSIX 记录锁查询/加解锁/参数错误、跨进程 `flock` 与 `fcntl` 冲突（Python 父进程持锁，子进程解释器/原生均返回冲突与 errno）、`realpath` 符号链接规范化、`atomic_write` 失败清理/权限保留/目录目标拒绝，以及 4 线程并发 `pwrite`、`O_APPEND` 追加与并发 `atomic_write`（最终内容完整且无临时文件残留），并检查 ASan/LSan。

## `std.regex`

基于 POSIX 扩展正则（`regex.h`）的安全封装，不暴露 `regex_t` 指针；失败通过 errno 与结果枚举显式表达，provider 选择 fail-closed（`ANLANG_REGEX_BACKEND` 默认 `posix`；保留/未实现的 `pcre2`/`native` 返回 `ENOSYS`，未知名字返回 `EINVAL`，不回退；Windows 上 `posix` 返回 `ENOSYS`；能力矩阵见 `docs/BACKENDS.md` 与 `docs/CONFORMANCE.md`）：

- 类型 `regex_compile_result`：`ok` 携带 `handle i64`，`err` 携带 `code i64`（errno：非法模式/未知 provider 为 `EINVAL`，平台/provider 不可用为 `ENOSYS`，分配失败为 `ENOMEM`，其他错误兜底 `EIO`）；
- 类型 `regex_match_result`：`found` 携带字节偏移 `start u64`/`end u64`（半开区间），`no_match` 表示无匹配，`err` 携带 `code i64`（无效/伪造句柄 `EBADF`、非法参数 `EINVAL`、平台/provider 不可用 `ENOSYS`、分配失败 `ENOMEM`、其他运行时错误 `EIO` 等）；
- `compile(pattern) -> i64`：编译正则并返回不透明句柄，非法模式/不可用 provider 返回 `0` 并设置 errno；
- `compile_result(pattern) -> regex_compile_result`：返回 `ok(handle)` 或 `err(code)`（`effects alloc io`）；
- `match(h, text) -> bool`：判断文本是否匹配；匹配与不匹配均返回 `bool`（不匹配 errno 为 0），无效/伪造句柄 `EBADF`、非法参数 `EINVAL`、provider 不可用 `ENOSYS`、分配失败 `ENOMEM` 或其他运行时错误 `EIO` 返回 `false` 并设置 errno；
- `match_span(h, text) -> regex_match_result`：返回首个匹配的字节起止区间、`no_match` 或 `err(code)`（`effects alloc io`）；
- `matches(pattern, text) -> bool`：一次性编译/匹配/释放；不匹配返回 `false` 且 errno 为 0，编译或匹配错误返回 `false` 并保留 errno；
- `matches_span(pattern, text) -> regex_match_result`：一次性编译/匹配/释放并返回区间结果，编译失败返回 `err(compile errno)`（`effects alloc io`）；
- `free(h)`：释放句柄；无效/已释放/伪造句柄为安全无操作。

## `std.zlib`

基于系统 zlib 的安全封装，带显式输出上限，避免解压炸弹；失败通过 errno 与结果枚举显式表达，provider 选择 fail-closed（`ANLANG_ZLIB_BACKEND` 默认 `zlib`；保留/未实现的 `miniz` 返回 `ENOSYS`，未知名字返回 `EINVAL`，不回退；能力矩阵见 `docs/BACKENDS.md` 与 `docs/CONFORMANCE.md`）。legacy 字符串 API 失败仍返回 fallback/空串，同时设置 errno（非法参数/损坏压缩流 `EINVAL`、超过 `max_out` 为 `EFBIG`、分配失败 `ENOMEM`、provider 不可用 `ENOSYS`/`EINVAL`、其他运行时错误 `EIO`），成功时 errno 为 0。空输出与失败区分：有效压缩流解压为 0 字节时 `*_result` 返回 `ok("")`、errno 为 0，legacy 返回空串；损坏流/非法参数（含长度为 0 的压缩输入）返回 `EINVAL`，超过 `max_out` 返回 `EFBIG`；legacy `decompress`/`gzip_decompress` 在合法空输出与失败时都返回空串，需结合 errno 或改用结果 API，`decompress_or`/`gzip_decompress_or` 仅在失败时返回 fallback（合法空输出返回 `""`）：

- 类型 `zlib_result`：`ok` 携带 `value string`，`err` 携带 `code i64`；
- `compress(data, level) -> string`：zlib 压缩（level `-1` 使用默认压缩级别，大于 9 夹取为 9）；失败返回空串；
- `compress_or(data, level, fallback) -> string`：失败返回 fallback；
- `compress_result(data, level) -> zlib_result`：返回 `ok(bytes)` 或 `err(errno)`（`effects alloc io`）；
- `decompress(data, max_out) -> string`：解压并在超过 `max_out` 时失败，返回空串；
- `decompress_or(data, max_out, fallback) -> string`：失败/超限返回 fallback；
- `decompress_result(data, max_out) -> zlib_result`：返回 `ok(bytes)`（合法空输出与失败通过枚举区分）或 `err(EINVAL/EFBIG/ENOSYS/ENOMEM/EIO/...)`（`effects alloc io`）；
- `gzip_compress(data, level)` / `_or` / `gzip_compress_result(data, level)`、`gzip_decompress(data, max_out)` / `_or` / `gzip_decompress_result(data, max_out)`：gzip 格式压缩/解压，同样带 max_out 上限、fallback 与结果枚举。

## `std.crypto`

基于 OpenSSL 运行库（dlopen 加载 `libcrypto.so`，无编译期头文件依赖）与 vendored mbedTLS 双后端的安全封装；除纯 AnLang PEM 与 `ct_equal`/`zeroize_bytes` 外均通过 C 运行时在所选 provider 执行，不向 AnLang 暴露任何原始指针：

- 摘要/HMAC：`sha256_hex(data)` / `_or`、`sha384_hex(data)` / `_or`、`sha512_hex(data)` / `_or`、`hmac_sha256_hex(key, message)` / `_or`、`hmac_sha512_hex(key, message)` / `_or`，输出小写十六进制；
- 遗留 SHA-1（**仅用于旧协议兼容，禁止用于新签名、完整性保护或口令派生；SHA-1/HMAC-SHA1 不具备现代抗碰撞强度**）：`sha1_hex(data)` / `_or`（40 位小写 hex）、`hmac_sha1_hex(key, message)` / `_or`；
- AEAD（认证加密；输出均为 ciphertext||16 字节 tag，解密必须校验 tag，失败返回 fallback/空串且不暴露明文；仅支持完整 16 字节 tag，不支持截断 tag）：
  - `aes128_gcm_encrypt(key, nonce, data, aad)` / `aes128_gcm_decrypt` 及 `_or`：AES-128-GCM，要求 16 字节 key、12 字节 nonce；
  - `aes192_gcm_encrypt` / `aes192_gcm_decrypt` 及 `_or`：AES-192-GCM，要求 24 字节 key、12 字节 nonce；
  - `aes256_gcm_encrypt` / `aes256_gcm_decrypt` 及 `_or`：AES-256-GCM，要求 32 字节 key、12 字节 nonce；
  - `chacha20_poly1305_encrypt(key, nonce, data, aad)` / `chacha20_poly1305_decrypt` 及 `_or`：RFC 8439 ChaCha20-Poly1305，要求 32 字节 key、12 字节 nonce；
  - **误用警告**：同一 `(key, nonce)` 组合绝不能重复使用，否则泄露明文并破坏真实性；nonce 应由计数或 CSPRNG 生成并唯一管理；本模块不提供裸 AES-CBC/CTR/ECB 等无认证分组模式，避免调用方遗漏 MAC（需要多块加密时请使用上述 AEAD）；错误 key/nonce 长度、短缓冲（密文不足 16 字节 tag）、篡改密文/tag/AAD 均显式返回 fallback/空串；
- 密钥派生：`pbkdf2_sha256_hex(password, salt, iterations, out_len)` / `_or`（PBKDF2-HMAC-SHA256，iterations 1..10,000,000，out_len 1..64 字节，hex 输出）；`hkdf_sha256(ikm, salt, info, out_len)` / `_or`、`hkdf_sha512(ikm, salt, info, out_len)` / `_or`：RFC 5869 Extract+Expand，返回 `out_len` 字节原始 OKM（SHA-256: 1..8160 字节；SHA-512: 1..16320 字节；salt/info 可为空；ikm/salt/info 每字段上限 1 MiB；HKDF 不是口令哈希，口令应使用 PBKDF2 等慢 KDF）；
- `random_bytes(len) -> string`：CSPRNG 随机字节，单次请求上限 16 MiB；超限/失败返回空串；`random_bytes_or(len, fallback)` 失败返回 fallback；
- `ct_equal(a, b) -> bool`：等长字符串常量时间比较；长度不等立即返回 `false`（长度本身不视为秘密），用于 tag/摘要/公钥 pin 等比较；
- `zeroize_bytes(h i64) -> bool`：对存活可变的 `bytes` 句柄当前长度及完整容量执行 volatile 写 0（长度不变；无效/已释放句柄返回 `false`）；AnLang 字符串不可变且可能共享/复制，无法安全原地擦除，长期密钥应保存在 `bytes` 缓冲中并用本函数清零，避免复制到字符串；
- 非对称签名与密钥交换（密钥句柄为不透明 `i64`；私钥材料只保存在运行时句柄中，不导出为 AnLang 字符串，`free` 时易失清零；句柄经线程局部存活表校验，伪造、过期、重复释放与类型不匹配的句柄均安全拒绝）：
  - Ed25519（RFC 8032，确定性签名，64 字节签名）：`ed25519_keygen() -> i64`（CSPRNG 生成种子）、`ed25519_key_from_seed(seed) -> i64`（32 字节种子，长度错误返回 0）、`ed25519_public_key(h)` / `_or`（32 字节公钥）、`ed25519_sign(h, message)` / `_or`（64 字节签名，消息可为空）、`ed25519_verify(public_key, message, signature) -> bool`（公钥 32 字节、签名 64 字节；篡改消息/签名/公钥、非规范公钥编码、错误长度或运行时失败返回 `false`）、`ed25519_free(h)`；
  - X25519（RFC 7748，32 字节共享密钥）：`x25519_keygen() -> i64`、`x25519_key_from_secret(secret) -> i64`（32 字节标量，使用时按 RFC 7748 clamp）、`x25519_public_key(h)` / `_or`、`x25519_shared_secret(h, peer_public)` / `_or`（peer 必须为 32 字节；拒绝全零/低阶点产生的全零共享密钥，返回 fallback/空串）、`x25519_free(h)`；
  - 签名与共享密钥以不可变字符串返回原始字节（与既有 HKDF 等原始字节 API 一致）；共享密钥需长期保存时应立即复制到可变 `bytes` 并使用 `zeroize_bytes` 清零，避免留在字符串中；密钥句柄表为线程局部，不跨线程共享；
- `pem_encode(data, label) -> string`：纯 AnLang 生成 PEM 块（64 列 base64、LF 换行与结尾换行）；空数据或非法标签（空、含 CR/LF/非可见 ASCII/连字符）返回空串；
- `pem_decode_or(pem, label, fallback) -> string`：按标签查找 `-----BEGIN/END <label>-----` 块，解码时忽略 CR/LF；标签不匹配、缺少起止标记、非法 base64 或结果为空时返回 fallback；
- 错误语义：`*_or` 返回调用方提供的 fallback；非 `_or` 变体与既有 `std.crypto` 契约保持一致，失败返回空串（`bool` 返回 `false`），不提供 abort/panic 变体；
- 后端与安全说明：`ANLANG_CRYPTO_BACKEND=openssl|mbedtls` 或 `.anlode/backends.conf` 切换；`openssl` 通过 dlopen 调用系统 `libcrypto`（缺少特定算法符号时显式 fallback；Ed25519/X25519 走 `EVP_PKEY` raw key API），`mbedtls` 使用 vendored mbedTLS 2.28.8 子集（摘要/HMAC/random/PBKDF2/AES-GCM/ChaCha20-Poly1305/constant-time，配置仅启用所需模块），其中 Ed25519/X25519 因 mbedTLS 2.28.8 未实现 Ed25519，使用 bundled `runtime/anl_curve25519.c`（RFC 8032 Ed25519 与 RFC 7748 X25519，固定循环选择与常数时间标量路径，Ed25519 哈希复用 vendored mbedTLS SHA-512）；两后端执行相同算法与错误路径。**FIPS 与非目标**：不声明 FIPS 140 合规或认证（OpenSSL 可继承系统 FIPS provider 策略，但本封装不做合规自检）；不保证抗侧信道/微架构攻击（依赖底层库实现，`ct_equal` 仅保证等长字节比较不提前返回，清零不覆盖运行时副本、栈、OS 交换、核心转储或第三方库内部缓冲）；不提供裸分组/流密码模式、ECDSA/SHA-1 legacy 签名（SHA-1 哈希/HMAC 仅以已明确标注的遗留兼容接口保留）、RSA、X.509 封装/证书签名（见 `std.tls`）、私钥导入导出、跨线程密钥句柄、硬件密钥或口令强度策略。测试（`make crypto-safe-test`、`make crypto-sign-test`）使用 NIST/RFC 标准向量、篡改/短缓冲/错误长度/低阶点/伪造句柄负例与双后端解释器+原生执行，不等同于生产安全审计。

## `std.backend`

统一的后端选择 API。配置来源优先级：环境变量 > `.anlode/backends.conf` > 默认值：

- `selected(provider) -> string`：json / crypto / regex / zlib / tls / map / set / vec / net / async / coro；
- `is(provider, name) -> bool`。

环境变量：`ANLANG_JSON_BACKEND`、`ANLANG_CRYPTO_BACKEND`、`ANLANG_REGEX_BACKEND`、
`ANLANG_ZLIB_BACKEND`、`ANLANG_TLS_BACKEND`、`ANLANG_MAP_BACKEND`、
`ANLANG_SET_BACKEND`、`ANLANG_VEC_BACKEND`、`ANLANG_NET_BACKEND`、
`ANLANG_ASYNC_BACKEND`、`ANLANG_CORO_BACKEND`；也可用 `ANLANG_BACKENDS_FILE` 指定配置文件。
所有 provider 键遵循显式失败契约：未知名字返回 `EINVAL`，已知但未实现/平台不支持返回 `ENOSYS`，禁止静默回退（`std.regex` 的 `pcre2`/`native` 与 `std.zlib` 的 `miniz` 为保留未实现名字）；`std.tls` 选择保留名 `mbedtls` 或未知名字的 fail-closed 语义见下文 `std.tls`；完整 provider × 能力矩阵（已验证子集、明确拒绝项、post-1.0）见 [OS_BACKENDS.md](https://github.com/Antruly/AnLangCode/blob/main/docs/OS_BACKENDS.md) 与 [CONFORMANCE.md](https://github.com/Antruly/AnLangCode/blob/main/docs/CONFORMANCE.md)。

示例：`json` provider 现为纯 AnLang 实现（`native`，默认）；早期 `yyjson` 后端已移除，`ANLANG_JSON_BACKEND` 仍保留用于 provider 选择接口。容器类后端默认 `native`（当前 std.map/std.set/std.vec），未来可通过相同配置替换为社区/第三方实现，同时保持上层 API 与安全语义不变。

provider 一致性与安全门禁：`make provider-conformance-test` 运行可替换 async/net/OS provider 矩阵（epoll 与 Linux io_uring（若内核可用，否则显式 SKIP）及阻塞回退、句柄生命周期、水平触发就绪语义、EAGAIN/短 IO/部分写、超时、多 loop、跨线程唤醒、provider 选择/回退）、安全负例与固定种子解释器/原生/provider 差分，以及带显式宽松阈值的微基准 sanity 测试；完整矩阵、已知缺口与安全说明见 [CONFORMANCE.md](https://github.com/Antruly/AnLangCode/blob/main/docs/CONFORMANCE.md)。

## `std.net`

基于 POSIX sockets 的安全 TCP/UDP 与 Unix domain socket（stream/dgram）封装，不向普通调用方暴露 fd（仅提供 provider 适配所需的受校验 `fd(h)` 能力），所有阻塞操作支持超时，接收有 1 MiB 上限。TCP 传输按 provider 选择路径：`ANLANG_NET_BACKEND=anio` 或 `ANLANG_ASYNC_BACKEND=anio`（或配置文件 `net=anio`/`async=anio`）启用 anio provider，此时 `tcp_connect`/`tcp_listen`/`tcp_accept`/`send`/`recv_or`/`wait_read`/`wait_write`/`local_port` 委托给随库 vendored 的 `std.anio_tcp` 与 `std.anio_op_tcp`（connect/accept/send/recv 使用稳定 op token、相对 deadline 与 pending op 取消，deadline 到期映射 `err_timeout() == 110`（即 `ETIMEDOUT`），操作错误码写回当前线程 `errno`；`timeout_ms == 0` 的 `tcp_accept` 非阻塞轮询未就绪时取消 pending op 且不追加完成记录）；`tcp_connect`/`tcp_listen` 先解析主机（IPv4 直连，空监听地址按 `0.0.0.0`，主机名经 `resolve` 取首选 IPv4），anio TCP 路径为 IPv4 非阻塞 fd，创建/接受的 fd 经 `net.wrap_fd` 包装为 `std.net` 句柄以保持线程局部存活表、`fd(h)`/`close(h)` 与错误哨兵语义一致。默认 `ANLANG_NET_BACKEND=posix` 且 `async` provider 为 `epoll`/`io_uring` 时保留 C runtime 同步阻塞 + poll 回退路径；未知 `net` 或 `async` provider 对 TCP 操作显式返回失败哨兵并把 `errno` 设为 `EINVAL`（保留 `async` provider `kqueue`/`iocp` 返回 `ENOSYS`），不静默回退到 `posix`/`epoll`；UDP 与 Unix domain socket 路径仍使用 C runtime 阻塞实现。句柄使用线程局部存活表校验（伪造/陈旧/关闭句柄在解引用前拒绝），句柄不跨线程共享：

- `tcp_connect(host, port, timeout_ms) -> i64`：连接成功返回句柄，失败返回 `0`；
- `tcp_listen(host, port, backlog) -> i64`：监听成功返回句柄，失败返回 `0`；
- `tcp_accept(listener, timeout_ms) -> i64`：带超时接受连接，失败/超时返回 `0`；
- `udp_connect(host, port) -> i64`：连接型 UDP 句柄，可复用 send/recv/wait_read/close；
- `udp_bind(host, port) -> i64`、`udp_recvfrom_or(h, max_len, timeout, fallback)`（记住发送方）、`udp_send_last(h, data, timeout)`：UDP 服务端安全封装；
- `unix_listen(path, backlog) -> i64`：在文件系统路径上绑定并监听 Unix domain stream socket（`AF_UNIX`/`SOCK_STREAM`，`backlog` 夹取同 TCP），成功返回句柄，失败返回 `0` 并保留 `errno`；路径须容纳于 `sun_path`（Linux 为 107 字节文本加 NUL，超长返回 `0` 且 `errno=ENAMETOOLONG`；空路径或内嵌 NUL 返回 `0` 且 `errno=EINVAL`），路径已存在返回 `0` 且 `errno=EADDRINUSE`（不自动删除已有文件/旧 socket），权限不足/父目录缺失分别保留 `EACCES`/`ENOENT`；`unix_close` 会清理本句柄绑定创建的 socket 文件（按 `lstat` 设备/inode 校验，不删除被替换的其他文件）；
- `unix_connect(path, timeout_ms) -> i64`：连接 Unix domain stream socket 路径，成功返回句柄，失败返回 `0` 并保留 `errno`（路径校验与错误同上；超时返回 `0` 且 `errno=ETIMEDOUT`）；
- `unix_accept(listener, timeout_ms) -> i64`：接受连接（`timeout_ms < 0` 阻塞、`0` 非阻塞轮询、`>0` 最多等待毫秒），失败/超时返回 `0`，伪造/已关闭句柄 `errno=EBADF`，超时 `errno=ETIMEDOUT`；
- `unix_send(h, data, timeout_ms) -> i64`：在 Unix stream 或已连接 dgram 句柄上发送全部字节（超时语义同 `send`），返回发送字节数，失败返回 `-1`；
- `unix_recv_or(h, max_len, timeout_ms, fallback) -> string` / `unix_recv(h, max_len, timeout_ms) -> string`：在 Unix 句柄上接收最多 `max_len` 字节（上限 1 MiB，超出直接返回 fallback / 空串；EOF 返回空串，超时/错误返回 fallback / 空串）；
- `unix_close(h)`：安全关闭 Unix 句柄；绑定型监听/dgram 句柄会清理其拥有的 socket 路径；重复关闭/伪造/已关闭句柄为安全空操作；
- `unix_dgram_bind(path) -> i64`：绑定 Unix domain datagram socket（`AF_UNIX`/`SOCK_DGRAM`）到文件系统路径，路径长度/空路径/已存在/权限错误语义同 `unix_listen`，关闭时清理 socket 路径；
- `unix_dgram_connect(path) -> i64`：创建已连接 Unix domain datagram 句柄，失败返回 `0` 并保留 `errno`；
- `unix_dgram_send_to(h, path, data, timeout_ms) -> i64`：从 dgram 句柄向显式文件系统路径发送数据报（路径校验同上），返回发送字节数，失败返回 `-1`；
- `unix_dgram_recvfrom_or(h, max_len, timeout_ms, fallback) -> string` / `unix_dgram_recvfrom(h, max_len, timeout_ms) -> string`：接收 Unix datagram 并记住发送方路径（供 `unix_dgram_send_last` 回复），超时/错误返回 fallback / 空串；
- `unix_dgram_send_last(h, data, timeout_ms) -> i64`：向最近收到的 Unix datagram 发送方回复，失败返回 `-1`；
- 通用句柄能力复用：`wait_read`/`wait_write`/`fd`/`local_port` 对 Unix 句柄同样有效（`local_port` 对 `AF_UNIX` 返回 `-1`）；Unix 句柄与 TCP/UDP 句柄共享线程局部存活表校验与超时/阻塞语义，非阻塞轮询、阻塞等待与超时行为一致；Windows 构建中 Unix socket 入口为返回失败并把 `errno` 设为 `ENOSYS` 的桩；
- `resolve(host) -> string` / `resolve_or(host, fallback)`：DNS 解析为首选 IPv4/IPv6 地址字符串；
- `local_port(h) -> i64`：本端端口，失败返回 `-1`；
- `send(h, data, timeout_ms) -> i64`：返回发送字节数，失败返回 `-1`；
- `recv_or(h, max_len, timeout_ms, fallback) -> string`：`max_len` 上限 1 MiB；EOF 返回空串，错误返回 fallback；
- `recv(h, max_len, timeout_ms) -> string`：同上，错误返回空串；
- `wait_read(h, timeout_ms) -> bool`、`wait_write(h, timeout_ms) -> bool`：poll 可读/可写，用于非阻塞事件循环；
- `close(h)`：安全关闭句柄，runtime 带 magic 校验防止重复关闭；
- `fd(h) -> i64`：返回存活 socket 句柄的底层 OS 描述符（供 `std.async` 的 `anio` provider 经 `std.anio.add_fd`/`remove_fd` 注册；anio TCP 路径的句柄返回非阻塞 fd）；无效、已关闭或伪造句柄返回 `-1` 且设 `errno=EBADF`；不转移句柄所有权，不提供直接关闭或绕过 `std.net` 的读写语义；
- `ipv4_is_valid(s) -> bool`：严格校验点分十进制 IPv4（4 段、无前导零、每段 0..255）；
- `ipv4_parse_or(s, fallback) -> u32`：严格解析 IPv4 为 32 位无符号整数（`a.b.c.d -> (a<<24)|(b<<16)|(c<<8)|d`），非法返回 fallback；
- `ipv4_format(addr) -> string`：将 32 位整数格式化为点分十进制 IPv4（无前导零）；
- `cidr_v4_network_or(cidr, fallback) -> string`：严格解析 `ip/prefix`（prefix 0..32、无前导零），返回主机位清零后的 `a.b.c.d/prefix`，非法返回 fallback；
- `cidr_v4_contains_or(cidr, ip, fallback) -> bool`：按掩码判断 IPv4 是否属于 CIDR，cidr 或 ip 非法返回 fallback；
- `cidr_v4_broadcast_or(cidr, fallback) -> string`：严格解析 `ip/prefix`（prefix 0..32、无前导零），返回该 CIDR 块的广播地址（主机位全 1，点分十进制无前导零；`/32` 返回原地址、`/0` 返回 `255.255.255.255`），非法返回 fallback；
- `cidr_v4_size_or(cidr, fallback) -> u64`：严格解析 `ip/prefix`，返回该 CIDR 块的地址总数 `2^(32-prefix)`（`/0` 为 `4294967296`、`/32` 为 `1`），非法返回 fallback；
- `ipv6_is_valid(s) -> bool`：严格校验纯十六进制组写法的 IPv6 文本（2..39 字符，0 或 1 个 `::`，无内嵌点分十进制/zone id/方括号/空白，无 `::` 时 8 组、有 `::` 时两侧组数和 ≤ 7）；
- `ipv6_canonical_or(s, fallback) -> string`：合法时返回 RFC 5952 规范短文本（小写、去前导零、压缩最长连续零组且平局取最左，mapped 地址仍用十六进制组而非点分十进制），非法返回 fallback。
- `cidr_v6_network_or(cidr, fallback) -> string`：严格解析 IPv6 CIDR `ip/prefix`（prefix 0..128、无前导零、ipv6 仅接受纯十六进制组写法），返回主机位清零后的 RFC 5952 规范文本 `<canonical>/<prefix>`，非法返回 fallback；
- `cidr_v6_contains_or(cidr, ip, fallback) -> bool`：按掩码判断 IPv6 地址是否属于 CIDR 块（cidr 或 ip 任一非法返回 fallback）；
- `cidr_v4_overlap_or(a, b, fallback) -> bool`：严格解析两个 IPv4 CIDR `ip/prefix`，返回两个地址块是否有交集（存在同时属于两块的 IPv4）；任一输入非法（与 `cidr_v4_contains_or` 同口径）返回 fallback；
- `cidr_v6_overlap_or(a, b, fallback) -> bool`：严格解析两个 IPv6 CIDR `ip/prefix`（仅接受纯十六进制组写法），返回两个地址块是否有交集；任一输入非法（与 `cidr_v6_contains_or` 同口径）返回 fallback；
- `cidr_v6_broadcast_or(cidr, fallback) -> string`：严格解析 IPv6 CIDR，返回该块最后一个地址（主机位全 1，RFC 5952 规范文本、不带 `/prefix`；`/128` 返回原地址、`/0` 返回 `ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff`），非法返回 fallback；
- `mac_is_valid(s string) -> bool`：严格校验 MAC-48 文本（17 字节，6 组 2 位十六进制数字，组间分隔符全部为 `:` 或全部为 `-`，不可混用，不允许空白/换行/点分格式），合法返回 true；
- `mac_canonical_or(s string, fallback string) -> string`：合法 MAC-48 返回小写冒号分隔规范文本 `xx:xx:xx:xx:xx:xx`，非法返回 fallback；
- `mac_to_u64_or(s string, fallback u64) -> u64`：严格校验 MAC-48 文本（与 `mac_is_valid` 同口径）并按字节大端转为 48 位整数（`xx:xx:xx:xx:xx:xx` → 低 48 位，最高字节在 bit 47..40），非法返回 fallback；
- `mac_from_u64(v u64) -> string`：取 `v` 低 48 位格式化为小写冒号分隔 MAC-48 文本（每字节 2 位零填充十六进制，高位被忽略）；
- `ipv4_ptr_name_or(s string, fallback string) -> string`：严格校验 IPv4 文本并返回其反向 DNS 查询名（四段逆序 + `.in-addr.arpa`，如 `192.0.2.1` → `1.2.0.192.in-addr.arpa`），非法返回 fallback；
- `ipv6_ptr_name_or(s string, fallback string) -> string`：严格校验 IPv6 文本并返回其反向 DNS 查询名（展开为 32 位小写十六进制半字节逆序点分 + `.ip6.arpa`），非法返回 fallback；
- `hostname_is_valid(s string) -> bool`：按 RFC 1035/1123 语法校验 ASCII 主机名（允许单个结尾点；去掉结尾点后总长 1..253；每个 label 1..63 字节，仅字母/数字/连字符，首尾不得为连字符；空 label、下划线、非 ASCII 均非法）；
- `hostname_canonical_or(s string, fallback string) -> string`：校验主机名并返回 ASCII 小写、去掉结尾单个点的规范名；非法返回 `fallback`；

后端 provider 键为 `net`（`ANLANG_NET_BACKEND=posix|anio`）；默认 `posix` 为 C runtime 阻塞 TCP/poll 回退，`anio` 启用 `std.anio_tcp`/`std.anio_op_tcp` 委托传输（也可由 `ANLANG_ASYNC_BACKEND=anio` 激活，环境变量优先于 `backends.conf`）；未知 `net` provider 对 TCP 显式失败（`errno=EINVAL`），未知 `async` provider 同样显式失败（`kqueue`/`iocp` 为 `ENOSYS`），UDP/Unix 路径不受影响（见 [ASYNC_ANIO_MIGRATION.md](https://github.com/Antruly/AnLangCode/blob/main/docs/ASYNC_ANIO_MIGRATION.md) 与 [CONFORMANCE.md](https://github.com/Antruly/AnLangCode/blob/main/docs/CONFORMANCE.md)）。

## `std.async`

平台异步 IO 事件循环安全封装：

- Linux 默认使用原生 **epoll**（`epoll_create1`/`epoll_ctl`/`epoll_wait`），可选 Linux `io_uring` provider；句柄使用每线程有界 64 槽世代表（编码 `(generation << 32) | (slot + 1)`，`0` 无效），伪造、陈旧或已关闭 loop 句柄在解引用前被拒绝（`add`/`remove` 返回 `false`、`wait` 返回 `-1` 且 `errno=EBADF`，重复 `close` 为安全空操作）；公开 API 不直接暴露 fd（`std.net.fd` 与 `std.async.timer_fd` 仅作为受校验的 provider 适配能力）；
- 事件掩码：`1=read`（可读/关闭/错误）、`2=write`（可写）；`add` 仅接受 `1..3`，其余值（含 `0`/`4`/`7`）在两个 provider 上一致返回 `false` 且 `errno=EINVAL`；
- API：
  - `new() -> i64`：创建 loop 句柄，失败返回 0；
  - `add(loop, net_handle, events) -> bool`：注册 `std.net` 句柄；同一存活句柄重复注册在 `epoll`/`io_uring`/`anio` 上一致返回 `false` 且 `errno=EEXIST`（不替换原注册，须先 `remove`）；
  - `remove(loop, net_handle) -> bool`；
  - `wait(loop, timeout_ms) -> i64`：等待就绪事件，返回数量（0 超时/仅由唤醒或停止事件唤醒，-1 错误）；
  - `ready_handle(loop, index) -> i64`、`ready_events(loop, index) -> u32`；
  - `read_event() -> u32`、`write_event() -> u32`；
  - `close(loop)`：幂等关闭 loop 并释放绑定在其上的全部 wake 句柄（旧 wake 句柄立即失效）；
  - `wake_new(loop) -> i64`（`effects io alloc task`）：在当前线程的存活 loop 上创建跨线程唤醒/停止句柄（Linux eventfd，经 epoll 注册或 io_uring poll 挂起），返回正句柄或 0（`errno=EBADF/EMFILE/ENOSYS`）；wake 句柄表为进程级有界 256 槽世代表（编码 `(generation << 32) | (slot + 1)`，`0` 无效，内部互斥锁保护），与线程局部 loop 句柄表分离，因此可经 `(cast wrap u64 ...)` 传给其他线程；
  - `wake(wh) -> bool`、`stop(wh) -> bool`、`stopped(wh) -> bool`、`wake_close(wh) -> bool`（`effects io alloc task`）：可从任意线程调用；`wake` 触发事件使阻塞中的 `wait` 立即返回 0（超时预算仍受 `timeout_ms` 约束），`stop` 幂等设置停止标志并唤醒（重复 `stop` 返回 `true`，停止后 `wait` 立即返回 0，停止后再 `wake` 返回 `true` 且保持 stopped），`stopped` 查询标志，`wake_close` 释放句柄并关闭 eventfd（重复关闭返回 `false`）；句柄为 0、伪造、已关闭、已随 loop 关闭释放或由外部线程误用 loop 句柄返回 0/`false`/`-1` 且 `errno=EBADF`；`anio` provider 未实现该 C runtime 路径，四个包装函数显式返回 `0`/`false` 且 `errno=ENOSYS`（不静默回退，loop/wait/close 原有行为不变）；解释器使用同一 runtime 句柄表并模拟逻辑线程作用域（spawn 的同步工作函数不能使用主线程 loop），跨线程实时唤醒在原生 pthread 模式下验证；
  - `timer_new(delay_ms, interval_ms)`、`timer_read(h)`、`timer_close(h)`：Linux timerfd 定时器，可注册到同一 loop（epoll、`io_uring` 或 `anio`）；
  - `timer_fd(h) -> i64`：存活 timerfd 句柄的底层描述符，失效/伪造句柄返回 `-1` 且设 `errno=EBADF`；仅供 provider 适配层注册 fd 使用，不转移所有权；
- 跨线程唤醒/停止句柄表规则：loop 句柄仍为每线程/每逻辑线程 64 槽世代表（不跨线程共享，foreign-thread 使用返回 `wait=-1`/`wake_new=0` + `EBADF`）；wake 句柄为进程级 256 槽世代表，跨线程合法，绑定到创建时的 loop，loop 关闭时统一摘除并推进世代号使所有副本失效；所有 `wake`/`stop`/`stopped`/`wake_close` 在表锁内完成查找与生命周期操作，`stop` 标志为原子发布；`wake` eventfd 在 `wait` 观察到唤醒事件时排空，已预先触发的 wake 只消费一次，不改变既有 `wait` 返回就绪数量的语义；解释器与原生对正例输出一致，`make async-wakeup-test`（`tests/async_wakeup_smoke.py`，输出 `ASYNC_WAKEUP_OK`）覆盖有界超时、双 stop、stop 后 wake、loop close 释放、foreign-thread、anio ENOSYS、负例诊断与 ASan/LSan；`docs/CONCURRENCY.md` 记录完整句柄与并发契约；
- provider 键为 `async`：Linux 默认 `epoll`；可选 `ANLANG_ASYNC_BACKEND=io_uring` 使用 Linux io_uring poll/timeout 驱动的事件循环（支持相同 API 与定时器，已在 Linux 验证）；可选 `ANLANG_ASYNC_BACKEND=anio`（或 `backends.conf` 的 `async=anio`）使用 vendored `std.anio` 的纯 AnLang epoll loop：`new`/`close` 映射到 `std.anio.loop_new`/`loop_free`，`add`/`remove` 通过 `std.net.fd`/`std.async.timer_fd` 取得 fd 后调用 `std.anio.add_fd`/`remove_fd` 并以不透明句柄值作为稳定 token，`wait` 调用 `std.anio.poll`，`ready_handle`/`ready_events` 读取 `ready_token`/`ready_events` 并把 anio 错误/挂断位（4）归并到 `std.async` 的 read 位（1）以保持 `1=read`/`2=write` 事件契约；定时器仍为 timerfd 并经 `std.async.timer_fd` 注册；`anio` provider 的导入会引入 vendored `lib/vendor/anio/anio.anl`（其 `std/os.anl`/`std/errno.anl`/`std/time.anl` 导入按标准库规则需要 `ANLANG_INCLUDE_PATH=<repo>/lib` 或包含根；仓库布局下遗留解析器也会为 `std/` 开头的导入沿导入文件父目录查找 `std/...`，显式 include path 仍受支持）；该 provider 覆盖 loop/定时器/就绪与 `std.net` 句柄（`std.net` TCP connect/accept/read/write 在 anio provider 下同样委托 `std.anio_tcp`/`std.anio_op_tcp`，由 `make net-anio-test` 覆盖），未映射为 fd 的 `std.tls` 等句柄显式返回 `false`+`EBADF`（不静默回退）；epoll 与 io_uring 的 C 实现保留为回退 provider，未知或不可用 provider 的行为保持不变；io_uring 的一次性 poll 在每次 `wait` 开始时重新挂起，保持与 epoll 一致的水平触发就绪语义（未排空数据/未读取的 timer 会持续报告就绪，排空后不再报告陈旧事件），已关闭的注册句柄会被丢弃；`std.os` 的 `kqueue`（BSD/macOS 编译守卫）与 IOCP（Windows 编译守卫）原语已实现，Linux 等其他平台编译为返回 `ENOSYS` 的桩（Linux 上由 `make kqueue-stub-test`/`make iocp-stub-test`/`make iocp-overlapped-stub-test`/`make win-iocp-test` 验证，`make kqueue-compile-guard` 验证守卫关闭时的编译），但 `std.async` 对 `kqueue`/`iocp` 的 provider 集成尚未接入，在 Linux 上选择 `kqueue`/`iocp` 仍返回失败（`errno=ENOSYS`）；macOS/BSD/Windows 真实路径标记为“目标平台未验证”；未知 provider 返回失败（`errno=EINVAL`），任何失败都不静默回退到 `epoll`；环境变量优先于配置文件（`.anlode/backends.conf` / `ANLANG_BACKENDS_FILE`）；句柄生命周期、水平触发、EAGAIN/短 IO/部分写、超时、多 loop、跨线程唤醒（`std.anio.loop_stop`）与选择/回退由 `make provider-conformance-test` 覆盖（见 [CONFORMANCE.md](https://github.com/Antruly/AnLangCode/blob/main/docs/CONFORMANCE.md)）；同一存活句柄重复 `add` 在 `epoll`/`io_uring`/`anio` 上统一返回 `false`+`EEXIST` 并保留原注册（可移植代码仍需先 `remove` 再重注册）；
- 协程方向采用 AnLang 自研无栈协程，本模块提供其调度所需的平台就绪事件与超时原语；协作式调度器见 `std.sched`。

## `std.anio`

异步事件循环、定时器与 op 模型引擎 `anio` 的薄适配层，vendored 自
[Antruly/anio](https://github.com/Antruly/anio)。vendored 目录
`lib/vendor/anio/` 包含全部 5 个源模块（当前固定提交 `245d051`，
完整提交 `245d051d9cfdcda94a82030f5b97c9eafc9cfee7`）：

- `lib/vendor/anio/anio.anl`（模块 `anio`）：loop、定时器、ready/fd 注册、
  op-id/完成队列/取消/截止时间；
- `lib/vendor/anio/anio_tcp.anl`（模块 `anio.tcp`）：非阻塞 IPv4 TCP 原始流辅助函数；
- `lib/vendor/anio/anio_udp.anl`（模块 `anio.udp`）：连接式 IPv4 UDP 数据报辅助函数；
- `lib/vendor/anio/anio_pipe.anl`（模块 `anio.pipe`）：非阻塞管道辅助函数；
- `lib/vendor/anio/anio_op_tcp.anl`（模块 `anio.op_tcp`）：基于 op 模型的 TCP
  操作提交（connect/accept/recv/send）。

每个 vendored 文件首行均记录 `; vendored from Antruly/anio @ <sha>`；模块声明与
`std/os.anl`、`std/time.anl`、`std/errno.anl` 等导入保持上游原样，通过 include
路径解析。标准库中的 `lib/std/anio.anl`、`lib/std/anio_tcp.anl`、
`lib/std/anio_udp.anl`、`lib/std/anio_pipe.anl`、`lib/std/anio_op_tcp.anl`
只做别名导入与转发，不包含 loop、定时器堆、op 表、TCP/UDP/pipe 或调度逻辑；
公开函数名、参数/返回类型、文档与 effects 与 vendor 模块保持一致。

- 更新流程：`scripts/vendor_anio.sh [--from PATH]`（默认源为 `$ANIO_SRC` 或
  `~/dev/anio`）从源仓库 `git rev-parse --short=7 HEAD` 解析固定提交（可用
  `ANIO_SHA` 覆盖并用 `git cat-file blob` 读取该提交的字节），把 5 个
  `src/*.anl` 模块逐一同步到 `lib/vendor/anio/` 并加上
  `; vendored from Antruly/anio @ <sha>` 头部，再由脚本内确定性模板从 vendored
  模块的公开（非 `private`）函数重新生成 5 个薄适配层：
  `lib/std/anio.anl`（`std.anio`）、`lib/std/anio_tcp.anl`（`std.anio_tcp`）、
  `lib/std/anio_udp.anl`（`std.anio_udp`）、`lib/std/anio_pipe.anl`
  （`std.anio_pipe`）与 `lib/std/anio_op_tcp.anl`（`std.anio_op_tcp`）。脚本幂等
  （重复运行无 diff）、不访问网络，从仓库根目录或 `anlang/` 目录运行均可。
- 依赖方向无环：`std.os`（AnLangCode 运行时系统调用包装）← `anio`（vendored，
  导入 `std/os.anl`、`std/time.anl`、`std/errno.anl`）← `std.anio*`（薄适配层）。
  标准库只通过 `std.anio*` 公开表面使用 anio，不导入 anio 私有模块；`std.async` 的 `anio` provider 使用 `std.anio` 的 loop/fd/ready 表面，`std.sched` 在其上额外使用 op/completion/err_timeout 表面；同步阻塞 I/O 留在标准库（`std.net`/`std.fs`），不依赖事件循环。
- 协程与同步边界遵循 RFC Antruly/anio#6（边界契约见 anio 仓库
  `docs/STDLIB_CONTRACT.md`）：anio 拥有事件循环、定时器、op-id/token、完成队列
  与取消/超时等传输和调度原语；无栈协程状态机及调度策略属于标准库（`std.coro`
  通过稳定 token 驱动 `anio.poll`，anio 不依赖 `std.coro`）；同步阻塞 API 不进入
  anio。
- 测试：`make anio-adapter-test`（loop/定时器双后端 smoke）与
  `make anio-revendor-test`（导入全部 5 个适配层，覆盖 loop/定时器、op 模型
  begin/finish/cancel 与完成队列/截止时间、TCP loopback、连接式 UDP 收发、
  pipe 读写及 op_tcp submit/complete，解释器 + 原生双后端）。

### `std.anio`（loop、定时器、fd 注册与 op 模型）

- `loop_new() -> i64`（effects: io alloc）：创建带 epoll、wakeup eventfd 与定时器/
  就绪缓冲的 loop；失败返回 0；
- `loop_free(loop i64) -> unit`（effects: io alloc）：关闭 fd 并释放定时器/就绪
  缓冲；对 0 或已释放 loop 安全；
- `loop_stop(loop i64) -> unit`（effects: io alloc）：标记 loop 停止并唤醒阻塞中的
  `poll`（支持从 `std.thread` 工作线程跨线程唤醒）；
- `loop_stopped(loop i64) -> bool`（effects: io alloc）：stop 标记是否置位；
- `timer_start(loop i64, delay_ms u64, repeat_ms u64) -> i64`（effects: io alloc）：
  调度一次性（`repeat_ms == 0`）或重复定时器，返回 timer id 或 0；
- `timer_stop(loop i64, id i64) -> bool`（effects: io alloc）：取消待触发定时器；
  未知、已触发或无效 loop 返回 false；
- `timer_count(loop i64) -> i64`（effects: io alloc）：当前待触发定时器数量；
- `add_fd(loop i64, fd i64, events u32, token u64) -> bool`（effects: io alloc）：
  以事件掩码（1 read、2 write）和非零 token 注册 fd；无效参数或注册失败返回 false；
- `remove_fd(loop i64, fd i64) -> bool`（effects: io alloc）：注销 fd；
- `poll(loop i64, timeout_ms i64) -> i64`（effects: io alloc）：执行一轮循环，
  返回就绪事件数，syscall 错误返回 -1；
- `ready_count(loop i64) -> i64`（effects: io alloc）：最近一次 `poll` 存储的就绪
  事件数；
- `ready_token(loop i64, index u64) -> u64`（effects: io alloc）：就绪项 token，
  越界返回 0；
- `ready_events(loop i64, index u64) -> u32`（effects: io alloc）：就绪项事件位掩码
  （1 read、2 write、4 error、8 timer）；
- `event_read() -> u32`、`event_write() -> u32`、`event_error() -> u32`、
  `event_timer() -> u32`（effects: 无）：常量事件位 1/2/4/8；
- op 模型（均声明 effects: io alloc，除 `err_timeout` 无 effects）：
  `err_timeout() -> i64`（稳定超时错误码 110）；
  `op_begin(loop i64, kind u32, token u64, deadline_ms i64) -> i64` 开始挂起操作并
  返回稳定 id（无效/停止 loop、非法或溢出 deadline、表满返回 -1）；
  `op_finish(loop, op, result, err) -> bool` 完成操作并追加一条完成记录；
  `op_cancel(loop, op) -> bool` 取消挂起操作且不追加完成记录；
  `op_state(loop, op) -> u32`（0 unknown、1 pending、2 completed、3 cancelled）、
  `op_token(loop, op) -> u64`、`op_kind(loop, op) -> u32`、
  `op_result(loop, op) -> i64`、`op_error(loop, op) -> i64`；
  `op_set_aux(loop, op, a0, a1, a2, a3) -> bool` 与 `op_aux(loop, op, idx) -> u64`
  读写 4 个 u64 扩展字段；`op_pending_count(loop) -> u64` 挂起操作数；
- 完成队列：`completion_count(loop) -> u64`、`completion_op(loop, idx) -> i64`、
  `completion_token(loop, idx) -> u64`、`completion_kind(loop, idx) -> u32`、
  `completion_result(loop, idx) -> i64`、`completion_error(loop, idx) -> i64`
  （越界返回 0）、`clear_completions(loop) -> u64` 清空并返回清空条数。

### `std.anio_tcp`

`lib/std/anio_tcp.anl`（module `std.anio_tcp`，vendored 自
`lib/vendor/anio/anio_tcp.anl`）导出原始非阻塞 IPv4 TCP 流辅助函数（均含
effects: io alloc）：`socket_v4() -> i64`、`listen_v4(ip string, port u32, backlog u32) -> i64`、
`local_port(fd i64) -> i64`、`accept(fd i64) -> i64`、
`connect_start(fd i64, ip string, port u32) -> bool`、`send(fd i64, data string) -> i64`、
`recv(fd i64, max_len u64) -> string`、`shutdown_write(fd i64) -> bool`、
`close(fd i64) -> unit`、`last_errno() -> i64`。

### `std.anio_udp`

`lib/std/anio_udp.anl`（module `std.anio_udp`，vendored 自
`lib/vendor/anio/anio_udp.anl`）导出连接式 IPv4 UDP 数据报辅助函数（effects:
io alloc）：`socket_v4() -> i64`、`bind_v4(fd i64, ip string, port u32) -> bool`、
`local_port(fd i64) -> i64`、`connect_peer(fd i64, ip string, port u32) -> bool`、
`send(fd i64, data string) -> i64`、`recv(fd i64, max_len u64) -> string`、
`last_errno() -> i64`、`set_reuseaddr(fd i64) -> bool`、`close(fd i64) -> unit`、
`listen_new_v4(ip string, port u32) -> i64`。

### `std.anio_pipe`

`lib/std/anio_pipe.anl`（module `std.anio_pipe`，vendored 自
`lib/vendor/anio/anio_pipe.anl`）导出非阻塞管道辅助函数（effects: io alloc）：
`set_nonblock(fd i64) -> bool`、`create() -> i64`（返回编码后的管道对句柄，编码
低 32 位读 fd、高 32 位写 fd）、`read_fd(pair i64) -> i64`、`write_fd(pair i64) -> i64`、
`read(fd i64, max_len u64) -> string`、`write(fd i64, data string) -> i64`、
`close(fd i64) -> unit`、`close_pair(pair i64) -> unit`、`last_errno() -> i64`。

### `std.anio_op_tcp`

`lib/std/anio_op_tcp.anl`（module `std.anio_op_tcp`，vendored 自
`lib/vendor/anio/anio_op_tcp.anl`）导出基于 anio op 模型的 IPv4 TCP 提交辅助函数：
操作种类常量 `kind_connect() -> u32`（4097）、`kind_accept() -> u32`（4098）、
`kind_recv() -> u32`（4099）、`kind_send() -> u32`（4100）（均无 effects）；
提交函数（effects: io alloc）
`submit_connect(loop, fd, ip string, port u32, token u64, deadline_ms i64) -> i64`、
`submit_accept(loop, listener_fd i64, token u64, deadline_ms i64) -> i64`、
`submit_recv(loop, fd i64, max_len u64, token u64, deadline_ms i64) -> i64`、
`submit_send(loop, fd i64, data string, token u64, deadline_ms i64) -> i64`
（返回稳定 op id 或 -1）；以及
`op_data(loop i64, op i64) -> string`（返回已完成 recv 操作收到的字节副本）。

## `std.os`

平台无关的低层事件循环、文件与套接字系统调用原语（Linux 实现基于 epoll/eventfd/read/write/open/lseek/socket 系列；Windows 首阶段实现文件、stat、管道、dup/fcntl 子集与 Winsock 套接字，见 [WINDOWS.md](https://github.com/Antruly/AnLangCode/blob/main/docs/WINDOWS.md)；其余平台或不支持的入口安全返回 `-1`/`false`/空串/0 并设置 `ENOSYS`）。除 `read`/`recv`/`recvfrom_v4`/`recvfrom_v4_peer_ip` 返回新字符串外均不分配（运行时另有每线程固定 64 项就绪缓冲与最近一次 `recvfrom_v4` 源地址/端口槽位），需要 `io` 效果，并安全处理无效 fd 与非法路径/IP（含内嵌 NUL 与超长路径检查）：

- `epoll_create() -> i64`：`epoll_create1(EPOLL_CLOEXEC)`，成功返回 epoll fd，失败返回 `-1`；
- `epoll_add(epfd i64, fd i64, events u32, token u64) -> bool`：注册 `fd` 并关联 `token`（`EPOLL_CTL_ADD`）；成功返回 `true`；
- `epoll_mod(epfd i64, fd i64, events u32, token u64) -> bool`：更新已注册 `fd` 的事件掩码与 `token`（`EPOLL_CTL_MOD`）；成功返回 `true`；
- `epoll_del(epfd i64, fd i64) -> bool`：注销 `fd`（`EPOLL_CTL_DEL`）；成功返回 `true`；
- `epoll_wait(epfd i64, timeout_ms i64) -> i64`：`timeout_ms` 为 `-1` 时阻塞直到事件、`0` 轮询、`>0` 等待给定毫秒；遇 `EINTR` 自动重试；返回就绪事件数（`>= 0`）或 `-1`；每次最多在运行时线程局部缓冲中保存 64 个就绪事件；
- `epoll_event_token(i u64) -> u64`：返回本线程最近一次 `epoll_wait` 的第 `i` 个就绪事件关联的 `token`，越界返回 `0`；
- `epoll_event_events(i u64) -> u32`：返回第 `i` 个就绪事件的映射事件掩码，越界返回 `0`；
- `eventfd_create() -> i64`：`eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)`，成功返回 fd，失败返回 `-1`；
- `eventfd_signal(fd i64, value u64) -> bool`：以非阻塞方式向 eventfd 写入 8 字节计数值；`fd < 0`、`value == 0` 或写入失败返回 `false`；
- `eventfd_drain(fd i64) -> u64`：非阻塞读取 eventfd 累计计数值；`EAGAIN`、错误或负 fd 返回 `0`；
- `fd_close(fd i64) -> bool`：`close(fd)`；`fd < 0` 或关闭失败返回 `false`；
- `fd_set_nonblock(fd i64) -> bool`：`fcntl` 读取 `F_GETFL` 后设置 `O_NONBLOCK`；失败返回 `false`；
- `errno() -> i64`：返回当前线程 `errno` 值；
- `set_errno(value i64) -> i64`：设置当前线程 `errno` 并返回旧值（供 provider 适配层保持与运行时一致的 `EINVAL`/`EBADF` 等错误码语义）；
- 常量函数：`read_event() -> u32`（1）、`write_event() -> u32`（2）、`error_event() -> u32`（4）、`af_unix() -> u32`（1）、`af_inet() -> u32`（2）、`af_inet6() -> u32`（10）、`shut_read() -> u32`（0）、`shut_write() -> u32`（1）、`shut_both() -> u32`（2）、`sol_socket() -> u32`（1）、`so_reuseaddr() -> u32`（2）、`so_reuseport() -> u32`（15）、`so_keepalive() -> u32`（9）、`ipproto_ip() -> u32`（0）、`ip_add_membership() -> u32`（35）、`ip_drop_membership() -> u32`（36）、`ip_multicast_ttl() -> u32`（33）、`ip_multicast_loop() -> u32`（34）。

fd 与管道原语（均需要 `io` 效果；Linux 使用 POSIX fd/pipe2/fcntl，Windows 使用 Win32 句柄表与 `CreatePipe`/`DuplicateHandle` 并模拟 `F_GETFD`/`F_SETFD`/`F_GETFL`/`F_SETFL`/`F_DUPFD_CLOEXEC`，其他平台返回 `-1`/`false` 并设置 `ENOSYS`，`pipe_write` 不修改 `errno`）：

- `pipe() -> i64`：`pipe2(fds, O_CLOEXEC)` 创建 close-on-exec 管道，成功返回读端 fd 并把写端 fd 记录到当前线程的线程局部槽位，失败返回 `-1`（保留 `errno`，不改变槽位）；
- `pipe_write() -> i64`：返回当前线程最近一次成功的 `pipe()` 记录的写端 fd，尚未成功调用时返回 `-1`；不修改 `errno`；
- `dup(fd i64) -> i64`：`fcntl(fd, F_DUPFD_CLOEXEC, 0)` 复制 fd 并重试 `EINTR`，返回新 fd 或 `-1`（保留 `errno`）；
- `dup2(oldfd i64, newfd i64) -> i64`：`dup3(oldfd, newfd, O_CLOEXEC)` 并重试 `EINTR`，成功返回 `newfd`，失败返回 `-1`；`oldfd == newfd` 时设置 `EINVAL` 并返回 `-1`；无效 fd 返回 `-1` 并保留 `errno`；
- `fcntl(fd i64, cmd u32, arg i64) -> i64`：原样转发 `fcntl(fd, cmd, arg)` 并重试 `EINTR`，返回原始结果或 `-1`（保留 `errno`），不设命令白名单；无效 fd 返回 `-1`；
- `fd_set_cloexec(fd i64) -> bool`：用 `F_SETFD` 设置 `FD_CLOEXEC`，成功返回 `true`，无效 fd 或失败返回 `false` 并保留 `errno`；
- `fd_get_cloexec(fd i64) -> i64`：返回 `F_GETFD` 的原始结果（错误为 `-1`，`FD_CLOEXEC` 位值为 `1`）；
- 常量函数：`f_getfd() -> u32`（1）、`f_setfd() -> u32`（2）、`f_getfl() -> u32`（3）、`f_setfl() -> u32`（4）、`fd_cloexec() -> u32`（1）、`f_dupfd_cloexec() -> u32`（1030，Linux `F_DUPFD_CLOEXEC`）。

stat 元数据与路径原语（均需要 `io` 效果；Linux 使用 POSIX stat/lstat；Windows 使用 `GetFileAttributesExA`/`GetFileInformationByHandle`/`MoveFileExA`/`DeleteFileA`/`CreateDirectoryA`/`RemoveDirectoryA`/`CreateSymbolicLinkA`，权限位由只读属性合成 0644/0755 或 0444/0555，符号链接创建可能需要管理员权限；其他平台返回 `-1`/`0`/`false` 并设置 `ENOSYS`；路径参数按 ptr+len 复制到 NUL 结尾缓冲，拒绝内嵌 NUL 与超过 4096 字节的路径并设置 `EINVAL`/`ENAMETOOLONG`；错误时保留 `errno`）：

- `stat_size(path string) -> i64`：`stat`（跟随符号链接）返回 st_size 字节数，失败返回 `-1` 并保留 `errno`；
- `stat_mode(path string) -> i64`：`stat` 返回 `st_mode & 07777`（低 12 位权限/特殊位），失败返回 `-1` 并保留 `errno`；
- `stat_mtime(path string) -> i64`：`stat` 返回 `st_mtime`（realtime 秒数 / Unix 时间戳），失败返回 `-1` 并保留 `errno`；
- `stat_kind(path string) -> u32`：`lstat`（不跟随符号链接）返回类型编号：`0` 缺失/错误、`1` 普通文件、`2` 目录、`3` 符号链接、`4` 其他；失败返回 `0` 并保留 `errno`；
- `fstat_size(fd i64) -> i64`、`fstat_mode(fd i64) -> i64`、`fstat_mtime(fd i64) -> i64`：对 `fd` 调用 `fstat`，语义与 `stat_*` 相同（`mode` 取 `st_mode & 07777`，`mtime` 为 `st_mtime` 秒数），失败或 `fd < 0` 返回 `-1` 并保留 `errno`；
- `fstat_kind(fd i64) -> u32`：对 `fd` 调用 `fstat` 返回上述类型编号（`fstat` 跟随 fd，符号链接通常只由 `stat_kind` 返回 `3`），失败或 `fd < 0` 返回 `0` 并保留 `errno`；
- `rename(old string, new string) -> bool`：`rename(old, new)`，成功返回 `true`，失败返回 `false` 并保留 `errno`；
- `unlink(path string) -> bool`：`unlink(path)` 删除文件或符号链接，成功返回 `true`，失败返回 `false` 并保留 `errno`；
- `mkdir(path string, mode u32) -> bool`：`mkdir(path, mode & 07777)`，成功返回 `true`，失败返回 `false` 并保留 `errno`；
- `rmdir(path string) -> bool`：`rmdir(path)` 删除空目录，成功返回 `true`，失败返回 `false` 并保留 `errno`；
- `symlink(target string, path string) -> bool`：`symlink(target, path)` 创建符号链接，成功返回 `true`，失败返回 `false` 并保留 `errno`。

随机访问、持久化、权限与文件锁原语（均需要 `io` 效果；Linux 使用 `pread`/`pwrite`/`truncate`/`ftruncate`/`fsync`/`fdatasync`/`chmod`/`fchmod`/`chown`/`fchown`/`flock`/`fcntl(F_GETLK/F_SETLK/F_SETLKW)`，Windows 对打开/定位读写/截断/同步/`flock` 尽力实现、其余返回 `ENOSYS`；路径参数复用 ptr+len 复制并拒绝 NUL/超长路径，错误时保留 `errno`）：

- `file_open_rw(path string) -> i64`：`open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0644)`，不截断已有文件，返回 fd 或 `-1`；
- `file_open_exclusive(path string, mode u32) -> i64`：`O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC`（模式 `mode & 07777`），已存在返回 `-1` 并保留 `EEXIST`；
- `file_open_dir(path string) -> i64`：`O_RDONLY | O_DIRECTORY | O_CLOEXEC` 打开目录，非目录返回 `-1` 并保留 `ENOTDIR`；
- `pread(fd i64, offset i64, max_len u64) -> string`：`pread(2)` 至多 `min(max_len, 16 MiB)` 字节并重试 `EINTR`，不改变偏移；返回读取字节、EOF 或错误为空串并保留 `errno`（负偏移/长度为 `EINVAL`，坏 fd 为 `EBADF`）；
- `pwrite(fd i64, offset i64, data string) -> i64`：循环 `pwrite(2)` 写完所有字节并重试 `EINTR`，不改变偏移；返回写入字节数或 `-1`（负偏移 `EINVAL`，空数据返回 `0`）；
- `ftruncate(fd i64, length i64) -> bool`、`truncate(path string, length i64) -> bool`：缩/扩文件，负长度 `EINVAL`，成功 `true`，失败 `false` 并保留 `errno`；
- `fsync(fd i64) -> bool`、`fdatasync(fd i64) -> bool`：重试 `EINTR` 刷盘（Windows 为 `FlushFileBuffers`），失败保留 `errno`；
- `chmod(path string, mode u32) -> bool`、`fchmod(fd i64, mode u32) -> bool`：修改权限位（`mode & 07777`）；
- `chown(path string, uid i64, gid i64) -> bool`、`fchown(fd i64, uid i64, gid i64) -> bool`：修改属主/属组，`uid`/`gid` 为 `-1` 表示不变，小于 `-1` 为 `EINVAL`（Windows 返回 `ENOSYS`）；
- `flock(fd i64, op u32) -> i64`：BSD `flock(2)`，`op` 为 `flock_sh/flock_ex/flock_nb/flock_un` 常量组合；成功返回 `0`，失败 `-1` 并保留 `errno`（非阻塞冲突 `EAGAIN`/`EWOULDBLOCK`，非法 op 位 `EINVAL`）；
- `fcntl_lock(fd i64, cmd u32, kind u32, whence u32, start i64, len i64) -> i64`：构造 `struct flock` 调用 `fcntl`（重试 `EINTR`）；`cmd` 为 `f_getlk/f_setlk/f_setlkw`，`kind` 为 `f_rdlck/f_wrclk/f_unlck`，`whence` 为 `0/1/2`；`F_SETLK`/`F_SETLKW` 成功返回 `0`、失败 `-1` 并保留 errno；`F_GETLK` 成功返回 `0=无冲突`、`1=读锁冲突`、`2=写锁冲突`、失败 `-1`；
- 常量函数：`flock_sh() -> u32`（1）、`flock_ex() -> u32`（2）、`flock_nb() -> u32`（4）、`flock_un() -> u32`（8）、`f_getlk() -> u32`（5）、`f_setlk() -> u32`（6）、`f_setlkw() -> u32`（7）、`f_rdlck() -> u32`（0）、`f_wrclk() -> u32`（1）、`f_unlck() -> u32`（2）（Linux ABI 数值）。

`io_uring` 与共享内存映射原语（仅 Linux 调用真实系统调用；非 Linux 平台返回 `-1`/`0`/`false` 并设置 `ENOSYS`；均需要 `io` 效果；错误时保留 `errno`。这些是原始系统调用封装：地址参数为 `u64` 原始地址，属不安全表面，调用者必须在 `unsafe` 边界内构造地址并保证参数缓冲/目标内存在调用及映射存续期间有效、对齐且不被提前释放；本组只提供原始系统调用与共享内存映射原语，高阶环生命周期 API 见下文，`std.async` 的 `io_uring` provider 已在 Linux 实现并验证）：

- `io_uring_setup(entries u32, params_addr u64) -> i64`：调用 `io_uring_setup(2)`（`<sys/syscall.h>` 的 `SYS_io_uring_setup`），`params_addr` 指向清零的 120 字节 `io_uring_params` 缓冲；`params_addr == 0` 时设置 `EINVAL` 返回 `-1`；返回 ring fd 或 `-1` 并保留 `errno`（内核未启用/不支持时如实传播 `ENOSYS`/`EPERM`，不回退）；
- `io_uring_enter(fd i64, to_submit u32, min_complete u32, flags u32) -> i64`：调用 `io_uring_enter(2)`（`SYS_io_uring_enter`，`sig = NULL`、`sigsz = 0`），`fd < 0` 时设置 `EBADF` 返回 `-1`；返回原始结果或 `-1` 并保留 `errno`，不自动重试 `EINTR`（由调用者处理）；
- `io_uring_register(fd i64, opcode u32, arg_addr u64, nr_args u32) -> i64`：调用 `io_uring_register(2)`（`SYS_io_uring_register`），`fd < 0` 时设置 `EBADF` 返回 `-1`；返回原始结果或 `-1` 并保留 `errno`；
- `mmap_shared(fd i64, offset u64, len u64) -> u64`：`mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, offset)`，用于映射 `io_uring` 环；`len == 0` 时设置 `EINVAL` 返回 `0`；失败返回 `0` 并保留 `errno`，成功返回非零映射地址；
- `munmap(addr u64, len u64) -> bool`：`munmap(addr, len)`；`addr == 0` 时设置 `EINVAL` 返回 `false`；成功返回 `true`，失败（含重复解除）返回 `false` 并保留 `errno`。

高阶 `io_uring` 环生命周期 API（仅 Linux 调用真实系统调用，已在 Linux 验证；非 Linux 平台返回 `-1`/`0`/`false` 并设置 `ENOSYS`；均需要 `io` 效果；运行时拥有环映射、ring fd 与请求表，不向安全 API 暴露 fd/指针；错误时保留 `errno`）：

- 句柄语义：运行时维护全局 64 项有界 ring 句柄表，句柄为正 `i64`，编码为 `(generation << 32) | (slot + 1)`，`0` 表示失败；每次操作校验下标范围、占用状态与世代号，无效、陈旧或重复销毁句柄返回 `-1`/`0`/`false` 并设 `errno = EBADF`；表满时创建返回 `-1` 并设 `errno = EMFILE`；
- `io_uring_init(entries u32) -> i64`：校验 `entries` 在 `1..4096` 内并向上规范化为 2 的幂，清零 256 字节 `io_uring_params` 后调用 `io_uring_setup(2)`；校验内核返回的 `sq_entries` 与请求深度一致且为 2 的幂、`cq_entries >= sq_entries` 且为 2 的幂、映射环内 `ring_mask + 1 == ring_entries` 以及所有偏移/宽度不越过映射长度，按 `IORING_FEAT_SINGLE_MMAP` 共享或分别映射 SQ/CQ 环（`IORING_OFF_SQ_RING=0`、`IORING_OFF_CQ_RING=0x8000000`）与 SQE 数组（`IORING_OFF_SQES=0x10000000`）；任何失败回滚已映射区域与 fd，成功返回正句柄（非法 `entries` 设 `EINVAL`，映射失败保留系统 `errno` 或设 `ENOMEM`）；
- `io_uring_prep_nop(handle i64) -> u64`：向 SQ 写入 64 字节 `IORING_OP_NOP` SQE（`opcode = 0`、`fd = -1`），由运行时分配单调非零 `user_data` 并返回；SQ 满时先内部提交待处理项，仍满返回 `0` 并设 `errno = EAGAIN`；
- `io_uring_prep_timeout(handle i64, timeout_ms u64) -> u64`：写入 `IORING_OP_TIMEOUT`（opcode 11）SQE，`addr` 指向每环有界请求表（128 槽）中槽位的 `struct __kernel_timespec { tv_sec, tv_nsec }`、`len = 1`、`off = 0`；`timeout_ms == 0` 设 `EINVAL` 返回 `0`；请求表满或 SQ 满返回 `0` 并设 `errno = EAGAIN`；
- `io_uring_submit(handle i64, min_complete i64, timeout_ms i64) -> i64`：提交待处理 SQE 并调用 `io_uring_enter(2)`（`min_complete > 0` 或 `timeout_ms != 0` 时传 `IORING_ENTER_GETEVENTS = 1`；`timeout_ms < 0` 阻塞等待，`timeout_ms == 0` 且 `min_complete == 0` 为非阻塞提交）；`timeout_ms > 0` 时在 `EINTR` 后按单调时钟重试并在重试间重读 CQ，达到时限返回 `-1` 并保留 `errno`；返回系统调用结果或 `-1`；
- `io_uring_peek(handle i64, max_events u32) -> i64`：从 CQ 环形缓冲导出至多 `min(max_events, 64)` 条 CQE（`max_events == 0` 返回 `0` 且不导出）到每线程固定 64 项完成快照（与 `os.epoll_wait` 相同的线程局部单缓冲模型，对应最近一次 `peek` 的句柄），回收匹配 `user_data` 的请求表槽位并推进 CQ head；返回导出条数或 `-1`（陈旧句柄 `EBADF`；检测到 CQ overflow 时返回 `-1` 并设 `errno = EOVERFLOW`）；
- `io_uring_result(handle i64, index u64) -> i64`：返回最近 `peek` 快照第 `index` 项的 CQE `res`（原样保留负 Linux errno，例如超时完成的 `-ETIME`）；越界设 `EINVAL` 返回 `-1`；
- `io_uring_user_data(handle i64, index u64) -> u64`：返回最近 `peek` 快照第 `index` 项的 CQE `user_data`；越界或陈旧句柄返回 `0`；
- `io_uring_destroy(handle i64) -> bool`：按解除 SQ/CQ/SQE 映射（`SINGLE_MMAP` 共享映射仅解除一次）、`close(ring_fd)`、清空表项并递增世代号的顺序销毁环；成功返回 `true`，无效或重复销毁返回 `false` 并设 `errno = EBADF`；销毁后旧句柄立即失效且不泄漏 fd 或映射。
- `io_uring_prep_read(handle i64, fd i64, buf_addr u64, len u32, offset u64) -> u64`：向 SQ 写入 64 字节 `IORING_OP_READ`（opcode 22）SQE，`addr = buf_addr`、`len = len`、`off = offset`（`offset = 0xFFFFFFFFFFFFFFFF` 表示当前文件偏移，原样透传）；`buf_addr` 为调用者缓冲的原始 `u64` 地址，属 `unsafe` 边界，调用者必须保证缓冲对齐、可写且在完成被收取前存活；`len` 上限 16 MiB（`len == 0` 或超过上限设 `EINVAL`）；`fd < 0` 设 `EBADF`；句柄无效/陈旧设 `EBADF`；运行时分配非零 `user_data` 并记入请求表后返回，SQ 或请求表满时先尝试一次内部非阻塞提交，仍满返回 `0` 并设 `errno = EAGAIN`；完成 `res` 为读取字节数或负 errno；
- `io_uring_prep_write(handle i64, fd i64, buf_addr u64, len u32, offset u64) -> u64`：向 SQ 写入 `IORING_OP_WRITE`（opcode 23）SQE，参数校验、`buf_addr` 原始地址边界、`len` 上限 16 MiB、`offset` 透传（`0xFFFFFFFFFFFFFFFF` 表示当前偏移）、非零 `user_data` 返回、`EAGAIN` 背压与陈旧句柄 `EBADF` 语义与 `io_uring_prep_read` 相同；完成 `res` 为写入字节数或负 errno；
- `io_uring_prep_poll(handle i64, fd i64, events u32) -> u64`：向 SQ 写入 `IORING_OP_POLL_ADD`（opcode 6）SQE（`addr = len = off = 0`，`poll32_events` 写入 SQE 偏移 28），把统一事件掩码转换为 POSIX poll 掩码：`1`（读）→ `POLLIN (0x001)`、`2`（写）→ `POLLOUT (0x004)`、`4`（错误）→ `POLLERR | POLLHUP (0x018)`；`events` 必须为 `1..7`（仅含 `1|2|4` 位），为 `0` 或含未知位设 `EINVAL` 返回 `0`；`fd < 0` 或句柄无效/陈旧设 `EBADF`；返回非零 `user_data` 或 `0`（`EAGAIN` 背压）；完成 `res` 为内核原始 `revents` POSIX poll 位掩码（如可读为 `0x001`）；
- `io_uring_prep_close(handle i64, fd i64) -> u64`：向 SQ 写入 `IORING_OP_CLOSE`（opcode 19）SQE（其余字段清零）；`fd < 0` 或句柄无效/陈旧设 `EBADF`；返回非零 `user_data` 或 `0`（`EAGAIN` 背压）；完成成功为 `res == 0`，失败为负 errno（如 `-EBADF`）；成功提交并完成后 fd 所有权转移给内核，调用者不得再次关闭该 `fd`；
- `io_uring_prep_accept(handle i64, fd i64, flags u32) -> u64`：向 SQ 写入 64 字节 `IORING_OP_ACCEPT`（opcode 13）SQE（`addr = 0`、`off = 0`、`len = 0`、偏移 48 的 `addr2` = 0、`accept_flags` 写入偏移 28），`flags` 仅允许 `SOCK_CLOEXEC (0x80000)` 与/或 `SOCK_NONBLOCK (0x800)`，含其他位设 `EINVAL` 返回 `0`；`fd < 0` 或句柄无效/陈旧设 `EBADF`；运行时分配非零 `user_data` 并记入请求表，SQ 或请求表满时先尝试一次内部非阻塞提交，仍满返回 `0` 并设 `errno = EAGAIN`；完成 `res` 为新连接 fd（`>= 0`，调用者拥有并必须负责关闭）或负 Linux errno（例如非阻塞且无等待连接时的 `-EAGAIN`）；
- `io_uring_prep_connect(handle i64, fd i64, ip string, port u32) -> u64`：向 SQ 写入 64 字节 `IORING_OP_CONNECT`（opcode 16）SQE，`ip` 必须为点分十进制 IPv4 地址（含内嵌 NUL 或非法地址设 `EINVAL`）、`port <= 65535`（超界设 `EINVAL`），运行时用 `inet_pton` 解析并构造 `struct sockaddr_in` 存放在该环请求表对应槽位中，SQE `addr` 指向该槽位、`off = sizeof(struct sockaddr_in)`（16）、`len = 0`；`fd < 0` 或句柄无效/陈旧设 `EBADF`；返回非零 `user_data` 或 `0`（`EAGAIN` 背压与请求表满）；完成 `res` 为 `0`（成功）或负 Linux errno（如 `-ECONNREFUSED`）；
- 上述六个操作均需要 `io` 效果（缺失报 `E_EFFECT_MISMATCH`），错误时保留 `errno`；非 Linux 平台返回 `0` 并设 `errno = ENOSYS`。

`kqueue` 原语（编译守卫为 `#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__) || defined(__DragonFly__)`；macOS/BSD 上使用 `<sys/event.h>` 与 `kevent(2)` 实现，Linux/Windows 等其他平台整组入口编译为桩，返回 `-1`/`false`/`0` 并设置 `ENOSYS`；均需要 `io` 效果；错误时保留 `errno`；不向安全层暴露 kqueue fd；Linux 上 `make kqueue-stub-test` 验证桩契约、`make kqueue-compile-guard` 验证守卫关闭时的编译，macOS/BSD 真实实现路径标记为“目标平台未验证（无 macOS/BSD runner）”）：

- 句柄语义：运行时维护全局 64 项有界 kqueue 句柄表，句柄为正 `i64`，编码为 `(generation << 32) | (slot + 1)`，`0` 无效；每次操作校验下标范围、占用状态与世代号，无效、陈旧或重复关闭句柄返回 `-1`/`false` 并设 `errno = EBADF`；表满时创建返回 `-1` 并设 `errno = EMFILE`；
- `kqueue_create() -> i64`：调用 `kqueue()` 并用 `fcntl(F_SETFD, FD_CLOEXEC)` 设置 close-on-exec；成功返回不透明非零句柄，失败返回 `-1` 并保留 `errno`；
- `kqueue_close(h i64) -> bool`：关闭底层 kqueue fd、清空表项并递增世代号；成功返回 `true`，无效、陈旧或重复关闭返回 `false` 并设 `errno = EBADF`；
- `kqueue_add(h i64, fd i64, filter i32, flags u32, fflags u32, data i64, token u64) -> bool`：构造单元素 `struct kevent`（`ident = fd`、`udata = token`），校验句柄、`fd >= 0`、`filter` 必须为 `EVFILT_READ`/`EVFILT_WRITE`/`EVFILT_TIMER`/`EVFILT_USER` 之一、`flags` 非零且仅包含 `EV_ADD`/`EV_ENABLE`/`EV_DISABLE`/`EV_ONESHOT`/`EV_CLEAR`/`EV_RECEIPT`（否则 `EINVAL`）；以零超时调用 `kevent(kq, &ch, 1, NULL, 0, &zero_ts)`；若 `flags` 含 `EV_RECEIPT` 则收取回执事件并检查 `EV_ERROR`，返回首个错误并设 `errno`；成功返回 `true`；
- `kqueue_remove(h i64, fd i64, filter i32) -> bool`：构造 `EV_DELETE` 单元素 `kevent`（`ident = fd`），校验句柄、`fd >= 0`、`filter` 为已知过滤器；成功返回 `true`，失败返回 `false` 并保留 `errno`；
- `kqueue_wait(h i64, cap u32, timeout_ms i64) -> i64`：把就绪事件写入运行时每线程固定 64 项缓冲（`cap` 截断到 `64`，`cap == 0` 返回 `0`），`timeout_ms = -1` 阻塞、`0` 轮询、`> 0` 毫秒（转换为 `timespec`），`< -1` 设 `EINVAL` 返回 `-1`；遇 `EINTR` 自动重试，带超时时按 `CLOCK_MONOTONIC` 计算剩余时间重试；返回就绪事件数或 `-1` 并保留 `errno`；
- `kqueue_event_token(i u64) -> u64`、`kqueue_event_filter(i u64) -> i32`、`kqueue_event_flags(i u64) -> u32`、`kqueue_event_data(i u64) -> i64`：读取本线程最近一次 `kqueue_wait` 的第 `i` 项（分别为 `udata`、`filter`、`flags`、`data`），越界返回 `0`；
- `kqueue_timer_set(h i64, token u64, timeout_ms i64, interval_ms i64) -> bool`：构造 `EVFILT_TIMER` 单元素 `kevent`（`ident = token`、`data = timeout_ms`、`udata = token`、`fflags = NOTE_MSECONDS | (interval_ms == 0 ? NOTE_ONESHOT : NOTE_PERIODIC)`），负 `timeout_ms`/`interval_ms` 设 `EINVAL`；成功返回 `true`，否则返回 `false` 并保留 `errno`；
- `kqueue_user_trigger(h i64, token u64) -> bool`：构造 `EVFILT_USER` 单元素 `kevent`（`ident = token`、`fflags = NOTE_TRIGGER`、`udata = token`）触发用户事件；成功返回 `true`，否则返回 `false` 并保留 `errno`；
- 上述全部入口均需要 `io` 效果（缺失报 `E_EFFECT_MISMATCH`），失败时保留 `errno`；非 BSD 平台编译为桩，返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`。

`IOCP` 完成端口原语（本阶段包含端口/关联/等待/事件读取/关闭子集与 `os.iocp_overlapped_recv`/`send`/`accept`/`connect` overlapped I/O 原语及完成访问器 `os.iocp_event_fd`/`os.iocp_recv_data`；`std.async` 的 `iocp` provider 仍尚未接入；编译守卫为 `#ifdef _WIN32`，Windows 上使用 `<winsock2.h>` 与 `<windows.h>` 的 `CreateIoCompletionPort`/`GetQueuedCompletionStatusEx`/`CloseHandle` 实现，Linux/BSD/macOS 等其他平台整组入口编译为桩，返回 `-1`/`false`/`0` 并设置 `ENOSYS`；均需要 `io` 效果；错误时保留 `errno`；不向安全层暴露 `HANDLE`/`SOCKET`/`OVERLAPPED*`；Windows 上可编译并与首阶段 Windows 句柄表对接；`std.os` 文件/套接字句柄已在该表注册（见 [WINDOWS.md](https://github.com/Antruly/AnLangCode/blob/main/docs/WINDOWS.md)）；Windows 10 VM 已验证 `iocp_create`/`iocp_wait` 超时/`iocp_associate`/`iocp_close` 基础生命周期，`iocp_post`/`iocp_cancel` 的真实 VM 路径与 overlapped I/O 仍未验证（标记为“Windows IOCP 真实路径未验证”），Linux 上 `make iocp-stub-test`/`make iocp-overlapped-stub-test`/`make win-iocp-test` 验证桩契约/负例/LLVM lowering、`make kqueue-compile-guard` 验证守卫关闭时的无警告编译）：

- 句柄语义：运行时维护全局 64 项有界 IOCP 端口句柄表，句柄为正 `i64`，编码为 `(generation << 32) | (slot + 1)`，`0` 无效；每次操作校验下标范围、占用状态与世代号，无效、陈旧或重复关闭句柄返回 `-1`/`false` 并设 `errno = EBADF`；表满时创建返回 `-1` 并设 `errno = EMFILE`；
- `iocp_create(concurrency u32) -> i64`：调用 `CreateIoCompletionPort(INVALID_HANDLE_VALUE, NULL, 0, concurrency)`（`concurrency == 0` 使用默认并发度）；成功返回不透明非零句柄，失败返回 `-1` 并设置映射后的 `GetLastError()`（未知错误映射为 `EIO`）；
- `iocp_associate(iocp i64, handle i64, key u64) -> bool`：`handle` 是 AnLang 文件/套接字句柄，经运行时句柄表解析（不接受裸 `HANDLE`/`SOCKET`），通过 `CreateIoCompletionPort(handle, port, key, 0)` 关联到完成端口并记录完成键 `key`；无效/陈旧端口或句柄返回 `false` 并设 `errno = EBADF`，系统调用失败返回 `false` 并设置映射后的 `GetLastError()`；Windows 首阶段的 `std.os` 文件/套接字分配已注册到同一句柄表，并提供 `anl_os_win_handle_register`/`anl_os_win_handle_unregister` 钩子（kind 1=文件，2=套接字）；
- `iocp_wait(iocp i64, timeout_ms i64) -> i64`：调用 `GetQueuedCompletionStatusEx` 一次最多批量收取 64 项完成事件到每线程固定 64 项缓冲；`timeout_ms = -1` 阻塞、`0` 轮询、`> 0` 毫秒，`< -1` 设 `EINVAL` 返回 `-1`；返回完成事件数（`> 0`）、超时返回 `0`、错误返回 `-1` 并设置映射后的 `GetLastError()`（无效/陈旧句柄返回 `EBADF`）；每次调用先释放上一次等待的线程局部就绪缓冲及其 recv 数据副本，再收获完成事件；
- `iocp_event_key(i u64) -> u64`、`iocp_event_bytes(i u64) -> u64`、`iocp_event_status(i u64) -> u64`、`iocp_event_token(i u64) -> u64`：读取本线程最近一次 `iocp_wait` 的第 `i` 项完成信息，分别为完成键 `lpCompletionKey`、传输字节数、完成状态与请求 token；越界返回 `0`；`status` 为映射后的 AnLang `errno`（`0` 表示成功，例如 `ECANCELED`/`EBADF`/`EIO`；`OVERLAPPED_ENTRY.Internal` 中的 NTSTATUS 等价码也映射到同一表）；`token` 为运行时分配的 overlapped 请求标识，外部或未登记请求的完成事件返回 `0`；
- `iocp_close(iocp i64) -> bool`：仅对完成端口调用 `CloseHandle`、清空表项并递增世代号，不关闭已关联的 socket/文件句柄（所有权分离，调用者显式关闭每个句柄）；成功返回 `true`，无效、陈旧或重复关闭返回 `false` 并设 `errno = EBADF`，`CloseHandle` 失败返回 `false` 并设置映射后的 `GetLastError()`；
- 请求表与 token：运行时维护全局 256 项有界 overlapped 请求表（每项持 `OVERLAPPED`、`WSABUF`、堆缓冲与请求类型），分配后在两次 `iocp_wait` 之间保持占用，完成收获后释放缓冲并递增世代号；每个请求分配非零 `u64` token（`(generation << 32) | (slot + 1)`）并作为事件 token 暴露；`iocp_wait` 通过 `OVERLAPPED*` 反查请求表并校验占用状态与世代号，失配的完成事件不收获该请求并置 `status = EIO`；未登记请求的端口完成（如仅 `iocp_associate`）保持 `token = 0`、`fd = 0`、空数据与错误映射表中的状态；
- `iocp_overlapped_recv(iocp i64, fd i64, max_len u64) -> bool`：校验端口句柄（`EBADF`）与经 Windows 句柄表解析的套接字句柄（非 socket、无效或陈旧 `EBADF`），`max_len == 0` 或 `> 16777216` 设 `EINVAL`；为请求表项分配 `OVERLAPPED`、`WSABUF` 与 `max_len` 字节堆缓冲并调用 `WSARecv`；返回 `0` 或 `WSA_IO_PENDING` 时返回 `true`，其余错误释放请求缓冲、设置映射后的 `errno` 并返回 `false`；完成时成功接收的字节复制到线程局部就绪缓冲副本（长度 `min(传输字节数, max_len)`），由 `iocp_recv_data` 读取；
- `iocp_overlapped_send(iocp i64, fd i64, data string) -> bool`：校验端口与套接字句柄，空字符串设 `EINVAL`；把 `data` 字节复制到请求拥有的堆缓冲（直到完成收获才释放），调用 `WSASend`；返回约定与 recv 相同；
- `iocp_overlapped_accept(iocp i64, listen_fd i64) -> bool`：解析监听套接字句柄并为新连接创建带 `WSA_FLAG_OVERLAPPED` 的套接字，经 `WSAIoctl(SIO_GET_EXTENSION_FUNCTION_POINTER, WSAID_ACCEPTEX)` 懒获取并缓存 `AcceptEx`（ioctl 失败设置映射后的 `errno` 返回 `false`）；分配 `2 * (sizeof(struct sockaddr_storage) + 16)` 字节地址缓冲并调用 `AcceptEx`；完成收获时对新套接字设置 `SO_UPDATE_ACCEPT_CONTEXT`（传入监听套接字）并注册到 Windows 套接字/句柄表，把新 AnLang `i64` fd 作为该事件的 `iocp_event_fd` 暴露；若 `setsockopt` 或注册失败，关闭新套接字、事件状态设为映射后的 `errno` 且 fd 为 `0`；成功提交返回 `true`，立即失败释放资源并返回 `false`；
- `iocp_overlapped_connect(iocp i64, fd i64, ip string, port u32) -> bool`：校验端口与套接字句柄，按与 `io_uring_prep_connect` 相同规则解析点分十进制 IPv4（拒绝内嵌 NUL、前导零与非法八位组）与 `port <= 65535`（失败设 `EINVAL`，不依赖运行时错误值）；经 `WSAIoctl(SIO_GET_EXTENSION_FUNCTION_POINTER, WSAID_CONNECTEX)` 懒获取并缓存 `ConnectEx`；调用者必须已绑定套接字（内核返回 `WSAEINVAL` 映射为 `EINVAL`）；完成收获成功时对套接字设置 `SO_UPDATE_CONNECT_CONTEXT`，失败时把映射后的 `errno` 设为事件状态；返回约定与 recv 相同；
- `iocp_event_fd(i u64) -> i64`：读取本线程最近一次 `iocp_wait` 第 `i` 项完成收获的新连接 AnLang fd，仅成功的 accept 完成事件返回非零，其余事件或越界返回 `0`；
- `iocp_recv_data(i u64) -> string`：读取第 `i` 项 recv 完成事件的数据（长度为 `iocp_event_bytes(i)`），非 recv 事件、零字节或越界返回空串；数据副本保存在线程局部就绪缓冲中，下一次 `iocp_wait` 清空并释放旧就绪缓冲及其数据副本，调用方须在下次等待前读取；完成收获时请求拥有的堆缓冲与请求表项同时释放；
- `iocp_overlapped_recv`/`send`/`accept`/`connect`/`iocp_event_fd`/`iocp_recv_data` 均需要 `io` 效果（缺失报 `E_EFFECT_MISMATCH`）；非 Windows 平台编译为桩：四个提交函数返回 `false` 并设 `errno = ENOSYS`，`iocp_event_fd` 返回 `0` 并设 `ENOSYS`，`iocp_recv_data` 返回空串并设 `ENOSYS`；解释器遵循 §8 返回同样桩值与 `ENOSYS`；Windows 真实路径标记为“目标平台未验证（无 Windows 宿主）”；
- 错误映射固定表（未知错误映射为 `EIO`）：`WSAEWOULDBLOCK` → `EAGAIN`；`WSAEINTR` → `EINTR`；`WSAECONNRESET` → `ECONNRESET`；`WSAECONNREFUSED` → `ECONNREFUSED`；`WSAETIMEDOUT` → `ETIMEDOUT`；`WSAEADDRINUSE` → `EADDRINUSE`；`WSAEADDRNOTAVAIL` → `EADDRNOTAVAIL`；`WSAENOTSOCK`/`WSAEBADF` → `EBADF`；`WSAEINVAL` → `EINVAL`；`WSAENOBUFS` → `ENOBUFS`；`WSAEMSGSIZE` → `EMSGSIZE`；`WSAEPIPE`/`WSAESHUTDOWN` → `EPIPE`；`WSAECONNABORTED` → `ECONNABORTED`；`ERROR_OPERATION_ABORTED` → `ECANCELED`；`ERROR_INVALID_HANDLE` → `EBADF`；`ERROR_NOT_ENOUGH_MEMORY` → `ENOMEM`；
- 上述全部入口均需要 `io` 效果（缺失报 `E_EFFECT_MISMATCH`），失败时保留 `errno`；非 Windows 平台编译为桩，返回 `-1`/`false`/`0` 并设 `errno = ENOSYS`（事件读取函数为桩时同样设 `ENOSYS` 并返回 `0`）。

文件与字符串 I/O：

- `read(fd i64, max_len u64) -> string`：单次 `read(2)`，长度上限 `min(max_len, 16 MiB)`，遇 `EINTR` 重试；EOF/错误返回 `""` 且保留 `errno`（错误后可用 `errno()` 读取）；
- `write(fd i64, data string) -> i64`：将 `data` 全部字节用 `write(2)` 写出并重试 `EINTR`；非阻塞部分写入/`EAGAIN` 返回已写字节数（可为 0）并保留 `errno`，硬错误在未写出任何字节时返回 `-1`；
- `read_into(fd i64, h i64, off u64, len u64) -> i64`：零拷贝读入，直接写入调用方 Core `bytes` 句柄的 `h[off .. off+len)`，不分配、不暴露 `unsafe`/原始指针，逻辑长度 `bytes.len(h)` 保持不变（调用方随后用 `bytes.set_len` 管理长度）；系统调用前按固定顺序校验：先检查 `h` 为有效存活 `bytes` 句柄（无效、已释放或伪造句柄返回 `-1` 且设 `errno = EINVAL`，缓冲不变），再检查 `off <= bytes.len(h)` 且 `len <= bytes.len(h) - off`（防溢出，越界同样返回 `-1`/`EINVAL` 且不修改缓冲），合法范围内的 `len == 0` 直接返回 `0` 且不发起系统调用、不改 `errno`，之后 `fd < 0` 返回 `-1` 并设 `errno = EBADF`；随后对 `h` 缓冲执行单次 `read(2)` 并重试 `EINTR`，`len` 超过 16 MiB 时仅使用前 16 MiB 窗口（返回实际读取字节数）；EOF 返回 `0`，系统调用错误返回 `-1` 并保留 `errno`，成功返回读取字节数（`> 0`）；仅成功读取时改写 `h` 的内容字节；
- `write_from(fd i64, h i64, off u64, len u64) -> i64`：零拷贝写出，校验顺序与规则同 `read_into`（句柄/范围无效返回 `-1`/`EINVAL` 且不发起系统调用，`len == 0` 返回 `0` 且不改 `errno`，`fd < 0` 返回 `-1`/`EBADF`），随后用 `write(2)` 全量写出 `h[off .. off+len)` 并重试 `EINTR`；非阻塞部分写入/`EAGAIN` 返回已写字节数（可为 0）并保留 `errno`，硬错误在未写出任何字节时返回 `-1`（语义与 `write` 一致）；
- `file_open_read(path string) -> i64`：`open(path, O_RDONLY | O_CLOEXEC)`，失败返回 `-1`；
- `file_open_write(path string) -> i64`：`open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644)`，失败返回 `-1`；
- `file_open_append(path string) -> i64`：`open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644)`，失败返回 `-1`；
- `seek(fd i64, offset i64, whence u32) -> i64`：`lseek`，失败返回 `-1`；
- 路径参数按 ptr+len 复制到 NUL 结尾缓冲，拒绝内嵌 NUL 与超过 4096 字节的路径（设置 `EINVAL`/`ENAMETOOLONG`）。

套接字：

- `socket_stream(domain u32) -> i64`：`socket(domain, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0)`，失败返回 `-1`；
- `socket_dgram(domain u32) -> i64`：`socket(domain, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0)`，失败返回 `-1`；
- `bind_v4(fd i64, ip string, port u32) -> bool`：`inet_pton` 解析点分十进制 IPv4 并 `bind` 到指定端口；解析失败/绑定失败返回 `false` 并保留 `errno`；
- `listen(fd i64, backlog u32) -> bool`：`listen`，`backlog` 限制在 `0..4096`；
- `accept(fd i64) -> i64`：`accept4(fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC)`，重试 `EINTR`；无待处理连接时返回 `-1`（`errno` 为 `EAGAIN`）；
- `connect_v4(fd i64, ip string, port u32) -> i64`：对 `sockaddr_in` 调用 `connect`；立即成功返回 `0`，否则返回 `-1` 并保留 `errno`（非阻塞连接通常为 `EINPROGRESS`/`EINTR`，不重试 `EINPROGRESS`）；
- `send(fd i64, data string) -> i64`：使用 `MSG_NOSIGNAL` 的全量发送循环，重试 `EINTR`；部分写入/`EAGAIN` 语义与 `write` 相同；
- `sendto_v4(fd i64, data string, ip string, port u32) -> i64`：非连接 IPv4 UDP `sendto(2)`（`MSG_NOSIGNAL | MSG_DONTWAIT`），`inet_pton` 解析点分十进制 IPv4，`port` 必须为 `0..65535`；`fd < 0` 返回 `-1`/`EBADF`，非法地址或端口越界返回 `-1`/`EINVAL`，遇 `EINTR` 自动重试，`EAGAIN` 不阻塞并保留 `errno`；零长度 `data` 发送空数据报并返回 `0`；成功返回发送字节数，其他失败返回 `-1` 并保留 `errno`；非 Linux 平台返回 `-1`/`ENOSYS`；
- `recvfrom_v4(fd i64, max_len u64) -> string`：非连接 IPv4 UDP `recvfrom(2)`（`MSG_DONTWAIT`），至多 `min(max_len, 16 MiB)` 字节，遇 `EINTR` 重试且从不阻塞；成功（含零长度数据报）时把源点分十进制 IPv4 与主机字节序端口记录到当前线程槽位，返回接收数据（超过 `max_len` 的数据报截断到 `max_len`，零长度数据报返回 `""`）；空队列 `EAGAIN`、`fd < 0`/已关闭（`EBADF`）或其他错误返回 `""` 并保留 `errno`；非 Linux 平台返回 `""` 并设置 `ENOSYS`；
- `recvfrom_v4_into(fd i64, h i64, off u64, len u64) -> i64`：非连接 IPv4 UDP 零拷贝 `recvfrom(2)` 到调用方 `bytes` 句柄 `h[off .. off+len)`，校验顺序与规则同 `recv_into`（无效/已释放句柄或越界返回 `-1`/`EINVAL` 且缓冲不变，`len == 0` 返回 `0` 且不发起系统调用、不改 `errno`，随后 `fd < 0` 返回 `-1`/`EBADF`），`len` 上限 16 MiB；成功时同样记录源 IPv4/端口，返回接收字节数（零长度数据报返回 `0`），空队列非阻塞返回 `-1` 并保留 `EAGAIN`，逻辑长度 `bytes.len(h)` 不变；非 Linux 平台返回 `-1`/`ENOSYS`；
- `recvfrom_v4_peer_ip() -> string`：返回当前线程最近一次成功 `recvfrom_v4`/`recvfrom_v4_into` 的源点分十进制 IPv4 地址，尚无成功接收时返回 `""`；非 Linux 平台返回 `""` 并设置 `ENOSYS`；
- `recvfrom_v4_peer_port() -> i64`：返回当前线程最近一次成功 `recvfrom_v4`/`recvfrom_v4_into` 的源端口（主机字节序），尚无成功接收时返回 `-1`；非 Linux 平台返回 `-1` 并设置 `ENOSYS`；
- `recv(fd i64, max_len u64) -> string`：单次 `recv(2)`，上限 `min(max_len, 16 MiB)`；EOF/`EAGAIN`/错误返回 `""` 并保留 `errno`；
- `recv_into(fd i64, h i64, off u64, len u64) -> i64`：零拷贝套接字读入，校验顺序与规则同 `read_into`（有效存活句柄与防溢出范围检查失败返回 `-1`/`EINVAL` 且缓冲不变，`len == 0` 返回 `0` 且不改 `errno`，`fd < 0` 返回 `-1`/`EBADF`），随后对 `h[off .. off+len)` 执行单次 `recv(2)`（flags 0）并重试 `EINTR`，`len` 上限 16 MiB；EOF 返回 `0`，错误（含非阻塞 `EAGAIN`）返回 `-1` 并保留 `errno`（`EAGAIN` 时 `errno = EAGAIN`），成功返回接收字节数；逻辑长度 `bytes.len(h)` 不变；
- `send_from(fd i64, h i64, off u64, len u64) -> i64`：零拷贝套接字写出，校验顺序与规则同 `read_into`，随后使用 `MSG_NOSIGNAL` 对 `h[off .. off+len)` 执行全量 `send(2)` 循环并重试 `EINTR`；部分写入/`EAGAIN` 语义与 `write_from`/`send` 相同，`send` 写出 0 字节且累计为 0 时设 `errno = EIO` 返回 `-1`；
- `local_port(fd i64) -> i64`：`getsockname` 返回主机字节序 IPv4 端口，失败返回 `-1`；
- `set_reuseaddr(fd i64) -> bool`：设置 `SO_REUSEADDR=1`；
- `setsockopt(fd i64, level u32, optname u32, optval u32) -> i64`：调用 `setsockopt(2)` 设置套接字选项（`level=sol_socket()`，`optname` 支持 `so_reuseaddr()`/`so_reuseport()`/`so_keepalive()`，`optval` 仅允许 0/1）；成功返回 `0`，失败返回 `-1` 并保留 `errno`（`fd < 0` 或已关闭返回 `EBADF`，非法 level/optname/optval 返回 `EINVAL`，非 Linux 平台返回 `-1`/`ENOSYS`）；
- `socket_error(fd i64) -> i64`：`getsockopt(SO_ERROR)`，返回待处理错误号（`0` 表示已连接），`getsockopt` 失败返回 `-1`；
- `setsockopt_ip_mreq(fd i64, option u32, group_ip string, iface_ip string) -> i64`：设置 `IPPROTO_IP` IPv4 组播组成员关系（`option` 仅允许 `ip_add_membership()`/`ip_drop_membership()`），复用既有 `inet_pton` 点分十进制解析构造 `struct ip_mreq`（`group_ip` 为组地址，`iface_ip` 为接口地址，`0.0.0.0` 表示 `INADDR_ANY`）；成功返回 `0`，失败返回 `-1` 并保留 `errno`（`fd < 0` 或已关闭返回 `EBADF`，非法 option 或非法/内嵌 NUL/超长地址返回 `EINVAL`，内核错误如重复加入 `EADDRINUSE`、未加入即离开 `EADDRNOTAVAIL`、接口不存在 `ENODEV` 原样保留；非 Linux 平台返回 `-1`/`ENOSYS`）；
- `setsockopt_ip_u8(fd i64, option u32, value u32) -> i64`：设置 `IPPROTO_IP` 单字节组播选项（`option` 仅允许 `ip_multicast_ttl()`/`ip_multicast_loop()`，`value` 必须在 `0..255`）；成功返回 `0`，失败返回 `-1` 并保留 `errno`（`fd < 0` 或已关闭返回 `EBADF`，非法 option 或 `value > 255` 返回 `EINVAL`；非 Linux 平台返回 `-1`/`ENOSYS`）；
- `getsockopt_ip_u8(fd i64, option u32) -> i64`：读取 `IPPROTO_IP` 单字节组播选项（`ip_multicast_ttl()`/`ip_multicast_loop()`）并返回 `0..255`；失败返回 `-1` 并保留 `errno`（`fd < 0` 或已关闭返回 `EBADF`，非法 option 返回 `EINVAL`；非 Linux 平台返回 `-1`/`ENOSYS`）；Linux 内核对非零 `IP_MULTICAST_LOOP` 读回归一化为 `1`；
- `shutdown(fd i64, how u32) -> bool`：`shutdown`（`0`=读、`1`=写、`2`=双向），失败返回 `false`。

事件掩码语义（始终为水平触发 level-triggered）：

- 输入 `events` 位：`1` = 可读（映射为 `EPOLLIN`），`2` = 可写（映射为 `EPOLLOUT`）；其余位忽略；
- 输出掩码位：`1` = `EPOLLIN`，`2` = `EPOLLOUT`，`4` = `EPOLLERR | EPOLLHUP | EPOLLRDHUP`，其余情况为 `0`（anio 层另增的定时器事件位 `8` 不在此运行时中实现）。

## `std.coro`

自研无栈协程状态抽象层（不占用 C 栈，每个协程是显式状态机 + 有界槽位）：

- `new(initial_state, slots) -> i64`：创建协程状态句柄，`slots` 上限 256；
- `state(h) -> i64`、`set_state(h, next_state)`：读取/切换续体状态（yield 点）；
- `slot_get(h, idx) -> i64`、`slot_set(h, idx, value)`、`try_slot_set(h, idx, value) -> bool`：保存跨 yield 的 i64 状态变量；
- `done(h) -> bool`、`set_done(h, flag)`：完成标记；
- `free(h)`：释放状态句柄，runtime 带 magic 校验与槽位越界检查。

用户函数作为 `step` 状态机按 `state` 执行一段并切换状态，配合 `std.async` 的平台就绪事件与 `std.sched` 调度器即可做协作式任务循环；无栈、无外部协程库依赖。`coro.*` 运行时带线程局部存活表，伪造/陈旧句柄在解引用前被拒绝（`state` 返回 `-1`、`done` 返回 `true`、`slot_get` 返回 `0`、`free` 为安全空操作）。后续编译器可把 `yield` 语法糖降低到该状态机 ABI。

### `coro` / `yield` 语法糖

除手动 `std.coro` 状态机 API 外，AnLang 前端/导入展开层提供线性生成器语法糖；`(coro ...)` 可在入口文件（无需 import）和导入模块顶层声明：

```lisp
(coro gen
  (params (n u16))
  (ret i32)
  (yield i32)
  (effects alloc)
  (let base (cast wrap i32 n))
  (yield (add base (const i32 10)))
  (set base (add base (const i32 1)))
  (yield base)
  (return (add base (const i32 5))))
```

编译器自动生成四个普通函数：

- `gen_new(params...) -> i64`：创建类型化状态句柄，把参数写入对应宽度/对齐的槽位；
- `gen_next(h i64) -> SCALAR | (result T)`：恢复并执行到下一个 `yield` 或 `return`，返回声明标量类型值；当 `ret` 为 `(result T)` 时返回 `(result T)`，`yield` 值包装为 `(result.ok v)`，`return` 自动包装 `(result.ok ...)`；协程体内的 `(result.ok ...)`/`(result.err (result T))`/`(try EXPR)` 将 `ok` 载荷绑定为标量槽位继续，`err` 置完成标记并返回错误结果；
- `gen_done(h i64) -> bool`：是否已完成；
- `gen_free(h i64)`：释放句柄。

当前语法糖范围与限制：

- 支持全部 Copy 标量宽度 `u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`/`bool` 与浮点标量 `f32`/`f64` 作为参数、`yield`、返回值与局部变量（`ret` 与 `yield` 类型必须一致，含 `f32`≠`f64`/`f32`≠`i32` 报 `E_TYPE_MISMATCH`；非 Copy 标量参数/返回/yield/局部以 `E_UNSUPPORTED` 拒绝，值类型不匹配以 `E_TYPE_MISMATCH` 拒绝）；
- 按类型分槽：参数与局部变量按类型分配 1/2/4/8 字节宽、自然对齐的槽位（描述符 `c`/`B`/`b`/`h`/`H`/`i`/`I`/`l`/`L`/`f`/`d`/`s`，`coro.slot_type` 返回 1..12；`f32`=4/4、`f64`=8/8 按 IEEE-754 位模式原样往返，NaN/Inf/-0.0 保持位模式；`s`=string=16/8 owned `{ptr,len}` 槽位，仅在 `(ret (result string))`+`(yield string)` 协程启用，`slot_set_typed ... string` 复制替换、`slot_get_typed ... string` 移出、`set_done`/`free` 释放缓冲并支持线性 move 检查），展开器使用 `coro.new_typed`（描述符串）与 `coro.slot_get_typed`/`coro.slot_set_typed`；运行时句柄头/槽位描述符布局与 LLVM `%anl.coro.state`/`%anl.coro.slot` 结构体一致，`coro.slot_type`/`coro.slot_width`/`coro.slot_align`/`coro.slot_offset`/`coro.data_offset`/`coro.data_size` 查询布局；旧 `coro.new`/`coro.slot_get`/`coro.slot_set` 保持全 `i64` 兼容语义（详见 `docs/COROUTINES.md`）；
- 支持 `let`、`set`、`yield`、`return`、`break`/`continue`、`if`/`while`、`for`（`u32`/`u64` 循环变量）、`loop`（嵌套/`break`/`continue`/`yield`）、独立 `call`/`call.trait`/`call.fn` 与 `print`/`println`/`eprint`/`eprintln` 语句与 `match` 语句（bool/整数/通配/绑定/const 字面量以及 result/enum/struct 模式；分支体可为 `(do ...)` 或单条语句），并支持任意嵌套的 `yield` 与跨状态保持；
- 局部变量按分支作用域分配独立槽位（同名变量可在不同 `if`/`for`/`loop`/`match` 分支重复声明），`yield` 后从类型化槽位恢复；`for` 循环变量与 `match` 绑定同样跨 `yield` 保持；
- 不支持的语句（如 `unsafe`、嵌套 `coro`、`drop`）给稳定 `E_UNSUPPORTED`；`match` 语句支持与普通函数一致的 result/enum/struct 模式（Copy 标量载荷/字段绑定按 typed slot 跨 yield 保持，穷尽/重复/不可达/类型诊断一致），标量协程中的字符串/结构体/聚合/引用/指针槽位与非 Copy 标量绑定仍不支持并报稳定 `E_UNSUPPORTED`；字符串协程支持线性 owned `string` 槽位（`let`/`set`/`yield`/`return`/`result`/`try` 跨 yield 保持，移动后复用报 `E_INIT_READ [V1] use of moved local`，混合类型/非法描述符/越界/重复 free 返回安全哨兵）；`(try ...)` 仅允许在协程体内使用（协程外报 `E_UNSUPPORTED`），非 result 操作数、标量返回协程、跨 yield 错误传播、嵌套 coro 等给稳定诊断；result 返回协程可与协程 match 模式共存；上限 512 状态/256 槽位/32 参数；
- 测试：`make coro-string-test`（`tests/coro_string_slots_smoke.py`，`CORO_STRING_OK`）覆盖 `(ret (result string))`+`(yield string)` 字符串参数/局部/yield/return/result/try、空串与 1 KiB 边界、`'s'` 描述符/类型 12/16 对齐 8/确定性偏移、move 语义与 `set_done`/`free` 清理、混合类型/非法描述符/越界/重复 free 运行时负例、use-after-move 跨 yield 负例、导入模块、LLVM 字符串运行时 lowering 与解释器/原生/ASan/LSan 对拍；`make coro-float-test`（`tests/coro_float_smoke.py`）覆盖 `f32`/`f64` 参数/返回/yield/局部、分支局部跨 yield 保持、IEEE-754 位模式往返（NaN/Inf/-0.0）、描述符/类型编码/布局、导入模块、LLVM `bitcast` lowering、稳定负例与解释器/原生/ASan/LSan 双后端；`make coro-typed-test`（`tests/coro_typed_smoke.py`）覆盖全部整数/bool Copy 标量宽度/边界值、类型化槽位布局与类型不匹配/越界/无效描述符、`loop`、导入模块、LLVM 结构体/签名检查、稳定负例与解释器/原生/ASan/LSan 双后端；`make coro-entry-test`（`tests/coro_entry_smoke.py`）覆盖入口文件 coro、`for`/`match`/调用语句、`yield` 值传递、分支局部作用域、伪造/已释放句柄、负例与解释器/原生/ASan 双后端；`make coro-match-test`（`tests/coro_match_smoke.py`）覆盖协程 `match` 的 result/enum/struct 模式、嵌套/绑定/通配、跨 `yield` 槽位保持、稳定负例与解释器/原生/ASan/LSan 双后端；`make coro-try-result-test`（`tests/coro_try_result_smoke.py`）覆盖协程 Result/`(try ...)` 错误传播、`(result.ok ...)`/`(result.err ...)`、跨 `yield` 错误终止与调度器隔离、match 共存、稳定负例与解释器/原生/ASan/LSan 双后端；`make coro-yield-test` 覆盖导入模块 coro。

实现位于导入展开阶段，把 `coro` 声明降级为调用 `coro.*` 状态运行时，不引入 C 栈切换；入口文件与导入模块共享同一展开器。

## `std.sched`

基于平台异步循环的协作式无栈协程调度器（`std.coro` 状态机 + `std.async` 事件循环）。调度器拥有协程句柄、稳定任务 id、任务状态、等待条件（句柄读写就绪与单调时钟截止时间）、公平就绪 FIFO、取消/完成/释放与截止时间超时策略；平台循环（`std.async`，Linux 默认 epoll，可通过 `ANLANG_ASYNC_BACKEND` 或配置文件选择 `io_uring`，保留未来 `kqueue`/`IOCP` provider 槽位）负责就绪等待与阻塞超时，本模块不复制 epoll/io_uring 系统调用或轮询实现。

- 边界与 anio op model：遵循 RFC Antruly/anio#6 与 anio `docs/STDLIB_CONTRACT.md`。上游 anio 的 op-id/完成队列/取消/截止时间模型已通过 vendored `std.anio` 快照（`245d051`）暴露 `op_*`、`completion_*` 与 `err_timeout()` 表面。本调度器保持任务状态、确定性取消与 `err_timeout() == 110` 语义：在 `anio` provider 下，等待定时/截止时间的任务通过 `std.anio.op_begin` 创建 pending op（kind=2，稳定 token 为任务句柄，deadline 为绝对单调毫秒截止时间的相对差并夹取到安全上界），`run_once` 在 `std.anio.poll` 后读取完成队列，以 token 匹配任务槽并把 op 完成（含 deadline 超时 error=110）转为任务的 `timed_out` 唤醒，随后 `clear_completions`；任务取消/完成/释放/调度器释放通过 `std.anio.op_cancel` 确定性取消仍 pending 的 op（已完成/已复用 id 安全忽略）。IO 就绪仍经 `std.async.add/remove`（在 anio provider 下为 `std.anio.add_fd/remove_fd` 的稳定句柄 token）并在 `poll` 返回后按 ready token 派发；在 `epoll`/`io_uring` 回退 provider 上保持原有 `std.async` 循环与单调时钟合并到期路径。协作式调度与公平性策略仍留在标准库。
- 句柄与生命周期：`new() -> i64`（effects: io alloc）创建调度器及其 `std.async` 循环，provider 选择沿用 `std.async`（未知/不可用 provider 返回 0，不静默回退）；`free(h) -> bool` 注销所有等待、释放全部协程状态并关闭循环；成功后保留 128 字节无效墓碑头（magic=0），因此重复释放或对已释放句柄的查询/取消/调度调用确定性返回 `false`/`0`/`-1` 而不发生 use-after-free。
- 任务句柄为 `(generation << 16) | (slot + 1)` 的正 `i64`，绝不重用；任务表初始 64 槽、按需倍增到上限 16384 槽；就绪队列为 `bytes` 缓冲中的 FIFO（head/len 线性区间，满时压缩或倍增，上限 16384）。
- 状态常量（无效果）：`state_free() = 0`（未知/空闲）、`state_ready() = 1`、`state_waiting_io() = 2`、`state_waiting_timer() = 3`、`state_running() = 4`、`state_done() = 5`、`state_cancelled() = 6`；`err_timeout() -> i64` 返回稳定超时码 `110`；`max_tasks() = 16384`、`header_len() = 128`、`slot_size() = 64`。
- 任务 API（均含 `(doc ...)`，触碰状态/循环/分配的函数声明 `(effects io alloc)`）：
  - `add(h i64, coro i64) -> i64`：接管无栈协程句柄并作为就绪任务追加到公平队列尾；拒绝无效/已完成/重复的协程句柄、表满或分配失败时返回 0（失败时调用者仍拥有 coro）。
  - `task_state(h, task) -> u32`（无效返回 0）、`task_coro(h, task) -> i64`（活动任务拥有的协程句柄，终态/无效返回 0）、`task_result(h, task) -> i64`（完成结果，其他返回 0）、`task_timed_out(h, task) -> bool`（最近一次是否被定时器截止唤醒）。
  - `wait_read(h, task, handle) -> bool`、`wait_write(h, task, handle) -> bool`、`wait_io(h, task, handle, events u32) -> bool`：仅运行中的任务可挂起；`events` 仅允许 `1=read`、`2=write`、`3=both`，`handle` 必须为正；经 `std.async.add` 注册就绪，拒绝同一句柄的重复并发注册，失败时不改变任务状态；成功进入 `waiting_io`。
  - `wait_timer(h, task, delay_ms u64) -> bool`、`wait_deadline(h, task, deadline_ms u64) -> bool`：挂起到相对/绝对单调毫秒截止时间（`0` 视为立即到期，`delay_ms` 使用饱和加法）；进入 `waiting_timer`；无需每任务 timerfd，截止时间与 `wait` 超时合并驱动，取得最早截止时间并限制平台 `wait` 的阻塞时长；在 `anio` provider 下同时创建带稳定任务 token 与截止时间的 `std.anio` op（超大延迟夹取到安全上界，op 分配失败时回退到单调时钟合并路径）。
  - `cancel(h, task) -> bool`：将活动任务（ready/waiting/running）确定性转为 `cancelled`：注销循环等待、从就绪队列移除、释放协程状态并减少活动计数；未知/终态/重复取消返回 `false` 且不修改状态。终态记录保留到 `release` 或调度器 `free`。
  - `complete(h, task, result) -> bool`：将活动任务转为 `done` 并记录 `i64` 结果，清理语义同 `cancel`；未知/终态返回 `false`。
  - `release(h, task) -> bool`：仅释放 `done`/`cancelled` 槽位并推进世代号，之后旧任务句柄永久失效；活动/未知/重复释放返回 `false`。
  - `active_count(h) -> u64`（ready/waiting/running 活动任务数）、`ready_count(h) -> u64`（当前就绪 FIFO 长度）。
- 调度 API：
  - `run_once(h i64, timeout_ms i64, step (fn (params i64 i64) (ret unit) (effects io alloc))) -> i64`：`step(sched, task)` 由调用者提供；有就绪任务时仅在存在 IO 等待时（`anio` provider 下总是非阻塞 `poll` 以推进 op 截止时间）非阻塞轮询平台循环并恢复队首任务；无就绪任务时调用平台 `wait`，超时取 `timeout_ms` 与最早定时截止时间的最小值（`timeout_ms < 0` 阻塞到事件或最近截止时间，`0` 非阻塞）。就绪 IO 事件会先注销该句柄等待并把任务追加到就绪队尾；到期定时器任务（`anio` provider 下为完成队列中的 deadline op，`err_timeout()==110`）置 `timed_out` 标志并追加队尾。恢复前任务状态为 `running`；`step` 返回后若协程 `done` 为真则自动完成（result 0），若仍为 `running` 则视作让出并重新追加队尾，若进入等待/完成/取消则不再入队。返回 `1` 表示恢复了 1 个任务，`0` 表示空闲/超时（无活动任务时立即返回 0 不阻塞），`-1` 表示调度器无效或平台 `wait` 错误。
  - `run_until_idle(h, step) -> i64`：以 `timeout_ms = 0` 反复 `run_once` 直到返回 0，返回恢复的任务步数（无效/错误返回 `-1`）；等待中的 socket/timer 任务保持活动但不再阻塞该调用。
- 公平性与饥饿上界：就绪队列严格 FIFO，任务让出或事件/定时器唤醒都追加到队尾；N 个持续可运行任务中每个任务在每 N 步内至少获得一次恢复机会；取消就绪任务会立即从队列移除，避免陈旧条目占用队列。
- 安全边界：`std.sched` 为纯 AnLang，不使用 `unsafe`/`ptr.*`；调度器句柄校验 magic/version/长度/容量/计数一致性，任务句柄校验槽位、占用状态与世代号；`std.coro`、`std.net` 与 `std.async` timerfd 句柄在 runtime 增加线程局部存活表，关闭/陈旧/伪造句柄在解引用前安全返回失败哨兵（对已关闭 socket 注册就绪返回 `false` 而不崩溃）；超时/截止时间计算对无符号溢出做饱和与 `i64` 上界夹取。
- 测试：`make async-anio-test` 覆盖 `std.async` 的 `anio` provider（选择/回退、loop/ready/fd/timer、错误码）与 `std.sched` 在 `anio` 下的核心状态/截止时间 110/取消/多任务等待/IO 取消/echo server（解释器/原生双后端 + `anio` 与 epoll 回退）；`make coro-sched-test` 覆盖解释器/原生双后端与 epoll/io_uring provider 双后端：单线程协程 echo server（两个并发客户端）、多任务同时等待 socket 与定时器、等待任务取消清理与已关闭 socket 注册失败、无效/重复取消/释放/伪造句柄、公平轮转与饥饿上界、固定流程槽位复用/重建 churn 与 ASan/LSan 泄漏检查、以及 1k/10k 切换微基准（原生计时，解释器做小规模切换一致性验证）。

## `std.codec` 补充

- `url_encode(s)`：RFC3986 unreserved 集合的 percent-encoding；
- `url_decode_or(s, fallback)`：解码 `%XX` 与 `+`(空格)，非法转义返回 fallback。

- `base64url_encode(s)` / `base64url_decode_or(s, fallback)`：RFC4648 base64url（无 padding 输出，解码兼容可选 padding）。

## `std.tls`

基于 OpenSSL libssl/libcrypto（运行时 dlopen 动态加载 `libssl.so.3/.4/.so` 与 `libcrypto.so.3/.4/.so`，无编译期头文件依赖）的安全 TLS 客户端/服务端与 X.509 封装。句柄均为不透明 `i64`，运行时不向 AnLang 暴露任何 SSL/X509/EVP 原始指针：

- 传输 API：
  - `connect(host, port, timeout_ms) -> i64`：默认系统 CA + hostname 校验，设置 SNI；
  - `connect_with_ca(host, port, timeout_ms, ca_file) -> i64`：显式 CA 文件 + hostname 校验；
  - `connect_insecure(host, port, timeout_ms) -> i64`：显式关闭证书/hostname 校验（仅测试/受控环境）；
  - `connect_ex(host, port, timeout_ms, ca_file, verify, alpn) -> i64`：额外支持逗号分隔 ALPN 列表（如 `h2,http/1.1`）；非空 ALPN 为严格模式，服务端未协商出协议时握手失败；
  - `listen(host, port, backlog, cert_file, key_file) -> i64`、`listen_alpn(..., alpn) -> i64`、`accept(listener, timeout_ms) -> i64`：TLS 服务端；ALPN 按服务端偏好列表选择，无交集时发送 fatal `no_application_protocol` 告警使握手失败；`accept` 的 `timeout_ms < 0` 阻塞，`>= 0` 为 poll 超时；`timeout_ms > 0` 同时作为 TLS 握手阶段的 socket 读写超时，超时返回 `0`/`last_error()==6` 并释放临时 SSL 与 socket；监听器持有共享 `SSL_CTX` 并启用服务端会话票据/缓存，可顺序 `accept` 多个客户端（客户端可并发排队）；`close(listener)` 后已接受连接仍有效；
  - 服务端 SNI 多证书与 mTLS：`listen_add_sni(listener, hostname, cert_file, key_file) -> bool`、`server_ctx_add_sni(ctx, hostname, cert_file, key_file) -> bool` 为监听器/逐步服务端上下文注册 SNI 证书覆盖（精确主机名大小写不敏感，或单标签通配符 `*.domain.tld` 且后缀至少两个标签；无 SNI 或未匹配时回退默认证书）；需在 `accept`/`server_new` 之前调用；重复模式、非法主机名、不存在的证书/私钥、证书与私钥不匹配、伪造/已关闭句柄返回 `false` 与 `invalid_argument`；`listen_set_client_ca(listener, ca_file, require) -> bool`、`server_ctx_set_client_ca(ctx, ca_file, require) -> bool` 请求并按 CA PEM 校验客户端证书（`require=true` 时缺失/不受信/错误证书导致握手失败，`require=false` 时客户端证书可选但仍会校验已提供的证书），CA 文件加载失败或伪造句柄返回 `false` 与 `invalid_argument`；客户端证书校验失败在 `accept` 返回 `0`/`last_error()==5`（`verify_failed`），逐步握手返回空串/`last_error()==5`；未实现 SNI 证书 SAN 一致性强制或基于 SNI 的动态 CA；
  - 对端证书查询：`peer_cert_subject(h) -> string`（OpenSSL oneline DN）、`peer_cert_cn(h) -> string`（subject CN）、`peer_cert_verified(h) -> bool`（启用对端校验且对端证书存在、链校验结果为 0 时为 true）；无对端证书、未启用校验或无效/已关闭句柄返回空串/`false`；
  - `send(h, data, timeout_ms) -> i64`、`recv_or(h, max_len, timeout_ms, fallback)`、`recv`、`close(h)`：`send`/`recv` 单次上限 1 MiB，`timeout_ms > 0` 时对底层 socket 应用 SO_SNDTIMEO/SO_RCVTIMEO；`close` 对已关闭/伪造句柄安全无操作；
  - 连接信息：`version(h) -> string`（如 `TLSv1.3`）、`cipher(h) -> string`、`alpn_selected(h) -> string`、`session_reused(h) -> bool`；无效/已关闭句柄返回空串/`false`；
  - 会话与阻塞复用钩子：`connect_session(host, port, timeout_ms, ca_file, verify, alpn, ticket) -> i64` 在阻塞握手前提供 `session_ticket(h)` 保存的不透明会话数据以尝试复用；逐步连接使用 `session_set(h, ticket) -> bool` 在首次 `handshake_step` 之前提供同一 ticket（已开始/畸形返回 false 与 `invalid_argument`）；`session_ticket(h) -> string` 对阻塞/逐步连接均可序列化当前会话（TLS 1.3 需先通过 `recv`/`read_step` 处理 NewSessionTicket，否则可能为空）；`session_reused(h)` 报告实际是否复用（客户端与服务端均可用：阻塞监听器与逐步 `server_ctx_new` 共享各自 `SSL_CTX` 并启用服务端会话票据/缓存）；`sni(h) -> string` 返回连接关联的 SNI（服务端为客户端提供的主机名，客户端为配置主机名，缺失/无效为空）；畸形 ticket 返回 `invalid_argument`；
  - 逐步握手（memory BIO，调用方拥有传输）：`client_new(host, ca_file, verify, alpn) -> i64` 创建客户端且不发起 socket IO，设置 SNI 与 hostname 校验（`verify=true`），`ca_file` 为空时使用系统 CA，非空 ALPN 为严格列表；`server_ctx_new(cert_file, key_file, alpn) -> i64`、`server_ctx_free(ctx)`、`server_new(ctx) -> i64` 提供共享 `SSL_CTX`（引用计数：释放 ctx 后已创建连接仍有效；共享 ctx 也用于服务端会话票据/恢复）；
  - 逐步线协议与所有权：`handshake_step(h, in_bytes) -> string` 将调用方从对端收到的原始 TLS 字节送入 memory BIO 并返回需写回对端的 TLS 字节（可为空；客户端首次以空串调用生成 ClientHello）；调用方循环直到 `handshake_done(h) -> bool` 为真或 `last_error()!=0`；需要更多对端输入（WANT_READ/WANT_WRITE）时返回空串且 `last_error()==0`；失败时仍返回可能产生的 alert 字节并设置错误码（4 `handshake_failed`、5 `verify_failed`、6 `timeout`）；`read_step(h, in_bytes) -> string` 在握手完成后送入对端 TLS 记录并返回解密应用明文（空串且 `last_error()==0` 表示需更多输入，7 `peer_closed` 为 close_notify，8 `io_failed` 为致命/解密错误）；`write_step(h, data) -> string` 返回待发送的 TLS 记录密文（前置任何待发协议输出）；`take_out(h) -> string` 取走 `read_step` 期间产生的协议密文（如 KeyUpdate 响应）；单次 `handshake_step`/`read_step`/`write_step` 输入上限 1 MiB，累计输出上限 16 MiB；所有返回字符串为调用方拥有的新 AnLang 值，运行时复制后清零并释放临时 C 缓冲；`close` 对逐步/阻塞/监听/伪造句柄安全，释放前清零 pending 缓冲并释放 SSL/BIO 与 `SSL_CTX` 引用；连接与 ctx 句柄同样按线程局部 magic + 存活表校验；
  - 握手 deadline：`set_deadline(h, timeout_ms) -> bool` 为逐步连接设置 monotonic 截止时间（`timeout_ms < 0` 清除，`0` 立即过期，`>0` 毫秒预算）；`deadline_remaining(h) -> i64` 返回剩余毫秒（`-1` 无 deadline/无效，`0` 已过期）；每次 `handshake_step`/`read_step`/`write_step` 检查 deadline，过期返回空串、`last_error()==6` 并进入失败态；
  - 显式错误：`last_error() -> i64` 与 `error_name(code) -> string`，错误码：0 `ok`、1 `invalid_argument`、2 `runtime_unavailable`、3 `tcp_failed`、4 `handshake_failed`、5 `verify_failed`、6 `timeout`、7 `peer_closed`、8 `io_failed`；
  - 句柄存活表按线程局部 magic + 指针登记校验，关闭后/伪造句柄在解引用前安全返回失败；`SSL_CTX` 以引用计数包装，监听器关闭后已接受连接仍可安全使用。
- X.509 与 PEM/DER：
  - `cert_pem_to_der(pem)` / `cert_pem_to_der_or(pem, fallback)`、`cert_der_to_pem(der)`：CERTIFICATE PEM↔DER 转换（底层复用 `std.crypto.pem_*`）；
  - `cert_parse_pem(pem) -> i64`、`cert_parse_der(der) -> i64`、`cert_free(h)`：解析首张证书为不透明句柄，非法/DER 有多余尾随字节/运行时不可用返回 `0`；`cert_free` 可重复调用；
  - 字段访问：`cert_subject(h)`、`cert_issuer(h)`（OpenSSL oneline DN）、`cert_subject_cn(h)`、`cert_issuer_cn(h)`、`cert_serial_hex(h)`、`cert_sans(h)`（`DNS:x;IP:127.0.0.1;EMAIL:...;URI:...`）、`cert_dns_sans(h)`、`cert_sha256_fingerprint(h)`、`cert_key_algorithm(h)`、`cert_signature_algorithm(h)`；整数/布尔字段：`cert_not_before(h)`、`cert_not_after(h)`（Unix 秒）、`cert_is_ca(h)`、`cert_path_len(h)`、`cert_key_bits(h)`、`cert_version(h)`、`cert_san_count(h)`；无效/已释放句柄返回空串、`false` 或 `-1`（计数为 `0`）；
  - 公钥固定（SPKI）辅助：`cert_spki_sha256_hex(h)` / `cert_spki_sha256_hex_or(h, fallback)`、`cert_spki_sha512_hex(h)` / `cert_spki_sha512_hex_or(h, fallback)` 计算证书 SubjectPublicKeyInfo DER（而非整张证书；整证书指纹见 `cert_sha256_fingerprint`）的 SHA-256/SHA-512 小写十六进制 pin；`cert_spki_sha256_matches(h, pin_hex)` / `cert_spki_sha512_matches(h, pin_hex)` 使用常量时间比较（pin 需为小写十六进制）；无效/已释放句柄返回空串/`false` 或 fallback；多 pin/轮换策略由调用方管理；
  - 校验：`cert_verify_pem(leaf_pem, ca_pem, hostname, unix_time)`、`cert_verify_der(leaf_der, ca_der, hostname, unix_time)`、`cert_verify_chain_pem(leaf_pem, ca_pem, unix_time)`（不检查 hostname）；`unix_time < 0` 使用当前时间，否则用 `X509_VERIFY_PARAM_set_time` 在指定时间验证；leaf PEM 可包含后续中间证书，CA PEM 可包含多张信任锚；检查签名链、有效期、CA basicConstraints/pathLenConstraint，再通过 `X509_check_host`（OpenSSL SAN/CN 规则）与 `X509_check_ip_asc`（IP SAN）校验主机名；
  - 校验返回码：0 `ok`、1 `malformed`、2 `expired`、3 `not_yet_valid`、4 `hostname_mismatch`、5 `untrusted_chain`、6 `invalid_ca`、7 `bad_signature`、8 `runtime_unavailable`；`cert_error_name(code) -> string` 给出对应名称；
- 安全限制（明确声明，不构成生产 TLS 认证）：本切片 TLS/X.509 仅实现 OpenSSL provider：`ANLANG_TLS_BACKEND=mbedtls`（保留名，未接入）与未知名字均 fail-closed，不回退加载 OpenSSL——TLS/X.509 连接、监听、逐步握手与证书解析返回失败（`last_error()==2` 即 `runtime_unavailable`，`errno=ENOSYS` 表示保留后端/`EINVAL` 表示未知名字），证书校验返回 `8`（`runtime_unavailable`），测试见 `make tls-test`/`make provider-conformance-test`；阻塞 socket 传输与 memory BIO 逐步传输均可用，逐步 API 由调用方驱动传输（可配合 `std.net`、事件循环或自行接入 `std.anio`），未内置自动 anio 驱动适配器；不提供自动进程级客户端会话缓存（使用显式 `session_ticket`/`session_set`/`connect_session` 钩子与服务端共享 ctx 的票据复用）；SNI 多证书按精确主机名或单标签通配符选择并回退默认证书，不强制校验证书 SAN 与 SNI 一致，需调用方提供匹配证书；mTLS 使用 OpenSSL 握手的链/CA 校验（`require=false` 可选客户端证书），未实现 OCSP/CRL 吊销检查、Certificate Transparency、应用层 EKU/purpose 强制（除链、basicConstraints/pathLen、有效期、hostname 外）；句柄存活表与 `last_error` 为线程局部，不支持跨线程共享同一监听器/上下文/连接句柄；阻塞服务端通过 `accept` 循环顺序服务多个客户端（并发客户端在 TCP backlog 排队），逐步服务端可在同一线程交错驱动多个 `server_new` 连接，未内置线程池或多线程 accept 调度；密码学强度与协议版本策略依赖系统 OpenSSL 安全级别默认值；Windows 上 TLS/X.509 仍为 `ENOSYS` 桩；运行时临时明文、协议输出与 ALPN 缓冲在释放前用 `OPENSSL_cleanse` 或易失清零，但 AnLang 字符串不可变且没有安全擦除，返回的 session ticket/明文及密钥/口令字符串的清零由调用方和 OpenSSL 内部策略负责（可变 `bytes` 缓冲可用 `std.crypto.zeroize_bytes`，不要将长期密钥放入可观测字符串）；SPKI pin 仅绑定公钥，不替代完整证书链/主机名校验；测试覆盖（`make tls-next-test`、`make tls-handshake-test`、`make tls-server-suite-test`、`make crypto-safe-test`）使用本地临时自签测试证书验证正向与负向路径，不等同于生产安全审计。

## `std.sync`

基于 `sync.*` 内建原语的纯 AnLang 薄包装模块（无状态、无算法），提供原子操作、互斥锁、条件变量、线程标识与线程局部槽位：

- 内存序常量（无效果）：`order_relaxed() -> u32` 返回 0，`order_acquire()` 返回 1，`order_release()` 返回 2，`order_acq_rel()` 返回 3，`order_seq_cst()` 返回 4；
- 原子操作（句柄 `i64`，`order u32`）：
  - `atomic_new_u64(v u64) -> i64`、`atomic_new_u32(v u32) -> i64`（`alloc task`，失败返回 0）；
  - `atomic_free(h i64) -> bool`（`alloc task`，无效或已释放返回 `false`）；
  - `atomic_load_u64/u32(h, order)`；`atomic_store_u64/u32(h, v, order) -> bool`；`atomic_add_u64/u32(h, delta, order) -> 旧值`；`atomic_sub_u64/u32(h, delta, order) -> 旧值`（u32 按 u32 回绕）；`atomic_cas_u64/u32(h, expected, desired, order) -> bool`（`task`）；
- 互斥锁：`mutex_new() -> i64`（`alloc task`）；`mutex_lock(h) -> bool`、`mutex_try_lock(h) -> bool`、`mutex_unlock(h) -> bool`（`task`，非递归，同线程重入返回 `false`）；`mutex_free(h) -> bool`（`alloc task`，加锁中拒绝释放）；
- 条件变量：`condvar_new() -> i64`（`alloc task`）；`condvar_wait(cv i64, m i64) -> bool`（`task`，调用者须持有 `m`，`cv` 在前）；`condvar_signal(cv) -> bool`、`condvar_broadcast(cv) -> bool`（`task`）；`condvar_free(cv) -> bool`（`alloc task`，有等待者时拒绝释放）；
- 线程上下文：`thread_id() -> u64`（无效果，主线程为 1）；`tls_get(slot u32) -> u64`（`task`，越界返回 0）；`tls_set(slot u32, value u64) -> bool`（`task`，越界返回 `false`）；
- 效果：调用者须在函数签名中声明覆盖的 `alloc`/`task` 效果，否则触发 V11 `E_EFFECT_MISMATCH`；
- `sync.raw_*` 原始内存原子操作（`raw_load_*`、`raw_store_*`、`raw_add_*`、`raw_sub_*`、`raw_cas_*`）需要 `unsafe` 与 RAW_MEMORY 原始指针；该子集在 v1 中未开放（原始指针表面已落地，见 [RAW_MEMORY.md](https://github.com/Antruly/AnLangCode/blob/main/docs/RAW_MEMORY.md)），留待后续启用。

## `std.http1`（HTTP/1.1）

基于 vendored 自 [Antruly/anhttp1](https://github.com/Antruly/anhttp1) 的实现（`lib/vendor/anhttp1/`，由 `scripts/vendor_anhttp1.sh` 同步；薄适配层 `lib/std/http1.anl` 由 `scripts/gen_std_adapter.py` 生成）。导出函数/类型/常量保持 vendor 模块原名、签名与 effects；`parse_result`、`parse_options`、`chunked_result` 等结构体在适配层重声明并在调用边界转换。

- 覆盖 `anhttp1` 全部非 `main` 模块：160 个函数、13 个类型（由 `scripts/gen_std_adapter.py` 生成适配层）。

### 模块 `model.anl`

- 类型：`parse_result`、`parse_options`、`chunked_result`
- `status_partial() -> i64`（effects: 无）
- `status_complete() -> i64`（effects: 无）
- `status_error() -> i64`（effects: 无）
- `err_none() -> i64`（effects: 无）
- `err_method() -> i64`（effects: 无）
- `err_target() -> i64`（effects: 无）
- `err_version() -> i64`（effects: 无）
- `err_status() -> i64`（effects: 无）
- `err_newline() -> i64`（effects: 无）
- `err_header_name() -> i64`（effects: 无）
- `err_header_value() -> i64`（effects: 无）
- `err_too_many_headers() -> i64`（effects: 无）
- `err_content_length() -> i64`（effects: 无）
- `err_transfer_encoding() -> i64`（effects: 无）
- `err_content_length_and_transfer_encoding() -> i64`（effects: 无）
- `err_transfer_encoding_http10() -> i64`（effects: 无）
- `err_host() -> i64`（effects: 无）
- `err_chunked() -> i64`（effects: 无）
- `error_is_framing(code: i64) -> bool`（effects: 无）
- `error_message(code: i64) -> string`（effects: 无）
- `body_empty() -> u64`（effects: 无）
- `body_length() -> u64`（effects: 无）
- `body_chunked() -> u64`（effects: 无）
- `body_close() -> u64`（effects: 无）
- `default_options() -> parse_options`（effects: 无）
- `make_result(st: i64, er: i64, mo: u64, ml: u64, to: u64, tl: u64, ro: u64, rl: u64, minor: u64, code: u64, head: u64, bk: u64, bl: u64, hc: u64) -> parse_result`（effects: 无）
- `partial_result() -> parse_result`（effects: 无）
- `error_result(er: i64) -> parse_result`（effects: 无）
- `header_count(hdrs: i64) -> u64`（effects: alloc）
- `header_line_off(hdrs: i64, i: u64) -> u64`（effects: alloc）
- `header_name_off(hdrs: i64, i: u64) -> u64`（effects: alloc）
- `header_name_len(buf: string, hdrs: i64, i: u64) -> u64`（effects: alloc）
- `header_name(buf: string, hdrs: i64, i: u64) -> string`（effects: alloc）
- `ows_byte(c: u8) -> bool`（effects: 无）
- `header_value(buf: string, hdrs: i64, i: u64) -> string`（effects: alloc）

### 模块 `scan.anl`

- `is_digit(c: u8) -> bool`（effects: 无）
- `is_tchar(c: u8) -> bool`（effects: 无）
- `is_target_char(c: u8) -> bool`（effects: 无）
- `is_value_char(c: u8) -> bool`（effects: 无）
- `is_ows(c: u8) -> bool`（effects: 无）
- `lower(c: u8) -> u8`（effects: 无）
- `mask_value_bad(x: u8x16) -> u32`（effects: 无）
- `mask_value_stop(x: u8x16) -> u32`（effects: 无）
- `mask_target_bad(x: u8x16) -> u32`（effects: 无）
- `mask_token_fast_bad(x: u8x16) -> u32`（effects: 无）
- `mask_colon(x: u8x16) -> u32`（effects: 无）
- `mask_cr(x: u8x16) -> u32`（effects: 无）
- `mask32_value_bad(x: u8x32) -> u32`（effects: 无）
- `mask32_value_stop(x: u8x32) -> u32`（effects: 无）
- `mask32_name_good(x: u8x32) -> u32`（effects: 无）
- `mask32_non_tchar(x: u8x32, tbl_lo: u8x32, tbl_hi: u8x32) -> u32`（effects: 无）
- `mask32_target_bad(x: u8x32) -> u32`（effects: 无）
- `mask32_cr(x: u8x32) -> u32`（effects: 无）
- `scan_token_slow(b: string, i: u64) -> u64`（effects: 无）
- `scan_token(b: string, i: u64) -> u64`（effects: 无）
- `scan_target(b: string, i: u64) -> u64`（effects: 无）
- `scan_value_tail(b: string, i: u64) -> u64`（effects: 无）
- `scan_method(b: string, i: u64) -> u64`（effects: 无）
- `scan_value(b: string, i: u64) -> u64`（effects: 无）
- `scan_ows(b: string, i: u64) -> u64`（effects: 无）
- `trim_ows_end(b: string, s: u64, e: u64) -> u64`（effects: 无）
- `ci_eq(buf: string, off: u64, len: u64, lit: string) -> bool`（effects: 无）
- `ci_eq_dash(buf: string, off: u64, len: u64, lit: string) -> bool`（effects: 无）

### 模块 `parse.anl`

- 类型：`one_header`、`header_block`、`fold_slow_out`、`slow_fold_out`、`step_out`、`fields_out`、`frame_out`
- `target_form_ok(buf: string, off: u64, len: u64) -> bool`（effects: 无）
- `crlf_at(b: string, pos: u64) -> i64`（effects: 无）
- `version_at(b: string, pos: u64) -> u64`（effects: 无）
- `status_at(b: string, pos: u64) -> u64`（effects: 无）
- `parse_one_header(buf: string, p: u64) -> one_header`（effects: 无）
- `fallback_header() -> one_header`（effects: 无）
- `crlf_u32(buf: string, ab: u64) -> bool`（effects: 无）
- `crlf_at_safe(buf: string, n: u64, ab: u64) -> bool`（effects: 无）
- `header_finish_hit(buf: string, p: u64, crel: u64, vrel: u64, qbase: u64, rel: u64, n: u64) -> one_header`（effects: alloc）
- `fast_header_full(buf: string, p: u64, n: u64, tbl_lo: u8x32, tbl_hi: u8x32) -> one_header`（effects: alloc）
- `fast_header_tail(buf: string, p: u64, n: u64, off: u64, sh0: u32, tbl_lo: u8x32, tbl_hi: u8x32) -> one_header`（effects: alloc）
- `make_header_block(k: i64, p: u64, c: u64, er: i64, cp: bool, cv: u64, tp: bool, tc: bool, hs: u64) -> header_block`（effects: 无）
- `name_all_tchar(buf: string, off: u64, len: u64) -> bool`（effects: 无）
- `name_is_content_length(buf: string, off: u64) -> bool`（effects: alloc）
- `name_is_transfer_encoding(buf: string, off: u64) -> bool`（effects: alloc）
- `value_is_chunked(buf: string, off: u64) -> bool`（effects: alloc）
- `fold_slow_one(buf: string, hno: u64, hnl: u64, hvo: u64, hvl: u64, ferr: i64, cl_present: bool, cl_val: u64, te_present: bool, te_chunked: bool, hosts: u64) -> fold_slow_out`（effects: alloc）
- `parse_headers_block_small(buf: string, pos: u64, max_headers: u64, hdrs: i64) -> header_block`（effects: alloc）
- `parse_headers_tail(buf: string, p0: u64, n: u64, max_headers: u64, hdrs: i64, cnt0: u64, fl0: u64, clv0: u64) -> header_block`（effects: alloc）
- `scan_header_cont(buf: string, p: u64, n: u64) -> u64`（effects: alloc）
- `fast_line_next(buf: string, ab: u64) -> u64`（effects: alloc）
- `slow_header_line(buf: string, p: u64) -> one_header`（effects: 无）
- `make_hb_flags(k: i64, pos: u64, cnt: u64, er: i64, fl: u64, cv: u64) -> header_block`（effects: 无）
- `finish_hb_len(hdrs: i64, k: i64, pos: u64, cnt: u64, er: i64, fl: u64, cv: u64) -> header_block`（effects: alloc）
- `slow_header_fold(buf: string, hdrs: i64, cnt: u64, fl0: u64, cl0: u64, hno: u64, hnl: u64, nextp: u64, n: u64) -> slow_fold_out`（effects: alloc）
- `fast_fold_candidate(buf: string, hdrs: i64, cnt: u64, fl0: u64, cl0: u64, hno: u64, hnl: u64, nextp: u64, n: u64) -> slow_fold_out`（effects: alloc）
- `fast_headers_run(buf: string, p0: u64, n: u64, max_headers: u64, hdrs: i64, cnt0: u64, tbl_lo: u8x32, tbl_hi: u8x32) -> step_out`（effects: alloc）
- `parse_headers_block(buf: string, pos: u64, max_headers: u64, hdrs: i64, tbl_lo: u8x32, tbl_hi: u8x32) -> header_block`（effects: alloc）
- `cl_digits_val(d: u64, l2: u64) -> u64`（effects: 无）
- `cl_fast(buf: string, off: u64, len: u64, bn: u64) -> u64`（effects: alloc）
- `parse_cl_value(buf: string, off: u64, len: u64) -> u64`（effects: alloc）
- `parse_te_list(v: string) -> u64`（effects: 无）
- `make_fields_out(err: i64, cp: bool, cv: u64, tp: bool, tc: bool, hs: u64) -> fields_out`（effects: 无）
- `scan_fields(buf: string, hdrs: i64, count: u64) -> fields_out`（effects: alloc）
- `make_frame_out(er_v: i64, k_v: u64, l_v: u64) -> frame_out`（effects: 无）
- `request_framing(ferr: i64, fl: u64, fclv: u64, minor: u64) -> frame_out`（effects: 无）
- `response_framing(ferr: i64, fl: u64, fclv: u64, minor: u64, status: u64, head: bool, connect: bool) -> frame_out`（effects: 无）
- `line_end(buf: string, i: u64, other: i64) -> i64`（effects: 无）
- `diag_crlf(buf: string, i: u64) -> bool`（effects: 无）
- `diag_version_ok(buf: string, i: u64) -> bool`（effects: 无）
- `diagnose_headers(buf: string, start: u64, max_headers: u64) -> i64`（effects: alloc）
- `diagnose_request(buf: string, max_headers: u64) -> i64`（effects: alloc）
- `diagnose_response(buf: string, max_headers: u64) -> i64`（effects: alloc）
- `crlfcrlf_after(buf: string, from: u64) -> bool`（effects: 无）
- `parse_request_with_impl(buf: string, hdrs: i64, last_len: u64, max_headers: u64) -> parse_result`（effects: alloc）
- `parse_response_impl(buf: string, hdrs: i64, max_headers: u64, head: bool, connect: bool) -> parse_result`（effects: alloc）

### 模块 `chunked.anl`

- 类型：`cstep`、`trailer_out`、`size_line`
- `chunked_more() -> i64`（effects: 无）
- `chunked_done() -> i64`（effects: 无）
- `chunked_invalid() -> i64`（effects: 无）
- `is_hex(c: u32) -> bool`（effects: 无）
- `hex_val(c: u32) -> u64`（effects: 无）
- `is_ows_u32(c: u32) -> bool`（effects: 无）
- `is_qdtext(c: u32) -> bool`（effects: 无）
- `is_qpair_char(c: u32) -> bool`（effects: 无）
- `is_tchar_u32(c: u32) -> bool`（effects: 无）
- `is_value_char_u32(c: u32) -> bool`（effects: 无）
- `make_cstep(ok_v: bool, st_v: u32, n_v: u64) -> cstep`（effects: 无）
- `step_ret(ok_v: bool, st_v: u32, n_v: u64) -> cstep`（effects: 无）
- `step_size_a(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `step_ext_name(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `step_ext_val_a(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `step_ext_val_b(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `step_data_crlf(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `step_trailer(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `chunked_step(st: u32, n: u64, c: u32) -> cstep`（effects: 无）
- `chunked_new() -> i64`（effects: alloc） — Create a chunked decoder handle (consumes trailers).
- `chunked_keeping_trailers() -> i64`（effects: alloc） — Create a decoder that stops at the trailer section (pico consume_trailer=0).
- `chunked_free(dec: i64) -> unit`（effects: alloc）
- `chunked_in_data(dec: i64) -> bool`（effects: alloc） — Whether the decoder is currently inside chunk data.
- `make_chunked_result(st_v: i64, out_v: u64, rest_v: u64) -> chunked_result`（effects: 无）
- `store_decoder_state(dec: i64, st: u32, n: u64) -> unit`（effects: alloc）
- `is_common_tchar(c: u8) -> bool`（effects: 无）
- `try_trailer_line(view: string, p: u64, vlen: u64) -> u64`（effects: alloc）
- `fast_trailers_view(view: string, t0: u64, vlen: u64) -> trailer_out`（effects: alloc）
- `parse_size_word(view: string, off: u64) -> size_line`（effects: alloc）
- `copy_chunk_fast(buf: i64, dst: u64, src: u64, n: u64) -> bool`（effects: alloc）
- `chunked_decode(dec: i64, buf: i64, len: u64) -> chunked_result`（effects: alloc） — Decode a chunked body in place in a compact bytes buffer.
- `try_size_word(w: u64) -> u64`（effects: 无）
- `copy_chunk_offset(buf: i64, dst: u64, src: u64, n: u64) -> bool`（effects: alloc）
- `chunked_decode_at(buf: i64, in_off: u64, len: u64, out_off: u64) -> chunked_result`（effects: alloc） — Decode a fresh chunked body between non-overlapping buffer regions.

### 模块 `stream.anl`

- `stream_new(cap: u64) -> i64`（effects: alloc）
- `stream_free(h: i64) -> unit`（effects: alloc）
- `stream_bytes(h: i64) -> string`（effects: alloc）
- `stream_feed_request(h: i64, chunk: string, hdrs: i64) -> parse_result`（effects: alloc） — Append chunk bytes and parse the accumulated request head.
- `stream_feed_response(h: i64, chunk: string, hdrs: i64, head: bool, connect: bool) -> parse_result`（effects: alloc） — Append chunk bytes and parse the accumulated response head.

### 模块 `sha256.anl`

- `sha_k0(idx: u32) -> u32`（effects: 无）
- `sha_k1(idx: u32) -> u32`（effects: 无）
- `sha_k2(idx: u32) -> u32`（effects: 无）
- `sha_k3(idx: u32) -> u32`（effects: 无）
- `sha_k(idx: u32) -> u32`（effects: 无）
- `is_hex_nibble(v: u32) -> u32`（effects: 无）
- `sha_pad_byte(data: string, pos: u64, total: u64, block_end: u64, last_end: u64) -> u32`（effects: 无）
- `sha256_hex(data: string) -> string`（effects: alloc） — Pure-AnLang SHA-256 of a string, lowercase hex (64 chars).

### 模块 `api.anl`

- `parse_request(buf: string, hdrs: i64) -> parse_result`（effects: alloc） — Parse a request head from buf into hdrs (std.vec u32 line-start offsets, 1 per header).
- `parse_request_with(buf: string, hdrs: i64, opts: parse_options) -> parse_result`（effects: alloc） — Parse a request head with options: last_len resume hint and max_headers.
- `parse_response(buf: string, hdrs: i64, head_request: bool, connect_request: bool) -> parse_result`（effects: alloc） — Parse a response head. head_request/connect_request select RFC 9112 6.3 framing.
- `parse_response_with(buf: string, hdrs: i64, max_headers: u64, head_request: bool, connect_request: bool) -> parse_result`（effects: alloc） — Parse a response head with an explicit max_headers limit.

## `std.http2`（HTTP/2）

基于 vendored 自 [Antruly/anhttp2](https://github.com/Antruly/anhttp2) 的实现（`lib/vendor/anhttp2/`，由 `scripts/vendor_anhttp2.sh` 同步；薄适配层 `lib/std/http2.anl` 由 `scripts/gen_std_adapter.py` 生成）。导出函数/类型/常量保持 vendor 模块原名、签名与 effects；`frame_view`、`hpack_result`、`feed_result` 等结构体在适配层重声明并在调用边界转换。

- 覆盖 `anhttp2` 全部非 `main` 模块：350 个函数、11 个类型（由 `scripts/gen_std_adapter.py` 生成适配层）。

### 模块 `model.anl`

- 类型：`feed_result`、`frame_view`、`hpack_result`、`ser_result`、`buf_result`、`int_result`、`str_result`、`step_result`、`encode_result`
- `conn_preface() -> string`（effects: 无）
- `ft_data() -> u64`（effects: 无）
- `ft_headers() -> u64`（effects: 无）
- `ft_priority() -> u64`（effects: 无）
- `ft_rst_stream() -> u64`（effects: 无）
- `ft_settings() -> u64`（effects: 无）
- `ft_push_promise() -> u64`（effects: 无）
- `ft_ping() -> u64`（effects: 无）
- `ft_goaway() -> u64`（effects: 无）
- `ft_window_update() -> u64`（effects: 无）
- `ft_continuation() -> u64`（effects: 无）
- `flag_end_stream() -> u64`（effects: 无）
- `flag_ack() -> u64`（effects: 无）
- `flag_end_headers() -> u64`（effects: 无）
- `flag_padded() -> u64`（effects: 无）
- `flag_priority() -> u64`（effects: 无）
- `err_no_error() -> u64`（effects: 无）
- `err_protocol() -> u64`（effects: 无）
- `err_internal() -> u64`（effects: 无）
- `err_flow_control() -> u64`（effects: 无）
- `err_settings_timeout() -> u64`（effects: 无）
- `err_stream_closed() -> u64`（effects: 无）
- `err_frame_size() -> u64`（effects: 无）
- `err_refused_stream() -> u64`（effects: 无）
- `err_cancel() -> u64`（effects: 无）
- `err_compression() -> u64`（effects: 无）
- `err_connect() -> u64`（effects: 无）
- `err_enhance_your_calm() -> u64`（effects: 无）
- `err_inadequate_security() -> u64`（effects: 无）
- `err_http_1_1_required() -> u64`（effects: 无）
- `set_header_table_size() -> u64`（effects: 无）
- `set_enable_push() -> u64`（effects: 无）
- `set_max_concurrent_streams() -> u64`（effects: 无）
- `set_initial_window_size() -> u64`（effects: 无）
- `set_max_frame_size() -> u64`（effects: 无）
- `set_max_header_list_size() -> u64`（effects: 无）
- `set_enable_connect_protocol() -> u64`（effects: 无）
- `set_no_rfc7540_priorities() -> u64`（effects: 无）
- `max_window_size() -> u64`（effects: 无）
- `max_frame_size_min() -> u64`（effects: 无）
- `max_frame_size_max() -> u64`（effects: 无）
- `fv_incomplete() -> i64`（effects: 无）
- `fv_frame() -> i64`（effects: 无）
- `fv_conn_error() -> i64`（effects: 无）
- `fv_stream_error() -> i64`（effects: 无）
- `hp_status_ok() -> i64`（effects: 无）
- `hp_status_error() -> i64`（effects: 无）
- `hp_err_none() -> i64`（effects: 无）
- `hp_err_integer() -> i64`（effects: 无）
- `hp_err_index() -> i64`（effects: 无）
- `hp_err_string() -> i64`（effects: 无）
- `hp_err_huffman() -> i64`（effects: 无）
- `hp_err_table_update() -> i64`（effects: 无）
- `hp_err_list_size() -> i64`（effects: 无）
- `hp_err_semantics() -> i64`（effects: 无）
- `feed_ok() -> i64`（effects: 无）
- `feed_more() -> i64`（effects: 无）
- `feed_conn_error() -> i64`（effects: 无）
- `role_client() -> u64`（effects: 无）
- `role_server() -> u64`（effects: 无）
- `ev_data() -> i64`（effects: 无）
- `ev_headers() -> i64`（effects: 无）
- `ev_priority() -> i64`（effects: 无）
- `ev_rst_stream() -> i64`（effects: 无）
- `ev_settings() -> i64`（effects: 无）
- `ev_push_promise() -> i64`（effects: 无）
- `ev_ping() -> i64`（effects: 无）
- `ev_goaway() -> i64`（effects: 无）
- `ev_window_update() -> i64`（effects: 无）
- `ev_unknown() -> i64`（effects: 无）
- `ev_stream_error() -> i64`（effects: 无）
- `st_idle() -> u64`（effects: 无）
- `st_reserved_local() -> u64`（effects: 无）
- `st_reserved_remote() -> u64`（effects: 无）
- `st_open() -> u64`（effects: 无）
- `st_half_closed_local() -> u64`（effects: 无）
- `st_half_closed_remote() -> u64`（effects: 无）
- `st_closed() -> u64`（effects: 无）
- `udiv(a: u64, b: u64) -> u64`（effects: 无）
- `urem(a: u64, b: u64) -> u64`（effects: 无）
- `be16(s: string, off: u64) -> u64`（effects: alloc）
- `bswap32(x: u32) -> u32`（effects: 无）
- `be24(s: string, off: u64) -> u64`（effects: alloc）
- `be32(s: string, off: u64) -> u64`（effects: alloc）
- `be64(s: string, off: u64) -> u64`（effects: alloc）
- `handle_to_lo(h: i64) -> u32`（effects: 无）
- `handle_to_hi(h: i64) -> u32`（effects: 无）
- `handle_from(lo: u32, hi: u32) -> i64`（effects: 无）
- `hdr_count(spans: i64) -> u64`（effects: alloc）
- `hdr_name(body: string, spans: i64, i: u64) -> string`（effects: alloc）
- `hdr_value(body: string, spans: i64, i: u64) -> string`（effects: alloc）
- `hdr_name_off(spans: i64, i: u64) -> u64`（effects: alloc）
- `hdr_name_len(spans: i64, i: u64) -> u64`（effects: alloc）
- `hdr_value_off(spans: i64, i: u64) -> u64`（effects: alloc）
- `hdr_value_len(spans: i64, i: u64) -> u64`（effects: alloc）

### 模块 `tables.anl`

- `static_data() -> string`（effects: 无） — Concatenated static table names and values (61 entries).
- `static_meta() -> string`（effects: 无） — Static table metadata: 4 little-endian u16 per entry (name off/len, value off/len).
- `static_exact_slots() -> string`（effects: 无） — Open-addressed static exact lookup table: 512 bytes, u8 static index (0 = empty).
- `static_name_slots() -> string`（effects: 无） — Open-addressed static name lookup table: 256 bytes, u8 static index (0 = empty).
- `huff_sym() -> string`（effects: 无） — Huffman encoder table: 257 little-endian u32 MSB-aligned codes (0xFFFF for invalid index).
- `huff_enc() -> string`（effects: 无） — Huffman encoder packed table: 257 x u64 LE entries, low32 = right-aligned code, high32 = bit length.
- `huff_pair() -> string`（effects: 无） — ASCII Huffman pair encode table: 128x128 u32 LE entries (index b0<<7\|b1), low 5 bits = total bit length, bits 5..20 = combined code, 0 = fallback.
- `huff_len() -> string`（effects: 无） — Huffman encoder code lengths: 257 bytes, one per symbol.
- `huff_fast() -> string`（effects: 无） — Huffman 12-bit decode table: 4096 x u32 LE entries; low byte = bits consumed (0 = long prefix), byte1..2 = symbols, bit24 = two symbols, bits25..31 = first symbol bits.
- `huff_long_meta() -> string`（effects: 无） — Canonical long-code metadata for lengths 0..31: 8 bytes per length [u32 first_code, u16 count, u16 first_index].
- `huff_long_syms() -> string`（effects: 无） — Symbols sorted by (length, code), 257 bytes; index 256 is EOS.

### 模块 `huffman.anl`

- 类型：`huff_slow_res`、`huff_enc_res`
- `huffman_encoded_len(s: string, off: u64, len: u64) -> u64`（effects: alloc） — Encoded length in bytes of the Huffman-coded string s[off..off+len].
- `huffman_encode_to(hb: i64, pos: u64, s: string, off: u64, len: u64) -> u64`（effects: alloc） — Huffman-encode s[off..off+len] into bytes handle hb at pos; hb.len must cover pos + ceil(30*len/8) + 8. Returns the end position.
- `huffman_encode_append(hb: i64, s: string, off: u64, len: u64) -> bool`（effects: alloc） — Append the Huffman encoding of s[off..off+len] to bytes handle hb.
- `huffman_encode(s: string, off: u64, len: u64) -> string`（effects: alloc） — Huffman-encode s[off..off+len], returning a new string.
- `bswap64(x: u64) -> u64`（effects: 无）
- `huff_slow_step(s: string, pos: u64, end: u64, acc: u64, nbits: u64) -> huff_slow_res`（effects: alloc）
- `huffman_decode_append(hb: i64, s: string, off: u64, len: u64) -> bool`（effects: alloc） — Huffman-decode s[off..off+len] and append to bytes handle hb; false on invalid code/EOS/padding.
- `huffman_decode(s: string, off: u64, len: u64) -> buf_result`（effects: alloc） — Huffman-decode s[off..off+len]; result.ok is false on invalid input.

### 模块 `hpack.anl`

- `hget(h: i64, i: u64) -> u64`（effects: alloc）
- `hset(h: i64, i: u64, v: u64) -> unit`（effects: alloc）
- `hget_handle(h: i64, i: u64) -> i64`（effects: alloc）
- `hset_handle(h: i64, i: u64, v: i64) -> unit`（effects: alloc）
- `hp_out_h(h: i64) -> i64`（effects: alloc）
- `hp_store_h(h: i64) -> i64`（effects: alloc）
- `hp_hash_h(h: i64) -> i64`（effects: alloc）
- `hp_order_h(h: i64) -> i64`（effects: alloc）
- `hp_scratch_h(h: i64) -> i64`（effects: alloc）
- `hp_meta_h(h: i64) -> i64`（effects: alloc）
- `hpack_dec_enable_meta(h: i64) -> unit`（effects: alloc） — Enable cached HTTP classification metadata emission for connection decoding.
- `hp_cache_h(h: i64) -> i64`（effects: alloc）
- `hp_mv_get_handle(mv: i64, pos: u64) -> i64`（effects: alloc）
- `hp_mv_set_handle(mv: i64, pos: u64, v: i64) -> unit`（effects: alloc）
- `hp_vec_ensure(v: i64, need: u64) -> unit`（effects: alloc） — Ensure a u32 vec has capacity for need elements, growing geometrically.
- `hp_bump_gen(h: i64) -> unit`（effects: alloc）
- `hp_static_cls(h: i64, idx: u64) -> u32`（effects: alloc）
- `hp_dyn_cls_slot(h: i64, slot: u64, eno: u64, enl: u64, evl: u64) -> u32`（effects: alloc）
- `hpack_dec_store_view(h: i64) -> string`（effects: alloc） — Zero-copy view of the dynamic table store buffer; valid while the store is not mutated.
- `hpack_dec_release_pins(h: i64) -> unit`（effects: alloc） — Release the lazy header-span pin on the dynamic table store (events are being cleared).
- `hpack_dec_take_prevalid(h: i64) -> bool`（effects: alloc） — Return and clear whether the last decoded block emitted literal-name headers needing block value prevalidation.
- `dyn_count(h: i64) -> u64`（effects: alloc）
- `dyn_bytes(h: i64) -> u64`（effects: alloc）
- `dyn_limit(h: i64) -> u64`（effects: alloc）
- `dent_pos(slot: u64) -> u64`（effects: 无）
- `dent_get(h: i64, slot: u64, f: u64) -> u64`（effects: alloc）
- `dent_set(h: i64, slot: u64, f: u64, v: u64) -> unit`（effects: alloc）
- `dyn_order_slot(h: i64, pos: u64) -> u64`（effects: alloc）
- `dyn_compact_order(h: i64) -> unit`（effects: alloc）
- `hp_str_hash(s: string) -> u64`（effects: alloc）
- `static_exact_lookup(name: string, value: string, hn: u64, hv: u64) -> u64`（effects: alloc）
- `static_name_lookup(name: string, hn: u64) -> u64`（effects: alloc）
- `static_find_both(name: string, value: string, hn: u64, hv: u64) -> u64`（effects: alloc）
- `dyn_clear(h: i64) -> unit`（effects: alloc）
- `dyn_compact(h: i64) -> unit`（effects: alloc）
- `dyn_evict_one(h: i64) -> unit`（effects: alloc）
- `dyn_evict_to_fit(h: i64, size: u64) -> unit`（effects: alloc）
- `dyn_append_entry(h: i64, name: string, value: string) -> unit`（effects: alloc）
- `dyn_lookup_exact(h: i64, name: string, value: string, nh: u64) -> u64`（effects: alloc）
- `dyn_lookup_name(h: i64, name: string, nh: u64) -> u64`（effects: alloc）
- `dyn_lookup_both(h: i64, name: string, value: string, nh: u64) -> u64`（effects: alloc）
- `dyn_append_entry_parts(h: i64, body: string, noff: u64, nl: u64, voff: u64, vl: u64, nhash: u64) -> unit`（effects: alloc）
- `hp_alloc_state(max_table: u64, with_hash: bool) -> i64`（effects: alloc）
- `hp_state_free(h: i64) -> unit`（effects: alloc）
- `hpack_dec_new(max_table_size: u64) -> i64`（effects: alloc） — Create an HPACK decoder with the given maximum dynamic table size.
- `hpack_dec_free(h: i64) -> unit`（effects: alloc） — Free an HPACK decoder and its reusable buffers.
- `hpack_dec_set_max_table_size(h: i64, max_size: u64) -> unit`（effects: alloc） — Apply a decoder-side SETTINGS_HEADER_TABLE_SIZE limit; evicts entries above it.
- `hpack_dec_table_bytes(h: i64) -> u64`（effects: alloc） — Current dynamic table size in bytes (name+value+32 per entry).
- `hpack_dec_set_max_header_list_size(h: i64, max_size: u64) -> unit`（effects: alloc）
- `hp_decode_int(block: string, pos: u64, end: u64, prefix_bits: u64) -> int_result`（effects: alloc）
- `hp_decode_string_raw(ob: i64, block: string, pos: u64, end: u64) -> int_result`（effects: alloc） — Decode a string literal (no cache) and append its bytes to out_h.
- `hp_decode_string_into(h: i64, ob: i64, block: string, pos: u64, end: u64, cache_it: bool) -> int_result`（effects: alloc） — Decode a string literal and append its bytes to out_h; value = decoded length.
- `hp_static_app_name(ob: i64, idx: u64) -> unit`（effects: alloc）
- `hp_static_app_value(ob: i64, idx: u64) -> unit`（effects: alloc）
- `hp_dyn_slot(h: i64, ord: u64) -> u64`（effects: alloc）
- `hp_dyn_app_name(h: i64, ob: i64, slot: u64) -> unit`（effects: alloc）
- `hp_dyn_app_value(h: i64, ob: i64, slot: u64) -> unit`（effects: alloc）
- `hp_index_valid(h: i64, index: u64) -> bool`（effects: alloc）
- `hp_account(h: i64, nlen: u64, vlen: u64) -> i64`（effects: alloc）
- `hp_push_span(spans: i64, noff: u64, nlen: u64, voff: u64, vlen: u64, compact: bool, ovh: i64, lazy: bool, mcls: u32) -> unit`（effects: alloc）
- `hp_decode_indexed_at(h: i64, idx: u64, p: u64, ob: i64, spans: i64, compact: bool, ovh: i64, lazy: bool) -> step_result`（effects: alloc）
- `hp_decode_literal(h: i64, block: string, pos: u64, end: u64, ob: i64, spans: i64, prefix_bits: u64, add_table: bool, compact: bool, ovh: i64, emit_cls: bool, lazy: bool) -> step_result`（effects: alloc）
- `hp_decode_update(h: i64, block: string, pos: u64, end: u64) -> step_result`（effects: alloc）
- `hp_decode_repr(h: i64, block: string, pos: u64, end: u64, ob: i64, spans: i64, compact: bool, ovh: i64, emit_cls: bool, lazy: bool) -> step_result`（effects: alloc）
- `hp_cache_try(h: i64, block: string, start: u64, end: u64, base: u64, ob: i64, hdrs: i64, mvc: i64) -> i64`（effects: alloc）
- `hp_cache_save(h: i64, block: string, start: u64, end: u64, base: u64, ob: i64, hdrs: i64, hstart0: u64, hcount: u64, outlen: u64, mvc: i64, gen_pre: u32) -> unit`（effects: alloc）
- `hpack_dec_decode_into(h: i64, block: string, off: u64, len: u64, hdrs: i64, ob: i64, base: u64, clear_hdrs: bool, compact: bool, ovh: i64, emit_cls: bool, lazy: bool) -> hpack_result`（effects: alloc） — Decode one header block into hdrs, appending header bytes to caller-provided bytes buffer ob starting at base. Span offsets are absolute in ob.
- `hpack_dec_decode(h: i64, block: string, off: u64, len: u64, hdrs: i64) -> hpack_result`（effects: alloc） — Decode one header block into hdrs (4 u32 spans per header) and return the header byte pool. The returned body is a zero-copy view valid until the next decode or free on the same decoder.
- `hpack_enc_new(max_table_size: u64) -> i64`（effects: alloc） — Create an HPACK encoder with the given maximum dynamic table size.
- `hpack_enc_free(h: i64) -> unit`（effects: alloc）
- `hpack_enc_set_table_size(h: i64, max_size: u64) -> unit`（effects: alloc） — Change the encoder dynamic table limit; the next block starts with the required size update(s).
- `hpack_enc_set_table_size_now(h: i64, max_size: u64) -> unit`（effects: alloc） — Set the encoder table limit without emitting a table size update on the next block (for an already-negotiated limit).
- `hpack_enc_set_huffman(h: i64, enabled: bool) -> unit`（effects: alloc） — Enable or disable Huffman coding for string literals (default enabled).
- `hp_enc_int_append(hb: i64, val: u64, prefix_bits: u64, mask: u32) -> unit`（effects: alloc）
- `hp_enc_int_append_at(hb: i64, pos: u64, val: u64, prefix_bits: u64, mask: u32) -> u64`（effects: alloc） — Write a prefix-coded HPACK integer into bytes hb at pos (buffer must cover pos+16) and return the new position.
- `hp_enc_string_append_at(h: i64, hb: i64, pos: u64, s: string) -> u64`（effects: alloc） — Append an HPACK string literal at pos in pre-sized bytes hb; returns the new position.
- `hpack_enc_encode(h: i64, body: string, spans: i64) -> encode_result`（effects: alloc） — Encode the header list body+spans into one HPACK block. The returned data is a zero-copy view valid until the next encode or free on the same encoder.

### 模块 `frame.anl`

- `make_fv(status: i64, need: u64, err_code: u64, err_stream: u64, ftype: u64, flags: u64, stream: u64, length: u64, poff: u64, plen: u64, doff: u64, dlen: u64, padlen: u64, has_prio: bool, excl: bool, dep: u64, weight: u64, code: u64, last_stream: u64, promised: u64, opaque: u64, setcount: u64) -> frame_view`（effects: 无）
- `fv_inc(need: u64) -> frame_view`（effects: 无）
- `fv_conn(code: u64) -> frame_view`（effects: 无）
- `fv_stream(stream: u64, code: u64) -> frame_view`（effects: 无）
- `fv_basic(ftype: u64, flags: u64, stream: u64, length: u64, poff: u64, plen: u64, doff: u64, dlen: u64, padlen: u64) -> frame_view`（effects: 无）
- `validate_settings_payload(buf: string, off: u64, length: u64, role: u64) -> u64`（effects: alloc） — Validate a raw SETTINGS payload (length must be a multiple of 6).
- `frame_validate_settings(buf: string, off: u64, length: u64, role: u64) -> u64`（effects: alloc） — Validate SETTINGS payload values for a receiver role (0 client, 1 server).
- `parse_data(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64, is_padded: bool) -> frame_view`（effects: alloc）
- `parse_headers(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64, is_padded: bool) -> frame_view`（effects: alloc）
- `parse_priority(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: alloc）
- `parse_rst(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: alloc）
- `parse_settings(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64, role: u64) -> frame_view`（effects: alloc）
- `parse_push(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64, is_padded: bool) -> frame_view`（effects: alloc）
- `parse_ping(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: alloc）
- `parse_goaway(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: alloc）
- `parse_window_update(buf: string, poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: alloc）
- `parse_continuation(poff: u64, plen: u64, flen: u64, flags: u64, stream: u64) -> frame_view`（effects: 无）
- `frame_parse_role(buf: string, off: u64, len: u64, max_frame_size: u64, role: u64) -> frame_view`（effects: alloc） — Parse the frame at buf[off..off+len] for a receiver with the given role (0 client, 1 server).
- `frame_parse(buf: string, off: u64, len: u64, max_frame_size: u64) -> frame_view`（effects: alloc） — Parse a frame for a server receiver (see frame_parse_role).
- `ser_fail(code: u64) -> ser_result`（effects: 无）
- `ser_ok(s: string) -> ser_result`（effects: 无）
- `push_be16(b: i64, v: u64) -> unit`（effects: alloc）
- `push_be24(b: i64, v: u64) -> unit`（effects: alloc）
- `push_be32(b: i64, v: u64) -> unit`（effects: alloc）
- `frame_header(length: u64, ftype: u64, flags: u64, stream: u64) -> string`（effects: alloc） — Serialize a 9-byte frame header, returning an empty string when fields are out of range.
- `serialize_payload(ftype: u64, flags: u64, stream: u64, burst: string, max_frame_size: u64) -> ser_result`（effects: alloc）
- `frame_ser_data(stream: u64, end_stream: bool, padded: bool, pad_len: u64, data: string, max_frame_size: u64) -> ser_result`（effects: alloc） — Serialize a DATA frame. pad_len is only used when padded is true.
- `frame_ser_headers(stream: u64, end_stream: bool, end_headers: bool, padded: bool, pad_len: u64, has_priority: bool, exclusive: bool, dependency: u64, weight: u64, fragment: string, max_frame_size: u64) -> ser_result`（effects: alloc） — Serialize a HEADERS frame.
- `frame_ser_priority(stream: u64, exclusive: bool, dependency: u64, weight: u64) -> ser_result`（effects: alloc）
- `frame_ser_rst(stream: u64, code: u64) -> ser_result`（effects: alloc）
- `frame_ser_settings(ack: bool, params: string, max_frame_size: u64, role: u64) -> ser_result`（effects: alloc） — Serialize a SETTINGS frame. params is raw payload (6 bytes per setting).
- `frame_ser_push_promise(stream: u64, end_headers: bool, padded: bool, pad_len: u64, promised: u64, fragment: string, max_frame_size: u64) -> ser_result`（effects: alloc）
- `frame_ser_ping(ack: bool, opaque: u64) -> ser_result`（effects: alloc）
- `frame_ser_goaway(last_stream: u64, code: u64, debug: string, max_frame_size: u64) -> ser_result`（effects: alloc）
- `frame_ser_window_update(stream: u64, increment: u64) -> ser_result`（effects: alloc）
- `frame_ser_continuation(stream: u64, end_headers: bool, fragment: string, max_frame_size: u64) -> ser_result`（effects: alloc）
- `frame_ser_unknown(ftype: u64, flags: u64, stream: u64, payload: string, max_frame_size: u64) -> ser_result`（effects: alloc）

### 模块 `http.anl`

- `sp_get(spans: i64, i: u64, k: u64) -> u64`（effects: alloc）
- `is_alpha(b: u32) -> bool`（effects: alloc）
- `is_digit(b: u32) -> bool`（effects: alloc）
- `is_tchar(b: u32) -> bool`（effects: alloc）
- `span_eq_lit(s: string, off: u64, len: u64, lit: string) -> bool`（effects: alloc）
- `span_eq_ci_lit(s: string, off: u64, len: u64, lit: string) -> bool`（effects: alloc）
- `span_name_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_pseudo_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_value_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_method_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_scheme_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_path_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `authority_char(b: u32) -> bool`（effects: alloc）
- `span_authority_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_parse_uint(s: string, off: u64, len: u64) -> i64`（effects: alloc）
- `span_status_valid(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_is_forbidden(s: string, off: u64, len: u64) -> bool`（effects: alloc）
- `span_check_common_at(body: string, noff: u64, nlen: u64, voff: u64, vlen: u64) -> i64`（effects: alloc）
- `span_check_common_fast(body: string, noff: u64, nlen: u64, voff: u64, vlen: u64) -> i64`（effects: alloc）
- `span_check_common(body: string, spans: i64, i: u64) -> i64`（effects: alloc）
- `req_pseudo_flag(s: string, off: u64, len: u64) -> u64`（effects: alloc）
- `http_classify_fast(body: string, noff: u64, nlen: u64, voff: u64, vlen: u64) -> u32`（effects: alloc）
- `http_classify_prevalid(body: string, noff: u64, nlen: u64, voff: u64, vlen: u64) -> u32`（effects: alloc）
- `http_validate_request_info_from(body: string, spans: i64, start: u64, connect_protocol: bool, prevalid: bool, contig: bool, baseoff: u64) -> int_result`（effects: alloc）
- `http_validate_request_lazy(body: string, spans: i64, dyn: string, start: u64, ovh: i64, need_pv: bool, segv: string, seglen: u64) -> int_result`（effects: alloc）
- `http_validate_request_fast(body: string, spans: i64, start: u64, baseoff: u64, ovh: i64) -> int_result`（effects: alloc）
- `http_validate_response_from(body: string, spans: i64, start: u64) -> i64`（effects: alloc）
- `http_validate_trailer_from(body: string, spans: i64, start: u64) -> i64`（effects: alloc）
- `http_content_length_from(body: string, spans: i64, start: u64) -> i64`（effects: alloc）
- `http_validate_response_lazy(body: string, spans: i64, dyn: string, start: u64, ovh: i64) -> i64`（effects: alloc）
- `http_validate_trailer_lazy(body: string, spans: i64, dyn: string, start: u64, ovh: i64) -> i64`（effects: alloc）
- `http_content_length_lazy(body: string, spans: i64, dyn: string, start: u64, ovh: i64) -> i64`（effects: alloc）
- `http_validate_request_from(body: string, spans: i64, start: u64, connect_protocol: bool) -> i64`（effects: alloc）
- `http_validate_request(body: string, spans: i64, connect_protocol: bool) -> i64`（effects: alloc）
- `http_validate_response(body: string, spans: i64) -> i64`（effects: alloc）
- `http_validate_trailer(body: string, spans: i64) -> i64`（effects: alloc）
- `http_content_length(body: string, spans: i64) -> i64`（effects: alloc）

### 模块 `conn.anl`

- `cget(h: i64, i: u64) -> u32`（effects: alloc）
- `cset(h: i64, i: u64, v: u32) -> unit`（effects: alloc）
- `cvec_ensure(v: i64, need: u64) -> unit`（effects: alloc） — Ensure a u32 vec has capacity for need elements, growing geometrically.
- `cget_handle(h: i64, i: u64) -> i64`（effects: alloc）
- `cset_handle(h: i64, i: u64, v: i64) -> unit`（effects: alloc）
- `u64_lo(v: u64) -> u32`（effects: 无）
- `u64_hi(v: u64) -> u32`（effects: 无）
- `u32_to_i64(v: u32) -> i64`（effects: 无）
- `i64_to_u32(v: i64) -> u32`（effects: 无）
- `vec_get64(v: i64, pos: u64) -> u64`（effects: alloc）
- `vec_set64(v: i64, pos: u64, x: u64) -> unit`（effects: alloc）
- `div_stride(a: u64, b: u64) -> u64`（effects: 无）
- `conn_new_ex(role: u64, max_frame_size: u64, max_header_list_size: u64, max_concurrent_streams: u64, initial_window_size: u64) -> i64`（effects: alloc） — Create a connection. role 0 = client, 1 = server.
- `conn_new(role: u64) -> i64`（effects: alloc） — Create a connection with default limits.
- `conn_set_local_settings(h: i64, max_frame_size: u64, max_header_list_size: u64, max_concurrent_streams: u64, initial_window_size: u64) -> unit`（effects: alloc） — Configure receiver-side limits before feeding data.
- `conn_clear_headers(h: i64) -> unit`（effects: alloc）
- `conn_clear_events(h: i64) -> unit`（effects: alloc）
- `conn_free(h: i64) -> unit`（effects: alloc）
- `st_count(h: i64) -> u64`（effects: alloc）
- `sh_lookup_slot(h: i64, id: u64) -> u64`（effects: alloc）
- `sh_grow(h: i64) -> unit`（effects: alloc）
- `sh_insert(h: i64, id: u64, slot: u64) -> unit`（effects: alloc）
- `sh_remove(h: i64, id: u64) -> unit`（effects: alloc）
- `sh_update_slot(h: i64, id: u64, slot: u64) -> unit`（effects: alloc）
- `st_find(h: i64, id: u64) -> u64`（effects: alloc）
- `st_get(h: i64, slot: u64, field: u64) -> u32`（effects: alloc）
- `st_set(h: i64, slot: u64, field: u64, v: u32) -> unit`（effects: alloc）
- `st_set64(h: i64, slot: u64, field: u64, v: u64) -> unit`（effects: alloc）
- `st_get64(h: i64, slot: u64, field: u64) -> u64`（effects: alloc）
- `st_add(h: i64, id: u64, state: u64, recv_win: u64, send_win: i64) -> u64`（effects: alloc）
- `st_remove(h: i64, slot: u64) -> unit`（effects: alloc）
- `stream_close_slot(h: i64, slot: u64) -> unit`（effects: alloc）
- `stream_close_id(h: i64, id: u64) -> unit`（effects: alloc）
- `ev_push(h: i64, etype: i64, stream: u64, flags: u64, off: u64, len: u64, a1: u64, a2: u64, a3: u64, pinned: u64, plo: u32, phi: u32, hstart: u64, hcount: u64) -> unit`（effects: alloc）
- `conn_ev_count(h: i64) -> u64`（effects: alloc）
- `ev_get(h: i64, i: u64, field: u64) -> u32`（effects: alloc）
- `conn_ev_type(h: i64, i: u64) -> i64`（effects: alloc）
- `conn_ev_stream(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_flags(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_off(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_len(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_aux1(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_aux2(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_aux3(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_data(h: i64, i: u64, buf: string) -> string`（effects: alloc） — Payload span of a DATA or unknown-frame event. For events referencing the fed buffer pass that buffer; internally buffered frames return a pinned slice.
- `conn_ev_hdr_count(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_hdr_start(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_hdr_body(h: i64, i: u64) -> string`（effects: alloc）
- `conn_ev_hdr_name(h: i64, i: u64, j: u64) -> string`（effects: alloc）
- `conn_ev_hdr_value(h: i64, i: u64, j: u64) -> string`（effects: alloc）
- `conn_ev_setting_count(h: i64, i: u64) -> u64`（effects: alloc）
- `conn_ev_setting_id(h: i64, i: u64, j: u64) -> u64`（effects: alloc）
- `conn_ev_setting_value(h: i64, i: u64, j: u64) -> u64`（effects: alloc）
- `conn_begin_stream(h: i64) -> u64`（effects: alloc） — Open a locally initiated stream. Returns the stream id, or 0 when the peer's MAX_CONCURRENT_STREAMS limit would be exceeded.
- `conn_window_update_local(h: i64, stream: u64, inc: u64) -> bool`（effects: alloc） — Account for a WINDOW_UPDATE that this endpoint will send (increases receive windows).
- `conn_stream_state(h: i64, stream: u64) -> i64`（effects: alloc）
- `conn_peer_window(h: i64, stream: u64) -> i64`（effects: alloc）
- `conn_ev_stream_error(h: i64, stream: u64, code: u64) -> unit`（effects: alloc）
- `conn_decode_block(h: i64, block: string, target: u64, ev_stream: u64, promised: u64, raw_flags: u64, meta: u64) -> u64`（effects: alloc） — Decode a complete header block, validate semantics and emit the header/push event. Returns a connection error code or 0.
- `conn_headers_begin(h: i64, stream_id: u64, ftype: u64, promised: u64, raw_flags: u64, end_stream: bool) -> u64`（effects: alloc）
- `conn_is_peer_parity(role: u64, id: u64) -> bool`（effects: 无）
- `conn_is_idle(h: i64, id: u64) -> bool`（effects: alloc）
- `conn_process_data(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_apply_settings(h: i64, work: string, poff: u64, count: u64) -> u64`（effects: alloc）
- `conn_process_priority(h: i64, fv: frame_view) -> u64`（effects: alloc）
- `conn_process_rst(h: i64, fv: frame_view) -> u64`（effects: alloc）
- `conn_process_settings(h: i64, fv: frame_view, work: string) -> u64`（effects: alloc）
- `conn_process_ping(h: i64, fv: frame_view) -> u64`（effects: alloc）
- `conn_process_goaway(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_process_window_update(h: i64, fv: frame_view) -> u64`（effects: alloc）
- `conn_block_append(h: i64, work: string, doff: u64, dlen: u64) -> unit`（effects: alloc）
- `conn_process_headers(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_process_push_promise(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_process_continuation(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_process_unknown(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `conn_on_frame(h: i64, fv: frame_view, work: string, internal: bool) -> u64`（effects: alloc）
- `feed_result_make(status: i64, consumed: u64, code: u64, stream: u64) -> feed_result`（effects: 无）
- `conn_feed(h: i64, buf: string, off: u64, len: u64) -> feed_result`（effects: alloc） — Feed bytes buf[off..off+len] incrementally. Events are cleared at the start of each call.

### 模块 `util.anl`

- `hex_val(c: u8) -> u32`（effects: 无）
- `hex_decode(s: string) -> string`（effects: alloc） — Decode an even-length lowercase/uppercase hex string into a new byte string.
- `hex_encode(s: string) -> string`（effects: alloc） — Hex-encode a string as lowercase ASCII.
- `read_le32(s: string, pos: u64) -> u64`（effects: 无）
- `println_hex(s: string) -> unit`（effects: io alloc）
- `append_u64_dec(hb: i64, x: u64) -> bool`（effects: alloc）
- `bool_digit(b: bool) -> string`（effects: 无）

## `std.thread`

基于 `thread.spawn` / `thread.join` 内建原语的纯 AnLang 薄包装模块（无状态、无算法），用于创建和汇合原生线程：

- 工作函数值类型固定为 `(fn (params u64) (ret u64) (effects ... task))`，参数与返回值均为 Copy 的 `u64`；
- `spawn(f, arg u64) -> i64`（`alloc task`）：工作函数效果须为 `task`；
- `spawn_alloc(f, arg u64) -> i64`（`alloc task`）：工作函数效果须为 `alloc task`；
- `spawn_io(f, arg u64) -> i64`（`io alloc task`）：工作函数效果须为 `io task`；
- `spawn_io_alloc(f, arg u64) -> i64`（`io alloc task`）：工作函数效果须为 `io alloc task`；
- `join(h i64) -> u64`（`task`）：等待线程结束并返回工作函数的 `u64` 结果，消耗并释放句柄；未知句柄、已 join 句柄或 `h <= 0` 返回 0；`join` 返回 0 与工作函数真实返回 0 不可区分；
- 句柄语义：`spawn*` 成功返回正整数线程句柄，线程表（容量 256）满或 `pthread_create` 失败返回 0；v1 不提供 `detach`，未 join 的句柄在线程结束后仍占表项直到进程退出或后续 `join`；同一句柄只能被 `join` 消耗一次，join 后旧句柄副本全部失效；
- 效果：调用者须在函数签名中声明覆盖包装效果的 `alloc`/`io`/`task`，否则触发 V11 `E_EFFECT_MISMATCH`；
- 并发字符串/句柄安全说明与 `std.thread`、C ABI `.so`/`.anl.so` 并发调用验证见 `docs/CONCURRENCY.md` 与 `make string-thread-test`（`tests/string_thread_safety_smoke.py`）。

## `std.http3`（HTTP/3）

基于 vendored 自 [Antruly/anhttp3](https://github.com/Antruly/anhttp3) 的实现（`lib/vendor/anhttp3/`，由 `scripts/vendor_anhttp3.sh` 同步；薄适配层 `lib/std/http3.anl` 由 `scripts/gen_std_adapter.py` 生成）。导出函数/类型/常量保持 vendor 模块原名、签名与 effects；`conn_config`、`h3_frame`、`qpack_result`、`h3_recv_result` 等结构体在适配层重声明并在调用边界转换。

- 覆盖 `anhttp3` 全部非 `main` 模块：372 个函数、13 个类型（由 `scripts/gen_std_adapter.py` 生成适配层）。

### 模块 `api.anl`

- `api_abi_version() -> u64`（effects: 无） — ABI/semantic version of the anhttp3 AnLang API.
- `h3_conn_open(cfg: conn_config) -> i64`（effects: alloc） — Create a connection from a conn_config struct.
- `h3_conn_close(h: i64) -> unit`（effects: alloc）
- `h3_conn_size(h: i64) -> u64`（effects: alloc）
- `qpack_pair_new(max_capacity: u64, max_blocked: u64) -> i64`（effects: alloc） — Create a matched QPACK decoder/encoder pair for capacity/blocked limits; result is an opaque vec-free pair packed as two i64 fields in a 2-element vec.
- `qpack_pair_free(v: i64) -> unit`（effects: alloc）

### 模块 `conn.anl`

- `cf_settings_recv() -> u64`（effects: 无）
- `cf_control_open() -> u64`（effects: 无）
- `cf_qenc_open() -> u64`（effects: 无）
- `cf_qdec_open() -> u64`（effects: 无）
- `cf_goaway_recv() -> u64`（effects: 无）
- `cf_settings_sent() -> u64`（effects: 无）
- `cf_qenc_sent() -> u64`（effects: 无）
- `cf_qdec_sent() -> u64`（effects: 无）
- `rf_fin() -> u64`（effects: 无）
- `rf_initial_seen() -> u64`（effects: 无）
- `rf_trailers_seen() -> u64`（effects: 无）
- `rf_blocked() -> u64`（effects: 无）
- `rf_last_info() -> u64`（effects: 无）
- `rf_done() -> u64`（effects: 无）
- `rf_no_body() -> u64`（effects: 无）
- `rf_tunnel() -> u64`（effects: 无）
- `c_get(c: i64, i: u64) -> u64`（effects: alloc）
- `c_set(c: i64, i: u64, v: u64) -> unit`（effects: alloc）
- `c_get64(c: i64, i: u64) -> u64`（effects: alloc）
- `c_set64(c: i64, i: u64, v: u64) -> unit`（effects: alloc）
- `c_get_h(c: i64, i: u64) -> i64`（effects: alloc）
- `c_set_h(c: i64, i: u64, vh: i64) -> unit`（effects: alloc）
- `conn_is_dead(c: i64) -> bool`（effects: alloc）
- `conn_mark_fatal(c: i64, err: u64) -> unit`（effects: alloc）
- `conn_fatal_code(c: i64) -> u64`（effects: alloc）
- `c_flag(c: i64, bit: u64) -> bool`（effects: alloc）
- `c_set_flag(c: i64, bit: u64) -> unit`（effects: alloc）
- `rr_ok(consumed: u64, sid: u64) -> h3_recv_result`（effects: 无）
- `rr_conn(err: u64) -> h3_recv_result`（effects: 无）
- `rr_stream(err: u64, sid: u64) -> h3_recv_result`（effects: 无）
- `ev_append(c: i64, etype: i64, sid: u64, flags: u64, data: string, has_data: bool, p1: u64, p2: u64) -> unit`（effects: alloc）
- `ev_append_data(c: i64, sid: u64, data: string) -> unit`（effects: alloc）
- `ev_spans_append(c: i64, spans: i64, hc: u64) -> u64`（effects: alloc）
- `ev_kv_append(c: i64, id: u64, val: u64) -> unit`（effects: alloc）
- `h3_event_count(c: i64) -> u64`（effects: alloc）
- `ev_rec_offset(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_type(c: i64, idx: u64) -> i64`（effects: alloc）
- `h3_event_stream_id(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_flags(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_data(c: i64, idx: u64) -> string`（effects: alloc）
- `h3_event_hdr_count(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_kv_count(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_kv_id(c: i64, idx: u64, j: u64) -> u64`（effects: alloc）
- `h3_event_kv_value(c: i64, idx: u64, j: u64) -> u64`（effects: alloc）
- `h3_event_id(c: i64, idx: u64) -> u64`（effects: alloc）
- `h3_event_hdr_name(c: i64, idx: u64, j: u64) -> string`（effects: alloc）
- `h3_event_hdr_value(c: i64, idx: u64, j: u64) -> string`（effects: alloc）
- `ev_hdr_val_off(c: i64, idx: u64, j: u64, which: u64) -> u64`（effects: alloc）
- `h3_event_pop(c: i64) -> unit`（effects: alloc）
- `h3_event_pop_summary(c: i64) -> u64`（effects: alloc） — Pop the next event and return (type << 32) \| summary (hdr_count for HEADERS, data length for DATA, else 0); 0 when empty.
- `h3_events_drain(c: i64) -> h3_drain_stats`（effects: alloc） — Drain all queued events, unpinning payloads, and return aggregated counts: events, header field count, and data bytes.
- `h3_event_clear(c: i64) -> unit`（effects: alloc）
- `conn_process_settings(c: i64, payload: string) -> u64`（effects: alloc）
- `conn_process_goaway(c: i64, payload: string) -> u64`（effects: alloc）
- `conn_process_max_push(c: i64, payload: string) -> u64`（effects: alloc）
- `conn_process_cancel_push(c: i64, payload: string) -> u64`（effects: alloc）
- `conn_is_ctrl_unexpected(ft: u64) -> bool`（effects: 无）
- `conn_process_control_frame(c: i64, ft: u64, payload: string) -> u64`（effects: alloc）
- `qv_put_varint(vh: i64, v: u64) -> bool`（effects: alloc）
- `h3_send_frame(c: i64, ft: u64, payload: string, off: u64, len: u64) -> bool`（effects: alloc） — Append a complete HTTP/3 frame to the pending output buffer drained by h3_emit.
- `h3_emit(c: i64) -> string`（effects: alloc） — Drain the generic outbound frame buffer produced by h3_send_frame.
- `bytes_result_take(hb: i64) -> string`（effects: alloc）
- `h3_emit_control_frame1(c: i64, ft: u64, id: u64) -> string`（effects: alloc）
- `h3_emit_goaway(c: i64, id: u64) -> string`（effects: alloc）
- `h3_emit_max_push_id(c: i64, id: u64) -> string`（effects: alloc）
- `h3_emit_cancel_push(c: i64, id: u64) -> string`（effects: alloc）
- `h3_emit_settings(c: i64) -> string`（effects: alloc） — Return the control-stream bytes for the first SETTINGS frame (stream type 0x00 included); subsequent calls return empty.
- `h3_emit_headers(c: i64, block: string) -> string`（effects: alloc） — Return a complete HEADERS frame carrying an encoded field section block.
- `h3_emit_headers_fin(c: i64, block: string) -> string`（effects: alloc） — Alias of h3_emit_headers; FIN is a QUIC stream signal, not an HTTP/3 frame bit.
- `h3_emit_data(c: i64, data: string, off: u64, len: u64) -> string`（effects: alloc）
- `h3_emit_push_promise(c: i64, push_id: u64, block: string) -> string`（effects: alloc）
- `h3_emit_qpack_enc(c: i64) -> string`（effects: alloc） — Drain the QPACK encoder stream; prepends stream type 0x02 on the first call.
- `h3_emit_qpack_dec(c: i64) -> string`（effects: alloc） — Drain the QPACK decoder stream; prepends stream type 0x03 on the first call.
- `conn_emit_headers_event(c: i64, si: u64, flags: u64, body: string, spans: i64, hc: u64) -> unit`（effects: alloc）
- `conn_apply_decoded(c: i64, si: u64, body: string, spans: i64, hc: u64, pending_trailers: bool) -> h3_recv_result`（effects: alloc）
- `conn_finish_headers(c: i64, si: u64, block: string) -> h3_recv_result`（effects: alloc）
- `conn_finish_push_promise(c: i64, si: u64, payload: string) -> h3_recv_result`（effects: alloc）
- `conn_finish_control(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `conn_resume_stream(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `conn_resume_all_blocked(c: i64) -> h3_recv_result`（effects: alloc）
- `conn_handle_uni_type(c: i64, si: u64, utv: u64) -> u64`（effects: alloc）
- `conn_begin_frame(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `conn_complete_buffered(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `feed_state_type(c: i64, si: u64, data: string, p: u64) -> h3_recv_result`（effects: alloc）
- `feed_state_len(c: i64, si: u64, data: string, p: u64) -> h3_recv_result`（effects: alloc）
- `feed_state_uni(c: i64, si: u64, data: string, p: u64) -> h3_recv_result`（effects: alloc）
- `feed_state_ignore(c: i64, si: u64, p: u64, end: u64) -> h3_recv_result`（effects: alloc）
- `feed_state_payload(c: i64, si: u64, data: string, p: u64, end: u64) -> h3_recv_result`（effects: alloc）
- `feed_dispatch(c: i64, si: u64, data: string, p: u64, end: u64) -> h3_recv_result`（effects: alloc）
- `conn_len_begin(c: i64, si: u64, kind: u64, flen: u64) -> u64`（effects: alloc） — Handle a completed frame length varint for a bidirectional or control stream; returns 0 or packed error (err<<2 \| stream_kind).
- `conn_data_chunk(c: i64, si: u64, sid: u64, data: string, off: u64, end: u64, rem: u64) -> unit`（effects: alloc） — Emit a DATA event for a complete or partial payload chunk and advance the stream remaining count.
- `conn_feed_bytes(c: i64, si: u64, kind: u64, data: string, off: u64, end: u64) -> h3_recv_result`（effects: alloc） — Feed bytes for a stream into the connection state machine.
- `conn_finish_bidi(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `h3_conn_new(role: u64, max_table_capacity: u64, max_blocked: u64, max_field_section_size: u64) -> i64`（effects: alloc） — Create an HTTP/3 connection state. role: 0=client, 1=server; max_table_capacity/max_blocked/max_field_section_size are local receiver limits.
- `h3_conn_free(c: i64) -> unit`（effects: alloc）
- `h3_set_request_method(c: i64, stream_id: u64, is_head: bool, is_connect: bool) -> unit`（effects: alloc） — Record the request method (HEAD/CONNECT) for a client-side request stream so response body rules match.
- `conn_finish_uni_stream(c: i64, si: u64) -> h3_recv_result`（effects: alloc）
- `h3_recv_stream_full(c: i64, stream_id: u64, data: string, off: u64, len: u64, fin: bool) -> h3_recv_result`（effects: alloc） — Feed bytes from a received QUIC stream (optionally with FIN) into the HTTP/3 connection.
- `h3_recv_stream_fast(c: i64, stream_id: u64, data: string, off: u64, len: u64, fin: bool) -> h3_recv_result`（effects: alloc） — Fast wrapper around h3_recv_stream_full for cached bidirectional DATA continuation chunks; falls back to h3_recv_stream_full for all other inputs.
- `h3_recv_stream(c: i64, stream_id: u64, data: string, off: u64, len: u64) -> h3_recv_result`（effects: alloc） — Feed received bytes for stream_id (no FIN).
- `h3_fin_stream(c: i64, stream_id: u64) -> h3_recv_result`（effects: alloc） — Signal FIN on stream_id with no additional bytes.
- `h3_recv_encoder_stream(c: i64, data: string, off: u64, len: u64) -> h3_recv_result`（effects: alloc） — Feed bytes from the peer QPACK encoder stream directly (when not using stream IDs) and resume unblocked headers.
- `h3_cancel_stream(c: i64, stream_id: u64) -> unit`（effects: alloc） — Cancel stream processing locally: send a QPACK Stream Cancellation and drop the stream record.
- `h3_send_headers(c: i64, block: string) -> bool`（effects: alloc）
- `h3_send_data(c: i64, data: string, off: u64, len: u64) -> bool`（effects: alloc）
- `h3_conn_role(c: i64) -> u64`（effects: alloc）
- `h3_conn_stream_count(c: i64) -> u64`（effects: alloc）
- `h3_conn_qpack_insert_count(c: i64) -> u64`（effects: alloc）

### 模块 `frame.anl`

- `varint_size(v: u64) -> u64`（effects: 无）
- `varint_put(hb: i64, v: u64) -> bool`（effects: alloc） — Append v as a QUIC varint to bytes handle hb; false when v exceeds 2^62-1.
- `varint_get(s: string, off: u64, limit: u64) -> u64_result`（effects: alloc） — Read a QUIC varint from s[off..limit); status 0 means incomplete.
- `varint_read_value(s: string, off: u64, limit: u64) -> u64`（effects: alloc） — Read a complete QUIC varint from s[off..limit). If incomplete, value is 0 and next is off; ok is false; return value and next via caller pattern not available, so this helper returns value or 0.
- `frame_header_put(hb: i64, ftype: u64, payload_len: u64) -> bool`（effects: alloc） — Append an HTTP/3 frame header (type, length QUIC varints) to hb.
- `frame_parse(s: string, off: u64, len: u64) -> h3_frame`（effects: alloc） — Parse one complete HTTP/3 frame from s[off..off+len]. status: 0 incomplete, 1 frame, 2 error.
- `settings_validate(s: string, off: u64, len: u64, role: u64) -> u64`（effects: alloc） — Validate a SETTINGS payload; returns 0 or H3_FRAME_ERROR / H3_SETTINGS_ERROR. role selects client-side validation of ENABLE_CONNECT_PROTOCOL.
- `settings_put_entry(hb: i64, id: u64, value: u64) -> bool`（effects: alloc）

### 模块 `http.anl`

- `hx_is_tchar(b: u32) -> bool`（effects: 无）
- `hx_name_valid(name: string) -> bool`（effects: 无）
- `hx_name_action(name: string) -> u64`（effects: 无） — Classify a regular field name: 0 keep, 1 drop, 2 malformed (uppercase).
- `hx_authority_ok(v: string) -> bool`（effects: 无）
- `hx_in_extra(c: u32, extra: string) -> bool`（effects: 无）
- `hx_value_valid(v: string) -> bool`（effects: 无）
- `hx_eq_lit(s: string, lit: string) -> bool`（effects: 无）
- `hx_parse_u64(s: string) -> i64`（effects: 无）
- `hx_parse_status(s: string) -> i64`（effects: 无）
- `hx_forbidden_field(name: string) -> bool`（effects: 无）
- `hx_info_err() -> http_msg_info`（effects: 无）
- `hv_bool(h: i64, idx: u64) -> bool`（effects: alloc）
- `hv_setb(h: i64, idx: u64, b: bool) -> unit`（effects: alloc）
- `hv_step_pseudo(st: i64, is_request: bool, name: string, value: string) -> u64`（effects: alloc）
- `hv_step_regular(st: i64, is_request: bool, trailers: bool, name: string, value: string) -> u64`（effects: alloc） — Process a regular field; returns 0 keep, 1 drop (nghttp3 REMOVE_HTTP_HEADER), 2 malformed.
- `st_get64_http(st: i64) -> u64`（effects: alloc）
- `st_set64_http(st: i64, v: u64) -> unit`（effects: alloc）
- `http_validate_trailers(body: string, spans: i64) -> http_msg_info`（effects: alloc）
- `http_validate(is_request: bool, trailers: bool, body: string, spans: i64) -> http_msg_info`（effects: alloc） — Validate a decoded HTTP/3 header or trailer list. is_request selects request vs response rules.

### 模块 `huffman.anl`

- `huff_bswap32(x: u32) -> u32`（effects: 无）
- `huffman_encoded_len(s: string, off: u64, len: u64) -> u64`（effects: 无） — Encoded length in bytes of the Huffman-coded string s[off..off+len].
- `huffman_encode_append(hb: i64, s: string, off: u64, len: u64) -> bool`（effects: alloc） — Append the Huffman encoding of s[off..off+len] to bytes handle hb.
- `huffman_encode(s: string, off: u64, len: u64) -> string`（effects: alloc） — Huffman-encode s[off..off+len] into a new string.
- `huffman_decode_append(hb: i64, s: string, off: u64, len: u64) -> bool`（effects: alloc） — Huffman-decode s[off..off+len] into bytes handle hb; false on invalid code, EOS or padding.
- `huffman_decode(s: string, off: u64, len: u64) -> buf_result`（effects: alloc） — Huffman-decode s[off..off+len]; result.ok is false on invalid input.

### 模块 `model.anl`

- 类型：`qpack_result`、`encode_result`、`buf_result`、`u64_result`、`h3_recv_result`、`http_msg_info`、`field_line_result`、`field_line_span`、`h3_drain_stats`、`str_result`、`h3_frame`、`setting_entry`、`conn_config`
- `ft_data() -> u64`（effects: 无）
- `ft_headers() -> u64`（effects: 无）
- `ft_cancel_push() -> u64`（effects: 无）
- `ft_settings() -> u64`（effects: 无）
- `ft_push_promise() -> u64`（effects: 无）
- `ft_goaway() -> u64`（effects: 无）
- `ft_max_push_id() -> u64`（effects: 无）
- `ft_priority_update() -> u64`（effects: 无）
- `ft_priority_update_push() -> u64`（effects: 无）
- `ft_origin() -> u64`（effects: 无）
- `st_control() -> u64`（effects: 无）
- `st_push() -> u64`（effects: 无）
- `st_qpack_encoder() -> u64`（effects: 无）
- `st_qpack_decoder() -> u64`（effects: 无）
- `set_qpack_max_table_capacity() -> u64`（effects: 无）
- `set_max_field_section_size() -> u64`（effects: 无）
- `set_qpack_blocked_streams() -> u64`（effects: 无）
- `set_enable_connect_protocol() -> u64`（effects: 无）
- `set_h3_datagram() -> u64`（effects: 无）
- `err_h3_no_error() -> u64`（effects: 无）
- `err_h3_general_protocol() -> u64`（effects: 无）
- `err_h3_internal() -> u64`（effects: 无）
- `err_h3_stream_creation() -> u64`（effects: 无）
- `err_h3_closed_critical_stream() -> u64`（effects: 无）
- `err_h3_frame_unexpected() -> u64`（effects: 无）
- `err_h3_frame_error() -> u64`（effects: 无）
- `err_h3_excessive_load() -> u64`（effects: 无）
- `err_h3_id_error() -> u64`（effects: 无）
- `err_h3_settings_error() -> u64`（effects: 无）
- `err_h3_missing_settings() -> u64`（effects: 无）
- `err_h3_request_rejected() -> u64`（effects: 无）
- `err_h3_request_cancelled() -> u64`（effects: 无）
- `err_h3_request_incomplete() -> u64`（effects: 无）
- `err_h3_message_error() -> u64`（effects: 无）
- `err_h3_connect_error() -> u64`（effects: 无）
- `err_h3_version_fallback() -> u64`（effects: 无）
- `err_qpack_decompression() -> u64`（effects: 无）
- `err_qpack_encoder_stream() -> u64`（effects: 无）
- `err_qpack_decoder_stream() -> u64`（effects: 无）
- `role_client() -> u64`（effects: 无）
- `role_server() -> u64`（effects: 无）
- `qp_err() -> i64`（effects: 无）
- `qp_ok() -> i64`（effects: 无）
- `qp_blocked() -> i64`（effects: 无）
- `rx_ok() -> i64`（effects: 无）
- `rx_conn_error() -> i64`（effects: 无）
- `rx_stream_error() -> i64`（effects: 无）
- `ev_headers() -> i64`（effects: 无）
- `ev_data() -> i64`（effects: 无）
- `ev_settings() -> i64`（effects: 无）
- `ev_goaway() -> i64`（effects: 无）
- `ev_max_push_id() -> i64`（effects: 无）
- `ev_cancel_push() -> i64`（effects: 无）
- `ev_push_promise() -> i64`（effects: 无）
- `ev_frame() -> i64`（effects: 无）
- `ev_end_stream() -> i64`（effects: 无）
- `ev_stream_closed() -> i64`（effects: 无）
- `hf_initial() -> u64`（effects: 无）
- `hf_trailers() -> u64`（effects: 无）
- `hf_fin() -> u64`（effects: 无）
- `hf_blocked_resumed() -> u64`（effects: 无）
- `hf_informational() -> u64`（effects: 无）
- `udiv(a: u64, b: u64) -> u64`（effects: 无）
- `handle_to_lo(h: i64) -> u32`（effects: 无）
- `handle_to_hi(h: i64) -> u32`（effects: 无）
- `handle_from(lo: u32, hi: u32) -> i64`（effects: 无）
- `st_get64(h: i64, idx: u64) -> u64`（effects: alloc）
- `st_set64(h: i64, idx: u64, v: u64) -> unit`（effects: alloc）
- `st_get(h: i64, idx: u64) -> u64`（effects: alloc）
- `st_set(h: i64, idx: u64, v: u64) -> unit`（effects: alloc）
- `st_get_handle(h: i64, idx: u64) -> i64`（effects: alloc）
- `st_set_handle(h: i64, idx: u64, vh: i64) -> unit`（effects: alloc）
- `vec_ensure(h: i64, n: u64) -> bool`（effects: alloc）
- `put_prefixed_int(hb: i64, first: u32, value: u64, prefix: u64) -> bool`（effects: alloc）
- `append_range(hb: i64, s: string, off: u64, len: u64) -> bool`（effects: alloc）

### 模块 `qpack_common.anl`

- `static_count() -> u64`（effects: 无）
- `static_name(idx: u64) -> string`（effects: alloc）
- `static_value(idx: u64) -> string`（effects: alloc）
- `static_hash_name(name: string) -> u64`（effects: alloc） — 32-bit hash of a field name used by static_name_slots (first/last word + length).
- `static_lookup_name(name: string) -> u64`（effects: alloc） — First static table index (0..98) with this name, or U64_MAX.
- `static_lookup_exact_from(first_idx: u64, value: string) -> u64`（effects: alloc） — Walk the same-name chain from first_idx looking for value; returns index or U64_MAX.
- `static_lookup_exact(name: string, value: string) -> u64`（effects: alloc） — First static table index (0..98) matching name and value, or U64_MAX.
- `dt_max_abs() -> u64`（effects: 无）
- `dt_init(h: i64, hard_max: u64) -> unit`（effects: alloc）
- `dt_count(h: i64) -> u64`（effects: alloc）
- `dt_head(h: i64) -> u64`（effects: alloc）
- `dt_bytes(h: i64) -> u64`（effects: alloc）
- `dt_insert_count(h: i64) -> u64`（effects: alloc）
- `dt_capacity(h: i64) -> u64`（effects: alloc）
- `dt_hard_max(h: i64) -> u64`（effects: alloc）
- `dt_entry_pos(h: i64, logical: u64) -> u64`（effects: alloc）
- `dt_entry_name(h: i64, logical: u64) -> string`（effects: alloc）
- `dt_entry_value(h: i64, logical: u64) -> string`（effects: alloc）
- `dt_unpin_entry(h: i64, p: u64) -> unit`（effects: alloc）
- `dt_compact(h: i64) -> unit`（effects: alloc）
- `dt_evict_one(h: i64, min_abs: u64) -> bool`（effects: alloc） — Evict the oldest dynamic table entry. min_abs: oldest absolute index must be < min_abs (use U64_MAX-ish to always allow). Returns false if pinned by min_abs.
- `dt_evict_to_fit(h: i64, need: u64, min_abs: u64) -> bool`（effects: alloc） — Evict until need bytes fit in current capacity. min_abs protects unacknowledged entries.
- `dt_add_entry(h: i64, name: string, value: string, nbuf: i64, vbuf: i64) -> bool`（effects: alloc） — Append a name/value entry, evicting as permitted by min_abs. Capacity check is performed by caller via dt_evict_to_fit. nbuf/vbuf are optional owned bytes handles transferred to the entry.
- `dt_rel_entry_logical(h: i64, rel: u64) -> u64`（effects: alloc） — Map relative index (0 = newest) to a logical index, or U64_MAX when absent.
- `dt_get_name_rel(h: i64, rel: u64) -> string`（effects: alloc）
- `dt_get_value_rel(h: i64, rel: u64) -> string`（effects: alloc）
- `dt_lookup_exact(h: i64, name: string, value: string) -> u64`（effects: alloc） — Find relative index of an entry with matching name and value, or U64_MAX.
- `dt_lookup_name(h: i64, name: string) -> u64`（effects: alloc） — Find relative index of the newest entry with matching name, or U64_MAX.
- `dt_free(h: i64) -> unit`（effects: alloc）
- `qpack_read_int(s: string, off: u64, limit: u64, prefix: u64) -> u64_result`（effects: alloc） — Read a prefixed integer from s[off..limit). status 0 incomplete, 1 ok, 2 overflow.
- `qv_put_byte(vh: i64, b: u64) -> bool`（effects: alloc）
- `qv_put_int(vh: i64, first: u64, value: u64, prefix: u64) -> bool`（effects: alloc） — Append a prefixed integer to a byte queue vector.
- `qv_put_string(vh: i64, s: string) -> bool`（effects: alloc）
- `qv_take_string(vh: i64) -> string`（effects: alloc） — Move the queued bytes into a string and clear the queue.

### 模块 `qpack_dec.anl`

- `dec_bad_code(h: i64) -> u64`（effects: alloc）
- `dec_mark_bad(h: i64, code: u64) -> unit`（effects: alloc）
- `qpack_dec_new(max_capacity: u64, max_blocked: u64) -> i64`（effects: alloc） — Create a QPACK decoder with a hard maximum dynamic table capacity and max blocked streams.
- `qpack_dec_set_max_field_section_size(h: i64, limit: u64) -> unit`（effects: alloc） — Set the maximum uncompressed field section size (default unlimited).
- `qpack_dec_free(h: i64) -> unit`（effects: alloc）
- `qpack_dec_insert_count(h: i64) -> u64`（effects: alloc）
- `pending_find(vh: i64, stream_id: u64) -> u64`（effects: alloc）
- `pending_pin_handle_at(vh: i64, idx: u64) -> i64`（effects: alloc）
- `pending_release_at(vh: i64, idx: u64) -> unit`（effects: alloc）
- `pending_store(vh: i64, stream_id: u64, block: string) -> bool`（effects: alloc）
- `pending_get(vh: i64, idx: u64) -> string`（effects: alloc）
- `pending_remove(vh: i64, idx: u64) -> unit`（effects: alloc）
- `dec_huff_buf(h: i64, s: string, off: u64, len: u64) -> i64`（effects: alloc）
- `clone_buf_pool(h: i64, s: string) -> i64`（effects: alloc）
- `qpack_read_string(h: i64, s: string, off: u64, limit: u64) -> str_result`（effects: alloc） — Read a QPACK string (Huffman flag + 7-bit length). status 0 incomplete, 1 ok, 2 error.
- `dec_dyn_lookup(h: i64, abs: u64, ric: u64) -> u64`（effects: alloc） — Map an absolute index to a logical table index, validating RIC and eviction. Returns U64_MAX when invalid.
- `fls_ok(npos: u64, noff: u64, nlen: u64, voff: u64, vlen: u64) -> field_line_span`（effects: 无）
- `fls_err(err: u64) -> field_line_span`（effects: 无）
- `dec_read_string_into(hb: i64, s: string, off: u64, limit: u64) -> u64_result`（effects: alloc）
- `dec_read_name_into(hb: i64, s: string, off: u64, limit: u64) -> u64_result`（effects: alloc）
- `dec_one_indexed(h: i64, hb: i64, block: string, pos: u64, limit: u64, ric: u64, base: u64) -> field_line_span`（effects: alloc）
- `dec_one_literal_name_ref(h: i64, hb: i64, block: string, pos: u64, limit: u64, ric: u64, base: u64) -> field_line_span`（effects: alloc）
- `dec_one_literal_name(h: i64, hb: i64, block: string, pos: u64, limit: u64) -> field_line_span`（effects: alloc）
- `dec_one_postbase_indexed(h: i64, hb: i64, block: string, pos: u64, limit: u64, ric: u64, base: u64) -> field_line_span`（effects: alloc）
- `dec_one_postbase_name_ref(h: i64, hb: i64, block: string, pos: u64, limit: u64, ric: u64, base: u64) -> field_line_span`（effects: alloc）
- `dec_one_field(h: i64, hb: i64, block: string, pos: u64, limit: u64, ric: u64, base: u64) -> field_line_span`（effects: alloc）
- `qpack_ric_decode(h: i64, enc: u64) -> u64_result`（effects: alloc） — Decode Encoded Insert Count into Required Insert Count; status 1 ok, 0 invalid.
- `dec_base_decode(ric: u64, block: string, pos: u64, limit: u64) -> u64_result`（effects: alloc） — Decode Delta Base and sign into Base; status 1 ok, 0 invalid.
- `dec_decode_block(h: i64, stream_id: u64, block: string, spans: i64, hb: i64) -> qpack_result`（effects: alloc） — Decode a complete QPACK field section block into spans and the bytes buffer hb; body is a view into hb on success.
- `dec_emit_ack(h: i64, stream_id: u64, ric: u64) -> unit`（effects: alloc）
- `qpack_dec_blocked(h: i64, stream_id: u64) -> bool`（effects: alloc） — Return true when stream_id has a stored blocked field section.
- `qpack_dec_blocked_count(h: i64) -> u64`（effects: alloc）
- `qpack_dec_decode_section_into(h: i64, stream_id: u64, block: string, spans: i64, hb: i64) -> qpack_result`（effects: alloc） — Decode a QPACK field section into spans and caller-provided bytes buffer hb; result.body is a view valid until hb is modified.
- `qpack_dec_decode_section(h: i64, stream_id: u64, block: string, spans: i64) -> qpack_result`（effects: alloc） — Decode a complete QPACK field section from block; appends 4 u32 spans per field to spans.
- `qpack_dec_resume_into(h: i64, stream_id: u64, spans: i64, hb: i64) -> qpack_result`（effects: alloc） — Resume decoding a blocked stream section into caller bytes buffer hb; result.body is a view valid until hb is modified.
- `qpack_dec_resume(h: i64, stream_id: u64, spans: i64) -> qpack_result`（effects: alloc） — Resume decoding a blocked stream section. Returns qp_ok, qp_blocked or qp_err (err=0 when no pending section).
- `qpack_dec_cancel_stream(h: i64, stream_id: u64) -> unit`（effects: alloc） — Send a Stream Cancellation and discard any pending blocked section for stream_id.
- `qpack_dec_decoder_stream(h: i64) -> string`（effects: alloc） — Drain queued decoder stream bytes; appends an Insert Count Increment when inserts are unacknowledged.
- `es_err() -> i64`（effects: 无）
- `es_parse_capacity(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `es_parse_duplicate(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `es_parse_insert_literal(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `es_parse_insert_name_ref(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `es_parse_buffer(h: i64, s: string) -> i64`（effects: alloc） — Parse as many complete encoder stream instructions as possible; returns consumed bytes or negative error code.
- `qpack_dec_recv_encoder_stream(h: i64, data: string, off: u64, len: u64) -> u64`（effects: alloc） — Feed bytes from the QPACK encoder stream. Returns 0 or an HTTP/3 connection error code.

### 模块 `qpack_enc.anl`

- `enc_mark_bad(h: i64, code: u64) -> unit`（effects: alloc）
- `enc_bad_code(h: i64) -> u64`（effects: alloc）
- `qpack_enc_new(max_capacity: u64, max_blocked: u64) -> i64`（effects: alloc） — Create a QPACK encoder. max_capacity is the peer's QPACK_MAX_TABLE_CAPACITY; the initial dynamic table capacity is set to it and a capacity instruction is queued.
- `qpack_enc_set_huffman(h: i64, on: bool) -> unit`（effects: alloc） — Enable or disable Huffman coding of field strings (enabled by default).
- `qpack_enc_set_auto_insert(h: i64, on: bool) -> unit`（effects: alloc） — Enable or disable automatic insertion of non-static fields (disabled by default).
- `qpack_enc_set_base(h: i64, base: u64) -> unit`（effects: alloc） — Force Base for subsequent field sections; U64_MAX restores automatic base.
- `qpack_enc_free(h: i64) -> unit`（effects: alloc）
- `qpack_enc_insert_count(h: i64) -> u64`（effects: alloc）
- `qpack_enc_known_received(h: i64) -> u64`（effects: alloc）
- `qpack_enc_blocked_streams(h: i64) -> u64`（effects: alloc） — Number of streams with outstanding dynamic-table references.
- `qpack_enc_encoder_stream(h: i64) -> string`（effects: alloc） — Drain pending encoder stream bytes (capacity updates, inserts, duplicates).
- `enc_b_put_str(hb: i64, s: string, allow_huff: bool) -> bool`（effects: alloc）
- `enc_qv_put_str(vh: i64, s: string, allow_huff: bool) -> bool`（effects: alloc）
- `enc_qv_put_name_literal(vh: i64, name: string, allow_huff: bool) -> bool`（effects: alloc）
- `enc_qv_put_name_literal_blk(hb: i64, name: string, allow_huff: bool) -> bool`（effects: alloc）
- `enc_do_insert(h: i64, name: string, value: string) -> bool`（effects: alloc）
- `qpack_enc_set_capacity(h: i64, cap: u64) -> u64`（effects: alloc） — Queue a Set Dynamic Table Capacity instruction and change the encoder capacity.
- `qpack_enc_insert_literal(h: i64, name: string, value: string) -> u64`（effects: alloc） — Queue Insert With Literal Name and apply the insertion to the encoder dynamic table.
- `qpack_enc_insert_name_ref_static(h: i64, idx: u64, value: string) -> u64`（effects: alloc） — Queue Insert With Name Reference (static) and apply the insertion.
- `qpack_enc_insert_name_ref_dynamic(h: i64, rel: u64, value: string) -> u64`（effects: alloc） — Queue Insert With Name Reference (dynamic) and apply the insertion.
- `qpack_enc_duplicate(h: i64, rel: u64) -> u64`（effects: alloc） — Queue Duplicate and copy the referenced dynamic table entry.
- `qpack_enc_get_value_rel(h: i64, rel: u64) -> string`（effects: alloc）
- `enc_add_dyn_indexed(hb: i64, abs: u64, base: u64) -> bool`（effects: alloc）
- `enc_add_literal_name_dyn(hb: i64, abs: u64, base: u64, value: string, huff: bool) -> bool`（effects: alloc）
- `enc_add_literal_name_static(hb: i64, idx: u64, value: string, huff: bool) -> bool`（effects: alloc）
- `enc_add_literal_literal(hb: i64, name: string, value: string, huff: bool) -> bool`（effects: alloc）
- `enc_encode_field(h: i64, hb: i64, stream_id: u64, name: string, value: string, base: u64, ric_in: u64, huff: bool, auto: bool, dcnt: u64) -> u64`（effects: alloc） — Encode one field into hb, inserting when auto_insert is on. Returns updated required insert count or U64_MAX on error.
- `enc_hash_str(s: string) -> u64`（effects: alloc）
- `enc_cache_hash(name: string, value: string) -> u64`（effects: alloc）
- `enc_cache_get(cv: i64, name: string, value: string, hh: u64, huff: bool) -> i64`（effects: alloc）
- `enc_cache_put(cv: i64, name: string, value: string, hh: u64, huff: bool, src: i64, soff: u64, slen: u64) -> unit`（effects: alloc）
- `qpack_enc_encode_into(h: i64, stream_id: u64, body: string, spans: i64, out_hb: i64) -> encode_result`（effects: alloc） — Encode a header list (body + 4-u32 spans) for stream_id into caller-provided bytes buffer out_hb; result.data is a view valid until out_hb is modified.
- `qpack_enc_encode(h: i64, stream_id: u64, body: string, spans: i64) -> encode_result`（effects: alloc） — Encode a header list (body + 4-u32 spans) for stream_id. Returns the field section block.
- `psec_find(vh: i64, stream_id: u64) -> u64`（effects: alloc）
- `psec_ric(vh: i64, idx: u64) -> u64`（effects: alloc）
- `psec_remove(vh: i64, idx: u64) -> unit`（effects: alloc）
- `enc_ds_parse_inc(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `enc_ds_parse_ack(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `enc_ds_parse_cancel(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `enc_ds_parse_one(h: i64, s: string, pos: u64, limit: u64) -> i64`（effects: alloc）
- `enc_ds_parse_buffer(h: i64, s: string) -> i64`（effects: alloc）
- `qpack_enc_recv_decoder_stream(h: i64, data: string, off: u64, len: u64) -> u64`（effects: alloc） — Feed bytes from the QPACK decoder stream. Returns 0 or QPACK_DECODER_STREAM_ERROR.
- `qpack_enc_set_max_capacity(h: i64, cap: u64, max_blocked: u64) -> u64`（effects: alloc） — Apply the peer's QPACK_MAX_TABLE_CAPACITY/QPACK_BLOCKED_STREAMS settings to the encoder.

### 模块 `stream.anl`

- `stream_base(si: u64) -> u64`（effects: 无）
- `conn_stream_count(c: i64) -> u64`（effects: alloc）
- `stream_get(c: i64, si: u64, off: u64) -> u64`（effects: alloc）
- `stream_set(c: i64, si: u64, off: u64, v: u64) -> unit`（effects: alloc）
- `stream_get64(c: i64, si: u64, off: u64) -> u64`（effects: alloc）
- `stream_set64(c: i64, si: u64, off: u64, v: u64) -> unit`（effects: alloc）
- `stream_flag(c: i64, si: u64, bit: u64) -> bool`（effects: alloc）
- `stream_set_flag(c: i64, si: u64, bit: u64) -> unit`（effects: alloc）
- `stream_clear_flag(c: i64, si: u64, bit: u64) -> unit`（effects: alloc）
- `stream_find(c: i64, stream_id: u64) -> u64`（effects: alloc） — Find the active stream record index for stream_id, or U64_MAX.
- `stream_new(c: i64, stream_id: u64, kind: u64, utype: u64) -> u64`（effects: alloc） — Allocate a stream record and return its slot index.
- `stream_remove(c: i64, si: u64) -> unit`（effects: alloc） — Remove stream slot si by swapping the last record into it.
- `stream_varint_step(c: i64, si: u64, b: u64) -> i64`（effects: alloc） — Feed one byte into the record varint reader; returns 1 and stores value in VVAL when complete, 0 if more bytes are needed.
- `stream_buf_reset(c: i64, si: u64) -> unit`（effects: alloc）
- `stream_set_handle(c: i64, si: u64, off: u64, vh: i64) -> unit`（effects: alloc）
- `stream_buf_ensure(c: i64, si: u64) -> i64`（effects: alloc）
- `stream_buf_append(c: i64, si: u64, data: string, off: u64, len: u64) -> bool`（effects: alloc）
- `stream_buf_take(c: i64, si: u64) -> string`（effects: alloc） — Return a zero-copy view of the buffered bytes and reset the buffer length; the bytes handle stays with the stream record and is reused by later frames.

### 模块 `tables.anl`

- `static_data() -> string`（effects: 无） — Concatenated QPACK static table names and values (99 entries, 0-based).
- `static_meta() -> string`（effects: 无） — Static table metadata: 4 little-endian u16 per entry (name off/len, value off/len).
- `static_name_slots() -> string`（effects: 无） — Open-addressed hash slots (256 x u32 LE) mapping field name to static index+1.
- `static_same_next() -> string`（effects: 无） — For each static table entry, index of the next entry with the same name or U64_MAX.
- `huff_pack() -> string`（effects: 无） — Huffman encoder combined table: 257 little-endian u64 values (right-aligned code \| nbits<<32).
- `huff_trie() -> string`（effects: 无） — Huffman decoder binary trie: internal nodes, each two u16 children (high bit = leaf sym).
- `huff_root() -> string`（effects: 无） — Huffman decoder 14-bit peek table: 16384 u32 entries (payload/node low 16, kind bits 30..31, bit count bits 25..29), followed by 1024 zero pad bytes at offset 65536.

### 模块 `util.anl`

- `hex_val(c: u8) -> u32`（effects: 无）
- `hex_decode(s: string) -> string`（effects: alloc）
- `hex_encode(s: string) -> string`（effects: alloc）

## `std.grpc`（gRPC）

基于 vendored 自 [Antruly/angrpc](https://github.com/Antruly/angrpc) 的实现（`lib/vendor/angrpc/`，由 `scripts/vendor_angrpc.sh` 同步；薄适配层 `lib/std/grpc.anl` 由 `scripts/gen_std_adapter.py` 生成）。导出函数/类型/常量保持 vendor 模块原名、签名与 effects；`grpc_status_result`、`pb_decode_result`、`pb_field_info`、`grpc_meta_entry` 等结构体在适配层重声明并在调用边界转换。gRPC 压缩转发到 `std.zlib`，UTF-8 校验转发到 `std.utf8`（`lib/vendor/angrpc/` 中的兼容 shim）。

- 覆盖 `angrpc` 全部非 `main` 模块：473 个函数、14 个类型（由 `scripts/gen_std_adapter.py` 生成适配层）。

### 模块 `api.anl`

- `angrpc_pb_roundtrip(schema_bytes: string, msg_name: string, msg_bytes: string) -> string`（effects: alloc） — Load a FileDescriptorSet, decode msg_name from bytes, and return canonical re-encoded bytes (empty on error).
- `angrpc_grpc_request_headers_check(meta: string) -> i64`（effects: alloc） — Validate gRPC request headers; returns 0 or a grpc_err_* code.
- `angrpc_grpc_response_headers_check(meta: string) -> i64`（effects: alloc）
- `angrpc_grpc_status_code(http_status: u64, saw_trailers: bool, meta: string) -> i64`（effects: alloc） — Resolve the final gRPC status code from HTTP status, trailers presence, and trailers metadata.
- `angrpc_grpc_timeout_canonical(s: string) -> string`（effects: alloc） — Parse and re-format a grpc-timeout string; empty string when invalid.
- `angrpc_grpc_first_message(buf: string, encoding: u32, max_msg: u64) -> string`（effects: alloc） — Feed buf to a fresh frame parser and return the first decoded message (empty on error/none).

### 模块 `float_bits.anl`

- `w_u64_to_f64(u: u64) -> f64`（effects: 无）
- `w_pow2(e: i64) -> f64`（effects: 无） — Compute 2^e exactly for e in [-1074, 1023] using f64 multiplication.
- `w_bits_to_f64(bits: u64) -> f64`（effects: 无） — Interpret an IEEE-754 binary64 bit pattern as f64.
- `w_f64_to_bits(x: f64) -> u64`（effects: 无） — Return the IEEE-754 binary64 bit pattern of a finite/NaN/Inf f64.
- `w_f32_bits_to_f64_bits(bits: u32) -> u64`（effects: 无） — Widen an IEEE-754 binary32 bit pattern to binary64 bits exactly.
- `w_f32_to_f64_bits(x: f32) -> u64`（effects: 无）
- `w_pow2_f32(e: i64) -> f32`（effects: 无） — Compute 2^e as f32 for e in [-149, 127].
- `w_bits_to_f32(bits: u32) -> f32`（effects: 无） — Interpret an IEEE-754 binary32 bit pattern as f32 without f64 conversion.
- `w_f32_to_bits(x: f32) -> u32`（effects: 无） — Return the IEEE-754 binary32 bit pattern of an f32.
- `w_f64_bits_to_f32_bits(b: u64) -> u32`（effects: 无） — Narrow a binary64 bit pattern to binary32 bits (round-to-nearest-even).
- `w_f64_to_f32_bits(x: f64) -> u32`（effects: 无）

### 模块 `grpc_call.anl`

- `grpc_rpc_unary() -> u32`（effects: 无）
- `grpc_rpc_server_streaming() -> u32`（effects: 无）
- `grpc_rpc_client_streaming() -> u32`（effects: 无）
- `grpc_rpc_bidi() -> u32`（effects: 无）
- `grpc_call_init() -> u32`（effects: 无）
- `grpc_call_req_headers() -> u32`（effects: 无）
- `grpc_call_req_closed() -> u32`（effects: 无）
- `grpc_call_resp_headers() -> u32`（effects: 无）
- `grpc_call_done() -> u32`（effects: 无）
- `grpc_call_failed_state() -> u32`（effects: 无）
- `grpc_ev_request_headers() -> u32`（effects: 无）
- `grpc_ev_response_headers() -> u32`（effects: 无）
- `grpc_ev_message() -> u32`（effects: 无）
- `grpc_ev_trailers() -> u32`（effects: 无）
- `grpc_ev_status() -> u32`（effects: 无）
- `grpc_ev_error() -> u32`（effects: 无）
- `gc_sh() -> u64`（effects: 无）
- `gc_get(h: i64, i: u64) -> u32`（effects: alloc）
- `gc_set(h: i64, i: u64, x: u32) -> unit`（effects: alloc）
- `gc_push(h: i64, x: u32) -> unit`（effects: alloc）
- `gc_set_h(h: i64, slot: u64, v: i64) -> unit`（effects: alloc）
- `gc_get_h(h: i64, slot: u64) -> i64`（effects: alloc）
- `grpc_call_event_count(h: i64) -> u64`（effects: alloc）
- `gc_ev_base(idx: u64) -> u64`（effects: 无）
- `gc_ev_get(h: i64, idx: u64, slot: u64) -> u32`（effects: alloc）
- `grpc_call_events_clear(h: i64) -> unit`（effects: alloc）
- `gc_push_event(h: i64, etype: u32, code: i64, seq: u32, data: string, aux: u32) -> unit`（effects: alloc）
- `grpc_call_event_type(h: i64, i: u64) -> u32`（effects: alloc）
- `grpc_call_event_code(h: i64, i: u64) -> i64`（effects: alloc）
- `grpc_call_event_seq(h: i64, i: u64) -> u32`（effects: alloc）
- `grpc_call_event_len(h: i64, i: u64) -> u64`（effects: alloc）
- `grpc_call_event_compressed(h: i64, i: u64) -> bool`（effects: alloc）
- `grpc_call_event_data(h: i64, i: u64) -> string`（effects: alloc）
- `grpc_call_state(h: i64) -> u32`（effects: alloc）
- `grpc_call_failed(h: i64) -> i64`（effects: alloc）
- `grpc_call_http_status(h: i64) -> u64`（effects: alloc）
- `grpc_call_encoding(h: i64) -> u32`（effects: alloc）
- `grpc_call_message_count(h: i64) -> u64`（effects: alloc）
- `grpc_call_new_typed(role: u32, rpc_type: u32) -> i64`（effects: alloc） — Create a sans-IO call state. role 0=client, 1=server; rpc_type 0..3.
- `grpc_call_new(role: u32) -> i64`（effects: alloc）
- `grpc_call_state_new(role: u32) -> i64`（effects: alloc）
- `gc_unpin_final_meta(h: i64) -> unit`（effects: alloc）
- `grpc_call_reset(h: i64) -> unit`（effects: alloc）
- `grpc_call_free(h: i64) -> unit`（effects: alloc）
- `grpc_call_set_limits(h: i64, max_frame: u64, max_msg: u64) -> bool`（effects: alloc）
- `gc_fail(h: i64, code: i64) -> i64`（effects: alloc）
- `gc_set_parser_encoding(h: i64, enc: u32) -> unit`（effects: alloc）
- `gc_store_status(h: i64, r: grpc_status_result, saw_trailers: bool, meta: string) -> unit`（effects: alloc）
- `grpc_call_final_status(h: i64) -> grpc_status_result`（effects: alloc） — Reparse and return the final status from stored trailers/HTTP status.
- `grpc_call_set_request(h: i64, meta: string) -> i64`（effects: alloc） — Client helper: validate request headers before receiving the response.
- `grpc_call_request_close(h: i64) -> i64`（effects: alloc） — Client helper: mark the request stream half-closed.
- `grpc_call_request_end(h: i64) -> i64`（effects: alloc）
- `grpc_on_headers(h: i64, meta: string) -> i64`（effects: alloc） — Feed HTTP/2 HEADERS (metadata list). Server: request headers then optional response headers after request half-close. Client: response headers.
- `grpc_on_trailers(h: i64, meta: string) -> i64`（effects: alloc） — Feed trailing HEADERS (metadata list). Before response headers on a client this is a Trailers-Only response.
- `gc_accept_message(h: i64, msg: string, compressed: bool) -> i64`（effects: alloc）
- `grpc_on_message(h: i64, msg: string) -> i64`（effects: alloc） — Feed one decoded (unframed) message payload for the inbound side.
- `grpc_on_data(h: i64, buf: string, off: u64, len: u64, end_stream: bool) -> i64`（effects: alloc） — Feed raw DATA bytes: frames messages and optionally marks end_stream.
- `grpc_on_end_stream(h: i64) -> i64`（effects: alloc） — Signal END_STREAM on the inbound stream (server: request half-close; client: response end).

### 模块 `grpc_frame.anl`

- `gf_hdr() -> u64`（effects: 无）
- `gf_ev_size() -> u64`（effects: 无）
- `gf_get(h: i64, i: u64) -> u32`（effects: alloc）
- `gf_set(h: i64, i: u64, x: u32) -> unit`（effects: alloc）
- `gf_push(h: i64, x: u32) -> unit`（effects: alloc）
- `gf_set_handle(h: i64, slot: u64, v: i64) -> unit`（effects: alloc）
- `gf_get_handle(h: i64, slot: u64) -> i64`（effects: alloc）
- `grpc_event_count(h: i64) -> u64`（effects: alloc）
- `gf_event_slot(h: i64, idx: u64, slot: u64) -> u64`（effects: alloc）
- `gf_event_get(h: i64, idx: u64, slot: u64) -> u32`（effects: alloc）
- `grpc_events_clear(h: i64) -> unit`（effects: alloc） — Drop queued events and release their payload pins.
- `gf_push_event(h: i64, etype: u32, seq: u32, code: i64, comp: u32, decl: u32, pin: i64, off: u64, len: u64, flags: u32) -> unit`（effects: alloc）
- `grpc_frames_new_ex(max_frame: u64, encoding: u32, max_msg: u64, strict: bool) -> i64`（effects: alloc） — Create incremental parser: max_frame_len, encoding 0/1/2, max_message_size, strict.
- `grpc_frames_new(max_frame: u64, encoding: u32, max_msg: u64) -> i64`（effects: alloc） — Create strict incremental parser (compressed flag must match grpc-encoding).
- `gf_fail(h: i64, code: i64) -> unit`（effects: alloc）
- `gf_sentinel() -> string`（effects: 无）
- `gf_streq(a: string, b: string) -> bool`（effects: 无）
- `gf_complete(h: i64, payload: string, comp: u32, decl: u32) -> unit`（effects: alloc）
- `gf_try_bulk(h: i64, buf: string, off: u64, len: u64) -> bool`（effects: alloc）
- `grpc_message_frames(h: i64, buf: string, off: u64, len: u64) -> i64`（effects: alloc） — Feed buf[off:off+len] incrementally. Clears old events; returns 0 or a grpc_err_* code.
- `grpc_frames_end(h: i64) -> i64`（effects: alloc） — Signal end of the DATA stream; flags a truncated header/message.
- `grpc_frames_reset(h: i64) -> unit`（effects: alloc）
- `grpc_frames_set_encoding(h: i64, encoding: u32) -> bool`（effects: alloc）
- `grpc_frames_free(h: i64) -> unit`（effects: alloc）
- `grpc_event_type(h: i64, i: u64) -> u32`（effects: alloc）
- `grpc_event_seq(h: i64, i: u64) -> u32`（effects: alloc）
- `grpc_event_code(h: i64, i: u64) -> i64`（effects: alloc）
- `grpc_event_compressed(h: i64, i: u64) -> bool`（effects: alloc）
- `grpc_event_declared_len(h: i64, i: u64) -> u64`（effects: alloc）
- `grpc_event_off(h: i64, i: u64) -> u64`（effects: alloc）
- `grpc_event_len(h: i64, i: u64) -> u64`（effects: alloc）
- `grpc_event_msg(h: i64, i: u64) -> string`（effects: alloc）
- `grpc_frame_peek(buf: string, off: u64, len: u64) -> u64`（effects: 无） — Stateless single-frame header/payload check; returns packed status/flag/len.
- `grpc_frame_peek_status(packed: u64) -> i64`（effects: 无）
- `grpc_frame_peek_flag(packed: u64) -> u32`（effects: 无）
- `grpc_frame_peek_len(packed: u64) -> u64`（effects: 无）
- `grpc_frame_build(flag: u32, payload: string) -> string`（effects: alloc）
- `grpc_frame_encode(msg: string) -> string`（effects: alloc） — Encode an uncompressed length-prefixed gRPC message (flag=0).
- `grpc_frame_encode_compressed(msg: string, encoding: u32) -> string`（effects: alloc） — Encode a message with gzip (1) or deflate/zlib (2); encoding 0 is identity.
- `grpc_frame_encode_to_buffer(hb: i64, msg: string) -> u64`（effects: alloc） — Write an uncompressed frame into a reusable bytes buffer (truncated first); returns frame length.

### 模块 `grpc_headers.anl`

- 类型：`grpc_req_info`、`grpc_resp_info`
- `h_streq(a: string, b: string) -> bool`（effects: 无）
- `h_lower_byte(c: u8) -> u8`（effects: 无）
- `h_prefix_ci(s: string, prefix: string) -> bool`（effects: 无）
- `h_eq_ci_trim(a: string, b: string) -> bool`（effects: 无）
- `h_parse_enc(v: string) -> i64`（effects: 无）
- `h_path_valid(p: string) -> bool`（effects: 无）
- `h_status_digits(s: string) -> i64`（effects: 无）
- `grpc_custom_value_valid(nm: string, vl: string) -> i64`（effects: 无）
- `grpc_request_headers_validate(meta: string) -> grpc_req_info`（effects: alloc） — Validate gRPC request headers (pseudo headers, te, content-type, timeout, metadata).
- `grpc_response_headers_validate(meta: string) -> grpc_resp_info`（effects: alloc） — Validate gRPC response headers; detects Trailers-Only via grpc-status.

### 模块 `grpc_meta.anl`

- 类型：`grpc_meta_entry`
- `g_streq(a: string, b: string) -> bool`（effects: 无）
- `grpc_meta_new() -> i64`（effects: alloc） — Create a metadata builder handle (bytes buffer).
- `grpc_meta_add(h: i64, name: string, value: string) -> bool`（effects: alloc） — Append one name/value pair to a metadata builder.
- `grpc_meta_to_string(h: i64) -> string`（effects: alloc）
- `grpc_meta_take_string(h: i64) -> string`（effects: alloc）
- `grpc_meta_free(h: i64) -> unit`（effects: alloc）
- `grpc_meta_next(meta: string, pos: u64) -> grpc_meta_entry`（effects: 无）
- `grpc_meta_count(meta: string) -> u64`（effects: 无）
- `grpc_meta_nth(meta: string, idx: u64) -> grpc_meta_entry`（effects: 无） — Return the idx-th metadata entry. ok=false when out of range/malformed.
- `grpc_meta_name_at(meta: string, idx: u64) -> string`（effects: alloc）
- `grpc_meta_value_at(meta: string, idx: u64) -> string`（effects: alloc）
- `grpc_meta_get(meta: string, name: string) -> string`（effects: alloc） — First value for name, or empty string when absent.
- `grpc_meta_has(meta: string, name: string) -> bool`（effects: alloc）
- `grpc_meta_count_name(meta: string, name: string) -> u64`（effects: alloc）
- `grpc_meta_join(meta: string, name: string) -> string`（effects: alloc） — All values for name joined with commas (HTTP/2 duplicate semantics).
- `grpc_name_char_ok(c: u8) -> bool`（effects: 无）
- `grpc_meta_name_valid(name: string, allow_pseudo: bool) -> bool`（effects: 无） — Validate an HTTP/2/gRPC header name (allow_pseudo permits a leading colon).
- `grpc_meta_name_is_bin(name: string) -> bool`（effects: 无）
- `grpc_meta_ascii_valid(value: string) -> bool`（effects: 无）
- `grpc_b64_val(c: u8) -> i64`（effects: 无）
- `grpc_b64_segment_valid(s: string) -> bool`（effects: 无） — Validate one Base64 segment (standard alphabet, padded or unpadded).
- `grpc_meta_bin_valid(value: string) -> bool`（effects: 无） — Validate a -bin header value: comma-separated Base64 segments.
- `grpc_b64_decode_segment(s: string) -> string`（effects: alloc）
- `grpc_meta_bin_decode(value: string) -> string`（effects: alloc） — Decode all comma-separated Base64 values of a -bin header and concatenate the bytes.
- `grpc_meta_validate(meta: string) -> i64`（effects: alloc） — Validate a custom metadata list. Returns grpc_err_* (0 = valid).

### 模块 `grpc_status.anl`

- 类型：`grpc_status_result`、`grpc_details_info`、`grpc_timeout_result`
- `gs_ok() -> i64`（effects: 无）
- `gs_bad() -> i64`（effects: 无）
- `gs_streq(a: string, b: string) -> bool`（effects: 无）
- `gs_hex_val(c: u8) -> i64`（effects: 无）
- `grpc_status_known(code: i64) -> bool`（effects: 无）
- `grpc_message_escape(msg: string) -> string`（effects: alloc） — Percent-encode a status message per the gRPC HTTP/2 grammar.
- `grpc_message_unescape(msg: string) -> string`（effects: alloc） — Permissive percent-decoding: invalid escapes are kept literally, never an error.
- `grpc_timeout_parse(s: string) -> grpc_timeout_result`（effects: 无） — Parse a grpc-timeout header value (1..8 digits + H/M/S/m/u/n).
- `grpc_timeout_validate(s: string) -> bool`（effects: 无）
- `grpc_timeout_format(ns: u64) -> string`（effects: alloc） — Format nanoseconds as a canonical grpc-timeout using the largest fitting unit.
- `gs_sext32(u: u64) -> i64`（effects: 无）
- `grpc_rpc_status_parse(s: string) -> grpc_details_info`（effects: alloc） — Parse a google.rpc.Status protobuf payload (fields 1 code, 2 message).
- `gs_parse_dec_i64(s: string) -> i64`（effects: 无） — Parse a non-negative decimal status string; returns -1 on invalid/overflow.
- `grpc_status_default() -> grpc_status_result`（effects: 无）
- `grpc_status_parse(meta: string) -> grpc_status_result`（effects: alloc） — Parse gRPC trailers/headers: grpc-status, grpc-message, grpc-status-details-bin.
- `grpc_http_status_to_code(http_status: u64) -> i64`（effects: 无） — Map a non-200 HTTP status code to a gRPC status (gRPC HTTP/2 mapping).
- `grpc_status_resolve(http_status: u64, saw_trailers: bool, meta: string) -> grpc_status_result`（effects: alloc） — Resolve final status from HTTP status, whether trailers arrived, and trailers metadata.

### 模块 `hex.anl`

- `hex_val(c: u8) -> i64`（effects: 无）
- `hex_encode(s: string) -> string`（effects: alloc） — Lowercase hex encoding of arbitrary bytes.
- `hex_decode_or(s: string, fallback: string) -> string`（effects: alloc） — Decode an even-length hex string; returns fallback on invalid input.

### 模块 `model.anl`

- 类型：`pb_decode_result`、`pb_size_result`、`pb_uint_result`、`pb_schema_result`、`pb_field_info`
- `pb_ok() -> i64`（effects: 无）
- `pb_err_truncated() -> i64`（effects: 无）
- `pb_err_varint_overflow() -> i64`（effects: 无）
- `pb_err_wire_type() -> i64`（effects: 无）
- `pb_err_field_number() -> i64`（effects: 无）
- `pb_err_length() -> i64`（effects: 无）
- `pb_err_utf8() -> i64`（effects: 无）
- `pb_err_depth() -> i64`（effects: 无）
- `pb_err_size() -> i64`（effects: 无）
- `pb_err_group() -> i64`（effects: 无）
- `pb_err_packed() -> i64`（effects: 无）
- `pb_err_schema() -> i64`（effects: 无）
- `pb_err_field() -> i64`（effects: 无）
- `pb_err_type() -> i64`（effects: 无）
- `pb_err_arg() -> i64`（effects: 无）
- `pb_err_unknown() -> i64`（effects: 无）
- `pb_err_required() -> i64`（effects: 无）
- `pb_error_message(code: i64) -> string`（effects: 无）
- `pb_type_double() -> u32`（effects: 无）
- `pb_type_float() -> u32`（effects: 无）
- `pb_type_int64() -> u32`（effects: 无）
- `pb_type_uint64() -> u32`（effects: 无）
- `pb_type_int32() -> u32`（effects: 无）
- `pb_type_fixed64() -> u32`（effects: 无）
- `pb_type_fixed32() -> u32`（effects: 无）
- `pb_type_bool() -> u32`（effects: 无）
- `pb_type_string() -> u32`（effects: 无）
- `pb_type_group() -> u32`（effects: 无）
- `pb_type_message() -> u32`（effects: 无）
- `pb_type_bytes() -> u32`（effects: 无）
- `pb_type_uint32() -> u32`（effects: 无）
- `pb_type_enum() -> u32`（effects: 无）
- `pb_type_sfixed32() -> u32`（effects: 无）
- `pb_type_sfixed64() -> u32`（effects: 无）
- `pb_type_sint32() -> u32`（effects: 无）
- `pb_type_sint64() -> u32`（effects: 无）
- `pb_label_optional() -> u32`（effects: 无）
- `pb_label_required() -> u32`（effects: 无）
- `pb_label_repeated() -> u32`（effects: 无）
- `pb_wire_varint() -> u32`（effects: 无）
- `pb_wire_fixed64() -> u32`（effects: 无）
- `pb_wire_len() -> u32`（effects: 无）
- `pb_wire_sgroup() -> u32`（effects: 无）
- `pb_wire_egroup() -> u32`（effects: 无）
- `pb_wire_fixed32() -> u32`（effects: 无）
- `grpc_code_ok() -> i64`（effects: 无）
- `grpc_code_cancelled() -> i64`（effects: 无）
- `grpc_code_unknown() -> i64`（effects: 无）
- `grpc_code_invalid_argument() -> i64`（effects: 无）
- `grpc_code_deadline_exceeded() -> i64`（effects: 无）
- `grpc_code_not_found() -> i64`（effects: 无）
- `grpc_code_already_exists() -> i64`（effects: 无）
- `grpc_code_permission_denied() -> i64`（effects: 无）
- `grpc_code_resource_exhausted() -> i64`（effects: 无）
- `grpc_code_failed_precondition() -> i64`（effects: 无）
- `grpc_code_aborted() -> i64`（effects: 无）
- `grpc_code_out_of_range() -> i64`（effects: 无）
- `grpc_code_unimplemented() -> i64`（effects: 无）
- `grpc_code_internal() -> i64`（effects: 无）
- `grpc_code_unavailable() -> i64`（effects: 无）
- `grpc_code_data_loss() -> i64`（effects: 无）
- `grpc_code_unauthenticated() -> i64`（effects: 无）
- `grpc_code_name(code: i64) -> string`（effects: 无）
- `grpc_err_ok() -> i64`（effects: 无）
- `grpc_err_flag() -> i64`（effects: 无）
- `grpc_err_frame_size() -> i64`（effects: 无）
- `grpc_err_encoding() -> i64`（effects: 无）
- `grpc_err_compress_flag() -> i64`（effects: 无）
- `grpc_err_decompress() -> i64`（effects: 无）
- `grpc_err_decompressed_size() -> i64`（effects: 无）
- `grpc_err_truncated() -> i64`（effects: 无）
- `grpc_err_meta_name() -> i64`（effects: 无）
- `grpc_err_meta_value() -> i64`（effects: 无）
- `grpc_err_meta_base64() -> i64`（effects: 无）
- `grpc_err_meta_duplicate() -> i64`（effects: 无）
- `grpc_err_http_status() -> i64`（effects: 无）
- `grpc_err_content_type() -> i64`（effects: 无）
- `grpc_err_state() -> i64`（effects: 无）
- `grpc_err_trailers() -> i64`（effects: 无）
- `grpc_err_timeout() -> i64`（effects: 无）
- `grpc_err_message_size() -> i64`（effects: 无）
- `grpc_err_missing_te() -> i64`（effects: 无）
- `grpc_err_pseudo() -> i64`（effects: 无）
- `grpc_err_status_details() -> i64`（effects: 无）
- `grpc_err_arg() -> i64`（effects: 无）
- `grpc_error_message(code: i64) -> string`（effects: 无）
- `pb_default_max_size() -> u64`（effects: 无）
- `pb_default_max_depth() -> u64`（effects: 无）
- `grpc_default_max_message() -> u64`（effects: 无）
- `grpc_default_max_frame() -> u64`（effects: 无）
- `lo32(x: u64) -> u32`（effects: 无）
- `hi32(x: u64) -> u32`（effects: 无）
- `join64(lo: u32, hi: u32) -> u64`（effects: 无）
- `none32() -> u32`（effects: 无）
- `none64() -> i64`（effects: 无）

### 模块 `pb.anl`

- 类型：`pb_dec_res`、`pb_skip_res`
- `pb_hdr_size() -> u64`（effects: 无）
- `pb_rec_size() -> u64`（effects: 无）
- `pvg(h: i64, idx: u64) -> u32`（effects: alloc）
- `pvs(h: i64, idx: u64, x: u32) -> unit`（effects: alloc）
- `pvp(h: i64, x: u32) -> unit`（effects: alloc）
- `pb_h_simple(h: i64) -> bool`（effects: alloc）
- `pb_h_has_unknown(h: i64) -> bool`（effects: alloc）
- `pb_msg_schema(h: i64) -> i64`（effects: alloc）
- `pb_msg_id(h: i64) -> u64`（effects: alloc）
- `pb_h_fcount(h: i64) -> u64`（effects: alloc）
- `pb_h_set_fcount(h: i64, c: u64) -> unit`（effects: alloc）
- `pb_rec_get(h: i64, ri: u64, slot: u64) -> u32`（effects: alloc）
- `pb_rec_set(h: i64, ri: u64, slot: u64, x: u32) -> unit`（effects: alloc）
- `pb_rec_val(h: i64, ri: u64) -> u64`（effects: alloc）
- `pb_rec_pin(h: i64, ri: u64) -> i64`（effects: alloc）
- `pb_rec_child(h: i64, ri: u64) -> i64`（effects: alloc）
- `pb_rec_fidx(h: i64, ri: u64) -> u64`（effects: alloc）
- `pb_rec_flags(h: i64, ri: u64) -> u32`（effects: alloc）
- `pb_msg_new(schema: i64, msg_id: u64) -> i64`（effects: alloc） — Create an empty message handle for schema message id. Returns 0 on invalid schema/id.
- `pb_msg_set_input_pin(h: i64, pin: i64, owns: bool) -> unit`（effects: alloc）
- `pb_record_free_res(h: i64, ri: u64) -> unit`（effects: alloc）
- `pb_msg_clear_records(h: i64) -> unit`（effects: alloc）
- `pb_msg_clear(h: i64) -> unit`（effects: alloc） — Remove all fields and release decoded input pin/children; schema and msg id are kept.
- `pb_msg_free(h: i64) -> unit`（effects: alloc） — Free a message handle, its owned child handles and pins.
- `pb_remove_at(h: i64, ri: u64) -> unit`（effects: alloc）
- `pb_clear_for_set(h: i64, schema: i64, fidx: u64) -> unit`（effects: alloc）
- `pb_prepare_field(h: i64, schema: i64, fidx: u64) -> unit`（effects: alloc）
- `pb_append_record(h: i64, fno: u32, wire: u32, sfp: u32, val: u64, pin: i64, off: u64, len: u64, flags: u32, child: i64) -> u64`（effects: alloc）
- `pb_zext32_bits(u: u64) -> u64`（effects: 无）
- `pb_norm_decode_varint(ty: u32, raw: u64) -> u64`（effects: 无）
- `pb_norm_set_u64(ty: u32, v: u64) -> u64`（effects: 无）
- `pb_norm_set_i64(ty: u32, v: i64) -> u64`（effects: 无）
- `pb_varint_scalar_size(ty: u32, val: u64) -> u64`（effects: 无）
- `pb_emit_varint_scalar(hb: i64, ty: u32, val: u64) -> unit`（effects: alloc）
- `pb_put_varint_u(hb: i64, x: u64) -> unit`（effects: alloc）
- `pb_store_scalar(h: i64, schema: i64, fidx: u64, ty: u32, fno: u32, val: u64) -> unit`（effects: alloc）
- `pb_store_bytes(h: i64, schema: i64, fidx: u64, fno: u32, pin: i64, off: u64, len: u64) -> unit`（effects: alloc）
- `pb_move_record(dst: i64, src: i64, ri: u64) -> unit`（effects: alloc）
- `pb_find_record_by_fidx(h: i64, fidx: u64) -> i64`（effects: alloc）
- `pb_merge_into(dst: i64, src: i64) -> unit`（effects: alloc） — Merge src records into dst following protobuf merge semantics (used for duplicate singular messages).
- `pb_store_child(h: i64, schema: i64, fidx: u64, ty: u32, fno: u32, pin: i64, off: u64, len: u64, child: i64) -> unit`（effects: alloc）
- `pb_decode_packed(h: i64, schema: i64, fidx: u64, ty: u32, fno: u32, s: string, start: u64, end: u64, pin: i64) -> i64`（effects: alloc）
- `pb_skip_unknown(s: string, p: u64, end: u64, fno: u32, wire: u32, depth: u64, max_depth: u64) -> pb_skip_res`（effects: 无）
- `pb_ensure_pin(h: i64, s: string) -> i64`（effects: alloc）
- `pb_store_unknown_field(h: i64, s: string, tag_start: u64, p: u64, end: u64, fno: u32, wire: u32, depth: u64, max_depth: u64, pin: i64) -> pb_dec_res`（effects: alloc）
- `pb_check_required(h: i64, schema: i64, msg_id: u64) -> i64`（effects: alloc）
- `pb_decode_span(h: i64, schema: i64, msg_id: u64, s: string, off: u64, end: u64, depth: u64, max_depth: u64, pin: i64, stop_group: u32) -> pb_dec_res`（effects: alloc）
- `pb_decode_field(h: i64, schema: i64, msg_id: u64, s: string, tag_start: u64, p: u64, end: u64, fno: u64, wire: u32, depth: u64, max_depth: u64, pin: i64) -> pb_dec_res`（effects: alloc）
- `pb_decode_simple_attempt(h: i64, data: string, n: u64) -> i64`（effects: alloc）
- `pb_decode_with_limits(h: i64, data: string, max_size: u64, max_depth: u64) -> pb_decode_result`（effects: alloc） — Decode a protobuf message into an existing handle with explicit size and recursion limits.
- `pb_decode(h: i64, data: string) -> pb_decode_result`（effects: alloc） — Decode a protobuf message using default 64 MiB / depth 100 limits.
- `pb_has_records_for(h: i64, fidx: u64) -> bool`（effects: alloc）
- `pb_emit_default_value(hb: i64, ty: u32, fno: u32) -> unit`（effects: alloc） — Emit tag + default value for a missing map-entry key/value.
- `pb_default_value_size(ty: u32, fno: u32) -> u64`（effects: 无）
- `pb_record_present(h: i64, schema: i64, fidx: u64, ty: u32, ri: u64) -> bool`（effects: alloc）
- `pb_emit_scalar_body(hb: i64, ty: u32, val: u64) -> unit`（effects: alloc）
- `pb_scalar_body_size(ty: u32, val: u64) -> u64`（effects: 无）
- `pb_emit_value(h: i64, ri: u64, ty: u32, hb: i64) -> unit`（effects: alloc）
- `pb_value_size(h: i64, ri: u64, ty: u32) -> u64`（effects: alloc）
- `pb_packed_payload_size(h: i64, fidx: u64, ty: u32) -> u64`（effects: alloc）
- `pb_put_varint_fast(hb: i64, v: u64) -> unit`（effects: alloc）
- `pb_emit_tag_fast(hb: i64, tag: u64) -> unit`（effects: alloc）
- `pb_encode_simple_into(h: i64, hb: i64) -> unit`（effects: alloc）
- `pb_encode_into(h: i64, hb: i64) -> unit`（effects: alloc）
- `pb_calc_size_into(h: i64) -> u64`（effects: alloc）
- `pb_calc_size(h: i64) -> u64`（effects: alloc） — Serialized size in bytes of the message handle's canonical encoding.
- `pb_encode(h: i64) -> string`（effects: alloc） — Serialize the message handle to canonical protobuf bytes.
- `pb_field_count(h: i64) -> u64`（effects: alloc） — Number of decoded/constructed field records, including preserved unknown fields.
- `pb_field_number(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_wire_type(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_is_unknown(h: i64, i: u64) -> bool`（effects: alloc）
- `pb_field_schema_index(h: i64, i: u64) -> i64`（effects: alloc）
- `pb_field_type(h: i64, i: u64) -> u32`（effects: alloc）
- `pb_field_u64(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_i64(h: i64, i: u64) -> i64`（effects: alloc）
- `pb_field_f64(h: i64, i: u64) -> f64`（effects: alloc）
- `pb_field_f32(h: i64, i: u64) -> f32`（effects: alloc）
- `pb_field_span_off(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_span_len(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_bytes(h: i64, i: u64) -> string`（effects: alloc） — Zero-copy bytes/string payload span as a string; empty if not length-delimited.
- `pb_field_string(h: i64, i: u64) -> string`（effects: alloc）
- `pb_submsg(h: i64, i: u64) -> i64`（effects: alloc） — Borrowed child handle for a nested message/group record; do not free while parent lives.
- `pb_field_message_id(h: i64, i: u64) -> u64`（effects: alloc）
- `pb_field_find(h: i64, number: u32, occ: u64) -> i64`（effects: alloc） — Find the occurrence-th (0-based) record with field number; -1 when not found.
- `pb_validate_required(h: i64) -> bool`（effects: alloc）
- `pb_is_int_like(ty: u32) -> bool`（effects: 无）
- `pb_set_scalar_impl(h: i64, number: u32, val: u64, mode: u32) -> bool`（effects: alloc）
- `pb_set_u64(h: i64, number: u32, val: u64) -> bool`（effects: alloc） — Set a scalar integer/bool/enum field from an unsigned/two's-complement value.
- `pb_set_i64(h: i64, number: u32, val: i64) -> bool`（effects: alloc）
- `pb_set_bool(h: i64, number: u32, val: bool) -> bool`（effects: alloc）
- `pb_set_float_impl(h: i64, number: u32, f64bits: u64) -> bool`（effects: alloc）
- `pb_set_f64(h: i64, number: u32, val: f64) -> bool`（effects: alloc）
- `pb_set_f32(h: i64, number: u32, val: f32) -> bool`（effects: alloc） — Set a float or double field from an f32 value.
- `pb_set_bytes_impl(h: i64, number: u32, data: string, check_utf8: bool) -> bool`（effects: alloc）
- `pb_set_bytes(h: i64, number: u32, data: string) -> bool`（effects: alloc） — Set a bytes/string field without UTF-8 validation; pins the data zero-copy.
- `pb_set_string(h: i64, number: u32, data: string) -> bool`（effects: alloc） — Set a string/bytes field; requires valid UTF-8.
- `pb_set_msg(h: i64, number: u32, child: i64) -> bool`（effects: alloc） — Set a message/group field and transfer ownership of child to the parent.
- `pb_add_scalar_impl(h: i64, number: u32, val: u64, mode: u32) -> bool`（effects: alloc）
- `pb_add_u64(h: i64, number: u32, val: u64) -> bool`（effects: alloc）
- `pb_add_i64(h: i64, number: u32, val: i64) -> bool`（effects: alloc）
- `pb_add_bool(h: i64, number: u32, val: bool) -> bool`（effects: alloc）
- `pb_add_float_impl(h: i64, number: u32, f64bits: u64) -> bool`（effects: alloc）
- `pb_add_f64(h: i64, number: u32, val: f64) -> bool`（effects: alloc）
- `pb_add_f32(h: i64, number: u32, val: f32) -> bool`（effects: alloc）
- `pb_add_bytes_impl(h: i64, number: u32, data: string, check_utf8: bool) -> bool`（effects: alloc）
- `pb_add_bytes(h: i64, number: u32, data: string) -> bool`（effects: alloc）
- `pb_add_string(h: i64, number: u32, data: string) -> bool`（effects: alloc）
- `pb_add_msg(h: i64, number: u32, child: i64) -> bool`（effects: alloc） — Append a child message/group to a repeated field and transfer ownership.
- `pb_encode_simple_fast(h: i64, hb: i64) -> i64`（effects: alloc）
- `pb_encode_flat_at(h: i64, hb: i64, pos: u64) -> u64`（effects: alloc）
- `pb_encode_buffer_general(h: i64, hb: i64, eh7: u32) -> u64`（effects: alloc）
- `pb_encode_to_buffer(h: i64, hb: i64) -> u64`（effects: alloc） — Encode into a caller-supplied reusable bytes buffer (truncated first); returns byte length.

### 模块 `schema.anl`

- 类型：`fds_raw`
- `vg(v: i64, i: u64) -> u32`（effects: alloc）
- `vs(v: i64, i: u64, x: u32) -> unit`（effects: alloc）
- `vp(v: i64, x: u32) -> unit`（effects: alloc）
- `vp0n(v: i64, n: u64) -> unit`（effects: alloc）
- `udiv(a: u64, b: u64) -> u64`（effects: 无）
- `s_streq(a: string, b: string) -> bool`（effects: 无）
- `pb_schema_msg_count(s: i64) -> u64`（effects: alloc）
- `pb_schema_field_count_all(s: i64) -> u64`（effects: alloc）
- `pb_schema_enum_count(s: i64) -> u64`（effects: alloc）
- `pb_schema_msg_table(s: i64) -> u64`（effects: alloc）
- `pb_schema_field_table(s: i64) -> u64`（effects: alloc）
- `pb_schema_oneof_table(s: i64) -> u64`（effects: alloc）
- `pb_schema_enum_table(s: i64) -> u64`（effects: alloc）
- `pb_schema_eval_table(s: i64) -> u64`（effects: alloc）
- `pb_schema_any_proto3(s: i64) -> bool`（effects: alloc）
- `s_msg_slot(s: i64, mid: u64, slot: u64) -> u32`（effects: alloc）
- `s_msg_set(s: i64, mid: u64, slot: u64, x: u32) -> unit`（effects: alloc）
- `s_field_slot(s: i64, fidx: u64, slot: u64) -> u32`（effects: alloc）
- `s_field_set(s: i64, fidx: u64, slot: u64, x: u32) -> unit`（effects: alloc）
- `s_oneof_slot(s: i64, oid: u64, slot: u64) -> u32`（effects: alloc）
- `s_enum_slot(s: i64, eid: u64, slot: u64) -> u32`（effects: alloc）
- `s_name_str(s: i64) -> string`（effects: alloc）
- `s_src_str(s: i64) -> string`（effects: alloc）
- `pb_schema_msg_name(s: i64, mid: u64) -> string`（effects: alloc）
- `pb_schema_msg_full_name(s: i64, mid: u64) -> string`（effects: alloc）
- `pb_schema_enum_full_name(s: i64, eid: u64) -> string`（effects: alloc）
- `pb_schema_msg_proto3(s: i64, mid: u64) -> bool`（effects: alloc）
- `pb_schema_msg_map_entry(s: i64, mid: u64) -> bool`（effects: alloc）
- `pb_schema_msg_flags(s: i64, mid: u64) -> u32`（effects: alloc）
- `pb_schema_msg_field_start(s: i64, mid: u64) -> u64`（effects: alloc）
- `pb_schema_msg_field_count(s: i64, mid: u64) -> u64`（effects: alloc）
- `pb_schema_msg_oneof_start(s: i64, mid: u64) -> u64`（effects: alloc）
- `pb_schema_msg_oneof_count(s: i64, mid: u64) -> u64`（effects: alloc）
- `pb_schema_field_name(s: i64, fidx: u64) -> string`（effects: alloc）
- `pb_schema_field_number(s: i64, fidx: u64) -> u32`（effects: alloc）
- `pb_schema_field_type(s: i64, fidx: u64) -> u32`（effects: alloc）
- `pb_schema_field_label(s: i64, fidx: u64) -> u32`（effects: alloc）
- `pb_schema_field_oneof(s: i64, fidx: u64) -> i64`（effects: alloc）
- `pb_schema_field_packed_opt(s: i64, fidx: u64) -> u32`（effects: alloc）
- `pb_schema_field_msg_id(s: i64, fidx: u64) -> u64`（effects: alloc）
- `pb_schema_field_enum_id(s: i64, fidx: u64) -> u64`（effects: alloc）
- `pb_schema_field_flags(s: i64, fidx: u64) -> u32`（effects: alloc）
- `pb_schema_field_proto3(s: i64, fidx: u64) -> bool`（effects: alloc）
- `pb_schema_field_is_map(s: i64, fidx: u64) -> bool`（effects: alloc）
- `pb_schema_field_in_oneof(s: i64, fidx: u64) -> bool`（effects: alloc）
- `pb_schema_field_is_packed(s: i64, fidx: u64) -> bool`（effects: alloc）
- `pb_schema_field_has_presence(s: i64, fidx: u64) -> bool`（effects: alloc） — True when an explicitly present default value must be serialized.
- `pb_schema_find_msg(s: i64, name: string) -> u64`（effects: alloc） — Find a message id by fully qualified name (no leading dot). U64_MAX if absent.
- `pb_schema_find_field(s: i64, mid: u64, number: u32) -> u64`（effects: alloc） — Find a field index inside a message by field number. U64_MAX if absent.
- `fds_raw_zero() -> fds_raw`（effects: 无）
- `fds_raw_next(src: string, pos: u64, end: u64) -> fds_raw`（effects: 无）
- `fds_msg_options_map_entry(src: string, off: u64, end: u64) -> bool`（effects: 无）
- `fds_field_options_packed(src: string, off: u64, end: u64) -> u32`（effects: 无）
- `fds_parse_enum_value(src: string, off: u64, end: u64, evalv: i64) -> i64`（effects: alloc）
- `fds_parse_enum_desc(src: string, off: u64, end: u64, parent_full: string, enumv: i64, evalv: i64, names: i64) -> i64`（effects: alloc）
- `fds_parse_field_desc(src: string, off: u64, end: u64, oneof_base: u64, oneof_count: u64, proto3: bool, fieldv: i64) -> i64`（effects: alloc）
- `fds_parse_message_desc(src: string, off: u64, end: u64, parent_full: string, proto3: bool, msgv: i64, fieldv: i64, oneofv: i64, enumv: i64, evalv: i64, names: i64) -> i64`（effects: alloc）
- `fds_load_file(src: string, off: u64, end: u64, msgv: i64, fieldv: i64, oneofv: i64, enumv: i64, evalv: i64, names: i64) -> i64`（effects: alloc）
- `fds_field_type_name(src: string, fidx: u64, fieldv: i64) -> string`（effects: alloc）
- `fds_resolve_fields(src: string, names_str: string, msgv: i64, fieldv: i64, enumv: i64) -> i64`（effects: alloc）
- `fds_validate_and_sort(msgv: i64, fieldv: i64) -> i64`（effects: alloc）
- `vappend_all(dst: i64, src: i64) -> unit`（effects: alloc）
- `fds_compile_metadata(msgv: i64, fieldv: i64) -> unit`（effects: alloc）
- `fds_build_schema(src: string, src_pin: i64, names_str: string, names_pin: i64, msgv: i64, fieldv: i64, oneofv: i64, enumv: i64, evalv: i64) -> i64`（effects: alloc）
- `pb_schema_load_checked(desc: string) -> pb_schema_result`（effects: alloc） — Load a google.protobuf.FileDescriptorSet (protoc --descriptor_set_out) into a schema handle.
- `pb_schema_load(desc: string) -> i64`（effects: alloc） — Load a FileDescriptorSet; returns 0 on error. See pb_schema_load_checked for the error code.
- `pb_schema_free(s: i64) -> unit`（effects: alloc）
- `pb_schema_enum_value_count(s: i64, eid: u64) -> u64`（effects: alloc）
- `pb_schema_enum_value_number(s: i64, eid: u64, idx: u64) -> i64`（effects: alloc）
- `pb_schema_enum_has_value(s: i64, eid: u64, num: i64) -> bool`（effects: alloc）

### 模块 `wire.anl`

- `w_varint_get(s: string, pos: u64, end: u64) -> pb_uint_result`（effects: 无） — Decode one unsigned 64-bit varint from s[pos:end]. Up to 10 bytes; overflow rejected.
- `w_varint_size(x: u64) -> u64`（effects: 无） — Number of bytes in the canonical varint encoding of x (1..10).
- `w_varint_put(hb: i64, x: u64) -> bool`（effects: alloc） — Append canonical varint bytes for x to a bytes buffer.
- `w_varint_put_n(hb: i64, x: u64) -> unit`（effects: alloc） — Append canonical varint bytes; caller discards the bool result.
- `w_zigzag32_encode(v: i64) -> u64`（effects: 无）
- `w_zigzag32_decode(u: u32) -> i64`（effects: 无）
- `w_zigzag64_encode(v: i64) -> u64`（effects: 无）
- `w_zigzag64_decode(u: u64) -> i64`（effects: 无）
- `w_sext32(u: u64) -> i64`（effects: 无）
- `w_i32_bits(v: i64) -> u64`（effects: 无） — Low 32 bits of v, sign-extended to 64 bits (canonical int32 varint bits).
- `w_sint32_bits(v: i64) -> u64`（effects: 无）
- `w_read_u32_le(s: string, pos: u64) -> u32`（effects: 无）
- `w_read_u64_le(s: string, pos: u64) -> u64`（effects: 无）
- `w_put_u32_le(hb: i64, v: u32) -> unit`（effects: alloc）
- `w_put_u64_le(hb: i64, v: u64) -> unit`（effects: alloc）
- `w_read_u32_be(s: string, pos: u64) -> u32`（effects: 无）
- `w_put_u32_be(hb: i64, v: u32) -> unit`（effects: alloc）
- `w_tag_valid_number(field_no: u64) -> bool`（effects: 无）
- `w_tag_number(tag: u64) -> u64`（effects: 无）
- `w_tag_wire(tag: u64) -> u32`（effects: 无）
- `w_tag_make(field_no: u64, wire: u32) -> u64`（effects: 无）
- `w_type_wire(ty: u32) -> u32`（effects: 无）
- `w_type_packable(ty: u32) -> bool`（effects: 无）
- `w_field_is_map_entry(flags: u32) -> bool`（effects: 无）
- `w_len_delim_size(payload_len: u64) -> u64`（effects: 无）
- `w_tag_size(field_no: u64, wire: u32) -> u64`（effects: 无）

## `std.http1_client`（纯 AnLang HTTP/1.1 客户端）

基于 `std.net` 同步套接字的纯 AnLang HTTP/1.1 客户端，仅支持明文 HTTP（HTTPS 返回 `err_unsupported_scheme`，不静默降级）。所有阻塞操作受单调时钟 deadline 约束，头部/正文/cookie 均有大小上限，错误统一以负值错误码显式返回。

- 错误码：`err_ok`、`err_invalid_arg`、`err_bad_url`、`err_unsupported_scheme`、`err_connect`、`err_timeout`、`err_io`、`err_protocol`、`err_too_large`、`err_too_many_headers`、`err_bad_chunk`、`err_redirect_limit`、`err_invalid_handle`、`error_message(code)`、`error_message` 文本查询
- 默认/上限常量：`default_timeout_ms`、`default_max_body`、`default_max_headers`、`default_max_redirects`、`max_header_bytes`、`max_cookie_count`、`max_cookie_header_bytes`、`max_config_timeout_ms`、`max_config_body`、`max_config_headers`、`max_config_redirects`
- URL：`parse_url`、`parse_url_normalized`、`resolve_location`、`format_url_parts`、`format_origin`
- 请求构建：`request_new`、`request_get`、`request_post`、`build_request`、`build_request_parts`、`method_valid`、`headers_validate_blob`
- 响应头解析：`parse_status_line`、`parse_header_block`、`parse_response_head`、`parse_header_line`；头部查找大小写不敏感（`header_get`、`header_get_all`、`header_has`、`header_count_named`、`header_has_token`），重复头按顺序保留
- 正文解码：`decode_chunked`、`decode_one_chunk`、`parse_chunk_size_line`、`parse_chunk_trailers`、`body_none`、`body_length`、`body_chunked`、`body_close`
- Cookie：`cookie_jar_new`、`cookie_jar_add`、`cookie_jar_get`、`cookie_jar_remove`、`cookie_jar_clear`、`cookie_jar_header`、`cookie_jar_count`（域/路径匹配与大小上限）
- 客户端连接与请求：`client_new`、`client_new_with`、`client_close`、`client_free`、`client_disconnect`、`client_get`、`client_post`、`client_request`、`client_send`、`client_timeout_ms`、`client_max_body`、`client_max_headers`、`client_max_redirects`、`client_cookies`、`client_cookie_get`、`client_clear_cookies`、`client_set_cookie_jar`、`client_add_cookie`；支持 keep-alive 连接复用、重定向上限与基础 cookie 存储

## `std.http1_server`（纯 AnLang HTTP/1.1 服务端会话与路由基础）

基于 `std.net`（POSIX/epoll 或 `anio` provider）的纯 AnLang 同步 HTTP/1.1 服务端切片；请求行与请求头解析复用 `std.http1` 的 `parse_request_with`（含 Host/Content-Length/Transfer-Encoding/版本/头字符合法性校验），请求体 chunked 解码复用 `std.http1` 的 `chunked_*` 解码器。所有阻塞 I/O 受单调时钟 deadline 约束，请求头/正文/连接缓冲均有上限；错误统一返回负值错误码并按类别映射为 400/408/413/417/431/505 等响应。

- 错误码：`err_ok`(0)、`err_invalid_arg`(-1)、`err_io`(-2)、`err_timeout`(-3)、`err_protocol`(-4)、`err_too_large`(-5)、`err_too_many_headers`(-6)、`err_bad_chunk`(-7)、`err_smuggling`(-8，CL+TE/冲突或重复 Content-Length/非法或重复 Transfer-Encoding/HTTP/1.0 TE)、`err_host`(-9，缺失/重复或与 absolute-form 冲突的 Host)、`err_expectation`(-10，非 `100-continue` 的 Expect)、`err_version`(-11)、`err_invalid_handle`(-12)、`err_listen`(-13)、`err_route`(-14)、`err_response`(-15)、`err_eof`(-16)、`err_header_too_large`(-17)、`err_not_found`(-18)；`error_message(code)`、`error_status(code)`、`status_reason(status)` 查询错误名、响应状态码与 reason phrase
- 默认/上限常量：`default_timeout_ms`(5000)、`default_max_body`(1 MiB)、`default_max_headers`(100)、`default_max_header_bytes`(65536)、`default_backlog`(128)、`max_config_timeout_ms`(600000)、`max_config_body`(64 MiB)、`max_config_headers`(1000)、`max_config_header_bytes`(1 MiB)、`min_config_header_bytes`(64)、`max_config_backlog`(4096)
- 请求与请求头：`request` 结构（`state` 1 完成/0 需要更多字节/-1 错误、`error`、`method`、`target`、`path`、`query`、`minor`、`headers`、`body`、`trailers`、`keep_alive`、`head_len`、`body_kind`、`content_length`、`header_count`、`expect_present`、`expect_continue`）、`parse_request_head(buf, max_headers, max_header_bytes) -> request`（复用 `std.http1` 解析，支持 origin/absolute/asterisk-form、HTTP/1.0/1.1 keep-alive 语义与 Expect 标记，拒绝 CRLF 缺失/obs-fold 折行/非法头名值、CL+TE 等请求走私形态并分类返回上述错误码）；头块辅助：`header_add`、`header_set`、`header_remove`、`header_get`、`header_get_all`、`header_count`、`header_count_named`、`header_name_at`、`header_value_at`、`header_has`、`header_has_token`、`header_name_valid`、`header_value_valid`、`header_blob_valid`（NUL 分隔 name/value blob，拒绝 CR/LF/NUL/CTL 头注入）
- 响应构造：`response` 结构（`status`、`reason`、`headers`、`body`、`close`）、`response_make`、`response_text`、`response_json`、`response_redirect`（校验 Location，非法值返回 500 且不带 Location）、`response_header`（非法名/值保持原样）、`build_response`、`build_response_for(method, ...)`、`response_wire` -> `response_build`（`ok`、`error`、`status`、`wire`、`close`、`body_len`）；响应序列化拒绝非法状态码/含 CR/LF 的 reason/畸形头 blob，剥离调用方提供的 `Content-Length`/`Transfer-Encoding`/`Connection` 后统一写入正确长度与连接头，HEAD 抑制正文但保留 Content-Length，1xx/204/304 不发送正文或 Content-Length
- 会话句柄（基于 `std.net` TCP）：`session_new_with(conn, timeout_ms, max_body, max_headers, max_header_bytes)`、`session_new(conn)`、`session_valid`、`session_closed`、`session_timeout_ms`、`session_max_body`、`session_max_headers`、`session_close`、`session_free`（伪造/陈旧/重复释放安全无操作）；`session_read_request(h) -> request` 从连接缓冲解析下一个请求（保留未消费字节用于 pipelining）、按 deadline 读取 Content-Length 或 chunked 请求体（支持扩展/trailer 消费并保留后续流水线请求）、在 `Expect: 100-continue` 且有正文时自动发送 `HTTP/1.1 100 Continue

`，超时/超限/畸形分类返回错误且不静默吞掉；`session_send_continue`、`session_write_response_for`、`session_write_response`、`session_write_error`（写入错误响应并关闭连接）
- 监听器与可运行 demo：`server_bind_with(host, port, backlog, timeout_ms, max_body, max_headers, max_header_bytes)`、`server_new(host, port, backlog)`、`server_valid`、`server_port`、`server_accept(h, timeout_ms)`（返回携带监听器限制的 session 句柄）、`server_free`、`server_run_demo(h, static_root, max_requests) -> serve_result`（顺序 accept 并用内置 demo handler 处理请求，统计 `requests`/`connections` 直到达到 `max_requests` 含错误响应或 accept 超时）；`demo_handle(req, static_root) -> response` 演示路由：GET/HEAD `/hello` 文本、`/json` JSON、POST/PUT/PATCH `/echo` JSON 回显（含 query、X-Test 头与 body）、`/redirect` 302 到 `/hello`、`/header` 回显 X-Test、`/close` 强制关闭、`/empty` 204、`/static/<file>` 静态文件（安全路径解析）、404/405/400/413 分类
- 路由与静态文件：`route_match(pattern, path) -> route_match`（精确段、`:param` 单段捕获、末尾 `*` 通配符；非法/非末尾通配符返回 `err_route`）、`route_param(params, name)`（NUL 分隔捕获对查询）；`static_resolve(root, url_path) -> path_result`、`static_read(root, url_path, max_bytes) -> file_result`（逐段百分号解码，拒绝 `..`/`.` 路径逃逸、编码 `/`/`\`/NUL/控制字符、空路径或越界路径，基于 `std.path.join_confined_or` 限定在 root 内，按扩展名返回 Content-Type，缺失返回 `err_not_found`，超限返回 `err_too_large`）
- 安全边界与限制：复用 `std.http1` 的 framing 防护并将请求走私形态分类为 `err_smuggling`/`err_host`；头注入在请求解析与响应构造两侧拒绝 CR/LF/NUL/CTL；chunked 正文与 Content-Length 正文均受 `max_body` 约束，chunked 原始缓冲另有头部+64 KiB 上界；请求头字节数与头数量分别受 `max_header_bytes`/`max_headers` 约束；会话空闲/部分请求与传输受 `timeout_ms` 单调 deadline 约束；`max_body`/`max_headers`/`max_header_bytes`/`timeout_ms` 配置非法时返回 0 句柄
- 测试：`make http1-server-test`（`tests/http1_server_smoke.py`）覆盖解释器与原生双后端的纯组件（头解析/走私分类/响应注入过滤/HEAD/204/路由/静态路径安全）、AnLang `std.http1_client` loopback（GET/POST/keep-alive 复用/重定向/静态/HEAD/204）以及原始 socket 的分块拆分与 trailer、pipelining、100-continue、坏请求/大头上限/正文上限/超时、路由/静态穿越防护与 `anio` provider smoke；成功输出 `http1 server smoke ok`

## `std.agent`

Agent-Native 垂直切片（Issue #18）：纯 AnLang 实现的类型化工具 schema 与参数校验、最小权限策略、防篡改可重放 HMAC-SHA256 审计日志。不新增编译器或运行时原语，不使用 `unsafe`/`ptr.*`；所有规范化 JSON 使用固定字典序键、补全默认值并按 schema 字段顺序输出，解释器与原生后端逐字节一致。

- 结果类型：`schema_result`（`ok canonical` / `err code detail`）、`args_result`、`policy_result`、`decision`（`allow` / `deny code detail`）、`gate_result`（`allow log` / `deny log code detail` / `err code detail`）、`replay_result`（`ok events head` / `err code seq detail`）
- 常量与上限：`max_fields`（32）、`max_schema_bytes`（65536）、`max_args_bytes`（65536）、`max_policy_rules`（64）、`max_policy_calls`（1000000）、`max_events`（1024）、`max_log_bytes`（4194304）、`max_name_len`（64）、`max_actor_len`（128）、`max_key_len`（1024）、`max_string_len`（65536）、`default_string_max`（4096）、`max_version`（4294967295）、`tag_schema`（`anlang.tool/1`）、`tag_policy`（`anlang.policy/1`）、`zero_hash`（64 个 `0`）
- 错误码与 `error_name(code)`：`code_ok`/`ok`、`code_invalid_json`/`invalid_json`、`code_invalid_argument`/`invalid_argument`、`code_invalid_schema`/`invalid_schema`、`code_unknown_field`/`unknown_field`、`code_missing_field`/`missing_field`、`code_type_mismatch`/`type_mismatch`、`code_range`/`range`、`code_denied_tool`/`denied_tool`、`code_denied_effect`/`denied_effect`、`code_budget_exceeded`/`budget_exceeded`、`code_audit_format`/`audit_format`、`code_audit_tampered`/`audit_tampered`、`code_replay_mismatch`/`replay_mismatch`、`code_limit_exceeded`/`limit_exceeded`、`code_invalid_policy`/`invalid_policy`
- 工具 schema：`tool_schema_canonical(spec_json) -> schema_result` 校验 `anlang.tool/1` 声明（`name`/`version`/`effect`/`fields`；字段类型 `string`/`u64`/`bool`，`required`，`min_len`/`max_len`、`min`/`max` 边界）并输出规范 JSON；拒绝未知键、重复或非法字段名、越界边界与超限输入
- 参数校验：`tool_args_validate(schema_json, args_json) -> args_result` 按 schema 校验运行时 JSON 参数，返回按 schema 字段顺序、仅含已提供字段的规范 JSON；缺失必填字段、未知字段、类型或范围错误、超限或非对象输入返回对应错误码
- 权限策略：`policy_canonical(spec_json) -> policy_result` 校验 `anlang.policy/1` 声明（`allow` 为精确 `tool`+`effect` 对、无通配符，`max_calls` 调用预算）并输出规范 JSON；`policy_authorize(policy_json, schema_json, calls_so_far) -> decision` 默认拒绝，预算优先检查，工具与效果不匹配分别返回 `denied_tool`/`denied_effect`
- 审计日志：`audit_gate(log, key, actor, policy_json, schema_json, args_json) -> gate_result` 校验输入、验证既有日志链、评估策略（默认拒绝 + `max_calls`）并追加一条规范 HMAC-SHA256 链式事件（记录 allow/deny）；失败返回结构化错误且不修改输入日志。`audit_verify(log, key) -> replay_result` 校验日志格式、规范事件与 HMAC 链，`audit_replay(log, key, policy_json) -> replay_result` 额外按策略确定性重放每个决策（不一致返回 `replay_mismatch` 与序号），`audit_count(log)`/`audit_head(log)` 返回有效事件数与链头哈希。每行格式为 `<规范事件 JSON>\t<64 位小写十六进制 HMAC>\n`，链哈希输入为 `prev_hash + "\n" + body`（初始哈希 `zero_hash`），HMAC key 长度 1–1024 字节且不写入日志
- 测试：`make agent-native-test`（`tests/agent_native_smoke.py`），解释器与原生后端逐字节对拍并与独立 Python 参考模型比较，覆盖 schema/args/policy/audit/replay 正反例、权限拒绝、篡改与重放检测、确定性序列化及 ASan/LSan

## `std.agent_memory`

Agent 记忆存储垂直切片（接在 `std.agent` 之上）：纯 AnLang 实现的命名空间化类型记录存储，支持 `string`/`u64`/`bool` 值、按 key 的 get/set/delete/list、逐记录版本与全局更新计数、确定性规范 JSON 序列化、容量上限与稳定错误码。不新增编译器或运行时原语，不使用 `unsafe`/`ptr.*`；存储为不可变规范 JSON 字符串，所有变更返回新存储字符串，跨模块与解释器/原生后端逐字节一致。当前仓库可读的 Issue #18 迁移记录未包含 memory 细则，设计以本切片与 `std.agent` 约定为准（详见 `docs/AGENT_NATIVE.md`）。

- 存储格式（标签 `anlang.memory/1`）：`{"memory":"anlang.memory/1","records":[...],"updates":N}`；每条记录为 `{"key":...,"ns":...,"type":"string|u64|bool","value":...,"version":V}`，根键与记录键均按固定字典序输出；`records` 按 `(namespace, key)` 的 UTF-8 字节字典序严格升序排列、禁止重复。`memory_new() -> string` 返回空存储 `{"memory":"anlang.memory/1","records":[],"updates":0}`。`memory_canonical(store) -> canonical_result` 校验并逐字节返回规范存储；空白、键序、记录序、转义非规范、未知/缺失字段、错误标签或重复记录均以 `invalid_store` 拒绝。
- 结果类型：`get_result`（`ok_string value version` / `ok_u64 value version` / `ok_bool value version` / `err code detail`）、`set_result`（`ok store version updates` / `err code detail`）、`delete_result`（`ok store updates` / `err code detail`）、`list_result`（`ok canonical count` / `err code detail`）、`stats_result`（`ok records namespaces updates bytes` / `err code detail`）、`canonical_result`（`ok canonical` / `err code detail`）
- 常量与上限：`max_records`（8，跨命名空间总记录上限）、`max_namespace_len`（64 字节）、`max_key_len`（128 字节）、`max_value_len`（4096 字节，仅 string 值）、`max_store_bytes`（262144 字节）、`tag_memory`（`anlang.memory/1`）。命名空间与 key 非空且仅接受 ASCII `[A-Za-z0-9_.-]`
- 错误码与 `error_name(code)`：`code_ok`/`ok`（0）、`code_invalid_store`/`invalid_store`（1）、`code_invalid_namespace`/`invalid_namespace`（2）、`code_invalid_key`/`invalid_key`（3）、`code_not_found`/`not_found`（4）、`code_type_mismatch`/`type_mismatch`（5）、`code_limit_exceeded`/`limit_exceeded`（6）；未知码返回 `unknown`。`detail` 为稳定短标识（如 `empty`、`json`、`root`、`tag`、`updates`、`records`、`record`、`ns`、`key`、`type`、`value`、`version`、`sort`、`canonical`、`store`）
- 读取与列举：`memory_get(store, ns, key) -> get_result` 返回类型化值与记录版本；缺失返回 `not_found`/`key`。`memory_list(store, ns) -> list_result` 返回该命名空间规范记录数组（按 key 升序）与数量；`memory_keys(store, ns) -> list_result` 返回规范字符串 key 数组；`memory_namespaces(store) -> list_result` 返回按字典序排列的命名空间数组与数量；`memory_stats(store) -> stats_result` 返回记录数、命名空间数、更新计数与规范存储字节数
- 写入与删除：`memory_set_string(store, ns, key, value)`、`memory_set_u64(store, ns, key, value)`、`memory_set_bool(store, ns, key, value)` 均返回 `set_result`；新建记录版本为 1，同类型覆盖版本加 1、`updates` 加 1（即使写入相同值也递增），跨类型覆盖返回 `type_mismatch`/`key`；新记录达到 `max_records` 返回 `limit_exceeded`/`records`（已有记录覆盖不受限），超长 string 值返回 `limit_exceeded`/`value`，结果超过 `max_store_bytes` 返回 `limit_exceeded`/`store`，版本或 `updates` 饱和返回 `limit_exceeded`/`version` 或 `updates`。`memory_delete(store, ns, key) -> delete_result` 删除现存记录并递增 `updates`，缺失返回 `not_found`/`key`
- 参数校验顺序：先校验命名空间（`invalid_namespace`/`ns`）、key（`invalid_key`/`key`）与 string 值长度（`limit_exceeded`/`value`），再解析校验存储；输入错误不修改原存储字符串
- 测试：`make agent-memory-test`（`tests/agent_memory_smoke.py`），解释器与原生后端逐字节对拍并与独立 Python 参考模型比较，覆盖类型化读写/更新、版本与更新计数、规范化固定点、非法存储/标识符/跨类型/容量边界、跨模块导入（helper 模块调用）以及 ASan/LSan 与原生二次运行确定性

## `std.agent_journal`

确定性执行与重放垂直切片（RFC item 5，接在 `std.agent`/`std.agent_memory` 之上）：纯 AnLang 实现的带序号 typed 事件执行日志、冻结时间与随机数游标、记录/重放两阶段、期望与确定性校验、篡改检出、有界容量与统计计数。不新增编译器或运行时原语，不使用 `unsafe`/`ptr.*`；日志为不可变规范 JSON 字符串（标签 `anlang.journal/1`），固定字典序键序并携带 SHA-256 摘要，解释器与原生后端逐字节一致（详见 `docs/AGENT_NATIVE.md`）。

- 日志格式（`anlang.journal/1`）：根对象固定键序 `cursor`、`digest`、`events`、`journal`、`phase`、`pos`、`seed`、`time`；每个事件固定键序 `kind`、`name`、`seq`、`type`、`value`。`kind` 为 `model_call`/`tool_call`/`io`/`time`/`random`，载荷类型 `type` 为 `string`/`u64`/`bool`；事件号 `seq` 从 1 连续递增；`time`/`random` 事件载荷必须为 `u64`。`digest` 为不含自身成员规范体的 SHA-256 小写十六进制摘要。
- 阶段与状态：根字段 `phase` 为 `record` 或 `replay`；`seed` 为 PRNG 种子，`time` 为冻结时间值，`cursor` 为已消费随机数游标，`pos` 为重放位置（record 阶段必须为 0；replay 阶段 `pos <= len(events)` 且 `cursor` 等于前 `pos` 个事件中的 random 事件数；record 阶段 `cursor` 等于全部 random 事件数）。
- 结果类型：`canonical_result`（`ok canonical` / `err code detail`）、`journal_result`（`ok journal` / `err code detail`）、`step_result`（`ok journal seq kind name vtype sval uval bval` / `err code detail seq`）、`stats_result`（`ok events model_calls tool_calls io_events time_events random_events cursor pos bytes` / `err code detail`）、`verify_result`（`ok events random_events digest` / `err code detail seq`）
- 常量与上限：`max_events`（16）、`max_journal_bytes`（65536 字节）、`max_name_len`（64 字节）、`max_value_len`（4096 字节，string 载荷）、`tag_journal`（`anlang.journal/1`）、`phase_record`/`phase_replay`、`kind_model_call`/`kind_tool_call`/`kind_io`/`kind_time`/`kind_random`、`type_string`/`type_u64`/`type_bool`。事件名称非空且仅接受 ASCII `[A-Za-z0-9_.-]`
- 错误码与 `error_name(code)`：`code_ok`/`ok`（0）、`code_invalid_journal`/`invalid_journal`（1）、`code_invalid_kind`/`invalid_kind`（2）、`code_invalid_name`/`invalid_name`（3）、`code_invalid_type`/`invalid_type`（4）、`code_invalid_value`/`invalid_value`（5）、`code_limit_exceeded`/`limit_exceeded`（6）、`code_invalid_phase`/`invalid_phase`（7）、`code_replay_mismatch`/`replay_mismatch`（8）、`code_tampered`/`tampered`（9）；未知码返回 `unknown`
- 记录 API：`journal_new(seed, frozen_time) -> string` 返回空 record 日志。`journal_record_string`/`journal_record_u64`/`journal_record_bool(journal, kind, name, value)` 仅接受 `model_call`/`tool_call`/`io` 效果事件并追加记录；`journal_record_time(journal, name)` 记录冻结时间值 `time`；`journal_record_random(journal, name)` 以 `mix64(seed + cursor)`（SplitMix64 混合、u64 回绕）生成随机值并递增 `cursor`。记录阶段达到 `max_events` 或结果超过 `max_journal_bytes` 返回 `limit_exceeded`
- 重放 API：`journal_begin_replay(journal) -> journal_result` 将校验通过的 record 日志转为 replay 阶段（`pos=0`、`cursor=0`）。`journal_replay_event(journal, kind, name, vtype) -> step_result` 校验当前 `pos` 处事件类型/名称/载荷类型与调用期望一致（否则 `replay_mismatch`），对 `time`/`random` 重新计算确定性值并比对（不一致为 `tampered`/`value`），随后推进 `pos`/`cursor` 并返回记录载荷值，不执行任何真实调用；事件耗尽返回 `replay_mismatch`/`end`
- 校验与统计：`journal_canonical(journal) -> canonical_result` 严格校验规范形式（标签、根/事件固定键集合、字段类型与边界、序号连续、阶段不变量、摘要与规范字节逐字节一致），并逐字节返回；摘要不匹配返回 `tampered`/`digest`。`journal_verify(journal) -> verify_result` 额外重算全部 `time`/`random` 事件确定性值并返回事件数、随机数与摘要。`journal_stats(journal) -> stats_result` 返回总事件数、各类事件计数、`cursor`、`pos` 与规范字节数
- 测试：`make agent-journal-test`（`tests/agent_journal_smoke.py`），解释器与原生后端逐字节对拍并与独立 Python 参考模型比较，覆盖记录→重放一致、冻结时间/随机游标、篡改（空白/键序/摘要/确定性值/类型名称/序号/游标/阶段）拒绝、容量与边界（16 事件、64/65 字节名称、4096/4097 字节载荷、64 KiB 日志上限）、负例校验、跨模块导入（helper 模块调用）、原生二次运行确定性及 ASan/LSan；源码检查确认无 `unsafe`/`ptr.*`
## `std.agent_collab`

多 Agent 协作垂直切片（接在 `std.agent` 与 `std.agent_memory` 之上，Issue #18）：纯 AnLang 实现的命名频道、受控 handoff、共享任务队列（owner/状态/优先级）、string/u64/bool typed 消息、确定性排序、有界容量与背压稳定错误码、规范序列化 `anlang.collab/1`、按序号可查询历史与统计。不新增编译器或运行时原语，不使用 `unsafe`/`ptr.*`；协作状态为不可变规范 JSON 字符串，所有变更返回新状态字符串与 1-based 历史序号，跨模块与解释器/原生后端逐字节一致。

- 状态格式（标签 `anlang.collab/1`）：`{"channels":[...],"format":"anlang.collab/1","history":[...],"tasks":[...]}`；根键固定，频道对象键序 `cap`/`messages`/`name`，消息对象键序 `body`/`channel`/`kind`/`seq`/`sender`，任务对象键序 `handoff`/`id`/`owner`/`priority`/`status`/`version`，历史事件键序 `agent`/`channel`/`detail`/`kind`/`seq`/`task`。频道按名称 UTF-8 字节字典序升序，任务按 `(priority 降序, id 升序)`，消息与历史按序号严格升序；排序不依赖哈希迭代顺序。`collab_new() -> string` 返回规范空状态；`collab_canonical(state) -> canonical_result` 严格校验并逐字节返回规范状态（空白/键序/转义等非规范序列化返回 `invalid_state`/`canonical`）。
- 结果类型：`collab_result`（`ok state seq` / `err code detail`）、`recv_result`（`ok_string state seq msg_seq sender value` / `ok_u64 ...` / `ok_bool ...` / `err code detail`）、`canonical_result`（`ok canonical` / `err code detail`）、`list_result`（`ok canonical count` / `err code detail`）、`item_result`（`ok canonical` / `err code detail`）、`stats_result`（`ok channels messages tasks open active blocked done pending_handoffs history bytes` / `err code detail`）、`count_result`（`ok count` / `err code detail`）
- 常量与上限：`max_channels`（8）、`max_tasks`（8）、`max_channel_cap`（8）、`max_history`（64）、`max_message_len`（4096 字节，仅 string 消息体）、`max_name_len`（64）、`max_agent_len`（64）、`max_task_len`（64）、`max_state_bytes`（262144）、`tag_collab`（`anlang.collab/1`）、`status_open`/`status_active`/`status_blocked`/`status_done`、`kind_string`/`kind_u64`/`kind_bool`。频道名/agent/任务标识非空且仅接受 ASCII `[A-Za-z0-9_.-]`
- 错误码与 `error_name(code)`：`code_ok`/`ok`（0）、`code_invalid_state`/`invalid_state`（1）、`code_invalid_argument`/`invalid_argument`（2）、`code_invalid_channel`/`invalid_channel`（3）、`code_invalid_task`/`invalid_task`（4）、`code_not_found`/`not_found`（5）、`code_backpressure`/`backpressure`（6）、`code_denied`/`denied`（7）、`code_conflict`/`conflict`（8）、`code_limit_exceeded`/`limit_exceeded`（9）、`code_invalid_status`/`invalid_status`（10）；未知码返回 `unknown`。`detail` 为稳定短标识（如 `empty`、`json`、`root`、`tag`、`channels`、`cap`、`messages`、`kind`、`body`、`channel`、`seq`、`sort`、`owner`、`handoff`、`version`、`id`、`agent`、`detail`、`event`、`task`、`message`、`canonical`）
- 命名频道与 typed 消息：`channel_create(state, channel, cap, agent) -> collab_result` 创建容量 `1..max_channel_cap` 的有界频道；`message_send_string(state, channel, sender, body)` / `message_send_u64(..., body: u64)` / `message_send_bool(..., body: bool)` 发送 typed 消息，频道满返回 `backpressure`/`channel`；`message_recv(state, channel, receiver) -> recv_result` 按 FIFO 弹出最旧消息并返回类型化值、变更历史序号、原消息序号与 sender，空频道返回 `not_found`/`message`
- 共享任务队列与 handoff：`task_create(state, task, priority, agent)` 创建 `open` 无 owner 任务；`task_claim(state, task, agent)` 领取为 `active` 并成为 owner；`task_set_status(state, task, agent, status)` 仅允许 owner 按 `active`/`blocked`/`done` 合法迁移修改状态；`handoff_request(state, task, from_agent, to_agent)` 仅 owner 对 `active`/`blocked` 且无 pending handoff 的任务发起（禁止自 handoff），`handoff_accept` 仅指定目标 agent 接受并成为新 owner，`handoff_reject` 仅目标 agent 拒绝且 owner 不变；pending handoff 期间 `task_set_status` 返回 `conflict`/`handoff`
- 历史与查询：每次成功变更追加连续 `seq` 的规范事件（`channel_created`/`message_sent`/`message_received`/`task_created`/`task_claimed`/`task_status_changed`/`handoff_requested`/`handoff_accepted`/`handoff_rejected`）；`channel_get`/`channel_list`、`task_get`/`task_list`/`task_list_status`、`history_get(state, seq)`/`history_list`/`history_count`、`collab_stats` 返回规范对象/数组、计数与统计（状态计数、pending handoff、规范状态字节数）
- 测试：`make agent-collab-test`（`tests/agent_collab_smoke.py`），解释器与原生后端逐字节对拍并与独立 Python 参考模型比较，覆盖频道/消息/任务/handoff/历史/统计正例、非法参数/状态/权限/非规范序列化负例、容量/长度/历史边界、背压、确定性重跑、跨模块导入（helper 模块调用）以及 ASan/LSan
## `std.http2_h2c`（HTTP/2 cleartext 帧与连接层）

基于 `std.http2`（HPACK、帧解析/序列化、HTTP/2 语义校验与增量连接状态机）与 `std.net` 的纯 AnLang HTTP/2 明文（h2c）帧与连接层，提供严格帧编解码、连接状态机、同步 client/server 请求应答与有界 I/O 超时。

- 错误码：`err_ok` (0)、`err_invalid_arg` (-1)、`err_connect` (-2)、`err_timeout` (-3)、`err_io` (-4)、`err_eof` (-5)、`err_protocol` (-6)、`err_stream` (-7)、`err_frame_size` (-8)、`err_flow_control` (-9)、`err_hpack` (-10)、`err_invalid_handle` (-11)、`err_limit` (-12)、`err_closed` (-13)、`err_headers` (-14)，`error_message(code)` 返回错误名。
- 限制与常量：`default_timeout_ms` 5000、`max_config_timeout_ms` 600000、`default_max_frame` 16384、`min_config_frame` 16384、`max_config_frame` 16777215、`default_max_header_list` 65536、`default_max_streams` 100、`default_initial_window` 65535、`max_initial_window` 2147483647、`max_header_block` 1048576、`max_config_streams` 4294967295、`max_config_backlog` 4096。
- 严格帧编解码：`frame_encode_data`、`frame_encode_headers`、`frame_encode_priority`、`frame_encode_rst_stream`、`frame_encode_settings`、`frame_encode_ping`、`frame_encode_goaway`、`frame_encode_window_update`、`frame_encode_continuation`、`frame_encode_unknown`、`frame_parse_strict(buf, off, len, max_frame_size, role)`。
- 校验与头块辅助：`stream_id_valid_client`、`stream_id_valid_server`、`hdr_blob_add`、`headers_get`。
- 监听与连接生命周期：`server_listen`、`server_port`、`server_close`、`conn_server_new_ex`、`conn_server_new`、`conn_client_new_ex`、`conn_client_new`、`conn_close`、`conn_free`、`conn_valid`。
- 出站与同步交换：`conn_open_stream`、`conn_send_headers`、`conn_send_data`、`conn_send_ping`、`conn_ping`、`conn_send_window_update`、`conn_send_rst`、`conn_send_goaway`、`conn_shutdown`、`conn_read_frame`、`conn_read_frame_ex`、`client_request`、`server_read_request`、`server_send_response`、`server_send_trailers`。
- 连接与流状态：`conn_role`、`conn_timeout_ms`、`conn_socket`、`conn_local_max_frame`、`conn_peer_max_frame`、`conn_peer_max_streams`、`conn_peer_initial_window`、`conn_peer_connection_window`、`conn_stream_count`、`conn_stream_send_window`、`conn_stream_recv_window`、`conn_stream_state`、`conn_settings_acked`、`conn_goaway_received`、`conn_goaway_last`、`conn_goaway_code`、`conn_frames_sent`、`conn_frames_received`、`conn_last_error`。
- 范围说明：仅实现 h2c 明文 TCP 同步交换（loopback/客户端-服务端），不包含 TLS/ALPN、HTTP/1.1 升级、服务器并发调度或推送；`conn_shutdown` 使用内部记录的最高 peer stream（当前未跟踪时为 0）。双后端测试见 `make http2-frames-test`（`tests/http2_frames_smoke.py`），覆盖帧尺寸/stream id/CONTINUATION 顺序/SETTINGS ACK/PING 回显/flow-control/RST/GOAWAY 负例及 loopback 与原始字节对端场景。

