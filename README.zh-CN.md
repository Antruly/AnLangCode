<div align="center">

<p>
  <img src="docs/assets/anlang-logo.svg" alt="AnLang" width="88">
</p>

[English](README.md) · **简体中文** · [官网](https://antruly.github.io/AnLangCode/) · [AnLang 语言官网](https://antruly.github.io/AnLang/) · [标准库](https://github.com/Antruly/AnLang/tree/main/lib/std)

# AnLangCode：AnLang 语言的编译器工具链

### 一个 `anlangc` 集成原生 LLVM 编译、静态安全验证、真正的调试器与 AI 工具链。

**为 AI 原生系统级语言提供接近 C 的性能、C++ 级的编译速度、Rust 级的安全检查与一流的 Agent 集成。**

[![MIT 许可证](https://img.shields.io/badge/license-MIT-f4c430?style=flat-square)](LICENSE)
[![官网](https://img.shields.io/badge/website-live-22d3ee?style=flat-square)](https://antruly.github.io/AnLangCode/)
[![CI](https://github.com/Antruly/AnLangCode/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Antruly/AnLangCode/actions/workflows/ci.yml)
[![编译器](https://img.shields.io/badge/compiler-C23%20%C2%B7%20C17%20fallback-2c3e50?style=flat-square)](#环境要求)
[![LLVM 后端](https://img.shields.io/badge/backend-LLVM%20via%20clang-5c4ee5?style=flat-square)](#anlangcode-如何工作)
[![VS Code 扩展](https://img.shields.io/badge/VS%20Code-0.1.6-007acc?style=flat-square)](editors/vscode)
[![状态](https://img.shields.io/badge/status-pre--1.0%20%C2%B7%20in%20development-orange?style=flat-square)](#当前状态)

[快速开始](#快速开始) · [AnLangCode 如何工作](#anlangcode-如何工作) · [能做什么](#anlangcode-能做什么) · [调试](#vs-code-调试) · [性能基准](#性能基准) · [性能要求](#性能要求与功能对比) · [当前状态](#当前状态) · [文档](#文档)

<code>make && ./build/anlangc build examples/hello/hello.anl -o hello && ./hello</code>

</div>

> [!IMPORTANT]
> AnLangCode 在 [Antruly/AnLangCode](https://github.com/Antruly/AnLangCode) 开发，
> 并通过 `anlang` submodule 使用 [Antruly/AnLang](https://github.com/Antruly/AnLang)
> 的标准库。仅凭仓库名相似或 README 雷同，并不能证明某个下载来源是官方渠道。

![AnLangCode 横幅](docs/assets/banner.png)

---

**AnLangCode** 是 [AnLang](https://github.com/Antruly/AnLang) 的编译器工具链：
S-表达式前端、Core IR（`anlir`）降级、静态所有权/effect 验证器、参考解释器、
经由 `clang` 的文本 LLVM IR 后端、安全运行时 provider、MCP 服务器、Agent 技能、
测试与基准。命令行工具为 **`anlangc`**。

AnLang 面向由 AI Agent 编写和维护的程序，同时不放弃系统级语言的关键性质：
语法小且统一、类型与副作用全部显式标注、内存安全静态检查、显式的 `unsafe`
边界保证与 C 库对接诚实可控。AnLangCode 是完整工具链：把 `.anl` 程序变成原生
二进制，完成检查、调试，并把同样的能力开放给编辑器与 Agent。

## 快速开始

### 环境要求

- Linux x86_64（已验证平台）、GNU Make 与 C 编译器（`clang` 或 `cc`；默认 C23，
  可用 `make CSTD=c17` 走 C17 回退）。
- 原生构建需要 `clang` 与 LLVM，`zlib` 头文件，测试与 MCP 服务器需要 Python 3。
- 调试器测试需要 `gdb`，VS Code 扩展 smoke 测试需要 Node.js。
- 运行时可选：OpenSSL（`libcrypto`/`libssl`），由 `crypto`/`tls` provider 动态加载。

### 构建并运行

```sh
git clone --recurse-submodules https://github.com/Antruly/AnLangCode.git
cd AnLangCode
make                     # 生成 build/anlangc
make test                # 24 组编译器/验证器/标准库测试
make sanitize            # ASan + UBSan
make provider-test       # provider 一致性 smoke 测试
make provider-conformance-test # async/net/OS provider 一致性、安全与性能门禁
make bench               # 跨语言基准与基线门禁
make collections-bench-test # 集合基准/属性 smoke 与 25% 回归门禁
```

标准库位于独立的 [AnLang](https://github.com/Antruly/AnLang) 仓库，检出到
`anlang/` 并链接为 `lib/std`。使用 `--recurse-submodules` 克隆，或在克隆后执行
`git submodule update --init`。`std.json` 是
[Antruly/anjson](https://github.com/Antruly/anjson) vendored 副本
（`anlang/lib/vendor/anjson/`，链接为 `lib/vendor`）之上的薄适配层。
`std.anio`、`std.anio_tcp`、`std.anio_udp`、`std.anio_pipe` 与
`std.anio_op_tcp` 是 [Antruly/anio](https://github.com/Antruly/anio) vendored 副本
（`anlang/lib/vendor/anio/`，由 `anlang/scripts/vendor_anio.sh` 同步）之上的薄适配层。
`std.http1`、`std.http2`、`std.http3` 与 `std.grpc` 同样是
[Antruly/anhttp1](https://github.com/Antruly/anhttp1)、
[Antruly/anhttp2](https://github.com/Antruly/anhttp2)、
[Antruly/anhttp3](https://github.com/Antruly/anhttp3) 和
[Antruly/angrpc](https://github.com/Antruly/angrpc) vendored 副本
（`anlang/lib/vendor/anhttp1/`、`anlang/lib/vendor/anhttp2/`、
`anlang/lib/vendor/anhttp3/`、`anlang/lib/vendor/angrpc/`）之上的薄适配层。

### Windows 分发

交叉编译 Windows 编译器/runtime 并生成可复现的分发 zip（需要带 zlib 与 winpthreads 的
MinGW-w64 `gcc`/`ar`）：

```sh
scripts/win_package.sh          # Makefile.win + dist/windows/anlangc-<version>-windows-x86_64.zip
scripts/win_package.sh verify --zip dist/windows/anlangc-0.2.0-windows-x86_64.zip
make win-packaging-test         # 清单/哈希/版本一致性/可复现性与脚本门禁
```

压缩包包含 `anlangc.exe`、`libanlangrt.a`、`lib/std` + `lib/vendor`、带许可证的
vendored mbedTLS 子集、`LICENSE`/`README`/第三方声明、示例、Windows 标准库测试套件以及
`install.cmd`/`uninstall.cmd`/`smoke.cmd`。包内 `manifest.json` 记录每个文件的尺寸与
SHA-256；外部 `.manifest.json` 与 `.zip.sha256` 绑定归档身份。不同输出目录与 `TMPDIR`
下构建字节一致，并校验 `include/anlangc/version.h`、`anlangc.exe --version`、`VERSION`、
manifest 与 zip 文件名之间的版本一致性。布局与 Windows 10 VM 证据见
[docs/WINDOWS.md](docs/WINDOWS.md)。

### 编译、运行、检查

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc build file.anl -o program --debug   # -O0 -g 带 DWARF，输出到 build/debug
anlangc build file.anl -o program --cpu native  # 目标 CPU 配置（baseline|x86-64-v2|x86-64-v3|native）
anlangc build file.anl -o program --force   # 忽略增量缓存强制重建
anlangc build --shared lib.anl -o libfoo.so # 生成 C ABI 动态库（无需 main）
anlangc build --shared lib.anl              # 默认输出当前目录的 lib<stem>.so
anlangc build --static lib.anl -o libfoo.anla # 生成 C ABI 静态库（打包 runtime，无需 main）
anlangc build --static lib.anl              # 默认输出当前目录的 lib<stem>.anla
anlangc build --anl-shared lib.anl -o libfoo.anl.so # 原生 ABI 动态库 + foo.anh 伴随头
anlangc emit-llvm file.anl out.ll
anlangc anh file.anl -o file.anh            # 生成模块接口
anlangc anh --check file.anh                # 校验接口文件
anlangc anlo lib.anl -o libfoo.anlo         # 生成原生 ABI 对象与 libfoo.anh 伴随头
anlangc anla create foo.anlo --anh foo.anh -o libfoo.anla  # 确定性原生 .anla 归档（含校验和）
anlangc anla list libfoo.anla --json        # 校验并列出归档成员
anlangc bindgen header.h --id example.lib --target x86_64-unknown-linux-gnu \
  --c-abi sysv-amd64-v1 --runtime-name libfoo.so --link-name foo -o lib.anlbind  # 受限 C 头文件 -> .anlbind
```

`anlangc build` 会在输出旁记录展开源码指纹 `<output>.anlcache`。若影响构建的
输入未变化，则跳过 clang 并打印 `anlangc: up to date (<output>)`；加 `--force`
强制重建。`--cpu` 目标配置与 `--shared`/`--static` 模式也计入缓存键。Debug 与 Release
构建应使用不同的输出路径以各自维护缓存。`--shared` 从 `(export c)` 函数生成
Linux ELF C ABI 动态库并链入 runtime 静态库，未给 `-o` 时在当前目录写出
`lib<stem>.so`；`--static` 生成打包了 `libanlangrt.a` 的
`lib<stem>.anla` 静态归档，C 程序可直接用
`cc app.c libfoo.anla -lz -ldl -lm -lpthread` 链接。导出限制与缓冲区所有权规则见
[docs/C_FFI.md](docs/C_FFI.md) 第 7 节；`--anl-shared` 生成携带 `.anlmeta`
与伴随 `.anh` 的 Linux ELF 原生 AnLang ABI 动态库 `.anl.so`，消费方导入
`.anh` 后经 `DT_NEEDED` 直接链接，并在编译期校验元数据、运行时由加载器校验
ABI 守卫符号；`.anl.so` 通过 `DT_NEEDED` 依赖可复现的 `libanlangrt.so.1`
共享运行时（`make runtime-shared`），并支持显式类型化
`lib.open`/`lib.symbol`/`lib.close` 加载/卸载生命周期，详见
[docs/DUAL_ABI.md](docs/DUAL_ABI.md)。

## AnLangCode 如何工作

![AnLangCode 架构](docs/assets/architecture.png)

1. **解析** 规范的 `.anl` S-表达式源码为统一的文本 AST。
2. **展开 import** 并保留 token 级来源映射，使诊断和调试行号表跨模块指向原始
   文件与行号。
3. **降级到 Core IR**（`anlir`），解释器与原生后端共享的类型化中间表示。
4. **检查与验证** 类型、所有权与移动、借用/region、effect、`unsafe` 边界与
   FFI 声明。
5. **执行**：参考解释器（`run`）或 **输出文本 LLVM IR** 并调用 `clang` 生成
   原生二进制（`build`）。
6. **同一套能力** 通过 VS Code 扩展开放给编辑器，通过 MCP 服务器与技能开放给
   Agent。

## AnLangCode 能做什么

### 编译器与安全

- 规范 S-表达式语法，类型、effect、所有权与 `unsafe` 全部显式；每种构造只有
  一种直白写法。
- 执行前完成静态所有权、借用/region 与 effect 验证。
- 参考解释器与原生 LLVM 后端由一致性测试套件保证行为一致。
- 对 C 库的安全封装（`zlib`、OpenSSL/mbedTLS 加密、JSON、正则、网络、异步、
  协程、文件系统等），底层 provider 可通过环境变量或 `.anlang/backends.conf` 替换。
- 增量构建缓存（`.anlcache`，输入与工具链身份的 SHA-256）与 `.anh` 模块接口，
  在构建时检测 import 接口不一致。
- 结构化诊断（`check --json`）：精确行列、错误码、消息与可读 `reason`。

### VS Code 调试

Debug 构建（`--debug`，`-O0 -g`）生成 DWARF 行号表与参数/局部变量调试信息；
Release 构建（`-O2`）刻意不包含调试信息，插件会明确拒绝调试：

![VS Code 调试](docs/assets/debug-ide.png)

- 行断点/函数断点绑定到 `.anl` 原始源码，包括通过 `import` 引入的多文件。
- Variables / Locals / Watch / Evaluate、Call Stack、next/step in/step out/continue。
- 内存查看（`readMemory` 与 `anlang/readMemory`）。
- 独立的 gdb/MI Debug Adapter（`editors/vscode/dap.js`），不依赖编辑器调试库，
  由 `editors/vscode/test/dap_smoke.js` 覆盖测试。

完整调试指南见 [docs/DEBUGGING.md](docs/DEBUGGING.md)。

### AI 工具链

- **MCP 服务器**（`mcp/anlang_mcp.py`，stdio）：检查、格式化、运行、构建、
  查看 Core IR 与标准库元数据、查询工作区状态。
- **Agent 技能**：`.claude/skills/anlang/`（编写与优化 `.anl`）与
  `.claude/skills/anlang-dev/`（修改编译器与工具链）。
- **同步门禁**（`make sync-test`）保证 MCP 工具/资源、技能、文档、Makefile
  目标与标准库模块清单保持一致。

详见 [docs/AI_TOOLING.md](docs/AI_TOOLING.md)。

### 仓库结构

- `src/` — 词法/S-表达式、前端、import 展开、检查器、验证器、求值器、LLVM 后端
- `include/anlangc/` — 编译器内部头文件
- `runtime/` — 安全 provider 运行时（FFI、网络、异步、协程、TLS、FS、时间、文件辅助）
- `third_party/` — 内置 mbedTLS 加密子集（含许可证，见
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）
- `tests/` — 编译器测试、smoke 测试、provider 一致性、property/fuzz 检查与基准
- `editors/vscode/` — VS Code 扩展、Debug Adapter、主题、代码片段与 smoke 测试
- `mcp/`、`.claude/skills/` — AI 工具集成
- `docs/` — 编译器实现文档与同步的标准库/AI 文档

## 性能基准

`make bench` 用同一份覆盖主要特性的负载（`tests/bench/all.anl`）对比 C、C++、
Rust、Go、Python、C#、Java，所有实现输出一致。Intel Core i7-14700K，Linux x86_64
实测（数据来源：`docs/BENCHMARKS.md` 与 `tests/bench/baseline.json`）：

![性能基准](docs/assets/benchmark.png)

| 工具链 | LOC | 编译 ms | 启动 ms | 运行 ms | 计算 ms | CPU% | RSS KB | 产物 KB |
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

结论：AnLang 原生运行时间与 C 相差约 26% 以内，二进制大小接近 C/C++（16 KB），
启动时间接近 C，编译速度快于 C++/Rust/C#/Java。Go/Python 编译仍更快；
Go/Python/Java/C# 生态与运行时更成熟。

### JSON 校验基准（34 KB × 100）

| 工具链 | 运行 ms | 工作内容 |
|---|---:|---|
| AnLang | 2.98 | 仅严格校验 |
| C++ / g++ 手写校验器 | 3.81 | 校验 |
| C / gcc 手写校验器 | 4.51 | 校验 |
| Rust 手写校验器 | 5.34 | 校验 |
| C / clang 手写校验器 | 5.63 | 校验 |
| Go encoding/json.Valid | 6.20 | 校验 |
| nlohmann/json | 27.67 | DOM 解析 |
| Python json.loads | 32.14 | DOM 解析 |
| jsoncpp | 49.97 | DOM 解析 |

说明：AnLang/C/Rust/Go 只做语法校验；jsoncpp/nlohmann/Python 构建 DOM。

`std.json` 现已默认使用纯 AnLang SIMD DOM 与校验器；早期内置的 yyjson C 后端在完成
语义对齐与基准验收后已移除（`tests/json_native_parity.py` 比较原生二进制与参考解释器；
历史对照数据见 `docs/BENCHMARKS.md`）。

### 性能要求与功能对比

数据入口为 [`website/data/compiler-benchmarks.json`](website/data/compiler-benchmarks.json)（唯一数据源），字段与更新流程见
[`docs/COMPILER_BENCHMARK_DATA.md`](docs/COMPILER_BENCHMARK_DATA.md)，官网对应区块见[性能要求](https://antruly.github.io/AnLangCode/#requirements)。
性能数字沿用上述 README 跨语言性能表（英文 README 注明为同一负载第二次实测，用于展示波动）与
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)；`tests/bench/baseline.json` 是另一次门禁基线运行，
绝对耗时不同，回归门禁仍以基线文件为准。

**性能要求（门禁）**

| 要求 | 当前实测 | 目标线 | 状态 |
|---|---|---|---|
| 原生运行时间（compute） | AnLang 4.12 ms vs C/clang 3.27 ms = 1.26× C | ≤1.30× C | 过线 |
| 启动时间 | 0.40 ms vs C/clang 0.43 ms = 0.93× C | ≤1.0× C | 过线 |
| 原生二进制大小 | 16.0 KB vs C/clang 15.7 KB = 1.02× C（vs C++ 16.5 KB = 0.97×） | ≤1.10× C | 过线 |
| 编译速度 | 84.6 ms vs C++/clang++ 181.9 ms = 2.15× faster（vs Rust/rustc 271.3 ms = 3.21× faster） | ≥1.50× faster than C++ | 过线 |
| 34 KB JSON DOM 解析（vs C yyjson） | 基本持平（约 1.00×；3 轮中位相对 C -0.1%～+6.3%） | ≤0.769×（领先 30% / ≤19.0 µs） | 未达 |
| 5 MB JSON DOM 解析（vs C yyjson） | 约 0.31× C（领先 68.8%；3 轮 68.6%～69.4%） | ≤0.769×（领先 ≥30%） | 过线 |

- **诚实说明**：编译速度虽对 C++/Rust 达标，但 Go（26.7 ms）与 Python（10.6 ms）编译/启动开销仍更快，
  gcc/g++ 编译也快于 AnLang。34 KB JSON DOM 解析未达目标：耗时集中在逐 token 字符串/键扫描、
  父帧状态转移与 4×u32 节点写入；目前保留稳定的迭代状态机实现并如实报告差距，没有进行中的优化任务。
  5 MB DOM 解析按同一领先 ≥30% 口径达标。

**能力对比（功能覆盖 ≠ 生态成熟度）**

| 能力 | AnLang | C | C++ | Rust | Go | Python |
|---|---|---|---|---|---|---|
| 原生编译 / 无 GC | 是 | 是 | 是 | 是 | 部分 | 否 |
| 默认内存安全 | 是 | 否 | 部分 | 是 | 是 | 是 |
| 类型 / effect / 所有权验证 | 是 | 部分 | 部分 | 部分 | 部分 | 否 |
| 内置标准库协议覆盖（JSON/HTTP1-3/gRPC/anio） | 是 | 否 | 否 | 否 | 部分 | 部分 |
| 调试器 / DAP | 是 | 第三方 | 第三方 | 第三方 | 第三方 | 部分 |
| MCP / AI 工具链 | 是 | 第三方 | 第三方 | 第三方 | 第三方 | 第三方 |
| C FFI | 是 | 是 | 是 | 是 | 部分 | 是 |
| 跨平台 | 部分 | 是 | 是 | 是 | 是 | 是 |
| 包管理 / 生态成熟度 | 有限 | 成熟 | 成熟 | 成熟 | 成熟 | 成熟 |

功能覆盖与工具体验不等于生态成熟度或性能排名；性能数字是本机同一负载测量，不是跨机器普适保证。
标准库协议库的性能数据见 [AnLang 语言官网](https://antruly.github.io/AnLang/)，本页不重复列出。
完整单元格中英文说明见 [`docs/COMPILER_BENCHMARK_DATA.md`](docs/COMPILER_BENCHMARK_DATA.md) 与
[`website/data/compiler-benchmarks.json`](website/data/compiler-benchmarks.json)。

**AnLang 已知缺口**：主要验证平台为 Linux x86_64（Windows 有交叉编译分发路径，macOS/BSD 等尚未充分验证）；
闭包仅部分实现（S1 安全 Copy 捕获、S2 `(move ...)` 拥有捕获/可变捕获槽与逆序 drop；borrow/unsafe/区域/泛型/互操作形态与公开 `.anh` 闭包类型尚未实现，见 [`docs/CLOSURES.md`](docs/CLOSURES.md)）；不支持可变全局变量；导入展开无固定模块/导入/导出符号上限（表按需动态增长，`make import-limits-test` 覆盖低栈展开）；`i128`/`u128` 不支持（`E_UNSUPPORTED`）；无包管理；
生态远小于 C/C++/Rust/Go/Python。Agent-Native 语言原语仍在计划中
（[Antruly/AnLang Issue #18](https://github.com/Antruly/AnLang/issues/18)）。

### 与其他语言的差距（诚实视角）

- **vs C/C++**：运行时与二进制相当；缺少成熟工具链、ABI/生态、模板/STL 与多平台打包。
- **vs Rust**：编译快得多、二进制更小；缺少完整泛型/trait/闭包/宏、Cargo/crates 生态与成熟并发。
- **vs Go**：计算更快、二进制与启动更小；Go 编译更快，goroutine/GC、标准库与工具链更成熟。
- **vs Python**：计算快约 100× 且无解释器启动开销；生态、REPL、动态工具与包仓库差距仍然很大。
- **vs Java/C#**：启动/内存/原生二进制优势明显；生态、IDE、GC/运行时库与并发模型成熟。
- **AnLang 尚缺的核心**：Agent-Native 语言原语（类型化工具/能力、权限策略、记忆、
  协作、确定性重放、模型 provider 抽象）仍计划中，见
  [Antruly/AnLang Issue #18](https://github.com/Antruly/AnLang/issues/18)。

## 当前状态

Pre-1.0，活跃开发中。编译器、验证器、解释器、原生 LLVM 后端、运行时 provider、
标准库同步与 VS Code 调试器已可用并有测试覆盖；当前验证平台为 Linux x86_64，
标准库仍在持续补齐。进度见
[issues](https://github.com/Antruly/AnLangCode/issues) 与
[标准库设计文档](https://github.com/Antruly/AnLang/tree/main/docs)。

全量测试当前在 Linux 上通过（编译器、验证器、解释器、原生 LLVM 后端、标准库与
provider 一致性）：

```text
make test                -> 24 groups passed
make sanitize            -> passed (ASan/UBSan)
make CSTD=c17 test       -> passed
make mcp-test            -> mcp smoke ok
make sync-test           -> sync check ok: 18 MCP tools, 7 resources, 70 stdlib modules
make provider-test       -> provider conformance ok
make provider-conformance-test -> provider conformance smoke ok（见 docs/CONFORMANCE.md）
make debug-test          -> DWARF line/import/local, incremental cache and .anh checks passed
make stdlib-evidence-test -> stdlib evidence smoke ok（70 个模块；证据见 docs/evidence/STDLIB_EVIDENCE.md）
```

其余 smoke/安全/provider 目标（全部通过）：`stdlib-evidence-test`、`mem-test`、`io-test`、`backend-test`、
`consistency-test`、`llvm-own-region-test`、`region-parity-test`、`anhi-test`、`fuzz-test`、`fuzz-gate-test`、`visibility-test`、`import-limits-test`、`diag-test`、
`vec-test`、`strbuf-test`、`strbuf-hex-test`、`strbuf-slice-test`、`mstr-test`、
`mstr-fuzz-test`、`mstr-view-test`、`mstr-reclaim-test`、`strvec-test`、`set-test`、`map-test`、`hash-test`、`for-test`、
`safety-test`、`deps-test`、`property-test`、`random-test`、`json-test`、
`json-query-test`、`json-stream-test`、`json-patch-test`、`std-http1-test`、`std-http2-test`、`std-http3-test`、`std-grpc-test`、`std-protocols-test`、`std-protocols2-test`、`anio-adapter-test`、`anio-revendor-test`、`time-test`、`codec-test`、`process-test`、`process-time-test`、`process-signals-test`、`process-signal-watch-test`、`fs-result-test`、
`fs-list-test`、`fs-stat-test`、`fs-walk-test`、`fs-link-test`、`fs-adv-test`、`fs-async-test`、`fs-locking-test`、`utf8-test`、`utf8-stream-test`、`unicode-case-test`、`unicode-grapheme-test`、`unicode-wordbreak-test`、
`regex-test`、`zlib-test`、`crypto-test`、`crypto-safe-test`、`crypto-sign-test`、`aead-test`、`tls-test`、`provider-conformance-test`、
`tls-server-test`、`tls-next-test`、`tls-handshake-test`、`tls-server-suite-test`、`net-test`、`net-resolve-test`、`net-udp-test`、
`net-udp-server-test`、`net-unix-test`、`async-test`、`async-timer-test`、`async-provider-test`、`async-anio-test`、`coro-test`、
`coro-yield-test`、`coro-sched-test`、`math-f64-test`、`parse-f64-test`、`hash-crc-test`、
`backends-test`、`simd-test`、`simd32-test`、`simd-prims2-test`、`bytes-prims3-test`、`bytes-prims4-test`、`unchecked-prims5-test`、`prims6-test`、`c-abi-test`、`ffi-test`、`thread-arena-test`、`string-thread-test`、`bytes-raw-test`、`incremental-hash-test`。

## VS Code 扩展

语言支持扩展位于 `editors/vscode/`：

- `.anl`/`.anh` 与 `.anlir` 语法高亮
- 注释/括号配置，模块/函数/协程代码片段
- 通过 `anlangc fmt` 一键格式化（Format Document / `AnLang: Format Document`）
- 打开/修改/保存及编译失败后的诊断：Problems 面板/红色波浪线，精确行列、错误码、
  消息与可读 `reason`，以及 `AnLang: Check Document`
- 编译集成：`AnLang: New Project`、`Build Project`（Release `-O2` / Debug `-O0 -g`）、
  `Build Current File`、`Run Current File`、`Build and Run (Native)`、
  `Build and Debug (No Optimization)`（gdb）、`Generate Module Interface (.anh)`、
  任务提供器（`type: anlang`）、状态栏 Build/Run 按钮
- 调试集成：F5 调试、行/函数断点、Variables、Watch/Evaluate、Call Stack、
  单步控制、内存面板，以及批量断点命令（全部删除/停用/启用）
- 编辑器/资源管理器集成：标题栏 Build/Run/Debug/Format/Settings 按钮、
  Open File Location（`revealFileInOS`）、Copy Path / Copy Relative Path、
  Go to Definition（`F12`）跳转 import/函数/类型、Outline 符号、
  包含/库目录设置（`ANLANG_INCLUDE_PATH`）、界面语言切换（`en`/`zh-CN`）、设置按钮
- AnLang Dark 主题 + 强制墨绿色斜体注释装饰（`#6A9955`，不切主题也生效）
- AnLang Project 活动栏树视图：读取 `anlang.toml`，扫描项目文件/源码/接口/IR/
  对象/库/包/可执行文件并显示不同图标与描述，解析 `(import ...)` 传递依赖与
  缺失 import，支持一键 Build Project

```sh
# 从源码打包并安装 VSIX
python3 scripts/package_vsix.py
code --install-extension editors/vscode/anlang-0.1.6.vsix

# 或以源码方式在 Extension Development Host 运行
code --extensionDevelopmentPath=editors/vscode
```

## 文档

- [docs/COMPILER.md](docs/COMPILER.md) — 编译器管线与内部实现
- [docs/DEBUGGING.md](docs/DEBUGGING.md) — Debug 构建、DWARF、gdb 与 VS Code 调试器
- [docs/LLVM_BACKEND.md](docs/LLVM_BACKEND.md) — 后端降级与 ABI
- [docs/CORE_IR.md](docs/CORE_IR.md)、[docs/CORE_TEXT.md](docs/CORE_TEXT.md) — Core IR
- [docs/VALIDATOR.md](docs/VALIDATOR.md)、[docs/VALIDATION_TESTS.md](docs/VALIDATION_TESTS.md) — 静态检查
- [docs/MEMORY.md](docs/MEMORY.md) — 所有权、借用与运行时模型
- [docs/C_FFI.md](docs/C_FFI.md) — C 库互操作
- [docs/BACKENDS.md](docs/BACKENDS.md)、[docs/STDLIB.md](docs/STDLIB.md)、
  [docs/STDLIB_DESIGN.md](docs/STDLIB_DESIGN.md) — provider 与标准库
- [docs/BENCHMARKS.md](docs/BENCHMARKS.md) — 基准方法与结果
- [docs/AI_TOOLING.md](docs/AI_TOOLING.md) — MCP 服务器、Agent 技能与同步检查
- [docs/TARGET_ABI.md](docs/TARGET_ABI.md)、[docs/ANLBIND_FORMAT.md](docs/ANLBIND_FORMAT.md)、
  [docs/ANLDEP_FORMAT.md](docs/ANLDEP_FORMAT.md) — ABI 与二进制格式
- [docs/WINDOWS.md](docs/WINDOWS.md) — Windows 构建与运行时状态矩阵
- [AnLang 语言文档](https://github.com/Antruly/AnLang#语言文档) — 源码格式、命名、
  内存与标准库设计

## 参与贡献

欢迎贡献 —— 阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 了解范围、开发环境、
Conventional Commits、验证要求与人工负责人 readiness 模型；
[GOVERNANCE.md](GOVERNANCE.md) 说明决策流程。安全问题请按 [SECURITY.md](SECURITY.md)
私下报告，不要开公开 issue。

## 许可证

[MIT](LICENSE) © 2026 Antruly。内置第三方组件保留各自许可证，见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
