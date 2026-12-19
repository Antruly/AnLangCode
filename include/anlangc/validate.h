#ifndef ANLANG_VALIDATE_H
#define ANLANG_VALIDATE_H

#include "anlangc/check.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

/*
 * Validate ownership/initialization dataflow and function effects on a
 * name-and-type-checked program. Further borrowing, region and FFI rules
 * are added incrementally.
 */
uv_status uv_core_validate(const uv_checked_program *program,
                           uv_diag_list *diags);

#endif
