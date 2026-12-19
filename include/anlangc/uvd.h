#ifndef ANLANG_UVD_H
#define ANLANG_UVD_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

#include <stddef.h>

/*
 * Apply a .uvd project descriptor to an FFI environment. The target must match
 * the environment target. If the descriptor has an ffi section, runtime
 * library loading is restricted to the listed allow-library names.
 */
uv_status uv_uvd_apply(uv_arena *arena, uv_ffi_env *env, const char *source,
                       size_t length, uv_diag_list *diags);

#endif
