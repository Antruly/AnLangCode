# 发布就绪审计（Release Readiness Audit）

状态日期：2026-12-22。审计范围：AnLangCode 编译器仓库（本仓库）与 `anlang`
标准库子模块，对应 AnLang#16（stdlib production readiness / 验收与门禁）以及
AnLangCode/AnLang 发布验收要求。

本文件是机器可校验的审计矩阵；`make release-readiness-test`
（`tests/release-readiness_smoke.py` + `scripts/release_readiness.py`）会重新计算
每项状态并与本表比对，任何虚标（例如把缺少的 macOS/Windows CI job 或本地模拟日志
写成 `passed`）都会让门禁失败。状态词义：

- `passed`：门禁可直接校验的本地事实，或有仓库内权威归档证据（例如 GitHub Actions
  真实 run 日志）支持。
- `failed`：已确认为缺口或最新归档结果显示失败；必须在
  [BACKLOG_AUDIT.md](../BACKLOG_AUDIT.md) 中有后续任务编号。
- `unverified`：当前基线缺少可复现验证证据（例如尚未复跑的 Windows VM 或缺失工具链）；
  同样必须有 backlog 后续任务。

负责人：`zhuweiye`（维护者）。门禁命令：`make release-readiness-test`。

## 版本与打包基线

| 组件 | 版本 | 事实来源 | 说明 |
| --- | --- | --- | --- |
| `anlangc` 编译器 | `0.1.0` | `include/anlangc/version.h`、`CHANGELOG.md` | 预发布版本；`build/anlangc --version` 输出一致 |
| AnLang 标准库子模块 | `0.1.0` | `anlang/VERSION`、`anlang/CHANGELOG.md` | 与编译器版本一致；`docs/STDLIB.md` 与子模块副本逐字节一致（68 个模块） |
| VS Code 扩展 | `0.1.6` | `editors/vscode/package.json` | 编辑器测试构建按 patch 递增；README 徽章与安装示例已同步，生成的 `.vsix` 不再入库 |
| deb 包 | 由 `include/anlangc/version.h` 派生 | `scripts/package_deb.py` | `make deb` 生成 `dist/anlangc_<version>_<arch>.deb`；门禁还会在临时目录构建并解包运行解释器/原生探针 |
| VSIX | 由 `editors/vscode/package.json` 派生 | `scripts/package_vsix.py` | 门禁在临时目录打包并校验 manifest/入口/版本 |
| Windows 包 | 由 `include/anlangc/version.h` 派生 | `Makefile.win`、`scripts/win_package.sh`、`scripts/win_package.py` | `make -f Makefile.win win-dist` 生成确定性 zip/manifest/SHA-256，Windows 10 VM 历史归档验证了打包流程（当前基线复跑见 `WIN-VERIFY-001`），见 `PKG-003` |

## 审计矩阵

| ID | Area | Item | Status | Evidence | Owner | Follow-up |
| --- | --- | --- | --- | --- | --- | --- |
| VER-CODE-001 | 版本/CHANGELOG | AnLangCode 编译器版本头与 CHANGELOG 一致（semver + Unreleased + 当前版本条目） | passed | `include/anlangc/version.h`, `CHANGELOG.md` | zhuweiye | - |
| VER-CODE-002 | 版本/CHANGELOG | 构建产物 `build/anlangc --version` 与版本头一致 | passed | `build/anlangc`, `include/anlangc/version.h` | zhuweiye | - |
| VER-ANL-001 | 版本/CHANGELOG | AnLang 子模块 VERSION/CHANGELOG 与编译器版本一致 | passed | `anlang/VERSION`, `anlang/CHANGELOG.md` | zhuweiye | - |
| VER-EXT-001 | 版本/CHANGELOG | VS Code 扩展版本（package.json/README/安装示例）一致且未提交 `.vsix` 产物 | passed | `editors/vscode/package.json`, `README.md`, `README.zh-CN.md`, `editors/vscode/README.md` | zhuweiye | - |
| BLD-001 | 构建脚本 | POSIX Makefile 源列表/测试与发布目标完整 | passed | `Makefile` | zhuweiye | - |
| BLD-002 | 构建脚本 | `Makefile.win` 编译器库、运行时与 mbedTLS 源列表与 POSIX Makefile 对齐 | passed | `Makefile.win`, `Makefile` | zhuweiye | - |
| PKG-001 | 打包 | VSIX 打包脚本可生成并校验扩展包（manifest/入口/版本） | passed | `scripts/package_vsix.py`, `editors/vscode/package.json` | zhuweiye | - |
| PKG-002 | 打包 | `.deb` 打包脚本可生成并解包验证 `anlangc` 包（解释器/原生探针） | passed | `scripts/package_deb.py` | zhuweiye | - |
| PKG-003 | 打包 | Windows 发布打包产物/脚本（zip/installer） | passed | `Makefile.win`, `scripts/win_package.sh`, `scripts/win_package.py`, `docs/WINDOWS.md`, `docs/assets/evidence/win-packaging-console.png` | zhuweiye | - |
| CI-CODE-UBUNTU | CI 矩阵 | Antruly/AnLangCode ubuntu CI 覆盖与最新归档证据 | failed | `docs/evidence/CI_EVIDENCE.md`, `docs/evidence/ci/anlangcode/50870413331/build-fail.log` | zhuweiye | `BA-016` |
| CI-CODE-SANITIZERS | CI 矩阵 | Antruly/AnLangCode sanitizers（ASan/UBSan）覆盖与归档证据 | passed | `docs/evidence/CI_EVIDENCE.md`, `docs/evidence/ci/anlangcode/50767429057/sanitizers-green.log` | zhuweiye | - |
| CI-CODE-MACOS | CI 矩阵 | Antruly/AnLangCode macOS job 与 runner 证据 | failed | `docs/evidence/ci/anlangcode/blockers/macos.json`, `docs/evidence/CI_EVIDENCE.md` | zhuweiye | `BA-016` |
| CI-CODE-WINDOWS | CI 矩阵 | Antruly/AnLangCode Windows job 与 runner 证据 | failed | `docs/evidence/ci/anlangcode/blockers/windows.json`, `docs/evidence/CI_EVIDENCE.md` | zhuweiye | `BA-016` |
| CI-ANLANG-UBUNTU | CI 矩阵 | Antruly/AnLang ubuntu CI 覆盖与最新归档证据 | failed | `docs/evidence/ci/anlang/50876171491/docs-fail.log`, `docs/evidence/ci/anlang/50876171491/stdlib.log` | zhuweiye | `BA-016` |
| CI-ANLANG-MACOS | CI 矩阵 | Antruly/AnLang macOS job 与 runner 证据 | failed | `docs/evidence/ci/anlang/blockers/macos.json`, `docs/evidence/CI_EVIDENCE.md` | zhuweiye | `BA-016` |
| CI-ANLANG-WINDOWS | CI 矩阵 | Antruly/AnLang Windows job 与 runner 证据 | failed | `docs/evidence/ci/anlang/blockers/windows.json`, `docs/evidence/CI_EVIDENCE.md` | zhuweiye | `BA-016` |
| CI-ANLANG-SANITIZERS | CI 矩阵 | Antruly/AnLang sanitizers job 与证据 | failed | `docs/evidence/ci/anlang/blockers/sanitizers.json`, `docs/evidence/CI_EVIDENCE.md` | zhuweiye | `BA-016` |
| CI-EVIDENCE-001 | CI 矩阵 | 跨平台 CI 证据树通过离线权威校验（拒绝本地模拟日志） | passed | `docs/evidence/CI_EVIDENCE.md`, `scripts/ci_evidence.py`, `docs/evidence/ci` | zhuweiye | - |
| EVD-BENCH-001 | 证据文件 | 性能/二进制大小基线 JSON 与 `docs/BENCHMARKS.md` 一致完整 | passed | `tests/bench/baseline.json`, `tests/bench/size_baseline.json`, `docs/BENCHMARKS.md` | zhuweiye | - |
| EVD-WIN-001 | 证据文件 | Windows 状态矩阵与原始 VM 测试日志文件存在且内容完整 | passed | `docs/WINDOWS.md`, `docs/WINDOWS_TEST_LOG.md` | zhuweiye | - |
| WIN-VERIFY-001 | Windows | 当前 rebase 基线在 Windows 10 VM 复跑并归档原始输出 | unverified | `docs/WINDOWS.md`, `docs/WINDOWS_TEST_LOG.md` | zhuweiye | `BA-017` |
| EVD-STDLIB-001 | 证据文件 | 标准库证据仪表盘（69 模块，行数=实际=MCP 计数）与 `docs/evidence/logs` 日志引用一致，fresh/本轮未重跑状态如实标注 | passed | `docs/evidence/STDLIB_EVIDENCE.md`, `docs/evidence/logs` | zhuweiye | - |
| DOC-SEC-001 | 文档/安全 | AnLangCode 与 AnLang 安全策略含支持版本/私下报告/安全边界 | passed | `SECURITY.md`, `anlang/SECURITY.md` | zhuweiye | - |
| DOC-LEGAL-001 | 文档/安全 | 许可证、贡献/治理/行为准则、免责声明与第三方声明文件齐全 | passed | `LICENSE`, `DISCLAIMER.md`, `THIRD_PARTY_NOTICES.md`, `anlang/DISCLAIMER.md` | zhuweiye | - |
| DOC-LIMITS-001 | 文档/安全 | 已知限制与当前状态（README 差距/状态、Windows 未验证标记） | passed | `README.md`, `README.zh-CN.md`, `docs/WINDOWS.md`, `docs/LANGUAGE_COMPLETION.md` | zhuweiye | - |
| DOC-SYNC-001 | 文档/安全 | `docs/STDLIB.md` 与 `anlang/docs/STDLIB.md` 字节一致且 MCP 模块计数匹配 | passed | `docs/STDLIB.md`, `anlang/docs/STDLIB.md`, `mcp/anlang_mcp.py` | zhuweiye | - |
| DOC-REPRO-001 | 文档/安全 | 可复现构建文档/门禁/测试引用一致 | passed | `docs/REPRODUCIBLE_BUILDS.md`, `tests/repro_manifest_smoke.py` | zhuweiye | - |
| DOC-GATE-001 | 文档/安全 | 发布就绪门禁接入 Makefile/CI/AI_TOOLING/check_sync 且 RELEASE_READINESS.md 存在 | passed | `Makefile`, `.github/workflows/ci.yml`, `docs/AI_TOOLING.md`, `scripts/check_sync.py`, `docs/RELEASE_READINESS.md` | zhuweiye | - |

## 未通过项与审计说明

- **CI 矩阵**：`Antruly/AnLangCode` 与 `Antruly/AnLang` 的工作流目前只有
  `ubuntu-24.04` runner。macOS/Windows job（以及 AnLang 仓库的 sanitizer job）
  不存在，归档证据在 `docs/evidence/CI_EVIDENCE.md` 中以 blocker 如实记录，因此
  对应项为 `failed`，而非 `unverified`。`Antruly/AnLangCode` 最新归档 main run
  `50870413331` 的 docs 与 build job 失败；`Antruly/AnLang` 最新归档 main run
  `50876171491` 的 stdlib job 成功但 docs job 失败，所以 ubuntu 项也如实标为
  `failed`。后续任务见 `BA-016`：修复并刷新真实 run 证据、补齐平台矩阵；不得用
  本地模拟日志替代真实 runner 证据。
- **Windows**：`docs/WINDOWS.md` / `docs/WINDOWS_TEST_LOG.md` 记录了历史基线的
  Windows 10 VM 证据且文件完整（`EVD-WIN-001` passed），但文档也明确该基线 rebase
  后未复跑 VM，宿主当前无 MinGW-w64 工具链，因此当前基线验证为 `unverified`
  （`WIN-VERIFY-001`）。Windows 发布包脚本与产物已就绪：`Makefile.win` 提供
  `win-dist` 目标调用 `scripts/win_package.sh`/`scripts/win_package.py` 生成确定性
  zip/manifest/SHA-256，仓库内保留了 Windows 10 VM 的原始输出与截图证据
  （`PKG-003` passed）。`Makefile.win` 的编译库/运行时/mbedTLS 源列表已与 POSIX
  `Makefile` 对齐并由门禁校验（`BLD-002` passed），但这不等于当前基线已在 Windows
  10 VM 复跑验证。后续任务见 `BA-017`。
- **证据文件**：基准 `tests/bench/baseline.json`、`tests/bench/size_baseline.json`
  与 `docs/BENCHMARKS.md` 一致；CI 证据树通过 `scripts/ci_evidence.py validate`
  （拒绝本地模拟日志/篡改哈希）；标准库证据仪表盘与原始日志引用完整，68 个模块
  在证据表各有一行、commit 列取自子模块真实最后提交，仅本轮实际重跑的 fresh 目标
  标记 `本地 PASS (fresh: ...)`，未重跑目标标记“本轮未重跑”，且门禁拒绝临时目录
  路径与 `--write` 非幂等漂移。
- **文档与安全策略**：`SECURITY.md`、`anlang/SECURITY.md`、`DISCLAIMER.md`、
  `README.md`（Current status / Gaps）与 `docs/WINDOWS.md`（unverified 标记）等
  均已纳入门禁检查；`docs/STDLIB.md` 与子模块副本保持字节一致，MCP 标准库模块计数
  为 68。

## 验证命令

```sh
make -j4
make release-readiness-test     # 校验本矩阵、证据与 VSIX/deb 打包
make test
make sync-test
make consistency-test
```
