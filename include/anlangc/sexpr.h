#ifndef ANLANG_SEXPR_H
#define ANLANG_SEXPR_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stddef.h>

typedef enum anl_sexpr_kind {
  ANL_SEXPR_ATOM = 0,
  ANL_SEXPR_STRING,
  ANL_SEXPR_LIST
} anl_sexpr_kind;

typedef struct anl_sexpr anl_sexpr;

typedef struct anl_sexpr_pair {
  const char *data;
  size_t len;
} anl_sexpr_pair;

typedef struct anl_sexpr_list {
  anl_sexpr **items;
  size_t len;
} anl_sexpr_list;

struct anl_sexpr {
  anl_sexpr_kind kind;
  anl_span span;
  union {
    anl_sexpr_pair atom;
    anl_sexpr_pair string;
    anl_sexpr_list list;
  } as;
};

/*
 * Parse exactly one S-expression from source[0..length).
 *
 * Atom nodes borrow slices from source; source must outlive the arena tree.
 * String nodes contain decoded, arena-allocated bytes and a trailing NUL.
 * On failure *out is set to NULL and at most one diagnostic is appended.
 */
anl_status anl_sexpr_parse(anl_arena *arena, const char *source, size_t length,
                        anl_sexpr **out, anl_diag_list *diags);

/* Parse S-expression with ; line and #| ... |# block comments enabled. */
anl_status anl_sexpr_parse_comments(anl_arena *arena, const char *source,
                                  size_t length, anl_sexpr **out,
                                  anl_diag_list *diags);

#endif
