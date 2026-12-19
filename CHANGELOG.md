# Changelog

All notable changes to AnLangCode are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project follows
semantic versioning; while pre-1.0, releases increment the minor version and
editor test builds increment the patch version. Entries are generated from
conventional commit subjects.

## [Unreleased]

### Added

- Official static website in `website/` published to GitHub Pages (`https://antruly.github.io/AnLangCode/`), with 3D code carousel, AI-led neural field animation, bilingual toggle and same-conditions benchmark charts.

## [0.1.0] - 2026-12-20

Initial public source release.

### Added

- `anlangc` compiler CLI: `check`, `run`, `build`, `emit-llvm`, `fmt`, `anh`.
- S-expression frontend, Core IR lowering, static ownership/effect validator,
  reference interpreter, and textual LLVM IR backend using clang.
- Safe runtime providers and standard-library modules: JSON, regex, zlib,
  crypto/AEAD/TLS, network, async, coroutines, filesystem, time, process.
- Incremental build cache (`.anlcache`) with `--force` override.
- Module interface files (`.anh`) with `anh --check` and import-time interface
  verification.
- Debug builds (`-O0 -g`) with DWARF line, parameter, and local-variable tables;
  release builds (`-O2`) are explicitly non-debuggable.
- VS Code extension (`editors/vscode/`): syntax highlighting, diagnostics,
  formatting, build/run/debug commands, project explorer, and a gdb/MI Debug
  Adapter supporting line/function breakpoints, scopes, watch/evaluate, step
  controls, and memory view.
- AI tooling: MCP server (`mcp/anlang_mcp.py`), agent skills in
  `.claude/skills/`, sync-checked docs, and benchmark baseline gate.
- Project documentation, architecture/benchmark images, and promotional video
  assets under `docs/assets/`.
