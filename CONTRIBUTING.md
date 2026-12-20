# Contributing to AnLangCode

AnLangCode welcomes focused bug fixes, documentation improvements, tests, new
standard-library coverage, provider conformance work, and editor/agent tooling.
For large language, Core IR, `unsafe`/FFI, or dependency changes, open a design
discussion first so the direction is agreed before the code.

AnLangCode is an AI-native project: it exists to be driven by agents, and much of
it is written with them. That does not lower the bar — it raises it, because a
plausible-looking change that quietly claims success is the failure mode this
project is built to avoid.

## Choosing a contribution

Good first contributions:

- A regression test for a distinct compiler, validator, interpreter, or runtime
  provider failure.
- A standard-library module or function, added in
  [Antruly/AnLang](https://github.com/Antruly/AnLang) with tests and its
  `docs/STDLIB.md` entry kept in sync.
- A provider backend behind an existing documented selection switch.
- A VS Code extension or Debug Adapter fix with a protocol-level smoke test.
- A factual documentation correction, with the reproduction or source reference.

Changes that need a design discussion first:

- A new language syntax form, Core IR instruction, or validator rule (discuss in
  [Antruly/AnLang](https://github.com/Antruly/AnLang) first).
- A change to ownership, effects, or the `unsafe`/FFI trust boundary.
- A new MCP tool, VS Code command, or top-level dependency.
- Anything that changes a benchmark baseline or a published test count.

Read the scope in [GOVERNANCE.md](GOVERNANCE.md) before proposing cross-repository
changes. Unresolved scope or safety questions block integration; they do not
block opening an issue to discuss them.

## Reporting issues

Use the issue form that fits and keep it concise. For bugs, include the actual
result, the shortest reproduction you ran, the compiler version (`anlangc --version`),
your OS, compiler and LLVM/clang versions, and the smallest useful output.

Incomplete reports are welcome. If an answer or supporting evidence is
unavailable, write `NOT_ENOUGH_INFO` and explain the gap. Label source-only
findings and proposed checks; do not claim a runtime reproduction you did not
perform. A diagnosis or a fix is not required to report a problem.

Useful facts for compiler/backend reports:

- Whether the problem reproduces with `anlangc run` (reference interpreter),
  `anlangc build --debug`, `anlangc build` (release), or only in the extension.
- The target output of `anlangc check --json <file>` when a diagnostic is involved.
- Whether the standard-library submodule `anlang/` is initialised
  (`git submodule update --init`).

## Development setup

```sh
git clone --recurse-submodules https://github.com/Antruly/AnLangCode.git
cd AnLangCode
make
make test
```

Requirements: a C23 compiler (C17 subset supported), GNU Make, `clang`, `zlib`
headers, and Python 3 for the test harness and MCP server. `gdb` is needed for
the debugger tests; the VS Code extension tests run with Node.js.

Before opening a pull request, run the checks that cover your change. The
commands CI runs are in `.github/workflows/ci.yml`; the common ones are:

```sh
make test                 # 24 compiler / validator / stdlib groups
make sanitize             # ASan + UBSan
make CSTD=c17 test        # C17 compatibility
make debug-test           # DWARF line/import/local tests + incremental + .anh
make backend-test && make consistency-test && make mem-test
make mcp-test && make sync-test && make provider-test
node editors/vscode/test/extension_smoke.js
node editors/vscode/test/dap_smoke.js
```

The sync check is a gate, not an advisory: adding a standard-library module,
MCP tool, resource, command, or doc entry requires updating the synced lists so
`make sync-test` passes. Do not weaken or delete a test to make it pass.

## Pull request ownership and readiness

Every PR must have a human owner who takes responsibility for the complete
change — code, tests, documentation, and anything produced with AI assistance.
The PR author is the owner unless another human is named on the PR and
explicitly accepts ownership. This applies to maintainer-authored PRs too.

One branch per issue, one PR per branch. Nothing is pushed to `main` directly by
an outside contributor; open a PR against `main`. The maintainer may push small
documentation and release housekeeping changes directly.

The human owner must:

- Review the final diff and the surrounding code, and understand the change and
  its edge cases.
- Confirm the validation evidence supports the change as it now stands, and
  record the gaps that remain.
- Complete the **Author readiness** declaration in the PR template.
- Keep the PR body current as the work changes.

The `Validate author declaration` check validates that the declaration was filled in.
It cannot verify that human review occurred, and it is not a code-quality gate.

## AI contribution policy

AnLangCode uses an **AI-first, human-gate** model.

**AI is a first-class tool.** Use it for code, tests, documentation, and review
passes. There is no expectation that any given file was typed by hand, and the
repository ships agent skills and an MCP server for this purpose.

**A human is responsible for all of it.** The owner of a PR must be able to
explain what the change does, why the approach was chosen, and what could go
wrong.

**Agents act on the repository within that rule, and no further.** With the
operator's standing authorization an agent may create a branch for a tracked
issue, push it, open one PR against `main`, and write the PR description. It
never approves a change, never attests to human review, and never ticks the
**Author readiness** declarations on behalf of a person.

**Disclosure is required, but light.** Mention in the PR body when a change was
produced with substantial AI assistance so reviewers know how to read the
evidence. The owner remains accountable either way.

## Commit and PR conventions

- Commit subjects and PR titles use Conventional Commits:
  `type(scope): imperative outcome`, for example
  `fix(validator): reject borrowed slice returned from function`.
  Allowed types: `feat`, `fix`, `docs`, `refactor`, `perf`, `test`, `build`,
  `ci`, `chore`, `revert`. The `pr-title` workflow rejects non-conventional PR
  titles; changelog entries are generated from them.
- Keep the subject in the imperative mood and under ~72 characters.
- Sign commits with your own identity. Do not add assistant or tool names as
  co-authors in commit messages, PR text, or documentation.
- To mark a breaking change, add `!` after the scope and describe the migration
  in the PR body.
- Update documentation in `docs/` when behaviour changes, and update
  `.claude/skills/` plus the MCP schema when an agent-facing contract changes so
  `make sync-test` stays green.
- New or changed C code must compile warning-free under the Makefile's
  `-Wall -Wextra -Wpedantic -Werror` flags and keep the C17 fallback building.
- Tests that claim a fix must fail on the base revision before the change when
  practical; paste the observed result in the PR.
- Do not commit build outputs, caches, `.vsix` artefacts, or local paths.

## Contribution licensing

By contributing, you agree that your contribution is licensed under the
project's [MIT License](LICENSE), and that you have the right to submit it,
including any AI-assisted content you are responsible for. Vendored third-party
code must keep its upstream licence and be listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Review and merge

The maintainer reviews PRs with the evidence in the description, the diff, and
the CI result. A green run is evidence, not approval. The maintainer may return
a PR to the author or close it when the problem is unsupported, validation is
missing, the sync gate was bypassed, or the owner cannot explain the change.
