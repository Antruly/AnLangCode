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
 * The produced text can be fed to anl_core_parse and the normal pipeline.
 */
anl_status anl_anl_lower(anl_arena *arena, const char *source, size_t length,
                      anl_buf *out_core, anl_diag_list *diags);

/* Same lowering with an FFI binding environment for extern/C ABI forms. */
anl_status anl_anl_lower_ffi(anl_arena *arena, const anl_ffi_env *ffi,
                           const char *source, size_t length,
                           anl_buf *out_core, anl_diag_list *diags);

typedef struct anl_anl_map_entry {
  size_t core_line;
  size_t src_start;
  size_t src_end;
} anl_anl_map_entry;

typedef struct anl_anl_line_map {
  anl_anl_map_entry *entries;
  size_t count;
} anl_anl_line_map;

anl_status anl_anl_lower_mapped(anl_arena *arena, const char *source,
                              size_t length, anl_buf *out_core,
                              anl_anl_line_map *map, anl_diag_list *diags);

#endif
