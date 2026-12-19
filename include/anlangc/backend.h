#ifndef ANLANG_BACKEND_H
#define ANLANG_BACKEND_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

/* Emit textual LLVM IR for a parsed, validated Core module. */
anl_status anl_llvm_emit(anl_arena *arena, const anl_core_module *module,
                      anl_buf *out, anl_diag_list *diags);

/* Emit LLVM IR with a binding environment for FFI and dynamic library ops. */
anl_status anl_llvm_emit_ffi(anl_arena *arena, const anl_core_module *module,
                           const anl_ffi_env *ffi, anl_buf *out,
                           anl_diag_list *diags);

#endif
