#ifndef ANLANG_SUMMARY_H
#define ANLANG_SUMMARY_H
#include "anlangc/arena.h"
#include "anlangc/buf.h"
#include "anlangc/core.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"
uv_status uv_core_summary_json(uv_arena *arena, const uv_core_module *module,
                              const char *filter, uv_buf *out,
                              uv_diag_list *diags);
#endif
