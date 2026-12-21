#include "anlangc/win_compat.h"
#include "anlangc/anl_imports.h"
#include "anlangc/dual_abi.h"
#include "anlangc/anl_module_graph.h"
#include "anlangc/sha256.h"
#include <stdarg.h>
#include "anlangc/sexpr.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define IMP_MAX_MODULES 64u
#define IMP_MAX_IMPORTS 32u
#define IMP_MAX_SYMS 1024u
#define IMP_MAX_ORIGINS 200000u

typedef struct imp_origin {
  size_t out_start, out_end;
  size_t line, col;
  const char *file;
  int which; /* 0 = root_module_form, 1 = decls */
} imp_origin;

typedef struct imp_module {
  char *id;
  bool mangled;
  bool in_progress;
  bool done;
  char *types[IMP_MAX_SYMS];
  size_t type_count;
  char *traits[IMP_MAX_SYMS];
  size_t trait_count;
  char *fns[IMP_MAX_SYMS];
  size_t fn_count;
  char *decl_consts[IMP_MAX_SYMS];
  size_t decl_const_count;
  char *consts[IMP_MAX_SYMS];
  size_t const_count;
  char cache_key[65];
  bool cache_key_ready;
} imp_module;

typedef struct imp_import {
  imp_module *target;
  bool selective;
  char *orig[IMP_MAX_SYMS];
  char *alias[IMP_MAX_SYMS];
  size_t count;
  char *spec;
  size_t spec_len;
} imp_import;

typedef struct imp_ctx {
  anl_arena *arena;
  anl_diag_list *diags;
  anl_import_context *import_ctx;
  anl_buf decls;
  imp_module modules[IMP_MAX_MODULES];
  size_t module_count;
  char *root_id;
  anl_buf root_module_form;
  bool oom;
  bool track_origins;
  /* Origin tracking for the file currently being rewritten. */
  const char *cur_file;
  const char *cur_text;
  size_t cur_len;
  size_t last_off;
  size_t last_line;
  imp_origin *origins;
  size_t origin_count;
  size_t origin_cap;
  size_t pending_origin;
} imp_ctx;

typedef struct imp_rew {
  imp_ctx *ctx;
  imp_module *mod;
  imp_import imports[IMP_MAX_IMPORTS];
  size_t import_count;
  const anl_sexpr *tparams;
  bool consts_enabled;
} imp_rew;

static bool is_list(const anl_sexpr *e) { return e && e->kind == ANL_SEXPR_LIST; }
static bool is_atom(const anl_sexpr *e) { return e && e->kind == ANL_SEXPR_ATOM; }
static bool atom_is(const anl_sexpr *e, const char *t) {
  size_t n = strlen(t);
  return is_atom(e) && e->as.atom.len == n && memcmp(e->as.atom.data, t, n) == 0;
}
static bool form_is(const anl_sexpr *e, const char *t) {
  return is_list(e) && e->as.list.len > 0 && atom_is(e->as.list.items[0], t);
}
static bool append(imp_ctx *ctx, anl_buf *b, const char *p, size_t n) {
  if (!anl_buf_append(b, p, n)) { ctx->oom = true; return false; }
  return true;
}
static bool append_s(imp_ctx *ctx, anl_buf *b, const char *s) {
  return append(ctx, b, s, strlen(s));
}
static char *dup_str(imp_ctx *ctx, const char *p, size_t n) {
  char *s = (char *)anl_arena_alloc(ctx->arena, n + 1u, 1);
  if (!s) { ctx->oom = true; return NULL; }
  memcpy(s, p, n);
  s[n] = '\0';
  return s;
}
static bool fail(imp_ctx *ctx, const char *msg) {
  anl_diag d = {.code = ANL_DIAG_FORMAT, .rule = "ANL-IMPORT",
               .node = (size_t)-1, .span = {0, 0}, .message = msg};
  if (ctx->diags) anl_diag_list_push(ctx->diags, d);
  return false;
}
static bool note_origin(imp_ctx *ctx, anl_buf *out, const anl_sexpr *node,
                        size_t out_start) {
  if (!ctx->track_origins) return false;
  if (node == NULL || ctx->cur_text == NULL || ctx->cur_file == NULL) return false;
  if (out != &ctx->decls && out != &ctx->root_module_form) return false;
  size_t s = node->span.start, e = node->span.end;
  if (s >= e || e > ctx->cur_len) return false;
  if (ctx->origin_count >= IMP_MAX_ORIGINS) return false;
  if (ctx->origin_count == ctx->origin_cap) {
    size_t nc = ctx->origin_cap ? ctx->origin_cap * 2u : 256u;
    if (nc > IMP_MAX_ORIGINS) nc = IMP_MAX_ORIGINS;
    imp_origin *np = (imp_origin *)realloc(ctx->origins, nc * sizeof(*np));
    if (np == NULL) { ctx->oom = true; return false; }
    ctx->origins = np;
    ctx->origin_cap = nc;
  }
  size_t line;
  if (s >= ctx->last_off) {
    line = ctx->last_line;
    for (size_t i = ctx->last_off; i < s; ++i)
      if (ctx->cur_text[i] == '\n') line += 1;
  } else {
    line = 1;
    for (size_t i = 0; i < s; ++i)
      if (ctx->cur_text[i] == '\n') line += 1;
  }
  ctx->last_off = s;
  ctx->last_line = line;
  size_t ls = s;
  while (ls > 0 && ctx->cur_text[ls - 1] != '\n') ls -= 1;
  imp_origin *o = &ctx->origins[ctx->origin_count];
  o->out_start = out_start;
  o->out_end = out_start;
  o->line = line;
  o->col = s - ls + 1u;
  o->file = ctx->cur_file;
  o->which = (out == &ctx->decls) ? 1 : 0;
  ctx->pending_origin = ctx->origin_count;
  ctx->origin_count += 1u;
  return true;
}
static void finish_origin(imp_ctx *ctx, anl_buf *out, bool recorded) {
  if (!recorded) return;
  if (ctx->pending_origin < ctx->origin_count) {
    imp_origin *o = &ctx->origins[ctx->pending_origin];
    o->out_end = out->len;
    if (ctx->pending_origin + 1u == ctx->origin_count &&
        o->out_end <= o->out_start)
      ctx->origin_count -= 1u;
  }
  ctx->pending_origin = (size_t)-1;
}
static bool push_replayed_origin(imp_ctx *ctx, size_t out_start,
                                 size_t out_end, size_t line, size_t col,
                                 const char *file) {
  if (ctx->origin_count >= IMP_MAX_ORIGINS) return true;
  if (ctx->origin_count == ctx->origin_cap) {
    size_t nc = ctx->origin_cap ? ctx->origin_cap * 2u : 256u;
    if (nc > IMP_MAX_ORIGINS) nc = IMP_MAX_ORIGINS;
    imp_origin *np = (imp_origin *)realloc(ctx->origins, nc * sizeof(*np));
    if (np == NULL) {
      ctx->oom = true;
      return false;
    }
    ctx->origins = np;
    ctx->origin_cap = nc;
  }
  imp_origin *o = &ctx->origins[ctx->origin_count];
  o->out_start = out_start;
  o->out_end = out_end;
  o->line = line;
  o->col = col;
  o->which = 1;
  const char *src = file != NULL ? file : "";
  o->file = dup_str(ctx, src, strlen(src));
  if (o->file == NULL) return false;
  ctx->origin_count += 1u;
  return true;
}

static bool replay_cached_origins(imp_ctx *ctx,
                                  const anl_module_graph_origin *origins,
                                  size_t count, size_t decl_start) {
  for (size_t i = 0; i < count; ++i) {
    const anl_module_graph_origin *o = &origins[i];
    if (!push_replayed_origin(ctx, decl_start + o->out_start,
                              decl_start + o->out_end, o->line, o->col,
                              o->file))
      return false;
  }
  return true;
}

static bool append_len_field(imp_ctx *ctx, anl_buf *out, const char *data,
                             size_t len) {
  char head[64];
  int n = snprintf(head, sizeof head, "%zu:", len);
  if (n <= 0 || (size_t)n >= sizeof head) return fail(ctx, "module cache key field too long");
  if (!append(ctx, out, head, (size_t)n)) return false;
  if (len > 0u && !append(ctx, out, data != NULL ? data : "", len)) return false;
  return append(ctx, out, "\n", 1u);
}

static char *mangle(imp_ctx *ctx, const char *mod, const char *name) {
  size_t ml = strlen(mod), nl = strlen(name);
  anl_buf b; anl_buf_init(&b);
  for (size_t i = 0; i < ml; ++i) {
    char c = mod[i];
    if (c == '.') { if (!append(ctx, &b, "__", 2)) { anl_buf_free(&b); return NULL; } }
    else if (!append(ctx, &b, &c, 1)) { anl_buf_free(&b); return NULL; }
  }
  if (!append(ctx, &b, "__", 2) || !append(ctx, &b, name, nl)) {
    anl_buf_free(&b); return NULL;
  }
  char *r = dup_str(ctx, (const char *)b.data, b.len);
  anl_buf_free(&b);
  return r;
}
static bool list_has(char **items, size_t n, const char *s, size_t sl) {
  for (size_t i = 0; i < n; ++i)
    if (strlen(items[i]) == sl && memcmp(items[i], s, sl) == 0) return true;
  return false;
}
static bool export_has(imp_module *m, const char *s, size_t sl, bool is_type) {
  return is_type ? list_has(m->types, m->type_count, s, sl)
                 : list_has(m->fns, m->fn_count, s, sl);
}
static bool const_export_has(imp_module *m, const char *s, size_t sl) {
  return list_has(m->consts, m->const_count, s, sl);
}
static bool export_has_trait(imp_module *m, const char *s, size_t sl) {
  return list_has(m->traits, m->trait_count, s, sl);
}
static const char *resolve_trait_name(imp_rew *rw, const char *s, size_t sl,
                                      size_t *out_len) {
  imp_ctx *ctx = rw->ctx;
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_module *t = rw->imports[i].target;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      size_t rl = sl - idl - 1u;
      if (export_has_trait(t, rest, rl) || export_has(t, rest, rl, true)) {
        char *restz = dup_str(ctx, rest, rl);
        if (!restz) return NULL;
        char *m = t->mangled ? mangle(ctx, t->id, restz)
                             : dup_str(ctx, rest, rl);
        if (!m) return NULL;
        *out_len = strlen(m);
        return m;
      }
    }
  }
  if (list_has(rw->mod->traits, rw->mod->trait_count, s, sl)) {
    if (!rw->mod->mangled) { *out_len = sl; return s; }
    char *nm = dup_str(ctx, s, sl);
    if (!nm) return NULL;
    char *m = mangle(ctx, rw->mod->id, nm);
    if (!m) return NULL;
    *out_len = strlen(m);
    return m;
  }
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al != sl || memcmp(im->alias[j], s, sl) != 0) continue;
      const char *orig = im->orig[j];
      if (!export_has_trait(im->target, orig, strlen(orig)) &&
          !export_has(im->target, orig, strlen(orig), true)) continue;
      char *m = mangle(ctx, im->target->id, orig);
      if (!m) return NULL;
      *out_len = strlen(m);
      return m;
    }
  }
  *out_len = sl;
  return s;
}
static imp_module *find_module(imp_ctx *ctx, const char *id) {
  for (size_t i = 0; i < ctx->module_count; ++i)
    if (strcmp(ctx->modules[i].id, id) == 0) return &ctx->modules[i];
  return NULL;
}
static bool read_all(const char *path, anl_buf *out) {
  FILE *f = fopen(path, "rb");
  if (!f) return false;
  char buf[4096];
  size_t n;
  while ((n = fread(buf, 1, sizeof(buf), f)) > 0) {
    if (!anl_buf_append(out, buf, n)) { fclose(f); return false; }
  }
  fclose(f);
  return true;
}

static bool type_params_has(const anl_sexpr *form, const char *s, size_t sl) {
  if (!form_is(form, "type-params") || form->as.list.len != 2u) return false;
  const anl_sexpr *inner = form->as.list.items[1];
  if (!is_list(inner)) return false;
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *p = inner->as.list.items[i];
    if (is_atom(p) && p->as.atom.len == sl &&
        memcmp(p->as.atom.data, s, sl) == 0) return true;
  }
  return false;
}

static const char *resolve_name(imp_rew *rw, const char *s, size_t sl,
                                bool is_type, size_t *out_len) {
  imp_ctx *ctx = rw->ctx;
  if (is_type && type_params_has(rw->tparams, s, sl)) {
    *out_len = sl;
    return s;
  }
  /* Qualified reference: module.namespace.name */
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_module *t = rw->imports[i].target;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      size_t rl = sl - idl - 1u;
      if (export_has(t, rest, rl, is_type)) {
        char *restz = dup_str(ctx, rest, rl);
        if (!restz) return NULL;
        char *m = t->mangled ? mangle(ctx, t->id, restz) : dup_str(ctx, rest, rl);
        if (!m) return NULL;
        *out_len = strlen(m);
        return m;
      }
    }
  }
  /* Own declaration. */
  bool own = is_type ? list_has(rw->mod->types, rw->mod->type_count, s, sl)
                     : list_has(rw->mod->fns, rw->mod->fn_count, s, sl);
  if (own) {
    if (!rw->mod->mangled) { *out_len = sl; return s; }
    char *nm = dup_str(ctx, s, sl);
    if (!nm) return NULL;
    char *m = mangle(ctx, rw->mod->id, nm);
    if (!m) return NULL;
    *out_len = strlen(m);
    return m;
  }
  /* Selective import alias. */
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al != sl || memcmp(im->alias[j], s, sl) != 0) continue;
      const char *orig = im->orig[j];
      if (!export_has(im->target, orig, strlen(orig), is_type)) continue;
      char *m = mangle(ctx, im->target->id, orig);
      if (!m) return NULL;
      *out_len = strlen(m);
      return m;
    }
  }
  /* Primitive type, region, literal, binding id, etc. */
  *out_len = sl;
  return s;
}

static const char *resolve_const_name(imp_rew *rw, const char *s, size_t sl,
                                      size_t *out_len) {
  imp_ctx *ctx = rw->ctx;
  /* Qualified reference: module.namespace.NAME */
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_module *t = rw->imports[i].target;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      size_t rl = sl - idl - 1u;
      if (const_export_has(t, rest, rl)) {
        if (!t->mangled) {
          *out_len = rl;
          return rest;
        }
        char *restz = dup_str(ctx, rest, rl);
        if (!restz) return NULL;
        char *m = mangle(ctx, t->id, restz);
        if (!m) return NULL;
        *out_len = strlen(m);
        return m;
      }
    }
  }
  /* Own constant declaration (including private constants). */
  if (list_has(rw->mod->decl_consts, rw->mod->decl_const_count, s, sl)) {
    if (!rw->mod->mangled) {
      *out_len = sl;
      return s;
    }
    char *nm = dup_str(ctx, s, sl);
    if (!nm) return NULL;
    char *m = mangle(ctx, rw->mod->id, nm);
    if (!m) return NULL;
    *out_len = strlen(m);
    return m;
  }
  /* Selective import alias for a constant. */
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al != sl || memcmp(im->alias[j], s, sl) != 0) continue;
      const char *orig = im->orig[j];
      if (!const_export_has(im->target, orig, strlen(orig))) continue;
      char *m = mangle(ctx, im->target->id, orig);
      if (!m) return NULL;
      *out_len = strlen(m);
      return m;
    }
  }
  return NULL;
}

static bool write_atom_raw(imp_ctx *ctx, anl_buf *out, const anl_sexpr *e);

static bool write_binding_atom(imp_rew *rw, anl_buf *out,
                               const anl_sexpr *atom) {
  imp_ctx *ctx = rw->ctx;
  if (is_atom(atom)) {
    size_t nl = 0;
    const char *nm = resolve_const_name(rw, atom->as.atom.data,
                                        atom->as.atom.len, &nl);
    if (nm != NULL) {
      size_t start = out->len;
      bool rec = note_origin(ctx, out, atom, start);
      bool ok = append(ctx, out, nm, nl);
      finish_origin(ctx, out, rec);
      return ok;
    }
  }
  return write_atom_raw(ctx, out, atom);
}

static bool write_type(imp_rew *rw, anl_buf *out, const anl_sexpr *e) {
  imp_ctx *ctx = rw->ctx;
  if (is_atom(e)) {
    size_t nl = 0;
    const char *nm = resolve_name(rw, e->as.atom.data, e->as.atom.len, true, &nl);
    if (!nm) return false;
    return append(ctx, out, nm, nl);
  }
  if (!is_list(e)) return true;
  if (e->as.list.len == 0) return append_s(ctx, out, "()");
  if (atom_is(e->as.list.items[0], "ffi")) {
    if (!append_s(ctx, out, "(")) return false;
    for (size_t i = 0; i < e->as.list.len; ++i) {
      const anl_sexpr *it = e->as.list.items[i];
      if (i > 0 && !append_s(ctx, out, " ")) return false;
      if (is_atom(it)) { if (!append(ctx, out, it->as.atom.data, it->as.atom.len)) return false; }
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(e->as.list.items[0], "fn") && e->as.list.len == 4) {
    const anl_sexpr *params = e->as.list.items[1];
    const anl_sexpr *ret = e->as.list.items[2];
    const anl_sexpr *effects = e->as.list.items[3];
    if (!form_is(params, "params")) return fail(ctx, "invalid function type params");
    if (!form_is(ret, "ret") || ret->as.list.len != 2)
      return fail(ctx, "invalid function type ret");
    if (!form_is(effects, "effects"))
      return fail(ctx, "invalid function type effects");
    if (!append_s(ctx, out, "(fn (params")) return false;
    for (size_t i = 1; i < params->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_type(rw, out, params->as.list.items[i]))
        return false;
    }
    if (!append_s(ctx, out, ") (ret ") ||
        !write_type(rw, out, ret->as.list.items[1]) ||
        !append_s(ctx, out, ") (effects"))
      return false;
    for (size_t i = 1; i < effects->as.list.len; ++i) {
      const anl_sexpr *eff = effects->as.list.items[i];
      if (!is_atom(eff)) return fail(ctx, "effect name must be an atom");
      if (!append_s(ctx, out, " ") ||
          !append(ctx, out, eff->as.atom.data, eff->as.atom.len))
        return false;
    }
    return append_s(ctx, out, "))");
  }
  if (atom_is(e->as.list.items[0], "repr")) {
    if (!append_s(ctx, out, "(")) return false;
    for (size_t i = 0; i < e->as.list.len; ++i) {
      if (i > 0 && !append_s(ctx, out, " ")) return false;
      const anl_sexpr *it = e->as.list.items[i];
      if (!is_atom(it)) return fail(ctx, "invalid repr annotation");
      if (!append(ctx, out, it->as.atom.data, it->as.atom.len)) return false;
    }
    return append_s(ctx, out, ")");
  }
  if ((atom_is(e->as.list.items[0], "rawptr") ||
       atom_is(e->as.list.items[0], "rawptr-mut")) &&
      e->as.list.len == 2) {
    if (!append_s(ctx, out, "(") ||
        !append(ctx, out, e->as.list.items[0]->as.atom.data,
                e->as.list.items[0]->as.atom.len) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, e->as.list.items[1])) return false;
    return append_s(ctx, out, ")");
  }
  if (!append_s(ctx, out, "(")) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !append_s(ctx, out, " ")) return false;
    const anl_sexpr *it = e->as.list.items[i];
    if (i == 0 && is_atom(it)) {
      /* Resolve type constructors in applied types such as (Pair T U). */
      size_t nl = 0;
      const char *nm = resolve_name(rw, it->as.atom.data, it->as.atom.len,
                                    true, &nl);
      if (!nm) return false;
      if (!append(ctx, out, nm, nl)) return false;
    } else if (i == 0) {
      if (!write_type(rw, out, it)) return false;
    } else if (atom_is(e->as.list.items[0], "array") && i == 2) {
      if (is_atom(it)) {
        if (!append(ctx, out, it->as.atom.data, it->as.atom.len)) return false;
      } else if (!write_type(rw, out, it)) return false;
    } else if (!write_type(rw, out, it)) return false;
  }
  return append_s(ctx, out, ")");
}

static bool write_atom_raw_impl(imp_ctx *ctx, anl_buf *out, const anl_sexpr *e) {
  if (is_atom(e)) return append(ctx, out, e->as.atom.data, e->as.atom.len);
  if (e->kind == ANL_SEXPR_STRING) {
    if (!append_s(ctx, out, "\"")) return false;
    for (size_t i = 0; i < e->as.string.len; ++i) {
      unsigned char c = (unsigned char)e->as.string.data[i];
      if (c == '"' || c == '\\') {
        if (!append_s(ctx, out, "\\") || !append(ctx, out, (const char *)&c, 1)) return false;
      } else if (c == '\n') {
        if (!append_s(ctx, out, "\\n")) return false;
      } else if (c == '\r') {
        if (!append_s(ctx, out, "\\r")) return false;
      } else if (c == '\t') {
        if (!append_s(ctx, out, "\\t")) return false;
      } else if (c < 0x20u) {
        static const char hex[] = "0123456789abcdef";
        char esc[6] = {'\\', 'u', '{', hex[(c >> 4) & 15u], hex[c & 15u], '}'};
        if (!append(ctx, out, esc, 6)) return false;
      } else if (!append(ctx, out, (const char *)&c, 1)) return false;
    }
    return append_s(ctx, out, "\"");
  }
  return false;
}

static bool write_atom_raw(imp_ctx *ctx, anl_buf *out, const anl_sexpr *e) {
  size_t start = out->len;
  bool rec = note_origin(ctx, out, e, start);
  bool ok = write_atom_raw_impl(ctx, out, e);
  finish_origin(ctx, out, rec);
  return ok;
}

static bool write_sym(imp_rew *rw, anl_buf *out, const anl_sexpr *e, bool is_type) {
  if (!is_atom(e)) return fail(rw->ctx, "expected symbol atom");
  size_t nl = 0;
  const char *nm = resolve_name(rw, e->as.atom.data, e->as.atom.len, is_type, &nl);
  if (!nm) return false;
  size_t start = out->len;
  bool rec = note_origin(rw->ctx, out, e, start);
  bool ok = append(rw->ctx, out, nm, nl);
  finish_origin(rw->ctx, out, rec);
  return ok;
}

static bool write_call_target(imp_rew *rw, anl_buf *out, const anl_sexpr *target) {
  imp_ctx *ctx = rw->ctx;
  if (is_atom(target)) return write_sym(rw, out, target, false);
  if (form_is(target, "inst") && target->as.list.len >= 2 &&
      is_atom(target->as.list.items[1])) {
    if (!append_s(ctx, out, "(inst ") ||
        !write_sym(rw, out, target->as.list.items[1], false))
      return false;
    for (size_t i = 2; i < target->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") ||
          !write_type(rw, out, target->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  return fail(ctx, "call target must be a function name or (inst NAME TYPE...)");
}

static bool write_expr(imp_rew *rw, anl_buf *out, const anl_sexpr *e) {
  imp_ctx *ctx = rw->ctx;
  if (is_atom(e)) {
    if (rw->consts_enabled) return write_binding_atom(rw, out, e);
    size_t start = out->len;
    bool rec = note_origin(ctx, out, e, start);
    bool ok = append(ctx, out, e->as.atom.data, e->as.atom.len);
    finish_origin(ctx, out, rec);
    return ok;
  }
  if (e->kind == ANL_SEXPR_STRING) return write_atom_raw(ctx, out, e);
  if (!is_list(e)) return true;
  if (e->as.list.len == 0) return append_s(ctx, out, "()");
  const anl_sexpr *head = e->as.list.items[0];
  if (atom_is(head, "call") && e->as.list.len >= 2) {
    if (!append_s(ctx, out, "(call ") ||
        !write_call_target(rw, out, e->as.list.items[1])) return false;
    for (size_t i = 2; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "export.fnptr") && e->as.list.len == 2) {
    return append_s(ctx, out, "(export.fnptr ") &&
           write_sym(rw, out, e->as.list.items[1], false) &&
           append_s(ctx, out, ")");
  }
  if (atom_is(head, "fnref") && e->as.list.len == 2) {
    if (!append_s(ctx, out, "(fnref ")) return false;
    const anl_sexpr *target = e->as.list.items[1];
    if (is_list(target)) {
      if (!write_call_target(rw, out, target)) return false;
    } else if (!write_sym(rw, out, target, false)) {
      return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "const") && e->as.list.len >= 2) {
    if (!append_s(ctx, out, "(const ") || !write_type(rw, out, e->as.list.items[1]))
      return false;
    for (size_t i = 2; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_atom_raw(ctx, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "array") && e->as.list.len >= 2) {
    if (!append_s(ctx, out, "(array ") || !write_type(rw, out, e->as.list.items[1]))
      return false;
    for (size_t i = 2; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "make") && e->as.list.len >= 2) {
    if (!append_s(ctx, out, "(make ")) return false;
    const anl_sexpr *ty = e->as.list.items[1];
    if (is_atom(ty)) {
      if (!write_sym(rw, out, ty, true)) return false;
    } else if (!write_type(rw, out, ty)) {
      return false;
    }
    for (size_t i = 2; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "field") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(field ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_expr(rw, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "get") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(get ") ||
        !write_expr(rw, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "call.extern") && e->as.list.len >= 3) {
    if (!append_s(ctx, out, "(call.extern ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    for (size_t i = 3; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "extern.global.get") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(extern.global.get ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "extern.global.set") && e->as.list.len == 4) {
    if (!append_s(ctx, out, "(extern.global.set ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2]) ||
        !append_s(ctx, out, " ") ||
        !write_expr(rw, out, e->as.list.items[3])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "lib.symbol") && e->as.list.len == 4) {
    if (!append_s(ctx, out, "(lib.symbol ") ||
        !write_expr(rw, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2]) ||
        !append_s(ctx, out, " ") ||
        !write_expr(rw, out, e->as.list.items[3])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "ffi.make") && e->as.list.len >= 3) {
    if (!append_s(ctx, out, "(ffi.make ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    for (size_t i = 3; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "ffi.get") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(ffi.get ") ||
        !write_expr(rw, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "cast") && e->as.list.len == 4 && is_atom(e->as.list.items[1])) {
    if (!append_s(ctx, out, "(cast ") ||
        !write_atom_raw(ctx, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, e->as.list.items[2]) ||
        !append_s(ctx, out, " ") ||
        !write_expr(rw, out, e->as.list.items[3]) ||
        !append_s(ctx, out, ")")) return false;
    return true;
  }
  if ((atom_is(head, "sizeof") || atom_is(head, "alignof")) &&
      e->as.list.len == 2) {
    if (!append_s(ctx, out, "(") ||
        !append(ctx, out, head->as.atom.data, head->as.atom.len) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, e->as.list.items[1])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "offsetof") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(offsetof ") ||
        !write_type(rw, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "ptr.from_u64") && e->as.list.len == 3) {
    if (!append_s(ctx, out, "(ptr.from_u64 ") ||
        !write_type(rw, out, e->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_expr(rw, out, e->as.list.items[2])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "ptr.null") && e->as.list.len == 2) {
    if (!append_s(ctx, out, "(ptr.null ") ||
        !write_type(rw, out, e->as.list.items[1])) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "call.trait") && e->as.list.len >= 3u) {
    if (!append_s(ctx, out, "(call.trait ")) return false;
    const anl_sexpr *target = e->as.list.items[1];
    if (is_list(target) && target->as.list.len == 2u &&
        is_atom(target->as.list.items[0])) {
      size_t tl = 0;
      const char *tn = resolve_trait_name(rw, target->as.list.items[0]->as.atom.data,
                                          target->as.list.items[0]->as.atom.len, &tl);
      if (!tn) return false;
      if (!append_s(ctx, out, "(") || !append(ctx, out, tn, tl) ||
          !append_s(ctx, out, " ") ||
          !write_type(rw, out, target->as.list.items[1]) ||
          !append_s(ctx, out, ") ")) return false;
    } else if (is_atom(target)) {
      size_t tl = 0;
      const char *tn = resolve_trait_name(rw, target->as.atom.data,
                                          target->as.atom.len, &tl);
      if (!tn) return false;
      if (!append(ctx, out, tn, tl) || !append_s(ctx, out, " ")) return false;
    } else {
      return fail(ctx, "invalid call.trait target");
    }
    const anl_sexpr *mname = e->as.list.items[2];
    if (!is_atom(mname)) return fail(ctx, "invalid call.trait method");
    if (!write_atom_raw(ctx, out, mname)) return false;
    for (size_t i = 3; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (!append_s(ctx, out, "(")) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !append_s(ctx, out, " ")) return false;
    if (i == 0 && is_atom(e->as.list.items[i])) {
      if (!write_atom_raw(ctx, out, e->as.list.items[i])) return false;
    } else if (!write_expr(rw, out, e->as.list.items[i])) {
      return false;
    }
  }
  return append_s(ctx, out, ")");
}

static bool appendf(imp_ctx *ctx, anl_buf *out, const char *fmt, ...) {
  char buf[256];
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  if (n < 0 || (size_t)n >= sizeof(buf)) return fail(ctx, "generated coroutine text too long");
  return append(ctx, out, buf, (size_t)n);
}

static bool write_gen_name(imp_rew *rw, anl_buf *out, const anl_sexpr *name, const char *suffix) {
  if (!is_atom(name)) return fail(rw->ctx, "invalid coroutine name");
  anl_buf nm; anl_buf_init(&nm);
  bool ok = append(rw->ctx, &nm, name->as.atom.data, name->as.atom.len) &&
            append_s(rw->ctx, &nm, suffix);
  if (!ok) { anl_buf_free(&nm); return false; }
  char *nz = dup_str(rw->ctx, (const char *)nm.data, nm.len);
  anl_buf_free(&nm);
  if (!nz) return false;
  if (rw->mod->mangled) {
    char *mg = mangle(rw->ctx, rw->mod->id, nz);
    if (!mg) return false;
    bool rok = append_s(rw->ctx, out, mg);
    return rok;
  }
  return append_s(rw->ctx, out, nz);
}

typedef struct coro_local {
  const anl_sexpr *name;
  size_t slot;
} coro_local;

static bool coro_atom_same(const anl_sexpr *a, const anl_sexpr *b) {
  return a && b && a->kind == ANL_SEXPR_ATOM && b->kind == ANL_SEXPR_ATOM &&
         a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static int coro_find_local(const coro_local *locals, size_t n, const anl_sexpr *name) {
  for (size_t i = 0; i < n; ++i)
    if (coro_atom_same(locals[i].name, name)) return (int)i;
  return -1;
}

static bool coro_store_slot(imp_rew *rw, anl_buf *out, size_t slot, const anl_sexpr *var) {
  imp_ctx *ctx = rw->ctx;
  return append_s(ctx, out, "(if (coro.slot_set h (const u32 ") && appendf(ctx, out, "%zu", slot) &&
         append_s(ctx, out, ") ") && write_atom_raw(ctx, out, var) && append_s(ctx, out, ") (do) (do)) ");
}

static bool coro_is_do_block(const anl_sexpr *e) {
  return is_list(e) && e->as.list.len >= 1 && atom_is(e->as.list.items[0], "do");
}

typedef enum coro_skind {
  CORO_SK_LET, CORO_SK_SET, CORO_SK_IF, CORO_SK_YIELD, CORO_SK_RETURN, CORO_SK_GOTO, CORO_SK_FALLBACK
} coro_skind;

typedef struct coro_state {
  coro_skind kind;
  const anl_sexpr *expr;
  const anl_sexpr *var;
  size_t next;
  size_t tstate;
  size_t estate;
} coro_state;

typedef struct coro_builder {
  imp_rew *rw;
  const anl_sexpr *effects;
  coro_local *locals;
  size_t local_count;
  size_t param_count;
  coro_state states[512];
  size_t state_count;
} coro_builder;

static int coro_add_state(coro_builder *b, coro_skind kind, const anl_sexpr *expr,
                          const anl_sexpr *var, size_t next, size_t ts, size_t es) {
  if (b->state_count >= 512u) return -1;
  size_t id = b->state_count++;
  coro_state *st = &b->states[id];
  st->kind = kind; st->expr = expr; st->var = var; st->next = next; st->tstate = ts; st->estate = es;
  return (int)id;
}

static bool coro_compile_list(coro_builder *b, const anl_sexpr *const *items, size_t lo, size_t hi,
                              size_t succ, size_t brk, size_t cont, size_t *out_entry);

static bool coro_compile_stmt(coro_builder *b, const anl_sexpr *st, size_t succ, size_t brk, size_t cont, size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  if (!is_list(st) || st->as.list.len < 1 || !is_atom(st->as.list.items[0]))
    return fail(ctx, "unsupported statement inside coro");
  const anl_sexpr *head = st->as.list.items[0];
  if (atom_is(head, "let") || atom_is(head, "set")) {
    if (st->as.list.len != 3 || !is_atom(st->as.list.items[1]))
      return fail(ctx, "coro let/set expects (let NAME EXPR)");
    int li = coro_find_local(b->locals, b->local_count, st->as.list.items[1]);
    if (li < 0) return fail(ctx, "coro local must be declared with let");
    int id = coro_add_state(b, atom_is(head, "let") ? CORO_SK_LET : CORO_SK_SET,
                            st->as.list.items[2], st->as.list.items[1], succ, 0, 0);
    if (id < 0) return fail(ctx, "too many coro states");
    *out_entry = (size_t)id; return true;
  }
  if (atom_is(head, "yield")) {
    if (st->as.list.len != 2) return fail(ctx, "yield takes one expression");
    int id = coro_add_state(b, CORO_SK_YIELD, st->as.list.items[1], NULL, succ, 0, 0);
    if (id < 0) return fail(ctx, "too many coro states");
    *out_entry = (size_t)id; return true;
  }
  if (atom_is(head, "return")) {
    if (st->as.list.len != 2) return fail(ctx, "return takes one expression");
    int id = coro_add_state(b, CORO_SK_RETURN, st->as.list.items[1], NULL, succ, 0, 0);
    if (id < 0) return fail(ctx, "too many coro states");
    *out_entry = (size_t)id; return true;
  }
  if (atom_is(head, "if")) {
    if (st->as.list.len != 3 && st->as.list.len != 4) return fail(ctx, "coro if expects (if COND (do ...) [(do ...)])");
    if (!coro_is_do_block(st->as.list.items[2])) return fail(ctx, "coro if then branch must be (do ...)");
    size_t then_entry = succ;
    const anl_sexpr *tb = st->as.list.items[2];
    if (!coro_compile_list(b, (const anl_sexpr *const *)tb->as.list.items, 1, tb->as.list.len, succ, brk, cont, &then_entry)) return false;
    size_t else_entry = succ;
    if (st->as.list.len == 4) {
      if (!coro_is_do_block(st->as.list.items[3])) return fail(ctx, "coro if else branch must be (do ...)");
      const anl_sexpr *eb = st->as.list.items[3];
      if (!coro_compile_list(b, (const anl_sexpr *const *)eb->as.list.items, 1, eb->as.list.len, succ, brk, cont, &else_entry)) return false;
    }
    int id = coro_add_state(b, CORO_SK_IF, st->as.list.items[1], NULL, 0, then_entry, else_entry);
    if (id < 0) return fail(ctx, "too many coro states");
    *out_entry = (size_t)id; return true;
  }
  if (atom_is(head, "while")) {
    if (st->as.list.len != 3 || !coro_is_do_block(st->as.list.items[2]))
      return fail(ctx, "coro while expects (while COND (do ...))");
    int hid = coro_add_state(b, CORO_SK_IF, st->as.list.items[1], NULL, 0, 0, succ);
    if (hid < 0) return fail(ctx, "too many coro states");
    size_t body_entry = (size_t)hid;
    const anl_sexpr *bb = st->as.list.items[2];
    if (!coro_compile_list(b, (const anl_sexpr *const *)bb->as.list.items, 1, bb->as.list.len, (size_t)hid, succ, (size_t)hid, &body_entry)) return false;
    b->states[hid].tstate = body_entry;
    *out_entry = (size_t)hid; return true;
  }
  if (atom_is(head, "break") || atom_is(head, "continue")) {
    if (st->as.list.len != 1) return fail(ctx, "break/continue take no arguments");
    size_t target = atom_is(head, "break") ? brk : cont;
    if (target == (size_t)-1) return fail(ctx, "break/continue outside coroutine while loop");
    int id = coro_add_state(b, CORO_SK_GOTO, NULL, NULL, target, 0, 0);
    if (id < 0) return fail(ctx, "too many coro states");
    *out_entry = (size_t)id; return true;
  }
  return fail(ctx, "coro currently supports let/set/if/while/yield/return/break/continue statements");
}

static bool coro_compile_list(coro_builder *b, const anl_sexpr *const *items, size_t lo, size_t hi,
                              size_t succ, size_t brk, size_t cont, size_t *out_entry) {
  size_t cur = succ;
  for (size_t i = hi; i > lo; --i) {
    size_t entry = cur;
    if (!coro_compile_stmt(b, items[i - 1u], cur, brk, cont, &entry)) return false;
    cur = entry;
  }
  *out_entry = cur;
  return true;
}

static bool coro_scan_locals(coro_builder *b, const anl_sexpr *st) {
  imp_ctx *ctx = b->rw->ctx;
  if (!is_list(st) || st->as.list.len < 1 || !is_atom(st->as.list.items[0]))
    return fail(ctx, "unsupported statement inside coro");
  const anl_sexpr *head = st->as.list.items[0];
  if (atom_is(head, "let")) {
    if (st->as.list.len != 3 || !is_atom(st->as.list.items[1]))
      return fail(ctx, "coro let expects (let NAME EXPR)");
    if (coro_find_local(b->locals, b->local_count, st->as.list.items[1]) < 0) {
      if (b->local_count >= 64u) return fail(ctx, "too many coro locals");
      b->locals[b->local_count].name = st->as.list.items[1];
      b->locals[b->local_count].slot = b->param_count + b->local_count;
      b->local_count++;
    }
    return true;
  }
  if (atom_is(head, "if")) {
    if (st->as.list.len < 3) return fail(ctx, "coro if expects condition and branch");
    for (size_t k = 2; k < st->as.list.len; ++k) {
      const anl_sexpr *blk = st->as.list.items[k];
      if (!coro_is_do_block(blk)) return fail(ctx, "coro if branch must be (do ...)");
      for (size_t j = 1; j < blk->as.list.len; ++j)
        if (!coro_scan_locals(b, blk->as.list.items[j])) return false;
    }
    return true;
  }
  if (atom_is(head, "while")) {
    if (st->as.list.len != 3 || !coro_is_do_block(st->as.list.items[2]))
      return fail(ctx, "coro while expects (while COND (do ...))");
    const anl_sexpr *blk = st->as.list.items[2];
    for (size_t j = 1; j < blk->as.list.len; ++j)
      if (!coro_scan_locals(b, blk->as.list.items[j])) return false;
    return true;
  }
  return true;
}

static bool write_coro_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (decl->as.list.len < 7 || !is_atom(decl->as.list.items[1]))
    return fail(ctx, "coro must be (coro NAME (params ...) (ret i64) (yield i64) (effects ...) BODY...)");
  const anl_sexpr *name = decl->as.list.items[1];
  size_t base = 2;
  while (base < decl->as.list.len &&
         (form_is(decl->as.list.items[base], "private") || form_is(decl->as.list.items[base], "pub"))) base++;
  if (base < decl->as.list.len && form_is(decl->as.list.items[base], "doc")) base++;
  if (decl->as.list.len < base + 5u) return fail(ctx, "coro signature incomplete");
  const anl_sexpr *params = decl->as.list.items[base];
  const anl_sexpr *ret = decl->as.list.items[base + 1u];
  const anl_sexpr *yield = decl->as.list.items[base + 2u];
  const anl_sexpr *effects = decl->as.list.items[base + 3u];
  size_t body_start = base + 4u;
  if (!form_is(params, "params") || !form_is(ret, "ret") || !form_is(yield, "yield") || !form_is(effects, "effects"))
    return fail(ctx, "coro signature must be params/ret/yield/effects");
  if (ret->as.list.len != 2 || !is_atom(ret->as.list.items[1]) || !atom_is(ret->as.list.items[1], "i64") ||
      yield->as.list.len != 2 || !is_atom(yield->as.list.items[1]) || !atom_is(yield->as.list.items[1], "i64"))
    return fail(ctx, "coro yield syntax currently supports i64 ret/yield");
  size_t param_count = params->as.list.len - 1u;
  if (param_count > 32u) return fail(ctx, "too many coro params");
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *p = params->as.list.items[i];
    if (!is_list(p) || p->as.list.len != 2 || !is_atom(p->as.list.items[0]) ||
        !is_atom(p->as.list.items[1]) || !atom_is(p->as.list.items[1], "i64"))
      return fail(ctx, "coro currently supports i64 params only");
  }
  coro_builder b;
  memset(&b, 0, sizeof(b));
  b.rw = rw; b.effects = effects; b.param_count = param_count;
  b.locals = (coro_local *)calloc(64u, sizeof(coro_local));
  if (!b.locals) return false;
  for (size_t i = body_start; i < decl->as.list.len; ++i) {
    if (!coro_scan_locals(&b, decl->as.list.items[i])) { free(b.locals); return false; }
  }
  if (param_count + b.local_count > 256u) { free(b.locals); return fail(ctx, "too many coro slots"); }
  int fb = coro_add_state(&b, CORO_SK_FALLBACK, NULL, NULL, 0, 0, 0);
  if (fb < 0) { free(b.locals); return fail(ctx, "too many coro states"); }
  size_t entry = (size_t)fb;
  if (!coro_compile_list(&b, (const anl_sexpr *const *)decl->as.list.items, body_start, decl->as.list.len, (size_t)fb, (size_t)-1, (size_t)-1, &entry)) {
    free(b.locals); return false;
  }
  const size_t total_slots = param_count + b.local_count;

  /* Factory: NAME_new */
  if (!append_s(ctx, out, "    (fn ") || !write_gen_name(rw, out, name, "_new") ||
      !append_s(ctx, out, "\n      ") || !write_expr(rw, out, params) ||
      !append_s(ctx, out, "\n      (ret i64)\n      ") || !write_expr(rw, out, effects) ||
      !append_s(ctx, out, "\n      (let h (coro.new (const i64 ") || !appendf(ctx, out, "%zu", entry) ||
      !append_s(ctx, out, ") (const u32 ") || !appendf(ctx, out, "%zu", total_slots) ||
      !append_s(ctx, out, "))) "))
    { free(b.locals); return false; }
  for (size_t i = 1; i < params->as.list.len; ++i) {
    if (!append_s(ctx, out, "(if (coro.slot_set h (const u32 ") || !appendf(ctx, out, "%zu", i - 1u) ||
        !append_s(ctx, out, ") ") || !write_atom_raw(ctx, out, params->as.list.items[i]->as.list.items[0]) ||
        !append_s(ctx, out, ") (do) (do)) "))
      { free(b.locals); return false; }
  }
  if (!append_s(ctx, out, "(return h))\n")) { free(b.locals); return false; }

  /* Resume: NAME_next */
  if (!append_s(ctx, out, "    (fn ") || !write_gen_name(rw, out, name, "_next") ||
      !append_s(ctx, out, "\n      (params (h i64))\n      (ret i64)\n      ") || !write_expr(rw, out, effects) ||
      !append_s(ctx, out, "\n      (let st (coro.state h)) "))
    { free(b.locals); return false; }
  for (size_t pi = 1; pi < params->as.list.len; ++pi) {
    const anl_sexpr *pn = params->as.list.items[pi]->as.list.items[0];
    if (!append_s(ctx, out, "(let ") || !write_atom_raw(ctx, out, pn) ||
        !append_s(ctx, out, " (coro.slot_get h (const u32 ") || !appendf(ctx, out, "%zu", pi - 1u) ||
        !append_s(ctx, out, "))) ")) { free(b.locals); return false; }
  }
  for (size_t li = 0; li < b.local_count; ++li) {
    if (!append_s(ctx, out, "(let ") || !write_atom_raw(ctx, out, b.locals[li].name) ||
        !append_s(ctx, out, " (coro.slot_get h (const u32 ") || !appendf(ctx, out, "%zu", b.locals[li].slot) ||
        !append_s(ctx, out, "))) ")) { free(b.locals); return false; }
  }
  if (!append_s(ctx, out, "(while (const bool true) (do "))
    { free(b.locals); return false; }
  for (size_t si = 0; si < b.state_count; ++si) {
    const coro_state *st = &b.states[si];
    if (!append_s(ctx, out, "(if (eq st (const i64 ") || !appendf(ctx, out, "%zu", si) ||
        !append_s(ctx, out, ")) (do ")) { free(b.locals); return false; }
    if (st->kind == CORO_SK_LET || st->kind == CORO_SK_SET) {
      int li = coro_find_local(b.locals, b.local_count, st->var);
      if (li < 0) { free(b.locals); return fail(ctx, "coro local not found"); }
      if (!append_s(ctx, out, st->kind == CORO_SK_LET ? "(set " : "(set ") ||
          !write_atom_raw(ctx, out, st->var) || !append_s(ctx, out, " ") ||
          !write_expr(rw, out, st->expr) || !append_s(ctx, out, ") "))
        { free(b.locals); return false; }
      if (!coro_store_slot(rw, out, b.locals[li].slot, st->var)) { free(b.locals); return false; }
      if (!append_s(ctx, out, "(set st (const i64 ") || !appendf(ctx, out, "%zu", st->next) ||
          !append_s(ctx, out, ")) ")) { free(b.locals); return false; }
    } else if (st->kind == CORO_SK_IF) {
      if (!append_s(ctx, out, "(if ") || !write_expr(rw, out, st->expr) ||
          !append_s(ctx, out, " (do (set st (const i64 ") || !appendf(ctx, out, "%zu", st->tstate) ||
          !append_s(ctx, out, "))) (do (set st (const i64 ") || !appendf(ctx, out, "%zu", st->estate) ||
          !append_s(ctx, out, ")))) ")) { free(b.locals); return false; }
    } else if (st->kind == CORO_SK_YIELD) {
      if (!append_s(ctx, out, "(coro.set_state h (const i64 ") || !appendf(ctx, out, "%zu", st->next) ||
          !append_s(ctx, out, ")) (return ") || !write_expr(rw, out, st->expr) ||
          !append_s(ctx, out, ") ")) { free(b.locals); return false; }
    } else if (st->kind == CORO_SK_RETURN) {
      if (!append_s(ctx, out, "(coro.set_done h (const bool true)) (return ") ||
          !write_expr(rw, out, st->expr) || !append_s(ctx, out, ") ")) { free(b.locals); return false; }
    } else if (st->kind == CORO_SK_GOTO) {
      if (!append_s(ctx, out, "(set st (const i64 ") || !appendf(ctx, out, "%zu", st->next) ||
          !append_s(ctx, out, ")) ")) { free(b.locals); return false; }
    } else {
      if (!append_s(ctx, out, "(coro.set_done h (const bool true)) (return (const i64 0)) "))
        { free(b.locals); return false; }
    }
    if (!append_s(ctx, out, ") (do)) ")) { free(b.locals); return false; }
  }
  if (!append_s(ctx, out, ")) (return (const i64 0)))\n")) { free(b.locals); return false; }

  /* Done/free helpers */
  if (!append_s(ctx, out, "    (fn ") || !write_gen_name(rw, out, name, "_done") ||
      !append_s(ctx, out, "\n      (params (h i64))\n      (ret bool)\n      ") || !write_expr(rw, out, effects) ||
      !append_s(ctx, out, " (return (coro.done h)))\n")) { free(b.locals); return false; }
  if (!append_s(ctx, out, "    (fn ") || !write_gen_name(rw, out, name, "_free") ||
      !append_s(ctx, out, "\n      (params (h i64))\n      (ret unit)\n      ") || !write_expr(rw, out, effects) ||
      !append_s(ctx, out, " (coro.free h) (return (const unit)))\n")) { free(b.locals); return false; }
  free(b.locals);
  return true;
}

static bool write_field_part(imp_rew *rw, anl_buf *out, const anl_sexpr *f) {
  imp_ctx *ctx = rw->ctx;
  if (!form_is(f, "field") || f->as.list.len != 3 ||
      !is_atom(f->as.list.items[1]))
    return fail(ctx, "invalid field declaration");
  if (!append_s(ctx, out, "(field ") ||
      !write_atom_raw(ctx, out, f->as.list.items[1]) ||
      !append_s(ctx, out, " ") ||
      !write_type(rw, out, f->as.list.items[2]) ||
      !append_s(ctx, out, ")")) return false;
  return true;
}

static bool write_trait_or_impl_method(imp_rew *rw, anl_buf *out,
                                       const anl_sexpr *method,
                                       bool with_body) {
  imp_ctx *ctx = rw->ctx;
  if (!form_is(method, "fn") || method->as.list.len < 5u ||
      !is_atom(method->as.list.items[1])) {
    return fail(ctx, "malformed trait/impl method");
  }
  if (!append_s(ctx, out, "      (fn ") ||
      !write_atom_raw(ctx, out, method->as.list.items[1])) return false;
  const anl_sexpr *regions = NULL;
  const anl_sexpr *outlives = NULL;
  const anl_sexpr *params = NULL;
  const anl_sexpr *ret = NULL;
  const anl_sexpr *effects = NULL;
  const anl_sexpr *safety = NULL;
  size_t body_start = method->as.list.len;
  for (size_t i = 2; i < method->as.list.len; ++i) {
    const anl_sexpr *part = method->as.list.items[i];
    if (form_is(part, "regions")) { regions = part; continue; }
    if (form_is(part, "outlives")) { outlives = part; continue; }
    if (form_is(part, "params")) { params = part; continue; }
    if (form_is(part, "ret")) { ret = part; continue; }
    if (form_is(part, "effects")) { effects = part; continue; }
    if (form_is(part, "safety")) { safety = part; continue; }
    if (form_is(part, "inline") || form_is(part, "doc")) {
      if (!append_s(ctx, out, "\n        ") ||
          !write_expr(rw, out, part)) return false;
      continue;
    }
    if (with_body) {
      body_start = i;
      break;
    }
    return fail(ctx, "unsupported field in trait method");
  }
  if (params == NULL || ret == NULL || ret->as.list.len != 2u ||
      effects == NULL) {
    return fail(ctx, "incomplete trait/impl method signature");
  }
  if (regions != NULL) {
    if (!append_s(ctx, out, "\n        (regions")) return false;
    for (size_t i = 1; i < regions->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") ||
          !write_atom_raw(ctx, out, regions->as.list.items[i])) return false;
    }
    if (!append_s(ctx, out, ")")) return false;
  }
  if (outlives != NULL) {
    if (!append_s(ctx, out, "\n        (outlives")) return false;
    for (size_t i = 1; i < outlives->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") ||
          !write_atom_raw(ctx, out, outlives->as.list.items[i])) return false;
    }
    if (!append_s(ctx, out, ")")) return false;
  }
  if (!append_s(ctx, out, "\n        (params")) return false;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (!is_list(param) || param->as.list.len != 2u ||
        !is_atom(param->as.list.items[0])) {
      return fail(ctx, "invalid trait/impl method parameter");
    }
    if (!append_s(ctx, out, " (") ||
        !write_atom_raw(ctx, out, param->as.list.items[0]) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, param->as.list.items[1]) ||
        !append_s(ctx, out, ")")) return false;
  }
  if (!append_s(ctx, out, ")\n        (ret ") ||
      !write_type(rw, out, ret->as.list.items[1]) ||
      !append_s(ctx, out, ")\n        ") ||
      !write_expr(rw, out, effects)) return false;
  if (safety != NULL) {
    if (!append_s(ctx, out, "\n        ") ||
        !write_expr(rw, out, safety)) return false;
  }
  if (with_body) {
    bool saved_consts = rw->consts_enabled;
    rw->consts_enabled = true;
    bool body_ok = true;
    for (size_t i = body_start; i < method->as.list.len; ++i) {
      if (!append_s(ctx, out, "\n        ") ||
          !write_expr(rw, out, method->as.list.items[i])) {
        body_ok = false;
        break;
      }
    }
    rw->consts_enabled = saved_consts;
    if (!body_ok) return false;
  }
  return append_s(ctx, out, ")\n");
}

static bool write_trait_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (!form_is(decl, "trait") || decl->as.list.len < 3u ||
      !is_atom(decl->as.list.items[1])) {
    return fail(ctx, "malformed trait declaration");
  }
  const anl_sexpr *name = decl->as.list.items[1];
  size_t nl = 0;
  const char *nm = resolve_trait_name(rw, name->as.atom.data,
                                      name->as.atom.len, &nl);
  if (nm == NULL) return false;
  if (!append_s(ctx, out, "    (trait ") || !append(ctx, out, nm, nl)) {
    return false;
  }
  const anl_sexpr *saved_tp = rw->tparams;
  rw->tparams = NULL;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    if (!append_s(ctx, out, "\n") ||
        !write_trait_or_impl_method(rw, out, decl->as.list.items[i], false)) {
      rw->tparams = saved_tp;
      return false;
    }
  }
  rw->tparams = saved_tp;
  return append_s(ctx, out, ")\n");
}

static bool write_impl_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (!form_is(decl, "impl") || decl->as.list.len < 3u ||
      !is_atom(decl->as.list.items[1])) {
    return fail(ctx, "malformed impl declaration");
  }
  const anl_sexpr *tname = decl->as.list.items[1];
  size_t tl = 0;
  const char *tn = resolve_trait_name(rw, tname->as.atom.data,
                                      tname->as.atom.len, &tl);
  if (tn == NULL) return false;
  if (!append_s(ctx, out, "    (impl ") || !append(ctx, out, tn, tl) ||
      !append_s(ctx, out, " ") ||
      !write_type(rw, out, decl->as.list.items[2])) return false;
  const anl_sexpr *saved_tp = rw->tparams;
  rw->tparams = NULL;
  for (size_t i = 3; i < decl->as.list.len; ++i) {
    if (!append_s(ctx, out, "\n") ||
        !write_trait_or_impl_method(rw, out, decl->as.list.items[i], true)) {
      rw->tparams = saved_tp;
      return false;
    }
  }
  rw->tparams = saved_tp;
  return append_s(ctx, out, ")\n");
}

static bool write_bounds_form(imp_rew *rw, anl_buf *out,
                              const anl_sexpr *form) {
  imp_ctx *ctx = rw->ctx;
  if (!form_is(form, "bounds") && !form_is(form, "where")) {
    return fail(ctx, "invalid bounds clause");
  }
  if (!append_s(ctx, out, "(") ||
      !write_atom_raw(ctx, out, form->as.list.items[0])) return false;
  for (size_t i = 1; i < form->as.list.len; ++i) {
    const anl_sexpr *ob = form->as.list.items[i];
    if (!is_list(ob) || ob->as.list.len != 2u ||
        !is_atom(ob->as.list.items[0])) {
      return fail(ctx, "invalid bounds obligation");
    }
    size_t tl = 0;
    const anl_sexpr *tr = ob->as.list.items[0];
    const char *tn = resolve_trait_name(rw, tr->as.atom.data,
                                        tr->as.atom.len, &tl);
    if (tn == NULL) return false;
    if (!append_s(ctx, out, " (") || !append(ctx, out, tn, tl) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, ob->as.list.items[1]) ||
        !append_s(ctx, out, ")")) return false;
  }
  return append_s(ctx, out, ")");
}

static bool write_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (form_is(decl, "coro")) return write_coro_decl(rw, decl);
  if (form_is(decl, "const") && decl->as.list.len >= 4 &&
      is_atom(decl->as.list.items[1])) {
    size_t pos = 2u;
    while (pos < decl->as.list.len &&
           (form_is(decl->as.list.items[pos], "private") ||
            form_is(decl->as.list.items[pos], "pub"))) {
      if (decl->as.list.items[pos]->as.list.len != 1u)
        return fail(ctx, "visibility annotation takes no arguments");
      pos += 1u;
    }
    if (decl->as.list.len != pos + 2u)
      return fail(ctx, "top-level const must be (const NAME TYPE EXPR)");
    if (!append_s(ctx, out, "    (const ")) return false;
    const anl_sexpr *nm = decl->as.list.items[1];
    if (rw->mod->mangled) {
      char *local = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
      if (!local) return false;
      char *mg = mangle(ctx, rw->mod->id, local);
      if (!mg) return false;
      if (!append_s(ctx, out, mg)) return false;
    } else if (!write_atom_raw(ctx, out, nm)) {
      return false;
    }
    if (!append_s(ctx, out, " ") ||
        !write_type(rw, out, decl->as.list.items[pos]) ||
        !append_s(ctx, out, " ")) return false;
    bool saved_consts = rw->consts_enabled;
    rw->consts_enabled = true;
    bool ok = write_expr(rw, out, decl->as.list.items[pos + 1u]);
    rw->consts_enabled = saved_consts;
    if (!ok) return false;
    return append_s(ctx, out, ")\n");
  }
  if (form_is(decl, "trait")) return write_trait_decl(rw, decl);
  if (form_is(decl, "impl")) return write_impl_decl(rw, decl);
  if (form_is(decl, "type") && decl->as.list.len >= 3) {
    if (!append_s(ctx, out, "    (type ") ||
        !write_atom_raw(ctx, out, decl->as.list.items[1]) ||
        !append_s(ctx, out, " ") ||
        !write_sym(rw, out, decl->as.list.items[2], true)) return false;
    const anl_sexpr *tparams = NULL;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      if (form_is(decl->as.list.items[i], "type-params")) {
        tparams = decl->as.list.items[i];
        break;
      }
    }
    rw->tparams = tparams;
    for (size_t i = 3; i < decl->as.list.len; ++i) {
      const anl_sexpr *part = decl->as.list.items[i];
      if (form_is(part, "private") || form_is(part, "pub")) continue;
      if (!append_s(ctx, out, " ")) return false;
      if (form_is(part, "type-params")) {
        if (!write_expr(rw, out, part)) return false;
      } else if (form_is(part, "field")) {
        if (!write_field_part(rw, out, part)) return false;
      } else if (form_is(part, "variant")) {
        if (part->as.list.len < 2 || !is_atom(part->as.list.items[1]))
          return fail(ctx, "invalid variant declaration");
        if (!append_s(ctx, out, "(variant ") ||
            !write_atom_raw(ctx, out, part->as.list.items[1])) return false;
        for (size_t j = 2; j < part->as.list.len; ++j) {
          if (!append_s(ctx, out, " ")) return false;
          const anl_sexpr *sub = part->as.list.items[j];
          if (form_is(sub, "field")) {
            if (!write_field_part(rw, out, sub)) return false;
          } else if (!write_expr(rw, out, sub)) {
            return false;
          }
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (!write_type(rw, out, part)) {
        return false;
      }
    }
    rw->tparams = NULL;
    return append_s(ctx, out, ")\n");
  }
  if (form_is(decl, "fn") && decl->as.list.len >= 5) {
    if (!append_s(ctx, out, "    (fn ") ||
        !write_sym(rw, out, decl->as.list.items[1], false) ||
        !append_s(ctx, out, "\n      ")) return false;
    size_t base = 2;
    while (base < decl->as.list.len &&
           (form_is(decl->as.list.items[base], "private") ||
            form_is(decl->as.list.items[base], "pub"))) base += 1;
    const anl_sexpr *inline_attr = NULL;
    if (base < decl->as.list.len && form_is(decl->as.list.items[base], "inline")) {
      inline_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *doc_attr = NULL;
    if (base < decl->as.list.len && form_is(decl->as.list.items[base], "doc")) {
      doc_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *tparams_attr = NULL;
    if (base < decl->as.list.len && form_is(decl->as.list.items[base], "type-params")) {
      tparams_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *bounds_attr = NULL;
    if (base < decl->as.list.len &&
        (form_is(decl->as.list.items[base], "bounds") ||
         form_is(decl->as.list.items[base], "where"))) {
      bounds_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *regions_attr = NULL;
    if (base < decl->as.list.len && form_is(decl->as.list.items[base], "regions")) {
      regions_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *outlives_attr = NULL;
    if (base < decl->as.list.len && form_is(decl->as.list.items[base], "outlives")) {
      outlives_attr = decl->as.list.items[base];
      base += 1;
    }
    const anl_sexpr *params = decl->as.list.items[base];
    if (!form_is(params, "params")) return fail(ctx, "invalid fn params");
    rw->tparams = tparams_attr;
    if (inline_attr != NULL) {
      if (!write_expr(rw, out, inline_attr) || !append_s(ctx, out, "\n      ")) return false;
    }
    if (doc_attr != NULL) {
      if (!write_expr(rw, out, doc_attr) || !append_s(ctx, out, "\n      ")) return false;
    }
    if (tparams_attr != NULL) {
      if (!write_expr(rw, out, tparams_attr) || !append_s(ctx, out, "\n      ")) return false;
    }
    if (bounds_attr != NULL) {
      if (!write_bounds_form(rw, out, bounds_attr) ||
          !append_s(ctx, out, "\n      ")) return false;
    }
    if (regions_attr != NULL) {
      if (!append_s(ctx, out, "(regions")) return false;
      for (size_t i = 1; i < regions_attr->as.list.len; ++i) {
        if (!append_s(ctx, out, " ") ||
            !write_atom_raw(ctx, out, regions_attr->as.list.items[i])) return false;
      }
      if (!append_s(ctx, out, ")\n      ")) return false;
    }
    if (outlives_attr != NULL) {
      if (!append_s(ctx, out, "(outlives")) return false;
      for (size_t i = 1; i < outlives_attr->as.list.len; ++i) {
        if (!append_s(ctx, out, " ") ||
            !write_atom_raw(ctx, out, outlives_attr->as.list.items[i])) return false;
      }
      if (!append_s(ctx, out, ")\n      ")) return false;
    }
    if (!append_s(ctx, out, "(params")) return false;
    for (size_t i = 1; i < params->as.list.len; ++i) {
      const anl_sexpr *p = params->as.list.items[i];
      if (!is_list(p) || p->as.list.len != 2) return fail(ctx, "invalid param");
      if (!append_s(ctx, out, " (") ||
          !write_binding_atom(rw, out, p->as.list.items[0]) ||
          !append_s(ctx, out, " ") ||
          !write_type(rw, out, p->as.list.items[1]) ||
          !append_s(ctx, out, ")")) return false;
    }
    if (!append_s(ctx, out, ")\n      ")) return false;
    const anl_sexpr *ret = decl->as.list.items[base + 1u];
    if (!form_is(ret, "ret") || ret->as.list.len != 2) return fail(ctx, "invalid ret");
    if (!append_s(ctx, out, "(ret ") || !write_type(rw, out, ret->as.list.items[1]) ||
        !append_s(ctx, out, ")\n      ")) return false;
    if (!write_expr(rw, out, decl->as.list.items[base + 2u]) ||
        !append_s(ctx, out, "\n")) return false;
    size_t idx = base + 3u;
    if (decl->as.list.len > idx && form_is(decl->as.list.items[idx], "safety")) {
      if (!append_s(ctx, out, "      ") || !write_expr(rw, out, decl->as.list.items[idx]) ||
          !append_s(ctx, out, "\n")) return false;
      idx += 1u;
    }
    if (decl->as.list.len > idx && form_is(decl->as.list.items[idx], "export")) {
      if (!append_s(ctx, out, "      ") || !write_expr(rw, out, decl->as.list.items[idx]) ||
          !append_s(ctx, out, "\n")) return false;
      idx += 1u;
    }
    if (!append_s(ctx, out, "      ")) return false;
    bool saved_consts = rw->consts_enabled;
    rw->consts_enabled = true;
    bool body_ok = true;
    for (size_t i = idx; i < decl->as.list.len; ++i) {
      if (i > idx && !append_s(ctx, out, " ")) { body_ok = false; break; }
      if (!write_expr(rw, out, decl->as.list.items[i])) { body_ok = false; break; }
    }
    rw->consts_enabled = saved_consts;
    rw->tparams = NULL;
    if (!body_ok) return false;
    return append_s(ctx, out, ")\n");
  }
  return fail(ctx, "unsupported top-level declaration");
}

static bool item_is_private(const anl_sexpr *item) {
  if (!is_list(item)) return false;
  for (size_t i = 2; i < item->as.list.len; ++i)
    if (form_is(item->as.list.items[i], "private")) return true;
  return false;
}
static anl_status process_file_impl(imp_ctx *ctx, const char *path, bool is_root,
                                    imp_module **out_mod);
static anl_status process_anh_file(imp_ctx *ctx, const char *path,
                                   imp_module **out_mod);

static bool import_path_has_suffix(const char *path, const char *suffix) {
  size_t pl = strlen(path);
  size_t sl = strlen(suffix);
  return pl >= sl && memcmp(path + pl - sl, suffix, sl) == 0;
}

static anl_status process_file(imp_ctx *ctx, const char *path, bool is_root,
                               imp_module **out_mod) {
  const char *saved_file = ctx->cur_file;
  const char *saved_text = ctx->cur_text;
  size_t saved_len = ctx->cur_len;
  size_t saved_off = ctx->last_off;
  size_t saved_line = ctx->last_line;
  anl_status st = process_file_impl(ctx, path, is_root, out_mod);
  ctx->cur_file = saved_file;
  ctx->cur_text = saved_text;
  ctx->cur_len = saved_len;
  ctx->last_off = saved_off;
  ctx->last_line = saved_line;
  return st;
}

static bool reject_reserved_trait_syntax(imp_ctx *ctx, const anl_sexpr *root) {
  /* Top-level where clauses remain outside the supported surface syntax. */
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "where")) {
      if (ctx->diags) {
        anl_diag d = {.code = ANL_DIAG_UNSUPPORTED, .rule = "TYPE",
                      .node = (size_t)-1, .span = {0, 0},
                      .message = "where clauses are not supported in this version"};
        if (!anl_diag_list_push(ctx->diags, d)) {
          ctx->oom = true;
          return false;
        }
      }
      return false;
    }
  }
  return true;
}

static bool own_decl_has_name(const anl_sexpr *root, const char *kind,
                              const anl_sexpr *name) {
  if (!is_list(root) || !is_atom(name)) return false;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, kind) && item->as.list.len >= 3u &&
        is_atom(item->as.list.items[2]) &&
        item->as.list.items[2]->as.atom.len == name->as.atom.len &&
        memcmp(item->as.list.items[2]->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0) {
      return true;
    }
  }
  return false;
}

static bool own_trait_has_name(const anl_sexpr *root, const anl_sexpr *name) {
  if (!is_list(root) || !is_atom(name)) return false;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "trait") && item->as.list.len >= 2u &&
        is_atom(item->as.list.items[1]) &&
        item->as.list.items[1]->as.atom.len == name->as.atom.len &&
        memcmp(item->as.list.items[1]->as.atom.data, name->as.atom.data,
               name->as.atom.len) == 0) {
      return true;
    }
  }
  return false;
}

static bool imported_trait_visible(imp_rew *rw, const char *s, size_t sl) {
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    imp_module *t = im->target;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      if (export_has_trait(t, rest, sl - idl - 1u)) return true;
    }
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al == sl && memcmp(im->alias[j], s, sl) == 0 &&
          export_has_trait(t, im->orig[j], strlen(im->orig[j]))) {
        return true;
      }
    }
  }
  return false;
}

static bool imported_type_visible(imp_rew *rw, const char *s, size_t sl) {
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    imp_module *t = im->target;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      if (export_has(t, rest, sl - idl - 1u, true)) return true;
    }
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al == sl && memcmp(im->alias[j], s, sl) == 0 &&
          export_has(t, im->orig[j], strlen(im->orig[j]), true)) {
        return true;
      }
    }
  }
  return false;
}

static bool is_builtin_scalar_atom_name(const char *s, size_t sl) {
  static const char *const names[] = {
      "unit", "bool", "i8", "i16", "i32", "i64", "u8", "u16", "u32",
      "u64", "f32", "f64", "string"};
  for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); ++i) {
    if (strlen(names[i]) == sl && memcmp(names[i], s, sl) == 0) return true;
  }
  return false;
}

static bool check_duplicate_traits(imp_ctx *ctx, const anl_sexpr *root) {
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!form_is(item, "trait") || item->as.list.len < 2u ||
        !is_atom(item->as.list.items[1])) {
      continue;
    }
    const anl_sexpr *name = item->as.list.items[1];
    for (size_t j = 2; j < i; ++j) {
      const anl_sexpr *prev = root->as.list.items[j];
      if (!form_is(prev, "trait") || prev->as.list.len < 2u ||
          !is_atom(prev->as.list.items[1])) {
        continue;
      }
      const anl_sexpr *pname = prev->as.list.items[1];
      if (pname->as.atom.len != name->as.atom.len ||
          memcmp(pname->as.atom.data, name->as.atom.data,
                 name->as.atom.len) != 0) {
        continue;
      }
      anl_buf msg;
      anl_buf_init(&msg);
      bool ok = append_s(ctx, &msg, "duplicate trait ") &&
                append(ctx, &msg, name->as.atom.data, name->as.atom.len);
      char *copy = NULL;
      if (ok) copy = dup_str(ctx, (const char *)msg.data, msg.len);
      anl_buf_free(&msg);
      if (!ok || copy == NULL) { ctx->oom = true; return false; }
      if (ctx->diags != NULL) {
        anl_diag d = {.code = ANL_DIAG_DUPLICATE_NAME, .rule = "NAME",
                      .node = (size_t)-1, .span = item->span,
                      .message = copy};
        if (!anl_diag_list_push(ctx->diags, d)) {
          ctx->oom = true;
          return false;
        }
      }
      return false;
    }
  }
  return true;
}

static bool check_orphan_impls(imp_ctx *ctx, imp_rew *rw,
                               const anl_sexpr *root) {
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!form_is(item, "impl") || item->as.list.len < 3u) continue;
    const anl_sexpr *tname = item->as.list.items[1];
    const anl_sexpr *target = item->as.list.items[2];
    if (!is_atom(tname)) continue;
    bool trait_own = own_trait_has_name(root, tname) ||
                     own_decl_has_name(root, "type", tname);
    bool trait_foreign = !trait_own &&
        imported_trait_visible(rw, tname->as.atom.data, tname->as.atom.len);
    const anl_sexpr *head = target;
    if (is_list(target) && target->as.list.len >= 1u &&
        is_atom(target->as.list.items[0])) {
      head = target->as.list.items[0];
    }
    bool type_own = false;
    bool type_foreign = false;
    if (is_atom(head)) {
      if (is_builtin_scalar_atom_name(head->as.atom.data, head->as.atom.len)) {
        type_foreign = true;
      } else {
        type_own = own_decl_has_name(root, "type", head);
        if (!type_own) {
          type_foreign = imported_type_visible(rw, head->as.atom.data,
                                               head->as.atom.len);
        }
      }
    }
    if (trait_foreign && type_foreign) {
      anl_buf msg;
      anl_buf_init(&msg);
      bool ok = append_s(ctx, &msg, "orphan impl of trait ") &&
                append(ctx, &msg, tname->as.atom.data, tname->as.atom.len) &&
                append_s(ctx, &msg, " for foreign type ") &&
                (is_atom(head)
                     ? append(ctx, &msg, head->as.atom.data, head->as.atom.len)
                     : append_s(ctx, &msg, "type"));
      char *copy = NULL;
      if (ok) copy = dup_str(ctx, (const char *)msg.data, msg.len);
      anl_buf_free(&msg);
      if (!ok || copy == NULL) { ctx->oom = true; return false; }
      if (ctx->diags != NULL) {
        anl_diag d = {.code = ANL_DIAG_E_ORPHAN_IMPL, .rule = "TYPE",
                      .node = (size_t)-1, .span = item->span,
                      .message = copy};
        if (!anl_diag_list_push(ctx->diags, d)) {
          ctx->oom = true;
          return false;
        }
      }
      return false;
    }
  }
  return true;
}

static anl_status process_file_impl(imp_ctx *ctx, const char *path, bool is_root,
                                    imp_module **out_mod) {
  if (import_path_has_suffix(path, ".anh")) {
    return process_anh_file(ctx, path, out_mod);
  }
  anl_buf raw; anl_buf_init(&raw);
  if (!read_all(path, &raw)) {
    fail(ctx, "cannot read imported file");
    anl_buf_free(&raw);
    return ANL_ERR_IO;
  }
  const size_t text_len = raw.len;
  char *text = dup_str(ctx, raw.data ? (const char *)raw.data : "", raw.len);
  anl_buf_free(&raw);
  if (text == NULL) return ANL_ERR_OOM;
  ctx->cur_file = dup_str(ctx, path, strlen(path));
  if (ctx->cur_file == NULL) return ANL_ERR_OOM;
  ctx->cur_text = text;
  ctx->cur_len = text_len;
  ctx->last_off = 0;
  ctx->last_line = 1;
  anl_sexpr *root = NULL;
  anl_status status = anl_sexpr_parse_comments(ctx->arena, text, text_len, &root, ctx->diags);
  if (status != ANL_OK) return status;
  if (!is_list(root) || root->as.list.len < 2 ||
      !atom_is(root->as.list.items[0], "anl") ||
      !atom_is(root->as.list.items[1], "1")) {
    fail(ctx, "expected (anl 1 ...)");
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *module_form = NULL;
  for (size_t i = 2; i < root->as.list.len; ++i)
    if (form_is(root->as.list.items[i], "module")) module_form = root->as.list.items[i];
  if (!module_form || module_form->as.list.len != 2 ||
      !is_atom(module_form->as.list.items[1])) {
    fail(ctx, "missing module declaration");
    return ANL_ERR_FORMAT;
  }
  if (!reject_reserved_trait_syntax(ctx, root)) {
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  const anl_sexpr *mid = module_form->as.list.items[1];
  char *id = dup_str(ctx, mid->as.atom.data, mid->as.atom.len);
  if (!id) return ANL_ERR_OOM;
  imp_module *m = find_module(ctx, id);
  if (m && m->done) { *out_mod = m; return ANL_OK; }
  if (m && m->in_progress) {
    fail(ctx, "cyclic module import");
    return ANL_ERR_CHECK;
  }
  if (!m) {
    if (ctx->module_count >= IMP_MAX_MODULES) {
      fail(ctx, "too many modules");
      return ANL_ERR_CHECK;
    }
    m = &ctx->modules[ctx->module_count++];
    memset(m, 0, sizeof(*m));
    m->id = id;
  }
  m->mangled = !is_root;
  m->in_progress = true;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "type") && item->as.list.len >= 3 && is_atom(item->as.list.items[2])) {
      if (item_is_private(item)) continue;
      if (m->type_count >= IMP_MAX_SYMS) { fail(ctx, "too many type exports"); return ANL_ERR_CHECK; }
      const anl_sexpr *nm = item->as.list.items[2];
      m->types[m->type_count++] = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
    } else if (form_is(item, "trait") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      if (item_is_private(item)) continue;
      if (m->trait_count >= IMP_MAX_SYMS) { fail(ctx, "too many trait exports"); return ANL_ERR_CHECK; }
      const anl_sexpr *nm = item->as.list.items[1];
      m->traits[m->trait_count++] = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
    } else if (form_is(item, "fn") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      if (item_is_private(item)) continue;
      if (m->fn_count >= IMP_MAX_SYMS) { fail(ctx, "too many function exports"); return ANL_ERR_CHECK; }
      const anl_sexpr *nm = item->as.list.items[1];
      m->fns[m->fn_count++] = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
    } else if (form_is(item, "const") && item->as.list.len >= 4 && is_atom(item->as.list.items[1])) {
      const anl_sexpr *nm = item->as.list.items[1];
      if (m->decl_const_count >= IMP_MAX_SYMS) {
        fail(ctx, "too many const declarations");
        return ANL_ERR_CHECK;
      }
      m->decl_consts[m->decl_const_count++] =
          dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
      if (!item_is_private(item)) {
        if (m->const_count >= IMP_MAX_SYMS) {
          fail(ctx, "too many const exports");
          return ANL_ERR_CHECK;
        }
        m->consts[m->const_count++] =
            dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
      }
    } else if (form_is(item, "coro") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      if (item_is_private(item)) continue;
      const char *suffixes[4] = {"_new", "_next", "_done", "_free"};
      for (size_t si = 0; si < 4u; ++si) {
        if (m->fn_count >= IMP_MAX_SYMS) { fail(ctx, "too many function exports"); return ANL_ERR_CHECK; }
        anl_buf nm; anl_buf_init(&nm);
        const anl_sexpr *cn = item->as.list.items[1];
        bool ok = append(ctx, &nm, cn->as.atom.data, cn->as.atom.len) && append_s(ctx, &nm, suffixes[si]);
        if (!ok) { anl_buf_free(&nm); return ANL_ERR_OOM; }
        m->fns[m->fn_count++] = dup_str(ctx, (const char *)nm.data, nm.len);
        anl_buf_free(&nm);
      }
    }
  }
  if (is_root) {
    ctx->root_id = id;
    imp_rew root_rw;
    memset(&root_rw, 0, sizeof(root_rw));
    root_rw.ctx = ctx;
    root_rw.mod = m;
    if (!write_expr(&root_rw, &ctx->root_module_form, module_form))
      return ANL_ERR_OOM;
  }
  imp_rew rw;
  memset(&rw, 0, sizeof(rw));
  rw.ctx = ctx;
  rw.mod = m;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!form_is(item, "import")) continue;
    if (item->as.list.len < 2 || item->as.list.len > 3 ||
        item->as.list.items[1]->kind != ANL_SEXPR_STRING)
      return ANL_ERR_FORMAT;
    const anl_sexpr *str = item->as.list.items[1];
    size_t imp_line = 1;
    size_t imp_col = 1;
    if (ctx->cur_text != NULL) {
      size_t stop = str->span.start;
      if (stop > ctx->cur_len) stop = ctx->cur_len;
      for (size_t k = 0; k < stop; ++k) {
        if (ctx->cur_text[k] == '\n') {
          imp_line += 1;
          imp_col = 1;
        } else {
          imp_col += 1;
        }
      }
    }
    char *ipath = NULL;
    size_t diag_before = ctx->diags != NULL ? ctx->diags->len : 0;
    status = anl_resolve_import_at(ctx->arena, ctx->import_ctx, path,
                                   str->as.string.data, str->as.string.len,
                                   imp_line, imp_col, &ipath, ctx->diags);
    if (status != ANL_OK) {
      if (ctx->diags != NULL && ctx->diags->len > diag_before) {
        ctx->diags->items[diag_before].span.start = str->span.start;
        ctx->diags->items[diag_before].span.end = str->span.end;
      }
      return status;
    }
    if (ipath == NULL) return ANL_ERR_OOM;
    imp_module *target = NULL;
    status = process_file(ctx, ipath, false, &target);
    if (status != ANL_OK) return status;
    if (ctx->import_ctx != NULL && ctx->import_ctx->manifest != NULL &&
        target != NULL && target->id != NULL &&
        strncmp(target->id, "std.", 4u) == 0 &&
        !(str->as.string.len >= 4u &&
          memcmp(str->as.string.data, "std/", 4u) == 0)) {
      anl_buf msg;
      anl_buf_init(&msg);
      bool ok = append_s(ctx, &msg, "renamed import ");
      if (ok) {
        for (size_t k = 0; k < str->as.string.len && ok; ++k) {
          ok = append(ctx, &msg, str->as.string.data + k, 1u);
        }
      }
      char loc[64];
      snprintf(loc, sizeof loc, "%zu:%zu", imp_line, imp_col);
      ok = ok && append_s(ctx, &msg, " at ") && append_s(ctx, &msg, path) &&
           append_s(ctx, &msg, ":") && append_s(ctx, &msg, loc) &&
           append_s(ctx, &msg, " resolves to module '") &&
           append_s(ctx, &msg, target->id) &&
           append_s(ctx, &msg, "' (std.* modules require a 'std/' import path)");
      char *msg_copy = NULL;
      if (ok) msg_copy = dup_str(ctx, (const char *)msg.data, msg.len);
      anl_buf_free(&msg);
      if (!ok || msg_copy == NULL) return ANL_ERR_OOM;
      if (ctx->diags != NULL) {
        anl_diag d = {.code = ANL_DIAG_TYPE_INVALID, .rule = "MANIFEST",
                      .node = (size_t)-1,
                      .span = {str->span.start, str->span.end},
                      .message = msg_copy};
        if (!anl_diag_list_push(ctx->diags, d)) return ANL_ERR_OOM;
      }
      return ANL_ERR_CHECK;
    }
    if (rw.import_count >= IMP_MAX_IMPORTS) return ANL_ERR_CHECK;
    imp_import *im = &rw.imports[rw.import_count++];
    memset(im, 0, sizeof(*im));
    im->target = target;
    im->spec = dup_str(ctx, str->as.string.data, str->as.string.len);
    im->spec_len = str->as.string.len;
    if (im->spec == NULL) return ANL_ERR_OOM;
    if (item->as.list.len == 3) {
      const anl_sexpr *spec = item->as.list.items[2];
      if (!form_is(spec, "only")) {
        fail(ctx, "import specification must be (only ...)");
        return ANL_ERR_FORMAT;
      }
      im->selective = true;
      for (size_t j = 1; j < spec->as.list.len; ++j) {
        const anl_sexpr *ent = spec->as.list.items[j];
        const anl_sexpr *orig = NULL;
        const anl_sexpr *alias = NULL;
        if (is_atom(ent)) { orig = ent; alias = ent; }
        else if (is_list(ent) && ent->as.list.len == 2 &&
                 is_atom(ent->as.list.items[0]) && is_atom(ent->as.list.items[1])) {
          orig = ent->as.list.items[0]; alias = ent->as.list.items[1];
        } else {
          fail(ctx, "only entry must be NAME or (NAME ALIAS)");
          return ANL_ERR_FORMAT;
        }
        bool is_type = export_has(target, orig->as.atom.data, orig->as.atom.len, true);
        bool is_fn = export_has(target, orig->as.atom.data, orig->as.atom.len, false);
        bool is_const = const_export_has(target, orig->as.atom.data, orig->as.atom.len);
        bool is_trait = export_has_trait(target, orig->as.atom.data, orig->as.atom.len);
        if (!is_type && !is_fn && !is_const && !is_trait) {
          fail(ctx, "imported name is not exported by target module");
          return ANL_ERR_CHECK;
        }
        if (im->count >= IMP_MAX_SYMS) return ANL_ERR_CHECK;
        im->orig[im->count] = dup_str(ctx, orig->as.atom.data, orig->as.atom.len);
        im->alias[im->count] = dup_str(ctx, alias->as.atom.data, alias->as.atom.len);
        /* Reject alias collisions with own declarations or earlier aliases. */
        for (size_t k = 0; k < rw.import_count - 1u; ++k) {
          imp_import *prev = &rw.imports[k];
          if (!prev->selective) continue;
          for (size_t q = 0; q < prev->count; ++q)
            if (strcmp(prev->alias[q], im->alias[im->count]) == 0) {
              fail(ctx, "duplicate selective import alias");
              return ANL_ERR_CHECK;
            }
        }
        if (list_has(m->types, m->type_count, im->alias[im->count], strlen(im->alias[im->count])) ||
            list_has(m->fns, m->fn_count, im->alias[im->count], strlen(im->alias[im->count])) ||
            list_has(m->traits, m->trait_count, im->alias[im->count], strlen(im->alias[im->count])) ||
            list_has(m->decl_consts, m->decl_const_count, im->alias[im->count], strlen(im->alias[im->count]))) {
          fail(ctx, "selective import alias collides with module declaration");
          return ANL_ERR_CHECK;
        }
        im->count += 1;
      }
    }
  }
  if (!check_duplicate_traits(ctx, root)) {
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  if (!check_orphan_impls(ctx, &rw, root)) {
    return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
  }
  anl_module_graph_session *mg = anl_module_graph_active();
  anl_module_graph_query mgq;
  bool mg_active = false;
  char *mg_canon = NULL;
  anl_buf mg_desc;
  anl_buf_init(&mg_desc);
  anl_buf mg_cached;
  anl_buf_init(&mg_cached);
  anl_module_graph_origin *mg_hit_origins = NULL;
  size_t mg_hit_origin_count = 0;
  size_t mg_decl_start = ctx->decls.len;
  size_t mg_origin_before = ctx->origin_count;
  if (mg != NULL) {
    char source_hash[65];
    char interface_hash[65];
    memset(source_hash, 0, sizeof source_hash);
    memset(interface_hash, 0, sizeof interface_hash);
    memset(&mgq, 0, sizeof mgq);
    anl_module_graph_compute_hashes(root, m->id, strlen(m->id), source_hash,
                                    interface_hash);
    if (source_hash[0] != '\0' && interface_hash[0] != '\0') {
      mg_canon = realpath(path, NULL);
      const char *mod_path = mg_canon != NULL ? mg_canon : path;
      const char *dep_ids[IMP_MAX_IMPORTS];
      const char *dep_keys[IMP_MAX_IMPORTS];
      size_t dep_count = 0u;
      bool desc_ok = true;
      for (size_t i = 0; i < rw.import_count && desc_ok; ++i) {
        imp_import *im = &rw.imports[i];
        if (im->target == NULL) {
          desc_ok = false;
          break;
        }
        const char *tkey = im->target->cache_key_ready ? im->target->cache_key : "";
        desc_ok = append_len_field(ctx, &mg_desc,
                                   im->spec != NULL ? im->spec : "",
                                   im->spec_len) &&
                  append_len_field(ctx, &mg_desc, im->target->id,
                                   strlen(im->target->id)) &&
                  append_len_field(ctx, &mg_desc, tkey, strlen(tkey)) &&
                  append_len_field(ctx, &mg_desc,
                                   im->selective ? "only" : "all", 4u);
        if (desc_ok && im->selective) {
          for (size_t j = 0; j < im->count && desc_ok; ++j) {
            desc_ok = append_len_field(ctx, &mg_desc, im->orig[j],
                                       strlen(im->orig[j])) &&
                      append_len_field(ctx, &mg_desc, im->alias[j],
                                       strlen(im->alias[j]));
          }
        }
        if (dep_count < IMP_MAX_IMPORTS) {
          dep_ids[dep_count] = im->target->id;
          dep_keys[dep_count] = tkey;
          dep_count++;
        }
      }
      if (desc_ok && !ctx->oom) {
        mgq.module_id = m->id;
        mgq.module_path = mod_path;
        mgq.source_hash = source_hash;
        mgq.interface_hash = interface_hash;
        mgq.imports_desc = mg_desc.data != NULL ? (const char *)mg_desc.data : "";
        mgq.imports_desc_len = mg_desc.len;
        mgq.dep_ids = dep_ids;
        mgq.dep_keys = dep_keys;
        mgq.dep_count = dep_count;
        mgq.is_root = is_root;
        bool hit = false;
        if (anl_module_graph_begin_module(mg, &mgq, &mg_cached,
                                          &mg_hit_origins,
                                          &mg_hit_origin_count, &hit)) {
          mg_active = true;
          if (mgq.key[0] != '\0') {
            memcpy(m->cache_key, mgq.key, 65u);
            m->cache_key_ready = true;
          }
          if (hit) {
            bool append_ok = append(ctx, &ctx->decls,
                                    mg_cached.data != NULL
                                        ? (const char *)mg_cached.data
                                        : "",
                                    mg_cached.len) &&
                             (!ctx->track_origins ||
                              replay_cached_origins(ctx, mg_hit_origins,
                                                    mg_hit_origin_count,
                                                    mg_decl_start));
            anl_module_graph_origins_free(mg_hit_origins,
                                          mg_hit_origin_count);
            mg_hit_origins = NULL;
            anl_buf_free(&mg_cached);
            anl_buf_free(&mg_desc);
            free(mg_canon);
            if (!append_ok) return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
            m->in_progress = false;
            m->done = true;
            *out_mod = m;
            return ANL_OK;
          }
          mg_decl_start = ctx->decls.len;
          mg_origin_before = ctx->origin_count;
        } else {
          mg_active = false;
        }
      }
    }
  }
  /* Rewrite own declarations. */
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "type") || form_is(item, "fn") ||
        form_is(item, "const") || form_is(item, "coro") ||
        form_is(item, "trait") || form_is(item, "impl")) {
      if (!write_decl(&rw, item)) {
        anl_buf_free(&mg_cached);
        anl_buf_free(&mg_desc);
        free(mg_canon);
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
    }
  }
  if (mg != NULL && mg_active && !ctx->oom) {
    const char *frag = ctx->decls.data != NULL
                           ? (const char *)ctx->decls.data + mg_decl_start
                           : "";
    size_t frag_len = ctx->decls.len - mg_decl_start;
    size_t rel_count = 0u;
    for (size_t i = mg_origin_before; i < ctx->origin_count; ++i) {
      const imp_origin *o = &ctx->origins[i];
      if (o->which == 1 && o->out_start >= mg_decl_start) rel_count++;
    }
    anl_module_graph_origin *rel = NULL;
    if (rel_count > 0u) {
      rel = (anl_module_graph_origin *)calloc(rel_count, sizeof *rel);
    }
    if (rel != NULL || rel_count == 0u) {
      size_t k = 0u;
      for (size_t i = mg_origin_before; i < ctx->origin_count; ++i) {
        const imp_origin *o = &ctx->origins[i];
        if (o->which != 1 || o->out_start < mg_decl_start) continue;
        rel[k].out_start = o->out_start - mg_decl_start;
        rel[k].out_end = o->out_end >= o->out_start
                             ? o->out_end - mg_decl_start
                             : rel[k].out_start;
        rel[k].line = o->line;
        rel[k].col = o->col;
        rel[k].file = (char *)o->file;
        k++;
      }
      anl_module_graph_end_module(mg, &mgq, frag, frag_len, rel, k);
      free(rel);
    }
  }
  anl_module_graph_origins_free(mg_hit_origins, mg_hit_origin_count);
  anl_buf_free(&mg_cached);
  anl_buf_free(&mg_desc);
  free(mg_canon);
  m->in_progress = false;
  m->done = true;
  *out_mod = m;
  return ANL_OK;
}

/* --- native .anh interface imports (dual ABI slice) -------------------- */

static char *mangle_atom(imp_ctx *ctx, imp_module *m,
                         const anl_sexpr *atom) {
  char *nm = dup_str(ctx, atom->as.atom.data, atom->as.atom.len);
  if (nm == NULL) return NULL;
  return mangle(ctx, m->id, nm);
}

static bool anh_push_diag(imp_ctx *ctx, const char *path, const char *err) {
  anl_buf msg;
  anl_buf_init(&msg);
  bool ok = append_s(ctx, &msg, "native interface ") &&
            append_s(ctx, &msg, path) &&
            append_s(ctx, &msg, ": ") &&
            append_s(ctx, &msg, err != NULL ? err : "invalid interface");
  char *copy = NULL;
  if (ok) copy = dup_str(ctx, (const char *)msg.data, msg.len);
  anl_buf_free(&msg);
  if (!ok || copy == NULL) return false;
  if (ctx->diags != NULL) {
    anl_diag d = {.code = ANL_DIAG_TYPE_INVALID,
                  .rule = "DUAL_ABI",
                  .node = (size_t)-1,
                  .span = {0, 0},
                  .message = copy};
    if (!anl_diag_list_push(ctx->diags, d)) return false;
  }
  return true;
}

static bool write_anh_type(imp_ctx *ctx, imp_module *m, anl_buf *out,
                           const anl_sexpr *e) {
  if (e == NULL) return fail(ctx, "invalid interface type");
  if (is_atom(e)) {
    if (export_has(m, e->as.atom.data, e->as.atom.len, true)) {
      char *mg = mangle_atom(ctx, m, e);
      if (mg == NULL) return false;
      return append_s(ctx, out, mg);
    }
    return append(ctx, out, e->as.atom.data, e->as.atom.len);
  }
  if (!is_list(e)) return fail(ctx, "invalid interface type expression");
  if (!append_s(ctx, out, "(")) return false;
  bool is_array = e->as.list.len == 3u &&
                  is_atom(e->as.list.items[0]) &&
                  atom_is(e->as.list.items[0], "array");
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0 && !append_s(ctx, out, " ")) return false;
    const anl_sexpr *it = e->as.list.items[i];
    if (is_array && i == 2u && is_atom(it)) {
      if (!append(ctx, out, it->as.atom.data, it->as.atom.len)) return false;
    } else if (!write_anh_type(ctx, m, out, it)) {
      return false;
    }
  }
  return append_s(ctx, out, ")");
}

static bool write_anh_atoms(imp_ctx *ctx, anl_buf *out, const anl_sexpr *form,
                            size_t start) {
  for (size_t i = start; i < form->as.list.len; ++i) {
    const anl_sexpr *it = form->as.list.items[i];
    if (!is_atom(it)) return fail(ctx, "expected atom in interface form");
    if (!append_s(ctx, out, " ") ||
        !append(ctx, out, it->as.atom.data, it->as.atom.len)) {
      return false;
    }
  }
  return true;
}

static bool write_anh_string(imp_ctx *ctx, anl_buf *out, const char *s,
                             size_t n) {
  if (!append_s(ctx, out, "\"")) return false;
  static const char hex[] = "0123456789abcdef";
  for (size_t i = 0; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (c == '"' || c == '\\') {
      if (!append_s(ctx, out, "\\") || !append(ctx, out, (const char *)&c, 1))
        return false;
    } else if (c == '\n') {
      if (!append_s(ctx, out, "\\n")) return false;
    } else if (c == '\r') {
      if (!append_s(ctx, out, "\\r")) return false;
    } else if (c == '\t') {
      if (!append_s(ctx, out, "\\t")) return false;
    } else if (c < 0x20u) {
      char esc[6] = {'\\', 'u', '{', hex[(c >> 4) & 15u], hex[c & 15u], '}'};
      if (!append(ctx, out, esc, sizeof esc)) return false;
    } else if (!append(ctx, out, (const char *)&c, 1)) {
      return false;
    }
  }
  return append_s(ctx, out, "\"");
}

static bool emit_anh_type_decl(imp_ctx *ctx, imp_module *m,
                               const anl_sexpr *t) {
  const anl_sexpr *kind = t->as.list.items[1];
  const anl_sexpr *name = t->as.list.items[2];
  char *mn = mangle_atom(ctx, m, name);
  if (mn == NULL) return false;
  if (!append_s(ctx, &ctx->decls, "    (type ") ||
      !append(ctx, &ctx->decls, kind->as.atom.data, kind->as.atom.len) ||
      !append_s(ctx, &ctx->decls, " ") ||
      !append_s(ctx, &ctx->decls, mn)) {
    return false;
  }
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (form_is(part, "repr")) {
      if (!append_s(ctx, &ctx->decls, " (repr") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "field") && part->as.list.len == 3u) {
      const anl_sexpr *fn = part->as.list.items[1];
      if (!append_s(ctx, &ctx->decls, " (field ") ||
          !append(ctx, &ctx->decls, fn->as.atom.data, fn->as.atom.len) ||
          !append_s(ctx, &ctx->decls, " ") ||
          !write_anh_type(ctx, m, &ctx->decls, part->as.list.items[2]) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "variant") && part->as.list.len >= 2u) {
      const anl_sexpr *vn = part->as.list.items[1];
      if (!append_s(ctx, &ctx->decls, " (variant ") ||
          !append(ctx, &ctx->decls, vn->as.atom.data, vn->as.atom.len)) {
        return false;
      }
      for (size_t j = 2; j < part->as.list.len; ++j) {
        const anl_sexpr *f = part->as.list.items[j];
        if (!form_is(f, "field") || f->as.list.len != 3u) {
          return fail(ctx, "invalid variant field in native interface");
        }
        const anl_sexpr *fn = f->as.list.items[1];
        if (!append_s(ctx, &ctx->decls, " (field ") ||
            !append(ctx, &ctx->decls, fn->as.atom.data, fn->as.atom.len) ||
            !append_s(ctx, &ctx->decls, " ") ||
            !write_anh_type(ctx, m, &ctx->decls, f->as.list.items[2]) ||
            !append_s(ctx, &ctx->decls, ")")) return false;
      }
      if (!append_s(ctx, &ctx->decls, ")")) return false;
    } else {
      return fail(ctx, "unsupported type part in native interface");
    }
  }
  return append_s(ctx, &ctx->decls, ")\n");
}

static bool emit_anh_fn_decl(imp_ctx *ctx, imp_module *m,
                             const anl_sexpr *fn) {
  const anl_sexpr *name = fn->as.list.items[1];
  char *mn = mangle_atom(ctx, m, name);
  if (mn == NULL) return false;
  if (!append_s(ctx, &ctx->decls, "    (import-fn ") ||
      !append_s(ctx, &ctx->decls, mn)) {
    return false;
  }
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *part = fn->as.list.items[i];
    if (form_is(part, "regions")) {
      if (!append_s(ctx, &ctx->decls, " (regions") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "outlives")) {
      if (!append_s(ctx, &ctx->decls, " (outlives") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "params")) {
      if (!append_s(ctx, &ctx->decls, " (params")) return false;
      for (size_t j = 1; j < part->as.list.len; ++j) {
        const anl_sexpr *p = part->as.list.items[j];
        const anl_sexpr *pn = p->as.list.items[0];
        if (!append_s(ctx, &ctx->decls, " (") ||
            !append(ctx, &ctx->decls, pn->as.atom.data, pn->as.atom.len) ||
            !append_s(ctx, &ctx->decls, " ") ||
            !write_anh_type(ctx, m, &ctx->decls, p->as.list.items[1]) ||
            !append_s(ctx, &ctx->decls, ")")) return false;
      }
      if (!append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "ret") && part->as.list.len == 2u) {
      if (!append_s(ctx, &ctx->decls, " (ret ") ||
          !write_anh_type(ctx, m, &ctx->decls, part->as.list.items[1]) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "effects")) {
      if (!append_s(ctx, &ctx->decls, " (effects") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "safety")) {
      if (!append_s(ctx, &ctx->decls, " (safety") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "export")) {
      if (!append_s(ctx, &ctx->decls, " (export") ||
          !write_anh_atoms(ctx, &ctx->decls, part, 1) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else if (form_is(part, "doc") && part->as.list.len == 2u) {
      const anl_sexpr *s = part->as.list.items[1];
      if (!append_s(ctx, &ctx->decls, " (doc ") ||
          !write_anh_string(ctx, &ctx->decls, s->as.string.data,
                            s->as.string.len) ||
          !append_s(ctx, &ctx->decls, ")")) return false;
    } else {
      return fail(ctx, "unsupported function field in native interface");
    }
  }
  return append_s(ctx, &ctx->decls, ")\n");
}

static anl_status process_anh_file(imp_ctx *ctx, const char *path,
                                   imp_module **out_mod) {
  anl_buf raw;
  anl_buf_init(&raw);
  if (!read_all(path, &raw)) {
    anl_buf_free(&raw);
    fail(ctx, "cannot read imported file");
    return ANL_ERR_IO;
  }
  const size_t text_len = raw.len;
  char *text = dup_str(ctx, raw.data != NULL ? (const char *)raw.data : "",
                      raw.len);
  anl_buf_free(&raw);
  if (text == NULL) return ANL_ERR_OOM;
  anl_dual_interface iface;
  char err[512];
  err[0] = '\0';
  anl_status st = anl_dual_interface_parse(ctx->arena, text, text_len, &iface,
                                           err, sizeof err);
  if (st != ANL_OK) {
    anh_push_diag(ctx, path, err);
    return st;
  }
  st = anl_dual_meta_compatible(&iface.meta, err, sizeof err);
  if (st != ANL_OK) {
    anh_push_diag(ctx, path, err);
    return st;
  }
  imp_module *m = find_module(ctx, iface.module_id);
  if (m != NULL && m->done) {
    *out_mod = m;
    return ANL_OK;
  }
  if (m != NULL && m->in_progress) {
    fail(ctx, "cyclic module import");
    return ANL_ERR_CHECK;
  }
  if (m == NULL) {
    if (ctx->module_count >= IMP_MAX_MODULES) {
      fail(ctx, "too many modules");
      return ANL_ERR_CHECK;
    }
    m = &ctx->modules[ctx->module_count++];
    memset(m, 0, sizeof(*m));
    m->id = dup_str(ctx, iface.module_id, strlen(iface.module_id));
    if (m->id == NULL) return ANL_ERR_OOM;
  }
  m->mangled = true;
  m->in_progress = true;
  if (!m->cache_key_ready) {
    anl_sha256_ctx kctx;
    anl_sha256_init(&kctx);
    static const char domain[] = "anlang-module-external-v1";
    anl_sha256_update(&kctx, domain, sizeof domain - 1u);
    uint8_t zero = 0u;
    anl_sha256_update(&kctx, &zero, 1u);
    anl_sha256_update(&kctx, iface.module_id, strlen(iface.module_id));
    anl_sha256_update(&kctx, &zero, 1u);
    if (text_len > 0u) anl_sha256_update(&kctx, text, text_len);
    anl_sha256_final_hex(&kctx, m->cache_key);
    m->cache_key_ready = true;
  }
  for (size_t i = 1; i < iface.types->as.list.len; ++i) {
    const anl_sexpr *t = iface.types->as.list.items[i];
    const anl_sexpr *nm = t->as.list.items[2];
    if (m->type_count >= IMP_MAX_SYMS) {
      m->in_progress = false;
      fail(ctx, "too many type exports");
      return ANL_ERR_CHECK;
    }
    m->types[m->type_count++] = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
    if (m->types[m->type_count - 1u] == NULL) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
  }
  for (size_t i = 1; i < iface.functions->as.list.len; ++i) {
    const anl_sexpr *fn = iface.functions->as.list.items[i];
    const anl_sexpr *nm = fn->as.list.items[1];
    if (m->fn_count >= IMP_MAX_SYMS) {
      m->in_progress = false;
      fail(ctx, "too many function exports");
      return ANL_ERR_CHECK;
    }
    m->fns[m->fn_count++] = dup_str(ctx, nm->as.atom.data, nm->as.atom.len);
    if (m->fns[m->fn_count - 1u] == NULL) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
  }
  for (size_t i = 1; i < iface.types->as.list.len; ++i) {
    if (!emit_anh_type_decl(ctx, m, iface.types->as.list.items[i])) {
      m->in_progress = false;
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  for (size_t i = 1; i < iface.functions->as.list.len; ++i) {
    if (!emit_anh_fn_decl(ctx, m, iface.functions->as.list.items[i])) {
      m->in_progress = false;
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
  }
  m->in_progress = false;
  m->done = true;
  *out_mod = m;
  return ANL_OK;
}

static int origin_cmp(const void *a, const void *b) {
  const anl_expand_origin *x = (const anl_expand_origin *)a;
  const anl_expand_origin *y = (const anl_expand_origin *)b;
  if (x->out_start < y->out_start) return -1;
  if (x->out_start > y->out_start) return 1;
  return 0;
}

anl_status anl_anl_expand_file_mapped_ctx(
    anl_arena *arena, const anl_import_context *import_ctx, const char *path,
    anl_buf *out, anl_expand_origin **origins, size_t *origin_count,
    anl_diag_list *diags) {
  if (origins != NULL) *origins = NULL;
  if (origin_count != NULL) *origin_count = 0;
  /* Preserve the original source bytes (positions, comments) when there are
     no imports to resolve. */
  anl_buf raw; anl_buf_init(&raw);
  if (read_all(path, &raw)) {
    char *copy = (char *)anl_arena_alloc(arena, raw.len > 0 ? raw.len : 1u, 1);
    if (copy) memcpy(copy, raw.data ? (const char *)raw.data : "", raw.len);
    if (!copy) { anl_buf_free(&raw); return ANL_ERR_OOM; }
    anl_sexpr *root = NULL;
    anl_status pst = anl_sexpr_parse_comments(arena, copy, raw.len, &root, diags);
    if (pst == ANL_OK && is_list(root)) {
      bool has_import = false;
      for (size_t i = 2; i < root->as.list.len; ++i)
        if (form_is(root->as.list.items[i], "import")) has_import = true;
      if (!has_import && anl_module_graph_active() == NULL) {
        if (!anl_buf_append(out, copy, raw.len)) { anl_buf_free(&raw); return ANL_ERR_OOM; }
        anl_buf_free(&raw);
        return ANL_OK;
      }
    }
    anl_buf_free(&raw);
    if (pst != ANL_OK) return pst;
  }
  imp_ctx ctx;
  memset(&ctx, 0, sizeof(ctx));
  ctx.arena = arena;
  ctx.diags = diags;
  ctx.import_ctx = (anl_import_context *)import_ctx;
  ctx.track_origins =
      (origins != NULL && origin_count != NULL) ||
      anl_module_graph_active() != NULL;
  ctx.pending_origin = (size_t)-1;
  ctx.last_line = 1;
  anl_buf_init(&ctx.decls);
  anl_buf_init(&ctx.root_module_form);
  imp_module *root = NULL;
  char *root_canon = NULL;
  const char *root_path = path;
  if (import_ctx != NULL && import_ctx->manifest != NULL) {
    root_canon = realpath(path, NULL);
    if (root_canon != NULL) root_path = root_canon;
  }
  anl_status status = process_file(&ctx, root_path, true, &root);
  free(root_canon);
  if (status == ANL_OK) {
    if (!append_s(&ctx, out, "(anl 1\n  ") ||
        !anl_buf_append(out, ctx.root_module_form.data, ctx.root_module_form.len) ||
        !append_s(&ctx, out, "\n") ||
        !anl_buf_append(out, ctx.decls.data, ctx.decls.len) ||
        !append_s(&ctx, out, ")\n"))
      status = ANL_ERR_OOM;
  }
  if (status == ANL_OK && origins != NULL && origin_count != NULL &&
      ctx.track_origins && ctx.origin_count > 0) {
    const size_t prefix = strlen("(anl 1\n  ");
    const size_t decl_base = prefix + ctx.root_module_form.len + 1u;
    anl_expand_origin *arr = (anl_expand_origin *)anl_arena_alloc(
        arena, ctx.origin_count * sizeof(*arr), _Alignof(anl_expand_origin));
    if (arr == NULL) {
      status = ANL_ERR_OOM;
    } else {
      size_t n = 0;
      for (size_t i = 0; i < ctx.origin_count; ++i) {
        const imp_origin *o = &ctx.origins[i];
        if (o->out_end <= o->out_start) continue;
        size_t base = o->which == 0 ? prefix : decl_base;
        arr[n].out_start = o->out_start + base;
        arr[n].out_end = o->out_end + base;
        arr[n].line = o->line;
        arr[n].col = o->col;
        arr[n].file = o->file;
        n += 1u;
      }
      if (n > 1u) qsort(arr, n, sizeof(*arr), origin_cmp);
      *origins = arr;
      *origin_count = n;
    }
  }
  if (ctx.oom) status = ANL_ERR_OOM;
  free(ctx.origins);
  anl_buf_free(&ctx.decls);
  anl_buf_free(&ctx.root_module_form);
  return status;
}

anl_status anl_anl_expand_file_mapped(anl_arena *arena, const char *path, anl_buf *out,
                                      anl_expand_origin **origins, size_t *origin_count,
                                      anl_diag_list *diags) {
  return anl_anl_expand_file_mapped_ctx(arena, NULL, path, out, origins,
                                        origin_count, diags);
}

anl_status anl_anl_expand_file_ctx(anl_arena *arena,
                                   const anl_import_context *import_ctx,
                                   const char *path, anl_buf *out,
                                   anl_diag_list *diags) {
  return anl_anl_expand_file_mapped_ctx(arena, import_ctx, path, out, NULL,
                                        NULL, diags);
}

anl_status anl_anl_expand_file(anl_arena *arena, const char *path, anl_buf *out,
                             anl_diag_list *diags) {
  return anl_anl_expand_file_mapped_ctx(arena, NULL, path, out, NULL, NULL,
                                        diags);
}
