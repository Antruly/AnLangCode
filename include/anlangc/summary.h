#ifndef ANLANG_SUMMARY_H
#define ANLANG_SUMMARY_H
#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"
anl_status anl_core_summary_json(anl_arena *arena, const anl_core_module *module,
                              const char *filter, anl_buf *out,
                              anl_diag_list *diags);
#endif
