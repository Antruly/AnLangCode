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
typedef struct anl_core_module {
  anl_span span;
  const char *id;
  size_t id_len;
  anl_sexpr *types;
  anl_sexpr *imports;
  anl_sexpr *functions;
  /* Trait and impl declarations normalized out of the types section.
   * Each is a list whose head is "traits" / "impls" and whose remaining
   * entries are the raw (trait ...) / (impl ...) declarations in source
   * order. NULL when a module declares neither. */
  anl_sexpr *traits;
  anl_sexpr *impls;
} anl_core_module;

/*
 * Parse and structurally check a .anlir source. The source buffer must
 * outlive the arena. On failure *out is zeroed and diagnostics are appended.
 */
anl_status anl_core_parse(anl_arena *arena, const char *source, size_t length,
                        anl_core_module *out, anl_diag_list *diags);

#endif
