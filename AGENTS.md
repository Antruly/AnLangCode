# AGENTS.md

Guidance for AI agents working in this repository. Humans should read
[CONTRIBUTING.md](CONTRIBUTING.md) and [docs/COMPILER.md](docs/COMPILER.md).

## What this repository is

AnLangCode is the C compiler toolchain for the AnLang language: S-expression
frontend, Core IR (`anlir`), static ownership/effect validator, reference
interpreter, textual LLVM IR backend via clang, runtime providers, stdlib sync,
MCP server, and the VS Code extension. The standard library lives in the
`anlang/` submodule ([Antruly/AnLang](https://github.com/Antruly/AnLang)).

## Build and verify

```sh
git submodule update --init
make                 # build/anlangc
make test            # functional suite
make sanitize        # ASan + UBSan
make debug-test      # DWARF, imports, incremental cache, .anh interface
make mcp-test && make sync-test && make provider-test
node editors/vscode/test/extension_smoke.js
node editors/vscode/test/dap_smoke.js
make bench           # baseline gate (do not update baseline casually)
```

Read `.claude/skills/anlang/SKILL.md` before writing AnLang code and
`.claude/skills/anlang-dev/SKILL.md` before changing compiler or tooling code.

## Rules

- Follow [CONTRIBUTING.md](CONTRIBUTING.md): conventional commit subjects, tests
  and docs in the same change, sync gate green, no weakening tests to pass.
- Never claim a validation ran if it did not. Paste commands and observed
  results; say `not verified` when a check was skipped.
- Keep the `unsafe`/FFI boundary explicit. Do not remove or loosen ownership,
  effect, or validator checks to make a test pass.
- Debug builds (`--debug`, `-O0 -g`) carry DWARF tables; release builds (`-O2`)
  must not carry debug info and the extension must refuse to debug them.
- Do not put assistant or tool names in commits, PR descriptions, or docs.
- Agents do not tick the PR **Author readiness** declarations, approve PRs, or
  push to `main` without the maintainer's explicit instruction.
- When changing docs or agent-facing contracts (MCP tools/resources, stdlib
  list, VS Code commands, settings), update every synced place:
  `docs/`, `mcp/anlang_mcp.py`, `.claude/skills/`, `scripts/check_sync.py`
  expectations, and the READMEs.
