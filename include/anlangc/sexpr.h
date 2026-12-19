#ifndef ANLANG_SEXPR_H
#define ANLANG_SEXPR_H

#include "anlangc/arena.h"
#include "anlangc/diag.h"
#include "anlangc/status.h"

#include <stddef.h>

typedef enum uv_sexpr_kind {
  UV_SEXPR_ATOM = 0,
  UV_SEXPR_STRING,
  UV_SEXPR_LIST
} uv_sexpr_kind;

typedef struct uv_sexpr uv_sexpr;

typedef struct uv_sexpr_pair {
  const char *data;
  size_t len;
} uv_sexpr_pair;

typedef struct uv_sexpr_list {
  uv_sexpr **items;
  size_t len;
} uv_sexpr_list;

struct uv_sexpr {
  uv_sexpr_kind kind;
  uv_span span;
  union {
    uv_sexpr_pair atom;
    uv_sexpr_pair string;
    uv_sexpr_list list;
  } as;
};

/*
 * Parse exactly one S-expression from source[0..length).
 *
 * Atom nodes borrow slices from source; source must outlive the arena tree.
 * String nodes contain decoded, arena-allocated bytes and a trailing NUL.
 * On failure *out is set to NULL and at most one diagnostic is appended.
 */
uv_status uv_sexpr_parse(uv_arena *arena, const char *source, size_t length,
                        uv_sexpr **out, uv_diag_list *diags);

/* Parse S-expression with ; line and #| ... |# block comments enabled. */
uv_status uv_sexpr_parse_comments(uv_arena *arena, const char *source,
                                  size_t length, uv_sexpr **out,
                                  uv_diag_list *diags);

#endif
