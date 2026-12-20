# Changelog

All notable changes to AnLangCode are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project follows
semantic versioning; while pre-1.0, releases increment the minor version and
editor test builds increment the patch version. Entries are generated from
conventional commit subjects.

## [Unreleased]

### Added

- Official static website in `website/` published to GitHub Pages (`https://antruly.github.io/AnLangCode/`), with 3D code carousel, AI-led neural field animation, bilingual toggle and same-conditions benchmark charts.

### Changed

- `std.json` implementation is vendored from the standalone Antruly/anjson
  repository at `anlang/lib/vendor/anjson/anjson.anl` (synced by
  `anlang/scripts/vendor_anjson.sh`); `anlang/lib/std/json.anl` is now a thin
  forwarding adapter preserving all exported names, signatures and effects.
- `std.json` `unescape_or` fast paths (control-byte mask, single-pass escape handling, padded
  `bytes` buffer short-range copy) cut median unescape time by ~33–43% vs the C control.
- Path cache uses an 8-slot tail-byte hash with fewer collisions, node arena initial capacity
  scales by document size, and `anlangc build` links with `-Wl,--as-needed`, lowering 34KB/5MB
  peak RSS by ~160–500KB.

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
