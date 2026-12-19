#ifndef ANLANG_ANL_IMPORTS_H
#define ANLANG_ANL_IMPORTS_H

#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

/* Expand (import ...) forms and resolve module namespaces into one .anl source. */
anl_status anl_anl_expand_file(anl_arena *arena, const char *path, anl_buf *out,
                             anl_diag_list *diags);

#endif
