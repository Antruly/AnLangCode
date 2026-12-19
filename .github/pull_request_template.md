<!--
PR title: type(optional-scope): imperative outcome
The title becomes the squash-merge commit subject and the generated changelog entry.

Agents: leave the Author readiness declarations for the human owner, and merge only
once the owner has explicitly approved this PR —
see CONTRIBUTING.md#pull-request-ownership-and-readiness.
-->

## Summary

<!-- What problem does this solve for a user, an agent, or a maintainer? Link the
issue with "Fixes #123" when applicable. Keep the prior behaviour, the expected
contract, and the new behaviour understandable without private context. -->

## Problem and expected behavior

<!-- For fixes, give the smallest trigger and the invariant it violated. For
features, describe the use case and the observable outcome. -->

## Change and scope

<!-- Explain the chosen approach, why it fits the compiler architecture, and what
is intentionally not included. Note whether a corresponding change is needed in
Antruly/AnLang (stdlib, language docs) and link it. Unresolved scope, safety, or
side-effect questions block integration. Draft PRs may leave this pending. -->

## Contract and safety impact

<!-- Short answers are welcome. Complete the applicable lines; mark anything you
did not establish as "unknown". Use "none" or "not applicable" only when you
established it. -->

- Earliest changed layer (`frontend` / `core-ir` / `validator` / `interpreter` / `backend` / `runtime` / `mcp` / `vscode`):
- Language, Core IR, or validator rule change, and its design discussion link:
- Ownership / effect / `unsafe` / FFI boundary impact:
- Provider or system-library loading change (zlib, OpenSSL, mbedTLS, dlopen paths):
- Debug-info (`--debug`) or release-build impact:
- MCP tool / VS Code command / settings contract change, with sync updates:
- Documentation and `.claude/skills/` updates (sync gate):

Expected effects (check the ones this change can produce). Unchecked items do
not establish absence — leave uncertainty visible.

- [ ] Reads files on the local filesystem.
- [ ] Writes files, including build outputs and `.anlcache` files.
- [ ] Invokes `clang` or other external tools.
- [ ] Loads a native library at runtime.
- [ ] Opens a network socket.
- [ ] Changes debug information or debugging behaviour.
- [ ] Documentation or usability only; no runtime effect.
- [ ] Not sure yet; needs maintainer guidance.

## Evidence and regression coverage

<!-- State whether each claim is observed, derived, or proposed. For a fix, show
the original failure and explain how the regression would fail on the affected
base revision when practical. Include the most useful proof inline; link long
logs or artifacts. Documentation-only changes can cite the source or a rendered check. -->

- Tests added or updated:
- Base reproduction or other evidence:
- The exact command a reviewer can run to see this themselves:
- Remaining proof gaps:

For evidence-bearing changes:

- [ ] Observed and inferred claims remain distinguishable in the output.
- [ ] Coverage that was not examined is reported as `unknown`, not `complete`.
- [ ] A check that could not run yields `not verified`, not a fabricated pass.
- [ ] No test was weakened, skipped, or deleted to make the suite pass.

## Validation performed

<!-- List only commands that actually ran, with observed results. A command
without its result is incomplete. If a real toolchain was unavailable, say which
lane was skipped and why rather than implying it passed. -->

- `command` — result

- [ ] Backend/LLVM change was built and run against a real `clang` on this machine.
- [ ] Debugging change was exercised with `gdb` or the DAP smoke test.
- [ ] Standard-library change was checked with the `anlang/` submodule initialised.
- [ ] Not applicable.

## Compatibility, safety, and release

- Breaking changes or migration steps:
- Minimum compiler/clang/toolchain impact:
- Platform limits (Linux x86_64 verified; others unknown unless stated):
- New network exposure or native-library loading:
- Release or VS Code extension version impact:
- Related Antruly/AnLang PR or issue:

## Author readiness

<!-- The human owner completes these declarations before requesting review. The
PR author is the owner by default; a different owner must explicitly accept
ownership on this PR.

Agents must leave these unchecked and must not dictate or attest to them. A
readiness check validates that the declarations were filled in; it cannot verify
that human review occurred. See CONTRIBUTING.md#pull-request-ownership-and-readiness. -->

Human owner: <!-- @GitHub-handle -->

- [ ] I reviewed the final diff and relevant existing code, understand the change and its edge cases, and take responsibility for the complete PR, including AI-assisted work.
- [ ] I checked the evidence above, confirmed it supports the current change, and recorded meaningful validation gaps.
- [ ] I declare this PR ready for initial maintainer review.

## Before merge

<!-- Draft PRs may leave pending items unchecked. -->

- [ ] All required CI checks pass on the current head.
- [ ] The sync gate (`make sync-test`) passes when docs, stdlib, MCP or editor
      contracts changed.
- [ ] The PR body reflects the final state of the branch.
- [ ] The human owner has approved the PR for merge.
