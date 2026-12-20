#include "anlangc/format.h"
#include "anlangc/sexpr.h"
#include <string.h>

static bool put_str(anl_buf *o, const char *s, size_t n) {
  return anl_buf_append(o, s, n);
}
static bool put_indent(anl_buf *o, size_t n) {
  for (size_t i = 0; i < n; ++i)
    if (!anl_buf_append(o, " ", 1)) return false;
  return true;
}
static bool write_sexpr(anl_buf *o, const anl_sexpr *e) {
  if (e->kind == ANL_SEXPR_ATOM) return put_str(o, e->as.atom.data, e->as.atom.len);
  if (e->kind == ANL_SEXPR_STRING) {
    if (!put_str(o, "\"", 1)) return false;
    for (size_t i = 0; i < e->as.string.len; ++i) {
      unsigned char c = (unsigned char)e->as.string.data[i];
      if (c == '"' || c == '\\') {
        if (!put_str(o, "\\", 1) || !put_str(o, (const char *)&c, 1)) return false;
      } else if (c == '\n') {
        if (!put_str(o, "\\n", 2)) return false;
      } else if (c == '\r') {
        if (!put_str(o, "\\r", 2)) return false;
      } else if (c == '\t') {
        if (!put_str(o, "\\t", 2)) return false;
      } else if (c < 0x20u) {
        static const char hex[] = "0123456789abcdef";
        char esc[6] = {'\\', 'u', '{', hex[(c >> 4) & 15u], hex[c & 15u], '}'};
        if (!put_str(o, esc, 6)) return false;
      } else {
        if (!put_str(o, (const char *)&c, 1)) return false;
      }
    }
    return put_str(o, "\"", 1);
  }
  if (!put_str(o, "(", 1)) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !put_str(o, " ", 1)) return false;
    if (!write_sexpr(o, e->as.list.items[i])) return false;
  }
  return put_str(o, ")", 1);
}
static bool has_list_child(const anl_sexpr *e) {
  if (e->kind != ANL_SEXPR_LIST) return false;
  for (size_t i = 0; i < e->as.list.len; ++i)
    if (e->as.list.items[i]->kind == ANL_SEXPR_LIST) return true;
  return false;
}
static bool pretty(anl_buf *o, const anl_sexpr *e, size_t indent) {
  if (e->kind != ANL_SEXPR_LIST) return write_sexpr(o, e);
  if (!has_list_child(e)) return write_sexpr(o, e);
  if (!put_str(o, "(", 1)) return false;
  size_t i = 0;
  while (i < e->as.list.len && e->as.list.items[i]->kind != ANL_SEXPR_LIST) {
    if (i > 0 && !put_str(o, " ", 1)) return false;
    if (!write_sexpr(o, e->as.list.items[i])) return false;
    i += 1;
  }
  for (; i < e->as.list.len; ++i) {
    if (!anl_buf_append_byte(o, '\n') || !put_indent(o, indent + 2u) ||
        !pretty(o, e->as.list.items[i], indent + 2u)) return false;
  }
  if (!anl_buf_append_byte(o, '\n') || !put_indent(o, indent) ||
      !put_str(o, ")", 1)) return false;
  return true;
}
anl_status anl_sexpr_format(anl_arena *arena, const char *source, size_t length,
                          bool allow_comments, anl_buf *out,
                          anl_diag_list *diags) {
  if (!arena || !source || !out) return ANL_ERR_INVALID_ARGUMENT;
  anl_sexpr *root = NULL;
  anl_status st = allow_comments
      ? anl_sexpr_parse_comments(arena, source, length, &root, diags)
      : anl_sexpr_parse(arena, source, length, &root, diags);
  if (st != ANL_OK) return st;
  out->len = 0;
  if (!pretty(out, root, 0) || !anl_buf_append_byte(out, '\n')) return ANL_ERR_OOM;
  return ANL_OK;
}
