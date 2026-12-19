# AnLangCode

**AnLangCode** is the compiler toolchain for [AnLang](https://github.com/Antruly/AnLang):
frontend, Core IR (`anlir`) lowering, static ownership/effect validator, reference interpreter,
LLVM backend, FFI, MCP server, tests and benchmarks.

[中文文档](README.zh-CN.md)

The CLI binary is **`anlangc`**.

## Build

Requirements: C23 compiler (C17 subset supported), GNU Make, `clang` for native builds and the
runtime libraries used by provider adapters (zlib, POSIX, OpenSSL runtime for crypto/TLS via dlopen).

```sh
make                 # builds build/anlangc
make test            # 24 compiler/validator/stdlib test groups
make sanitize        # ASan/UBSan test run
make provider-test   # all provider conformance smoke tests
make bench           # general benchmarks
```

The standard library lives in the separate [AnLang](https://github.com/Antruly/AnLang) repository.
Clone with submodules so `lib/std` is available:

```sh
git clone --recurse-submodules https://github.com/Antruly/AnLangCode.git
cd AnLangCode
make
```

## Usage

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc emit-llvm file.anl out.ll
```

## Repository layout

- `src/` — lexer/sexpr, frontend, import expander, checker, validator, evaluator, LLVM backend
- `include/anlangc/` — internal compiler headers
- `runtime/` — safe provider runtimes (FFI/network/async/coro/TLS/FS/time/file helpers)
- `third_party/` — vendored yyjson and mbedTLS crypto subset (MIT/Apache-2.0 licenses included)
- `tests/` — compiler tests, smoke tests, provider conformance, property/fuzz checks
- `mcp/`, `.claude/skills/` — AI tooling integration
- `docs/` — compiler implementation docs (and synced stdlib/AI docs)
