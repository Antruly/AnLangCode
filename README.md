<div align="center">

<p>
  <img src="docs/assets/anlang-logo.svg" alt="AnLang" width="88">
</p>

**English** · [简体中文](README.zh-CN.md) · [Website](https://antruly.github.io/AnLangCode/) · [AnLang language](https://antruly.github.io/AnLang/) · [Standard library](https://github.com/Antruly/AnLang/tree/main/lib/std)

# AnLangCode: the compiler toolchain for AnLang

### Native LLVM compilation, static safety validation, a real debugger and AI tooling in one `anlangc`.

**Write an AI-native systems language with C-like speed, C++-class build times, Rust-grade safety checks and first-class agent integration.**

[![MIT license](https://img.shields.io/badge/license-MIT-f4c430?style=flat-square)](LICENSE)
[![Website](https://img.shields.io/badge/website-live-22d3ee?style=flat-square)](https://antruly.github.io/AnLangCode/)
[![CI](https://github.com/Antruly/AnLangCode/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Antruly/AnLangCode/actions/workflows/ci.yml)
[![Compiler](https://img.shields.io/badge/compiler-C23%20%C2%B7%20C17%20fallback-2c3e50?style=flat-square)](#requirements)
[![LLVM backend](https://img.shields.io/badge/backend-LLVM%20via%20clang-5c4ee5?style=flat-square)](#how-anlangcode-works)
[![VS Code extension](https://img.shields.io/badge/VS%20Code-0.1.6-007acc?style=flat-square)](editors/vscode)
[![Status](https://img.shields.io/badge/status-pre--1.0%20%C2%B7%20in%20development-orange?style=flat-square)](#current-status)

[Quick start](#quick-start) · [How AnLangCode works](#how-anlangcode-works) · [What it can do](#what-anlangcode-can-do) · [Debugging](#debugging-in-vs-code) · [Benchmarks](#benchmarks) · [Requirements](#performance-requirements--capability-comparison) · [Current status](#current-status) · [Documentation](#documentation)

<code>make && ./build/anlangc build examples/hello/hello.anl -o hello && ./hello</code>

</div>

> [!IMPORTANT]
> AnLangCode is developed in [Antruly/AnLangCode](https://github.com/Antruly/AnLangCode)
> and consumes the standard library from
> [Antruly/AnLang](https://github.com/Antruly/AnLang) as its `anlang` submodule.
> A similar repository name or a copied README does not establish that a download
> is official.

![AnLangCode banner](docs/assets/banner.png)

---

**AnLangCode** is the compiler toolchain for [AnLang](https://github.com/Antruly/AnLang):
an S-expression frontend, Core IR (`anlir`) lowering, a static ownership/effect
validator, a reference interpreter, a textual LLVM IR backend driven through
`clang`, safe runtime providers, an MCP server, agent skills, tests and
benchmarks. The CLI binary is **`anlangc`**.

AnLang is designed to be written and maintained by AI agents without giving up
systems-level properties: the syntax is small and uniform, every type and effect
is explicit, memory safety is checked statically, and the explicit `unsafe`
boundary keeps C-library interop honest. AnLangCode is the complete toolchain
that turns those `.anl` programs into native binaries, checks and debugs them,
and exposes the same operations to editors and agents.

## Quick start

### Requirements

- Linux x86_64 (verified platform), GNU Make and a C compiler (`clang` or `cc`;
  C23 default, C17 fallback via `make CSTD=c17`).
- `clang` and LLVM for native builds, `zlib` headers, Python 3 for the test
  harness and MCP server.
- `gdb` for debugger tests, Node.js for the VS Code extension smoke tests.
- Optional at runtime: OpenSSL (`libcrypto`/`libssl`) for the `crypto`/`tls`
  providers, loaded dynamically.

### Build and run

```sh
git clone --recurse-submodules https://github.com/Antruly/AnLangCode.git
cd AnLangCode
make                     # builds build/anlangc
make test                # 24 compiler / validator / stdlib test groups
make sanitize            # ASan + UBSan run
make provider-test       # provider conformance smoke tests
make provider-conformance-test # async/net/OS conformance, security and perf gate
make bench               # cross-language benchmarks and baseline gate
make collections-bench-test # collections benchmark/property smoke and 25% gate
```

The standard library lives in the separate
[AnLang](https://github.com/Antruly/AnLang) repository and is checked out under
`anlang/` (linked as `lib/std`). Clone with `--recurse-submodules`, or run
`git submodule update --init` after cloning. `std.json` is a thin adapter over
the vendored copy of [Antruly/anjson](https://github.com/Antruly/anjson) in
`anlang/lib/vendor/anjson/` (linked as `lib/vendor`). `std.anio`, `std.anio_tcp`, `std.anio_udp`, `std.anio_pipe` and
`std.anio_op_tcp` are thin adapters over the vendored copy of
[Antruly/anio](https://github.com/Antruly/anio) in `anlang/lib/vendor/anio/`
(synced by `anlang/scripts/vendor_anio.sh`).
`std.http1`, `std.http2`, `std.http3` and `std.grpc` are thin adapters over the
vendored copies of [Antruly/anhttp1](https://github.com/Antruly/anhttp1),
[Antruly/anhttp2](https://github.com/Antruly/anhttp2),
[Antruly/anhttp3](https://github.com/Antruly/anhttp3) and
[Antruly/angrpc](https://github.com/Antruly/angrpc) in `anlang/lib/vendor/anhttp1/`,
`anlang/lib/vendor/anhttp2/`, `anlang/lib/vendor/anhttp3/` and
`anlang/lib/vendor/angrpc/`.

### Windows distribution

Cross-compile the Windows compiler/runtime and build the reproducible
distribution zip (requires MinGW-w64 `gcc`/`ar` with zlib and winpthreads):

```sh
scripts/win_package.sh          # Makefile.win + dist/windows/anlangc-<version>-windows-x86_64.zip
scripts/win_package.sh verify --zip dist/windows/anlangc-0.2.0-windows-x86_64.zip
make win-packaging-test         # manifest/hash/version/reproducibility and script gate
```

The zip contains `anlangc.exe`, `libanlangrt.a`, `lib/std` + `lib/vendor`, the
vendored mbedTLS subset with its license, `LICENSE`/`README`/notices, examples,
the Windows stdlib suite, and `install.cmd`/`uninstall.cmd`/`smoke.cmd`. A
`manifest.json` lists every file's size and SHA-256; the external
`.manifest.json` and `.zip.sha256` sidecars bind the archive identity. Builds
are byte-reproducible across output directories and `TMPDIR`s, and version
consistency is checked across `include/anlangc/version.h`, `anlangc.exe
--version`, `VERSION`, the manifest and the zip filename. See
[docs/WINDOWS.md](docs/WINDOWS.md) for the layout and Windows 10 VM evidence.

### Compile, run, check

```sh
anlangc check file.anl
anlangc run file.anl
anlangc build file.anl -o program
anlangc build file.anl -o program --debug   # -O0 -g with DWARF, output under build/debug
anlangc build file.anl -o program --cpu native  # target CPU profile (baseline|x86-64-v2|x86-64-v3|native)
anlangc build file.anl -o program --force   # ignore incremental cache
anlangc build --shared lib.anl -o libfoo.so # C ABI shared library (no main needed)
anlangc build --shared lib.anl              # default output: ./lib<stem>.so
anlangc build --static lib.anl -o libfoo.anla # C ABI static library (bundles runtime, no main)
anlangc build --static lib.anl              # default output: ./lib<stem>.anla
anlangc build --anl-shared lib.anl -o libfoo.anl.so # native ABI shared library + foo.anh
anlangc emit-llvm file.anl out.ll
anlangc anh file.anl -o file.anh            # emit a module interface
anlangc anh --check file.anh                # validate an interface file
anlangc anlo lib.anl -o libfoo.anlo         # native ABI object + libfoo.anh companion
anlangc anla create foo.anlo --anh foo.anh -o libfoo.anla  # deterministic native .anla archive with checksums
anlangc anla list libfoo.anla --json        # verify and list archive members
anlangc bindgen header.h --id example.lib --target x86_64-unknown-linux-gnu \
  --c-abi sysv-amd64-v1 --runtime-name libfoo.so --link-name foo -o lib.anlbind  # restricted C header -> .anlbind
```

`anlangc build` records an expanded-source fingerprint next to the output in
`<output>.anlcache`. When nothing that affects the build changed, it skips clang
and prints `anlangc: up to date (<output>)`; pass `--force` to rebuild
unconditionally. The `--cpu` target profile and the `--shared`/`--static` modes are
part of the cache key. Debug and release builds should use separate output paths so each
has its own cache file. `--shared` builds a Linux ELF C ABI shared library from
`(export c)` functions, links the runtime archive, and writes `lib<stem>.so` in
the current directory when `-o` is omitted; `--static` builds a
`lib<stem>.anla` static archive that bundles `libanlangrt.a` so C programs can
link with `cc app.c libfoo.anla -lz -ldl -lm -lpthread`. `--anl-shared`
builds a Linux ELF native AnLang ABI shared library (`.anl.so`) with an
embedded `.anlmeta` section and companion `.anh` interface; consumers import the
`.anh` and link directly through `DT_NEEDED` with compile-time metadata and
load-time ABI guard validation; `.anl.so` depends on the reproducible
`libanlangrt.so.1` shared runtime (`make runtime-shared`) and can also be loaded
explicitly with the typed `lib.open`/`lib.symbol`/`lib.close` lifecycle. See
[docs/C_FFI.md](docs/C_FFI.md) for the C ABI export rules and
[docs/DUAL_ABI.md](docs/DUAL_ABI.md) for the native ABI.

## How AnLangCode works

![AnLangCode architecture](docs/assets/architecture.png)

1. **Parse** the canonical `.anl` S-expression source into a uniform textual AST.
2. **Expand imports** with token-level source mapping so diagnostics and debug
   line tables point at the original file and line across modules.
3. **Lower to Core IR** (`anlir`), the typed intermediate representation shared
   by the interpreter and the native backend.
4. **Check and validate** types, ownership and moves, borrow/region rules,
   effects, `unsafe` boundaries and FFI declarations.
5. **Execute** with the reference interpreter (`run`) or **emit textual LLVM IR**
   and invoke `clang` to produce a native binary (`build`).
6. **Expose the same operations** to editors through the VS Code extension and
   to agents through the MCP server and skills.

## What AnLangCode can do

### Compiler and safety

- Canonical S-expression surface with explicit types, effects, ownership and
  `unsafe`; one obvious way to write each construct.
- Static ownership, borrow/region and effect validation before execution.
- Reference interpreter and native LLVM backend kept consistent by a dedicated
  consistency test suite.
- Safe wrappers over C libraries (`zlib`, OpenSSL/mbedTLS crypto, JSON, regex,
  networking, async, coroutines, filesystem) with replaceable provider backends
  selected by environment or `.anlang/backends.conf`.
- Incremental build cache (`.anlcache`, SHA-256 of inputs + toolchain identity)
  and `.anh` module interfaces with import-time mismatch detection.
- Clear, structured diagnostics (`check --json`) with exact line/column, error
  code, message and a human-readable reason.

### Debugging in VS Code

Debug builds (`--debug`, `-O0 -g`) carry DWARF line tables and parameter/local
variable metadata; release builds (`-O2`) intentionally carry none and the
extension refuses to debug them:

![VS Code debugging](docs/assets/debug-ide.png)

- Line and function breakpoints bound to the original `.anl` source, including
  files pulled in through `import`.
- Variables, locals, watch/evaluate, call stack, step over/in/out, continue.
- Memory view (`readMemory` and `anlang/readMemory`).
- A standalone gdb/MI Debug Adapter (`editors/vscode/dap.js`) with no dependency
  on the editor's debug libraries, tested by `editors/vscode/test/dap_smoke.js`.

See [docs/DEBUGGING.md](docs/DEBUGGING.md) for the full debugging guide.

### AI tooling

- **MCP server** (`mcp/anlang_mcp.py`, stdio) for checking, formatting, running,
  building, inspecting Core IR and stdlib metadata, and querying workspace state.
- **Agent skills** in `.claude/skills/anlang/` (writing and optimizing `.anl`)
  and `.claude/skills/anlang-dev/` (changing the compiler and toolchain).
- **Sync gate** (`make sync-test`) keeps MCP tools/resources, skills, docs,
  Makefile targets and the stdlib module list aligned.

See [docs/AI_TOOLING.md](docs/AI_TOOLING.md).

### Repository layout

- `src/` — lexer/sexpr, frontend, import expander, checker, validator,
  evaluator, LLVM backend
- `include/anlangc/` — internal compiler headers
- `runtime/` — safe provider runtimes (FFI, network, async, coroutine, TLS, FS,
  time, file helpers)
- `third_party/` — vendored mbedTLS crypto subset (licences included,
  see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md))
- `tests/` — compiler tests, smoke tests, provider conformance, property/fuzz
  checks, benchmarks
- `editors/vscode/` — VS Code extension, Debug Adapter, theme, snippets, smoke tests
- `mcp/`, `.claude/skills/` — AI tooling integration
- `docs/` — compiler implementation docs and synced stdlib/AI docs

## Benchmarks

`make bench` runs the same feature-covering workload (`tests/bench/all.anl`)
against C, C++, Rust, Go, Python, C# and Java; all implementations produce the
expected output. Results on Intel Core i7-14700K, Linux x86_64 (source:
`docs/BENCHMARKS.md` and `tests/bench/baseline.json`; the second run of the same
suite is recorded here to show variance):

![Benchmark](docs/assets/benchmark.png)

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

Key takeaway: AnLang native runtime is within ~26% of C, binary size is close to
C/C++ (16 KB), startup is close to C, while compile time is faster than
C++/Rust/C#/Java. Go/Python still compile faster; Go/Python/Java/C# have much
larger ecosystems and runtimes.

### JSON validation benchmark (34 KB × 100)

| Toolchain | Run ms | Work |
|---|---:|---|
| AnLang | 2.98 | strict validation only |
| C++ / g++ hand validator | 3.81 | validation |
| C / gcc hand validator | 4.51 | validation |
| Rust hand validator | 5.34 | validation |
| C / clang hand validator | 5.63 | validation |
| Go encoding/json.Valid | 6.20 | validation |
| nlohmann/json | 27.67 | DOM parse |
| Python json.loads | 32.14 | DOM parse |
| jsoncpp | 49.97 | DOM parse |

Caveat: AnLang/C/Rust/Go rows validate syntax only; jsoncpp/nlohmann/Python
construct a DOM.

`std.json` now uses the pure AnLang SIMD DOM/validator by default. The earlier
bound yyjson C backend was removed after parity and benchmark sign-off
(`tests/json_native_parity.py` compares the compiled native DOM against the
reference interpreter; see `docs/BENCHMARKS.md` for cross-backend history).

### Performance requirements & capability comparison

The single data source is [`website/data/compiler-benchmarks.json`](website/data/compiler-benchmarks.json);
field definitions and the update workflow are in
[`docs/COMPILER_BENCHMARK_DATA.md`](docs/COMPILER_BENCHMARK_DATA.md), and the matching website section is
[Requirements](https://antruly.github.io/AnLangCode/#requirements). The numbers below follow the README
cross-language table (noted in this English README as a second run of the same workload, recorded to show
variance) and [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md). `tests/bench/baseline.json` records a different
gate-baseline run, so absolute times differ; the regression gate still uses the baseline file.

**Performance requirements (gates)**

| Requirement | Measured | Target | Status |
|---|---|---|---|
| Native runtime (compute) | AnLang 4.12 ms vs C/clang 3.27 ms = 1.26× C | ≤1.30× C | Over target |
| Startup time | 0.40 ms vs C/clang 0.43 ms = 0.93× C | ≤1.0× C | Over target |
| Native binary size | 16.0 KB vs C/clang 15.7 KB = 1.02× C (vs C++ 16.5 KB = 0.97×) | ≤1.10× C | Over target |
| Compile speed | 84.6 ms vs C++/clang++ 181.9 ms = 2.15× faster (vs Rust/rustc 271.3 ms = 3.21× faster) | ≥1.50× faster than C++ | Over target |
| 34 KB JSON DOM parse (vs C yyjson) | Roughly parity (~1.00×; 3-round median vs C -0.1%..+6.3%) | ≤0.769× (30% faster / ≤19.0 µs) | Unmet |
| 5 MB JSON DOM parse (vs C yyjson) | ~0.31× C (68.8% faster; 68.6%..69.4% across 3 rounds) | ≤0.769× (≥30% faster) | Over target |

- **Honest caveats**: compile speed beats C++/Rust, but Go (26.7 ms) and Python (10.6 ms) still have much
  faster compile/startup overhead, and gcc/g++ also compile faster than AnLang. The 34 KB JSON DOM parse
  misses its target: time goes to per-token string/key scanning, parent-frame state transitions and 4×u32
  node writes; the stable iterative state machine is kept and the gap is reported honestly, with no
  optimization task currently in progress. The 5 MB DOM parse meets the same ≥30% target.

**Capability comparison (feature coverage ≠ ecosystem maturity)**

| Capability | AnLang | C | C++ | Rust | Go | Python |
|---|---|---|---|---|---|---|
| Native compilation / no GC | Yes | Yes | Yes | Yes | Partial | No |
| Memory safety by default | Yes | No | Partial | Yes | Yes | Yes |
| Type / effect / ownership validation | Yes | Partial | Partial | Partial | Partial | No |
| Built-in stdlib protocol coverage (JSON/HTTP1-3/gRPC/anio) | Yes | No | No | No | Partial | Partial |
| Debugger / DAP | Yes | Third-party | Third-party | Third-party | Third-party | Partial |
| MCP / AI tooling | Yes | Third-party | Third-party | Third-party | Third-party | Third-party |
| C FFI | Yes | Yes | Yes | Yes | Partial | Yes |
| Cross-platform | Partial | Yes | Yes | Yes | Yes | Yes |
| Package management / ecosystem maturity | Limited | Mature | Mature | Mature | Mature | Mature |

Feature coverage and tooling experience are not the same as ecosystem maturity or performance rankings;
performance numbers describe one machine and one workload, not a universal guarantee. Protocol-library
performance data lives on the [AnLang language site](https://antruly.github.io/AnLang/); this page does not
repeat it. Full bilingual cell notes are in
[`docs/COMPILER_BENCHMARK_DATA.md`](docs/COMPILER_BENCHMARK_DATA.md) and
[`website/data/compiler-benchmarks.json`](website/data/compiler-benchmarks.json).

**Known AnLang gaps**: primary verified platform is Linux x86_64 (Windows has a cross-build distribution
path; macOS/BSD are not yet fully verified); closures are only partially implemented (S1 safe
Copy-capture closures plus S2 `(move ...)` owned captures, mutable capture slots and reverse drop;
borrow/unsafe/region/generic/interop forms and public `.anh` closure types remain unimplemented —
see [`docs/CLOSURES.md`](docs/CLOSURES.md)); mutable globals
are unsupported; import expansion has no fixed module, import or
exported-symbol caps (tables grow dynamically; `make import-limits-test` covers
low-stack expansion); `i128`/`u128` are unsupported (`E_UNSUPPORTED`);
there is no package manager; the ecosystem is far smaller than C/C++/Rust/Go/Python. Agent-Native language
primitives are still planned ([Antruly/AnLang Issue #18](https://github.com/Antruly/AnLang/issues/18)).

### Gaps vs other languages (honest view)

- **vs C/C++**: comparable runtime/binary; missing mature toolchains, ABI/ecosystem,
  templates/STL, and multi-platform packaging.
- **vs Rust**: much faster compile and smaller binaries, but missing full
  generics/traits/closures/macros, Cargo/crates ecosystem, and mature concurrency.
- **vs Go**: faster compute and much smaller binary/startup, but Go has much faster
  compilation, goroutines/GC, huge stdlib and tooling.
- **vs Python**: ~100× faster compute and no interpreter startup, but nowhere near
  Python's ecosystem, REPL, dynamic tooling or package registry.
- **vs Java/C#**: much faster startup/memory/native binary, but ecosystems, IDEs,
  GC/runtime libraries and concurrency models are mature.
- **AnLang-specific missing core**: Agent-Native language primitives (typed
  tools/capabilities, permission policies, memory, collaboration, deterministic
  replay, model provider abstraction) are still planned in
  [Antruly/AnLang Issue #18](https://github.com/Antruly/AnLang/issues/18).

## Current status

Pre-1.0 and under active development. The compiler, validator, interpreter,
native LLVM backend, runtime providers, standard library sync and VS Code
debugger are usable and covered by tests; platform coverage is currently Linux
x86_64, and the standard library is still growing. Track work in the
[issues](https://github.com/Antruly/AnLangCode/issues) and the
[standard-library design docs](https://github.com/Antruly/AnLang/tree/main/docs).

The test suite covers compiler, validator, interpreter, native LLVM backend,
stdlib and provider conformance:

```text
make test                -> 24 groups passed
make sanitize            -> passed (ASan/UBSan)
make CSTD=c17 test       -> passed
make mcp-test            -> mcp smoke ok
make sync-test           -> sync check ok: 18 MCP tools, 7 resources, 70 stdlib modules
make provider-test       -> provider conformance ok
make provider-conformance-test -> provider conformance smoke ok (see docs/CONFORMANCE.md)
make debug-test          -> DWARF line/import/local, incremental cache and .anh checks passed
make stdlib-evidence-test -> stdlib evidence smoke ok (70 modules; see docs/evidence/STDLIB_EVIDENCE.md)
```

Additional smoke/security/provider targets (all passing): `stdlib-evidence-test`, `mem-test`, `io-test`,
`backend-test`, `llvm-own-region-test`, `region-parity-test`, `consistency-test`, `anhi-test`, `fuzz-test`, `fuzz-gate-test`, `visibility-test`, `import-limits-test`,
`diag-test`, `vec-test`, `strbuf-test`, `strbuf-hex-test`, `strbuf-slice-test`,
`mstr-test`, `mstr-fuzz-test`, `mstr-view-test`, `mstr-reclaim-test`, `strvec-test`, `set-test`, `map-test`, `hash-test`,
`for-test`, `safety-test`, `deps-test`, `property-test`, `random-test`,
`json-test`, `json-query-test`, `json-stream-test`, `json-patch-test`, `std-http1-test`, `std-http2-test`, `http2-hpack-test`, `http2-frames-test`, `std-http3-test`, `std-grpc-test`, `std-protocols-test`, `std-protocols2-test`, `anio-adapter-test`, `anio-revendor-test`, `time-test`, `codec-test`, `process-test`, `process-time-test`, `process-signals-test`, `process-signal-watch-test`,
`fs-result-test`, `fs-list-test`, `fs-stat-test`, `fs-walk-test`, `fs-link-test`, `fs-adv-test`, `fs-async-test`, `fs-locking-test`,
`utf8-test`, `utf8-stream-test`, `unicode-case-test`, `unicode-grapheme-test`, `unicode-wordbreak-test`, `regex-test`, `zlib-test`, `crypto-test`, `crypto-safe-test`, `crypto-sign-test`, `aead-test`, `tls-test`,
`tls-server-test`, `tls-next-test`, `tls-handshake-test`, `tls-server-suite-test`, `net-test`, `net-resolve-test`, `net-udp-test`,
`net-udp-server-test`, `net-unix-test`, `async-test`, `async-timer-test`, `async-provider-test`, `async-anio-test`, `coro-test`,
`coro-yield-test`, `coro-sched-test`, `math-f64-test`, `parse-f64-test`, `hash-crc-test`,
`backends-test`, `provider-conformance-test`, `string-escape-test`, `loop-let-test`, `simd-test`, `simd32-test`, `simd-prims2-test`, `bytes-prims3-test`, `bytes-prims4-test`, `unchecked-prims5-test`, `prims6-test`, `c-abi-test`, `ffi-test`, `thread-arena-test`, `string-thread-test`, `bytes-raw-test`, `incremental-hash-test`.

## VS Code extension

The language support extension lives in `editors/vscode/`:

- syntax highlighting for `.anl`/`.anh` and `.anlir`
- comment/bracket configuration, snippets for modules/functions/coroutines
- one-click formatting via `anlangc fmt` (Format Document / `AnLang: Format Document`)
- diagnostics on open/change/save and after compiler build/task failures, shown as
  Problems panel/red squiggles with exact line/column, error code, message and
  human-readable `reason`, plus `AnLang: Check Document`
- compiler integration: `AnLang: New Project`, `Build Project` (Release `-O2` /
  Debug `-O0 -g`), `Build Current File`, `Run Current File`, `Build and Run
  (Native)`, `Build and Debug (No Optimization)` (gdb), `Generate Module Interface
  (.anh)`, task provider (`type: anlang`), status bar Build/Run buttons
- debugger integration: F5 debugging with line/function breakpoints, Variables,
  Watch/Evaluate, Call Stack, step controls, Memory View, and bulk breakpoint
  commands (`Remove All`, `Disable All`, `Enable All`)
- editor/explorer integration: editor title Build/Run/Debug/Format/Settings
  buttons, Open File Location (`revealFileInOS`), Copy Path / Copy Relative Path,
  Go to Definition (`F12`) for imports/functions/types, Outline symbols,
  include/library dir settings (`ANLANG_INCLUDE_PATH`), UI language switch
  (`en`/`zh-CN`), settings gear button
- AnLang Dark theme + forced dark-green italic comment decorations (`#6A9955`,
  works even without switching theme)
- AnLang Project activity-bar tree: reads `anlang.toml`, scans project
  files/source/interface/IR/object/library/package/executable formats with
  distinct icons/colors/descriptions, resolves `(import ...)` transitive
  dependencies and missing imports, and offers one-click Build Project

```sh
# package and install a VSIX built from source
python3 scripts/package_vsix.py
code --install-extension editors/vscode/anlang-0.1.6.vsix

# or run from source in an Extension Development Host
code --extensionDevelopmentPath=editors/vscode
```

## Documentation

- [docs/COMPILER.md](docs/COMPILER.md) — compiler pipeline and internals
- [docs/DEBUGGING.md](docs/DEBUGGING.md) — debug builds, DWARF, gdb and the VS Code debugger
- [docs/LLVM_BACKEND.md](docs/LLVM_BACKEND.md) — backend lowering and ABI
- [docs/CORE_IR.md](docs/CORE_IR.md), [docs/CORE_TEXT.md](docs/CORE_TEXT.md) — Core IR
- [docs/VALIDATOR.md](docs/VALIDATOR.md), [docs/VALIDATION_TESTS.md](docs/VALIDATION_TESTS.md) — static checks
- [docs/MEMORY.md](docs/MEMORY.md) — ownership, borrow and runtime model
- [docs/C_FFI.md](docs/C_FFI.md) — C library interoperation
- [docs/BACKENDS.md](docs/BACKENDS.md), [docs/STDLIB.md](docs/STDLIB.md),
  [docs/STDLIB_DESIGN.md](docs/STDLIB_DESIGN.md) — providers and standard library
- [docs/BENCHMARKS.md](docs/BENCHMARKS.md) — benchmark methodology and results
- [docs/AI_TOOLING.md](docs/AI_TOOLING.md) — MCP server, agent skills and sync checks
- [docs/TARGET_ABI.md](docs/TARGET_ABI.md), [docs/ANLBIND_FORMAT.md](docs/ANLBIND_FORMAT.md),
  [docs/ANLDEP_FORMAT.md](docs/ANLDEP_FORMAT.md) — ABI and binary formats
- [docs/WINDOWS.md](docs/WINDOWS.md) — Windows build/runtime status matrix
- [AnLang language docs](https://github.com/Antruly/AnLang#language-documentation) —
  language format, naming, memory and stdlib design in the language repository

## Contributing

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for scope,
development setup, conventional commits, validation expectations and the
human-owner readiness model, and [GOVERNANCE.md](GOVERNANCE.md) for how decisions
are made. Security reports go through the private process in
[SECURITY.md](SECURITY.md), not a public issue.

## License

[MIT](LICENSE) © 2026 Antruly. Vendored components keep their own licences; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
