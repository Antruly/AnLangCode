#include "anlangc/summary.h"
#include "anlangc/sexpr.h"
#include <string.h>

static bool form(const uv_sexpr *e, const char *h) {
  if (!e || e->kind != UV_SEXPR_LIST || e->as.list.len == 0 ||
      e->as.list.items[0]->kind != UV_SEXPR_ATOM) return false;
  size_t n = strlen(h);
  return e->as.list.items[0]->as.atom.len == n &&
         memcmp(e->as.list.items[0]->as.atom.data, h, n) == 0;
}
static bool atom_eq(const uv_sexpr *e, const char *s) {
  if (!e || e->kind != UV_SEXPR_ATOM) return false;
  size_t n = strlen(s);
  return e->as.atom.len == n && memcmp(e->as.atom.data, s, n) == 0;
}
static bool jputs(uv_buf *o, const char *s) { return uv_buf_append(o, s, strlen(s)); }
static bool buf_json_str(uv_buf *o, const char *s, size_t n) {
  if (!uv_buf_append_byte(o, '"')) return false;
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') { if (!jputs(o, "\\") || !uv_buf_append_byte(o, c)) return false; }
    else if (c == '\n') { if (!jputs(o, "\\n")) return false; }
    else if (c < 32) { if (!uv_buf_append_byte(o, '?')) return false; }
    else if (!uv_buf_append_byte(o, c)) return false;
  }
  return uv_buf_append_byte(o, '"');
}
static bool buf_sexpr(uv_buf *o, const uv_sexpr *e) {
  if (e->kind == UV_SEXPR_ATOM) return uv_buf_append(o, e->as.atom.data, e->as.atom.len);
  if (e->kind == UV_SEXPR_STRING) return buf_json_str(o, e->as.string.data, e->as.string.len);
  if (!uv_buf_append_byte(o, '(')) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !uv_buf_append_byte(o, ' ')) return false;
    if (!buf_sexpr(o, e->as.list.items[i])) return false;
  }
  return uv_buf_append_byte(o, ')');
}
static bool json_type(uv_buf *o, const uv_sexpr *t) {
  if (!uv_buf_append_byte(o, '"')) return false;
  uv_buf tmp; uv_buf_init(&tmp);
  if (!buf_sexpr(&tmp, t)) { uv_buf_free(&tmp); return false; }
  if (!uv_buf_append(o, tmp.data, tmp.len)) { uv_buf_free(&tmp); return false; }
  uv_buf_free(&tmp);
  return uv_buf_append_byte(o, '"');
}
static const uv_sexpr *child(const uv_sexpr *fn, const char *name) {
  if (!fn || fn->kind != UV_SEXPR_LIST) return NULL;
  for (size_t i = 2; i < fn->as.list.len; ++i)
    if (form(fn->as.list.items[i], name)) return fn->as.list.items[i];
  return NULL;
}
static bool filter_ok(const char *filter, const uv_sexpr *name) {
  if (!filter) return true;
  size_t n = strlen(filter);
  return name && name->kind == UV_SEXPR_ATOM && name->as.atom.len == n &&
         memcmp(name->as.atom.data, filter, n) == 0;
}
uv_status uv_core_summary_json(uv_arena *arena, const uv_core_module *module,
                              const char *filter, uv_buf *out,
                              uv_diag_list *diags) {
  (void)arena; (void)diags;
  if (!module || !out) return UV_ERR_INVALID_ARGUMENT;
  out->len = 0;
  if (!jputs(out, "{\"module\":") ||
      !buf_json_str(out, module->id ? module->id : "", module->id_len)) return UV_ERR_OOM;
  bool any_type = false, any_fn = false;
  if (!jputs(out, ",\"types\":[")) return UV_ERR_OOM;
  if (module->types && module->types->kind == UV_SEXPR_LIST) {
    for (size_t i = 1; i < module->types->as.list.len; ++i) {
      const uv_sexpr *t = module->types->as.list.items[i];
      if (!form(t, "type") || t->as.list.len < 3) continue;
      if (!filter_ok(filter, t->as.list.items[2])) continue;
      if (any_type && !uv_buf_append_byte(out, ',')) return UV_ERR_OOM;
      any_type = true;
      if (!jputs(out, "{\"name\":") ||
          !buf_json_str(out, t->as.list.items[2]->as.atom.data, t->as.list.items[2]->as.atom.len) ||
          !jputs(out, ",\"kind\":") ||
          !buf_json_str(out, t->as.list.items[1]->as.atom.data, t->as.list.items[1]->as.atom.len)) return UV_ERR_OOM;
      if (atom_eq(t->as.list.items[1], "struct")) {
        if (!jputs(out, ",\"fields\":[")) return UV_ERR_OOM;
        bool first = true;
        for (size_t j = 3; j < t->as.list.len; ++j) {
          const uv_sexpr *f = t->as.list.items[j];
          if (!form(f, "field") || f->as.list.len != 3) continue;
          if (!first && !uv_buf_append_byte(out, ',')) return UV_ERR_OOM;
          first = false;
          if (!jputs(out, "{\"name\":") ||
              !buf_json_str(out, f->as.list.items[1]->as.atom.data, f->as.list.items[1]->as.atom.len) ||
              !jputs(out, ",\"type\":") ||
              !json_type(out, f->as.list.items[2]) ||
              !uv_buf_append_byte(out, '}')) return UV_ERR_OOM;
        }
        if (!uv_buf_append_byte(out, ']')) return UV_ERR_OOM;
      }
      if (!uv_buf_append_byte(out, '}')) return UV_ERR_OOM;
    }
  }
  if (!jputs(out, "],\"functions\":[")) return UV_ERR_OOM;
  if (module->functions && module->functions->kind == UV_SEXPR_LIST) {
    for (size_t i = 1; i < module->functions->as.list.len; ++i) {
      const uv_sexpr *fn = module->functions->as.list.items[i];
      if (!form(fn, "fn") || fn->as.list.len < 2 || fn->as.list.items[1]->kind != UV_SEXPR_ATOM) continue;
      if (!filter_ok(filter, fn->as.list.items[1])) continue;
      if (any_fn && !uv_buf_append_byte(out, ',')) return UV_ERR_OOM;
      any_fn = true;
      const uv_sexpr *params = child(fn, "params");
      const uv_sexpr *ret = child(fn, "ret");
      const uv_sexpr *eff = child(fn, "effects");
      const uv_sexpr *exp = child(fn, "export");
      const uv_sexpr *doc = child(fn, "doc");
      if (!jputs(out, "{\"name\":") ||
          !buf_json_str(out, fn->as.list.items[1]->as.atom.data, fn->as.list.items[1]->as.atom.len) ||
          !jputs(out, ",\"params\":[")) return UV_ERR_OOM;
      if (params && params->kind == UV_SEXPR_LIST) {
        bool pf = true;
        for (size_t j = 1; j < params->as.list.len; ++j) {
          const uv_sexpr *p = params->as.list.items[j];
          if (!p || p->kind != UV_SEXPR_LIST || p->as.list.len != 2) continue;
          if (!pf && !uv_buf_append_byte(out, ',')) return UV_ERR_OOM;
          pf = false;
          if (!jputs(out, "{\"name\":") ||
              !buf_json_str(out, p->as.list.items[0]->as.atom.data, p->as.list.items[0]->as.atom.len) ||
              !jputs(out, ",\"type\":") ||
              !json_type(out, p->as.list.items[1]) ||
              !uv_buf_append_byte(out, '}')) return UV_ERR_OOM;
        }
      }
      if (!jputs(out, "],\"ret\":")) return UV_ERR_OOM;
      if (ret && ret->kind == UV_SEXPR_LIST && ret->as.list.len == 2) {
        if (!json_type(out, ret->as.list.items[1])) return UV_ERR_OOM;
      } else if (!jputs(out, "\"unit\"")) return UV_ERR_OOM;
      if (!jputs(out, ",\"effects\":[")) return UV_ERR_OOM;
      if (eff && eff->kind == UV_SEXPR_LIST) {
        for (size_t j = 1; j < eff->as.list.len; ++j) {
          if (j > 1 && !uv_buf_append_byte(out, ',')) return UV_ERR_OOM;
          const uv_sexpr *e = eff->as.list.items[j];
          if (e->kind != UV_SEXPR_ATOM ||
              !buf_json_str(out, e->as.atom.data, e->as.atom.len)) return UV_ERR_OOM;
        }
      }
      if (!uv_buf_append_byte(out, ']')) return UV_ERR_OOM;
      if (doc && doc->kind == UV_SEXPR_LIST && doc->as.list.len == 2 &&
          doc->as.list.items[1]->kind == UV_SEXPR_STRING) {
        if (!jputs(out, ",\"doc\":") ||
            !buf_json_str(out, doc->as.list.items[1]->as.string.data,
                          doc->as.list.items[1]->as.string.len)) return UV_ERR_OOM;
      }
      if (exp && exp->kind == UV_SEXPR_LIST && exp->as.list.len >= 2) {
        if (!jputs(out, ",\"export\":") ||
            !buf_json_str(out, exp->as.list.items[1]->as.atom.data, exp->as.list.items[1]->as.atom.len)) return UV_ERR_OOM;
      }
      if (!uv_buf_append_byte(out, '}')) return UV_ERR_OOM;
    }
  }
  if (!jputs(out, "]}\n")) return UV_ERR_OOM;
  return UV_OK;
}
