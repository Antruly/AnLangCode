#ifndef ANLANG_BINDGEN_H
#define ANLANG_BINDGEN_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stddef.h>

typedef struct anl_bindgen_options {
  const char *id;
  const char *target;
  const char *c_abi;
  const char *runtime_name;
  const char *link_name;   /* optional */
  const char *source_path; /* optional; base path for quoted #include lookup */
  /* optional ordered search directories for angle-bracket #include <...>;
   * NULL/0 skips all angle-bracket includes (the default). */
  const char *const *include_dirs;
  size_t include_dir_count;
} anl_bindgen_options;

/*
 * Generate an `.anlbind` v1 binding from a restricted C header subset:
 * scalar/void/arbitrary-depth pointer parameters and returns (including
 * `const char *` and per-level const as `ptr-const`), plain external function
 * prototypes, and `(effects unknown)`. Typedef chains resolve to canonical
 * scalar/pointer/array types; named struct/union/enum definitions (plus
 * anonymous aggregate/enum typedefs and pointer-only incomplete tags) emit
 * deterministic `(types ...)` declarations with computed x86-64 System V
 * layout checks when the target is `x86_64-unknown-linux-gnu` with
 * `sysv-amd64-v1`. Fixed-size array fields and array typedefs emit
 * `(array ELEM N)` (including nested arrays), and array function parameters
 * (including callback parameters) decay to element pointers per C rules.
 * Function pointers/callbacks are inlined as `(fnptr ...)`. File-scope
 * external data declarations (extern optional, multiple declarators, tentative
 * definitions without initializer) emit deterministic `(globals ...)`
 * entries with `(symbol "...")` and `mutable false` for top-level const
 * object types (including typedef-resolved const and const pointer objects).
 * Variadic C function prototypes (a trailing `...` after zero or more fixed
 * parameters, including the C23 bare `...` form) are accepted only on the
 * baseline x86-64 SysV target and emitted with `(variadic true)` after
 * `(ret ...)`; fixed parameters keep the usual validation, non-baseline
 * targets reject variadic functions, and variadic callbacks remain rejected.
 * C11 anonymous struct/union members (`struct { ... };`/`union { ... };` with
 * no tag and no declarator inside a struct/union body) are accepted,
 * recursively flattened in declaration order into promoted fields of the
 * containing aggregate with offsets derived from the anonymous member layout
 * (anonymous unions may overlap promoted fields; containing struct layout
 * includes the anonymous member's size/align/padding), and emitted as
 * ordinary flat fields plus the layout-check; duplicate promoted names and
 * empty anonymous members are rejected, `.anlbind` syntax is unchanged, and
 * typedef-anonymous outer aggregates work. A named field whose type is an
 * anonymous aggregate (`struct { int x; } in;`) remains rejected. Bitfields,
 * named fields of anonymous aggregate types, flexible/zero/unspecified
 * arrays, pointer-to-array types, multidimensional array parameters, array
 * returns, arrays of function pointers, static or initialized definitions,
 * array or function-pointer globals, function definitions, non-pointer
 * `restrict` qualifiers (including base-position `restrict` on non-pointer
 * types), and array-bracket `restrict` outside function parameter declarators
 * are rejected with diagnostics. `restrict`
 * after a pointer declarator `*`, at the base position when the resolved base
 * type is a pointer (e.g. a pointer typedef: `typedef int *ip; restrict ip
 * p;`) in any order with `const`, and inside function-parameter array
 * brackets (`void f(int a[restrict 4]);`, `a[restrict]`, `a[const
 * restrict 4]`) is accepted and ignored as an aliasing hint: it does not
 * change types, ABI/layout or `.anlbind` output, and a header using those
 * `restrict` forms generates bytes identical to the same header without
 * `restrict`. `restrict` on non-pointer bases and array-bracket `restrict` in
 * fields/typedefs/globals/type names remain rejected. Quoted
 * local `#include "..."`
 * directives are resolved relative to the including header (when
 * `source_path` is provided), expanded once per canonical file identity, and
 * inlined before parsing. Angle-bracket `#include <...>` directives are
 * skipped without resolution by default; when `include_dirs`/
 * `include_dir_count` are provided, each header name is searched in order
 * under those directories (first existing readable regular file wins; missing
 * names remain silently skipped; absolute names are rejected; unreadable
 * candidates are `IO`), sharing the same include-once/depth/size limits and
 * recursive resolution rules as quoted includes (nested quoted includes
 * resolve relative to the found file, nested angle includes use the same
 * `include_dirs`). Header preprocessing also supports bounded
 * conditional compilation (`#if`/`#ifdef`/`#ifndef`/`#elif`/`#elifdef`/
 * `#elifndef`/`#else`/`#endif` with `defined NAME`/`defined(NAME)`, undefined
 * identifiers yielding 0, and inactive branches skipped) and object-like
 * integer `#define NAME BODY` / `#undef NAME` macros; these resolve only
 * inside the bounded integer constant-expression evaluator for enum member
 * values, fixed array lengths and `#if`/`#elif` conditions, never as
 * declaration/type token substitution. `#error`/`#warning` directives are
 * also recognized (full directive-word match, so `#errors` stays an unknown
 * skipped directive): an active `#error` fails preprocessing with
 * `E_UNSUPPORTED` (`#error directive in bindgen: <text>` where `<text>` is
 * the remainder after the directive word with leading/trailing whitespace
 * trimmed and block/line comments removed, or `#error directive in bindgen`
 * when empty), anchored at the directive (included-file messages keep the
 * `file:line:col:` prefix anchored to the top-level include line) and no
 * output is written; `#error` in inactive branches is skipped silently;
 * `#warning` is accepted and skipped with no diagnostic in both active and
 * inactive branches. Function-like `#define NAME(args)`
 * macros are recorded only for defined-ness (`defined NAME`/`defined(NAME)`,
 * `#ifdef`/`#ifndef`/`#elifdef`/`#elifndef`, cleared by `#undef NAME`) and are
 * never expanded or evaluated; using one in a constant expression is rejected
 * with `E_UNSUPPORTED` (`function-like macro 'NAME' is not supported in
 * bindgen constant expressions`). `sizeof(TYPE)` is evaluated only in
 * enum/array constant expressions on the baseline x86-64 SysV target (not in
 * conditionals). `_Alignof(TYPE)` and the C23 `alignof(TYPE)` spelling are
 * exact aliases evaluated in the same enum/array/macro-body and file-scope or
 * struct/union member-list `_Static_assert`/`static_assert` constant
 * expressions on the baseline target only: they accept scalar
 * keywords/aliases/typedefs, complete named struct/union/enum tags or
 * typedefs, arbitrary-depth pointers, and fixed/multidimensional arrays and
 * yield an unsigned 64-bit alignment value; expressions, `void`,
 * unknown/incomplete/opaque types, function types/function pointers/
 * pointer-to-array abstract declarators, non-pointer `restrict`
 * (`restrict qualifier is only allowed on pointer types in bindgen`; pointer
 * `restrict`, including base-position `restrict` on a pointer typedef, is
 * accepted and ignored), array-bracket `restrict` in type names, non-positive
 * or overflowing array lengths, and non-baseline targets are rejected, and
 * every
 * alignment diagnostic uses the source spelling (`_Alignof` or `alignof`).
 * Both spellings inside `#if`/`#elif` (including macro bodies expanded there)
 * are `E_UNSUPPORTED` (`_Alignof is not supported in bindgen constant
 * expressions` or `alignof is not supported in bindgen constant
 * expressions`). `alignof` is recognized only inside the constant-expression
 * evaluator, so declarations still treat it as an ordinary identifier (for
 * example `int alignof(void);` binds as a normal function, and `alignof_foo`
 * never matches the alignment operator). Integer casts `(TYPE) expr` to integer scalar keywords,
 * built-in integer aliases/integer-scalar typedefs, and complete enum types
 * are evaluated in the same enum/array/macro-body contexts on the baseline
 * target: the 64-bit two's-complement value is truncated to the target width
 * with sign-extension for signed targets and zero-extension/unsigned
 * marking for unsigned targets (`_Bool`/`bool` maps non-zero to 1); casts
 * inside `#if`/`#elif` and macro bodies expanded there remain rejected as
 * `casts are not supported in bindgen constant expressions`, and
 * non-integer/pointer/aggregate/array/void/function targets, incomplete or
 * unknown enum types, and non-baseline targets are rejected with diagnostics.
 * File-scope `_Static_assert(...)` and C23 `static_assert(...)` declarations,
 * and declarations of either spelling inside struct/union member lists
 * (including anonymous struct/union member bodies), are accepted and emit
 * nothing into `.anlbind`: the condition is evaluated with the same bounded
 * integer constant-expression evaluator used for enum values and array
 * lengths at the declaration's source position (so `sizeof`, `_Alignof`,
 * `alignof`, integer casts, active object-like integer macros and previously declared
 * enum constants are visible, while forward/unknown references and UB are
 * stable diagnostics; conditions inside `#if 0` are skipped). Member-list
 * assertions may appear before/between/after fields and multiple times, are
 * evaluated while the containing aggregate is still incomplete (so `sizeof`
 * or `_Alignof`/`alignof` of the not-yet-complete containing struct/union fails with
 * the existing incomplete-type diagnostics), and produce no field and no
 * effect on layout, offsets or `layout-check` output. The optional message
 * must be one or more adjacent plain `"..."` string literals (escapes are
 * validated but not decoded; other message tokens are `FORMAT` errors). A
 * zero condition is `E_TYPE_INVALID` (`static assertion failed in bindgen
 * constant expression`, with the optional message's raw contents sanitized
 * to printable ASCII and truncated to 64 bytes when present) anchored at the
 * `_Static_assert`/`static_assert` keyword span; non-zero conditions emit
 * nothing. `_Static_assert`/`static_assert` in enum bodies, parameter lists
 * or other non-file-scope/member-list positions is rejected as
 * `E_UNSUPPORTED` (`static assertions are only supported at file scope or
 * inside struct/union member lists in bindgen`); in array-length/expression
 * contexts the keyword remains an unknown identifier rejected by the existing
 * constant-expression diagnostics. General macro expansion and system headers
 * remain unsupported.
 */
anl_status anl_bindgen_header(anl_arena *arena, const char *source,
                              size_t length,
                              const anl_bindgen_options *options,
                              anl_buf *out, anl_diag_list *diags);

#endif
