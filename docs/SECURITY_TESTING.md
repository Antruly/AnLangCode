# Security Testing and Deterministic Fuzz Gate

This document describes `make fuzz-gate-test`, the deterministic
security/robustness gate for pure-function entry points implemented by
`tests/fuzz_gate_smoke.py`.

Run it with:

```sh
make fuzz-gate-test
```

Success prints a clear marker and measured timings:

```text
fuzz gate parser ok: 129 check cases, 48 fmt cases seed=0x5eed0004 elapsed=0.26s
fuzz gate pure ok: 2523 checks, 202 calls, 17 interpreter chunks, native build=13.20s, interp=28.53s, native=0.02s, seeds=0x5eed0f08/0x5eed0f09/0x5eed0f0a/0x5eed0f0b, elapsed=41.75s
fuzz gate ok: parser_cases=129 pure_checks=2523 seeds=0x5eed0004,0x5eed0f08,0x5eed0f09,0x5eed0f0a,0x5eed0f0b parser_elapsed=0.26s pure_elapsed=41.75s total_elapsed=42.01s
```

The exact elapsed values vary by host; inputs, seeds and expected outputs do
not. The gate is deterministic: there is no wall-clock-derived input, no
network access, and no uncontrolled randomness.

## Scope

The gate covers these pure entry points:

1. **Lexer / syntax frontend** (`anlangc check` and `anlangc fmt`)
   - 3 positive controls (valid `.anl`, CRLF `.anl`, valid `.anlir`)
   - 11 explicit negative controls (empty/whitespace, unbalanced
     parentheses, unterminated string/block comment, bad heads/opcodes,
     embedded NUL, invalid UTF-8, control bytes)
   - 7 boundary inputs (2,000-deep nesting, 8 KiB atom, 16 KiB string, 4 KiB
     integer literal, 2,000-token block, UTF-8 BOM, NUL in `.anlir`)
   - 36 raw-byte inputs (random bytes, grammar punctuation bytes, mutated
     seeds with deletions/insertions/replacements/truncation)
   - 36 random grammar-token sequences and 36 structured seed mutations,
     split across `.anl` and `.anlir`
   - `fmt` runs on 48 of those cases (including every fixed case); valid
     formatted output must still pass `check`
   - Every input must terminate within 3 seconds, exit with code `0` or `1`
     only (no signal/abort/internal error), produce at most 256 KiB of
     stdout+stderr, and report no sanitizer marker.
2. **UTF-8 pure helpers (`std.utf8`)**
   - 38 byte inputs (30 fixed positive/negative/Unicode-boundary inputs plus
     8 fixed-seed random malformed/valid inputs)
   - Per input: `valid`, `char_count`, `codepoint_at` at positions
     `0`, `1`, `len`, `UINT64_MAX`; `char_offset` at `1` and `UINT64_MAX`;
     `char_at` at `1`; `char_slice` at `(0,0)`, `(0,MAX)`, `(1,1)`,
     `(1,MAX)`, `(MAX,2)`, `(MAX-1,3)`; `sanitize`; `truncate_bytes` at
     `0/1/3/MAX`; `truncate_chars` at `0/MAX`; UTF-16LE/BE and UTF-32LE/BE
     encode plus strict decode-or with fallback
   - 14 boundary codepoints for `encode_codepoint` (ASCII, 2/3/4-byte
     transitions, surrogates, plane boundaries, `0x110000`, `0xFFFFFFFF`)
   - 4 malformed byte strings through Unicode invariants:
     `valid(sanitize(s))`, `grapheme_slice`/`word_slice`/`line_slice`
     reconstruction, `reverse_graphemes` involution and cluster-count
     preservation, and NFC/NFD normalization idempotence/classification
   - One 640-byte mixed-validity stress input for `valid`, `char_count`,
     `sanitize`, and `truncate_bytes(..., 512)`.
3. **Path pure helpers (`std.path`)**
   - 36 byte inputs (26 fixed including `/`, `.`, `..`, NUL, invalid UTF-8,
     `..` escapes, glob syntax, and a 97-byte repeated-`..` path, plus 10
     fixed-seed random byte/path inputs)
   - Per input: `basename`, `dirname`, `extension`, `is_absolute`,
     `normalize_or`, `normalize`, `is_normalized`, `stem_or`,
     `with_extension_or` (valid/empty extension), `with_stem_or`
     (valid/`..` stem), `is_confined_relative`, `component_count`, and
     `component_part` at `0/1/2/MAX`
   - 23 ordered pairs (11 fixed including glob `**`/`[]`/`?`/`*` and NUL
     cases, plus 12 fixed-seed random pairs) through `join`, `relative_or`,
     `paths_equal`, `is_subpath`, `common_prefix_components`,
     `common_prefix_or`, `join_normalized_or`, `join_confined_or`,
     `glob_match`, `glob_match_path`
   - One 160-segment stress path through `normalize_or`, `is_normalized`,
     `component_count`, a pathological repeated-`*a` glob, and
     `glob_match_path`.
4. **JSON pure helpers (`std.json`)**
   - 56 fixed boundary cases (empty/whitespace, literals, finite/infinite
     numeric boundaries, `u64`/`i64` limits, floats, structural valid and
     invalid forms, escapes, surrogate pairs and lone surrogates, raw
     control bytes, invalid UTF-8 inside strings, NUL, BOM, duplicate keys,
     nested documents) plus 6 fixed-seed valid JSON documents and 8 random
     raw/JSON-alphabet/mutated byte strings
   - Per input: `valid`, `validate` consistency with `valid` and 1-based
     error-offset bounds `1..len+1`, `minify_or`, and `parse_result`
     (`ok` handle freed; `err` offset must equal `validate`)
   - 12 selected inputs through `pretty_or` at indents `0`, `2`, `8`, and the
     out-of-range `9` fallback boundary
   - Deep/big resource cases: arrays nested 96 deep, objects nested 32 deep
     (`valid`, `validate`, `minify_or` length, `parse_result`), and an
     8-entry mixed document (~1 KiB) for validate/minify/parse.

All generated AnLang programs are executed on the reference interpreter in
step-limited chunks (below the 1,000,000-step interpreter limit) and compiled
once into a native executable that runs with ASan/LSan preloaded when the
system `libasan` is available. Native stdout must equal interpreter stdout and
the independent Python reference byte-for-byte; sanitizer reports and
non-empty native stderr fail the gate. The native binary exits `0` and its
main returns `0`.

## Seeds and reproducibility

| Stage | Constant | Seed |
|---|---|---|
| Lexer/syntax parser corpus | `PARSER_SEED` | `0x5EED0004` |
| UTF-8 vectors | `UTF8_SEED` | `0x5EED0F08` |
| Path vectors | `PATH_SEED` | `0x5EED0F09` |
| JSON vectors | `JSON_SEED` | `0x5EED0F0A` |
| Stress vectors | `STRESS_SEED` | `0x5EED0F0B` |

The constants live in `tests/fuzz_gate_smoke.py`. Python `random.Random(seed)`
drives every random input; no other entropy source is used. Regenerating the
corpus with the same seeds reproduces identical inputs and expected outputs.

## Resource bounds

- Parser: 3 s per `check`/`fmt` invocation; 256 KiB combined log cap per
  invocation; only exit codes `0`/`1` accepted.
- Interpreter chunks: 90 s hard subprocess timeout and 20 s measured limit per
  chunk; chunks are sized to stay below the interpreter step limit.
- Native build: 180 s timeout. Native run: 90 s timeout and 20 s measured
  limit, ASan/LSan preload, no leak/OOB/UB reports.
- The pure program contains at most 202 generated calls; stress inputs are
  bounded (640-byte UTF-8, 160-segment path, 96/32-deep JSON, ~1 KiB JSON).
  There is no unbounded input or output allocation in the gate itself.

## Existing negative/fuzz test review (duplication check)

The new gate complements, rather than repeats, the suites already in the
repository:

| Existing suite / target | Existing coverage | What `fuzz-gate-test` adds |
|---|---|---|
| `fuzz-test` (`tests/fuzz_smoke.py`, seed `20261219`) | 160 token-level mutations of 3 seeds through `anlangc check`, 3 s timeout | Raw-byte, token-sequence, `.anlir`, BOM/NUL/long/deep boundary corpora, formatter/second parser entry, explicit log/exit bounds, different seed |
| `mstr-fuzz-test` (`tests/mstr_fuzz.py`) | `std.mstr` model-differential fuzz | Not repeated; pure path/JSON/UTF-8/parser targets only |
| `provider-conformance-test` (`provider_security_smoke.py`) | Provider handles, OS/network malformed inputs, fuzz-lite differential | No provider/handle coverage duplication; adds stdlib pure-function byte fuzz |
| `json-test`, `json-dom-test`, `json-stream-test`, `json-unescape-test`, `json-pointer-test` | Exact JSON vectors, DOM mutation, pointer/stream tokenizer, 10k-deep/4.6 MiB suites | Fixed-seed arbitrary-byte differential for `valid`/`validate`/`minify_or`/`pretty_or`/`parse_result` with offset bounds and deep/big stress; does not duplicate DOM/pointer/stream token vectors |
| `utf8-test`, `utf8-sanitize-test` (seed `20261222`), `utf8-truncate-test` (seed `20261230`), `utf8-props-test` (seed `20261220`) | Specific UTF-8/sanitize/truncate/property vectors and random sanitation | Adds codepoint/offset/slice/encode/decode/sanitize differential on arbitrary bytes, overflow indices, malformed Unicode invariants, stress, and the `char_slice` regression |
| `path-test`, `glob-test`, `path-relative-test`, `path-extension-test`, `path-subpath-test`, `path-components-test` | ASCII/Unicode path vectors and randomized ASCII component/subpath cases | Adds full-byte (invalid UTF-8/NUL/control), huge-index, `glob_match_path`, pair matrix, and 160-segment stress coverage |

Existing tests were reviewed for seeds and retained; none were weakened or
replaced.

## Findings fixed by this gate

The first run of the new boundary corpus exposed a native-only out-of-bounds
crash in `std.utf8.char_slice`: the implementation computed the end position as
`(add start count)` in `u64` and then sliced with `(sub b a)`. For `start =
UINT64_MAX`, `count = 2`, the addition wrapped and `b < a`, so the negative
length reached native `str.slice` and segfaulted (the interpreter clamped
safely). `anlang/lib/std/utf8.anl` now clamps the start offset and advances at
most `count` times with `next_index` without overflow; `docs/STDLIB.md` in both
the parent repository and the `anlang` submodule records the bounded behavior.
The regression is exercised by the fixed boundary entries `(MAX,2)` and
`(MAX-1,3)` on both interpreter and native ASan/LSan runs.

## Observed runtime

On the development host (Linux x86_64, release `build/anlangc`, system
`libasan` preload) the gate completed with:

```text
parser_elapsed=0.26s pure_elapsed=41.75s total_elapsed=42.01s
```

with native build ~13.2 s, interpreter chunks ~28.5 s, and native run ~0.02 s.
The headroom to the 90 s/180 s subprocess timeouts and 20 s per-process budget
is intentional for slower CI runners.

## IR fuzz and dual-backend LLVM gate

`make ir-fuzz-test` (`tests/ir_fuzz_smoke.py`) is a deterministic fixed-seed
gate over `.anl`/`.anlir` seeds plus structured ownership mutations (own,
shared, region, reborrow, check.cond). Every rejected input must produce a
stable diagnostic code; every accepted input (fixed controls and mutations)
is lowered with `emit-llvm`, scanned for banned alias/TBAA/freeze/assume
tokens (`noalias`, `nonnull`, `dereferenceable`, `!tbaa`, `!noalias`,
`getelementptr inbounds i8`, `llvm.assume`, `freeze`), compiled with
`clang -O2 -x ir`, and run against normalized `anlangc run` stdout and
diagnostics. The corpus runs on both `build/anlangc` and the sanitized
compiler; the JSON report records `corpus_sha256`, `ir_sha256`,
`ir_policy_ok`, `native_compile_rc`, `native_output_match`, and
`diagnostic_codes_consistent` per case. `make ir-fuzz-bench-test` reuses this
gate and the `bench-size` baseline check.

Known blocker: the fixed `pos_vec_helper` control shows that the internal
vec/str/bytes helper blobs still emit `!tbaa` attachments
(`!900004..!900013`), contradicting the section 3.1 alias policy in
`docs/LLVM_BACKEND.md`. The gate fails on this policy violation by design;
the fix/whitelist decision (issue #1 direction C) must not be worked around
by relaxing the scan.

## Closure fuzz and negative-corpus gate

`make closures-fuzz-test` (`tests/closures_fuzz_smoke.py`, marker
`CLOSURES_FUZZ_OK` and human line `closures fuzz smoke ok`) is the stage 6
closure fuzz / negative-corpus gate required by `docs/CLOSURES.md`. It is
deterministic, Python-stdlib only and bounded in input size and runtime:

- **Source corpus** (seed `0x5EED0F0C`): 100 fixed `.anl` cases for closure
  grammar/type/effect/numeric boundaries and 120 fixed-seed byte/token
  mutations of nine closure seeds (Copy, move, borrow, borrow-mut, unsafe,
  zero-capture, mixed, nested and closure-type programs). Fixed cases cover
  Copy/move/borrow/borrow-mut/unsafe captures, nested closures, malformed and
  truncated capture/parameter lists, invalid types/effects, oversized
  capture/parameter/effect lists, long identifiers and deep list nesting;
  mutations include insert/delete/replace/truncate and raw byte edits. Every
  rejected input must exit `1`, print no stdout program output, carry a stable
  diagnostic code (`E_*` for language semantics, `FORMAT` for lexer/syntax
  truncation), show no sanitizer/crash marker and write no IR/binary artifact.
  Accepted controls and accepted mutants must emit byte-identical `emit-llvm`
  output across two runs and deterministic `lower` output.
- **Core `.anlir` malformed corpus**: 47 hand-written rejects covering closure
  types (capture modes/arities/regions/rawptr/effects/safety/capture-env) and
  `capture.env`, `closure.make`, `call.closure`, `closure.drop`,
  `capture.get` and `capture.set` invalid forms/arities/types/slots, plus one
  Core positive control. Every reject must exit `1` with a stable `E_*`
  diagnostic code and no IR/binary artifact.
- **Malformed `.anh` interface corpus** (seed `0x5EED0F0E`): 92 fixed `.anh`
  cases imported by a real `.anl` consumer through `anlangc check`; 4
  accepting baselines (legacy function-only, legacy typed, legacy public
  const, and compiler-generated native typed `(anh 1 ... (abi ...))` without
  closures) verify `check ok` plus deterministic `emit-llvm`/`lower`, with
  `anh --check` acceptance for the legacy function-only and native typed
  cases; 88 rejects cover closure types in legacy/native public function
  params/returns, struct fields, enum payloads, nested arrays, move/borrow/
  unsafe closure types, closure const types and traits sections, malformed
  `(closures ...)` sections/fields, wrong `anh` version/root opcode, missing
  or duplicate sections, malformed/truncated/empty/NUL/invalid-UTF-8/deeply
  nested structure, malformed types/functions/duplicate names and malformed/
  duplicate/overflow consts, and native ABI metadata errors (`abi`/`layout`/
  `target`/`compiler-version`/`contract-hash`/`codegen-hash`, missing/unknown
  fields, bad placement and duplicate `(abi ...)`). Every reject must exit
  `1` with a stable diagnostic code (`E_*`/`FORMAT`) and message, no
  crash/signal/timeout/sanitizer output, and no IR/binary/cache artifact from
  `emit-llvm`/`build`; `anh --check` rejections are asserted where applicable.
  A 120-case fixed-seed mutation pass over three valid `.anh` seeds (legacy
  function-only, legacy typed and generated native typed) inserts/deletes/
  replaces/truncates/flips bytes, requiring no crash/timeout, exit code only
  `0`/`1`, stable diagnostic code on rejects, and `check ok` plus deterministic
  IR/lower for accepted cosmetic mutants.
- **Valid closure generator** (seed `0x5EED0F0D`): 14 bounded programs covering
  zero-capture, Copy (snapshot), move (scalar and non-Copy struct), shared
  borrow, mutable borrow (scalar and struct) and unsafe (Copy, rawptr, move)
  captures. Each program is checked, run on the reference interpreter, built
  and run natively with the `LD_PRELOAD` ASan/LSan environment used by the
  other closure gates when `libasan` is available, and lowered twice for
  byte-identical `emit-llvm` SHA-256 and `lower` output. A no-closure baseline
  asserts exact `emit-llvm` and `.anh` SHA-256 bytes and absence of closure
  tokens.

Resource bounds: 5 s timeout per `anlangc check`, 180 s for native build/run,
256 KiB combined output cap per command; the corpus is fixed-size (100 + 120
source cases, 47 Core rejects, 92 + 120 `.anh` cases, 14 valid programs). Local
verification completed in roughly 7 seconds before adding sanitizer runtime
overhead (source ~3 s, Core ~0.5 s, `.anh` ~2.1 s, valid generator ~1.5 s).

## Closure call microbenchmark and binary-size gate

`make closures-bench-test` (`tests/closure_bench_smoke.py`, marker
`CLOSURES_BENCH_OK` and human line `closures bench smoke ok`) is the stage 6
closure call performance and binary-size regression gate required by
`docs/CLOSURES.md` (issue #4). It is deterministic, Python-stdlib only, does
not depend on preloaded libasan, and does not use the reference interpreter for
timing:

- **Generated native programs** (`anlangc build -O2 --force`): equivalent
  static `(fnref step)` baseline plus Copy-capture, move-capture, shared
  `(borrow k)` capture and mutable `(borrow-mut acc)` capture closures. All run
  a fixed 5,000,000-iteration xor/add recurrence inside the native binary and
  print a checksum plus the loop duration from `std.time.monotonic_ns`.
- **Correctness and timing**: 9 interleaved rounds; every checksum must be
  non-empty, identical across variants and equal to the Python reference.
  The gate reports per-variant min/median and per-round closure/static ratios,
  and rejects any variant whose minimum per-round ratio exceeds `6.0x`
  (measured local minimums are about 1.6x-2.2x; 3-way concurrent load reached
  about 2.9x, leaving roughly 2x headroom; median ratios are reported but not
  used as a hard threshold because of CI scheduling noise).
- **Binary size**: compares `stat().st_size` of the static and closure
  executables; growth must stay within `max(4096, 5% of static)` bytes (local
  measurement: static 16,184 bytes, every closure variant 16,400 bytes, i.e.
  +216 bytes). Each variant is rebuilt and must produce an identical size.
- **Self-test**: synthetic ratio, binary-growth, checksum-mismatch and
  non-deterministic-rebuild failures must all be rejected by the shared
  evaluator before the gate accepts its measured values.

The gate is a regression guard on a fixed workload, not a claim about absolute
host performance; raw measurements and thresholds are printed on every run and
recorded in `docs/BENCHMARKS.md`.

## Limitations

- This is a deterministic mutation/differential gate, not a coverage-guided
  fuzzer; it does not replace `make sanitize`, `make provider-conformance-test`
  or the dedicated vector suites.
- Parser fuzz cases exercise `anlangc` as a local process with the invoking
  user's permissions; there is no sandbox isolation.
- Real platform paths for kqueue/IOCP and Windows cross-compilation are not
  exercised by this Linux gate.
- Native sanitizer detection relies on the existing `LD_PRELOAD` libasan
  convention used by the other dual-backend suites; the `.anh` corpus itself
  does not depend on `libasan`.
- The `.anh` corpus is a deterministic fixed-seed negative/mutation corpus,
  not a coverage-guided interface fuzzer; it targets interface parsing,
  validation and closure-interface rejection, not semantic equivalence of
  arbitrary `.anh` bodies.
