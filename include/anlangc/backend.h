#ifndef ANLANG_BACKEND_H
#define ANLANG_BACKEND_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

/* Emit textual LLVM IR for a parsed, validated Core module. */
uv_status uv_llvm_emit(uv_arena *arena, const uv_core_module *module,
                      uv_buf *out, uv_diag_list *diags);

/* Emit LLVM IR with a binding environment for FFI and dynamic library ops. */
uv_status uv_llvm_emit_ffi(uv_arena *arena, const uv_core_module *module,
                           const uv_ffi_env *ffi, uv_buf *out,
                           uv_diag_list *diags);

#endif
