#ifndef ANLANG_FRONTEND_H
#define ANLANG_FRONTEND_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/diag.h"
#include "anlangc/ffi.h"
#include "anlangc/status.h"

#include <stddef.h>

/*
 * Translate high-level .anl source into canonical Core text.
 * The produced text can be fed to uv_core_parse and the normal pipeline.
 */
uv_status uv_anl_lower(uv_arena *arena, const char *source, size_t length,
                      uv_buf *out_core, uv_diag_list *diags);

/* Same lowering with an FFI binding environment for extern/C ABI forms. */
uv_status uv_anl_lower_ffi(uv_arena *arena, const uv_ffi_env *ffi,
                           const char *source, size_t length,
                           uv_buf *out_core, uv_diag_list *diags);

typedef struct uv_anl_map_entry {
  size_t core_line;
  size_t src_start;
  size_t src_end;
} uv_anl_map_entry;

typedef struct uv_anl_line_map {
  uv_anl_map_entry *entries;
  size_t count;
} uv_anl_line_map;

uv_status uv_anl_lower_mapped(uv_arena *arena, const char *source,
                              size_t length, uv_buf *out_core,
                              uv_anl_line_map *map, uv_diag_list *diags);

#endif
