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
  const char *link_name; /* optional */
} anl_bindgen_options;

/*
 * Generate an `.anlbind` v1 binding from a restricted C header subset:
 * scalar/void/pointer parameters and returns (including `const char *`),
 * plain external function prototypes, and `(effects unknown)`.
 * Typedef chains resolve to canonical scalar/pointer types; named
 * struct/union/enum definitions (plus anonymous aggregate/enum typedefs and
 * pointer-only incomplete tags) emit deterministic `(types ...)` declarations
 * with computed x86-64 System V layout checks when the target is
 * `x86_64-unknown-linux-gnu` with `sysv-amd64-v1`. Function pointers/callbacks,
 * arrays, variadics, bitfields, anonymous nested aggregates, globals and
 * function definitions are rejected with diagnostics.
 */
anl_status anl_bindgen_header(anl_arena *arena, const char *source,
                              size_t length,
                              const anl_bindgen_options *options,
                              anl_buf *out, anl_diag_list *diags);

#endif
