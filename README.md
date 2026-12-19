# AnLangCode

![AnLangCode banner](docs/assets/banner.png)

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

## Overview

![AnLangCode architecture](docs/assets/architecture.png)

**VS Code debugging** — debug builds (`-O0 -g`) carry DWARF line/variable tables; release builds (`-O2`) are intentionally not debuggable:

![VS Code debugging](docs/assets/debug-ide.png)

**Cross-language benchmark** (Intel Core i7-14700K, Linux x86_64; data: `docs/BENCHMARKS.md` / `tests/bench/baseline.json`):

![Benchmark](docs/assets/benchmark.png)

## Usage

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc build file.anl -o program --force
anlangc emit-llvm file.anl out.ll
```

`anlangc build` records an expanded-source fingerprint next to the output in
`<output>.anlcache`. When nothing that affects the build changed, it skips clang
and prints `anlangc: up to date (<output>)`; pass `--force` to rebuild
unconditionally. Debug and release builds should use separate output paths so
each has its own cache file.

## Full test coverage

All test targets in the repository pass on Linux (compiler, validator, interpreter, native LLVM backend,
stdlib and provider conformance):

```text
make test                -> 24 groups passed
make sanitize            -> passed (ASan/UBSan)
make CSTD=c17 test       -> passed
make mcp-test            -> mcp smoke ok
make sync-test           -> sync ok (18 MCP tools, 7 resources, 31 stdlib modules)
make provider-test       -> provider conformance ok
```

Additional smoke/security/provider targets (all passing): `mem-test`, `io-test`, `backend-test`,
`consistency-test`, `uvi-test`, `fuzz-test`, `visibility-test`, `diag-test`, `vec-test`,
`strbuf-test`, `set-test`, `map-test`, `hash-test`, `for-test`, `safety-test`, `deps-test`,
`property-test`, `random-test`, `json-test`, `json-query-test`, `time-test`, `codec-test`,
`process-test`, `fs-result-test`, `fs-list-test`, `fs-stat-test`, `fs-walk-test`, `fs-link-test`,
`utf8-test`, `regex-test`, `zlib-test`, `crypto-test`, `aead-test`, `tls-test`, `tls-server-test`,
`net-test`, `net-resolve-test`, `net-udp-test`, `net-udp-server-test`, `async-test`,
`async-timer-test`, `coro-test`, `coro-yield-test`, `math-f64-test`, `parse-f64-test`,
`hash-crc-test`, `backends-test`.

## Cross-language benchmark (compile + run)

`make bench` runs the same feature-covering workload (`tests/bench/all.anl`) against C/C++/Rust/Go/Python/C#/Java;
all implementations produce the expected output.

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

Key takeaway: AnLang native runtime is within ~26% of C, binary size is close to C/C++ (16KB),
startup is close to C, while compile time is faster than C++/Rust/C#/Java. Go/Python still compile
faster; Go/Python/Java/C# have much larger ecosystems and runtimes.

## JSON validation benchmark (34KB × 100)

| Toolchain | Run ms | Work |
|---|---:|---|
| yyjson | 2.24 | DOM parse |
| AnLang | 2.98 | strict validation only |
| C++ / g++ hand validator | 3.81 | validation |
| C / gcc hand validator | 4.51 | validation |
| Rust hand validator | 5.34 | validation |
| C / clang hand validator | 5.63 | validation |
| Go encoding/json.Valid | 6.20 | validation |
| nlohmann/json | 27.67 | DOM parse |
| Python json.loads | 32.14 | DOM parse |
| jsoncpp | 49.97 | DOM parse |

Caveat: AnLang/C/Rust/Go rows validate syntax only; yyjson/jsoncpp/nlohmann/Python construct a DOM.

## Gaps vs other languages (honest view)

- **vs C/C++**: comparable runtime/binary; missing mature toolchains, ABI/ecosystem, templates/STL, and multi-platform packaging.
- **vs Rust**: much faster compile and smaller binaries, but missing full generics/traits/closures/macros, Cargo/crates ecosystem, and mature concurrency.
- **vs Go**: faster compute and much smaller binary/startup, but Go has much faster compilation, goroutines/GC, huge stdlib and tooling.
- **vs Python**: ~100x faster compute and no interpreter startup, but nowhere near Python's ecosystem, REPL, dynamic tooling or package registry.
- **vs Java/C#**: much faster startup/memory/native binary, but ecosystems, IDEs, GC/runtime libraries and concurrency models are mature.
- **AnLang-specific missing core**: Agent-Native language primitives (typed tools/capabilities, permission policies, memory, collaboration, deterministic replay, model provider abstraction) are still planned in `Antruly/AnLang` Issue #18.

## VS Code extension

The language support extension lives in `editors/vscode/`:

- syntax highlighting for `.anl`/`.anh` and `.anlir`
- comment/bracket configuration, snippets for modules/functions/coroutines
- one-click formatting via `anlangc fmt` (Format Document / `AnLang: Format Document`)
- diagnostics on open/change/save and after compiler build/task failures, shown as Problems panel/red squiggles with exact line/column, error code, message and human-readable `reason`, plus `AnLang: Check Document`
- compiler integration: `AnLang: New Project`, `Build Project` (Release `-O2` / Debug `-O0 -g`), `Build Current File`, `Run Current File`, `Build and Run (Native)`, `Build and Debug (No Optimization)` (gdb when available), task provider (`type: anlang`), status bar Build/Run buttons
- editor/explorer integration: editor title Build/Run/Debug/Format/Settings buttons, Open File Location (`revealFileInOS`), Copy Path / Copy Relative Path, Go to Definition (`F12`) for imports/functions/types, Outline symbols, include/library dir settings (`ANLANG_INCLUDE_PATH`), UI language switch (`en`/`zh-CN`), settings gear button
- AnLang Dark theme + forced dark-green italic comment decorations (`#6A9955`, works even without switching theme)
- AnLang Project activity-bar tree: reads `anlang.toml`, scans project files/source/interface/IR/object/library/package/executable formats with distinct icons/colors/descriptions, resolves `(import ...)` transitive dependencies and missing imports, and offers one-click Build Project

```sh
code --extensionDevelopmentPath=editors/vscode
```

## Repository layout

- `src/` — lexer/sexpr, frontend, import expander, checker, validator, evaluator, LLVM backend
- `include/anlangc/` — internal compiler headers
- `runtime/` — safe provider runtimes (FFI/network/async/coro/TLS/FS/time/file helpers)
- `third_party/` — vendored yyjson and mbedTLS crypto subset (MIT/Apache-2.0 licenses included)
- `tests/` — compiler tests, smoke tests, provider conformance, property/fuzz checks
- `mcp/`, `.claude/skills/` — AI tooling integration
- `docs/` — compiler implementation docs (and synced stdlib/AI docs)
