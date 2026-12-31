# Standard-library evidence backlog

Status date: 2026-12-22. Scope: remaining evidence gaps found while building
`docs/evidence/STDLIB_EVIDENCE.md` and `make stdlib-evidence-test`.
Each item names a concrete command or artifact to close the gap; do not mark an
item done without the command output or CI run URL recorded in
`docs/evidence/STDLIB_EVIDENCE.md`.

- [ ] **GitHub Actions remote evidence** — push the branch/PR and record the
  `CI` run URL and conclusions for the dedicated `stdlib-evidence` job step
  `make stdlib-evidence-test`, plus `make test`, `make sync-test` and
  `make consistency-test`. Until then the dashboard must keep saying
  `GitHub Actions 待运行（分支未推送）`.
- [ ] **Investigate `make tls-handshake-test` local failure** — on 2026-12-22 the
  test failed at `hs_neg` native output (`expired/not_yet_valid/...` then
  `unknown/-2/8` instead of `verify_failed/handshake_failed`). Reproduce with
  `make tls-handshake-test` (both interpreter and native), identify whether it is
  a provider/error-code regression or environment issue, fix or document the
  exact platform condition, then capture a passing raw log under
  `docs/evidence/logs/tls-handshake-test.log` and add the target to the
  evidence gate.
- [ ] **Windows/macOS/BSD real provider paths** — `std.os` kqueue/IOCP,
  `std.async` kqueue/iocp providers, Windows process/socket/filesystem paths and
  Windows thread/atomics are only stub-verified on Linux or covered by the
  host-side win-suite driver. Run the Windows 10 VM verification flow
  (`docs/WINDOWS_TEST_LOG.md`, `scripts/win_test_suite.sh`) and a macOS/BSD host
  test, then add raw logs and update each row's unproven cell.
- [ ] **Add dedicated `std.array` evidence target** — current coverage is
  indirect through `examples/stdlib/coverage.anl` (`make test` +
  `make consistency-test`) and `tests/bench/all.anl`. Add a focused
  `array-test` target with empty/one-element/out-of-bounds/duplicate-sort
  boundaries on both backends and a marker, then link it from the matrix.
- [ ] **Add standalone `std.unicode_data` table test** — tables are exercised
  indirectly via `std.utf8` Unicode vectors. Add a generator/round-trip test
  (Python `unicodedata` 16.0.0 table lookup spot checks, out-of-range codepoint
  boundaries, NFC/NFD composition-table completeness) so the generated module
  has its own evidence row.
- [ ] **Performance gates missing from open issues #4/#12/#13/#16** — add
  checked-in baselines/commands for:
  - TLS handshake latency and 64 KiB/1 MiB echo throughput; AES-GCM/ChaCha20/
    SHA-256 throughput on 1 MiB (Issue #12).
  - 10k-entry filesystem stat/walk and async-vs-blocking latency/throughput
    (Issue #13).
  - `std.map`/`std.set`/`std.gset`/`std.gmap` 10k/100k insert/lookup/remove
    benchmarks (Issue #9).
  - Protocol (HTTP/1.1/2/3, gRPC) parser fuzz throughput and limits
    (Issue #17).
  - A per-module table of baseline numbers in `docs/evidence/` instead of the
    current stage/local-sanitiy measurements.
- [ ] **Dedicated negative/fuzz coverage for remaining modules** — the matrix
  records real negative coverage where it exists, but several modules still have
  smoke-only or vector-only tests: `std.anio_*` adapters (no standalone malformed
  handle corpus), `std.bitset`/`std.deque`/`std.pq` (no dedicated fuzz target),
  `std.random` (no statistical/deterministic property harness), `std.zlib`
  (no decompression bomb fuzz beyond max_out cases). Add fixed-seed corpora and
  link the resulting markers/logs.
- [ ] **Lead-time evidence for long tests** — `unicode-case/grapheme/wordbreak`,
  `json-dom/stream/pointer`, `coro-sched`, `async-anio`, `win-suite` are currently
  logged-mode (raw logs validated by marker) because they take minutes. Add a
  scheduled CI job that re-runs all logged targets and refreshes/compares
  `docs/evidence/logs/` so the logs cannot go stale silently.
- [ ] **Document public helper surface or mark helpers private** — module scans
  show non-private helper functions not documented in `docs/STDLIB.md` (for
  example `std.codec.hex_char/hex_value`, `std.json` internal helpers,
  `std.http1_client` helpers, most `std.errno` constants and `std.fs` internal
  helpers). Either add `(private)` in `anlang/lib/std/*.anl` (requires updating
  tests) or document them, and add a function-level docs coverage check.
- [ ] **Reconcile historical module-count references in design docs** — some
  historical design notes still mention older counts (for example
  `docs/MUTABLE_STRING.md` says "当前标准库模块总数为 62" while the inventory is
  68). Mark them explicitly historical or update the text; the executable tests
  (`gmap`/`gpq`/`gset`) now derive the count dynamically.
- [ ] **Fix CI docs-job link resolution** — existing CI run `50870413331` failed
  in the `docs` job with `broken link in docs/DUAL_ABI.md:
  ../anlang/docs/NAMING.md` because that job checks out the repository without
  the `anlang` submodule. Add `submodules: recursive` to the docs checkout (or
  adjust the link policy) and verify the docs job passes.
- [ ] **Optional terminal screenshot/capture** — raw stdout/stderr logs are
  checked in under `docs/evidence/logs/`. If a human-readable terminal capture is
  required for acceptance, add a reproducible ANSI/PNG capture of
  `make stdlib-evidence-test` after the CI run is available.
