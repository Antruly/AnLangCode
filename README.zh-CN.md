# AnLangCode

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

## 用法

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc emit-llvm file.anl out.ll
```

## 目录结构

- `src/` — sexpr/lexer、前端、导入展开、类型检查、验证器、解释器、LLVM 后端
- `include/anlangc/` — 编译器内部头文件
- `runtime/` — 安全 provider 运行时（FFI、网络、异步、协程、TLS、文件系统、时间等）
- `third_party/` — vendored yyjson 与 mbedTLS 精简子集（含 MIT/Apache-2.0 许可证）
- `tests/` — 编译器测试、smoke、provider conformance、属性/fuzz 检查
- `mcp/`、`.claude/skills/` — AI 工具集成
- `docs/` — 编译器实现文档（以及同步的标准库/AI 文档）
