# AnLang Standard Library Design & Style Guide

## Identity first

The AnLang standard library is written **in AnLang, for AnLang**. External
open-source projects are references for **algorithmic ideas and performance
characteristics only** — not for API shape, naming, data layout, error handling,
comments, or code style.

We do not port or transliterate code. Every module uses anlang-native idioms:

- canonical S-expression APIs with explicit types and effects;
- `(doc "...")` on public functions;
- explicit ownership/borrowing and checked allocations;
- `result`-style errors where the ABI allows (legacy bool/sentinel helpers stay
  documented and backwards compatible);
- module namespace `std.<area>`, function names as plain verbs/nouns
  (`std.json.quote`, `std.string.trim_chars`, `std.vec.push`);
- no hidden global mutable state unless explicitly modeled and documented.

## How to use external references

1. Study the algorithm, invariants and failure modes.
2. Re-express the design in AnLang's type/effect/ownership model.
3. Choose AnLang names and module boundaries independently.
4. Add native AnLang tests (interpreter/native parity, ASan/LSAN, property
   checks) and document limits.
5. Never copy identifiers, comments, tables, or code structure verbatim.

## Performance principles

- Single-pass loops and single-allocation builders (`std.strbuf`) for hot paths.
- Respect AnLang safety: bounds checks and ownership checks must not be removed
  just to match another library's API.
- Prefer reusable native Core builtins/LLVM helpers when a pattern is hot
  (slice scans, string search/replace, vector growth, SIMD byte scanning and
  in-place buffer copy/fill), with interpreter/native parity tests.
- Vector helpers (`u8x16`/`u8x32`, `simd.shuffle_u8`, per-byte logical shifts
  `simd.shr_u8`/`simd.shl_u8`) and bulk buffer primitives
  (`vec.copy_within_u32`, `vec.fill_u32`, `bytes.get_u8`/`set_u8`/`copy_within`/
  `slice_to_string`/`as_string`/`truncate`/`reserve`/`set_len`/`capacity`/`xor_pattern`/
  `xor_pattern_unchecked`/`copy_from_str`/`load_u64_le`/`store_u64_le`/`load_u32_le`/
  `store_u32_le`) stay explicit; the safe
  forms remain bounded while the caller-checked unchecked forms
  (`simd.load_str16/32_unchecked`, `str.load_u64_le_unchecked`/`str.load_u32_le_unchecked`/
  `str.load_u16_le_unchecked`/`str.byte_at_unchecked`/`str.slice_unchecked`,
  `vec.get_u32_unchecked`/`set_u32_unchecked`/`append_u32_unchecked`/`append_u32_4_unchecked`/
  `append_u32_5_unchecked`, `bytes.copy_within_unchecked`/`copy_from_str_unchecked`/
  `load_u64_le_unchecked`/`store_u64_le_unchecked`/`slice_to_string_unchecked`) document their
  preconditions (violations are UB on the native backend; the interpreter stays memory-safe)
  and emit direct pointer loads/stores or `llvm.memmove` without bounds branches. Target-
  specific instruction selection is a backend choice controlled by `--cpu`,
  never a semantics change.
- Document algorithmic complexity and allocation behavior for every public API.

## Planned stdlib areas (see issues #53–#57)

- `std.json`: pure AnLang single-pass tokenizer/parser and writer, with
  AnLang error codes and result semantics (its single-pass and zero-copy design
  was historically inspired by yyjson, not its API or implementation). The
  implementation is maintained in the standalone Antruly/anjson repository and
  vendored at `lib/vendor/anjson/anjson.anl`; `lib/std/json.anl` is a thin
  forwarding adapter preserving the exported names, signatures and effects.
- `std.time`, `std.process`: explicit-effect system calls.
- `std.utf8` / Unicode: anlang-owned codepoint helpers.
- `std.codec`, `std.alloc`, `std.mem`: anlang-native encoding/memory helpers.
- High-performance `std.map`/`std.set`: open-addressing or chained hash tables
  designed for AnLang's value semantics and explicit lifetimes.
