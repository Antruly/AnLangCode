# 基准测试与性能基线（AnLang / C / C++ / Rust / Go / Python / C# / Java）

## 命令

```sh
make bench          # 编译并运行基准，对比 tests/bench/baseline.json
make bench-update   # 重新生成性能基线
make bench-size     # 固定 -O2 样例编译时间与二进制大小 JSON 基线门禁
make bench-size-update # 重新生成 tests/bench/size_baseline.json
```

## 编译时间与二进制大小门禁（`make bench-size`）

`make bench-size` 运行 `python3 tests/bench_size_smoke.py`，在 `-O2` 下对
固定样例 `tests/bench/{startup,fib,loop,array,string,all}.anl` 执行
`anlangc build <src> -O2 --force`，每个样例重复 3 次取编译时间中位数，并记录
最终可执行文件的字节数。该门禁独立于 `make bench`，不改变 `make bench` 的
10 工具链性能基线语义。

输出在 stdout 打印 JSON（包含每个样例的 `source`、`compile_ms`、
`baseline_compile_ms`、`compile_limit_ms`、`compile_ok`、`binary_bytes`、
`baseline_binary_bytes`、`binary_limit_bytes`、`binary_ok`，以及顶层 `ok`），
stderr 同时打印原始数值与阈值对比行。基线保存在
`tests/bench/size_baseline.json`；默认阈值：

- 编译时间：`limit = max(baseline * tolerance_factor, baseline + floor_ms)`，
  默认 `tolerance_factor = 3.0`、`floor_ms = 25.0`；
- 二进制大小：`limit = max(baseline * binary_tolerance_factor, baseline + binary_floor_bytes)`，
  默认 `binary_tolerance_factor = 1.15`、`binary_floor_bytes = 4096`。

任一指标超出阈值时仍会完整打印 JSON 原始数值与基线值，然后以非零状态退出
并输出 `bench-size regression detected`。如需有意变更样例或编译器输出，运行
`make bench-size-update` 更新基线并在同一变更中说明原因。

## 闭包调用微基准与二进制大小门禁（`make closures-bench-test`）

运行：

```sh
make closures-bench-test
```

实现位于 `tests/closure_bench_smoke.py`，对应 `docs/CLOSURES.md` 阶段 6（issue
#4）的闭包调用性能与二进制大小回归门禁，不依赖预装 libasan，也不使用参考
解释器计时，不改动 `make bench`/`make bench-size` 基线。脚本固定生成并使用
`anlangc build <src> -O2 --force` 编译 5 个等价原生程序：

- `static`：静态 `(fnref step)` 经 `(call.fn ...)` 调用；
- `copy`：Copy 值捕获 `k` 的闭包；
- `move`：`(move x)` 拥有捕获并 `set` 更新环境槽的闭包；
- `borrow`：共享 `(borrow k)` 捕获闭包；
- `borrow_mut`：可变 `(borrow-mut acc)` 捕获闭包。

每个程序在原生循环内执行固定 5,000,000 次同一 xor/add 递推（避免编译期
闭式折叠/消除循环），输出 `u64` checksum 与 `std.time.monotonic_ns` 测得的
循环耗时；执行 9 轮交错运行并校验 checksum 非空、跨变体一致且等于 Python
参考值。门禁报告各变体 min/median 与每轮 closure/static 比值，硬阈值为
**min per-round 比值 `<= 6.0x`**（median 仅报告；本地正常约 1.6x–2.2x，
3 路并发压力下最高约 2.9x，约 2x 余量用于吸收 CI 调度噪声）。二进制大小
比较静态与各捕获闭包可执行文件的 `stat().st_size`，要求增长
`<= max(4096, 5% of static)` 字节，并对每个变体二次重建断言大小完全一致；
门禁内含合成失败自检（比值/二进制增长/输出 checksum/重建确定性），超限时
非零退出。本机典型实测（Linux x86_64，clang 22.1.8，release `-O2`）：静态
可执行文件 16,184 bytes，各闭包变体均为 16,400 bytes（增长 +216 bytes，
预算 4096 bytes）；绝对耗时与比值随机器负载变化，门禁只作回归与正确性守卫。
成功时打印实测值、阈值、`CLOSURES_BENCH_OK` 与 `closures bench smoke ok`。

## 集合模块基准与属性序列（`make collections-bench-test`）

运行：

```sh
make collections-bench-test   # --quick 冒烟：真实耗时/内存 + 属性序列 + 25% 门禁正反例
make collections-bench        # 完整 10k/100k 基准、Python 对拍、JSON+Markdown 与基线门禁
make collections-bench-update # 重新生成 tests/bench/collections_baseline.json
```

实现位于 `tests/bench/collections_bench.py`，冒烟/门禁测试为
`tests/collections_bench_smoke.py`，基线为
`tests/bench/collections_baseline.json`。覆盖模块：`std.map`、`std.set`、
`std.strmap`、`std.gvec`、`std.gmap`、`std.gset`、`std.gstrmap`、`std.deque`、
`std.pq`、`std.gpq`、`std.bitset`。每个模块按插入 / 查询 / 删除（位集为
set/test/clear，队列/堆为 push/get/pop 等）执行 N 次操作，默认 N 为
10,000 与 100,000（`--quick` 为 1,000 与 5,000）。

测量方式：

- 阶段耗时来自原生程序内 `time.monotonic_ns`，默认 7 次取最小值
  （`--repeat` 可调整，使用最小值抑制共享机器调度/降频噪声）；外部 wall/CPU 与峰值 RSS 由
  `/usr/bin/time`（或 `os.wait4` 回退）对真实子进程采集；
- 每阶段计算确定性 64 位校验和，并与同一次运行中独立的 Python
  `dict`/`set`/`list`/`deque`/`heapq`/`bytearray` 参考模型逐项比对（`parity`
  与 `python.match`）；不一致或报告非零 `bad` 立即失败；
- 输出 JSON（默认 `build/collections_bench.json`，`--json -` 可输出到 stdout）
  与 Markdown 表（默认 `build/collections_bench.md` 并打印到 stdout）；
- 回归门禁默认阈值 **25%**：每个 `module:size` 的 insert/lookup/remove、CPU ms、
  峰值 RSS 不得超过基线的 `1.25x`，超限时以非零状态退出并打印各项实测/基线/上限；
  `--update` 重新生成基线；
- 属性/随机操作序列：对 11 个模块各生成固定种子随机操作序列（默认 24 步，含
  空容器/缺键删除/覆盖更新/墓碑与扩容边界/无效句柄/未支持步长/迭代器与
  字符串空键等），同一源码在参考解释器与原生后端（ASan/LSan 启用时检查泄漏）
  运行并与 Python 模型逐行比对；冒烟测试同时验证 25% 门禁正例通过、篡改基线
  负例失败、畸形基线与零大小边界。

当前全量实测（Linux x86_64，Intel Core i7-14700K，`anlangc build` -O2，
10k/100k，7 次取最小值；机器负载波动时绝对值会变化）：

| 模块 | N | insert ms | lookup ms | remove ms | CPU ms | RSS KB | Python 参考 `match` |
|---|---:|---:|---:|---:|---:|---:|---|
| std.map | 10000 | 0.325 | 0.029 | 0.035 | 1.301 | 2204 | match |
| std.map | 100000 | 4.850 | 0.700 | 0.657 | 7.532 | 5980 | match |
| std.set | 10000 | 0.236 | 0.027 | 0.035 | 1.649 | 1924 | match |
| std.set | 100000 | 3.485 | 0.500 | 0.503 | 6.283 | 4708 | match |
| std.strmap | 10000 | 1.728 | 0.984 | 0.897 | 7.273 | 4384 | match |
| std.strmap | 100000 | 24.693 | 18.497 | 18.607 | 78.573 | 33716 | match |
| std.gvec | 10000 | 0.117 | 0.017 | 0.013 | 1.232 | 1924 | match |
| std.gvec | 100000 | 0.890 | 0.165 | 0.123 | 2.393 | 2752 | match |
| std.gmap | 10000 | 1.071 | 0.171 | 0.262 | 3.040 | 2592 | match |
| std.gmap | 100000 | 12.164 | 1.772 | 3.211 | 19.747 | 13608 | match |
| std.gset | 10000 | 0.624 | 0.157 | 0.164 | 2.412 | 2148 | match |
| std.gset | 100000 | 7.633 | 1.744 | 1.818 | 13.182 | 7604 | match |
| std.gstrmap | 10000 | 1.555 | 0.857 | 0.849 | 5.752 | 4612 | match |
| std.gstrmap | 100000 | 26.067 | 16.357 | 17.850 | 78.454 | 33656 | match |
| std.deque | 10000 | 0.244 | 0.024 | 0.046 | 1.395 | 1980 | match |
| std.deque | 100000 | 2.022 | 0.238 | 0.466 | 3.856 | 2884 | match |
| std.pq | 10000 | 0.812 | 0.024 | 1.476 | 3.996 | 2160 | match |
| std.pq | 100000 | 6.746 | 0.236 | 20.303 | 29.847 | 5720 | match |
| std.gpq | 10000 | 0.316 | 0.027 | 1.177 | 2.772 | 2148 | match |
| std.gpq | 100000 | 2.225 | 0.186 | 11.163 | 15.352 | 3848 | match |
| std.bitset | 10000 | 0.014 | 0.011 | 0.012 | 1.226 | 1700 | match |
| std.bitset | 100000 | 0.143 | 0.115 | 0.128 | 1.752 | 1700 | match |

Python 参考耗时表位于 `build/collections_bench.md`（运行后生成；每次运行时与 AnLang 结果同表
输出，包含 `py insert/lookup/remove ms`）。基准驱动的真实优化（同机旧/新二进制
交替 7 轮 100k 中位数对比）：

- `std.gset`：`valid_header`/`valid` 改为长度校验后以 unchecked u64 合并读取头部；
  探测、键读写、删除与 `rehash_buf` 在验证后使用 unchecked 槽位访问。
  100k：insert 10.322 → 7.100 ms（-31.2%）、lookup 1.896 → 1.353 ms（-28.6%）、
  remove 1.550 → 1.430 ms（-7.7%）。
- `std.gmap`：同类头部合并校验、unchecked 值读取/删除/重排路径；
  100k：lookup 1.551 → 1.345 ms（-13.3%）、remove 2.443 → 1.944 ms（-20.4%）。
- `std.strmap`/`std.gstrmap`：`hash_of` 使用 `str.byte_at_unchecked`，`key_equals`
  在边界检查后使用零拷贝 `bytes.as_string` + `str.eq`，头部校验与内部槽读写
  复用 unchecked 原语；`std.mem.valid` 同步使用 unchecked 头字段读取。
  `std.strmap` 100k insert 25.334 → 22.825 ms（-9.9%）、lookup 14.024 → 13.342 ms
  （-4.9%）；`std.gstrmap` 在噪声范围内持平。所有公开签名、布局、无效/伪造头部
  拒绝语义与冒烟/属性测试保持不变。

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
- 基线保存在 `tests/bench/baseline.json`；默认回归判断允许 3 倍或 +5ms 的波动余量。`compile_ms` 还会按同一次运行中 `c/clang` 编译时间相对其基线编译时间的比例做归一化（`compile_reference: "c/clang"`），避免不同 runner/编译器版本的绝对编译时间漂移掩盖真实回归；其余指标仍直接对比基线。

## 最新实测数据（Intel Core i7-14700K，Linux x86_64）

测试状态：

- `make test`: 24 groups passed
- `make sanitize`: ASan/UBSan passed
- `make CSTD=c17 test`: passed
- `make mcp-test`: mcp smoke ok
- `make mem-test`: ASan/LSAN leak checks passed

| toolchain | LOC | compile_ms | startup_ms | run_ms | compute_ms | CPU ms | CPU % | Peak RSS | Artifact |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| anlang/clang | 86 | 170.5 | 0.41 | 5.15 | 4.74 | 6.31 | 96.4% | 2.6 MB | 16.1 KB |
| C/clang | 69 | 51.5 | 0.38 | 4.70 | 4.33 | 4.80 | 96.9% | 1.7 MB | 15.7 KB |
| C/gcc | 69 | 50.2 | 0.38 | 3.64 | 3.27 | 3.64 | 98.2% | 1.7 MB | 15.7 KB |
| C++/clang++ | 63 | 178.1 | 0.85 | 4.79 | 3.94 | 6.28 | 98.3% | 4.1 MB | 16.5 KB |
| C++/g++ | 63 | 169.4 | 0.48 | 4.97 | 4.49 | 6.89 | 97.7% | 3.9 MB | 16.5 KB |
| Rust/rustc | 50 | 254.0 | 0.62 | 7.97 | 7.35 | 7.68 | 98.7% | 2.2 MB | 9.6 MB |
| Go/go | 75 | 27.8 | 0.93 | 11.59 | 10.66 | 12.14 | 101.7% | 2.7 MB | 2.3 MB |
| Python/python3 | 49 | 9.5 | 13.22 | 438.74 | 425.52 | 440.64 | 99.9% | 9.6 MB | 1.1 KB* |
| C#/mono | 45 | 238.7 | 10.58 | 88.33 | 77.75 | 92.46 | 99.9% | 17.7 MB | 5.5 KB |
| Java/javac+java | 43 | 251.5 | 16.67 | 53.10 | 36.43 | 111.64 | 210.9% | 48.5 MB | 1.7 KB** |

\* Python 为脚本源码大小；\*\* Java 为 `All.class` 大小；本机更新基线时 `javac` 不可用，因此 `baseline.json` 保留了上一轮实测的 Java 行（更新逻辑不会因本机缺少工具链而删除既有基线行）。CPU/RSS 为单次负载进程的实测中位数，时间取重复运行中位数；不同机器和系统负载下会有波动。

AnLang 的计算时间约 4.7ms，处于 C/C++/Rust 同一性能区间；原生产物约 16.1KB，峰值 RSS 约 2.6MB，进程 CPU 利用率接近单核满载。

### 编译时间基线漂移调查（2026-12-22）

CI `make bench` 曾以 `anlang/clang compile_ms 270.652ms` 对比旧基线 `82.878ms`（ratio 3.27 > 3.0）失败。排查结论是基线过旧与测量口径对机器/工具链敏感叠加，而非单一提交引入的回归：

- 旧基线 `tests/bench/baseline.json` 生成于初始迁移提交 `3fd6057`（2026-12-20）；此后仓库引入了区域/所有权、trait、泛型/FFI、协程与大量标准库实现。`all.anl` 导入的 `lib/std/string.anl` 从 17,888 字节增长到 35,774 字节，`lib/std/math.anl` 从 8,257 字节增长到 20,436 字节；降级后的 Core 文本从约 153KB 增长到 294KB，生成的 LLVM IR 从约 153KB 增长到 350KB（约 2.3 倍）。
- 同机对照（同一台 Intel Core i7-14700K，Linux 7.3.0-15，clang 22.1.8）：旧提交编译器 `emit-llvm` 约 19–26ms、`check` 约 13–16ms；当前编译器在更大的标准库展开结果上 `emit-llvm` 约 92–100ms、`check` 约 65–79ms，而编译对照 `c/clang` 仍约 50–56ms。新增的类型/所有权/区域检查与更大的输入共同抬高了绝对耗时。
- CI 上 clang 版本与本地不同，350KB IR 的 clang 编译耗时差异进一步放大了绝对 `compile_ms`。因此绝对编译时间基线不能跨 runner 直接比较。

处理方式：将 `tests/bench/baseline.json` 刷新为当前基线，并在 `make bench` 中把 `compile_ms` 按同次运行的 `c/clang` 编译时间相对基线 `c/clang` 的比例归一化后再应用 3 倍或 +5ms 阈值；不使用弱化阈值或删除指标的方式掩盖回归。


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
测量时机器负载波动较大（1–3.4），本轮连跑 3 次并把每轮 JSON 保存到
`build/bench_dom_parity.round{1,2,3}.json`（`build/bench_dom_parity.json` 为最后一轮）。

| 轮次 | 34KB AnLang min/med µs | 34KB C min/med µs | 34KB med 相对 C | 5MB AnLang min/med µs | 5MB C min/med µs | 5MB med 相对 C |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 31.906 / 32.466 | 33.025 / 34.646 | +6.3% | 808.729 / 833.964 | 2674.471 / 2727.168 | +69.4% |
| 2 | 25.543 / 25.739 | 25.119 / 25.716 | -0.1% | 690.313 / 715.877 | 2259.526 / 2279.090 | +68.6% |
| 3 | 25.466 / 25.481 | 25.466 / 25.759 | +1.1% | 636.594 / 663.905 | 2114.273 / 2126.648 | +68.8% |

- 34KB：AnLang native 与 C yyjson 仍基本持平（3 轮中位数比值在 -0.1%～+6.3% 之间），
  **未达到 ≤19.0µs（领先 30%）的目标**。该维度是 250 个短对象/短字符串/小整数的高密度
  小 token 文档，耗时集中在逐 token 的字符串/键扫描、父帧状态转移与 4×u32 节点写入；
  本轮尝试的键/值扫描顺序、局部变量收缩与状态打包变体未能同时降低指令数与实际耗时
  （分支布局与寄存器分配收益相互抵消），因此保留稳定的迭代状态机实现并如实报告差距。
- 5MB：native 比 C yyjson 快 **+68.6%～+69.4%**（min +69.5%～+69.8%），保持达标。
- C 校验对照（`bench_c_valid.c`，无 DOM）：34KB native 68.60/68.86µs vs C 52.59/54.69µs（native 慢 25.9%）；
  5MB native 741.35/751.04µs vs C 4328.29/4343.87µs（native 快约 82.7%）。

### 路径查询（100,000 × 6 混合查询）与写入/格式化（1000 次）

脚本：`tests/bench/bench_json_dimensions.py`；C 对照 `bench_yyjson_query.c`、
`bench_c_ops.c`（自写等价 C：完整移植 `validate/minify_or/pretty_or(indent=2)/escape/quote/unescape_or`
语义；C 对照复用输出缓冲区，AnLang API 每次返回新分配的 string）。
所有写入操作先以 `emit` 模式做**字节级 parity** 校验（全部 `ok`）。绑定 CPU0，5 轮取最小/中位数。
本轮同时连跑 3 次，结果保存到 `build/bench_json_dimensions.round{1,2,3}.json`；下表为第 3 轮
（负载相近，趋势在 3 轮中一致：unescape 中位领先 C 33.0%～42.7%，路径查询领先 65.7%～66.8%）。
写入实现为 16 字节 SIMD 分块扫描、普通段整段追加与紧凑 `bytes.*` 字节缓冲
（缓冲区带 16 字节尾部余量，短范围追加走 16 字节复制快路径；`bytes.take_string` 零拷贝交付；
`minify_or` 对无空白文档直接返回原串；`str.eq` 小串内联快速比较）。

| 维度 | AnLang native min / med | C 对照 min / med | 倍数（C / AnLang med） | 中位数降幅 |
|---|---:|---:|---:|---:|
| 路径查询 ns/mix | 97.6 / 99.2 | 290.5 / 298.3 | 3.01x | +66.7% |
| 路径查询 ns/query（med） | 16.5 | 49.7 | 3.01x | +66.7% |
| minify µs/op | 28.0 / 28.2 | 110.2 / 111.6 | 3.96x | +74.7% |
| pretty(indent=2) µs/op | 107.0 / 110.9 | 172.1 / 173.4 | 1.56x | +36.0% |
| escape µs/op | 38.1 / 39.1 | 60.7 / 63.9 | 1.63x | +38.8% |
| quote µs/op | 41.2 / 42.1 | 60.9 / 64.1 | 1.52x | +34.4% |
| unescape µs/op | 35.4 / 35.8 | 58.5 / 62.5 | 1.75x | +42.7% |

- 34KB DOM 解析：未达 30% 目标（见上，基本持平）。
- 5MB DOM 解析：min/med 领先 69.5% / 68.8%，达标。
- 路径查询：3 轮中位领先 65.7%～66.8%（第 3 轮 66.7%），达标；固定 8 槽路径缓存改为按
  路径末 4 字节与长度混合哈希，消除 6 个基准路径的槽位冲突，并减少首次分配的缓存尺寸。
- minify / pretty / escape / quote：第 3 轮中位降幅 74.7%、36.0%、38.8%、34.4%，均达到 ≥30%。
- unescape：3 轮中位数 29.4 / 33.5 / 35.8µs，对 C 对照 43.9 / 55.1 / 62.5µs，分别快
  33.0% / 39.2% / 42.7%，均达到 ≥30% 目标。主要改动：前置分配并校验 bytes 缓冲（无转义时
  释放并返回原串）、SIMD 块直接分离控制字节掩码并在发现控制字节时立即走 fallback、
  逐转义清除掩码低位替代按偏移重算、bytes 缓冲增加 16 字节尾部余量使短 gap 走单次
  16 字节复制快路径。

| 维度 | AnLang native（3 轮） | C yyjson / C 对照（3 轮） |
|---|---:|---:|
| 峰值 RSS 34KB（KB） | 1544 / 1608 / 1544 | 1708 / 1800 / 1920 |
| 峰值 RSS 5MB（KB） | 7108 / 7108 / 6964 | 11840 / 11488 / 11632 |
| strip 后二进制（dom harness，KB） | 34.3 | 290.4 |
| strip 后二进制（query harness，KB） | 38.3 | 294.4 |
| 编译耗时（median ms，anlangc build） | 928.9 / 1190.3 / 1260.1（dom） | 5442.3 / 5215.7 / 5036.2（clang -O2 + yyjson） |

说明：34KB 峰值 RSS 3 轮均低于 C 对照（降低约 160–380KB）：除路径缓存缩小与 node arena
初始容量按文档尺寸分级（≤64KB 用 `13n/32+64` 个 u32，更大文档用 `n/32+4096`）外，native
链接加入 `-Wl,--as-needed`，使未引用符号的程序不再加载 `libm.so`/`libz.so`，进程基线 RSS
下降约 400–500KB。5MB 峰值 RSS 同步降至约 7MB。
进程级 `tests/bench/bench_json.py` 最新一轮 `anlang-native-dom` 为 4.264ms/100 次
（仅校验 `anlang` 9.225ms，C/clang 手写校验 6.989ms；机器负载波动大，代表性数值）。
路径查询通过每句柄 8 槽固定路径缓存（命中时校验完整路径字节）与 SWAR 段扫描优化；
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

## 协程调度器切换微基准（`std.sched`）

运行：

```sh
make coro-sched-test
```

`tests/coro_sched_smoke.py` 生成两个可运行任务（每个任务在 `step` 中让出并计数），
用 `std.sched.run_until_idle` 完成 N 次协作式恢复/切换，程序内用
`std.time.monotonic_ns` 计时并打印 `N`、`elapsed_ns`、`active_count` 与释放结果；
测试脚本检查步数、活动任务归零、释放成功并报告每次切换耗时。计时路径不包含
socket/timer 就绪等待（纯就绪队列礼貌轮转），解释器因固定 `ANL_EVAL_MAX_STEPS`
单进程预算仅做 `N=100` 小规模一致性验证。

实测环境：Intel Core i7-14700K，Linux 7.3.0 x86_64，clang 22.1.8，`anlangc build`
（`-O2`）。原生重复 7 次的中位数（范围）：

| backend | switches | median | range | median ns/switch |
|---|---:|---:|---:|---:|
| native | 1,000 | 47,836 ns | 46,533–52,656 ns | 47.8 |
| native | 10,000 | 474,723 ns | 340,603–477,542 ns | 47.5 |
| interpreter | 100 | ~212 ms | — | ~2.1 ms |

同一次 `make coro-sched-test` 还覆盖 epoll 默认与 `io_uring`（可用时）provider 下的
socket/timer 多任务等待、单线程协程 echo server、取消清理与 ASan/LSan 泄漏检查；
这些用例以功能正确性为主，不作为延迟基线。
