#ifndef ANLANG_ANL_IMPORTS_H
#define ANLANG_ANL_IMPORTS_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

/* Expand (import ...) forms and resolve module namespaces into one .anl source. */
uv_status uv_anl_expand_file(uv_arena *arena, const char *path, uv_buf *out,
                             uv_diag_list *diags);

#endif
