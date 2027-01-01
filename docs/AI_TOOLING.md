# AI 工具链：Skill 与 MCP

AnLang 的目标之一是让 AI 能直接开发、验证和调试程序，因此仓库同时维护 AI 技能、MCP 服务器和机器可读接口。

## MCP 服务器

- 实现：`mcp/anlang_mcp.py`（Python 标准库，stdio JSON-RPC，无需额外依赖）
- 配置：仓库根目录 `.mcp.json`，启动 `python3 mcp/anlang_mcp.py`
- 协议：`initialize`、`ping`、`tools/list`、`tools/call`、`resources/list`、`resources/read`

### 工具

| 工具 | 作用 |
|---|---|
| `anlang_check` | 解析、类型检查、所有权/借用/区域/边界/效果验证，返回诊断（支持 path 或内联 source；`--json` 含 `suggestion` 字段） |
| `anlang_run` | 参考解释器运行，可指定 entry 和 args |
| `anlang_native_run` | 调用 `clang -O2` 编译并执行原生程序 |
| `anlang_build` | 编译原生可执行文件、C ABI 动态库（`--shared`）、C ABI 静态库归档（`--static`）或原生 AnLang ABI 动态库（`--anl-shared`，生成依赖 `libanlangrt.so.1` 的 `.anl.so` 与伴随 `.anh`）到指定路径；支持 `cpu` 与 `target`（`host`/`linux`/`windows`）；CLI 另有 `--module-graph-json PATH` / `--module-graph-log` 输出逐模块 rebuilt/reused 重建决策、`--repro-manifest FILE` 生成确定性构建清单与 `verify-repro-manifest <manifest.json>` 校验（MCP 暂不暴露） |
| `anlang_emit_llvm` | 返回生成的 LLVM IR 文本；支持 `cpu` 与 `target`（Linux/Windows triple 与 datalayout） |
| `anlang_fmt` | 返回稳定规范格式化结果 |
| `anlang_summary` | 返回模块/类型/函数的 JSON 摘要（含 doc），可按符号过滤 |
| `anlang_anhi` | 导出 `.anhi` 机器可读接口 JSON（含 doc，`anlangc anhi`） |
| `anlang_deps` | 返回模块和 import 依赖列表（`anlangc deps`） |
| `anlang_stdlib` | 动态汇总 `lib/std` 所有标准库模块的接口摘要 |
| `anlang_tests` | 运行 `make test` |
| `anlang_bench` | 运行 `make bench` 并返回基线对比结果 |
| `anlang_consistency` | 运行解释器/原生一致性 + ASan/LSAN 检查（`make consistency-test`） |
| `anlang_backend_test` | 运行原生后端 own/shared/region/reborrow/check.cond 回归（`make backend-test`） |
| `anlang_io_test` | 运行文件/stdin/args/env 双后端 smoke test（`make io-test`） |
| `anlang_sync_test` | 校验 Skill/MCP/文档/标准库/Makefile 同步（`make sync-test`） |
| `anlang_provider_test` | 跨 provider 一致性安全门禁（`make provider-test`） |
| `anlang_security_test` | 安全/属性/fuzz 测试入口（`make safety-test`、`make fuzz-gate-test`） |

### 资源

- `anlang://docs/anl`
- `anlang://docs/stdlib`
- `anlang://docs/llvm`
- `anlang://docs/benchmarks`
- `anlang://docs/ffi`
- `anlang://docs/backends`
- `anlang://docs/memory`

## Agent Skills

- `.claude/skills/anlang/SKILL.md`：写、检查、运行和优化 AnLang 程序的 AI 操作规范。
- `.claude/skills/anlang-dev/SKILL.md`：修改编译器、验证器、LLVM 后端、标准库、基准和 AI 工具的工程规范。

## 验证

```sh
make mcp-test          # 启动 MCP 服务器并验证 initialize/tools/run/stdlib/resources
make sync-test         # 校验 Skill/MCP/文档/标准库/Makefile 同步
make stdlib-evidence-test # 运行标准库验收证据仪表盘 gate：tests/stdlib_evidence_smoke.py（70 模块证据表行数=实际=MCP 计数、真实 commit 列、关键 smoke fresh marker/历史 log marker、诚实 fresh/本轮未重跑状态、拒绝临时目录路径、`--write` 幂等、双后端缺口回归与 audit backlog 校验）+ tests/stdlib_evidence_refresh_3_smoke.py（docs/STDLIB.md 双副本逐字节一致、GAT 7B/trait objects 8A/coro match+try-result/os UDP multicast/gmap-gset each-fold 刷新切片 marker 与日志、GAT 7C/7D、trait objects 8B–8E、Windows VM/MinGW、kqueue/macOS 未验证/进行中状态与双后端正反例/边界测试，输出 `STDLIB EVIDENCE REFRESH 3 OK`；证据见 docs/evidence/STDLIB_EVIDENCE.md）+ tests/stdlib_evidence_refresh_4_smoke.py（第 4 轮刷新：GAT 7C 泛型/契约 `traits-gat-generic-test`/`traits-gat-contract-test` 与 trait objects 8B/8C `traits-object-safety-test`/`traits-object-dyn-test` 的切片行、marker 与原始日志，7C/8B/8C 已实现且 7D/8D/8E 仍为未验证/进行中的诚实状态，既有断言与期望值保持并新增双后端正反例/边界测试，输出 `STDLIB EVIDENCE REFRESH 4 OK`）
make anhi-test          # 校验 .anhi 接口导出 JSON
make fuzz-test         # 解析器/检查器/验证器变异 smoke fuzz
make fuzz-gate-test    # 固定种子确定性安全/鲁棒性 fuzz 门禁（词法/语法、JSON、path、UTF-8 纯函数双后端 + ASan/LSan + 资源有界，see docs/SECURITY_TESTING.md）
make ir-fuzz-test      # 固定种子 Core IR/.anl 变异 fuzz 门禁（tests/ir_fuzz_smoke.py）：含 own/shared/region/reborrow/check.cond 种子与结构化变异；接受用例 emit-llvm/clang 编译运行、解释器对拍、IR banned-token 扫描，release 与 ASan/UBSan 二轮，支持 FUZZ_SEED/FUZZ_ITERS/IR_FUZZ_REPORT
make ir-fuzz-bench-test # ir-fuzz 与 bench-size 门禁正反例 smoke（注入坏输入拒绝、基线篡改触发失败）
make visibility-test   # ANL 函数 pub/private 可见性测试
make import-limits-test # 导入展开动态表与低栈门禁（tests/import_limits_smoke.py，IMPORT_LIMITS_OK）：>64 模块（70）、单模块 >32 导入（40）、模块内 >1024 函数/类型/常量（1100 each）、跨模块调用、确定性 run/lower、1 MiB 栈限制与循环/缺失导出负例
make diag-test         # JSON 诊断 suggestion 字段测试
make vec-test          # std.vec 动态向量双后端测试
make containers-test   # std.deque / std.bitset / std.pq 双后端测试
make strmap-test       # std.strmap 字符串键哈希映射双后端测试（含 tests/strmap_arena_smoke.py 的 arena 槽段存储、伪造/重复句柄与失败原子性）
make strmap-arena-test # std.strmap 1–2 个 std.mem arena 槽段存储、边界容量、伪造/损坏头部与 ASan/LSan 双后端测试（tests/strmap_arena_smoke.py）
make vec64-test        # std.vec64 动态 u64 向量双后端测试
make gvec-test         # std.gvec 泛型 Vec<T>（u8/u32/u64）与只读迭代器双后端测试
make gvec-each-test    # std.gvec 纯回调 each<T>/fold<T, U> 双后端测试
make generics-borrow-test # std.gvec get_ref/get_mut、regions 签名与借用元素访问双后端测试（阶段 12(f2b2)-4e-1）
make generics-borrow-alias-test # 缓冲贷款表与 i64 句柄来源/别名追踪、别名写入/释放拒绝双后端测试（阶段 12(f2b2)-4e-2）
make gopt-test         # std.gopt 泛型 Option<T> 双后端测试
make gpair-test        # std.gpair 泛型 Pair<T, U> 双后端测试
make gres-test         # std.gres 泛型 Res<T, E> 双后端测试
make gdeque-test       # std.gdeque 泛型 Deque<T>（含 pop/set/clear 与只读迭代器）双后端测试
make gdeque-each-test  # std.gdeque 纯回调 each<T>/fold<T, U> 双后端测试
make gstrmap-test      # std.gstrmap 泛型字符串键映射（u8/u32/u64 值，实现 A/B/C，含固定种子墓碑/伪造头部 fuzz 与 .anh 变更检测）双后端测试
make gpq-test          # std.gpq 泛型优先队列 GPQ<T>（u8/u32/u64 元素 + 显式纯比较器函数值，实现 A/B/C：new/push/pop/peek_or/clear/free、稳定 FIFO、seq 饱和与重置、泛型库 .anh 模板往返/变更与缺失检测、固定种子伪造/损坏头部 fuzz 与纯调用者效果负例）双后端测试
make gmap-test         # std.gmap 泛型哈希映射 GMap<K, V>（u8/u32/u64 键值 + 显式纯哈希/相等函数值，实现 A/B/C：new/len_h/capacity_h/len/capacity/contains/contains_h/get_or/get_or_h/put/remove/clear/rehash/free、70% 负载增长/墓碑压缩/最大容量边界、固定种子操作与伪造/损坏头部 fuzz、泛型库 .anh 模板往返/变更与缺失检测、跨模块 (inst ...) 消费与纯调用者/借用贷款负例）双后端测试
make gset-test         # std.gset 泛型哈希集合 GSet<K>（u8/u32/u64 键 + 显式纯哈希/相等函数值，实现 A/B/C：new/len_h/capacity_h/len/capacity/contains/contains_h/insert/remove/clear/rehash/free、70% 负载增长/墓碑压缩/最大容量边界、rehash 非法参数与回滚、固定种子操作 fuzz 与纯调用者/移动后负例、无效/伪造/损坏头部与字段不匹配、`u16` 哨兵、泛型库 .anh 模板往返与 `anh --check` 模板体/签名/依赖模板变更检测/缺失模板/篡改 .anh 接口不匹配、跨模块 (inst ...)/(fnref (inst ...)) 消费、emit-llvm 两次 SHA-256 一致与 anl_mono_ 符号、固定种子 0x67736575 伪造/损坏头部 fuzz 与完整负例诊断探针）双后端测试
make gmap-each-test     # std.gmap/std.gset 纯回调 each/fold 双后端测试（GMAP_EACH_OK/GSET_EACH_OK）
make manifest-test     # anlang.toml 清单解析、根发现与诊断测试
make manifest-resolve-test # anlang.toml 清单模式导入搜索顺序、越界校验、接口/缓存集成测试
make manifest-cli-test # --manifest 覆盖与 manifest JSON 查询命令 smoke 测试
make mem-test          # 内存泄漏 smoke 与 std.mem arena 双后端测试（含负例与精确输出断言）
make mem-handles-test  # std.mem generational 句柄表双后端测试（含负例与精确输出断言）
make mstr-test         # std.mstr 池与最小可变字符串双后端测试（含负例与精确输出断言）
make strvec-test       # std.strvec owned-string 动态数组双后端测试（new/len/capacity/push/get/set/remove/clear/free API、copy/owned 边界、增长/越界、非法/已释放/伪造/损坏句柄安全回退、16 MiB 上限与 ASan/LSan）
make mstr-fuzz-test    # std.mstr 固定种子 fuzz：双后端逐行一致并与 Python 模型比对
make mstr-view-test    # std.mstr slice/view/finish/dup 借用视图生命周期与独立副本双后端测试
make mstr-reclaim-test # std.mstr detach/clear_and_release/free 回收生命周期、大字符串/别名/小基准与 std.fs result 错误路径双后端 ASan/UBSan 测试
make bench-mstr        # std.strbuf / std.mstr 可变字符串基准（双后端校验、复用与 replace）
make bench-size        # 固定 -O2 样例编译时间/二进制大小 JSON 基线门禁（tests/bench_size_smoke.py，tests/bench/size_baseline.json，超阈值非零退出并打印原始数值；make bench 语义不变）
make bench-size-update # 重新生成 tests/bench/size_baseline.json
make collections-bench # 集合模块基准与属性序列（10k/100k insert/lookup/remove，JSON+Markdown，Python dict/set/参考对拍，CPU/RSS，25% 基线门禁，tests/bench/collections_bench.py + tests/bench/collections_baseline.json）
make collections-bench-update # 重新生成 tests/bench/collections_baseline.json
make collections-bench-test # 集合基准 --quick smoke 与 25% 门禁正反例（tests/collections_bench_smoke.py）
make sync-prim-test    # std.sync 原子/锁/条件变量包装双后端测试
make thread-eval-test  # thread.spawn / thread.join 解释器模型与检查测试
make thread-test       # std.thread 线程创建/join 原生+解释器双后端测试
make thread-arena-test # std.thread 与 C ABI 共享库/静态库并发字符串 arena 压测（ASan/UBSan）
make thread-exit-test  # 主线程退出顺序 drain-before-cleanup、并发协程 string 槽位、重复清理/atexit 与 TSan 可选门禁（`tests/thread_exit_smoke.py`）
make string-thread-test # 多线程字符串 arena/句柄线程安全：std.thread、C ABI `.so` 与 `.anl.so` 并发、解释器/原生正反例与 ASan/UBSan/LSan（`tests/string_thread_safety_smoke.py`）
make simd-test         # u8x16 SIMD 内建与 std.simd 双后端测试
make simd32-test       # u8x32/shuffle/vec 批量拷贝与 --cpu 双后端测试
make simd-prims2-test  # unchecked SIMD 载入、逐字节移位、nibble 分类与类型诊断双后端测试
make bytes-prims3-test # bytes 原地 xor_pattern / copy_from_str / load/store_u64_le 双后端与 objdump 证据测试
make bytes-prims4-test # bytes 128B 展开 xor_pattern/unchecked、set_len/capacity、load/store_u32_le 双后端与 objdump 证据测试
make unchecked-prims5-test # unchecked str/vec/bytes 热路径读写、copy/append、双后端与 objdump 无检查分支证据测试
make prims6-test       # simd.sub_u8/add_u8、unchecked 数字解析、vec/bytes data_addr 与 ptr 读写、objdump 证据测试
make c-abi-test        # anlangc build --shared/--static C ABI 库与 bytes ↔ C 缓冲桥接测试
make ffi-test          # C FFI 全量门禁：.anlbind 解析/布局/effects/unsafe、ffi-check/ffi-run/ffi-emit-llvm 解释器与 clang 原生对拍、libc/libm、浮点/小型聚合返回、回调、全局、.anldep 策略、显式边界拒绝与 ASan/LSan
make bindgen-test      # 离线 C 头文件 -> .anlbind 标量、聚合/typedef、回调、多级指针/定长数组与全局变量切片：anlangc bindgen 标量/void/任意层指针（逐层 const、void**、C 字符串）/typedef 链、命名/匿名 struct/union/enum（嵌套/自引用指针/前向 opaque/enum 显式底层/负值/尾逗号）、C11 匿名 struct/union 成员（无标签无声明符定义递归展平提升字段、偏移=匿名成员偏移+内部字段偏移、含匿名成员布局大小/对齐/填充，typedef 匿名外层聚合与 union 内匿名 struct、重复提升名/空匿名成员/位域/柔性数组/void/函数字段/命名域匿名聚合类型/带标签无声明符定义稳定拒绝，`.anlbind` 格式不变）、struct/union 定长数组字段与数组 typedef/多维嵌套数组、数组与数组 typedef/回调数组参数按 C 规则退化、函数指针 typedef/直接回调参数/结构体回调字段内联 `(fnptr ...)`（回调签名与参数/返回边界）、文件作用域全局变量声明（extern 可选/多声明符/无初始化器暂定声明，标量/指针/struct/union/enum/不透明指针，顶层 const 与 typedef const/指针 const -> `mutable false`、`const T *` 仍可写）、本地引号 `#include "..."` 受限内联（相对包含目录/子目录/`..`、嵌套链、realpath include-once 去重重复/自/互包含环、32 层深度与 16 MiB 总输入上限、缺失/绝对路径/畸形/跨头重复/大写稳定诊断、未提供目录时 `#include <...>` 仍跳过、被包含文件 `路径:行:列` 定位与顶层行号保持）、显式 `--include-dir DIR`/`--include-dir=DIR`/`-I DIR`/`-IDIR` 尖括号 `#include <...>` 搜索（顺序目录首个可读常规文件胜出/遮蔽、多目录回退与子目录/`..`、跨目录嵌套与尖括号内引号相对解析、引号/尖括号共享 realpath include-once、条件门控、缺失静默跳过、绝对路径/空与控制字符/嵌套过深/16 MiB 总输入/不可读非普通候选 IO/CLI 缺失与空值退出码 2 诊断、真实 clang `-I` 动态/静态双后端对拍、无目录或无尖括号头文件逐字节稳定）及基线 x86-64 SysV 自计算 layout-check（指针 8/8、数组 N*sizeof/元素对齐）、类型/函数/全局排序确定性、ffi-check/ffi-run/ffi-emit-llvm 消费（真实 C 回调/数组/指针/全局库、动态/静态归档双后端对拍、extern.global.get/set 可变与不可变用例、含数组/多级指针聚合传参与 ffi.make 嵌套数组）、布局/枚举/重复字段/缺失类型/契约/符号/效果/回调签名/回调字段偏移/数组长度/零长度数组/全局元数据（重复/函数冲突/非法可变性/void/数组/函数指针/不透明/未知类型/类型不匹配/缺失符号）篡改负例、不可变全局写入拒绝、非基线聚合拒绝、变参函数原型（仅基线目标，输出 `(variadic true)`，固定参数校验与多固定参数/指针/`const char *`/`size_t`/`float`/按值聚合/`void` 返回/仅 `...` 写法、字段顺序与重排确定性、无变参头文件字节稳定、真实 clang `-std=c2x` 变参库默认实参提升与动态/静态双后端对拍，非基线/位置/重复/缺逗号/`void` 混用/定义/字段/typedef/全局拒绝，变参回调仍拒绝）、枚举成员与数组长度整数常量表达式求值（字面量/字符字面量/运算符/三元/已声明枚举常量引用、受限 `sizeof(TYPE)` 标量/typedef/指针/多维数组/完整命名聚合与枚举/宏体/表达式、受限 `_Alignof(TYPE)`/C23 `alignof(TYPE)`（两者为等价别名且诊断按源码拼写使用 `_Alignof`/`alignof`，`alignof` 仅在常量表达式求值器中识别、声明中的同名标识符保持普通 C 标识符；仅基线目标；标量/typedef/指针/完整命名聚合与枚举/定长与多维数组/数组 typedef/宏体/表达式；表达式/void/不完整或未知类型/函数与函数指针/指向数组/零负长度/溢出/缺括号或空/非指针 restrict/数组方括号 restrict/非基线目标稳定拒绝，`#if`/`#elif` 仍以 `_Alignof is not supported in bindgen constant expressions`/`alignof is not supported in bindgen constant expressions` 拒绝）、受限整数类型转换 `(TYPE) expr` 全整数宽度/有符号无符号/`_Bool`/typedef/完整枚举/嵌套/二元三元/宏体/数组长度及真实 clang sizeof 与类型转换库动态静态双后端对拍与布局校验、无类型转换头文件与字面量等价产物逐字节一致，以及除零/坏移位/未知引用/不支持形式或非法类型的 `sizeof`（表达式/`void`/不完整或未知类型/函数与函数指针/指向数组抽象声明符/零负数组长度/溢出/缺括号或空/非指针 `restrict`/数组方括号 `restrict`/非基线目标）/整数类型转换负例（非整数/指针/聚合/数组/void/函数/不完整枚举/未知类型/匿名形式/缺操作数/缺括号/内部除零与坏移位/非基线目标）/浮点/字符串/深嵌套负例）、对象式整数 `#define`/`#undef` 宏常量表达式（宏体表达式/嵌套/32 层边界、跨引号 include 位置可见性、相同重定义与 undef 重定义、条件内按分支记录、函数式宏仅记录定义性（不展开；供 `defined`/`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef`/`#undef`，重定义总接受、同名对象式/函数式由后定义替换）且既有产物逐字节不变、真实 clang 宏库与函数式宏条件库动态/静态双后端对拍，以及函数式宏用于枚举/数组/宏体常量表达式与 `#if`/`#elif` 操作数（`E_UNSUPPORTED` `function-like macro 'NAME' is not supported in bindgen constant expressions`）/空体宏用于常量表达式/坏定义/不同对象式重定义/前向/undef 后/宏体非法形式/尾随 token/类型名/33 层深度负例）、受限条件编译（`#if`/`#ifdef`/`#ifndef`/`#elif`/`#elifdef`/`#elifndef`/`#else`/`#endif`、`defined NAME`/`defined(NAME)`、未定义标识符求值为 0、宏值算术/字符字面量条件、嵌套条件与每文件独立 64 层条件栈、非活动分支跳过声明/宏/引号 include 且不产生 IO 诊断、include guard、条件门控引号 include（`#if 0` 跳过、`#if 1` 内联）、无 `sizeof` 头文件与字面量等价头文件产物逐字节一致、被跳过区域注释/字符串/字符/续行中的 `#` 不干扰嵌套、条件前后包含文件与顶层诊断行号映射、真实 clang 条件编译库动态/静态双后端对拍、无条件下 HEADER/AGG/CALLBACK/GLOBALS/ARR 夹具逐字节稳定、`#error`/`#warning` 指令（活动/非活动 `#warning` 与空/注释消息接受且无诊断、非活动/条件/include 非活动分支 `#error` 跳过、`#warning` 混合声明与原头文件产物逐字节一致、`#errors` 未识别指令跳过；活动 `#error` 顶层/空消息/仅注释/注释剥离/续行/活动 `#if`/`#elif`/嵌套/被包含引号与尖括号活动文件带 `文件:行:列` 前缀/宏门控以 `E_UNSUPPORTED` `#error directive in bindgen[: <文本>]` 稳定拒绝、锚定位置、fail-fast 且不写输出），以及未闭合条件、孤立/重复 `#else`/`#elif`、畸形 `#if`/`defined`/`#ifdef`/`#ifndef`/`#elifdef`/`#elifndef`、除零/模零/坏移位/负移位/除法溢出/`sizeof`/类型转换（条件指令及宏体保持 `casts are not supported ...`）/浮点/字符串/函数式宏操作数/尾随 token、超 64 层嵌套负例）、文件作用域与 struct/union 成员列表 `_Static_assert`/C23 `static_assert` 常量断言（不写入 `.anlbind`，复用同一常量表达式求值器含 `sizeof`/`_Alignof`/`alignof`/转换/宏/枚举常量，按声明位置求值并跳过非活动分支；struct/union 成员列表断言可位于成员前/后/之间、多次及匿名 struct/union 成员体内，不生成字段且布局/偏移/`layout-check` 输出与无断言版本逐字节一致，求值时所在聚合仍不完整、对自身 `sizeof`/`_Alignof`/`alignof` 按既有不完整类型诊断拒绝，可选相邻拼接字符串消息，条件为 0 为 `E_TYPE_INVALID` `static assertion failed in bindgen constant expression` 且带净化/64 字节截断消息并锚定关键字 span，非字符串/畸形语法稳定 `FORMAT`，成员内失败/除零/坏移位/未知标识符/缺 `(`/`)`/`;`/非字符串消息及对自身未完成 `sizeof`/`_Alignof` 稳定拒绝，enum 体内、函数参数列表与数组长度等不允许位置以 `E_UNSUPPORTED` `static assertions are only supported at file scope or inside struct/union member lists in bindgen`（数组长度按既有常量表达式诊断）拒绝，不含断言头文件逐字节稳定，真实 clang 库（含 struct 成员断言）动态/静态双后端对拍）及柔性/零长/不定长数组、指向数组的指针、多维数组参数、数组返回、函数指针数组、数组元素非法、静态/带初始化器/数组/void/不透明/函数指针/重复/大写/语法全局变量、位域/匿名嵌套/变参回调/嵌套函数指针/聚合回调/超限回调及本地 include 缺失/绝对路径/畸形/重复/深度/大小负例显式拒绝（tests/bindgen_smoke.py，输出 BINDGEN_OK；指针声明符 `*` 后的 `restrict`、解析后基类型为指针的基位置 `restrict`（指针 typedef `restrict ip`、`const`/`restrict` 顺序组合、参数/字段/typedef/全局/回调/指针数组参数及 `sizeof`/`_Alignof`/`alignof` 类型名）与函数参数数组括号内 `restrict`（`[restrict N]`/`[restrict]`/`[const restrict N]`/指针元素参数数组）接受并忽略（与去 `restrict` 产物逐字节一致，真实 clang C99/C23 库动态/静态双后端对拍），非指针 `restrict` 以 `E_UNSUPPORTED` `restrict qualifier is only allowed on pointer types in bindgen` 拒绝，字段/typedef/全局/类型名中数组方括号内 `restrict` 保持 `array qualifier 'restrict' is not supported by bindgen`，参数数组单独 `[const N]` 与 `static` 拒绝不变，`volatile`/`_Atomic` 拒绝不变）
make ffi-aggregate-test # C FFI 聚合/浮点调用边界门禁：按值聚合参数（x86-64 SysV 八字节 coercion/栈传递）、小型聚合寄存器返回、>16 字节与数组成员聚合 sret、整数/浮点混合与 >6/>3 参数、超限回调与聚合回调签名 E_UNSUPPORTED 拒绝及 ASan/LSan（tests/ffi_aggregate_smoke.py）
make ffi-union-varargs-test # C FFI 联合体/嵌套聚合/变参门禁：按值 union（全浮点 SSE、double+int 合并 INTEGER、>16 字节 sret/byval、寄存器/栈溢出）、嵌套 struct 参数/返回、变参调用（默认实参提升、聚合 varargs、%al SSE 计数、栈溢出）、ABI 分类 IR 断言、负例诊断、解释器与 clang 原生对拍、ASan/LSan，并回归 ffi-test/ffi-aggregate-test（tests/ffi_union_varargs_smoke.py，输出 FFI_UNION_VARARGS_OK）
make ffi-multi-callback-test # C FFI 多回调门禁：单次 FFI 调用多个回调参数（同签名/混合签名/栈传递/16 回调上限/嵌套重入/动态 lib.symbol）、回调签名检查与超限 E_UNSUPPORTED 拒绝、解释器与 clang 原生对拍及 ASan/LSan（tests/ffi-multi-callback_smoke.py，输出 FFI_MULTI_CALLBACK_OK）
make variadic-callbacks-test # C FFI 变参回调门禁：变参 `...` 后的导出 C 回调函数指针（默认实参提升、GP/栈传递、两个/混合签名回调、%al SSE 计数边界、动态 lib.symbol/call.fnptr）、错误回调签名/非法变参类型/17 回调超限拒绝、解释器与 clang 原生对拍及 ASan/LSan（tests/variadic_callbacks_smoke.py，输出 VARIADIC_CALLBACKS_OK）
make dual-abi-test     # 原生 AnLang ABI：.anh --native/.anlo 生成、静态链接消费、契约/ABI 校验与双后端/负例测试
make dual-abi-dynamic-test # 原生 AnLang ABI 动态库：.anl.so 生成/伴随 .anh、DT_NEEDED 消费、加载时 ABI 守卫符号、元数据/契约校验、跨 .so runtime 状态与静态-动态互操作测试
make native-module-test # 独立共享运行时 libanlangrt.so.1（SONAME/可复现/隐藏内部符号）与显式 .anl.so 类型化加载/卸载（lib.open/lib.symbol/lib.close、.anlmeta/守卫校验、stale/伪造句柄拒绝、解释器/原生一致、ASan/LSan；`tests/native_module_runtime_smoke.py`）
make native-module-import-test # 原生模块 v1 导入纯 .anl stdlib/源码模块（编译期内联自包含、根模块 .anh 过滤与无 import 字节锁定、契约哈希/anh --check、跨导入 effect/unsafe 违例、未知模块/协程/公开泛型/.anh 接口导入拒绝、readelf/nm 隐藏导入符号、typed loader 双后端对拍与 ASan/LSan；`tests/native_module_import_smoke.py`，输出 NATIVE_MODULE_IMPORT_OK）
make native-module-abi-dep-test # 原生模块 v1 `.anh` 库依赖/传递链接：`.anh` 可选 `(deps ...)` 与 `.anlmeta dep=` 绑定、`liba.anlo`/`liba.anla`/`liba.anl.so` 链、消费方仅凭 B `.anh`+B 二进制传递解析、动态 `DT_NEEDED`/`$ORIGIN`/ABI 守卫引用、无源码/无依赖 `.anh`、缺失/不匹配/篡改/ABI/环拒绝、确定性字节与缓存失效、ASan/LSan；`tests/native_module_abi_dep_smoke.py`，输出 NATIVE_MODULE_ABI_DEP_OK
make anla-cli-test     # 确定性 .anla 归档 CLI：固定成员顺序/时间戳与 SHA-256 清单、create/list/extract JSON 与稳定退出码、归档消费、篡改/截断/版本/路径穿越/缺清单负例、两次打包 sha256 一致、ASan/LSan
make repro-manifest-test # 确定性构建清单：`build --repro-manifest FILE` 与 `verify-repro-manifest` 校验 schema/编译器与 clang 身份/源文件展开哈希/目标 triple+datalayout/release 无调试信息声明/产物 sha256+字节数，跨输出目录与 TMPDIR 非路径字段一致，篡改产物/清单/源文件与边界负例（`tests/repro_manifest_smoke.py`，见 `docs/REPRODUCIBLE_BUILDS.md`）
make bytes-raw-test    # bytes.new_from_raw/append_raw/copy_to_raw 双后端与 unsafe 测试
make strbuf-test       # std.strbuf 动态字符串构建器测试
make set-test
make hash-test         # 哈希表 map/set 扩容/删除/一致性测试          # std.set 动态集合测试
make map-test          # std.map 动态映射测试
make for-test          # ANL for 循环双后端测试
make safety-test       # 验证器/检查器负向安全用例
make deps-test         # 模块依赖 JSON 输出测试
make property-test     # 随机字符串/哈希双后端属性测试
make codec-test        # hex/base64 跨语言对拍测试
make random-test       # SplitMix64 随机辅助测试
make json-test         # JSON 转义/字面量序列化测试
make json-query-test   # JSON DOM 解析/路径查询测试
make json-dom-test     # std.json DOM 构建/修改/紧凑与缩进序列化/RFC 6901 指针转义查询双后端测试（含 Python json 语料、伪造句柄、错误偏移、1MB 大文档与 ASan/LSAN）
make json-stream-test  # std.json RFC 6901 类型化指针读写（get/set/remove/escape/unescape）与拉取式流式分词器双后端测试（Python json 语料对拍、非法偏移、10k 深度与约 4.6 MiB 大文档、ASan/LSAN）
make json-patch-test   # std.json RFC 6902 JSON Patch（add/remove/replace/move/copy/test）与 RFC 7396 JSON Merge Patch 双后端测试（Python 独立参考向量、原子失败回滚、错误路径/索引/类型、DOM 句柄生命周期、深度/大数组边界与 ASan/LSAN）
make std-http1-test    # std.http1 适配层逻辑测试双后端
make std-http2-test    # std.http2 适配层逻辑测试双后端
make http2-hpack-test  # std.http2 HPACK（静态/动态表、Huffman、大小更新、往返、错误）与帧/流状态机校验双后端 smoke 测试
make http2-frames-test # std.http2_h2c HTTP/2 明文帧/连接层（严格帧编解码、CONTINUATION/SETTINGS/PING/flow-control/RST/GOAWAY、loopback 同步交换、原始字节对端负例）双后端 smoke 测试
make std-http3-test    # std.http3 适配层逻辑测试双后端（qpack/frame/conn）
make std-grpc-test     # std.grpc 适配层逻辑测试双后端
make std-protocols-test # std.http1/std.http2 smoke 与 include path 检查
make std-protocols2-test # std.http3/std.grpc smoke 与 include path 检查
make http-client-test  # std.http1_client 纯 AnLang HTTP/1.1 客户端（请求构建/头解析/chunked/keep-alive/重定向/cookie/超时）双后端 loopback smoke 测试
make http1-server-test  # std.http1_server 纯 AnLang HTTP/1.1 服务端（解析复用/chunked/Content-Length/keep-alive/pipelining/100-continue/响应写入/超时与尺寸上限/静态文件/JSON/重定向/走私与头注入防护）双后端 loopback smoke 测试
make regex-test        # POSIX 正则安全封装测试（regex_compile_result/regex_match_result、compile_result/match_span/matches_span 错误与字节区间、EBADF/EINVAL/ENOSYS、provider fail-closed、ASan/LSan）
make zlib-test         # zlib/gzip 压缩/解压安全封装测试（zlib_result 与 compress_result/decompress_result/gzip_compress_result/gzip_decompress_result 错误枚举/errno、合法空输出与失败区分、max_out EFBIG、provider fail-closed、ASan/LSan）
make crypto-test       # OpenSSL/mbedTLS SHA/HMAC/random/PBKDF2/AEAD 安全封装测试
make crypto-safe-test  # std.crypto/std.tls 新安全切片：SHA-1 遗留/HMAC、AES-128/192/256-GCM、ChaCha20-Poly1305、HKDF、ct_equal、zeroize_bytes、SPKI pin 向量/负例双后端双执行测试
make crypto-sign-test  # std.crypto 非对称切片：Ed25519 RFC 8032 签名验签、X25519 RFC 7748 共享密钥、不透明密钥句柄生命周期与篡改/错误向量双后端双执行测试
make tls-test          # TLS 客户端 insecure/CA 校验/echo 测试
make tls-server-test   # TLS 服务端 listen/accept/echo 测试
make tls-next-test     # X.509 解析/校验、PEM/DER、TLS 1.3 ALPN/SNI 与负例双后端测试
make tls-handshake-test # memory BIO 逐步握手、会话票据复用、SNI/ALPN/校验负例与 deadline 双后端测试
make tls-server-suite-test # TLS 服务端套件：SNI 多证书选择、mTLS 客户端校验、ALPN 协商、会话复用、握手/accept 超时、并发客户端与错误清理双后端测试
make aead-test         # AES-256-GCM 向量/篡改/fallback 测试
make provider-test     # 全 provider 一致性/畸形配置/fallback 门禁
make provider-conformance-test # async/net/OS provider 一致性/安全负例/固定种子差分/性能 sanity 门禁（docs/CONFORMANCE.md）
make backends-test     # backend 选择配置与 provider 切换测试
make net-test          # POSIX TCP 客户端/服务端与 poll 异步等待测试
make net-resolve-test  # DNS 解析安全封装测试
make net-udp-test      # UDP 连接/收发安全封装测试
make net-udp-server-test # UDP 服务端 bind/recvfrom/send_last 测试
make net-unix-test     # Unix domain stream/dgram socket 双后端 smoke（echo/错误路径/边界/句柄清理）
make async-test        # epoll 事件循环与 TCP 就绪事件测试
make async-timer-test  # timerfd 定时器与 epoll 集成测试
make async-provider-test # std.async provider 选择（epoll/io_uring）与双后端 smoke 测试
make async-anio-test   # std.async anio provider（std.anio loop/ready/timer）与 std.sched op token/deadline/取消/echo 双后端 smoke 测试
make async-wakeup-test # std.async 跨线程唤醒/停止 eventfd 句柄（wake_new/wake/stop/stopped/wake_close、foreign-thread 与 anio 稳定错误、解释器/原生 + ASan/LSan，tests/async_wakeup_smoke.py，输出 ASYNC_WAKEUP_OK）
make net-anio-test     # std.net TCP 在 anio provider 下的 std.anio_tcp/std.anio_op_tcp connect/accept/读写/超时取消/错误映射/provider 选择与 epoll/io_uring 回退双后端 smoke 测试
make os-test           # std.os epoll/eventfd 低层系统调用原语双后端测试
make anio-adapter-test # std.anio 薄适配层事件循环/定时器双后端 smoke 测试
make anio-revendor-test # std.anio* 全部 5 个适配层（loop/op/TCP/UDP/pipe/op_tcp）双后端 smoke 测试
make os-net-test       # std.os 非阻塞套接字/文件原语与 std.errno 双后端测试
make reuseport-test    # std.os setsockopt/SO_REUSEPORT（双监听同端口 accept、SO_REUSEADDR 正例与 EINVAL/EBADF 负例）双后端 + ASan 测试（tests/os_setsockopt_smoke.py）
make os-udp-sendto-test # std.os 非连接 IPv4 UDP sendto_v4/recvfrom_v4/recvfrom_v4_into 与源地址/端口查询（双 socket 往返、0 长度/截断/16 MiB 上限、EAGAIN、非法 ip/port/fd 负例、fd 泄漏）双后端 + ASan 测试（tests/os_udp_sendto_smoke.py，raw 标记 OS_UDP_SENDTO_OK）
make os-udp-multicast-test # std.os IPv4 组播 setsockopt_ip_mreq/setsockopt_ip_u8/getsockopt_ip_u8 与 IPPROTO_IP 常量（真实本地组播加入/离开与收发、TTL/LOOP 设置读回、非法参数/关闭 fd 负例、effect/type/arity 静态诊断、fd 泄漏）双后端 + ASan 测试（tests/os_udp_multicast_smoke.py，raw 标记 OS_UDP_MULTICAST_OK）
make os-fd-test        # std.os 管道/dup/dup2/fcntl 与 FD_CLOEXEC 包装双后端测试
make os-meta-test      # std.os stat 元数据与路径操作原语双后端测试
make os-zero-copy-test # std.os 零拷贝 bytes 句柄读写原语（read_into/write_from/recv_into/send_from）双后端测试
make io-uring-test     # std.os io_uring 原始系统调用、环映射与 IORING_OP_NOP 双后端测试
make io-uring-ring-test # std.os io_uring 高层环生命周期（init/prep/submit/peek/destroy）双后端与 fd 泄漏测试
make io-uring-ops-test # std.os io_uring 读写/轮询/关闭操作（prep_read/prep_write/prep_poll/prep_close）双后端测试
make io-uring-sock-test # std.os io_uring accept/connect 操作（prep_accept/prep_connect）双后端测试
make kqueue-stub-test  # std.os kqueue 原语桩契约双后端测试（Linux 断言 ENOSYS；macOS/BSD 真实路径目标平台未验证）
make iocp-stub-test    # std.os IOCP 完成端口原语桩契约双后端测试（Linux 断言 ENOSYS；Windows 真实路径目标平台未验证）
make iocp-overlapped-stub-test # std.os IOCP overlapped I/O 原语桩契约双后端测试（Linux 断言 ENOSYS；Windows 真实路径目标平台未验证）
make win-iocp-test    # std.os IOCP post/cancel 原语（导入/检查/ENOSYS 桩/负例/LLVM lowering）双后端测试；Windows 真实路径在 win10 VM 验证或标记未验证
make coro-test         # 无栈协程状态机/槽位/双后端测试
make coro-yield-test   # coro/yield 语法糖生成器与 import 测试
make coro-sched-test   # std.sched 协作式协程调度器/定时器/取消/公平队列/echo server 与 1k/10k 切换微基准（解释器/原生 + epoll/io_uring）双后端测试
make coro-entry-test   # 入口文件 coro 展开、for/match/独立调用语句、分支局部作用域与 yield 跨状态保持、诊断负例与解释器/原生/ASan 测试（tests/coro_entry_smoke.py）
make coro-typed-test   # 类型化协程门禁：全部 Copy 标量宽度参数/返回/yield/局部、按类型分槽（槽宽/对齐/偏移与 LLVM 结构体一致）、loop 嵌套/break/continue/yield、导入模块、稳定诊断负例与解释器/原生/ASan 测试（tests/coro_typed_smoke.py）
make coro-float-test # 浮点类型化协程门禁：f32/f64 参数/返回/yield/局部、分支局部跨 yield 保持、按类型分槽（f32=4/4, f64=8/8）与 IEEE-754 位模式往返（NaN/Inf/-0.0）、LLVM bitcast/结构体、导入模块、稳定诊断负例与解释器/原生/ASan/LSan 测试（tests/coro_float_smoke.py）
make coro-match-test # 协程 match 模式垂直切片：result Ok/Err、enum 变体绑定、struct 字段模式、嵌套/绑定/通配、跨 yield typed 槽位保持/布局、导入模块/泛型实例调用、穷尽/重复/不可达/类型/效果/unsafe/不支持模式稳定负例与解释器/原生/ASan/LSan 测试（tests/coro_match_smoke.py）
make coro-try-result-test # 协程 Result/(try ...) 错误传播垂直切片：`(ret (result T))`/`(yield T)`、`(result.ok ...)`/`(result.err ...)`、try ok/err 跨 yield 与嵌套表达式、match 模式共存、导入模块、std.sched 任务隔离、稳定负例与解释器/原生/ASan/LSan 测试（tests/coro_try_result_smoke.py）
make coro-string-test # 协程 owned string 槽位门禁：`(ret (result string))`+`(yield string)` 参数/局部/yield/return/result/try、跨 yield 保持、's'/类型 12/16 对齐 8 布局、move 语义与清理、混合类型/非法描述符/越界/重复 free 运行时负例、use-after-move 跨 yield 负例、导入模块、LLVM 字符串运行时 lowering、解释器/原生/ASan/LSan 测试（tests/coro_string_slots_smoke.py，输出 CORO_STRING_OK）
make async-anio-test   # std.sched 在 anio provider 下的 op token/完成队列截止时间 110、IO 取消与 echo（解释器/原生 + anio/epoll 回退）双后端测试
make net-anio-test     # std.net TCP 传输在 anio provider 下的 connect/accept/send/recv/deadline 110/取消/负例与 provider 选择/回退双后端测试（`tests/net_anio_smoke.py`，含大负载部分写 echo）
make time-test         # std.time 时钟/休眠测试
make process-test      # std.process 命令/pid/cwd 测试
make process-time-test # std.time/std.env/std.process 日历/时长/时区/环境迭代/argv 捕获双后端测试
make fs-result-test      # std.fs result 风格错误 API 双后端测试
make process-signals-test # std.process spawn/wait/信号/流式管道/超时/workdir/env 双后端与泄漏检查
make process-signal-watch-test # tests/process_signal_watch_smoke.py：std.process signal_watch/signal_unwatch POSIX 自管道双后端与 ASan/UBSan/LSan 测试
make fs-list-test        # 目录遍历与 realpath 安全封装测试
make fs-stat-test        # stat 元数据/文件类型/权限/mtime 测试
make fs-walk-test        # 有界递归目录遍历与 fallback 测试    # std.fs result 错误 API 双后端测试
make fs-adv-test         # std.fs 条目类型/遍历策略/glob/元数据/临时文件/递归删除双后端测试
make fs-async-test       # std.fs 异步文件 worker 池/有界队列/取消/错误码/大文件校验和双后端测试
make fs-locking-test     # std.os/std.fs 随机访问/截断/fsync/权限/文件锁/原子替换双后端测试（含并发与跨进程锁冲突）
make utf8-test         # UTF-8 校验/解码/编码双后端测试
make utf8-stream-test  # 流式 UTF-8 编解码器（分块边界/替代策略/strict/增量统计）与全角半角 ASCII 映射双后端及性能测试
make unicode-case-test # Unicode 大小写/属性/空白裁剪双后端与查找性能测试
make unicode-grapheme-test # Unicode 扩展字素簇（UAX #29）与 NFC/NFD 规范化双后端及线性性能测试
make unicode-wordbreak-test # Unicode 单词边界（UAX #29）/行边界（UAX #14）/完整大小写折叠双后端与线性性能测试
make consistency-test  # 解释器/原生输出一致性 + ASan/LSAN
make agent-native-test # std.agent Agent-Native 垂直切片：类型化工具 schema/参数校验、最小权限策略、HMAC 审计日志与策略重放，解释器/原生双后端逐行对拍、确定性序列化与 ASan/LSan（`tests/agent_native_smoke.py`，见 `docs/AGENT_NATIVE.md`）
make agent-memory-test # std.agent_memory Agent 记忆存储垂直切片：命名空间化 string/u64/bool 类型记录、get/set/delete/list、版本与更新计数、确定性规范 JSON、容量上限与稳定错误码，跨模块/解释器/原生双后端逐行对拍与 ASan/LSan（`tests/agent_memory_smoke.py`，见 `docs/AGENT_NATIVE.md`）
make agent-journal-test # std.agent_journal 确定性执行与重放垂直切片：带序号 typed 事件（model_call/tool_call/io/time/random × string/u64/bool 载荷）、冻结时间与随机数游标、记录/重放两阶段、期望与确定性校验、篡改检出、规范 JSON `anlang.journal/1`（固定键序+SHA-256 摘要）、容量上限与统计计数，跨模块/解释器/原生双后端逐行对拍与 ASan/LSan（`tests/agent_journal_smoke.py`，见 `docs/AGENT_NATIVE.md`）
make agent-collab-test # std.agent_collab 多 Agent 协作垂直切片：命名频道、string/u64/bool typed 消息与 FIFO 接收、受控 handoff、带 owner/状态/优先级的共享任务队列、确定性排序、有界容量/背压稳定错误码、规范序列化 `anlang.collab/1`、按序号可查历史与统计，跨模块/解释器/原生双后端逐行对拍与 ASan/LSan（`tests/agent_collab_smoke.py`，见 `docs/AGENT_NATIVE.md`）
make language-completion-test # 语言完成度审计：校验 docs/LANGUAGE_COMPLETION.md 能力矩阵引用、同步契约与关键正反例双后端 smoke（含算术/区域/协程/并发/ABI/Windows 目标与已记录缺口探针）
make syntax-sugar-contract-test # 语法糖 1.0 契约门禁：`match`/`defer`/`(coro ...)`+`yield`/`(result T)`+`try` 的 `.anlir` golden 形状与确定性、解释器/LLVM 双后端 stdout、稳定拒绝诊断（or-pattern/guard/范围/浮点 match、协程内 defer 专用 `defer is not supported inside coro`、unit/聚合/指针/引用 coro、unsafe/嵌套 coro/await、try 边界、生成名/内部命名冲突与 512/256/32 上限、字符串/整数格式）与 docs/sync/CI 门禁（tests/syntax_sugar_contract_smoke.py，输出 SYNTAX_SUGAR_CONTRACT_OK）
make closures-copy-test # S1 Copy 捕获闭包垂直切片门禁：`.anl`/聚合/控制流/导入闭包表达式与类型、Core `(closure ...)`/`(capture-env ...)`/`capture.env`/`capture.get`/`capture.set`/`closure.make`/`call.closure`/`closure.drop`、0/1/N Copy 捕获、重复借用调用、显式 drop、缺 `alloc`/效果传播/未消费/拷贝/类型诊断、`(move/borrow/borrow-mut)`/unsafe/泛型/trait/协程/export C/公开 `.anh`/原生接口拒绝、`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、无闭包模块 IR/`.anh` 字节不变，输出 `CLOSURES_COPY_OK`（`tests/closures_copy_smoke.py`，见 `docs/CLOSURES.md`）
make closures-copy-test # S1 Copy 捕获闭包垂直切片门禁：`.anl`/聚合/控制流/导入闭包表达式与类型、Core `(closure ...)`/`(capture-env ...)`/`capture.env`/`capture.get`/`capture.set`/`closure.make`/`call.closure`/`closure.drop`、0/1/N Copy 捕获、重复借用调用、显式 drop、缺 `alloc`/效果传播/未消费/拷贝/类型诊断、`(borrow/borrow-mut)`/unsafe/泛型/trait/协程/export C/公开 `.anh`/原生接口拒绝（S2 起 `(move ...)` 拥有捕获与 `capture.set` 已实现）、`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致、无闭包模块 IR/`.anh` 字节不变，输出 `CLOSURES_COPY_OK`（`tests/closures_copy_smoke.py`，见 `docs/CLOSURES.md`）
make closures-move-test # S2 拥有捕获与可变状态闭包门禁：`(move NAME)` 拥有/非 Copy 捕获、捕获槽 `capture.set` 可变写入、源移动/重复 drop/未消费/移出捕获稳定诊断、逆序捕获释放与 `own` 一次释放、分支/循环与聚合 drop、效果传播、核内 `.anlir`/导入重写、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 IR、无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_MOVE_OK`（`tests/closures_move_smoke.py`，见 `docs/CLOSURES.md`）
make closures-interop-test # S4-a/S4-b 闭包互操作拒绝契约与界面/缓存指纹审计门禁：泛型模板/参数位置闭包与 `(closure (type-params ...))`、协程槽位/协程体与 `thread.spawn` 捕获闭包、FFI/`lib.symbol`/`call.fnptr`/`.anlbind`/`(export c)`/C ABI/原生 `.anl.so`/公开 `.anh`/`anhi`/导入 `.anh`/畸形 `(closures ...)` 接口段统一稳定拒绝且不写产物；源码导入的内部闭包双后端逐行对拍与 ASan/LSan；S4-b 缓存指纹审计覆盖 closure 签名/捕获(copy/move/borrow/borrow-mut)/unsafe/布局变体使 `.anlcache` 失效、导入闭包编辑失效依赖构建、泛型闭包类型实参产生互异 `.anlinstcache` 键、存在缓存时公开/泛型模板拒绝不被绕过，公开 `.anh` 字节稳定、不发射 `closures_codegen`（1.0 仅预留）；同步文档/CI/sync 检查，输出 `CLOSURES_INTEROP_OK`（`tests/closures_interop_smoke.py`，见 `docs/CLOSURES.md`）
make closures-fuzz-test # S6 闭包 fuzz/负例语料门禁：固定种子生成与变异 `.anl` 闭包源语料（Copy/move/borrow/borrow-mut/unsafe 捕获、嵌套闭包、畸形/截断捕获与参数列表、非法类型/效果、超长列表与深层嵌套边界，拒绝要求退出码 1、稳定诊断码、无产物，接受校验 `emit-llvm`/`lower` 确定性）、Core `.anlir` 闭包类型与 `capture.env`/`closure.make`/`call.closure`/`closure.drop`/`capture.get`/`capture.set` 畸形语料稳定 `E_*` 拒绝、`.anh` 接口畸形输入语料（固定种子 `0x5EED0F0E`：92 固定例含 4 个 legacy/native 合法基线与 88 拒绝例，覆盖公开接口闭包类型、畸形 `(closures ...)`/结构/版本/截断/类型/函数/常量/原生 ABI 元数据坏值，真实 `.anl` 消费方导入 `check` 与适用 `anh --check` 稳定拒绝且无产物；120 固定种子变异仅允许退出码 0/1 且拒绝带稳定诊断码）、14 个有界有效闭包程序解释器/原生对拍与 ASan/LSan、两次 `emit-llvm` SHA-256 一致及无闭包 IR/`.anh` 字节稳定；输出 `CLOSURES_FUZZ_OK`（`tests/closures_fuzz_smoke.py`，见 `docs/CLOSURES.md`、`docs/SECURITY_TESTING.md`）
make closures-bench-test # S6 闭包调用微基准与二进制大小门禁：固定生成 5 个 `anlangc build -O2` 原生程序（静态 `fnref` 基线、Copy/move/共享 borrow/可变 borrow-mut 捕获闭包），程序内 5,000,000 次递推循环以 `std.time.monotonic_ns` 计时、9 轮交错运行并校验 checksum 一致且等于参考值，比较 min/median 与每轮 closure/static 比值（min per-round <= 6.0x）；比较可执行文件 `stat().st_size`（增长 <= max(4096, 5% of static) 字节）并二次重建断言确定性；内置合成失败自检（ratio/binary/output/rebuild），不依赖 libasan、不使用解释器计时，输出 `CLOSURES_BENCH_OK`（`tests/closure_bench_smoke.py`，见 `docs/CLOSURES.md`、`docs/BENCHMARKS.md`、`docs/SECURITY_TESTING.md`）
make closures-borrow-mut-agg-arg-test # S3b-i 可变借用闭包聚合跨同步函数实参门禁：本地结构体/枚举/定长数组（含嵌套与多闭包聚合）按值传入 `call`/`call.fn`/`call.closure`/静态 `fnref`(`call.indirect`) 同步函数，被调方消费参数（显式 drop/作用域自动 drop）、经字段 `get`/match/数组索引调用闭包、链式转发与混合 Copy/直接闭包实参，调用方源贷款在调用期保持、返回后源可复用且聚合变量已移动（use-after-move `E_INIT_READ`），支持导入重写与重复调用；稳定拒绝 callee 返回/逃逸聚合（`E_REGION_ESCAPE`）、callee 未消费参数（`E_UNCONSUMED_VALUE`）、调用期源读写移动释放冲突（`E_LOAN_CONFLICT`）、多闭包聚合单闭包提取（`E_UNSUPPORTED`）、`call.trait`/`call.dyn` 聚合实参与公开 `.anh`/C ABI/trait/coro/generic 闭包；覆盖 Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 SHA-256、无运行期 region/loan 指令、无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_AGG_ARG_OK`（`tests/closures_borrow_mut_agg_arg_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-match-test # S3b-j `match` 结果闭包门禁：match 表达式返回枚举/结构体/result 载荷绑定、臂内字段投影提取或临时闭包表达式构造的 `(borrow-mut NAME)` 闭包并合并分支独占贷款到结果临时/局部，源存活期冲突、drop/同步消费后源复用、结果 use-after-move/double drop 与未消费稳定诊断，覆盖循环/分支/混合 Copy/本地结构体与数组/直接与跨函数消费/导入重写、Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 SHA-256、无运行期 region/loan 指令、无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_MATCH_OK`（`tests/closures_borrow_mut_match_smoke.py`，见 `docs/CLOSURES.md`）
make closures-unsafe-test # S3c unsafe 闭包门禁：`(closure (safety unsafe) ...)` 类型/表达式携带 safety、rawptr 仅声明 unsafe 允许、unsafe 上下文调用检查（`E_UNSAFE_CONTEXT`）、safe/unsafe mismatch（`E_TYPE_MISMATCH`）、无捕获 unsafe 闭包保持 `E_UNSUPPORTED`（不改写为 `(fn ...)`）、不增加运行期 safety 位、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 IR 与无闭包字节不变，输出 `CLOSURES_UNSAFE_OK`（`tests/closures_unsafe_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-test # S3b-a/S3b-b 可变借用捕获闭包门禁：局部变量/值参数 `(borrow-mut NAME)` 可变引用捕获（`(ref-mut r0 T)` lift 绑定、环境指针槽、同函数直接调用/移动/drop 与标量/结构体字段写入、跨函数同步传参与消费、独占源贷款冲突、无运行期 region.open/close），拒绝内层返回/逃逸/被外层闭包捕获/非 borrow-mut 或共享源构造（内层 `(borrow-mut x)` 捕获由 S3b-f 支持）、lift 体内非 Copy move-out/drop、跨函数越界/未消费/使用已消费闭包、own/shared 句柄、公开 `.anh`/C ABI/FFI/泛型/trait/协程与 Core 畸形/冲突/逃逸，`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 IR 与无闭包字节不变，输出 `CLOSURES_BORROW_MUT_OK`（`tests/closures_borrow_mut_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-call-test # S3b-b 可变借用闭包跨函数同步传参门禁：`(borrow-mut NAME)` 闭包作为实参传入顶层函数、`call.fn`/`call.closure`（含闭包参数、`fnref` 静态函数值与链式传递）、callee 调用/移动/消费恰好一次、调用方独占源贷款与释放后复用、混合 Copy/borrow-mut 结构体写、循环与导入重写、调用方使用已消费闭包/重复 drop/callee 未消费或使用已 drop/返回逃逸/聚合/内层 lift 嵌套捕获（S3b-f 起内层 `(borrow-mut x)` 构造支持）/源冲突稳定拒绝、`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 SHA-256、lower 元数据与无非法 alias 属性、无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_CALL_OK`（`tests/closures_borrow_mut_call_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-reborrow-test # S3b-c 可变借用捕获闭包重借门禁：闭包 lift 体内 `(with-borrow NAME BIND BODY)`/`(with-borrow-mut NAME BIND BODY)` 对 `(borrow-mut NAME)` 捕获建立临时 `(ref frame T)`/`(ref-mut frame T)` 贷款（Core `reborrow.shared`/`reborrow.mut` + `loan.end`，无运行期 region/loan 指令），标量/结构体字段读写与写回可见、顺序重借、作用域后直接写、分支/循环作用域、混合捕获顺序、跨函数调用闭包与导入重写双后端对拍；拒绝重借作用域内捕获写/读冲突、嵌套冲突重借、共享视图写入、`get` 字段冲突、重借绑定逃逸（`E_LOAN_END_LIVE_REF`）与非 Copy move-out（保留既有稳定诊断）；覆盖 `.anlir` 正反例、ASan/LSan、确定性 SHA-256、无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_REBORROW_OK`（`tests/closures_borrow_mut_reborrow_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-nested-test # S3b-d 外层闭包 move 捕获嵌套可变借用闭包门禁：外层闭包 `(move f)` 捕获已构造 `(borrow-mut x)` 闭包，外层 lift 体内 `call.fn f` 调用与 `closure.drop`/消费调用递归释放内层闭包并结束源 `x` 独占贷款（源存活期冲突、释放后可复用），混合 Copy/move 捕获顺序、分支/循环构造与释放、三层 move 链、unsafe 外层调用、跨函数传参（顶层函数与 callee 由参数构造外层闭包）、导入重写双后端逐行对拍；原 lift 体内内层 `(borrow-mut x)` 构造由 S3b-f 升级为支持；拒绝内层返回/逃逸/被外层捕获、外层/内层 use-after-move/重复 drop、源读/写/drop/move/shared-borrow/第二可变贷款冲突、外层闭包返回/参数逃逸、struct/enum/array 聚合存储（S3b-e 起本地聚合存储已支持）、内层捕获移出/按值使用/按值或借用捕获外层、外层构造缺 `alloc`、安全上下文调用 unsafe 外层闭包；覆盖 `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 SHA-256、lower 元数据/无运行期 region/loan 指令/无非法 alias 属性、无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_NESTED_OK`（`tests/closures_borrow_mut_nested_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-aggregate-test # S3b-e 本地聚合存储可变借用闭包门禁：把 `(borrow-mut NAME)` 闭包存入本地结构体字段/枚举载荷/定长数组并通过字段调用、`(get h f)`/`match`/数组 slice+index 提取与消费，显式或自动 `drop` 递归释放闭包环境并把独占源贷款转移到聚合值后结束（源在存活期受 `E_LOAN_CONFLICT` 保护、释放后可复用），混合捕获、`call.fn`/顶层函数传字段闭包、`set` 替换、分支/循环/嵌套外层闭包聚合与导入重写双后端逐行对拍；稳定拒绝源读写移动释放/第二可变贷款冲突、聚合 double drop/use-after-move、struct/enum/array 返回逃逸、多闭包聚合提取、按值/move 捕获聚合、聚合跨函数实参（S3b-i 起直接本地聚合同步实参已支持）、match/slice 结果闭包；lift 体内内层 `(borrow-mut x)` 捕获已由 S3b-f 支持；覆盖 `.anlir` 正例与 Core 负例、ASan/LSan、确定性 SHA-256、lower 元数据/无运行期 region/loan 指令/无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_AGGREGATE_OK`（`tests/closures_borrow_mut_aggregate_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-inner-test # S3b-f 外层 lift 体内嵌套内层可变借用闭包门禁：外层闭包 `(borrow-mut x)` 的 lift 体内构造内层 `(captures (borrow-mut x))` 闭包并调用/重复调用/移动本地/本地结构体与枚举聚合存储/作用域聚合自动 drop/顺序内层/循环/三层嵌套/跨函数同步传递/导入重写双后端逐行对拍，临时独占重借贷款以 `(capture.env (borrow-mut r (deref %ref)))` 降低且无运行期 region/loan 指令、无新 alias 属性，内层 drop 后外层源可复用；拒绝内层返回/聚合返回逃逸、use-after-drop/double-drop/use-after-move/未消费、内层存活期外层源读写/重借/按值移动/释放冲突、内层被外层闭包按 move/borrow/value 捕获、外层 owned 捕获槽 `set` 存储、从非 borrow-mut/shared/copy/move 捕获源或外层参数构造、共享 borrow 捕获外层源与缺 `alloc`；覆盖 `.anlir` 正反例、ASan/LSan、确定性 SHA-256、无闭包 IR/`.anh` 字节不变与接线检查，输出 `CLOSURES_BORROW_MUT_INNER_OK`（`tests/closures_borrow_mut_inner_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-handle-test # S3b-h `(own T)`/`(shared T)` 句柄载荷借用捕获门禁：`(own T)` 支持 `(borrow h)` -> `(ref r0 T)` 与 `(borrow-mut h)` -> `(ref-mut r0 T)`，`(shared T)` 仅支持 `(borrow h)` -> `(ref r0 T)`（`(borrow-mut h)` 报 `E_TYPE_INVALID` `cannot mutably borrow shared handle`），捕获类型为载荷 T（非句柄包装）、lift 绑定与 `capture.env` 无运行期 region/loan 指令，经 `deref`/`get`/`write` 读写载荷、混合捕获、重复调用、局部/参数源、drop/消费后句柄复用、跨函数同步消费与导入重写双后端一致；拒绝 `own.take`/`own.drop`/`shared.drop`/移动句柄与第二冲突捕获（`E_LOAN_CONFLICT`）、共享借用捕获写入、返回逃逸（`E_REGION_ESCAPE`）、double drop/use-after-move（`E_INIT_READ`）、未消费（`E_UNCONSUMED_VALUE`）、缺 `alloc`（`E_EFFECT_MISMATCH`）与公开 `.anh`/C ABI 闭包；覆盖 Core `.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 SHA-256、无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_HANDLE_OK`（`tests/closures_borrow_mut_handle_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-mut-outer-agg-test # S3b-g 外层闭包 move 捕获可变借用闭包聚合门禁：外层闭包 `(captures (move h))` 捕获持有 `(borrow-mut x)` 闭包的直接本地聚合（结构体字段/枚举载荷/定长数组元素，含嵌套 struct-in-struct），转移后的独占源贷款随外层闭包存活（存活期源读取/写入/释放/共享借用与第二独占捕获报 `E_LOAN_CONFLICT`），外层 lift 体内经 `(call.fn (get h f))` 字段路径调用内层闭包、重复调用，外层 `(drop g)`/跨函数 `call` 消费递归释放聚合与内层闭包环境并结束贷款后源可复用；混合 Copy/move 捕获、外层闭包再存入本地聚合并提取、导入重写双后端逐行对拍；稳定拒绝按值/共享借用捕获聚合、聚合跨函数实参（S3b-i 起直接本地聚合同步实参已支持）、外层返回逃逸、lift 体内聚合 move 捕获/owned 捕获槽 `set` 存储/`get`/`match`/slice deref 移出提取、double drop/use-after-move/未消费；覆盖 Core `.anlir` 正反例、解释器/LLVM 对拍、ASan/LSan、确定性 SHA-256、无运行期 region/loan 指令、无非法 alias 属性与无闭包 IR/`.anh` 字节不变，输出 `CLOSURES_BORROW_MUT_OUTER_AGG_OK`（`tests/closures_borrow_mut_outer_agg_smoke.py`，见 `docs/CLOSURES.md`）
make closures-borrow-test # S3a 共享借用捕获闭包门禁：局部变量/函数参数 `(borrow NAME)` 只读引用捕获（静态区域元数据、环境指针槽、无运行期 region.open/close）、`(ref r0 T)` lift 绑定与 `capture.get` 引用结果、源共享读取/显式 drop 与聚合/call 释放、导入重写、S3b-h 起 `(own T)`/`(shared T)` 句柄载荷 `(borrow NAME)` 捕获与 `own.take` 冲突负例、`(borrow-mut)`/unsafe/字段借用/`(borrow-mut h)` on shared/逃逸/公开接口/泛型/trait/协程/FFI 与 Core 畸形/冲突/逃逸拒绝、`.anlir` 正反例、解释器/LLVM 逐行对拍与 ASan/LSan、确定性 IR 与无闭包字节不变，输出 `CLOSURES_BORROW_OK`（`tests/closures_borrow_smoke.py`，见 `docs/CLOSURES.md`）
make closures-spec-test # 闭包/捕获设计规格与阶段 0 拒绝契约门禁：校验 docs/CLOSURES.md 必需章节/捕获语法/区域与 own/可变捕获/效果与 unsafe/交互矩阵/`.anh` 与增量哈希/错误码表/分阶段路线图与每阶段门禁、无禁词与临时路径、相对链接、ANL_FORMAT 与 LANGUAGE_COMPLETION 引用、Makefile/CI/check_sync/AI_TOOLING/CHANGELOG/STDLIB 双副本同步（MCP 模块计数不变），并实跑当前编译器对 `(closure ...)`/`(lambda ...)`/`(fn ...)` 表达式、捕获表达式、闭包类型（`.anl`/`.anlir`/导入）、`(fnref NAME (captures ...))` 的稳定拒绝（退出码 1、无产物/崩溃、`--json` 与命令矩阵一致）以及静态函数值/借用区域/聚合函数值边界双后端正例与 ASan/LSan，输出 `CLOSURES_SPEC_OK`（`tests/closures_spec_smoke.py`，见 `docs/CLOSURES.md`）
make pattern-match-test # 模式匹配垂直切片门禁：enum 载荷/bool/整数/字符串字面量/通配 `_`/struct 字段绑定/result ok-err 解构、穷尽性与重复/不可达分支诊断、绑定变量类型校验、解释器/原生逐行对拍与 ASan（`tests/pattern_match_smoke.py`）
make pattern-match-nested-test # 嵌套模式匹配垂直切片门禁：enum/result/struct 任意层级嵌套可反驳模式（字面量、嵌套变体、result ok/err、非活动分支安全投影、结构穷尽/重复/不可达诊断）、`result.ok-place` Core 位置投影、非 Copy 载荷移动释放、解释器/原生逐行对拍与 ASan/LSan（`tests/pattern_match_nested_smoke.py`，输出 `PATTERN_MATCH_NESTED_OK`）
make defer-test        # defer 作用域退出清理垂直切片门禁：`(defer STMT)` 后进先出执行（正常/return/break/continue、函数入口返回值求值后、嵌套 block 与循环每轮）、声明点消费句柄 E_INIT_READ、重复 defer、非 unit/不支持语句/效果合并/unsafe 上下文稳定诊断、Core 清理块、解释器/原生逐行对拍与 ASan/LSan（`tests/defer_smoke.py`）
make i128-test         # 128 位整数决策门禁：i128/u128 在 .anl/Core parser/check 统一 E_UNSUPPORTED 拒绝（正反例/边界/FFI/export c/全命令一致）+ 64 位整数边界解释器与 clang 原生对拍
make traits-spec-test  # trait/impl/where/bounds 契约门禁：docs/TRAITS.md 必需章节/错误码表与 LANGUAGE_COMPLETION 引用、升级后的语义负例（22 项，.anl/.anlir/导入展开/全命令/--json）、generics/fnvalues 正例双后端回归（`tests/traits_spec_smoke.py`）
make traits-test       # trait/impl/bounds/where 静态单态化垂直切片：解析/结构检查、coherence/孤儿/方法签名诊断、call.trait 改写为 anl_impl_ 具体调用、同 trait 多 impl 选择、解释器/LLVM 双后端对拍与 ASan/LSan（`tests/traits_smoke.py`）
make traits-default-test # trait 默认方法体切片：默认体解析/纯函数限制、impl 省略或覆盖默认体、缺失必需方法与签名不匹配稳定诊断、跨模块 import 展开与 .anh 可选 traits/impls 契约保留、解释器/LLVM 双后端逐行对拍与 ASan/LSan（`tests/traits_default_smoke.py`）
make traits-generic-test # 泛型/blanket impl 切片：impl 级 type-params/bounds、嵌套类型应用与裸类型参数目标、按需实例化与 impl bound 义务传递/递归链、泛型 impl 默认方法、方法体内 call.trait 改写与泛型函数实例化、coherence 模式统一/孤儿规则、.anl/.anlir/import/.anh 契约、稳定诊断与解释器/LLVM 双后端逐行对拍及 ASan/LSan（`tests/traits_generic_smoke.py`）
make traits-assoc-test # 关联类型切片：`(assoc type NAME)` 声明与 `(assoc type NAME TYPE)` 绑定（具体/嵌套泛型实例/泛型 impl 参数绑定）、trait 方法签名/默认体/`call.trait` 替换、泛型函数 `(assoc-type ...)` 投影单态化、缺失/重复/未知/非法绑定/签名不匹配/`E_TRAIT_BOUND` 稳定诊断、空 GAT 参数列表 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝、遗留 `(super ...)` 形态 `E_UNSUPPORTED` 拒绝（阶段 7B 具体 GAT 见 `traits-gat-test`，阶段 7C 泛型与契约见 `traits-gat-generic-test`/`traits-gat-contract-test`）、`.anlir`/import 展开/`.anh` 契约、解释器与 LLVM 双后端逐行对拍及 ASan/LSan（`tests/traits_assoc_smoke.py`）
make traits-const-test # 关联常量切片：`(assoc const NAME TYPE VALUE)` 声明（整数标量类型、纯整数字面量/既有 const 形式）与 `(assoc const NAME VALUE)` 绑定、`(const.trait (TRAIT TYPE) NAME)` 访问与 `(assoc-const TRAIT ITEM TYPE)` 投影单态化替换（trait 默认体/impl 方法/泛型函数）、缺失/多余/重复/类型不符/未知/无 impl/缺 bound 稳定诊断、空 GAT 参数列表 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝、遗留 `(super ...)` 形态 `E_UNSUPPORTED` 拒绝（阶段 7B 具体 GAT 见 `traits-gat-test`，阶段 7C 泛型与契约见 `traits-gat-generic-test`/`traits-gat-contract-test`）、`.anlir`/跨模块 import/`.anh` 契约、解释器与 LLVM 双后端逐行对拍及 ASan/LSan（`tests/traits_const_smoke.py`）
make traits-super-test # supertrait 切片：`(trait Child (supertrait Parent) ...)` / `(supertraits ...)` 声明、impl Child 父 trait 义务（具体/泛型/blanket 与 bounds 求解）`E_TRAIT_BOUND`、传递 bounds 下的 `call.trait Parent` 方法解析/默认体/关联投影、循环/未知/重复/非 trait 稳定诊断、coherence/孤儿规则保持、`.anl`/`.anlir`/import 展开/`.anh` 契约、解释器与 LLVM 双后端逐行对拍及 ASan/LSan（`tests/traits_super_smoke.py`）
make traits-gat-spec-test # 阶段 7 GAT 泛型关联类型规格门禁：校验 docs/TRAITS_GAT.md 必需章节/无禁词与临时路径/相对链接、docs/TRAITS.md 阶段 7 状态行与链接（最终空参数诊断契约）、Makefile/CI/check_sync/AI_TOOLING/CHANGELOG/STDLIB 双副本同步（含 traits-gat-7d-test），并对空 GAT 参数列表 `E_TYPE_INVALID` `associated type type-params must not be empty`、畸形非 GAT 应用与绑定、手写 Core 投影负例断言稳定拒绝、退出码 1、无崩溃，同时实跑具体/泛型 impl 与 supertrait GAT 支持形态，另含非 GAT trait/无 trait 正例双后端与 ASan/LSan 回归（`tests/traits_gat_spec_smoke.py`，见 `docs/TRAITS_GAT.md`）
make traits-gat-syntax-test # 阶段 7A GAT 语法与数据模型门禁：验证 `.anl`/`.anlir`/import 展开对 `(assoc type NAME (type-params (T ...)))`、impl GAT 绑定与 `(assoc-type TRAIT ITEM SELF ARGS...)` 的结构化表示与往返保留；覆盖畸形/名称/元数/重复/缺失/多余/冲突约束稳定诊断（`E_TYPE_INVALID`/`E_DUPLICATE_NAME`/`E_TYPE_MISMATCH`/`E_TRAIT_METHOD`/`E_IMPL_CONFLICT`），并断言空 GAT 参数列表以 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` 统一拒绝（退出码 1、无 IR/目标文件、无崩溃），具体/泛型 impl 与 supertrait+GAT 结构形态通过；含阶段 2–6 非 GAT 正例与无 trait 输出确定性双后端回归及 sanitized 编译器检查（`tests/traits_gat_syntax_smoke.py`，见 `docs/TRAITS_GAT.md`）
make traits-gat-test # 阶段 7B GAT 具体实现门禁：具体 impl GAT 绑定/投影解析、方法签名替换、默认体 `Self`/GAT 替换、泛型函数 `(assoc-type ... SELF ARGS...)` 单态化、`(const.trait (TRAIT PROJECTION) NAME)` 目标归一化、嵌套投影/32 层递归预算与精确环检测、结构/枚举/result 绑定与多参数投影；负例覆盖缺绑定/缺 bound/歧义/重复绑定/递归预算/未知关联类型/类型不符/元数/空 GAT 参数列表及泛型 impl/supertrait 组合的 `E_TYPE_INVALID` `associated type type-params must not be empty` 拒绝；`.anlir` 往返/import 展开、解释器与 LLVM 双后端逐行对拍、确定性无 trait 元数据 IR 与 ASan/LSan（`tests/traits_gat_smoke.py`，见 `docs/TRAITS_GAT.md`）
make traits-gat-generic-test # 阶段 7C GAT 泛型 impl 与 supertrait 门禁：泛型 impl 本地 GAT 参数按 impl 类型参数与本地参数两阶段替换、impl 级 bounds 传递/递归求解、默认方法与嵌套投影绑定、supertrait 父 GAT 投影解析与传递闭包（自身 GAT+supertrait 共存、父默认体/`const.trait` 目标、声明顺序无关、泛型父/子 impl）、coherence/孤儿规则保持、跨模块 import 与 `.anlir` 往返；负例覆盖 bounds 传递失败、缺父 impl、父投影缺 bound、模板/具体重叠、孤儿实现、本地参数遮蔽、投影元数与空参数 `E_TYPE_INVALID` `associated type type-params must not be empty`；解释器/LLVM 双后端逐行对拍、emit-llvm 两次 SHA-256 确定与 ASan/LSan（`tests/traits_gat_generic_smoke.py`，输出 `TRAITS_GAT_GENERIC_OK`）
make traits-gat-contract-test # 阶段 7C GAT `.anh` 契约门禁：`(traits ...)`/`(impls ...)` 段规范化序列化 GAT 声明/绑定（泛型 impl、supertrait、多参数顺序保留）与确定性；`anh --check` 检测绑定类型/参数改名/元数变化，拒绝畸形 GAT 接口；无 trait/非 GAT 模块 `.anh` 精确字节 golden 与无 trait 元数据确定性 IR；GAT 正例/负例/边界双后端逐行对拍、emit-llvm 两次 SHA-256 确定与 ASan/LSan（`tests/traits_gat_contract_smoke.py`，输出 `TRAITS_GAT_CONTRACT_OK`）
make traits-instcache-test # 阶段 2C trait/impl `.anh` 契约哈希（`contract-hash`/`codegen-hash`）与实例缓存键/增量失效门禁：`(traits ...)`/`(impls ...)` 段确定性 SHA-256 哈希，trait 方法签名/默认体、impl 方法签名与泛型 impl 头部变化触发 `anh --check`/导入同目录 `.anh` 契约拒绝及 `.anlcache`/`.anlinstcache` 实例键失效，impl 方法体变化复用实例缓存与 `.anh`，无 trait 模块 `.anh`/缓存字节不变；确定性哈希、双后端对拍、sanitized 编译器、ASan/LSan 与文档/CI/check_sync/STDLIB 同步（`tests/traits_instcache_smoke.py`，输出 `TRAITS_INSTCACHE_OK`）
make traits-gat-7d-test # 阶段 7D GAT 空参数语义与全量验收门禁：验证空 `(type-params ())` 在 `.anl`/`.anlir`/import 展开统一报 `E_TYPE_INVALID [TYPE] associated type type-params must not be empty`、`--json`/全命令矩阵无 stdout/IR/目标产物、空绑定参数 arity/shape 诊断；零元关联类型与 GAT 正例/边界双后端逐行对拍与 emit-llvm 两次 SHA-256 确定性；`.anh` 契约确定性/变更检测/畸形接口拒绝；ASan/LSan 与文档/CI/check_sync 同步（`tests/traits_gat_7d_smoke.py`，输出 `TRAITS_GAT_7D_OK`，见 `docs/TRAITS_GAT.md`）
make traits-object-syntax-test # 阶段 8A trait 对象/方法值语法、类型与诊断码门禁：验证 `.anl`/`.anlir`/import 展开结构化解析并保留 `(dyn Trait)`、`(dyn.make ...)`、`(call.dyn ...)` 与三种 `(method ...)` 形态的 `lower`/`.anlir` 往返，覆盖畸形 dyn、未知/不可见 trait、对象安全 `E_TRAIT_OBJECT`、方法值部分应用与未知方法等稳定诊断，断言统一后的 `.anlir` dyn 拒绝路径（`E_UNKNOWN_NAME unknown type dyn`）与结构合法执行路径的统一拒绝（`dyn.make`/`call.dyn` 明确 `E_UNSUPPORTED`，方法值保持既有拒绝），含非 trait 泛型与静态 trait/显式包装回调解释器/原生双后端回归、ASan/LSan 与 sanitized 编译器检查，输出 `TRAITS_OBJECT_SYNTAX_OK`（`tests/traits_object_syntax_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make traits-object-spec-test # 阶段 8 trait 对象/动态分派/方法值规格门禁：校验 docs/TRAITS_OBJECTS.md 必需章节（`(dyn Trait)` 表示、胖指针/vtable 布局、对象安全、方法值、单态化 vs 动态分派、`.anh` 契约与 ABI 版本、诊断错误码表、非目标、分阶段计划与风险同步清单）/无禁词与临时路径/相对链接、docs/TRAITS.md 阶段 8 状态行与链接（保留稳定拒绝文本）、Makefile/CI/check_sync/AI_TOOLING/CHANGELOG/STDLIB 双副本同步，并对当前编译器实跑 6+ 个拒绝形态（trait 名作类型、`(dyn Trait)`、方法值 `fnref`/`method`/调用形态、泛型 trait/方法/bounds/GAT 空参数边界）断言稳定 `E_UNKNOWN_NAME`/`E_UNSUPPORTED`/`E_TYPE_INVALID` 拒绝、退出码 1、无崩溃，另含无 trait 泛型与静态 trait+显式包装回调正例双后端与 ASan/LSan 回归，输出 `TRAITS_OBJECTS_SPEC_OK`（`tests/traits_objects_spec_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make traits-object-safety-test # 阶段 8B 对象安全、vtable 布局与静态构造门禁：对象安全矩阵（supertrait 闭包/默认体/关联类型/关联常量/泛型方法/按值或 own Self 接收者/非接收者 Self 位置）稳定 `E_TRAIT_OBJECT`；`(dyn.make ...)` 唯一 impl/`alloc` 效果/胖指针 `{data,vtable}`/静态 vtable 槽序与 thunk/drop 槽/ABI 版本 1 断言；`(drop ...)` 恰好一次消费与释放；FFI/`(export c)` 拒绝；`call.dyn` 明确 `E_UNSUPPORTED`；emit-llvm 两次 SHA-256 确定性；解释器/原生 ASan/LSan 无泄漏与既有 traits-* 回归，输出 `TRAITS_OBJECT_SAFETY_OK`（`tests/traits_object_safety_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make traits-object-dyn-test # 阶段 8C 动态分派 `call.dyn` 门禁：胖指针 vtable 槽位查表与解释器/LLVM 原生间接调用、接收者借用/可变借用/owned 消费释放、实参与返回类型及区域替换、效果合并、unsafe 上下文、借用对象区域逃逸与贷款诊断；`(method ...)` 保持 8D 前拒绝文本；解释器/原生逐行对拍、ASan/LSan 无泄漏、emit-llvm 两次 SHA-256 确定性、vtable 内部符号不导出与 FFI/公开导出拒绝；输出 `TRAITS_OBJECT_DYN_OK`（`tests/traits_object_dyn_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make traits-object-method-value-test # 阶段 8D 方法值门禁：具体类型方法值与 `(dyn Trait)` 接收者方法值的 `(method ...)` 解析/类型检查、共享/可变借用与按值捕获及线性消费/释放、静态未绑定具体方法值、接收者区域替换、效果合并、函数类型兼容与 `call.fn` 调用、unsafe/区域目标与对象安全拒绝、参数/返回值与 `alloc` 效果诊断、`fnref` 静态函数值不变与 FFI/公开导出拒绝保持；解释器/原生逐行对拍、ASan/LSan 无泄漏、emit-llvm 两次 SHA-256 确定性、内部 method thunk/drop/fnval 符号不导出与无 trait 对象模块 IR 元数据不泄漏；输出 `TRAITS_OBJECT_METHOD_VALUE_OK`（`tests/traits_object_method_value_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make traits-object-abi-test # 阶段 8E `.anh` trait 对象契约、ABI 版本与缓存失效门禁：公开 trait 对象/方法值模块发射规范 `(trait-objects (abi-version 1) (vtables ...))` 可选段（trait 名、supertrait 深度优先槽序与槽索引、接收者/效果/返回类型 SHA-256 短摘要，不含 impl 方法体/私有符号），无 trait 对象模块 `.anh` 逐字节不变与两次输出确定；`anh --check`/build 同目录接口/导入严格校验 ABI 版本与段结构，版本不兼容稳定报 `E_FFI_ABI [FFI] unsupported trait object ABI version N (expected 1)`、畸形段报 `E_TYPE_INVALID [INTERFACE] malformed trait-objects section: ...`、契约差异报 `trait object contract mismatch for Trait`，退出码 1 且不写产物/缓存；契约变化触发增量缓存指纹失效；解释器/原生双后端正例与确定性 IR；输出 `TRAITS_OBJECT_ABI_OK`（`tests/traits_object_abi_smoke.py`，见 `docs/TRAITS_OBJECTS.md`）
make proven-trap-test  # proven 证明失败确定性 trap 门禁：解释器与 clang 原生对拍规范 stderr `anl trap: E_*: ...`、退出码 70、ASan/UBSan；覆盖越界/算术/除零/移位/取负运行时 trap 与 verifier 静态拒绝（越界/loan/未初始化/region 逃逸）+ wrap/checked 不变性
make top-level-const-test # 顶层常量门禁：`(const NAME TYPE EXPR)` 纯效果标量/字符串/bool 编译期求值与类型/效果检查、跨模块导入可见性、重名/类型不匹配/循环引用/前向引用/非纯调用/unsupported 类型稳定诊断、解释器与 LLVM 原生对拍及 ASan/LSan（`tests/top_level_const_smoke.py`）；同时覆盖 LANG-02 1.x 可变全局拒绝：顶层/导入模块/函数内 `var`/`global`/`static`/`mutable` 在 `.anl` 与 `.anlir` 统一 `E_UNSUPPORTED` 稳定诊断与无副作用
make anh-const-test # 顶层常量 .anh 接口门禁：公开常量以可选 `(consts ...)` 段导出（求值后 `(const NAME TYPE VALUE)`、按名排序、private 排除）、无 const 模块字节不变、`anh --check`/build 覆盖常量名/类型/值 mismatch、传统与原生 `.anh` 跨模块常量导入（不支持形态稳定 `E_UNSUPPORTED`、重复名 `E_DUPLICATE_NAME`）及解释器/原生双后端对拍（`tests/anh_const_smoke.py`）
make slice-bounds-test  # 切片运行期边界门禁：`with-slice`/`with-slice-mut` 运行期整数 START/LEN 表达式、零长度/边界值正例、越界/负值/溢出规范 trap（`anl trap: E_CONTROL_FLOW: slice bounds out of range`，退出码 70）、`with-index`/`with-index-mut` 运行期越界 fallback、Core `.anlir` 临时边界、双后端对拍及 ASan/UBSan/LSan（`tests/slice_bounds_smoke.py`；非 Copy deref 已升级为 move 语义，见 `make deref-noncopy-test`）
make deref-noncopy-test # 非 Copy `(deref R)` move 语义门禁：结构体/枚举/含字符串值与数组元素经可变引用移出、泛型 Copy/非 Copy 实例、形式区域 `ref-mut` 与 reborrow、写后移动、Core own 负载与字段部分移动；稳定诊断（移动后使用、重复 deref-move、共享/不可变引用移动、贷款冲突、非 Copy copy）；解释器/原生逐行对拍、ASan/LSan、sanitized IR/UBSan 与 sanitized 编译器（`tests/deref_noncopy_smoke.py`，输出 `DEREF_NONCOPY_OK`）
make docs-drift-test   # 文档漂移门禁：校验关键文档断言与实际 Makefile 目标/测试/实现符号、过时措辞、相对链接、STDLIB 双副本字节一致（含 MCP 模块计数）及文档示例双后端执行（`tests/docs_drift_smoke.py`）
make fixture-discovery-test # 负例夹具发现门禁：扫描 tests/cases 全部 .anl/.anlir，校验每个夹具被测试/清单/传递导入引用、负例被 check 拒绝且错误码前缀匹配 tests/cases/EXPECTED.json、运行时 trap 输出匹配，并自测孤立夹具与错误期望会失败（`tests/fixture_discovery_smoke.py`）
make diagnostics-catalog-test # 编译诊断错误码目录门禁：扫描 src/ 全部 E_ 错误码与 docs/DIAGNOSTICS.md 双向一致，每个最小负例在 check/run/emit-llvm/native-run 或 FFI 命令上触发对应错误码前缀，运行时/保留码与工具平台跳过显式标注，并自测漏登记/错前缀/多余引用会失败（`tests/diagnostics_catalog_smoke.py`）
make generics-syntax-test # 泛型声明语法与结构检查 smoke 测试（阶段 12(b)）
make generics-check-test # 泛型单态化与检查测试：实例命名/诊断/终止性/预算（阶段 12(c)）
make generics-run-test   # 泛型实例解释器执行与实例错误测试（阶段 12(c)）
make generics-interp-test # 泛型实例解释器完整语义与 parity 期望文件测试（阶段 12(d)）
make generics-parity-test # 泛型实例 LLVM 原生代码生成 + 解释器/原生逐行输出一致性（阶段 12(e1)）
make generics-callbacks-backend-test # 泛型回调实例 LLVM 后端、DWARF、.anh 接口与实例缓存集成测试（阶段 12(f2b2)-4c）
make generics-interface-test # 泛型公开模板 .anh 持久化、接口校验与跨模块泛型使用测试（阶段 12(e2a)）
make generics-instcache-test # 泛型实例缓存键、.anlinstcache 条目与失效测试（阶段 12(e2b)）
make incremental-hash-test   # 依赖内容哈希/接口变更检测、传递依赖失效、.anh 模板与泛型实例缓存、并发构建安全双后端测试
make module-graph-test       # 逐模块依赖图/接口哈希/缓存对象、改叶子只重建依赖方、确定性、篡改/路径穿越/并发负例双后端测试
make generics-dwarf-test     # 泛型实例调试 DWARF 可读名与模板行映射测试（阶段 12(e3)）
make generics-borrow-test    # std.gvec 借用元素访问器、regions/outlives 签名与 bytes.borrow_elem 原语双后端测试（阶段 12(f2b2)-4e-1）
make generics-borrow-alias-test # 缓冲贷款表与 i64 句柄来源/别名追踪、别名写入/释放拒绝双后端测试（阶段 12(f2b2)-4e-2）
make backend-test      # 原生后端 own/shared/region/reborrow/check.cond
make llvm-own-region-test # LLVM 后端 region/own/shared/reborrow 生命周期与不可变性双后端、负例、运行时 check.cond 与 ASan/UBSan 测试
make region-parity-test # region/own/shared 双后端 parity 证明门禁：region alloc/borrow/reborrow、own move/drop 排序、shared 引用读取与跨函数返回、合法 region 返回/逃逸与嵌套 region 调用、边界用例、静态负例同诊断码（region escape/重复移动/移动后使用/借用冲突/shared 不可变/关闭活贷款）、运行时 trap 同码同 stderr/退出码 70（check.cond/slice 边界/proven 越界）、ASan/LSan、sanitized IR/UBSan 与 sanitized 编译器（`tests/region_parity_smoke.py`）
make io-test           # 文件/stdin/args/env 双后端测试
make win-suite-test    # Windows 平台无关标准库测试清单/驱动脚本门禁 + 宿主解释器/原生黄金输出校验
make win-packaging-test # Windows 分发打包门禁（tests/win_packaging_smoke.py）：确定性 zip/manifest/SHA-256、版本/mbedTLS 一致性、脚本语法/正反例、跨目录/TMPDIR 可复现性与解包后宿主 hello/stdlib smoke
make ci-evidence-test  # 跨平台 CI 权威证据门禁：证据矩阵/真实 run 日志/链接与阻塞项校验
make release-readiness-test # 发布就绪审计门禁：版本/CHANGELOG、构建脚本、VSIX/deb 打包、CI 矩阵与证据、文档/安全/限制、RELEASE_READINESS 表与 backlog 跟进一致性（`tests/release-readiness_smoke.py`、`docs/RELEASE_READINESS.md`）
make deb               # 生成 anlangc .deb 包到 dist/（`scripts/package_deb.py`，需要 build 产物与 dpkg-deb）
```

## 风格约束

- 标准库 API、命名、错误模型和实现风格以 [`docs/STDLIB_DESIGN.md`](STDLIB_DESIGN.md) 为准；
- 外部开源项目仅作为算法思路参考，不复制代码、标识符、注释或 API 结构。

## 同步清单

修改语言语法、Core 指令、标准库 API、CLI 命令或诊断码时：

1. 更新 `docs/ANL_FORMAT.md` / `docs/STDLIB.md` / `docs/LLVM_BACKEND.md` 等文档；
2. 更新 `.claude/skills/anlang/SKILL.md` 和 `anlang-dev/SKILL.md`；
3. 更新 `mcp/anlang_mcp.py` 工具描述/参数 schema，必要时新增工具；
4. 增加 `examples/stdlib/coverage.anl` 或 `tests/runner.c` 测试并更新期望输出；
5. 如果影响基准负载，运行 `make bench-update`；
6. 运行 `make test`、`make sanitize`、`make CSTD=c17 test`、`make mcp-test`。

make math-f64-test     # libm 浮点函数双后端测试

make parse-f64-test    # f64 字符串解析双后端测试

make hash-crc-test     # CRC-32 向量双后端测试

make fs-link-test      # chmod/symlink 双后端测试

make fs-adv-test       # 目录条目/有界遍历/glob/元数据/临时文件/递归删除双后端测试
make fs-async-test     # std.fs 异步文件 worker 池/队列/取消/错误码/大文件校验和双后端测试
make fs-locking-test   # std.fs/std.os 随机访问/截断/fsync/权限/文件锁/原子替换双后端测试（含并发与跨进程锁冲突）
