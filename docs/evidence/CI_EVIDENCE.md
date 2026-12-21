# Cross-platform CI evidence

Status date: 2026-12-22. This file is the audit trail for GitHub Actions across
`Antruly/anio`, `Antruly/AnLangCode` and `Antruly/AnLang`. The machine check is
`make ci-evidence-test`, implemented by `scripts/ci_evidence.py` and
`tests/ci-crossplatform-evidence_smoke.py`.

## Method and provenance

- Run metadata was read with `gh run view <run-id> --repo <repo> --json ...` and
  `gh api repos/<repo>/actions/jobs/<job-id>` for runner labels; job logs were
  downloaded with `gh run view <run-id> --repo <repo> --job <job-id> --log`.
- Every non-blocked matrix row points at a `.json` metadata file and a `.log`
  file under `docs/evidence/ci/`. The metadata records the run ID, job ID, commit
  SHA, conclusion, runner labels, source command, full-log SHA-256 and stored
  evidence SHA-256. Logs are stored as UTF-8 text, never as binary archives, and
  every evidence file is capped at 256 KiB. Two large logs are stored as bounded
  excerpts with the full-log SHA-256 and byte count recorded in metadata.
- The validator requires GitHub Actions runner headers, UTC timestamp lines,
  `Complete job name:` headers, job names and platform operating-system markers.
  A locally simulated log or a metadata source other than `gh run view` /
  `gh run download` is rejected. Any macOS or Windows result that is not backed
  by a real run must be recorded as `blocked`, not as a fabricated job result.
- Existing completed runs were inspected with `gh run list` / `gh run view`; no
  new branch run was pushed because this worktree is not pushed.

## Platform matrix

| Repo | Platform | Job | Commit SHA | Conclusion | Run URL | Evidence | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 2e98884193e95f8ba042f306d13c0082280e7d1f | success | https://github.com/Antruly/anio/actions/runs/50875751852 | [meta](ci/anio/50875751852/ubuntu.json) / [log](ci/anio/50875751852/ubuntu.log) | Current main run; workflow only runs this job |
| Antruly/anio | ubuntu | Build and test (ubuntu-latest) | 0feea74529fa1bfd010355df4824c8d49f64d373 | success | https://github.com/Antruly/anio/actions/runs/50632499574 | [meta](ci/anio/50632499574/ubuntu.json) / [log](ci/anio/50632499574/ubuntu.log) | Historical C++ bootstrap cross-platform run |
| Antruly/anio | macos | Build and test (macos-latest) | 0feea74529fa1bfd010355df4824c8d49f64d373 | success | https://github.com/Antruly/anio/actions/runs/50632499574 | [meta](ci/anio/50632499574/macos.json) / [log](ci/anio/50632499574/macos.log) | Real macOS runner result from historical C++ bootstrap run, not current AnLang main |
| Antruly/anio | windows | Build and test (windows-latest) | 0feea74529fa1bfd010355df4824c8d49f64d373 | success | https://github.com/Antruly/anio/actions/runs/50632499574 | [meta](ci/anio/50632499574/windows.json) / [log](ci/anio/50632499574/windows.log) | Real Windows runner result from historical C++ bootstrap run, not current AnLang main |
| Antruly/anio | sanitizers | Linux sanitizers (ASan + UBSan) | 0feea74529fa1bfd010355df4824c8d49f64d373 | success | https://github.com/Antruly/anio/actions/runs/50632499574 | [meta](ci/anio/50632499574/sanitizers.json) / [log](ci/anio/50632499574/sanitizers.log) | Real sanitizer job from historical C++ bootstrap run, not current AnLang main |
| Antruly/anio | macos | (missing job) | 2e98884193e95f8ba042f306d13c0082280e7d1f | blocked | https://github.com/Antruly/anio/actions/runs/50875751852 | [blocker](ci/anio/blockers/macos.json) / [workflow](ci/anio/workflow-ci-2e98884.yml) | Current main matrix.os is [ubuntu-latest] only |
| Antruly/anio | windows | (missing job) | 2e98884193e95f8ba042f306d13c0082280e7d1f | blocked | https://github.com/Antruly/anio/actions/runs/50875751852 | [blocker](ci/anio/blockers/windows.json) / [workflow](ci/anio/workflow-ci-2e98884.yml) | Current main matrix.os is [ubuntu-latest] only |
| Antruly/anio | sanitizers | (missing job) | 2e98884193e95f8ba042f306d13c0082280e7d1f | blocked | https://github.com/Antruly/anio/actions/runs/50875751852 | [blocker](ci/anio/blockers/sanitizers.json) / [workflow](ci/anio/workflow-ci-2e98884.yml) | Current main workflow has no sanitizers job |
| Antruly/AnLangCode | ubuntu | Documentation and repository files | 8391924445d8a42b1a79198dde767a6a93352111 | failure | https://github.com/Antruly/AnLangCode/actions/runs/50870413331 | [meta](ci/anlangcode/50870413331/docs-fail.json) / [log](ci/anlangcode/50870413331/docs-fail.log) | Latest completed main run; broken link ../anlang/docs/NAMING.md because docs checkout skipped submodules |
| Antruly/AnLangCode | ubuntu | Build, functional tests and sanitizers | 8391924445d8a42b1a79198dde767a6a93352111 | failure | https://github.com/Antruly/AnLangCode/actions/runs/50870413331 | [meta](ci/anlangcode/50870413331/build-fail.json) / [log](ci/anlangcode/50870413331/build-fail.log) | Latest completed main run; gpq-test expects 58 stdlib modules but finds 63; stored as bounded excerpt |
| Antruly/AnLangCode | sanitizers | Build, functional tests and sanitizers | 45be40cd8abd0ac6ac1a43cf36bebe1ad3875186 | success | https://github.com/Antruly/AnLangCode/actions/runs/50767429057 | [meta](ci/anlangcode/50767429057/sanitizers-green.json) / [log](ci/anlangcode/50767429057/sanitizers-green.log) | Green schedule baseline on main; make sanitize (ASan+UBSan) ran and passed; stored as bounded excerpt |
| Antruly/AnLangCode | macos | (missing job) | 78194cba0024ea594ffd88fdb5b0002aaba594c4 | blocked | https://github.com/Antruly/AnLangCode/actions/runs/50870413331 | [blocker](ci/anlangcode/blockers/macos.json) / [workflow](ci/anlangcode/workflow-ci-78194cb.yml) | Current main workflow only defines ubuntu-24.04 jobs |
| Antruly/AnLangCode | windows | (missing job) | 78194cba0024ea594ffd88fdb5b0002aaba594c4 | blocked | https://github.com/Antruly/AnLangCode/actions/runs/50870413331 | [blocker](ci/anlangcode/blockers/windows.json) / [workflow](ci/anlangcode/workflow-ci-78194cb.yml) | Current main workflow only defines ubuntu-24.04 jobs |
| Antruly/AnLang | ubuntu | Standard library against the compiler | 83172af4e9edfd87cb37822c81e254ce73a72253 | success | https://github.com/Antruly/AnLang/actions/runs/50876171491 | [meta](ci/anlang/50876171491/stdlib.json) / [log](ci/anlang/50876171491/stdlib.log) | Latest main run; stdlib job passed against compiler |
| Antruly/AnLang | ubuntu | Documentation and layout checks | 83172af4e9edfd87cb37822c81e254ce73a72253 | failure | https://github.com/Antruly/AnLang/actions/runs/50876171491 | [meta](ci/anlang/50876171491/docs-fail.json) / [log](ci/anlang/50876171491/docs-fail.log) | Latest main run; broken relative links in anlang docs such as RAW_MEMORY.md |
| Antruly/AnLang | macos | (missing job) | 83172af4e9edfd87cb37822c81e254ce73a72253 | blocked | https://github.com/Antruly/AnLang/actions/runs/50876171491 | [blocker](ci/anlang/blockers/macos.json) / [workflow](ci/anlang/workflow-ci-83172af.yml) | Current main workflow only defines ubuntu-24.04 jobs |
| Antruly/AnLang | windows | (missing job) | 83172af4e9edfd87cb37822c81e254ce73a72253 | blocked | https://github.com/Antruly/AnLang/actions/runs/50876171491 | [blocker](ci/anlang/blockers/windows.json) / [workflow](ci/anlang/workflow-ci-83172af.yml) | Current main workflow only defines ubuntu-24.04 jobs |
| Antruly/AnLang | sanitizers | (missing job) | 83172af4e9edfd87cb37822c81e254ce73a72253 | blocked | https://github.com/Antruly/AnLang/actions/runs/50876171491 | [blocker](ci/anlang/blockers/sanitizers.json) / [workflow](ci/anlang/workflow-ci-83172af.yml) | Current main stdlib job runs make test but never invokes make sanitize |

## Platform gaps and blockers

- `Antruly/anio` current main (`2e98884`): the workflow matrix was reduced to
  `[ubuntu-latest]` in commit `434e062`; macOS, Windows and the Linux
  ASan/UBSan job exist only in the historical C++ bootstrap run `50632499574`
  and in `workflow-ci-0feea74.yml`. Real historical results are preserved above;
  current-main macOS, Windows and sanitizer runs remain **blocked** until a
  workflow update is pushed and run on GitHub-hosted runners.
- `Antruly/AnLangCode` current main (`78194cb`): only `ubuntu-24.04` jobs exist.
  macOS and Windows jobs are **blocked**; no local execution is recorded as a
  platform result. The stored green schedule run `50767429057` proves the
  sanitizer step (`make sanitize`) ran on Ubuntu.
- `Antruly/AnLang` current main (`83172af`): only `ubuntu-24.04` jobs exist.
  macOS, Windows and sanitizer jobs are **blocked**. The stdlib job succeeded,
  while the docs job failed on relative links in the AnLang repository tree.

## Observed failures on main

- `Antruly/AnLangCode` run `50870413331` (latest completed run recorded here):
  the docs job failed because `docs/DUAL_ABI.md` links to
  `../anlang/docs/NAMING.md` while that job checked out without submodules; the
  build job failed in `gpq-test` because it still expects 58 stdlib modules while
  the tree has 63. The workflow in this branch checks out submodules for the
  docs job and adds the `make ci-evidence-test` gate.
- `Antruly/AnLang` run `50876171491`: the docs job failed on relative links in
  the AnLang repository copy of `docs/STDLIB.md`; the stdlib job succeeded.
- `Antruly/anio` run `50875751852`: the current single Ubuntu job succeeded.

## Refreshing evidence

```sh
python3 scripts/ci_evidence.py collect --repo Antruly/AnLangCode --run <id> --job <job-id> --platform <platform> --name <name>
python3 scripts/ci_evidence.py validate
make ci-evidence-test
```
