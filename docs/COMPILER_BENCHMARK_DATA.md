# 编译器基准数据模板与更新流程（compiler-benchmarks.json）

本文说明 `website/data/compiler-benchmarks.json` 的结构、口径、更新流程与已知未达项。
该文件是 README 性能要求/功能对比与官网站点 `#requirements` 区块的唯一数据入口；
README 中的表格、官网动态渲染与校验脚本都以它为准。

## 1. 数据文件与位置

- 数据文件：`website/data/compiler-benchmarks.json`
- 结构/一致性检查：`python3 scripts/check_compiler_benchmarks.py`
- README 说明：`README.md`、`README.zh-CN.md` 的
  “Performance requirements & capability comparison / 性能要求与功能对比” 小节
- 官网站点：`website/index.html` 的 `#requirements` 区块，由 `website/site.js`
  读取相对路径 `data/compiler-benchmarks.json` 后渲染
- 基准方法与原始结果：`docs/BENCHMARKS.md`、`tests/bench/baseline.json`

## 2. Schema（`schema_version: 1`）

顶层字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_version` | number | 模板版本，当前为 `1` |
| `updated_at` | string | 数据更新日期，`YYYY-MM-DD` |
| `source_note` | object | `{ "zh": "...", "en": "..." }`，数据来源、测量环境、口径与非普适保证 |
| `toolchains` | array | 10 个工具链的同一负载性能数据 |
| `requirements` | array | 性能要求/目标线，用于 README 门禁表与官网进度条 |
| `feature_matrix` | object | 6 种语言 × 9 项能力的编译器/工具链功能矩阵 |
| `limitations` | array | AnLang 已知缺口，双语渲染于“诚实视角”区 |
| `language_comparison_note` | object | `{ "zh": "...", "en": "..." }`，功能覆盖、生态与性能口径说明 |

### 2.1 `toolchains[]`

字段：`name`、`loc`、`compile_ms`、`startup_ms`、`run_ms`、`compute_ms`、
`cpu_pct`、`rss_kb`、`artifact_kb`、`is_anlang`。

- 顺序与 `README.md` / `README.zh-CN.md` 的跨语言性能表一致；只有 AnLang 行的
  `is_anlang` 为 `true`。
- 数值单位为：LOC 行数、毫秒、百分比、KB（产物大小与 RSS）、千字节产物按表中原值。
- 当前数据取自 README 发布的跨语言性能表（英文 README 注明为同一负载第二次实测，
  用于展示运行波动）。`tests/bench/baseline.json` 记录的是另一次门禁基线运行，
  绝对数值不同：例如 AnLang/clang `compile_ms` 170.527、`compute_ms` 4.736、
  `startup_ms` 0.414，C/clang `compute_ms` 4.329、`startup_ms` 0.375。
  两处不一致时，本站点 `#bench` 与 `#requirements` 沿用 README 性能表口径；
  回归门禁仍以 `tests/bench/baseline.json` 为准，更新数据时必须在
  `source_note` 中说明所采用的口径。

### 2.2 `requirements[]`

每条要求包含：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | string | 稳定标识，如 `runtime_vs_c` |
| `label_zh` / `label_en` | string | 双语标题 |
| `current` | number | 当前实测数值（比率或倍率，见 `unit`） |
| `target` | number | 目标线 |
| `unit` | string | 单位/基准（如 `× C`、`× faster than C++`） |
| `direction` | string | `lower` 表示越小越好，`higher` 表示越大越好 |
| `display_zh` / `display_en` | string | 面板上的完整实测说明 |
| `state` | string | `pass` / `partial` / `fail` |
| `over_target` | boolean | 是否达到目标线（当前 `pass` 为 `true`，`fail` 为 `false`） |
| `in_progress` | boolean | 是否有真实进行中的优化任务；没有则为 `false` |
| `note_zh` / `note_en` | string | 原因、限制与诚实说明 |

当前要求与目标口径：

| id | 当前实测 | 目标线 | 状态 |
|---|---|---|---|
| `runtime_vs_c` | AnLang compute 4.12 ms vs C/clang 3.27 ms = 1.26× C | ≤1.30× C（与 C 相差约 26% 以内） | `pass` / 过线 |
| `startup_vs_c` | 0.40 ms vs C/clang 0.43 ms = 0.93× C | ≤1.0× C | `pass` / 过线 |
| `binary_size_vs_c` | 16.0 KB vs C/clang 15.7 KB = 1.02× C（vs C++ 16.5 KB = 0.97×） | ≤1.10× C | `pass` / 过线 |
| `compile_vs_cpp` | 84.6 ms vs C++/clang++ 181.9 ms = 2.15× faster（vs Rust/rustc 271.3 ms = 3.21× faster） | ≥1.50× faster than C++ | `pass` / 过线 |
| `json_dom_34k_vs_yyjson` | 与 C yyjson 基本持平（约 1.00×；3 轮中位相对 C -0.1%～+6.3%） | ≤0.769×（领先 30% / ≤19.0 µs） | `fail` / 未达 |
| `json_5m_dom` | 约 0.31× C yyjson（领先 68.8%；3 轮 68.6%～69.4%） | ≤0.769×（领先 ≥30%） | `pass` / 过线 |

已知未达项：`json_dom_34k_vs_yyjson`。34 KB 高密度小 token 文档的耗时集中在逐
token 字符串/键扫描、父帧状态转移与 4×u32 节点写入；尝试过的扫描顺序、局部变量
收缩与状态打包变体未能同时降低指令数与实际耗时，因此保留稳定的迭代状态机实现并
如实报告差距，`in_progress` 为 `false`。该项必须保持 `state: "fail"`、
`over_target: false`，不得写成达标；若未来在真实基准中达到目标，应有新的
`docs/BENCHMARKS.md` 测量记录并同步更新本表、README 与站点。

诚实说明：编译速度项对 C++/Rust 达标，但 Go（26.7 ms）与 Python（10.6 ms）的
编译/启动开销仍明显更快，gcc/g++ 编译也快于 AnLang；这一事实必须同时保留在
`note_zh`/`note_en` 中。

官网进度条渲染口径：以 `max(current, target) * 1.15` 作为条形的可视上限，
当前值填充条宽，目标值绘制目标线刻度；`pass` 高亮绿色“过线 / Over target”
徽标，`fail` 使用红色“未达 / Unmet”徽标并配图标与文字，`partial` 使用琥珀色
“部分 / Partial”，不单靠颜色区分状态。

### 2.3 `feature_matrix`

`languages[]` 固定为 `AnLang`、`C`、`C++`、`Rust`、`Go`、`Python` 六列；
`rows[]` 每行包含 `id`、`label_zh`、`label_en` 与 `cells`。每个 `cells.<lang>`
包含：

- `value`：枚举 `yes` / `no` / `partial` / `third_party` / `mature` / `limited`
- `value_zh` / `value_en`：短标签（`是` / `否` / `部分` / `第三方` / `成熟` / `有限`）
- `note_zh` / `note_en`：该单元格的简短说明

当前 9 行：原生编译 / 无 GC、默认内存安全、类型 / effect / 所有权验证、
内置标准库协议覆盖（JSON/HTTP1-3/gRPC/anio）、调试器 / DAP、MCP / AI 工具链、
C FFI、跨平台、包管理 / 生态成熟度。内容以 README “与其他语言的差距（诚实视角）”
及现有文档为依据；AnLang 的覆盖/工具亮点如实标注，同时保留已知限制，不宣传不存在的
能力。功能覆盖与工具体验不等于生态成熟度或性能排名。

### 2.4 `limitations[]`

每项包含 `id`、`zh`、`en`，当前覆盖：主要验证平台 Linux x86_64、闭包仅部分实现（S1 Copy 捕获子集）、
不支持可变全局变量、模块上限 64 模块 / 32 导入 / 1024 导出、`i128`/`u128`
不支持、无包管理器、生态远小于主流语言、Agent-Native 语言原语仍在计划中。

## 3. 更新流程

1. 先更新权威测量记录：`docs/BENCHMARKS.md`，必要时通过 `make bench` 刷新
   `tests/bench/baseline.json`（不要随意改基线）；README 的性能表同步更新。
2. 只修改 `website/data/compiler-benchmarks.json` 的数据：更新 `updated_at`、
   `source_note` 与对应 `toolchains` / `requirements` / `feature_matrix` /
   `limitations` 字段。不要在两份 README 与站点中手改数字而不改 JSON。
3. 运行校验：

   ```sh
   python3 -m json.tool website/data/compiler-benchmarks.json >/dev/null
   python3 scripts/check_compiler_benchmarks.py
   ```

4. 同步 `README.md` 与 `README.zh-CN.md` 的“性能要求与功能对比 /
   Performance requirements & capability comparison”表，使其关键数字、目标线与
   状态和 JSON 一致；同步官网 `#requirements` 的文案/结构说明（数字由 JS 动态读取）。
5. 若修改了 `website/site.js`，运行 `node --check website/site.js`；用本地静态
   HTTP 服务确认 `website/index.html` 与 `website/data/compiler-benchmarks.json`
   可访问，并检查 `#requirements` 区块在中文/英文切换后的渲染。
6. 若改动涉及 `docs/` 或 MCP/技能等同步契约，按 AGENTS.md 运行
   `make sync-test`；不要用删除检查或放宽断言的方式通过。

## 4. 已知未解决项

- `json_dom_34k_vs_yyjson` 仍未达到 ≤0.769×（领先 30% / ≤19.0 µs）目标，原因与
  当前实现选择见 `docs/BENCHMARKS.md` 的纯 AnLang JSON DOM 对照小节及本文第 2.2 节。
- README 跨语言性能表与 `tests/bench/baseline.json` 是不同轮次实测，绝对耗时存在
  差异；本模板按 README/官网既有表口径维护并在 `source_note` 标明，后续若统一口径
  需同时更新 README、站点、JSON 与校验脚本。
- 标准库协议库的性能表不在本仓库本页范围内，见 AnLang 语言仓库/官网。
