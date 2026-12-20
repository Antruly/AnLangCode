# 基准测试与性能基线（AnLang / C / C++ / Rust / Go / Python / C# / Java）

## 命令

```sh
make bench          # 编译并运行基准，对比 tests/bench/baseline.json
make bench-update   # 重新生成性能基线
```

## 基准程序

`tests/bench/all.*` 用同一组密集计算实现：

1. 20,000,000 次 64 位累加循环；
2. 200,000 次 8 元素数组求和（AnLang 使用 `std.array.sum_u32`）；
3. 200,000 次字符串子串查找（AnLang 使用 `std.string.index_of`）；
4. 300,000 次最大公约数计算（AnLang 使用 `std.math.gcd_u32`）；
5. 递归 `fib(28)`；
6. 10,000 次字符串 split/join/replace 流水线；
7. 10,000 次可变数组 copy/fill/sum 流水线。

对应文件：`all.anl`、`all.c`、`all.cpp`、`all.rs`、`all.go`、`all.py`、`all.cs`、`All.java`。

所有程序输出必须一致：

```text
199999990000000
7200000
7000000
2550000
317811
160000
300000
```

## 测量方式

- `AnLang`: `anlangc emit-llvm` + `clang -O2`
- `c`: `clang -O2` / `gcc -O2`
- `cpp`: `clang++ -O2` / `g++ -O2`
- `rust`: `rustc -O`
- `go`: `go build`
- `python`: `python3 -B -c compile(...)` 作为编译开销
- `csharp`: `mcs -optimize+` 后用 `mono` 运行
- `java`: `javac` 后用 `java` 运行
- 编译时间取 3 次中位数，运行/启动时间取 5 次中位数；
- `compute_ms = run_ms - startup_ms`；
- **CPU ms / CPU %**：通过 `/usr/bin/time` 包装负载进程并读取子进程 user+system CPU 时间（`RUSAGE_CHILDREN` 精确测量），CPU% = CPU_ms / wall_ms * 100，取 3 次中位数；多线程运行时（如 JVM）可能超过 100%；
- **峰值 RSS**：`/usr/bin/time -f %M` 统计的负载进程最大常驻集，取 3 次中位数；通过 `/usr/bin/time` 小父进程启动以避免 Linux fork 继承 Python harness 的 maxrss 污染；
- **产物大小**：原生可执行文件大小；Python 为源码脚本大小；Java 为生成的 class 文件大小；C# 为 `.exe` 程序集大小；
- 脚本统计非空、非注释代码行数（LOC）；
- 基线保存在 `tests/bench/baseline.json`；默认回归判断允许 3 倍或 +5ms 的波动余量。

## 最新实测数据（Intel Core i7-14700K，Linux x86_64）

测试状态：

- `make test`: 24 groups passed
- `make sanitize`: ASan/UBSan passed
- `make CSTD=c17 test`: passed
- `make mcp-test`: mcp smoke ok
- `make mem-test`: ASan/LSAN leak checks passed

| toolchain | LOC | compile_ms | startup_ms | run_ms | compute_ms | CPU ms | CPU % | Peak RSS | Artifact |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| anlang/clang | 86 | 82.9 | 0.48 | 5.28 | 4.80 | 5.89 | 98.5% | 2.6 MB | 15.9 KB |
| C/clang | 69 | 56.4 | 1.19 | 7.67 | 6.48 | 14.44 | 97.7% | 1.7 MB | 15.7 KB |
| C/gcc | 69 | 64.2 | 0.52 | 4.47 | 3.96 | 6.50 | 97.4% | 1.7 MB | 15.7 KB |
| C++/clang++ | 63 | 202.4 | 0.87 | 5.21 | 4.35 | 5.27 | 98.5% | 3.9 MB | 16.5 KB |
| C++/g++ | 63 | 182.9 | 0.41 | 5.93 | 5.52 | 6.47 | 98.3% | 3.9 MB | 16.5 KB |
| Rust/rustc | 50 | 281.4 | 0.55 | 8.92 | 8.36 | 17.89 | 99.0% | 2.2 MB | 9.6 MB |
| Go/go | 75 | 43.9 | 1.56 | 14.11 | 12.55 | 21.04 | 101.7% | 2.7 MB | 2.3 MB |
| Python/python3 | 49 | 9.2 | 10.27 | 484.87 | 474.60 | 486.46 | 100.0% | 9.7 MB | 1.1 KB* |
| C#/mono | 45 | 254.6 | 20.75 | 92.80 | 72.05 | 92.30 | 99.9% | 17.7 MB | 5.5 KB |
| Java/javac+java | 43 | 251.5 | 16.67 | 53.10 | 36.43 | 111.64 | 210.9% | 48.5 MB | 1.7 KB** |

\* Python 为脚本源码大小；\*\* Java 为 `All.class` 大小。CPU/RSS 为单次负载进程的实测中位数，时间取重复运行中位数；不同机器和系统负载下会有波动。

AnLang 的计算时间约 4.8ms，处于 C/C++/Rust 同一性能区间，编译时间约 83ms，明显快于 C++（约 180–200ms）和 Rust（约 280ms）；原生产物约 15.9KB，峰值 RSS 约 2.6MB，进程 CPU 利用率接近单核满载。

## JSON 解析/校验跨语言对比

运行：

```sh
make bench-json
```

基准生成约 34KB 嵌套 JSON，执行 100 次严格校验（同一份数据）：

| toolchain | run_ms | 说明 |
|---|---:|---|
| AnLang | ~4.7 | std.json 递归下降，std.fs 读取 |
| C/clang | ~6.6 | 手写递归下降校验 |
| C/gcc | ~4.5 | 同上 |
| C++/clang++ | ~6.4 | 同上（C++ 编译） |
| C++/g++ | ~4.8 | 同上 |
| Rust/rustc | ~4.6 | 手写递归下降校验 |
| Go | ~6.4 | encoding/json.Valid |
| Python | ~41.9 | json.loads（含 DOM 构建） |

说明：Python 的 `json.loads` 会构建完整 DOM，其余语言/anlang 为校验器，因此只作量级参考；AnLang 校验速度与 C/C++/Rust 同档，明显快于 Python。脚本为 `tests/bench/bench_json.py`，输入输出会自清理。

### 与第三方 JSON 库的历史对照（yyjson / jsoncpp / nlohmann-json）

项目早期曾以 yyjson C 库作为默认 JSON 后端；在纯 AnLang SIMD DOM 通过
`tests/json_native_parity.py` 语义校验后已移除 yyjson 依赖（源码不再内置
`third_party/yyjson`、`runtime/anl_json_runtime.c` 或 `json.*` Core 内建）。
如需复现 C 对照，可将外部 yyjson 源码放入 `$JSON_LIBS_DIR/yyjson/src`
（或旧的 `build/jsonlibs/yyjson/src`）后运行本节的对照脚本；缺少源码时 C 列标注跳过。

### 纯 AnLang JSON DOM 与 C yyjson 对照（DOM 解析）

脚本：`tests/bench/bench_dom_parity.py`（C 对照 `tests/bench/json/bench_yyjson_dom.c`）。

方法：两份输入（34,297 字节嵌套文档与脚本生成的 5,000,000 字节字符串/数组/数字混合文档）；
`parse_result + free_handle + 读 /count 与 /items 长度` 预热 50 次（5MB 预热 2 次），
1000 次解析/轮（5MB 为 10 次/轮）× 5 轮，`taskset -c 0` 绑定单核，取最小值与中位数。
机器：Linux 6.14 x86_64，Intel Core Ultra 5 125H，clang 18.1.3，`anlangc build`（clang -O2）；
测量时机器负载约 2–3（噪声明显，故同时给出 min/median 与逐轮数据，JSON 结果见
`build/bench_dom_parity.json`）。

| backend | 34KB min µs | 34KB med µs | 34KB med ns/B | 5MB min µs | 5MB med µs | 5MB med ns/B |
|---|---:|---:|---:|---:|---:|---:|
| AnLang native | 25.414 | 25.482 | 0.743 | 677.980 | 731.271 | 0.146 |
| C yyjson | 25.064 | 25.458 | 0.742 | 2303.166 | 2325.592 | 0.465 |

- 34KB：AnLang native 中位数与 C yyjson 基本持平（-0.10%；另一轮负载较轻时为 +1.68%），
  **未达到 ≤19.0µs（领先 30%）的目标**。原因：该维度是 250 个短对象/短字符串/小整数的高密度
  小 token 文档，纯 AnLang 校验解析器需要逐 token 做字符串/UTF-8/数字合法性判断、父帧状态
  转移与 4×u32 节点写入；SIMD 扫描摊薄有限，而 yyjson C 使用表驱动与指针跳跃。已把解析器
  改为 3 模式迭代状态机并保留整段扫描，指令数较上一轮下降约 9%，但距离 30% 仍有明显差距。
- 5MB：native 比 C yyjson 快 **+68.6%（min +70.6%）**（长字符串/大数组下 SIMD 扫描优势）。
- C 校验对照（`bench_c_valid.c`，无 DOM）：34KB native 68.33µs vs C 54.63µs（native 慢 25.1%）；
  5MB native 848.5µs vs C 4518.9µs（native 快 81.2%）。

### 路径查询（100,000 × 6 混合查询）与写入/格式化（1000 次）

脚本：`tests/bench/bench_json_dimensions.py`；C 对照 `bench_yyjson_query.c`、
`bench_c_ops.c`（自写等价 C：完整移植 `validate/minify_or/pretty_or(indent=2)/escape/quote/unescape_or`
语义；C 对照复用输出缓冲区，AnLang API 每次返回新分配的 string）。
所有写入操作先以 `emit` 模式做**字节级 parity** 校验（全部 `ok`）。绑定 CPU0，5 轮取最小/中位数。
写入实现改为 16 字节 SIMD 分块扫描、普通段整段追加与紧凑 `bytes.*` 字节缓冲
（`bytes.take_string` 零拷贝交付；`minify_or` 对无空白文档直接返回原串；`str.eq` 小串内联快速比较）。

| 维度 | AnLang native min / med | C 对照 min / med | 倍数（C / AnLang med） | 中位数降幅 |
|---|---:|---:|---:|---:|
| 路径查询 ns/mix | 181.1 / 183.9 | 292.7 / 300.1 | 1.63x | +38.7% |
| 路径查询 ns/query（med） | 30.7 | 50.0 | 1.63x | +38.7% |
| minify µs/op | 28.5 / 29.8 | 110.2 / 113.3 | 3.80x | +73.7% |
| pretty(indent=2) µs/op | 110.6 / 114.6 | 170.4 / 175.3 | 1.53x | +34.6% |
| escape µs/op | 42.3 / 43.8 | 67.7 / 68.3 | 1.56x | +35.9% |
| quote µs/op | 43.4 / 45.7 | 62.7 / 68.2 | 1.49x | +33.0% |
| unescape µs/op | 52.4 / 52.7 | 57.9 / 59.9 | 1.14x | +12.0% |

- 34KB DOM 解析：未达 30% 目标（见上，基本持平）。
- 5MB DOM 解析：min/med 领先 70.6% / 68.6%，达标。
- 路径查询：min/med 领先 38.1% / 38.7%，达标。
- minify / pretty / escape / quote：中位数降幅 73.7%、34.6%、35.9%、33.0%，均达到 ≥30%。
- unescape：已反超 C（中位数快 12.0%），但未达 30%。剩余瓶颈是每次调用返回新分配 string
  的页错误/首次写入开销（约 14–17µs，C 对照复用固定输出缓冲区）以及每个 `\` 转义仍需
  一次范围追加与一字节日志；继续压缩需要在保持纯 AnLang 语义的前提下减少逐转义分支。

| 维度 | AnLang native | C yyjson / C 对照 |
|---|---:|---:|
| 峰值 RSS 34KB（KB） | 2108 | 1804 |
| 峰值 RSS 5MB（KB） | 7436 | 11632 |
| strip 后二进制（dom harness，KB） | 34.3 | 290.4 |
| strip 后二进制（query harness，KB） | 38.3 | 294.4 |
| 编译耗时（median ms，anlangc build） | 1091.1（dom）/ 1104.3（query） | 5861.5（clang -O2 bench_yyjson_dom.c + yyjson.c） |

说明：进程级 `tests/bench/bench_json.py` 最新一轮 `anlang-native-dom` 为 4.264ms/100 次
（仅校验 `anlang` 9.225ms，C/clang 手写校验 6.989ms；机器负载波动大，代表性数值）。
路径查询通过每句柄 16 槽固定路径缓存（命中时校验完整路径字节）与 SWAR 段扫描优化；
语义一致性由 `tests/json_native_parity.py` 对完整 113 用例逐一比较 **native 二进制与参考解释器**
（含 ASan 泄漏检查、2000/10000 层深嵌套、1000 次 parse/free 复用）覆盖。

## Latest full-suite cross-language results

See README.md tables (AnLangCode): compile/run/CPU/RSS/binary across AnLang, C, C++, Rust, Go, Python, C#, Java, and JSON validation benchmark.

## SIMD primitives (u8x16 / u8x32)

运行：

```sh
python3 tests/bench/bench_simd.py
```

脚本生成约 2 MB 的 JSON 字段样式文本（`name:alice,age:30\n` 重复并在末尾放一个 `"`），
使每次扫描都完整遍历缓冲区，然后分别用 `std.simd.scalar_find_any`、
`std.simd.find_any` 和 `std.string.index_of` 查找 `"`；每个配置运行 5 次取内部
`time.monotonic_ns` 中位数，单位为 ns/MB（1 MB = 1,000,000 字节）。

实测环境：Linux x86_64（`6.14.0-37-generic`），clang 18.1.3，`anlangc build`（LLVM `<16 x i8>` 向量降为 SSE2）。

| 配置 | 迭代 | 中位耗时 (ms) | ns/MB | 相对 scalar 加速比 |
|---|---:|---:|---:|---:|
| `scalar_find_any` | 5 | 23.360 | 2,336,007 | 1.00x |
| `std.simd.find_any` | 60 | 3.102 | 25,850 | 90.37x |
| `std.string.index_of` | 40 | 0.956 | 11,951 | 195.46x |

`u8x32` 与 `simd.shuffle_u8` 可用 `--cpu native`（AVX2）构建，`objdump -d` 可验证 `<32 x i8>` 降为 `%ymm` 上的 `vpcmpeqb`/`vpmovmskb`/`vpshufb`；`--cpu baseline` 仍可正确编译运行（shuffle 走标量 IR helper）。

LLVM IR 中对 `simd.eq` 生成 `icmp eq <16 x i8>` + `sext <16 x i1> to <16 x i8>`，
对 `simd.movemask` 生成 `icmp slt <16 x i8> ... zeroinitializer` + `bitcast <16 x i1> to i16`；
`clang -O2` 后的 x86-64 汇编可见 `pcmpeqb`、`pmovmskb` 和 `tzcnt`（仅作为参考，不是测试硬门禁）。
不同机器负载下数字会有波动；脚本不做回归门禁。
