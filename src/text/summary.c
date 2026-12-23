#include "anlangc/summary.h"
#include "anlangc/sexpr.h"
#include <string.h>

static bool form(const anl_sexpr *e, const char *h) {
  if (!e || e->kind != ANL_SEXPR_LIST || e->as.list.len == 0 ||
      e->as.list.items[0]->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(h);
  return e->as.list.items[0]->as.atom.len == n &&
         memcmp(e->as.list.items[0]->as.atom.data, h, n) == 0;
}
static bool atom_eq(const anl_sexpr *e, const char *s) {
  if (!e || e->kind != ANL_SEXPR_ATOM) return false;
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}
static bool jputs(anl_buf *o, const char *s) { return anl_buf_append(o, s, strlen(s)); }
static bool buf_json_str(anl_buf *o, const char *s, size_t n) {
  if (!anl_buf_append_byte(o, '"')) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') { if (!jputs(o, "\\") || !anl_buf_append_byte(o, c)) return false; }
    else if (c == '\n') { if (!jputs(o, "\\n")) return false; }
    else if (c < 32) { if (!anl_buf_append_byte(o, '?')) return false; }
    else if (!anl_buf_append_byte(o, c)) return false;
  }
  return anl_buf_append_byte(o, '"');
}
static bool buf_sexpr(anl_buf *o, const anl_sexpr *e) {
  if (e->kind == ANL_SEXPR_ATOM) return anl_buf_append(o, e->as.atom.data, e->as.atom.len);
  if (e->kind == ANL_SEXPR_STRING) return buf_json_str(o, e->as.string.data, e->as.string.len);
  if (!anl_buf_append_byte(o, '(')) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !anl_buf_append_byte(o, ' ')) return false;
    if (!buf_sexpr(o, e->as.list.items[i])) return false;
  }
  return anl_buf_append_byte(o, ')');
}
static bool json_type(anl_buf *o, const anl_sexpr *t) {
  if (!anl_buf_append_byte(o, '"')) return false;
  anl_buf tmp; anl_buf_init(&tmp);
  if (!buf_sexpr(&tmp, t)) { anl_buf_free(&tmp); return false; }
  if (!anl_buf_append(o, tmp.data, tmp.len)) { anl_buf_free(&tmp); return false; }
  anl_buf_free(&tmp);
  return anl_buf_append_byte(o, '"');
}
static const anl_sexpr *child(const anl_sexpr *fn, const char *name) {
  if (!fn || fn->kind != ANL_SEXPR_LIST) return NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i)
    if (form(fn->as.list.items[i], name)) return fn->as.list.items[i];
  return NULL;
}
static bool filter_ok(const char *filter, const anl_sexpr *name) {
  if (!filter) return true;
  size_t n = strlen(filter);
  return name && name->kind == ANL_SEXPR_ATOM && name->as.atom.len == n &&
         memcmp(name->as.atom.data, filter, n) == 0;
}
anl_status anl_core_summary_json(anl_arena *arena, const anl_core_module *module,
                              const char *filter, anl_buf *out,
                              anl_diag_list *diags) {
  (void)arena; (void)diags;
  if (!module || !out) return ANL_ERR_INVALID_ARGUMENT;
  out->len = 0;
  if (!jputs(out, "{\"module\":") ||
      !buf_json_str(out, module->id ? module->id : "", module->id_len)) return ANL_ERR_OOM;
  bool any_type = false, any_fn = false;
  if (!jputs(out, ",\"types\":[")) return ANL_ERR_OOM;
  if (module->types && module->types->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < module->types->as.list.len; ++i) {
      const anl_sexpr *t = module->types->as.list.items[i];
      if (!form(t, "type") || t->as.list.len < 3) continue;
      if (!filter_ok(filter, t->as.list.items[2])) continue;
      if (any_type && !anl_buf_append_byte(out, ',')) return ANL_ERR_OOM;
      any_type = true;
      if (!jputs(out, "{\"name\":") ||
          !buf_json_str(out, t->as.list.items[2]->as.atom.data, t->as.list.items[2]->as.atom.len) ||
          !jputs(out, ",\"kind\":") ||
          !buf_json_str(out, t->as.list.items[1]->as.atom.data, t->as.list.items[1]->as.atom.len)) return ANL_ERR_OOM;
      if (atom_eq(t->as.list.items[1], "struct")) {
        if (!jputs(out, ",\"fields\":[")) return ANL_ERR_OOM;
        bool first = true;
        for (size_t j = 3; j < t->as.list.len; ++j) {
          const anl_sexpr *f = t->as.list.items[j];
          if (!form(f, "field") || f->as.list.len != 3) continue;
          if (!first && !anl_buf_append_byte(out, ',')) return ANL_ERR_OOM;
          first = false;
          if (!jputs(out, "{\"name\":") ||
              !buf_json_str(out, f->as.list.items[1]->as.atom.data, f->as.list.items[1]->as.atom.len) ||
              !jputs(out, ",\"type\":") ||
              !json_type(out, f->as.list.items[2]) ||
              !anl_buf_append_byte(out, '}')) return ANL_ERR_OOM;
        }
        if (!anl_buf_append_byte(out, ']')) return ANL_ERR_OOM;
      }
      if (!anl_buf_append_byte(out, '}')) return ANL_ERR_OOM;
    }
  }
  if (!jputs(out, "],\"functions\":[")) return ANL_ERR_OOM;
  if (module->functions && module->functions->kind == ANL_SEXPR_LIST) {
    for (size_t i = 1; i < module->functions->as.list.len; ++i) {
      const anl_sexpr *fn = module->functions->as.list.items[i];
      if (!form(fn, "fn") || fn->as.list.len < 2 || fn->as.list.items[1]->kind != ANL_SEXPR_ATOM) continue;
      if (fn->as.list.items[1]->as.atom.len >= 12u &&
          memcmp(fn->as.list.items[1]->as.atom.data, "anl_closure_", 12u) == 0)
        continue;
      if (!filter_ok(filter, fn->as.list.items[1])) continue;
      if (any_fn && !anl_buf_append_byte(out, ',')) return ANL_ERR_OOM;
      any_fn = true;
      const anl_sexpr *params = child(fn, "params");
      const anl_sexpr *ret = child(fn, "ret");
      const anl_sexpr *eff = child(fn, "effects");
      const anl_sexpr *exp = child(fn, "export");
      const anl_sexpr *doc = child(fn, "doc");
      if (!jputs(out, "{\"name\":") ||
          !buf_json_str(out, fn->as.list.items[1]->as.atom.data, fn->as.list.items[1]->as.atom.len) ||
          !jputs(out, ",\"params\":[")) return ANL_ERR_OOM;
      if (params && params->kind == ANL_SEXPR_LIST) {
        bool pf = true;
        for (size_t j = 1; j < params->as.list.len; ++j) {
          const anl_sexpr *p = params->as.list.items[j];
          if (!p || p->kind != ANL_SEXPR_LIST || p->as.list.len != 2) continue;
          if (!pf && !anl_buf_append_byte(out, ',')) return ANL_ERR_OOM;
          pf = false;
          if (!jputs(out, "{\"name\":") ||
              !buf_json_str(out, p->as.list.items[0]->as.atom.data, p->as.list.items[0]->as.atom.len) ||
              !jputs(out, ",\"type\":") ||
              !json_type(out, p->as.list.items[1]) ||
              !anl_buf_append_byte(out, '}')) return ANL_ERR_OOM;
        }
      }
      if (!jputs(out, "],\"ret\":")) return ANL_ERR_OOM;
      if (ret && ret->kind == ANL_SEXPR_LIST && ret->as.list.len == 2) {
        if (!json_type(out, ret->as.list.items[1])) return ANL_ERR_OOM;
      } else if (!jputs(out, "\"unit\"")) return ANL_ERR_OOM;
      if (!jputs(out, ",\"effects\":[")) return ANL_ERR_OOM;
      if (eff && eff->kind == ANL_SEXPR_LIST) {
        for (size_t j = 1; j < eff->as.list.len; ++j) {
          if (j > 1 && !anl_buf_append_byte(out, ',')) return ANL_ERR_OOM;
          const anl_sexpr *e = eff->as.list.items[j];
          if (e->kind != ANL_SEXPR_ATOM ||
              !buf_json_str(out, e->as.atom.data, e->as.atom.len)) return ANL_ERR_OOM;
        }
      }
      if (!anl_buf_append_byte(out, ']')) return ANL_ERR_OOM;
      if (doc && doc->kind == ANL_SEXPR_LIST && doc->as.list.len == 2 &&
          doc->as.list.items[1]->kind == ANL_SEXPR_STRING) {
        if (!jputs(out, ",\"doc\":") ||
            !buf_json_str(out, doc->as.list.items[1]->as.string.data,
                          doc->as.list.items[1]->as.string.len)) return ANL_ERR_OOM;
      }
      if (exp && exp->kind == ANL_SEXPR_LIST && exp->as.list.len >= 2) {
        if (!jputs(out, ",\"export\":") ||
            !buf_json_str(out, exp->as.list.items[1]->as.atom.data, exp->as.list.items[1]->as.atom.len)) return ANL_ERR_OOM;
      }
      if (!anl_buf_append_byte(out, '}')) return ANL_ERR_OOM;
    }
  }
  if (!jputs(out, "]}\n")) return ANL_ERR_OOM;
  return ANL_OK;
}
