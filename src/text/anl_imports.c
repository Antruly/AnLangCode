#include "anlangc/win_compat.h"
#include "anlangc/anl_imports.h"
#include "anlangc/dual_abi.h"
#include "anlangc/anl_module_graph.h"
#include "anlangc/sha256.h"
#include <stdarg.h>
#include "anlangc/sexpr.h"
#include "anlangc/layout.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define IMP_MAX_ORIGINS 200000u

typedef struct imp_origin {
  size_t out_start, out_end;
  size_t line, col;
  const char *file;
  int which; /* 0 = root_module_form, 1 = decls */
} imp_origin;

typedef enum coro_type {
  CORO_TY_UNKNOWN = 0,
  CORO_TY_I8,
  CORO_TY_I16,
  CORO_TY_I32,
  CORO_TY_I64,
  CORO_TY_U8,
  CORO_TY_U16,
  CORO_TY_U32,
  CORO_TY_U64,
  CORO_TY_BOOL,
  CORO_TY_F32,
  CORO_TY_F64,
  CORO_TY_STRING,
  CORO_TY_UNSUPPORTED
} coro_type;

typedef struct imp_type_decl {
  char *name;
  const anl_sexpr *decl;
} imp_type_decl;

typedef struct imp_fn_sig {
  const char *name;
  size_t name_len;
  coro_type ret;
  const anl_sexpr *ret_expr;
  const anl_sexpr *type_params_form;
  bool generated;
} imp_fn_sig;

typedef struct imp_module {
  char *id;
  bool mangled;
  bool in_progress;
  bool done;
  char **types;
  size_t type_count;
  size_t type_cap;
  char **traits;
  size_t trait_count;
  size_t trait_cap;
  char **fns;
  size_t fn_count;
  size_t fn_cap;
  char **decl_consts;
  size_t decl_const_count;
  size_t decl_const_cap;
  char **consts;
  size_t const_count;
  size_t const_cap;
  imp_fn_sig *sigs;
  size_t sig_count;
  size_t sig_cap;
  imp_type_decl *type_decls;
  size_t type_decl_count;
  size_t type_decl_cap;
  char cache_key[65];
  bool cache_key_ready;
} imp_module;

typedef struct imp_import {
  imp_module *target;
  bool selective;
  char **orig;
  char **alias;
  size_t count;
  size_t cap;
  char *spec;
  size_t spec_len;
} imp_import;

typedef struct imp_ctx {
  anl_arena *arena;
  anl_diag_list *diags;
  anl_import_context *import_ctx;
  anl_buf decls;
  imp_module **modules;
  size_t module_count;
  size_t module_cap;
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

typedef struct coro_ref_entry {
  const anl_sexpr *atom;
  const char *name;
  size_t name_len;
} coro_ref_entry;

typedef struct coro_ref_table {
  coro_ref_entry *items;
  size_t count;
} coro_ref_table;

typedef struct imp_rew {
  imp_ctx *ctx;
  imp_module *mod;
  imp_import *imports;
  size_t import_count;
  size_t import_cap;
  const anl_sexpr *tparams;
  const anl_sexpr *gat_params;
  const anl_sexpr **assoc_names;
  size_t assoc_count;
  size_t assoc_cap;
  bool consts_enabled;
  const coro_ref_table *coro_refs;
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
static bool imp_str_list_push(imp_ctx *ctx, char ***items, size_t *count,
                              size_t *cap, const char *data, size_t len) {
  if (*count == *cap) {
    size_t nc = *cap ? *cap * 2u : 8u;
    if (nc < *cap || nc > ((size_t)-1) / sizeof(char *)) {
      ctx->oom = true;
      return false;
    }
    char **grown = (char **)anl_arena_alloc(ctx->arena, nc * sizeof(char *),
                                            _Alignof(char *));
    if (grown == NULL) { ctx->oom = true; return false; }
    if (*count > 0u) memcpy(grown, *items, *count * sizeof(char *));
    *items = grown;
    *cap = nc;
  }
  char *copy = dup_str(ctx, data, len);
  if (copy == NULL) return false;
  (*items)[*count] = copy;
  *count += 1u;
  return true;
}
static imp_module *imp_module_add(imp_ctx *ctx, char *id) {
  if (ctx->module_count == ctx->module_cap) {
    size_t nc = ctx->module_cap ? ctx->module_cap * 2u : 8u;
    if (nc < ctx->module_cap || nc > ((size_t)-1) / sizeof(imp_module *)) {
      ctx->oom = true;
      return NULL;
    }
    imp_module **grown = (imp_module **)anl_arena_alloc(
        ctx->arena, nc * sizeof(imp_module *), _Alignof(imp_module *));
    if (grown == NULL) { ctx->oom = true; return NULL; }
    if (ctx->module_count > 0u)
      memcpy(grown, ctx->modules, ctx->module_count * sizeof(imp_module *));
    ctx->modules = grown;
    ctx->module_cap = nc;
  }
  imp_module *m = (imp_module *)anl_arena_alloc(
      ctx->arena, sizeof(*m), _Alignof(imp_module));
  if (m == NULL) { ctx->oom = true; return NULL; }
  memset(m, 0, sizeof(*m));
  m->id = id;
  ctx->modules[ctx->module_count++] = m;
  return m;
}
static imp_import *imp_import_add(imp_ctx *ctx, imp_rew *rw) {
  if (rw->import_count == rw->import_cap) {
    size_t nc = rw->import_cap ? rw->import_cap * 2u : 4u;
    if (nc < rw->import_cap || nc > ((size_t)-1) / sizeof(imp_import)) {
      ctx->oom = true;
      return NULL;
    }
    imp_import *grown = (imp_import *)anl_arena_alloc(
        ctx->arena, nc * sizeof(imp_import), _Alignof(imp_import));
    if (grown == NULL) { ctx->oom = true; return NULL; }
    if (rw->import_count > 0u)
      memcpy(grown, rw->imports, rw->import_count * sizeof(imp_import));
    rw->imports = grown;
    rw->import_cap = nc;
  }
  imp_import *im = &rw->imports[rw->import_count++];
  memset(im, 0, sizeof(*im));
  return im;
}
static bool imp_import_add_only(imp_ctx *ctx, imp_import *im,
                                const char *orig, size_t orig_len,
                                const char *alias, size_t alias_len) {
  if (im->count == im->cap) {
    size_t nc = im->cap ? im->cap * 2u : 4u;
    if (nc < im->cap ||
        nc > ((size_t)-1) / (2u * sizeof(char *))) {
      ctx->oom = true;
      return false;
    }
    char **no = (char **)anl_arena_alloc(ctx->arena, nc * sizeof(char *),
                                         _Alignof(char *));
    char **na = (char **)anl_arena_alloc(ctx->arena, nc * sizeof(char *),
                                         _Alignof(char *));
    if (no == NULL || na == NULL) { ctx->oom = true; return false; }
    if (im->count > 0u) {
      memcpy(no, im->orig, im->count * sizeof(char *));
      memcpy(na, im->alias, im->count * sizeof(char *));
    }
    im->orig = no;
    im->alias = na;
    im->cap = nc;
  }
  char *oc = dup_str(ctx, orig, orig_len);
  char *ac = dup_str(ctx, alias, alias_len);
  if (oc == NULL || ac == NULL) return false;
  im->orig[im->count] = oc;
  im->alias[im->count] = ac;
  im->count += 1u;
  return true;
}
static bool imp_assoc_push(imp_ctx *ctx, const anl_sexpr ***items,
                           size_t *count, size_t *cap,
                           const anl_sexpr *value) {
  if (*count == *cap) {
    size_t nc = *cap ? *cap * 2u : 8u;
    if (nc < *cap ||
        nc > ((size_t)-1) / sizeof(const anl_sexpr *)) {
      ctx->oom = true;
      return false;
    }
    const anl_sexpr **grown = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, nc * sizeof(const anl_sexpr *),
        _Alignof(const anl_sexpr *));
    if (grown == NULL) { ctx->oom = true; return false; }
    if (*count > 0u)
      memcpy(grown, *items, *count * sizeof(const anl_sexpr *));
    *items = grown;
    *cap = nc;
  }
  (*items)[(*count)++] = value;
  return true;
}

static coro_type coro_type_from_atom(const anl_sexpr *t) {
  if (!is_atom(t)) return CORO_TY_UNSUPPORTED;
  if (atom_is(t, "i8")) return CORO_TY_I8;
  if (atom_is(t, "i16")) return CORO_TY_I16;
  if (atom_is(t, "i32")) return CORO_TY_I32;
  if (atom_is(t, "i64")) return CORO_TY_I64;
  if (atom_is(t, "u8")) return CORO_TY_U8;
  if (atom_is(t, "u16")) return CORO_TY_U16;
  if (atom_is(t, "u32")) return CORO_TY_U32;
  if (atom_is(t, "u64")) return CORO_TY_U64;
  if (atom_is(t, "bool")) return CORO_TY_BOOL;
  if (atom_is(t, "f32")) return CORO_TY_F32;
  if (atom_is(t, "f64")) return CORO_TY_F64;
  if (atom_is(t, "string")) return CORO_TY_STRING;
  return CORO_TY_UNSUPPORTED;
}

static bool coro_type_is_int(coro_type t) {
  return t == CORO_TY_I8 || t == CORO_TY_I16 || t == CORO_TY_I32 ||
         t == CORO_TY_I64 || t == CORO_TY_U8 || t == CORO_TY_U16 ||
         t == CORO_TY_U32 || t == CORO_TY_U64;
}

static bool coro_type_is_float(coro_type t) {
  return t == CORO_TY_F32 || t == CORO_TY_F64;
}

static bool coro_type_is_scalar(coro_type t) {
  return coro_type_is_int(t) || t == CORO_TY_BOOL || coro_type_is_float(t);
}

static bool coro_fail_at(imp_ctx *ctx, anl_diag_code code, const char *rule,
                         const anl_sexpr *at, const char *msg);

static bool coro_sig_add_full(imp_ctx *ctx, imp_module *m, const char *name,
                              size_t len, coro_type ret,
                              const anl_sexpr *ret_expr,
                              const anl_sexpr *type_params_form,
                              bool generated, const anl_sexpr *at) {
  for (size_t i = 0; i < m->sig_count; ++i) {
    if (m->sigs[i].name_len == len &&
        memcmp(m->sigs[i].name, name, len) == 0) {
      if (generated || m->sigs[i].generated) {
        return coro_fail_at(ctx, ANL_DIAG_FORMAT, "SYNTAX", at,
                            "duplicate function name");
      }
      m->sigs[i].ret = ret;
      if (ret_expr != NULL) m->sigs[i].ret_expr = ret_expr;
      if (type_params_form != NULL)
        m->sigs[i].type_params_form = type_params_form;
      return true;
    }
  }
  if (m->sig_count == m->sig_cap) {
    size_t nc = m->sig_cap ? m->sig_cap * 2u : 8u;
    if (nc < m->sig_cap || nc > ((size_t)-1) / sizeof(*m->sigs)) {
      ctx->oom = true;
      return false;
    }
    imp_fn_sig *ns = (imp_fn_sig *)anl_arena_alloc(
        ctx->arena, nc * sizeof(*ns), _Alignof(imp_fn_sig));
    if (ns == NULL) { ctx->oom = true; return false; }
    if (m->sig_count > 0)
      memcpy(ns, m->sigs, m->sig_count * sizeof(*ns));
    m->sigs = ns;
    m->sig_cap = nc;
  }
  char *copy = dup_str(ctx, name, len);
  if (copy == NULL) return false;
  m->sigs[m->sig_count].name = copy;
  m->sigs[m->sig_count].name_len = len;
  m->sigs[m->sig_count].ret = ret;
  m->sigs[m->sig_count].ret_expr = ret_expr;
  m->sigs[m->sig_count].type_params_form = type_params_form;
  m->sigs[m->sig_count].generated = generated;
  m->sig_count += 1u;
  return true;
}

static bool coro_type_decl_add(imp_ctx *ctx, imp_module *m,
                               const anl_sexpr *name,
                               const anl_sexpr *decl) {
  if (!is_atom(name)) return true;
  for (size_t i = 0; i < m->type_decl_count; ++i) {
    imp_type_decl *e = &m->type_decls[i];
    if (strlen(e->name) == name->as.atom.len &&
        memcmp(e->name, name->as.atom.data, name->as.atom.len) == 0) {
      e->decl = decl;
      return true;
    }
  }
  if (m->type_decl_count == m->type_decl_cap) {
    size_t nc = m->type_decl_cap ? m->type_decl_cap * 2u : 8u;
    if (nc < m->type_decl_cap || nc > ((size_t)-1) / sizeof(*m->type_decls)) {
      ctx->oom = true;
      return false;
    }
    imp_type_decl *ns = (imp_type_decl *)anl_arena_alloc(
        ctx->arena, nc * sizeof(*ns), _Alignof(imp_type_decl));
    if (ns == NULL) { ctx->oom = true; return false; }
    if (m->type_decl_count > 0)
      memcpy(ns, m->type_decls, m->type_decl_count * sizeof(*ns));
    m->type_decls = ns;
    m->type_decl_cap = nc;
  }
  char *copy = dup_str(ctx, name->as.atom.data, name->as.atom.len);
  if (copy == NULL) return false;
  m->type_decls[m->type_decl_count].name = copy;
  m->type_decls[m->type_decl_count].decl = decl;
  m->type_decl_count += 1u;
  return true;
}

static coro_type coro_sig_lookup(const imp_module *m, const char *name,
                                 size_t len) {
  if (m == NULL) return CORO_TY_UNKNOWN;
  for (size_t i = 0; i < m->sig_count; ++i) {
    if (m->sigs[i].name_len == len &&
        memcmp(m->sigs[i].name, name, len) == 0)
      return m->sigs[i].ret;
  }
  return CORO_TY_UNKNOWN;
}

static const anl_sexpr *coro_decl_ret_expr(const anl_sexpr *decl) {
  if (!is_list(decl)) return NULL;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *part = decl->as.list.items[i];
    if (form_is(part, "ret") && part->as.list.len == 2u)
      return part->as.list.items[1];
  }
  return NULL;
}

static const anl_sexpr *coro_decl_type_params_form(const anl_sexpr *decl) {
  if (!is_list(decl)) return NULL;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *part = decl->as.list.items[i];
    if (form_is(part, "type-params")) return part;
  }
  return NULL;
}

static coro_type coro_decl_ret_type(const anl_sexpr *decl) {
  const anl_sexpr *ret = coro_decl_ret_expr(decl);
  return ret != NULL ? coro_type_from_atom(ret) : CORO_TY_UNKNOWN;
}

static bool coro_record_coro_sigs(imp_ctx *ctx, imp_module *m,
                                  const anl_sexpr *decl) {
  const anl_sexpr *nm = decl->as.list.items[1];
  coro_type ret = coro_decl_ret_type(decl);
  if (!is_atom(nm)) return true;
  const char *suffixes[4] = {"_new", "_next", "_done", "_free"};
  const coro_type rets[4] = {CORO_TY_I64, ret, CORO_TY_BOOL, CORO_TY_UNKNOWN};
  const anl_sexpr *ret_expr = coro_decl_ret_expr(decl);
  for (size_t si = 0; si < 4u; ++si) {
    anl_buf b;
    anl_buf_init(&b);
    bool ok = anl_buf_append(&b, nm->as.atom.data, nm->as.atom.len) &&
              anl_buf_append(&b, suffixes[si], strlen(suffixes[si]));
    if (!ok) { anl_buf_free(&b); ctx->oom = true; return false; }
    ok = coro_sig_add_full(ctx, m, (const char *)b.data, b.len, rets[si],
                           si == 1u ? ret_expr : NULL, NULL, true, nm);
    anl_buf_free(&b);
    if (!ok) return false;
  }
  return true;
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
    if (strcmp(ctx->modules[i]->id, id) == 0) return ctx->modules[i];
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

static bool params_list_has(const anl_sexpr *inner, const char *s,
                            size_t sl) {
  if (!is_list(inner)) return false;
  for (size_t i = 0; i < inner->as.list.len; ++i) {
    const anl_sexpr *p = inner->as.list.items[i];
    if (is_atom(p) && p->as.atom.len == sl &&
        memcmp(p->as.atom.data, s, sl) == 0) {
      return true;
    }
  }
  return false;
}

static bool rew_assoc_has(const imp_rew *rw, const char *s, size_t sl) {
  for (size_t i = 0; i < rw->assoc_count; ++i) {
    const anl_sexpr *a = rw->assoc_names[i];
    if (is_atom(a) && a->as.atom.len == sl &&
        memcmp(a->as.atom.data, s, sl) == 0) {
      return true;
    }
  }
  return false;
}

static const char *resolve_name(imp_rew *rw, const char *s, size_t sl,
                                bool is_type, size_t *out_len) {
  imp_ctx *ctx = rw->ctx;
  if (is_type && (type_params_has(rw->tparams, s, sl) ||
                  params_list_has(rw->gat_params, s, sl))) {
    *out_len = sl;
    return s;
  }
  if (is_type && rew_assoc_has(rw, s, sl)) {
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

static bool coro_ref_lookup(const imp_rew *rw, const anl_sexpr *atom,
                            const char **name, size_t *name_len) {
  if (rw->coro_refs == NULL || atom == NULL) return false;
  for (size_t i = 0; i < rw->coro_refs->count; ++i) {
    const coro_ref_entry *e = &rw->coro_refs->items[i];
    if (e->atom == atom) {
      *name = e->name;
      *name_len = e->name_len;
      return true;
    }
  }
  return false;
}

static bool write_binding_atom(imp_rew *rw, anl_buf *out,
                               const anl_sexpr *atom) {
  imp_ctx *ctx = rw->ctx;
  const char *cname = NULL;
  size_t cname_len = 0;
  if (coro_ref_lookup(rw, atom, &cname, &cname_len)) {
    return append(ctx, out, cname, cname_len);
  }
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
  if (atom_is(e->as.list.items[0], "dyn")) {
    if (!append_s(ctx, out, "(dyn")) return false;
    for (size_t i = 1u; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ")) return false;
      const anl_sexpr *it = e->as.list.items[i];
      if (i == 1u && is_atom(it)) {
        size_t tl = 0;
        const char *tn = resolve_trait_name(rw, it->as.atom.data,
                                            it->as.atom.len, &tl);
        if (!tn) return false;
        if (!append(ctx, out, tn, tl)) return false;
      } else if (is_atom(it)) {
        if (!append(ctx, out, it->as.atom.data, it->as.atom.len)) return false;
      } else if (!write_type(rw, out, it)) {
        return false;
      }
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(e->as.list.items[0], "assoc-type") && e->as.list.len >= 4u &&
      is_atom(e->as.list.items[1]) && is_atom(e->as.list.items[2])) {
    size_t tl = 0;
    const anl_sexpr *tr = e->as.list.items[1];
    const char *tn = resolve_trait_name(rw, tr->as.atom.data,
                                        tr->as.atom.len, &tl);
    if (!tn) return false;
    if (!append_s(ctx, out, "(assoc-type ") || !append(ctx, out, tn, tl) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, e->as.list.items[2])) {
      return false;
    }
    for (size_t i = 3u; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") ||
          !write_type(rw, out, e->as.list.items[i])) {
        return false;
      }
    }
    return append_s(ctx, out, ")");
  }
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
  if (atom_is(e->as.list.items[0], "closure")) {
    if (!append_s(ctx, out, "(closure")) return false;
    for (size_t i = 1u; i < e->as.list.len; ++i) {
      const anl_sexpr *it = e->as.list.items[i];
      if (!append_s(ctx, out, " ")) return false;
      if (form_is(it, "params")) {
        if (!append_s(ctx, out, "(params")) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          if (!append_s(ctx, out, " ") ||
              !write_type(rw, out, it->as.list.items[j])) return false;
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "ret") && it->as.list.len == 2u) {
        if (!append_s(ctx, out, "(ret ") ||
            !write_type(rw, out, it->as.list.items[1]) ||
            !append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "captures")) {
        if (!append_s(ctx, out, "(captures")) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          const anl_sexpr *cap = it->as.list.items[j];
          if (!append_s(ctx, out, " ")) return false;
          if (is_atom(cap)) {
            if (!write_atom_raw(ctx, out, cap)) return false;
          } else if (is_list(cap) && cap->as.list.len >= 2u &&
                     is_atom(cap->as.list.items[0])) {
            if (!append_s(ctx, out, "(") ||
                !append(ctx, out, cap->as.list.items[0]->as.atom.data,
                        cap->as.list.items[0]->as.atom.len)) return false;
            if (cap->as.list.len == 3u) {
              if (!append_s(ctx, out, " ") ||
                  !write_atom_raw(ctx, out, cap->as.list.items[1]) ||
                  !append_s(ctx, out, " ") ||
                  !write_type(rw, out, cap->as.list.items[2]) ||
                  !append_s(ctx, out, ")")) return false;
            } else if (cap->as.list.len == 2u) {
              if (!append_s(ctx, out, " ") ||
                  !write_type(rw, out, cap->as.list.items[1]) ||
                  !append_s(ctx, out, ")")) return false;
            } else {
              return fail(ctx, "malformed closure capture");
            }
          } else {
            return fail(ctx, "malformed closure capture");
          }
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "effects")) {
        if (!append_s(ctx, out, "(effects")) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          if (!append_s(ctx, out, " ") ||
              !write_atom_raw(ctx, out, it->as.list.items[j])) return false;
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "regions") || form_is(it, "safety")) {
        if (!append_s(ctx, out, "(") ||
            !append(ctx, out, it->as.list.items[0]->as.atom.data,
                    it->as.list.items[0]->as.atom.len)) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          if (!append_s(ctx, out, " ") ||
              !write_atom_raw(ctx, out, it->as.list.items[j])) return false;
        }
        if (!append_s(ctx, out, ")")) return false;
      } else {
        if (!write_type(rw, out, it)) return false;
      }
    }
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
    const char *cname = NULL;
    size_t cname_len = 0;
    if (coro_ref_lookup(rw, e, &cname, &cname_len)) {
      size_t start = out->len;
      bool rec = note_origin(ctx, out, e, start);
      bool ok = append(ctx, out, cname, cname_len);
      finish_origin(ctx, out, rec);
      return ok;
    }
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
  if (atom_is(head, "const.trait") && e->as.list.len == 3u) {
    if (!append_s(ctx, out, "(const.trait ")) return false;
    const anl_sexpr *target = e->as.list.items[1];
    if (!is_list(target) || target->as.list.len != 2u ||
        !is_atom(target->as.list.items[0])) {
      return fail(ctx, "invalid const.trait target");
    }
    size_t tl = 0;
    const char *tn = resolve_trait_name(rw, target->as.list.items[0]->as.atom.data,
                                        target->as.list.items[0]->as.atom.len,
                                        &tl);
    if (!tn) return false;
    if (!append_s(ctx, out, "(") || !append(ctx, out, tn, tl) ||
        !append_s(ctx, out, " ") ||
        !write_type(rw, out, target->as.list.items[1]) ||
        !append_s(ctx, out, ") ")) return false;
    const anl_sexpr *cname = e->as.list.items[2];
    if (!is_atom(cname)) return fail(ctx, "invalid const.trait name");
    if (!write_atom_raw(ctx, out, cname)) return false;
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "dyn.make") && e->as.list.len >= 2u) {
    if (!append_s(ctx, out, "(dyn.make")) return false;
    for (size_t i = 1u; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ")) return false;
      const anl_sexpr *it = e->as.list.items[i];
      if (i == 1u && is_atom(it)) {
        size_t tl = 0;
        const char *tn = resolve_trait_name(rw, it->as.atom.data,
                                            it->as.atom.len, &tl);
        if (!tn) return false;
        if (!append(ctx, out, tn, tl)) return false;
      } else if (!write_expr(rw, out, it)) {
        return false;
      }
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "call.dyn") && e->as.list.len >= 3u) {
    if (!append_s(ctx, out, "(call.dyn")) return false;
    const anl_sexpr *target = e->as.list.items[1];
    if (!is_atom(target)) return fail(ctx, "invalid call.dyn target");
    size_t tl = 0;
    const char *tn = resolve_trait_name(rw, target->as.atom.data,
                                        target->as.atom.len, &tl);
    if (!tn) return false;
    if (!append_s(ctx, out, " ") || !append(ctx, out, tn, tl)) return false;
    const anl_sexpr *mname = e->as.list.items[2];
    if (!is_atom(mname)) return fail(ctx, "invalid call.dyn method");
    if (!append_s(ctx, out, " ") || !write_atom_raw(ctx, out, mname))
      return false;
    for (size_t i = 3u; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
    return append_s(ctx, out, ")");
  }
  if (atom_is(head, "method") && e->as.list.len >= 3u) {
    if (!append_s(ctx, out, "(method")) return false;
    const anl_sexpr *target = e->as.list.items[1];
    if (is_list(target) && target->as.list.len == 2u &&
        is_atom(target->as.list.items[0])) {
      size_t tl = 0;
      const char *tn = resolve_trait_name(rw, target->as.list.items[0]->as.atom.data,
                                          target->as.list.items[0]->as.atom.len,
                                          &tl);
      if (!tn) return false;
      if (!append_s(ctx, out, " (") || !append(ctx, out, tn, tl) ||
          !append_s(ctx, out, " ") ||
          !write_type(rw, out, target->as.list.items[1]) ||
          !append_s(ctx, out, ")")) return false;
    } else if (is_atom(target)) {
      size_t tl = 0;
      const char *tn = resolve_trait_name(rw, target->as.atom.data,
                                          target->as.atom.len, &tl);
      if (!tn) return false;
      if (!append_s(ctx, out, " ") || !append(ctx, out, tn, tl)) return false;
    } else if (!append_s(ctx, out, " ") || !write_expr(rw, out, target)) {
      return false;
    }
    const anl_sexpr *mname = e->as.list.items[2];
    if (!is_atom(mname)) return fail(ctx, "invalid method value name");
    if (!append_s(ctx, out, " ") || !write_atom_raw(ctx, out, mname))
      return false;
    for (size_t i = 3u; i < e->as.list.len; ++i) {
      if (!append_s(ctx, out, " ") || !write_expr(rw, out, e->as.list.items[i]))
        return false;
    }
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
  if (atom_is(head, "closure")) {
    if (!append_s(ctx, out, "(closure")) return false;
    for (size_t i = 1u; i < e->as.list.len; ++i) {
      const anl_sexpr *it = e->as.list.items[i];
      if (!append_s(ctx, out, " ")) return false;
      if (form_is(it, "params")) {
        if (!append_s(ctx, out, "(params")) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          const anl_sexpr *p = it->as.list.items[j];
          if (!is_list(p) || p->as.list.len != 2u ||
              !is_atom(p->as.list.items[0])) {
            return fail(ctx, "malformed closure parameter");
          }
          if (!append_s(ctx, out, " (") ||
              !write_atom_raw(ctx, out, p->as.list.items[0]) ||
              !append_s(ctx, out, " ") ||
              !write_type(rw, out, p->as.list.items[1]) ||
              !append_s(ctx, out, ")")) return false;
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "ret") && it->as.list.len == 2u) {
        if (!append_s(ctx, out, "(ret ") ||
            !write_type(rw, out, it->as.list.items[1]) ||
            !append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "captures")) {
        if (!append_s(ctx, out, "(captures")) return false;
        for (size_t j = 1u; j < it->as.list.len; ++j) {
          const anl_sexpr *cap = it->as.list.items[j];
          if (!append_s(ctx, out, " ")) return false;
          if (is_atom(cap)) {
            if (!write_atom_raw(ctx, out, cap)) return false;
          } else if (is_list(cap) && cap->as.list.len >= 2u &&
                     is_atom(cap->as.list.items[0]) &&
                     is_atom(cap->as.list.items[cap->as.list.len - 1u])) {
            if (!append_s(ctx, out, "(") ||
                !append(ctx, out, cap->as.list.items[0]->as.atom.data,
                        cap->as.list.items[0]->as.atom.len) ||
                !append_s(ctx, out, " ") ||
                !write_atom_raw(ctx, out,
                                cap->as.list.items[cap->as.list.len - 1u]) ||
                !append_s(ctx, out, ")")) return false;
          } else {
            return fail(ctx, "malformed closure capture");
          }
        }
        if (!append_s(ctx, out, ")")) return false;
      } else if (form_is(it, "effects") || form_is(it, "safety") ||
                 form_is(it, "regions") || form_is(it, "outlives") ||
                 form_is(it, "export")) {
        if (!write_expr(rw, out, it)) return false;
      } else {
        bool saved_consts = rw->consts_enabled;
        rw->consts_enabled = true;
        bool ok = write_expr(rw, out, it);
        rw->consts_enabled = saved_consts;
        if (!ok) return false;
      }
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

#define CORO_MAX_STATES 512u
#define CORO_MAX_SLOTS 256u
#define CORO_MAX_PARAMS 32u
#define CORO_MAX_ENV 1024u
#define CORO_MAX_MATCH_BRANCHES 64u

typedef struct coro_binding {
  const anl_sexpr *source;
  char *gen_name;
  size_t gen_len;
  coro_type type;
  size_t slot;
  bool is_param;
} coro_binding;

typedef struct coro_env_entry {
  const anl_sexpr *name;
  const coro_binding *binding;
} coro_env_entry;

typedef enum coro_skind {
  CORO_SK_LET,
  CORO_SK_SET,
  CORO_SK_IF,
  CORO_SK_YIELD,
  CORO_SK_RETURN,
  CORO_SK_GOTO,
  CORO_SK_CALL,
  CORO_SK_COPY,
  CORO_SK_FOR_HEAD,
  CORO_SK_FOR_INC,
  CORO_SK_MATCH_COND,
  CORO_SK_MATCH_PLAN,
  CORO_SK_TRY,
  CORO_SK_FALLBACK
} coro_skind;

struct coro_match_plan;

typedef struct coro_state {
  coro_skind kind;
  const anl_sexpr *expr;
  const anl_sexpr *lit;
  const coro_binding *var;
  const coro_binding *aux;
  const struct coro_match_plan *plan;
  size_t next;
  size_t tstate;
  size_t estate;
  bool raw_result;
} coro_state;

typedef struct coro_builder {
  imp_rew *rw;
  const anl_sexpr *effects;
  coro_type ret_type;
  coro_type yield_type;
  bool result_mode;
  bool string_mode;
  coro_binding *params[CORO_MAX_PARAMS];
  size_t param_count;
  coro_binding *locals[CORO_MAX_SLOTS];
  size_t local_count;
  size_t next_binding_id;
  coro_env_entry env[CORO_MAX_ENV];
  size_t env_count;
  coro_ref_table refs;
  coro_state states[CORO_MAX_STATES];
  size_t state_count;
  char coro_pfx[32];
  size_t coro_pfx_len;
  char coro_hname[40];
  char coro_stname[44];
} coro_builder;

static bool coro_atom_same(const anl_sexpr *a, const anl_sexpr *b) {
  return a && b && a->kind == ANL_SEXPR_ATOM && b->kind == ANL_SEXPR_ATOM &&
         a->as.atom.len == b->as.atom.len &&
         memcmp(a->as.atom.data, b->as.atom.data, a->as.atom.len) == 0;
}

static bool coro_fail_at(imp_ctx *ctx, anl_diag_code code, const char *rule,
                         const anl_sexpr *at, const char *msg) {
  anl_diag d = {.code = code,
                .rule = rule,
                .node = (size_t)-1,
                .span = at != NULL ? at->span : (anl_span){0, 0},
                .message = msg};
  if (ctx->diags != NULL) {
    if (!anl_diag_list_push(ctx->diags, d)) ctx->oom = true;
  }
  return false;
}

static bool coro_fail_unsupported(imp_ctx *ctx, const anl_sexpr *at,
                                  const char *msg) {
  return coro_fail_at(ctx, ANL_DIAG_UNSUPPORTED, "TYPE", at, msg);
}

static bool coro_fail_type(imp_ctx *ctx, const anl_sexpr *at, const char *msg) {
  return coro_fail_at(ctx, ANL_DIAG_TYPE_INVALID, "TYPE", at, msg);
}

static bool coro_fail_type_mismatch(imp_ctx *ctx, const anl_sexpr *at,
                                    const char *msg) {
  return coro_fail_at(ctx, ANL_DIAG_TYPE_MISMATCH, "TYPE", at, msg);
}

static bool coro_fail_anl(imp_ctx *ctx, const anl_sexpr *at, const char *msg) {
  return coro_fail_at(ctx, ANL_DIAG_TYPE_INVALID, "ANL", at, msg);
}

static bool coro_fail_name(imp_ctx *ctx, const anl_sexpr *at, const char *msg) {
  return coro_fail_at(ctx, ANL_DIAG_UNKNOWN_NAME, "NAME", at, msg);
}

static bool coro_module_const_named(const imp_module *m, const char *name,
                                    size_t len) {
  if (m == NULL) return false;
  for (size_t i = 0; i < m->decl_const_count; ++i) {
    const char *c = m->decl_consts[i];
    if (c != NULL && strlen(c) == len && memcmp(c, name, len) == 0)
      return true;
  }
  return false;
}

static bool coro_fail_local_const_collision(imp_ctx *ctx,
                                            const anl_sexpr *at) {
  char buf[160];
  int n = snprintf(buf, sizeof buf,
                   "local name %.*s collides with top-level const",
                   (int)at->as.atom.len, at->as.atom.data);
  if (n <= 0 || (size_t)n >= sizeof buf)
    return coro_fail_at(ctx, ANL_DIAG_DUPLICATE_NAME, "NAME", at,
                        "local name collides with top-level const");
  char *msg = dup_str(ctx, buf, (size_t)n);
  if (msg == NULL) return false;
  return coro_fail_at(ctx, ANL_DIAG_DUPLICATE_NAME, "NAME", at, msg);
}

static bool coro_check_binding_name(imp_ctx *ctx, const imp_module *m,
                                    const anl_sexpr *name) {
  if (!is_atom(name)) return true;
  if (coro_module_const_named(m, name->as.atom.data, name->as.atom.len))
    return coro_fail_local_const_collision(ctx, name);
  return true;
}

static const char *coro_type_name(coro_type t) {
  switch (t) {
    case CORO_TY_I8: return "i8";
    case CORO_TY_I16: return "i16";
    case CORO_TY_I32: return "i32";
    case CORO_TY_I64: return "i64";
    case CORO_TY_U8: return "u8";
    case CORO_TY_U16: return "u16";
    case CORO_TY_U32: return "u32";
    case CORO_TY_U64: return "u64";
    case CORO_TY_BOOL: return "bool";
    case CORO_TY_F32: return "f32";
    case CORO_TY_F64: return "f64";
    case CORO_TY_STRING: return "string";
    default: return "i64";
  }
}

static char coro_type_desc_char(coro_type t) {
  switch (t) {
    case CORO_TY_I8: return 'c';
    case CORO_TY_U8: return 'B';
    case CORO_TY_BOOL: return 'b';
    case CORO_TY_I16: return 'h';
    case CORO_TY_U16: return 'H';
    case CORO_TY_I32: return 'i';
    case CORO_TY_U32: return 'I';
    case CORO_TY_I64: return 'l';
    case CORO_TY_U64: return 'L';
    case CORO_TY_F32: return 'f';
    case CORO_TY_F64: return 'd';
    case CORO_TY_STRING: return 's';
    default: return 'l';
  }
}

static bool coro_fail_value_type(imp_ctx *ctx, const anl_sexpr *at,
                                 const char *what, coro_type expected) {
  char buf[96];
  int n = snprintf(buf, sizeof buf, "coro %s value must have type %s", what,
                   coro_type_name(expected));
  if (n <= 0 || (size_t)n >= sizeof buf)
    return coro_fail_type_mismatch(ctx, at, "coro value type mismatch");
  char *msg = dup_str(ctx, buf, (size_t)n);
  if (msg == NULL) return false;
  return coro_fail_type_mismatch(ctx, at, msg);
}

static bool coro_fail_scalar_type(imp_ctx *ctx, const anl_sexpr *at,
                                  const char *what) {
  char buf[128];
  int n = snprintf(buf, sizeof buf,
                   "coro %s type must be a Copy scalar "
                   "(i8/i16/i32/i64/u8/u16/u32/u64/bool/f32/f64)", what);
  if (n <= 0 || (size_t)n >= sizeof buf)
    return coro_fail_unsupported(ctx, at, "coro type must be a Copy scalar");
  char *msg = dup_str(ctx, buf, (size_t)n);
  if (msg == NULL) return false;
  return coro_fail_unsupported(ctx, at, msg);
}

typedef enum coro_mt_kind {
  CORO_MT_UNKNOWN = 0,
  CORO_MT_SCALAR,
  CORO_MT_STRING,
  CORO_MT_RESULT,
  CORO_MT_STRUCT,
  CORO_MT_ENUM,
  CORO_MT_UNSUPPORTED
} coro_mt_kind;

typedef struct coro_mtype {
  coro_mt_kind kind;
  coro_type scalar;
  const anl_sexpr *type_expr;
  const anl_sexpr *decl;
  imp_module *decl_mod;
  struct coro_mtype **args;
  size_t arg_count;
  struct coro_mtype *inner;
} coro_mtype;

static coro_mtype *coro_mtype_new(coro_builder *b, coro_mt_kind kind) {
  imp_ctx *ctx = b->rw->ctx;
  coro_mtype *mt = (coro_mtype *)anl_arena_alloc(
      ctx->arena, sizeof(coro_mtype), _Alignof(coro_mtype));
  if (mt == NULL) { ctx->oom = true; return NULL; }
  memset(mt, 0, sizeof(*mt));
  mt->kind = kind;
  return mt;
}

static coro_mtype *coro_mtype_scalar(coro_builder *b, coro_type t) {
  coro_mtype *mt = coro_mtype_new(b, CORO_MT_SCALAR);
  if (mt != NULL) mt->scalar = t;
  return mt;
}

static coro_mtype *coro_mtype_string(coro_builder *b) {
  return coro_mtype_new(b, CORO_MT_STRING);
}

static coro_mtype *coro_mtype_result(coro_builder *b, coro_mtype *inner) {
  coro_mtype *mt = coro_mtype_new(b, CORO_MT_RESULT);
  if (mt != NULL) mt->inner = inner;
  return mt;
}

static bool coro_mtype_is_scalar_type(const coro_mtype *mt, coro_type t) {
  return mt != NULL && mt->kind == CORO_MT_SCALAR && mt->scalar == t;
}

static bool coro_mtype_is_string_type(const coro_mtype *mt) {
  return mt != NULL && (mt->kind == CORO_MT_STRING ||
                        (mt->kind == CORO_MT_SCALAR &&
                         mt->scalar == CORO_TY_STRING));
}

static const anl_sexpr *coro_decl_type_params_inner(const anl_sexpr *decl) {
  if (!is_list(decl)) return NULL;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *part = decl->as.list.items[i];
    if (form_is(part, "type-params") && part->as.list.len == 2u &&
        is_list(part->as.list.items[1]))
      return part->as.list.items[1];
  }
  return NULL;
}

static const anl_sexpr *coro_form_type_params_inner(const anl_sexpr *form) {
  if (!form_is(form, "type-params") || form->as.list.len != 2u ||
      !is_list(form->as.list.items[1]))
    return NULL;
  return form->as.list.items[1];
}

static const anl_sexpr *coro_module_type_decl(imp_module *m, const char *s,
                                              size_t sl) {
  if (m == NULL) return NULL;
  for (size_t i = 0; i < m->type_decl_count; ++i) {
    const char *nm = m->type_decls[i].name;
    if (strlen(nm) == sl && memcmp(nm, s, sl) == 0)
      return m->type_decls[i].decl;
  }
  return NULL;
}

static bool coro_lookup_type_decl(imp_rew *rw, imp_module *ctx_mod,
                                  const anl_sexpr *name_atom,
                                  const anl_sexpr **out_decl,
                                  imp_module **out_mod) {
  if (!is_atom(name_atom)) return false;
  const char *s = name_atom->as.atom.data;
  size_t sl = name_atom->as.atom.len;
  const anl_sexpr *own = coro_module_type_decl(ctx_mod, s, sl);
  if (own != NULL) {
    *out_decl = own;
    *out_mod = ctx_mod;
    return true;
  }
  if (rw == NULL) return false;
  for (size_t i = 0; i < rw->import_count; ++i) {
    imp_import *im = &rw->imports[i];
    imp_module *t = im->target;
    if (t == NULL) continue;
    size_t idl = strlen(t->id);
    if (sl > idl + 1u && memcmp(s, t->id, idl) == 0 && s[idl] == '.') {
      const char *rest = s + idl + 1u;
      size_t rl = sl - idl - 1u;
      if (!export_has(t, rest, rl, true)) continue;
      const anl_sexpr *decl = coro_module_type_decl(t, rest, rl);
      if (decl != NULL) {
        *out_decl = decl;
        *out_mod = t;
        return true;
      }
    }
    if (!im->selective) continue;
    for (size_t j = 0; j < im->count; ++j) {
      size_t al = strlen(im->alias[j]);
      if (al != sl || memcmp(im->alias[j], s, sl) != 0) continue;
      const char *orig = im->orig[j];
      size_t ol = strlen(orig);
      if (!export_has(t, orig, ol, true)) continue;
      const anl_sexpr *decl = coro_module_type_decl(t, orig, ol);
      if (decl != NULL) {
        *out_decl = decl;
        *out_mod = t;
        return true;
      }
    }
  }
  return false;
}

static coro_mtype *coro_resolve_type_expr(coro_builder *b, imp_rew *rw,
                                          imp_module *ctx_mod,
                                          const anl_sexpr *t,
                                          const anl_sexpr *tparams_inner,
                                          coro_mtype **targs,
                                          size_t targ_count, size_t depth) {
  if (t == NULL || depth > 32u) return coro_mtype_new(b, CORO_MT_UNKNOWN);
  if (is_atom(t)) {
    if (tparams_inner != NULL && is_list(tparams_inner)) {
      for (size_t i = 0; i < tparams_inner->as.list.len; ++i) {
        if (coro_atom_same(tparams_inner->as.list.items[i], t)) {
          if (i < targ_count && targs != NULL && targs[i] != NULL)
            return targs[i];
          return coro_mtype_new(b, CORO_MT_UNKNOWN);
        }
      }
    }
    coro_type ct = coro_type_from_atom(t);
    if (ct == CORO_TY_STRING) return coro_mtype_string(b);
    if (ct != CORO_TY_UNKNOWN && ct != CORO_TY_UNSUPPORTED && ct != CORO_TY_F32 && ct != CORO_TY_F64)
      return coro_mtype_scalar(b, ct);
    if (ct == CORO_TY_F32 || ct == CORO_TY_F64)
      return coro_mtype_scalar(b, ct);
    const anl_sexpr *decl = NULL;
    imp_module *owner = NULL;
    if (coro_lookup_type_decl(rw, ctx_mod, t, &decl, &owner)) {
      if (is_list(decl) && decl->as.list.len >= 3u &&
          is_atom(decl->as.list.items[1])) {
        if (atom_is(decl->as.list.items[1], "struct")) {
          coro_mtype *mt = coro_mtype_new(b, CORO_MT_STRUCT);
          if (mt == NULL) return NULL;
          mt->type_expr = t;
          mt->decl = decl;
          mt->decl_mod = owner;
          return mt;
        }
        if (atom_is(decl->as.list.items[1], "enum")) {
          coro_mtype *mt = coro_mtype_new(b, CORO_MT_ENUM);
          if (mt == NULL) return NULL;
          mt->type_expr = t;
          mt->decl = decl;
          mt->decl_mod = owner;
          return mt;
        }
      }
    }
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (!is_list(t) || t->as.list.len == 0u || !is_atom(t->as.list.items[0]))
    return coro_mtype_new(b, CORO_MT_UNSUPPORTED);
  const anl_sexpr *head = t->as.list.items[0];
  if (atom_is(head, "closure") || atom_is(head, "capture-env")) {
    coro_fail_unsupported(b->rw->ctx, t,
                          "closure values are not supported in coroutine slots "
                          "in this version");
    return NULL;
  }
  if (atom_is(head, "result") && t->as.list.len == 2u) {
    coro_mtype *inner = coro_resolve_type_expr(
        b, rw, ctx_mod, t->as.list.items[1], tparams_inner, targs, targ_count,
        depth + 1u);
    if (inner == NULL) return NULL;
    return coro_mtype_result(b, inner);
  }
  if (is_atom(head)) {
    const anl_sexpr *decl = NULL;
    imp_module *owner = NULL;
    if (coro_lookup_type_decl(rw, ctx_mod, head, &decl, &owner) &&
        is_list(decl) && decl->as.list.len >= 3u &&
        is_atom(decl->as.list.items[1])) {
      coro_mt_kind kind = CORO_MT_UNKNOWN;
      if (atom_is(decl->as.list.items[1], "struct")) kind = CORO_MT_STRUCT;
      else if (atom_is(decl->as.list.items[1], "enum")) kind = CORO_MT_ENUM;
      if (kind != CORO_MT_UNKNOWN) {
        coro_mtype *mt = coro_mtype_new(b, kind);
        if (mt == NULL) return NULL;
        mt->type_expr = t;
        mt->decl = decl;
        mt->decl_mod = owner;
        size_t nargs = t->as.list.len - 1u;
        if (nargs > 0u) {
          coro_mtype **args = (coro_mtype **)anl_arena_alloc(
              b->rw->ctx->arena, nargs * sizeof(coro_mtype *),
              _Alignof(coro_mtype *));
          if (args == NULL) { b->rw->ctx->oom = true; return NULL; }
          for (size_t i = 0; i < nargs; ++i) {
            args[i] = coro_resolve_type_expr(
                b, rw, ctx_mod, t->as.list.items[1u + i], tparams_inner,
                targs, targ_count, depth + 1u);
            if (args[i] == NULL) return NULL;
          }
          mt->args = args;
          mt->arg_count = nargs;
        }
        return mt;
      }
    }
  }
  return coro_mtype_new(b, CORO_MT_UNSUPPORTED);
}

static coro_mtype *coro_resolve_field_type(coro_builder *b,
                                           const coro_mtype *owner,
                                           const anl_sexpr *ft) {
  imp_rew *rw = (owner->decl_mod == b->rw->mod) ? b->rw : NULL;
  const anl_sexpr *tparams = coro_decl_type_params_inner(owner->decl);
  return coro_resolve_type_expr(b, rw, owner->decl_mod, ft, tparams,
                                owner->args, owner->arg_count, 0u);
}

static const imp_fn_sig *coro_module_sig(imp_module *m, const char *s,
                                         size_t sl) {
  if (m == NULL) return NULL;
  for (size_t i = 0; i < m->sig_count; ++i) {
    if (m->sigs[i].name_len == sl &&
        memcmp(m->sigs[i].name, s, sl) == 0)
      return &m->sigs[i];
  }
  return NULL;
}

static const imp_fn_sig *coro_find_sig(coro_builder *b,
                                       const anl_sexpr *callee,
                                       imp_module **out_owner) {
  if (callee == NULL) return NULL;
  if (is_list(callee) && form_is(callee, "inst") &&
      callee->as.list.len >= 2u && is_atom(callee->as.list.items[1]))
    callee = callee->as.list.items[1];
  if (!is_atom(callee)) return NULL;
  const char *name = callee->as.atom.data;
  size_t nl = callee->as.atom.len;
  const imp_fn_sig *sig = coro_module_sig(b->rw->mod, name, nl);
  if (sig != NULL) {
    if (out_owner != NULL) *out_owner = b->rw->mod;
    return sig;
  }
  for (size_t i = 0; i < b->rw->import_count; ++i) {
    imp_import *im = &b->rw->imports[i];
    imp_module *target = im->target;
    if (target == NULL) continue;
    size_t idl = strlen(target->id);
    if (nl > idl + 1u && memcmp(name, target->id, idl) == 0 &&
        name[idl] == '.') {
      sig = coro_module_sig(target, name + idl + 1u, nl - idl - 1u);
      if (sig != NULL) {
        if (out_owner != NULL) *out_owner = target;
        return sig;
      }
    }
    if (im->selective) {
      for (size_t j = 0; j < im->count; ++j) {
        size_t al = strlen(im->alias[j]);
        if (al != nl || memcmp(im->alias[j], name, nl) != 0) continue;
        const char *orig = im->orig[j];
        sig = coro_module_sig(target, orig, strlen(orig));
        if (sig != NULL) {
          if (out_owner != NULL) *out_owner = target;
          return sig;
        }
      }
    }
  }
  return NULL;
}

static const coro_binding *coro_env_lookup(coro_builder *b,
                                           const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  for (size_t i = b->env_count; i > 0; --i) {
    const coro_env_entry *e = &b->env[i - 1u];
    if (coro_atom_same(e->name, name)) return e->binding;
  }
  return NULL;
}

static bool coro_env_push(coro_builder *b, const anl_sexpr *name,
                          const coro_binding *binding) {
  if (b->env_count >= CORO_MAX_ENV)
    return coro_fail_unsupported(b->rw->ctx, name, "too many nested coro scopes");
  b->env[b->env_count].name = name;
  b->env[b->env_count].binding = binding;
  b->env_count += 1u;
  return true;
}

static coro_binding *coro_new_param(coro_builder *b, const anl_sexpr *name,
                                    coro_type type, size_t slot) {
  imp_ctx *ctx = b->rw->ctx;
  coro_binding *bind = (coro_binding *)anl_arena_alloc(
      ctx->arena, sizeof(coro_binding), _Alignof(coro_binding));
  if (bind == NULL) { ctx->oom = true; return NULL; }
  memset(bind, 0, sizeof(*bind));
  bind->source = name;
  bind->type = type;
  bind->slot = slot;
  bind->is_param = true;
  bind->gen_name = anl_arena_strndup(ctx->arena, name->as.atom.data,
                                     name->as.atom.len);
  if (bind->gen_name == NULL) { ctx->oom = true; return NULL; }
  bind->gen_len = name->as.atom.len;
  return bind;
}

static coro_binding *coro_new_local(coro_builder *b, const anl_sexpr *source,
                                    coro_type type, const anl_sexpr *at) {
  imp_ctx *ctx = b->rw->ctx;
  if (source != NULL &&
      !coro_check_binding_name(ctx, b->rw->mod, source))
    return NULL;
  if (b->param_count + b->local_count >= CORO_MAX_SLOTS) {
    coro_fail_unsupported(ctx, at, "too many coro slots");
    return NULL;
  }
  coro_binding *bind = (coro_binding *)anl_arena_alloc(
      ctx->arena, sizeof(coro_binding), _Alignof(coro_binding));
  if (bind == NULL) { ctx->oom = true; return NULL; }
  memset(bind, 0, sizeof(*bind));
  bind->source = source;
  bind->type = type;
  bind->slot = b->param_count + b->local_count;
  char buf[64];
  int n = snprintf(buf, sizeof buf, "%sv%zu", b->coro_pfx,
                   b->next_binding_id++);
  if (n <= 0 || (size_t)n >= sizeof buf) { ctx->oom = true; return NULL; }
  bind->gen_name = anl_arena_strndup(ctx->arena, buf, (size_t)n);
  if (bind->gen_name == NULL) { ctx->oom = true; return NULL; }
  bind->gen_len = (size_t)n;
  b->locals[b->local_count++] = bind;
  return bind;
}

static bool coro_add_ref(coro_builder *b, const anl_sexpr *atom,
                         const coro_binding *binding) {
  if (atom == NULL || binding == NULL) return true;
  if (binding->gen_len == atom->as.atom.len &&
      memcmp(binding->gen_name, atom->as.atom.data, atom->as.atom.len) == 0)
    return true;
  for (size_t i = 0; i < b->refs.count; ++i) {
    if (b->refs.items[i].atom == atom) {
      b->refs.items[i].name = binding->gen_name;
      b->refs.items[i].name_len = binding->gen_len;
      return true;
    }
  }
  coro_ref_entry *next = (coro_ref_entry *)realloc(
      b->refs.items, (b->refs.count + 1u) * sizeof(coro_ref_entry));
  if (next == NULL) { b->rw->ctx->oom = true; return false; }
  b->refs.items = next;
  b->refs.items[b->refs.count].atom = atom;
  b->refs.items[b->refs.count].name = binding->gen_name;
  b->refs.items[b->refs.count].name_len = binding->gen_len;
  b->refs.count += 1u;
  return true;
}

static int coro_add_state(coro_builder *b, coro_skind kind) {
  if (b->state_count >= CORO_MAX_STATES) return -1;
  size_t id = b->state_count++;
  memset(&b->states[id], 0, sizeof(coro_state));
  b->states[id].kind = kind;
  return (int)id;
}

static bool coro_is_ident_atom(const anl_sexpr *e) {
  if (!is_atom(e) || e->as.atom.len == 0) return false;
  char c0 = e->as.atom.data[0];
  if (c0 < 'a' || c0 > 'z') return false;
  for (size_t i = 1; i < e->as.atom.len; ++i) {
    char c = e->as.atom.data[i];
    if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_'))
      return false;
  }
  return true;
}

static bool coro_atom_int_candidate(const anl_sexpr *a) {
  if (!is_atom(a) || a->as.atom.len == 0) return false;
  char c0 = a->as.atom.data[0];
  if (c0 == '-') return a->as.atom.len > 1u;
  return c0 >= '0' && c0 <= '9';
}

static bool coro_parse_int_atom(const anl_sexpr *a, uint64_t *out) {
  if (!coro_atom_int_candidate(a)) return false;
  const char *p = a->as.atom.data;
  size_t n = a->as.atom.len;
  size_t i = 0;
  bool neg = false;
  if (p[0] == '-') { neg = true; i = 1u; }
  uint64_t mag = 0;
  for (; i < n; ++i) {
    char c = p[i];
    if (c < '0' || c > '9') return false;
    uint64_t d = (uint64_t)(c - '0');
    if (mag > (UINT64_MAX - d) / 10u) return false;
    mag = mag * 10u + d;
  }
  *out = neg ? (uint64_t)0u - mag : mag;
  return true;
}

static coro_type coro_infer_expr_type(coro_builder *b, const anl_sexpr *e);

static bool coro_walk_expr(coro_builder *b, const anl_sexpr *e);

static bool coro_walk_nested_block(coro_builder *b, const anl_sexpr *blk);

static bool coro_walk_nested_stmt(coro_builder *b, const anl_sexpr *st) {
  if (!is_list(st) || st->as.list.len == 0) return true;
  const anl_sexpr *head = st->as.list.items[0];
  if (!is_atom(head)) return coro_walk_expr(b, st);
  if (atom_is(head, "let") || atom_is(head, "set")) {
    return st->as.list.len >= 3 ? coro_walk_expr(b, st->as.list.items[2]) : true;
  }
  if (atom_is(head, "return") || atom_is(head, "yield")) {
    return st->as.list.len >= 2 ? coro_walk_expr(b, st->as.list.items[1]) : true;
  }
  if (atom_is(head, "if")) {
    if (st->as.list.len >= 2 && !coro_walk_expr(b, st->as.list.items[1]))
      return false;
    for (size_t i = 2; i < st->as.list.len; ++i) {
      const anl_sexpr *br = st->as.list.items[i];
      if (form_is(br, "do")) { if (!coro_walk_nested_block(b, br)) return false; }
      else if (!coro_walk_nested_stmt(b, br)) return false;
    }
    return true;
  }
  if (atom_is(head, "while")) {
    if (st->as.list.len >= 2 && !coro_walk_expr(b, st->as.list.items[1]))
      return false;
    if (st->as.list.len >= 3 && form_is(st->as.list.items[2], "do") &&
        !coro_walk_nested_block(b, st->as.list.items[2]))
      return false;
    return true;
  }
  if (atom_is(head, "for")) {
    if (st->as.list.len >= 4) {
      if (!coro_walk_expr(b, st->as.list.items[2]) ||
          !coro_walk_expr(b, st->as.list.items[3]))
        return false;
    }
    if (st->as.list.len >= 5 && form_is(st->as.list.items[4], "do") &&
        !coro_walk_nested_block(b, st->as.list.items[4]))
      return false;
    return true;
  }
  if (atom_is(head, "call") || atom_is(head, "call.trait") ||
      atom_is(head, "call.fn") || atom_is(head, "match") ||
      atom_is(head, "unsafe")) {
    return coro_walk_expr(b, st);
  }
  return coro_walk_expr(b, st);
}

static bool coro_walk_nested_block(coro_builder *b, const anl_sexpr *blk) {
  for (size_t i = 1; i < blk->as.list.len; ++i) {
    if (!coro_walk_nested_stmt(b, blk->as.list.items[i])) return false;
  }
  return true;
}

static bool coro_walk_expr(coro_builder *b, const anl_sexpr *e) {
  if (e == NULL) return true;
  if (is_atom(e)) {
    const coro_binding *bind = coro_env_lookup(b, e);
    if (bind != NULL) return coro_add_ref(b, e, bind);
    return true;
  }
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) return true;
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (!is_atom(head)) {
    for (size_t i = 0; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "const") || atom_is(head, "sizeof") ||
      atom_is(head, "alignof") || atom_is(head, "offsetof") ||
      atom_is(head, "fnref") || atom_is(head, "export.fnptr") ||
      atom_is(head, "ptr.null") || atom_is(head, "extern.global.get"))
    return true;
  if (atom_is(head, "call")) {
    for (size_t i = 2; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "call.trait")) {
    for (size_t i = 3; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "call.fn")) {
    for (size_t i = 1; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "cast")) {
    if (len >= 4u && !coro_walk_expr(b, e->as.list.items[3])) return false;
    return true;
  }
  if (atom_is(head, "make") || atom_is(head, "array") ||
      atom_is(head, "ffi.make")) {
    size_t start = atom_is(head, "ffi.make") ? 3u : 2u;
    for (size_t i = start; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "field")) {
    return len == 3u ? coro_walk_expr(b, e->as.list.items[2]) : true;
  }
  if (atom_is(head, "get")) {
    return len == 3u ? coro_walk_expr(b, e->as.list.items[1]) : true;
  }
  if (atom_is(head, "ptr.from_u64")) {
    return len == 3u ? coro_walk_expr(b, e->as.list.items[2]) : true;
  }
  if (atom_is(head, "call.extern")) {
    for (size_t i = 3u; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "extern.global.set")) {
    return len >= 4u ? coro_walk_expr(b, e->as.list.items[3]) : true;
  }
  if (atom_is(head, "lib.symbol")) {
    if (len == 4u) {
      if (!coro_walk_expr(b, e->as.list.items[1])) return false;
      if (!coro_walk_expr(b, e->as.list.items[3])) return false;
    }
    return true;
  }
  if (atom_is(head, "ffi.get")) {
    return len == 3u ? coro_walk_expr(b, e->as.list.items[1]) : true;
  }
  if (atom_is(head, "match")) {
    if (len >= 2u && !coro_walk_expr(b, e->as.list.items[1])) return false;
    for (size_t i = 3u; i < len; i += 2u)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  if (atom_is(head, "do")) {
    for (size_t i = 1u; i + 1u < len; ++i)
      if (!coro_walk_nested_stmt(b, e->as.list.items[i])) return false;
    if (len >= 2u && !coro_walk_expr(b, e->as.list.items[len - 1u]))
      return false;
    return true;
  }
  if (atom_is(head, "if")) {
    for (size_t i = 1u; i < len; ++i)
      if (!coro_walk_expr(b, e->as.list.items[i])) return false;
    return true;
  }
  for (size_t i = 1u; i < len; ++i)
    if (!coro_walk_expr(b, e->as.list.items[i])) return false;
  return true;
}

static coro_type coro_lookup_call_ret(coro_builder *b,
                                      const anl_sexpr *callee) {
  if (!is_atom(callee)) return CORO_TY_UNKNOWN;
  const char *name = callee->as.atom.data;
  size_t nl = callee->as.atom.len;
  coro_type t = coro_sig_lookup(b->rw->mod, name, nl);
  if (t != CORO_TY_UNKNOWN) return t;
  for (size_t i = 0; i < b->rw->import_count; ++i) {
    imp_import *im = &b->rw->imports[i];
    imp_module *target = im->target;
    if (target == NULL) continue;
    size_t idl = strlen(target->id);
    if (nl > idl + 1u && memcmp(name, target->id, idl) == 0 &&
        name[idl] == '.') {
      t = coro_sig_lookup(target, name + idl + 1u, nl - idl - 1u);
      if (t != CORO_TY_UNKNOWN) return t;
    }
    if (im->selective) {
      for (size_t j = 0; j < im->count; ++j) {
        size_t al = strlen(im->alias[j]);
        if (al != nl || memcmp(im->alias[j], name, nl) != 0) continue;
        const char *orig = im->orig[j];
        t = coro_sig_lookup(target, orig, strlen(orig));
        if (t != CORO_TY_UNKNOWN) return t;
      }
    }
  }
  return CORO_TY_UNKNOWN;
}

static coro_type coro_infer_expr_type(coro_builder *b, const anl_sexpr *e) {
  if (e == NULL) return CORO_TY_UNKNOWN;
  if (is_atom(e)) {
    if (atom_is(e, "true") || atom_is(e, "false")) return CORO_TY_BOOL;
    const coro_binding *bind = coro_env_lookup(b, e);
    if (bind != NULL) return bind->type;
    return CORO_TY_UNKNOWN;
  }
  if (e->kind == ANL_SEXPR_STRING) return CORO_TY_STRING;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0) return CORO_TY_UNKNOWN;
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (!is_atom(head)) return CORO_TY_UNKNOWN;
  if (atom_is(head, "const") && len >= 2u)
    return coro_type_from_atom(e->as.list.items[1]);
  if (atom_is(head, "string") && len == 2u) return CORO_TY_STRING;
  if (atom_is(head, "make") || atom_is(head, "array") ||
      atom_is(head, "make.struct") || atom_is(head, "make.enum") ||
      atom_is(head, "make.array") || atom_is(head, "ptr.null") ||
      atom_is(head, "ptr.from_u64") || atom_is(head, "borrow.shared") ||
      atom_is(head, "borrow.mut") || atom_is(head, "reborrow.shared") ||
      atom_is(head, "reborrow.mut"))
    return CORO_TY_UNSUPPORTED;
  if (atom_is(head, "cast") && len == 4u) {
    if (atom_is(e->as.list.items[1], "checked")) return CORO_TY_UNKNOWN;
    return coro_type_from_atom(e->as.list.items[2]);
  }
  if (atom_is(head, "call") && len >= 2u) {
    coro_type rt = coro_lookup_call_ret(b, e->as.list.items[1]);
    if (rt != CORO_TY_UNKNOWN) return rt;
  }
  if ((atom_is(head, "add") || atom_is(head, "sub") ||
       atom_is(head, "mul") || atom_is(head, "band") ||
       atom_is(head, "bor") || atom_is(head, "bxor") ||
       atom_is(head, "shl") || atom_is(head, "shr")) && len >= 3u) {
    coro_type ta = coro_infer_expr_type(b, e->as.list.items[1]);
    if (ta != CORO_TY_UNKNOWN) return ta;
    return coro_infer_expr_type(b, e->as.list.items[2]);
  }
  if (atom_is(head, "bitnot") && len >= 2u)
    return coro_infer_expr_type(b, e->as.list.items[1]);
  if ((atom_is(head, "fadd") || atom_is(head, "fsub") ||
       atom_is(head, "fmul") || atom_is(head, "fdiv")) && len >= 3u) {
    coro_type tt = coro_infer_expr_type(b, e->as.list.items[1]);
    if (tt != CORO_TY_UNKNOWN) return tt;
    return coro_infer_expr_type(b, e->as.list.items[2]);
  }
  if (atom_is(head, "float") && len >= 3u &&
      (atom_is(e->as.list.items[1], "add") ||
       atom_is(e->as.list.items[1], "sub") ||
       atom_is(e->as.list.items[1], "mul") ||
       atom_is(e->as.list.items[1], "div")))
    return coro_type_from_atom(e->as.list.items[2]);
  if (atom_is(head, "unary") && len >= 3u && is_atom(e->as.list.items[1]) &&
      atom_is(e->as.list.items[1], "fneg"))
    return coro_type_from_atom(e->as.list.items[2]);
  if (atom_is(head, "select") && len >= 3u)
    return coro_infer_expr_type(b, e->as.list.items[2]);
  if (atom_is(head, "eq") || atom_is(head, "ne") || atom_is(head, "lt") ||
      atom_is(head, "le") || atom_is(head, "gt") || atom_is(head, "ge") ||
      atom_is(head, "and") || atom_is(head, "or") || atom_is(head, "not") ||
      atom_is(head, "str.eq") || atom_is(head, "ptr.is_null"))
    return CORO_TY_BOOL;
  if (atom_is(head, "str.len")) return CORO_TY_U64;
  if (atom_is(head, "str.concat") || atom_is(head, "str.slice") ||
      atom_is(head, "str.trim") || atom_is(head, "str.replace") ||
      atom_is(head, "str.repeat") || atom_is(head, "str.join"))
    return CORO_TY_STRING;
  if (atom_is(head, "if") && len == 4u) {
    coro_type tt = coro_infer_expr_type(b, e->as.list.items[2]);
    if (tt != CORO_TY_UNKNOWN) return tt;
    return coro_infer_expr_type(b, e->as.list.items[3]);
  }
  if (atom_is(head, "match") && len >= 4u) {
    coro_type mt = coro_infer_expr_type(b, e->as.list.items[3]);
    if (mt != CORO_TY_UNKNOWN) return mt;
    for (size_t i = 5u; i < len; i += 2u) {
      mt = coro_infer_expr_type(b, e->as.list.items[i]);
      if (mt != CORO_TY_UNKNOWN) return mt;
    }
    return mt;
  }
  if (atom_is(head, "do") && len >= 2u)
    return coro_infer_expr_type(b, e->as.list.items[len - 1u]);
  return CORO_TY_UNKNOWN;
}

static coro_mtype *coro_infer_mtype(coro_builder *b, const anl_sexpr *e) {
  if (e == NULL) return coro_mtype_new(b, CORO_MT_UNKNOWN);
  if (is_atom(e)) {
    if (atom_is(e, "true") || atom_is(e, "false"))
      return coro_mtype_scalar(b, CORO_TY_BOOL);
    const coro_binding *bind = coro_env_lookup(b, e);
    if (bind != NULL) return coro_mtype_scalar(b, bind->type);
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (e->kind == ANL_SEXPR_STRING) return coro_mtype_string(b);
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u)
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (!is_atom(head)) return coro_mtype_new(b, CORO_MT_UNKNOWN);
  if (atom_is(head, "const") && len >= 2u)
    return coro_resolve_type_expr(b, b->rw, b->rw->mod, e->as.list.items[1],
                                  NULL, NULL, 0u, 0u);
  if (atom_is(head, "string") && len == 2u) return coro_mtype_string(b);
  if (atom_is(head, "result.ok") && len == 2u) {
    coro_mtype *inner = coro_infer_mtype(b, e->as.list.items[1]);
    if (inner == NULL) return NULL;
    return coro_mtype_result(b, inner);
  }
  if (atom_is(head, "result.err") && len == 2u) {
    const anl_sexpr *ty = e->as.list.items[1];
    if (is_list(ty) && ty->as.list.len == 2u &&
        atom_is(ty->as.list.items[0], "result")) {
      coro_mtype *rt = coro_resolve_type_expr(
          b, b->rw, b->rw->mod, ty, NULL, NULL, 0u, 0u);
      if (rt != NULL && rt->kind == CORO_MT_RESULT) return rt;
    }
    return coro_mtype_new(b, CORO_MT_UNSUPPORTED);
  }
  if (atom_is(head, "try") && len == 2u) {
    coro_mtype *rt = coro_infer_mtype(b, e->as.list.items[1]);
    if (rt == NULL) return NULL;
    if (rt->kind == CORO_MT_RESULT && rt->inner != NULL)
      return rt->inner;
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (atom_is(head, "make") && len >= 2u)
    return coro_resolve_type_expr(b, b->rw, b->rw->mod, e->as.list.items[1],
                                  NULL, NULL, 0u, 0u);
  if (atom_is(head, "cast") && len == 4u) {
    if (atom_is(e->as.list.items[1], "checked")) {
      coro_mtype *to = coro_resolve_type_expr(
          b, b->rw, b->rw->mod, e->as.list.items[2], NULL, NULL, 0u, 0u);
      if (to == NULL) return NULL;
      return coro_mtype_result(b, to);
    }
    return coro_resolve_type_expr(b, b->rw, b->rw->mod, e->as.list.items[2],
                                  NULL, NULL, 0u, 0u);
  }
  if ((atom_is(head, "add.checked") || atom_is(head, "sub.checked") ||
       atom_is(head, "mul.checked") || atom_is(head, "div.checked") ||
       atom_is(head, "rem.checked") || atom_is(head, "div") ||
       atom_is(head, "rem")) && len == 3u) {
    coro_mtype *op = coro_infer_mtype(b, e->as.list.items[1]);
    if (op == NULL) return NULL;
    if (op->kind == CORO_MT_UNKNOWN) {
      op = coro_infer_mtype(b, e->as.list.items[2]);
      if (op == NULL) return NULL;
    }
    if (op->kind == CORO_MT_SCALAR) return coro_mtype_result(b, op);
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (atom_is(head, "call") && len >= 2u) {
    const anl_sexpr *callee = e->as.list.items[1];
    imp_module *owner = NULL;
    const imp_fn_sig *sig = coro_find_sig(b, callee, &owner);
    if (sig != NULL) {
      const anl_sexpr *tparams_form = sig->type_params_form;
      const anl_sexpr *tparams_inner =
          coro_form_type_params_inner(tparams_form);
      coro_mtype **targs = NULL;
      size_t targ_count = 0u;
      if (is_list(callee) && form_is(callee, "inst") &&
          callee->as.list.len > 2u) {
        targ_count = callee->as.list.len - 2u;
        targs = (coro_mtype **)anl_arena_alloc(
            b->rw->ctx->arena, targ_count * sizeof(coro_mtype *),
            _Alignof(coro_mtype *));
        if (targs == NULL) { b->rw->ctx->oom = true; return NULL; }
        for (size_t i = 0; i < targ_count; ++i) {
          targs[i] = coro_resolve_type_expr(
              b, b->rw, b->rw->mod, callee->as.list.items[2u + i], NULL, NULL,
              0u, 0u);
          if (targs[i] == NULL) return NULL;
        }
      }
      if (sig->ret_expr != NULL) {
        imp_rew *owner_rw = (owner == b->rw->mod) ? b->rw : NULL;
        coro_mtype *rt = coro_resolve_type_expr(
            b, owner_rw, owner, sig->ret_expr, tparams_inner, targs,
            targ_count, 0u);
        if (rt == NULL) return NULL;
        if (rt->kind != CORO_MT_UNKNOWN && rt->kind != CORO_MT_UNSUPPORTED)
          return rt;
      }
      if (sig->ret != CORO_TY_UNKNOWN && sig->ret != CORO_TY_UNSUPPORTED) {
        if (sig->ret == CORO_TY_STRING) return coro_mtype_string(b);
        return coro_mtype_scalar(b, sig->ret);
      }
    }
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (atom_is(head, "if") && len == 4u) {
    coro_mtype *t = coro_infer_mtype(b, e->as.list.items[2]);
    if (t == NULL) return NULL;
    if (t->kind == CORO_MT_UNKNOWN)
      return coro_infer_mtype(b, e->as.list.items[3]);
    return t;
  }
  if (atom_is(head, "match") && len >= 4u) {
    for (size_t i = 3u; i < len; i += 2u) {
      coro_mtype *t = coro_infer_mtype(b, e->as.list.items[i]);
      if (t == NULL) return NULL;
      if (t->kind != CORO_MT_UNKNOWN && t->kind != CORO_MT_UNSUPPORTED)
        return t;
    }
    return coro_mtype_new(b, CORO_MT_UNKNOWN);
  }
  if (atom_is(head, "do") && len >= 2u)
    return coro_infer_mtype(b, e->as.list.items[len - 1u]);
  if (atom_is(head, "unsafe") && len == 2u)
    return coro_infer_mtype(b, e->as.list.items[1]);
  if (atom_is(head, "select") && len >= 3u)
    return coro_infer_mtype(b, e->as.list.items[2]);
  coro_type st = coro_infer_expr_type(b, e);
  if (st == CORO_TY_STRING) return coro_mtype_string(b);
  if (st == CORO_TY_UNSUPPORTED) return coro_mtype_new(b, CORO_MT_UNSUPPORTED);
  if (st != CORO_TY_UNKNOWN) return coro_mtype_scalar(b, st);
  return coro_mtype_new(b, CORO_MT_UNKNOWN);
}

static coro_type coro_infer_expr_type_full(coro_builder *b,
                                          const anl_sexpr *e) {
  coro_type t = coro_infer_expr_type(b, e);
  if (t != CORO_TY_UNKNOWN) return t;
  coro_mtype *mt = coro_infer_mtype(b, e);
  if (mt == NULL) return CORO_TY_UNKNOWN;
  if (mt->kind == CORO_MT_SCALAR) return mt->scalar;
  if (mt->kind == CORO_MT_STRING) return CORO_TY_STRING;
  if (mt->kind == CORO_MT_RESULT || mt->kind == CORO_MT_STRUCT ||
      mt->kind == CORO_MT_ENUM || mt->kind == CORO_MT_UNSUPPORTED)
    return CORO_TY_UNSUPPORTED;
  return CORO_TY_UNKNOWN;
}

static bool coro_compile_block(coro_builder *b,
                               const anl_sexpr *const *items, size_t lo,
                               size_t hi, size_t succ, size_t brk, size_t cont,
                               size_t *out_entry);

static bool coro_compile_stmt(coro_builder *b, const anl_sexpr *st,
                              const coro_binding *decl_binding, size_t succ,
                              size_t brk, size_t cont, size_t *out_entry);

typedef struct coro_try_hoist {
  const coro_binding *binding;
  const anl_sexpr *expr;
  const anl_sexpr *at;
} coro_try_hoist;

typedef struct coro_hoist_list {
  coro_try_hoist *items;
  size_t count;
  size_t cap;
} coro_hoist_list;

static anl_sexpr *coro_ast_atom(imp_ctx *ctx, const char *data, size_t len,
                                anl_span span) {
  anl_sexpr *a = (anl_sexpr *)anl_arena_alloc(
      ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (a == NULL) { ctx->oom = true; return NULL; }
  memset(a, 0, sizeof(*a));
  a->kind = ANL_SEXPR_ATOM;
  a->span = span;
  char *copy = anl_arena_strndup(ctx->arena, data, len);
  if (copy == NULL) { ctx->oom = true; return NULL; }
  a->as.atom.data = copy;
  a->as.atom.len = len;
  return a;
}

static anl_sexpr *coro_ast_list(imp_ctx *ctx, anl_sexpr *const *items,
                                size_t len, anl_span span) {
  anl_sexpr *l = (anl_sexpr *)anl_arena_alloc(
      ctx->arena, sizeof(anl_sexpr), _Alignof(anl_sexpr));
  if (l == NULL) { ctx->oom = true; return NULL; }
  memset(l, 0, sizeof(*l));
  l->kind = ANL_SEXPR_LIST;
  l->span = span;
  anl_sexpr **copy = (anl_sexpr **)anl_arena_alloc(
      ctx->arena, len * sizeof(*copy), _Alignof(anl_sexpr *));
  if (copy == NULL) { ctx->oom = true; return NULL; }
  if (len > 0u) memcpy(copy, items, len * sizeof(*copy));
  l->as.list.items = copy;
  l->as.list.len = len;
  return l;
}

static bool coro_hoist_push(imp_ctx *ctx, coro_hoist_list *hs,
                            const coro_binding *binding,
                            const anl_sexpr *expr, const anl_sexpr *at) {
  if (hs->count == hs->cap) {
    size_t nc = hs->cap ? hs->cap * 2u : 4u;
    coro_try_hoist *next = (coro_try_hoist *)realloc(
        hs->items, nc * sizeof(*next));
    if (next == NULL) { ctx->oom = true; return false; }
    hs->items = next;
    hs->cap = nc;
  }
  hs->items[hs->count].binding = binding;
  hs->items[hs->count].expr = expr;
  hs->items[hs->count].at = at;
  hs->count += 1u;
  return true;
}

static bool coro_try_operand_type(coro_builder *b, const anl_sexpr *inner,
                                  coro_type *out_type) {
  imp_ctx *ctx = b->rw->ctx;
  coro_mtype *rt = coro_infer_mtype(b, inner);
  if (rt == NULL) return false;
  bool string_payload = rt->kind == CORO_MT_RESULT &&
                        coro_mtype_is_string_type(rt->inner) &&
                        b->string_mode;
  if (string_payload) {
    if (out_type != NULL) *out_type = CORO_TY_STRING;
    return true;
  }
  if (rt->kind != CORO_MT_RESULT || rt->inner == NULL ||
      rt->inner->kind != CORO_MT_SCALAR ||
      !coro_type_is_scalar(rt->inner->scalar)) {
    return coro_fail_type_mismatch(ctx, inner,
                                   "try requires a (result T) value");
  }
  if (out_type != NULL) *out_type = rt->inner->scalar;
  return true;
}

static bool coro_rewrite_expr(coro_builder *b, const anl_sexpr *e,
                              bool in_try, const anl_sexpr **out,
                              coro_hoist_list *hs) {
  imp_ctx *ctx = b->rw->ctx;
  if (e == NULL || is_atom(e) || e->kind == ANL_SEXPR_STRING ||
      e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) {
    *out = e;
    return true;
  }
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (is_atom(head)) {
    if (atom_is(head, "await")) {
      return coro_fail_unsupported(
          ctx, e, in_try ? "result propagation across await is not supported"
                         : "await is not supported inside coro");
    }
    if (atom_is(head, "yield")) {
      return coro_fail_unsupported(
          ctx, e, in_try ? "result propagation across yield is not supported"
                         : "yield is not supported as an expression inside coro");
    }
    if (atom_is(head, "coro")) {
      return coro_fail_unsupported(
          ctx, e, "unsupported nested coro declaration inside coro");
    }
    if (atom_is(head, "try")) {
      if (len != 2u)
        return coro_fail_type(ctx, e, "try requires one expression");
      if (!b->result_mode)
        return coro_fail_type_mismatch(
            ctx, e, "try requires a coroutine returning (result T)");
      const anl_sexpr *rinner = NULL;
      if (!coro_rewrite_expr(b, e->as.list.items[1], true, &rinner, hs))
        return false;
      coro_type inner_ty = CORO_TY_UNKNOWN;
      if (!coro_try_operand_type(b, rinner, &inner_ty)) return false;
      coro_binding *bind = coro_new_local(b, NULL, inner_ty, e);
      if (bind == NULL) return false;
      const anl_sexpr *syn = coro_ast_atom(ctx, bind->gen_name,
                                           bind->gen_len, e->span);
      if (syn == NULL) return false;
      if (!coro_env_push(b, syn, bind)) return false;
      if (!coro_hoist_push(ctx, hs, bind, rinner, e)) return false;
      *out = syn;
      return true;
    }
  }
  size_t start = is_atom(head) ? 1u : 0u;
  bool changed = false;
  anl_sexpr **new_items = (anl_sexpr **)malloc(len * sizeof(*new_items));
  if (new_items == NULL) { ctx->oom = true; return false; }
  for (size_t i = 0; i < len; ++i) new_items[i] = (anl_sexpr *)e->as.list.items[i];
  for (size_t i = start; i < len; ++i) {
    const anl_sexpr *child = e->as.list.items[i];
    const anl_sexpr *nchild = NULL;
    if (!coro_rewrite_expr(b, child, in_try, &nchild, hs)) {
      free(new_items);
      return false;
    }
    if (nchild != child) {
      new_items[i] = (anl_sexpr *)nchild;
      changed = true;
    }
  }
  if (!changed) {
    free(new_items);
    *out = e;
    return true;
  }
  anl_sexpr *nl = coro_ast_list(ctx, new_items, len, e->span);
  free(new_items);
  if (nl == NULL) return false;
  *out = nl;
  return true;
}

static bool coro_replace_stmt_item(imp_ctx *ctx, const anl_sexpr *st,
                                   size_t idx, const anl_sexpr *replacement,
                                   const anl_sexpr **out) {
  if (replacement == st->as.list.items[idx]) {
    *out = st;
    return true;
  }
  const size_t len = st->as.list.len;
  anl_sexpr **items = (anl_sexpr **)malloc(len * sizeof(*items));
  if (items == NULL) { ctx->oom = true; return false; }
  for (size_t i = 0; i < len; ++i)
    items[i] = (anl_sexpr *)st->as.list.items[i];
  items[idx] = (anl_sexpr *)replacement;
  anl_sexpr *nl = coro_ast_list(ctx, items, len, st->span);
  free(items);
  if (nl == NULL) return false;
  *out = nl;
  return true;
}

static bool coro_rewrite_stmt(coro_builder *b, const anl_sexpr *st,
                              const anl_sexpr **out, coro_hoist_list *hs) {
  imp_ctx *ctx = b->rw->ctx;
  if (!is_list(st) || st->as.list.len == 0u) { *out = st; return true; }
  const anl_sexpr *head = st->as.list.items[0];
  if (!is_atom(head)) { *out = st; return true; }
  const size_t len = st->as.list.len;
  if (atom_is(head, "await")) {
    return coro_fail_unsupported(ctx, st,
                                 "await is not supported inside coro");
  }
  if (atom_is(head, "coro")) {
    return coro_fail_unsupported(
        ctx, st, "unsupported nested coro declaration inside coro");
  }
  if (atom_is(head, "try")) {
    return coro_fail_type(
        ctx, st, "try requires (try EXPR) in an expression position");
  }
  if (atom_is(head, "let") || atom_is(head, "set")) {
    if (len != 3u) { *out = st; return true; }
    const anl_sexpr *r = NULL;
    if (!coro_rewrite_expr(b, st->as.list.items[2], false, &r, hs))
      return false;
    return coro_replace_stmt_item(ctx, st, 2u, r, out);
  }
  if (atom_is(head, "yield") || atom_is(head, "return")) {
    if (len != 2u) { *out = st; return true; }
    const anl_sexpr *r = NULL;
    if (!coro_rewrite_expr(b, st->as.list.items[1], false, &r, hs))
      return false;
    return coro_replace_stmt_item(ctx, st, 1u, r, out);
  }
  if (atom_is(head, "if") || atom_is(head, "while")) {
    if (len < 2u) { *out = st; return true; }
    const anl_sexpr *r = NULL;
    if (!coro_rewrite_expr(b, st->as.list.items[1], false, &r, hs))
      return false;
    return coro_replace_stmt_item(ctx, st, 1u, r, out);
  }
  if (atom_is(head, "for")) {
    if (len != 5u) { *out = st; return true; }
    const anl_sexpr *rs = NULL;
    const anl_sexpr *re = NULL;
    if (!coro_rewrite_expr(b, st->as.list.items[2], false, &rs, hs))
      return false;
    if (!coro_rewrite_expr(b, st->as.list.items[3], false, &re, hs))
      return false;
    const anl_sexpr *cur = st;
    if (!coro_replace_stmt_item(ctx, cur, 2u, rs, &cur)) return false;
    if (!coro_replace_stmt_item(ctx, cur, 3u, re, &cur)) return false;
    *out = cur;
    return true;
  }
  if (atom_is(head, "match")) {
    if (len < 2u) { *out = st; return true; }
    const anl_sexpr *r = NULL;
    if (!coro_rewrite_expr(b, st->as.list.items[1], false, &r, hs))
      return false;
    return coro_replace_stmt_item(ctx, st, 1u, r, out);
  }
  if (atom_is(head, "call") || atom_is(head, "call.trait") ||
      atom_is(head, "call.fn") || atom_is(head, "print") ||
      atom_is(head, "println") || atom_is(head, "eprint") ||
      atom_is(head, "eprintln")) {
    return coro_rewrite_expr(b, st, false, out, hs);
  }
  *out = st;
  return true;
}

static bool coro_validate_try_expr(coro_builder *b, const anl_sexpr *e,
                                   bool in_try) {
  imp_ctx *ctx = b->rw->ctx;
  if (e == NULL || is_atom(e) || e->kind != ANL_SEXPR_LIST ||
      e->as.list.len == 0u)
    return true;
  const anl_sexpr *head = e->as.list.items[0];
  if (is_atom(head)) {
    if (atom_is(head, "await"))
      return coro_fail_unsupported(
          ctx, e, in_try ? "result propagation across await is not supported"
                         : "await is not supported inside coro");
    if (atom_is(head, "yield"))
      return coro_fail_unsupported(
          ctx, e, in_try ? "result propagation across yield is not supported"
                         : "yield is not supported as an expression inside coro");
    if (atom_is(head, "coro"))
      return coro_fail_unsupported(
          ctx, e, "unsupported nested coro declaration inside coro");
    if (atom_is(head, "result.ok")) {
      if (e->as.list.len != 2u)
        return coro_fail_type(ctx, e, "result.ok takes one expression");
      return coro_validate_try_expr(b, e->as.list.items[1], in_try);
    }
    if (atom_is(head, "result.err")) {
      if (e->as.list.len != 2u)
        return coro_fail_type(ctx, e, "result.err takes one type");
      const anl_sexpr *ty = e->as.list.items[1];
      if (!is_list(ty) || ty->as.list.len != 2u ||
          !atom_is(ty->as.list.items[0], "result"))
        return coro_fail_type_mismatch(ctx, ty,
                                       "result.err requires a (result T) type");
      return true;
    }
    if (atom_is(head, "try")) {
      if (e->as.list.len != 2u)
        return coro_fail_type(ctx, e, "try requires one expression");
      const anl_sexpr *inner = e->as.list.items[1];
      if (!coro_validate_try_expr(b, inner, true)) return false;
      if (!b->result_mode)
        return coro_fail_type_mismatch(
            ctx, e, "try requires a coroutine returning (result T)");
      return coro_try_operand_type(b, inner, NULL);
    }
  }
  size_t start = is_atom(head) ? 1u : 0u;
  for (size_t i = start; i < e->as.list.len; ++i) {
    if (!coro_validate_try_expr(b, e->as.list.items[i], in_try))
      return false;
  }
  return true;
}

static bool coro_validate_try_stmt(coro_builder *b, const anl_sexpr *st) {
  imp_ctx *ctx = b->rw->ctx;
  if (!is_list(st) || st->as.list.len == 0u) return true;
  const anl_sexpr *head = st->as.list.items[0];
  if (!is_atom(head)) return coro_validate_try_expr(b, st, false);
  const size_t len = st->as.list.len;
  if (atom_is(head, "await"))
    return coro_fail_unsupported(ctx, st,
                                 "await is not supported inside coro");
  if (atom_is(head, "coro"))
    return coro_fail_unsupported(
        ctx, st, "unsupported nested coro declaration inside coro");
  if (atom_is(head, "try"))
    return coro_fail_type(
        ctx, st, "try requires (try EXPR) in an expression position");
  if (atom_is(head, "let") || atom_is(head, "set")) {
    return len == 3u ? coro_validate_try_expr(b, st->as.list.items[2], false)
                     : true;
  }
  if (atom_is(head, "yield") || atom_is(head, "return")) {
    return len == 2u ? coro_validate_try_expr(b, st->as.list.items[1], false)
                     : true;
  }
  if (atom_is(head, "if") || atom_is(head, "while")) {
    return len >= 2u ? coro_validate_try_expr(b, st->as.list.items[1], false)
                     : true;
  }
  if (atom_is(head, "for")) {
    if (len != 5u) return true;
    return coro_validate_try_expr(b, st->as.list.items[2], false) &&
           coro_validate_try_expr(b, st->as.list.items[3], false);
  }
  if (atom_is(head, "match")) {
    return len >= 2u ? coro_validate_try_expr(b, st->as.list.items[1], false)
                     : true;
  }
  if (atom_is(head, "call") || atom_is(head, "call.trait") ||
      atom_is(head, "call.fn") || atom_is(head, "print") ||
      atom_is(head, "println") || atom_is(head, "eprint") ||
      atom_is(head, "eprintln")) {
    return coro_validate_try_expr(b, st, false);
  }
  return true;
}

static bool coro_compile_stmt_hoisted(coro_builder *b, const anl_sexpr *st,
                                      const coro_binding *decl_binding,
                                      size_t succ, size_t brk, size_t cont,
                                      size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  const size_t saved_env = b->env_count;
  coro_hoist_list hs;
  memset(&hs, 0, sizeof(hs));
  const anl_sexpr *rewritten = st;
  if (!coro_rewrite_stmt(b, st, &rewritten, &hs)) {
    free(hs.items);
    b->env_count = saved_env;
    return false;
  }
  size_t cur = succ;
  if (!coro_compile_stmt(b, rewritten, decl_binding, cur, brk, cont, &cur)) {
    free(hs.items);
    b->env_count = saved_env;
    return false;
  }
  for (size_t i = hs.count; i > 0; --i) {
    const coro_try_hoist *h = &hs.items[i - 1u];
    if (!coro_walk_expr(b, h->expr)) {
      free(hs.items);
      b->env_count = saved_env;
      return false;
    }
    int id = coro_add_state(b, CORO_SK_TRY);
    if (id < 0) {
      coro_fail_unsupported(ctx, h->at, "too many coro states");
      free(hs.items);
      b->env_count = saved_env;
      return false;
    }
    b->states[id].var = h->binding;
    b->states[id].expr = h->expr;
    b->states[id].next = cur;
    cur = (size_t)id;
  }
  free(hs.items);
  b->env_count = saved_env;
  *out_entry = cur;
  return true;
}

typedef struct coro_block_decl {
  size_t index;
  const coro_binding *binding;
} coro_block_decl;

static bool coro_compile_block(coro_builder *b,
                               const anl_sexpr *const *items, size_t lo,
                               size_t hi, size_t succ, size_t brk, size_t cont,
                               size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  size_t base_env = b->env_count;
  size_t cap = hi > lo ? hi - lo : 0u;
  coro_block_decl *decls = NULL;
  size_t decl_count = 0;
  bool ok = false;
  if (cap > 0u) {
    decls = (coro_block_decl *)calloc(cap, sizeof(coro_block_decl));
    if (decls == NULL) { ctx->oom = true; goto done; }
  }
  for (size_t i = lo; i < hi; ++i) {
    const anl_sexpr *st = items[i];
    if (!coro_validate_try_stmt(b, st)) goto done;
    if (form_is(st, "let") && st->as.list.len == 3u &&
        is_atom(st->as.list.items[1])) {
      const anl_sexpr *name = st->as.list.items[1];
      const anl_sexpr *rhs = st->as.list.items[2];
      coro_type ty = coro_infer_expr_type_full(b, rhs);
      if (ty == CORO_TY_UNKNOWN) ty = CORO_TY_I64;
      if (!coro_type_is_scalar(ty) &&
          !(ty == CORO_TY_STRING && b->string_mode)) {
        coro_fail_scalar_type(ctx, rhs, "local");
        goto done;
      }
      coro_binding *bind = coro_new_local(b, name, ty, st);
      if (bind == NULL) goto done;
      if (!coro_env_push(b, name, bind)) goto done;
      decls[decl_count].index = i;
      decls[decl_count].binding = bind;
      decl_count += 1u;
    }
  }
  b->env_count = base_env;
  size_t cur = succ;
  for (size_t i = hi; i > lo; --i) {
    size_t idx = i - 1u;
    b->env_count = base_env;
    const coro_binding *decl_binding = NULL;
    for (size_t d = 0; d < decl_count; ++d) {
      if (decls[d].index < idx) {
        if (!coro_env_push(b, decls[d].binding->source, decls[d].binding))
          goto done;
      } else if (decls[d].index == idx) {
        decl_binding = decls[d].binding;
      }
    }
    size_t entry = cur;
    if (!coro_compile_stmt_hoisted(b, items[idx], decl_binding, cur, brk,
                                   cont, &entry))
      goto done;
    cur = entry;
  }
  *out_entry = cur;
  ok = true;
done:
  b->env_count = base_env;
  free(decls);
  return ok;
}

static bool coro_compile_match_body(coro_builder *b, const anl_sexpr *body,
                                    size_t succ, size_t brk, size_t cont,
                                    size_t *out_entry) {
  if (form_is(body, "do")) {
    return coro_compile_block(
        b, (const anl_sexpr *const *)body->as.list.items, 1u,
        body->as.list.len, succ, brk, cont, out_entry);
  }
  const anl_sexpr *one = body;
  return coro_compile_block(b, &one, 0u, 1u, succ, brk, cont, out_entry);
}

#define CORO_MATCH_AGG_PATTERN_MSG \
  "coro match currently supports wildcard, binding, bool, integer, result, enum, and struct patterns"

static bool coro_emit_store_slot(coro_builder *b, anl_buf *out,
                                 const coro_binding *bind);

typedef enum coro_apat_kind {
  CORO_APAT_WILD,
  CORO_APAT_BIND,
  CORO_APAT_BOOL,
  CORO_APAT_INT,
  CORO_APAT_STRING,
  CORO_APAT_ENUM,
  CORO_APAT_RESULT_OK,
  CORO_APAT_RESULT_ERR,
  CORO_APAT_STRUCT
} coro_apat_kind;

typedef struct coro_apat {
  coro_apat_kind kind;
  const anl_sexpr *at;
  const anl_sexpr *lit;
  const anl_sexpr *bind_name;
  const anl_sexpr *variant_name;
  size_t variant_idx;
  bool irrefutable;
  coro_binding *binding;
  char *pat_var;
  size_t pat_var_len;
  struct coro_apat **subs;
  const anl_sexpr **field_names;
  size_t sub_count;
} coro_apat;

typedef struct coro_match_plan_branch {
  coro_apat *pattern;
  const anl_sexpr *body;
  size_t entry;
} coro_match_plan_branch;

struct coro_match_plan {
  const anl_sexpr *stmt;
  const anl_sexpr *scrut;
  coro_match_plan_branch *branches;
  size_t branch_count;
};

static bool coro_decl_find_field(const anl_sexpr *decl, const anl_sexpr *name,
                                 const anl_sexpr **out_type) {
  if (!is_list(decl) || !is_atom(name)) return false;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *f = decl->as.list.items[i];
    if (form_is(f, "field") && f->as.list.len == 3u &&
        is_atom(f->as.list.items[1]) &&
        coro_atom_same(f->as.list.items[1], name)) {
      *out_type = f->as.list.items[2];
      return true;
    }
  }
  return false;
}

static bool coro_decl_field_at(const anl_sexpr *decl, size_t want,
                               const anl_sexpr **out_name,
                               const anl_sexpr **out_type) {
  if (!is_list(decl)) return false;
  size_t index = 0u;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *f = decl->as.list.items[i];
    if (!form_is(f, "field") || f->as.list.len != 3u ||
        !is_atom(f->as.list.items[1]))
      continue;
    if (index == want) {
      *out_name = f->as.list.items[1];
      *out_type = f->as.list.items[2];
      return true;
    }
    index += 1u;
  }
  return false;
}

static size_t coro_decl_field_count(const anl_sexpr *decl) {
  if (!is_list(decl)) return 0u;
  size_t count = 0u;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *f = decl->as.list.items[i];
    if (form_is(f, "field") && f->as.list.len == 3u &&
        is_atom(f->as.list.items[1]))
      count += 1u;
  }
  return count;
}

static bool coro_enum_find_variant(const anl_sexpr *decl,
                                   const anl_sexpr *name,
                                   const anl_sexpr **out_variant,
                                   size_t *out_idx) {
  if (!is_list(decl) || !is_atom(name)) return false;
  size_t idx = 0u;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (!form_is(v, "variant") || v->as.list.len < 2u ||
        !is_atom(v->as.list.items[1]))
      continue;
    if (coro_atom_same(v->as.list.items[1], name)) {
      *out_variant = v;
      if (out_idx != NULL) *out_idx = idx;
      return true;
    }
    idx += 1u;
  }
  return false;
}

static size_t coro_enum_variant_count(const anl_sexpr *decl) {
  size_t count = 0u;
  if (!is_list(decl)) return 0u;
  for (size_t i = 3u; i < decl->as.list.len; ++i) {
    const anl_sexpr *v = decl->as.list.items[i];
    if (form_is(v, "variant") && v->as.list.len >= 2u &&
        is_atom(v->as.list.items[1]))
      count += 1u;
  }
  return count;
}

static coro_apat *coro_apat_new(coro_builder *b, const anl_sexpr *at,
                                coro_apat_kind kind) {
  imp_ctx *ctx = b->rw->ctx;
  coro_apat *p = (coro_apat *)anl_arena_alloc(
      ctx->arena, sizeof(coro_apat), _Alignof(coro_apat));
  if (p == NULL) { ctx->oom = true; return NULL; }
  memset(p, 0, sizeof(*p));
  p->kind = kind;
  p->at = at;
  return p;
}

static bool coro_mtype_is_bool(const coro_mtype *mt) {
  return mt != NULL && mt->kind == CORO_MT_SCALAR &&
         mt->scalar == CORO_TY_BOOL;
}

static bool coro_mtype_is_int(const coro_mtype *mt) {
  return mt != NULL && mt->kind == CORO_MT_SCALAR &&
         coro_type_is_int(mt->scalar);
}

static bool coro_type_expr_matches_decl(coro_builder *b,
                                        const coro_mtype *mt,
                                        const anl_sexpr *te) {
  if (mt == NULL || mt->decl == NULL || te == NULL) return false;
  const anl_sexpr *name = te;
  if (is_list(te)) {
    if (te->as.list.len < 1u || !is_atom(te->as.list.items[0])) return false;
    name = te->as.list.items[0];
  }
  if (!is_atom(name)) return false;
  const anl_sexpr *decl = NULL;
  imp_module *owner = NULL;
  if (!coro_lookup_type_decl(b->rw, b->rw->mod, name, &decl, &owner))
    return false;
  return decl == mt->decl && owner == mt->decl_mod;
}

static coro_apat *coro_build_apat(coro_builder *b, const anl_sexpr *node,
                                  const coro_mtype *mt, size_t depth) {
  imp_ctx *ctx = b->rw->ctx;
  if (depth > 32u) {
    coro_fail_anl(ctx, node, "match pattern is too deeply nested");
    return NULL;
  }
  if (node == NULL) {
    coro_fail_anl(ctx, node, "invalid match pattern");
    return NULL;
  }
  if (is_atom(node)) {
    if (atom_is(node, "_")) {
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_WILD);
      if (p != NULL) p->irrefutable = true;
      return p;
    }
    if (atom_is(node, "true") || atom_is(node, "false")) {
      if (!coro_mtype_is_bool(mt)) {
        coro_fail_type_mismatch(ctx, node,
                                "bool pattern requires a bool scrutinee");
        return NULL;
      }
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_BOOL);
      if (p != NULL) p->lit = node;
      return p;
    }
    if (coro_atom_int_candidate(node)) {
      if (!coro_mtype_is_int(mt)) {
        coro_fail_type_mismatch(
            ctx, node, "integer pattern requires an integer scrutinee");
        return NULL;
      }
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_INT);
      if (p != NULL) p->lit = node;
      return p;
    }
    if (coro_is_ident_atom(node)) {
      if (mt == NULL || mt->kind != CORO_MT_SCALAR) {
        coro_fail_scalar_type(ctx, node, "match binding");
        return NULL;
      }
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_BIND);
      if (p == NULL) return NULL;
      coro_binding *bind = coro_new_local(b, node, mt->scalar, node);
      if (bind == NULL) return NULL;
      char namebuf[64];
      int n = snprintf(namebuf, sizeof namebuf, "%sp%zu", b->coro_pfx,
                       bind->slot);
      if (n <= 0 || (size_t)n >= sizeof namebuf) {
        ctx->oom = true;
        return NULL;
      }
      p->pat_var = (char *)anl_arena_alloc(ctx->arena, (size_t)n + 1u, 1u);
      if (p->pat_var == NULL) { ctx->oom = true; return NULL; }
      memcpy(p->pat_var, namebuf, (size_t)n);
      p->pat_var[n] = '\0';
      p->pat_var_len = (size_t)n;
      p->binding = bind;
      p->bind_name = node;
      p->irrefutable = true;
      return p;
    }
    coro_fail_anl(ctx, node, "invalid match pattern");
    return NULL;
  }
  if (node->kind == ANL_SEXPR_STRING) {
    if (mt == NULL || mt->kind != CORO_MT_STRING) {
      coro_fail_type_mismatch(
          ctx, node, "string pattern requires a string scrutinee");
      return NULL;
    }
    coro_apat *p = coro_apat_new(b, node, CORO_APAT_STRING);
    if (p != NULL) p->lit = node;
    return p;
  }
  if (!is_list(node) || node->as.list.len == 0u ||
      !is_atom(node->as.list.items[0])) {
    coro_fail_anl(ctx, node, "invalid match pattern");
    return NULL;
  }
  const anl_sexpr **items = (const anl_sexpr **)node->as.list.items;
  const size_t nlen = node->as.list.len;
  const anl_sexpr *head = items[0];

  if (atom_is(head, "const")) {
    if (nlen != 3u || !is_atom(items[1])) {
      coro_fail_anl(ctx, node, "const pattern must be (const TYPE LITERAL)");
      return NULL;
    }
    if (!(coro_mtype_is_bool(mt) || coro_mtype_is_int(mt))) {
      coro_fail_type_mismatch(
          ctx, node, "const pattern requires a bool or integer scrutinee");
      return NULL;
    }
    coro_type pt = coro_type_from_atom(items[1]);
    if (pt != CORO_TY_UNKNOWN && pt != CORO_TY_UNSUPPORTED &&
        (mt == NULL || mt->kind != CORO_MT_SCALAR || pt != mt->scalar)) {
      coro_fail_type_mismatch(
          ctx, items[1],
          "const pattern type does not match scrutinee type");
      return NULL;
    }
    if (coro_mtype_is_bool(mt)) {
      if (!atom_is(items[2], "true") && !atom_is(items[2], "false")) {
        coro_fail_anl(ctx, items[2],
                      "boolean pattern must be true or false");
        return NULL;
      }
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_BOOL);
      if (p != NULL) p->lit = items[2];
      return p;
    }
    if (!coro_atom_int_candidate(items[2])) {
      coro_fail_anl(ctx, items[2],
                    "invalid integer literal in match pattern");
      return NULL;
    }
    coro_apat *p = coro_apat_new(b, node, CORO_APAT_INT);
    if (p != NULL) p->lit = items[2];
    return p;
  }
  if (atom_is(head, "string")) {
    if (mt == NULL || mt->kind != CORO_MT_STRING) {
      coro_fail_type_mismatch(
          ctx, node, "string pattern requires a string scrutinee");
      return NULL;
    }
    if (nlen != 2u || items[1]->kind != ANL_SEXPR_STRING) {
      coro_fail_anl(ctx, node, "string pattern must be (string \"...\")");
      return NULL;
    }
    coro_apat *p = coro_apat_new(b, node, CORO_APAT_STRING);
    if (p != NULL) p->lit = items[1];
    return p;
  }
  if (mt != NULL && mt->kind == CORO_MT_RESULT) {
    if (atom_is(head, "ok")) {
      if (nlen != 2u) {
        coro_fail_anl(ctx, node,
                      "result ok pattern takes one subpattern");
        return NULL;
      }
      coro_apat *sub =
          coro_build_apat(b, items[1], mt->inner, depth + 1u);
      if (sub == NULL) return NULL;
      if (sub->kind != CORO_APAT_WILD && sub->kind != CORO_APAT_BIND) {
        coro_fail_anl(ctx, items[1],
                      "result ok pattern must be a binding or _");
        return NULL;
      }
      coro_apat *p = coro_apat_new(b, node, CORO_APAT_RESULT_OK);
      if (p == NULL) return NULL;
      p->subs = (coro_apat **)anl_arena_alloc(
          ctx->arena, sizeof(coro_apat *), _Alignof(coro_apat *));
      if (p->subs == NULL) { ctx->oom = true; return NULL; }
      p->subs[0] = sub;
      p->sub_count = 1u;
      return p;
    }
    if (atom_is(head, "err")) {
      if (nlen != 1u && !(nlen == 2u && atom_is(items[1], "_"))) {
        coro_fail_anl(ctx, node,
                      "result err pattern takes no binding");
        return NULL;
      }
      return coro_apat_new(b, node, CORO_APAT_RESULT_ERR);
    }
    coro_fail_type_mismatch(
        ctx, node, "result pattern must be (ok PATTERN) or (err)");
    return NULL;
  }
  if (mt != NULL && mt->kind == CORO_MT_ENUM) {
    const anl_sexpr *variant = NULL;
    size_t vidx = 0u;
    if (!coro_enum_find_variant(mt->decl, head, &variant, &vidx)) {
      coro_fail_anl(ctx, head, "unknown enum variant in pattern");
      return NULL;
    }
    const size_t fields = variant->as.list.len - 2u;
    if (nlen - 1u != fields) {
      coro_fail_anl(ctx, node,
                    "pattern binding count does not match variant fields");
      return NULL;
    }
    coro_apat *p = coro_apat_new(b, node, CORO_APAT_ENUM);
    if (p == NULL) return NULL;
    p->variant_name = head;
    p->variant_idx = vidx;
    p->sub_count = fields;
    if (fields > 0u) {
      p->subs = (coro_apat **)anl_arena_alloc(
          ctx->arena, fields * sizeof(coro_apat *),
          _Alignof(coro_apat *));
      p->field_names = (const anl_sexpr **)anl_arena_alloc(
          ctx->arena, fields * sizeof(anl_sexpr *),
          _Alignof(anl_sexpr *));
      if (p->subs == NULL || p->field_names == NULL) {
        ctx->oom = true;
        return NULL;
      }
    }
    for (size_t k = 0; k < fields; ++k) {
      const anl_sexpr *fld = variant->as.list.items[2u + k];
      if (!is_list(fld) || fld->as.list.len != 3u ||
          !is_atom(fld->as.list.items[1])) {
        coro_fail_anl(ctx, variant, "invalid enum field declaration");
        return NULL;
      }
      coro_mtype *ftype =
          coro_resolve_field_type(b, mt, fld->as.list.items[2]);
      if (ftype == NULL) return NULL;
      p->field_names[k] = fld->as.list.items[1];
      coro_apat *sub =
          coro_build_apat(b, items[1u + k], ftype, depth + 1u);
      if (sub == NULL) return NULL;
      if (!sub->irrefutable) {
        coro_fail_anl(ctx, items[1u + k],
                      "enum pattern field must be an irrefutable binding, "
                      "wildcard, or struct pattern");
        return NULL;
      }
      p->subs[k] = sub;
    }
    p->irrefutable = false;
    return p;
  }
  if (mt != NULL && mt->kind == CORO_MT_STRUCT) {
    size_t spec_start = 1u;
    if (atom_is(head, "struct")) {
      if (nlen == 1u) {
        spec_start = 1u;
      } else if (is_list(items[1])) {
        if (coro_type_expr_matches_decl(b, mt, items[1])) spec_start = 2u;
        else spec_start = 1u;
      } else if (coro_type_expr_matches_decl(b, mt, items[1])) {
        spec_start = 2u;
      } else {
        coro_fail_type_mismatch(
            ctx, items[1],
            "struct pattern type does not match scrutinee type");
        return NULL;
      }
    } else {
      if (!coro_type_expr_matches_decl(b, mt, head)) {
        coro_fail_type_mismatch(
            ctx, head, "struct pattern type does not match scrutinee type");
        return NULL;
      }
    }
    const size_t spec_count = nlen - spec_start;
    coro_apat *p = coro_apat_new(b, node, CORO_APAT_STRUCT);
    if (p == NULL) return NULL;
    if (spec_count == 0u) {
      p->irrefutable = true;
      return p;
    }
    bool named = false;
    for (size_t k = 0; k < spec_count; ++k) {
      if (form_is(items[spec_start + k], "field")) {
        named = true;
        break;
      }
    }
    if (!named) {
      bool shorthand = true;
      for (size_t k = 0; k < spec_count; ++k) {
        const anl_sexpr *spec = items[spec_start + k];
        if (!is_list(spec) || spec->as.list.len != 2u ||
            !is_atom(spec->as.list.items[0])) {
          shorthand = false;
          break;
        }
        const anl_sexpr *ftype = NULL;
        if (!coro_decl_find_field(mt->decl, spec->as.list.items[0],
                                  &ftype)) {
          shorthand = false;
          break;
        }
      }
      if (shorthand) named = true;
    }
    p->sub_count = spec_count;
    p->subs = (coro_apat **)anl_arena_alloc(
        ctx->arena, spec_count * sizeof(coro_apat *),
        _Alignof(coro_apat *));
    p->field_names = (const anl_sexpr **)anl_arena_alloc(
        ctx->arena, spec_count * sizeof(anl_sexpr *),
        _Alignof(anl_sexpr *));
    if (p->subs == NULL || p->field_names == NULL) {
      ctx->oom = true;
      return NULL;
    }
    if (named) {
      for (size_t k = 0; k < spec_count; ++k) {
        const anl_sexpr *spec = items[spec_start + k];
        const anl_sexpr *fname = NULL;
        const anl_sexpr *fpat = NULL;
        if (form_is(spec, "field") && spec->as.list.len == 3u &&
            is_atom(spec->as.list.items[1])) {
          fname = spec->as.list.items[1];
          fpat = spec->as.list.items[2];
        } else if (is_list(spec) && spec->as.list.len == 2u &&
                   is_atom(spec->as.list.items[0])) {
          fname = spec->as.list.items[0];
          fpat = spec->as.list.items[1];
        } else {
          coro_fail_anl(ctx, spec,
                        "named struct pattern fields must be "
                        "(field NAME PATTERN)");
          return NULL;
        }
        for (size_t j = 0; j < k; ++j) {
          if (coro_atom_same(p->field_names[j], fname)) {
            coro_fail_anl(ctx, fname, "duplicate struct field in pattern");
            return NULL;
          }
        }
        const anl_sexpr *ftype = NULL;
        if (!coro_decl_find_field(mt->decl, fname, &ftype)) {
          coro_fail_anl(ctx, fname, "unknown struct field in pattern");
          return NULL;
        }
        coro_mtype *fm = coro_resolve_field_type(b, mt, ftype);
        if (fm == NULL) return NULL;
        p->field_names[k] = fname;
        coro_apat *sub = coro_build_apat(b, fpat, fm, depth + 1u);
        if (sub == NULL) return NULL;
        p->subs[k] = sub;
      }
    } else {
      const size_t dfcount = coro_decl_field_count(mt->decl);
      if (spec_count != dfcount) {
        coro_fail_anl(ctx, node,
                      "struct pattern field count does not match struct fields");
        return NULL;
      }
      for (size_t k = 0; k < spec_count; ++k) {
        const anl_sexpr *fname = NULL;
        const anl_sexpr *ftype = NULL;
        if (!coro_decl_field_at(mt->decl, k, &fname, &ftype)) {
          coro_fail_anl(ctx, node,
                        "struct pattern field count does not match struct fields");
          return NULL;
        }
        coro_mtype *fm = coro_resolve_field_type(b, mt, ftype);
        if (fm == NULL) return NULL;
        p->field_names[k] = fname;
        coro_apat *sub = coro_build_apat(b, items[spec_start + k], fm,
                                         depth + 1u);
        if (sub == NULL) return NULL;
        p->subs[k] = sub;
      }
    }
    bool irref = true;
    for (size_t k = 0; k < spec_count; ++k) {
      if (!p->subs[k]->irrefutable) {
        irref = false;
        break;
      }
    }
    p->irrefutable = irref;
    return p;
  }
  if (mt != NULL && mt->kind == CORO_MT_SCALAR) {
    coro_fail_type_mismatch(ctx, node, "pattern does not match scrutinee type");
    return NULL;
  }
  if (mt != NULL && mt->kind == CORO_MT_RESULT)
    coro_fail_type_mismatch(ctx, node,
                            "result pattern must be (ok PATTERN) or (err)");
  else
    coro_fail_unsupported(ctx, node, CORO_MATCH_AGG_PATTERN_MSG);
  return NULL;
}

static bool coro_collect_apat_bindings(coro_builder *b, const coro_apat *p,
                                       const anl_sexpr **names,
                                       size_t *count) {
  imp_ctx *ctx = b->rw->ctx;
  if (p == NULL) return true;
  if (p->kind == CORO_APAT_BIND) {
    for (size_t i = 0; i < *count; ++i) {
      if (coro_atom_same(names[i], p->bind_name)) {
        return coro_fail_at(ctx, ANL_DIAG_DUPLICATE_NAME, "NAME", p->bind_name,
                            "duplicate pattern binding");
      }
    }
    if (*count >= 64u)
      return coro_fail_anl(ctx, p->bind_name, "too many pattern bindings");
    names[(*count)++] = p->bind_name;
    return true;
  }
  if (p->kind == CORO_APAT_ENUM || p->kind == CORO_APAT_STRUCT) {
    for (size_t i = 0; i < p->sub_count; ++i)
      if (!coro_collect_apat_bindings(b, p->subs[i], names, count))
        return false;
    return true;
  }
  if (p->kind == CORO_APAT_RESULT_OK && p->sub_count > 0u)
    return coro_collect_apat_bindings(b, p->subs[0], names, count);
  return true;
}

static bool coro_apat_push_bindings(coro_builder *b, const coro_apat *p) {
  if (p == NULL) return true;
  if (p->kind == CORO_APAT_BIND)
    return coro_env_push(b, p->bind_name, p->binding);
  if (p->kind == CORO_APAT_ENUM || p->kind == CORO_APAT_STRUCT) {
    for (size_t i = 0; i < p->sub_count; ++i)
      if (!coro_apat_push_bindings(b, p->subs[i])) return false;
    return true;
  }
  if (p->kind == CORO_APAT_RESULT_OK && p->sub_count > 0u)
    return coro_apat_push_bindings(b, p->subs[0]);
  return true;
}

static bool coro_emit_apat_atom(imp_ctx *ctx, anl_buf *out,
                                const anl_sexpr *atom) {
  if (!is_atom(atom)) return true;
  return append(ctx, out, atom->as.atom.data, atom->as.atom.len);
}

static bool coro_emit_apat(coro_builder *b, anl_buf *out, const coro_apat *p) {
  imp_ctx *ctx = b->rw->ctx;
  switch (p->kind) {
    case CORO_APAT_WILD:
      return append_s(ctx, out, "_");
    case CORO_APAT_BIND:
      return append(ctx, out, p->pat_var, p->pat_var_len);
    case CORO_APAT_BOOL:
    case CORO_APAT_INT:
      return coro_emit_apat_atom(ctx, out, p->lit);
    case CORO_APAT_STRING:
      return write_atom_raw(ctx, out, p->lit);
    case CORO_APAT_RESULT_ERR:
      return append_s(ctx, out, "(err)");
    case CORO_APAT_RESULT_OK:
      if (!append_s(ctx, out, "(ok ")) return false;
      if (p->sub_count > 0u && !coro_emit_apat(b, out, p->subs[0]))
        return false;
      return append_s(ctx, out, ")");
    case CORO_APAT_ENUM:
      if (!append_s(ctx, out, "(")) return false;
      if (!coro_emit_apat_atom(ctx, out, p->variant_name)) return false;
      for (size_t i = 0; i < p->sub_count; ++i) {
        if (!append_s(ctx, out, " ")) return false;
        if (!coro_emit_apat(b, out, p->subs[i])) return false;
      }
      return append_s(ctx, out, ")");
    case CORO_APAT_STRUCT:
      if (!append_s(ctx, out, "(struct")) return false;
      for (size_t i = 0; i < p->sub_count; ++i) {
        if (!append_s(ctx, out, " (field ")) return false;
        if (!coro_emit_apat_atom(ctx, out, p->field_names[i])) return false;
        if (!append_s(ctx, out, " ")) return false;
        if (!coro_emit_apat(b, out, p->subs[i])) return false;
        if (!append_s(ctx, out, ")")) return false;
      }
      return append_s(ctx, out, ")");
  }
  return append_s(ctx, out, "_");
}

static bool coro_emit_apat_stores(coro_builder *b, anl_buf *out,
                                  const coro_apat *p) {
  imp_ctx *ctx = b->rw->ctx;
  if (p == NULL) return true;
  if (p->kind == CORO_APAT_BIND) {
    if (!append_s(ctx, out, "(set ") ||
        !append(ctx, out, p->binding->gen_name, p->binding->gen_len) ||
        !append_s(ctx, out, " ") ||
        !append(ctx, out, p->pat_var, p->pat_var_len) ||
        !append_s(ctx, out, ") "))
      return false;
    return coro_emit_store_slot(b, out, p->binding);
  }
  if (p->kind == CORO_APAT_ENUM || p->kind == CORO_APAT_STRUCT) {
    for (size_t i = 0; i < p->sub_count; ++i)
      if (!coro_emit_apat_stores(b, out, p->subs[i])) return false;
    return true;
  }
  if (p->kind == CORO_APAT_RESULT_OK && p->sub_count > 0u)
    return coro_emit_apat_stores(b, out, p->subs[0]);
  return true;
}

static bool coro_compile_match_aggregate(coro_builder *b, const anl_sexpr *st,
                                         const anl_sexpr *scrut,
                                         const coro_mtype *stm,
                                         size_t branch_count, size_t succ,
                                         size_t brk, size_t cont,
                                         size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  if (!coro_walk_expr(b, scrut)) return false;
  struct coro_match_plan *plan =
      (struct coro_match_plan *)anl_arena_alloc(
          ctx->arena, sizeof(struct coro_match_plan),
          _Alignof(struct coro_match_plan));
  if (plan == NULL) { ctx->oom = true; return false; }
  memset(plan, 0, sizeof(*plan));
  plan->stmt = st;
  plan->scrut = scrut;
  plan->branch_count = branch_count;
  plan->branches = (coro_match_plan_branch *)anl_arena_alloc(
      ctx->arena, branch_count * sizeof(coro_match_plan_branch),
      _Alignof(coro_match_plan_branch));
  if (plan->branches == NULL) { ctx->oom = true; return false; }
  memset(plan->branches, 0, branch_count * sizeof(coro_match_plan_branch));
  const anl_sexpr **items = (const anl_sexpr **)st->as.list.items;
  for (size_t i = 0; i < branch_count; ++i) {
    const anl_sexpr *pat = items[2u + i * 2u];
    const anl_sexpr *body = items[3u + i * 2u];
    coro_apat *tree = coro_build_apat(b, pat, stm, 0u);
    if (tree == NULL) return false;
    const anl_sexpr *bind_names[64];
    size_t bind_count = 0u;
    if (!coro_collect_apat_bindings(b, tree, bind_names, &bind_count))
      return false;
    plan->branches[i].pattern = tree;
    plan->branches[i].body = body;
  }
  bool catchall = false;
  bool seen_ok = false;
  bool seen_err = false;
  bool irref_covered = false;
  bool variant_seen[64];
  memset(variant_seen, 0, sizeof(variant_seen));
  size_t covered_variants = 0u;
  size_t variant_count =
      stm->kind == CORO_MT_ENUM ? coro_enum_variant_count(stm->decl) : 0u;
  for (size_t i = 0; i < branch_count; ++i) {
    const coro_apat *pt = plan->branches[i].pattern;
    if (catchall)
      return coro_fail_anl(ctx, pt->at, "unreachable match branch");
    if (stm->kind == CORO_MT_ENUM) {
      if (pt->kind == CORO_APAT_WILD || pt->kind == CORO_APAT_BIND) {
        if (covered_variants == variant_count)
          return coro_fail_anl(ctx, pt->at, "unreachable match branch");
        catchall = true;
        continue;
      }
      if (pt->kind != CORO_APAT_ENUM)
        return coro_fail_type_mismatch(
            ctx, pt->at,
            "enum match pattern must be an enum variant pattern");
      if (pt->variant_idx >= 64u || variant_seen[pt->variant_idx])
        return coro_fail_anl(ctx, pt->at, "duplicate enum branch");
      variant_seen[pt->variant_idx] = true;
      covered_variants += 1u;
    } else if (stm->kind == CORO_MT_RESULT) {
      if (pt->kind == CORO_APAT_WILD || pt->kind == CORO_APAT_BIND) {
        if (seen_ok && seen_err)
          return coro_fail_anl(ctx, pt->at, "unreachable match branch");
        catchall = true;
        continue;
      }
      if (pt->kind == CORO_APAT_RESULT_OK) {
        if (seen_ok) return coro_fail_anl(ctx, pt->at, "duplicate match branch");
        seen_ok = true;
      } else if (pt->kind == CORO_APAT_RESULT_ERR) {
        if (seen_err)
          return coro_fail_anl(ctx, pt->at, "duplicate match branch");
        seen_err = true;
      } else {
        return coro_fail_type_mismatch(
            ctx, pt->at,
            "result match pattern must be (ok PATTERN) or (err)");
      }
    } else if (stm->kind == CORO_MT_STRUCT) {
      if (pt->kind == CORO_APAT_WILD || pt->kind == CORO_APAT_BIND) {
        catchall = true;
        continue;
      }
      if (pt->irrefutable) {
        if (irref_covered)
          return coro_fail_anl(ctx, pt->at, "unreachable match branch");
        irref_covered = true;
      }
    }
  }
  if (stm->kind == CORO_MT_ENUM) {
    if (!catchall && covered_variants < variant_count)
      return coro_fail_anl(
          ctx, st,
          "enum match must cover every variant: missing enum branch");
  } else if (stm->kind == CORO_MT_RESULT) {
    if (!catchall && !(seen_ok && seen_err))
      return coro_fail_anl(ctx, st, "result match must cover ok and err");
  } else if (stm->kind == CORO_MT_STRUCT) {
    if (!catchall && !irref_covered)
      return coro_fail_anl(ctx, st, "struct match requires a wildcard branch");
  }
  for (size_t i = 0; i < branch_count; ++i) {
    coro_apat *tree = plan->branches[i].pattern;
    size_t saved_env = b->env_count;
    if (!coro_apat_push_bindings(b, tree)) {
      b->env_count = saved_env;
      return false;
    }
    size_t body_entry = succ;
    if (!coro_compile_match_body(b, plan->branches[i].body, succ, brk, cont,
                                 &body_entry)) {
      b->env_count = saved_env;
      return false;
    }
    b->env_count = saved_env;
    plan->branches[i].entry = body_entry;
  }
  int sid = coro_add_state(b, CORO_SK_MATCH_PLAN);
  if (sid < 0) {
    coro_fail_unsupported(ctx, st, "too many coro states");
    return false;
  }
  b->states[sid].plan = plan;
  *out_entry = (size_t)sid;
  return true;
}

typedef enum coro_pat_kind {
  CORO_PAT_WILD,
  CORO_PAT_BIND,
  CORO_PAT_LIT
} coro_pat_kind;

typedef struct coro_match_branch {
  const anl_sexpr *pattern;
  const anl_sexpr *body;
  coro_pat_kind kind;
  const anl_sexpr *bind_name;
  const anl_sexpr *lit;
  bool is_int;
  uint64_t int_value;
} coro_match_branch;

static bool coro_parse_pattern(coro_builder *b, const anl_sexpr *pat,
                               coro_type st, coro_match_branch *out) {
  imp_ctx *ctx = b->rw->ctx;
  memset(out, 0, sizeof(*out));
  out->pattern = pat;
  if (is_atom(pat)) {
    if (atom_is(pat, "_")) {
      out->kind = CORO_PAT_WILD;
      return true;
    }
    if (atom_is(pat, "true") || atom_is(pat, "false")) {
      if (st != CORO_TY_BOOL)
        return coro_fail_type_mismatch(
            ctx, pat, "bool pattern requires a bool scrutinee");
      out->kind = CORO_PAT_LIT;
      out->lit = pat;
      return true;
    }
    if (coro_atom_int_candidate(pat)) {
      if (!coro_type_is_int(st))
        return coro_fail_type_mismatch(
            ctx, pat, "integer pattern requires an integer scrutinee");
      if (!coro_parse_int_atom(pat, &out->int_value))
        return coro_fail_type(
            ctx, pat,
            "invalid or out-of-range integer literal in match pattern");
      out->kind = CORO_PAT_LIT;
      out->lit = pat;
      out->is_int = true;
      return true;
    }
    if (coro_is_ident_atom(pat)) {
      out->kind = CORO_PAT_BIND;
      out->bind_name = pat;
      return true;
    }
    return coro_fail_type(ctx, pat, "invalid match pattern");
  }
  if (pat->kind == ANL_SEXPR_STRING) {
    return coro_fail_unsupported(
        ctx, pat,
        CORO_MATCH_AGG_PATTERN_MSG);
  }
  if (is_list(pat) && pat->as.list.len >= 1u &&
      is_atom(pat->as.list.items[0]) &&
      atom_is(pat->as.list.items[0], "const")) {
    if (pat->as.list.len != 3u || !is_atom(pat->as.list.items[1]))
      return coro_fail_type(ctx, pat,
                            "const pattern must be (const TYPE LITERAL)");
    coro_type pt = coro_type_from_atom(pat->as.list.items[1]);
    if (pt != CORO_TY_UNKNOWN && st != CORO_TY_UNKNOWN && pt != st)
      return coro_fail_type_mismatch(
          ctx, pat->as.list.items[1],
          "const pattern type does not match scrutinee type");
    const anl_sexpr *lit = pat->as.list.items[2];
    if (st == CORO_TY_BOOL) {
      if (!atom_is(lit, "true") && !atom_is(lit, "false"))
        return coro_fail_type(ctx, lit, "boolean pattern must be true or false");
      out->kind = CORO_PAT_LIT;
      out->lit = lit;
      return true;
    }
    if (coro_type_is_int(st)) {
      if (!coro_atom_int_candidate(lit))
        return coro_fail_type(
            ctx, lit,
            "integer pattern must be an integer literal");
      if (!coro_parse_int_atom(lit, &out->int_value))
        return coro_fail_type(
            ctx, lit,
            "invalid or out-of-range integer literal in match pattern");
      out->kind = CORO_PAT_LIT;
      out->lit = lit;
      out->is_int = true;
      return true;
    }
    return coro_fail_unsupported(
        ctx, pat,
        "coro match currently supports bool and integer scrutinees");
  }
  if (is_list(pat) && pat->as.list.len == 0u)
    return coro_fail_type(ctx, pat, "invalid match pattern");
  return coro_fail_unsupported(
      ctx, pat,
      CORO_MATCH_AGG_PATTERN_MSG);
}

static bool coro_compile_match(coro_builder *b, const anl_sexpr *st,
                               size_t succ, size_t brk, size_t cont,
                               size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  const anl_sexpr **items = (const anl_sexpr **)st->as.list.items;
  const size_t len = st->as.list.len;
  if (len < 4u || ((len - 2u) % 2u) != 0u)
    return coro_fail_type(
        ctx, st,
        "match requires a scrutinee and PATTERN EXPR branch pairs");
  size_t branch_count = (len - 2u) / 2u;
  if (branch_count > CORO_MAX_MATCH_BRANCHES)
    return coro_fail_type(ctx, st, "too many match branches");
  const anl_sexpr *scrut = items[1];
  coro_mtype *stm = coro_infer_mtype(b, scrut);
  if (stm == NULL) return false;
  if (stm->kind == CORO_MT_RESULT || stm->kind == CORO_MT_STRUCT ||
      stm->kind == CORO_MT_ENUM) {
    return coro_compile_match_aggregate(b, st, scrut, stm, branch_count, succ,
                                        brk, cont, out_entry);
  }
  coro_type stype = coro_infer_expr_type_full(b, scrut);
  if (stype == CORO_TY_UNKNOWN) stype = CORO_TY_I64;
  if (!(stype == CORO_TY_BOOL || coro_type_is_int(stype)))
    return coro_fail_unsupported(
        ctx, scrut, "coro match currently supports bool and integer scrutinees");
  if (!coro_walk_expr(b, scrut)) return false;

  coro_match_branch branches[CORO_MAX_MATCH_BRANCHES];
  bool catchall = false;
  bool seen_true = false;
  bool seen_false = false;
  uint64_t int_values[CORO_MAX_MATCH_BRANCHES];
  size_t int_value_count = 0;
  for (size_t i = 0; i < branch_count; ++i) {
    if (!coro_parse_pattern(b, items[2u + i * 2u], stype, &branches[i]))
      return false;
    branches[i].body = items[3u + i * 2u];
    if (catchall)
      return coro_fail_anl(ctx, branches[i].pattern, "unreachable match branch");
    if (branches[i].kind == CORO_PAT_WILD ||
        branches[i].kind == CORO_PAT_BIND) {
      catchall = true;
      continue;
    }
    if (stype == CORO_TY_BOOL) {
      bool value = atom_is(branches[i].lit, "true");
      if (value ? seen_true : seen_false)
        return coro_fail_anl(ctx, branches[i].pattern,
                             "duplicate match branch");
      if (value) seen_true = true;
      else seen_false = true;
    } else {
      for (size_t k = 0; k < int_value_count; ++k) {
        if (int_values[k] == branches[i].int_value)
          return coro_fail_anl(ctx, branches[i].pattern,
                               "duplicate match branch");
      }
      int_values[int_value_count++] = branches[i].int_value;
    }
  }
  if (stype == CORO_TY_BOOL) {
    if (!catchall && !(seen_true && seen_false))
      return coro_fail_anl(
          ctx, st,
          "bool match must cover true and false or have a wildcard branch");
  } else if (!catchall) {
    return coro_fail_anl(ctx, st,
                         "integer match requires a wildcard branch");
  }

  coro_binding *scrut_bind = coro_new_local(b, NULL, stype, scrut);
  if (scrut_bind == NULL) return false;
  size_t next_entry = succ;
  for (size_t bi = branch_count; bi > 0; --bi) {
    size_t i = bi - 1u;
    size_t saved_env = b->env_count;
    coro_binding *bind = NULL;
    if (branches[i].kind == CORO_PAT_BIND) {
      bind = coro_new_local(b, branches[i].bind_name, stype,
                            branches[i].pattern);
      if (bind == NULL) { b->env_count = saved_env; return false; }
      if (!coro_env_push(b, branches[i].bind_name, bind)) {
        b->env_count = saved_env;
        return false;
      }
    }
    size_t body_entry = succ;
    if (!coro_compile_match_body(b, branches[i].body, succ, brk, cont,
                                 &body_entry)) {
      b->env_count = saved_env;
      return false;
    }
    b->env_count = saved_env;
    size_t branch_entry = body_entry;
    if (bind != NULL) {
      int cid = coro_add_state(b, CORO_SK_COPY);
      if (cid < 0) {
        coro_fail_unsupported(ctx, branches[i].pattern,
                              "too many coro states");
        return false;
      }
      b->states[cid].var = bind;
      b->states[cid].aux = scrut_bind;
      b->states[cid].next = body_entry;
      branch_entry = (size_t)cid;
    }
    if (branches[i].kind == CORO_PAT_WILD ||
        branches[i].kind == CORO_PAT_BIND) {
      next_entry = branch_entry;
    } else {
      int cid = coro_add_state(b, CORO_SK_MATCH_COND);
      if (cid < 0) {
        coro_fail_unsupported(ctx, branches[i].pattern,
                              "too many coro states");
        return false;
      }
      b->states[cid].var = scrut_bind;
      b->states[cid].lit = branches[i].lit;
      b->states[cid].tstate = branch_entry;
      b->states[cid].estate = next_entry;
      next_entry = (size_t)cid;
    }
  }
  int sid = coro_add_state(b, CORO_SK_LET);
  if (sid < 0) {
    coro_fail_unsupported(ctx, st, "too many coro states");
    return false;
  }
  b->states[sid].var = scrut_bind;
  b->states[sid].expr = scrut;
  b->states[sid].next = next_entry;
  *out_entry = (size_t)sid;
  return true;
}

static bool coro_compile_stmt(coro_builder *b, const anl_sexpr *st,
                              const coro_binding *decl_binding, size_t succ,
                              size_t brk, size_t cont, size_t *out_entry) {
  imp_ctx *ctx = b->rw->ctx;
  if (!is_list(st) || st->as.list.len < 1u || !is_atom(st->as.list.items[0]))
    return coro_fail_unsupported(ctx, st, "unsupported statement inside coro");
  const size_t len = st->as.list.len;
  const anl_sexpr *head = st->as.list.items[0];
  if (atom_is(head, "let")) {
    if (len != 3u || !is_atom(st->as.list.items[1]) ||
        decl_binding == NULL)
      return coro_fail_type(ctx, st, "coro let expects (let NAME EXPR)");
    const anl_sexpr *rhs = st->as.list.items[2];
    if (!coro_walk_expr(b, rhs)) return false;
    int id = coro_add_state(b, CORO_SK_LET);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].var = decl_binding;
    b->states[id].expr = rhs;
    b->states[id].next = succ;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "set")) {
    if (len != 3u || !is_atom(st->as.list.items[1]))
      return coro_fail_type(ctx, st, "coro let/set expects (let NAME EXPR)");
    const coro_binding *bind = coro_env_lookup(b, st->as.list.items[1]);
    if (bind == NULL)
      return coro_fail_name(ctx, st->as.list.items[1],
                            "coro local must be declared with let");
    const anl_sexpr *rhs = st->as.list.items[2];
    coro_type rty = coro_infer_expr_type_full(b, rhs);
    if (rty != CORO_TY_UNKNOWN && rty != bind->type)
      return coro_fail_value_type(ctx, rhs, "set", bind->type);
    if (!coro_walk_expr(b, rhs)) return false;
    int id = coro_add_state(b, CORO_SK_SET);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].var = bind;
    b->states[id].expr = rhs;
    b->states[id].next = succ;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "yield")) {
    if (len != 2u) return coro_fail_type(ctx, st, "yield takes one expression");
    const anl_sexpr *value = st->as.list.items[1];
    coro_type ty = coro_infer_expr_type_full(b, value);
    if (ty != CORO_TY_UNKNOWN && ty != b->yield_type)
      return coro_fail_value_type(ctx, value, "yield", b->yield_type);
    if (!coro_walk_expr(b, value)) return false;
    int id = coro_add_state(b, CORO_SK_YIELD);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].expr = value;
    b->states[id].next = succ;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "return")) {
    if (len != 2u)
      return coro_fail_type(ctx, st, "return takes one expression");
    const anl_sexpr *value = st->as.list.items[1];
    coro_type ty = coro_infer_expr_type_full(b, value);
    coro_mtype *vm = coro_infer_mtype(b, value);
    if (vm == NULL) return false;
    bool direct_result = false;
    if (vm->kind == CORO_MT_RESULT) {
      bool result_ok = b->result_mode &&
          (coro_mtype_is_scalar_type(vm->inner, b->ret_type) ||
           (b->string_mode && b->ret_type == CORO_TY_STRING &&
            coro_mtype_is_string_type(vm->inner)));
      if (!result_ok)
        return coro_fail_value_type(ctx, value, "return", b->ret_type);
      direct_result = true;
    } else if (ty != CORO_TY_UNKNOWN && ty != b->ret_type) {
      return coro_fail_value_type(ctx, value, "return", b->ret_type);
    }
    if (!coro_walk_expr(b, value)) return false;
    int id = coro_add_state(b, CORO_SK_RETURN);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].expr = value;
    b->states[id].next = succ;
    b->states[id].raw_result = direct_result;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "if")) {
    if (len != 3u && len != 4u)
      return coro_fail_type(
          ctx, st, "coro if expects (if COND (do ...) [(do ...)])");
    if (!form_is(st->as.list.items[2], "do"))
      return coro_fail_type(ctx, st->as.list.items[2],
                            "coro if then branch must be (do ...)");
    const anl_sexpr *cond = st->as.list.items[1];
    if (!coro_walk_expr(b, cond)) return false;
    size_t then_entry = succ;
    const anl_sexpr *tb = st->as.list.items[2];
    if (!coro_compile_block(
            b, (const anl_sexpr *const *)tb->as.list.items, 1u,
            tb->as.list.len, succ, brk, cont, &then_entry))
      return false;
    size_t else_entry = succ;
    if (len == 4u) {
      if (!form_is(st->as.list.items[3], "do"))
        return coro_fail_type(ctx, st->as.list.items[3],
                              "coro if else branch must be (do ...)");
      const anl_sexpr *eb = st->as.list.items[3];
      if (!coro_compile_block(
              b, (const anl_sexpr *const *)eb->as.list.items, 1u,
              eb->as.list.len, succ, brk, cont, &else_entry))
        return false;
    }
    int id = coro_add_state(b, CORO_SK_IF);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].expr = cond;
    b->states[id].tstate = then_entry;
    b->states[id].estate = else_entry;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "while")) {
    if (len != 3u || !form_is(st->as.list.items[2], "do"))
      return coro_fail_type(ctx, st,
                            "coro while expects (while COND (do ...))");
    const anl_sexpr *cond = st->as.list.items[1];
    if (!coro_walk_expr(b, cond)) return false;
    int hid = coro_add_state(b, CORO_SK_IF);
    if (hid < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    const anl_sexpr *bb = st->as.list.items[2];
    size_t body_entry = (size_t)hid;
    if (!coro_compile_block(
            b, (const anl_sexpr *const *)bb->as.list.items, 1u,
            bb->as.list.len, (size_t)hid, succ, (size_t)hid, &body_entry))
      return false;
    b->states[hid].expr = cond;
    b->states[hid].tstate = body_entry;
    b->states[hid].estate = succ;
    *out_entry = (size_t)hid;
    return true;
  }
  if (atom_is(head, "for")) {
    if (len != 5u || !is_atom(st->as.list.items[1]) ||
        !form_is(st->as.list.items[4], "do"))
      return coro_fail_type(ctx, st,
                            "for must be (for VAR START END (do ...))");
    const anl_sexpr *var = st->as.list.items[1];
    const anl_sexpr *start = st->as.list.items[2];
    const anl_sexpr *end = st->as.list.items[3];
    coro_type ty = coro_infer_expr_type_full(b, start);
    if (ty == CORO_TY_UNKNOWN) ty = coro_infer_expr_type_full(b, end);
    if (ty != CORO_TY_U32 && ty != CORO_TY_U64)
      return coro_fail_type(ctx, start,
                            "for loop variable must be u32 or u64");
    coro_type end_ty = coro_infer_expr_type_full(b, end);
    if (end_ty != CORO_TY_UNKNOWN && end_ty != ty)
      return coro_fail_type_mismatch(ctx, end, "for end type mismatch");
    if (!coro_walk_expr(b, start) || !coro_walk_expr(b, end)) return false;
    coro_binding *loop_bind = coro_new_local(b, var, ty, st);
    if (loop_bind == NULL) return false;
    coro_binding *end_bind = coro_new_local(b, NULL, ty, st);
    if (end_bind == NULL) return false;
    int head_id = coro_add_state(b, CORO_SK_FOR_HEAD);
    if (head_id < 0)
      return coro_fail_unsupported(ctx, st, "too many coro states");
    int inc_id = coro_add_state(b, CORO_SK_FOR_INC);
    if (inc_id < 0)
      return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[inc_id].var = loop_bind;
    b->states[inc_id].next = (size_t)head_id;
    const anl_sexpr *bb = st->as.list.items[4];
    size_t saved_env = b->env_count;
    if (!coro_env_push(b, var, loop_bind)) return false;
    size_t body_entry = (size_t)inc_id;
    bool bok = coro_compile_block(
        b, (const anl_sexpr *const *)bb->as.list.items, 1u,
        bb->as.list.len, (size_t)inc_id, succ, (size_t)inc_id, &body_entry);
    b->env_count = saved_env;
    if (!bok) return false;
    b->states[head_id].var = loop_bind;
    b->states[head_id].aux = end_bind;
    b->states[head_id].tstate = body_entry;
    b->states[head_id].estate = succ;
    int end_sid = coro_add_state(b, CORO_SK_LET);
    if (end_sid < 0)
      return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[end_sid].var = end_bind;
    b->states[end_sid].expr = end;
    b->states[end_sid].next = (size_t)head_id;
    int start_sid = coro_add_state(b, CORO_SK_LET);
    if (start_sid < 0)
      return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[start_sid].var = loop_bind;
    b->states[start_sid].expr = start;
    b->states[start_sid].next = (size_t)end_sid;
    *out_entry = (size_t)start_sid;
    return true;
  }
  if (atom_is(head, "match")) {
    return coro_compile_match(b, st, succ, brk, cont, out_entry);
  }
  if (atom_is(head, "break") || atom_is(head, "continue")) {
    if (len != 1u)
      return coro_fail_type(ctx, st, "break/continue take no arguments");
    size_t target = atom_is(head, "break") ? brk : cont;
    if (target == (size_t)-1)
      return coro_fail_type(
          ctx, st, "break/continue outside coroutine while loop");
    int id = coro_add_state(b, CORO_SK_GOTO);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].next = target;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "call") || atom_is(head, "call.trait") ||
      atom_is(head, "call.fn") || atom_is(head, "print") ||
      atom_is(head, "println") || atom_is(head, "eprint") ||
      atom_is(head, "eprintln")) {
    if (!coro_walk_expr(b, st)) return false;
    int id = coro_add_state(b, CORO_SK_CALL);
    if (id < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    b->states[id].expr = st;
    b->states[id].next = succ;
    *out_entry = (size_t)id;
    return true;
  }
  if (atom_is(head, "loop")) {
    if (len != 2u || !form_is(st->as.list.items[1], "do"))
      return coro_fail_type(ctx, st, "loop must be (loop (do ...))");
    int hid = coro_add_state(b, CORO_SK_GOTO);
    if (hid < 0) return coro_fail_unsupported(ctx, st, "too many coro states");
    const anl_sexpr *bb = st->as.list.items[1];
    size_t body_entry = (size_t)hid;
    if (!coro_compile_block(
            b, (const anl_sexpr *const *)bb->as.list.items, 1u,
            bb->as.list.len, (size_t)hid, succ, (size_t)hid, &body_entry))
      return false;
    b->states[hid].next = body_entry;
    *out_entry = (size_t)hid;
    return true;
  }
  if (atom_is(head, "defer"))
    return coro_fail_unsupported(ctx, st,
                                 "defer is not supported inside coro");
  if (atom_is(head, "unsafe"))
    return coro_fail_unsupported(ctx, st,
                                 "unsupported unsafe statement inside coro");
  if (atom_is(head, "coro"))
    return coro_fail_unsupported(
        ctx, st, "unsupported nested coro declaration inside coro");
  if (atom_is(head, "await"))
    return coro_fail_unsupported(ctx, st,
                                 "await is not supported inside coro");
  if (atom_is(head, "try"))
    return coro_fail_type(
        ctx, st, "try requires (try EXPR) in an expression position");
  return coro_fail_unsupported(ctx, st, "unsupported statement inside coro");
}

static bool coro_emit_load_slot(coro_builder *b, anl_buf *out,
                                const coro_binding *bind) {
  imp_ctx *ctx = b->rw->ctx;
  return append_s(ctx, out, "(coro.slot_get_typed ") &&
         append_s(ctx, out, b->coro_hname) &&
         append_s(ctx, out, " (const u32 ") &&
         appendf(ctx, out, "%zu", bind->slot) &&
         append_s(ctx, out, ") ") &&
         append_s(ctx, out, coro_type_name(bind->type)) &&
         append_s(ctx, out, ")");
}

static bool coro_emit_store_slot(coro_builder *b, anl_buf *out,
                                 const coro_binding *bind) {
  imp_ctx *ctx = b->rw->ctx;
  if (!append_s(ctx, out, "(if (coro.slot_set_typed ")) return false;
  if (!append_s(ctx, out, b->coro_hname)) return false;
  if (!append_s(ctx, out, " (const u32 "))
    return false;
  if (!appendf(ctx, out, "%zu", bind->slot)) return false;
  if (!append_s(ctx, out, ") ")) return false;
  if (!append_s(ctx, out, coro_type_name(bind->type))) return false;
  if (!append_s(ctx, out, " ")) return false;
  if (!append(ctx, out, bind->gen_name, bind->gen_len)) return false;
  return append_s(ctx, out, ") (do) (do)) ");
}

static bool coro_emit_persist_strings(coro_builder *b, anl_buf *out) {
  if (!b->string_mode) return true;
  for (size_t i = 0; i < b->param_count; ++i) {
    if (b->params[i] != NULL && b->params[i]->type == CORO_TY_STRING &&
        !coro_emit_store_slot(b, out, b->params[i]))
      return false;
  }
  for (size_t i = 0; i < b->local_count; ++i) {
    if (b->locals[i] != NULL && b->locals[i]->type == CORO_TY_STRING &&
        !coro_emit_store_slot(b, out, b->locals[i]))
      return false;
  }
  return true;
}

static bool coro_emit_return_expr(coro_builder *b, anl_buf *out,
                                  const anl_sexpr *expr, bool raw_result) {
  imp_ctx *ctx = b->rw->ctx;
  if (b->result_mode && !raw_result)
    return append_s(ctx, out, "(return (result.ok ") &&
           write_expr(b->rw, out, expr) && append_s(ctx, out, "))");
  return append_s(ctx, out, "(return ") &&
         write_expr(b->rw, out, expr) && append_s(ctx, out, ")");
}

static bool coro_emit_zero_return(coro_builder *b, anl_buf *out, coro_type t) {
  imp_ctx *ctx = b->rw->ctx;
  if (!append_s(ctx, out, b->result_mode ? "(return (result.ok "
                                         : "(return "))
    return false;
  if (t == CORO_TY_BOOL) {
    if (!append_s(ctx, out, "(const bool false)")) return false;
  } else if (t == CORO_TY_STRING) {
    if (!append_s(ctx, out, "\"\"")) return false;
  } else if (coro_type_is_float(t)) {
    if (!append_s(ctx, out, "(const ") ||
        !append_s(ctx, out, coro_type_name(t)) ||
        !append_s(ctx, out, " 0.0)"))
      return false;
  } else {
    if (!append_s(ctx, out, "(const ") ||
        !append_s(ctx, out, coro_type_name(t)) ||
        !append_s(ctx, out, " 0)"))
      return false;
  }
  return append_s(ctx, out, b->result_mode ? "))" : ")");
}

static bool coro_params_prefix_clash(const imp_module *mod,
                                     const anl_sexpr *params,
                                     const char *pfx) {
  size_t pl = strlen(pfx);
  if (mod != NULL) {
    for (size_t i = 0; i < mod->decl_const_count; ++i) {
      const char *c = mod->decl_consts[i];
      if (c != NULL && strlen(c) >= pl && memcmp(c, pfx, pl) == 0)
        return true;
    }
  }
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *p = params->as.list.items[i];
    if (!is_list(p) || p->as.list.len < 1u || !is_atom(p->as.list.items[0]))
      continue;
    const anl_sexpr *pn = p->as.list.items[0];
    if (pn->as.atom.len >= pl &&
        memcmp(pn->as.atom.data, pfx, pl) == 0)
      return true;
  }
  return false;
}

#define CORO_LIN_MAX 320u

typedef struct coro_lin_var {
  const anl_sexpr *name;
  coro_type type;
  bool moved;
} coro_lin_var;

typedef struct coro_lin_state {
  coro_lin_var vars[CORO_LIN_MAX];
  size_t count;
  size_t scopes[CORO_LIN_MAX];
  size_t scope_count;
} coro_lin_state;

static const coro_lin_var *coro_lin_lookup(const coro_lin_state *st,
                                           const anl_sexpr *name) {
  if (!is_atom(name)) return NULL;
  for (size_t i = st->count; i > 0; --i) {
    const coro_lin_var *v = &st->vars[i - 1u];
    if (coro_atom_same(v->name, name)) return v;
  }
  return NULL;
}

static coro_lin_var *coro_lin_lookup_mut(coro_lin_state *st,
                                         const anl_sexpr *name) {
  return (coro_lin_var *)coro_lin_lookup(st, name);
}

static bool coro_lin_push_scope(coro_lin_state *st) {
  if (st->scope_count >= CORO_LIN_MAX) return false;
  st->scopes[st->scope_count++] = st->count;
  return true;
}

static void coro_lin_pop_scope(coro_lin_state *st) {
  if (st->scope_count > 0u) st->count = st->scopes[--st->scope_count];
}

static bool coro_lin_declare(coro_lin_state *st, const anl_sexpr *name,
                             coro_type type) {
  if (st->count >= CORO_LIN_MAX) return false;
  st->vars[st->count].name = name;
  st->vars[st->count].type = type;
  st->vars[st->count].moved = false;
  st->count += 1u;
  return true;
}

static void coro_lin_merge(coro_lin_state *out, const coro_lin_state *a,
                           const coro_lin_state *b) {
  *out = *a;
  size_t n = a->count < b->count ? a->count : b->count;
  for (size_t i = 0; i < n; ++i) {
    if (a->vars[i].name != b->vars[i].name) {
      out->vars[i].moved = true;
      continue;
    }
    out->vars[i].moved = a->vars[i].moved || b->vars[i].moved;
  }
}

static bool coro_lin_is_string_expr(coro_builder *b, const coro_lin_state *st,
                                    const anl_sexpr *e) {
  if (e == NULL) return false;
  if (is_atom(e)) {
    const coro_lin_var *v = coro_lin_lookup(st, e);
    return v != NULL && v->type == CORO_TY_STRING;
  }
  if (e->kind == ANL_SEXPR_STRING) return true;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) return false;
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (!is_atom(head)) return false;
  if (atom_is(head, "string") && len == 2u) return true;
  if (atom_is(head, "str.concat") || atom_is(head, "str.slice") ||
      atom_is(head, "str.trim") || atom_is(head, "str.replace") ||
      atom_is(head, "str.repeat") || atom_is(head, "str.join") ||
      atom_is(head, "str.trim_start") || atom_is(head, "str.trim_end") ||
      atom_is(head, "str.to_upper") || atom_is(head, "str.to_lower") ||
      atom_is(head, "str.from_u64") || atom_is(head, "str.from_i64") ||
      atom_is(head, "str.from_u64_hex") || atom_is(head, "str.from_f64") ||
      atom_is(head, "bytes.to_string") ||
      atom_is(head, "bytes.slice_to_string") ||
      atom_is(head, "bytes.as_string"))
    return true;
  if (atom_is(head, "if") && len == 4u)
    return coro_lin_is_string_expr(b, st, e->as.list.items[2]) ||
           coro_lin_is_string_expr(b, st, e->as.list.items[3]);
  if (atom_is(head, "do") && len >= 2u)
    return coro_lin_is_string_expr(b, st, e->as.list.items[len - 1u]);
  if (atom_is(head, "match") && len >= 4u) {
    for (size_t i = 3u; i < len; i += 2u)
      if (coro_lin_is_string_expr(b, st, e->as.list.items[i])) return true;
    return false;
  }
  if (atom_is(head, "select") && len >= 3u)
    return coro_lin_is_string_expr(b, st, e->as.list.items[2]);
  if (atom_is(head, "call") && len >= 2u)
    return coro_lookup_call_ret(b, e->as.list.items[1]) == CORO_TY_STRING;
  return false;
}

static bool coro_lin_fail_moved(imp_ctx *ctx, const anl_sexpr *at) {
  return coro_fail_at(ctx, ANL_DIAG_E_INIT_READ, "V1", at,
                      "use of moved local");
}

static bool coro_lin_expr(coro_builder *b, coro_lin_state *st,
                          const anl_sexpr *e, bool consume,
                          const anl_sexpr *at) {
  imp_ctx *ctx = b->rw->ctx;
  if (e == NULL) return true;
  if (is_atom(e)) {
    coro_lin_var *v = coro_lin_lookup_mut(st, e);
    if (v == NULL || v->type != CORO_TY_STRING) return true;
    if (v->moved) return coro_lin_fail_moved(ctx, e);
    if (consume) v->moved = true;
    return true;
  }
  if (e->kind == ANL_SEXPR_STRING) return true;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) return true;
  const size_t len = e->as.list.len;
  const anl_sexpr *head = e->as.list.items[0];
  if (!is_atom(head)) {
    for (size_t i = 0; i < len; ++i)
      if (!coro_lin_expr(b, st, e->as.list.items[i], consume, at)) return false;
    return true;
  }
  if (atom_is(head, "const") || atom_is(head, "sizeof") ||
      atom_is(head, "alignof") || atom_is(head, "offsetof") ||
      atom_is(head, "fnref") || atom_is(head, "export.fnptr") ||
      atom_is(head, "ptr.null") || atom_is(head, "extern.global.get"))
    return true;
  if (atom_is(head, "string") || atom_is(head, "result.err")) return true;
  if (atom_is(head, "result.ok") && len == 2u)
    return coro_lin_expr(b, st, e->as.list.items[1], consume, at);
  if (atom_is(head, "try") && len == 2u)
    return coro_lin_expr(b, st, e->as.list.items[1], true, at);
  if ((head->as.atom.len >= 4u &&
       memcmp(head->as.atom.data, "str.", 4u) == 0) ||
      atom_is(head, "print") || atom_is(head, "println") ||
      atom_is(head, "eprint") || atom_is(head, "eprintln")) {
    for (size_t i = 1u + (atom_is(head, "str.unpin") ? 0u : 0u); i < len; ++i)
      if (!coro_lin_expr(b, st, e->as.list.items[i], false, at)) return false;
    return true;
  }
  if (atom_is(head, "call") || atom_is(head, "call.fn") ||
      atom_is(head, "call.trait") || atom_is(head, "call.extern")) {
    size_t start = 1u;
    if (atom_is(head, "call.trait") && len >= 3u) start = 3u;
    if (atom_is(head, "call.extern") && len >= 3u) start = 3u;
    for (size_t i = start; i < len; ++i)
      if (!coro_lin_expr(b, st, e->as.list.items[i], true, at)) return false;
    return true;
  }
  if (atom_is(head, "if") && len == 4u) {
    if (!coro_lin_expr(b, st, e->as.list.items[1], false, at)) return false;
    coro_lin_state base = *st;
    coro_lin_state ta = base;
    if (!coro_lin_expr(b, &ta, e->as.list.items[2], consume, at)) return false;
    coro_lin_state tb = base;
    if (!coro_lin_expr(b, &tb, e->as.list.items[3], consume, at)) return false;
    coro_lin_merge(st, &ta, &tb);
    return true;
  }
  if (atom_is(head, "match") && len >= 4u) {
    if (!coro_lin_expr(b, st, e->as.list.items[1], false, at)) return false;
    coro_lin_state base = *st;
    coro_lin_state merged = base;
    bool have = false;
    for (size_t i = 3u; i < len; i += 2u) {
      coro_lin_state br = base;
      if (!coro_lin_expr(b, &br, e->as.list.items[i], consume, at)) return false;
      if (!have) { merged = br; have = true; }
      else {
        coro_lin_state tmp;
        coro_lin_merge(&tmp, &merged, &br);
        merged = tmp;
      }
    }
    if (have) *st = merged;
    return true;
  }
  for (size_t i = 1u; i < len; ++i)
    if (!coro_lin_expr(b, st, e->as.list.items[i], consume, at)) return false;
  return true;
}

static bool coro_lin_block(coro_builder *b, coro_lin_state *st,
                           const anl_sexpr *const *items, size_t lo,
                           size_t hi, bool scope);

static bool coro_lin_branch(coro_builder *b, coro_lin_state *st,
                            const anl_sexpr *body, bool scope) {
  if (form_is(body, "do"))
    return coro_lin_block(b, st,
                          (const anl_sexpr *const *)body->as.list.items, 1u,
                          body->as.list.len, scope);
  return coro_lin_block(b, st, &body, 0u, 1u, scope);
}

static bool coro_lin_stmt(coro_builder *b, coro_lin_state *st,
                          const anl_sexpr *stm) {
  if (!is_list(stm) || stm->as.list.len == 0u) return true;
  const anl_sexpr *head = stm->as.list.items[0];
  if (!is_atom(head)) return coro_lin_expr(b, st, stm, true, stm);
  const size_t len = stm->as.list.len;
  if (atom_is(head, "defer"))
    return coro_fail_unsupported(b->rw->ctx, stm,
                                 "defer is not supported inside coro");
  if (atom_is(head, "let")) {
    if (len != 3u || !is_atom(stm->as.list.items[1])) return true;
    const anl_sexpr *rhs = stm->as.list.items[2];
    if (!coro_lin_expr(b, st, rhs, true, stm)) return false;
    coro_type ty = coro_lin_is_string_expr(b, st, rhs) ? CORO_TY_STRING
                                                       : CORO_TY_I64;
    if (!coro_lin_declare(st, stm->as.list.items[1], ty)) return true;
    return true;
  }
  if (atom_is(head, "set")) {
    if (len != 3u || !is_atom(stm->as.list.items[1])) return true;
    if (!coro_lin_expr(b, st, stm->as.list.items[2], true, stm)) return false;
    coro_lin_var *v = coro_lin_lookup_mut(st, stm->as.list.items[1]);
    if (v != NULL && v->type == CORO_TY_STRING) v->moved = false;
    return true;
  }
  if (atom_is(head, "yield") || atom_is(head, "return")) {
    if (len != 2u) return true;
    return coro_lin_expr(b, st, stm->as.list.items[1], true, stm);
  }
  if (atom_is(head, "if")) {
    if (len < 2u) return true;
    if (!coro_lin_expr(b, st, stm->as.list.items[1], false, stm)) return false;
    coro_lin_state base = *st;
    coro_lin_state ta = base;
    if (len >= 3u && !coro_lin_branch(b, &ta, stm->as.list.items[2], true))
      return false;
    coro_lin_state tb = base;
    if (len >= 4u && !coro_lin_branch(b, &tb, stm->as.list.items[3], true))
      return false;
    coro_lin_merge(st, &ta, &tb);
    return true;
  }
  if (atom_is(head, "while")) {
    if (len < 2u) return true;
    if (!coro_lin_expr(b, st, stm->as.list.items[1], false, stm)) return false;
    coro_lin_state base = *st;
    coro_lin_state body = base;
    if (len >= 3u && !coro_lin_branch(b, &body, stm->as.list.items[2], true))
      return false;
    coro_lin_merge(st, &base, &body);
    return true;
  }
  if (atom_is(head, "for")) {
    if (len != 5u) return true;
    if (!coro_lin_expr(b, st, stm->as.list.items[2], false, stm) ||
        !coro_lin_expr(b, st, stm->as.list.items[3], false, stm))
      return false;
    coro_lin_state base = *st;
    coro_lin_state body = base;
    if (!coro_lin_branch(b, &body, stm->as.list.items[4], true)) return false;
    coro_lin_merge(st, &base, &body);
    return true;
  }
  if (atom_is(head, "loop")) {
    if (len != 2u) return true;
    coro_lin_state base = *st;
    coro_lin_state body = base;
    if (!coro_lin_branch(b, &body, stm->as.list.items[1], true)) return false;
    coro_lin_merge(st, &base, &body);
    return true;
  }
  if (atom_is(head, "match")) {
    if (len < 2u) return true;
    if (!coro_lin_expr(b, st, stm->as.list.items[1], false, stm)) return false;
    coro_lin_state base = *st;
    coro_lin_state merged = base;
    bool have = false;
    for (size_t i = 3u; i < len; i += 2u) {
      coro_lin_state br = base;
      if (!coro_lin_branch(b, &br, stm->as.list.items[i], true)) return false;
      if (!have) { merged = br; have = true; }
      else {
        coro_lin_state tmp;
        coro_lin_merge(&tmp, &merged, &br);
        merged = tmp;
      }
    }
    if (have) *st = merged;
    return true;
  }
  if (atom_is(head, "call") || atom_is(head, "call.trait") ||
      atom_is(head, "call.fn") || atom_is(head, "print") ||
      atom_is(head, "println") || atom_is(head, "eprint") ||
      atom_is(head, "eprintln"))
    return coro_lin_expr(b, st, stm, false, stm);
  if (atom_is(head, "break") || atom_is(head, "continue") ||
      atom_is(head, "unsafe") || atom_is(head, "coro") ||
      atom_is(head, "await") || atom_is(head, "try") ||
      atom_is(head, "drop"))
    return true;
  return coro_lin_expr(b, st, stm, false, stm);
}

static bool coro_lin_block(coro_builder *b, coro_lin_state *st,
                           const anl_sexpr *const *items, size_t lo,
                           size_t hi, bool scope) {
  if (scope && !coro_lin_push_scope(st)) return true;
  for (size_t i = lo; i < hi; ++i) {
    if (!coro_lin_stmt(b, st, items[i])) return false;
  }
  if (scope) coro_lin_pop_scope(st);
  return true;
}

static bool coro_linear_check_body(coro_builder *b, const anl_sexpr *decl,
                                   size_t body_start) {
  if (!b->string_mode) return true;
  coro_lin_state st;
  memset(&st, 0, sizeof(st));
  for (size_t i = 0; i < b->param_count; ++i) {
    coro_type ty = b->params[i]->type == CORO_TY_STRING ? CORO_TY_STRING
                                                        : CORO_TY_I64;
    if (!coro_lin_declare(&st, b->params[i]->source, ty)) return true;
  }
  return coro_lin_block(b, &st,
                        (const anl_sexpr *const *)decl->as.list.items,
                        body_start, decl->as.list.len, false);
}

static bool coro_type_expr_has_closure(const anl_sexpr *t) {
  if (!is_list(t) || t->as.list.len == 0u) return false;
  if (is_atom(t->as.list.items[0]) &&
      (atom_is(t->as.list.items[0], "closure") ||
       atom_is(t->as.list.items[0], "capture-env"))) {
    return true;
  }
  for (size_t i = 0; i < t->as.list.len; ++i) {
    if (coro_type_expr_has_closure(t->as.list.items[i])) return true;
  }
  return false;
}

static bool coro_expr_has_closure(const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0u) return false;
  if (is_atom(e->as.list.items[0]) &&
      (atom_is(e->as.list.items[0], "closure") ||
       atom_is(e->as.list.items[0], "capture-env"))) {
    return true;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (coro_expr_has_closure(e->as.list.items[i])) return true;
  }
  return false;
}

static bool write_coro_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (!decl || decl->kind != ANL_SEXPR_LIST || decl->as.list.len < 7u ||
      !is_atom(decl->as.list.items[1]))
    return coro_fail_type(
        ctx, decl,
        "coro must be (coro NAME (params ...) (ret i64) (yield i64) (effects ...) BODY...)");
  const anl_sexpr *name = decl->as.list.items[1];
  size_t base = 2u;
  while (base < decl->as.list.len &&
         (form_is(decl->as.list.items[base], "private") ||
          form_is(decl->as.list.items[base], "pub")))
    base++;
  if (base < decl->as.list.len && form_is(decl->as.list.items[base], "doc"))
    base++;
  if (decl->as.list.len < base + 5u)
    return coro_fail_type(ctx, decl, "coro signature incomplete");
  const anl_sexpr *params = decl->as.list.items[base];
  const anl_sexpr *ret = decl->as.list.items[base + 1u];
  const anl_sexpr *yield = decl->as.list.items[base + 2u];
  const anl_sexpr *effects = decl->as.list.items[base + 3u];
  size_t body_start = base + 4u;
  if (!form_is(params, "params") || !form_is(ret, "ret") ||
      !form_is(yield, "yield") || !form_is(effects, "effects"))
    return coro_fail_type(
        ctx, decl, "coro signature must be params/ret/yield/effects");
  if (ret->as.list.len != 2u || yield->as.list.len != 2u)
    return coro_fail_type(ctx, ret, "coro ret/yield must name a scalar type");
  const anl_sexpr *ret_tx = ret->as.list.items[1];
  const anl_sexpr *yield_tx = yield->as.list.items[1];
  if (coro_type_expr_has_closure(ret_tx) ||
      coro_type_expr_has_closure(yield_tx)) {
    return coro_fail_unsupported(
        ctx, decl,
        "closure values are not supported in coroutine slots in this version");
  }
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *param = params->as.list.items[i];
    if (is_list(param) && param->as.list.len == 2u &&
        coro_type_expr_has_closure(param->as.list.items[1])) {
      return coro_fail_unsupported(
          ctx, param->as.list.items[1],
          "closure values are not supported in coroutine slots in this version");
    }
  }
  for (size_t i = body_start; i < decl->as.list.len; ++i) {
    if (coro_expr_has_closure(decl->as.list.items[i])) {
      return coro_fail_unsupported(
          ctx, decl->as.list.items[i],
          "closure is not supported inside coro");
    }
  }
  bool result_mode = false;
  bool ret_is_result = false;
  coro_type ret_ty = CORO_TY_UNKNOWN;
  if (is_list(ret_tx) && ret_tx->as.list.len == 2u &&
      atom_is(ret_tx->as.list.items[0], "result")) {
    result_mode = true;
    ret_is_result = true;
    ret_ty = coro_type_from_atom(ret_tx->as.list.items[1]);
  } else {
    ret_ty = coro_type_from_atom(ret_tx);
  }
  coro_type yield_ty = coro_type_from_atom(yield_tx);
  /* Owned string slots are enabled for result-returning string coroutines
     `(ret (result string))` + `(yield string)`. Scalar coroutines keep the
     existing Copy-scalar-only surface and diagnostics. */
  bool string_mode = ret_is_result && ret_ty == CORO_TY_STRING &&
                     yield_ty == CORO_TY_STRING;
  if (!string_mode) {
    if (!coro_type_is_scalar(ret_ty))
      return coro_fail_scalar_type(ctx, ret_tx, "ret");
    if (!coro_type_is_scalar(yield_ty))
      return coro_fail_scalar_type(ctx, yield_tx, "yield");
  }
  if (ret_ty != yield_ty)
    return coro_fail_type_mismatch(
        ctx, yield, "coro ret and yield types must match");
  size_t param_count = params->as.list.len - 1u;
  if (param_count > CORO_MAX_PARAMS)
    return coro_fail_unsupported(ctx, params, "too many coro params");
  coro_type ptypes[CORO_MAX_PARAMS];
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *p = params->as.list.items[i];
    if (!is_list(p) || p->as.list.len != 2u ||
        !is_atom(p->as.list.items[0]) || !is_atom(p->as.list.items[1]))
      return coro_fail_type(ctx, p, "coro param must be (NAME TYPE)");
    const anl_sexpr *pname = p->as.list.items[0];
    for (size_t j = 1; j < i; ++j) {
      const anl_sexpr *prev = params->as.list.items[j];
      if (is_list(prev) && prev->as.list.len == 2u &&
          coro_atom_same(prev->as.list.items[0], pname))
        return coro_fail_at(ctx, ANL_DIAG_TYPE_INVALID, "ANL", pname,
                            "duplicate variable");
    }
    if (!coro_check_binding_name(ctx, rw->mod, pname)) return false;
    coro_type pty = coro_type_from_atom(p->as.list.items[1]);
    if (!coro_type_is_scalar(pty) &&
        !(pty == CORO_TY_STRING && string_mode))
      return coro_fail_scalar_type(ctx, p->as.list.items[1], "param");
    ptypes[i - 1u] = pty;
  }
  coro_builder b;
  memset(&b, 0, sizeof(b));
  b.rw = rw;
  b.effects = effects;
  b.param_count = param_count;
  b.ret_type = ret_ty;
  b.yield_type = yield_ty;
  b.result_mode = result_mode;
  b.string_mode = string_mode;
  bool pfx_ok = false;
  char pfxbuf[24];
  for (size_t attempt = 0; attempt < 16u; ++attempt) {
    int pn = attempt == 0
                 ? snprintf(pfxbuf, sizeof pfxbuf, "coro_")
                 : snprintf(pfxbuf, sizeof pfxbuf, "coro%zu_", attempt);
    if (pn <= 0 || (size_t)pn >= sizeof pfxbuf) break;
    if (!coro_params_prefix_clash(rw->mod, params, pfxbuf)) {
      pfx_ok = true;
      break;
    }
  }
  if (!pfx_ok)
    return coro_fail_unsupported(ctx, params,
                                 "too many coro internal name clashes");
  snprintf(b.coro_pfx, sizeof b.coro_pfx, "%s", pfxbuf);
  b.coro_pfx_len = strlen(b.coro_pfx);
  snprintf(b.coro_hname, sizeof b.coro_hname, "%sh", b.coro_pfx);
  snprintf(b.coro_stname, sizeof b.coro_stname, "%sst", b.coro_pfx);
  const coro_ref_table *saved_refs = rw->coro_refs;
  bool ok = false;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *pn = params->as.list.items[i]->as.list.items[0];
    coro_binding *bind = coro_new_param(&b, pn, ptypes[i - 1u], i - 1u);
    if (bind == NULL) goto done;
    b.params[i - 1u] = bind;
    if (!coro_env_push(&b, pn, bind)) goto done;
  }
  if (!coro_linear_check_body(&b, decl, body_start)) goto done;
  int fb = coro_add_state(&b, CORO_SK_FALLBACK);
  if (fb < 0) {
    coro_fail_unsupported(ctx, decl, "too many coro states");
    goto done;
  }
  size_t entry = (size_t)fb;
  if (!coro_compile_block(
          &b, (const anl_sexpr *const *)decl->as.list.items, body_start,
          decl->as.list.len, (size_t)fb, (size_t)-1, (size_t)-1, &entry))
    goto done;
  const size_t total_slots = param_count + b.local_count;
  char desc[CORO_MAX_SLOTS];
  size_t desc_len = 0;
  for (size_t pi = 0; pi < param_count; ++pi)
    desc[desc_len++] = coro_type_desc_char(ptypes[pi]);
  for (size_t li = 0; li < b.local_count; ++li)
    desc[desc_len++] = coro_type_desc_char(b.locals[li]->type);

  /* Factory: NAME_new */
  if (!append_s(ctx, out, "    (fn ") ||
      !write_gen_name(rw, out, name, "_new") || !append_s(ctx, out, "\n      ") ||
      !write_expr(rw, out, params) || !append_s(ctx, out, "\n      (ret i64)\n      ") ||
      !write_expr(rw, out, effects) ||
      !append_s(ctx, out, "\n      (let ") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, " (coro.new_typed (const i64 ") ||
      !appendf(ctx, out, "%zu", entry) ||
      !append_s(ctx, out, ") (const u32 ") ||
      !appendf(ctx, out, "%zu", total_slots) ||
      !append_s(ctx, out, ") \"") ||
      (desc_len > 0u && !append(ctx, out, desc, desc_len)) ||
      !append_s(ctx, out, "\")) "))
    goto done;
  for (size_t i = 1; i < params->as.list.len; ++i) {
    const anl_sexpr *pn = params->as.list.items[i]->as.list.items[0];
    if (!append_s(ctx, out, "(if (coro.slot_set_typed ") ||
        !append_s(ctx, out, b.coro_hname) ||
        !append_s(ctx, out, " (const u32 ") ||
        !appendf(ctx, out, "%zu", i - 1u) || !append_s(ctx, out, ") ") ||
        !append_s(ctx, out, coro_type_name(ptypes[i - 1u])) ||
        !append_s(ctx, out, " ") ||
        !write_atom_raw(ctx, out, pn) || !append_s(ctx, out, ") (do) (do)) "))
      goto done;
  }
  if (!append_s(ctx, out, "(return ") || !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, "))\n"))
    goto done;

  /* Resume: NAME_next */
  char ret_type_text[64];
  int rtn = result_mode
                ? snprintf(ret_type_text, sizeof ret_type_text,
                           "(result %s)", coro_type_name(ret_ty))
                : snprintf(ret_type_text, sizeof ret_type_text, "%s",
                           coro_type_name(ret_ty));
  if (rtn <= 0 || (size_t)rtn >= sizeof ret_type_text) goto done;
  if (!append_s(ctx, out, "    (fn ") ||
      !write_gen_name(rw, out, name, "_next") ||
      !append_s(ctx, out, "\n      (params (") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, " i64))\n      (ret ") ||
      !append_s(ctx, out, ret_type_text) || !append_s(ctx, out, ")\n      ") ||
      !write_expr(rw, out, effects) ||
      !append_s(ctx, out, "\n      (let ") ||
      !append_s(ctx, out, b.coro_stname) ||
      !append_s(ctx, out, " (coro.state ") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, ")) "))
    goto done;
  for (size_t pi = 1; pi < params->as.list.len; ++pi) {
    const anl_sexpr *pn = params->as.list.items[pi]->as.list.items[0];
    if (!append_s(ctx, out, "(let ") || !write_atom_raw(ctx, out, pn) ||
        !append_s(ctx, out, " (coro.slot_get_typed ") ||
        !append_s(ctx, out, b.coro_hname) ||
        !append_s(ctx, out, " (const u32 ") ||
        !appendf(ctx, out, "%zu", pi - 1u) || !append_s(ctx, out, ") ") ||
        !append_s(ctx, out, coro_type_name(ptypes[pi - 1u])) ||
        !append_s(ctx, out, ")) "))
      goto done;
  }
  rw->coro_refs = &b.refs;
  for (size_t li = 0; li < b.local_count; ++li) {
    const coro_binding *bind = b.locals[li];
    if (!append_s(ctx, out, "(let ") ||
        !append(ctx, out, bind->gen_name, bind->gen_len) ||
        !append_s(ctx, out, " ") ||
        !coro_emit_load_slot(&b, out, bind) || !append_s(ctx, out, ") "))
      goto done;
  }
  if (!append_s(ctx, out, "(while (const bool true) (do ")) goto done;
  for (size_t si = 0; si < b.state_count; ++si) {
    const coro_state *st = &b.states[si];
    if (!append_s(ctx, out, "(if (eq ") ||
        !append_s(ctx, out, b.coro_stname) ||
        !append_s(ctx, out, " (const i64 ") ||
        !appendf(ctx, out, "%zu", si) || !append_s(ctx, out, ")) (do "))
      goto done;
    switch (st->kind) {
      case CORO_SK_LET:
      case CORO_SK_SET: {
        const coro_binding *bind = st->var;
        if (!append_s(ctx, out, "(set ") ||
            !append(ctx, out, bind->gen_name, bind->gen_len) ||
            !append_s(ctx, out, " ") || !write_expr(rw, out, st->expr) ||
            !append_s(ctx, out, ") ") ||
            !coro_emit_store_slot(&b, out, bind) ||
            !append_s(ctx, out, "(set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        break;
      }
      case CORO_SK_COPY: {
        if (!append_s(ctx, out, "(set ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " ") ||
            !append(ctx, out, st->aux->gen_name, st->aux->gen_len) ||
            !append_s(ctx, out, ") ") ||
            !coro_emit_store_slot(&b, out, st->var) ||
            !append_s(ctx, out, "(set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        break;
      }
      case CORO_SK_CALL: {
        if (!write_expr(rw, out, st->expr) ||
            !append_s(ctx, out, " (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        break;
      }
      case CORO_SK_IF: {
        if (!append_s(ctx, out, "(if ") || !write_expr(rw, out, st->expr) ||
            !append_s(ctx, out, " (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->tstate) ||
            !append_s(ctx, out, "))) (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->estate) ||
            !append_s(ctx, out, ")))) "))
          goto done;
        break;
      }
      case CORO_SK_YIELD: {
        if (!coro_emit_persist_strings(&b, out)) goto done;
        if (!append_s(ctx, out, "(coro.set_state ") ||
            !append_s(ctx, out, b.coro_hname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        if (!coro_emit_return_expr(&b, out, st->expr, false) ||
            !append_s(ctx, out, " "))
          goto done;
        break;
      }
      case CORO_SK_RETURN: {
        if (!append_s(ctx, out, "(coro.set_done ") ||
            !append_s(ctx, out, b.coro_hname) ||
            !append_s(ctx, out, " (const bool true)) "))
          goto done;
        if (!coro_emit_return_expr(&b, out, st->expr, st->raw_result) ||
            !append_s(ctx, out, " "))
          goto done;
        break;
      }
      case CORO_SK_TRY: {
        char rtmp[64], ktmp[64], ttmp[64];
        int nr = snprintf(rtmp, sizeof rtmp, "%sr%zu", b.coro_pfx, si);
        int nk = snprintf(ktmp, sizeof ktmp, "%sk%zu", b.coro_pfx, si);
        int nt = snprintf(ttmp, sizeof ttmp, "%st%zu", b.coro_pfx, si);
        if (nr <= 0 || (size_t)nr >= sizeof rtmp ||
            nk <= 0 || (size_t)nk >= sizeof ktmp ||
            nt <= 0 || (size_t)nt >= sizeof ttmp)
          goto done;
        if (!append_s(ctx, out, "(let ") || !append_s(ctx, out, rtmp) ||
            !append_s(ctx, out, " ") || !write_expr(rw, out, st->expr) ||
            !append_s(ctx, out, ") (let ") || !append_s(ctx, out, ktmp) ||
            !append_s(ctx, out, " (match ") || !append_s(ctx, out, rtmp) ||
            !append_s(ctx, out, " (ok ") || !append_s(ctx, out, ttmp) ||
            !append_s(ctx, out, ") (do (set ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " ") || !append_s(ctx, out, ttmp) ||
            !append_s(ctx, out, ") ") ||
            !coro_emit_store_slot(&b, out, st->var) ||
            !append_s(ctx, out, "(const bool true)) (err) (const bool false))) ") ||
            !append_s(ctx, out, "(if ") || !append_s(ctx, out, ktmp) ||
            !append_s(ctx, out, " (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, "))) (do (coro.set_done ") ||
            !append_s(ctx, out, b.coro_hname) ||
            !append_s(ctx, out,
                      " (const bool true)) (return (result.err (result ") ||
            !append_s(ctx, out, coro_type_name(b.ret_type)) ||
            !append_s(ctx, out, "))))) "))
          goto done;
        break;
      }
      case CORO_SK_GOTO: {
        if (!append_s(ctx, out, "(set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        break;
      }
      case CORO_SK_FOR_HEAD: {
        if (!append_s(ctx, out, "(if (lt ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " ") ||
            !append(ctx, out, st->aux->gen_name, st->aux->gen_len) ||
            !append_s(ctx, out, ") (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->tstate) ||
            !append_s(ctx, out, "))) (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->estate) ||
            !append_s(ctx, out, ")))) "))
          goto done;
        break;
      }
      case CORO_SK_FOR_INC: {
        if (!append_s(ctx, out, "(set ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " (add ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " (const ") ||
            !append_s(ctx, out, coro_type_name(st->var->type)) ||
            !append_s(ctx, out, " 1))) ") ||
            !coro_emit_store_slot(&b, out, st->var) ||
            !append_s(ctx, out, "(set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->next) ||
            !append_s(ctx, out, ")) "))
          goto done;
        break;
      }
      case CORO_SK_MATCH_COND: {
        if (!append_s(ctx, out, "(if (eq ") ||
            !append(ctx, out, st->var->gen_name, st->var->gen_len) ||
            !append_s(ctx, out, " (const ") ||
            !append_s(ctx, out, coro_type_name(st->var->type)) ||
            !append_s(ctx, out, " ") ||
            !write_atom_raw(ctx, out, st->lit) ||
            !append_s(ctx, out, ")) (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->tstate) ||
            !append_s(ctx, out, "))) (do (set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (const i64 ") ||
            !appendf(ctx, out, "%zu", st->estate) ||
            !append_s(ctx, out, ")))) "))
          goto done;
        break;
      }
      case CORO_SK_MATCH_PLAN: {
        const struct coro_match_plan *plan = st->plan;
        if (plan == NULL) goto done;
        if (!append_s(ctx, out, "(set ") ||
            !append_s(ctx, out, b.coro_stname) ||
            !append_s(ctx, out, " (match ") ||
            !write_expr(rw, out, plan->scrut))
          goto done;
        for (size_t bi = 0; bi < plan->branch_count; ++bi) {
          if (!append_s(ctx, out, " ") ||
              !coro_emit_apat(&b, out, plan->branches[bi].pattern) ||
              !append_s(ctx, out, " (do ") ||
              !coro_emit_apat_stores(&b, out,
                                     plan->branches[bi].pattern) ||
              !append_s(ctx, out, "(const i64 ") ||
              !appendf(ctx, out, "%zu", plan->branches[bi].entry) ||
              !append_s(ctx, out, "))"))
            goto done;
        }
        if (!append_s(ctx, out, ")) ")) goto done;
        break;
      }
      case CORO_SK_FALLBACK:
      default: {
        if (!append_s(ctx, out, "(coro.set_done ") ||
            !append_s(ctx, out, b.coro_hname) ||
            !append_s(ctx, out, " (const bool true)) ") ||
            !coro_emit_zero_return(&b, out, b.ret_type) ||
            !append_s(ctx, out, " "))
          goto done;
        break;
      }
    }
    if (!append_s(ctx, out, ") (do)) ")) goto done;
  }
  if (!append_s(ctx, out, "(if (or (lt ") ||
      !append_s(ctx, out, b.coro_stname) ||
      !append_s(ctx, out, " (const i64 0)) (ge ") ||
      !append_s(ctx, out, b.coro_stname) ||
      !append_s(ctx, out, " (const i64 ") ||
      !appendf(ctx, out, "%zu", b.state_count) ||
      !append_s(ctx, out, "))) (do (coro.set_done ") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, " (const bool true)) ") ||
      !coro_emit_zero_return(&b, out, b.ret_type) ||
      !append_s(ctx, out, ") (do)) ") ||
      !append_s(ctx, out, ")) ") ||
      !coro_emit_zero_return(&b, out, b.ret_type) ||
      !append_s(ctx, out, ")\n"))
    goto done;

  /* Done/free helpers */
  if (!append_s(ctx, out, "    (fn ") ||
      !write_gen_name(rw, out, name, "_done") ||
      !append_s(ctx, out, "\n      (params (") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, " i64))\n      (ret bool)\n      ") ||
      !write_expr(rw, out, effects) ||
      !append_s(ctx, out, " (return (coro.done ") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, ")))\n"))
    goto done;
  if (!append_s(ctx, out, "    (fn ") ||
      !write_gen_name(rw, out, name, "_free") ||
      !append_s(ctx, out, "\n      (params (") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, " i64))\n      (ret unit)\n      ") ||
      !write_expr(rw, out, effects) ||
      !append_s(ctx, out, " (coro.free ") ||
      !append_s(ctx, out, b.coro_hname) ||
      !append_s(ctx, out, ") (return (const unit)))\n"))
    goto done;
  ok = true;
done:
  rw->coro_refs = saved_refs;
  free(b.refs.items);
  return ok;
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
  const anl_sexpr *saved_trait_gat = rw->gat_params;
  rw->tparams = NULL;
  rw->gat_params = NULL;
  const anl_sexpr **saved_assoc = rw->assoc_names;
  size_t saved_count = rw->assoc_count;
  size_t saved_cap = rw->assoc_cap;
  rw->assoc_names = NULL;
  rw->assoc_count = 0;
  rw->assoc_cap = 0;
  for (size_t i = 2; i < decl->as.list.len; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (form_is(item, "assoc") &&
        (item->as.list.len == 3u || item->as.list.len == 4u) &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2])) {
      if (!imp_assoc_push(ctx, &rw->assoc_names, &rw->assoc_count,
                          &rw->assoc_cap, item->as.list.items[2])) {
        rw->assoc_names = saved_assoc;
        rw->assoc_count = saved_count;
        rw->assoc_cap = saved_cap;
        return false;
      }
    }
  }
  bool ok = true;
  for (size_t i = 2; i < decl->as.list.len && ok; ++i) {
    const anl_sexpr *item = decl->as.list.items[i];
    if (!append_s(ctx, out, "\n")) {
      ok = false;
      break;
    }
    if (form_is(item, "assoc") &&
        (item->as.list.len == 3u || item->as.list.len == 4u) &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2])) {
      ok = append_s(ctx, out, "      (assoc type ") &&
           write_atom_raw(ctx, out, item->as.list.items[2]);
      if (ok && item->as.list.len == 4u) {
        ok = append_s(ctx, out, " ") &&
             write_expr(rw, out, item->as.list.items[3]);
      }
      if (ok) ok = append_s(ctx, out, ")");
    } else if (form_is(item, "assoc") && item->as.list.len == 5u &&
               is_atom(item->as.list.items[1]) &&
               atom_is(item->as.list.items[1], "const") &&
               is_atom(item->as.list.items[2])) {
      bool saved_consts = rw->consts_enabled;
      rw->consts_enabled = true;
      ok = append_s(ctx, out, "      (assoc const ") &&
           write_atom_raw(ctx, out, item->as.list.items[2]) &&
           append_s(ctx, out, " ") &&
           write_type(rw, out, item->as.list.items[3]) &&
           append_s(ctx, out, " ") &&
           write_expr(rw, out, item->as.list.items[4]) &&
           append_s(ctx, out, ")");
      rw->consts_enabled = saved_consts;
    } else if (form_is(item, "supertrait") ||
               form_is(item, "supertraits")) {
      if (item->as.list.len < 2u) {
        ok = fail(ctx, "supertrait clause must list trait names");
        break;
      }
      ok = append_s(ctx, out, "      (") &&
           write_atom_raw(ctx, out, item->as.list.items[0]);
      for (size_t j = 1; ok && j < item->as.list.len; ++j) {
        const anl_sexpr *sup = item->as.list.items[j];
        if (!is_atom(sup)) {
          ok = fail(ctx, "supertrait clause must list trait names");
          break;
        }
        size_t sl = 0;
        const char *sn = resolve_trait_name(rw, sup->as.atom.data,
                                            sup->as.atom.len, &sl);
        if (sn == NULL) {
          ok = false;
          break;
        }
        ok = append_s(ctx, out, " ") && append(ctx, out, sn, sl);
      }
      if (ok) ok = append_s(ctx, out, ")");
    } else if (form_is(item, "fn")) {
      ok = write_trait_or_impl_method(rw, out, item, true);
    } else {
      ok = write_expr(rw, out, item);
    }
  }
  rw->tparams = saved_tp;
  rw->gat_params = saved_trait_gat;
  rw->assoc_names = saved_assoc;
  rw->assoc_count = saved_count;
  rw->assoc_cap = saved_cap;
  if (!ok) return false;
  return append_s(ctx, out, ")\n");
}

static bool write_bounds_form(imp_rew *rw, anl_buf *out,
                              const anl_sexpr *form);

static bool write_impl_decl(imp_rew *rw, const anl_sexpr *decl) {
  imp_ctx *ctx = rw->ctx;
  anl_buf *out = &ctx->decls;
  if (!form_is(decl, "impl") || decl->as.list.len < 3u) {
    return fail(ctx, "malformed impl declaration");
  }
  const anl_sexpr **items = (const anl_sexpr **)decl->as.list.items;
  const size_t len = decl->as.list.len;
  size_t pos = 1;
  const anl_sexpr *tp_form = NULL;
  if (pos < len && form_is(items[pos], "type-params")) {
    tp_form = items[pos];
    pos += 1u;
  }
  const anl_sexpr *bounds_form = NULL;
  if (pos < len && (form_is(items[pos], "bounds") ||
                    form_is(items[pos], "where"))) {
    bounds_form = items[pos];
    pos += 1u;
  }
  if (pos + 2u > len || !is_atom(items[pos])) {
    return fail(ctx, "malformed impl declaration");
  }
  const anl_sexpr *tname = items[pos];
  const anl_sexpr *target = items[pos + 1u];
  const size_t method_start = pos + 2u;
  size_t tl = 0;
  const char *tn = resolve_trait_name(rw, tname->as.atom.data,
                                      tname->as.atom.len, &tl);
  if (tn == NULL) return false;
  const anl_sexpr *saved_tp = rw->tparams;
  const anl_sexpr *saved_impl_gat = rw->gat_params;
  rw->tparams = tp_form;
  rw->gat_params = NULL;
  if (!append_s(ctx, out, "    (impl")) {
    rw->tparams = saved_tp;
    return false;
  }
  if (tp_form != NULL &&
      (!append_s(ctx, out, " ") || !write_expr(rw, out, tp_form))) {
    rw->tparams = saved_tp;
    return false;
  }
  if (bounds_form != NULL &&
      (!append_s(ctx, out, " ") || !write_bounds_form(rw, out, bounds_form))) {
    rw->tparams = saved_tp;
    return false;
  }
  if (!append_s(ctx, out, " ") || !append(ctx, out, tn, tl) ||
      !append_s(ctx, out, " ") || !write_type(rw, out, target)) {
    rw->tparams = saved_tp;
    rw->gat_params = saved_impl_gat;
    return false;
  }
  const anl_sexpr **saved_assoc = rw->assoc_names;
  size_t saved_assoc_count = rw->assoc_count;
  size_t saved_assoc_cap = rw->assoc_cap;
  rw->assoc_names = NULL;
  rw->assoc_count = 0;
  rw->assoc_cap = 0;
  bool impl_ok = true;
  for (size_t i = method_start; i < len && impl_ok; ++i) {
    if (!append_s(ctx, out, "\n")) {
      impl_ok = false;
      break;
    }
    const anl_sexpr *item = items[i];
    if (form_is(item, "assoc") && item->as.list.len == 4u &&
        is_atom(item->as.list.items[1]) &&
        atom_is(item->as.list.items[1], "type") &&
        is_atom(item->as.list.items[2])) {
      impl_ok = append_s(ctx, out, "      (assoc type ") &&
                write_atom_raw(ctx, out, item->as.list.items[2]) &&
                append_s(ctx, out, " ") &&
                write_type(rw, out, item->as.list.items[3]) &&
                append_s(ctx, out, ")");
    } else if (form_is(item, "assoc") && item->as.list.len == 5u &&
               is_atom(item->as.list.items[1]) &&
               atom_is(item->as.list.items[1], "type") &&
               is_atom(item->as.list.items[2]) &&
               form_is(item->as.list.items[3], "type-params")) {
      const anl_sexpr *gform = item->as.list.items[3];
      const anl_sexpr *saved_gat = rw->gat_params;
      rw->gat_params =
          gform->as.list.len == 2u && is_list(gform->as.list.items[1])
              ? gform->as.list.items[1] : NULL;
      impl_ok = append_s(ctx, out, "      (assoc type ") &&
                write_atom_raw(ctx, out, item->as.list.items[2]) &&
                append_s(ctx, out, " ") &&
                write_expr(rw, out, gform) &&
                append_s(ctx, out, " ") &&
                write_type(rw, out, item->as.list.items[4]) &&
                append_s(ctx, out, ")");
      rw->gat_params = saved_gat;
    } else if (form_is(item, "assoc") && item->as.list.len == 4u &&
               is_atom(item->as.list.items[1]) &&
               atom_is(item->as.list.items[1], "const") &&
               is_atom(item->as.list.items[2])) {
      bool saved_consts = rw->consts_enabled;
      rw->consts_enabled = true;
      impl_ok = append_s(ctx, out, "      (assoc const ") &&
                write_atom_raw(ctx, out, item->as.list.items[2]) &&
                append_s(ctx, out, " ") &&
                write_expr(rw, out, item->as.list.items[3]) &&
                append_s(ctx, out, ")");
      rw->consts_enabled = saved_consts;
    } else if (form_is(item, "fn")) {
      impl_ok = write_trait_or_impl_method(rw, out, item, true);
    } else {
      impl_ok = write_expr(rw, out, item);
    }
  }
  rw->tparams = saved_tp;
  rw->gat_params = saved_impl_gat;
  rw->assoc_names = saved_assoc;
  rw->assoc_count = saved_assoc_count;
  rw->assoc_cap = saved_assoc_cap;
  if (!impl_ok) return false;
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
      /* Imported module code is internal to the importing module: its C ABI
         aliases must not leak into the consumer's dynamic export table. */
      if (!rw->mod->mangled) {
        if (!append_s(ctx, out, "      ") || !write_expr(rw, out, decl->as.list.items[idx]) ||
            !append_s(ctx, out, "\n")) return false;
      }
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

/* --- trait object .anh contract validation (stage 8E) ------------------ */

typedef enum imp_to_status {
  IMP_TO_STATUS_OK = 0,
  IMP_TO_STATUS_VERSION,
  IMP_TO_STATUS_MALFORMED
} imp_to_status;

static bool imp_to_uint(const anl_sexpr *a, unsigned long *out) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM || a->as.atom.len == 0u ||
      a->as.atom.len > 9u)
    return false;
  if (a->as.atom.len > 1u && a->as.atom.data[0] == '0') return false;
  unsigned long v = 0;
  for (size_t i = 0; i < a->as.atom.len; ++i) {
    unsigned char c = (unsigned char)a->as.atom.data[i];
    if (c < '0' || c > '9') return false;
    v = v * 10u + (unsigned long)(c - '0');
  }
  *out = v;
  return true;
}

static bool imp_to_ident_slice(const char *s, size_t n) {
  if (s == NULL || n == 0u) return false;
  unsigned char c0 = (unsigned char)s[0];
  if (!((c0 >= 'A' && c0 <= 'Z') || (c0 >= 'a' && c0 <= 'z')))
    return false;
  for (size_t i = 1; i < n; ++i) {
    unsigned char c = (unsigned char)s[i];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
          (c >= '0' && c <= '9') || c == '_'))
      return false;
  }
  return true;
}

static bool imp_to_qualified(const anl_sexpr *a) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM) return false;
  const char *dot = memchr(a->as.atom.data, '.', a->as.atom.len);
  if (dot == NULL) return false;
  size_t left = (size_t)(dot - a->as.atom.data);
  size_t right = a->as.atom.len - left - 1u;
  if (left == 0u || right == 0u) return false;
  if (memchr(dot + 1, '.', right) != NULL) return false;
  return imp_to_ident_slice(a->as.atom.data, left) &&
         imp_to_ident_slice(dot + 1, right);
}

static bool imp_to_hex16(const anl_sexpr *a) {
  if (a == NULL || a->kind != ANL_SEXPR_ATOM || a->as.atom.len != 16u)
    return false;
  for (size_t i = 0; i < 16u; ++i) {
    char c = a->as.atom.data[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
  }
  return true;
}

static imp_to_status imp_validate_trait_objects_section(
    const anl_sexpr *sec, char *err, size_t errcap) {
  if (!form_is(sec, "trait-objects")) {
    snprintf(err, errcap, "missing trait-objects form");
    return IMP_TO_STATUS_MALFORMED;
  }
  const anl_sexpr *abi = NULL;
  const anl_sexpr *vtables = NULL;
  for (size_t i = 1; i < sec->as.list.len; ++i) {
    const anl_sexpr *child = sec->as.list.items[i];
    if (form_is(child, "abi-version")) {
      if (abi != NULL) {
        snprintf(err, errcap, "duplicate abi-version field");
        return IMP_TO_STATUS_MALFORMED;
      }
      abi = child;
    } else if (form_is(child, "vtables")) {
      if (vtables != NULL) {
        snprintf(err, errcap, "duplicate vtables field");
        return IMP_TO_STATUS_MALFORMED;
      }
      vtables = child;
    } else {
      snprintf(err, errcap, "unexpected or extra field in trait-objects");
      return IMP_TO_STATUS_MALFORMED;
    }
  }
  if (abi == NULL) {
    snprintf(err, errcap, "missing abi-version field");
    return IMP_TO_STATUS_MALFORMED;
  }
  if (abi->as.list.len != 2u) {
    snprintf(err, errcap, "malformed abi-version field");
    return IMP_TO_STATUS_MALFORMED;
  }
  unsigned long version = 0;
  if (!imp_to_uint(abi->as.list.items[1], &version) || version == 0u) {
    snprintf(err, errcap, "malformed abi-version value");
    return IMP_TO_STATUS_MALFORMED;
  }
  if (version != (unsigned long)ANL_VTABLE_ABI_VERSION) {
    snprintf(err, errcap,
             "unsupported trait object ABI version %lu (expected %u)",
             version, (unsigned)ANL_VTABLE_ABI_VERSION);
    return IMP_TO_STATUS_VERSION;
  }
  if (vtables == NULL) {
    snprintf(err, errcap, "missing vtables field");
    return IMP_TO_STATUS_MALFORMED;
  }
  const anl_sexpr *names[64];
  size_t name_count = 0;
  for (size_t i = 1; i < vtables->as.list.len; ++i) {
    const anl_sexpr *vt = vtables->as.list.items[i];
    if (!form_is(vt, "vtable") || vt->as.list.len < 2u ||
        !is_atom(vt->as.list.items[1]) ||
        !imp_to_ident_slice(vt->as.list.items[1]->as.atom.data,
                            vt->as.list.items[1]->as.atom.len)) {
      snprintf(err, errcap, "malformed vtable entry");
      return IMP_TO_STATUS_MALFORMED;
    }
    const anl_sexpr *vn = vt->as.list.items[1];
    for (size_t j = 0; j < name_count; ++j) {
      const anl_sexpr *other = names[j];
      if (other->as.atom.len == vn->as.atom.len &&
          memcmp(other->as.atom.data, vn->as.atom.data,
                 vn->as.atom.len) == 0) {
        snprintf(err, errcap, "duplicate vtable for trait %.*s",
                 (int)vn->as.atom.len, vn->as.atom.data);
        return IMP_TO_STATUS_MALFORMED;
      }
    }
    if (name_count < 64u) names[name_count++] = vn;
    for (size_t j = 2; j < vt->as.list.len; ++j) {
      const anl_sexpr *slot = vt->as.list.items[j];
      if (!form_is(slot, "slot") || slot->as.list.len != 7u) {
        snprintf(err, errcap, "malformed vtable slot");
        return IMP_TO_STATUS_MALFORMED;
      }
      unsigned long idx = 0;
      if (!imp_to_uint(slot->as.list.items[1], &idx) ||
          idx != (unsigned long)(j - 2u)) {
        snprintf(err, errcap, "malformed vtable slot index");
        return IMP_TO_STATUS_MALFORMED;
      }
      if (!imp_to_qualified(slot->as.list.items[2])) {
        snprintf(err, errcap, "malformed vtable slot method");
        return IMP_TO_STATUS_MALFORMED;
      }
      const anl_sexpr *recv = slot->as.list.items[3];
      if (!atom_is(recv, "shared") && !atom_is(recv, "mut") &&
          !atom_is(recv, "static")) {
        snprintf(err, errcap, "malformed vtable slot receiver");
        return IMP_TO_STATUS_MALFORMED;
      }
      const anl_sexpr *eff = slot->as.list.items[4];
      if (!form_is(eff, "effects")) {
        snprintf(err, errcap, "malformed vtable slot effects");
        return IMP_TO_STATUS_MALFORMED;
      }
      for (size_t k = 1; k < eff->as.list.len; ++k) {
        if (eff->as.list.items[k] == NULL ||
            eff->as.list.items[k]->kind != ANL_SEXPR_ATOM ||
            eff->as.list.items[k]->as.atom.len == 0u) {
          snprintf(err, errcap, "malformed vtable slot effects");
          return IMP_TO_STATUS_MALFORMED;
        }
      }
      const anl_sexpr *ret = slot->as.list.items[5];
      bool ret_ok = ret != NULL && (ret->kind == ANL_SEXPR_ATOM ||
                                    ret->kind == ANL_SEXPR_LIST);
      if (ret_ok && ret->kind == ANL_SEXPR_LIST) {
        if (ret->as.list.len == 0u) ret_ok = false;
        for (size_t k = 0; k < ret->as.list.len && ret_ok; ++k) {
          const anl_sexpr *r = ret->as.list.items[k];
          if (r == NULL || (r->kind != ANL_SEXPR_ATOM &&
                            r->kind != ANL_SEXPR_LIST))
            ret_ok = false;
        }
      }
      if (!ret_ok) {
        snprintf(err, errcap, "malformed vtable slot return type");
        return IMP_TO_STATUS_MALFORMED;
      }
      if (!imp_to_hex16(slot->as.list.items[6])) {
        snprintf(err, errcap, "malformed vtable slot signature digest");
        return IMP_TO_STATUS_MALFORMED;
      }
    }
  }
  return IMP_TO_STATUS_OK;
}

static bool imp_push_trait_object_diag(imp_ctx *ctx, const char *path,
                                       const char *msg, anl_diag_code code,
                                       const char *rule) {
  anl_buf m;
  anl_buf_init(&m);
  bool ok = append_s(ctx, &m, "interface ") && append_s(ctx, &m, path) &&
            append_s(ctx, &m, ": ") && append_s(ctx, &m, msg);
  char *copy = NULL;
  if (ok) copy = dup_str(ctx, (const char *)m.data, m.len);
  anl_buf_free(&m);
  if (!ok || copy == NULL) { ctx->oom = true; return false; }
  if (ctx->diags != NULL) {
    anl_diag d = {.code = code, .rule = rule, .node = (size_t)-1,
                  .span = {0, 0}, .message = copy};
    if (!anl_diag_list_push(ctx->diags, d)) { ctx->oom = true; return false; }
  }
  return true;
}

static bool imp_check_trait_objects_root(imp_ctx *ctx, const char *path,
                                         const anl_sexpr *root,
                                         anl_status *out_status) {
  *out_status = ANL_OK;
  if (!is_list(root)) return true;
  const anl_sexpr *sec = NULL;
  size_t count = 0;
  for (size_t i = 0; i < root->as.list.len; ++i) {
    const anl_sexpr *c = root->as.list.items[i];
    if (form_is(c, "trait-objects")) {
      if (sec == NULL) sec = c;
      count++;
    }
  }
  if (count == 0u) return true;
  if (count > 1u) {
    *out_status = ANL_ERR_CHECK;
    return imp_push_trait_object_diag(
        ctx, path, "malformed trait-objects section: duplicate trait-objects section",
        ANL_DIAG_TYPE_INVALID, "INTERFACE");
  }
  char err[256];
  err[0] = '\0';
  imp_to_status st = imp_validate_trait_objects_section(sec, err, sizeof err);
  if (st == IMP_TO_STATUS_OK) return true;
  *out_status = ANL_ERR_CHECK;
  if (st == IMP_TO_STATUS_VERSION) {
    return imp_push_trait_object_diag(ctx, path, err, ANL_DIAG_E_FFI_ABI,
                                      "FFI");
  }
  char msg[384];
  snprintf(msg, sizeof msg, "malformed trait-objects section: %s", err);
  return imp_push_trait_object_diag(ctx, path, msg, ANL_DIAG_TYPE_INVALID,
                                    "INTERFACE");
}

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

static bool append_target_text_raw(imp_ctx *ctx, anl_buf *out,
                                   const anl_sexpr *e) {
  if (is_atom(e)) return append(ctx, out, e->as.atom.data, e->as.atom.len);
  if (!is_list(e)) return append_s(ctx, out, "?");
  if (!append_s(ctx, out, "(")) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (i > 0u && !append_s(ctx, out, " ")) return false;
    if (!append_target_text_raw(ctx, out, e->as.list.items[i])) return false;
  }
  return append_s(ctx, out, ")");
}

static bool check_orphan_impls(imp_ctx *ctx, imp_rew *rw,
                               const anl_sexpr *root) {
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (!form_is(item, "impl") || item->as.list.len < 3u) continue;
    const anl_sexpr **items = (const anl_sexpr **)item->as.list.items;
    const size_t len = item->as.list.len;
    size_t pos = 1;
    const anl_sexpr *tp_form = NULL;
    if (pos < len && form_is(items[pos], "type-params")) {
      tp_form = items[pos];
      pos += 1u;
    }
    if (pos < len && (form_is(items[pos], "bounds") ||
                      form_is(items[pos], "where"))) {
      pos += 1u;
    }
    if (pos + 2u > len) continue;
    const anl_sexpr *tname = items[pos];
    const anl_sexpr *target = items[pos + 1u];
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
      if (type_params_has(tp_form, head->as.atom.data, head->as.atom.len)) {
        type_foreign = true;
      } else if (is_builtin_scalar_atom_name(head->as.atom.data,
                                             head->as.atom.len)) {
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
                append_target_text_raw(ctx, &msg, target);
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
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "var") || form_is(item, "global") ||
        form_is(item, "static") || form_is(item, "mutable")) {
      coro_fail_at(
          ctx, ANL_DIAG_UNSUPPORTED, "ANL", item,
          "mutable global declarations are not supported in AnLang 1.x");
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    }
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
    m = imp_module_add(ctx, id);
    if (m == NULL) return ANL_ERR_OOM;
  }
  m->mangled = !is_root;
  m->in_progress = true;
  for (size_t i = 2; i < root->as.list.len; ++i) {
    const anl_sexpr *item = root->as.list.items[i];
    if (form_is(item, "type") && item->as.list.len >= 3 && is_atom(item->as.list.items[2])) {
      const anl_sexpr *nm = item->as.list.items[2];
      if (!coro_type_decl_add(ctx, m, nm, item))
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      if (item_is_private(item)) continue;
      if (!imp_str_list_push(ctx, &m->types, &m->type_count, &m->type_cap,
                             nm->as.atom.data, nm->as.atom.len))
        return ANL_ERR_OOM;
    } else if (form_is(item, "trait") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      if (item_is_private(item)) continue;
      const anl_sexpr *nm = item->as.list.items[1];
      if (!imp_str_list_push(ctx, &m->traits, &m->trait_count, &m->trait_cap,
                             nm->as.atom.data, nm->as.atom.len))
        return ANL_ERR_OOM;
    } else if (form_is(item, "fn") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      const anl_sexpr *nm = item->as.list.items[1];
      if (!coro_sig_add_full(ctx, m, nm->as.atom.data, nm->as.atom.len,
                             coro_decl_ret_type(item),
                             coro_decl_ret_expr(item),
                             coro_decl_type_params_form(item), false, nm))
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      if (item_is_private(item)) continue;
      if (!imp_str_list_push(ctx, &m->fns, &m->fn_count, &m->fn_cap,
                             nm->as.atom.data, nm->as.atom.len))
        return ANL_ERR_OOM;
    } else if (form_is(item, "const") && item->as.list.len >= 4 && is_atom(item->as.list.items[1])) {
      const anl_sexpr *nm = item->as.list.items[1];
      if (!imp_str_list_push(ctx, &m->decl_consts, &m->decl_const_count,
                             &m->decl_const_cap, nm->as.atom.data,
                             nm->as.atom.len))
        return ANL_ERR_OOM;
      if (!item_is_private(item)) {
        if (!imp_str_list_push(ctx, &m->consts, &m->const_count,
                               &m->const_cap, nm->as.atom.data,
                               nm->as.atom.len))
          return ANL_ERR_OOM;
      }
    } else if (form_is(item, "coro") && item->as.list.len >= 2 && is_atom(item->as.list.items[1])) {
      if (!coro_record_coro_sigs(ctx, m, item))
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      if (item_is_private(item)) continue;
      const char *suffixes[4] = {"_new", "_next", "_done", "_free"};
      for (size_t si = 0; si < 4u; ++si) {
        anl_buf nm; anl_buf_init(&nm);
        const anl_sexpr *cn = item->as.list.items[1];
        bool ok = append(ctx, &nm, cn->as.atom.data, cn->as.atom.len) && append_s(ctx, &nm, suffixes[si]);
        if (!ok) { anl_buf_free(&nm); return ANL_ERR_OOM; }
        ok = imp_str_list_push(ctx, &m->fns, &m->fn_count, &m->fn_cap,
                               (const char *)nm.data, nm.len);
        anl_buf_free(&nm);
        if (!ok) return ANL_ERR_OOM;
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
    imp_import *im = imp_import_add(ctx, &rw);
    if (im == NULL) return ANL_ERR_OOM;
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
        /* Reject alias collisions with own declarations or earlier aliases. */
        for (size_t k = 0; k < rw.import_count - 1u; ++k) {
          imp_import *prev = &rw.imports[k];
          if (!prev->selective) continue;
          for (size_t q = 0; q < prev->count; ++q)
            if (strlen(prev->alias[q]) == alias->as.atom.len &&
                memcmp(prev->alias[q], alias->as.atom.data,
                       alias->as.atom.len) == 0) {
              fail(ctx, "duplicate selective import alias");
              return ANL_ERR_CHECK;
            }
        }
        if (list_has(m->types, m->type_count, alias->as.atom.data, alias->as.atom.len) ||
            list_has(m->fns, m->fn_count, alias->as.atom.data, alias->as.atom.len) ||
            list_has(m->traits, m->trait_count, alias->as.atom.data, alias->as.atom.len) ||
            list_has(m->decl_consts, m->decl_const_count, alias->as.atom.data, alias->as.atom.len)) {
          fail(ctx, "selective import alias collides with module declaration");
          return ANL_ERR_CHECK;
        }
        if (!imp_import_add_only(ctx, im, orig->as.atom.data, orig->as.atom.len,
                                 alias->as.atom.data, alias->as.atom.len))
          return ANL_ERR_OOM;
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
  char source_hash[65];
  char interface_hash[65];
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
    memset(source_hash, 0, sizeof source_hash);
    memset(interface_hash, 0, sizeof interface_hash);
    memset(&mgq, 0, sizeof mgq);
    anl_module_graph_compute_hashes(root, m->id, strlen(m->id), source_hash,
                                    interface_hash);
    if (source_hash[0] != '\0' && interface_hash[0] != '\0') {
      mg_canon = realpath(path, NULL);
      const char *mod_path = mg_canon != NULL ? mg_canon : path;
      const char **dep_ids = NULL;
      const char **dep_keys = NULL;
      size_t dep_count = 0u;
      bool desc_ok = true;
      if (rw.import_count > 0u) {
        if (rw.import_count > ((size_t)-1) / sizeof(const char *)) {
          ctx->oom = true;
          desc_ok = false;
        } else {
          dep_ids = (const char **)anl_arena_alloc(
              ctx->arena, rw.import_count * sizeof(const char *),
              _Alignof(const char *));
          dep_keys = (const char **)anl_arena_alloc(
              ctx->arena, rw.import_count * sizeof(const char *),
              _Alignof(const char *));
          if (dep_ids == NULL || dep_keys == NULL) {
            ctx->oom = true;
            desc_ok = false;
          }
        }
      }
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
        dep_ids[dep_count] = im->target->id;
        dep_keys[dep_count] = tkey;
        dep_count++;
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

static bool anh_push_diag_code(imp_ctx *ctx, const char *path,
                               const char *err, anl_diag_code code) {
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
    anl_diag d = {.code = code,
                  .rule = "DUAL_ABI",
                  .node = (size_t)-1,
                  .span = {0, 0},
                  .message = copy};
    if (!anl_diag_list_push(ctx->diags, d)) return false;
  }
  return true;
}

static bool anh_push_diag(imp_ctx *ctx, const char *path, const char *err) {
  return anh_push_diag_code(ctx, path, err, ANL_DIAG_TYPE_INVALID);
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

static bool emit_anh_const_decl(imp_ctx *ctx, imp_module *m,
                                const anl_sexpr *c) {
  const anl_sexpr *name = c->as.list.items[1];
  const anl_sexpr *type = c->as.list.items[2];
  const anl_sexpr *value = c->as.list.items[3];
  char *mn = mangle_atom(ctx, m, name);
  if (mn == NULL) return false;
  if (!append_s(ctx, &ctx->decls, "    (const ") ||
      !append_s(ctx, &ctx->decls, mn) ||
      !append_s(ctx, &ctx->decls, " ") ||
      !append(ctx, &ctx->decls, type->as.atom.data, type->as.atom.len) ||
      !append_s(ctx, &ctx->decls, " ")) {
    return false;
  }
  if (value->kind == ANL_SEXPR_STRING) {
    if (!write_anh_string(ctx, &ctx->decls, value->as.string.data,
                          value->as.string.len))
      return false;
  } else if (value->kind == ANL_SEXPR_ATOM) {
    if (!append(ctx, &ctx->decls, value->as.atom.data, value->as.atom.len))
      return false;
  } else {
    return fail(ctx, "invalid const value in native interface");
  }
  return append_s(ctx, &ctx->decls, ")\n");
}

static bool legacy_iface_type_expr_ok(const anl_sexpr *e, size_t depth) {
  if (e == NULL || depth > 256u) return false;
  if (e->kind == ANL_SEXPR_ATOM) return e->as.atom.len > 0u;
  if (e->kind != ANL_SEXPR_LIST || e->as.list.len == 0u) return false;
  for (size_t i = 0; i < e->as.list.len; ++i) {
    if (!legacy_iface_type_expr_ok(e->as.list.items[i], depth + 1u))
      return false;
  }
  return true;
}

static bool legacy_iface_type_ok(const anl_sexpr *t) {
  if (!form_is(t, "type") || t->as.list.len < 3u) return false;
  const anl_sexpr *kind = t->as.list.items[1];
  const anl_sexpr *name = t->as.list.items[2];
  if (!atom_is(kind, "struct") && !atom_is(kind, "enum") &&
      !atom_is(kind, "opaque"))
    return false;
  if (!is_atom(name) || name->as.atom.len == 0u) return false;
  if (atom_is(kind, "opaque")) return t->as.list.len == 3u;
  for (size_t i = 3; i < t->as.list.len; ++i) {
    const anl_sexpr *part = t->as.list.items[i];
    if (form_is(part, "repr")) {
      if (!atom_is(kind, "struct") ||
          (part->as.list.len != 2u && part->as.list.len != 3u) ||
          !atom_is(part->as.list.items[1], "c") ||
          (part->as.list.len == 3u &&
           !atom_is(part->as.list.items[2], "packed")))
        return false;
    } else if (form_is(part, "field")) {
      if (!atom_is(kind, "struct") || part->as.list.len != 3u ||
          !is_atom(part->as.list.items[1]) ||
          !legacy_iface_type_expr_ok(part->as.list.items[2], 0))
        return false;
    } else if (form_is(part, "variant")) {
      if (!atom_is(kind, "enum") || part->as.list.len < 2u ||
          !is_atom(part->as.list.items[1]))
        return false;
      for (size_t j = 2; j < part->as.list.len; ++j) {
        const anl_sexpr *vf = part->as.list.items[j];
        if (!form_is(vf, "field") || vf->as.list.len != 3u ||
            !is_atom(vf->as.list.items[1]) ||
            !legacy_iface_type_expr_ok(vf->as.list.items[2], 0))
          return false;
      }
    } else {
      return false;
    }
  }
  return true;
}

static bool legacy_iface_fn_ok(const anl_sexpr *fn) {
  if (!form_is(fn, "fn") || fn->as.list.len < 2u ||
      !is_atom(fn->as.list.items[1]) || fn->as.list.items[1]->as.atom.len == 0u)
    return false;
  bool seen_params = false, seen_ret = false, seen_eff = false;
  for (size_t i = 2; i < fn->as.list.len; ++i) {
    const anl_sexpr *c = fn->as.list.items[i];
    if (form_is(c, "regions")) {
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!is_atom(c->as.list.items[j])) return false;
    } else if (form_is(c, "outlives")) {
      if (c->as.list.len != 3u || !is_atom(c->as.list.items[1]) ||
          !is_atom(c->as.list.items[2]))
        return false;
    } else if (form_is(c, "params")) {
      seen_params = true;
      for (size_t j = 1; j < c->as.list.len; ++j) {
        const anl_sexpr *p = c->as.list.items[j];
        if (!is_list(p) || p->as.list.len != 2u ||
            !is_atom(p->as.list.items[0]) ||
            !legacy_iface_type_expr_ok(p->as.list.items[1], 0))
          return false;
      }
    } else if (form_is(c, "ret")) {
      seen_ret = true;
      if (c->as.list.len != 2u ||
          !legacy_iface_type_expr_ok(c->as.list.items[1], 0))
        return false;
    } else if (form_is(c, "effects")) {
      seen_eff = true;
      for (size_t j = 1; j < c->as.list.len; ++j)
        if (!is_atom(c->as.list.items[j])) return false;
    } else if (form_is(c, "safety")) {
      if (c->as.list.len != 2u ||
          (!atom_is(c->as.list.items[1], "safe") &&
           !atom_is(c->as.list.items[1], "unsafe")))
        return false;
    } else if (form_is(c, "export")) {
      if (c->as.list.len != 2u || !atom_is(c->as.list.items[1], "c"))
        return false;
    } else if (form_is(c, "doc")) {
      if (c->as.list.len != 2u ||
          c->as.list.items[1]->kind != ANL_SEXPR_STRING)
        return false;
    } else {
      return false;
    }
  }
  return seen_params && seen_ret && seen_eff;
}

static bool legacy_iface_const_type(const anl_sexpr *t, int *kind,
                                    unsigned *bits, bool *signed_int) {
  if (!is_atom(t)) return false;
  *kind = -1;
  *bits = 0;
  *signed_int = false;
  if (atom_is(t, "bool")) { *kind = 2; return true; }
  if (atom_is(t, "string")) { *kind = 3; return true; }
  static const struct {
    const char *name;
    unsigned bits;
    bool is_signed;
  } ints[] = {{"i8", 8, true},   {"i16", 16, true},
              {"i32", 32, true}, {"i64", 64, true},
              {"u8", 8, false},  {"u16", 16, false},
              {"u32", 32, false}, {"u64", 64, false}};
  for (size_t i = 0; i < 8u; ++i) {
    if (atom_is(t, ints[i].name)) {
      *kind = 0;
      *bits = ints[i].bits;
      *signed_int = ints[i].is_signed;
      return true;
    }
  }
  if (atom_is(t, "f32")) { *kind = 1; *bits = 32; return true; }
  if (atom_is(t, "f64")) { *kind = 1; *bits = 64; return true; }
  return false;
}

static bool legacy_iface_const_ok(const anl_sexpr *c) {
  if (!form_is(c, "const") || c->as.list.len != 4u) return false;
  if (!is_atom(c->as.list.items[1]) ||
      c->as.list.items[1]->as.atom.len == 0u)
    return false;
  int kind = -1;
  unsigned bits = 0;
  bool signed_int = false;
  if (!legacy_iface_const_type(c->as.list.items[2], &kind, &bits, &signed_int))
    return false;
  const anl_sexpr *v = c->as.list.items[3];
  if (kind == 2) {
    return is_atom(v) && (atom_is(v, "true") || atom_is(v, "false"));
  }
  if (kind == 3) return v != NULL && v->kind == ANL_SEXPR_STRING;
  if (!is_atom(v) || v->as.atom.len == 0u) return false;
  if (kind == 0) {
    if (v->as.atom.data[0] == '-' && !signed_int) return false;
    size_t start = v->as.atom.data[0] == '-' ? 1u : 0u;
    if (start == v->as.atom.len) return false;
    uint64_t magnitude = 0;
    for (size_t i = start; i < v->as.atom.len; ++i) {
      char ch = v->as.atom.data[i];
      if (ch < '0' || ch > '9') return false;
      unsigned digit = (unsigned)(ch - '0');
      if (magnitude > (UINT64_MAX - digit) / 10u) return false;
      magnitude = magnitude * 10u + digit;
    }
    bool negative = v->as.atom.data[0] == '-';
    if (signed_int) {
      uint64_t min_mag = (uint64_t)1u << (bits - 1u);
      return negative ? magnitude <= min_mag : magnitude <= min_mag - 1u;
    }
    uint64_t mask = bits >= 64u ? UINT64_MAX
                                : (((uint64_t)1u << bits) - 1u);
    return magnitude <= mask;
  }
  bool has_digit = false;
  for (size_t i = 0; i < v->as.atom.len; ++i) {
    char ch = v->as.atom.data[i];
    if (ch >= '0' && ch <= '9') has_digit = true;
    else if (ch != '+' && ch != '-' && ch != '.' && ch != 'e' && ch != 'E')
      return false;
  }
  return has_digit;
}

static anl_status parse_legacy_anh(imp_ctx *ctx, const char *path,
                                   const anl_sexpr *root,
                                   anl_dual_interface *out) {
  if (root == NULL || root->kind != ANL_SEXPR_LIST ||
      root->as.list.len < 5u || !atom_is(root->as.list.items[0], "anh") ||
      !atom_is(root->as.list.items[1], "1")) {
    anh_push_diag_code(ctx, path, "invalid legacy interface structure",
                       ANL_DIAG_TYPE_INVALID);
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *mod = root->as.list.items[2];
  if (!form_is(mod, "module") || mod->as.list.len != 2u ||
      !is_atom(mod->as.list.items[1])) {
    anh_push_diag_code(ctx, path, "invalid module declaration", ANL_DIAG_TYPE_INVALID);
    return ANL_ERR_FORMAT;
  }
  const anl_sexpr *consts = NULL;
  const anl_sexpr *types = NULL;
  const anl_sexpr *fns = NULL;
  for (size_t i = 3u; i < root->as.list.len; ++i) {
    const anl_sexpr *section = root->as.list.items[i];
    if (form_is(section, "consts") && consts == NULL) consts = section;
    else if (form_is(section, "types") && types == NULL) types = section;
    else if (form_is(section, "functions") && fns == NULL) fns = section;
    else if (form_is(section, "traits") || form_is(section, "impls") ||
             form_is(section, "templates")) {
      anh_push_diag_code(ctx, path,
                         "importing .anh interfaces with traits/impls/templates is not supported",
                         ANL_DIAG_UNSUPPORTED);
      return ANL_ERR_CHECK;
    } else {
      anh_push_diag_code(ctx, path, "invalid or duplicate interface section",
                         ANL_DIAG_TYPE_INVALID);
      return ANL_ERR_FORMAT;
    }
  }
  if (types == NULL || fns == NULL) {
    anh_push_diag_code(ctx, path, "interface is missing types or functions",
                       ANL_DIAG_TYPE_INVALID);
    return ANL_ERR_FORMAT;
  }
  for (size_t i = 1u; i < types->as.list.len; ++i) {
    if (!legacy_iface_type_ok(types->as.list.items[i])) {
      anh_push_diag_code(ctx, path, "invalid type declaration in interface",
                         ANL_DIAG_TYPE_INVALID);
      return ANL_ERR_FORMAT;
    }
  }
  for (size_t i = 1u; i < fns->as.list.len; ++i) {
    if (!legacy_iface_fn_ok(fns->as.list.items[i])) {
      anh_push_diag_code(ctx, path, "invalid function declaration in interface",
                         ANL_DIAG_TYPE_INVALID);
      return ANL_ERR_FORMAT;
    }
  }
  if (consts != NULL) {
    for (size_t i = 1u; i < consts->as.list.len; ++i) {
      const anl_sexpr *c = consts->as.list.items[i];
      if (!legacy_iface_const_ok(c)) {
        anh_push_diag_code(ctx, path,
                           "unsupported const declaration in interface",
                           ANL_DIAG_UNSUPPORTED);
        return ANL_ERR_CHECK;
      }
      const anl_sexpr *nm = c->as.list.items[1];
      for (size_t j = 1u; j < i; ++j) {
        const anl_sexpr *pnm = consts->as.list.items[j]->as.list.items[1];
        if (nm->as.atom.len == pnm->as.atom.len &&
            memcmp(nm->as.atom.data, pnm->as.atom.data, nm->as.atom.len) == 0) {
          anh_push_diag_code(ctx, path, "duplicate const in interface",
                             ANL_DIAG_DUPLICATE_NAME);
          return ANL_ERR_CHECK;
        }
      }
    }
  }
  memset(out, 0, sizeof *out);
  out->module_id = dup_str(ctx, mod->as.list.items[1]->as.atom.data,
                           mod->as.list.items[1]->as.atom.len);
  if (out->module_id == NULL) return ANL_ERR_OOM;
  out->consts = consts;
  out->types = types;
  out->functions = fns;
  return ANL_OK;
}

static const anl_sexpr *imp_find_closure_type(const anl_sexpr *e) {
  if (!is_list(e) || e->as.list.len == 0) return NULL;
  if (is_atom(e->as.list.items[0]) &&
      (atom_is(e->as.list.items[0], "closure") ||
       atom_is(e->as.list.items[0], "capture-env"))) {
    return e;
  }
  for (size_t i = 0; i < e->as.list.len; ++i) {
    const anl_sexpr *hit = imp_find_closure_type(e->as.list.items[i]);
    if (hit != NULL) return hit;
  }
  return NULL;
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
  memset(&iface, 0, sizeof iface);
  char err[512];
  err[0] = '\0';
  anl_sexpr *legacy_root = NULL;
  bool legacy = false;
  if (anl_sexpr_parse_comments(ctx->arena, text, text_len, &legacy_root,
                               NULL) == ANL_OK &&
      legacy_root != NULL && legacy_root->kind == ANL_SEXPR_LIST) {
    bool has_abi = false;
    for (size_t i = 3u; i < legacy_root->as.list.len; ++i) {
      if (form_is(legacy_root->as.list.items[i], "abi")) {
        has_abi = true;
        break;
      }
    }
    if (!has_abi && legacy_root->as.list.len >= 3u &&
        atom_is(legacy_root->as.list.items[0], "anh") &&
        atom_is(legacy_root->as.list.items[1], "1")) {
      legacy = true;
    }
  }
  anl_status st = ANL_OK;
  if (legacy_root != NULL && legacy_root->kind == ANL_SEXPR_LIST) {
    anl_status to_status = ANL_OK;
    if (!imp_check_trait_objects_root(ctx, path, legacy_root, &to_status))
      return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
    if (to_status != ANL_OK) return to_status;
  }
  if (legacy) {
    st = parse_legacy_anh(ctx, path, legacy_root, &iface);
    if (st != ANL_OK) return st;
  } else {
    st = anl_dual_interface_parse(ctx->arena, text, text_len, &iface, err,
                                  sizeof err);
    if (st != ANL_OK) {
      anl_diag_code code = ANL_DIAG_TYPE_INVALID;
      if (strncmp(err, "unsupported const", 17u) == 0) {
        code = ANL_DIAG_UNSUPPORTED;
      } else if (strncmp(err, "duplicate const", 15u) == 0) {
        code = ANL_DIAG_DUPLICATE_NAME;
      }
      anh_push_diag_code(ctx, path, err, code);
      return st;
    }
    st = anl_dual_meta_compatible(&iface.meta, err, sizeof err);
    if (st != ANL_OK) {
      anh_push_diag(ctx, path, err);
      return st;
    }
  }
  const anl_sexpr *closure_hit = NULL;
  if (iface.types != NULL) closure_hit = imp_find_closure_type(iface.types);
  if (closure_hit == NULL && iface.functions != NULL)
    closure_hit = imp_find_closure_type(iface.functions);
  if (closure_hit != NULL) {
    if (ctx->diags != NULL) {
      anl_diag d = {.code = ANL_DIAG_UNSUPPORTED,
                    .rule = "INTERFACE",
                    .node = (size_t)-1,
                    .span = closure_hit->span,
                    .message =
                        "closure types are not allowed in module interfaces "
                        "in this version"};
      if (!anl_diag_list_push(ctx->diags, d)) return ANL_ERR_OOM;
    }
    return ANL_ERR_CHECK;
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
    char *mid = dup_str(ctx, iface.module_id, strlen(iface.module_id));
    if (mid == NULL) return ANL_ERR_OOM;
    m = imp_module_add(ctx, mid);
    if (m == NULL) return ANL_ERR_OOM;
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
    if (!coro_type_decl_add(ctx, m, nm, t)) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
    if (!imp_str_list_push(ctx, &m->types, &m->type_count, &m->type_cap,
                           nm->as.atom.data, nm->as.atom.len)) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
  }
  for (size_t i = 1; i < iface.functions->as.list.len; ++i) {
    const anl_sexpr *fn = iface.functions->as.list.items[i];
    const anl_sexpr *nm = fn->as.list.items[1];
    if (!coro_sig_add_full(ctx, m, nm->as.atom.data, nm->as.atom.len,
                           coro_decl_ret_type(fn),
                           coro_decl_ret_expr(fn),
                           coro_decl_type_params_form(fn), false, nm)) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
    if (!imp_str_list_push(ctx, &m->fns, &m->fn_count, &m->fn_cap,
                           nm->as.atom.data, nm->as.atom.len)) {
      m->in_progress = false;
      return ANL_ERR_OOM;
    }
  }
  if (iface.consts != NULL) {
    for (size_t i = 1; i < iface.consts->as.list.len; ++i) {
      const anl_sexpr *c = iface.consts->as.list.items[i];
      const anl_sexpr *nm = c->as.list.items[1];
      if (!imp_str_list_push(ctx, &m->consts, &m->const_count,
                             &m->const_cap, nm->as.atom.data,
                             nm->as.atom.len) ||
          !imp_str_list_push(ctx, &m->decl_consts, &m->decl_const_count,
                             &m->decl_const_cap, nm->as.atom.data,
                             nm->as.atom.len)) {
        m->in_progress = false;
        return ANL_ERR_OOM;
      }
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
  if (iface.consts != NULL) {
    for (size_t i = 1; i < iface.consts->as.list.len; ++i) {
      if (!emit_anh_const_decl(ctx, m, iface.consts->as.list.items[i])) {
        m->in_progress = false;
        return ctx->oom ? ANL_ERR_OOM : ANL_ERR_CHECK;
      }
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
      bool has_coro = false;
      for (size_t i = 2; i < root->as.list.len; ++i) {
        if (form_is(root->as.list.items[i], "import")) has_import = true;
        if (form_is(root->as.list.items[i], "coro")) has_coro = true;
      }
      if (!has_import && !has_coro && anl_module_graph_active() == NULL) {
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
