#ifndef ANLANG_CHECK_H
#define ANLANG_CHECK_H

#include "anlangc/arena.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

/*
 * Resolve names and check Core types for one parsed module.
 *
 * This stage checks type declarations, function signatures, locals, regions,
 * blocks, temporaries, loans, instructions, and terminators. Ownership,
 * initialization, borrowing conflicts and effects belong to the later
 * validator. The first error is reported and UV_ERR_CHECK is returned.
 */
uv_status uv_core_check_names_types(uv_arena *arena,
                                    const uv_core_module *module,
                                    uv_diag_list *diags);

typedef struct uv_checked_program uv_checked_program;

/* Same check, but retains checked function contexts for later validation. */
uv_status uv_core_check_program(uv_arena *arena,
                                const uv_core_module *module,
                                uv_diag_list *diags,
                                uv_checked_program **out);

/* Same check with an optional FFI binding environment for call.extern. */
uv_status uv_core_check_program_ffi(uv_arena *arena,
                                    const uv_core_module *module,
                                    const uv_ffi_env *ffi,
                                    uv_diag_list *diags,
                                    uv_checked_program **out);

#endif
