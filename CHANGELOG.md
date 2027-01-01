# Changelog


All notable changes to AnLangCode are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project follows
semantic versioning; while pre-1.0, releases increment the minor version and
editor test builds increment the patch version. Entries are generated from
conventional commit subjects.

## [Unreleased]

### Added

- Support base-position pointer `restrict` and parameter array-bracket
  `restrict` in offline C header bindgen (`src/ffi/bindgen.c`,
  `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`,
  `tests/docs_drift_smoke.py`, `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`,
  `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`,
  `.claude/skills`, `make bindgen-test` / `BINDGEN_OK`). `restrict` at the
  base position is now accepted when the resolved base type is a pointer
  (pointer typedefs such as `typedef int *ip; restrict ip p;`, including
  `const restrict ip`/`restrict const ip`, fields, parameters, typedefs,
  globals, callbacks and `sizeof`/`_Alignof`/`alignof` type names) and
  ignored; `restrict` inside array brackets is now accepted for function
  parameter declarators only (`void f(int a[restrict 4]);`,
  `int a[restrict]`, `int a[const restrict 4]`,
  `const char *restrict argv[restrict]`), preserving parameter array decay
  and the existing rejections for standalone `const` and `static`. Both
  forms are aliasing hints only: output is byte-identical to the same header
  without `restrict`, and real clang C99/C23 libraries using them are covered
  by dynamic/static two-backend parity tests. Non-pointer `restrict`
  (`restrict int`, `restrict struct S`, `restrict int *p`, function-pointer
  typedefs) keeps `E_UNSUPPORTED` `restrict qualifier is only allowed on
  pointer types in bindgen`; array-bracket `restrict` in fields, typedefs,
  globals and `sizeof`/`_Alignof`/`alignof` type names keeps `E_UNSUPPORTED`
  `array qualifier 'restrict' is not supported by bindgen`; pointer casts
  such as `(int *restrict)1` and `(restrict ip)1` still fail as non-integer
  casts; `volatile`/`_Atomic`/`_Complex`/`long double` rejections are
  unchanged.

- Support pointer `restrict` qualifiers in offline C header bindgen
  (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`,
  `tests/docs_drift_smoke.py`, `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`,
  `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`,
  `.claude/skills`, `make bindgen-test` / `BINDGEN_OK`). `restrict` after a
  pointer declarator `*` is now accepted in any order with `const`
  (`int *restrict`, `const char *restrict`, `int *restrict const`,
  `int *const restrict`, multi-level `int *restrict *restrict`) across
  function parameters/returns (including `void *restrict`/`const void *restrict`
  prototypes), struct/union fields, typedef declarators, globals, callback
  parameters/returns, pointer-array parameters and constant-expression type
  names (`sizeof`/`_Alignof`/`alignof`). It is an aliasing hint only and is
  ignored: it does not make the pointer or pointee `const`, does not affect
  layout/ABI or `.anlbind` type spelling, and generated output is
  byte-identical to the same header without `restrict`; pointer casts such as
  `(int *restrict)1` still fail with the existing non-integer-cast diagnostic.
  Non-pointer or base-position `restrict` (`restrict int`, `restrict struct S`,
  `int restrict *p`, non-pointer fields/params/typedefs/globals/typedef-pointer
  bases, `sizeof`/`_Alignof`/`alignof`/cast type names) is rejected with stable
  `E_UNSUPPORTED` `restrict qualifier is only allowed on pointer types in
  bindgen`; array-bracket qualifiers such as `void f(int a[restrict 4])` and
  `struct s { int a[restrict 4]; }` keep `E_UNSUPPORTED` `array qualifier
  'restrict' is not supported by bindgen`; `volatile`/`_Atomic`/`_Complex`/
  `long double` rejections are unchanged. `tests/bindgen_smoke.py` updates the
  former pointer-restrict `sizeof`/`_Alignof`/`alignof` negatives to positives,
  keeps non-pointer `restrict int` negatives with the new diagnostic, and adds
  positive declaration/size/align/real-clang-library (dynamic/static
  two-backend parity) coverage, byte-identical no-`restrict` comparisons and
  negative coverage (non-pointer positions, `restrict` typedef pointer base,
  array-bracket field/parameter, pointer-cast boundary, `volatile`/`_Atomic`
  unchanged).

- Support the C23 `alignof(TYPE)` spelling as an exact alias of
  `_Alignof(TYPE)` in offline bindgen constant expressions
  (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`,
  `tests/bindgen_smoke.py`, `tests/docs_drift_smoke.py`, `docs/C_FFI.md`,
  `docs/ANLBIND_FORMAT.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`, `.claude/skills`,
  `make bindgen-test` / `BINDGEN_OK`). `alignof` is recognized in the same
  contexts as `_Alignof` (enum member initializers, fixed array lengths,
  object-like macro bodies evaluated there, file-scope and struct/union
  member-list `_Static_assert`/`static_assert` conditions) with the same
  baseline x86-64 SysV requirement, supported/rejected type forms and
  unsigned 64-bit alignment semantics; every diagnostic reflects the source
  spelling (`alignof requires the baseline x86-64 SysV target`,
  `alignof is not supported in bindgen constant expressions`,
  `alignof requires a parenthesized type name in bindgen constant
  expressions`, `alignof of expressions is not supported in bindgen constant
  expressions`, `invalid application of alignof to void type`,
  `unsupported alignof type form in bindgen`, etc.), including rejection in
  `#if`/`#elif` and macro bodies expanded there. `alignof` remains an
  ordinary C identifier outside constant-expression evaluation, so
  declarations such as `int alignof(void);` or `extern int alignof;` still
  bind normally and `alignof_foo` is never treated as `alignof`.
  `tests/bindgen_smoke.py` adds positives across enum/array/macro/assertion
  contexts (scalars, typedefs, pointers, named struct/union/enum, arrays,
  qualified forms, mixed spellings, expressions, real clang `-std=c23`
  library dynamic/static two-backend parity), byte-identical `_Alignof` vs
  `alignof` and alignof-free headers, declaration identifier coverage, and
  negatives (`#if`/`#elif`, expression operands, missing parentheses, empty
  parens, `void`, unknown/incomplete/opaque types, function/function
  pointer/pointer-to-array forms, `restrict`, non-baseline target, trailing
  tokens, `alignof_foo`).

- Support `_Static_assert`/`static_assert` declarations inside struct/union
  member lists in offline bindgen (`src/ffi/bindgen.c`,
  `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`, `docs/C_FFI.md`,
  `docs/ANLBIND_FORMAT.md`, `make bindgen-test` / `BINDGEN_OK`). Struct/union
  member-declaration positions (including anonymous struct/union member
  bodies and nested aggregates) now accept `_Static_assert ( condition ) ;`,
  `_Static_assert ( condition , "message" ) ;` and C23
  `static_assert(...)`; conditions reuse the same bounded integer
  constant-expression evaluator, message rules, anchoring and diagnostics as
  file-scope assertions (including the stable `E_TYPE_INVALID` `static
  assertion failed in bindgen constant expression[: <message>]` failure
  with no output). Member assertions emit no field and do not affect layout,
  offsets or `layout-check` output, so a struct with passing assertions
  produces byte-identical output to the same struct without them; they may
  appear before/between/after fields, multiple times, and inside anonymous
  struct/union members without disturbing flattened layout. Evaluation occurs
  at the declaration position: previously declared types/tags/typedefs/enums
  and active macros are visible, while the containing aggregate is still
  incomplete, so `sizeof`/`_Alignof` of the not-yet-complete containing
  struct/union fails with the existing incomplete-type diagnostics instead of
  being deferred. Assertions in inactive conditional branches (`#if 0`) are
  still skipped by preprocessing. Enum-body, function-parameter-list,
  array-length and other non-file-scope/non-member-list positions remain
  rejected (message updated to `static assertions are only supported at file
  scope or inside struct/union member lists in bindgen`; array lengths keep
  the existing constant-expression diagnostic). `tests/bindgen_smoke.py`
  converts the former struct/union/C23-member negatives into positive
  coverage and adds member-list positives (before/between/after fields,
  multiple assertions, anonymous/nested aggregate flattened layout,
  `sizeof`/`_Alignof`/macro/cast/enum conditions, `#if 0` skipping,
  byte-identical layout output, real clang-compiled library with member
  assertions and dynamic/static two-backend parity) and negatives (failing
  member conditions/`sizeof` mismatch/division by zero/shift UB/unknown
  identifier/malformed syntax/non-string message/anchored span/no output,
  self-referential incomplete `sizeof`/`_Alignof`, enum-body,
  parameter-list and array-length positions); docs, skills, backlog,
  header comments and docs-drift assertions are synchronized.

- Support C11 anonymous `struct`/`union` members in offline bindgen
  (`src/ffi/bindgen.c`, `src/ffi/ffi.c`, `src/backend/llvm.c`,
  `src/eval/eval.c`, `include/anlangc/ffi.h`, `include/anlangc/bindgen.h`,
  `tests/bindgen_smoke.py`, `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`,
  `make bindgen-test` / `BINDGEN_OK`). `anlangc bindgen` now accepts
  untagged, declarator-less `struct { ... };`/`union { ... };` member
  definitions inside struct/union bodies (including recursively nested and
  typedef-anonymous outer aggregates), treats the anonymous member as an
  ordinary layout unit (its size/alignment/tail padding contribute to the
  containing aggregate, with anonymous unions overlapping at the same
  offset), and flattens its named fields in declaration order into promoted
  parent fields whose offsets are anonymous-member offset plus inner field
  offset (union members at offset 0; a union containing an anonymous struct
  preserves the nested struct's field offsets). The `.anlbind` format is
  unchanged: output remains flat `(field ...)` entries plus `layout-check`
  matching clang `sizeof`/`_Alignof`/`offsetof`, and `sizeof`/`_Alignof`/
  integer casts/`_Static_assert` use the computed layout. Duplicate promoted
  names (direct, nested, or colliding with named members) fail with
  `E_FFI_ABI` `duplicate field '...'`; empty anonymous members reuse the
  empty aggregate diagnostics; bitfields, flexible arrays, `void`/function
  fields, unsupported storage/qualifiers keep existing diagnostics; a named
  field whose type is an anonymous aggregate (`struct { ... } in;`),
  anonymous aggregate array typedefs, and tagged declarator-less nested
  definitions (`struct inner { int x; };`) remain rejected without silently
  creating fields. `.anlbind` consumers accept complete, validated explicit
  `layout-check` layouts (size/align plus every field offset, aligned,
  in-bounds, first offset 0, explainable as recursive anonymous flattening,
  minimal aligned size) so flattened overlapping/padded anonymous layouts work in
  `ffi-check`/`ffi-run`/`ffi-emit-llvm`; irregular aggregates are represented
  as byte arrays internally in LLVM while preserving SysV eightbyte
  classification and explicit-offset field access; explicit-layout LLVM
  `ffi.make` resolves operands in source order but writes overlapping fields
  in declaration order, matching the interpreter's declaration-order
  aggregate encoding. `tests/bindgen_smoke.py`
  converts `struct_anonymous_union` into positive coverage and adds
  struct/union/nested/typedef/array/pointer/padding positives, clang
  `offsetof`/`sizeof`/`_Alignof` static-assert layout verification, reorder
  determinism, a real clang-compiled anonymous-member C library exercised
  through dynamic `.so` and static `.a` builds with interpreter/native parity
  and `ffi.make`/`ffi.get` on promoted fields, layout tamper rejections, and
  duplicate/empty/bitfield/flexible/void/function/storage/qualifier/named-
  anonymous/tagged-bare negative cases; docs, skills, backlog, header
  comments and docs-drift assertions are synchronized.

- Support `#error` and `#warning` directives in bindgen preprocessing
  (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`,
  `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`, `make bindgen-test` /
  `BINDGEN_OK`). An active `#error` now rejects the header with a stable
  `E_UNSUPPORTED` (`[FFI]`) diagnostic and writes no output: the message is
  `#error directive in bindgen: <text>` with the remainder after the
  directive word trimmed of leading/trailing whitespace and block/line
  comments removed, or `#error directive in bindgen` when empty; the
  diagnostic anchors to the directive position (included-file messages carry
  `file:line:col:` anchored to the top-level include line) and fails fast
  without parsing later declarations. `#error` in inactive conditional
  branches (including inactive includes) is skipped silently. `#warning` is
  accepted and skipped with no diagnostic or failure in both active and
  inactive branches, and leaves generated output byte-identical. Directive
  words are matched fully (`#errors` etc. remain skipped unknown
  directives), and whitespace/line continuations behave like other
  directives. `tests/bindgen_smoke.py` adds positive coverage (warnings,
  inactive/nested/include-guarded errors, `#warning` byte stability,
  `#errors`) and negative coverage (top-level/empty/comment-only/comment
  stripping/continuation/active `#if`/`#elif`/nested/included quoted and
  angle files/macro-gated errors with anchors, fail-fast and no output);
  docs, skills, header comments and docs-drift assertions are synchronized.

- Support C11 `_Alignof(TYPE)` in bindgen constant expressions
  (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`,
  `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`, `make bindgen-test` /
  `BINDGEN_OK`). `anlangc bindgen` now evaluates `_Alignof ( TYPE )` in enum
  member initializers, fixed array lengths, object-like integer macro bodies
  evaluated there, and file-scope `_Static_assert`/`static_assert`
  conditions on the baseline `x86_64-unknown-linux-gnu`/`sysv-amd64-v1`
  target: scalars and legal keyword combinations with `const`/`volatile`,
  built-in aliases and scalar/pointer/array/aggregate/enum typedefs, complete
  named `struct`/`union`/`enum` tags or typedefs, arbitrary-depth pointers
  (including `void *`), and fixed/multidimensional arrays (length via the
  same bounded constant evaluator) yield their x86-64 SysV alignment as an
  unsigned 64-bit value that composes with existing arithmetic, ternary,
  enum range checks and `_Static_assert`. Other `_Alignof` forms outside
  that subset are rejected with stable diagnostics (`E_UNSUPPORTED`
  `_Alignof requires the baseline x86-64 SysV target`, `_Alignof is not
  supported in bindgen constant expressions` inside `#if`/`#elif` including
  macro bodies evaluated there, `_Alignof of expressions is not supported
  in bindgen constant expressions`, missing parentheses, `void`,
  unknown/incomplete/opaque types, function/function-pointer/pointer-to-array
  declarators, `restrict`, zero/negative/overflowing array lengths, empty or
  malformed forms). Headers without `_Alignof` keep byte-identical output
  (main lexer untouched). `tests/bindgen_smoke.py` adds a full scalar/
  typedef/pointer/aggregate/enum/array/qualifier/macro/`_Static_assert`
  positive matrix, a real clang-compiled `_Alignof` C library with C-side
  `_Alignof` comparisons and dynamic/static two-backend parity, byte-stability
  checks, non-baseline rejection, and the full negative matrix; docs,
  skills, header comments and docs-drift assertions are synchronized.

- Support variadic C function prototypes in bindgen (`src/ffi/bindgen.c`,
  `include/anlangc/bindgen.h`, `tests/bindgen_smoke.py`,
  `docs/ANLBIND_FORMAT.md`, `docs/C_FFI.md`, `make bindgen-test` /
  `BINDGEN_OK`): `anlangc bindgen` now accepts function prototypes with a
  trailing `...` after zero or more named fixed parameters (including the C23
  bare `int f(...);` form, `void` returns, pointer/`const char *`/`size_t`/
  `float`/by-value aggregate fixed parameters) on the baseline
  `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` target and emits
  `(variadic true)` deterministically after `(ret ...)` and before
  `(effects ...)`. Headers without variadic functions keep byte-identical
  output; non-baseline targets reject variadic declarations with
  `E_UNSUPPORTED` `variadic C functions require the baseline x86-64 SysV
  target`. Fixed parameters keep all existing validation. `...` in any
  non-final position, repeated `...`, missing/trailing commas, `void` mixed
  with `...`, `...` in fields/typedefs/globals, variadic callbacks
  (`variadic callbacks are not supported by bindgen`) and variadic function
  definitions remain stable rejections. `tests/bindgen_smoke.py` adds
  positive generation/determinism/byte-stability checks and a real clang
  `-std=c2x` variadic C library (`vsum`, `vmix`, `vfmt`, `vpair_sum`,
  `vscale`, `vlog`, `vbare`) exercised through `ffi-check`/`ffi-run`/
  `ffi-emit-llvm` with dynamic `.so` and static `.a` two-backend parity,
  default argument promotions, aggregate fixed parameters and negative
  matrix coverage; docs, skills and `tests/docs_drift_smoke.py` are synced.

- Support file-scope `_Static_assert` and C23 `static_assert` declarations in
  bindgen (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`,
  `tests/bindgen_smoke.py`, `make bindgen-test` / `BINDGEN_OK`): `anlangc
  bindgen` now accepts `_Static_assert ( constant-expression ) ;` and
  `_Static_assert ( constant-expression , "message" ) ;` (plus C23
  `static_assert(...)`) at file scope and emits nothing into `.anlbind`, so
  headers without assertions keep byte-identical output. Conditions are
  evaluated at their declaration position with the existing bounded integer
  constant-expression evaluator (like enum values/array lengths: bounded
  `sizeof(TYPE)`, integer casts, active object-like integer macros and
  previously declared enum constants are available; forward/unknown references,
  division/modulo by zero, bad shifts, unsupported `sizeof`/cast forms and
  non-baseline targets are stable diagnostics; `#if 0` inactive-branch
  assertions are skipped without evaluation or diagnostics). The optional
  message must be one or more adjacent plain `"..."` string literals (escapes
  validated but not decoded); non-string/empty-after-comma, unterminated or
  invalid-escape messages and malformed syntax (missing `(`, `)`, `;`, empty
  parens, trailing tokens) are stable `FORMAT`/`E_UNSUPPORTED` diagnostics with
  messages `expected '(' after static assertion`, `expected ')' or ',' after
  static assertion condition`, `expected ')' after static assertion
  condition`, `expected ')' after static assertion message`, `expected ';'
  after static assertion`, `expected string literal message in static
  assertion`, `unterminated string literal in static assertion message`, and
  `invalid escape in static assertion message string literal`. A zero
  condition is rejected as `E_TYPE_INVALID` with `static assertion failed in
  bindgen constant expression` (with a non-empty message appended as `: msg`,
  raw contents kept, non-printable bytes replaced by `?`, truncated to 64
  bytes) anchored at the `_Static_assert`/`static_assert` keyword span and no
  output is written; non-zero conditions pass. At that slice
  `_Static_assert`/`static_assert` inside struct/union/enum bodies or
  parameter lists was rejected as `E_UNSUPPORTED` (`static assertions are
  only supported at file scope in bindgen`); struct/union member lists are
  now accepted by the member-list entry above, while enum bodies and
  parameter lists remain rejected with the updated message. Tests cover
  positives (messages/adjacent concatenation/escapes,
  `sizeof` with layout, macros, casts, enum constants, multiple assertions,
  `#ifdef`/`#if 1` active branches, `#if 0` skipped false assertions/missing
  includes, C23 spelling, real clang-compiled library dynamic/static two-backend
  parity, byte-identical output without assertions), failure diagnostics
  anchored at the keyword, deterministic 64-byte message truncation, and the
  negative matrix. `docs/C_FFI.md` §2.1/§9, `docs/ANLBIND_FORMAT.md` §3,
  `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md` (`abi`),
  `BACKLOG_AUDIT.md` (BA-004), `.claude/skills`, `include/anlangc/bindgen.h`,
  and `tests/docs_drift_smoke.py` are synchronized.

- Support explicit include search directories for angle-bracket `#include`
  in bindgen (`src/ffi/bindgen.c`, `src/main.c`, `include/anlangc/bindgen.h`,
  `tests/bindgen_smoke.py`, `make bindgen-test` / `BINDGEN_OK`): `anlangc
  bindgen` now accepts repeatable `--include-dir DIR`, `--include-dir=DIR`,
  `-I DIR`, and `-IDIR`; `anl_bindgen_options` gained
  `include_dirs`/`include_dir_count` (default NULL/0 preserves the existing
  skipped angle-include behavior and byte-identical output). With directories
  provided, `#include <name>` searches each `<dir>/<name>` in order; the first
  existing readable regular file wins (first dir shadows later dirs). Found
  headers share quoted-include resolution: canonical `realpath` include-once
  across quoted/angle in either order, 32-level nesting and 16 MiB total input
  limits, recursive expansion where nested quoted includes resolve relative to
  the found file and nested angle includes reuse the same directory list,
  diagnostics anchored to the top-level include line with the found file path
  prefix. Missing headers (`ENOENT`/`ENOTDIR`) remain silently skipped; active
  conditional branches expand angle includes while `#if 0` skips them without
  searching/reading/IO diagnostics; relative subdirectories and `..` are
  allowed. Stable diagnostics: absolute names (leading `/`, `\`, or drive
  `X:`; `E_UNSUPPORTED` `absolute angle-bracket include path '...' is not
  supported; use a relative header name`), unreadable or non-regular
  candidates (`IO` `cannot read angle-bracket include '...'`, no fallback to
  later dirs), empty/control-char paths (`FORMAT` `empty angle-bracket include
  path` / `invalid character in angle-bracket include path`), depth
  (`E_UNSUPPORTED` `angle-bracket include nesting exceeds limit of 32`), total
  input (existing limit message), malformed/unterminated/trailing-token
  directives (existing `FORMAT` messages), and CLI missing/empty values (exit
  2, `requires a value` / `requires a non-empty value`; unknown options keep
  exit 2). System headers are not bundled or resolved implicitly. Tests cover
  all four option spellings, shadowing/fallback/nested dirs, quoted-in-angle
  relative resolution, bidirectional include-once, conditional gating, missing
  skip, byte-stability, a real clang-compiled `-I` library with dynamic/static
  two-backend parity, and negative diagnostics/limits. `docs/C_FFI.md`
  §2.1/§9, `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md` (`abi`), `BACKLOG_AUDIT.md` (BA-004),
  `.claude/skills`, `include/anlangc/bindgen.h`, and
  `tests/docs_drift_smoke.py` are synchronized.

- Support bounded integer type casts in bindgen constant expressions
  (`src/ffi/bindgen.c`, `tests/bindgen_smoke.py`, `make bindgen-test` /
  `BINDGEN_OK`): `anlangc bindgen` now evaluates `(TYPE) expr` casts in enum
  member initializers, fixed array lengths, and object-like integer macro
  bodies evaluated in those contexts on the baseline
  `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` target. Casts act as a unary
  prefix with existing precedence and nesting (`(int)3 + 1`,
  `(int)(a + b)`); `(3)` and `(A)` (enum constants/macros) remain
  parenthesized expressions. Supported targets are integer scalars
  (`_Bool`/`bool`, `char`/`short`/`int`/`long`/`long long` signed/unsigned
  combinations with `const`/`volatile` ignored), built-in aliases
  (`int8_t`/`uint32_t`/`uint64_t`/`size_t`/`ssize_t`/`ptrdiff_t`, etc.) and
  integer-scalar typedefs, and complete named or typedef enum types (using
  their underlying integer scalar). Conversions truncate the 64-bit
  two's-complement value to the target width: signed targets sign-extend and
  stay signed, unsigned targets zero-extend and become unsigned, and
  `_Bool`/`bool` maps zero to 0 and non-zero to 1 (unsigned). Results
  integrate with existing unsigned-wins arithmetic, comparisons, ternaries,
  UB checks, and enum/array range checks; casts do not suppress UB inside
  the operand (`(int)(1/0)` still reports division by zero), and `sizeof`
  works inside casts. Casts remain rejected in `#if`/`#elif` (including macro
  bodies expanded there) with the existing `E_UNSUPPORTED`
  `casts are not supported in bindgen constant expressions` diagnostic.
  Rejections are stable: non-baseline targets (`casts require the baseline
  x86-64 SysV target`), non-integer targets including float/double, pointers,
  aggregates, arrays, functions, `void`, and non-integer typedefs (`casts to
  non-integer types are not supported in bindgen constant expressions`),
  `long double`, unknown tags or undeclared types (`unknown type '<tag>' in
  constant expression cast`), tag-kind mismatches, incomplete/opaque or
  in-progress enums (`incomplete enum '<name>' cannot be used in a cast in
  bindgen`), anonymous struct/union/enum forms (`unsupported cast type form
  in bindgen`), missing type/operand/`)`/tag (`FORMAT`), `restrict`/
  `_Atomic`/`_Complex`, and invalid type specifier combinations. Tests
  convert the existing `enum_cast_keyword`, `enum_cast_typedef`,
  `array_expr_cast_length`, and `macro_body_cast` negatives into positives
  while keeping `cond_if_cast` negative; add the full integer
  width/signedness/typedef/enum/nested/binary/ternary/macro-body/array-length
  positive matrix, a real clang-compiled cast C library with
  dynamic/static two-backend parity and runtime checks matching the emitted
  constants/layout, cast-free byte-identical output, non-baseline rejection,
  and the full negative matrix. `docs/C_FFI.md` §2.1/§9,
  `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md` (`abi`), `BACKLOG_AUDIT.md` (BA-004),
  `.claude/skills`, `include/anlangc/bindgen.h`, and
  `tests/docs_drift_smoke.py` are synchronized.

- Support function-like macro defined-ness in bindgen conditionals and
  `#undef` (`src/ffi/bindgen.c`, `include/anlangc/bindgen.h`,
  `tests/bindgen_smoke.py`, `make bindgen-test` / `BINDGEN_OK`): function-like
  `#define NAME(args) ...` macros (with `(` immediately after `NAME`) are now
  recorded in the inclusion-ordered parser macro table with a function-like
  marker instead of being silently skipped. They are never expanded or
  evaluated; they are visible only to `defined NAME`/`defined(NAME)`,
  `#ifdef`/`#ifndef`/`#elifdef`/`#elifndef`, and `#undef` (which clears both
  object-like and function-like entries), respecting position and
  redefinition. Function-like redefinition is always accepted without body
  comparison (last definition wins), malformed parameter lists stay accepted
  as defined function-like macros as long as the name and `(` are present,
  and the shared object-like/function-like namespace resolves to the latest
  definition (object-like to function-like rejects constant-expression use as
  function-like; function-like to object-like evaluates as object-like).
  Object-like validation, evaluation, and diagnostics are unchanged. Using a
  function-like macro in an enum value, fixed array length, macro body, or
  `#if`/`#elif` operand is a stable `E_UNSUPPORTED` rejection:
  `function-like macro 'NAME' is not supported in bindgen constant
  expressions`. Headers without conditionals keep byte-identical `.anlbind`
  output (including HEADER with `GEN_TAG(x)`); headers guarded by
  `#ifdef GEN_TAG` take the defined branch. Tests update
  `macro_function_like_const_expr` and `cond_if_function_like_macro` to the
  new diagnostic and add function-like conditional/undef/redefinition/
  same-name/condition-gated include positives, a real clang-compiled
  function-like-macro conditional C library with dynamic/static two-backend
  parity, and constant-expression/`#if`-operand/malformed-`#ifdef` negatives;
  `docs/C_FFI.md` §2.1/§9, `docs/ANLBIND_FORMAT.md` §3,
  `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md` (`abi`),
  `BACKLOG_AUDIT.md` (BA-004), `.claude/skills` and
  `tests/docs_drift_smoke.py` are synchronized.

- Support bounded `sizeof(TYPE)` in bindgen constant expressions
  (`src/ffi/bindgen.c`, `tests/bindgen_smoke.py`, `make bindgen-test` /
  `BINDGEN_OK`): `anlangc bindgen` now evaluates `sizeof ( TYPE )` in enum
  member initializers, fixed array lengths, and object-like integer macro
  bodies evaluated in those contexts when the baseline
  `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` target is active. Supported
  type names are C scalar specifier combinations (`_Bool`, char/short/int/
  long/long long signed/unsigned forms, `float`, `double`), built-in aliases
  (`int32_t`/`uint64_t`/`size_t`/`ssize_t`/`ptrdiff_t`, etc.) and declared
  typedefs (including array/pointer/complete aggregate/enum typedefs),
  complete named `struct`/`union`/`enum` tags, arbitrary-depth pointers
  (including `void *`, with base or post-`*` `const`/`volatile` accepted and
  ignored, sized 8/8), and fixed/multidimensional arrays whose bounds reuse
  the bounded constant evaluator (nested `sizeof` allowed). The result is an
  unsigned 64-bit value integrated with the existing arithmetic, ternary, and
  enum range checks. Unsupported forms are stable rejections: `sizeof` of
  expressions or non-type parenthesized items, `sizeof(void)`, unknown or
  incomplete/opaque tags and typedefs (even behind a pointer),
  function/function-pointer types and pointer-to-array abstract declarators
  (`unsupported sizeof type form in bindgen`), zero/negative array bounds,
  size overflow, missing parentheses/brackets/`)`, `restrict`, `_Atomic`/
  `_Complex`/`long double`, and non-baseline targets (`sizeof requires the
  baseline x86-64 SysV target`). Conditional directives do not evaluate
  `sizeof`: `#if`/`#elif` (and macro bodies expanded there) keep the existing
  `E_UNSUPPORTED` `sizeof is not supported in bindgen constant expressions`
  diagnostic. The main lexer is untouched and headers without `sizeof`
  produce byte-identical `.anlbind` output. Tests convert the
  `enum_sizeof_expr` and `macro_body_sizeof` negatives into positives and add
  the full scalar/typedef/pointer/array/aggregate/enum/macro/expression
  positive matrix, a real clang-compiled `sizeof` C library with
  dynamic/static two-backend parity and layout checks, sizeof-free byte
  stability, and the complete negative matrix; `docs/C_FFI.md` §2.1/§9,
  `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md` (`abi`), `BACKLOG_AUDIT.md` (BA-004),
  `.claude/skills` and `tests/docs_drift_smoke.py` are synchronized.

- Support bounded conditional compilation in bindgen
  (`src/ffi/bindgen.c`, `tests/bindgen_smoke.py`, `make bindgen-test` /
  `BINDGEN_OK`): header preprocessing now tracks `#if`/`#ifdef`/`#ifndef`/
  `#elif`/`#elifdef`/`#elifndef`/`#else`/`#endif` with a per-file conditional
  stack capped at 64 levels (`E_UNSUPPORTED` `conditional directive nesting
  exceeds limit of 64`). `#if`/`#elif` reuse the bounded integer constant
  expression evaluator with preprocessor semantics: `defined NAME` and
  `defined(NAME)` do not macro-expand the operand and yield 1/0, object-like
  integer macros expand at the current position, and other undefined
  identifiers evaluate to 0 while keeping the same 64-bit signed wrap /
  unsigned-wins arithmetic, character literals, ternary, and UB/sizeof/cast/
  float/string/function-like-call/trailing-token rejections (new stable
  messages for `defined` misuse and `unexpected token after conditional
  directive expression`). Inactive branches skip all text with no parsing,
  diagnostics, quoted-include expansion, or macro events, while still scanning
  nested conditional directives and correctly ignoring `#` inside comments,
  strings/chars and backslash-newline continuations; taken-branch chains keep
  later `#elif`/`#else` inactive, conditionals gate quoted `#include` and
  `#define`/`#undef`, include guards work, and unterminated/stray/duplicate-
  branch/malformed directives are stable `FORMAT` rejections. Conditional
  directive lines are removed from expanded text while preserving active
  segment line mapping (`文件:行:列` for included diagnostics and original line
  numbers at top level); headers without conditionals produce byte-identical
  `.anlbind` output. Tests cover conditional positives (arithmetic/macro
  `#if`, `defined`, `#ifdef`/`#ifndef`, `#elif`/`#elifdef`/`#elifndef`/
  `#else`, nesting, char literals, include guards, condition-gated includes,
  skipped comment/string/char/continuation scanning, included/top-level line
  mapping, a real clang-compiled conditional C library with dynamic/static
  two-backend parity, byte stability of HEADER/AGG/CALLBACK/GLOBALS/ARR
  fixtures) and the full conditional rejection matrix; `docs/C_FFI.md`
  §2.1/§3/§8/§9, `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md` (`abi`), `BACKLOG_AUDIT.md` (BA-004),
  `.claude/skills` and this changelog are synced. System `#include <...>`,
  general/function-like macros and declaration/type-position macro
  substitution remain unsupported.

- Support object-like integer `#define`/`#undef` macros in bindgen constant
  expressions (`src/ffi/bindgen.c`, `tests/bindgen_smoke.py`,
  `make bindgen-test` / `BINDGEN_OK`): header preprocessing now records
  `#define NAME BODY` object-like macros and `#undef NAME` in an
  inclusion-ordered parser table (function-like `NAME(` macros remain skipped
  and unrecorded; identical redefinition is allowed; differing redefinition
  without `#undef` and malformed definitions including missing/invalid names
  and invalid body separators are stable `FORMAT` rejections; empty or
  comment-only object-like bodies (`#define GUARD`) stay accepted and are
  rejected only when used in a constant expression;
  directives inside `#if 0` are still processed unconditionally).
  The bounded integer constant-expression evaluator resolves identifiers that
  are not previously declared enum constants against the macro table active at
  the use position, recursively evaluating the macro body as a full integer
  constant expression with the same grammar, 64-bit signed wrap/unsigned-wins
  rules and UB rejections anchored at the outermost use site; forward
  references and use after `#undef` remain `unknown enum constant`, self/mutual
  recursion and depth beyond 32 are `E_TYPE_INVALID`
  (`macro expansion depth exceeds limit of 32`), and trailing tokens in a
  macro body are `FORMAT` (`unexpected token after macro expansion in constant
  expression`). Macros never substitute declaration/type tokens (macro type
  names stay unknown-type rejections) and the main lexer is untouched so
  pre-existing headers (including function-like macros) produce byte-identical
  `.anlbind` output. Tests cover macro enum initializers, expression array
  lengths/layout checks, quoted-include macros, redefinition/undef rules, a
  real clang-compiled C macro library with dynamic/static two-backend parity,
  the 32/33 depth boundary, and the full macro rejection matrix;
  `docs/C_FFI.md` §2.1/§9, `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`, `.claude/skills`
  and `CHANGELOG.md` are synced.

- Borrow-mut closure aggregate arguments S3b-i slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-agg-arg-test` /
  `tests/closures_borrow_mut_agg_arg_smoke.py`, marker
  `CLOSURES_BORROW_MUT_AGG_ARG_OK`): a direct local aggregate (struct field,
  enum payload or fixed-size array element, including nested aggregates and
  aggregates holding multiple `(borrow-mut NAME)` closures) can now be passed
  by value as a `call` / `call.fn` / `call.closure` / static function value
  (`fnref`/`call.indirect`) argument to a synchronous function. The caller's
  transferred exclusive loans ride on the argument and end when the call
  returns, the aggregate variable is moved (use-after-move is `E_INIT_READ`),
  the caller source is protected by `E_LOAN_CONFLICT` while active and is
  reusable afterwards; the callee consumes the parameter (explicit or scope
  auto-drop), calls the contained closure via field `get`/match/index or
  forwards the aggregate in a chain, and mixed Copy captures plus direct
  closure + aggregate arguments work. `call.trait`/`call.dyn` aggregate
  arguments, callee return/escaping aggregate (`E_REGION_ESCAPE`), unconsumed
  parameter (`E_UNCONSUMED_VALUE`), source conflicts, by-value/shared-borrow
  aggregate captures, single-closure extraction from multi-closure aggregates
  (`E_UNSUPPORTED`) and public `.anh`/C ABI/trait/coro/generic closure
  rejections remain stable. No runtime layout/ABI change, no new runtime
  region/loan instructions or alias attributes; interpreter and LLVM backend
  agree line-by-line, emit-llvm SHA-256 is deterministic and no-closure
  IR/`.anh` bytes are stable. Old aggregate-call rejection cases in the
  S3b-a/b/e/g gates are upgraded to dual-backend positives with true negative
  replacements. `docs/CLOSURES.md`, `docs/ANL_FORMAT.md`, `docs/CORE_IR.md`,
  `docs/VALIDATOR.md`, `docs/LLVM_BACKEND.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, Makefile, CI, `scripts/check_sync.py`,
  `tests/docs_drift_smoke.py`, skills and this changelog are synced.

- Borrow-mut closure match-result S3b-j slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-match-test` /
  `tests/closures_borrow_mut_match_smoke.py`, marker
  `CLOSURES_BORROW_MUT_MATCH_OK`): `match` expressions may now return a
  `(borrow-mut NAME)` closure value moved out of a matched enum/struct/result
  payload binding, extracted via an arm field projection, or built by a
  temporary closure expression. Branch-result exclusive loans are unioned
  into the match hidden result slot and joined temporary/local so the source
  stays exclusively borrowed while the result lives (`E_LOAN_CONFLICT` on
  read/write/move/drop/shared borrow or second exclusive capture), dropping or
  synchronously consuming the result (directly, via `call.fn`, cross-function
  call/parameter or aggregate) ends the loans exactly once and makes the
  source reusable, double drop/use-after-move is `E_INIT_READ`, unconsumed
  result is `E_UNCONSUMED_VALUE`, and return/aggregate escape
  (`E_REGION_ESCAPE`), multi-closure extraction (`E_UNSUPPORTED`), missing
  `alloc`, branch type mismatch, by-value/shared capture and public `.anh`/C
  ABI/trait/coro/generic closure rejections remain stable. Core
  `.anlir` positives/negatives, interpreter/LLVM line-by-line parity with
  ASan/LSan, deterministic emit-llvm SHA-256, no runtime region/loan
  instructions, no illegal alias attributes and no-closure IR/`.anh` byte
  stability are covered. Old match-result rejection negatives in the S3b-a
  and S3b-e gates are upgraded to dual-backend positives with true negative
  replacements. `docs/CLOSURES.md`, `docs/ANL_FORMAT.md`, `docs/CORE_IR.md`,
  `docs/VALIDATOR.md`, `docs/LLVM_BACKEND.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, Makefile, CI, `scripts/check_sync.py`,
  `tests/docs_drift_smoke.py`, skills and this changelog are synced.

- Handle payload borrow captures S3b-h slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-handle-test` /
  `tests/closures_borrow_mut_handle_smoke.py`, marker
  `CLOSURES_BORROW_MUT_HANDLE_OK`): `(borrow NAME)` and `(borrow-mut NAME)`
  closure captures now accept `(own T)` handle locals/value-parameters,
  producing `(ref r0 T)` / `(ref-mut r0 T)` lift bindings over the handle's
  payload `T`; `(shared T)` accepts `(borrow NAME)` -> `(ref r0 T)` while
  `(borrow-mut NAME)` stays `E_TYPE_INVALID [TYPE] cannot mutably borrow
  shared handle`. Capture environment and closure types use the payload `T`
  rather than `(own T)`/`(shared T)`; frontend/check/eval/LLVM borrow the
  handle's payload cell (`load ptr` from the handle local slot in LLVM), with
  no runtime region/loan instructions, no new alias attributes and no
  IR/ABI format change. While the closure is alive, `own.take`, `own.drop`,
  `shared.drop`, moving the handle and conflicting captures/borrows report
  `E_LOAN_CONFLICT`; dropping or synchronously consuming the closure ends the
  loan exactly once and makes the handle reusable. Standard closure rules
  (read-only shared borrow captures, `E_REGION_ESCAPE`, `E_INIT_READ`,
  `E_UNCONSUMED_VALUE`, `E_EFFECT_MISMATCH`, public `.anh`/C ABI/trait/coro/
  generic rejections) remain unchanged. The new gate covers interpreter/LLVM
  line-by-line parity, Core `.anlir` positives/negatives, import rewriting,
  deterministic emit-llvm SHA-256 and no-closure IR/`.anh` byte stability;
  the S3a/S3b-a gates convert their old handle-borrow rejection negatives
  into dual-backend positives and add true rejection replacements, and the
  fuzz corpus gains a positive handle-borrow control plus a loan-conflict
  negative. `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`, Makefile,
  CI, `scripts/check_sync.py`, skills and this changelog are synced.

- Outer closure move capture of mutable-borrow closure aggregates S3b-g slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-outer-agg-test` /
  `tests/closures_borrow_mut_outer_agg_smoke.py`, marker
  `CLOSURES_BORROW_MUT_OUTER_AGG_OK`): an outer closure can now move-capture a
  direct local aggregate (struct field, enum payload or fixed array element,
  including nested struct-in-struct values) whose type contains `(borrow-mut
  x)` closures via `(captures (move h))`. The aggregate's transferred
  exclusive loans ride on the outer closure value (frontend `borrowed_sources`
  transfer and validator `capture.env (move P)` cap-loan carriers), are
  enforced against reads/writes/drops/shared borrows and second exclusive
  captures of the sources while the outer closure is alive, and end exactly
  once when the outer closure is dropped or consumed across a synchronous
  call, after which the sources are reusable. The outer lift body calls the
  contained closure through the struct field (`(call.fn (get h f))`, repeated
  calls supported), outer closures can be stored back into local aggregates
  and extracted, and mixed Copy/move captures plus import rewriting keep
  dual-backend line-by-line parity with no runtime region/loan instructions
  and no new alias attributes. Stable rejections keep by-value/shared-borrow
  capture of such aggregates, aggregate call arguments, outer closure return
  escape, lift-body aggregate move capture, `set` into owned capture slots,
  move-out extraction (`get`/`match`/slice deref) from move captures (a new
  frontend guard also rejects non-Copy deref move-outs through slice/index
  bindings rooted in any move capture), double drop, use-after-move and
  unconsumed values; Core `.anlir` positives/negatives, ASan/LSan and
  deterministic emit-llvm/no-closure byte stability are covered. The S3b-a and
  S3b-e gates convert their old aggregate move-capture rejection negatives
  into dual-backend positives and add by-value/shared-borrow replacement
  negatives; `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`, Makefile,
  CI, `scripts/check_sync.py`, skills and this changelog are synced.
- Offline C header bindgen integer constant expressions for enum member values
  and fixed array lengths (ABI-01 / issue #109; `src/ffi/bindgen.c`,
  `tests/bindgen_smoke.py`): `anlangc bindgen` now evaluates a bounded,
  deterministic subset of C integer constant expressions in enum member
  initializers and array lengths — integer literals (decimal/hex/octal with
  `u`/`U`/`l`/`L` suffixes), character literals with escapes (zero-extended
  byte values), parentheses, unary `+`/`-`/`~`/`!`, binary
  `*`/`/`/`%`/`+`/`-`/`<<`/`>>`/`<`/`<=`/`>`/`>=`/`==`/`!=`/`&`/`^`/`|`/
  `&&`/`||`, the ternary `?:`, and references to previously declared enum
  constants (same enum earlier members and earlier enums; unknown, forward
  and self references are stable `E_TYPE_INVALID` rejections). Evaluation
  uses 64-bit two's-complement values with defined wrap-around for signed
  arithmetic, the usual-arithmetic-conversion rule simplified to "unsigned
  wins" (`u`/`U` suffix or magnitude above `INT64_MAX` makes a literal
  unsigned), and the `.anlbind` format is unchanged because computed integer
  values are stored as before; enum values are still range-checked against
  the underlying type and array lengths must still be positive. Runtime UB is
  rejected with stable diagnostics: division/modulo by zero, `INT64_MIN / -1`,
  shift counts outside `[0, 63]` and left shifts of negative values report
  `E_TYPE_INVALID`; `sizeof`, casts, assignment/comma forms, floating-point
  and string literals report `E_UNSUPPORTED`; nesting beyond 64 levels
  reports `FORMAT`; evaluation is bounded and deterministic. The main header
  lexer is untouched, so `.anlbind` output for previously accepted headers is
  byte-identical. `tests/bindgen_smoke.py` converts the
  `enum_expression_value` negative into positive coverage (operator/
  precedence/char-literal/cross-enum/ternary values and expression array
  lengths with layout checks) and adds rejections for division/modulo by
  zero, out-of-range and negative shift counts, negative left shifts, unknown/
  forward/self enum references, `sizeof`, keyword and typedef casts,
  assignment and comma forms, float/exponent/string/multi-character literals,
  over-deep nesting, missing operands, double operators and invalid literals
  for both enum values and array lengths (`BINDGEN_OK`); `docs/C_FFI.md` §2.1,
  `docs/ANLBIND_FORMAT.md` §3, `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`,
  `.claude/skills`, `CHANGELOG.md` and `BACKLOG_AUDIT.md` are synced.
- Offline C header bindgen local quoted `#include` resolution (ABI-01 / issue
  #109; `src/ffi/bindgen.c`, `include/anlangc/bindgen.h`, `src/main.c`,
  `tests/bindgen_smoke.py`): `anlangc bindgen` now resolves quoted local
  `#include "relative.h"` directives relative to the directory of the including
  header, recursively inlines them in inclusion order, supports nested chains,
  subdirectories and `..`, and applies include-once semantics by canonical
  `realpath` so repeated includes, self-includes and mutual cycles skip already
  expanded files without duplicate declarations or diagnostics. Absolute paths
  are rejected, nesting is limited to 32 levels and total input to 16 MiB with
  stable `E_UNSUPPORTED` diagnostics; missing/unreadable includes report `IO`,
  malformed include syntax reports `FORMAT`, and rejections write no output
  artifact. System `#include <...>` directives, macros and conditional
  directives are still skipped without expansion (quoted includes are
  unconditionally inlined, including inside `#if 0`). Diagnostics in included
  files carry a `file:line:column:` prefix while top-level diagnostics keep
  their original header line/column, and headers without quoted includes emit
  byte-identical `.anlbind` output. `tests/bindgen_smoke.py` adds a clang-built
  include library exercised through `ffi-check`/`ffi-run`/`ffi-emit-llvm` with
  dynamic and static archive links, flattened-header byte identity, cycle and
  system-include checks, depth/size boundaries and include rejection negatives;
  `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`, skills and
  `CHANGELOG.md` are updated.
- Offline C header bindgen global variable declarations (ABI-01 / issue #109;
  `src/ffi/bindgen.c`, `src/ffi/ffi.c`, `tests/bindgen_smoke.py`): `anlangc
  bindgen` now parses file-scope C variable declarations (`extern` optional,
  multiple declarators, tentative declarations without initializer, typedef/
  pointer/struct/union/enum and opaque-pointer types) and emits
  deterministically sorted `(globals (global ID (symbol "c_symbol") (type T)
  (mutable true|false))...)` using lowercase binding IDs. Mutability maps the
  resolved object type's top-level `const` to `mutable false` (including
  `const T`, `T const`, const typedefs, const struct/union/enum and
  `T *const`), while `const T *` pointer objects remain mutable; `static`
  internal-linkage variables and initialized definitions (including
  `extern int g = 1;`) are rejected with stable diagnostics, and array, void,
  by-value opaque/incomplete and function-pointer globals are rejected
  explicitly. Duplicate global IDs/symbols and function/global symbol
  collisions fail in both bindgen and the `.anlbind` parser, which also now
  rejects void/opaque/array/function-pointer global binding types. `make
  bindgen-test` covers a real clang-compiled globals library
  (`extern.global.get`/`set` for mutable scalars, pointers, structs, unions,
  enums, const scalars/pointers/structs/enums, multiple declarators,
  tentative declarations and opaque pointers) through
  `ffi-check`/`ffi-run`/`ffi-emit-llvm` with dynamic and static archive links,
  interpreter/native parity, immutable-write rejections, global metadata
  tamper negatives and the global rejection matrix; `docs/C_FFI.md`,
  `docs/ANLBIND_FORMAT.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md`, skills and
  `CHANGELOG.md` are updated.
- Nested inner mutable-borrow closure S3b-f slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-inner-test` /
  `tests/closures_borrow_mut_inner_smoke.py`, marker
  `CLOSURES_BORROW_MUT_INNER_OK`): an outer `(borrow-mut x)` closure can now
  construct a nested inner closure with `(captures (borrow-mut x))` inside its
  lift body. The inner capture lowers to
  `(capture.env (borrow-mut r (deref %outer_ref)))` (Core `capture.env` loan
  operands now accept `(deref %TEMP)`), creating a temporary exclusive
  reborrow loan keyed to the outer reference temp that transfers through
  `cap_loans`/`local_caps`/`temp_caps` and ends when the inner closure is
  dropped, consumed by a synchronous call, or dropped with a local aggregate.
  Inner closures can be called repeatedly, moved to locals, stored in local
  structs/enums, passed across synchronous functions and imported modules with
  interpreter/LLVM parity and no runtime region/loan instructions or ABI/alias
  attribute changes. While the inner closure is live, reads/writes/reborrows/
  value moves/drops of the outer source report `E_LOAN_CONFLICT`; returning
  the inner closure (directly or in an aggregate) reports `E_REGION_ESCAPE`;
  capturing the inner closure by an enclosing closure (move/borrow/value),
  storing it into an owned outer capture slot via `set`, constructing it from
  non-borrow-mut/shared/copy/move or outer-parameter sources, and shared
  borrows of an outer borrow-mut source are rejected with the stable nested
  capture diagnostic; use-after-drop/double-drop/use-after-move/unconsumed and
  missing outer `alloc` keep `E_INIT_READ`/`E_UNCONSUMED_VALUE`/
  `E_EFFECT_MISMATCH`. The S3b-a, aggregate and nested gates upgrade their old
  inner nested rejection negatives to dual-backend positives and add fresh
  negatives, the nested command matrix locks a new inner-captured-by-outer
  rejection, and docs/CI/check_sync/docs-drift/skill entries are synced.
- Local aggregate storage of mutable-borrow closure S3b-e slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-aggregate-test` /
  `tests/closures_borrow_mut_aggregate_smoke.py`, marker
  `CLOSURES_BORROW_MUT_AGGREGATE_OK`): `(borrow-mut NAME)` closures can now be
  stored in local struct fields, enum payloads and fixed arrays and consumed
  through the aggregate. Exclusive source loans transfer to the aggregate value
  (frontend `borrowed_sources` and validator per-CFG-state `cap_loans`), stay
  enforced while the aggregate is alive, and end when the aggregate is dropped
  or consumed, after which the source is reusable. Supported paths include
  `(get h f)`, struct/enum `match` field bindings and wildcards, fixed-array
  `with-slice-mut`/`with-index-mut` extraction, field `call.fn` and passing a
  field closure to top-level functions, explicit/automatic aggregate drop with
  recursive closure environment release, `set` replacement, branch/loop local
  aggregates, mixed captures, nested outer closures in aggregates and import
  rewriting. Negative cases keep stable diagnostics for source access or a
  second exclusive capture while the aggregate lives, double drop/use after
  move, aggregate return escape (struct/enum/array), extracting one of multiple
  captured closures, by-value/move aggregate captures in closures, aggregate
  call arguments, match/slice result closure escapes and lifted-body nested
  `(borrow-mut x)` construction; Core `.anlir` positives/negatives, dual-backend
  parity, ASan/LSan and deterministic IR/no-closure byte stability are covered.
  The interpreter's `move` now clears the moved source slot to match LLVM
  partial-move drop semantics. S3b-a/S3b-b/S3b-d gates convert their old
  aggregate-storage rejections into dual-backend positives and add replacement
  negatives; `docs/ANL_FORMAT.md`, `docs/CORE_IR.md`, `docs/CORE_TEXT.md`,
  `docs/VALIDATOR.md`, `docs/LLVM_BACKEND.md`, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md`, `scripts/check_sync.py`, CI, docs-drift
  expectations and skill docs are updated.
- Offline C header bindgen aggregates and typedefs (ABI-01 / issue #109;
  `src/ffi/bindgen.c`, `src/ffi/ffi.c`, `tests/bindgen_smoke.py`): `anlangc
  bindgen` now resolves chained `typedef` aliases (scalars, pointers,
  `const` propagation and previously declared structs/unions/enums) to
  canonical `.anlbind` types without leaking aliases, parses named and
  typedef-anonymous `struct`/`union`/`enum` declarations (nested by-value and
  pointer aggregates, self-referential pointers, forward tags emitted as
  `opaque`, C23 explicit enum underlying types, negative/implicit values and
  trailing commas), and emits deterministically sorted `(types (type ...))`
  declarations with computed x86-64 System V `layout-check` size/align/offset
  metadata for the baseline `x86_64-unknown-linux-gnu`/`sysv-amd64-v1` target
  (no C compiler invoked; non-baseline aggregate headers are rejected with
  `E_UNSUPPORTED` rather than fabricating layouts). Unsupported bitfields,
  anonymous nested aggregates, arrays, empty aggregates/enums, duplicate
  fields/enums/typedefs, out-of-range enum values, callbacks, variadics,
  globals and function definitions keep explicit diagnostics; existing
  scalar-only output stays byte-identical. `.anlbind` parsing additionally
  validates enum integer underlying types, enum value ranges/duplicate names,
  duplicate struct/union field names, and allows pointers to self-referential
  or incomplete named types. `make bindgen-test` covers real C library
  build/link (dynamic and static) with `ffi-check`/`ffi-run`/`ffi-emit-llvm`
  dual-backend parity, layout/enum/field tamper rejections, reorder
  determinism and negative cases; docs/C_FFI.md, ANLBIND_FORMAT.md,
  AI_TOOLING.md, LANGUAGE_COMPLETION.md and bindgen.h are updated.

- Offline C header bindgen callback support (ABI-01 / issue #109;
  `src/ffi/bindgen.c`, `tests/bindgen_smoke.py`): `anlangc bindgen` now parses
  C function-pointer typedefs (`typedef R (*cb)(P...);`), typedef alias chains,
  direct callback parameters (`int f(int (*cb)(int), ...)`) and struct callback
  fields (`void (*cb)(int);`), normalizing them to inline
  `(fnptr (params ...) (ret ...))` types in `.anlbind` parameters, fields and
  return types without leaking typedef names. Callback signatures are
  restriction-matched to the existing FFI pipeline: scalar/enum/void/single-
  level pointer parameters and void/scalar/pointer returns, at most 6
  parameters and at most 3 when floating-point parameters are present; variadic
  callbacks, nested function pointers, pointers to function pointers,
  aggregate-by-value parameters/returns, arrays, bitfields and over-limit or
  function-returning-function-pointer forms keep stable `E_UNSUPPORTED`/
  `E_TYPE_INVALID`/`FORMAT` diagnostics. Function-pointer fields contribute
  pointer size/alignment (8/8 on baseline x86-64 SysV) to `layout-check`
  offsets and aggregate size, and generated callback bindings are consumed
  end-to-end by `ffi-check`/`ffi-run`/`ffi-emit-llvm` with real clang-compiled
  C callback libraries (scalar, floating-point, enum and void callbacks plus
  callback-field struct layouts), dynamic and static archive linkage with
  interpreter/native parity and tampered callback-signature/field-offset
  rejections. `tests/bindgen_smoke.py` converts the old callback negatives into
  positives and adds replacement callback boundary negatives while keeping
  `BINDGEN_OK`; `docs/C_FFI.md`, `docs/ANLBIND_FORMAT.md`,
  `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`, `BACKLOG_AUDIT.md` and
  the changelog are updated.

- Offline C header bindgen multi-level pointers and fixed-size arrays
  (ABI-01 / issue #109; `src/ffi/bindgen.c`, `tests/bindgen_smoke.py`,
  `tests/runner.c`): `anlangc bindgen` now parses arbitrary pointer depth in
  typedefs, function parameters/returns, struct/union fields and callback
  parameters/returns, normalizing per-level `const` to `(ptr-const ...)` /
  `(ptr ...)` without leaking typedef names, and parses fixed-size array
  fields, array typedefs, multidimensional/nested arrays and parenthesized
  array-related declarators. Struct/union array fields emit `(array ELEM N)`
  with computed x86-64 System V layout (size `N * sizeof(ELEM)`, element
  alignment, field offsets; baseline pointer size/alignment 8/8); array and
  array-typedef function parameters (including callback parameters) decay to
  element pointers per C rules with element `const` preserved. Flexible,
  zero-length, unspecified, negative and non-literal arrays, pointer-to-array
  types, multidimensional array parameters, array returns, arrays of function
  pointers, arrays of void/incomplete/recursive elements and anonymous
  aggregate array typedefs keep stable `E_UNSUPPORTED`/`E_TYPE_INVALID`/
  `E_FFI_ABI`/`FORMAT` diagnostics. `tests/bindgen_smoke.py` converts the old
  pointer-to-pointer/array negatives into positives and adds real C library
  coverage for nested arrays, pointer/enum/struct element arrays, multi-level
  pointer and const forms, array parameter decay, callbacks with array and
  pointer-to-pointer parameters, dynamic/static linkage with
  `ffi-check`/`ffi-run`/`ffi-emit-llvm` interpreter/native parity, layout/array
  tamper rejections and replacement negative cases; `tests/runner.c` extends
  FFI layout unit checks for nested arrays, `(ptr (ptr ...))`, zero-length
  array and layout mismatch rejection. `docs/C_FFI.md`,
  `docs/ANLBIND_FORMAT.md`, `docs/AI_TOOLING.md`, `docs/LANGUAGE_COMPLETION.md`,
  `BACKLOG_AUDIT.md`, `include/anlangc/bindgen.h` and skill docs are updated.

- Native module `.anh` library dependencies and transitive linking (ABI-02,
  issue #109; `src/abi/dual_abi.c`, `backend/llvm.c`, `main.c`): native
  `.anh` gains an optional deterministic `(deps (dep MODULE (contract ...)
  (codegen ...)))` section and `.anlmeta` gains matching `dep=MODULE:CONTRACT:
  CODEGEN` lines, included in the contract hash (modules without native deps
  keep byte-identical `.anh`/`.anlmeta`). Native module builds (`anh --native`,
  `anh --check`, `anlo`, `build --anl-shared`) now accept `(import "dep.anh"
  ...)` when the dependency `.anlo`/`.anla`/`.anl.so` exists and validates
  module/ABI/contract/codegen/export/dep metadata; `anh --check` and
  consumers resolve direct and transitive dependencies from metadata
  (including archive `.anla` and directory matching without the dependency
  `.anh` or sources). Static chains keep undefined dependency/guard symbols
  for final linking; dynamic chains link `DT_NEEDED` + `RUNPATH $ORIGIN` and
  reference the dependency ABI guard symbol. Missing, mismatched, tampered,
  ABI-incompatible and cyclic dependencies are rejected; consumer cache
  fingerprints include transitive binary hashes. New gate
  `make native-module-abi-dep-test` (`tests/native_module_abi_dep_smoke.py`,
  marker `NATIVE_MODULE_ABI_DEP_OK`) covers static `.anlo`/`.anla` and dynamic
  `.anl.so` chains, determinism, cache invalidation, negatives and ASan/LSan;
  docs/DUAL_ABI.md, COMPILER.md, AI_TOOLING.md, LANGUAGE_COMPLETION.md,
  BACKLOG_AUDIT.md, CI, sync checks and docs-drift expectations are updated.
- Nested outer closure move capture of mutable-borrow closures S3b-d slice
  (`docs/CLOSURES.md`, `make closures-borrow-mut-nested-test` /
  `tests/closures_borrow_mut_nested_smoke.py`, marker
  `CLOSURES_BORROW_MUT_NESTED_OK`): an outer closure can now capture an
  already-constructed `(borrow-mut x)` closure by `(move f)`, call it via
  `call.fn` inside its lift body, and have `closure.drop`/consuming calls
  recursively release the inner closure environment and end the transferred
  exclusive loan on `x`; the source remains protected by `E_LOAN_CONFLICT`
  while the outer closure lives and is reusable after drop/consume. Covers
  mixed Copy/move capture ordering, branch/loop construction and drop, triple
  move chains, unsafe outer closures, top-level and `call.fn` cross-function
  passing (including callees constructing the outer wrapper), and import
  rewriting with dual-backend parity; inner lift-body `(borrow-mut x)`
  construction, outer/inner use-after-move and double drop, source
  read/write/drop/move/shared-borrow/second-mutable-loan conflicts,
  return/parameter escape (including `.anlir` Core negatives), struct/enum/
  array storage, non-Copy inner capture move-out/capture-as-value and
  by-value/borrow outer captures, missing `alloc`, unsafe call context keep
  stable diagnostics; Core `capture.env (move P)` accepts direct closure
  operands and transfers `cap_loans` to the outer environment, with nested
  borrow-region return escape checked recursively; interpreter/LLVM reuse the
  existing environment layout and recursive drop helpers with no runtime
  format/ABI change, no new alias attributes and deterministic emit-llvm;
  existing S3b-a/S3b-b gates convert the old outer nested-capture negatives
  into dual-backend positives and add replacement negatives while the inner
  lift-body capture negative stays rejected.
- Stage 6 closure fuzz gate `.anh` malformed interface corpus
  (`docs/CLOSURES.md`, `docs/SECURITY_TESTING.md`, `docs/DUAL_ABI.md`,
  `make closures-fuzz-test` / `tests/closures_fuzz_smoke.py`, marker
  `CLOSURES_FUZZ_OK`, seed `0x5EED0F0E`): 92 fixed `.anh` cases (4 accepting
  legacy/native closure-free baselines verifying `check ok`, deterministic
  `emit-llvm`/`lower` and `anh --check`, plus 88 rejects) cover public closure
  types in legacy/native functions/types/enum variants/arrays/consts/trait
  sections, malformed `(closures ...)` segments, wrong version/root/truncated/
  duplicate/unknown sections, malformed types/functions/duplicate or unknown
  fields and malformed consts, and native ABI metadata mismatches
  (`abi`/`layout`/`target`/`compiler-version`/`contract-hash`/`codegen-hash`,
  missing/unknown fields, bad placement, duplicate `(abi ...)`), each via a
  real `.anl` consumer import through `anlangc check` with exit 1, stable
  diagnostic code/message and no IR/binary/cache artifact, plus `anh --check`
  rejection where applicable; 120 fixed-seed mutations over three valid legacy/
  native `.anh` seeds assert no crash/timeout, exit code only `0`/`1`, stable
  diagnostic code on rejects and deterministic IR/lower for accepted cosmetic
  mutants. Also fixes legacy `.anh --check` comparing type entries by the
  `struct`/`enum`/`opaque` kind atom instead of the declaration name, locked
  by the typed legacy baseline; updates stage 6 status, language completion
  matrix notes, AI tooling/skill docs, Makefile help and sync expectations.
- Closure call microbenchmark and binary-size gate stage 6
  (`docs/CLOSURES.md`, `docs/BENCHMARKS.md`, `docs/SECURITY_TESTING.md`,
  `make closures-bench-test` / `tests/closure_bench_smoke.py`, marker
  `CLOSURES_BENCH_OK`): compiles equivalent release `-O2` native programs for
  a static `(fnref ...)` baseline and Copy/move/shared-borrow/mutable-borrow
  capturing closures, times a fixed 5,000,000-iteration loop with in-program
  `std.time.monotonic_ns` across 9 interleaved rounds, verifies matching
  non-empty checksums against a Python reference, gates minimum per-round
  closure/static ratios at `<= 6.0x` with min/median reporting, limits
  binary-size growth to `max(4096, 5% of static)` bytes, asserts deterministic
  rebuild sizes and self-tests synthetic ratio/size/output/rebuild failures;
  does not depend on libasan or interpreter timing and leaves existing `bench`
  and `bench-size` baselines unchanged.
- Mutable-borrow capture reborrow S3b-c slice (`docs/CLOSURES.md`,
  `make closures-borrow-mut-reborrow-test` /
  `tests/closures_borrow_mut_reborrow_smoke.py`, marker
  `CLOSURES_BORROW_MUT_REBORROW_OK`): `(with-borrow NAME BIND BODY)` and
  `(with-borrow-mut NAME BIND BODY)` inside closure bodies now reborrow a
  `(borrow-mut NAME)` capture into temporary `(ref frame T)` / `(ref-mut frame
  T)` loans lowered to Core `reborrow.shared`/`reborrow.mut` plus `loan.end`
  (no runtime region/loan instructions or new alias attributes); scalar and
  struct-field writes through the reborrow are visible to the capture source
  and caller, sequential/branch/loop reborrows, scope-end loan termination,
  direct capture writes after scope exit, cross-function called closures and
  import rewriting work on both backends; conflicting capture reads/writes,
  nested conflicting reborrows, writes through shared views, field-access
  conflicts, reborrow-binding escape (`E_LOAN_END_LIVE_REF`) and non-Copy
  move-out/drop/capture-as-value misuse keep stable diagnostics; Core
  `reborrow.shared` now accepts `(ref-mut ...)` sources, origin-less capture
  reference loans key to the source reference handle, and `.anlir`
  positives/negatives, deterministic emit-llvm, ASan/LSan and no-closure
  IR/`.anh` byte stability are gated.
- Inline import expansion limit removal and low-stack refactor
  (`src/text/anl_imports.c`, `src/text/frontend.c`, `Makefile.win`,
  `docs/MODULES.md`, `docs/WINDOWS.md`, `make import-limits-test` /
  `tests/import_limits_smoke.py`, marker `IMPORT_LIMITS_OK`): removed the
  fixed 64-module, 32-import-per-module and 1024-exported-symbol caps by
  growing module/import/selection/export/signature/associative-name tables
  dynamically; `imp_module` list entries have stable heap addresses, module
  graph dep arrays scale with the import list, and `imp_ctx`/`imp_rew` no
  longer carry multi-megabyte inline arrays. Frontend lowering now keeps its
  `anl_ctx`/`anl_fn_gen` state and top-level const table on the heap instead
  of ~2.5 MiB stack frames, and the 16 MiB Windows PE stack override was
  removed. The new gate covers 70 imported modules, 40 imports in one module,
  1100 exported functions/types/consts, deterministic `run`/`lower` output,
  1 MiB stack execution and cyclic/missing-export invariants.
- Closure fuzz and negative-corpus gate stage 6 (`docs/CLOSURES.md`,
  `docs/SECURITY_TESTING.md`, `make closures-fuzz-test` /
  `tests/closures_fuzz_smoke.py`, marker `CLOSURES_FUZZ_OK`): deterministic
  fixed-seed generation and mutation of closure `.anl` source forms covering
  Copy/move/borrow/borrow-mut/unsafe captures, nested closures, malformed and
  truncated capture/parameter lists, invalid types/effects, oversized
  length/depth boundaries and raw syntax truncation with stable rejection
  diagnostics, no artifacts and deterministic `emit-llvm`/`lower` for accepted
  inputs; malformed Core `.anlir` closure types and
  `capture.env`/`closure.make`/`call.closure`/`closure.drop`/`capture.get`/
  `capture.set` corpus with stable `E_*` rejects and no artifacts; bounded
  valid closure program generator covering dual-backend parity, ASan/LSan
  native runs, deterministic `emit-llvm` SHA-256 and no-closure IR/`.anh`
  byte stability. Other stage 6 items such as closure call benchmarks and
  binary-size gates remain pending.
- Closure interop rejection contract and audit gate S4-a
  (`docs/CLOSURES.md`, `make closures-interop-test` /
  `tests/closures_interop_smoke.py`, marker `CLOSURES_INTEROP_OK`): negative
  contract coverage for closure types in generic templates/functions/type
  actual arguments, coroutine slots/bodies and `thread.spawn` workers,
  FFI/`extern`/`lib.symbol`/`call.fnptr`/`.anlbind`/C ABI/public `.anh`/
  `.anl.so` and malformed `(closures ...)` interface/`.anlir` sections with
  stable diagnostics and no artifacts; source-level internal closure imports
  keep dual-backend parity and ASan/LSan cleanliness, internal closure body
  edits invalidate build caches while public `.anh` bytes stay stable, and
  `closures_codegen` remains reserved/not emitted in 1.0.
- Closure cache fingerprint audit and 1.0 documentation boundaries S4-b
  (`docs/CLOSURES.md`, `make closures-interop-test` /
  `tests/closures_interop_smoke.py`, marker `CLOSURES_INTEROP_OK`): audit
  confirmed `.anlcache` canonical source/import fingerprints and
  `.anlinstcache` template/closure-type-argument keys cover signature,
  capture mode/type (copy/move/borrow/borrow-mut), regions, unsafe safety,
  layout and lift-body changes with no stale-cache or false-hit defect;
  variant tests prove distinct build fingerprints and `.anh` byte stability,
  imported closure edit invalidation, distinct instance keys for concrete
  internal generic closure type arguments, and public-interface/generic
  rejection before stale cache reuse; `closures_codegen` and
  `(closures ...)` remain reserved/not implemented in 1.0.
- std.regex / std.zlib error and span APIs (`docs/STDLIB.md`, `docs/BACKENDS.md`,
  `docs/CONFORMANCE.md`, `docs/OS_BACKENDS.md`, `make regex-test`,
  `make zlib-test`, `make provider-conformance-test`): `std.regex` adds
  `regex_compile_result` / `regex_match_result` types with `compile_result`,
  `match_span` and `matches_span` (byte start/end spans, explicit `no_match`
  and errno error variants, invalid-handle `EBADF`) plus a new
  `regex.match_span` builtin across parser/frontend/checker/validator/
  interpreter/LLVM; `std.zlib` adds `zlib_result` with `compress_result`,
  `decompress_result`, `gzip_compress_result` and `gzip_decompress_result`
  distinguishing valid empty output from failures (`EINVAL` corrupt/invalid,
  `EFBIG` max_out overflow, `ENOMEM`/`EIO`), while legacy APIs keep their
  fallback/empty-string contract and set errno; both modules enforce
  fail-closed provider selection (`ANLANG_REGEX_BACKEND`: `pcre2`/`native` ->
  `ENOSYS`, unknown -> `EINVAL`, Windows `posix` -> `ENOSYS`;
  `ANLANG_ZLIB_BACKEND`: `miniz` -> `ENOSYS`, unknown -> `EINVAL`). Smoke tests
  cover result/error/span/provider/empty-input paths on both backends with
  ASan/LSan preload, and stale module-count docs are reconciled to the actual
  69 modules.
- Owned-string dynamic array `std.strvec` (`make strvec-test` /
  `tests/strvec_smoke.py`, marker `strvec smoke ok`): pure-AnLang `bytes`
  metadata buffer plus independent owned data buffer with
  `new`/`len`/`capacity`/`push`/`get`/`set`/`remove`/`clear`/`free`;
  `push`/`set` copy string bytes (including transient `bytes.as_string`
  views) and `get` returns an independent copy so returned strings survive
  container clear/free; slot capacity clamps to `[8, 1048576]` rounded up to
  a power of two, total string data caps at 16 MiB, tail remove/replace
  reclaims trailing data bytes, and invalid/freed/forged/corrupted handles
  fail safely; dual-backend output parity and ASan/LSan gated.
- Unsafe closure S3c minimal slice (`docs/CLOSURES.md`, `make
  closures-unsafe-test` / `tests/closures_unsafe_smoke.py`, marker
  `CLOSURES_UNSAFE_OK`): captured `(closure (safety unsafe) ...)` types and
  lifts carry safety through frontend, Core type parsing, checker/validator,
  interpreter, LLVM type reconstruction and import rewriting; shared safety
  predicates allow raw pointers only in declarations marked unsafe while safe
  closures keep rejecting rawptr captures; unsafe closure calls require an
  unsafe function or `(unsafe ...)` wrapper (`E_UNSAFE_CONTEXT`), safe/unsafe
  closure mismatches report `E_TYPE_MISMATCH`, runtime closure descriptors keep
  their existing layout, captureless unsafe closures remain `E_UNSUPPORTED`
  instead of becoming `(fn ...)`, and public `.anh`/C ABI/trait boundaries keep
  rejecting closure types; dual-backend parity, ASan/LSan, deterministic IR,
  `.anlir` positives/negatives and no-closure byte stability are gated.
- Cross-function borrow-mut closure passing S3b-b slice (`docs/CLOSURES.md`,
  `make closures-borrow-mut-call-test` /
  `tests/closures_borrow_mut_call_smoke.py`, marker
  `CLOSURES_BORROW_MUT_CALL_OK`): `(borrow-mut NAME)` closures can now be
  passed by value across synchronous function boundaries to top-level
  functions and `call.fn`/`call.closure` targets (including closure
  parameters and `fnref`/`call.indirect` static function values), with the
  callee calling/moving/dropping the consumed closure exactly once; the
  caller keeps the exclusive source loan enforced while the closure is alive
  and may use the source after the consuming call, frontend/validator release
  call argument capture loans for `call.fn`/`call.closure`/`call.indirect`,
  lower Core region metadata and runtime layout are unchanged with no runtime
  region/loan ops or unsupported alias attributes, and remaining S3b gaps
  (return escape, aggregate storage, nested closure captures, lift-body
  move-out/drop/reborrow, own/shared handles, `call.trait`/`call.dyn`
  argument passing, public interfaces) keep their stable diagnostics.
- Mutable-borrow capture closure S3b-a slice (`docs/CLOSURES.md`, `make
  closures-borrow-mut-test` / `tests/closures_borrow_mut_smoke.py`, marker
  `CLOSURES_BORROW_MUT_OK`): local/value-parameter `(borrow-mut NAME)`
  captures in `.anl`/`.anlir`/imports across frontend lowering, Core closure
  and capture-env types (`(regions r0...)`, `(captures (borrow-mut r0 T))`),
  checker/validator, reference interpreter and LLVM backend; environments
  store a pointer to the source with no value copy and no runtime
  `region.open`/`close` or loan instructions, lift bodies bind
  `(ref-mut r0 T)` and `capture.get` yields the mutable reference, exclusive
  static loans track source read/write/move/drop/reborrow conflicts until
  closure drop, and direct calls/moves/drops plus scalar/struct-field writes
  in the constructing function work on both backends; first-slice rejections
  with stable diagnostics cover aggregate storage (cross-function passing was
  later enabled by the S3b-b entry above),
  nested closure capture, lift-body non-Copy move-out/drop/reborrow, shared
  borrow mutation, own/shared handles, public `.anh`/`anhi`, C ABI/FFI,
  generic/trait/coroutine forms and Core source/slot conflicts; dual-backend
  parity, ASan/LSan, deterministic IR, `.anlir` positives/negatives and
  no-closure IR/`.anh` byte stability are gated.
- Shared-borrow capture closure S3a slice (`docs/CLOSURES.md`, `make
  closures-borrow-test` / `tests/closures_borrow_smoke.py`, marker
  `CLOSURES_BORROW_OK`): local/parameter `(borrow NAME)` captures in
  `.anl`/`.anlir`/imports across frontend lowering, Core closure/capture-env
  types (`(regions r0...)`, `(captures (borrow r0 T))`), checker/validator,
  reference interpreter and LLVM backend; environments store a pointer to the
  borrowed source with no value copy and no runtime `region.open`/`close`
  instructions, lift bodies bind `(ref r0 T)` and `capture.get` yields the
  reference, `capture.set` on borrow slots is rejected and static loans track
  source move/drop/rebind conflicts until closure drop or aggregate/call
  release; borrow closure returns/escapes report `E_REGION_ESCAPE
  [REGION] closure escapes captured region ...`; `(borrow-mut ...)`,
  `(safety unsafe)`, field/aggregate borrow syntax, own/shared handle borrow,
  public `.anh`/`anhi` interfaces and generic/trait/coroutine/FFI forms stay
  rejected; dual-backend parity, ASan/LSan, deterministic IR, `.anlir`
  positives/negatives and no-closure IR/`.anh` byte stability are gated.
- Syntax sugar 1.0 contract lock and golden/positive-negative gate
  (`docs/ANL_FORMAT.md`, `docs/CORE_TEXT.md` §4.6/§4.14, `docs/CORE_IR.md`,
  `docs/COROUTINES.md` §6, `docs/CONCURRENCY.md` §13,
  `make syntax-sugar-contract-test` / `tests/syntax_sugar_contract_smoke.py`,
  marker `SYNTAX_SUGAR_CONTRACT_OK`): locks the `match` (function full form),
  `defer` (normal functions), `(coro ...)`/`yield` Copy scalar + `(ret
  (result T))` subset, coroutine `try`, eager `and`/`or` and literal rules;
  documents `result.make-ok`/`result.make-err`/`result.ok-place` and the
  `coro.*` internal ABI appendix; fixes the stale first-class string and
  i128 limitation wording; records the 1.0 open decisions (`result.err`
  payload/error model, owned string coroutines, `defer` inside `coro`,
  coroutine match statement/expression unification, public `coro.*`
  builtins). Golden `.anlir` fixtures (`tests/cases/syntax_sugar_*.anlir`)
  are checked for deterministic lowering, validator consumption and
  interpreter/native parity; positive and stable-rejection cases run across
  both backends plus the sanitized compiler.
- Copy-capture closure S1 vertical slice (`docs/CLOSURES.md`, `make
  closures-copy-test` / `tests/closures_copy_smoke.py`, marker
  `CLOSURES_COPY_OK`): `(closure ...)` expressions with explicit
  `(captures ...)`, safe Copy-by-value captures and zero-capture closures
  normalized to Copy `(fn ...)` values interoperable with `(fnref ...)`;
  independent `ANL_SEM_CLOSURE` and Core `(closure ...)` type, internal
  `(capture-env (copy T)...)` lift environment, and Core instructions
  `capture.env`, `capture.get`, `capture.set` (diagnosed `E_UNSUPPORTED` in
  S1), `closure.make`, `call.closure` (borrowed/repeatable) and
  `closure.drop` across frontend lifting, import rewriting, parser, checker,
  validator, reference interpreter and LLVM backend with deterministic
  `anl_closure_<module>__<id>` lift symbols, `alloc` construction effect,
  call-site effect propagation, aggregate/control-flow/pass/return escape,
  explicit drop and no-closure IR/`.anh` byte stability. Unimplemented S2-S4
  forms in S1 (`move`/`borrow`/`borrow-mut` captures, mutable
  capture/`capture.set`, `(safety unsafe)`, regions, generic closures,
  trait/coroutine/FFI/export C and public `.anh` closure types) were rejected
  with stable `E_UNSUPPORTED` / `E_TYPE_INVALID` / `E_TYPE_MISMATCH`
  diagnostics; `.anh`/`anhi` exclude internal lift symbols and duplicate
  dual-backend/ASan/LSan checks run in CI.
- Owned-capture and mutable-state closure S2 slice (`docs/CLOSURES.md`, `make
  closures-move-test` / `tests/closures_move_smoke.py`, marker
  `CLOSURES_MOVE_OK`): `(move NAME)` captures of Copy, non-Copy, `own` and
  nested closure values across frontend lifting, import rewriting, Core
  `(capture-env ... (move T)...)` parsing/checking/validation, reference
  interpreter and LLVM backend; `(set NAME EXPR)` reinitializes owned capture
  slots with old-value drop and `capture.set`/`capture.get` move-out/restore
  semantics; reverse-order capture drop and env free (including nested/array
  `own` release once), explicit rejects for post-move use/drop, repeated
  drop, unconsumed closures, moving/dropping owned captures out of bodies,
  copy-capture mutation and slice-still-unsupported borrow/borrow-mut, unsafe,
  region, generic, trait, coroutine, FFI, export C and public `.anh` forms;
  dual-backend/ASan/LSan parity, deterministic IR, reverse-drop IR assertion
  and no-closure IR/`.anh` byte stability.

### Fixed

- Interpreter `(drop place)` now treats an already-moved/uninitialized place slot
  as a no-op instead of failing with `E_INIT_READ`. This restores the
  `deref-noncopy-test` `region_ref_move` case after S3b-e began clearing source
  slots on `(move ...)` for partial-move/drop parity with the LLVM backend:
  moving a non-Copy aggregate out through `(deref ref)` still clears the
  borrowed storage so later drops do not double-drop, while the enclosing
  scope's drop of the moved-from local remains valid and matches native output.

### Changed

- Standard-library evidence CI timeout and stale commit cells
  (`.github/workflows/ci.yml`, `docs/evidence/STDLIB_EVIDENCE.md`,
  `tests/stdlib_evidence_smoke.py`, `audit/backlog/STDLIB_EVIDENCE.md`):
  moved the `make stdlib-evidence-test` dashboard gate and the refresh
  3/4 honesty gates out of the 30-minute gates shard 1 into a dedicated
  `stdlib-evidence` job with `timeout-minutes: 60` and its own build, raised
  the gates shard timeout to 45 minutes, and kept every existing gate command
  in the workflow; refreshed stale per-module commit cells for `std.regex`
  (`b9bac68`), `std.strvec` (`ad676fc`) and `std.zlib` (`b9bac68`) so
  non-shallow dashboard validation passes without weakening commit checks.
- LANG-02 mutable-global rejection (`docs/ANL_FORMAT.md` §1/§7,
  `docs/CORE_IR.md` §3.1, `docs/VALIDATOR.md` §2, `docs/DIAGNOSTICS.md`,
  `make top-level-const-test` / `tests/top_level_const_smoke.py`): top-level
  and function-level `(var ...)`, `(global ...)`, `(static ...)` and
  `(mutable ...)` forms are rejected uniformly with `E_UNSUPPORTED [ANL]`
  (`mutable global declarations are not supported in AnLang 1.x`) across the
  `.anl` frontend, import rewriting (including imported modules, previously
  dropped) and Core `.anlir` parsing/checking, with no output artifacts;
  compile-time `(const ...)`, functions, coroutines and explicit FFI extern
  globals are unchanged; 1.x provides no restricted mutable global, atomic
  global or TLS option.
- Coroutine boundary hardening (`docs/COROUTINES.md` §1/§4-§6,
  `docs/ANL_FORMAT.md` §3.2, `docs/CORE_TEXT.md` §4.14,
  `docs/CONCURRENCY.md` §13, `make syntax-sugar-contract-test`):
  `defer` inside a coroutine is explicitly rejected with
  `E_UNSUPPORTED [TYPE] defer is not supported inside coro` (check/run/
  emit-llvm/build/native-run agree, no IR/artifact; cleanup semantics remain
  post-1.0); generated `NAME_new`/`NAME_next`/`NAME_done`/`NAME_free`
  conflicts with user functions or another coroutine are rejected during
  expansion as `FORMAT [SYNTAX] duplicate function name` and the module
  signature table is no longer silently overwritten; capture-slot/internal
  naming conflicts reject duplicate parameters, parameters/locals/loop
  variables/pattern bindings colliding with top-level constants, and
  exhausted internal-name prefixes (`coro_`/`coro1_`..`coro15_`) with stable
  diagnostics; coroutine implementation limits (512 states/256 slots/32
  params plus 1024 env entries/64 match branches/320 linear vars/64 pattern
  bindings, source `CORO_MAX_*`) are documented with source/test evidence and
  1.0 explicit rejections vs post-1.0 items are separated.
- Coroutine contract boundary sync and negative coverage (`docs/CORE_TEXT.md`
  §4.14, `docs/COROUTINES.md` §2.1/§6, `docs/ANL_FORMAT.md` §3.2,
  `docs/LANGUAGE_COMPLETION.md`, `make coro-string-test` /
  `tests/coro_string_slots_smoke.py`, `make syntax-sugar-contract-test` /
  `tests/syntax_sugar_contract_smoke.py`): documents that moved-out owned
  string slot views are retained on a process-level `atexit` list until
  process exit with no per-get reclaim (long-loop growth is a 1.0 pending
  boundary), adds a dual-backend/sanitized cleanup-boundary case locking
  view validity after replace/done/free plus repeated get/set and exit
  cleanup, and adds a nested result-in-enum refutable coroutine statement
  match rejection case.

## [0.2.0] - 2026-12-23

### Added

- AnLang CI workflow's stdlib job now runs `(cd compiler && make sanitize)`
  (ASan/UBSan) after functional/stdlib tests; CI-ANLANG-SANITIZERS stays
  `failed` in the release-readiness matrix until a real archived GitHub run
  on the updated workflow supplies evidence.
- Benchmark baseline gate: refreshed the stale initial-migration baseline
  after investigating the CI `anlang/clang compile_ms` failure (the benchmark's
  imported stdlib expanded Core/LLVM IR grew ~2.3x and compiler validation
  features were added; same-host old-vs-new measurements are documented in
  `docs/BENCHMARKS.md`). `tests/bench/run_bench.py` now normalizes `compile_ms`
  against the same-run `c/clang` compile reference (`compile_reference`) before
  applying the 3x/+5ms tolerance, and `bench-update` preserves baseline rows
  for toolchains unavailable on the updating host.
- Stabilized timing-sensitive smoke gates for slow CI runners without
  weakening assertions: hash CRC interpreter runs (`hash_crc16_cdma_gsm`,
  `hash_crc32c`, `hash_crc8_dvb_sae`) keep fixed/short vectors within a bounded
  processed-byte budget while the Python reference and native runs still verify
  every case including the multi-kilobyte stress vectors; `tls_server_smoke`
  retries the client until the server listens (bounded 20s deadline) with
  bounded server timeouts; `net_unix_smoke` peer threads use 30s bounded
  deadlines/timeouts; `async_anio_smoke` keeps the cancel-io listener open and
  accepts both interpreter and native connections instead of expiring while
  the client starts. `docs/CONCURRENCY.md` now documents the `async.wake_new`/
  `async.wake`/`async.stop`/`async.stopped`/`async.wake_close` eventfd API in
  section 14, and `docs/CONFORMANCE.md`/`docs/LANGUAGE_COMPLETION.md` reflect
  the implemented cross-thread wake/stop slice.
- Unicode test gates are now independent of the host Python `unicodedata`
  version (Python 3.12 ships UCD 15.0 while Python 3.14 ships UCD 16.0):
  `tests/unicode_grapheme_smoke.py` derives NFC/NFD/canonical decomposition
  from the vendored `UnicodeData`/`CompositionExclusions` 16.0.0 files and
  `tests/unicode_wordbreak_smoke.py` derives category/East_Asian_Width/case
  folding from the vendored `UnicodeData`/`EastAsianWidth`/`CaseFolding` 16.0.0
  files, keeping identical UCD 16 expectations on both Python versions.
  `docs/STDLIB.md`/`anlang/docs/STDLIB.md` links to compiler-only docs now use
  absolute AnLangCode URLs so the AnLang docs link check passes in the
  submodule checkout.
- Release stabilization: `docs/evidence/windows/win-packaging/console.png` moved
  to `docs/assets/evidence/win-packaging-console.png` so the text-only CI
  evidence tree validates; `Makefile.win` now exposes a `win-dist` target that
  invokes `scripts/win_package.sh`, its duplicated `anl_module_runtime.o`
  archive/link entry was removed to fix multiple-definition link errors, and
  packaging/readiness gates assert unique `RT_OBJ`/`LIB_SRC` entries and
  `PKG-003` passed status.
- Closure and capture design specification: new `docs/CLOSURES.md` defines
  `(closure ...)` expression/type syntax with explicit `(captures ...)` lists
  (Copy-by-value capture for Copy types and explicit `(move NAME)`,
  `(borrow NAME)` and `(borrow-mut NAME)`), ownership and exactly-once release
  rules, mutable capture rules, region/lifetime/`own` interaction, effect and
  `unsafe` propagation, interaction with `(fnref NAME)`/`call.fn`/generics/
  trait method values/coroutines/FFI, optional `.anh`/incremental-hash and
  `closures_codegen` cache-key contract, stable error-code/negative-case
  tables, staged implementation roadmap with per-stage gates, and a risk/sync
  checklist. `docs/ANL_FORMAT.md` and `docs/LANGUAGE_COMPLETION.md` link to
  the specification while keeping the documented "no closure syntax" gap.
  New `make closures-spec-test` (`tests/closures_spec_smoke.py`, marker
  `CLOSURES_SPEC_OK`) validates required sections/keywords/error codes/roadmap
  headings and relative links, syncs Makefile/CI/AI_TOOLING/check_sync/STDLIB
  copies, asserts the current compiler's stable rejections for closure-like
  `.anl`/`.anlir`/import forms (exit code 1, no artifacts/crash, `--json` and
  command matrix), and runs static function value, borrowed-region and
  aggregate function value boundary baselines on the reference interpreter and
  LLVM native backend with ASan/LSan. No compiler `src/` behavior is changed;
  the closure feature itself remains unimplemented, and `docs/STDLIB.md` /
  `anlang/docs/STDLIB.md` stay byte-identical with the MCP stdlib module count
  unchanged.
- Variadic FFI callback arguments: exported C function pointers passed after
  `...` in variadic FFI calls are now accepted by the checker and executed
  end-to-end. Per x86-64 System V, callback arguments occupy GP or stack slots
  (never SSE registers), receive independent reference-interpreter trampoline
  slots, count toward the existing 16-callback-per-call limit, and keep C
  default argument promotions and `%al` SSE register counts correct when mixed
  with narrow integers, booleans, floats/doubles and pointers. The reference
  interpreter derives the callback signature from the exported function,
  rejects unsupported callback signatures (aggregate/nested function pointer
  or over-limit common callback forms) before touching the C target with
  `E_UNSUPPORTED` (`reference interpreter ...`), and still rejects non-callback
  invalid variadic argument types with `E_TYPE_MISMATCH`. The LLVM backend
  emits the explicit variadic call with `ptr` callback arguments. New
  `make variadic-callbacks-test` (`tests/variadic_callbacks_smoke.py`, marker
  `VARIADIC_CALLBACKS_OK`) covers single/two/mixed variadic callbacks, promoted
  float arguments with callbacks, the 8/9-argument SSE count boundary, stack
  callback passing, dynamic `lib.symbol`/`call.fnptr`, negative signature/type
  and 17-callback cases, interpreter-vs-clang parity, emit-llvm determinism,
  and ASan/LSan. `tests/ffi_union_varargs_smoke.py` replaces its old
  check-time rejection with dual-backend variadic callback coverage and new
  negatives; docs (`docs/C_FFI.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/ANL_FORMAT.md`, `docs/AI_TOOLING.md`), Makefile, CI,
  `.claude/skills/anlang-dev/SKILL.md` and `scripts/check_sync.py` are synced,
  while `docs/STDLIB.md` and `anlang/docs/STDLIB.md` remain byte-identical and
  unchanged.

- Non-Copy `(deref R)` move semantics vertical slice: `(deref R)` on
  non-Copy aggregate values (structs, enums, string-containing values and
  array elements, including generic instantiations) now lowers to a move out
  of the referenced place through mutable references (`with-borrow-mut`,
  `with-slice-mut`/`with-index-mut`, formal `(ref-mut r T)` parameters and
  `reborrow.mut` chains) while Copy pointees keep copy semantics. The checker
  rejects moves out of shared/immutable references and shared payloads with
  the existing `E_TYPE_INVALID` messages and direct non-Copy `(copy (deref
  ...))` is a normal Copy-type error; the validator tracks moved deref places
  so use-after-move, double deref-move and conflicting loans report stable
  `E_INIT_READ`/`E_LOAN_CONFLICT` diagnostics, and borrowed source locals are
  no longer auto-dropped. The interpreter preserves moved aggregate values and
  the LLVM backend loads the aggregate and zero-initializes droppable move
  sources. New `make deref-noncopy-test` (`tests/deref_noncopy_smoke.py`,
  marker `DEREF_NONCOPY_OK`) covers positive/boundary/negative cases,
  interpreter/native parity, ASan/LSan, sanitized IR/UBSan and sanitized
  compiler checks; docs (`docs/ANL_FORMAT.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/LLVM_BACKEND.md`, `docs/AI_TOOLING.md`, `docs/DIAGNOSTICS.md`,
  `docs/GENERICS.md`), Makefile, CI and `scripts/check_sync.py` are synced.
- Native ABI v1 source imports for native modules: `anh --native`, `anlo`
  and `build --anl-shared` now accept `(import ...)` of pure AnLang stdlib
  modules (`std/string.anl`, `std/io.anl`) and ordinary `.anl` source modules
  (including transitive imports), compiling imported code into the root module
  as internal/hidden code with no unresolved imported symbols. `.anh`
  interfaces emit only root public declarations (import-free modules remain
  byte-identical), `anh --check` and contract hashes still validate, and
  coroutines, public generics, public traits and native `.anh` interface
  imports remain rejected with stable diagnostics. Effect/unsafe violations
  across imports are enforced by the checker. New
  `make native-module-import-test` (`tests/native_module_import_smoke.py`,
  marker `NATIVE_MODULE_IMPORT_OK`) covers positive stdlib/source imports
  consumed via `.anh` + `.anl.so` typed loader with interpreter/native parity,
  ELF `readelf -d`/`nm -D` hidden-symbol checks, unknown module, contract
  mismatch, missing `libanlangrt.so.1`, boundary cases and ASan/LSan runs. Also
  fixes validator scanning of `(repr c)` struct annotations when checking
  named-type return values (including imported structs). Docs
  (`docs/DUAL_ABI.md`, `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically), Makefile, CI
  and `scripts/check_sync.py` are synced.
- BA-005 trait/impl stage 2C `.anh` contract hashes and instance-cache
  invalidation: optional `.anh` `(traits ...)`/`(impls ...)` sections now carry
  deterministic `(contract-hash "<sha256>")` and `(codegen-hash "<sha256>")`
  fields (contract covers trait method signatures/associated items/supertraits
  and impl generic headers/signatures/associated bindings; codegen additionally
  covers trait default method bodies; impl method bodies remain excluded).
  `anh --check` and build-time imported sibling `.anh` comparison reject
  tampered, missing, or malformed hash fields and detect trait method
  signature, default body, impl method signature, and generic impl header
  changes. Trait/impl fingerprints fold into native instance cache keys
  (`traits_contract`/`traits_codegen`/`impls_contract`/`impls_codegen`) and
  `.anlcache` build fingerprints so impl method body edits reuse instance keys
  and manifests byte-identically while trait/impl contract changes invalidate
  `.anlcache`/instance-cache outputs; trait-free modules keep byte-identical
  `.anh`/cache output and native ABI still rejects public trait/impl exports.
  New `make traits-instcache-test` (`tests/traits_instcache_smoke.py`, marker
  `TRAITS_INSTCACHE_OK`) covers positive reuse, negative contract mismatches,
  `anh --check` rejection, deterministic SHA-256 across runs, dual-backend
  parity, sanitized compiler/ASan/LSan checks, and docs/Makefile/CI/check_sync
  sync; docs (`docs/TRAITS.md`, `docs/ANL_FORMAT.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/GENERICS.md`, `docs/AI_TOOLING.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically) updated.

- `std.strmap` arena slot storage (`docs/STDLIB_MEM.md` stage 10(d2)): the
  slot array lives in 1–2 `std.mem` arena segments (one segment through
  524288 slots; two 16 MiB segments at 1048576 slots with the second arena
  handle in header offset 56), preserving the 64-byte outer header, the
  independent keys buffer, the public API and existing smoke output. `valid`
  checks arena magic/version/capacity/length via `std.mem`, requires the arena
  payload capacity to match `seg_payload(cap)`, rejects forged or duplicate
  segment/key handles, and requires a live keys buffer with matching
  `keylen`; `rehash` rolls back the header on failed commit and
  `clear`/`zero_segments` pre-check segment capacity and keys liveness so
  failure paths do not partially modify state. `make strmap-test` now also
  runs `tests/strmap_arena_smoke.py` (marker `STRMAP_ARENA_OK`; standalone
  `make strmap-arena-test`) covering single/two-segment boundaries,
  `32 + local*32` slot offsets, forged/corrupted headers and failure atomicity
  on interpreter and native backends with ASan/LSan. Docs (`docs/STDLIB.md`
  and `anlang/docs/STDLIB.md` byte-identically, `docs/STDLIB_MEM.md` §13.6,
  `docs/AI_TOOLING.md`), Makefile, CI, `scripts/check_sync.py` and the
  evidence dashboard are synced.
- HTTP/2 cleartext (h2c) framing and connection layer: new pure-AnLang
  `std.http2_h2c` module built on `std.http2` and `std.net` with strict frame
  encode/parse (DATA/HEADERS/CONTINUATION/PRIORITY/RST_STREAM/SETTINGS/PING/
  GOAWAY/WINDOW_UPDATE/unknown), maximum frame-size and stream-id validation,
  SETTINGS ACK, PING echo, flow-control windows, connection state queries,
  synchronous loopback client/server requests (headers/body/trailers) and
  bounded I/O deadlines; new `make http2-frames-test`
  (`tests/http2_frames_smoke.py`, marker `http2 frames smoke ok`) runs pure
  checks, loopback exchanges and raw-wire negative scenarios on interpreter
  and native backends. Docs (`docs/STDLIB.md` dual copy, `docs/AI_TOOLING.md`,
  skills, MCP description, READMEs, evidence counts) updated.
- Nested pattern matching vertical slice: `match` now supports arbitrary
  nested refutable patterns inside enum payloads, `result` ok payloads and
  struct fields (`(some (some v))`, `(ok (some x))`, nested literals,
  result-of-result, enum/result/struct combinations) with structural
  exhaustiveness and duplicate/unreachable diagnostics via a pattern-matrix
  analysis. Lowering dispatches nested tests through branch-guarded blocks so
  inactive variant/err payload projections are never evaluated, and adds a
  Core `(result.ok-place PLACE)` place projection across parser/checker/
  validator/interpreter/LLVM backends (plus `result.is-ok` place operands).
  Existing `tests/pattern_match_smoke.py` negative expectations that asserted
  nested patterns were rejected are upgraded to malformed/type-mismatch
  contracts; new `make pattern-match-nested-test`
  (`tests/pattern_match_nested_smoke.py`, marker `PATTERN_MATCH_NESTED_OK`)
  covers positive/negative/boundary cases, dual-backend parity, non-Copy
  payloads, lowered binding types, ASan/LSan, docs/Makefile/CI/check_sync and
  STDLIB dual-copy sync. Docs (`docs/ANL_FORMAT.md`, `docs/COROUTINES.md`,
  `docs/CORE_IR.md`, `docs/LLVM_BACKEND.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/AI_TOOLING.md`) updated; coroutine `match` keeps its existing
  irrefutable nested payload restriction with stable diagnostics.
- Owned coroutine string slots: `(coro ...)` with `(ret (result string))`
  and `(yield string)` now supports `string` parameters, locals, `let`/`set`,
  `yield`, `return`, `(result.ok ...)`/`(result.err (result string))` and
  `(try ...)` payloads stored across yields alongside Copy scalar slots,
  while scalar coroutines keep the existing `E_UNSUPPORTED` Copy-scalar-only
  surface. `coro.new_typed` accepts descriptor `'s'` (type code 11,
  `slot_type` returns 12, width 16, align 8, deterministic layout) and
  `coro.slot_set_typed`/`coro.slot_get_typed ... string` copy-in/move-out
  runtime-owned string buffers with cleanup on replacement, `set_done true`
  and `coro.free` plus process-exit cleanup (`E_INIT_READ use of moved local`
  enforces linear moves, including across yield; read-only `str.*`/`print*`
  borrow). LLVM lowers string typed slots to `@anl_coro_slot_get_string` /
  `@anl_coro_slot_set_string` with the shared `%anl.coro.state` /
  `%anl.coro.slot` layout. New `make coro-string-test`
  (`tests/coro_string_slots_smoke.py`, marker
  `CORO_STRING_OK: positive/boundary/negative/parity/sanitized counts`)
  covers positive, boundary (empty/1 KiB), runtime negative (mixed-type,
  invalid descriptor code/length, out-of-range, double free, freed handles)
  and compile negative cases, imported string coroutines, LLVM IR checks,
  interpreter/native line-by-line parity and ASan/LSan-clean sanitized
  compiler/native runs; docs (`docs/COROUTINES.md`, `docs/ANL_FORMAT.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), Makefile, CI and
  `scripts/check_sync.py` are synced.
- `std.async` cross-thread wake/stop vertical slice: `async.wake_new` /
  `async.wake` / `async.stop` / `async.stopped` / `async.wake_close`
  builtins (frontend, check, validator, evaluator, LLVM backend and
  `runtime/anl_async_runtime.c/.h`) plus `std.async` thin wrappers. A
  process-global bounded 256-slot generation-checked wake handle table binds
  eventfd handles to loop-owning threads, while loop handles stay thread-local
  (interpreters add logical thread scopes so spawned workers still observe
  foreign-thread `EBADF`). `wait` can be woken/stopped within bounded time on
  epoll and io_uring providers; stop is idempotent, wake after stop is
  accepted, closed/forged/foreign-thread handles return stable
  `false`/`0`/`-1` with `errno=EBADF`, and the anio provider keeps existing
  behavior with explicit `errno=ENOSYS` for the new wrappers. New
  `make async-wakeup-test` (`tests/async_wakeup_smoke.py`, marker
  `ASYNC_WAKEUP_OK`) covers positive wake deadlines, timeout/double-stop/
  wake-after-stop boundaries, handle invalidation, foreign-thread scope,
  anio provider, negative diagnostics, interpreter/native parity and
  sanitized ASan/UBSan/LSan interpreter and native IR runs. Docs
  (`docs/CONCURRENCY.md`, `docs/ANL_FORMAT.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/AI_TOOLING.md`, `docs/STDLIB.md` and `anlang/docs/STDLIB.md`
  byte-identically), Makefile, CI, `scripts/check_sync.py`, skills and this
  changelog are synced.

- Reference interpreter FFI multi-callback support: a single FFI call now accepts
  up to 16 callback arguments (previously one), assigning each callback argument
  an independent trampoline slot so same-signature, mixed-signature, stack-passed,
  repeated and duplicate exported callbacks dispatch to the right AnLang
  functions. Callback slots are saved/restored across nested/reentrant FFI calls,
  including dynamic `lib.open`/`lib.symbol`/`call.fnptr` paths; native LLVM output
  remains parity-matched line-for-line. Calls with more than 16 callbacks or an
  unsupported callback signature are rejected before touching the C target with
  `E_UNSUPPORTED` (`reference interpreter ...`), and second-callback signature
  mismatches are rejected by the checker with `E_TYPE_MISMATCH`. New
  `make ffi-multi-callback-test` (`tests/ffi-multi-callback_smoke.py`, marker
  `FFI_MULTI_CALLBACK_OK`) covers positive/negative/boundary cases,
  interpreter-vs-clang parity, emit-llvm determinism and ASan/LSan; docs
  (`docs/C_FFI.md`, `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically), Makefile, CI,
  skills, `scripts/check_sync.py` and existing FFI smoke expectations are synced.
- BA-005 trait objects stage 8E `.anh` contract, ABI version gate and cache invalidation:
  canonical `.anh` interfaces optionally emit `(trait-objects (abi-version 1) (vtables ...))`
  only for modules exposing trait objects or method values, with lexical trait
  vtable order, supertrait depth-first slot order plus declaration order, contiguous
  slot indices, receiver/effects/return canonical SHA-256 short digests, and no
  impl bodies or private symbols. `anh --check`, build sibling `.anh` checks and
  `.anh` imports reject incompatible ABI versions with
  `E_FFI_ABI [FFI] unsupported trait object ABI version N (expected 1)`, malformed
  sections with `E_TYPE_INVALID [INTERFACE] malformed trait-objects section: ...`,
  and contract changes with `trait object contract mismatch for Trait`, exiting 1
  without artifacts/cache; contract changes invalidate incremental build cache
  fingerprints. Trait-object-free and static-trait `.anh` output remains
  byte-identical and deterministic. New `make traits-object-abi-test`
  (`tests/traits_object_abi_smoke.py`, marker `TRAITS_OBJECT_ABI_OK`) covers ABI
  version/malformed/tamper rejection, slot order/digest determinism, round-trips,
  cache invalidation, dual-backend execution and doc sync. Docs updated:
  `docs/TRAITS_OBJECTS.md`, `docs/TRAITS.md`, `docs/ANL_FORMAT.md`,
  `docs/AI_TOOLING.md`, `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically.

- BA-005 stage 7D GAT empty-parameter semantics and full acceptance:
  empty GAT parameter lists `(assoc type NAME (type-params ()))` are now
  rejected uniformly in `.anl`, `.anlir` and imported modules with the
  stable `E_TYPE_INVALID [TYPE] associated type type-params must not be empty` diagnostic (exit code 1,
  no stdout, no IR/native artifact, no crash) and the remaining GAT
  `E_UNSUPPORTED` placeholder gate in `src/text/parser.c` is removed.
  Existing GAT negative tests in `tests/traits_assoc_smoke.py`,
  `tests/traits_const_smoke.py`, `tests/traits_objects_spec_smoke.py`,
  `tests/traits_gat_spec_smoke.py`, `tests/traits_gat_syntax_smoke.py`,
  `tests/traits_gat_smoke.py` and `tests/traits_gat_generic_smoke.py` are
  upgraded to semantic assertions with added positive/boundary coverage,
  while legacy `(super ...)` and other genuinely unsupported forms keep
  their `E_UNSUPPORTED` rejections. New `make traits-gat-7d-test`
  (`tests/traits_gat_7d_smoke.py`, marker `TRAITS_GAT_7D_OK`) covers empty
  parameter negatives across `.anl`/`.anlir`/imports and all CLI commands
  with `--json`, zero-arity/GAT positive boundaries, dual-backend
  interpreter/native parity, two-run `emit-llvm` SHA-256 determinism with
  trait metadata erased, `.anh` contract serialization/change detection and
  malformed interface rejection, ASan/LSan sanitized runs, and docs/CI/sync
  checks. Docs (`docs/TRAITS_GAT.md`, `docs/TRAITS.md`,
  `docs/ANL_FORMAT.md`, `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically),
  Makefile, CI, skills, `scripts/check_sync.py` and this changelog are
  synced.
- Standard-library and language evidence refresh (stdlib-evidence-refresh-4):
  regenerated `docs/evidence/STDLIB_EVIDENCE.md` and raw logs after GAT stage
  7C generic impl/supertrait/`.anh` contract gates and trait-object stages 8B
  (object safety/vtable/static construction) and 8C (`call.dyn` dynamic
  dispatch) landed; added `traits-gat-generic-test`,
  `traits-gat-contract-test`, `traits-object-safety-test` and
  `traits-object-dyn-test` slice rows, markers and fresh raw logs, moved
  stages 7C/8B/8C from in-progress/unverified to implemented with gate
  evidence while keeping stages 7D/8D/8E, Windows VM/MinGW and kqueue/macOS
  truthful as in-progress/unverified; kept `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identical for 68 modules; added
  `tests/stdlib_evidence_refresh_4_smoke.py` wired into
  `make stdlib-evidence-test`, CI, `docs/AI_TOOLING.md` and
  `scripts/check_sync.py` with dual-backend positive/boundary/negative checks
  and preserved existing assertions/expectations. No compiler feature or
  existing test expectation change.
- Trait objects stage 8D method values:
  `(method (TRAIT TYPE) METHOD RECEIVER)`, `(method TRAIT METHOD RECEIVER)`
  and `(method (TRAIT TYPE) METHOD)` now lower into internal
  `method.make.concrete` / `method.make.dyn` instructions carrying a
  `(fn ... (method shared|linear [REGION]))` marker that is ignored by
  function type equality. Concrete shared/mutable reference receivers,
  `(dyn Trait)` receivers (through vtable slot thunks), static unbound
  concrete method values, and by-value captures (linear, heap descriptor,
  exact-once release on call/drop) work on the interpreter and LLVM native
  backend; effects merge into callers, `call.fn` and higher-order function
  parameters accept method values, borrowed method values reject region
  escape (`E_REGION_ESCAPE`), linear captures reject reuse/drop-after-move
  (`E_INIT_READ`), and unsafe/region-target/non-object-safe/missing-effect/
  missing-`alloc` forms report stable diagnostics. Static `fnref` values,
  trait-object-free IR/`.anh` bytes, FFI/C ABI rejection and vtable ABI stay
  unchanged; internal method thunks/descriptors are not exported. Both
  backends match line-by-line with ASan/LSan-clean native runs and
  deterministic two-run `emit-llvm` SHA-256. New
  `make traits-object-method-value-test`
  (`tests/traits_object_method_value_smoke.py`, marker
  `TRAITS_OBJECT_METHOD_VALUE_OK`) covers positives, negative diagnostics,
  8A-8C regressions and interface boundaries; docs
  (`docs/TRAITS_OBJECTS.md`, `docs/TRAITS.md`, `docs/AI_TOOLING.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically),
  Makefile, CI, skills and `scripts/check_sync.py` are synced.

- Trait objects stage 8C dynamic dispatch `call.dyn`:
  `(call.dyn TRAIT METHOD RECEIVER ARG...)` now resolves to an internal
  `call.dyn.concrete` instruction carrying the deterministic vtable slot
  index (supertrait closure depth-first order then trait method order),
  receiver mode, merged trait method effects, unsafe flag, substituted
  parameter/return types and receiver/argument temporaries. The reference
  interpreter maps the vtable slot to the concrete `anl_impl_*` method and
  prepares a borrow of the erased payload, while the LLVM backend loads the
  fat-pointer `data`/`vtable` words and reads slot offset `(3 + slot) * 8`
  before an indirect thunk call. Receivers accept `(ref r (dyn Trait))`,
  `(ref-mut r (dyn Trait))` and owning `(dyn Trait)` values (mutable methods
  reject shared borrows with `E_TYPE_MISMATCH`; owned receivers are consumed
  and released after the call), mismatched receiver/argument types or
  arities report stable `E_TYPE_MISMATCH` messages, method effects are merged
  into callers (`E_EFFECT_MISMATCH` when undeclared), `(safety unsafe)` trait
  methods require `(unsafe ...)` or a `(safety unsafe)` function
  (`E_UNSAFE_CONTEXT call to unsafe trait method Trait.foo requires unsafe
  context`), and borrowed trait object/return borrow escapes use the existing
  `E_REGION_ESCAPE`/`E_LOAN_AFTER_END`/`E_LOAN_CONFLICT` diagnostics.
  `(method ...)` keeps the stage 8D `E_TYPE_INVALID [ANL] unknown expression
  form` rejection, static dispatch and `.anh`/ABI layout stay unchanged,
  vtable symbols remain internal constants with no public interface leakage,
  and FFI/`(export c)`/native public export rejections are preserved. Both
  backends produce line-identical output with ASan/LSan-clean native runs,
  deterministic two-run `emit-llvm` SHA-256, and new
  `make traits-object-dyn-test` (`tests/traits_object_dyn_smoke.py`, marker
  `TRAITS_OBJECT_DYN_OK`) covers positives, negative diagnostic codes,
  stage 8A/8B regressions and interface boundaries. Docs
  (`docs/TRAITS_OBJECTS.md`, `docs/TRAITS.md`, `docs/ANL_FORMAT.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), Makefile, CI, skills,
  `scripts/check_sync.py` and this changelog are synced.

- Trait objects stage 8B object safety, static vtable layout and construction:
  object-safety rules are enforced at `(dyn Trait)` type positions,
  `(dyn.make ...)` and `(call.dyn ...)` with stable `E_TRAIT_OBJECT` messages
  for trait type parameters, generic trait/impl methods, associated
  types/consts/GAT, by-value or `own` `Self` receivers, `Self` outside borrowed
  receivers, recursive non-object-safe supertrait closures, default-body
  purity and duplicate/ambiguous forms. `(dyn.make TRAIT EXPR)` resolves the
  unique static impl (`E_TRAIT_BOUND`), requires `alloc`
  (`E_EFFECT_MISMATCH`), moves the concrete value to a heap allocation and
  produces an owning two-pointer `(dyn Trait)` fat pointer
  (`{data, vtable}`, 16 bytes/align 8) with a static read-only vtable
  (`VTABLE_ABI_VERSION = 1`; `size: u64, align: u64, drop: fnptr, method...`,
  supertrait closure depth-first order then current trait declaration order,
  deterministic internal symbol `anl_vtable_<encoded module>__<encoded trait>__<encoded type>`
  and method thunks whose first parameter is the data pointer and whose body
  calls the monomorphized `anl_impl_*` method). `(drop ...)` consumes the
  dyn value exactly once, invokes the vtable drop slot and releases the data
  allocation (`E_INIT_READ`/`E_UNCONSUMED_VALUE` on violations). FFI and
  `(export c)`/public native signatures reject trait objects with
  `trait-object type is not allowed in C ABI signatures`. `call.dyn` remains
  explicitly rejected with `E_UNSUPPORTED` and method values keep the existing
  rejection; modules without trait objects keep byte-identical IR/`.anh`.
  Both the reference interpreter and LLVM native backend execute dyn.make/drop
  with ASan/LSan-clean behavior and deterministic two-run `emit-llvm` SHA-256.
  New `make traits-object-safety-test` (`tests/traits_object_safety_smoke.py`,
  marker `TRAITS_OBJECT_SAFETY_OK`) covers positive/negative matrices, vtable
  layout/slot order/ABI assertions and existing trait regressions.
  Docs (`docs/TRAITS_OBJECTS.md`, `docs/TRAITS.md`, `docs/ANL_FORMAT.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), Makefile, CI, skills and
  `scripts/check_sync.py` are synced.
- Standard-library and language evidence refresh (stdlib-evidence-refresh-3):
  regenerated `docs/evidence/STDLIB_EVIDENCE.md` and raw logs after GAT stage
  7B, coroutine match and Result/`(try ...)`, trait-object/method-value syntax
  stage 8A, unconnected IPv4 UDP/multicast and `std.gmap`/`std.gset`
  each/fold slices landed; refreshed per-module commit cells and added the
  refreshed slice targets/markers/logs plus explicit truthful
  `未验证/进行中` entries for GAT 7C/7D, trait objects 8B–8E, Windows
  VM/MinGW and kqueue/macOS; kept `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identical for 68 modules; added
  `tests/stdlib_evidence_refresh_3_smoke.py` wired into
  `make stdlib-evidence-test`, CI, `docs/AI_TOOLING.md` and
  `scripts/check_sync.py`. No compiler feature or existing test expectation
  change.

- Coroutine Result/`(try ...)` error-propagation vertical slice: coroutines
  may declare `(ret (result T))` with `(yield T)`, expanding into
  `NAME_next` returning `(result T)` while wrapping each yield and plain
  `return` as `(result.ok ...)` and preserving direct result returns.
  `(result.ok EXPR)` and `(result.err (result T))` surface constructors lower
  to Core `result.make-ok`/`result.make-err` across frontend, parser, checker,
  validator, reference interpreter and LLVM backend. `(try EXPR)` in a coroutine
  body evaluates a `(result T)` value, binds the `ok` payload into a typed
  scalar slot and continues, and on `err` marks the coroutine done and returns
  `(result.err (result T))` without disturbing coroutine handle or scheduler
  bookkeeping; try expressions can nest in calls/checked arithmetic and
  `let`/`set`/`yield`/`return` expressions, across yields and imported module
  coroutines, and coexist with coroutine `match` result/enum/struct patterns
  (`coro_match_plan`, `coro_infer_expr_type_full`, `coro_sig_add_full`,
  `coro_decl_ret_expr`). Stable diagnostics cover `try` outside `coro`,
  non-result operands, malformed/statement-position `try`, scalar-returning
  coroutine with `try`, propagation across `yield`/`await`, nested `coro`,
  non-scalar result payloads and invalid constructors. New
  `make coro-try-result-test` (`tests/coro_try_result_smoke.py`) covers positive,
  boundary, negative, `std.sched` integration, interpreter/native parity and
  ASan/LSan sanitized compiler/native checks with raw marker
  `CORO_TRY_RESULT_OK`. Docs (`docs/COROUTINES.md`, `docs/CONCURRENCY.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/ANL_FORMAT.md`,
  `docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically), Makefile, CI,
  skills, `scripts/check_sync.py` and changelog are synced.

- `std.os` IPv4 multicast socket-option vertical slice: new
  `setsockopt_ip_mreq(fd, option, group_ip, iface_ip) -> i64` (IPPROTO_IP
  `IP_ADD_MEMBERSHIP`/`IP_DROP_MEMBERSHIP` via `struct ip_mreq`, reusing
  existing dotted-quad parsing), `setsockopt_ip_u8(fd, option, value) -> i64`
  (`IP_MULTICAST_TTL`/`IP_MULTICAST_LOOP`, value `0..255`), companion
  `getsockopt_ip_u8(fd, option) -> i64` readback, and constant functions
  `ipproto_ip()`/`ip_add_membership()`/`ip_drop_membership()`/
  `ip_multicast_ttl()`/`ip_multicast_loop()`, lowered across the S-expression
  frontend, checker, validator, reference interpreter, LLVM backend and
  `runtime/anl_os_runtime.c`. On Linux these perform real `setsockopt(2)`/
  `getsockopt(2)` calls with stable `EINVAL` for invalid addresses/options/
  out-of-range values, `EBADF` for negative or closed descriptors, and
  preserved kernel errno such as `EADDRINUSE`/`EADDRNOTAVAIL`/`ENODEV`;
  non-Linux builds compile `ENOSYS` stubs. The thin `std.os` wrappers contain
  no `unsafe`/`ptr.*` escapes. New `make os-udp-multicast-test`
  (`tests/os_udp_multicast_smoke.py`, marker `OS_UDP_MULTICAST_OK`) covers
  constants, real local multicast join/leave with send/receive, TTL/LOOP
  set/readback, invalid parameter/closed-fd/duplicate-join negatives, static
  effect/type/arity diagnostics, interpreter/native/ASan line-by-line parity
  and `/proc/self/fd` leak checks. Docs (`docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), `docs/OS_BACKENDS.md`,
  `docs/ANL_FORMAT.md`, `docs/AI_TOOLING.md`, Makefile, CI,
  `scripts/check_sync.py` and changelog are synced.
- `std.gmap` and `std.gset` pure-callback iteration: new pure-AnLang templates
  `gmap.each<K, V>(v, f)` / `gmap.fold<K, V, A>(v, init, f)` and
  `gset.each<K>(v, f)` / `gset.fold<K, A>(v, init, f)` in
  `anlang/lib/std/gmap.anl` and `anlang/lib/std/gset.anl`. Every call first
  validates `valid<K, V>`/`valid<K>` plus the struct snapshot fields (`len`,
  `cap`, strides, `flags`) and then visits live `state == 1` entries in
  ascending slot order, skipping empty slots and tombstones, with callbacks
  typed as pure `(effects)` function values checked under the existing exact
  function-value/effect rules; valid buffers are freed once after traversal,
  and empty maps/sets return `init` from `fold` without calling back. Invalid,
  forged, corrupted-header, field-mismatched and `u16`-sentinel values call no
  callback, read no slots, do not free, leave buffers byte-identical, and
  return `init` from `fold`; pure callbacks cannot re-enter alloc-requiring
  container iteration. New `make gmap-each-test` (`tests/gmap_each_smoke.py` +
  `tests/gset_each_smoke.py`, raw markers `GMAP_EACH_OK`/`GSET_EACH_OK`) covers
  empty/single/u8/u32/u64/tombstone/growth/compaction/wrap-around layouts
  against Python reference models, callback invocation sequences,
  effect/type/re-entry/ownership negatives, `.anh` template round-trips with
  `(inst ...)`, deterministic emit-llvm SHA-256 with `anl_mono_` symbols, and
  interpreter/native ASan/LSan line-by-line parity. Zero C changes, no
  `unsafe`/`ptr.*`, existing public signatures and A/B/C behavior unchanged,
  module count unchanged; docs (`docs/STDLIB.md` and `anlang/docs/STDLIB.md`
  byte-identically), `docs/GENERICS.md`, `docs/GENERIC_MAP.md`,
  `docs/GENERIC_SET.md`, `docs/AI_TOOLING.md`, Makefile, CI,
  `scripts/check_sync.py` and skills are synced.
- BA-005 stage 8A trait objects and method values syntax, types and
  diagnostics: the `.anl` frontend, `.anlir` Core parser, import expander and
  checker now structurally parse and preserve `(dyn Trait)`, `(dyn.make ...)`,
  `(call.dyn ...)` and all three `(method ...)` forms (`lower`/`.anlir`/
  import round-trips stay consistent). New stable diagnostic code
  `E_TRAIT_OBJECT` (synced `include/anlangc/diag.h`, `src/diag/diag.c`,
  `docs/DIAGNOSTICS.md` with a runnable minimal negative and
  `tests/diagnostics_catalog_smoke.py`) reports non-object-safe traits in
  `dyn.make`/`call.dyn` and unbound dynamic method values. Malformed dyn types
  report `E_TYPE_INVALID [TYPE] dyn type must be (dyn TRAIT)` /
  `dyn type takes exactly one trait in this version`; unknown or invisible
  traits report `E_UNKNOWN_NAME [NAME] unknown trait Trait`. The `.anlir` dyn
  rejection path is unified to `E_UNKNOWN_NAME [NAME] unknown type dyn`, while
  structurally valid unsupported execution paths are rejected after structural
  validation: `dyn.make`/`call.dyn` report explicit `E_UNSUPPORTED [TYPE]`
  messages and method values keep the existing
  `E_TYPE_INVALID [ANL] unknown expression form` rejection until stages 8B–8D.
  Static trait dispatch, generic monomorphization and existing rejection texts
  for trait-as-type/`fnref`/generic-trait/GAT inputs are unchanged. New
  `make traits-object-syntax-test` (`tests/traits_object_syntax_smoke.py`)
  covers positive structural round-trips, malformed/unknown-trait/object-safety
  negatives, `.anlir` round-trips, import expansion, trait-free generic
  regressions, interpreter/LLVM native static-trait regressions with
  ASan/LSan and sanitized compiler checks; output includes
  `TRAITS_OBJECT_SYNTAX_OK`. Docs (`docs/TRAITS_OBJECTS.md`,
  `docs/TRAITS.md`, `docs/ANL_FORMAT.md`, `docs/DIAGNOSTICS.md`,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), Makefile, CI and
  `scripts/check_sync.py` are synced.
- `std.os` unconnected IPv4 UDP vertical slice: new non-blocking
  `sendto_v4(fd, data, ip, port) -> i64`, `recvfrom_v4(fd, max_len) -> string`,
  zero-copy `recvfrom_v4_into(fd, h, off, len) -> i64`, and per-thread source
  address queries `recvfrom_v4_peer_ip() -> string` /
  `recvfrom_v4_peer_port() -> i64`, lowered across the S-expression frontend,
  checker, validator, reference interpreter, LLVM backend and
  `runtime/anl_os_runtime.c`. On Linux these use `sendto(2)`/`recvfrom(2)` with
  `MSG_DONTWAIT` (plus `MSG_NOSIGNAL` for sends), retry `EINTR`, preserve
  `EAGAIN` without blocking, cap receives at 16 MiB and truncate oversized
  datagrams, report the successful source dotted-quad IPv4 and host-order port,
  and return stable `EINVAL`/`EBADF` for invalid dotted-quad addresses, ports
  above 65535, negative descriptors and closed descriptors; non-Linux builds
  compile `ENOSYS` stubs. Zero-length datagrams send/receive as 0/empty while
  updating the source slot, and existing connected UDP `send`/`recv`/
  `setsockopt` behavior is unchanged. New `make os-udp-sendto-test`
  (`tests/os_udp_sendto_smoke.py`) covers two-socket unconnected round-trips,
  source IP/port readback, zero-length/truncation/16 MiB boundaries, empty
  queue `EAGAIN`, invalid ip/port/fd and handle/range negatives, static
  effect/type/arity diagnostics, interpreter/native/ASan line-by-line parity
  and `/proc/self/fd` leak checks, outputting raw marker `OS_UDP_SENDTO_OK`.
  Docs (`docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically),
  `docs/OS_BACKENDS.md`, `docs/AI_TOOLING.md`, Makefile, CI,
  `scripts/check_sync.py` and changelog are synced.
- BA-005 stage 7B generic associated types (GAT) concrete implementation:
  `src/text/parser.c`, `src/text/frontend.c`, `src/validate/check.c`,
  `src/validate/validate.c`, `src/eval/eval.c` and `src/backend/llvm.c` now
  resolve concrete impl GAT bindings
  `(assoc type NAME (type-params (U ...)) TYPE)` and projections
  `(assoc-type TRAIT ITEM SELF ARG...)`, substitute trait method signatures
  and default bodies (`Self` plus GAT replacement), monomorphize generic
  function projections (including nested projection arguments), normalize
  `(const.trait (TRAIT PROJECTION) NAME)` targets, and enforce a 32-level
  projection recursion budget plus exact projection cycle detection with
  stable `E_TRAIT_BOUND` diagnostics. Concrete bindings support structs,
  enums, existing generic instances and concrete `result`/`array` forms;
  residual projections are rejected before evaluation/LLVM emission. Empty
  GAT parameter lists, generic impl GAT bindings and supertrait+GAT
  combinations retain the stage-7A stable `E_UNSUPPORTED [TYPE] generic
  associated types are not supported in this version` rejection pending
  stage 7C. New `make traits-gat-test` (`tests/traits_gat_smoke.py`, marker
  `TRAITS_GAT_OK`) covers positive dual-backend struct/enum/result bindings,
  default bodies, generic projections, `const.trait` normalization,
  `.anlir`/import round-trips, negative diagnostics (missing binding/bound,
  coherence ambiguity, duplicate binding, recursion budget/cycle, unknown
  associated type/trait, signature/arity mismatch and stage-7C gates),
  command/artifact consistency and sanitized compiler checks; docs, Makefile,
  CI, skills, `scripts/check_sync.py` and the byte-identical `STDLIB.md`
  copies are synced (MCP stdlib module count unchanged).
- BA-005 stage 7C generic associated types (GAT) generic impl, supertrait
  and contract implementation: `src/validate/check.c`, `src/text/frontend.c`,
  `src/text/parser.c`, `src/text/anl_imports.c` and `src/main.c` now support
  generic impl GAT bindings with two-stage substitution (impl type parameters
  from target pattern matching first, then local GAT parameters from
  projection arguments), impl-level bounds propagation through projection
  resolution, and supertrait parent GAT projections (`(assoc-type Parent ITEM
  Self ARG...)`) resolved from the parent trait's own impl including
  transitive supertrait closure, parent default bodies, `const.trait`
  projection targets, generic parent/child impls and declaration-order
  independence, while preserving coherence/orphan rules and the child/own GAT
  coexistence boundary. `.anh` optional `(traits ...)`/`(impls ...)` sections
  now canonically serialize GAT declarations and bindings with parameter
  order/arity preservation and `anh --check` change detection (binding type,
  parameter rename and arity changes; malformed GAT interfaces rejected),
  while trait-free and non-GAT modules keep byte-identical `.anh` output and
  trait-erased deterministic LLVM IR. Empty `(type-params ())` parameter lists
  were later upgraded in stage 7D to the stable `E_TYPE_INVALID [TYPE]
  associated type type-params must not be empty` diagnostic. New
  `make traits-gat-generic-test` (`tests/traits_gat_generic_smoke.py`, marker
  `TRAITS_GAT_GENERIC_OK`) and `make traits-gat-contract-test`
  (`tests/traits_gat_contract_smoke.py`, marker `TRAITS_GAT_CONTRACT_OK`) cover
  positive/boundary/negative cases, interpreter/native line-by-line parity,
  two-run SHA-256 deterministic `emit-llvm`, ASan/LSan checks, cross-module
  imports, `.anlir` round-trips and `.anh` golden/change detection; docs,
  Makefile, CI, skills, `scripts/check_sync.py` and the byte-identical
  `STDLIB.md` copies are synced (MCP stdlib module count unchanged).
- Top-level const `.anh` interface export/import vertical slice: legacy
  `anlangc anh` and `anlangc anh --native` now emit an optional deterministic
  `(consts ...)` section containing evaluated public top-level constants as
  `(const NAME TYPE VALUE)` declarations sorted by name, while `(private)`
  constants are excluded and modules without public constants keep
  byte-identical `.anh` output (hash-locked legacy hello interface unchanged).
  `anh --check` and `build` interface mismatch gates compare const name, type
  and value with `const NAME` diff diagnostics; cross-module `import` from
  both native and legacy `.anh` interfaces consumes exported const types and
  values (including const-only interface builds without a binary library),
  reporting stable `E_UNSUPPORTED` for unsupported const shapes and
  `E_DUPLICATE_NAME` for duplicates rather than silently ignoring them. The
  frontend lowering API exposes evaluated public constants to the interface
  writer; new `make anh-const-test` (`tests/anh_const_smoke.py`) covers
  public/private export, no-const byte stability, tampered `.anh` rejection,
  interpreter/native parity and negative diagnostics, and docs, Makefile, CI,
  skills, `scripts/check_sync.py` and changelog are synced.
- BA-005 stage 7A generic associated types (GAT) syntax and data model:
  `src/text/parser.c`, `src/text/frontend.c` and `src/text/anl_imports.c` now
  accept and structurally represent GAT trait declarations
  `(assoc type NAME (type-params (T ...)))`, impl GAT bindings
  `(assoc type NAME (type-params (U ...)) TYPE)` and parameterized projections
  `(assoc-type TRAIT ITEM SELF ARG...)`, preserving them through `.anl`/`.anlir`
  lowering round-trips and import expansion. Structural validation reports
  stable `E_TYPE_INVALID`/`E_DUPLICATE_NAME`/`E_TYPE_MISMATCH`/
  `E_TRAIT_METHOD`/`E_IMPL_CONFLICT` diagnostics for malformed type-params,
  invalid/primitive/reserved/Self names, duplicate parameters/associated names/
  bindings, projection and impl binding arity mismatches, illegal binding types
  and missing/extra bindings. Projection substitution was not yet enabled in
  stage 7A; stages 7B–7D enabled projections, concrete/generic impls,
  supertrait/contracts and empty-parameter diagnostics (`E_TYPE_INVALID
  associated type type-params must not be empty`). New `make traits-gat-syntax-test`
  (`tests/traits_gat_syntax_smoke.py`) covers declaration/impl binding/
  projection parsing and `.anlir` round-trips, import expansion preservation,
  structural negative diagnostics, 6+ gated GAT forms, stage 2–6 non-GAT
  dual-backend regressions, trait-free output determinism and sanitized
  compiler checks. Docs (`docs/TRAITS_GAT.md`, `docs/TRAITS.md`,
  `docs/AI_TOOLING.md`, `CHANGELOG.md`, `docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), Makefile, CI and
  `scripts/check_sync.py` are synced.
- BA-005 stage 8 trait objects, dynamic dispatch and method values design
  specification: new `docs/TRAITS_OBJECTS.md` defines `(dyn Trait)` fat
  pointer/vtable representation and layout, object safety rules, fat pointer
  lifetime/ownership semantics, method value syntax with receiver binding and
  effect/ownership rules, monomorphization vs dynamic dispatch tradeoffs,
  optional `.anh` trait-object contracts and ABI versioning, current observed
  rejection contract plus future stable diagnostic/error-code tables (including
  planned `E_TRAIT_OBJECT`), explicit non-goals, a phased implementation plan
  with per-phase acceptance commands and changed files, and a risks/sync
  checklist. `docs/TRAITS.md` records the stage 8 status line and links to the
  specification. New `make traits-object-spec-test`
  (`tests/traits_objects_spec_smoke.py`) validates the documentation contract,
  forbidden words/scratch paths, relative links and sync surfaces, then runs
  6+ current rejection forms through the compiler to assert stable
  `E_UNKNOWN_NAME`/`E_UNSUPPORTED`/`E_TYPE_INVALID` diagnostics, exit code 1
  and no crash, plus trait-free/static-trait explicit-wrapper dual-backend
  positive regressions with ASan/LSan; output includes `TRAITS_OBJECTS_SPEC_OK`.
  No `src/` compiler behavior is changed. Docs (`docs/STDLIB.md` and
  `anlang/docs/STDLIB.md` byte-identically), `docs/AI_TOOLING.md`, Makefile,
  CI, `scripts/check_sync.py` and changelog are synced.
- Coroutine match pattern vertical slice: `(match ...)` statements inside
  `(coro ...)` state machines now support result ok/err destructuring, user
  enum variant payload bindings (including irrefutable nested struct payloads)
  and struct field patterns (named/shorthand/positional/omitted fields,
  integer/bool/string literal and `(const TYPE LIT)` field tests, nested
  structs, explicit `(struct ...)` and empty patterns) with nested/binding/
  wildcard patterns. Pattern bindings use Copy scalar typed slots (descriptor
  chars/width/alignment consistent with existing coro typed/float layout) and
  branch-local `let`/`set` plus bindings persist across `yield`; aggregate
  scrutinees are evaluated once and consumed per ordinary match rules.
  Exhaustiveness, duplicate enum/result branches, duplicate struct
  fields/bindings, unreachable branches and type/effect/unsafe checks follow
  the stable ordinary-match diagnostics; non-Copy scalar bindings and
  top-level string scrutinees remain `E_UNSUPPORTED`. Also fixed the
  monomorphizer converting frontend hidden match/if/index/vec result locals
  from `move` to `copy` for Copy types, which previously left them initialized
  across loop iterations in modules containing generic templates. New
  `make coro-match-test` (`tests/coro_match_smoke.py`) covers positive/
  boundary/negative cases (including imported modules and generic instantiation
  call scrutinees), `CORO MATCH SMOKE OK`, interpreter/native line-by-line
  parity and ASan/LSan; docs/Makefile/CI/check_sync/changelog are synced.
- BA-005 stage 7 generic associated types (GAT) design specification:
  new `docs/TRAITS_GAT.md` defines the `(assoc type NAME (type-params
  (T ...)))` trait declaration syntax and constraints, impl GAT binding form
  `(assoc type NAME (type-params (U ...)) TYPE)`, associated projection and
  monomorphization substitution rules for generic impls, trait default bodies,
  supertrait transitivity, generic function projections and `(const.trait ...)`
  targets, unchanged coherence/orphan rules, optional `.anh`
  `(traits ...)`/`(impls ...)` contract extensions with byte-identical
  trait-free output, stable diagnostic/error-code tables, explicit non-goals
  (HRTB, const generics, trait-level type parameters, specialization), a phased
  implementation plan with per-phase acceptance commands, and risks/sync
  checklist. `docs/TRAITS.md` records the stage 7 status line and links to the
  specification; later stages 7A–7D implement the full GAT semantics, upgrade
  empty parameter lists to `E_TYPE_INVALID` `associated type type-params must not be empty`, and keep
  the specification/link/sync gate in `make traits-gat-spec-test`
  (`tests/traits_gat_spec_smoke.py`) with GAT/non-GAT dual-backend checks. Docs
  (`docs/STDLIB.md` and `anlang/docs/STDLIB.md` byte-identically),
  `docs/AI_TOOLING.md`, Makefile, CI, `scripts/check_sync.py` and changelog are
  synced.
- Interpreter/LLVM region/own/shared parity proof gate: new
  `make region-parity-test` (`tests/region_parity_smoke.py`) proves identical
  dual-backend output for region alloc/borrow/reborrow (shared and mutable),
  `own` move/drop ordering (partial struct moves, nested handles), `shared`
  reference reads with refcount drops and cross-function returns, legal
  region return/escape through formal regions and dynamic-region functions,
  nested region calls, and `.anl` borrow/slice/move lowering, plus empty-region,
  last-handle refcount, zero-length/tail slice and `check.cond` success
  boundaries. Static negatives (region escape, double move, use-after-move,
  borrow conflict, shared immutability, close-live) require the interpreter,
  `emit-llvm`, `build` and `native-run` to reject with the same diagnostic
  code and no artifact; runtime negatives (`check.cond` false, slice bounds
  violation, proven index bound violation) require the same canonical
  `anl trap: <CODE>: <message>` line and exit code 70 on both backends,
  ASan/LSan preload runs, clang `-fsanitize=address,undefined` IR builds and
  the sanitized compiler. Fixed the LLVM lowering gap where failed
  `check.cond` aborted with no stable diagnostic: native now cleans up and
  emits `anl trap: E_CONTROL_FLOW: contract check failed` with exit code 70
  like the interpreter. IR policy checks reject noalias/nonnull/
  dereferenceable/TBAA/freeze/assume assumptions; docs, Makefile, CI,
  `scripts/check_sync.py`, skills and READMEs are synced.
- BA-005 associated constants vertical slice: traits declare
  `(assoc const NAME TYPE VALUE)` (integer scalar types, pure integer literal
  or existing const expression forms, unique names) and impls bind
  `(assoc const NAME VALUE)` uniquely for every declared constant. Access is
  frozen as `(const.trait (TRAIT TYPE) NAME)`, lowered to Core
  `(assoc-const TRAIT ITEM TYPE)` and resolved during monomorphization to
  `(const TYPE LITERAL)` in trait default bodies, impl methods, generic impls
  and bounded generic function projections; the trait declaration value is
  checked and preserved in metadata while the impl binding is authoritative.
  Missing/extra bindings report `E_TRAIT_METHOD`, duplicate bindings
  `E_IMPL_CONFLICT`, invalid types/ranges `E_TYPE_INVALID`, duplicate
  declarations `E_DUPLICATE_NAME`, unknown traits/constants `E_UNKNOWN_NAME`,
  and missing impls/bounds `E_TRAIT_BOUND`. Full `.anl`/`.anlir`/import
  expansion/`.anh` traits/impls serialization preserves declarations and
  bindings while trait-free `.anh` output stays byte-identical; GAT generic
  associated types and supertraits remain explicit `E_UNSUPPORTED`
  rejections. `make traits-const-test` (`tests/traits_const_smoke.py`) covers
  positive/negative/boundary cases, dual-backend parity, deterministic
  trait-erased IR and ASan/LSan; docs, Makefile, CI and sync gates are
  updated.
- Agent-native deterministic execution journal vertical slice
  (`std.agent_journal`, pure AnLang, no compiler/runtime primitives or
  `unsafe`/`ptr.*`): numbered typed events (`model_call`/`tool_call`/`io`/
  `time`/`random` with `string`/`u64`/`bool` payloads), frozen time and
  seeded random cursor, record/replay phases that return recorded effect values
  without real calls, expectation/determinism verification, tamper detection,
  bounded capacity, statistics and strict canonical JSON `anlang.journal/1`
  (fixed key order plus SHA-256 digest). New `make agent-journal-test`
  (`tests/agent_journal_smoke.py`) covers positive/negative/boundary cases,
  replay parity, tamper rejection, dual-backend byte-identical output,
  deterministic native rerun and ASan/LSan; docs synced in
  `docs/AGENT_NATIVE.md`, `docs/STDLIB.md` (both byte-identical copies),
  `docs/AI_TOOLING.md`, MCP stdlib module description/count, skills and CI.
- Agent collaboration primitives vertical slice (`std.agent_collab`, pure
  AnLang, no compiler/runtime primitives or `unsafe`/`ptr.*`): named bounded
  channels with typed `string`/`u64`/`bool` messages and FIFO receive,
  controlled request/accept/reject handoffs, shared task queue with owner,
  status and priority plus deterministic ordering (name bytes, priority
  descending/id ascending, sequence order, no hash iteration dependence),
  bounded capacities and stable error codes including backpressure, strict
  canonical JSON serialization (`anlang.collab/1`, fixed key order) with
  byte-level canonical validation, sequence-addressable history and
  statistics, cross-module import parity and interpreter/native
  byte-identical output. New `make agent-collab-test`
  (`tests/agent_collab_smoke.py`) covers positive/negative/boundary cases,
  capacity/backpressure, deterministic rerun, interpreter/native byte
  parity, independent Python reference model and ASan/LSan; docs synced in
  `docs/AGENT_NATIVE.md`, `docs/STDLIB.md` (both byte-identical copies),
  `docs/AI_TOOLING.md` and MCP stdlib module description/count.
- Agent-native memory store vertical slice (`std.agent_memory`, pure AnLang,
  no compiler/runtime primitives or `unsafe`/`ptr.*`): namespaced typed
  records (`string`/`u64`/`bool`) with key-based get/set/delete/list,
  per-record versions and monotonic update counter, deterministic canonical
  JSON serialization (`anlang.memory/1`, fixed key order, sorted records),
  bounded capacity and stable error codes, cross-module import parity and
  interpreter/native byte-identical output. New `make agent-memory-test`
  (`tests/agent_memory_smoke.py`) covers positive/negative/boundary cases,
  dual-backend parity, deterministic native rerun and ASan/LSan; docs synced
  in `docs/AGENT_NATIVE.md`, `docs/STDLIB.md` (both byte-identical copies),
  `docs/AI_TOOLING.md`, MCP stdlib module description/count, skills and CI.
- Typed coroutine float slots: `(coro ...)` now accepts `f32`/`f64` for
  params, returns, yields and locals (including `let`/`set` and branch locals
  in `if`/`while`/`loop`/`for`/`match` preserved across `yield`) alongside
  existing integer/bool Copy scalars. Descriptor chars `'f'`/`'d'` and
  `coro.slot_type` codes 10/11 allocate 4/4 and 8/8 width/alignment slots;
  typed get/set transports IEEE-754 bit patterns verbatim (low 32 bits for
  `f32`, 8 bytes for `f64`) without numeric i64 conversion, so NaN payloads,
  signaling NaNs, `+/-Inf`, `-0.0`, subnormals and max finite values
  round-trip identically across the interpreter runtime and LLVM
  `%anl.coro.state` / `%anl.coro.slot` bitcast lowering. `ret`/`yield`
  mismatch (`f32` != `f64`, `f32` != `i32`) remains `E_TYPE_MISMATCH`;
  string/aggregate/reference/pointer slots remain `E_UNSUPPORTED`. New
  `make coro-float-test` (`tests/coro_float_smoke.py`) covers
  positive/negative/boundary cases, imported modules, LLVM IR layout/lowering
  checks, dual-backend parity and ASan/LSan; docs synced in
  `docs/COROUTINES.md`, `docs/ANL_FORMAT.md` section 3.2,
  `docs/LANGUAGE_COMPLETION.md`, `docs/AI_TOOLING.md`, `docs/CONCURRENCY.md`,
  `docs/STDLIB.md` (both copies) and CI.
- Reference interpreter C FFI aggregate/float call-boundary parity on
  x86-64 System V: by-value aggregate arguments (scalar and scalar-array
  fields, <=16-byte INTEGER/SSE eightbyte coercion in GP/XMM registers and
  stack fallback, >16-byte stack passing), small register aggregate returns,
  >16-byte and array-field sret returns, mixed integer/float argument lists
  without the old 6-argument/3-float limits, and aligned `.anlbind`/Core
  array metadata and variadic detection. Unions by value, nested aggregates,
  variadic calls, multiple callback arguments and aggregate/nested-fnptr
  callbacks remain explicit `E_UNSUPPORTED` (`reference interpreter ...`)
  before any C call. Native LLVM aggregate coercion now handles array fields
  identically. `make ffi-aggregate-test` (`tests/ffi_aggregate_smoke.py`)
  covers interpreter-vs-clang parity, boundaries, negative no-call cases and
  ASan/LSan; `docs/C_FFI.md` support matrix, `docs/AI_TOOLING.md`,
  `docs/LANGUAGE_COMPLETION.md` and CI are synced.
- Defer scope-exit cleanup vertical slice (`(defer STMT)`): runs statements
  LIFO at lexical block exit (normal exit, `return`, `break`/`continue`;
  function-entry defers run after return-value evaluation; traps/process exit
  not guaranteed) with per-iteration semantics in loops. Operands are evaluated
  and owned handles moved at declaration, so later use or duplicate defer of
  the same handle fails with `E_INIT_READ`; effects merge into the enclosing
  function (pure functions reject io/alloc with `E_EFFECT_MISMATCH`) and raw
  operations still require `unsafe`. Frontend lowers to explicit Core
  `(defer INSTR...)` cleanup bundles handled by parser, checker, validator,
  interpreter and LLVM backend; stable diagnostics cover non-unit expressions
  (`E_TYPE_INVALID`), nested `return`/`yield`/`defer` and unsupported
  statements (`E_UNSUPPORTED`), and uninitialized reads (`E_INIT_READ`).
  `make defer-test` (`tests/defer_smoke.py`) covers positive/negative/boundary
  cases, dual-backend parity and ASan/LSan.
- BA-005 stage 5 associated types: traits declare `(assoc type NAME)` and
  impls bind `(assoc type NAME TYPE)` (concrete types, existing generic
  instances, or impl type parameters in generic impls). Trait method
  signatures/default bodies and `call.trait` resolve associated type names
  against the concrete impl binding during impl resolution and
  monomorphization (generic functions carry `(assoc-type Trait Item Self)`
  projections); missing/extra/duplicate/invalid bindings and signature
  mismatches keep stable `E_TRAIT_METHOD`/`E_IMPL_CONFLICT`/`E_TYPE_INVALID`/
  `E_UNKNOWN_NAME`/`E_TRAIT_BOUND` diagnostics. Full `.anl`/`.anlir`/import
  expansion/`.anh` support preserves assoc declarations and bindings while
  trait-free `.anh` output stays byte-identical; associated constants, GATs
  and supertraits remain explicit `E_UNSUPPORTED` rejections. `make
  traits-assoc-test` (`tests/traits_assoc_smoke.py`) covers positive/negative/
  boundary cases, dual-backend parity and ASan/LSan.
- BA-005 stage 4 generic/blanket trait impls: `(impl (type-params (T ...))
  (bounds (Eq T)...) Trait (Box T) ...)` supports impl-level type parameters,
  optional bounds/where clauses, nested type applications, multiple parameters
  and bare type-parameter blanket targets, and default methods instantiated per
  concrete receiver type. Impls are instantiated on demand from templates;
  impl-level bound obligations propagate and recursively resolve through generic
  impl chains (`E_TRAIT_BOUND` on missing or recursive obligations),
  coherence rejects overlapping template/concrete/blanket patterns with
  `E_IMPL_CONFLICT`, and the orphan rule checks pattern heads/uncovered type
  parameters (`E_ORPHAN_IMPL`). Full `.anl`/`.anlir`/import-expansion/`.anh`
  support preserves generic impl headers, method bodies containing
  `call.trait` are statically rewritten, trait metadata is erased from LLVM IR,
  and `make traits-generic-test` (`tests/traits_generic_smoke.py`) covers
  positive/negative/boundary cases, dual-backend parity and ASan/LSan.
- BA-009 typed coroutine expansion: `(coro ...)` params, return values,
  yields and locals now support all Copy scalar widths
  (`u8`/`u16`/`u32`/`u64`/`i8`/`i16`/`i32`/`i64`/`bool`) with ret/yield type
  matching, type-allocated slots (`coro.new_typed` descriptor strings,
  `coro.slot_get_typed`/`coro.slot_set_typed`, layout queries) whose 1/2/4/8
  byte widths/alignments and 48-byte header / 8-byte slot descriptor layout
  are shared by the interpreter runtime and LLVM `%anl.coro.state` /
  `%anl.coro.slot` structs, `loop` statements (nested loop, yield, break and
  continue), imported-module typed coroutines, and stable `E_UNSUPPORTED`/
  `E_TYPE_MISMATCH`/`E_TYPE_INVALID` diagnostics for nested coro, `unsafe`,
  unsupported statements, non-Copy-scalar slots and type mismatches.
  Existing `coro.new`/`slot_get`/`slot_set` all-i64 behavior and
  `std.coro`/`std.sched` remain unchanged. New `make coro-typed-test`
  (`tests/coro_typed_smoke.py`) covers all widths, boundary values, typed
  slot layout/API, loop, imported-module expansion, LLVM IR struct and
  signature checks, negatives, dual-backend parity and ASan/LSan; docs synced
  in `docs/COROUTINES.md` (linked from `docs/COMPILER.md`),
  `docs/ANL_FORMAT.md`, `docs/CONCURRENCY.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/AI_TOOLING.md`, `docs/STDLIB.md` (both copies) and CI.
- Release readiness audit and gate (`docs/RELEASE_READINESS.md`,
  `scripts/release_readiness.py`, `tests/release-readiness_smoke.py`,
  `make release-readiness-test`): checks both repositories' versions and
  changelogs, build scripts, VSIX/.deb/Windows packaging, the
  ubuntu/macOS/Windows/sanitizers CI matrix and archived evidence, security
  policy/known limitations, and benchmark/Windows/stdlib evidence against the
  audit table; every failed/unverified item requires a `BA-NNN` backlog
  follow-up, and CI evidence is validated by the offline `ci_evidence.py`
  validator so locally simulated logs cannot be promoted to `passed`.
- Linux `.deb` packaging (`scripts/package_deb.py`, `make deb`): packages
  `anlangc`, `libanlangrt.so.1`/`libanlangrt.a`, the standard library and
  docs from local build outputs using `dpkg-deb`; the readiness gate builds
  the package in a temp directory, inspects control/contents, unpacks it and
  runs interpreter and native probes with the installed compiler.
- Canonical `anlang/VERSION` (`0.1.0`) in the standard-library submodule,
  machine-checked against the compiler version and both changelogs; README
  VS Code badges now match `editors/vscode/package.json` (`0.1.6`), and the
  generated `.vsix` is no longer committed. `Makefile.win` source lists now
  include `src/abi/anla_archive.c`, `src/repro_manifest.c` and
  `runtime/anl_module_runtime.c`, matching the POSIX `Makefile` (verified by
  the readiness gate; Windows VM execution for the current baseline remains
  tracked in `BACKLOG_AUDIT.md` BA-017).
- Reproducible Windows distribution packaging: `scripts/win_package.py` and
  `scripts/win_package.sh` build a deterministic `anlangc-<version>-windows-x86_64.zip`
  containing `anlangc.exe`, `libanlangrt.a`, `lib/std` + `lib/vendor`, the
  vendored mbedTLS subset, licenses/READMEs, examples, the Windows stdlib
  suite and CRLF `install.cmd`/`uninstall.cmd`/`smoke.cmd`, plus internal
  `manifest.json`, external `.manifest.json` and `.zip.sha256`, version
  consistency checks and `verify`. `Makefile.win` tracks the current compiler
  sources (`anla_archive.c`, `repro_manifest.c`, `anl_module_runtime.c`) and
  emits a release `-O2` build with deterministic flags. New `make
  win-packaging-test` gate covers manifest/hash/version/mbedTLS consistency,
  tamper negatives, script syntax and cross-directory/TMPDIR reproducibility;
  verified by extracting the zip on the Windows 10 VM and running hello,
  stdlib smoke and the installer (raw output and screenshot under
  `docs/evidence/windows/win-packaging/`).
- BA-005 stage 3 trait default methods: trait methods may carry default bodies
  (only `Self`, parameters, and existing pure functions), impls may omit
  defaulted methods (missing required methods keep `E_TRAIT_METHOD`) or
  override them with item-by-item signature matching, defaults are
  monomorphized per receiver type into concrete `anl_impl_` calls, cross-module
  import expansion and optional `.anh` `(traits ...)`/`(impls ...)` sections
  preserve default bodies while trait-free `.anh` output stays byte-identical,
  and `make traits-default-test` covers dual-backend parity and ASan/LSan.
- BA-005 stage 2 static trait/impl vertical slice: `(trait NAME ...)`,
  `(impl TRAIT TYPE ...)`, template `(bounds (Trait T)...)`/`(where ...)`
  clauses and `(call.trait ...)` dispatch are parsed in `.anl`/Core/import
  expansion, validated by the monomorphizer (coherence `E_IMPL_CONFLICT`,
  orphan rule `E_ORPHAN_IMPL`, method set/signature `E_TRAIT_METHOD`,
  effect mismatch `E_EFFECT_MISMATCH`, missing impl/bounds `E_TRAIT_BOUND`),
  and rewritten to ordinary concrete Core calls to internal `anl_impl_`
  functions with interpreter/LLVM native parity, deterministic `emit-llvm`
  output without `call.trait`/vtable, and multi-impl selection by type.
  Tests: `make traits-test` (`tests/traits_smoke.py`) plus the upgraded 22
  semantic negative checks in `make traits-spec-test`; docs synced in
  `docs/TRAITS.md`, `docs/ANL_FORMAT.md`, `docs/LANGUAGE_COMPLETION.md`,
  `docs/AI_TOOLING.md`, `scripts/check_sync.py`, `Makefile` and CI.
- Standalone native shared runtime `libanlangrt.so.1` and explicit typed
  native module loader lifecycle: `make`/`make runtime-shared` builds a
  reproducible `build/libanlangrt.so.1` (SONAME `libanlangrt.so.1`, symlink
  `libanlangrt.so`) whose anonymous version script exports only public `anl_*`
  runtime entries and hides internal `mt_*`/mbedtls helpers. `anlangc build
  --anl-shared` now links `.anl.so` with `DT_NEEDED libanlangrt.so.1` and
  `RUNPATH=$ORIGIN` so runtime provider symbols resolve from the shared runtime
  instead of the host executable. `lib.open` on `.anl.so` paths validates the
  embedded `.anlmeta` (ABI/layout/target/compiler/contract/codegen/exports) and
  ABI guard symbol; `lib.symbol` adds the explicit typed form `(lib.symbol h
  "SYMBOL" (fn (params ...) (ret ...) (effects ...)))` resolving exported
  symbols with scalar ABI signatures; `lib.close` unloads and invalidates the
  opaque generation handle, rejecting forged/stale/duplicate-closed handles and
  post-unload calls on both the reference interpreter and LLVM/clang backend
  (validator `E_LIBRARY_CLOSE_LIVE` plus runtime `anl_module_require_active`).
  Tests: `make native-module-test` (`tests/native_module_runtime_smoke.py`);
  documented in `docs/DUAL_ABI.md` §2.6, `docs/C_FFI.md` and
  `docs/LANGUAGE_COMPLETION.md`.
- Deterministic `.anla` archive CLI: `anlangc anla create <in.anlo> --anh
  <in.anh> [-o out.anla] [--json]`, `anla list <archive.anla> [--json]` and
  `anla extract <archive.anla> [-o dir] [--json]` package `module.anlo`,
  `module.anh` and `anla.manifest` as a standard ar archive with fixed member
  order, fixed mtime/uid/gid/mode headers and SHA-256/size manifest checksums.
  List/extract verify the archive format/manifest version, metadata
  compatibility, checksums and member paths (rejecting tampering, truncation,
  version/ABI mismatch, path traversal and missing manifests with stable exit
  codes), and `build` validates the manifest when present while retaining
  legacy manifest-less ar compatibility. Tests: `make anla-cli-test`
  (deterministic repeat packaging, archive consumption, negative cases and
  ASan/LSan); documented in `docs/DUAL_ABI.md`.
- Native AnLang ABI dynamic library vertical slice: `anlangc build
  --anl-shared lib.anl -o libfoo.anl.so [--anh foo.anh]` emits a Linux ELF
  `.anl.so` with exported module-namespaced symbols, `(export c)` aliases,
  embedded `.anlmeta`, deterministic companion `.anh`, SONAME and PIC code.
  Consumers import the `.anh`, resolve `libfoo.anl.so` (or `<stem>.anl.so`),
  validate ABI/layout/target/compiler/contract/codegen/export metadata at
  build time, link through `DT_NEEDED` with `$ORIGIN` runpath, and reference a
  load-time ABI guard symbol so swapping in an incompatible `.so` fails in the
  dynamic loader. Native helper/runtime state merges across `.so` boundaries
  through ELF symbol preemption, while the final executable exports the
  `libanlangrt.a` C runtime symbols. Tests: `make dual-abi-dynamic-test`.
- `std.anio`, `std.anio_tcp`, `std.anio_udp`, `std.anio_pipe` and
  `std.anio_op_tcp` standard-library modules as thin adapters over the
  vendored Antruly/anio snapshot (`anlang/lib/vendor/anio/`, all five source
  modules at `245d051`): loop/timers/fd registration, the operation model
  (`op_*`, completion queue, cancellation, deadlines, `err_timeout()`),
  raw IPv4 TCP/UDP/pipe helpers and operation-submitting TCP helpers.
  `anlang/scripts/vendor_anio.sh` syncs every module with a commit header
  and regenerates all five adapters deterministically; tests:
  `anio-adapter-test` and `anio-revendor-test` (interpreter + native).
- `anlangc build --static` builds C ABI static library archives (`.anla`) from
  `(export c)` functions without requiring `main`: compiles IR to an object with
  clang and merges it with the runtime archive `libanlangrt.a` via GNU `ar`,
  defaults to `lib<stem>.anla` in the current directory, rejects combining
  `--static` with `--shared` (exit 2), warns and packs only the module object if
  the runtime archive is missing, and includes the static/shared/executable kind
  in the `.anlcache` fingerprint. Tests: `make c-abi-test`.
- `anlangc build --shared` builds Linux ELF C ABI shared libraries from
  `(export c)` functions without requiring `main`: passes `-shared -fPIC` to
  clang, keeps the runtime archive and system link flags, writes
  `lib<stem>.so` in the current directory when `-o` is omitted, and includes the
  shared/executable mode in the `.anlcache` fingerprint. Tests: `make c-abi-test`.
- Core raw-memory bridge builtins `bytes.new_from_raw(p, len)`,
  `bytes.append_raw(h, p, len)` and `bytes.copy_to_raw(h, src_off, dst, len)`
  for copying between `(rawptr u8)`/`(rawptr-mut u8)` C buffers and owned
  `bytes` handles; they require an unsafe context and the `alloc` effect,
  support null/zero-length/oversized-length failures, and match between the
  interpreter and LLVM backend. Tests: `make bytes-raw-test`.
- `std.http1` and `std.http2` standard-library modules as thin adapters over the
  vendored Antruly/anhttp1 (`anlang/lib/vendor/anhttp1/`, `5d8accb12bf9`) and
  Antruly/anhttp2 (`anlang/lib/vendor/anhttp2/`, `1859dd0536f7`) implementations;
  adapters are generated by `anlang/scripts/gen_std_adapter.py` and re-export
  all non-`main` functions/types under their original names, signatures and
  effects.
- `std.http3` and `std.grpc` standard-library modules as thin adapters over the
  vendored Antruly/anhttp3 (`anlang/lib/vendor/anhttp3/`, `86c0cf9057ad`, 372
  functions / 13 types) and Antruly/angrpc (`anlang/lib/vendor/angrpc/`,
  `b0c1a3108a7e`, 473 functions / 14 types) implementations. Sync with
  `anlang/scripts/vendor_anhttp3.sh` / `vendor_angrpc.sh` and regenerate with
  `anlang/scripts/gen_std_adapter.py`; `lib/vendor/angrpc/zlib.anl` and
  `utf8.anl` forward to `std.zlib` / `std.utf8`. Tests: `std-http3-test`
  (adapted upstream qpack/frame/conn tests), `std-grpc-test` (adapted upstream
  logic_test) and `std-protocols2-test` (HTTP/3 + gRPC interpreter/native smoke
  and include-path check).
- Compiler import/frontend limits raised (`IMP_MAX_SYMS` 256 -> 1024,
  `ANL_MAX_FUNCS` 512 -> 2048) so generated adapters over large protocol
  libraries compile.
- Official static website in `website/` published to GitHub Pages (`https://antruly.github.io/AnLangCode/`), with 3D code carousel, AI-led neural field animation, bilingual toggle and same-conditions benchmark charts.

### Changed

- Re-vendored `anlang/lib/vendor/anio/` from Antruly/anio `ecb4328` to
  `245d051` (`245d051d9cfdcda94a82030f5b97c9eafc9cfee7`) and regenerated the
  thin `std.anio*` adapters; `std.anio` now exposes the op-id/completion/
  cancel/deadline surface in addition to the loop/timer/fd helpers.
- Re-synced `anlang/lib/vendor/anhttp1/` to Antruly/anhttp1 `bf7e02891e86`
  (exported API unchanged, `std.http1` adapter unchanged); vendor scripts now
  restore mode `0644` after copying files.
- Interpreter `str.pin` keeps an owned copy of the pinned bytes, `str.pinned`
  returns an arena-owned copy and `str.unpin` releases the pin copy, so pins of
  zero-copy `bytes.as_string` views stay valid after the underlying buffer is
  reused or freed (matching the lifetime relied on by the vendored anhttp3
  stream event buffering).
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
