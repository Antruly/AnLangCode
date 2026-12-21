#ifndef ANLANG_ANL_IMPORTS_H
#define ANLANG_ANL_IMPORTS_H

#include "anlangc/anl_manifest.h"
#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

typedef struct anl_expand_origin {
  size_t out_start, out_end;   /* expanded-text byte range */
  size_t line, col;            /* 1-based line/column in the original file */
  const char *file;            /* original file path (arena lifetime) */
} anl_expand_origin;

/* Expand (import ...) forms and resolve module namespaces into one .anl source. */
anl_status anl_anl_expand_file(anl_arena *arena, const char *path, anl_buf *out,
                             anl_diag_list *diags);

/* Same as anl_anl_expand_file, additionally recording token-level origins
   mapping expanded-text byte ranges back to original files and lines. */
anl_status anl_anl_expand_file_mapped(anl_arena *arena, const char *path, anl_buf *out,
                                      anl_expand_origin **origins, size_t *origin_count,
                                      anl_diag_list *diags);

/* Context-aware entry points used by the compiler driver. Passing a NULL
   context (or a context whose manifest is NULL) preserves legacy behavior. */
anl_status anl_anl_expand_file_ctx(anl_arena *arena,
                                   const anl_import_context *import_ctx,
                                   const char *path, anl_buf *out,
                                   anl_diag_list *diags);

anl_status anl_anl_expand_file_mapped_ctx(
    anl_arena *arena, const anl_import_context *import_ctx, const char *path,
    anl_buf *out, anl_expand_origin **origins, size_t *origin_count,
    anl_diag_list *diags);

#endif
