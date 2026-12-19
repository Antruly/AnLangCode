#ifndef ANLANG_CORE_H
#define ANLANG_CORE_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/sexpr.h"
#include "anlangc/status.h"

#include <stddef.h>

/*
 * Structural view of a parsed .anlir fixture. Sections point into the
 * S-expression tree; semantic validation and lowering live in later stages.
 */
typedef struct uv_core_module {
  uv_span span;
  const char *id;
  size_t id_len;
  uv_sexpr *types;
  uv_sexpr *imports;
  uv_sexpr *functions;
} uv_core_module;

/*
 * Parse and structurally check a .anlir source. The source buffer must
 * outlive the arena. On failure *out is zeroed and diagnostics are appended.
 */
uv_status uv_core_parse(uv_arena *arena, const char *source, size_t length,
                        uv_core_module *out, uv_diag_list *diags);

#endif
