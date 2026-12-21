# 可复现构建清单（Reproducible Build Manifest）

- 状态：v1 已实现（schema `anlang.build-manifest/1`，native 可执行文件 / 共享库 / 静态归档）
- 实现：`include/anlangc/repro_manifest.h`、`src/repro_manifest.c`、`src/main.c`、`src/backend/llvm.c`（`anl_llvm_target_effective_datalayout`）
- 关联文档：[编译器设计](COMPILER.md)、[双 ABI](DUAL_ABI.md)、[LLVM 后端](LLVM_BACKEND.md)、[语言完成度审计](LANGUAGE_COMPLETION.md)
- 测试：`make repro-manifest-test`（`tests/repro_manifest_smoke.py`）

## 1. 目标与契约

构建清单为 `anlangc build` 产出的原生二进制记录可验证的构建输入与输出证据，回答“这个产物由哪一版编译器、哪一版 clang、哪份展开源码、哪个目标与模式生成，字节是否被改动”。规范如下：

- **规范 JSON**：单行紧凑 JSON，固定键顺序，UTF-8，行尾一个 LF；不允许多余空白、字段重排或重复键。生成器与校验器使用同一渲染器。
- **内容身份**：`manifest_sha256` 是清单内容的 SHA-256 摘要；计算时排除 `manifest_sha256` 字段本身，并把所有路径字段的值替换为空字符串 `""`（见第 3 节）。因此同一源码在不同输出目录或不同 `TMPDIR` 下构建得到的两份清单，除路径字段外逐字段一致，`manifest_sha256` 也一致。
- **产物可复现**：源码编译到不同输出目录、使用不同 `TMPDIR` 时，两次产物 SHA-256 相同。为此 `anlangc build` 在系统临时目录下创建唯一临时目录，并以固定文件名 `module.ll` 写入文本 LLVM IR 再交给 clang；不再把 `mkstemp` 随机文件名写入 ELF `FILE` 符号或 build-id。临时目录与临时 IR 路径不会写入清单（清单只记录源码、clang 与产物的路径字段以及其内容哈希）。
- **显式校验**：`verify-repro-manifest` 校验 schema、规范字节形态、摘要、编译器版本与自身 SHA-256、clang 路径/版本/SHA-256、目标 triple/datalayout、源码入口/展开/文件列表哈希、产物字节数与 SHA-256，以及 release/debug 调试信息声明；任何篡改产物、清单或源文件（包括被 import 的源文件）都以退出码 `1` 和非零诊断明确失败。

## 2. CLI

```sh
# 在生成产物的同时写出确定性构建清单（release -O2 默认）
anlangc build src/main.anl -o out/app --repro-manifest out/app.manifest.json

# debug (-O0 -g) 构建及清单
anlangc build src/main.anl -o out/app-debug --debug --repro-manifest out/app-debug.manifest.json

# 也支持 --repro-manifest=PATH 形式；共享库/静态归档同样可用
anlangc build --shared lib.anl -o out/libfoo.so --repro-manifest out/libfoo.manifest.json
anlangc build --static lib.anl -o out/libfoo.anla --repro-manifest out/libfoo.anla.manifest.json

# 校验清单与当前编译器、clang、源码展开及产物字节
anlangc verify-repro-manifest out/app.manifest.json
# 验证搬迁后的产物/源码（路径覆盖仅影响读取位置，不改变清单身份摘要）
anlangc verify-repro-manifest out/app.manifest.json \
  --artifact relocated/app --source relocated/src/main.anl
```

约束与边界：

- `--repro-manifest` 只与 `build` 一起使用；缺少路径、空路径、重复指定以及对其他命令使用返回退出码 `2`。
- `--repro-manifest` 与 `--dry-run` 互斥（没有产物可写清单），返回退出码 `2`。
- 构建失败时不写出清单；清单目标不可写时构建命令返回 `1` 并输出 `cannot write repro manifest`。
- 既有全局选项 `--manifest PATH` 保持原义（指定 `anlang.toml` 模块清单，不搜索向上发现），与本节的构建清单选项 `--repro-manifest` 相互独立。`verify-repro-manifest` 也接受 `--manifest PATH` 以使用同一模块解析上下文。
- `verify-repro-manifest` 成功时输出 `repro manifest ok: sha256=<hex> size=<n> debug=<true|false> kind=<kind>`；失败时向标准错误输出 `anlangc: repro manifest verification failed: ...` 并返回 `1`。

## 3. Schema（`anlang.build-manifest/1`）

固定键顺序如下（`source.files` 中每个元素按键 `path`、`sha256` 排列）：

| 字段 | 类型 | 含义 | 路径字段 |
|---|---|---|---|
| `schema` | string | 固定 `anlang.build-manifest/1` | 否 |
| `schema_version` | integer | 固定 `1` | 否 |
| `compiler.name` | string | 固定 `anlangc` | 否 |
| `compiler.version` | string | `anlangc --version` 报告的版本号（`ANLANG_VERSION_STRING`） | 否 |
| `compiler.sha256` | string | 运行中编译器可执行文件（自身）的 SHA-256 | 否 |
| `source.path` | string | 入口源文件规范化路径 | **是** |
| `source.entry_sha256` | string | 入口源文件原始字节 SHA-256 | 否 |
| `source.expanded_sha256` | string | 入口源码经 import 展开后的内容 SHA-256（无 import 时与入口字节一致） | 否 |
| `source.files` | array | 入口与全部被展开模块源文件的 `{path, sha256}`，按规范化路径排序 | `path` 是 |
| `target.triple` | string | `x86_64-pc-linux-gnu` 或 `x86_64-pc-windows-gnu` | 否 |
| `target.datalayout` | string | 目标有效 LLVM data layout（见下） | 否 |
| `mode.optimization` | string | debug 为 `O0`，release 为 `O2` | 否 |
| `mode.debug` | bool | 是否 debug 构建（`--debug`/`-g`/`-O0`） | 否 |
| `mode.debug_info` | bool | 产物是否声明携带 DWARF 调试信息；必须与 `mode.debug` 一致 | 否 |
| `mode.cpu` | string | `baseline` / `x86-64-v2` / `x86-64-v3` / `native` | 否 |
| `mode.kind` | string | `exe` / `shared` / `static` / `anl-shared` | 否 |
| `toolchain.clang.path` | string | 解析后的 clang 可执行文件路径 | **是** |
| `toolchain.clang.sha256` | string | clang 可执行文件 SHA-256 | 否 |
| `toolchain.clang.version` | string | `clang --version` 第一行（去除行尾空白） | 否 |
| `artifact.path` | string | 产物规范化路径 | **是** |
| `artifact.sha256` | string | 产物字节 SHA-256 | 否 |
| `artifact.size` | integer | 产物字节数（非负十进制整数） | 否 |
| `manifest_sha256` | string | 清单内容身份摘要（见下） | 否 |

目标 data layout：

- `x86_64-pc-linux-gnu`（`--target linux|host`，Linux 宿主）：
  `e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128`
- `x86_64-pc-windows-gnu`（`--target windows`）：
  `e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128`

Linux 文本 LLVM IR 头部按历史契约不输出 `target datalayout` 行（见 [LLVM_BACKEND.md](LLVM_BACKEND.md)），清单仍记录该目标的有效规范 data layout，且校验器拒绝不属于上表的 triple/datalayout 组合。

### 3.1 规范摘要 `manifest_sha256`

1. 取完整清单对象，删除 `manifest_sha256` 字段；
2. 递归地把每个名为 `path` 的字段值替换为 `""`（包括 `source.path`、`source.files[].path`、`toolchain.clang.path`、`artifact.path`）；
3. 按第 3 节的固定键顺序序列化为紧凑 JSON（无空格、无末尾换行）；
4. 对该字节串计算 SHA-256，得到 64 位小写十六进制 `manifest_sha256`；
5. 最终清单 = 第 3 步的完整对象（含真实路径）在根对象闭合 `}` 前插入 `,"manifest_sha256":"<hex>"`，并以单个 LF 结尾。

校验器同时检查：第 4 步摘要与清单字段一致、清单原始字节与按解析字段重新生成的规范字节逐字节一致。任何非路径字段值或格式改动都会失败；即使外部重新计算了摘要，语义检查仍会拒绝伪造的产物/源码/编译器/clang/目标/调试声明。路径字段不参与身份摘要，但校验时按路径读取实际产物/源码并核对内容哈希与路径一致性（使用 `--artifact`/`--source` 覆盖时按搬迁语义校验）。

## 4. 源码展开与文件列表

- 入口 `.anl` 通过编译器同一套 import 展开器（`anl_anl_expand_file_mapped_ctx` 与当前 `anlang.toml` 解析上下文）生成展开文本，`source.expanded_sha256` 是展开文本字节的 SHA-256；`.anlir` 等非 `.anl` 输入的展开哈希等于原始字节哈希。
- 展开过程记录的原文件来源与入口文件一起去重、规范化并排序，形成 `source.files`；每个文件记录完整原始字节 SHA-256。这样即使被 import 的模块只修改注释或空白，也会被文件哈希捕获，而不仅是语法展开结果变化。
- 校验时按清单中的源码路径（或 `--source` 覆盖路径）重新展开并重算入口哈希、展开哈希与文件列表哈希：默认要求文件路径与逐个哈希一致；使用 `--source` 搬迁校验时要求文件数量与哈希多重集合一致（路径字段不参与内容身份比较）。

## 5. 调试与发布模式

- `--debug` / `-g` / `-O0`：`mode.optimization = "O0"`、`mode.debug = true`、`mode.debug_info = true`；ELF 产物必须包含 DWARF 段（`.debug_*`）。
- 默认 release / `-O2` / `--release`：`mode.optimization = "O2"`、`mode.debug = false`、`mode.debug_info = false`；清单明确声明不含调试信息，校验器扫描 ELF64 段表并拒绝任何 `.debug*`、`.zdebug*` 或 `.gdb_index` 段；测试另用 `readelf -S` 独立确认产物无调试段。
- 校验器对非 ELF 产物（例如 `.anla` ar 归档）跳过段表扫描，但仍校验声明字段与产物哈希/字节数。Windows PE/COFF 目标的调试段扫描当前未实现（标记未验证），不影响其清单哈希与字段校验。

## 6. 验证失败语义

`verify-repro-manifest` 对以下情况明确失败（退出码 `1`，标准错误包含 `repro manifest verification failed` 与原因）：

- 清单缺失、空、过大（> 1 MiB）、非 JSON、重复键、未知/缺失字段、类型/范围错误、非规范格式、摘要不匹配；
- 编译器版本或自身 SHA-256 与当前 `anlangc` 不一致；
- clang 解析路径、SHA-256 或版本与清单不一致；
- target triple/datalayout 不是支持目标的规范组合；
- 入口源码缺失/不可展开、入口哈希/展开哈希不匹配、源文件列表数量/路径/哈希不匹配；
- 产物缺失、字节数不匹配、SHA-256 不匹配；
- release 清单声明 `debug_info=false` 但 ELF 含调试段，或 debug 清单声明 `debug_info=true` 但 ELF 不含调试段。

## 7. 覆盖与测试

`tests/repro_manifest_smoke.py`（`make repro-manifest-test`，CI `build-test` job）覆盖：

- release（`-O2`）与 debug（`--debug`/`-g`）清单，同一含 import 工程在两个输出目录与两个不同 `TMPDIR` 下构建：产物 SHA-256 相同、清单除路径字段外逐字段一致、`manifest_sha256` 一致、清单不含临时构建路径；
- 解释器与原生执行同一夹具的输出一致，debug/release 产物都可运行；
- release 产物经 `readelf -S` 无 `.debug_*` 段、debug 产物含 `.debug_info`/`.debug_line`；
- 清单字段语义（schema、编译器自身 sha256/version、clang 身份、目标、源文件展开/条目/文件哈希、产物字节数与 sha256）；
- 负例：篡改产物追加/等长翻转/截断/缺失，篡改入口与被 import 源文件、缺失源文件、搬迁后内容变化，篡改清单字段/格式/重复键/缺字段/未知字段/schema 版本/摘要，以及重新计算摘要后的产物/编译器/clang/目标/调试声明/源文件哈希伪造；路径字段篡改；
- 边界：`--artifact`/`--source` 覆盖与搬迁校验、`--repro-manifest=PATH` 与选项前置、CLI 缺值/空值/重复/未知选项、`--dry-run` 拒绝、构建失败不写清单、不可写清单路径、`--shared`/`--static` 构建清单及 Makefile/CI/文档同步引用。

## 8. 限制与后续

- 尚未提供签名或密钥信任链；本清单提供内容哈希与工具链身份绑定，签名可在此基础上另行追加。
- 原生 ABI `.anl.so` 可与清单组合使用（`mode.kind = "anl-shared"`），但 `.anh` 伴随文件哈希尚未纳入清单字段；当前覆盖以可执行文件、C ABI 共享库与静态归档为主。
- 展开文件列表按展开来源收集；未参与任何展开 token 的冗余文件不会被列为依赖。
- 清单记录构建时刻的 clang 身份与编译器自身 sha256，因此更换编译器或 clang 后重新校验旧清单会失败（这是预期身份约束）；验证环境需使用生成清单的同一编译器与 clang。
