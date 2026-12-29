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
 * Structs/unions/enums, typedefs, function pointers/callbacks, arrays,
 * variadics, globals and function definitions are rejected with diagnostics.
 */
anl_status anl_bindgen_header(anl_arena *arena, const char *source,
                              size_t length,
                              const anl_bindgen_options *options,
                              anl_buf *out, anl_diag_list *diags);

#endif
