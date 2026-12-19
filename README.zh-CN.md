# AnLangCode

![AnLangCode 横幅](docs/assets/banner.png)

**AnLangCode** 是 [AnLang](https://github.com/Antruly/AnLang) 的编译器工具链：
前端、Core IR（`anlir`）降级、静态所有权/effect 验证器、参考解释器、LLVM 后端、FFI、
MCP 服务器、测试与基准。

[English](README.md)

命令行工具为 **`anlangc`**。

## 构建

依赖：支持 C23 的编译器（兼容 C17 子集）、GNU Make、用于原生构建的 `clang`，
以及 provider 适配器使用的系统运行库（zlib、POSIX、OpenSSL 运行库用于 crypto/TLS dlopen）。

```sh
make                 # 生成 build/anlangc
make test            # 24 组编译器/验证器/标准库测试
make sanitize        # ASan/UBSan 测试
make provider-test   # 全 provider 一致性 smoke 测试
make bench           # 通用基准
```

标准库位于独立的 [AnLang](https://github.com/Antruly/AnLang) 仓库。用 submodule 克隆：

```sh
git clone --recurse-submodules https://github.com/Antruly/AnLangCode.git
cd AnLangCode
make
```

## 项目图示

![AnLangCode 架构](docs/assets/architecture.png)

**VS Code 调试** —— Debug 构建（`-O0 -g`）带 DWARF 行号/变量调试信息，Release 构建（`-O2`）明确不可调试：

![VS Code 调试](docs/assets/debug-ide.png)

**跨语言性能基准**（Intel Core i7-14700K，Linux x86_64；数据来源：`docs/BENCHMARKS.md` / `tests/bench/baseline.json`）：

![性能基准](docs/assets/benchmark.png)

## 用法

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc emit-llvm file.anl out.ll
```

## 全量测试覆盖

当前仓库在 Linux 上全部测试目标通过（编译器、验证器、解释器、LLVM 原生后端、标准库与 provider 一致性）：

```text
make test                -> 24 groups passed
make sanitize            -> passed（ASan/UBSan）
make CSTD=c17 test       -> passed
make mcp-test            -> mcp smoke ok
make sync-test           -> sync ok（18 MCP tools, 7 resources, 31 stdlib modules）
make provider-test       -> provider conformance ok
```

额外 smoke/安全/provider 目标（全部通过）：`mem-test`、`io-test`、`backend-test`、`consistency-test`、
`uvi-test`、`fuzz-test`、`visibility-test`、`diag-test`、`vec-test`、`strbuf-test`、`set-test`、
`map-test`、`hash-test`、`for-test`、`safety-test`、`deps-test`、`property-test`、`random-test`、
`json-test`、`json-query-test`、`time-test`、`codec-test`、`process-test`、`fs-result-test`、
`fs-list-test`、`fs-stat-test`、`fs-walk-test`、`fs-link-test`、`utf8-test`、`regex-test`、
`zlib-test`、`crypto-test`、`aead-test`、`tls-test`、`tls-server-test`、`net-test`、
`net-resolve-test`、`net-udp-test`、`net-udp-server-test`、`async-test`、`async-timer-test`、
`coro-test`、`coro-yield-test`、`math-f64-test`、`parse-f64-test`、`hash-crc-test`、`backends-test`。

## 跨语言编译 + 运行基准

`make bench` 使用同一套功能覆盖程序（`tests/bench/all.anl`）与 C/C++/Rust/Go/Python/C#/Java 对比，
所有实现输出一致：

| Toolchain | LOC | Compile ms | Startup ms | Run ms | Compute ms | CPU% | RSS KB | Bin KB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| AnLang / clang | 86 | 84.6 | 0.40 | 4.52 | 4.12 | 98.4% | 2592 | 16.0 |
| C / clang | 69 | 51.4 | 0.43 | 3.69 | 3.27 | 98.6% | 1764 | 15.7 |
| C / gcc | 69 | 52.5 | 0.39 | 3.66 | 3.27 | 98.0% | 1700 | 15.7 |
| C++ / clang++ | 63 | 181.9 | 0.86 | 6.03 | 5.17 | 97.8% | 3980 | 16.5 |
| C++ / g++ | 63 | 167.6 | 0.59 | 4.14 | 3.55 | 97.6% | 4380 | 16.5 |
| Rust / rustc | 50 | 271.3 | 0.56 | 8.46 | 7.91 | 97.7% | 2196 | 9860.7 |
| Go / go | 75 | 26.7 | 1.04 | 13.17 | 12.13 | 100% | 2880 | 2324.4 |
| Python / python3 | 49 | 10.6 | 8.33 | 448.6 | 440.3 | 100% | 9848 | 1.1 |
| C# / mono | 45 | 240.3 | 15.3 | 89.5 | 74.1 | 99.8% | 18056 | 5.5 |
| Java / javac | 43 | 251.0 | 14.4 | 47.7 | 33.3 | 191% | 48532 | 1.7 |

结论：AnLang 原生运行性能接近 C（约慢 26%），二进制大小接近 C/C++（16KB），启动时间接近 C；
编译速度慢于 C/Go/Python，但快于 C++/Rust/C#/Java。Go/Python/Java/C# 仍有更成熟的生态/运行时/库。

## JSON 校验基准（34KB × 100）

| Toolchain | Run ms | 工作内容 |
|---|---:|---|
| yyjson | 2.24 | 构建 DOM |
| AnLang | 2.98 | 仅严格校验 |
| C++ / g++ 手写校验 | 3.81 | 校验 |
| C / gcc 手写校验 | 4.51 | 校验 |
| Rust 手写校验 | 5.34 | 校验 |
| C / clang 手写校验 | 5.63 | 校验 |
| Go encoding/json.Valid | 6.20 | 校验 |
| nlohmann/json | 27.67 | 构建 DOM |
| Python json.loads | 32.14 | 构建 DOM |
| jsoncpp | 49.97 | 构建 DOM |

注意：AnLang/C/Rust/Go 为仅校验，yyjson/jsoncpp/nlohmann/Python 会构造完整 DOM。

## 与其他语言的差距

- **vs C/C++**：运行/二进制接近，但缺少成熟工具链、ABI/生态、模板/STL 与多平台打包。
- **vs Rust**：编译更快、二进制更小，但缺泛型/trait/闭包/宏、Cargo/crates 生态与成熟并发。
- **vs Go**：计算更快、二进制/启动更小，但 Go 编译更快，且有 goroutine/GC/庞大 stdlib 与工具链。
- **vs Python**：计算约快 100 倍、无解释器启动开销，但生态、REPL、动态工具链与包注册表差距很大。
- **vs Java/C#**：启动、内存、原生二进制与计算都更快，但生态/运行时/IDE/并发模型成熟度差距很大。
- **AnLang 专属核心缺口**：Agent-Native 语言原语（typed tool/capability、permission policy、memory、collaboration、deterministic replay、model provider）仍在 `Antruly/AnLang` Issue #18 规划中。

## VS Code 插件

语言支持插件位于 `editors/vscode/`：

- `.anl`/`.anh` 与 `.anlir` 语法高亮
- 注释/括号配置、模块/函数/协程 snippets
- 通过 `anlangc fmt` 一键格式化（Format Document / `AnLang: Format Document`）
- 打开/修改/保存及编译/任务失败后自动运行检查，把错误/警告映射到 Problems 面板与编辑器红色波浪线，包含精确行列、错误码、错误信息及可读 `reason`（如缺 `(`、多余 `)`、类型/effect/所有权/越界/导入原因），并提供 `AnLang: Check Document` 手动检查
- 直接集成编译器：`AnLang: New Project`、`Build Project`（Release `-O2` / Debug `-O0 -g`）、`Build Current File`、`Run Current File`、`Build and Run (Native)`、`Build and Debug（不优化，优先 gdb）`、Task Provider（`type: anlang`）、状态栏 Build/Run 按钮
- 编辑器/资源管理器集成：编辑区标题栏 Build/Run/Debug/Format/设置按钮、Open File Location、复制路径/相对路径、定义跳转（F12，import 路径与函数/类型）、Outline 符号、include/library 目录设置（`ANLANG_INCLUDE_PATH`）、中英文界面切换、设置齿轮按钮
- AnLang Dark 主题 + 强制暗绿色斜体注释装饰（`#6A9955`，不切换主题也生效）
- AnLang Project 侧边栏：读取 `anlang.toml`，按类型以不同图标/颜色/描述区分项目文件（manifest/lock/.anl/.anh/.anlir/.anlo/.anla/.anl.so/.anlpkg/可执行文件/文档/配置），解析 `(import ...)` 传递依赖与缺失导入，支持一键 Build Project

```sh
code --extensionDevelopmentPath=editors/vscode
```

## 目录结构

- `src/` — sexpr/lexer、前端、导入展开、类型检查、验证器、解释器、LLVM 后端
- `include/anlangc/` — 编译器内部头文件
- `runtime/` — 安全 provider 运行时（FFI、网络、异步、协程、TLS、文件系统、时间等）
- `third_party/` — vendored yyjson 与 mbedTLS 精简子集（含 MIT/Apache-2.0 许可证）
- `tests/` — 编译器测试、smoke、provider conformance、属性/fuzz 检查
- `mcp/`、`.claude/skills/` — AI 工具集成
- `docs/` — 编译器实现文档（以及同步的标准库/AI 文档）
