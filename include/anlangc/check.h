#ifndef ANLANG_CHECK_H
#define ANLANG_CHECK_H

#include "anlangc/arena.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

#include <stdbool.h>

/*
 * Resolve names and check Core types for one parsed module.
 *
 * This stage checks type declarations, function signatures, locals, regions,
 * blocks, temporaries, loans, instructions, and terminators. Ownership,
 * initialization, borrowing conflicts and effects belong to the later
 * validator. The first error is reported and ANL_ERR_CHECK is returned.
 */
anl_status anl_core_check_names_types(anl_arena *arena,
                                    const anl_core_module *module,
                                    anl_diag_list *diags);

typedef struct anl_checked_program anl_checked_program;

/* Metadata for one materialized generic instance. */
typedef struct anl_checked_instance {
  const char *symbol;
  size_t symbol_len;
  bool is_type;
  const char *tpl_name;
  size_t tpl_name_len;
  const anl_sexpr *tpl_decl;
  const char *const *arg_texts;
  size_t arg_count;
  const char *region_shape;
  size_t region_shape_len;
  /* Readable canonical display name (module.Name<TypeArgs...>, section 5.2). */
  const char *display;
  size_t display_len;
} anl_checked_instance;

/* Same check, but retains checked function contexts for later validation. */
anl_status anl_core_check_program(anl_arena *arena,
                                const anl_core_module *module,
                                anl_diag_list *diags,
                                anl_checked_program **out);

/* Same check with an optional FFI binding environment for call.extern. */
anl_status anl_core_check_program_ffi(anl_arena *arena,
                                    const anl_core_module *module,
                                    const anl_ffi_env *ffi,
                                    anl_diag_list *diags,
                                    anl_checked_program **out);

/* Concrete (monomorphized) module checked by the checker. For non-generic
 * input this is the parsed module itself; for generic input it is the
 * effective module with templates removed and concrete instances appended. */
const anl_core_module *anl_checked_program_module(
    const anl_checked_program *program);

/* Materialized generic instances of a checked program, sorted by symbol.
 * Non-generic programs return NULL with *out_count set to 0. */
const anl_checked_instance *anl_checked_program_instances(
    const anl_checked_program *program, size_t *out_count);

#endif
