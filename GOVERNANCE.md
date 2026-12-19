# Governance

AnLang and AnLangCode are small projects with a deliberately simple decision
process. This document says who decides what, and what evidence a decision needs.

## Roles

**Maintainer.** Merges to `main`, publishes releases and the VS Code extension,
and holds the final say on language and compiler scope. The maintainer is the
only role that can approve a change involving `unsafe`/FFI trust boundaries,
cryptography, the LLVM backend, or a new external dependency.

**Contributor.** Anyone who opens an issue, a design discussion, or a pull
request. Contributors do not need permission to propose; the proposal gate is on
integration, not on discussion.

There is currently one maintainer. As the project grows, contributors who have
landed several substantive changes and demonstrated the judgment described under
[Decision standards](#decision-standards) may be invited to become maintainers.

## Where a change belongs

| Kind of change | Repository |
| --- | --- |
| Language syntax/semantics, `.anl` format docs, standard library modules (`lib/std/*.anl`) | [Antruly/AnLang](https://github.com/Antruly/AnLang) |
| Compiler (`anlangc`), validator, interpreter, LLVM backend, runtime providers, MCP server, VS Code extension | Antruly/AnLangCode |

Both repositories are consumed together: AnLangCode pins the standard library as
the `anlang` submodule. A change that spans both is split into a standard-library
PR (or coordinated commit) and a compiler PR that updates the submodule pointer.

## Decision process

| Decision | Process |
| --- | --- |
| Bug fix, documentation, test | A pull request. The maintainer reviews and merges. |
| Standard-library function or module addition | A pull request with tests and a sync check pass. |
| New language syntax, Core IR or validator rule | A design discussion in AnLang first, then implementation PRs. |
| New compiler flag, MCP tool, or VS Code command | A pull request; update docs, AI skill and sync checks in the same change. |
| New external dependency or provider backend | A design discussion, an explicit maintainer scope decision, then a pull request. |
| Change to `unsafe`, FFI, ownership, or effect rules | A design discussion, then a pull request with migration notes. |
| Breaking change | The same as above, plus a `!` marker and migration notes in the changelog. |

## Decision standards

A decision — approval, rejection, or deferral — is expected to rest on:

- **Evidence.** Which claims were observed by a real run, which were derived
  from the source, and which remain unknown. "Should work" is not a result.
- **Scope fit.** Whether the capability belongs in the language or compiler at
  all, judged by what it actually does.
- **Safety honesty.** Whether the change keeps memory safety, effect checking,
  and the explicit `unsafe` boundary intact, and documents gaps instead of
  claiming completeness.

A change that passes CI but claims to cover an untested path is not approvable.

## Disagreement

Disagreement is welcome and should be specific: name the claim, the evidence
against it, and what would change your mind. If a decision is disputed and the
maintainer is the deciding party, the maintainer states the reasoning in the
thread. "Because I said so" is not a decision standard here; a disagreement that
cannot be resolved on evidence is resolved by the maintainer, and the reasoning
is recorded either way.

## Fail-closed default

When a scope, safety, or verification question is unresolved, the answer is
**no** — do not merge, do not enable, do not ship. Narrow the change or leave it
pending. Unresolved questions are recorded as unknowns rather than converted
into assumptions.

## Releases

The project follows semantic versioning. During the pre-1.0 period each
published release increments the minor version; test builds of the VS Code
extension increment the patch version. Release notes are generated from
conventional commits in [CHANGELOG.md](CHANGELOG.md).

## AI agents in this process

Agents may propose changes to their operator, draft code, and run verification.
They do not own a pull request, do not attest to human review, and do not tick
the **Author readiness** declarations on behalf of a person. See
[CONTRIBUTING.md](CONTRIBUTING.md#pull-request-ownership-and-readiness).
