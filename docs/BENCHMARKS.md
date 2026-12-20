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

### 与第三方 JSON 库对比（yyjson / jsoncpp / nlohmann-json）

将 yyjson、jsoncpp、nlohmann/json 源码放入 `$JSON_LIBS_DIR`（默认 `build/jsonlibs`，结构：
`yyjson/src/yyjson.c`、`jsoncpp/include/json/json.h` + `jsoncpp-build/lib/libjsoncpp.a`、`nlohmann/json.hpp`）后
执行：

```sh
JSON_LIBS_DIR=... python3 tests/bench/bench_json.py
```

同一份 34KB JSON × 100 次解析/校验的最新结果（代表性运行）：

| toolchain | run_ms | 说明 |
|---|---:|---|
| yyjson | 3.850 | C，构造 DOM |
| AnLang | 4.478 | 仅严格校验（无 DOM 构建） |
| C/gcc 手写校验 | 4.001 | 仅校验 |
| Rust 手写校验 | 4.870 | 仅校验 |
| Go encoding/json.Valid | 6.203 | 仅校验 |
| nlohmann/json | 32.183 | C++，构造 DOM |
| Python json.loads | 37.830 | 构造 DOM |
| jsoncpp | 55.229 | C++，构造 DOM |

注意：anlang/C/Rust/Go 是验证器，而 yyjson/jsoncpp/nlohmann/Python 构造完整 DOM，二者工作量不同，仅作量级对比。

### 纯 AnLang JSON DOM（`ANLANG_JSON_BACKEND=native`）与 yyjson 对比

运行：

```sh
python3 tests/bench/bench_json.py
```

同一份 34,297 字节嵌套 JSON × 100 次 DOM 解析（`bench_dom.anl` 额外读取 `/count` 与 `/items` 长度做校验和；`anlang` 行为仅校验）。实测环境：
Linux x86_64（`6.14.0-37-generic`），Intel(R) Core(TM) Ultra 5 125H，Ubuntu clang 18.1.3，`anlangc build`（clang `-O2`）。Go 工具链本机缺失，脚本标注 `skipped`。

| toolchain | run_ms | compile_ms | binary_kb | 说明 |
|---|---:|---:|---:|---|
| yyjson | 4.718 | 5045.326 | 292.6 | C，DOM 构造（C/clang -O2，含 yyjson.c 编译） |
| anlang-yyjson-dom | 4.951 | 723.063 | 319.6 | `std.json` 读路径走 yyjson C 后端 + `/count`、`/items` 查询 |
| anlang-native-dom | 7.026 | 711.633 | 319.6 | 纯 AnLang 迭代单遍解析 + SIMD 字符串扫描 + 紧凑 u32 arena + 查询 |
| anlang | 4.664 | 340.242 | 307.1 | 仅 `std.json.valid` 校验 |
| C/clang 手写校验 | 6.666 | 143.273 | 16.2 | 仅校验 |
| C/gcc 手写校验 | 7.234 | 97.672 | 16.1 | 仅校验 |
| C++/g++ 手写校验 | 6.646 | 131.918 | 16.0 | 仅校验 |
| C++/clang++ 手写校验 | 7.433 | 162.838 | 16.2 | 仅校验 |
| Rust/rustc 手写校验 | 6.246 | 152.602 | 4398.0 | 仅校验 |
| Go/go | - | - | - | skipped（工具链缺失） |
| Python/json.loads | 50.626 | 53.148 | 0.0 | DOM 构造 |
| nlohmann/json | - | - | - | 本机 `build/jsonlibs` 未提供 |
| jsoncpp | - | - | - | 本机 `build/jsonlibs` 未提供 |

**结论（如实）：** 纯 AnLang DOM 的语义已通过 `tests/json_native_parity.py` 与 yyjson 逐项对齐（113 个用例覆盖 corpus/边界/重复键/`\uXXXX` 代理对/UTF-8/数字 int-real 溢出/`1e999`、2000 与 10000 层深嵌套、1000 次 parse/free 复用及 ASan 泄漏检查）；性能上尚未达到 yyjson：`anlang-native-dom` 7.026ms 比 yyjson C 4.718ms 慢约 49%，比 `anlang-yyjson-dom` 4.951ms 慢约 42%（机器负载有波动；此前同样代码两次运行 native 为 5.150/6.645ms、yyjson C 为 4.249/4.627ms，结论一致：仍需继续优化容器/对象/整数路径才能达到 yyjson 水平）。字符串扫描与扁平字符串/布尔/实数文档已与 yyjson 持平或更快（纯字符串数组本机实测约快 10%），差距主要在容器开合、对象键状态机与整数解析的每节点指令数（LLVM IR 指令数仍约为 yyjson 的 1.3–1.8×，且容器路径分支更多）。后续优化方向：压缩容器帧/节点写入批次、减少主循环寄存器溢出、整数批量解析（SWAR/AVX2），之后再切默认后端并移除 yyjson 依赖。当前默认后端仍为 `yyjson`，`native` 为可选后端。

## Latest full-suite cross-language results

See README.md tables (AnLangCode): compile/run/CPU/RSS/binary across AnLang, C, C++, Rust, Go, Python, C#, Java, and JSON validation benchmark.

## SIMD primitives (u8x16)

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

LLVM IR 中对 `simd.eq` 生成 `icmp eq <16 x i8>` + `sext <16 x i1> to <16 x i8>`，
对 `simd.movemask` 生成 `icmp slt <16 x i8> ... zeroinitializer` + `bitcast <16 x i1> to i16`；
`clang -O2` 后的 x86-64 汇编可见 `pcmpeqb`、`pmovmskb` 和 `tzcnt`（仅作为参考，不是测试硬门禁）。
不同机器负载下数字会有波动；脚本不做回归门禁。
