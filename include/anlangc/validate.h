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
anl_status anl_core_validate(const anl_checked_program *program,
                           anl_diag_list *diags);

#endif
