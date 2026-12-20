#ifndef ANLANG_ANLDEP_H
#define ANLANG_ANLDEP_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

#include <stddef.h>

/*
 * Apply an .anldep project descriptor to an FFI environment. The target must match
 * the environment target. If the descriptor has an ffi section, runtime
 * library loading is restricted to the listed allow-library names.
 */
anl_status anl_anldep_apply(anl_arena *arena, anl_ffi_env *env, const char *source,
                       size_t length, anl_diag_list *diags);

#endif
